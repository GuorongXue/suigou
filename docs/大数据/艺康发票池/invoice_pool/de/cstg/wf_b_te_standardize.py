# Databricks notebook source
# MAGIC %md
# MAGIC # WF-B · T&E 来源 → 我方 T&E CSTG
# MAGIC
# MAGIC 先运行 setup/create_tables；环境由 Constants 决定，无运行参数。
# MAGIC 全量读取五表，按 invoice_id 保留每次报销引用；内容未变不更新，不删除目标存量。
# MAGIC 商品明细与费用匹配分别聚合。未关联报销头的费用行仅作来源统计，不冒充商品或加入任意发票。
# MAGIC 每轮全量读取覆盖报销头修改及子表回补，不依赖仅票头 created_at 的水位。
# MAGIC 我方永久负责归一与脱敏；原文字段也只保存安全版本，不展示敏感明文。
# MAGIC 未采集的票头金额和商品字段保持空值，仅统计可用性，不单独判为质量问题；不保证其他来源能够补全。
# MAGIC 本层不验真、不税检、不写占用结论。
# MAGIC 在上游本轮写入完成后运行，运行期间不要刷新或重建源表。

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

# MAGIC %md
# MAGIC ## 契约与归一规则

# COMMAND ----------

import json
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation
from pyspark.sql import functions as F

TE_NORMALIZATION_VERSION = "te-v8"
TE_AS_OF_DATE = datetime.strptime(get_beijing_time(), "%Y%m%d").date()
TE_INVOICE_COLUMNS = [
    "invoice_id", "report_header_id", "invoice_type", "invoice_category",
    "invoice_number", "invoice_unique_key", "invoice_code", "invoice_date",
    "buyer_name", "buyer_tax_id", "seller_name", "seller_tax_id", "item_name",
    "specification_model", "unit", "quantity", "unit_price", "tax_rate",
    "amount_excluding_tax", "tax_amount", "subtotal_amount", "subtotal_tax_amount",
    "total_amount", "total_amount_cn", "remarks", "traveler_name", "traveler_id_no",
    "buyer_address_phone", "buyer_bank_account", "seller_address_phone", "seller_bank_account",
    "travel_date", "departure", "arrival", "transport_type", "transport_number",
    "departure_time", "seat_class", "e_ticket_number", "carrier", "domestic_international_flag",
    "ticket_class", "free_baggage", "aviation_vat_rate", "sales_agent_code", "issuing_unit",
    "issuing_date", "vehicle_number", "certificate_number", "boarding_time", "alighting_time",
    "mileage", "waiting_time", "taxi_unit_price", "fare_amount", "fuel_surcharge",
    "aviation_fund", "other_taxes", "aviation_vat_amount", "insurance_fee", "face_amount",
    "face_amount_cn", "source_page", "ocr_status", "ocr_confidence", "is_electronic",
    "created_at", "updated_at",
]
TE_HEADER_COLUMNS = [
    "report_header_id", "report_id", "report_name", "employee_name", "employee_id",
    "report_date", "policy", "business_purpose", "approval_status", "payment_status",
    "currency", "report_total", "personal_amount", "claimed_amount", "approved_amount",
    "employee_amount", "corp_card_amount", "corp_payment_total", "corp_payment_amount",
    "corp_card_personal", "personal_paid_total", "receipt_status", "receipt_user",
    "receipt_time", "no_receipt_reason", "created_at", "updated_at",
]
TE_LINE_COLUMNS = [
    "invoice_line_id", "invoice_id", "report_header_id", "line_no", "item_name",
    "specification_model", "unit", "quantity", "unit_price", "amount_excluding_tax",
    "tax_rate", "tax_amount", "is_discount_line", "created_at", "updated_at",
]
TE_EXPENSE_COLUMNS = [
    "report_item_id", "report_header_id", "line_no", "transaction_date", "expense_type",
    "business_purpose", "merchant_name", "vendor_name", "city", "payment_type",
    "allocation", "attendees", "foreign_amount", "amount", "comment", "created_at", "updated_at",
]
TE_MATCH_COLUMNS = [
    "invoice_report_item_match_id", "invoice_id", "report_item_id", "match_type",
    "matched_amount", "match_score", "match_status", "created_at", "updated_at",
]
# 票种代码与官方名称读 iih_ref_fplx（见下方加载）；表里没有的规则写在下面的代码映射里，调整时直接改
# OCR 票种写法别名（官方名称本身从参照表得到）
TE_TYPE_ALIASES = {
    "电子发票普通发票": "82", "铁路电子客票": "51",
    "广东增值税电子普通发票": "10", "江苏省车辆通行费通用(电子)发票": "14",
    "浙江增值税电子普通发票": "10", "上海增值税电子普通发票": "10",
    "江苏增值税电子普通发票": "10", "北京增值税电子普通发票": "10",
    "山东增值税电子普通发票": "10", "天津增值税电子普通发票": "10",
    "广西增值税电子普通发票": "10", "深圳增值税电子普通发票": "10",
    "新疆增值税电子普通发票": "10", "四川增值税电子普通发票": "10",
    "湖南增值税电子普通发票": "10", "云南增值税电子普通发票": "10",
    "浙江增值税普通发票": "04", "上海增值税普通发票": "04",
    "北京增值税普通发票": "04", "江苏增值税普通发票": "04",
    "浙江增值税专用发票": "01",
    "电子发票(专用发票)": "81", "深圳电子普通发票": "10",
    "电子发票:(普通发票)": "82", "电子发票系统(普通发票)": "82",
    "电子发票统(普通发票)": "82", "电子发票税普通发票": "82",
    "电子发票税普通发票)": "82", "电子发票 国税普通发票": "82",
    "电子发票 国税普通发票)": "82", "收费公路通行费增值税电子普通发票": "10",
}
# 数电发票号码为20位、无发票代码；电子票种用于电子标志冲突检查
TE_DIGITAL_FPLX = {"81", "82", "51", "61", "83", "84"}
TE_ELECTRONIC_FPLX = {"08", "10", "81", "82", "51", "61", "83", "84"}
# 20位发票号码且无发票代码只属于数电票种（能力文档），OCR常把票种写成传统票种名。
# 证据：TE原始票种×乐企fplx同票交叉（增值税电子普通发票→82占绝大多数、通行费发票→82、增值税专用发票→81）
TE_DIGITAL_EQUIVALENT = {"01": "81", "08": "81", "04": "82", "10": "82", "11": "82", "14": "82"}


