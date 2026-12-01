# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 历史 Excel 来源交接探针（只读）
# MAGIC
# MAGIC 以真实 schema、全量统计和关联结果了解交接数据，不预判数据缺失。
# MAGIC 默认只统计 srv 消费视图；内部表仅检查可访问性与 schema，不重跑 fp 链、不写表。
# MAGIC inspect_attributes=true 时，额外只读内部特殊属性表的规模、关联和类型分布。
# MAGIC 不展示原始记录、姓名、税号、联系方式、备注、源路径或属性值。
# MAGIC 汇总是当前读取结果，不代表业务签收、合规认证或历史期初数据完整性结论。

# COMMAND ----------

dbutils.widgets.text("source_catalog", "cdp_dev")
dbutils.widgets.text("sample_limit", "50")
dbutils.widgets.text("inspect_attributes", "false")

# COMMAND ----------

import re
from pyspark.sql import functions as F, types as T

SOURCE_CATALOG = dbutils.widgets.get("source_catalog").strip()
SAMPLE_LIMIT = int(dbutils.widgets.get("sample_limit"))
INSPECT_ATTRIBUTES = dbutils.widgets.get("inspect_attributes").strip().lower()
if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", SOURCE_CATALOG):
    raise ValueError("source_catalog 请填写一个 catalog 名称")
if not 1 <= SAMPLE_LIMIT <= 500:
    raise ValueError("sample_limit 请填写 1 至 500")
if INSPECT_ATTRIBUTES not in ("true", "false"):
    raise ValueError("inspect_attributes 请填写 true 或 false")

object_specs = [
    ("header", "srv.vw_invoice_query", "SERVING"),
    ("line", "srv.vw_invoice_line_query", "SERVING"),
    ("conflict", "srv.vw_invoice_business_key_conflict", "SERVING"),
    ("identity_metadata", "cstg.invoice_identity", "METADATA_ONLY"),
    ("header_metadata", "cstg.invoice_header", "METADATA_ONLY"),
    ("line_metadata", "cstg.invoice_line", "METADATA_ONLY"),
    ("attribute", "cstg.invoice_business_attribute", "OPTIONAL_ATTRIBUTE"),
    ("observation_metadata", "cstg.invoice_source_observation", "METADATA_ONLY"),
    ("stage_metadata", "stg.stg_invoice_safe_raw", "METADATA_ONLY"),
]


def field_catalog(schema, prefix=""):
    records = []
    for field in schema.fields:
        field_path = f"{prefix}.{field.name}" if prefix else field.name
        records.append((field_path, field.dataType.simpleString(), str(field.nullable)))
        if isinstance(field.dataType, T.StructType):
            records.extend(field_catalog(field.dataType, field_path))
        elif isinstance(field.dataType, T.ArrayType) and isinstance(field.dataType.elementType, T.StructType):
            records.extend(field_catalog(field.dataType.elementType, f"{field_path}[]"))
    return records


def error_class(error):
    getter = getattr(error, "getErrorClass", None)
    return (getter() if callable(getter) else None) or type(error).__name__


source_frames = {}
object_status_rows = []
field_catalog_rows = []
for role, short_name, scope in object_specs:
    full_name = f"{SOURCE_CATALOG}.{short_name}"
    try:
        source_df = spark.table(full_name)
        schema = source_df.schema
        source_frames[role] = source_df
        object_status_rows.append((role, full_name, scope, "SCHEMA_READABLE", ""))
        field_catalog_rows.extend((full_name, *record) for record in field_catalog(schema))
    except Exception as error:
        object_status_rows.append((role, full_name, scope, "UNAVAILABLE_TO_THIS_SESSION", error_class(error)))

object_status_df = spark.createDataFrame(
    object_status_rows, "role string, object_name string, scope string, status string, error_class string")
field_catalog_df = spark.createDataFrame(
    field_catalog_rows, "object_name string, field_path string, data_type string, nullable string")
