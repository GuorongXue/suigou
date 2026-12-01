# Databricks notebook source
# MAGIC %md
# MAGIC # DWS v4 只读探针：规则级分布、v3→v4 同票迁移、ERROR/丢失WARN明细（不写任何表）

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import functions as F

SUMMARY = "cdp_dev.dws.iih_invoice_summary"
cur = spark.table(SUMMARY)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 采购轨逐规则结果分布（规则×状态×原因×处置）

# COMMAND ----------

detail = cur.select("invoice_id", F.explode("tax_results").alias("r")).select("invoice_id", "r.*")
display(detail.filter("track = 'purchase'")
    .groupBy("rule_no", "execution_status", "reason_code", "action").count()
    .orderBy("rule_no", "execution_status", "reason_code"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. ERROR 票明细：真正的错误原因（排除停用/范围未定）

# COMMAND ----------

PENDING = ["RULE_DISABLED_PENDING_CONFIRMATION", "ELEMENT_SCOPE_UNDETERMINED", "PROPERTY_SCOPE_UNDETERMINED",
    "ELEMENT_GROUPING_UNDETERMINED", "TAX_REFERENCE_POLICY_UNCONFIRMED"]
errors = detail.filter("track = 'purchase' AND execution_status = 'error'").filter(~F.col("reason_code").isin(PENDING))
display(errors.groupBy("rule_no", "reason_code").agg(F.count("*").alias("lines"), F.countDistinct("invoice_id").alias("invoices"))
    .orderBy(F.desc("invoices")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. v3→v4 同票迁移（取最近两次 MERGE 版本做 Delta 时间旅行）

# COMMAND ----------

merges = (DeltaTable.forName(spark, SUMMARY).history().filter("operation = 'MERGE'")
    .orderBy(F.desc("version")).select("version", "timestamp", "operationMetrics").limit(3).collect())
for row in merges:
    print(row["version"], row["timestamp"], row["operationMetrics"].get("numTargetRowsUpdated"))
current_version, previous_version = merges[0]["version"], merges[1]["version"]
print(f"当前版本 {current_version}，对比版本 {previous_version}")

previous = spark.read.option("versionAsOf", previous_version).table(SUMMARY)
paired = (previous.select("invoice_id", F.col("tax_status_purchase").alias("old_status"), F.col("tax_flag_purchase").alias("old_flag"),
        F.col("tax_results").alias("old_results"))
    .join(cur.select("invoice_id", F.col("tax_status_purchase").alias("new_status"), F.col("tax_flag_purchase").alias("new_flag"),
        F.col("tax_results").alias("new_results"), "business_elements"), "invoice_id"))
display(paired.groupBy("old_status", "old_flag", "new_status", "new_flag").count().orderBy(F.desc("count")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 丢失的 WARN：v3 当时命中哪些规则、涉及哪类业务要素

# COMMAND ----------

lost = paired.filter("old_flag = 'WARN' AND new_flag = 'UNKNOWN'")
print("丢失WARN票数：", lost.count())
old_hits = (lost.select("invoice_id", F.explode("old_results").alias("r")).select("invoice_id", "r.*")
    .filter("track = 'purchase' AND action = 'WARN'"))
display(old_hits.groupBy("rule_no", "reason_code").agg(F.countDistinct("invoice_id").alias("invoices")).orderBy(F.desc("invoices")))
display(lost.select("invoice_id", F.explode("business_elements").alias("e")).select("invoice_id", "e.*")
    .groupBy("element_type", F.col("property_address").isNull().alias("address_null"),
        F.col("vehicle_plate_number").isNotNull().alias("has_plate")).agg(F.countDistinct("invoice_id").alias("invoices"))
    .orderBy(F.desc("invoices")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. ERROR 净增：v3 非 ERROR、v4 为 ERROR 的票的原因

# COMMAND ----------

new_errors = paired.filter("new_status = 'ERROR' AND old_status != 'ERROR'")
print("新增ERROR票数：", new_errors.count())
display(new_errors.select("invoice_id", F.explode("new_results").alias("r")).select("invoice_id", "r.*")
    .filter("track = 'purchase' AND execution_status = 'error'").filter(~F.col("reason_code").isin(PENDING))
    .groupBy("rule_no", "reason_code").agg(F.countDistinct("invoice_id").alias("invoices")).orderBy(F.desc("invoices")))
