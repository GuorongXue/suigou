# Databricks notebook source
# MAGIC %md
# MAGIC # DWS v7 规则 1 验收（只读）
# MAGIC 使用本批次 DWS 保存的选用明细与税率参考 Delta 版本，不重算或写表。

# COMMAND ----------

from functools import reduce

from pyspark.sql import functions as F

BATCH_ID = "DWSB-20261120144343-73d1d9ad"
DWD_RUN_ID = "WFB-20261120143400-f2661039"
C03_SOURCE_ID = "e92e4f9055cb7283bf0819cf71bfdaa358baadc2f80d1937f9b48a841fb9ce8c"

summary = (spark.table("cdp_dev.dws.iih_invoice_summary")
    .filter((F.col("etl_batch_id") == BATCH_ID) & ~F.col("is_deleted")))
versions = summary.select("rule_version", "tax_reference_version").distinct().limit(2).collect()
if len(versions) != 1 or not (versions[0]["rule_version"] or "").startswith("invoice-summary-v7:"):
    raise RuntimeError(f"批次缺失或不是唯一的 v7 结果：{versions}")
reference_version = int(versions[0]["tax_reference_version"])
print(f"批次={BATCH_ID}，税率参考 Delta 版本={reference_version}")

rule1 = (summary.select(
    "invoice_id", "invoice_number", "invoice_code", "items",
    "tax_status_purchase", "tax_flag_purchase", "tax_status_te", "tax_flag_te",
    F.explode("tax_results").alias("result"))
    .filter((F.col("result.rule_no") == 1) & (F.col("result.track") == "purchase")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 待确认税率分类
# MAGIC 同票可含多个类别，不将类别票数相加当作受影响票数。

# COMMAND ----------

pending = (rule1.filter("result.reason_code = 'TAX_RATE_POLICY_PENDING'")
    .withColumn("policy_lines", F.from_json("result.evidence_json", "STRUCT<policy_lines:MAP<STRING,INT>>").getField("policy_lines")))
display(pending.select(F.explode_outer("policy_lines").alias("policy_kind", "item_lines"))
    .groupBy("policy_kind").agg(F.count("*").alias("invoice_count"), F.sum("item_lines").alias("item_line_count"))
    .orderBy("policy_kind"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 准备实际票据样本
# MAGIC 每类最多两票。样本候选是定位条件，是否符合预期以全票商品明细和 CN10 参考对照为准。

# COMMAND ----------

def rate_labels(labels):
    return F.exists("items", lambda item: F.trim(item["tax_rate_expression"]).isin(*labels))


exempt = rate_labels(("1%", "0.01", "2%", "0.02", "1.5%", "0.015", "5%", "0.05", "免税", "***"))
plain_rate = rate_labels(("3%", "0.03", "6%", "0.06", "9%", "0.09", "13%", "0.13"))
passed = F.col("result.execution_status") == "not_triggered"
mismatch = F.col("result.reason_code") == "TAX_RATE_MISMATCH"
sample_specs = [
    ("A_常规税率通过", passed & plain_rate & ~exempt),
    ("B_含豁免税率且规则1通过", passed & exempt),
    ("C_同票含豁免税率且规则1仍命中", mismatch & exempt),
]
samples = [rule1.filter(condition).orderBy("invoice_id").limit(2).withColumn("sample", F.lit(label))
    for label, condition in sample_specs]

latest = (spark.table("cdp_dev.stg.iih_ops_dwd_run").filter("workflow = 'WF-B'")
    .orderBy(F.desc("started_at"), F.desc("run_id")).select("run_id", "status").first())
if latest and latest["run_id"] == DWD_RUN_ID and latest["status"] == "SUCCESS":
    c03_ids = (spark.table("cdp_dev.dwd.iih_invoice_header")
        .filter(F.exists("source_references", lambda ref: ref["source_record_id"] == C03_SOURCE_ID))
        .select("invoice_id").distinct())
    samples.append(rule1.join(c03_ids, "invoice_id", "left_semi").withColumn("sample", F.lit("D_C03第91至94行来源票")))
else:
    print("跳过 C03 来源号定位：当前最新 DWD 运行不是本批对应的成功运行，避免跨版本关联。")

sample_df = reduce(lambda left, right: left.unionByName(right), samples)
display(sample_df.select("sample", "invoice_id", "invoice_number", "invoice_code",
    "tax_status_purchase", "tax_flag_purchase", "tax_status_te", "tax_flag_te", "result.*").orderBy("sample", "invoice_id"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 同票所有选用明细与 CN10 参考值
# MAGIC `display_item_no` 是 DWS 数组展示序号，不是来源行号。命中证据只给编码，同一编码的多行应逐条比较。

# COMMAND ----------

reference = (spark.read.option("versionAsOf", reference_version)
    .table("cdp_dev.cstg.dgvat_tax_classification_code_mapping")
    .filter("company_code = 'CN10' AND is_deleted = 0")
    .groupBy(F.trim("merged_tax_category_code").alias("ref_code"))
    .agg(F.sort_array(F.collect_set("vat_rate")).alias("cn10_vat_rates"),
        F.sort_array(F.collect_set("levy_rate")).alias("cn10_levy_rates")))
lines = (sample_df.select("sample", "invoice_id", "invoice_number", "result.evidence_json",
    F.posexplode("items").alias("position", "item"))
    .withColumn("display_item_no", F.col("position") + 1)
    .join(reference, F.trim(F.col("item.tax_classification_code")) == F.col("ref_code"), "left"))
display(lines.select("sample", "invoice_id", "invoice_number", "display_item_no", "item.item_name",
    "item.tax_classification_code", "item.tax_rate_expression", "item.deduction_amount",
    "cn10_vat_rates", "cn10_levy_rates", "evidence_json").orderBy("sample", "invoice_id", "display_item_no"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 七项豁免覆盖与 C03 第 25 行候选
# MAGIC 单行票且仅满足一种豁免时，才用来隔离各个分支。还需核对参考值，排除本来就匹配的样本。
# MAGIC C03 第 25 行是汇总，不含票据键；候选不等于附件原样本。

# COMMAND ----------

from pyspark.sql import Window

coverage_lines = rule1.select("invoice_id", "invoice_number", "result", F.size("items").alias("item_count"),
    F.posexplode("items").alias("position", "item"))
rate = F.regexp_replace(F.regexp_replace(F.trim("item.tax_rate_expression"), "％", "%"), r"\s+", "")
deduction = F.trim("item.deduction_amount")
positive_deduction = deduction.rlike(r"^[0-9]+(?:\.[0-9]+)?$") & (
    F.expr("try_cast(trim(item.deduction_amount) as decimal(38,18))") > 0)
exemption_tests = {
    "1%": rate.rlike(r"^(?:1(?:\.0+)?%|0?\.010*)$"),
    "2%": rate.rlike(r"^(?:2(?:\.0+)?%|0?\.020*)$"),
    "1.5%": rate.rlike(r"^(?:1\.50*%|0?\.0150*)$"),
    "5%": rate.rlike(r"^(?:5(?:\.0+)?%|0?\.050*)$"),
    "免税": rate == "免税",
    "***": rate == "***",
    "正扣除额": positive_deduction,
}
coverage_lines = coverage_lines.withColumn("exemptions", F.filter(
    F.array(*[F.when(test, F.lit(label)) for label, test in exemption_tests.items()]), lambda label: label.isNotNull()))
coverage = coverage_lines.withColumn("branch", F.explode("exemptions"))
isolated_pass = (F.col("item_count") == 1) & (F.size("exemptions") == 1) & passed
display(spark.createDataFrame([(label,) for label in exemption_tests], "branch string").join(
    coverage.groupBy("branch").agg(F.count("*").alias("observed_lines"),
        F.count(F.when(isolated_pass, 1)).alias("single_item_only_exemption_passes")), "branch", "left")
    .fillna(0, subset=["observed_lines", "single_item_only_exemption_passes"]).orderBy("branch"))

def reference_lines(frame):
    return frame.join(reference, F.trim(F.col("item.tax_classification_code")) == F.col("ref_code"), "left")


def display_branch_lines(frame):
    rank = Window.partitionBy("branch").orderBy("invoice_id", "position")
    display(frame.withColumn("sample_rank", F.row_number().over(rank)).filter("sample_rank <= 3")
        .select("branch", "invoice_id", "invoice_number", "item_count", "position", "item.tax_classification_code",
            "item.tax_rate_expression", "item.deduction_amount", "cn10_vat_rates", "cn10_levy_rates",
            "result.execution_status", "result.reason_code", "result.evidence_json").orderBy("branch", "invoice_id", "position"))


def simple_rate(text):
    number_text = F.regexp_replace(text, "%$", "")
    number_value = F.when(number_text.rlike(r"^[0-9]{1,3}(?:\.[0-9]{1,12})?$"), number_text.cast("decimal(18,12)"))
    return F.when(text.endswith("%"), number_value / 100).otherwise(F.when(number_value.between(0, 0.3), number_value))


vat = simple_rate(F.concat_ws("|", "cn10_vat_rates"))
levy = simple_rate(F.concat_ws("|", "cn10_levy_rates"))
item_rate = simple_rate(rate)
simple_reference = vat.isNotNull() & levy.isNotNull()
outside_reference = (F.abs(item_rate - vat) > F.lit(0.0005)) & (F.abs(item_rate - levy) > F.lit(0.0005))
display_branch_lines(reference_lines(coverage.filter(isolated_pass)).filter(F.col("ref_code").isNull() |
    (simple_reference & (outside_reference | F.col("branch").isin("免税", "***")))))
deduction_lines = reference_lines(coverage.filter(F.col("branch") == "正扣除额"))
deduction_case = (F.when(F.col("ref_code").isNull(), "no_reference")
    .when(simple_reference & outside_reference, "rate_outside_simple_reference")
    .when(simple_reference & item_rate.isNotNull(), "rate_matches_simple_reference")
    .otherwise("needs_reference_review"))
display(deduction_lines.select("invoice_id", "position", "item_count", "exemptions", "item.tax_classification_code",
    "item.tax_rate_expression", "item.deduction_amount", "cn10_vat_rates", "cn10_levy_rates", deduction_case.alias("rate_case"),
    "result.execution_status", "result.reason_code").orderBy("invoice_id", "position").limit(30))
c03_candidates = reference_lines(coverage_lines.filter(rate.rlike(r"^(?:6(?:\.0+)?%|0?\.060*)$"))).filter(
    (F.col("cn10_vat_rates") == F.array(F.lit("9%"))) & (F.col("cn10_levy_rates") == F.array(F.lit("3%"))))
display(c03_candidates.groupBy("result.execution_status", "result.reason_code").agg(
    F.count("*").alias("candidate_lines"), F.countDistinct("invoice_id").alias("candidate_invoices")))
display_branch_lines(c03_candidates.withColumn("branch", F.lit("C03_第25行组合候选")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 双轨全量对账与改动规则的样本
# MAGIC 分项分布不是逐票正确性证明。备注只显示业务关键词和字段形态，不展示原文。

# COMMAND ----------

def track_entries(track):
    return F.filter("tax_results", lambda entry: entry["track"] == track)


purchase_entries, te_entries = track_entries("purchase"), track_entries("te")
purchase_ids = F.array_sort(F.transform(purchase_entries, lambda entry: entry["rule_no"]))
te_ids = F.array_sort(F.transform(te_entries, lambda entry: entry["rule_no"]))
expected_purchase = F.array(*[F.lit(number) for number in range(1, 15)])
expected_te = F.array(*[F.lit(number) for number in range(1, 15) if number not in (6, 14)])
not_evaluated = (F.size("tax_results") == 0) & F.col("tax_status_purchase").isin("NOT_CHECKED", "ERROR") & (
    F.col("tax_status_purchase") == F.col("tax_status_te")) & (
    (F.col("tax_flag_purchase") == "UNKNOWN") & (F.col("tax_flag_te") == "UNKNOWN"))
valid_shape = not_evaluated | ((F.size("tax_results") == 26) & (purchase_ids == expected_purchase) & (te_ids == expected_te))
status_snapshot_columns = ("official_invoice_status_code", "official_abnormal_status", "red_lock_flag", "official_status_checked_at")
display(summary.agg(F.count("*").alias("batch_rows"), F.countDistinct("invoice_id").alias("distinct_invoices"),
    F.count(F.when(~F.coalesce(valid_shape, F.lit(False)), 1)).alias("invalid_result_shape"),
    F.count(F.when(reduce(lambda left, right: left | right, [F.col(name).isNotNull() for name in status_snapshot_columns]), 1))
        .alias("rows_with_retired_snapshot")))
display(spark.table("cdp_dev.cstg.leqi_invoice_status").agg(F.count("*").alias("current_retired_status_rows")))

results = summary.select("invoice_id", "invoice_key", "invoice_number", "invoice_code", "buyer_name", "buyer_tax_id",
    "company_code", "company_mapping_status", "remarks", "items", F.explode("tax_results").alias("result"))
display(results.groupBy("result.rule_no", "result.track", "result.execution_status", "result.action", "result.reason_code")
    .count().orderBy("rule_no", "track", "execution_status", "reason_code"))

def purchase_rules(*numbers):
    return results.filter((F.col("result.track") == "purchase") & F.col("result.rule_no").isin(*numbers))


def display_rule_samples(frame, *evidence, prefer=()):
    rank = Window.partitionBy("result.rule_no", "result.execution_status", "result.reason_code", *prefer).orderBy("invoice_id")
    display(frame.withColumn("sample_rank", F.row_number().over(rank)).filter("sample_rank <= 2")
        .select("invoice_id", "invoice_number", "invoice_code", "result.rule_no", "result.execution_status",
            "result.action", "result.reason_code", *evidence).orderBy("rule_no", "execution_status", "reason_code", "invoice_id"))


number = F.trim("invoice_number")
traditional = number.rlike(r"^[0-9]{8}$") & (F.length(F.trim("invoice_code")) > 0)
digital = number.rlike(r"^[0-9]{20}$")
codes = F.array_distinct(F.transform("items", lambda item: F.trim(item["tax_classification_code"])))
relevant_codes = F.filter(codes, lambda code:
    ((F.col("result.rule_no") == 7) & code.rlike(r"^(305|612)")) |
    ((F.col("result.rule_no") == 9) & code.startswith("501")) |
    ((F.col("result.rule_no") == 10) & code.rlike(r"^(30405020201|30405020204|30405020299)")) |
    ((F.col("result.rule_no") == 12) & code.startswith("601")))
facts = (purchase_rules(7, 9, 10, 12, 13).withColumn("relevant_codes", relevant_codes)
    .withColumn("number_kind", F.when(traditional, "traditional").when(digital, "digital").otherwise("unresolved"))
    .withColumn("withholding_word", F.coalesce(F.col("remarks").contains("代扣代缴"), F.lit(False)))
    .withColumn("income_tax_word", F.coalesce(F.col("remarks").contains("个人所得税"), F.lit(False))))
import re
import unicodedata


def remark_shapes(value):
    remarks = unicodedata.normalize("NFKC", value or "")
    content = r"\s*[:=]?\s*(?!项目名称|项目地址|建筑服务发生地)\w"
    return tuple(bool(re.search(label + content, remarks)) for label in (
        r"(?:项目地址|建筑服务发生地)", "项目名称", "地址"))


remark_shape_fields = ("project_address_shape", "project_name_shape", "property_address_shape")
remark_shape_udf = F.udf(remark_shapes, ", ".join(f"{field} boolean" for field in remark_shape_fields))
remark_proof = remark_shape_udf("remarks")
display_rule_samples(facts.filter((F.col("result.execution_status") != "not_applicable") |
    (digital & (F.size("relevant_codes") > 0))), "number_kind", "relevant_codes", "withholding_word", "income_tax_word",
    *(remark_proof[field].alias(field) for field in remark_shape_fields), prefer=("number_kind",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. 规则 2：票面与机构参照对照
# MAGIC 使用对应 DWD 台账记录的机构参照版本；DWS 未单独记录当时读取的机构版本。

# COMMAND ----------

run = (spark.table("cdp_dev.stg.iih_ops_dwd_run").filter((F.col("run_id") == DWD_RUN_ID) & (F.col("status") == "SUCCESS"))
    .select("org_version", "excel_version").first())
if run and run["org_version"] is not None:
    print(f"规则2对照使用 DWD 机构参照版本={run['org_version']}")
    org = (spark.read.option("versionAsOf", run["org_version"]).table("cdp_dev.stg.iih_ref_org")
        .groupBy("company_code").agg(F.count("*").alias("org_rows"), F.first("org_name").alias("org_name"),
            F.first("nsrsbh").alias("org_tax_id")))
    rule2 = purchase_rules(2).join(org, "company_code", "left")
    names_equal = F.translate("buyer_name", "（）", "()").eqNullSafe(F.translate("org_name", "（）", "()"))
    tax_ids_equal = F.col("buyer_tax_id").eqNullSafe(F.col("org_tax_id"))
    comparable = (F.col("org_rows") == 1) & F.col("company_mapping_status").isin("MAPPED", "MAPPED_BY_ORG_CODE") & (
        F.length("buyer_tax_id") > 0) & (F.length("buyer_name") > 0) & (
        F.length(F.trim("org_tax_id")) > 0) & (F.length(F.trim("org_name")) > 0)
    rule2 = rule2.withColumn("comparison", F.when(comparable,
        F.when(~tax_ids_equal, "BUYER_TAX_ID_MISMATCH").when(~names_equal, "BUYER_NAME_MISMATCH").otherwise("PASS"))
        .otherwise("NOT_COMPARABLE"))
    actual = F.when(F.col("result.execution_status") == "not_triggered", "PASS").otherwise(F.col("result.reason_code"))
    display(rule2.groupBy("comparison", actual.alias("stored_outcome")).count().orderBy("comparison", "stored_outcome"))
    rule2 = rule2.withColumn("bracket_variant", names_equal & ~F.col("buyer_name").eqNullSafe(F.col("org_name")))
    display_rule_samples(rule2.filter(comparable), "company_code", "company_mapping_status", "buyer_name", "org_name",
        F.right("buyer_tax_id", F.lit(4)).alias("buyer_tax_id_suffix"), F.right("org_tax_id", F.lit(4)).alias("org_tax_id_suffix"),
        tax_ids_equal.alias("exact_tax_id_match"), "comparison", "bracket_variant", prefer=("bracket_variant",))
else:
    print("规则2机构对照跳过：没有对应 DWD 成功台账或机构参考版本。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. D01：历史 Excel 短分类编码源行对账
# MAGIC 按来源记录号和数组位置对照，不使用发票号或商品名模糊匹配。

# COMMAND ----------

if run and run["excel_version"] is not None and latest and latest["run_id"] == DWD_RUN_ID and latest["status"] == "SUCCESS":
    print(f"D01 对照使用 Excel CSTG 版本={run['excel_version']}")
    src_lines = (spark.read.option("versionAsOf", run["excel_version"]).table("cdp_dev.cstg.excel_invoice_detail")
        .select("source_record_id", F.posexplode("items").alias("item_position", "source_item"))
        .select("source_record_id", "item_position", F.col("source_item.tax_code").alias("source_code")))
    target_lines = (spark.table("cdp_dev.dwd.iih_invoice_item").filter(F.col("source_system_code") == "excel")
        .select("source_record_id", "item_position", "invoice_id", F.col("tax_classification_code").alias("target_code")))
    short_code = F.trim("source_code").rlike(r"^[1-6][0-9]{0,17}$")
    crosswalk = src_lines.join(target_lines, ["source_record_id", "item_position"], "left")
    expected_code = F.when(short_code, F.rpad(F.trim("source_code"), 19, "0")).otherwise(F.col("source_code"))
    crosswalk = (crosswalk.withColumn("source_case", F.when(short_code, "short_code").when(F.col("source_code").isNull(), "null_code")
        .when(F.col("source_code").rlike(r"^[1-6][0-9]{18}$"), "full_code").otherwise("other_code"))
        .withColumn("outcome", F.when(F.col("invoice_id").isNull(), "no_dwd_line")
            .when(F.col("target_code").eqNullSafe(expected_code), "as_expected").otherwise("different")))
    display(crosswalk.groupBy("source_case", "outcome").count().orderBy("source_case", "outcome"))
    rank = Window.partitionBy("source_case", "outcome").orderBy("source_record_id", "item_position")
    display(crosswalk.withColumn("sample_rank", F.row_number().over(rank)).filter("sample_rank <= 2")
        .select("source_case", "outcome", "invoice_id", "source_record_id", "item_position", "source_code", "target_code")
        .orderBy("source_case", "outcome", "source_record_id", "item_position"))
else:
    print("D01 源行对照跳过：Excel 快照或对应的当前 DWD 运行不可用。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 8. 规则 11：官方标识与适用范围
# MAGIC 使用批次时间附近的查验缓存快照作为对照，非 DWS 原始读版本。没有标识 2 的真实样本不算正向通过。

# COMMAND ----------

from delta.tables import DeltaTable

check_table = "cdp_dev.cstg.leqi_invoice_check"
batch_time = summary.agg(F.min("tax_checked_at").cast("string").alias("checked_at")).first()["checked_at"]
check_snapshot = None
if batch_time and latest and latest["run_id"] == DWD_RUN_ID and latest["status"] == "SUCCESS":
    check_snapshot = (DeltaTable.forName(spark, check_table).history()
        .filter(F.col("timestamp") <= F.lit(batch_time).cast("timestamp"))
        .orderBy(F.desc("timestamp"), F.desc("version")).select("version", "timestamp").first())
if check_snapshot:
    print(f"规则11查验缓存：批次时间={batch_time}，对照版本={check_snapshot['version']}，提交时间={check_snapshot['timestamp']}")
    flags = (spark.read.option("versionAsOf", check_snapshot["version"]).table(check_table)
        .filter(F.col("found") & F.col("invoice_key").isNotNull())
        .groupBy("invoice_key").agg(F.sort_array(F.collect_set(F.trim(F.get_json_object("safe_payload", "$.hsslbz")))).alias("flags")))
    display(flags.groupBy("flags").count().orderBy("flags"))
    headers = spark.table("cdp_dev.dwd.iih_invoice_header").select("invoice_id", "source_system_code")
    rule11 = (purchase_rules(11).join(headers, "invoice_id", "left").join(flags, "invoice_key", "left")
        .withColumn("scope_case", F.when(F.col("source_system_code") == "excel", "historical_excel")
            .when(digital, "digital").when(traditional, "traditional_non_excel").otherwise("unresolved_number"))
        .withColumn("has_difference_remark", F.coalesce(F.col("remarks").contains("差额征税"), F.lit(False))))
    display(rule11.groupBy("scope_case", "flags", "has_difference_remark", "result.execution_status", "result.reason_code")
        .count().orderBy("scope_case", "flags", "execution_status", "reason_code"))
    display_rule_samples(rule11, "scope_case", "source_system_code", "flags", "has_difference_remark", prefer=("scope_case",))
else:
    print("规则11查验标识对照跳过：缺批次时间、当前 DWD 已非本批运行或查验表无批次时点前可用历史；结果分布仍在第5节。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 9. 客户待确认事项：真实发票证据
# MAGIC 只需运行顶部初始化和本节代码。下载两份结果：单据明细、场景覆盖。购方税号、备注原文及完整查验报文不输出。
# MAGIC 选用明细序号是汇总中的数组序号，来源记录号为票级引用。未列出的场景不代表已验证。
# MAGIC C03 第 25 行仅展示同组合候选；货运只展示已有货运要素的传统票，不等于客户确认的编码清单；占用仅展示税检状态，不代表占用处置。

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import Window

batch_details = summary.agg(F.count("*").alias("rows"), F.min("tax_checked_at").alias("checked_at")).first()
batch_size = batch_details["rows"]
if batch_size != 1862066:
    raise RuntimeError(f"验收批次不完整：读取 {batch_size} 张，预期 1862066 张，停止取证。")

def tagged(frame, question, case):
    return frame.withColumn("question", F.lit(question)).withColumn("scenario", case)


batch_timestamp = F.lit(batch_details["checked_at"])
source_run = (spark.table("cdp_dev.stg.iih_ops_dwd_run").filter("workflow = 'WF-B'")
    .filter(F.col("started_at") <= batch_timestamp).orderBy(F.desc("started_at"), F.desc("run_id"))
    .select("run_id", "status", "finished_at").first())
if not source_run or (source_run["run_id"], source_run["status"]) != (DWD_RUN_ID, "SUCCESS"):
    raise RuntimeError("批次时点没有对应的成功 DWD 运行，停止取证。")
if not source_run["finished_at"] or source_run["finished_at"] > batch_details["checked_at"]:
    raise RuntimeError("DWD 完成时间晚于验收批次，停止取证。")


def dwd_snapshot(table):
    version = (DeltaTable.forName(spark, table).history().filter(F.col("timestamp") <= F.lit(source_run["finished_at"]))
        .orderBy(F.desc("timestamp"), F.desc("version")).select("version").first())
    if not version:
        raise RuntimeError(f"{table} 缺少对应历史版本，停止取证。")
    print(f"{table} Delta v{version['version']}")
    return spark.read.option("versionAsOf", version["version"]).table(table)

ref = (spark.read.option("versionAsOf", reference_version).table("cdp_dev.cstg.dgvat_tax_classification_code_mapping")
    .filter("company_code = 'CN10' AND is_deleted = 0")
    .groupBy(F.trim("merged_tax_category_code").alias("ref_code"))
    .agg(F.sort_array(F.collect_set("vat_rate")).alias("vat"), F.sort_array(F.collect_set("levy_rate")).alias("levy")))
heads = summary.select("invoice_id", "invoice_key", "invoice_number", "invoice_code", "company_code", "invoice_date",
    "tax_status_purchase", "tax_flag_purchase", "tax_status_te", "tax_flag_te", "tax_results")
line_values = summary.select("invoice_id", F.size("items").alias("item_count"), F.posexplode("items").alias("position", "item")).select(
    "invoice_id", "item_count", (F.col("position") + 1).alias("display_item_no"), "item.item_name", "item.unit_of_measure",
    "item.tax_classification_code", "item.tax_rate_expression", "item.deduction_amount")
code = F.trim("tax_classification_code")
unit = F.trim(F.coalesce(F.col("unit_of_measure"), F.lit("")))
rate_text = F.regexp_replace(F.trim("tax_rate_expression"), "％", "%")
with_ref = line_values.join(ref, code == F.col("ref_code"), "left")
rate_issues = rule1.select("invoice_id", F.col("result.reason_code").alias("rate_reason"))
rate_lines = with_ref.join(rate_issues, "invoice_id")
freight_ids = (dwd_snapshot("cdp_dev.dwd.iih_invoice_ext")
    .filter((F.col("element_type") == "freight_transport") & F.col("is_selected"))
    .select("invoice_id").distinct())
traditional_ids = heads.filter(F.trim("invoice_number").rlike(r"^[0-9]{8}$") & (F.length(F.trim("invoice_code")) > 0)).select("invoice_id")

line_cases = [
    tagged(line_values.filter(code.rlike(r"^3[0-9]{18}$") & unit.isin("", "批", "批次", "P", "/", "\\", "NA", "n/a")),
        "Q01", F.concat(F.lit("服务行单位："), F.when(unit == "", "空白").otherwise(unit))),
    tagged(line_values.filter(code.rlike(r"^[0-9]{19}$"))
        .join(freight_ids, "invoice_id", "left_semi").join(traditional_ids, "invoice_id", "left_semi"),
        "Q02", F.lit("同票有货运要素：商品行编码候选")),
    tagged(rate_lines.filter(rate_text.rlike(r"^(?:6(?:\.0+)?%|0?\.060*)$") &
        (F.col("vat") == F.array(F.lit("9%"))) & (F.col("levy") == F.array(F.lit("3%"))) &
        (F.col("rate_reason") == "TAX_RATE_MISMATCH") & (F.col("item_count") == 1) & ~F.coalesce(
            F.expr("try_cast(trim(deduction_amount) as decimal(38,18)) > 0"), F.lit(False))),
        "Q03", F.lit("6% 对 9%／3%：同组合候选，非附件原始记录")),
    tagged(rate_lines.filter((F.col("rate_reason") == "TAX_REFERENCE_UNRESOLVED") & code.rlike(r"^[0-9]{19}$") &
        (F.col("ref_code").isNull() | ((F.size("vat") == 0) & (F.size("levy") == 0))) &
        rate_text.rlike(r"^(?:[0-9]+(?:\.[0-9]+)?%|0\.[0-9]+)$") &
        ~rate_text.rlike(r"^(?:0(?:\.0+)?%?|(?:1|1\.5|2|5)(?:\.0+)?%|0\.(?:01|015|02|05)0*)$") &
        ~F.coalesce(F.expr("try_cast(trim(deduction_amount) as decimal(38,18)) > 0"), F.lit(False))),
        "Q04", F.when(F.col("ref_code").isNull(), "CN10 无此编码").otherwise("CN10 有编码但税率及征收率均空")),
    tagged(rate_lines.filter((F.col("rate_reason") == "ITEM_MISSING_TAX_CODE") & (F.coalesce(code, F.lit("")) == "")),
        "Q05", F.lit("选用商品明细缺分类编码")),
    tagged(rate_lines.filter((F.col("rate_reason") == "TAX_RATE_POLICY_PENDING") &
        (rate_text.rlike(r"^0(?:\.0+)?%?$") | (rate_text == "不征税")) &
        ~F.coalesce(F.expr("try_cast(trim(deduction_amount) as decimal(38,18)) > 0"), F.lit(False))),
        "Q07", F.when(rate_text == "不征税", "不征税").otherwise("0%")),
]
source = (dwd_snapshot("cdp_dev.dwd.iih_invoice_header").select("invoice_id", "source_system_code",
    F.concat_ws(" | ", F.transform("source_references", lambda ref: F.concat_ws(":", ref["source_system_code"],
        ref["source_record_id"], ref["source_delta_version"].cast("string")))).alias("source_ids")))
invoice_cases = [
    tagged(rate_issues.filter("rate_reason = 'NO_ITEM_DATA'").join(
        source.filter("source_system_code = 'excel'").select("invoice_id"), "invoice_id", "left_semi"),
        "Q05", F.lit("历史 Excel 票缺可用商品明细")),
    tagged(heads.filter((F.col("tax_flag_purchase") == "BLOCK") & (F.col("tax_flag_te") == "WARN")).select("invoice_id"),
        "Q06", F.lit("同票采购拦截、T&E 提示")),
    tagged(heads.filter((F.col("tax_status_purchase").isin("INCOMPLETE", "DATA_INSUFFICIENT")) &
        (F.col("tax_flag_purchase") == "UNKNOWN")).select("invoice_id", "tax_status_purchase"),
        "Q06", F.col("tax_status_purchase")).drop("tax_status_purchase"),
]
cases = reduce(lambda left, right: left.unionByName(right, allowMissingColumns=True), line_cases + invoice_cases)
coverage = cases.groupBy("question", "scenario").agg(F.count("*").alias("记录数"), F.countDistinct("invoice_id").alias("发票数"))
display(coverage.withColumnRenamed("question", "编号").withColumnRenamed("scenario", "取证场景").orderBy("编号", "取证场景"))

rank = Window.partitionBy("question", "scenario").orderBy(F.col("invoice_id"), F.col("display_item_no").asc_nulls_last())
evidence = (cases.withColumn("sample_rank", F.row_number().over(rank)).filter("sample_rank <= 3")
    .join(heads, "invoice_id").join(source, "invoice_id", "left"))
notable_results = F.filter("tax_results", lambda result: result["execution_status"].isin(
    "triggered", "pending_confirmation", "data_insufficient", "error"))
display(evidence.orderBy("question", "scenario", "sample_rank").select(
    F.col("question").alias("编号"), F.col("scenario").alias("取证场景"), F.lit(BATCH_ID).alias("批次"),
    F.col("invoice_id").alias("池内发票ID"), F.col("invoice_key").alias("大票 Key"),
    F.col("invoice_number").alias("发票号码"), F.col("invoice_code").alias("发票代码"),
    F.col("invoice_date").alias("开票日期"), F.col("company_code").alias("公司代码"), F.col("source_system_code").alias("主来源"),
    F.col("source_ids").alias("票级来源系统:记录号:版本"), F.col("display_item_no").alias("选用明细序号"),
    F.col("item_name").alias("品名"), F.col("unit_of_measure").alias("单位原值"), F.col("tax_classification_code").alias("商品编码"),
    F.col("tax_rate_expression").alias("票面税率"), F.col("deduction_amount").alias("扣除额"),
    F.concat_ws(" | ", "vat").alias("CN10参考税率"), F.concat_ws(" | ", "levy").alias("CN10参考征收率"),
    F.lit(reference_version).alias("CN10参考版本"), F.col("rate_reason").alias("规则1原因"),
    F.col("tax_status_purchase").alias("采购完成状态"), F.col("tax_flag_purchase").alias("采购处置"),
    F.col("tax_status_te").alias("TE完成状态"), F.col("tax_flag_te").alias("TE处置"),
    F.concat_ws(" | ", F.transform(notable_results, lambda result: F.concat_ws(":", result["track"],
        result["rule_no"].cast("string"), result["reason_code"]))).alias("实际税检异常分项")))