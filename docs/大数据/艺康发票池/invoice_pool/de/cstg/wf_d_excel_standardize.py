# Databricks notebook source
# MAGIC %md
# MAGIC # WF-D · 历史服务源 → 我方历史 CSTG
# MAGIC
# MAGIC 输入是已落库的历史票头/明细服务视图，不重新解析 Excel，不运行 fp 链。
# MAGIC 按 Constants 配置的环境全量加工后 MERGE；新表先运行 setup/create_tables，旧表增列与验收使用 explore/excel_cstg_once。
# MAGIC 结果不按业务票键删重，属性始终完整读取。
# MAGIC 属性暂直读内部 cstg.invoice_business_attribute，需具备读授权。
# MAGIC 运行前须确认历史数据已按当前口径安全放行。
# MAGIC 业务文本经我方公共方法脱敏后再聚合，税号按既定例外保留；不展示票面或属性值。
# MAGIC 请在历史源刷新完成后运行，并避免运行期间重建源表。写入不删除目标存量。
# MAGIC 本步骤不做验真、税检、跨源合并或占用初始化。

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

# MAGIC %md
# MAGIC ## 字段契约与转换函数

# COMMAND ----------

from pyspark.sql import functions as F

EXCEL_NORMALIZATION_VERSION = "srv-history-v5"

EXCEL_HEADER_DDL = """
amount_total DECIMAL(18,2), buyer_name STRING, buyer_tax_id STRING,
currency STRING, e_invoice_no STRING, e_invoice_no_norm STRING,
entity_code STRING, has_line_detail BOOLEAN, historical_line_source_status STRING,
invoice_category STRING, invoice_code STRING, invoice_code_norm STRING,
invoice_no STRING, invoice_no_norm STRING, invoice_type_code STRING,
invoice_type_name STRING, is_difference_tax BOOLEAN, is_digital BOOLEAN,
is_red BOOLEAN, is_reversed BOOLEAN, is_void BOOLEAN, issue_date DATE,
issue_datetime TIMESTAMP, line_count INT, official_status STRING,
risk_level STRING, seller_name STRING, seller_tax_id STRING,
source_system STRING, source_type STRING, tax_amount_total DECIMAL(18,2),
total_amount DECIMAL(18,2)
"""

EXCEL_LINE_DDL = """
amount DECIMAL(18,2), deduction_amount DECIMAL(18,2), discount_amount DECIMAL(18,2),
entity_code STRING, goods_name STRING, goods_name_normalized STRING,
line_no INT, line_type STRING, observation_count INT, quantity DECIMAL(20,8),
source_sheet_families STRING, spec_model STRING, special_business_type STRING,
tax_amount DECIMAL(18,2), tax_category_code STRING, tax_category_name STRING,
tax_rate_pct DECIMAL(10,4), tax_rate_raw STRING, total_amount DECIMAL(18,2),
unit STRING, unit_price DECIMAL(20,8)
"""

EXCEL_ATTRIBUTE_DDL = """
attribute_group STRING, attribute_id STRING, attribute_name STRING,
attribute_seq INT, attribute_value STRING, batch_id STRING, created_at TIMESTAMP,
entity_code STRING, source_file STRING, source_row_no INT,
source_sheet STRING, source_sheet_family STRING
"""

EXCEL_ITEM_DDL = f"""
xh STRING, name STRING, spec STRING, unit STRING, qty STRING, price STRING,
rate STRING, amount DECIMAL(18,2), tax DECIMAL(18,2), tax_code STRING, kce STRING,
source_line STRUCT<{EXCEL_LINE_DDL}>
"""

def nonblank(column):
    value = F.trim(column.cast("string"))
    return F.when(F.length(value) > 0, value)


def historical_invoice_key(e_number, code, number):
    return F.when(nonblank(e_number).isNotNull(), nonblank(e_number)).when(
        nonblank(code).isNotNull() & nonblank(number).isNotNull(),
        F.concat_ws("-", nonblank(code), nonblank(number)),
    )


