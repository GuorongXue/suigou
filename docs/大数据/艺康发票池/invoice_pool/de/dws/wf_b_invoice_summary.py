# Databricks notebook source
# /// script
# [tool.databricks.environment]
# environment_version = "6"
# ///
# MAGIC %md
# MAGIC # WF-B(DWS) · 发票核心汇总：选用集合聚合、双轨税检14条、验真透传、占用首次初始化
# MAGIC 前置：setup/create_tables（含本表与税检/结果码参照）已执行；DWD（iih_invoice_header/item/ext）已完成本轮归并。
# MAGIC 本脚本只读 DWD 当前态写 DWS，不回头改 DWD；读取按 invoice_id 全量当前态（不做增量水位，量级与 DWD 同阶，
# MAGIC 复杂度留到确有性能问题再引入运行台账）。
# MAGIC
# MAGIC 口径与边界（均为当前已确认部分；未确认部分明确标注，不替业务下结论）：
# MAGIC - 核心 iih_invoice_summary 一票一行：票面/选用明细要素/验真/双轨税检/当前占用，下游不必再拼各来源或独立命中表（Q38/Q42/Q66）。
# MAGIC - 税检：采购侧规则1-5禁止型、6-14提示型；T&E侧规则1-5/7-13提示型，6/14不启用（附表A原文）。规则11原文类型为提示型，
# MAGIC   但采购侧默认处置是"拒绝入账"，按处置原文而非按类型默认推导，与其余提示型规则（Tax人工审核/仅前端展示）区分。
# MAGIC - 适用范围（业务已确认第5项：电票范围=通过乐企接口+历史初始化数据拿到的国家税务局的发票；非电票不参与14条税检）：
# MAGIC   leqi/excel主来源参与；主来源te但DWD已VERIFIED且证据来自leqi/excel/leqi_check时也参与，不能只按主来源排除。
# MAGIC   te无上述官方证据时不参与；来源缺失或无法识别记ERROR，不默认豁免。
# MAGIC   数电纸质票85/86不再整类排除，同样按来源及官方证据参与税检。
# MAGIC - 税检状态命名（业务已确认第8项）：仅3个业务状态triggered/not_triggered/not_applicable（命中规则的发票列示全部已触发规则，
# MAGIC   不需要unable状态）。源头或参考数据缺失导致无法判定记data_insufficient（整票DATA_INSUFFICIENT）；待业务确认记pending_confirmation
# MAGIC   （整票INCOMPLETE）；error/ERROR只给程序异常和来源未知。未获豁免的特殊税率处理由RATE_POLICY_DECISIONS配置。
# MAGIC - 读取一致性：读取DWD前核对WF-B运行台账（最近一次须为SUCCESS且无活跃RUNNING），固定三张表的Delta版本，写前再次核对。
# MAGIC - 规则1（税收分类编码与税率/征收率匹配）依赖 cstg.dgvat_tax_classification_code_mapping（客户侧同步表，我方只读）。
# MAGIC   只读CN10有效参考记录，税率与征收率任一匹配即通过；参考值冲突记TAX_REFERENCE_AMBIGUOUS。
# MAGIC   先按明细跳过1%、免税、***、扣除额大于0、2%、1.5%、5%；其余按参考值或特殊税率政策判定。
# MAGIC   业务确认：零税率、不征税按0与参考值比较，仍参与规则1；无参考值不能默认通过。
# MAGIC - 规则7/9/10仅查传统票：用分类编码确定适用范围，再检查备注字段及其内容；不校验地址真实性。
# MAGIC - 规则11仅检查非历史Excel传统票，使用乐企单张查验的含税税率标识；缺标识不推断。
# MAGIC - 待确认：规则5仍按货物单位判定，规则8仍查运输要素，未切换到新版附表口径。
# MAGIC - 规则启用开关：iih_ref_tax_rule.enabled为false的规则保留not_applicable及待确认原因，
# MAGIC   整票标为INCOMPLETE而非COMPLETED；已发现BLOCK/WARN仍保留，无已知命中时为UNKNOWN，不能视为准入通过。
# MAGIC - 占用：按Q63/Q66决议，仅在首次写入新发票时将occupancy_status初始化为FREE；已存在的占用字段本脚本永不覆盖，
# MAGIC   由WF-C受控更新；occupy_request/occupy_result仍为WF-C契约V0.1草案，未在此落地。
# MAGIC - execution_status=triggered只表示命中了程序可判定的字面条件，不等同最终税务结论；业务处置以附表A/B原文为准。

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta
from decimal import Decimal
from delta.tables import DeltaTable
from pyspark.sql import functions as F, types as T

DICTIONARY_VERSION = "invoice-summary-v12"
OFFICIAL_SOURCES = {"leqi", "excel"}

# 14条规则双轨矩阵：purchase/te_type为None表示该轨道不启用（规则6、14对T&E不启用，附表A原文"—"）
RULE_DEFINITIONS = {
    1: dict(purchase_type="block", te_type="warn"),
    2: dict(purchase_type="block", te_type="warn"),
    3: dict(purchase_type="block", te_type="warn"),
    4: dict(purchase_type="block", te_type="warn"),
    5: dict(purchase_type="block", te_type="warn"),
    6: dict(purchase_type="warn", te_type=None),
    7: dict(purchase_type="warn", te_type="warn"),
    8: dict(purchase_type="warn", te_type="warn"),
    9: dict(purchase_type="warn", te_type="warn"),
    10: dict(purchase_type="warn", te_type="warn"),
    11: dict(purchase_type="warn", purchase_action="拒绝入账", te_type="warn"),
    12: dict(purchase_type="warn", te_type="warn"),
    13: dict(purchase_type="warn", te_type="warn"),
    14: dict(purchase_type="warn", te_type=None),
}

