# Databricks notebook source
# MAGIC %md
# MAGIC # WF-A 乐企增量采集 → 安全 STG + 包级台账
# MAGIC
# MAGIC 链路：getIncreInvDownApply 按包取数 → 内存解码+敏感过滤 → MERGE 安全 STG → 包级台账。
# MAGIC Job 参数：`gjrq`（归集日 yyyyMMdd，缺省 T-1）；`nsrsbh_filter`（可选，逗号分隔税号：只采指定主体且**无视 active_flag**，供单主体补偿/新开通验证；空=全部 active 主体）。
# MAGIC 环境在 Constants.ENV 切换。补偿粒度约定：手工补偿停在主体级（幂等覆盖）；组合级精确补采留给台账驱动的自动重试（将来 build_combos 加 RETRY 来源）。
# MAGIC 纪律：原始报文与敏感值不落盘、不入日志、不进异常信息；重跑按 归集日+税号+票类+包号 幂等。
# MAGIC 边界：>2000 张多包与生产联调未实测；returncode 既非 00 也非 04 视为该组合失败待补偿。

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 公共引入与参数

# COMMAND ----------

dbutils.widgets.text("gjrq", "")
dbutils.widgets.text("nsrsbh_filter", "")

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

import base64
import gzip
import hashlib
import json
import uuid
from datetime import datetime, timezone

from delta.tables import DeltaTable
from pyspark.sql import functions as F, types as T

spark.catalog.setCurrentCatalog(CDP_CAT)  # use catalog

GJRQ = dbutils.widgets.get("gjrq") or get_beijing_time(-1)
dbutils.jobs.taskValues.set(key="gjrq", value=GJRQ)  # 下游标准化 task 继承同一归集日（交互式运行时无副作用）
print(f"当前处理日期：{GJRQ}")

API_URL = LEQI_URL
PAYLOAD_SCHEMA = "leqi-v2.017/incre-sjl"

STG_SCHEMA = T.StructType([
    T.StructField("source_record_id", T.StringType(), False),
    T.StructField("fetch_mode", T.StringType(), False),
    T.StructField("nsrsbh", T.StringType(), False),
    T.StructField("fplx", T.StringType(), False),
    T.StructField("gjrq", T.StringType(), True),
    T.StructField("packageno", T.IntegerType(), True),
    T.StructField("packagecount", T.IntegerType(), True),
    T.StructField("query_request_id", T.StringType(), True),
    T.StructField("source_index", T.IntegerType(), False),
    T.StructField("payload_schema", T.StringType(), False),
    T.StructField("safe_payload", T.StringType(), False),
    T.StructField("payload_hash", T.StringType(), False),
    T.StructField("ingest_batch_id", T.StringType(), False),
    T.StructField("received_at", T.TimestampType(), False),
    T.StructField("record_status", T.StringType(), False),
    T.StructField("safe_error_code", T.StringType(), True),
])

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 接口调用与按包取数

# COMMAND ----------

def call_api(to, sydwptbh, **params):
    envelope = http_post_json(API_URL, {"to": to, "sydwptbh": sydwptbh, **params})
    if envelope.get("error"):
        raise RuntimeError(f"接口失败 errorCode={envelope.get('errorCode')}")  # 不回显 message
    return envelope["result"]


def fetch_combo(nsrsbh, sydwptbh, fplx, gjrq):
    """按首包返回的 packagecount 控制循环（接口文档 4.3）。"""
    packageno, packagecount = 1, 1
    while packageno <= packagecount:
        result = call_api("/customize/getIncreInvDownApply", sydwptbh, nsrsbh=nsrsbh, gjrq=gjrq,
                          sjlx="1", fplx=fplx, packageno=str(packageno))
        returncode = result.get("returncode")
        if returncode not in ("00", "04"):
            raise RuntimeError(f"returncode={returncode}")
        if returncode == "00" and not result.get("sjl"):
            raise RuntimeError("returncode=00 但 sjl 为空")
        packagecount = int(result.get("packagecount") or packageno)
        invoices = []
        if returncode == "00":
            invoices = json.loads(gzip.decompress(base64.b64decode(result["sjl"])).decode("utf-8"))
        yield packageno, packagecount, returncode, invoices
        packageno += 1

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 过滤落 STG 与包级台账

# COMMAND ----------

def stg_rows(nsrsbh, fplx, gjrq, packageno, packagecount, invoices, batch_id):
    now = datetime.now(timezone.utc)
    rows = []
    for index, invoice in enumerate(invoices, 1):
        safe, flagged = sanitize(invoice)
        payload = json.dumps(safe, ensure_ascii=False, sort_keys=True)
        rows.append((f"INC:{gjrq}:{nsrsbh}:{fplx}:{packageno}:{index}", "INCREMENTAL",
                     nsrsbh, fplx, gjrq, packageno, packagecount, None, index,
                     PAYLOAD_SCHEMA, payload, hashlib.sha256(payload.encode()).hexdigest(),
                     batch_id, now, "REVIEW" if flagged else "READY",
                     "ID_VALUE_MASKED" if flagged else None))
    return rows