def te_token(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).upper().replace("[", "(").replace("]", ")")


def te_type_map(names):
    """参照表的官方名称 + 代码里的OCR别名 → 票种码。"""
    type_map = {te_token(name): code for code, name in names.items()}
    type_map.update({te_token(alias): code for alias, code in TE_TYPE_ALIASES.items()})
    return type_map


def te_unknown_rule_codes(names):
    """代码规则里出现、但票种参照表中不存在的票种码；非空即规则与参照表脱节。"""
    used = (TE_DIGITAL_FPLX | TE_ELECTRONIC_FPLX | set(TE_DIGITAL_EQUIVALENT) | set(TE_DIGITAL_EQUIVALENT.values())
        | set(TE_TYPE_ALIASES.values()))
    return sorted(used - set(names))


def te_digital_equivalent(code, raw_number, raw_code, equivalents):
    """20位发票号码且无发票代码只属于数电票种（能力文档），OCR常把票种写成传统票种名；归一为数电票种。"""
    number = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(raw_number or "")))
    invoice_code = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(raw_code or "")))
    if code in equivalents and re.fullmatch(r"[0-9]{20}", number) and not invoice_code:
        return equivalents[code]
    return code


TE_TYPE_NAMES = {row["fplx"]: row["fplx_name"]
    for row in spark.table(f"{CDP_CAT}.{STG_DB}.{FPLX_REF_TBL}").collect()}
if not TE_TYPE_NAMES or te_unknown_rule_codes(TE_TYPE_NAMES):
    raise ValueError(f"票种参照为空或缺少规则用到的票种码 {te_unknown_rule_codes(TE_TYPE_NAMES)}，停止")
TE_TYPE_MAP = te_type_map(TE_TYPE_NAMES)

TE_NON_VAT_MAP = {
    te_token(name): standard for standard, names in {
        "出租车票": ["出租车票", "出租汽车车票", "北京南出租汽車業用发票", "河北通用机打发票(I) 出租车卷式",
            "出租车发票", "大连市出租汽车专用发票", "北京市出租汽车专用发票", "上海市出租汽车专用发票",
            "河北通用机打发票(出租车卷式)", "出租汽车机打发票", "深圳市出租汽车专用发票",
            "湖北客运出租车发票", "广州出租汽车统一车票", "黑龙江出租车发票",
            "辽宁省出租汽车专用发票", "北京市出租汽车通用发票", "出租汽车专用发票"],
        "定额发票": ["定额发票", "福建通用定额发票", "江苏通用定额发票", "河北定额发票",
            "上海通用定额发票", "大连通用定额发票", "深圳通用定额发票", "广西通用定额发票",
            "客运定额发票", "北京市停车收费定额专用发票", "山东通用定额发票", "重庆通用定额发票",
            "宁波通用定额发票", "吉林通用定额发票"],
        "财政票据": ["财政电子票据", "收费公路通行费电子票据", "江苏省车辆通行费专用票据(电子)",
            "财政票据", "上海市非税收入一般缴款书(电子)", "非税收入一般缴款书",
            "北京市非税收入一般缴款书(电子)", "非税收入票据", "非税收入一般缴款书(电子)",
            "天津市非税收入一般缴款书(电子)", "上海市非税收入通用票据(电子)",
            "北京市非税收入监制票据(电子)", "广东省非税收入一般缴款书(电子)",
            "全国性社会团体会费统一票据(电子)", "社会团体会费票据"],
        "医疗收费票据": ["医疗门诊收费票据(电子)", "医疗收费票据", "医疗门诊收费票据",
            "上海市医疗门诊收费票据(电子)", "北京市医疗门诊收费票据(电子)",
            "浙江省医疗门诊收费票据(电子)"],
        "客运汽车票": ["客运汽车票"], "船票": ["船票"],
    }.items() for name in names
}
TE_CATEGORY_MAP = {
    te_token(name): standard for standard, names in {
        "增值税电子发票": ["增值税电子发票", "增值税电子"],
        "增值税纸质发票": ["增值税纸质发票"],
        "非增值税票据": ["非增值税票据", "非增值税", "NON-VAT"],
    }.items() for name in names
}
TE_APPROVAL_MAP = {te_token(name): name for name in ["未提交", "已审批", "已审批并在审计审核中", "已退回(拒绝)"]}
TE_APPROVAL_MAP.update({te_token("Approved & In Accounting Review"): "已审批并在审计审核中"})
TE_PAYMENT_MAP = {te_token(name): name for name in ["未支付", "已安排付款", "已支付", "付款失败"]}
TE_PAYMENT_MAP.update({te_token("报销额未支付"): "未支付", "NOTPAID": "未支付", te_token("已付款"): "已支付", "PAID": "已支付"})
TE_OCR_VALUES = {"未解析", "解析中", "已解析", "部分解析", "解析失败", "需人工核对"}
TE_CURRENCY_MAP = {
    te_token(name): code for code, names in {
        "CNY": ["CNY", "RMB", "中国，人民币元", "人民币", "人民币元", "China, Yuan Renminbi"],
        "USD": ["USD", "美元"], "EUR": ["EUR", "欧元"], "HKD": ["HKD", "港元"],
    }.items() for name in names
}

