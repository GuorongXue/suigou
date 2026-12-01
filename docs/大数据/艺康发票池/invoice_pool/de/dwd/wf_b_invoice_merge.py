# Databricks notebook source
# MAGIC %md
# MAGIC # WF-B · 三来源归并、补全、业务查重、官方证据验真及状态快照连接
# MAGIC 先运行 setup/create_tables（含状态/查验/台账表）。可被外部系统触发：同输入重跑结果不变，
# MAGIC 运行台账（iih_ops_dwd_run）可按 run_id 核对状态；6小时内存在 RUNNING 记录时拒绝并发运行。
# MAGIC 无运行参数：模式由台账自动裁定——无同字典版本SUCCESS/主体参照版本变化/DWD为空/上轮全局守恒失败时自动全量，否则增量。
# MAGIC 增量语义：只重新评估“三源CSTG/状态表/查验表水位后有变化”的票；未处理票保留上次归并结果，
# MAGIC 其参照版本为其最后归并时版本；全局守恒检查兼盖CSTG删除，不符即停（FAILED=ConservationError）下一轮自动全量重建；
# MAGIC 真实来源删除/身份纠正会被全量“不自动删票”护栏再次拦停，仍需人工裁决，不静默自愈。
# MAGIC 定向单票查验常开且无票数上限：对无乐企来源、上轮仍有业务待解决原因的票，且含T&E引用（T&E新票直接纳入）或上轮查验返回查无/不一致/非本单位的Excel票，逐票调用官方查验；三源归并范围不变，
# MAGIC 入参为票键/购方/日期/票种/来源金额（金额口径见查验文档；同票来源取值不一致时逐组合尝试，票类未知的20位号码按81/82尝试）。
# MAGIC 官方事实：有乐企来源取乐企，否则取查验命中票面。票头字段以官方值为准，商品/要素组官方有内容即选用（查验组记为leqi_check）；
# MAGIC 其他来源与官方不同记 OFFICIAL_CORRECTION:<字段>（只留痕，不进复核状态），来源原值保留在来源引用、各来源商品组和验真明细。
# MAGIC 结果落 leqi_invoice_check 幂等缓存，查无/不一致/异常(EXC)不等于假票；缓存只避免短期内对同票重复外调。
# MAGIC 验真：有官方事实即票级VERIFIED，各来源逐条对照（不一致记该来源CONFLICT）；无官方事实时Excel按既有约定免验、OCR源对照Excel，冲突即CONFLICT；
# MAGIC 乐企/查验证据金额按接口文档“单位：元”视为CNY；Excel证据仍以自带币种为准。验真通过不等于当前有效/可占用/税检通过。
# MAGIC 查重：TE同票键跨报销单/重复引用，及同号码+开票日期+价税合计指纹（覆盖无可靠票键的票）。
# MAGIC WF-E 乐企状态刷新已停用；兼容列保留为空，不默认正常。Excel 自带票面状态和红蓝关联继续保留。
# MAGIC 红蓝关联：池内红字发票按“原蓝字发票号码”关联蓝票（仅 20 位数电号，传统号码跨代码会重号不关联），
# MAGIC 蓝票票头写入 linked_red_invoice_count / linked_red_total_amount / reversal_derived_type（全额或部分冲红），不覆盖来源冲销标志；
# MAGIC 红字票本轮变化时对应蓝票一并重评。Excel 红字票无“对应蓝票号”字段，无法关联。
# MAGIC 可靠票键只是匹配候选；缺键/非增值税按来源身份保留；来源引用全部保留，关键差异不静默消除。
# MAGIC 商品/要素保留各来源组用 is_selected 指定当前组；子表只删本轮处理票的派生旧行，不动其他票。
# MAGIC 要素复核仅针对选中组的业务要素；附加信息/标签的未映射计数仍保留，但不单独触发整票复核。
# MAGIC ELEMENT_MAPPING_REQUIRED 是我方字典待适配（非票据问题）：留在 review_reasons 供开发统计，不改变 review_status。
# MAGIC T&E未采集的金额与商品信息不单独触发复核；完整度仍描述字段可用性，验真不足不等于数据错误或已验真。
# MAGIC review_status 仅表示初次加工分流；存量人工状态票被本轮覆盖前会拦截报错。
# MAGIC 三表非跨表原子事务；全部完成并写后核对+全局守恒通过才返回成功，运行中下游不得读半成品。

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

import hashlib
import json
import re
import unicodedata
import uuid
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from delta.tables import DeltaTable
from pyspark.sql import Window, functions as F, types as T

DICTIONARY_VERSION = "invoice-business-v39"
LOOKUP_WORKERS = 4  # 查验并发线程数：只影响吞吐，不限制查验票数；8时乐企网关大量返回500
LOOKUP_FLUSH_SIZE = 500  # 每批落缓存，中途失败不丢已得结果
LOOKUP_PROBE_SIZE = 10  # 探针样本量：只用于诊断接口口径，不影响业务查验
LOOKUP_PROBE_MIN_SAMPLES = 5  # 样本不足不判定，不拦截
LOOKUP_PROBE_PASS_RATE = 0.5  # 乐企已有票的查验通过率低于此值视为接口口径有问题，跳过本轮外调
LOOKUP_RETRY_DAYS = 7  # 查无/不一致重试间隔天数
LOOKUP_ERROR_RETRY_HOURS = 1  # 网关/解码异常重试间隔，避免故障期每轮重复外调
LOOKUP_RETRY_WORKERS = 2  # 未命中票复查的并发数，低于主轮以区分限流与真实结果
LOOKUP_RETRY_CODES = {"EXC", "02", "03", "04", "09"}  # 主轮未命中的返回码，落缓存前降并发复查
LOOKUP_CODE_RANK = {"EXC": 0, "03": 1, "02": 2, "09": 3, "04": 4}  # 多次尝试未命中时保留的返回码优先级，越小越优先
LOOKUP_DEFINITE_CODES = {"02", "03", "04", "09"}  # 官方的明确否定结果才计入重试次数，网关异常不计
LOOKUP_MAX_ATTEMPTS = 3  # 单票明确否定累计次数上限，达到后不再自动重查；调整LOOKUP_RULES_CHANGED_AT后次数重算
LOOKUP_MAX_ERRORS = 5  # 单票网关异常累计次数上限，避免持续失败的票每小时重试；规则调整时间后重算
LOOKUP_ALL_BUYERS_MAX = 0  # T&E购方未知时逐个尝试的主体上限，0=关闭：2026-11-11实测224张×14主体约8700次调用命中0
LOOKUP_RULES_CHANGED_AT = datetime(2026, 11, 11, 15, 30)  # 查验规则（入参、复查低并发）调整时间，此前的未命中结果不再届重试间隔
# 票种代码和官方名称读 iih_ref_fplx（仅 fplx、fplx_name 两列）；表里没有的规则写在这里，调整时直接改
# amount_basis：查验开票金额口径 total=价税合计/amount=不含税（文档V1.023 1.3、V1.018起83传价税合计）；
# jym：须传校验码后六位；fpdm：须传发票代码（非20位数电号码）；digital：20位数电号码票种（票种未知时逐类尝试）；
# excel_aliases：Excel fppz_name 中与参照表官方名称不同的写法→查询码，只登记有证据的名称：2026-11-09 fppz_name全量普查与乐企同票交叉
# （数电发票（通行费发票）299/299为82）；道路通行费电子普通发票与乐企无交叉证据，未映射，不猜码
FPLX_RULES = dict(
    amount_basis={"81": "total", "82": "total", "51": "total", "61": "total", "83": "total", "84": "total",
        "15": "total", "88": "total", "01": "amount", "02": "amount", "03": "amount", "08": "amount",
        "85": "amount", "87": "amount"},
    jym={"04", "10", "11", "14", "86"},
    fpdm={"01", "02", "03", "04", "08", "10", "11", "14", "15", "85", "86", "87", "88"},
    digital=["51", "61", "81", "82", "83", "84"],
    sum_total={"61"},  # 乐企航空票906/906价税合计=合计金额+合计税额，Excel合计有少计50-100的，金额加税额作备选入参
    excel_aliases={
        "增值税普通发票（卷式）": "11",
        "数电发票（增值税专用发票）": "81", "数电票（增值税专用发票）": "81",
        "数电发票（普通发票）": "82", "数电票（普通发票）": "82", "数电发票（通行费发票）": "82",
        "数电纸质发票（增值税专用发票）": "85", "数电纸质发票（普通发票）": "86",
        "数电发票（铁路电子客票）": "51", "数电票（铁路电子客票）": "51",
        "数电发票（航空运输电子客票行程单）": "61", "数电票（航空运输电子客票行程单）": "61",
        "数电发票（二手车销售统一发票）": "84",
    })
# 查验接口返回码→问题原因（文档：02查无数据/03查验不一致/04此发票非本单位开具或取得）；01失败/异常按待重试
CHECK_OUTCOME_REASONS = {"02": "OFFICIAL_CHECK_NOT_FOUND", "03": "OFFICIAL_CHECK_MISMATCH",
    "04": "OFFICIAL_CHECK_NOT_OWN_INVOICE"}
# 查验票面要素组（能力文档票面样例）；未映射属性只计数不存值
CHECK_ELEMENT_PATHS = ["tdys", "lkysfwtdysList", "cpyfpmxbList", "bdcjyzltdysList", "txftdysList",
    "hwysfwtdysList", "fjysxx", "fpbqMap", "jzfwtdys", "jzfwtdysList", "bdcxsfwtdysList", "dsccstdys",
    "ylfwzytdys", "ylfwzytdysList", "ylfwzysftdysList", "ylfwmztdys", "ylfwmztdysList", "tljhlhsgjtdys", "esctdys"]
CHECK_ITEM_KEYS = ["xh", "mxxh", "xmmc", "mc", "ggxh", "dw", "fpjysl", "sl", "fpjydj", "dj",
    "slv", "sl1", "je", "se", "sphfwssflhbbm", "spbm", "kce", "spfwjc", "hwhyslwfwmc"]


class ConservationError(ValueError):
    """全局守恒不符（疑似CSTG删除/身份纠正）：台账记录后下一轮自动强制全量。"""


AUTOMATIC_REVIEW_STATUSES = {"NOT_REQUIRED", "AUTO_PENDING", "PENDING_INPUT", "MAPPING_PENDING"}
# 我方字典/程序待适配的原因：保留在 review_reasons 供开发待办统计，不驱动业务 review_status
TECHNICAL_REASONS = {"ELEMENT_MAPPING_REQUIRED"}
# 不影响唯一性/占用/税检的校验原因（票种查询码只用于我们向乐企查验，票种名称已保留；名称/备注文本差异不影响计算）：
# 仍记录在 review_reasons，不驱动 review_status，也不触发定向查验
NON_BLOCKING_REASONS = {"TYPE_MAPPING_REQUIRED", "TYPE_CODE_VARIANTS"}
NON_BLOCKING_PREFIXES = ("FIELD_VARIANTS:",)
SOURCE_PRIORITY = {"leqi": 0, "excel": 1, "te": 2}
LEGACY_TAX_ID = re.compile(r"^[0-9]{6}[0-9A-Z]{9}$")  # 15位旧税号：6位登记机关+9位组织机构码
OFFICIAL_SOURCES = {"leqi", "excel"}
SOURCE_TABLES = {"leqi": CSTG_LEQI_TBL, "excel": CSTG_EXCEL_TBL, "te": CSTG_TE_TBL}
# 已停用状态刷新；保留快照列兼容下游，重建后为空
OFFICIAL_STATUS_JOIN_FIELDS = ("official_invoice_status_code", "official_abnormal_status",
    "red_lock_flag", "official_usage_status", "official_registration_status", "official_status_checked_at")
# 红蓝关联列由评估后按原蓝字号码连接池内红字票填入，不进逐票评估 UDF
REVERSAL_FIELDS = ("linked_red_invoice_count", "linked_red_total_amount", "reversal_derived_type")


def classify_reversal(red_total_abs, blue_total):
    """池内红字票金额合计覆盖蓝票金额为全额冲红，否则部分；无关联红字票返回None。"""
    if red_total_abs is None or float(red_total_abs) <= 0:
        return None
    if blue_total is None:
        return "UNKNOWN"
    return "FULL" if float(red_total_abs) + 0.005 >= abs(float(blue_total)) else "PARTIAL"