display(object_status_df)
display(field_catalog_df.orderBy("object_name", "field_path"))
print("不可访问只说明本会话未能读取：请结合 error_class 区分名称、权限或其他问题，不据此判数据缺失。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 消费视图规模与字段覆盖
# MAGIC null 和空白分别计数；不展示字段值。sample_limit 不限制全量统计。

# COMMAND ----------

profile_rows = []
row_count_rows = []
stat_errors = []
for role in ("header", "line", "conflict"):
    if role not in source_frames:
        continue
    source_df = source_frames[role]
    expressions = [F.count("*").alias("row_count")]
    for field_index, field in enumerate(source_df.schema.fields):
        escaped_name = f"`{field.name.replace('`', '``')}`"
        column = F.col(escaped_name)
        expressions.append(F.count(F.when(column.isNull(), 1)).alias(f"null_{field_index}"))
        if isinstance(field.dataType, T.StringType):
            expressions.append(F.count(F.when(F.trim(column) == "", 1)).alias(f"blank_{field_index}"))
    try:
        stats = source_df.agg(*expressions).first().asDict()
        row_count_rows.append((role, stats["row_count"]))
        for field_index, field in enumerate(source_df.schema.fields):
            profile_rows.append((role, field.name, stats["row_count"],
                                 stats[f"null_{field_index}"], stats.get(f"blank_{field_index}")))
    except Exception as error:
        stat_errors.append((role, "FIELD_PROFILE", error_class(error)))

row_counts_df = spark.createDataFrame(row_count_rows, "role string, rows long")
field_profile_df = spark.createDataFrame(
    profile_rows, "role string, field_name string, rows long, null_count long, blank_count long")
display(row_counts_df)
display(field_profile_df.orderBy("role", "field_name"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 身份键与票头／明细关联
# MAGIC 仅按已交接的 invoice_identity_id 检查。不重新生成键，不按票号强行去重。
# MAGIC 关联计数区分空键、孤儿明细与没有明细的票头，不给出业务失败判定。

# COMMAND ----------

relation_rows = []
IDENTITY_KEY = "invoice_identity_id"
for role in ("header", "line", "conflict"):
    if role not in source_frames:
        continue
    source_df = source_frames[role]
    if IDENTITY_KEY not in source_df.columns:
        relation_rows.append((role, "identity_column_exposed", 0))
        continue
    try:
        relation_rows.append((role, "null_identity_rows",
                              source_df.filter(F.col(IDENTITY_KEY).isNull()).count()))
        identity_counts = (source_df.filter(F.col(IDENTITY_KEY).isNotNull())
                           .groupBy(IDENTITY_KEY).count())
        relation_rows.append((role, "distinct_nonnull_identities", identity_counts.count()))
        relation_rows.append((role, "identities_with_multiple_rows",
                              identity_counts.filter(F.col("count") > 1).count()))
    except Exception as error:
        stat_errors.append((role, "IDENTITY_PROFILE", error_class(error)))

header_df = source_frames.get("header")
line_df = source_frames.get("line")
if (header_df is not None and line_df is not None and
        IDENTITY_KEY in header_df.columns and IDENTITY_KEY in line_df.columns):
    try:
        header_keys = header_df.select(IDENTITY_KEY).filter(F.col(IDENTITY_KEY).isNotNull()).distinct()
        line_keys = line_df.select(IDENTITY_KEY).filter(F.col(IDENTITY_KEY).isNotNull()).distinct()
        relation_rows.extend([
            ("header", "header_rows_without_line", header_df.join(line_keys, IDENTITY_KEY, "left_anti").count()),
            ("line", "nonnull_line_rows_without_header",
             line_df.filter(F.col(IDENTITY_KEY).isNotNull()).join(header_keys, IDENTITY_KEY, "left_anti").count()),
        ])
    except Exception as error:
        stat_errors.append(("header_line", "RELATION_PROFILE", error_class(error)))

relation_metrics_df = spark.createDataFrame(relation_rows, "role string, metric string, value long")
display(relation_metrics_df)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 金额列、原生类型与单列汇总
# MAGIC 只展示已存在字段的原生汇总，不将明细合计替代票头，也不预设 amount 是否含税。
# MAGIC 非数值类型只记录类型，避免隐式转换制造金额结果。

# COMMAND ----------

money_rows = []
for role, candidates in (
    ("header", ("total_amount", "tax_amount_total", "amount", "tax", "total")),
    ("line", ("amount", "tax_amount", "total_amount", "tax", "total")),
):
    if role not in source_frames:
        continue
    source_df = source_frames[role]
    for field in source_df.schema.fields:
        if field.name not in candidates:
            continue
        if not isinstance(field.dataType, T.NumericType):
            money_rows.append((role, field.name, field.dataType.simpleString(), "NOT_NUMERIC", None))
            continue
        try:
            amount_sum = source_df.agg(F.sum(F.col(field.name)).alias("value")).first()["value"]
            money_rows.append((role, field.name, field.dataType.simpleString(), "NATIVE_SUM",
                               None if amount_sum is None else str(amount_sum)))
        except Exception as error:
            stat_errors.append((role, f"SUM_{field.name}", error_class(error)))

amount_profile_df = spark.createDataFrame(
    money_rows, "role string, field_name string, data_type string, status string, sum_value string")
display(amount_profile_df)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 已存在的结构／状态字段分布与属性入口
# MAGIC 只统计明确列出的状态及类型字段。不读取属性值或自由文本样例。
# MAGIC srv 属性相关对象仅列目录，不自动选择一个视图作为业务契约。

# COMMAND ----------

for role in ("header", "line"):
    if role not in source_frames:
        continue
    source_df = source_frames[role]
    for column in ("historical_line_source_status", "total_amount_source", "amount_parity_ok",
                   "invoice_type", "invoice_type_code", "company_code", "tax_rate", "tax_rate_raw"):
        if column in source_df.columns:
            try:
                print(f"实际字段分布：{role}.{column}")
                display(source_df.groupBy(column).count().orderBy(F.desc("count")).limit(SAMPLE_LIMIT))
            except Exception as error:
                stat_errors.append((role, f"DISTRIBUTION_{column}", error_class(error)))

try:
    attribute_objects = [
        (table.name, str(table.isTemporary))
        for table in spark.catalog.listTables(f"{SOURCE_CATALOG}.srv")
        if "invoice" in table.name.lower() and
        ("attribute" in table.name.lower() or "business" in table.name.lower())
    ]
    display(spark.createDataFrame(attribute_objects, "object_name string, is_temporary string"))
except Exception as error:
    stat_errors.append(("srv_directory", "ATTRIBUTE_OBJECT_DISCOVERY", error_class(error)))

if INSPECT_ATTRIBUTES == "true" and "attribute" in source_frames:
    attribute_df = source_frames["attribute"]
    try:
        display(attribute_df.agg(F.count("*").alias("attribute_rows")))
        if header_df is not None and IDENTITY_KEY in attribute_df.columns and IDENTITY_KEY in header_df.columns:
            header_keys = header_df.select(IDENTITY_KEY).filter(F.col(IDENTITY_KEY).isNotNull()).distinct()
            display(attribute_df.agg(
                F.count(F.when(F.col(IDENTITY_KEY).isNull(), 1)).alias("null_identity_rows")))
            display(attribute_df.filter(F.col(IDENTITY_KEY).isNotNull())
                    .join(header_keys, IDENTITY_KEY, "left_anti")
                    .agg(F.count("*").alias("nonnull_attribute_rows_without_serving_header")))
        for column in ("attribute_type", "attribute_name", "attribute_code", "business_type", "sheet_family"):
            if column in attribute_df.columns:
                print(f"属性类型分布：{column}（不展示 attribute_value）")
                display(attribute_df.groupBy(column).count().orderBy(F.desc("count")).limit(SAMPLE_LIMIT))
    except Exception as error:
        stat_errors.append(("attribute", "OPTIONAL_ATTRIBUTE_PROFILE", error_class(error)))
else:
    print("内部属性数据统计未启用；字段结构见 field_catalog_df。需要时将 inspect_attributes 改为 true。")

probe_errors_df = spark.createDataFrame(stat_errors, "role string, operation string, error_class string")
display(probe_errors_df)
print("只读探测结束。字段未暴露、对象不可访问、空值与关联差异均为观察结果，不等于源数据缺失。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. DWD 未映射要素的 Excel 属性普查（可单独执行）
# MAGIC 仅回查 ELEMENT_MAPPING_REQUIRED 票的 Excel 来源引用；不调用接口、不改表、不展示属性值或身份号码。
# MAGIC 统计全部匹配记录，输出按属性组与名称聚合；同票多属性的票数不可相加。

# COMMAND ----------

import re
from delta.tables import DeltaTable
from pyspark.sql import functions as F, types as T

dbutils.widgets.text("source_catalog", "cdp_dev")
dbutils.widgets.text("sample_limit", "50")
CENSUS_CATALOG = dbutils.widgets.get("source_catalog").strip()
CENSUS_LIMIT = int(dbutils.widgets.get("sample_limit"))
if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", CENSUS_CATALOG):
    raise ValueError("source_catalog 请填写一个 catalog 名称")
if not 1 <= CENSUS_LIMIT <= 500:
    raise ValueError("sample_limit 请填写 1 至 500，仅限制展示行数，不限制统计范围")

census_tables = {
    "header": f"{CENSUS_CATALOG}.dwd.iih_invoice_header",
    "excel": f"{CENSUS_CATALOG}.cstg.excel_invoice_detail",
}
census_frames = {}
for role, table_name in census_tables.items():
    version = int(DeltaTable.forName(spark, table_name).history(1).select("version").first()["version"])
    census_frames[role] = spark.read.option("versionAsOf", version).table(table_name)
    print(f"只读普查快照：{role} {table_name} version={version}")

problem_headers = census_frames["header"].filter(
    F.array_contains("review_reasons", "ELEMENT_MAPPING_REQUIRED"))
problem_references = problem_headers.select(
    "invoice_id", F.explode("source_references").alias("reference"))
display(problem_references.groupBy("reference.source_system_code").agg(
    F.count("*").alias("source_reference_count"),
    F.countDistinct("invoice_id").alias("invoice_count")))

excel_references = problem_references.filter(
    F.col("reference.source_system_code") == "excel").select(
        "invoice_id", F.col("reference.source_record_id").alias("source_record_id")).distinct()
excel_elements = census_frames["excel"].select("source_record_id", "ext_json")
if excel_elements.groupBy("source_record_id").count().filter(F.col("count") > 1).limit(1).count():
    raise ValueError("Excel来源身份重复，停止，避免普查关联扩行")
display(excel_references.join(excel_elements, "source_record_id", "left_anti").agg(
    F.count("*").alias("unmatched_excel_reference_count")))

group_schema = T.ArrayType(T.StructType([
    T.StructField("type", T.StringType()), T.StructField("data", T.StringType())]))
attribute_schema = T.StructType([
    T.StructField("attribute_group", T.StringType()),
    T.StructField("attribute_name", T.StringType()),
    T.StructField("attribute_value", T.StringType()),
    T.StructField("_corrupt_record", T.StringType()),
])
parsed_elements = excel_references.join(excel_elements, "source_record_id", "inner").withColumn(
    "groups", F.from_json("ext_json", group_schema))
element_states = parsed_elements.withColumn("element_state",
    F.when(F.col("ext_json").isNull() | (F.trim("ext_json") == ""), "EMPTY_INPUT")
    .when(F.col("groups").isNull(), "UNPARSED_JSON")
    .when(F.size("groups") == 0, "EMPTY_ARRAY").otherwise("PARSED_ARRAY"))
display(element_states.groupBy("element_state").agg(
    F.count("*").alias("source_reference_count"),
    F.countDistinct("invoice_id").alias("invoice_count")))

attribute_rows = parsed_elements.select(
    "invoice_id", "source_record_id", F.explode("groups").alias("group"))
attribute_rows = attribute_rows.withColumn("attribute", F.from_json("group.data", attribute_schema))
attribute_rows = attribute_rows.select(
    "invoice_id", "source_record_id", F.col("group.type").alias("element_group"),
    "attribute.attribute_group", "attribute.attribute_name",
    F.when(F.col("attribute").isNull() | F.col("attribute._corrupt_record").isNotNull(), "UNPARSED_RECORD")
    .when(F.col("attribute.attribute_name").isNull() | (F.trim("attribute.attribute_name") == ""), "MISSING_NAME")
    .otherwise("NAMED_ATTRIBUTE").alias("record_state"),
    F.when(F.col("attribute.attribute_value").isNull(), "NULL")
    .when(F.trim("attribute.attribute_value") == "", "BLANK").otherwise("NONEMPTY").alias("value_state"))

attribute_census_df = attribute_rows.groupBy(
    "element_group", "attribute_group", "attribute_name", "record_state", "value_state").agg(
        F.count("*").alias("attribute_row_count"),
        F.countDistinct("source_record_id").alias("source_record_count"),
        F.countDistinct("invoice_id").alias("invoice_count"))
display(attribute_census_df.orderBy(F.desc("attribute_row_count"), "element_group", "attribute_name")
        .limit(CENSUS_LIMIT))
print("普查结束：输出不含属性值；sample_limit仅限制展示，attribute_census_df保留全部聚合结果。")