def log_package(nsrsbh, fplx, gjrq, packageno, status, invoice_count, error_detail=None):
    entry = spark.createDataFrame(
        [(nsrsbh, fplx, gjrq, packageno, status, invoice_count, error_detail)],
        "nsrsbh STRING, fplx STRING, gjrq STRING, packageno INT, "
        "status STRING, invoice_count INT, error_detail STRING")
    key_match = ((F.col("t.nsrsbh") == F.col("s.nsrsbh")) & (F.col("t.fplx") == F.col("s.fplx"))
                 & (F.col("t.gjrq") == F.col("s.gjrq")) & (F.col("t.packageno") == F.col("s.packageno")))
    (DeltaTable.forName(spark, f"{STG_DB}.{INGEST_BATCH_TBL}").alias("t")
        .merge(entry.alias("s"), key_match)
        .whenMatchedUpdate(set={
            "status": F.col("s.status"),
            "invoice_count": F.col("s.invoice_count"),
            "retry_count": F.col("t.retry_count") + 1,
            "last_attempt_at": F.current_timestamp(),
            "error_detail": F.col("s.error_detail")})
        .whenNotMatchedInsert(values={
            "nsrsbh": F.col("s.nsrsbh"), "fplx": F.col("s.fplx"),
            "gjrq": F.col("s.gjrq"), "packageno": F.col("s.packageno"),
            "status": F.col("s.status"), "invoice_count": F.col("s.invoice_count"),
            "retry_count": F.lit(0), "last_attempt_at": F.current_timestamp(),
            "error_detail": F.col("s.error_detail")})
        .execute())

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 主流程：矩阵循环，单组合失败不阻塞

# COMMAND ----------

batch_id = f"WFA-{GJRQ}-{uuid.uuid4().hex[:8]}"


def build_combos():
    """采集清单单一构造入口（扩展点：将来台账驱动的 RETRY 清单也从这里出）。

    缺省=全部 active 主体×全票类；nsrsbh_filter 非空=指定主体×全票类（无视 active_flag，
    补偿/新开通验证场景主体常处于禁用态）。
    """
    orgs = spark.table(f"{STG_DB}.{ORG_REF_TBL}").select("nsrsbh", "sydwptbh", "active_flag")
    nsrsbh_filter = [s.strip() for s in dbutils.widgets.get("nsrsbh_filter").split(",") if s.strip()]
    if nsrsbh_filter:
        orgs = orgs.filter(F.col("nsrsbh").isin(nsrsbh_filter))
        matched = [r.nsrsbh for r in orgs.collect()]
        missing = set(nsrsbh_filter) - set(matched)
        if missing:
            raise ValueError(f"nsrsbh_filter 含 ref_org 未登记税号: {sorted(missing)}")
        print(f"补偿模式：指定主体 {matched}")
    else:
        orgs = orgs.filter(F.col("active_flag") == "Y")
    fplx_list = spark.table(f"{STG_DB}.{FPLX_REF_TBL}").select("fplx")
    return [(row.nsrsbh, row.sydwptbh, row.fplx)
            for row in orgs.select("nsrsbh", "sydwptbh").crossJoin(fplx_list).collect()]


combos = build_combos()

failures = []
for nsrsbh, sydwptbh, fplx in combos:
    packageno = 0
    try:
        for packageno, packagecount, returncode, invoices in fetch_combo(nsrsbh, sydwptbh, fplx, GJRQ):
            rows = stg_rows(nsrsbh, fplx, GJRQ, packageno, packagecount, invoices, batch_id)
            if rows:  # 数据先落，台账后记
                merge_upsert(spark.createDataFrame(rows, STG_SCHEMA),
                             f"{STG_DB}.{LEQI_REC_TBL}", ["source_record_id"])
            log_package(nsrsbh, fplx, GJRQ, packageno,
                        "empty" if returncode == "04" else "success", len(rows))
    except Exception as exc:  # 单组合失败不阻塞其余；详情只记异常类名
        log_package(nsrsbh, fplx, GJRQ, max(packageno, 1), "failed", 0, type(exc).__name__)
        failures.append((nsrsbh, fplx, type(exc).__name__))

print(f"batch={batch_id} gjrq={GJRQ} combos={len(combos)} failed={len(failures)}")
if failures:
    raise RuntimeError(f"{len(failures)} 组合失败，待窗口内补偿: {failures[:5]}")
