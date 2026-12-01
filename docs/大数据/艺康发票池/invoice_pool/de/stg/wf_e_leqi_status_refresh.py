# Databricks notebook source
# MAGIC %md
# MAGIC # 已停用：乐企发票状态刷新
# MAGIC 不再查询或写入官方用途状态。以下旧逻辑仅保留供历史排查，不执行。

# COMMAND ----------

dbutils.notebook.exit("DISABLED: official invoice status refresh is retired")

# COMMAND ----------

# MAGIC %md
# MAGIC # WF-E 乐企发票状态刷新
# MAGIC 独立接口 /customize/getInvUseStatusInfo 拉取发票用途状态（增量归集票面基本不带状态，2026-10-29 普查实证）。
# MAGIC - 候选：DWD 票头里票键/开票日期/票种齐全、购方在 ref_org 开通平台编号的票（传统票还须有发票代码）；
# MAGIC   近 recheck_days 内查过的跳过；手工指定票键时忽略新鲜度。
# MAGIC - 写入：STG 观察日志（一次查询一行，保留历史）+ CSTG 当前状态（一票一行，仅 returncode=00 进当前表）。
# MAGIC - 诚实边界：状态是查询时点快照不是实时；官方用途/入账状态不等于我方业务占用裁决；
# MAGIC   本工作流不改 DWD，WF-B 下一轮按票键连接消费（状态表写入会推进 WF-B 的 status_watermark 增量范围）。
# MAGIC - widgets：max_count 单轮查询上限（默认500）/ recheck_days 重查间隔天数（默认30）/
# MAGIC   invoice_keys 手工票键逗号列表（可空，指定时忽略新鲜度，用于占用前按需刷新）/
# MAGIC   workers 并发线程数（上限4：WF-B 实测并发8时乐企网关大量返回500）/
# MAGIC   max_minutes 本轮时间预算（默认60分钟，超时剩余票留待下一轮，不报错）/
# MAGIC   scope：unknown=只补 DWD 无任何官方状态的票（默认，约覆盖乐企无状态票）；all=含 Excel 自带状态票复核。
# MAGIC - 额度保护：近3天返回非00（查无等）的票不再占当轮额度，避免按日期倒序反复查同一批查无票。
# MAGIC - 幂等：日志按 STATUS:查询日:票键 覆盖，当前表按票键 MERGE，重跑同一天不产生重复行。

# COMMAND ----------

dbutils.widgets.text("max_count", "500", "单轮查询上限")
dbutils.widgets.text("recheck_days", "30", "重查间隔天数")
dbutils.widgets.text("invoice_keys", "", "手工票键（逗号分隔，可空）")
dbutils.widgets.text("workers", "4", "并发线程数（上限 4）")
dbutils.widgets.text("max_minutes", "60", "本轮时间预算（分钟），超时后剩余票留待下一轮")
dbutils.widgets.dropdown("scope", "unknown", ["unknown", "all"], "unknown=只补没有任何官方状态的票；all=含 Excel 自带状态票复核")

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 候选集：票键齐全 + 主体已开通 + 未在新鲜期内

# COMMAND ----------

import hashlib
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

spark.catalog.setCurrentCatalog(CDP_CAT)

MAX_COUNT = int(dbutils.widgets.get("max_count").strip() or "500")
RECHECK_DAYS = int(dbutils.widgets.get("recheck_days").strip() or "30")
MANUAL_KEYS = [s.strip() for s in dbutils.widgets.get("invoice_keys").split(",") if s.strip()]
WORKERS = max(1, min(int(dbutils.widgets.get("workers").strip() or "4"), 4))  # 网关并发8时大量500，WF-B实测上限84
MAX_MINUTES = int(dbutils.widgets.get("max_minutes").strip() or "60")
SCOPE = dbutils.widgets.get("scope").strip().lower() or "unknown"
NEGATIVE_RETRY_DAYS = 3  # 返回非00（查无等）的票短期不重查，避免占满每轮额度

log_table = f"{STG_DB}.{LEQI_STATUS_REC_TBL}"
status_table = f"{CSTG_DB}.{CSTG_LEQI_STATUS_TBL}"
header_table = f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}"
for required_table in (log_table, status_table):
    if not spark.catalog.tableExists(required_table):
        raise RuntimeError(f"{required_table} 不存在，先运行 setup/create_tables")

# 主体税号 → 平台编号；同税号多平台编号属参照脏数据，直接报错不猜
orgs = {}
for row in (spark.table(f"{STG_DB}.{ORG_REF_TBL}")
            .filter(F.col("sydwptbh").isNotNull() & (F.trim("sydwptbh") != ""))
            .select("nsrsbh", "sydwptbh").collect()):
    if row.nsrsbh in orgs and orgs[row.nsrsbh] != row.sydwptbh:
        raise RuntimeError(f"ref_org 中税号 {row.nsrsbh} 对应多个平台编号，先治理参照")
    orgs[row.nsrsbh] = row.sydwptbh
if not orgs:
    raise RuntimeError("ref_org 没有任何带平台编号的主体，无法调用状态接口")

base = (spark.table(header_table)
        .filter(F.col("invoice_key").isNotNull()
                & F.col("invoice_date").isNotNull()
                & F.col("invoice_query_type_code").isNotNull()
                & F.col("buyer_tax_id").isin(list(orgs)))
        # 传统票接口必传 fpdm，没有发票代码的传统票无法查询（不猜）
        .filter(~F.col("invoice_query_type_code").isin(sorted(LEQI_TRADITIONAL_FPLX))
                | F.col("invoice_code").isNotNull())
        .select("invoice_key", "invoice_number", "invoice_code", "invoice_date",
                "invoice_query_type_code", "buyer_tax_id", "official_invoice_status_code", "official_invoice_status")
        .dropDuplicates(["invoice_key"]))