def build_excel_invoices(headers, lines, attributes, conflict_ids):
    line_fields = lines.columns
    detail = lines.select(
        "invoice_identity_id",
        F.struct(
            F.col("line_no").cast("string").alias("xh"),
            F.col("goods_name").alias("name"),
            F.col("spec_model").alias("spec"),
            F.col("unit"),
            F.col("quantity").cast("string").alias("qty"),
            F.col("unit_price").cast("string").alias("price"),
            F.col("tax_rate_raw").alias("rate"),
            F.col("amount"), F.col("tax_amount").alias("tax"),
            F.col("tax_category_code").alias("tax_code"),
            F.col("deduction_amount").cast("string").alias("kce"),
            F.struct(*[
                F.col(name) for name in line_fields if name != "invoice_identity_id"
            ]).alias("source_line"),
        ).alias("item"),
        "amount", "tax_amount", "total_amount", "special_business_type",
    )
    collected_lines = detail.groupBy("invoice_identity_id").agg(
        F.sort_array(F.collect_list(F.struct(
            F.col("item.source_line.line_no").alias("line_no"),
            F.to_json("item", {"ignoreNullFields": "false"}).alias("tie_breaker"),
            F.col("item"),
        ))).alias("ordered_items"),
        F.count(F.lit(1)).alias("actual_line_count"),
        F.sum("amount").cast("decimal(28,2)").alias("line_amount_sum"),
        F.sum("tax_amount").cast("decimal(28,2)").alias("line_tax_sum"),
        F.sum("total_amount").cast("decimal(28,2)").alias("line_total_sum"),
        F.sort_array(F.collect_set(nonblank(F.col("special_business_type"))))
            .alias("special_types"),
    ).withColumn("items", F.transform("ordered_items", lambda entry: entry["item"]))

    collected_attributes = attributes.groupBy("invoice_identity_id").agg(
        F.sort_array(F.collect_list(F.struct(*[
            F.col(name) for name in attributes.columns if name != "invoice_identity_id"
        ]))).alias("business_attributes"),
    )

    keyed_headers = headers.withColumn("invoice_key", historical_invoice_key(
        F.col("e_invoice_no_norm"), F.col("invoice_code_norm"), F.col("invoice_no_norm"),
    ))
    duplicated_keys = keyed_headers.filter(F.col("invoice_key").isNotNull()).groupBy(
        "invoice_key"
    ).count().filter(F.col("count") > 1).select("invoice_key").withColumn(
        "local_key_conflict", F.lit(True)
    )
    joined = (keyed_headers.join(collected_lines, "invoice_identity_id", "left")
        .join(collected_attributes, "invoice_identity_id", "left")
        .join(conflict_ids.withColumn("source_key_conflict", F.lit(True)),
              "invoice_identity_id", "left")
        .join(duplicated_keys, "invoice_key", "left")
        .withColumn("business_attributes", F.coalesce(F.col("business_attributes"),
            F.array().cast(f"array<struct<{EXCEL_ATTRIBUTE_DDL}>>"))))

    return joined.select(
        F.col("invoice_identity_id").alias("source_record_id"), "invoice_key",
        F.coalesce(nonblank(F.col("e_invoice_no_norm")),
                   nonblank(F.col("invoice_no_norm"))).alias("invoice_no"),
        nonblank(F.col("invoice_code_norm")).alias("fpdm"),
        F.col("invoice_type_name").alias("fppz_name"),
        F.col("invoice_type_code").alias("fppz_dm"),
        F.col("source_system").alias("invoice_source"),
        F.col("official_status").alias("invoice_status"),
        F.when(F.col("is_red"), F.lit("N")).when(
            ~F.col("is_red"), F.lit("Y")).alias("is_positive"),
        "risk_level", F.col("issue_date").alias("kprq"),
        F.col("seller_tax_id").alias("seller_nsrsbh"), "seller_name",
        F.col("seller_tax_id_context"), F.col("seller_tax_id_masked"),
        F.col("buyer_tax_id").alias("buyer_nsrsbh"), "buyer_name",
        F.col("amount_total").alias("amount"),
        F.col("tax_amount_total").alias("tax"), F.col("total_amount").alias("total"),
        F.col("remark"),
        F.when(F.size("special_types") == 1, F.element_at("special_types", 1))
            .alias("special_biz_type"),
        F.coalesce(F.col("items"), F.array().cast(f"array<struct<{EXCEL_ITEM_DDL}>>"))
            .alias("items"),
        F.to_json(F.transform("business_attributes", lambda attribute: F.struct(
            attribute["attribute_group"].alias("type"),
            F.to_json(attribute, {"ignoreNullFields": "false"}).alias("data"),
        )), {"ignoreNullFields": "false"}).alias("ext_json"),
        "entity_code",
        F.struct(*[F.col(name) for name in headers.columns
                   if name not in {"invoice_identity_id", "remark", "seller_tax_id_context",
                                   "seller_tax_id_masked"}]).alias("source_header"),
        "business_attributes",
        F.coalesce(F.col("actual_line_count"), F.lit(0)).alias("actual_line_count"),
        "line_amount_sum", "line_tax_sum", "line_total_sum",
        F.filter(F.array(
            F.when(F.col("invoice_key").isNull(), "INVOICE_KEY_MISSING"),
            F.when(F.coalesce(F.col("source_key_conflict"), F.lit(False)) |
                   F.coalesce(F.col("local_key_conflict"), F.lit(False)),
                   "SOURCE_BUSINESS_KEY_CONFLICT"),
            F.when(F.col("items").isNull(), "SOURCE_ITEM_MISSING"),
            F.when(F.col("amount_total").isNull() | F.col("tax_amount_total").isNull(),
                   "HEADER_AMOUNT_INCOMPLETE"),
            F.when(F.abs(F.col("amount_total") + F.col("tax_amount_total") -
                         F.col("total_amount")) > F.lit(0.01), "HEADER_AMOUNT_PARITY"),
            F.when(F.abs(F.col("line_amount_sum") - F.col("amount_total")) > F.lit(0.01),
                   "LINE_HEADER_AMOUNT_DIFFERENCE"),
            F.when(F.abs(F.col("line_tax_sum") - F.col("tax_amount_total")) > F.lit(0.01),
                   "LINE_HEADER_TAX_DIFFERENCE"),
            F.when(F.abs(F.col("line_total_sum") - F.col("total_amount")) > F.lit(0.01),
                   "LINE_HEADER_TOTAL_DIFFERENCE"),
            F.when(F.col("line_count") != F.coalesce(F.col("actual_line_count"), F.lit(0)),
                   "SOURCE_LINE_COUNT_DIFFERENCE"),
        ), lambda issue: issue.isNotNull()).alias("quality_issues"),
    )

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 来源读取