TE_ITEM_DDL = """
xh STRING, name STRING, spec STRING, unit STRING, qty STRING, price STRING,
rate STRING, amount DECIMAL(18,2), tax DECIMAL(18,2), tax_code STRING, kce STRING,
invoice_line_id STRING, is_discount_line BOOLEAN, source_line STRING
"""
TE_LINK_DDL = """
match_id STRING, report_item_id STRING, match_type STRING, match_status STRING,
matched_amount DECIMAL(18,2), match_score DECIMAL(5,2), source_match STRING, source_expense STRING
"""
TE_NORMAL_DDL = """
invoice_key STRING, invoice_no STRING, invoice_code STRING, fplx STRING,
invoice_type_std STRING, invoice_category_std STRING, is_electronic BOOLEAN,
invoice_date DATE, seller_name STRING, seller_tax_id STRING, buyer_name STRING,
buyer_tax_id STRING, tax_rate_std STRING, traveler_name STRING, traveler_id_no STRING,
remark STRING, source_invoice STRING, quality_issues ARRAY<STRING>
"""
TE_CSTG_DDL = f"""
source_record_id STRING, report_header_id STRING, report_id STRING,
invoice_key STRING, invoice_no STRING, invoice_code STRING, fplx STRING,
invoice_type_std STRING, invoice_category_std STRING, is_electronic BOOLEAN,
invoice_date DATE, seller_name STRING, seller_tax_id STRING, buyer_name STRING,
buyer_tax_id STRING, total_amount DECIMAL(18,2), tax_amount DECIMAL(18,2),
amount_excluding_tax DECIMAL(18,2), tax_rate_std STRING, traveler_name STRING,
traveler_id_no STRING, ocr_status_std STRING, ocr_confidence DECIMAL(5,2), remark STRING,
currency_std STRING, approval_status_std STRING, payment_status_std STRING, receipt_status INT,
items ARRAY<STRUCT<{TE_ITEM_DDL}>>, business_links ARRAY<STRUCT<{TE_LINK_DDL}>>,
source_invoice STRING, source_report STRING, source_created_at TIMESTAMP,
source_updated_at TIMESTAMP, actual_line_count BIGINT, actual_match_count BIGINT,
line_amount_sum DECIMAL(28,2), line_tax_sum DECIMAL(28,2),
line_incomplete_count BIGINT, quality_issues ARRAY<STRING>, record_hash STRING,
normalization_version STRING, cstg_loaded_at TIMESTAMP
"""


def te_safe_json(row):
    node = row.asDict(recursive=True) if hasattr(row, "asDict") else dict(row)
    clean, flagged = sanitize(node)
    for key, value in clean.items():
        if isinstance(value, str) and key not in ID_SKIP_KEYS and not key.endswith(ID_SKIP_KEY_SUFFIX):
            clean[key] = _mask_free_text(value)
    return json.dumps(clean, ensure_ascii=False, sort_keys=True, default=str), flagged


def te_sensitive_residual(payload):
    if payload is None:
        return False
    node = json.loads(payload)
    clean, flagged = sanitize(node)
    return clean != node or flagged


def te_rate(value):
    token = te_token(str(value) if value is not None else "")
    if not token:
        return None
    if token in {"免税", "不征税", "出口零税率"}:
        return token
    try:
        numeric = Decimal(token[:-1]) / 100 if token.endswith("%") else Decimal(token)
        if numeric in {Decimal("0"), Decimal("0.01"), Decimal("0.03"), Decimal("0.05"), Decimal("0.06"), Decimal("0.09"), Decimal("0.13")}:
            return format(numeric.normalize(), "f")
    except InvalidOperation:
        pass
    return "UNKNOWN"


