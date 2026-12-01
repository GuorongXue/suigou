# Databricks notebook source
# MAGIC %md
# MAGIC # 规则11（差额征税）与规则1（税率匹配）取证（只读）

# COMMAND ----------

from pyspark.sql import functions as F

header = spark.table("cdp_dev.dwd.iih_invoice_header")
item = spark.table("cdp_dev.dwd.iih_invoice_item").filter("is_selected = true")
mapping = spark.table("cdp_dev.cstg.dgvat_tax_classification_code_mapping").filter("is_deleted = 0")
in_scope = header.filter(F.col("source_system_code").isin("leqi", "excel"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 11-1. 差额征税线索：扣除金额、特定要素类型码、备注字样的交叉

# COMMAND ----------

deduct = (item.withColumn("deduction", F.col("deduction_amount").cast("decimal(18,2)"))
    .groupBy("invoice_id").agg(F.max((F.col("deduction") > 0).cast("int")).alias("has_deduction"),
        F.max(F.col("deduction_amount").isNotNull().cast("int")).alias("has_deduction_field")))
profile = (in_scope.join(deduct, "invoice_id", "left")
    .withColumn("remark_says", F.coalesce(F.col("remarks").contains("差额征税"), F.lit(False)))
    .withColumn("has_deduction", F.coalesce("has_deduction", F.lit(0))))
display(profile.groupBy("source_system_code", "has_deduction", "remark_says").count().orderBy("source_system_code", "has_deduction", "remark_says"))
display(profile.groupBy("source_system_code", "special_element_type_code", "has_deduction", "remark_says").count()
    .orderBy(F.desc("count")).limit(40))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 11-2. 有扣除额但备注没写差额征税的样本；备注写了差额征税但无扣除额的样本

# COMMAND ----------

display(profile.filter("has_deduction = 1 AND NOT remark_says").select("source_system_code", "invoice_type_name",
    "special_element_type_code", "remarks").limit(15))
display(profile.filter("has_deduction = 0 AND remark_says").select("source_system_code", "invoice_type_name",
    "special_element_type_code", "remarks").limit(15))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1-1. 参考表：每个编码在未删除记录里有几组不同税率、几个公司、几个版本

# COMMAND ----------

per_code = (mapping.groupBy("merged_tax_category_code")
    .agg(F.count("*").alias("rows"), F.countDistinct("vat_rate").alias("vat_variants"),
        F.countDistinct("levy_rate").alias("levy_variants"), F.countDistinct("company_code").alias("companies"),
        F.countDistinct("version").alias("versions"), F.countDistinct("effective_date").alias("effective_dates")))
display(per_code.groupBy("rows", "vat_variants", "levy_variants", "companies", "versions").count().orderBy(F.desc("count")).limit(30))
display(mapping.groupBy("vat_rate", "levy_rate").count().orderBy(F.desc("count")).limit(40))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1-2. 发票明细编码覆盖：能否在参考表找到

# COMMAND ----------

codes = mapping.select(F.col("merged_tax_category_code").alias("tax_classification_code")).distinct().withColumn("in_ref", F.lit(1))
scoped_items = item.join(in_scope.select("invoice_id"), "invoice_id")
covered = scoped_items.join(codes, "tax_classification_code", "left").withColumn("in_ref", F.coalesce("in_ref", F.lit(0)))
display(covered.groupBy("in_ref").agg(F.count("*").alias("lines"), F.countDistinct("invoice_id").alias("invoices")))
display(covered.filter("in_ref = 0").groupBy("tax_classification_code").count().orderBy(F.desc("count")).limit(30))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1-3. 票面税率原文与参考税率原文的对照（只取参考表中每编码仅一组 vat_rate 的编码）

# COMMAND ----------

single = (mapping.groupBy("merged_tax_category_code").agg(F.countDistinct("vat_rate").alias("n"), F.first("vat_rate").alias("ref_vat_rate"),
    F.first("levy_rate").alias("ref_levy_rate")).filter("n = 1")
    .withColumnRenamed("merged_tax_category_code", "tax_classification_code"))
pairs = scoped_items.join(single, "tax_classification_code").groupBy("tax_rate_expression", "ref_vat_rate", "ref_levy_rate").count()
display(pairs.orderBy(F.desc("count")).limit(60))


# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. DWS v5 结果：采购轨命中与错误的规则/原因分布（按票）

# COMMAND ----------

summary = spark.table("cdp_dev.dws.iih_invoice_summary")
flat = (summary.select("invoice_id", "items", F.explode("tax_results").alias("r"))
    .select("invoice_id", "items", F.col("r.rule_no").alias("rule_no"), F.col("r.track").alias("track"),
        F.col("r.execution_status").alias("status"), F.col("r.reason_code").alias("reason_code"),
        F.col("r.action").alias("action"), F.col("r.evidence_json").alias("evidence_json"))
    .filter("track = 'purchase'"))
display(flat.filter("status IN ('error', 'triggered')").groupBy("rule_no", "status", "reason_code", "action")
    .agg(F.countDistinct("invoice_id").alias("invoices")).orderBy("rule_no", "status", F.desc("invoices")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. 规则1 命中明细：被判不匹配的行，票面税率对参考税率

# COMMAND ----------

reference = (spark.table("cdp_dev.cstg.dgvat_tax_classification_code_mapping").filter("is_deleted = 0")
    .groupBy(F.col("merged_tax_category_code").alias("code")).agg(F.first("vat_rate").alias("ref_vat"), F.first("levy_rate").alias("ref_levy")))
hits = (flat.filter("rule_no = 1 AND status = 'triggered'")
    .withColumn("bad_codes", F.from_json("evidence_json", "codes array<string>").getField("codes"))
    .select("invoice_id", "bad_codes", F.explode("items").alias("it"))
    .filter(F.expr("array_contains(bad_codes, trim(it.tax_classification_code))")))
display(hits.join(reference, F.trim(F.col("it.tax_classification_code")) == F.col("code"), "left")
    .groupBy(F.col("it.tax_rate_expression").alias("item_rate"), "ref_vat", "ref_levy").agg(F.count("*").alias("lines"),
        F.countDistinct("invoice_id").alias("invoices")).orderBy(F.desc("lines")).limit(40))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 8. 规则1 无法核对：参考表缺编码/无税率的编码，在全表（含已删除）里的状态

# COMMAND ----------

all_rows = spark.table("cdp_dev.cstg.dgvat_tax_classification_code_mapping")
code_state = all_rows.groupBy(F.col("merged_tax_category_code").alias("code")).agg(
    F.count("*").alias("ref_rows_all"), F.sum((F.col("is_deleted") == 0).cast("int")).alias("live_rows"),
    F.max("is_summary_item_flag").alias("summary_flag"), F.max("disable_date").alias("disable_date"))
rated = (all_rows.filter("is_deleted = 0 AND (vat_rate IS NOT NULL OR levy_rate IS NOT NULL)")
    .select(F.col("merged_tax_category_code").alias("code")).distinct())
unresolved = (flat.filter("rule_no = 1 AND reason_code = 'TAX_REFERENCE_UNRESOLVED'")
    .select("invoice_id", F.explode("items").alias("it")).select("invoice_id", F.trim("it.tax_classification_code").alias("code"))
    .join(rated, "code", "left_anti"))
display(unresolved.join(code_state, "code", "left").groupBy("code", "ref_rows_all", "live_rows", "summary_flag", "disable_date")
    .agg(F.count("*").alias("lines"), F.countDistinct("invoice_id").alias("invoices")).orderBy(F.desc("lines")).limit(30))
