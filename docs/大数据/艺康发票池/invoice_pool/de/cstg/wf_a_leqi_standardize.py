# Databricks notebook source
# MAGIC %md
# MAGIC # WF-A/task2 乐企标准化 · STG → CSTG（leqi_invoice_detail）
# MAGIC
# MAGIC 按开发文档 14 页签映射：safe_payload 解析拆列、跨票类键名归一、items/ext 集合封装，一票一行 MERGE。
# MAGIC 表 DDL 在 setup/create_tables.py（此处只读写数据）。
# MAGIC 票键 invoice_key = 数电 fphm / 传统票 fpdm-fphm；同票重到按 payload_hash 变更覆盖（保留最新批次）。
# MAGIC 范围：仅乐企来源标准化；同票跨源整合/验真/税检是后续段。REVIEW 票不进入（人工复核后放行）。
# MAGIC 参数：`gjrq`（显式 widget > 上游 leqi_ingest task 的 taskValue > T-1；首跑用 20261027）。
# MAGIC 运行形态：日常作为 Daily_Ingest Job 的 task2（依赖采集 task）；人工补数可单独带 gjrq 跑，merge 幂等。
# MAGIC 边界：传统票分支已实跑验证（04 红冲组 2026-10-30、10 类卷票）；04/10 无 sflzfp 键，is_blue 按金额符号兜底；fppz_dm 传统票缺失待兑底映射。

# COMMAND ----------

dbutils.widgets.text("gjrq", "")

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import functions as F, types as T

spark.catalog.setCurrentCatalog(CDP_CAT)  # use catalog
# 取值顺序：显式 widget（人工补跑）→ 上游采集 task 实际归集日 → T-1
GJRQ = (dbutils.widgets.get("gjrq")
        or dbutils.jobs.taskValues.get(taskKey="leqi_ingest", key="gjrq", default="", debugValue="")
        or get_beijing_time(-1))
print(f"当前处理日期：{GJRQ}")

CSTG_TBL = f"{CSTG_DB}.{CSTG_LEQI_TBL}"

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 解析：跨票类键名归一（14 页签映射）

# COMMAND ----------

def jget(path):
    return F.get_json_object("safe_payload", f"$.{path}")

# hwxx 宽 schema：数电键 + 传统票键并集，transform 时归一
HWXX_WIDE = T.ArrayType(T.StructType([T.StructField(k, T.StringType()) for k in [
    "xh", "mxxh", "xmmc", "mc", "ggxh", "dw", "fpjysl", "sl", "fpjydj", "dj",
    "slv", "sl1", "je", "se", "sphfwssflhbbm", "spbm", "kce", "spfwjc", "hwhyslwfwmc"]]))

# 特定要素：存在即收集（get_json_object 对 object/array 返回 JSON 字符串）
EXT_PATHS = ["tdys", "lkysfwtdysList", "cpyfpmxbList", "bdcjyzltdysList",
             "txftdysList", "hwysfwtdysList", "fjysxx", "fpbqMap"]

src = (spark.table(f"{STG_DB}.{LEQI_REC_TBL}")
       .filter((F.col("gjrq") == GJRQ) & (F.col("record_status") == "READY")))

fphm = jget("fphm")
fpdm = jget("fpdm")
hwxx = F.from_json(jget("hwxx"), HWXX_WIDE)

