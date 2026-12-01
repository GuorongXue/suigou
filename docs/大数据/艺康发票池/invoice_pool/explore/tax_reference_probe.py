# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 税收分类与税率参考表探针（只读）
# MAGIC
# MAGIC 检查规模、空值、主体覆盖、编码、税率文本、重复键、版本及有效期，不写表、不调用接口。
# MAGIC tax_ref_table 使用完整三段名，不依赖当前 catalog；sample_limit 只限制样例，不限制全量统计。
# MAGIC is_deleted=0 仅作为未删除候选范围，不等于已确定适用于某张发票。
# MAGIC 不取最新版、不合并允许税率、不猜标志含义；重复键和不同税率只作为参考数据待核项。
# MAGIC 每段展示可下载；输出不包含 create_user/update_user，也不展示原始发票或调用凭据。

# COMMAND ----------

dbutils.widgets.text("tax_ref_table", "cdp_dev.cstg.dgvat_tax_classification_code_mapping")
dbutils.widgets.text("sample_limit", "50")

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import re
from pyspark.sql import functions as F

TAX_REF_TABLE = dbutils.widgets.get("tax_ref_table").strip()
SAMPLE_LIMIT = int(dbutils.widgets.get("sample_limit"))
if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", TAX_REF_TABLE):
    raise ValueError("tax_ref_table 必须是完整 catalog.schema.table 名称")
if not 1 <= SAMPLE_LIMIT <= 500:
    raise ValueError("sample_limit 请填写 1 至 500")

tax_ref_df = spark.table(TAX_REF_TABLE)
required_columns = {
    "id", "company_code", "company_taxcode", "merged_tax_category_code",
    "vat_rate", "levy_rate", "is_deleted", "is_summary_item_flag",
    "effective_date", "disable_date", "version",
}
missing_columns = sorted(required_columns - set(tax_ref_df.columns))
if missing_columns:
    raise ValueError(f"参考表缺少探针必需字段：{missing_columns}")

print(f"只读参考表：{TAX_REF_TABLE}；样例上限：{SAMPLE_LIMIT}；统计范围：全表。")
tax_ref_df.printSchema()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 全表规模、字段空值与同步批次
# MAGIC null_count 与 blank_count 分开计算；空白字符串不等同于有效字段。

# COMMAND ----------

profile_columns = [column for column in tax_ref_df.columns
                   if column not in ("create_user", "update_user")]
profile_expressions = [F.count("*").alias("row_count")]
for column in profile_columns:
    profile_expressions.extend([
        F.sum(F.when(F.col(column).isNull(), 1).otherwise(0)).alias(f"{column}__null_count"),
        F.sum(F.when(F.col(column).isNotNull() &
                     (F.trim(F.col(column).cast("string")) == ""), 1).otherwise(0))
         .alias(f"{column}__blank_count"),
    ])
display(tax_ref_df.agg(*profile_expressions))

batch_columns = [column for column in ("_biz_date", "_batch_id", "_ingested_at")
                 if column in tax_ref_df.columns]
