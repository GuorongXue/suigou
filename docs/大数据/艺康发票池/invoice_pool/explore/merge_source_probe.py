# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 三来源 CSTG 合并前联合探针（只读）
# MAGIC
# MAGIC 环境由 Constants 决定，无 widgets。先完成三来源本轮写入，再整本运行。
# MAGIC 固定读取各 Delta 表当前版本，不保证三表是同一业务批次或原子快照。
# MAGIC 仅统计，不调用接口、不写表、不输出票面、税号、备注、属性或证件明文。
# MAGIC 交集按有效候选票键计数，不代表验真；同源按键聚合后再比较，避免多对多扩行。
# MAGIC 基本查询入参具备不代表接口一定可查，仍可能需要金额、校验码或补正票种。
# MAGIC 乐企 CSTG 未暴露币种：金额可对比数值，但不能据此直接判定业务金额冲突。
# MAGIC 来源问题保留；下方分流是探针候选范围，不是正式复核/验真/税检/占用状态。
# MAGIC 来源时间范围不同时，交集较少不等于丢票；核对第2节来源日期范围后解释覆盖率。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import re
import unicodedata
from datetime import datetime
from delta.tables import DeltaTable
from pyspark.sql import functions as F, types as T


def normalize_candidate_key(value):
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))
    if not normalized:
        return None, None, "MISSING"
    if re.fullmatch(r"[0-9]{20}", normalized) and set(normalized) != {"0"}:
        return normalized, "NUMBER_20", "CANDIDATE"
    matched = re.fullmatch(r"([0-9]{10}|[0-9]{12})-([0-9]{8})", normalized)
    if matched and all(set(part) != {"0"} for part in matched.groups()):
        return normalized, "CODE_NUMBER", "CANDIDATE"
    return None, None, "UNSUPPORTED_OR_INVALID"


def probe_text(column):
    text = F.upper(F.trim(column.cast("string")))
    return F.when((F.length(text) > 0) & ~text.isin("UNKNOWN", "NULL", "NONE", "N/A"), text)


AS_OF_DATE = datetime.strptime(get_beijing_time(), "%Y%m%d").date()
COMPARE_FIELDS = ["buyer_tax_id", "seller_tax_id", "invoice_date", "type_code", "amount", "tax", "total"]
AMOUNT_FIELDS = {"amount", "tax", "total"}
DIGITAL_TYPES = {"51", "61", "81", "82", "83", "84", "85", "86", "87", "88"}
TRADITIONAL_TYPES = {"01", "02", "03", "04", "08", "10", "11", "14", "15"}
SOURCE_SPECS = {
    "LEQI": (CSTG_LEQI_TBL, {
        "source_id": "invoice_key", "raw_key": "invoice_key", "buyer_tax_id": "buyer_nsrsbh",
        "seller_tax_id": "seller_nsrsbh", "invoice_date": "kprq", "type_code": "fplx",
        "amount": "amount", "tax": "tax", "total": "total",
    }),
    "EXCEL": (CSTG_EXCEL_TBL, {
        "source_id": "source_record_id", "raw_key": "invoice_key", "buyer_tax_id": "buyer_nsrsbh",
        "seller_tax_id": "seller_nsrsbh", "invoice_date": "kprq", "type_code": "fppz_dm",
        "amount": "amount", "tax": "tax", "total": "total", "currency": "source_header.currency",
        "category": "source_header.invoice_category",
    }),
    "TE": (CSTG_TE_TBL, {
        "source_id": "source_record_id", "raw_key": "invoice_key", "buyer_tax_id": "buyer_tax_id",
        "seller_tax_id": "seller_tax_id", "invoice_date": "invoice_date", "type_code": "fplx",
        "amount": "amount_excluding_tax", "tax": "tax_amount", "total": "total_amount",
        "currency": "currency_std", "category": "invoice_category_std",
    }),
}

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 当前表版本、实际结构与统一比较列
# MAGIC 历史 v1/v2 均可只读比较；实际版本/列数在这里展示，不把旧写入回执当新结构确认。

# COMMAND ----------