HAN_RE = re.compile(r"[\u4e00-\u9fa5]")
INVALID_UNITS = {"批", "批次", "P", "/", "\\", "NA", "n/a"}
UNIT_EXEMPT_ELEMENTS = {"air_transport", "railway_transport", "construction_service", "passenger_transport",
    "medical_inpatient", "medical_outpatient", "medical_inpatient_item", "medical_inpatient_fee_item",
    "medical_outpatient_item", "road_toll"}
FREIGHT_TAX_CODES = ()
TAX_CODE_RE = re.compile(r"^[1-6][0-9]{18}$")
RATE_DELIMS_RE = re.compile(r"[,，、;；/|]")
PERCENT_RE = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?%$")
BARE_NUMBER_RE = re.compile(r"^-?[0-9]+(?:\.[0-9]+)?$")
KEYWORDS_RULE_13 = ("代扣代缴", "个人所得税")
PENDING_REASONS = {"RULE_DISABLED_PENDING_CONFIRMATION", "TAX_RATE_POLICY_PENDING"}
# 源头或参考数据缺失导致规则无法判定：不是程序异常，汇总为DATA_INSUFFICIENT
DATA_GAP_REASONS = {"NO_ITEM_DATA", "BUYER_FIELD_MISSING", "ORG_NAME_MISSING", "ORG_TAX_ID_MISSING", "COMPANY_AMBIGUOUS", "COMPANY_UNMAPPED",
    "ITEM_NAME_MISSING", "ITEM_MISSING_TAX_CODE", "ITEM_INVALID_TAX_CODE", "ITEM_RATE_UNPARSEABLE",
    "TAX_REFERENCE_UNRESOLVED", "TAX_REFERENCE_AMBIGUOUS", "INVOICE_NUMBER_UNRESOLVED", "DIFFERENCE_TAX_FLAG_UNAVAILABLE",
    "FREIGHT_CODE_REFERENCE_UNAVAILABLE"}
# 客户确认后只改此处：pending=待确认，match=视为匹配，mismatch=按命中处理
RATE_POLICY_DECISIONS = {"reduced_levy_1pct": "pending", "exempt": "pending"}
TREATMENT_KINDS = {"免税": "exempt", "不征税": "non_taxable", "零税率": "zero_rate"}
MAX_FRACTION_RATE = Decimal("0.3")  # Excel百分比单元格存成小数，大于此值量纲不明
RATE_TOLERANCE = Decimal("0.0005")
REDUCED_LEVY_RATE = Decimal("0.01")  # 小规模纳税人3%征收率阶段性减按1%
EMPTY_TEXTS = {"", "nan", "none", "null"}  # Excel空单元格常被写成nan


def invoice_tax_scope(header):
    """按主来源及DWD已核实的官方证据判断范围，未知来源不默认豁免。"""
    source = header.get("source_system_code")
    if source is None:
        return "unknown"
    if source in OFFICIAL_SOURCES:
        return "in_scope"
    if header.get("verify_status") == "VERIFIED" and header.get("verify_evidence_source") in OFFICIAL_SOURCES | {"leqi_check"}:
        return "in_scope"
    return "out_of_scope" if source == "te" else "unknown"

# 不规范的发票数据
def strip_category_prefix(name):
    parts = (name or "").split("*", 2)
    if len(parts) == 3 and not parts[2].strip():
                            #  第3段去空白后为空则真
        return parts[1].strip()  # 只有分类简称时按简称判断（客户C10）
    return parts[-1].strip() if len(parts) != 2 else ""
    #  反之如果长度不为2时。返回最后最后一个元素


def has_value(value):
    return str("" if value is None else value).strip().lower() not in EMPTY_TEXTS


def parse_rate_tokens(text):
    """百分比转Decimal；税收待遇保留独立标签，裸数字量纲不确定时不解析。"""
    if text is None:
        return []
    cleaned = re.sub(r"\s+", "", str(text)).replace("％", "%")
    if cleaned == "":
        return []
    values = []
    for token in RATE_DELIMS_RE.split(cleaned):
        if token in ("免税", "不征税", "零税率"):
            values.append(token)
        elif PERCENT_RE.match(token):
            values.append(Decimal(token[:-1]) / Decimal(100))
        elif BARE_NUMBER_RE.match(token):
            value = Decimal(token)
            if not Decimal("0") <= value <= MAX_FRACTION_RATE:
                return []
            values.append(value)
        else:
            return []
    return values


def parse_single_rate(text):
    values = parse_rate_tokens(text)
    return values[0] if len(values) == 1 else None


def build_reference_entry(vat_rates, levy_rates):
    if len(vat_rates) > 1 or len(levy_rates) > 1:
        return {"found": True, "ambiguous": True, "allowed_rates": []}
    candidates = [parse_rate_tokens(text) for text in (*vat_rates, *levy_rates) if has_value(text)]
    return {"found": True, "allowed_rates": list(dict.fromkeys(rate for rates in candidates for rate in rates)),
        "unparseable": any(not rates for rates in candidates)}