HEADER_MAPPING = {
    "leqi": {
        "invoice_number": "invoice_no", "invoice_code": "fpdm", "invoice_date": "kprq", "invoice_datetime": "kprq",
        "invoice_query_type_code": "fplx", "invoice_document_type_code": "fppz_dm",
        "special_element_type_code": "tdyslx_dm", "referenced_blue_invoice_number": "red_blue_ref",
        "seller_tax_id": "seller_nsrsbh", "seller_name": "seller_name",
        "buyer_tax_id": "buyer_nsrsbh", "buyer_name": "buyer_name",
        "amount_excluding_tax": "amount", "tax_amount": "tax", "total_amount": "total", "remarks": "remark",
    },
    "excel": {
        "invoice_number": "invoice_no", "invoice_code": "fpdm", "invoice_date": "kprq",
        "invoice_datetime": "source_header.issue_datetime",
        "invoice_document_type_code": "fppz_dm", "invoice_type_name": "fppz_name",
        "seller_tax_id": "seller_nsrsbh", "seller_name": "seller_name",
        "buyer_tax_id": "buyer_nsrsbh", "buyer_name": "buyer_name",
        "amount_excluding_tax": "amount", "tax_amount": "tax", "total_amount": "total",
        "currency_code": "source_header.currency", "remarks": "remark",
    },
    "te": {
        "invoice_number": "invoice_no", "invoice_code": "invoice_code", "invoice_date": "invoice_date",
        "invoice_query_type_code": "fplx", "invoice_type_name": "invoice_type_std",
        "seller_tax_id": "seller_tax_id", "seller_name": "seller_name",
        "buyer_tax_id": "buyer_tax_id", "buyer_name": "buyer_name",
        "amount_excluding_tax": "amount_excluding_tax", "tax_amount": "tax_amount", "total_amount": "total_amount",
        "currency_code": "currency_std", "remarks": "remark",
    },
}
ITEM_MAPPING = {
    "line_number": "xh", "item_name": "name", "specification": "spec", "unit_of_measure": "unit",
    "quantity": "qty", "unit_price": "price", "tax_rate_expression": "rate",
    "amount_excluding_tax": "amount", "tax_amount": "tax", "tax_classification_code": "tax_code",
    "deduction_amount": "kce",
}
ITEM_EXTRA_MAPPING = {
    "excel": {"total_amount": "source_line.total_amount", "discount_amount": "source_line.discount_amount",
        "line_type": "source_line.line_type", "special_business_type": "source_line.special_business_type",
        "tax_classification_name": "source_line.tax_category_name"},
    "te": {"source_line_id": "invoice_line_id", "is_discount_line": "is_discount_line"},
    "leqi": {},
}
ELEMENT_TYPE_MAPPING = {
    "tdys": "special_invoice_elements", "lkysfwtdysList": "passenger_transport",
    "cpyfpmxbList": "refined_oil", "bdcjyzltdysList": "property_transaction_or_lease",
    "txftdysList": "road_toll", "hwysfwtdysList": "freight_transport",
    "fjysxx": "additional_invoice_elements", "fpbqMap": "invoice_labels",
    "jzfwtdys": "construction_service", "jzfwtdysList": "construction_service",
    "bdcxsfwtdysList": "property_transaction_or_lease", "esctdys": "used_vehicle_sale",
    "dsccstdys": "vehicle_vessel_tax_collection", "tljhlhsgjtdys": "agricultural_machinery",
    "ylfwzytdys": "medical_inpatient", "ylfwzytdysList": "medical_inpatient_item",
    "ylfwzysftdysList": "medical_inpatient_fee_item", "ylfwmztdys": "medical_outpatient",
    "ylfwmztdysList": "medical_outpatient_item",
    "铁路电子客票": "railway_transport", "航空运输电子客票行程单": "air_transport",
    "通行费数电发票": "road_toll", "不动产经营租赁服务": "property_transaction_or_lease",
    "旅客运输服务": "passenger_transport", "货物运输服务": "freight_transport",
    "建筑服务": "construction_service", "二手车销售统一发票": "used_vehicle_sale",
    "机动车销售统一发票": "vehicle_sale",
}
SUPPLEMENTARY_ELEMENT_TYPES = {"additional_invoice_elements", "invoice_labels"}
ATTRIBUTE_MAPPING = {
    "jzfwfsd": "construction_service_location", "jzxmmc": "construction_project_name",
    "qyd": "departure_location", "ddd": "arrival_location", "ysgjzl": "transport_vehicle_type",
    "ysgjph": "transport_vehicle_number", "yshwmc": "transported_goods_name",
    "bdczldz": "property_address", "cphm": "vehicle_plate_number",
    "txrqq": "passage_start_date", "txrqz": "passage_end_date",
}
EXCEL_ATTRIBUTE_MAPPING = {
    ("铁路电子客票", "origin"): "departure_location",
    ("铁路电子客票", "destination"): "arrival_location",
    ("航空运输电子客票行程单", "origin"): "departure_location",
    ("航空运输电子客票行程单", "destination"): "arrival_location",
    ("通行费数电发票", "toll_date_from"): "passage_start_date",
    ("通行费数电发票", "toll_date_to"): "passage_end_date",
    ("通行费数电发票", "vehicle_no"): "transport_vehicle_number",
    ("通行费数电发票", "vehicle_type"): "transport_vehicle_type",
    ("不动产经营租赁服务", "车牌号"): "vehicle_plate_number",
    ("旅客运输服务", "origin"): "departure_location",
    ("旅客运输服务", "destination"): "arrival_location",
    ("旅客运输服务", "vehicle_type"): "transport_vehicle_type",
    ("货物运输服务", "cargo_name"): "transported_goods_name",
    ("货物运输服务", "origin"): "departure_location",
    ("货物运输服务", "destination"): "arrival_location",
    ("货物运输服务", "vehicle_no"): "transport_vehicle_number",
    ("货物运输服务", "vehicle_type"): "transport_vehicle_type",
    ("建筑服务", "project_address"): "construction_service_location",
    ("建筑服务", "project_name"): "construction_project_name",
    ("二手车销售统一发票", "车牌照号"): "vehicle_plate_number",
}
EXCEL_ATTRIBUTE_METADATA_FIELDS = {
    "attribute_group", "attribute_id", "attribute_seq", "batch_id", "created_at", "entity_code",
    "source_file", "source_row_no", "source_sheet", "source_sheet_family",
}
MONEY_FIELDS = {"amount_excluding_tax", "tax_amount", "total_amount"}
AS_OF_DATE = datetime.strptime(get_beijing_time(), "%Y%m%d").date()
BUSINESS_HEADER_FIELDS = list(HEADER_MAPPING["leqi"]) + ["invoice_type_name", "is_blue_invoice", "currency_code"]
IDENTITY_FIELDS = ("buyer_tax_id", "seller_tax_id", "invoice_date")
IDENTITY_ISSUES = {"SOURCE_BUSINESS_KEY_CONFLICT", "INVOICE_KEY_SOURCE_DIFFERENCE", "TYPE_CATEGORY_CONFLICT"}
OFFICIAL_CORRECTION_PREFIX = "OFFICIAL_CORRECTION:"  # 官方值已纠正来源差异，仅留痕，不进业务复核状态
TEXT_COMPARE_FIELDS = {"seller_name", "buyer_name", "remarks", "invoice_type_name"}
TAX_ID_FIELDS = {"seller_tax_id", "buyer_tax_id"}  # 自然人/个体户税号各来源按不同格式掩码（乐企全*、Excel 10个*、我方 8个*），比较只看首尾可见位
REMARK_PRIORITY = {"excel": 0, "leqi": 1, "leqi_check": 1, "te": 2}  # 业务约定：备注不一致时Excel优先


ITEM_REQUIRED_FIELDS = ("item_name", "amount_excluding_tax", "tax_amount", "tax_rate_expression")
ITEM_SOURCE_QUALITY_ISSUES = {"SOURCE_LINE_COUNT_DIFFERENCE", "LINE_HEADER_AMOUNT_DIFFERENCE",
    "LINE_HEADER_TAX_DIFFERENCE", "LINE_HEADER_TOTAL_DIFFERENCE"}


def item_group_issues(record):
    """商品组具体问题码：缺必填字段、来源明细质量差异、商品合计与票头差异分开报，供复核分诊。"""
    items = record.get("standard_items") or []
    issues = set()
    if any(item.get(name) in (None, "", "UNKNOWN") for item in items for name in ITEM_REQUIRED_FIELDS):
        issues.add("SELECTED_ITEMS_FIELD_MISSING")
    if ITEM_SOURCE_QUALITY_ISSUES.intersection(record["source_reference"].get("source_quality_issues") or []):
        issues.add("SELECTED_ITEMS_SOURCE_QUALITY_DIFFERENCE")
    for field in ("amount_excluding_tax", "tax_amount"):
        values = [item.get(field) for item in items]
        if items and all(value is not None for value in values) and record.get(field) is not None \
                and abs(sum(values, Decimal(0)) - record[field]) > Decimal("0.01"):
            issues.add("SELECTED_ITEMS_SUM_DIFFERENCE:" + field)
    return issues


def item_group_score(record):
    items = record.get("standard_items") or []
    if not items:
        return (0, 0, Decimal(0), 0)
    filled = sum(item.get(name) not in (None, "", "UNKNOWN") for item in items for name in ITEM_REQUIRED_FIELDS)
    issues = item_group_issues(record)
    complete = "SELECTED_ITEMS_FIELD_MISSING" not in issues
    consistent = not (issues - {"SELECTED_ITEMS_FIELD_MISSING"})
    return (int(consistent), int(complete), Decimal(filled) / (len(items) * len(ITEM_REQUIRED_FIELDS)),
        int(record["source_system_code"] in {"leqi", "excel"}))


def business_elements(record):
    return [element for element in record.get("standard_elements") or []
        if element.get("element_type") not in SUPPLEMENTARY_ELEMENT_TYPES]


def item_group_sums(record):
    """商品组对比口径：行数与金额/税额合计（缺值按0），用于标记官方组纠正了其他来源商品。"""
    items = record.get("standard_items") or []
    return (len(items), *(sum((item.get(field) or Decimal(0) for item in items), Decimal(0)).quantize(Decimal("0.01"))
        for field in ("amount_excluding_tax", "tax_amount")))


def select_source_groups(records, result, reasons, identity_conflict, known_non_vat, truth=None):
    """商品组/要素组选优：不跨来源拼接；官方组（乐企或查验票面）有内容即采用，否则按一致性/完整性选优。"""
    eligible = [records[0]] if identity_conflict else records

    def element_score(record):
        elements = business_elements(record)
        unknown = sum(element["unmapped_attribute_count"] for element in elements)
        mapped = sum(sum(element.get(name) is not None for name in ATTRIBUTE_MAPPING.values())
            + len(element.get("other_attributes") or {}) for element in elements)
        return (int(mapped + unknown > 0), int(unknown == 0), Decimal(mapped) / max(mapped + unknown, 1))
    official_items = truth if truth is not None and truth.get("standard_items") else None
    if official_items is not None:
        selected_items = official_items
        result["item_selection_reason"] = "OFFICIAL_SOURCE"
        official_sums = item_group_sums(official_items)
        if any(record is not truth and record.get("standard_items") and item_group_sums(record) != official_sums
                for record in records):
            reasons.add(OFFICIAL_CORRECTION_PREFIX + "items")
    else:
        item_candidates = [record for record in eligible if record.get("standard_items")]
        selected_items = max(item_candidates, key=item_group_score) if item_candidates else None
        result["item_selection_reason"] = "CONSISTENCY_COMPLETENESS_SOURCE_PRIORITY" if selected_items else "NO_ELIGIBLE_ITEMS"
    if truth is not None and truth.get("standard_elements") and element_score(truth)[0]:
        selected_elements = truth
    else:
        element_candidates = [record for record in eligible if record.get("standard_elements")]
        selected_elements = max(element_candidates, key=element_score) if element_candidates else None
    for label, selected in (("item", selected_items), ("element", selected_elements)):
        result["selected_" + label + "_source"] = selected["source_system_code"] if selected else None
        result["selected_" + label + "_record"] = selected["source_record_id"] if selected else None
    if selected_items is None and not known_non_vat and any(
            record["source_system_code"] in OFFICIAL_SOURCES for record in eligible):
        reasons.add("ITEMS_MISSING")
    elif selected_items is not None:
        selected_issues = item_group_issues(selected_items)
        if selected_items["source_system_code"] == "te":
            selected_issues.discard("SELECTED_ITEMS_FIELD_MISSING")
        if selected_issues:
            reasons.add("SELECTED_ITEMS_INCOMPLETE_OR_INCONSISTENT")
            reasons.update(selected_issues)
    if selected_elements is not None and any(
            element["unmapped_attribute_count"] for element in business_elements(selected_elements)):
        reasons.add("ELEMENT_MAPPING_REQUIRED")
    return selected_items


def map_company(records, result, reasons, identity_conflict, known_non_vat=False):
    """购方税号→公司代码：多映射/身份冲突不裁决，留待人工；非增值税票据无购方税号，不要求映射。"""
    mapped_companies = {record.get("mapped_company_code") for record in records
        if record.get("buyer_tax_id") == result["buyer_tax_id"] and record.get("mapped_company_code")}
    ambiguous_company = any((record.get("company_mapping_count") or 0) > 1 for record in records
        if record.get("buyer_tax_id") == result["buyer_tax_id"])
    result["company_code"] = next(iter(mapped_companies)) if len(mapped_companies) == 1 and not ambiguous_company and not identity_conflict else None
    legacy_id = bool(LEGACY_TAX_ID.match(result["buyer_tax_id"] or ""))
    result["company_mapping_status"] = ("MAPPED_BY_ORG_CODE" if legacy_id else "MAPPED") if result["company_code"] else "AMBIGUOUS" if ambiguous_company or len(mapped_companies) > 1 else "UNMAPPED"
    if result["company_code"] is None and not known_non_vat:
        reasons.add("COMPANY_MAPPING_REQUIRED")


def snapshot_official_status(records, result, reasons):
    """保留来源自带的官方状态（当前仅Excel承载）。"""
    official = [record for record in records if record["source_system_code"] in OFFICIAL_SOURCES]
    statuses = [record for record in official if record.get("official_invoice_status") is not None
        or any(record.get(name) is not None for name in ("is_void", "is_reversed", "risk_level"))]
    status_record = statuses[0] if statuses else None
    for name in ("official_invoice_status", "is_void", "is_reversed", "risk_level"):
        result[name] = status_record.get(name) if status_record else None
    result["official_status_source"] = status_record["source_system_code"] if status_record else None
    result["official_status_record_id"] = status_record["source_record_id"] if status_record else None
    result["official_snapshot_loaded_at"] = status_record["source_reference"]["source_loaded_at"] if status_record else None
    if status_record and any(any(record.get(name) is not None and status_record.get(name) is not None
            and record[name] != status_record[name] for name in ("official_invoice_status", "is_void", "is_reversed")) for record in statuses):
        reasons.add("OFFICIAL_STATUS_VARIANTS")


def check_business_duplicates(records, references, result, reasons, identity_conflict):
    """报销占用查重：同票键跨报销单/重复引用，及同号码+日期+价税合计指纹（覆盖无票键票）。
    Excel与乐企不承载报销引用，不参与占用查重。同一报销单号的不同头是版本快照，按单号只计一次使用，
    同一头内的多条引用才算该单内重复。"""
    te_records = [record for record in records if record["source_system_code"] == "te"]
    key_reports = {reference["report_number"] for reference in references
        if reference["source_system_code"] == "te" and reference.get("report_number")}
    fingerprint_reports = {report for record in te_records for report in record.get("fingerprint_reports") or []}
    fingerprint_hit = any((record.get("fingerprint_count") or 0) > 1 for record in te_records)
    result["duplicate_check_scope"] = "CURRENT_CSTG_TE_REPORT_REFERENCES_AND_FINGERPRINT"
    result["duplicate_report_numbers"] = sorted(key_reports | fingerprint_reports)
    header_uses = {}
    for record in te_records:
        reference = record["source_reference"]
        if reference.get("report_number"):
            headers = header_uses.setdefault(reference["report_number"], {})
            header = reference.get("report_header_id") or record["source_record_id"]
            headers[header] = headers.get(header, 0) + 1
    business_uses = sum(max(headers.values()) for headers in header_uses.values())
    keyed_repeat = bool(result["invoice_key"]) and business_uses > 1
    if not te_records:
        result["duplicate_status"] = "NOT_CHECKED"
    elif fingerprint_hit or keyed_repeat:
        result["duplicate_status"] = "POTENTIAL_DUPLICATE"
        reasons.add("REPEATED_BUSINESS_REFERENCE")
    elif identity_conflict or any(not record["source_reference"].get("report_number") for record in te_records) or (
            not result["invoice_key"] and not any(record.get("duplicate_fingerprint") for record in te_records)):
        result["duplicate_status"] = "INSUFFICIENT_INPUT"
    else:
        result["duplicate_status"] = "NO_DUPLICATE_IN_SCOPE"