mask_tax_id = F.udf(mask_personal_tax_id, "string")  # 身份证形态税号在本层统一掩码，覆盖旧STG明文
parsed = src.select(
    F.when(fpdm.isNotNull(), F.concat(fpdm, F.lit("-"), fphm)).otherwise(fphm).alias("invoice_key"),
    fphm.alias("invoice_no"),
    fpdm.alias("fpdm"),
    jget("fppzDm").alias("fppz_dm"),            # 传统票缺失→NULL，fplx 兑底映射待传统票实测后补
    F.col("fplx"),
    jget("tdyslxDm").alias("tdyslx_dm"),
    F.to_timestamp(jget("kprq"), "yyyy-MM-dd HH:mm:ss").alias("kprq"),
    # 传统票（04/10）无 sflzfp 键，按价税合计符号兜底（81/82 实测 Y 全正 N 全负零交叉）；金额缺失保持 null 不猜
    F.coalesce(F.coalesce(jget("sflzfp"), jget("sflzfpbz")),
               F.when(jget("jshj").cast("decimal(18,2)") < 0, F.lit("N"))
                .when(jget("jshj").cast("decimal(18,2)") >= 0, F.lit("Y"))).alias("is_blue"),
    jget("kjhzfpdydlzfphm").alias("red_blue_ref"),
    mask_tax_id(F.trim(F.coalesce(jget("xsfnsrsbh"), jget("xsfsbh")))).alias("seller_nsrsbh"),
    jget("xsfmc").alias("seller_name"),
    mask_tax_id(F.trim(F.coalesce(jget("gmfnsrsbh"), jget("gmfsbh")))).alias("buyer_nsrsbh"),
    jget("gmfmc").alias("buyer_name"),
    F.coalesce(jget("hjje"), jget("je")).cast("decimal(18,2)").alias("amount"),
    F.coalesce(jget("hjse"), jget("se")).cast("decimal(18,2)").alias("tax"),
    jget("jshj").cast("decimal(18,2)").alias("total"),
    jget("bz").alias("remark"),
    F.transform(hwxx, lambda x: F.struct(
        F.coalesce(x["xh"], x["mxxh"]).alias("xh"),
        F.coalesce(x["xmmc"], x["mc"]).alias("name"),
        x["ggxh"].alias("spec"),
        x["dw"].alias("unit"),
        F.coalesce(x["fpjysl"], x["sl"]).alias("qty"),
        F.coalesce(x["fpjydj"], x["dj"]).alias("price"),
        F.coalesce(x["slv"], x["sl1"]).alias("rate"),
        x["je"].cast("decimal(18,2)").alias("amount"),
        x["se"].cast("decimal(18,2)").alias("tax"),
        F.coalesce(x["sphfwssflhbbm"], x["spbm"]).alias("tax_code"),
        x["kce"].alias("kce"),
    )).alias("items"),
    F.to_json(F.filter(
        F.array(*[F.struct(F.lit(p).alias("type"), jget(p).alias("data")) for p in EXT_PATHS]),
        lambda x: x["data"].isNotNull())).alias("ext_json"),
    F.col("source_record_id"),
    F.col("gjrq"),
    F.col("fetch_mode"),
    F.col("nsrsbh").alias("query_nsrsbh"),
    F.col("payload_hash"),
    F.col("ingest_batch_id"),
    F.current_timestamp().alias("cstg_loaded_at"),
).filter(F.col("invoice_key").isNotNull())   # 票键双缺不进 CSTG（标异常待核）

no_key = src.count() - parsed.count()
print(f"gjrq={GJRQ} 待标准化 {parsed.count()} 张；票键缺失 {no_key} 张" + ("" if no_key == 0 else " ✘ 待核"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. MERGE（一票一行，重到覆盖）

# COMMAND ----------

merge_upsert(parsed, CSTG_TBL, ["invoice_key"])

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 验证：行数、金额勾稽、样例

# COMMAND ----------

cstg = spark.table(CSTG_TBL).filter(F.col("gjrq") == GJRQ)

display(cstg.groupBy("fplx", "fppz_dm").agg(
    F.count("*").alias("invoices"),
    F.sum(F.size("items")).alias("item_rows"),
    F.sum("total").alias("sum_total")))

# 金额勾稽：amount+tax=total（不符标异常不阻断）
mismatch = cstg.filter(F.abs(F.col("amount") + F.col("tax") - F.col("total")) > 0.01)
print(f"金额勾稽不符 = {mismatch.count()}")
display(mismatch.select("invoice_key", "fplx", "amount", "tax", "total").limit(20))

# STG(READY) ↔ CSTG 行数对账（同票去重后应一致）
_k = F.when(jget("fpdm").isNotNull(),
            F.concat(jget("fpdm"), F.lit("-"), jget("fphm"))).otherwise(jget("fphm"))
stg_keys = src.select(_k.alias("k")).filter(F.col("k").isNotNull()).distinct().count()
cstg_cnt = cstg.count()
print(f"STG 去重票数={stg_keys}  CSTG 行数={cstg_cnt}" + ("  ✔" if stg_keys == cstg_cnt else "  ✘"))

display(cstg.select("invoice_key", "fplx", "kprq", "seller_name", "total",
                    F.size("items").alias("n_items"), "ext_json").limit(10))

# 自动链守门：数据已 MERGE 落地，校验不符 raise 亮红灯叫人工（重跑幂等）
if stg_keys != cstg_cnt:
    raise RuntimeError(f"gjrq={GJRQ} STG↔CSTG 对账不符: stg_keys={stg_keys} cstg={cstg_cnt}")
if no_key > 0:
    raise RuntimeError(f"gjrq={GJRQ} 票键双缺 {no_key} 张未入 CSTG，待人工核源数据")