def classify_item_rate(item_rate, allowed_rates):
    """返回match/mismatch，或需政策口径的类型（见RATE_POLICY_DECISIONS）。"""
    if item_rate in ("不征税", "零税率"):
        item_rate = Decimal("0")
    numeric = [Decimal("0") if rate in ("不征税", "零税率") else rate for rate in allowed_rates
        if isinstance(rate, Decimal) or rate in ("不征税", "零税率")]
    if isinstance(item_rate, str):
        return "match" if item_rate in allowed_rates else TREATMENT_KINDS[item_rate]
    if any(abs(item_rate - rate) <= RATE_TOLERANCE for rate in numeric):
        return "match"
    if abs(item_rate - REDUCED_LEVY_RATE) <= RATE_TOLERANCE and any(abs(rate - Decimal("0.03")) <= RATE_TOLERANCE for rate in numeric):
        return "reduced_levy_1pct"
    return "mismatch"
# 统一14条规则统一1个函数调用接口 
# C01税收分类编码与票面税率匹配
#发票头信息 商品明细行(票面税率和分类编码) 发票业务要素 税收分类编码参考数据(参考税率、征收率)
def rule_1(header, items, elements, tax_reference):
    if not items: 
        return "error", "NO_ITEM_DATA", "无可用商品明细-->无法核对税收分类编码与税率", None
    violations, unresolved_reason, policy_kinds = [], None, {}
    for item in items:
        raw_rate = unicodedata.normalize("NFKC", str(item.get("tax_rate_expression") or "")).strip()
        item_rate = parse_single_rate(raw_rate)
        deduction = str(item.get("deduction_amount") or "").strip()
        if (raw_rate == "***" or item_rate == "免税" or
            item_rate in {Decimal("0.01"), Decimal("0.02"), Decimal("0.015"), Decimal("0.05")} or
            (BARE_NUMBER_RE.fullmatch(deduction) and Decimal(deduction) > 0)):
            continue
        code = (item.get("tax_classification_code") or "").strip()
        if not code:
            unresolved_reason = unresolved_reason or "ITEM_MISSING_TAX_CODE"
            continue
        reference = tax_reference.get(code)
        if reference and reference.get("ambiguous"):
            unresolved_reason = unresolved_reason or "TAX_REFERENCE_AMBIGUOUS"
            continue
        if not reference or not reference.get("found") or not reference.get("allowed_rates"):
            unresolved_reason = unresolved_reason or "TAX_REFERENCE_UNRESOLVED"
            continue
        if item_rate is None:
            unresolved_reason = unresolved_reason or "ITEM_RATE_UNPARSEABLE"
            continue
        outcome = classify_item_rate(item_rate, reference["allowed_rates"])
        if outcome == "match":
            continue
        if reference.get("unparseable"):
            unresolved_reason = unresolved_reason or "TAX_REFERENCE_UNRESOLVED"
            continue
        decision = "mismatch" if outcome == "mismatch" else RATE_POLICY_DECISIONS.get(outcome, "pending")
        if decision == "mismatch":
            violations.append(code)
        elif decision == "pending":
            policy_kinds[outcome] = policy_kinds.get(outcome, 0) + 1
    if violations:
        return ("triggered", "TAX_RATE_MISMATCH", f"商品税收分类编码 {violations[0]} 的税率/征收率不在参考允许范围",
            json.dumps({"codes": violations}, ensure_ascii=False))
    if unresolved_reason:
        return "error", unresolved_reason, "部分商品行无法核对税率，参考数据或票面税率表达不足以判定", None
    if policy_kinds:
        return ("error", "TAX_RATE_POLICY_PENDING", "存在未获豁免且待确认政策口径的商品行",
            json.dumps({"policy_lines": policy_kinds}, sort_keys=True))
    return "not_triggered", None, None, None


def normalize_width(text):
    return re.sub(r"[\u3000\uff01-\uff5e]+", lambda match: unicodedata.normalize("NFKC", match[0]), text or "")


def rule_2(header, items, elements, tax_reference):
    buyer_tax_id, buyer_name = header.get("buyer_tax_id"), header.get("buyer_name")
    if not has_value(buyer_tax_id) or not has_value(buyer_name):
        return "error", "BUYER_FIELD_MISSING", "缺购方税号或名称，无法核对一致性", None
    status = header.get("company_mapping_status")
    if status in ("MAPPED", "MAPPED_BY_ORG_CODE"):
        org_tax_id = header.get("company_org_tax_id")
        if not has_value(org_tax_id):
            return "error", "ORG_TAX_ID_MISSING", "机构主数据缺少税号，无法核对购方一致性", None
        if normalize_width(buyer_tax_id) != normalize_width(org_tax_id):
            return "triggered", "BUYER_TAX_ID_MISMATCH", "票面购方税号与机构主数据不一致", None
        org_name = header.get("company_org_name")
        if not has_value(org_name):
            return "error", "ORG_NAME_MISSING", "机构主数据缺少名称，无法核对购方一致性", None
        if normalize_width(org_name) != normalize_width(buyer_name):
            return "triggered", "BUYER_NAME_MISMATCH", "票面购方名称与机构主数据不一致", None
        return "not_triggered", None, None, None
    if status == "AMBIGUOUS":
        return "error", "COMPANY_AMBIGUOUS", "购方税号对应多个机构，无法判定一致性", None
    return "error", "COMPANY_UNMAPPED", "购方税号未匹配到机构主数据，无法判定一致性", None


def rule_3(header, items, elements, tax_reference):
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细", None
    missing_name = False
    for item in items:
        name = strip_category_prefix(item.get("item_name"))
        if not has_value(name):
            missing_name = True
            continue
        if name in ("办公用品", "服务费"):
            return ("triggered", "GENERIC_ITEM_NAME",
                f"商品名称去除分类前缀后仅为“{name}”", None)
    if missing_name:
        return "error", "ITEM_NAME_MISSING", "实际商品名称缺失，无法核对通用品名", None
    return "not_triggered", None, None, None