def verify_sources(records, result, reasons, identity_conflict, known_non_vat, truth=None, type_variants=False):
    """逐来源对照官方证据。有官方事实（乐企来源或查验命中票面）时：票级VERIFIED，其他来源逐条对照，
    不一致记该来源CONFLICT（票头已取官方值）；无官方事实时Excel按既有约定免验，OCR源对照池内Excel票面。
    币种口径：乐企来源及查验证据金额按接口文档「单位：元」视为CNY；Excel证据以自带币种为准。
    验真通过不等于当前有效/可占用。"""
    check = truth if truth is not None and truth["source_system_code"] == "leqi_check" else None
    excel = next((record for record in records if record["source_system_code"] == "excel"), None)
    evidence = truth if truth is not None else excel

    def evidence_currency(target):
        if target is check or target.get("source_system_code") == "leqi":
            return "CNY"  # 接口契约：票面金额字段单位为元
        return target.get("currency_code")
    verification = []
    for record in records:
        missing_source, missing_evidence, differences = [], [], []
        official_source = record is truth or (truth is None and record["source_system_code"] in OFFICIAL_SOURCES)
        target = None if official_source else evidence
        basis = ("OFFICIAL_SOURCE" if official_source else
                 "TARGETED_CHECK_RESULT" if target is not None and target is check else
                 "OFFICIAL_POOL_SNAPSHOT_COMPARISON" if target is not None else "NO_OFFICIAL_EVIDENCE")
        if target is not None:
            for name in (*IDENTITY_FIELDS, *sorted(MONEY_FIELDS)):
                actual, expected = record.get(name), target.get(name)
                if name in TAX_ID_FIELDS and actual is not None and expected is not None:
                    actual, expected = comparable(name, actual), comparable(name, expected)
                    if actual is None or expected is None:
                        continue  # 官方或来源不披露税号（全掩码）：既不算缺失也不算差异
                if actual is None or expected is None:
                    if actual is None:
                        missing_source.append(name)
                    if expected is None:
                        missing_evidence.append(name)
                elif name in MONEY_FIELDS:
                    expected_currency = evidence_currency(target)
                    if record.get("currency_code") is None or expected_currency is None:
                        if record.get("currency_code") is None and truth is None:
                            missing_source.append("currency_code")
                        if expected_currency is None:
                            missing_evidence.append("currency_code")
                        if truth is not None and abs(actual - expected) > Decimal("0.01"):
                            differences.append(name)
                    elif record["currency_code"] != expected_currency:
                        differences.append("currency_code")
                    elif abs(actual - expected) > Decimal("0.01"):
                        differences.append(name)
                elif actual != expected:
                    differences.append(name)
        status = "NOT_CHECKED" if known_non_vat else "PENDING"
        conflict_reasons = []
        own_issues = set(record["source_reference"].get("source_quality_issues") or []).intersection(IDENTITY_ISSUES)
        if not known_non_vat and result["invoice_key"] and (official_source or target is not None):
            if truth is not None:
                # 官方事实已补齐来源缺项，缺项不阻断；只看实际不一致
                status = "VERIFIED"
                if own_issues and not official_source:
                    conflict_reasons.append("SOURCE_IDENTITY_ISSUE")
            else:
                issue_references = [record["source_reference"]] + ([target["source_reference"]] if target is not None else [])
                evidence_issues = any((set(reference.get("source_quality_issues") or [])
                    - ({"TYPE_CATEGORY_CONFLICT"} if reference.get("source_system_code") == "te" else set())
                    ).intersection(IDENTITY_ISSUES | {"HEADER_AMOUNT_PARITY", "HEADER_AMOUNT_INCOMPLETE"})
                    for reference in issue_references)
                if official_source or not missing_source and not missing_evidence and not evidence_issues \
                        and "HEADER_AMOUNT_PARITY" not in reasons:
                    status = "VERIFIED"
                if identity_conflict:
                    conflict_reasons.append("IDENTITY_CONFLICT")
                if not official_source and type_variants:
                    conflict_reasons.append("QUERY_TYPE_VARIANTS")
            if differences:
                conflict_reasons.insert(0, "FIELD_DIFFERENCE")
            if conflict_reasons:
                status = "CONFLICT"
        verification.append(dict(source_system_code=record["source_system_code"], source_record_id=record["source_record_id"],
            status=status, basis=basis, missing_source_fields=sorted(set(missing_source)),
            missing_evidence_fields=sorted(set(missing_evidence)), difference_fields=sorted(set(differences)),
            conflict_reasons=conflict_reasons))
    result["verification_results"] = verification
    result["verify_status"] = ("NOT_CHECKED" if known_non_vat else
        "VERIFIED" if truth is not None else
        "CONFLICT" if any(item["status"] == "CONFLICT" for item in verification) else
        # 已有官方来源（Excel/乐企）且无冲突：票本身已在官方池中，T&E等来源字段缺失只留在逐来源结果里，不拖低票级验真
        "VERIFIED" if verification and (all(item["status"] == "VERIFIED" for item in verification)
            or any(record["source_system_code"] in OFFICIAL_SOURCES for record in records)) else "PENDING")
    compared = any(item["basis"] != "OFFICIAL_SOURCE" for item in verification)
    result["verify_basis"] = ("TARGETED_CHECK_RESULT" if check is not None else
        "OFFICIAL_POOL_SNAPSHOT_COMPARISON" if evidence is not None and compared else
        "OFFICIAL_SOURCE" if evidence is not None else "NO_OFFICIAL_EVIDENCE")
    result["verify_evidence_source"] = evidence["source_system_code"] if evidence is not None else None
    result["verify_evidence_record_id"] = evidence["source_record_id"] if evidence is not None else None
    result["verify_evidence_loaded_at"] = (check.get("checked_at") if check is not None
        else evidence["source_reference"]["source_loaded_at"] if evidence is not None else None)
    outcome = records[0].get("check_outcome") or {}
    result["verify_input_hash"] = hashlib.sha256(json.dumps(
        [{name: record.get(name) for name in ("source_record_id", *BUSINESS_HEADER_FIELDS)} for record in records]
        + ([{"check_record_id": check["source_record_id"], "checked_at": check.get("checked_at")}] if check is not None else [])
        + ([{"check_outcome": outcome.get("returncode"), "checked_at": outcome.get("checked_at")}] if outcome else []),
        sort_keys=True, default=str, separators=(",", ":")).encode("utf-8")).hexdigest()
    outcome_reason = CHECK_OUTCOME_REASONS.get(outcome.get("returncode")) if truth is None and not known_non_vat else None
    if outcome_reason:
        reasons.add(outcome_reason)  # 官方已给出否定结果：不再等自动重查，进入问题状态
    elif result["verify_status"] == "PENDING":
        reasons.add("OFFICIAL_VERIFICATION_PENDING")


def official_truth(records):
    """官方事实：乐企来源优先；无乐企来源时用定向查验命中票面（带记录号才算）。"""
    leqi = next((record for record in records if record["source_system_code"] == "leqi"), None)
    if leqi is not None:
        return leqi
    raw = records[0].get("check_evidence")
    if raw and raw.get("source_record_id"):
        return dict(raw, source_system_code="leqi_check", source_reference=dict(source_quality_issues=[]))
    return None


def comparable(name, value):
    """文本字段按全半角/空白/大小写归一后比较，避免格式差异误报；掩码税号只比首尾可见位，几乎全掩码的按未披露（None）。"""
    if isinstance(value, str) and name in TAX_ID_FIELDS and "*" in value:
        text = re.sub(r"\s+", "", value)
        return f"{text[:6]}*{text[-4:]}" if len(text.replace("*", "")) >= 8 else None
    if value is None or name not in TEXT_COMPARE_FIELDS:
        return value
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value))).upper() or None


def differs(name, left, right):
    return abs(left - right) > Decimal("0.01") if name in MONEY_FIELDS else left != right


def excel_type_mapping(reference_names, aliases):
    """Excel票种名称→查询码：参照表官方名称 + 代码里的写法别名；别名与官方名称冲突到不同票种即停。"""
    mapping = {name: code for code, name in reference_names.items()}
    for name, code in aliases.items():
        if mapping.setdefault(name, code) != code:
            raise ValueError(f"Excel票种名称 {name} 同时映射到不同票种，停止")
    return mapping


def unknown_rule_codes(rules, reference_names):
    """代码规则中出现、但票种参照表中不存在的票种码；非空即规则与参照表脱节。"""
    used = (set(rules["amount_basis"]) | rules["jym"] | rules["fpdm"] | rules["sum_total"] | set(rules["digital"])
        | set(rules["excel_aliases"].values()))
    return sorted(used - set(reference_names))


def lookup_attempts(candidate, rules):
    """同票各来源购方/日期/票类/金额不一致时逐组合尝试：(购方, 日期, 票类, 开票金额, 校验码)。
    非数电号码票种必须有发票代码，校验码类票必须有校验码后六位，票类未知的20位号码按全部数电票种尝试。"""
    codes = sorted({code for code in candidate.get("check_codes") or [] if re.fullmatch(r"[0-9]{6}", code or "")})
    types = [fplx for fplx in sorted(set(candidate["types"] or []))
        if (fplx in rules["amount_basis"] or fplx in rules["jym"] and codes)
        and (fplx not in rules["fpdm"] or candidate["invoice_code"])]
    if not types and not candidate["invoice_code"] and re.fullmatch(r"[0-9]{20}", candidate["invoice_number"] or ""):
        types = [fplx for fplx in rules["digital"] if fplx in rules["amount_basis"]]
    attempts = []
    for buyer in sorted(set(candidate["buyers"] or [])):
        for fplx in types:
            for invoice_date in sorted(set(candidate["dates"] or []), reverse=True):
                if fplx in rules["jym"]:
                    attempts.extend((buyer, invoice_date, fplx, None, code) for code in codes)
                    continue
                amounts = candidate["totals"] if rules["amount_basis"][fplx] == "total" else candidate["amounts"]
                if fplx in rules["sum_total"]:
                    amounts = [*(amounts or []), *(amount + tax for amount in candidate["amounts"] or []
                        for tax in candidate.get("taxes") or [])]
                attempts.extend((buyer, invoice_date, fplx, amount, None)
                    for amount in sorted(set(amounts or []), reverse=True))
    return attempts


def check_row_fields(invoice):
    """查验票面归一为缓存列。键名依据查验能力文档V1.023：数电族xsfnsrsbh/gmfnsrsbh/hjje/hjse，传统族xsfsbh/gmfsbh/je/se。"""
    def pick(*names):
        for name in names:
            value = invoice.get(name)
            if value not in (None, ""):
                return value
        return None

    def money(value):
        # 接口文档金额两位小数单位元；解析不了/超两位留空不猜
        if value in (None, ""):
            return None
        try:
            parsed = Decimal(str(value))
        except Exception:
            return None
        return parsed if parsed == parsed.quantize(Decimal("0.01")) else None
    raw_kprq = pick("kprq")
    kprq_date = None
    for pattern, width in (("%Y-%m-%d", 10), ("%Y%m%d", 8)):
        if kprq_date is None and raw_kprq is not None:
            try:
                kprq_date = datetime.strptime(str(raw_kprq)[:width], pattern).date()
            except ValueError:
                kprq_date = None
    payload = json.dumps(invoice, ensure_ascii=False, sort_keys=True, default=str)
    raw_fpztbz = pick("fpztbz")
    return dict(seller_nsrsbh=pick("xsfnsrsbh", "xsfsbh"), buyer_nsrsbh=pick("gmfnsrsbh", "gmfsbh"),
        kprq=kprq_date, amount=money(pick("hjje", "je")), tax=money(pick("hjse", "se")),
        total=money(pick("jshj")), fpztbz=str(raw_fpztbz) if raw_fpztbz is not None else None,
        safe_payload=payload, payload_hash=hashlib.sha256(payload.encode("utf-8")).hexdigest())