frames = []
snapshots = []
schema_rows = []
for source, (short_name, mapping) in SOURCE_SPECS.items():
    table_name = f"{CDP_CAT}.{CSTG_DB}.{short_name}"
    version = DeltaTable.forName(spark, table_name).history(1).select("version").first()["version"]
    frame = spark.read.option("versionAsOf", version).table(table_name)
    for field in frame.schema.fields:
        schema_rows.append((source, field.name, field.dataType.simpleString()))
    for path in [*mapping.values(), "items", "cstg_loaded_at"]:
        field_type = frame.schema
        for part in path.split("."):
            if not isinstance(field_type, T.StructType) or part not in field_type.fieldNames():
                raise ValueError(f"{source} 缺少联合探针需要的字段 {path}，停止检查，不猜字段")
            field_type = field_type[part].dataType
    if not isinstance(frame.schema["items"].dataType, T.ArrayType):
        raise ValueError(f"{source} items 不是数组，停止检查")
    for name in ["amount", "tax", "tax_code"]:
        item_type = frame.schema["items"].dataType.elementType
        if not isinstance(item_type, T.StructType) or name not in item_type.fieldNames():
            raise ValueError(f"{source} 商品缺少 {name}，停止检查")
    for name in ["source_id", "raw_key", "buyer_tax_id", "seller_tax_id", "type_code"]:
        if not isinstance(frame.schema[mapping[name]].dataType, T.StringType):
            raise ValueError(f"{source} {mapping[name]} 必须是字符串，避免长号码或前导零失真")
    for name in AMOUNT_FIELDS:
        if not isinstance(frame.schema[mapping[name]].dataType, T.DecimalType):
            raise ValueError(f"{source} {mapping[name]} 金额类型不是Decimal，停止检查")
    issues = F.col("quality_issues") if "quality_issues" in frame.columns else F.array().cast("array<string>")
    currency = probe_text(F.col(mapping["currency"])) if "currency" in mapping else F.lit(None).cast("string")
    currency = F.when(currency.isin("CNY", "RMB", "人民币", "人民币元", "CHINA, YUAN RENMINBI", "中国，人民币元"), "CNY").otherwise(currency)
    currency = F.when(currency.isin("CNY", "USD", "EUR", "HKD"), currency)
    category = probe_text(F.col(mapping["category"])) if "category" in mapping else F.lit(None).cast("string")
    type_code = probe_text(F.col(mapping["type_code"]))
    type_code = F.when(type_code.isin(*sorted(DIGITAL_TYPES | TRADITIONAL_TYPES)), type_code)
    raw_date = F.to_date(F.col(mapping["invoice_date"]))
    valid_date = raw_date.isNotNull() & (raw_date > F.lit("1900-01-01").cast("date")) & (raw_date <= F.lit(AS_OF_DATE))
    selected = frame.select(
        F.lit(source).alias("source"), F.col(mapping["source_id"]).alias("source_id"),
        F.col(mapping["raw_key"]).alias("raw_key"),
        *[probe_text(F.col(mapping[name])).alias(name) for name in ["buyer_tax_id", "seller_tax_id"]],
        type_code.alias("type_code"),
        F.coalesce(category.isin("非增值税票据", "非增值税", "NON-VAT", "NONVAT"), F.lit(False)).alias("known_non_vat"),
        F.when(valid_date, raw_date).alias("invoice_date"),
        F.coalesce(raw_date.isNotNull() & ~valid_date, F.lit(False)).alias("invalid_invoice_date"),
        *[F.col(mapping[name]).alias(name) for name in ["amount", "tax", "total"]],
        currency.alias("currency"), issues.alias("quality_issues"),
        F.when(F.col("items").isNull(), 0).otherwise(F.size("items")).cast("long").alias("item_rows"),
        F.coalesce(F.exists("items", lambda item: item["amount"].isNull() | item["tax"].isNull()), F.lit(False)).alias("item_incomplete"),
        F.when(F.col("items").isNull(), 0).otherwise(F.size(F.filter("items", lambda item: probe_text(item["tax_code"]).isNull()))).cast("long").alias("items_without_tax_code"),
        (F.size("business_links").cast("long") if "business_links" in frame.columns else F.lit(None).cast("long")).alias("match_rows"),
        (F.size("business_attributes").cast("long") if "business_attributes" in frame.columns else F.lit(None).cast("long")).alias("attribute_rows"),
        (F.col("normalization_version") if "normalization_version" in frame.columns else F.lit("NOT_EXPOSED")).alias("normalization_version"),
        F.col("cstg_loaded_at"),
    ).withColumn("key_info", F.udf(normalize_candidate_key, "candidate_key STRING, key_kind STRING, key_status STRING")("raw_key"))
    selected = selected.select("*", "key_info.*").drop("key_info")
    selected = (selected.withColumn("candidate_key", F.when(~F.col("known_non_vat"), F.col("candidate_key")))
        .withColumn("key_status", F.when(F.col("known_non_vat"), "NON_VAT_NO_SHARED_KEY").otherwise(F.col("key_status"))))
    frames.append(selected)
    snapshots.append((source, table_name, int(version), len(frame.columns), mapping["source_id"]))