def rule_4(header, items, elements, tax_reference):
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细", None
    missing_name = False
    for item in items:
        raw_name = item.get("item_name")
        name = strip_category_prefix(raw_name)
        if not has_value(name):
            missing_name = True
            continue
        if not HAN_RE.search(name):
            return "triggered", "NON_CHINESE_ITEM_NAME", f"商品名称“{raw_name}”去除分类前缀后不含汉字", None
    if missing_name:
        return "error", "ITEM_NAME_MISSING", "商品名称缺失，无法核对是否含汉字", None
    return "not_triggered", None, None, None

# 先排除、再校验、后报错
# 数据完整性检查没有商品明细数据，直接报错NO_ITEM_DATA
# 核心校验循环，特殊处理批次，进一步校验税收分类编码
# 结果汇总
# 接收发票头信息、明细列表、要素列表、税局参考数据
def rule_5(header, items, elements, tax_reference):
    type_name = normalize_width(header.get("invoice_type_name")).strip()
    # 白名单排除
    if (header.get("invoice_query_type_code") in {"14", "51", "61"}
        or type_name in {"航空运输电子客票行程单", "铁路电子客票", "建筑服务发票", "旅客运输服务发票", "医疗服务发票",
            "通行费发票", "数电发票(通行费发票)", "道路通行费电子普通发票"}
        or any(element.get("element_type") in UNIT_EXEMPT_ELEMENTS for element in elements)
        or any(re.fullmatch(r"(?:305|612)[0-9]{16}", (item.get("tax_classification_code") or "").strip()) for item in items)):
        return "not_applicable", None, None, None
    # 数据缺失检查
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细", None
    #核心遍历与校验
    unit_hits, unresolved_reason = [], None
    for item in items:
        unit = normalize_width(item.get("unit_of_measure")).strip()
        blank = not has_value(unit)
        if blank and item.get("is_discount_line") is True:
            continue
        if not blank and unit not in INVALID_UNITS:
            continue
        code = (item.get("tax_classification_code") or "").strip()
        if unit == "批次":
            if not TAX_CODE_RE.fullmatch(code):
                unresolved_reason = unresolved_reason or ("ITEM_INVALID_TAX_CODE" if code else "ITEM_MISSING_TAX_CODE")
                continue
            if code.startswith("3"):
                continue
        unit_hits.append(code)
    if unit_hits:
        return ("triggered", "ITEM_UNIT_INVALID", "普通发票明细单位为空或为禁止值",
            json.dumps({"codes": unit_hits[:5]}, ensure_ascii=False))
    if unresolved_reason:
        return "error", unresolved_reason, "单位为批次但分类编码缺失或无效，无法判断是否为服务行", None
    return "not_triggered", None, None, None


def rule_6(header, items, elements, tax_reference):
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细", None
    if any((item.get("unit_of_measure") or "").strip() == "套" for item in items):
        return "triggered", "UNIT_SET_REQUIRES_SUPPORT", "存在计量单位为“套”的商品行，需补充支持性文件", None
    return "not_triggered", None, None, None


def traditional_invoice(header):
    if header.get("invoice_query_type_code") in {"85", "86"}:
        return False
    number = (header.get("invoice_number") or "").strip()
    if re.fullmatch(r"[0-9]{20}", number):
        return False
    if re.fullmatch(r"[0-9]{8}", number) and has_value(header.get("invoice_code")):
        return True
    return None


def check_traditional_remarks(header, items, prefixes, required, reason_code, reason, keyword_only=False):
    traditional = traditional_invoice(header)
    if traditional is False:
        return "not_applicable", None, None, None
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细，无法判断备注检查是否适用", None
    codes = [(item.get("tax_classification_code") or "").strip() for item in items]
    if not any(code.startswith(prefixes) for code in codes):
        if not all(codes):
            return "error", "ITEM_MISSING_TAX_CODE", "缺税收分类编码，无法判断备注检查是否适用", None
        return "not_applicable", None, None, None
    if traditional is None:
        return "error", "INVOICE_NUMBER_UNRESOLVED", "缺有效传统票号或发票代码，无法确认票据类型", None
    remarks = unicodedata.normalize("NFKC", header.get("remarks") or "")
    for labels in required:
        if not any(label in remarks if keyword_only else re.search(
            label + r"\s*[:=]?\s*(?!项目名称|项目地址|建筑服务发生地)\w", remarks) for label in labels):
            return "triggered", reason_code, reason, None
    return "not_triggered", None, None, None


def rule_7(header, items, elements, tax_reference):
    return check_traditional_remarks(header, items, ("305", "612"),
        (("项目地址", "建筑服务发生地"), ("项目名称",)),
        "CONSTRUCTION_ELEMENT_INCOMPLETE", "建筑服务备注缺项目地址或项目名称关键字", keyword_only=True)


def rule_8(header, items, elements, tax_reference):
    traditional = traditional_invoice(header)
    if traditional is False:
        return "not_applicable", None, None, None
    if not FREIGHT_TAX_CODES:
        return "error", "FREIGHT_CODE_REFERENCE_UNAVAILABLE", "缺货物运输税收分类编码清单，无法判断规则8适用范围", None
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细，无法判定是否为货物运输服务", None
    codes = [(item.get("tax_classification_code") or "").strip() for item in items]
    if not any(code in FREIGHT_TAX_CODES for code in codes):
        if not all(TAX_CODE_RE.fullmatch(code) for code in codes):
            return "error", "ITEM_INVALID_TAX_CODE" if all(codes) else "ITEM_MISSING_TAX_CODE", "分类编码缺失或无效，无法判定是否为货物运输服务", None
        return "not_applicable", None, None, None
    if traditional is None:
        return "error", "INVOICE_NUMBER_UNRESOLVED", "缺有效传统票号或发票代码，无法确认票据类型", None
    remarks = header.get("remarks") or ""
    if "全国" in remarks:
        return "triggered", "FREIGHT_NATIONWIDE_SUPPORT_REQUIRED", "地点为全国，请附上备查资料", None
    if not all(label in remarks for label in ("起运地", "到达地", "运输", "货物")):
        return "triggered", "FREIGHT_ELEMENT_INCOMPLETE", "货物运输备注缺起运地、到达地、运输或货物关键字", None
    return "not_triggered", None, None, None