def evaluate_invoice_sources(source_rows):
    records = [row.asDict(recursive=True) if hasattr(row, "asDict") else row for row in source_rows]
    records = sorted(records, key=lambda record: (SOURCE_PRIORITY[record["source_system_code"]], record["source_record_id"]))
    primary = records[0]
    result = {name: primary.get(name) for name in BUSINESS_HEADER_FIELDS}
    result.update(invoice_id=primary["invoice_id"], invoice_key=primary.get("invoice_key"),
        source_invoice_key=primary.get("upstream_invoice_key"),
        source_system_code=primary["source_system_code"], dictionary_version=DICTIONARY_VERSION)
    result["organization_reference_version"] = primary.get("organization_reference_version")
    references = [record["source_reference"] for record in records]
    result["source_references"] = references
    reasons = set()
    variants = {name: {key for key in (comparable(name, record.get(name)) for record in records
            if record.get(name) is not None) if key is not None} for name in BUSINESS_HEADER_FIELDS}
    source_issue_codes = set()
    has_official_record = any(record["source_system_code"] in OFFICIAL_SOURCES for record in records)
    for reference in references:
        issues = IDENTITY_ISSUES.intersection(reference.get("source_quality_issues") or [])
        if has_official_record and reference["source_system_code"] == "te" and "TYPE_CATEGORY_CONFLICT" in issues:
            # T&E自身的票种与类别填写矛盾是OCR分类问题，已有官方来源的票不因此进入身份冲突，只留痕
            issues = issues - {"TYPE_CATEGORY_CONFLICT"}
            reasons.add(OFFICIAL_CORRECTION_PREFIX + "type_category")
        source_issue_codes.update(issues)
    known_non_vat = primary.get("known_non_vat", False)
    truth = official_truth(records) if result["invoice_key"] and not known_non_vat else None
    corrected, disagreeing = set(), set()
    if truth is not None:
        if source_issue_codes:
            reasons.add(OFFICIAL_CORRECTION_PREFIX + "source_identity_issue")
            source_issue_codes = set()
        truth_values = {name: truth.get(name) for name in BUSINESS_HEADER_FIELDS}
        truth_values["currency_code"] = truth_values["currency_code"] or "CNY"  # 官方金额单位为元
        for name, value in truth_values.items():
            if value is None or name == "remarks" or (name in TAX_ID_FIELDS and comparable(name, value) is None):
                continue
            differing = [record for record in records if record is not truth and record.get(name) is not None
                and differs(name, comparable(name, record[name]), comparable(name, value))]
            if differing:
                reasons.add(OFFICIAL_CORRECTION_PREFIX + name)
                if name in IDENTITY_FIELDS:
                    disagreeing.update(id(record) for record in differing)
            result[name] = value
            variants[name] = {comparable(name, value)}
            corrected.add(name)
    identity_conflict = bool(source_issue_codes) or any(len(variants[name]) > 1 for name in IDENTITY_FIELDS)
    if source_issue_codes - {"TYPE_CATEGORY_CONFLICT"}:
        reasons.add("SOURCE_IDENTITY_CONFLICT")
    if "TYPE_CATEGORY_CONFLICT" in source_issue_codes:
        # 单源票种与类别矛盾：仍按身份冲突阻断补全，但与跨源身份冲突分开报
        reasons.add("SOURCE_TYPE_CATEGORY_CONFLICT")
    for name in IDENTITY_FIELDS:
        if len(variants[name]) > 1:
            reasons.add("IDENTITY_VARIANTS:" + name)
    if len(variants["invoice_query_type_code"]) > 1:
        reasons.add("TYPE_CODE_VARIANTS")
    can_fill = bool(result["invoice_key"]) and not identity_conflict and not known_non_vat
    donors = [record for record in records if id(record) not in disagreeing]
    field_sources = []
    for name in BUSINESS_HEADER_FIELDS:
        if name == "remarks":
            pool = [*donors, *([truth] if truth is not None and truth["source_system_code"] == "leqi_check" else [])] if can_fill else [primary]
            pool = sorted((record for record in pool if record.get(name) is not None),
                key=lambda record: (REMARK_PRIORITY[record["source_system_code"]], record["source_record_id"]))
            if pool:
                result[name] = pool[0][name]
                field_sources.append(dict(field_name=name, source_system_code=pool[0]["source_system_code"],
                    source_record_id=pool[0]["source_record_id"]))
            continue
        if name in corrected:
            field_sources.append(dict(field_name=name, source_system_code=truth["source_system_code"],
                source_record_id=truth["source_record_id"]))
            continue
        chosen = primary if result[name] is not None else None
        if chosen is None and can_fill:
            candidates = [record for record in donors if record.get(name) is not None]
            if name in MONEY_FIELDS:
                candidates = [record for record in candidates if primary.get("currency_code") is not None
                    and record.get("currency_code") == primary["currency_code"]
                    and all(primary.get(field) is None or record.get(field) is None
                        or abs(primary[field] - record[field]) <= Decimal("0.01") for field in MONEY_FIELDS)]
            elif name == "currency_code":
                candidates = []
            if candidates and len({comparable(name, record[name]) for record in candidates}) == 1:
                chosen = candidates[0]
                result[name] = chosen[name]
        if chosen is not None:
            field_sources.append(dict(field_name=name, source_system_code=chosen["source_system_code"],
                source_record_id=chosen["source_record_id"]))
        # 票种名称来自不同命名体系，查询码一致时不算差异
        if len(variants[name]) > 1 and name not in MONEY_FIELDS and name not in IDENTITY_FIELDS and not (
                name == "invoice_type_name" and len(variants["invoice_query_type_code"]) <= 1):
            reasons.add("FIELD_VARIANTS:" + name)
    result["field_sources"] = field_sources
    currencies = variants["currency_code"]
    confirmed_currency = len(currencies) == 1 and all(record.get("currency_code") is not None for record in records)
    if len(currencies) > 1:
        reasons.add("CURRENCY_MAPPING_REQUIRED")
    for name in MONEY_FIELDS:
        values = variants[name]
        if values and max(values) - min(values) > Decimal("0.01"):
            reasons.add(("AMOUNT_VARIANTS:" if confirmed_currency else "CURRENCY_UNCONFIRMED_DIFFERENT_NUMBER:") + name)
        if result[name] is None and not known_non_vat and primary["source_system_code"] != "te":
            reasons.add("HEADER_FIELD_MISSING:" + name)
    if all(result[name] is not None for name in MONEY_FIELDS) and abs(
            result["amount_excluding_tax"] + result["tax_amount"] - result["total_amount"]) > Decimal("0.01"):
        reasons.add("HEADER_AMOUNT_PARITY")
    for name in ("buyer_tax_id", "seller_tax_id", "invoice_date"):
        if result[name] is None and not known_non_vat:
            reasons.add(name.upper() + "_MISSING")
    if not result["invoice_key"] and not known_non_vat:
        reasons.add("IDENTITY_INPUT_MISSING")
    if not result["invoice_query_type_code"] and not result["invoice_document_type_code"] and not known_non_vat:
        reasons.add("TYPE_MAPPING_REQUIRED")

    selected_items = select_source_groups(records, result, reasons, identity_conflict, known_non_vat, truth)
    check_only = [truth] if truth is not None and truth["source_system_code"] == "leqi_check" else []
    map_company(records + check_only, result, reasons, identity_conflict, known_non_vat)
    snapshot_official_status(records, result, reasons)
    check_business_duplicates(records, references, result, reasons, identity_conflict)
    verify_sources(records, result, reasons, identity_conflict, known_non_vat, truth,
        len(variants["invoice_query_type_code"]) > 1)

    result["identity_status"] = "NON_VAT" if known_non_vat else "UNRESOLVED" if not result["invoice_key"] else "CONFLICT" if identity_conflict else "CANDIDATE"
    result["completeness"] = int(bool(result["invoice_key"]) and all(result[name] is not None
        for name in (*IDENTITY_FIELDS, *MONEY_FIELDS)) and selected_items is not None
        and item_group_score(selected_items)[:2] == (1, 1) and not identity_conflict)
    result["review_reasons"] = sorted(reasons)
    business_reasons = {reason for reason in reasons - TECHNICAL_REASONS - NON_BLOCKING_REASONS
        if not reason.startswith(OFFICIAL_CORRECTION_PREFIX) and not reason.startswith(NON_BLOCKING_PREFIXES)}
    result["review_status"] = ("PENDING_INPUT" if any(reason.split(":", 1)[0].endswith("_MISSING") for reason in business_reasons)
        else "AUTO_PENDING" if business_reasons == {"OFFICIAL_VERIFICATION_PENDING"}
        else "MAPPING_PENDING" if business_reasons else "NOT_REQUIRED")
    return result


def normalize_invoice_key(value):
    normalized = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))
    if re.fullmatch(r"[0-9]{20}", normalized) and set(normalized) != {"0"}:
        return normalized
    matched = re.fullmatch(r"([0-9]{10}|[0-9]{12})-([0-9]{8})", normalized)
    if matched and all(set(part) != {"0"} for part in matched.groups()):
        return normalized
    return None


def make_invoice_id(candidate_key, source, source_record_id):
    parts = ["invoice", candidate_key] if candidate_key else ["source_reference", source, source_record_id]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def standardize_elements(value):
    if not value:
        return []
    try:
        groups = json.loads(value)
        if not isinstance(groups, list):
            raise ValueError("element collection must be an array")
    except (TypeError, ValueError):
        return [(0, "unmapped_element", "", [], {}, 1)]
    output = []
    for position, group in enumerate(groups):
        if not isinstance(group, dict):
            output.append((position, "unmapped_element", "", [], {}, 1))
            continue
        source_type = group.get("type")
        standard_type = ELEMENT_TYPE_MAPPING.get(source_type)
        data = group.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                output.append((position, standard_type or "unmapped_element", "", [], {}, 1))
                continue

        if isinstance(data, dict) and "attribute_name" in data:
            attribute_name = data["attribute_name"]
            target = EXCEL_ATTRIBUTE_MAPPING.get((source_type, attribute_name)) if isinstance(attribute_name, str) else None
            attribute_value = data.get("attribute_value")
            extra_fields = set(data) - EXCEL_ATTRIBUTE_METADATA_FIELDS - {"attribute_name", "attribute_value"}
            well_formed = (isinstance(attribute_name, str) and "attribute_value" in data
                and data.get("attribute_group") in (None, source_type)
                and not isinstance(attribute_value, (dict, list)))
            valid = target is not None and well_formed
            attributes = [(target, None if attribute_value is None else str(attribute_value), "/attribute_value")] if valid else []
            # 已登记要素类型下没有固定列的Excel属性仍完整保留，键为原属性名
            carried = well_formed and target is None and standard_type is not None
            others = {attribute_name: None if attribute_value is None else str(attribute_value)} if carried else {}
            output.append((position, standard_type or "unmapped_element", "", attributes, others,
                len(extra_fields) + int(not (valid or carried))))
            continue

        def visit(current, path):
            if isinstance(current, dict):
                attributes = []
                others = {}
                unmapped = 0
                for name, child in sorted(current.items()):
                    child_path = path + "/" + name.replace("~", "~0").replace("/", "~1")
                    if isinstance(child, (dict, list)):
                        visit(child, child_path)
                    elif name in ATTRIBUTE_MAPPING and standard_type is not None:
                        attributes.append((ATTRIBUTE_MAPPING[name], None if child is None else str(child), child_path))
                    else:
                        others[name] = None if child is None else str(child)
                        unmapped += int(standard_type is None)  # 要素类型未登记：原值仍保留，但类型映射仍是缺口
                if attributes or others or unmapped or not current:
                    output.append((position, standard_type or "unmapped_element", path,
                        attributes, others, unmapped or (1 if not current and standard_type is None else 0)))
            elif isinstance(current, list):
                for index, child in enumerate(current):
                    visit(child, path + "/" + str(index))
                if not current:
                    output.append((position, standard_type or "unmapped_element", path, [], {}, int(standard_type is None)))
            else:
                output.append((position, standard_type or "unmapped_element", path, [], {}, 1))

        visit(data, "")
    return output


def flatten_elements(value):
    output = []
    for position, element_type, record_path, attributes, others, unmapped in standardize_elements(value):
        values = {name: None for name in ATTRIBUTE_MAPPING.values()}
        seen = set()
        for name, attribute_value, _ in attributes:
            if name in seen:
                raise ValueError("同一来源要素组含重复标准属性，无法按原粒度安全平铺，停止写入")
            seen.add(name)
            values[name] = attribute_value
        output.append((len(output), element_type, position, record_path, *values.values(), others, unmapped))
    return output


def standard_text(column):
    value = F.trim(column.cast("string"))
    return F.when((F.length(value) > 0) & ~F.upper(value).isin("UNKNOWN", "NULL", "NONE", "N/A"), value)


def require_path(schema, path):
    for name in path.split("."):
        if not isinstance(schema, T.StructType) or name not in schema.fieldNames():
            raise ValueError(f"来源缺少已登记映射字段 {path}，停止，不猜字段")
        schema = schema[name].dataType
    return schema

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 固定来源快照，映射标准票头、商品和来源引用

# COMMAND ----------

spark.catalog.setCurrentCatalog(CDP_CAT)
header_table = f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}"
item_table = f"{DWD_DB}.{DWD_INVOICE_ITEM_TBL}"
element_table = f"{DWD_DB}.{DWD_INVOICE_ELEMENT_TBL}"
header_schema = spark.table(header_table).schema
item_schema = spark.table(item_table).schema
element_schema = spark.table(element_table).schema
reference_type = header_schema["source_references"].dataType.elementType
for name in ("seller_tax_id_context", "seller_tax_id_masked"):
    if name not in reference_type.fieldNames() or not isinstance(reference_type[name].dataType, T.StringType):
        raise ValueError("DWD来源引用必须包含v3销方税号分类与掩码字符串字段；先更新建表结构，不自动迁移或删表")
header_fields = BUSINESS_HEADER_FIELDS
if not set(REVERSAL_FIELDS).issubset(header_schema.fieldNames()):
    raise ValueError("DWD票头缺少红蓝关联列，先运行 setup/create_tables 补列（只追加可空列，不删表）")
required_header_fields = {"source_invoice_key", "company_code", "duplicate_status", "verify_status", "verification_results", "completeness",
    "invoice_datetime", "organization_reference_version", *OFFICIAL_STATUS_JOIN_FIELDS,
    "company_mapping_status", "official_invoice_status", "is_void", "is_reversed", "risk_level", "official_status_source",
    "official_status_record_id", "official_snapshot_loaded_at", "duplicate_check_scope", "duplicate_report_numbers",
    "verify_basis", "verify_evidence_source", "verify_evidence_record_id", "verify_evidence_loaded_at", "verify_input_hash", "item_selection_reason"}
if not required_header_fields.issubset(header_schema.fieldNames()) or item_schema["tax_amount"].dataType != T.DecimalType(18, 6):
    raise ValueError("DWD必须先按invoice-business-v6重建（含乐企状态快照列，删除v4编排列），不自动迁移旧结构")
if not {"basis", "missing_source_fields", "missing_evidence_fields", "conflict_reasons"}.issubset(
        header_schema["verification_results"].dataType.elementType.fieldNames()):
    raise ValueError("DWD逐来源核验必须包含v6依据/分侧缺失/冲突原因字段，先重建票头表结构")
item_fields = list(ITEM_MAPPING) + ["tax_rate_decimal", "total_amount", "discount_amount", "line_type",
    "special_business_type", "tax_classification_name", "source_line_id", "is_discount_line"]
if not set(item_fields).issubset(item_schema.fieldNames()):
    raise ValueError("DWD商品表缺少v5明细字段，先更新建表结构")
element_fields = list(ATTRIBUTE_MAPPING.values())
element_input_fields = ["element_position", "element_type", "source_group_position", "source_record_path", *element_fields, "other_attributes", "unmapped_attribute_count"]
expected_element_fields = ["invoice_id", "source_system_code", "source_record_id",
    *element_input_fields, "is_selected", "record_hash", "loaded_at"]
if element_schema.fieldNames() != expected_element_fields or any(
        not isinstance(element_schema[name].dataType, T.StringType) for name in element_fields):
    raise ValueError("业务要素表必须为invoice-business-v5子记录平铺列；不自动删表或修改存量")
element_input_type = T.ArrayType(T.StructType([
    T.StructField(name, element_schema[name].dataType) for name in element_input_fields
]))
element_udf = F.udf(flatten_elements, element_input_type)
invoice_id_udf = F.udf(make_invoice_id, T.StringType())
key_udf = F.udf(normalize_invoice_key, T.StringType())
type_reference = spark.table(f"{STG_DB}.{FPLX_REF_TBL}").select(
    F.col("fplx").alias("invoice_query_type_code"), F.col("fplx_name").alias("reference_type_name"))
if type_reference.groupBy("invoice_query_type_code").count().filter(F.col("count") != 1).limit(1).count():
    raise ValueError("票种参照存在重复查询码，停止，避免扩行")