# COMMAND ----------

target_table = f"{CDP_CAT}.{CSTG_DB}.{CSTG_EXCEL_TBL}"


def contract_select(frame, contract):
    return frame.select(*spark.createDataFrame([], contract).schema.fieldNames())


safe_text = F.udf(lambda value: sanitize(value, "remark")[0], "string")
mask_tax_id = F.udf(mask_personal_tax_id, "string")  # 身份证形态税号在本层统一掩码
headers = contract_select(spark.table(f"{CDP_CAT}.srv.vw_invoice_query"),
    f"invoice_identity_id STRING, {EXCEL_HEADER_DDL}, remark STRING, "
    "seller_tax_id_context STRING, seller_tax_id_masked STRING").withColumns({
        **{name: safe_text(F.col(name)) for name in ("remark", "buyer_name", "seller_name")},
        **{name: mask_tax_id(F.col(name)) for name in ("seller_tax_id", "buyer_tax_id")}})
lines = contract_select(spark.table(f"{CDP_CAT}.srv.vw_invoice_line_query"),
    f"invoice_identity_id STRING, {EXCEL_LINE_DDL}").withColumns({
        name: safe_text(F.col(name)) for name in ("goods_name", "goods_name_normalized", "spec_model")})
attributes = contract_select(spark.table(f"{CDP_CAT}.cstg.invoice_business_attribute"),
    f"invoice_identity_id STRING, {EXCEL_ATTRIBUTE_DDL}").withColumn(
        "attribute_value", safe_text(F.col("attribute_value")))
conflicts = spark.table(f"{CDP_CAT}.srv.vw_invoice_business_key_conflict")

selected_ids = headers.select("invoice_identity_id")
lines = lines.join(selected_ids, "invoice_identity_id", "left_semi")
attributes = attributes.join(selected_ids, "invoice_identity_id", "left_semi")
conflict_ids = conflicts.select(F.explode("invoice_identity_ids").alias(
    "invoice_identity_id")).distinct().join(selected_ids, "invoice_identity_id", "left_semi")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 标准化

# COMMAND ----------

excel_invoices_df = (build_excel_invoices(headers, lines, attributes, conflict_ids)
    .withColumn("attributes_loaded", F.lit(True))
    .withColumn("normalization_version", F.lit(EXCEL_NORMALIZATION_VERSION)))
# record_hash 覆盖全部标准内容（此时尚无加载时间列），内容不变的重跑不触发目标更新
hash_columns = sorted(excel_invoices_df.columns)
excel_invoices_df = (excel_invoices_df
    .withColumn("record_hash", F.sha2(F.to_json(F.struct(*[
        F.col(name) for name in hash_columns
    ]), {"ignoreNullFields": "false"}), 256))
    .withColumn("cstg_loaded_at", F.current_timestamp()))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 条件 MERGE

# COMMAND ----------

# 内容未变（record_hash 相同）的票跳过更新；只插新票不删存量
(DeltaTable.forName(spark, target_table).alias("target")
    .merge(excel_invoices_df.alias("source"),
           F.col("target.source_record_id") == F.col("source.source_record_id"))
    .whenMatchedUpdateAll(condition=~F.col("target.record_hash").eqNullSafe(
        F.col("source.record_hash")))
    .whenNotMatchedInsertAll()
    .execute())
print(f"历史 CSTG MERGE 完成: {target_table}")