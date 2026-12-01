# Databricks notebook source
# MAGIC %md
# MAGIC # 要素规则 7~10 适用性与字段取证（只读）

# COMMAND ----------

from pyspark.sql import functions as F

ext = spark.table("cdp_dev.dwd.iih_invoice_ext").filter("is_selected = true")
item = spark.table("cdp_dev.dwd.iih_invoice_item").filter("is_selected = true")
header = spark.table("cdp_dev.dwd.iih_invoice_header")
mapping = spark.table("cdp_dev.cstg.dgvat_tax_classification_code_mapping").filter("is_deleted = 0")
FAMILIES = ["construction_service", "freight_transport", "property_transaction_or_lease"]
FIXED = ["construction_service_location", "construction_project_name", "departure_location", "arrival_location",
    "transport_vehicle_type", "transport_vehicle_number", "transported_goods_name", "property_address",
    "vehicle_plate_number", "passage_start_date", "passage_end_date"]

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 三类要素按来源的行数、每票行数、固定列填充率

# COMMAND ----------

profile = (ext.filter(F.col("element_type").isin(FAMILIES))
    .groupBy("element_type", "source_system_code")
    .agg(F.count("*").alias("rows"), F.countDistinct("invoice_id").alias("invoices"),
        *[F.sum(F.col(name).isNotNull().cast("int")).alias(name) for name in FIXED],
        F.sum((F.size("other_attributes") > 0).cast("int")).alias("rows_with_other_attrs")))
display(profile.withColumn("rows_per_invoice", F.round(F.col("rows") / F.col("invoices"), 2)).orderBy("element_type", "source_system_code"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 没有固定列的原始属性键（other_attributes）：地址等是否躲在这里

# COMMAND ----------

keys = (ext.filter(F.col("element_type").isin(FAMILIES))
    .select("invoice_id", "element_type", "source_system_code", F.explode("other_attributes").alias("attr_key", "attr_value")))
display(keys.groupBy("element_type", "source_system_code", "attr_key")
    .agg(F.count("*").alias("rows"), F.countDistinct("invoice_id").alias("invoices"),
        F.sum((F.trim("attr_value") != "").cast("int")).alias("non_empty"), F.first("attr_value").alias("sample"))
    .orderBy("element_type", F.desc("rows")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 来源票样本：同一张票的要素行长什么样（每类来源各5张）

# COMMAND ----------

for element_type in FAMILIES:
    sample_ids = [row[0] for row in ext.filter(F.col("element_type") == element_type).select("invoice_id").distinct().limit(5).collect()]
    print(element_type)
    display(ext.filter(F.col("invoice_id").isin(sample_ids) & (F.col("element_type") == element_type))
        .select("invoice_id", "source_system_code", "element_position", "source_group_position", "source_record_path",
            *FIXED, "other_attributes", "unmapped_attribute_count").orderBy("invoice_id", "element_position"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 适用性证据：税收分类名称像建筑/货运/不动产的发票，有没有对应要素组

# COMMAND ----------

categories = (mapping.select(F.col("merged_tax_category_code").alias("code"), "product_service_category_short").distinct()
    .withColumn("family", F.when(F.col("product_service_category_short").like("%建筑%"), "construction_service")
        .when(F.col("product_service_category_short").like("%货物运输%") | F.col("product_service_category_short").like("%运输服务%"), "freight_transport")
        .when(F.col("product_service_category_short").like("%不动产%"), "property_transaction_or_lease"))
    .filter("family IS NOT NULL"))
display(categories.groupBy("family", "product_service_category_short").count().orderBy("family"))

ext_flags = ext.filter(F.col("element_type").isin(FAMILIES)).select("invoice_id", F.col("element_type").alias("family")).distinct().withColumn("has_group", F.lit(1))
by_items = (item.select("invoice_id", F.col("tax_classification_code").alias("code")).distinct()
    .join(categories, "code").select("invoice_id", "family", "product_service_category_short").distinct()
    .join(ext_flags, ["invoice_id", "family"], "left"))
display(by_items.groupBy("family", "product_service_category_short")
    .agg(F.countDistinct("invoice_id").alias("invoices"), F.sum(F.coalesce("has_group", F.lit(0))).alias("with_group"))
    .withColumn("without_group", F.col("invoices") - F.col("with_group")).orderBy("family", F.desc("invoices")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 新增 ERROR 样本：品名去前缀后为空（规则4）与无效编码（规则5）

# COMMAND ----------

stripped = F.regexp_replace(F.col("item_name"), r"^\*[^*]*\*", "")
display(item.filter(F.trim(stripped) == "").select("invoice_id", "item_name", "unit_of_measure", "tax_classification_code", "source_system_code").limit(30))
display(item.filter(F.col("tax_classification_code").isNotNull() & ~F.col("tax_classification_code").rlike(r"^[1-6][0-9]{18}$"))
    .select("invoice_id", "item_name", "unit_of_measure", "tax_classification_code", "source_system_code").limit(30))