reference_names = {row["invoice_query_type_code"]: row["reference_type_name"] for row in type_reference.collect()}
unknown_codes = unknown_rule_codes(FPLX_RULES, reference_names)
if unknown_codes:
    raise ValueError(f"票种规则里的票种码不在票种参照表中：{unknown_codes}，停止")
EXCEL_TYPE_MAPPING = excel_type_mapping(reference_names, FPLX_RULES["excel_aliases"])


def project_item(item, source):
    code = F.trim(item["tax_code"])
    tax_code = F.when(code.rlike(r"^[1-6][0-9]{0,17}$"), F.rpad(code, 19, "0")).otherwise(item["tax_code"])
    columns = [(tax_code if name == "tax_classification_code" else item[path])
        .cast(item_schema[name].dataType).alias(name) for name, path in ITEM_MAPPING.items()]
    rate = F.trim(item["rate"])
    percentage = rate.rlike(r"^[0-9]{1,3}(\.[0-9]{1,6})?%$")
    rate_value = F.when(percentage, F.regexp_replace(rate, "%", "").cast("decimal(16,6)") / F.lit(100))
    if source in {"leqi", "te"}:
        rate_value = rate_value.when(rate.rlike(r"^[01](\.[0-9]{1,6})?$"), rate.cast("decimal(16,6)"))
    columns.append(F.when(rate_value.between(0, 1), rate_value).cast("decimal(16,6)").alias("tax_rate_decimal"))
    for name in item_fields[len(ITEM_MAPPING) + 1:]:
        path = ITEM_EXTRA_MAPPING[source].get(name)
        column = item
        if path:
            for part in path.split("."):
                column = column[part]
        else:
            column = F.lit(None)
        columns.append(column.cast(item_schema[name].dataType).alias(name))
    return F.struct(*columns)


frames = []
snapshots = []
for source, table_name in SOURCE_TABLES.items():
    full_name = f"{CDP_CAT}.{CSTG_DB}.{table_name}"
    version = int(DeltaTable.forName(spark, full_name).history(1).select("version").first()["version"])
    frame = spark.read.option("versionAsOf", version).table(full_name)
    mapping = HEADER_MAPPING[source]
    for path in [*mapping.values(), "source_record_id", "invoice_key", "items", "cstg_loaded_at"]:
        require_path(frame.schema, path)
    if source == "excel":
        for path in ("seller_tax_id_context", "seller_tax_id_masked"):
            if not isinstance(require_path(frame.schema, path), T.StringType):
                raise ValueError(f"excel.{path} 必须为字符串，保留来源分类与掩码原值")
    for target, path in mapping.items():
        actual_type = require_path(frame.schema, path)
        if target in MONEY_FIELDS and not isinstance(actual_type, T.DecimalType):
            raise ValueError(f"{source}.{path} 金额必须为Decimal")
    for path in ("source_record_id", "invoice_key", mapping["invoice_number"]):
        if not isinstance(require_path(frame.schema, path), T.StringType):
            raise ValueError(f"{source}.{path} 身份号码必须为字符串")
    if frame.filter(F.col("source_record_id").isNull() | (F.length(F.trim("source_record_id")) == 0)).limit(1).count():
        raise ValueError(f"{source} 来源身份为空，停止")
    identity_field = "invoice_key" if source == "leqi" else "source_record_id"
    if frame.groupBy(identity_field).count().filter(F.col("count") != 1).limit(1).count():
        raise ValueError(f"{source} 来源粒度重复，停止")
    source_count = frame.count()
    snapshots.append((source, full_name, version, source_count))
    header_columns = []
    for name in header_fields:
        if name in mapping:
            column = F.col(mapping[name])
            if name == "invoice_date":
                date = F.to_date(column)
                if source == "excel":  # Excel的kprq取UTC日期，北京时间0-8点开票早一天；开票时刻是UTC时刻，固定+8小时算北京日期，不依赖会话时区
                    beijing_date = F.expr("date_add(DATE'1970-01-01', CAST(floor((unix_timestamp(to_timestamp("
                        f"{mapping['invoice_datetime']})) + 28800) / 86400) AS INT))")
                    date = F.coalesce(beijing_date, date)
                column = F.when((date > F.lit("1900-01-01").cast("date")) & (date <= F.lit(AS_OF_DATE)), date)
            elif name == "invoice_datetime":
                column = F.to_timestamp(column)
            elif name not in MONEY_FIELDS:
                column = standard_text(column)
                if name == "remarks":
                    column = F.when(F.upper(column) != "NAN", column)  # Excel把空备注写成nan
            if name in {"buyer_tax_id", "seller_tax_id"}:
                column = F.upper(column)
            if name == "currency_code":
                column = F.upper(column)
                column = F.when(column.isin("CNY", "USD", "EUR", "HKD"), column)
        elif name == "is_blue_invoice" and source in {"leqi", "excel"}:
            flag = F.col("is_blue" if source == "leqi" else "is_positive")
            column = F.when(flag == "Y", True).when(flag == "N", False)
        elif name == "invoice_query_type_code" and source == "excel":
            column = F.lit(None).cast("string")  # 白名单外名称保持NULL，仍记TYPE_MAPPING_REQUIRED
            for type_name, code in sorted(EXCEL_TYPE_MAPPING.items()):
                column = F.when(standard_text(F.col("fppz_name")) == type_name, code).otherwise(column)
        else:
            column = F.lit(None)
        header_columns.append(column.cast(header_schema[name].dataType).alias(name))
    item_type = require_path(frame.schema, "items")
    if not isinstance(item_type, T.ArrayType) or not isinstance(item_type.elementType, T.StructType):
        raise ValueError(f"{source}.items 必须为实际商品结构数组")
    for path in [*ITEM_MAPPING.values(), *ITEM_EXTRA_MAPPING[source].values()]:
        require_path(item_type.elementType, path)
    items = F.transform("items", lambda item: project_item(item, source))
    empty_matches = F.array().cast(reference_type["expense_matches"].dataType)
    matches = empty_matches
    if source == "te":
        matches = F.transform("business_links", lambda match: F.struct(
            match["match_id"].alias("match_id"), match["report_item_id"].alias("expense_item_id"),
            match["match_type"].alias("match_type"), match["match_status"].alias("match_status"),
            match["matched_amount"].alias("matched_amount"), match["match_score"].alias("match_score")))
    issues = F.col("quality_issues") if source != "leqi" else F.array().cast("array<string>")
    content_hash = F.col("payload_hash" if source == "leqi" else "record_hash")
    reference = F.struct(
        F.lit(source).alias("source_system_code"), F.col("source_record_id"),
        F.col("invoice_key").alias("source_invoice_key"), F.lit(version).cast("long").alias("source_delta_version"),
        content_hash.alias("source_content_hash"), F.col("cstg_loaded_at").alias("source_loaded_at"),
        issues.alias("source_quality_issues"),
        (F.col("seller_tax_id_context") if source == "excel" else F.lit(None).cast("string")).alias("seller_tax_id_context"),
        (F.col("seller_tax_id_masked") if source == "excel" else F.lit(None).cast("string")).alias("seller_tax_id_masked"),
        (F.col("report_header_id") if source == "te" else F.lit(None).cast("string")).alias("report_header_id"),
        (F.col("report_id") if source == "te" else F.lit(None).cast("string")).alias("report_number"),
        F.coalesce(matches, empty_matches).alias("expense_matches"))
    category = standard_text(F.col("invoice_category_std")) if source == "te" else F.lit(None).cast("string")
    # 乐企/T&E 数电票的发票号码就是20位数电号码，原样取来源值；传统票不填
    upstream_invoice_key = {
        "excel": F.col("source_header.e_invoice_no"),
        "leqi": F.when(F.col("invoice_key").rlike("^[0-9]{20}$"), F.col("invoice_no")),
        "te": F.when(F.col("invoice_key").rlike("^[0-9]{20}$"), F.get_json_object("source_invoice", "$.invoice_number")),
    }[source]
    selected = frame.select(
        *header_columns, F.lit(source).alias("source_system_code"), F.col("source_record_id"),
        F.col("invoice_key").alias("source_invoice_key"), reference.alias("source_reference"),
        upstream_invoice_key.alias("upstream_invoice_key"),
        F.coalesce(items, F.array().cast(T.ArrayType(T.StructType([
            T.StructField(name, item_schema[name].dataType) for name in item_fields])))).alias("standard_items"),
        element_udf("ext_json" if source != "te" else F.lit(None).cast("string")).alias("standard_elements"),
        F.coalesce(category.isin("非增值税票据", "非增值税", "NON-VAT", "NONVAT"), F.lit(False)).alias("known_non_vat"),
        (F.col("invoice_status") if source == "excel" else F.lit(None).cast("string")).alias("official_invoice_status"),
        (F.col("source_header.is_void") if source == "excel" else F.lit(None).cast("boolean")).alias("is_void"),
        (F.col("source_header.is_reversed") if source == "excel" else F.lit(None).cast("boolean")).alias("is_reversed"),
        (F.col("risk_level") if source == "excel" else F.lit(None).cast("string")).alias("risk_level"),
        # Excel北京0-8点开票的记录中，开票时刻有UTC与北京时间两种口径，原日期列作查验备选日期
        (F.to_date(F.col(mapping["invoice_date"])) if source == "excel" else F.lit(None).cast("date")).alias("invoice_date_alt"),
    )
    selected = selected.withColumn("invoice_key", F.when(~F.col("known_non_vat"), key_udf("source_invoice_key")))
    selected = selected.withColumn("invoice_id", invoice_id_udf("invoice_key", "source_system_code", "source_record_id"))
    selected = selected.withColumn("source_priority", F.lit(SOURCE_PRIORITY[source]))
    selected = selected.join(type_reference, "invoice_query_type_code", "left")
    # 查询码已知时票种名称统一取参照标准名，避免来源原文写法（数电票/数电发票）导致一码多名；未映射的保留来源原文
    selected = selected.withColumn("invoice_type_name", F.coalesce(F.col("reference_type_name"), F.col("invoice_type_name")))
    frames.append(selected.drop("reference_type_name"))

org_table = f"{CDP_CAT}.{STG_DB}.{ORG_REF_TBL}"
org_version = int(DeltaTable.forName(spark, org_table).history(1).select("version").first()["version"])
def organization_code_key(tax_id):
    """统一社会信用代码第9-17位=组织机构码，15位旧税号第7-15位同为组织机构码；登记机关码不同，只比这9位。"""
    return (F.when(tax_id.rlike(LEGACY_TAX_ID.pattern), F.concat(F.lit("ORG:"), tax_id.substr(7, 9)))
        .when(tax_id.rlike("^[0-9A-Z]{18}$"), F.concat(F.lit("ORG:"), tax_id.substr(9, 9))))


def company_lookup_key(tax_id):
    return F.coalesce(F.when(tax_id.rlike(LEGACY_TAX_ID.pattern), organization_code_key(tax_id)), tax_id)


organization_reference = (spark.read.option("versionAsOf", org_version).table(org_table)
    .select(F.upper(standard_text(F.col("nsrsbh"))).alias("organization_tax_id"),
        standard_text(F.col("company_code")).alias("organization_company_code")))
organizations = (organization_reference
    .unionByName(organization_reference.select(organization_code_key(F.col("organization_tax_id")).alias("organization_tax_id"),
        "organization_company_code").filter(F.col("organization_tax_id").isNotNull()))
    .groupBy("organization_tax_id").agg(F.collect_set("organization_company_code").alias("company_codes"))
    .select("organization_tax_id", F.size("company_codes").alias("company_mapping_count"),
        F.when(F.size("company_codes") == 1, F.element_at("company_codes", 1)).alias("mapped_company_code")))
display(spark.createDataFrame(snapshots, "source_system_code STRING, table_name STRING, delta_version LONG, source_references LONG"))
# 报销占用指纹：TE同号码+开票日期+价税合计，覆盖无可靠票键的票
fingerprint_usable = ((F.col("source_system_code") == "te") & F.col("invoice_number").isNotNull()
    & F.col("invoice_date").isNotNull() & F.col("total_amount").isNotNull())
frames = [frame.withColumn("duplicate_fingerprint", F.when(fingerprint_usable, F.sha2(F.concat_ws("|",
    F.upper("invoice_number"), F.col("invoice_date").cast("string"), F.col("total_amount").cast("string")), 256)))
    for frame in frames]
# 唯一性：T&E无票键的票不能与已有记录分成两条。
# A) 20位数电号码，与乐企/Excel同号码+日期+价税合计唯一对应一个票键时，并入该票键（T&E常因类别填成非增值税或误填发票代码而没生成票键）
# B) 仍无票键的T&E票按指纹（号码+日期+价税合计）归并，销方税号冲突时不并
_te_position = list(SOURCE_TABLES).index("te")
official_key_map = (frames[0].unionByName(frames[1])
    .filter(F.col("invoice_key").isNotNull() & F.col("invoice_number").isNotNull()
        & F.col("invoice_date").isNotNull() & F.col("total_amount").isNotNull())
    .groupBy(F.upper("invoice_number").alias("match_number"), F.col("invoice_date").alias("match_date"),
        F.col("total_amount").alias("match_total"))
    .agg(F.collect_set("invoice_key").alias("match_keys"))
    .filter(F.size("match_keys") == 1)
    .select("match_number", "match_date", "match_total", F.element_at("match_keys", 1).alias("matched_key")))
_te = frames[_te_position]
_te_attachable = (F.col("invoice_key").isNull() & F.col("invoice_number").rlike("^[0-9]{20}$"))  # 20位号码只可能是数电票，T&E填的发票代码是OCR噪声，不作为排除条件
_te = (_te.join(official_key_map, _te_attachable & (F.upper(_te["invoice_number"]) == F.col("match_number"))
        & (_te["invoice_date"] == F.col("match_date")) & (_te["total_amount"] == F.col("match_total")), "left")
    .drop("match_number", "match_date", "match_total"))
_te = (_te.withColumn("invoice_id", F.when(F.col("matched_key").isNotNull(),
            invoice_id_udf("matched_key", "source_system_code", "source_record_id")).otherwise(F.col("invoice_id")))
    .withColumn("invoice_key", F.coalesce("invoice_key", "matched_key")).drop("matched_key"))
_fingerprint_window = Window.partitionBy("duplicate_fingerprint")
_te = _te.withColumn("invoice_id", F.when(F.col("invoice_key").isNull() & F.col("duplicate_fingerprint").isNotNull()
        & (F.size(F.collect_set("seller_tax_id").over(_fingerprint_window)) <= 1),
        F.sha2(F.concat_ws("|", F.lit("invoice_fingerprint"), F.col("duplicate_fingerprint")), 256))
    .otherwise(F.col("invoice_id")))