def normalize_te_invoice(row):
    payload, sensitive_hit = te_safe_json(row)
    source = json.loads(payload)
    issues = []
    raw_type = te_token(source.get("invoice_type"))
    raw_number = source.get("invoice_number")
    number = re.sub(r"\s+", "", unicodedata.normalize("NFKC", raw_number or ""))
    raw_code = re.sub(r"\s+", "", unicodedata.normalize("NFKC", source.get("invoice_code") or "")) or None
    code = te_digital_equivalent(TE_TYPE_MAP.get(raw_type), source.get("invoice_number"), source.get("invoice_code"),
        TE_DIGITAL_EQUIVALENT)
    category = TE_CATEGORY_MAP.get(te_token(source.get("invoice_category")), "UNKNOWN")
    if ((code == "51" or raw_type == te_token("铁路客票"))
        and category in {"非增值税票据", "增值税电子发票"}
        and re.fullmatch(r"[0-9]{20}", number) and number.strip("0") and not raw_code):
        code, category = "51", "增值税电子发票"
    standard_type = TE_TYPE_NAMES.get(code, TE_NON_VAT_MAP.get(raw_type, "UNKNOWN"))
    if standard_type == "UNKNOWN":
        issues.append("TYPE_UNKNOWN")
    if category == "UNKNOWN":
        issues.append("CATEGORY_UNKNOWN")
    conflict = (bool(code) and category == "非增值税票据") or (raw_type in TE_NON_VAT_MAP and category in {"增值税电子发票", "增值税纸质发票"})
    if conflict:
        issues.append("TYPE_CATEGORY_CONFLICT")
    if not number or te_token(number) in {"未提供", "未知", "无", "N/A", "NULL", "NONE"} or re.fullmatch(r"0+", number):
        number = None
        issues.append("INVOICE_NUMBER_INVALID")
    vat = not conflict and (category in {"增值税电子发票", "增值税纸质发票"} or bool(code))
    if vat and number and not re.fullmatch(r"\d{8}|\d{20}", number):
        issues.append("INVOICE_NUMBER_FORMAT")
        number = None
    invoice_key = None
    if vat and number and re.fullmatch(r"\d{20}", number) and (category == "增值税电子发票" or code in TE_DIGITAL_FPLX):
        invoice_key = number
    elif vat and number and raw_code and re.fullmatch(r"\d{8}", number) and re.fullmatch(r"\d{10}|\d{12}", raw_code):
        invoice_key = f"{raw_code}-{number}"
    if invoice_key is None and (vat or category == "UNKNOWN" or conflict):
        issues.append("INVOICE_KEY_MISSING")
    source_key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", source.get("invoice_unique_key") or ""))
    if source_key and invoice_key is not None and source_key != invoice_key:
        issues.append("SOURCE_KEY_DIFFERENCE")
    issue_date = row["invoice_date"]
    if issue_date is None or issue_date <= date(1900, 1, 1) or issue_date > TE_AS_OF_DATE:
        issue_date = None
        issues.append("INVOICE_DATE_INVALID")
    electronic = source.get("is_electronic")
    if (electronic is False and code in TE_ELECTRONIC_FPLX) or (electronic is True and category == "增值税纸质发票"):
        issues.append("ELECTRONIC_FLAG_CONFLICT")
    if sensitive_hit:
        issues.append("SENSITIVE_VALUE_REVIEW")
    standard_rate = te_rate(source.get("tax_rate"))
    if standard_rate == "UNKNOWN" and source.get("tax_rate"):
        issues.append("TAX_RATE_UNKNOWN")
    result = {name: source.get(name) for name in ["seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id", "traveler_name", "traveler_id_no"]}
    result.update(invoice_key=invoice_key, invoice_no=number, invoice_code=raw_code,
                  fplx=code, invoice_type_std=standard_type, invoice_category_std=category,
                  is_electronic=electronic, invoice_date=issue_date, tax_rate_std=standard_rate,
                  remark=source.get("remarks"), source_invoice=payload, quality_issues=issues)
    return result


def te_nonblank(column):
    value = F.trim(column.cast("string"))
    return F.when(F.length(value) > 0, value)