def rule_9(header, items, elements, tax_reference):
    return check_traditional_remarks(header, items, ("501",), (("地址",),),
        "PROPERTY_ELEMENT_INCOMPLETE", "销售不动产备注缺详细地址")


def rule_10(header, items, elements, tax_reference):
    return check_traditional_remarks(header, items, ("30405020201", "30405020204", "30405020299"), (("地址",),),
        "PROPERTY_ELEMENT_INCOMPLETE", "出租不动产备注缺详细地址")


def rule_11(header, items, elements, tax_reference):
    traditional = traditional_invoice(header)
    if traditional is False:
        return "not_applicable", None, None, None
    if traditional is None:
        return "error", "INVOICE_NUMBER_UNRESOLVED", "缺有效传统票号或发票代码，无法确认票据类型", None
    flag = str(header.get("checked_tax_rate_flag") or "").strip()
    if flag not in ("0", "1", "2"):
        if header.get("source_system_code") == "excel":
            return "not_applicable", None, None, None  # 客户口径：历史Excel不参与规则 11，有乐企查验标识时仍按标识检查
        return "error", "DIFFERENCE_TAX_FLAG_UNAVAILABLE", "无有效的乐企查验含税税率标识，无法判断是否差额征税", None
    if flag != "2":
        return "not_applicable", None, None, None
    if "差额征税" not in (header.get("remarks") or ""):
        return "triggered", "DIFFERENCE_TAX_REMARK_MISSING", "查验标识为差额征税，但备注未写“差额征税”", None
    return "not_triggered", None, None, None


def rule_12(header, items, elements, tax_reference):
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细", None
    codes = [(item.get("tax_classification_code") or "").strip() for item in items]
    if any(code.startswith("601") for code in codes):
        return "triggered", "PREPAID_CARD_ITEM", "预充值类发票，需检查实际消费的发票或明细清单", None
    if not all(codes):
        return "error", "ITEM_MISSING_TAX_CODE", "缺税收分类编码，无法判断是否为预充值", None
    return "not_triggered", None, None, None


def rule_13(header, items, elements, tax_reference):
    remarks = header.get("remarks") or ""
    if all(keyword in remarks for keyword in KEYWORDS_RULE_13):
        return ("triggered", "WITHHOLDING_TAX_REMARK",
            "备注同时包含“代扣代缴”和“个人所得税”，请提供个税完税证明", None)
    return "not_triggered", None, None, None


def rule_14(header, items, elements, tax_reference):
    if not items:
        return "error", "NO_ITEM_DATA", "无可用商品明细", None
    if any("佣金" in (item.get("item_name") or "") for item in items):
        return "triggered", "COMMISSION_ITEM", "商品名称包含“佣金”，需提交佣金计算表", None
    return "not_triggered", None, None, None


RULE_FUNCTIONS = {1: rule_1, 2: rule_2, 3: rule_3, 4: rule_4, 5: rule_5, 6: rule_6, 7: rule_7, 8: rule_8,
    9: rule_9, 10: rule_10, 11: rule_11, 12: rule_12, 13: rule_13, 14: rule_14}


def classify_execution(execution_status, reason_code):
    """规则结果里的error按原因分类：数据不足、待业务确认；其余保留error作为程序异常。"""
    if execution_status == "error" and reason_code in DATA_GAP_REASONS:
        return "data_insufficient"
    if execution_status == "error" and reason_code in PENDING_REASONS:
        return "pending_confirmation"
    return execution_status


def build_tax_result(rule_no, track, rule_type, execution_status, reason_code, reason, evidence):
    if execution_status == "not_applicable":
        action = None
    elif execution_status in ("error", "data_insufficient", "pending_confirmation"):
        action = "UNKNOWN"
    elif execution_status == "not_triggered":
        action = "ALLOW"
    else:
        action = "BLOCK" if rule_type == "block" else "WARN"
    return dict(rule_no=rule_no, track=track, execution_status=execution_status, action=action,
        reason_code=reason_code, reason=reason, evidence_json=evidence)


def evaluate_tax_results(header, items, elements, tax_reference, rule_enabled):
    """返回(tax_results列表, scope)；scope=out_of_scope/unknown时tax_results为空，不参与14条税检。
    规则未启用（rule_enabled为false，如规则1待字典、规则11差额征税判定口径待评审）时不调用判定函数，
    直接记录待确认原因；聚合为INCOMPLETE，不能宣称全部检查完成。"""
    scope = invoice_tax_scope(header)
    if scope != "in_scope":
        return [], scope
    results = []
    for rule_no, definition in RULE_DEFINITIONS.items():
        if not rule_enabled.get(rule_no, False):
            execution_status, reason_code, reason, evidence = ("not_applicable", "RULE_DISABLED_PENDING_CONFIRMATION",
                "规则判定口径待确认，本轮未启用，税检尚未全部完成", None)
        else:
            execution_status, reason_code, reason, evidence = RULE_FUNCTIONS[rule_no](header, items, elements, tax_reference)
            execution_status = classify_execution(execution_status, reason_code)
        purchase_type = "block" if definition.get("purchase_action") == "拒绝入账" else definition["purchase_type"]
        results.append(build_tax_result(rule_no, "purchase", purchase_type,
            execution_status, reason_code, reason, evidence))
        if definition["te_type"] is not None:
            results.append(build_tax_result(rule_no, "te", definition["te_type"],
                execution_status, reason_code, reason, evidence))
    return results, scope