frames = [_te if position == _te_position else frame for position, frame in enumerate(frames)]
fingerprints = (frames[list(SOURCE_TABLES).index("te")].filter(F.col("duplicate_fingerprint").isNotNull())
    .withColumn("usage_report", F.coalesce("source_reference.report_number", "source_record_id"))
    .withColumn("usage_header", F.coalesce("source_reference.report_header_id", "source_record_id"))
    .groupBy("duplicate_fingerprint", "usage_report", "usage_header").agg(
        F.count(F.lit(1)).alias("header_uses"), F.max("source_reference.report_number").alias("report_number"))
    .groupBy("duplicate_fingerprint", "usage_report").agg(
        F.max("header_uses").alias("report_uses"), F.max("report_number").alias("report_number"))
    .groupBy("duplicate_fingerprint").agg(F.sum("report_uses").cast("long").alias("fingerprint_count"),
        F.array_sort(F.collect_set("report_number")).alias("fingerprint_reports")))
combined = (frames[0].unionByName(frames[1]).unionByName(frames[2])
    .join(fingerprints, "duplicate_fingerprint", "left")
    .join(organizations, company_lookup_key(F.col("buyer_tax_id")) == F.col("organization_tax_id"), "left")
    .drop("organization_tax_id").withColumn("organization_reference_version", F.lit(org_version).cast("long")).persist())
cached_frames = [combined]

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 运行台账：模式裁定、并发防护、RUNNING 登记
# MAGIC 异常退出会残留 RUNNING 行：6小时冷却期内拒绝重跑，超期后可重跑或人工改台账。

# COMMAND ----------

run_table = f"{STG_DB}.{DWD_RUN_TBL}"
check_table = f"{CSTG_DB}.{CSTG_LEQI_CHECK_TBL}"
for required_table in (run_table, check_table):
    if not spark.catalog.tableExists(required_table):
        raise RuntimeError(f"{required_table} 不存在，先运行 setup/create_tables")
if "lookup_attempt_count" not in spark.table(check_table).columns:
    spark.sql(f"ALTER TABLE {check_table} ADD COLUMNS (lookup_attempt_count INT COMMENT '官方明确否定(02/03/04/09)累计次数，达上限不再自动重查；EXC不计；规则调整时间前的结果不计入')")
if "lookup_error_count" not in spark.table(check_table).columns:
    spark.sql(f"ALTER TABLE {check_table} ADD COLUMNS (lookup_error_count INT COMMENT '网关异常(EXC)累计次数，达上限不再自动重查；规则调整时间前的结果不计入')")

runs = spark.table(run_table).filter(F.col("workflow") == "WF-B")
if runs.filter((F.col("status") == "RUNNING")
        & (F.col("started_at") >= F.lit(datetime.now() - timedelta(hours=6)))).limit(1).count():
    raise RuntimeError("存在6小时内的RUNNING运行记录：并发运行或上次异常退出未满冷却期，人工核对台账后再跑")
last_success_rows = (runs.filter((F.col("status") == "SUCCESS") & (F.col("dictionary_version") == DICTIONARY_VERSION))
    .orderBy(F.desc("started_at")).limit(1).collect())
last_success = last_success_rows[0] if last_success_rows else None

full_reasons = []
if last_success is None:
    full_reasons.append("无同字典版本SUCCESS台账")
elif last_success.org_version != org_version:
    full_reasons.append(f"主体参照版本变化 {last_success.org_version}->{org_version}，公司映射需全量对齐")
if not spark.table(header_table).limit(1).count():
    full_reasons.append("DWD票头为空")
latest_run_rows = runs.orderBy(F.desc("started_at")).limit(1).collect()
if latest_run_rows and latest_run_rows[0].status == "FAILED" and latest_run_rows[0].error_detail == "ConservationError":
    full_reasons.append("上轮全局守恒失败，自动全量重建")
run_mode = "full" if full_reasons else "incremental"

snapshot_versions = {snapshot[0]: snapshot[2] for snapshot in snapshots}
run_id = f"WFB-{get_beijing_time(fmt='%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
run_row = dict(run_id=run_id, workflow="WF-B", run_mode=run_mode, dictionary_version=DICTIONARY_VERSION,
    status="RUNNING", started_at=datetime.now(), finished_at=None,
    leqi_version=snapshot_versions["leqi"], excel_version=snapshot_versions["excel"],
    te_version=snapshot_versions["te"], org_version=org_version,
    leqi_watermark=None, excel_watermark=None, te_watermark=None,
    status_watermark=None, check_watermark=None, processed_invoice_count=None, error_detail=None)
run_schema = spark.table(run_table).schema
merge_upsert(spark.createDataFrame([run_row], schema=run_schema), run_table, ["run_id"])
print(f"run_id={run_id} mode={run_mode}"
      + (f"（强制全量：{'；'.join(full_reasons)}）" if full_reasons else "")
      + " 定向查验常开(无票数上限)")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 定向查验、增量范围、归并评估与写入
# MAGIC 缺键来源技术标识不当真实发票数量；来源质量码可重叠，不相加计算人工票数。
# MAGIC 人工核正流程尚未接入：本轮处理范围内存在非自动review_status即停，不覆盖人工结果。
# MAGIC 失败时台账标FAILED（只记异常类型名）；成功时回写五路水位与处理票数。

# COMMAND ----------

