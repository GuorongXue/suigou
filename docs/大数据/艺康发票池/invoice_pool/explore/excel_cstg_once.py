# Databricks notebook source
# MAGIC %md
# MAGIC # 历史 CSTG 一次性 CMD
# MAGIC 第1节在新版 WF-D 之前运行，第2节在 WF-D 完成后运行；验收后可删除本文件。
# MAGIC 不重建表、不删除数据；运行期间不要刷新上游。校验只打印计数，不打印票面或税号原值。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 增列（WF-D 之前）

# COMMAND ----------

from pyspark.sql import functions as F

target_table = f"{CDP_CAT}.{CSTG_DB}.{CSTG_EXCEL_TBL}"
new_columns = {
    "seller_tax_id_context": "销方税号的来源分类；来源：srv.vw_invoice_query.seller_tax_id_context；保留原值，不作为验真结论",
    "seller_tax_id_masked": "用于查询展示的掩码销方税号；来源：srv.vw_invoice_query.seller_tax_id_masked；不用于精确关联、去重或补全真实税号",
}
target_types = dict(spark.table(target_table).dtypes)
if any(name in target_types and target_types[name] != "string" for name in new_columns):
    raise ValueError("税号分类或掩码列已有非STRING类型，请人工确认，不自动改类型")
missing_columns = [
    f"{name} STRING COMMENT '{comment}'"
    for name, comment in new_columns.items() if name not in target_types
]
if missing_columns:
    spark.sql(f"ALTER TABLE {target_table} ADD COLUMNS ({', '.join(missing_columns)})")
print("增列完成；请运行新版 WF-D，成功后再执行第2节")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 验收（WF-D 完成后）

# COMMAND ----------

from pyspark.sql import functions as F

target_table = f"{CDP_CAT}.{CSTG_DB}.{CSTG_EXCEL_TBL}"
headers = spark.table(f"{CDP_CAT}.srv.vw_invoice_query")
safe_text = F.udf(lambda value: sanitize(value, "remark")[0], "string")
selected_ids = headers.select(F.col("invoice_identity_id").alias("source_record_id"))
written = spark.table(target_table).join(selected_ids, "source_record_id", "left_semi")
source_totals = headers.agg(
    F.count(F.lit(1)).alias("rows"),
    F.countDistinct("invoice_identity_id").alias("identities"),
    F.sum(F.when(F.col("invoice_identity_id").isNull() |
                 (F.trim("invoice_identity_id") == ""), 1).otherwise(0)).alias("invalid_ids"),
    F.sum("amount_total").alias("amount"), F.sum("tax_amount_total").alias("tax"),
    F.sum("total_amount").alias("total"),
).first()
written_totals = written.agg(
    F.count(F.lit(1)).alias("rows"), F.countDistinct("source_record_id").alias("identities"),
    F.sum("amount").alias("amount"), F.sum("tax").alias("tax"), F.sum("total").alias("total"),
    F.sum(F.size("items")).alias("lines"),
    F.sum(F.size("business_attributes")).alias("attributes"),
).first()
if (source_totals["rows"] != source_totals["identities"] or source_totals["invalid_ids"]
        or written_totals["rows"] != written_totals["identities"]):
    raise ValueError("来源或目标身份键非唯一或为空")
if any(source_totals[name] != written_totals[name] for name in ("rows", "amount", "tax", "total")):
    raise ValueError("来源与本次目标范围的票数或金额不一致")
for source_table, metric in (("srv.vw_invoice_line_query", "lines"),
                             ("cstg.invoice_business_attribute", "attributes")):
    count = (spark.table(f"{CDP_CAT}.{source_table}")
        .join(headers.select("invoice_identity_id"), "invoice_identity_id", "left_semi").count())
    if (written_totals[metric] or 0) != count:
        raise ValueError(f"{metric} 集合数量不一致")

differences = (headers.alias("source").join(written.alias("target"),
    F.col("source.invoice_identity_id") == F.col("target.source_record_id"), "left")
    .where(F.col("target.source_record_id").isNull() |
        ~safe_text(F.col("source.remark")).eqNullSafe(F.col("target.remark")) |
        ~F.col("source.seller_tax_id_context").eqNullSafe(F.col("target.seller_tax_id_context")) |
        ~F.col("source.seller_tax_id_masked").eqNullSafe(F.col("target.seller_tax_id_masked")) |
        ~F.col("source.seller_tax_id").eqNullSafe(F.col("target.seller_nsrsbh")))
    .count())
if differences:
    raise ValueError(f"备注或销方税号来源映射不一致：{differences} 票")
text_values = F.concat(
    F.array("remark", "buyer_name", "seller_name", "source_header.buyer_name", "source_header.seller_name"),
    F.flatten(F.transform("items", lambda item: F.array(
        item["name"], item["spec"], item["source_line"]["goods_name"],
        item["source_line"]["goods_name_normalized"], item["source_line"]["spec_model"]))),
    F.transform("business_attributes", lambda attribute: attribute["attribute_value"]),
    F.transform(F.from_json("ext_json", "array<struct<type:string,data:string>>"),
        lambda entry: F.get_json_object(entry["data"], "$.attribute_value")),
)
has_residual = F.udf(lambda values: any(
    sanitize(value, "remark")[0] != value for value in (values or [])), "boolean")
if written.where(has_residual(text_values)).count():
    raise ValueError("业务文本或其嵌套副本仍有当前脱敏规则可识别的敏感残留")
hash_columns = sorted(name for name in written.columns if name not in {"record_hash", "cstg_loaded_at"})
expected_hash = F.sha2(F.to_json(F.struct(*[F.col(name) for name in hash_columns]),
    {"ignoreNullFields": "false"}), 256)
if written.where(~F.col("record_hash").eqNullSafe(expected_hash) |
                 ~F.col("normalization_version").eqNullSafe(F.lit("srv-history-v5"))).count():
    raise ValueError("目标内容摘要或规则版本不一致")
print(f"验收通过（srv-history-v5）：{written_totals['rows']} 票、{written_totals['lines'] or 0} 条商品、"
    f"{written_totals['attributes'] or 0} 条属性；当前规则业务文本敏感残留为0；可删除本一次性 CMD")