if batch_columns:
    display(tax_ref_df.groupBy(*batch_columns).count().orderBy(F.desc("count")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 主体、标志与税率原值分布
# MAGIC 特殊标志只列实际值，不根据英文列名推导业务含义。

# COMMAND ----------

display(tax_ref_df.groupBy("company_code", "company_taxcode").agg(
    F.count("*").alias("rows"),
    F.countDistinct("merged_tax_category_code").alias("distinct_tax_codes"),
    F.countDistinct("id").alias("distinct_ids"),
).orderBy("company_code", "company_taxcode"))

for column in ("is_deleted", "is_summary_item_flag", "standard_flag",
               "additional_tax_flag", "classification_code", "special_element_type_code", "version"):
    if column in tax_ref_df.columns:
        print(f"字段原值分布：{column}")
        display(tax_ref_df.groupBy(column).count().orderBy(F.desc("count")))

rate_pairs_df = tax_ref_df.groupBy("vat_rate", "levy_rate").count().orderBy(F.desc("count"))
display(rate_pairs_df)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 编码与税率文本格式
# MAGIC 仅增加诊断列；保留原文。百分数字符形态不代表数值合法或业务允许。
# MAGIC 无百分号数字标为 BARE_NUMBER_AMBIGUOUS，不自动决定 13/0.13 的单位。

# COMMAND ----------

def rate_format(column):
    text = F.regexp_replace(F.trim(F.col(column).cast("string")), r"\s+", "")
    text = F.regexp_replace(text, "％", "%")
    percent = r"[0-9]+(?:\.[0-9]+)?%"
    return (F.when(F.col(column).isNull() | (text == ""), "EMPTY")
            .when(text.rlike(f"^{percent}$"), "SINGLE_PERCENT")
            .when(text.rlike(f"^{percent}(?:[,，、;；/|]{percent})+$"), "MULTI_PERCENT")
            .when(text.rlike(r"^[0-9]+(?:\.[0-9]+)?$"), "BARE_NUMBER_AMBIGUOUS")
            .when(text.isin("免税", "不征税", "零税率"), "SPECIAL_TEXT")
            .otherwise("UNRECOGNIZED"))


tax_probe_df = (
    tax_ref_df
    .withColumn("probe_company_taxcode", F.upper(F.trim(F.col("company_taxcode").cast("string"))))
    .withColumn("probe_tax_code", F.trim(F.col("merged_tax_category_code").cast("string")))
    .withColumn("probe_code_format",
                F.when(F.col("probe_tax_code").isNull() | (F.col("probe_tax_code") == ""), "EMPTY")
                 .when(F.col("probe_tax_code").rlike(r"^[0-9]{19}$"), "DIGITS_19")
                 .otherwise("INVALID_FORMAT"))
    .withColumn("probe_vat_format", rate_format("vat_rate"))
    .withColumn("probe_levy_format", rate_format("levy_rate"))
)
sample_columns = [column for column in (
    "id", "company_code", "company_taxcode", "merged_tax_category_code",
    "keyword", "product_service_name", "vat_rate", "levy_rate",
    "is_deleted", "is_summary_item_flag", "effective_date", "disable_date", "version",
    "_biz_date", "_batch_id", "probe_code_format", "probe_vat_format", "probe_levy_format",
) if column in tax_probe_df.columns]

display(tax_probe_df.groupBy("probe_code_format", "probe_vat_format", "probe_levy_format")
        .count().orderBy(F.desc("count")))
display(tax_probe_df.filter(
    (F.col("probe_code_format") != "DIGITS_19") |
    F.col("probe_vat_format").isin("EMPTY", "BARE_NUMBER_AMBIGUOUS", "SPECIAL_TEXT", "UNRECOGNIZED") |
    F.col("probe_levy_format").isin("EMPTY", "BARE_NUMBER_AMBIGUOUS", "SPECIAL_TEXT", "UNRECOGNIZED")
).select(*sample_columns).limit(SAMPLE_LIMIT))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 未删除候选范围与重复关联键
# MAGIC 同主体同编码多行可能来自关键词、历史版本或批次，不直接认定为错误，也不任取一条。
# MAGIC distinct_rate_pairs 按原始文本计数，不等于标准化后税率冲突数。

# COMMAND ----------

candidate_ref_df = tax_probe_df.filter(F.trim(F.col("is_deleted").cast("string")) == "0")
display(candidate_ref_df.agg(F.count("*").alias("not_deleted_rows")))
display(candidate_ref_df.filter(
    F.col("probe_company_taxcode").isNull() | (F.col("probe_company_taxcode") == "") |
    (F.col("probe_code_format") != "DIGITS_19")
).select(*sample_columns).limit(SAMPLE_LIMIT))

duplicate_keys_df = (
    candidate_ref_df.groupBy("probe_company_taxcode", "probe_tax_code")
    .agg(F.count("*").alias("rows"),
         F.countDistinct("id").alias("distinct_ids"),
         F.countDistinct("version").alias("distinct_versions"),
         F.countDistinct(F.to_json(F.struct("vat_rate", "levy_rate"))).alias("distinct_rate_pairs"))
    .filter(F.col("rows") > 1)
)
display(duplicate_keys_df.orderBy(F.desc("distinct_rate_pairs"), F.desc("rows")))
display(candidate_ref_df.join(
    duplicate_keys_df.select("probe_company_taxcode", "probe_tax_code"),
    ["probe_company_taxcode", "probe_tax_code"], "inner",
).select(*sample_columns).limit(SAMPLE_LIMIT))

id_group_columns = ["id", "version"]
id_duplicates_df = tax_probe_df.groupBy(*id_group_columns).count().filter(F.col("count") > 1)
display(id_duplicates_df.orderBy(F.desc("count")))
display(tax_probe_df.join(id_duplicates_df.select(*id_group_columns), id_group_columns, "inner")
        .select(*sample_columns).limit(SAMPLE_LIMIT))

display(candidate_ref_df.groupBy("probe_company_taxcode").agg(
    F.countDistinct("company_code").alias("company_code_count"),
    F.collect_set("company_code").alias("company_codes"),
).filter(F.col("company_code_count") > 1))
display(candidate_ref_df.groupBy("company_code").agg(
    F.countDistinct("probe_company_taxcode").alias("taxcode_count"),
    F.collect_set("probe_company_taxcode").alias("company_taxcodes"),
).filter(F.col("taxcode_count") > 1))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 有效期及完整样例
# MAGIC 日期使用 try_cast，坏日期只标记不让 ANSI 转换中断。停用日边界和历史适用规则尚未判定。

# COMMAND ----------

date_probe_df = (tax_probe_df
    .withColumn("probe_effective_date", F.expr("try_cast(effective_date AS DATE)"))
    .withColumn("probe_disable_date", F.expr("try_cast(disable_date AS DATE)"))
    .withColumn("probe_date_state",
        F.when(F.col("probe_effective_date").isNull(), "MISSING_OR_INVALID_START")
         .when(F.col("disable_date").isNotNull() & F.col("probe_disable_date").isNull(), "INVALID_END")
         .when(F.col("probe_disable_date") < F.col("probe_effective_date"), "END_BEFORE_START")
         .when(F.col("probe_effective_date") > F.current_date(), "FUTURE_START")
         .when(F.col("probe_disable_date") < F.current_date(), "END_BEFORE_TODAY")
         .otherwise("OTHER_REQUIRES_RULE")))
display(date_probe_df.groupBy("is_deleted", "probe_date_state").count().orderBy(F.desc("count")))
display(date_probe_df.agg(
    F.min("probe_effective_date").alias("min_effective_date"),
    F.max("probe_effective_date").alias("max_effective_date"),
    F.min("probe_disable_date").alias("min_disable_date"),
    F.max("probe_disable_date").alias("max_disable_date"),
))
display(date_probe_df.filter(F.col("probe_date_state") != "OTHER_REQUIRES_RULE")
        .select(*sample_columns, "probe_date_state").limit(SAMPLE_LIMIT))
display(tax_probe_df.select(*sample_columns).limit(SAMPLE_LIMIT))
print("只读普查结束：未删除候选不等于有效参考；未做发票匹配或税率合规判定，未写表。")