if SCOPE == "unknown":
    base = base.filter(F.col("official_invoice_status_code").isNull() & F.col("official_invoice_status").isNull())

if MANUAL_KEYS:
    targets_df = base.filter(F.col("invoice_key").isin(MANUAL_KEYS))
else:
    fresh_cutoff = datetime.now() - timedelta(days=RECHECK_DAYS)
    fresh_keys = (spark.table(status_table)
                  .filter(F.col("last_checked_at") >= F.lit(fresh_cutoff))
                  .select("invoice_key"))
    recent_negative = (spark.table(log_table)
                       .filter((F.coalesce(F.col("returncode"), F.lit("")) != "00")
                               & (F.col("checked_at") >= F.lit(datetime.now() - timedelta(days=NEGATIVE_RETRY_DAYS))))
                       .select("invoice_key"))
    targets_df = base.join(fresh_keys, "invoice_key", "left_anti").join(recent_negative, "invoice_key", "left_anti")

targets = (targets_df.orderBy(F.desc("invoice_date"), "invoice_key")
           .limit(MAX_COUNT).collect())
print(f"候选 {len(targets)} 张（上限 {MAX_COUNT}，重查间隔 {RECHECK_DAYS} 天，手工键 {len(MANUAL_KEYS)} 个）")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 逐票查询：单票失败不阻塞整轮，全部失败才报错

# COMMAND ----------

STATUS_HASH_FIELDS = ("fpzt", "ycpzzt", "hzsdbs", "fpyt", "rzzt",
                      "cpyycbs", "cktsldm", "zzsyhyt", "xfsyt", "jdcycbs")
batch_day = get_beijing_time(fmt="%Y%m%d")
batch_id = f"WFE-{batch_day}-{uuid.uuid4().hex[:8]}"

log_rows, current_rows, failures = [], [], []
deadline = time.time() + MAX_MINUTES * 60
skipped = []


def query_status(target):
    if time.time() > deadline:
        skipped.append(target.invoice_key)
        return
    checked_at = datetime.now()
    kprq = target.invoice_date.strftime("%Y%m%d")
    try:
        status = leqi_invoice_status(orgs[target.buyer_tax_id], target.buyer_tax_id,
                                     target.invoice_query_type_code, target.invoice_number,
                                     kprq, fpdm=target.invoice_code)
    except Exception as exc:  # 不回显报文，只记异常类型
        failures.append((target.invoice_key, type(exc).__name__))
        return
    status_hash = hashlib.sha256(json.dumps(
        {name: status.get(name) for name in STATUS_HASH_FIELDS},
        sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    row = {"invoice_key": target.invoice_key, "nsrsbh": target.buyer_tax_id,
           "fplx": target.invoice_query_type_code, "fpdm": target.invoice_code,
           "fphm": target.invoice_number, "kprq_input": kprq,
           "returncode": status.get("returncode"),
           **{name: status.get(name) for name in STATUS_HASH_FIELDS},
           "kprq_returned": status.get("kprq"), "status_hash": status_hash}
    log_rows.append({**row, "checked_at": checked_at, "ingest_batch_id": batch_id,
                     "source_record_id": f"STATUS:{batch_day}:{target.invoice_key}"})
    if status.get("returncode") == "00":
        current_rows.append({**row, "first_checked_at": checked_at,
                             "status_changed_at": checked_at,
                             "last_checked_at": checked_at, "cstg_loaded_at": checked_at})

with ThreadPoolExecutor(max_workers=WORKERS) as pool:
    list(pool.map(query_status, targets))
print(f"并发 {WORKERS}，时间预算 {MAX_MINUTES} 分钟，因超时未查 {len(skipped)} 张（留待下一轮）")
print(f"查询完成：返回 {len(log_rows)}，其中 returncode=00 共 {len(current_rows)}，失败 {len(failures)}")
if failures:
    print("失败样例（前5）：", failures[:5])
if targets and not log_rows:
    raise RuntimeError("本轮全部查询失败，疑似网关/凭据问题，详见失败样例")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 落表：日志 upsert；当前表状态变化才刷新 status_changed_at

# COMMAND ----------

if log_rows:
    log_df = spark.createDataFrame(log_rows, schema=spark.table(log_table).schema)
    merge_upsert(log_df, log_table, ["source_record_id"])
    print(f"观察日志 upsert {len(log_rows)} 行 → {log_table}")

if current_rows:
    cur_df = spark.createDataFrame(current_rows, schema=spark.table(status_table).schema)
    content_cols = [c for c in cur_df.columns
                    if c not in ("invoice_key", "first_checked_at", "status_changed_at")]
    update_set = {c: F.col(f"s.{c}") for c in content_cols}
    # 状态指纹变化才算一次"观测到变化"；first_checked_at 永远保留首值
    update_set["status_changed_at"] = F.when(
        F.col("t.status_hash") != F.col("s.status_hash"),
        F.col("s.last_checked_at")).otherwise(F.col("t.status_changed_at"))
    (DeltaTable.forName(spark, status_table).alias("t")
        .merge(cur_df.alias("s"), F.col("t.invoice_key") == F.col("s.invoice_key"))
        .whenMatchedUpdate(set=update_set)
        .whenNotMatchedInsertAll()
        .execute())
    print(f"当前状态 merge {len(current_rows)} 行 → {status_table}")

print(f"WF-E 完成 batch={batch_id}：候选 {len(targets)}，入日志 {len(log_rows)}，"
      f"入当前表 {len(current_rows)}，失败 {len(failures)}")