display(spark.createDataFrame(snapshots, "source STRING, table_name STRING, delta_version LONG, column_count INT, identity_field STRING"))
display(spark.createDataFrame(schema_rows, "source STRING, field STRING, data_type STRING").orderBy("source", "field"))
combined = frames[0].unionByName(frames[1]).unionByName(frames[2]).persist()
cached_frames = [combined]

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 来源基线、候选键交集、同源变体与跨源差异
# MAGIC DIFFERENT是比较结果，仍需结合来源和票据身份；金额币种未暴露时仅报告数值差异。
# MAGIC MIN仅作单值组的比较值；组内有多个非空值时先报WITHIN_SOURCE_VARIANTS，不选择赢家。

# COMMAND ----------

try:
    source_metrics_df = combined.groupBy("source").agg(
        F.count("*").alias("reference_rows"), F.countDistinct("source_id").alias("source_ids"),
        F.count(F.when(F.trim("source_id").isNull() | (F.trim("source_id") == ""), 1)).alias("invalid_source_ids"),
        F.countDistinct("candidate_key").alias("candidate_keys"),
        F.count(F.when(F.col("key_status") == "MISSING", 1)).alias("missing_key_rows"),
        F.count(F.when(F.col("key_status") == "UNSUPPORTED_OR_INVALID", 1)).alias("unsupported_key_rows"),
        F.count(F.when(F.col("known_non_vat"), 1)).alias("known_non_vat_rows"),
        F.count(F.when((F.col("candidate_key").isNotNull()) & (F.col("candidate_key") != F.col("raw_key")), 1)).alias("key_format_changed_rows"),
        F.min("invoice_date").alias("min_invoice_date"), F.max("invoice_date").alias("max_invoice_date"),
        F.count(F.when(F.col("invalid_invoice_date"), 1)).alias("invalid_invoice_date_rows"),
        F.countDistinct("buyer_tax_id").alias("buyer_tax_ids"),
        F.sum("item_rows").alias("item_rows"), F.count(F.when(F.col("item_rows") == 0, 1)).alias("references_without_items"),
        F.count(F.when(F.col("item_incomplete"), 1)).alias("references_with_incomplete_items"),
        F.sum("items_without_tax_code").alias("items_without_tax_code"),
        F.sum("match_rows").alias("match_rows"), F.sum("attribute_rows").alias("attribute_rows"),
        F.min("cstg_loaded_at").alias("min_loaded_at"), F.max("cstg_loaded_at").alias("max_loaded_at"),
        *[F.count(F.when(F.col(name).isNull(), 1)).alias(f"{name}_missing_rows") for name in COMPARE_FIELDS + ["currency"]],
    )
    source_metrics = source_metrics_df.collect()
    display(source_metrics_df)
    if any(row["reference_rows"] != row["source_ids"] or row["invalid_source_ids"] for row in source_metrics):
        raise ValueError("来源身份为空或重复；不可按票键删引用，停止联合检查")
    if any(row["reference_rows"] == 0 for row in source_metrics):
        raise ValueError("至少一个来源当前为空，停止三来源交集检查，先确认加载范围")
    display(combined.groupBy("source", "normalization_version", "currency", "type_code").count().orderBy("source", F.desc("count")))
    display(combined.select("source", F.explode("quality_issues").alias("quality_issue"))
        .groupBy("source", "quality_issue").count().orderBy("source", "quality_issue"))

    grouped = combined.filter(F.col("candidate_key").isNotNull()).groupBy("source", "candidate_key").agg(
        F.count("*").alias("references"),
        *[expression for name in COMPARE_FIELDS + ["currency"] for expression in [
            F.countDistinct(name).alias(f"{name}_variants"), F.min(name).alias(f"{name}_value")]],
    ).persist()
    cached_frames.append(grouped)
    display(grouped.groupBy("source").agg(
        F.count("*").alias("candidate_keys"), F.count(F.when(F.col("references") > 1, 1)).alias("repeated_key_groups"),
        F.sum(F.when(F.col("references") > 1, F.col("references")).otherwise(0)).alias("repeated_references"),
        *[F.count(F.when(F.col(f"{name}_variants") > 1, 1)).alias(f"{name}_variant_groups") for name in COMPARE_FIELDS + ["currency"]],
    ))
    membership = grouped.groupBy("candidate_key").agg(
        *[F.max(F.when(F.col("source") == source, 1).otherwise(0)).alias(source) for source in SOURCE_SPECS]
    ).persist()
    cached_frames.append(membership)
    membership = membership.withColumn("source_set", F.concat_ws("+", *[
        F.when(F.col(source) == 1, F.lit(source)) for source in SOURCE_SPECS]))
    display(membership.groupBy("source_set").agg(F.count("*").alias("candidate_keys")).orderBy("source_set"))

    pair_summaries = []
    difference_frames = []
    for left_source, right_source in [("LEQI", "EXCEL"), ("LEQI", "TE"), ("EXCEL", "TE")]:
        left = grouped.filter(F.col("source") == left_source).alias("left")
        right = grouped.filter(F.col("source") == right_source).alias("right")
        pairs = left.join(right, "candidate_key", "inner")
        pair_summaries.append(pairs.agg(F.lit(f"{left_source}/{right_source}").alias("pair"),
            F.count("*").alias("shared_candidate_keys"), F.sum("left.references").alias("left_references"),
            F.sum("right.references").alias("right_references")))
        comparisons = []
        for name in COMPARE_FIELDS:
            left_value, right_value = F.col(f"left.{name}_value"), F.col(f"right.{name}_value")
            status = (F.when((F.col(f"left.{name}_variants") > 1) | (F.col(f"right.{name}_variants") > 1), "WITHIN_SOURCE_VARIANTS")
                .when(left_value.isNull() & right_value.isNull(), "BOTH_MISSING")
                .when(left_value.isNull(), "LEFT_MISSING").when(right_value.isNull(), "RIGHT_MISSING"))
            if name in AMOUNT_FIELDS:
                difference = F.abs(left_value - right_value) > F.lit(0.01)
                currency_unknown = ((F.col("left.currency_variants") != 1) | (F.col("right.currency_variants") != 1))
                status = (status.when(currency_unknown & difference, "CURRENCY_UNCONFIRMED_DIFFERENT_NUMBER")
                    .when(currency_unknown, "CURRENCY_UNCONFIRMED_SAME_NUMBER")
                    .when(F.col("left.currency_value") != F.col("right.currency_value"), "DIFFERENT_CURRENCY")
                    .when(difference, "DIFFERENT").otherwise("SAME"))
            else:
                status = status.when(left_value != right_value, "DIFFERENT").otherwise("SAME")
            comparisons.append(F.struct(F.lit(name).alias("field"), status.alias("comparison")))
        difference_frames.append(pairs.select(F.lit(f"{left_source}/{right_source}").alias("pair"),
            F.explode(F.array(*comparisons)).alias("comparison")).select("pair", "comparison.*"))
    display(pair_summaries[0].unionByName(pair_summaries[1]).unionByName(pair_summaries[2]))
    display(difference_frames[0].unionByName(difference_frames[1]).unionByName(difference_frames[2])
        .groupBy("pair", "field", "comparison").agg(F.count("*").alias("candidate_keys")).orderBy("pair", "field", "comparison"))

    print("3. 乐企候选覆盖与基本查询入参分流：按单条引用判断，不拼凑其他引用的输入。")
    org_table = f"{CDP_CAT}.{STG_DB}.{ORG_REF_TBL}"
    org_version = DeltaTable.forName(spark, org_table).history(1).select("version").first()["version"]
    orgs = spark.read.option("versionAsOf", org_version).table(org_table)
    eligible_orgs = orgs.groupBy(probe_text(F.col("nsrsbh")).alias("buyer_tax_id")).agg(
        F.count("*").alias("org_rows"), F.count(probe_text(F.col("sydwptbh"))).alias("platform_rows"))
    eligible_orgs = eligible_orgs.filter((F.col("org_rows") == 1) & (F.col("platform_rows") == 1)).select(
        "buyer_tax_id", F.lit(True).alias("query_org_ready"))
    leqi_values = grouped.filter(F.col("source") == "LEQI").select("candidate_key", *[
        F.col(f"{name}_variants").alias(f"leqi_{name}_variants") for name in COMPARE_FIELDS])
    routed = (combined.join(membership.select("candidate_key", "LEQI", "EXCEL", "TE"), "candidate_key", "left")
        .join(eligible_orgs, "buyer_tax_id", "left").join(leqi_values, "candidate_key", "left"))
    date_ready = F.col("invoice_date").isNotNull() & (F.col("invoice_date") > F.lit("1900-01-01").cast("date")) & (F.col("invoice_date") <= F.lit(AS_OF_DATE))
    type_ready = ((F.col("key_kind") == "NUMBER_20") & (F.col("type_code").isNull() | F.col("type_code").isin(*sorted(DIGITAL_TYPES)))) | (
        (F.col("key_kind") == "CODE_NUMBER") & F.col("type_code").isin(*sorted(TRADITIONAL_TYPES)))
    blocked_category = F.array_contains("quality_issues", "TYPE_CATEGORY_CONFLICT") | F.array_contains("quality_issues", "CATEGORY_UNKNOWN")
    routed = routed.withColumn("query_basic_ready", F.coalesce(F.col("candidate_key").isNotNull() & ~F.col("known_non_vat") & date_ready & type_ready & F.col("query_org_ready") & ~blocked_category, F.lit(False)))
    routed = routed.withColumn("route", F.when(F.col("known_non_vat"), "NON_VAT_IDENTITY_RULE_REQUIRED")
        .when(F.col("LEQI") == 1, "HAS_LEQI_CANDIDATE")
        .when(F.col("candidate_key").isNull(), "NO_RELIABLE_CANDIDATE_KEY")
        .when(F.col("query_basic_ready"), "TARGETED_BASIC_INPUT_READY")
        .otherwise("TARGETED_INPUT_INSUFFICIENT_OR_TYPE_UNSUPPORTED"))
    route_metrics = routed.groupBy("source", "route", "query_basic_ready").agg(
        F.count("*").alias("reference_rows"), F.countDistinct("candidate_key").alias("candidate_keys"),
        F.count(F.when(F.col("EXCEL") == 1, 1)).alias("references_with_history_candidate"),
        *[F.count(F.when(F.col(name).isNull() & (F.col(f"leqi_{name}_variants") == 1), 1)).alias(f"{name}_missing_with_leqi_value") for name in COMPARE_FIELDS],
    ).persist()
    cached_frames.append(route_metrics)
    route_counts = route_metrics.collect()
    expected_counts = {row["source"]: row["reference_rows"] for row in source_metrics}
    observed_counts = {source: sum(row["reference_rows"] for row in route_counts if row["source"] == source) for source in SOURCE_SPECS}
    if expected_counts != observed_counts:
        raise ValueError("分流关联丢引用或扩行，停止解释联合检查结果")
    display(route_metrics.orderBy("source", "route", "query_basic_ready"))
    print(f"主体参照表版本: {org_version}；query_basic_ready只校验当前基本入参，金额/校验码/权限/限流/接口覆盖仍需确认。")
    print("联合只读探针完成：未写表、未调用接口。计数仅限上方Delta版本；交集和分流为候选，不是验真或可占用结论。")
finally:
    for cached in reversed(cached_frames):
        cached.unpersist()