def aggregate_track(tax_results, track, scope):
    """(tax_status, tax_flag)：track条目为空时按scope区分NOT_CHECKED(确认不参与)与ERROR(范围未知)。"""
    entries = [result for result in tax_results if result["track"] == track]
    if not entries:
        if scope == "not_applicable":
            return "NOT_APPLICABLE", "UNKNOWN"
        return ("ERROR" if scope == "unknown" else "NOT_CHECKED"), "UNKNOWN"
    has_error = any(entry["execution_status"] == "error" for entry in entries)
    has_gap = any(entry["execution_status"] == "data_insufficient" for entry in entries)
    has_pending = any(entry["execution_status"] == "pending_confirmation" or entry["reason_code"] in PENDING_REASONS
        for entry in entries)
    severities = {entry["action"] for entry in entries if entry["action"]}
    # 已确定命中的禁止型不因其他规则无法判定而隐藏；无BLOCK时有无法判定则结论未定
    if "BLOCK" in severities:
        flag = "BLOCK"
    elif has_error or has_gap:
        flag = "UNKNOWN"
    elif "WARN" in severities:
        flag = "WARN"
    elif has_pending:
        flag = "UNKNOWN"
    else:
        flag = "ALLOW"
    status = "ERROR" if has_error else "DATA_INSUFFICIENT" if has_gap else "INCOMPLETE" if has_pending else "COMPLETED"
    return status, flag


def read_rule_enablement(rows):
    enabled = {}
    for row in rows:
        rule_no, value = row.get("rule_no"), row.get("enabled")
        if rule_no not in RULE_DEFINITIONS or rule_no in enabled or not isinstance(value, bool):
            raise ValueError("税检规则配置含未知/重复规则或无效开关，停止写入")
        enabled[rule_no] = value
    if set(enabled) != set(RULE_DEFINITIONS):
        raise ValueError("税检规则配置缺少必需规则，停止写入")
    return enabled


def make_rule_version(rule_enabled):
    content = json.dumps({"enabled": rule_enabled, "definitions": RULE_DEFINITIONS, "rate_policy": RATE_POLICY_DECISIONS,
        "freight_codes": sorted(FREIGHT_TAX_CODES)},
        sort_keys=True, ensure_ascii=False)
    return DICTIONARY_VERSION + ":" + hashlib.sha256(content.encode("utf-8")).hexdigest()


def latest_ready_dwd_run(run_rows, now, cooldown_hours=6):
    """只在最近一次WF-B成功且无活跃RUNNING时读取DWD，返回该次run_id。"""
    if not run_rows:
        raise RuntimeError("DWD运行台账无WF-B记录，先运行WF-B")
    if any(row["status"] == "RUNNING" and row["started_at"] >= now - timedelta(hours=cooldown_hours) for row in run_rows):
        raise RuntimeError("WF-B正在运行，等其完成后再运行DWS")
    latest = max(run_rows, key=lambda row: row["started_at"])
    if latest["status"] != "SUCCESS":
        raise RuntimeError(f"最近一次WF-B状态为{latest['status']}，不读取DWD")
    return latest["run_id"]

# COMMAND ----------

# MAGIC %md
# MAGIC ## 读取 DWD 当前态与税收分类参考表，组装选用集合

# COMMAND ----------

spark.catalog.setCurrentCatalog(CDP_CAT)

dwd_run_table = f"{STG_DB}.{DWD_RUN_TBL}"


def read_dwd_runs():
    return [row.asDict() for row in spark.table(dwd_run_table).filter(F.col("workflow") == "WF-B")
        .select("run_id", "status", "started_at").collect()]


def read_pinned(table):
    version = int(DeltaTable.forName(spark, table).history(1).select("version").first()["version"])
    return spark.read.option("versionAsOf", version).table(table), version


dwd_run_id = latest_ready_dwd_run(read_dwd_runs(), datetime.now())
header_df, header_version = read_pinned(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}")
item_source, item_version = read_pinned(f"{DWD_DB}.{DWD_INVOICE_ITEM_TBL}")
element_source, element_version = read_pinned(f"{DWD_DB}.{DWD_INVOICE_ELEMENT_TBL}")
item_df = item_source.filter("is_selected = true")
element_df = element_source.filter("is_selected = true")
print(f"读取DWD：WF-B运行{dwd_run_id}，票头v{header_version}/明细v{item_version}/要素v{element_version}")
org_df = spark.table(f"{STG_DB}.{ORG_REF_TBL}").select(
    F.col("company_code"), F.col("org_name").alias("company_org_name"), F.col("nsrsbh").alias("company_org_tax_id"))
check_df, _ = read_pinned(f"{CSTG_DB}.{CSTG_LEQI_CHECK_TBL}")
checked_flags = (check_df.filter(F.col("found") & F.col("invoice_key").isNotNull())
    .withColumn("checked_tax_rate_flag", F.trim(F.get_json_object("safe_payload", "$.hsslbz")))
    .groupBy("invoice_key").agg(F.collect_set("checked_tax_rate_flag").alias("flags"))
    .select("invoice_key", F.when(F.size("flags") == 1, F.element_at("flags", 1)).alias("checked_tax_rate_flag")))