try:
    # ---- 3.1 定向单票查验：无乐企来源且存在待解决问题（或T&E新票）的票，逐票调官方查验接口，命中即用于修正 ----
    lookup_stats = {"candidates": 0, "attempts": 0, "queried": 0, "found": 0, "failed": 0}
    group_stats = combined.groupBy("invoice_id").agg(
        F.max(F.when(F.col("source_system_code") == "leqi", 1).otherwise(0)).alias("has_leqi"),
        F.max(F.when(F.col("source_system_code") == "te", 1).otherwise(0)).alias("has_te"),
        F.max(F.col("known_non_vat").cast("int")).alias("non_vat"),
        F.collect_set("invoice_key").alias("keys"), F.collect_set("buyer_tax_id").alias("buyers"),
        F.array_union(F.collect_set("invoice_date"), F.collect_set("invoice_date_alt")).alias("dates"),
        F.collect_set("invoice_query_type_code").alias("types"),
        F.collect_set("invoice_number").alias("numbers"), F.collect_set("invoice_code").alias("codes"),
        F.collect_set("total_amount").alias("totals"), F.collect_set("amount_excluding_tax").alias("amounts"),
        F.collect_set("tax_amount").alias("taxes"),
        F.collect_set("currency_code").alias("currencies"))
    # 上轮DWD结果里仍有业务待解决原因的票才需要外调修正；技术待适配与官方修正留痕不算
    previous_open = (spark.table(header_table).select("invoice_id", F.size(F.filter("review_reasons",
        lambda reason: ~reason.isin(*sorted(TECHNICAL_REASONS | NON_BLOCKING_REASONS))
            & ~reason.startswith(OFFICIAL_CORRECTION_PREFIX) & ~reason.startswith(NON_BLOCKING_PREFIXES[0]))
        ).alias("open_reasons"),
        F.exists("review_reasons", lambda reason: reason.isin(*sorted(CHECK_OUTCOME_REASONS.values()))
        ).alias("had_negative_check"),
        F.array_contains("review_reasons", "HEADER_AMOUNT_PARITY").alias("had_amount_parity")))
    # TE原始表校验码：只取数字末尾六位作查验入参（jym文档口径为后六位），不落库不打印
    te_check_codes = (spark.table(f"{CDP_CAT}.{STG_DB}.te_r_invoice")
        .select(F.col("invoice_id").cast("string").alias("te_record_id"), F.regexp_extract(
            F.regexp_replace(F.col("check_code").cast("string"), "[^0-9]", ""), "([0-9]{6})$", 1).alias("check_code6"))
        .filter(F.col("check_code6") != ""))
    check_code_sets = (combined.filter(F.col("source_system_code") == "te").select("invoice_id", "source_record_id")
        .join(te_check_codes, F.col("source_record_id") == F.col("te_record_id"))
        .groupBy("invoice_id").agg(F.collect_set("check_code6").alias("check_codes")))
    candidates_df = (group_stats.join(previous_open, "invoice_id", "left").join(check_code_sets, "invoice_id", "left")
        .filter((F.col("has_leqi") == 0) & (F.col("non_vat") == 0)
            & ((F.col("has_te") == 1) | F.coalesce(F.col("had_negative_check"), F.lit(False))
                | F.coalesce(F.col("had_amount_parity"), F.lit(False)))
            & ((F.col("open_reasons") > 0) | (F.col("open_reasons").isNull() & (F.col("has_te") == 1)))
            & (F.size("keys") == 1) & (F.size("numbers") == 1) & (F.size("codes") <= 1))
        .select(F.element_at("keys", 1).alias("invoice_key"), "buyers",
            F.when(F.col("has_te") == 1, F.lit("TE")).when(F.coalesce(F.col("had_negative_check"), F.lit(False)),
                F.lit("EXCEL_RETRY")).otherwise(F.lit("EXCEL_PARITY")).alias("scope"),
            F.element_at("numbers", 1).alias("invoice_number"),
            F.when(F.size("codes") == 1, F.element_at("codes", 1)).alias("invoice_code"),
            F.coalesce("check_codes", F.array().cast("array<string>")).alias("check_codes"),
            "dates", "types", "totals", "amounts", "taxes"))
    lookup_orgs = {}
    for row in (spark.read.option("versionAsOf", org_version).table(org_table)
            .filter(F.col("sydwptbh").isNotNull() & (F.trim("sydwptbh") != ""))
            .select(F.upper(F.trim("nsrsbh")).alias("nsrsbh"), "sydwptbh").collect()):
        if row.nsrsbh in lookup_orgs and lookup_orgs[row.nsrsbh] != row.sydwptbh:
            raise RuntimeError(f"ref_org 中税号 {row.nsrsbh} 对应多个平台编号，先治理参照")
        lookup_orgs[row.nsrsbh] = row.sydwptbh
    now = datetime.now()
    retry_cutoff = F.greatest(F.when(F.col("returncode") == "EXC", F.lit(now - timedelta(hours=LOOKUP_ERROR_RETRY_HOURS))
        ).otherwise(F.lit(now - timedelta(days=LOOKUP_RETRY_DAYS))), F.lit(LOOKUP_RULES_CHANGED_AT))
    skip_keys = (spark.table(check_table)
        .filter(F.col("found")  # 已命中永久缓存；查无/不一致/异常在各自重试间隔内不重复调
            | (F.col("checked_at") >= retry_cutoff)
            | ((F.coalesce(F.col("lookup_attempt_count"), F.lit(0)) >= LOOKUP_MAX_ATTEMPTS)
                & (F.col("checked_at") >= F.lit(LOOKUP_RULES_CHANGED_AT)))
            | ((F.coalesce(F.col("lookup_error_count"), F.lit(0)) >= LOOKUP_MAX_ERRORS)
                & (F.col("checked_at") >= F.lit(LOOKUP_RULES_CHANGED_AT))))
        .select("invoice_key"))
    prior_counts = {row.invoice_key: (row.lookup_attempt_count or 0, row.lookup_error_count or 0)
        for row in spark.table(check_table)
        .filter(~F.col("found") & (F.col("checked_at") >= F.lit(LOOKUP_RULES_CHANGED_AT)))
        .select("invoice_key", "lookup_attempt_count", "lookup_error_count").collect()}
    exhausted = sum(attempts >= LOOKUP_MAX_ATTEMPTS or errors >= LOOKUP_MAX_ERRORS for attempts, errors in prior_counts.values())
    print(f"已达重试上限（明确否定{LOOKUP_MAX_ATTEMPTS}次或异常{LOOKUP_MAX_ERRORS}次）不再自动查验的票：{exhausted}张", flush=True)
    lookup_targets, skipped = [], {"no_platform_buyer": 0, "no_query_input": 0, "buyer_tried_all": 0}
    for row in candidates_df.join(skip_keys, "invoice_key", "left_anti").orderBy("invoice_key").toLocalIterator():
        candidate = row.asDict()
        candidate["prior_attempts"], candidate["prior_errors"] = prior_counts.get(candidate["invoice_key"], (0, 0))
        # 只能以本单位身份查验：购方须在主体参照中开通平台编号
        candidate["buyers"] = [buyer for buyer in candidate["buyers"] or [] if buyer in lookup_orgs]
        if not candidate["buyers"] and candidate["scope"] == "TE" and len(lookup_orgs) <= LOOKUP_ALL_BUYERS_MAX:
            # T&E购方税号缺失或手录错误（不在参照）：逐个已开通主体尝试，官方命中的购方即真实购方
            candidate["buyers"] = sorted(lookup_orgs)
            candidate["buyer_tried_all"] = True
            skipped["buyer_tried_all"] += 1
        if not candidate["buyers"]:
            skipped["no_platform_buyer"] += 1
        elif not lookup_attempts(candidate, FPLX_RULES):
            skipped["no_query_input"] += 1
        else:
            lookup_targets.append(candidate)
    lookup_stats["candidates"] = len(lookup_targets)
    print(f"乐企接口查验范围：含T&E引用的票、上轮查验返回查无/不一致/非本单位的Excel票，以及金额勾稽不符的Excel票；"
          f"本轮待查验{len(lookup_targets)}张（T&E {sum(target['scope'] == 'TE' for target in lookup_targets)}张、"
          f"Excel重试 {sum(target['scope'] == 'EXCEL_RETRY' for target in lookup_targets)}张、"
          f"Excel金额勾稽 {sum(target['scope'] == 'EXCEL_PARITY' for target in lookup_targets)}张；"
          "已排除缓存命中/重试间隔内及缺入参的票；不是来源引用行数）；三源归并范围不变", flush=True)
    print(f"定向查验无法发起：购方未开通平台编号{skipped['no_platform_buyer']}张，"
          f"缺日期/金额/票类或需校验码{skipped['no_query_input']}张；"
          f"其中购方缺失或不在参照、改按全部已开通主体逐个尝试的T&E票{skipped['buyer_tried_all']}张（已开通主体{len(lookup_orgs)}个）")
    # 前置探针：乐企已有的近三个月票（官方必然存在）走同一套入参；通过率不足说明接口/权限/入参口径有问题，
    # 本轮跳过外调以免大批量无效调用；只打印返回码，不落缓存
    probe_rows = (combined.filter((F.col("source_system_code") == "leqi") & F.col("buyer_tax_id").isin(list(lookup_orgs))
            & F.col("invoice_query_type_code").isin(*sorted(FPLX_RULES["amount_basis"])) & F.col("invoice_number").isNotNull()
            & (F.col("invoice_date") >= F.add_months(F.current_date(), -3)))
        .orderBy(F.rand(20261110)).limit(LOOKUP_PROBE_SIZE)
        .select("invoice_number", "invoice_code", "buyer_tax_id", "invoice_date", "invoice_query_type_code",
            "total_amount", "amount_excluding_tax").collect())

    def probe_candidate(row):
        attempts = lookup_attempts(dict(invoice_number=row["invoice_number"], invoice_code=row["invoice_code"],
            buyers=[row["buyer_tax_id"]], types=[row["invoice_query_type_code"]], dates=[row["invoice_date"]],
            totals=[row["total_amount"]] if row["total_amount"] is not None else [],
            amounts=[row["amount_excluding_tax"]] if row["amount_excluding_tax"] is not None else [], check_codes=[]),
            FPLX_RULES)
        if not attempts:
            return None
        buyer, invoice_date, fplx, kpje, jym = attempts[0]
        try:
            outcome = leqi_check_invoice(lookup_orgs[buyer], buyer, row["invoice_number"], invoice_date.strftime("%Y%m%d"),
                fplx=fplx, fpdm=row["invoice_code"], jym=jym, kpje=float(kpje) if kpje is not None else None)
            return fplx, invoice_date.strftime("%Y%m"), outcome["returncode"]
        except Exception:
            return fplx, invoice_date.strftime("%Y%m"), "EXC"
    probe_counts = {}
    with ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        for outcome in pool.map(probe_candidate, probe_rows):
            if outcome is not None:
                probe_counts[outcome] = probe_counts.get(outcome, 0) + 1
    print(f"查验探针（乐企已有票随机抽样{len(probe_rows)}张）：已有票应返回00")
    for (fplx, month, returncode), count in sorted(probe_counts.items(), key=lambda item: tuple(map(str, item[0]))):
        print(f"  探针 fplx={fplx} 月份={month} returncode={returncode} 次数={count}")
    probe_total = sum(probe_counts.values())
    probe_passed = sum(count for key, count in probe_counts.items() if key[2] == "00")
    if probe_total >= LOOKUP_PROBE_MIN_SAMPLES and probe_passed / probe_total < LOOKUP_PROBE_PASS_RATE:
        print(f"✘ 查验探针未通过（{probe_passed}/{probe_total}）：乐企已有票也查不到，接口/权限/入参口径有问题，"
              "本轮跳过定向查验（不调用、不写缓存），先把探针输出发给开发排查")
        lookup_targets = []
    returncode_counts = {}
    print(f"乐企正式查验即将开始：实际待处理{len(lookup_targets)}张，并发{LOOKUP_WORKERS}；票数不等于接口调用次数", flush=True)

    def lookup_error_kind(exc):
        """异常只归类不保留报文：HTTP状态码/网关错误码/重试耗尽/解码失败，其余记异常类名。"""
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status is not None:
            return f"HTTP状态{status}"
        text = str(exc)
        gateway = re.search(r"errorCode=(\w+)", text)
        if gateway:
            return f"网关errorCode={gateway.group(1)}"
        for marker, kind in (("仍失败", "连接或超时重试耗尽"), ("解码失败", "票面解码失败"), ("结构异常", "接口结构异常")):
            if marker in text:
                return kind
        return type(exc).__name__

    def query_candidate(candidate):
        """同票各来源取值不一致时逐组合尝试，命中即停；异常只记EXC不记异常文本。"""
        attempts = lookup_attempts(candidate, FPLX_RULES)
        checked_at = datetime.now()
        first_buyer, first_date, first_type, _, _ = attempts[0]
        row = dict(invoice_key=candidate["invoice_key"], source_record_id=f"CHK:{candidate['invoice_key']}",
            nsrsbh=first_buyer, fplx_queried=first_type, fphm=candidate["invoice_number"],
            fpdm=candidate["invoice_code"], kprq_input=first_date.strftime("%Y%m%d"), returncode=None,
            found=False, flagged=False,
            seller_nsrsbh=None, buyer_nsrsbh=None, kprq=None, amount=None, tax=None, total=None,
            fpztbz=None, safe_payload=None, payload_hash=None,
            checked_at=checked_at, cstg_loaded_at=checked_at)
        used, codes = 0, []
        best = None  # 未命中时保留信息量最高的返回码：多购方尝试不能让最后一个04覆盖03/02
        for buyer, invoice_date, fplx, kpje, jym in attempts:
            used += 1
            kprq_input = invoice_date.strftime("%Y%m%d")
            try:
                outcome = leqi_check_invoice(lookup_orgs[buyer], buyer,
                    candidate["invoice_number"], kprq_input, fplx=fplx, fpdm=candidate["invoice_code"],
                    jym=jym, kpje=float(kpje) if kpje is not None else None)
            except Exception as exc:
                codes.append((fplx, "EXC:" + lookup_error_kind(exc)))
                row.update(nsrsbh=buyer, fplx_queried=fplx, kprq_input=kprq_input, returncode="EXC")
                if best is None or LOOKUP_CODE_RANK["EXC"] <= best[0]:
                    best = (LOOKUP_CODE_RANK["EXC"], dict(nsrsbh=buyer, fplx_queried=fplx, kprq_input=kprq_input,
                        returncode="EXC", flagged=False))
                continue
            codes.append((fplx, outcome["returncode"]))
            row.update(nsrsbh=buyer, fplx_queried=outcome["fplx"], kprq_input=kprq_input, returncode=outcome["returncode"],
                found=outcome["invoice"] is not None, flagged=outcome["flagged"])
            if outcome["invoice"] is not None:
                row.update(check_row_fields(outcome["invoice"]))
                break
            rank = LOOKUP_CODE_RANK.get(outcome["returncode"], len(LOOKUP_CODE_RANK))
            if best is None or rank <= best[0]:
                best = (rank, dict(nsrsbh=buyer, fplx_queried=outcome["fplx"], kprq_input=kprq_input,
                    returncode=outcome["returncode"], flagged=outcome["flagged"]))
        if not row["found"] and best is not None:
            row.update(best[1])
        row["lookup_attempt_count"] = candidate.get("prior_attempts", 0) + int(
            not row["found"] and row["returncode"] in LOOKUP_DEFINITE_CODES)
        row["lookup_error_count"] = candidate.get("prior_errors", 0) + int(
            not row["found"] and row["returncode"] == "EXC")
        return row, used, codes
    check_rows = []
    check_table_schema = spark.table(check_table).schema

    def flush_check_rows():
        if check_rows:
            merge_upsert(spark.createDataFrame(check_rows, schema=check_table_schema), check_table, ["invoice_key"])
            check_rows.clear()
    def record_result(row, used, codes, previous=None, counts=None):
        counts = returncode_counts if counts is None else counts
        if previous is not None:  # 复查结果替换原结果，票级统计不重复计数
            lookup_stats["found"] -= int(previous["found"])
            lookup_stats["failed"] -= int(previous["returncode"] == "EXC" and not previous["found"])
            lookup_stats["queried"] -= int(previous["returncode"] not in (None, "EXC") or previous["found"])
        lookup_stats["attempts"] += used
        lookup_stats["found"] += int(row["found"])
        lookup_stats["failed"] += int(row["returncode"] == "EXC" and not row["found"])
        lookup_stats["queried"] += int(row["returncode"] not in (None, "EXC") or row["found"])
        for key in codes:
            counts[key] = counts.get(key, 0) + 1
    retry_targets, retry_counts = [], {}
    with ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        for done, (candidate, (row, used, codes)) in enumerate(zip(
                lookup_targets, pool.map(query_candidate, lookup_targets)), 1):
            record_result(row, used, codes)
            check_rows.append(row)
            if done % 100 == 0:
                print(f"  查验进度 {done}/{len(lookup_targets)}，调用{lookup_stats['attempts']}次", flush=True)
            if row["returncode"] in LOOKUP_RETRY_CODES and not row["found"] and (
                    row["returncode"] == "EXC" or not candidate.get("buyer_tried_all")):  # 逐主体尝试的票无异常即已穷尽，不再整轮复查
                retry_targets.append((candidate, row))
            if len(check_rows) >= LOOKUP_FLUSH_SIZE:
                flush_check_rows()
    flush_check_rows()
    if retry_targets:
        # 高并发下网关会返回500，同入参在低并发下曾大量由“不一致”转为命中；未命中的结果降并发复查一次再落缓存
        print(f"查验未命中 {len(retry_targets)} 张（异常/查无/不一致/非本单位），降并发（{LOOKUP_RETRY_WORKERS}）复查一次", flush=True)
        flipped = 0
        targets_only = [candidate for candidate, _ in retry_targets]
        with ThreadPoolExecutor(max_workers=LOOKUP_RETRY_WORKERS) as retry_pool:
            for done, ((candidate, previous), (row, used, codes)) in enumerate(zip(
                    retry_targets, retry_pool.map(query_candidate, targets_only)), 1):
                record_result(row, used, codes, previous, retry_counts)
                flipped += int(row["found"])
                check_rows.append(row)
                if done % 100 == 0:
                    print(f"  复查进度 {done}/{len(retry_targets)}，已命中{flipped}张", flush=True)
        flush_check_rows()
        print(f"降并发复查：复查后命中{flipped}张，维持未命中{len(retry_targets) - flipped}张", flush=True)
    print(f"定向查验：候选{lookup_stats['candidates']} 调用{lookup_stats['attempts']}次 "
          f"已得结果{lookup_stats['queried']} 命中票面{lookup_stats['found']} 失败{lookup_stats['failed']}")
    # 返回码按（票类,返回码）统计，用于区分查无/不一致/参数问题；不含票面取值
    for (fplx, returncode), count in sorted(returncode_counts.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))):
        print(f"  查验返回 fplx={fplx} returncode={returncode} 次数={count}")
    for (fplx, returncode), count in sorted(retry_counts.items(), key=lambda item: (str(item[0][0]), str(item[0][1]))):
        print(f"  复查返回 fplx={fplx} returncode={returncode} 次数={count}")
    # ---- 3.2 增量范围：三源/查验表水位后有变化的票（含本轮新查验） ----
    if run_mode == "full":
        processed_ids = combined.select("invoice_id").distinct()
    else:
        source_condition = F.lit(False)
        for source in SOURCE_TABLES:
            watermark = getattr(last_success, f"{source}_watermark")
            condition = F.col("source_system_code") == source
            if watermark is not None:
                condition = condition & (F.col("source_reference.source_loaded_at") > F.lit(watermark))
            source_condition = source_condition | condition
        changed_ids = combined.filter(source_condition).select("invoice_id")
        check_frame = spark.table(check_table)
        if last_success.check_watermark is not None:
            check_frame = check_frame.filter(F.col("cstg_loaded_at") > F.lit(last_success.check_watermark))
        check_ids = combined.join(check_frame.select(F.col("invoice_key").alias("changed_key")),
            combined["invoice_key"] == F.col("changed_key"), "left_semi").select("invoice_id")
        changed = changed_ids.union(check_ids).distinct()
        # 查重指纹相同的票互为对象，任一变化时一并重评
        changed_fingerprints = (combined.join(changed, "invoice_id", "left_semi")
            .filter(F.col("duplicate_fingerprint").isNotNull()).select("duplicate_fingerprint").distinct())
        fingerprint_ids = combined.join(changed_fingerprints, "duplicate_fingerprint", "left_semi").select("invoice_id")
        processed_ids = changed.union(fingerprint_ids).distinct()
        # 本轮变化的红字票所指的蓝票一并重评，否则蓝票本身没变化时永远看不到新红字票
        changed_red_refs = (combined.join(processed_ids, "invoice_id", "left_semi")
            .filter((F.col("is_blue_invoice") == False) & (F.length("referenced_blue_invoice_number") == 20))
            .select(F.col("referenced_blue_invoice_number").alias("blue_ref")).distinct())
        linked_blue_ids = (combined.filter((F.col("is_blue_invoice") == True) & (F.length("invoice_number") == 20))
            .join(F.broadcast(changed_red_refs), F.col("invoice_number") == F.col("blue_ref"), "left_semi")
            .select("invoice_id"))
        processed_ids = processed_ids.union(linked_blue_ids).distinct()
    processed_ids = processed_ids.persist()
    cached_frames.append(processed_ids)
    processed_count = processed_ids.count()
    print(f"本轮处理范围：{processed_count} 张票（mode={run_mode}）")

    # ---- 3.3 查验命中票面：票头/商品/要素按乐企增量同一口径解析，按票键连接；无乐企来源的票作官方组 ----
    def payload(path):
        return F.get_json_object("safe_payload", f"$.{path}")
    raw_check_items = F.from_json(payload("hwxx"), T.ArrayType(T.StructType(
        [T.StructField(key, T.StringType()) for key in CHECK_ITEM_KEYS])))
    check_items = F.transform(raw_check_items, lambda x: project_item(F.struct(
        F.coalesce(x["xh"], x["mxxh"]).alias("xh"), F.coalesce(x["xmmc"], x["mc"]).alias("name"),
        x["ggxh"].alias("spec"), x["dw"].alias("unit"), F.coalesce(x["fpjysl"], x["sl"]).alias("qty"),
        F.coalesce(x["fpjydj"], x["dj"]).alias("price"), F.coalesce(x["slv"], x["sl1"]).alias("rate"),
        x["je"].alias("amount"), x["se"].alias("tax"), F.coalesce(x["sphfwssflhbbm"], x["spbm"]).alias("tax_code"),
        x["kce"].alias("kce")), "leqi"))
    check_elements = element_udf(F.to_json(F.filter(F.array(*[F.struct(F.lit(path).alias("type"),
        payload(path).alias("data")) for path in CHECK_ELEMENT_PATHS]), lambda x: x["data"].isNotNull())))
    empty_items = F.array().cast(T.ArrayType(T.StructType([T.StructField(name, item_schema[name].dataType) for name in item_fields])))
    check_evidence = (spark.table(check_table).filter(F.col("found"))
        .join(type_reference, F.col("fplx_queried") == F.col("invoice_query_type_code"), "left")
        .join(organizations, company_lookup_key(F.upper("buyer_nsrsbh")) == F.col("organization_tax_id"), "left")
        .select(F.col("invoice_key").alias("evidence_key"), F.struct(
            F.col("source_record_id"),
            F.upper("buyer_nsrsbh").alias("buyer_tax_id"), F.upper("seller_nsrsbh").alias("seller_tax_id"),
            F.col("kprq").alias("invoice_date"), F.col("amount").alias("amount_excluding_tax"),
            F.col("tax").alias("tax_amount"), F.col("total").alias("total_amount"), F.col("checked_at"),
            standard_text(payload("xsfmc")).alias("seller_name"), standard_text(payload("gmfmc")).alias("buyer_name"),
            standard_text(payload("bz")).alias("remarks"),
            F.col("fplx_queried").alias("invoice_query_type_code"), F.col("reference_type_name").alias("invoice_type_name"),
            F.col("mapped_company_code"), F.col("company_mapping_count"),
            F.coalesce(check_items, empty_items).alias("standard_items"),
            check_elements.alias("standard_elements")).alias("check_evidence")))
    checked = (combined.join(check_evidence, combined["invoice_key"] == F.col("evidence_key"), "left")
        .drop("evidence_key"))
    # 官方查验给出的否定结果（02查无/03不一致/04非本单位）按票键连接，落成明确问题原因
    check_outcomes = (spark.table(check_table).filter(~F.col("found") & F.col("returncode").isin(*sorted(CHECK_OUTCOME_REASONS)))
        .select(F.col("invoice_key").alias("outcome_key"),
            F.struct("returncode", "checked_at").alias("check_outcome")))
    checked = (checked.join(check_outcomes, checked["invoice_key"] == F.col("outcome_key"), "left")
        .drop("outcome_key"))
    check_groups = (checked.filter(F.col("check_evidence").isNotNull() & ~F.col("known_non_vat"))
        .join(combined.filter(F.col("source_system_code") == "leqi").select("invoice_id"), "invoice_id", "left_anti")
        .groupBy("invoice_id").agg(F.first("check_evidence").alias("evidence"))
        .select("invoice_id", F.lit("leqi_check").alias("source_system_code"),
            F.col("evidence.source_record_id").alias("source_record_id"),
            F.col("evidence.standard_items").alias("standard_items"),
            F.col("evidence.standard_elements").alias("standard_elements")).persist())
    cached_frames.append(check_groups)

    if processed_count:
        scoped = checked.join(processed_ids, "invoice_id", "left_semi")
        group_rows = (scoped.select("invoice_id", "source_system_code", "source_record_id", "standard_items", "standard_elements")
            .unionByName(check_groups.join(processed_ids, "invoice_id", "left_semi")))

        # ---- 3.4 逐票评估（状态快照列不进UDF，评估后按票键连接） ----
        selection_fields = ["selected_item_source", "selected_item_record", "selected_element_source", "selected_element_record"]
        excluded_fields = {"record_hash", "loaded_at", *OFFICIAL_STATUS_JOIN_FIELDS, *REVERSAL_FIELDS}
        evaluation_type = T.StructType([
            field for field in header_schema.fields if field.name not in excluded_fields
        ] + [T.StructField(name, T.StringType()) for name in selection_fields])
        evaluation_udf = F.udf(evaluate_invoice_sources, evaluation_type)
        grouped = scoped.groupBy("invoice_id").agg(
            F.collect_list(F.struct(*[F.col(name) for name in scoped.columns])).alias("source_rows"))
        evaluated = grouped.select(evaluation_udf("source_rows").alias("evaluation")).select("evaluation.*").persist()
        cached_frames.append(evaluated)
        headers = evaluated.drop(*selection_fields).select("*", *[
            F.lit(None).cast(header_schema[name].dataType).alias(name) for name in OFFICIAL_STATUS_JOIN_FIELDS])
        # ---- 3.4b 红蓝关联（评估后按原蓝字号码连接，不进逐票UDF） ----
        # 池内红字票=本轮已评估的红字票+未处理的存量红字票（全量模式无存量）；仅20位数电号关联，传统号码跨代码会重号不关联
        red_filter = (F.col("is_blue_invoice") == False) & (F.length("referenced_blue_invoice_number") == 20)
        red_columns = [F.col("referenced_blue_invoice_number").alias("blue_ref"), F.col("total_amount").alias("red_total")]
        pool_reds = (spark.table(header_table).join(processed_ids, "invoice_id", "left_anti")
            .filter(red_filter).select(*red_columns)
            .unionByName(headers.filter(red_filter).select(*red_columns)))
        red_index = pool_reds.groupBy("blue_ref").agg(F.count("*").alias("linked_red_invoice_count"),
            F.sum(F.abs("red_total")).alias("linked_red_total_amount"))
        reversal_type_udf = F.udf(classify_reversal, T.StringType())
        blue_condition = (F.col("is_blue_invoice") == True) & (F.length("invoice_number") == 20)
        headers = (headers.join(F.broadcast(red_index), F.col("invoice_number") == F.col("blue_ref"), "left")
            .withColumn("linked_red_invoice_count", F.when(blue_condition,
                F.coalesce(F.col("linked_red_invoice_count"), F.lit(0))))
            .withColumn("linked_red_total_amount", F.when(blue_condition, F.col("linked_red_total_amount")))
            .withColumn("reversal_derived_type", F.when(blue_condition & (F.col("linked_red_invoice_count") > 0),
                reversal_type_udf("linked_red_total_amount", "total_amount")))
            .drop("blue_ref"))
        # 类型对齐到票头字典：count→INT、amount→DECIMAL(18,2)；否则record_hash的to_json受聚合类型漂移影响
        for reversal_name in REVERSAL_FIELDS:
            headers = headers.withColumn(reversal_name, F.col(reversal_name).cast(header_schema[reversal_name].dataType))
        item_selection = evaluated.select("invoice_id", F.col("selected_item_source").alias("selected_source"),
            F.col("selected_item_record").alias("selected_record"))
        items = (group_rows.join(item_selection, "invoice_id", "left")
            .select("invoice_id", "source_system_code", "source_record_id", "selected_source", "selected_record",
                F.posexplode("standard_items").alias("item_position", "item")))
        items = items.select("invoice_id", "source_system_code", "source_record_id", "item_position", "item.*",
            ((F.col("source_system_code") == F.col("selected_source")) &
             (F.col("source_record_id") == F.col("selected_record"))).alias("is_selected"))
        element_selection = evaluated.select("invoice_id", F.col("selected_element_source").alias("selected_source"),
            F.col("selected_element_record").alias("selected_record"))
        elements = group_rows.join(element_selection, "invoice_id", "left").select(
            "invoice_id", "source_system_code", "source_record_id", "selected_source", "selected_record",
            F.explode("standard_elements").alias("element"))
        elements = elements.select("invoice_id", "source_system_code", "source_record_id", "element.*",
            ((F.col("source_system_code") == F.col("selected_source")) &
             (F.col("source_record_id") == F.col("selected_record"))).alias("is_selected"))

        prepared = []
        for result, table_name, schema, keys in [
            (headers, header_table, header_schema, ["invoice_id"]),
            (items, item_table, item_schema, ["invoice_id", "source_system_code", "source_record_id", "item_position"]),
            (elements, element_table, element_schema, ["invoice_id", "source_system_code", "source_record_id", "element_position"]),
        ]:
            content_columns = [field.name for field in schema.fields if field.name not in {"record_hash", "loaded_at"}]
            result = result.select(*content_columns)
            result = result.withColumn("record_hash", F.sha2(F.to_json(F.struct(*content_columns),
                options={"ignoreNullFields": "false"}), 256)).withColumn("loaded_at", F.current_timestamp())
            result = result.select(*schema.fieldNames()).persist()
            cached_frames.append(result)
            if result.schema.simpleString() != schema.simpleString():
                raise ValueError(f"{table_name} 输出与统一字段契约不一致，停止写入")
            if result.groupBy(*keys).count().filter(F.col("count") != 1).limit(1).count():
                raise ValueError(f"{table_name} 输出主键重复，停止写入")
            prepared.append((result, table_name, keys, result.count()))

        # ---- 3.5 写前守恒（处理范围内）与存量保护 ----
        scoped_sources = scoped.count()
        reference_total = prepared[0][0].agg(F.sum(F.size("source_references"))).first()[0] or 0
        if reference_total != scoped_sources:
            raise ValueError("写前来源引用数不守恒（处理范围），停止写入")
        if (group_rows.agg(F.sum(F.size("standard_items"))).first()[0] or 0) != prepared[1][3]:
            raise ValueError("写前来源商品数不守恒（处理范围），停止写入")
        if (group_rows.agg(F.sum(F.size("standard_elements"))).first()[0] or 0) != prepared[2][3]:
            raise ValueError("写前标准要素记录数不守恒（处理范围），停止写入")
        protected = (spark.table(header_table).join(processed_ids, "invoice_id", "left_semi")
            .filter(~F.col("review_status").isin(*sorted(AUTOMATIC_REVIEW_STATUSES)) | F.col("review_status").isNull()))
        if protected.limit(1).count():
            raise ValueError("本轮处理范围内存在人工复核结果或未知状态；需先接入人工结果保护规则，停止覆盖")
        for result, table_name, keys, _ in prepared:
            if spark.table(table_name).groupBy(*keys).count().filter(F.col("count") != 1).limit(1).count():
                raise ValueError(f"{table_name} 存量主键重复，停止")
        if run_mode == "full":
            for result, table_name, keys, _ in prepared:
                coverage_keys = keys if table_name == header_table else ["invoice_id"]
                coverage = result.select(*keys) if table_name == header_table else prepared[0][0].select("invoice_id")
                if spark.table(table_name).join(coverage, coverage_keys, "left_anti").limit(1).count():
                    raise ValueError(f"{table_name} 存在本轮无法解释的旧票身份；需核实来源删除/身份纠正，停止，不自动删票")

        # ---- 3.6 写入：票头 upsert；子表 upsert + 仅删本轮处理票的派生旧行 ----
        display(prepared[0][0].groupBy("identity_status", "review_status", "source_system_code").count())
        # 定位用诊断：原因码可重叠，不相加；OFFICIAL_CORRECTION 按字段统计官方纠正了哪些来源差异
        display(prepared[0][0].select("source_system_code", F.explode("review_reasons").alias("reason"))
            .groupBy("source_system_code", "reason").count().orderBy(F.desc("count")))
        display(prepared[0][0].groupBy("verify_status", "verify_basis", "duplicate_status").count().orderBy(F.desc("count")))
        display(prepared[0][0].filter(F.array_contains("review_reasons", "COMPANY_MAPPING_REQUIRED"))
            .groupBy("buyer_tax_id", "company_mapping_status").count().orderBy(F.desc("count")).limit(200))
        for result, table_name, keys, expected_count in prepared:
            condition = " AND ".join(f"target.{key} = source.{key}" for key in keys)
            (DeltaTable.forName(spark, table_name).alias("target").merge(result.alias("source"), condition)
                .whenMatchedUpdateAll(condition="NOT (target.record_hash <=> source.record_hash)")
                .whenNotMatchedInsertAll()
                .execute())
            if table_name != header_table:
                stale_keys = (spark.table(table_name).join(processed_ids, "invoice_id", "left_semi")
                    .select(*keys).exceptAll(result.select(*keys)))
                if stale_keys.limit(1).count():
                    (DeltaTable.forName(spark, table_name).alias("target")
                        .merge(stale_keys.alias("source"), condition)
                        .whenMatchedDelete().execute())
            actual = spark.table(table_name).join(processed_ids, "invoice_id", "left_semi")
            expected_hashes = result.select(*keys, "record_hash")
            actual_hashes = actual.select(*keys, "record_hash")
            if actual.count() != expected_count or expected_hashes.exceptAll(actual_hashes).limit(1).count() or actual_hashes.exceptAll(expected_hashes).limit(1).count():
                raise ValueError(f"{table_name} 写后数量/内容核对失败（处理范围），下游不得发布")
            print(f"写后核对通过: {table_name} rows={expected_count}")
    else:
        print("无增量票，跳过归并评估与写入")

    # ---- 3.7 全局守恒：DWD 必须与当前 CSTG 全量对齐（兼盖CSTG删除/身份纠正） ----
    combined_total = combined.count()
    dwd_references = spark.table(header_table).agg(F.sum(F.size("source_references"))).first()[0] or 0
    if dwd_references != combined_total:
        raise ConservationError(f"全局来源引用数不守恒（DWD={dwd_references} CSTG={combined_total}）："
                         "疑似CSTG删除或身份纠正，下一轮自动全量重跑；若全量被旧票护栏拦停则需人工核实")
    check_sizes = check_groups.agg(F.sum(F.size("standard_items")), F.sum(F.size("standard_elements"))).first()
    expected_items_global = (combined.agg(F.sum(F.size("standard_items"))).first()[0] or 0) + (check_sizes[0] or 0)
    if spark.table(item_table).count() != expected_items_global:
        raise ConservationError("全局商品行数不守恒：下一轮自动全量重跑；若仍不符需人工核实")
    expected_elements_global = (combined.agg(F.sum(F.size("standard_elements"))).first()[0] or 0) + (check_sizes[1] or 0)
    if spark.table(element_table).count() != expected_elements_global:
        raise ConservationError("全局要素行数不守恒：下一轮自动全量重跑；若仍不符需人工核实")

    # ---- 3.8 台账收尾：水位取各表全量最大 cstg_loaded_at（含本轮查验写入） ----
    source_watermarks = {row["source_system_code"]: row["wm"] for row in combined.groupBy("source_system_code")
        .agg(F.max(F.col("source_reference.source_loaded_at")).alias("wm")).collect()}
    run_row.update(status="SUCCESS", finished_at=datetime.now(),
        leqi_watermark=source_watermarks.get("leqi"), excel_watermark=source_watermarks.get("excel"),
        te_watermark=source_watermarks.get("te"),
        check_watermark=spark.table(check_table).agg(F.max("cstg_loaded_at")).first()[0],
        processed_invoice_count=processed_count)
    merge_upsert(spark.createDataFrame([run_row], schema=run_schema), run_table, ["run_id"])
    print(f"DWD处理完成 run_id={run_id} mode={run_mode}：处理票数={processed_count}，全局来源引用={combined_total}；"
          "含乐企/定向查验官方值纠正票头与商品要素、验真及TE报销引用/指纹查重；税检与占用裁决不在本层")
except Exception as exc:
    run_row.update(status="FAILED", finished_at=datetime.now(), error_detail=type(exc).__name__)
    merge_upsert(spark.createDataFrame([run_row], schema=run_schema), run_table, ["run_id"])
    raise
finally:
    for cached in cached_frames:
        cached.unpersist()