def te_enum(column, mapping):
    entries = [entry for key, value in mapping.items() for entry in (F.lit(key), F.lit(value))]
    normalized = F.udf(te_token, "string")(column)
    return F.coalesce(F.element_at(F.create_map(*entries), normalized), F.lit("UNKNOWN"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 全量读取与关联保险丝

# COMMAND ----------

target_table = f"{CDP_CAT}.{CSTG_DB}.{CSTG_TE_TBL}"
invoices = spark.table(f"{CDP_CAT}.{STG_DB}.te_r_invoice").select(*TE_INVOICE_COLUMNS)
headers = spark.table(f"{CDP_CAT}.{STG_DB}.te_r_report_header").select(*TE_HEADER_COLUMNS)
expenses = spark.table(f"{CDP_CAT}.{STG_DB}.te_r_report_item").select(*TE_EXPENSE_COLUMNS)
lines = spark.table(f"{CDP_CAT}.{STG_DB}.te_r_invoice_line").select(*TE_LINE_COLUMNS)
matches = spark.table(f"{CDP_CAT}.{STG_DB}.te_r_invoice_report_item_match").select(*TE_MATCH_COLUMNS)

for label, frame, key in [
    ("invoice", invoices, "invoice_id"), ("header", headers, "report_header_id"),
    ("expense", expenses, "report_item_id"), ("line", lines, "invoice_line_id"),
    ("match", matches, "invoice_report_item_match_id"),
]:
    metrics = frame.agg(F.count("*").alias("rows"), F.countDistinct(key).alias("ids"),
        F.count(F.when(te_nonblank(F.col(key)).isNull(), 1)).alias("invalid_ids")).first()
    if metrics["rows"] != metrics["ids"] or metrics["invalid_ids"]:
        raise ValueError(f"T&E {label} 来源身份键不唯一或为空，禁止写入")
    print(f"来源 {label}: {metrics['rows']} 行")

for label, child, parent, key in [
    ("invoice_header", invoices, headers, "report_header_id"),
    ("line_invoice", lines, invoices, "invoice_id"),
    ("match_invoice", matches, invoices, "invoice_id"),
    ("match_expense", matches, expenses, "report_item_id"),
]:
    if child.join(parent.select(key), key, "left_anti").limit(1).count():
        raise ValueError(f"T&E {label} 存在未关联记录，禁止丢行写入")
if (lines.alias("line").join(invoices.alias("invoice"), "invoice_id")
    .filter(~F.col("line.report_header_id").eqNullSafe(F.col("invoice.report_header_id")))
    .limit(1).count()):
    raise ValueError("T&E 商品与发票报销头不一致，禁止写入")
if (matches.alias("match").join(invoices.alias("invoice"), "invoice_id")
    .join(expenses.alias("expense"), "report_item_id")
    .filter(~F.col("invoice.report_header_id").eqNullSafe(F.col("expense.report_header_id")))
    .limit(1).count()):
    raise ValueError("T&E 匹配关系跨报销头，禁止写入")
print("费用来源未关联报销头行数:", expenses.join(headers.select("report_header_id"),
    "report_header_id", "left_anti").count(), "；不作为票面商品或任意票的费用关联")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 安全处理与集合独立聚合

# COMMAND ----------

safe_udf = F.udf(te_safe_json, "payload STRING, flagged BOOLEAN")
normal_udf = F.udf(normalize_te_invoice, TE_NORMAL_DDL)
safe_lines = lines.withColumn("safe", safe_udf(F.struct(*[F.col(name) for name in TE_LINE_COLUMNS])))
safe_expenses = expenses.withColumn("safe_expense", safe_udf(F.struct(*[F.col(name) for name in TE_EXPENSE_COLUMNS])))
safe_matches = matches.withColumn("safe_match", safe_udf(F.struct(*[F.col(name) for name in TE_MATCH_COLUMNS])))
safe_headers = (headers.withColumn("safe_report", safe_udf(F.struct(*[F.col(name) for name in TE_HEADER_COLUMNS])))
    .withColumn("approval_status_std", te_enum(F.col("approval_status"), TE_APPROVAL_MAP))
    .withColumn("payment_status_std", te_enum(F.col("payment_status"), TE_PAYMENT_MAP))
    .withColumn("currency_std", te_enum(F.col("currency"), TE_CURRENCY_MAP)))
detail = safe_lines.select("invoice_id", "line_no", "invoice_line_id", "amount_excluding_tax", "tax_amount", "safe",
    F.struct(
        F.col("line_no").cast("string").alias("xh"),
        F.get_json_object("safe.payload", "$.item_name").alias("name"),
        F.get_json_object("safe.payload", "$.specification_model").alias("spec"),
        F.get_json_object("safe.payload", "$.unit").alias("unit"),
        F.col("quantity").cast("string").alias("qty"), F.col("unit_price").cast("string").alias("price"),
        F.udf(te_rate, "string")("tax_rate").alias("rate"),
        F.col("amount_excluding_tax").alias("amount"), F.col("tax_amount").alias("tax"),
        F.lit(None).cast("string").alias("tax_code"), F.lit(None).cast("string").alias("kce"),
        F.col("invoice_line_id"), F.col("is_discount_line"), F.col("safe.payload").alias("source_line"),
    ).alias("item"))
collected_lines = (detail.groupBy("invoice_id").agg(
    F.sort_array(F.collect_list(F.struct("line_no", "invoice_line_id", "item"))).alias("ordered_items"),
    F.count("*").alias("actual_line_count"),
    F.sum("amount_excluding_tax").cast("decimal(28,2)").alias("line_amount_sum"),
    F.sum("tax_amount").cast("decimal(28,2)").alias("line_tax_sum"),
    F.count(F.when(F.col("amount_excluding_tax").isNull() | F.col("tax_amount").isNull(), 1)).alias("line_incomplete_count"),
    F.max(F.col("safe.flagged").cast("int")).alias("line_sensitive_hit"),
    F.count(F.when(F.col("item.rate") == "UNKNOWN", 1)).alias("unknown_line_rates"),
).withColumn("items", F.transform("ordered_items", lambda entry: entry["item"])))
linked_matches = safe_matches.join(safe_expenses.select("report_item_id", "safe_expense"), "report_item_id", "inner")
collected_matches = linked_matches.groupBy("invoice_id").agg(
    F.sort_array(F.collect_list(F.struct(
        F.col("invoice_report_item_match_id").alias("match_id"), F.col("report_item_id"),
        F.when(F.col("match_type").isin("1票1费", "多票1费", "1票多费"), F.col("match_type")).otherwise("UNKNOWN").alias("match_type"),
        F.when(F.col("match_status").isin("已匹配", "部分匹配"), F.col("match_status")).otherwise("UNKNOWN").alias("match_status"),
        "matched_amount", "match_score", F.col("safe_match.payload").alias("source_match"),
        F.col("safe_expense.payload").alias("source_expense"),
    ))).alias("business_links"),
    F.count("*").alias("actual_match_count"),
    F.max((F.col("safe_match.flagged") | F.col("safe_expense.flagged")).cast("int")).alias("match_sensitive_hit"),
    F.count(F.when(~F.coalesce(F.col("match_status").isin("已匹配", "部分匹配"), F.lit(False)) |
                   ~F.coalesce(F.col("match_type").isin("1票1费", "多票1费", "1票多费"), F.lit(False)), 1)).alias("unknown_matches"),
    F.count(F.when(F.col("match_status") == "部分匹配", 1)).alias("partial_matches"),
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 标准票头、质量标记与摘要

# COMMAND ----------

normalized = invoices.withColumn("normal", normal_udf(F.struct(*[F.col(name) for name in TE_INVOICE_COLUMNS])))
joined = (normalized.join(safe_headers.select("report_header_id", "report_id", "receipt_status", "safe_report",
    "approval_status_std", "payment_status_std", "currency_std"), "report_header_id", "left")
    .join(collected_lines, "invoice_id", "left").join(collected_matches, "invoice_id", "left")
    .withColumn("ocr_status_std", F.when(F.col("ocr_status").isin(*sorted(TE_OCR_VALUES)), F.col("ocr_status")).otherwise("UNKNOWN")))
te_invoices_df = joined.select(
    F.col("invoice_id").alias("source_record_id"), "report_header_id", "report_id",
    *[F.col(f"normal.{name}").alias(name) for name in [
        "invoice_key", "invoice_no", "invoice_code", "fplx", "invoice_type_std", "invoice_category_std",
        "is_electronic", "invoice_date", "seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id"]],
    "total_amount", F.col("subtotal_tax_amount").alias("tax_amount"),
    F.col("subtotal_amount").alias("amount_excluding_tax"), F.col("normal.tax_rate_std").alias("tax_rate_std"),
    F.col("normal.traveler_name").alias("traveler_name"), F.col("normal.traveler_id_no").alias("traveler_id_no"),
    "ocr_status_std", "ocr_confidence", F.col("normal.remark").alias("remark"),
    "currency_std", "approval_status_std", "payment_status_std", "receipt_status",
    F.coalesce("items", F.array().cast(f"array<struct<{TE_ITEM_DDL}>>")).alias("items"),
    F.coalesce("business_links", F.array().cast(f"array<struct<{TE_LINK_DDL}>>")).alias("business_links"),
    F.col("normal.source_invoice").alias("source_invoice"), F.col("safe_report.payload").alias("source_report"),
    F.col("created_at").alias("source_created_at"), F.col("updated_at").alias("source_updated_at"),
    F.coalesce("actual_line_count", F.lit(0)).alias("actual_line_count"),
    F.coalesce("actual_match_count", F.lit(0)).alias("actual_match_count"), "line_amount_sum", "line_tax_sum",
    F.coalesce("line_incomplete_count", F.lit(0)).alias("line_incomplete_count"),
    F.sort_array(F.array_distinct(F.concat(F.col("normal.quality_issues"), F.filter(F.array(
        F.when((F.col("line_incomplete_count") == 0) & (F.abs(F.col("line_amount_sum") + F.col("line_tax_sum") - F.col("total_amount")) > 0.01), "LINE_HEADER_TOTAL_DIFFERENCE"),
        F.when(F.abs(F.col("subtotal_amount") + F.col("subtotal_tax_amount") - F.col("total_amount")) > 0.01, "HEADER_AMOUNT_PARITY"),
        F.when(F.col("ocr_status_std") == "UNKNOWN", "OCR_STATUS_UNKNOWN"),
        F.when(F.col("ocr_status_std").isin("需人工核对", "解析失败", "部分解析"), "OCR_REVIEW_REQUIRED"),
        F.when(F.col("approval_status_std") == "UNKNOWN", "APPROVAL_STATUS_UNKNOWN"),
        F.when(F.col("payment_status_std") == "UNKNOWN", "PAYMENT_STATUS_UNKNOWN"),
        F.when(F.col("currency_std") == "UNKNOWN", "CURRENCY_UNKNOWN"),
        F.when(F.col("receipt_status").isNull() | ~F.col("receipt_status").isin(0, 1, 2, 4), "RECEIPT_STATUS_UNKNOWN"),
        F.when(F.col("safe_report.flagged") | (F.col("line_sensitive_hit") == 1) | (F.col("match_sensitive_hit") == 1), "SENSITIVE_VALUE_REVIEW"),
        F.when(F.col("unknown_line_rates") > 0, "LINE_TAX_RATE_UNKNOWN"),
        F.when(F.col("unknown_matches") > 0, "MATCH_ENUM_UNKNOWN"),
        F.when(F.col("partial_matches") > 0, "PARTIAL_EXPENSE_MATCH"),
    ), lambda issue: issue.isNotNull())))).alias("quality_issues"),
).withColumn("normalization_version", F.lit(TE_NORMALIZATION_VERSION))
key_references = (te_invoices_df.filter(F.col("invoice_key").isNotNull()).groupBy("invoice_key")
    .count().filter(F.col("count") > 1).select("invoice_key").withColumn("duplicate_reference", F.lit(True)))
te_invoices_df = (te_invoices_df.join(key_references, "invoice_key", "left")
    .withColumn("quality_issues", F.sort_array(F.array_union("quality_issues",
        F.when(F.col("duplicate_reference"), F.array(F.lit("REPEATED_INVOICE_REFERENCE"))).otherwise(F.array().cast("array<string>")))))
    .drop("duplicate_reference"))
hash_columns = sorted(te_invoices_df.columns)
te_invoices_df = (te_invoices_df.withColumn("record_hash", F.sha2(F.to_json(F.struct(*[F.col(name) for name in hash_columns]),
    {"ignoreNullFields": "false"}), 256)).withColumn("cstg_loaded_at", F.current_timestamp()))
expected_schema = spark.createDataFrame([], TE_CSTG_DDL).schema
te_invoices_df = te_invoices_df.select(*expected_schema.fieldNames())
if [(field.name, field.dataType.simpleString()) for field in te_invoices_df.schema] != [
    (field.name, field.dataType.simpleString()) for field in expected_schema]:
    raise ValueError("T&E 标准结果类型与目标契约不一致")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 写前对账、字段质量指标与条件 MERGE

# COMMAND ----------

source_metrics = invoices.agg(F.count("*").alias("rows"), F.sum("subtotal_amount").alias("amount"),
    F.sum("subtotal_tax_amount").alias("tax"), F.sum("total_amount").alias("total")).first()
result_metrics = te_invoices_df.agg(F.count("*").alias("rows"), F.countDistinct("source_record_id").alias("ids"),
    F.sum("amount_excluding_tax").alias("amount"), F.sum("tax_amount").alias("tax"), F.sum("total_amount").alias("total"),
    F.sum("actual_line_count").alias("lines"), F.sum("actual_match_count").alias("matches")).first()
if source_metrics["rows"] != result_metrics["rows"] or result_metrics["rows"] != result_metrics["ids"]:
    raise ValueError("T&E 标准化丢票或扩行，禁止写入")
if any(source_metrics[name] != result_metrics[name] for name in ("amount", "tax", "total")):
    raise ValueError("T&E 票头金额被改写，禁止写入")
if (result_metrics["lines"] or 0) != lines.count() or (result_metrics["matches"] or 0) != matches.count():
    raise ValueError("T&E 商品或匹配集合不守恒，禁止写入")
display(spark.createDataFrame([
    ("invoice_rows", source_metrics["rows"], result_metrics["rows"]),
    ("line_rows", lines.count(), result_metrics["lines"] or 0),
    ("match_rows", matches.count(), result_metrics["matches"] or 0),
], "metric STRING, source_count BIGINT, result_count BIGINT"))
display(te_invoices_df.select(F.explode("quality_issues").alias("quality_issue")).groupBy("quality_issue").count().orderBy("quality_issue"))
enum_fields = ["invoice_type_std", "invoice_category_std", "ocr_status_std", "currency_std", "approval_status_std", "payment_status_std"]
nullable_fields = ["invoice_no", "invoice_key", "invoice_date", "traveler_id_no",
    "amount_excluding_tax", "tax_amount", "total_amount"]
field_metrics = te_invoices_df.agg(F.count("*").alias("rows"),
    *[F.count(F.when(F.col(field) == "UNKNOWN", 1)).alias(f"{field}_unknown") for field in enum_fields],
    *[F.count(F.when(F.col(field).isNull(), 1)).alias(f"{field}_null") for field in enum_fields + nullable_fields]).first()
display(spark.createDataFrame([
    (field, field_metrics["rows"], field_metrics[f"{field}_unknown"] if field in enum_fields else None,
     field_metrics[f"{field}_null"]) for field in enum_fields + nullable_fields
], "field STRING, rows BIGINT, unknown_rows BIGINT, null_rows BIGINT"))

def te_source_value(field):
    return F.get_json_object("source_invoice", f"$.{field}")

issue_details = {
    "TYPE_UNKNOWN": {"raw_type": te_source_value("invoice_type"), "raw_category": te_source_value("invoice_category")},
    "CATEGORY_UNKNOWN": {"raw_category": te_source_value("invoice_category"), "raw_type": te_source_value("invoice_type")},
    "TYPE_CATEGORY_CONFLICT": {"raw_type": te_source_value("invoice_type"), "raw_category": te_source_value("invoice_category"), "fplx": F.col("fplx")},
    "TAX_RATE_UNKNOWN": {"raw_rate": te_source_value("tax_rate")},
    "INVOICE_NUMBER_INVALID": {"raw_number": te_source_value("invoice_number")},
    "INVOICE_NUMBER_FORMAT": {"raw_number": te_source_value("invoice_number"), "raw_code": te_source_value("invoice_code")},
    "INVOICE_KEY_MISSING": {"category": F.col("invoice_category_std"), "number_length": F.length("invoice_no"), "code_length": F.length("invoice_code"), "fplx": F.col("fplx")},
    "SOURCE_KEY_DIFFERENCE": {"source_key": te_source_value("invoice_unique_key"), "computed_key": F.col("invoice_key")},
    "INVOICE_DATE_INVALID": {"raw_date": te_source_value("invoice_date")},
}
details_column = F.lit(None).cast("string")
for issue, fields in issue_details.items():
    details_column = F.when(F.col("quality_issue") == issue,
        F.to_json(F.struct(*[column.alias(name) for name, column in fields.items()]),
                  {"ignoreNullFields": "false"})).otherwise(details_column)
print("剩余问题集中分布（仅选定的安全来源字段；count为来源引用数，可重叠）")
display(te_invoices_df.withColumn("quality_issue", F.explode("quality_issues"))
    .filter(F.col("quality_issue").isin(*issue_details))
    .select("quality_issue", details_column.alias("details"))
    .groupBy("quality_issue", "details").count().orderBy("quality_issue", F.desc("count")))
print("未识别的商品行税率分布（line_rows为商品行数）")
display(te_invoices_df.select(F.explode("items").alias("item"))
    .filter(F.col("item.rate") == "UNKNOWN")
    .select(F.get_json_object("item.source_line", "$.tax_rate").alias("raw_rate"))
    .groupBy("raw_rate").agg(F.count("*").alias("line_rows")))
repeated_keys = te_invoices_df.filter(F.col("invoice_key").isNotNull()).groupBy("invoice_key").agg(
    F.count("*").alias("references"), F.countDistinct("total_amount").alias("total_variants"))
display(repeated_keys.filter(F.col("references") > 1).agg(
    F.count("*").alias("repeated_key_groups"), F.sum("references").alias("repeated_references"),
    F.count(F.when(F.col("total_variants") > 1, 1)).alias("groups_with_total_conflict")))
audit_payloads = te_invoices_df.select(F.lit("invoice").alias("scope"), F.col("source_invoice").alias("payload"))
audit_payloads = audit_payloads.unionByName(te_invoices_df.select(
    F.lit("report").alias("scope"), F.col("source_report").alias("payload")))
audit_payloads = audit_payloads.unionByName(te_invoices_df.select(
    F.lit("standard_fields").alias("scope"), F.to_json(F.struct(
        "traveler_id_no", "traveler_name", "seller_name", "seller_tax_id", "buyer_name", "buyer_tax_id",
        F.col("remark").alias("remarks"))).alias("payload")))
audit_payloads = audit_payloads.unionByName(te_invoices_df.select(F.explode("items").alias("item"))
    .select(F.lit("line").alias("scope"), F.col("item.source_line").alias("payload")))
audit_links = te_invoices_df.select(F.explode("business_links").alias("link"))
for field in ["source_match", "source_expense"]:
    audit_payloads = audit_payloads.unionByName(audit_links.select(
        F.lit(field).alias("scope"), F.col(f"link.{field}").alias("payload")))
audit_metrics = audit_payloads.groupBy("scope").agg(F.count("*").alias("payload_rows"),
    F.count(F.when(F.udf(te_sensitive_residual, "boolean")("payload"), 1)).alias("residual_rows")).collect()
print("本次来源范围的既有脱敏规则残留检查（不展示原文；不代表未知格式或旧版本隐私验收）")
display(spark.createDataFrame([(row["scope"], row["payload_rows"], row["residual_rows"]) for row in audit_metrics],
    "scope STRING, payload_rows BIGINT, residual_rows BIGINT"))
if any(row["residual_rows"] for row in audit_metrics):
    raise ValueError("T&E 标准结果仍命中既有脱敏规则，禁止写入；按scope定位，勿输出敏感明文")
print(f"T&E 写前对账通过，目标: {target_table}")
(DeltaTable.forName(spark, target_table).alias("target")
    .merge(te_invoices_df.alias("source"), F.col("target.source_record_id") == F.col("source.source_record_id"))
    .whenMatchedUpdateAll(condition=~F.col("target.record_hash").eqNullSafe(F.col("source.record_hash")))
    .whenNotMatchedInsertAll().execute())
written = spark.table(target_table).join(te_invoices_df.select("source_record_id", F.col("record_hash").alias("expected_hash")), "source_record_id")
written_metrics = written.agg(F.count("*").alias("rows"), F.count(F.when(
    ~F.col("record_hash").eqNullSafe(F.col("expected_hash")), 1)).alias("hash_differences")).first()
if written_metrics["rows"] != result_metrics["rows"] or written_metrics["hash_differences"]:
    raise ValueError("T&E 写后范围数量或摘要不一致；停止下游，已提交 MERGE 不自动回滚")
print(f"T&E 写后对账通过: {written_metrics['rows']} 张来源引用；没有删除目标旧记录")