tax_reference_table = f"cdp_prod.{CSTG_DB}.{TAX_CLASSIFICATION_REF_TBL}"
tax_reference_version = int(DeltaTable.forName(spark, tax_reference_table).history(1)
    .select("version").first()["version"])
tax_reference_df = spark.read.option("versionAsOf", tax_reference_version).table(tax_reference_table)
tax_reference_rows = (tax_reference_df
    .filter((F.col("is_del") == 0) & (F.col("company_code") == "CN10"))
    .groupBy(F.col("sphfwssflhbbm").alias("merged_tax_category_code"))
    .agg(F.collect_set("zzssl").alias("vat_rates"), F.collect_set("zsl").alias("levy_rates")).collect())
# serverless 不支持 SparkContext.broadcast，闭包捕获普通dict（规模=分类编码数，约四千）
tax_reference_map = {(row["merged_tax_category_code"] or "").strip(): build_reference_entry(row["vat_rates"], row["levy_rates"])
    for row in tax_reference_rows if (row["merged_tax_category_code"] or "").strip()}
print(f"税收分类参考：版本{tax_reference_version}，{len(tax_reference_map)}个编码，"
    f"歧义{sum(1 for entry in tax_reference_map.values() if entry.get('ambiguous'))}个，无可解析税率{sum(1 for entry in tax_reference_map.values() if not entry['allowed_rates'] and not entry.get('ambiguous'))}个")

rule_enabled = read_rule_enablement([row.asDict() for row in
    spark.table(f"{DWS_DB}.{REF_TAX_RULE_TBL}").select("rule_no", "enabled").limit(15).collect()])
if rule_enabled.get(1) and not any(entry["allowed_rates"] for entry in tax_reference_map.values()):
    raise RuntimeError("税检规则1已启用，但CN10无可用税率或征收率参考；停止发布，请核对参考表同步")
print(f"规则启用开关：{rule_enabled}")

ITEM_FIELDS = ("item_name", "unit_of_measure", "quantity", "unit_price", "tax_classification_code",
    "tax_rate_expression", "tax_rate_decimal", "amount_excluding_tax", "tax_amount", "deduction_amount")
ELEMENT_FIELDS = ("element_type", "construction_service_location", "construction_project_name",
    "departure_location", "arrival_location", "transport_vehicle_type", "transport_vehicle_number",
    "transported_goods_name", "property_address", "vehicle_plate_number", "passage_start_date", "passage_end_date")

rule_item_fields = (*ITEM_FIELDS, "is_discount_line")
items_grouped = (item_df.select("invoice_id", F.struct(*[F.col(name) for name in rule_item_fields]).alias("item"))
    .groupBy("invoice_id").agg(F.sort_array(F.collect_list("item")).alias("rule_items")))
elements_grouped = (element_df.select("invoice_id", F.struct(*[F.col(name) for name in ELEMENT_FIELDS]).alias("element"))
    .groupBy("invoice_id").agg(F.sort_array(F.collect_list("element")).alias("business_elements")))
item_struct_type = T.StructType([item_df.schema[name] for name in rule_item_fields])
element_struct_type = T.StructType([element_df.schema[name] for name in ELEMENT_FIELDS])

HEADER_PASSTHROUGH = ("invoice_id", "invoice_key", "invoice_number", "invoice_code", "invoice_date",
    "invoice_query_type_code", "invoice_document_type_code", "invoice_type_name", "is_blue_invoice",
    "source_system_code", "seller_tax_id", "seller_name", "buyer_tax_id", "buyer_name", "amount_excluding_tax",
    "tax_amount", "total_amount", "currency_code", "remarks", "company_code", "company_mapping_status", "company_org_name", "company_org_tax_id",
    "official_invoice_status_code", "official_abnormal_status", "red_lock_flag", "official_status_checked_at",
    "verify_status", "verify_basis", "verify_evidence_source", "verify_evidence_loaded_at",
    "duplicate_status", "duplicate_report_numbers", "completeness", "checked_tax_rate_flag")

joined = (header_df.join(org_df, "company_code", "left")
    .join(checked_flags, "invoice_key", "left")
    .join(items_grouped, "invoice_id", "left")
    .join(elements_grouped, "invoice_id", "left")
    .withColumn("rule_items", F.coalesce(F.col("rule_items"), F.array().cast(T.ArrayType(item_struct_type))))
    .withColumn("items", F.transform("rule_items", lambda item: item.dropFields("is_discount_line")))
    .withColumn("business_elements",
        F.coalesce(F.col("business_elements"), F.array().cast(T.ArrayType(element_struct_type)))))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 逐票计算税检（UDF：输入票头结构体+选用明细/要素数组，输出双轨状态/结论与分项结果）

# COMMAND ----------

TAX_RESULT_TYPE = T.StructType([
    T.StructField("rule_no", T.IntegerType()), T.StructField("track", T.StringType()),
    T.StructField("execution_status", T.StringType()), T.StructField("action", T.StringType()),
    T.StructField("reason_code", T.StringType()), T.StructField("reason", T.StringType()),
    T.StructField("evidence_json", T.StringType()),
])
TAX_SUMMARY_TYPE = T.StructType([
    T.StructField("tax_status_purchase", T.StringType()), T.StructField("tax_status_te", T.StringType()),
    T.StructField("tax_flag_purchase", T.StringType()), T.StructField("tax_flag_te", T.StringType()),
    T.StructField("tax_results", T.ArrayType(TAX_RESULT_TYPE)),
])


def make_summarize_invoice(tax_reference_map, rule_enabled):
    def summarize_invoice(header_row, items_rows, elements_rows):
        header = header_row.asDict(recursive=True) if hasattr(header_row, "asDict") else header_row
        items = [item.asDict(recursive=True) if hasattr(item, "asDict") else item for item in (items_rows or [])]
        elements = [element.asDict(recursive=True) if hasattr(element, "asDict") else element
            for element in (elements_rows or [])]
        tax_results, scope = evaluate_tax_results(header, items, elements, tax_reference_map, rule_enabled)
        tax_status_purchase, tax_flag_purchase = aggregate_track(tax_results, "purchase", scope)
        tax_status_te, tax_flag_te = aggregate_track(tax_results, "te", scope)
        return dict(tax_status_purchase=tax_status_purchase, tax_status_te=tax_status_te,
            tax_flag_purchase=tax_flag_purchase, tax_flag_te=tax_flag_te, tax_results=tax_results)
    return summarize_invoice


summarize_udf = F.udf(make_summarize_invoice(tax_reference_map, rule_enabled), TAX_SUMMARY_TYPE)
evaluated = (joined.withColumn("tax_summary",
        summarize_udf(F.struct(*[F.col(name) for name in HEADER_PASSTHROUGH]), F.col("rule_items"), F.col("business_elements")))
    .withColumn("tax_status_purchase", F.col("tax_summary.tax_status_purchase"))
    .withColumn("tax_status_te", F.col("tax_summary.tax_status_te"))
    .withColumn("tax_flag_purchase", F.col("tax_summary.tax_flag_purchase"))
    .withColumn("tax_flag_te", F.col("tax_summary.tax_flag_te"))
    .withColumn("tax_results", F.col("tax_summary.tax_results"))
    .drop("tax_summary"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 写入（occupancy_* 仅插入时初始化为FREE，更新永不覆盖，由WF-C受控更新）

# COMMAND ----------

import uuid

ETL_BATCH_ID = f"DWSB-{get_beijing_time(fmt='%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
summary_schema = spark.table(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}").schema

result = (evaluated
    .withColumn("rule_version", F.lit(make_rule_version(rule_enabled)))
    .withColumn("tax_reference_version", F.lit(str(tax_reference_version)))
    .withColumn("etl_batch_id", F.lit(ETL_BATCH_ID))
    .withColumn("tax_checked_at", F.current_timestamp()))
result = result.withColumn("tax_input_hash", F.sha2(F.to_json(F.struct(*[
    F.col(name) for name in HEADER_PASSTHROUGH + ("rule_items", "business_elements", "rule_version", "tax_reference_version")
]), options={"ignoreNullFields": "false"}), 256))
result = result.withColumn("publication_status", F.lit("READY"))
content_fields = [field.name for field in summary_schema.fields
    if field.name not in {"occupancy_status", "occupy_source", "occupy_doc_id", "occupy_request_id",
        "occupied_at", "occupancy_version", "occupancy_event_id",
        "data_version", "published_at", "created_at", "updated_at", "is_deleted", "record_hash",
        "etl_batch_id", "tax_checked_at"}]
result = result.withColumn("record_hash", F.sha2(F.to_json(F.struct(*content_fields),
    options={"ignoreNullFields": "false"}), 256))
result = (result
    .withColumn("data_version", F.col("record_hash"))
    .withColumn("published_at", F.current_timestamp())
    .withColumn("created_at", F.current_timestamp())
    .withColumn("updated_at", F.current_timestamp())
    .withColumn("is_deleted", F.lit(False))
    .withColumn("occupancy_status", F.lit("FREE"))
    .withColumn("occupy_source", F.lit(None).cast(T.StringType()))
    .withColumn("occupy_doc_id", F.lit(None).cast(T.StringType()))
    .withColumn("occupy_request_id", F.lit(None).cast(T.StringType()))
    .withColumn("occupancy_event_id", F.lit(None).cast(T.StringType()))
    .withColumn("occupied_at", F.lit(None).cast(T.TimestampType()))
    .withColumn("occupancy_version", F.lit(0).cast(T.LongType()))
    .select(*summary_schema.fieldNames()))

if result.schema.simpleString() != summary_schema.simpleString():
    raise ValueError("iih_invoice_summary 输出与统一字段契约不一致，停止写入")
check = result.agg(F.count("*").alias("rows"), F.countDistinct("invoice_id").alias("invoices")).first()
if check["rows"] != check["invoices"]:
    raise ValueError("iih_invoice_summary 输出主键重复，停止写入")
if latest_ready_dwd_run(read_dwd_runs(), datetime.now()) != dwd_run_id:
    raise ValueError("读取期间DWD有新的WF-B运行，本次结果作废，请重新运行")

update_set = {name: f"source.{name}" for name in summary_schema.fieldNames()
    if name not in {"invoice_id", "occupancy_status", "occupy_source", "occupy_doc_id", "occupy_request_id",
        "occupied_at", "occupancy_version", "occupancy_event_id", "created_at"}} | {
    "source_invoice_key": "source.source_invoice_key"}
(DeltaTable.forName(spark, f"{DWS_DB}.{INVOICE_SUMMARY_TBL}").alias("target")
    .merge(result.alias("source"), "target.invoice_id = source.invoice_id")
    .whenMatchedUpdate(condition="NOT (target.record_hash <=> source.record_hash)", set=update_set)
    .whenNotMatchedInsertAll()
    .execute())
print(f"DWS核心汇总写入完成：{check['rows']}票，批次{ETL_BATCH_ID}，DWD运行{dwd_run_id}")
display(spark.table(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}")
    .groupBy("tax_status_purchase", "tax_status_te", "tax_flag_purchase", "tax_flag_te").count())