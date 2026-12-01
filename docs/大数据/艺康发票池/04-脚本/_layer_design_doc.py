# -*- coding: utf-8 -*-
"""生成可评审的分层表字典、嵌入式关系图和可编辑 draw.io 文件。"""
from __future__ import annotations

import argparse
import ast
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl import Workbook, load_workbook
from _layer_design_layout import (
    Field, Table, Diagram, LAYERS, diagram_page, field_grid, grid, merged_text,
    overview_page, page_title, setup_sheet, table_page,
)


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "02-我方产出"
BOOK_NAME = "艺康发票池-分层表设计-V2.0.xlsx"
DRAWIO_NAME = "艺康发票池-分层表关系-V2.0.drawio"
BASELINE = OUTPUT / "艺康发票池-表与字段详细设计-V1.0.xlsx"
EXCEL_BASELINE = OUTPUT / "艺康发票池-历史Excel导入开发文档-V1.0.xlsx"
REVIEW_DIR = ROOT.parents[2] / "out" / "invoice-design-review"
TYPE_NAMES = {
    "StringType": "STRING", "IntegerType": "INT", "LongType": "BIGINT",
    "BooleanType": "BOOLEAN", "TimestampType": "TIMESTAMP", "DateType": "DATE",
    "DoubleType": "DOUBLE", "FloatType": "FLOAT", "ShortType": "SMALLINT",
}


def static_value(node, constants):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return constants[node.id]
    if isinstance(node, ast.JoinedStr):
        return "".join(str(static_value(part.value if isinstance(part, ast.FormattedValue) else part,
                                        constants)) for part in node.values)
    if isinstance(node, ast.Dict):
        return {static_value(key, constants): static_value(value, constants)
                for key, value in zip(node.keys, node.values)}
    if isinstance(node, (ast.List, ast.Tuple)):
        return [static_value(item, constants) for item in node.elts]
    raise ValueError(f"Unsupported static value: {type(node).__name__}")


def spark_type(node):
    assert isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    name = node.func.attr
    if name in TYPE_NAMES:
        return TYPE_NAMES[name]
    if name == "DecimalType":
        return "DECIMAL(" + ",".join(str(ast.literal_eval(argument)) for argument in node.args) + ")"
    if name == "ArrayType":
        return f"ARRAY<{spark_type(node.args[0])}>"
    if name == "StructType":
        children = [f"{ast.literal_eval(child.args[0])}:{spark_type(child.args[1])}"
                    for child in node.args[0].elts]
        return "STRUCT<" + ",".join(children) + ">"
    raise ValueError(f"Unsupported Spark type: {name}")


def sample(name, sql_type):
    short_name = name.rsplit(".", 1)[-1]
    values = {
        "inv_key": "26990000000000000001", "invoice_key": "26990000000000000001",
        "fphm": "26990000000000000001", "invoice_no": "26990000000000000001",
        "invoice_number": "26990000000000000001", "invoice_no_digital": "26990000000000000001",
        "fpdm": "NULL", "zzfpDm": "NULL", "zzfphm": "NULL", "invoice_code": "NULL",
        "fplx": "82", "request_fplx": "82", "fppzDm": "02", "fppz_dm": "02",
        "fppz_name": "电子发票（普通发票）", "fplx_name": "电子发票（普通发票）",
        "gjrq": "20261029", "is_blue": "Y", "sflzfp": "Y", "is_positive": "Y",
        "amount": "1000.00", "hjje": "1000.00", "subtotal_amount": "1000.00",
        "amount_excluding_tax": "1000.00", "tax": "130.00", "hjse": "130.00",
        "tax_amount": "130.00", "subtotal_tax_amount": "130.00", "total": "1130.00",
        "jshj": "1130.00", "total_amount": "1130.00", "total_amount_cn": "壹仟壹佰叁拾元整",
        "jshjdx": "壹仟壹佰叁拾元整", "je": "1000.00", "se": "130.00",
        "seller_name": "示例供应商有限公司", "xsfmc": "示例供应商有限公司",
        "buyer_name": "示例采购主体有限公司", "gmfmc": "示例采购主体有限公司",
        "org_name": "示例采购主体有限公司", "company_code": "DEMO01",
        "nsrsbh": "DEMO_BUYER_TAX_ID", "query_nsrsbh": "DEMO_BUYER_TAX_ID",
        "buyer_nsrsbh": "DEMO_BUYER_TAX_ID", "gmfnsrsbh": "DEMO_BUYER_TAX_ID",
        "buyer_tax_id": "DEMO_BUYER_TAX_ID", "seller_nsrsbh": "DEMO_SELLER_TAX_ID",
        "xsfnsrsbh": "DEMO_SELLER_TAX_ID", "seller_tax_id": "DEMO_SELLER_TAX_ID",
        "sydwptbh": "DEMO_PLATFORM_ID", "active_flag": "Y", "fetch_mode": "INCREMENTAL",
        "payload_schema": "leqi-v2.017/incre-sjl", "source_record_id": "DEMO-SOURCE-001",
        "record_status": "READY", "safe_error_code": "NULL", "status": "success",
        "retry_count": "0", "invoice_count": "1", "packageno": "1", "packagecount": "1",
        "source_index": "1", "xh": "1", "name": "示例商品", "xmmc": "示例商品",
        "hwhyslwfwmc": "示例商品", "unit": "件", "dw": "件", "qty": "2", "fpjysl": "2",
        "price": "500.00", "fpjydj": "500.00", "rate": "0.13", "slv": "0.130000",
        "slv_num": "0.130000", "slv_raw": "13%", "tax_rate_std": "0.13",
        "tax_code": "DEMO_TAX_CODE", "sphfwssflhbbm": "DEMO_TAX_CODE",
        "verify_status": "VERIFIED", "verify_basis": "OFFICIAL_SOURCE",
        "tax_status_purchase": "COMPLETED", "tax_status_te": "COMPLETED",
        "tax_flag_purchase": "ALLOW", "tax_flag_te": "ALLOW", "execution_status": "not_triggered",
        "track": "TE", "rule_no": "1", "publication_status": "READY",
        "identity_status": "MATCHED", "occupancy_status": "FREE", "occupy_status": "AVAILABLE",
        "occupy_source": "NULL", "occupy_doc_id": "NULL", "occupy_request_id": "NULL",
        "occupied_at": "NULL", "occupancy_version": "0", "occupancy_event_id": "NULL",
        "source_system": "TE", "source_system_code": "TE", "request_source": "TE",
        "business_type": "差旅报销", "request_id": "DEMO-REQ-001", "request_batch_id": "DEMO-REQ-001",
        "request_item_id": "DEMO-ITEM-001", "invoice_id": "DEMO-INV-001", "doc_id": "DEMO-DOC-001",
        "report_id": "DEMO-REPORT-001", "report_header_id": "DEMO-HEADER-001",
        "business_doc_id": "DEMO-DOC-001", "request_doc_id": "DEMO-DOC-001",
        "row_status": "PENDING", "voucher_no": "DEMO-VOUCHER-001", "event_id": "DEMO-EVT-001",
        "log_phase": "OUTCOME", "action_type": "ACQUIRE", "action_result": "ACQUIRED",
        "evidence_status": "complete", "result_code": "0", "status_name": "查验成功",
        "purchase_type": "禁止型", "te_type": "提示型", "purchase_action": "拒绝入账",
        "te_action": "仅前端展示", "enabled": "true", "check_object": "item",
        "file_name": "示例历史发票.xlsx", "sheet_name": "发票基础信息", "sheet_type": "基础",
        "reconcile_status": "matched", "ingest_batch_id": "DEMO-BATCH-001",
        "header_source_id": "DEMO-HEADER-SOURCE-001", "traveler_name": "示例出行人",
        "traveler_id_no": "******************", "ocr_confidence": "0.9500",
        "invoice_type_std": "82", "invoice_category_std": "VAT_E", "ocr_status_std": "已解析",
        "is_electronic": "true", "is_current": "Y", "is_deleted": "false",
        "rule_version": "rule-demo-v1", "normalization_version": "te-demo-v1",
        "quality_issues": "[]", "business_elements": "[]", "ext_json": "[]",
        "safe_payload": '{"fphm":"26990000000000000001","jshj":"1130.00"}',
        "safe_attributes_json": "{}", "evidence_json": '{"field":"items[0].slv","value":"0.13"}',
        "unusable_reasons": "[]", "tax_check_hits": "[]", "duplicate_refs": "NULL",
        "usable": "Y", "occupied_by": "NULL", "invoice_status": "正常",
        "tax_check_status": "ALLOW", "currency": "CNY", "file_hash": "a" * 64,
        "payload_hash": "b" * 64, "record_hash": "c" * 64,
    }
    if short_name in values:
        return values[short_name]
    if "hash" in short_name or "sha256" in short_name:
        return "d" * 64
    if sql_type.startswith("ARRAY"):
        return "[]"
    if sql_type.startswith("STRUCT"):
        return "{}"
    if sql_type == "TIMESTAMP":
        return "2026-11-02 08:30:00+08:00"
    if sql_type == "DATE":
        return "2026-10-29"
    if sql_type == "BOOLEAN":
        return "false"
    if sql_type in ("INT", "BIGINT", "TINYINT", "SMALLINT"):
        return "1"
    if sql_type.startswith("DECIMAL") or sql_type in ("DOUBLE", "FLOAT"):
        return "0.00"
    return "NULL"


def implemented_fields():
    constants = {}
    path = ROOT / "invoice_pool/include/Constants.py"
    for node in ast.parse(path.read_text(encoding="utf-8-sig")).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                constants[node.targets[0].id] = static_value(node.value, constants)
            except (ValueError, KeyError):
                continue
    path = ROOT / "invoice_pool/setup/create_tables.py"
    module = ast.parse(path.read_text(encoding="utf-8-sig"))
    comments = next(static_value(node.value, constants) for node in module.body
                    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "FIELD_COMMENTS")
    result = {}
    for expression in module.body:
        if not isinstance(expression, ast.Expr):
            continue
        current, calls = expression.value, []
        while isinstance(current, ast.Call) and isinstance(current.func, ast.Attribute):
            calls.append(current)
            current = current.func.value
        if not any(call.func.attr == "createIfNotExists" for call in calls):
            continue
        calls.reverse()
        table_name = next(static_value(call.args[0], constants) for call in calls if call.func.attr == "tableName")
        fields, nested = [], []
        for call in calls:
            if call.func.attr != "addColumn":
                continue
            name, data_type = ast.literal_eval(call.args[0]), spark_type(call.args[1])
            nullable = next((ast.literal_eval(keyword.value) for keyword in call.keywords
                             if keyword.arg == "nullable"), True)
            description = comments[table_name].get(name, name)
            fields.append(Field(name, data_type, description.split("（", 1)[0], description,
                                sample(name, data_type), "可空（DDL）" if nullable else "不可空（DDL）",
                                source="invoice_pool/setup/create_tables.py：DeltaTable 建表及 FIELD_COMMENTS"))
            type_node = call.args[1]
            if data_type.startswith("ARRAY<STRUCT<"):
                for child in type_node.args[0].args[0].elts:
                    child_name, child_type = ast.literal_eval(child.args[0]), spark_type(child.args[1])
                    meanings = dict(xh="明细序号", name="商品或服务名称", spec="规格型号", unit="单位", qty="数量",
                                    price="单价", rate="税率原文", amount="明细不含税金额", tax="明细税额",
                                    tax_code="税收分类编码", kce="扣除额原文")
                    nested.append(Field(f"{name}[].{child_name}", child_type, meanings[child_name],
                                        "从 hwxx 归一；保留未取得与实际值的区别。", sample(child_name, child_type),
                                        group="商品明细", source="当前乐企 CSTG 建表代码"))
        result[table_name] = (fields, nested)
    assert len(result) == 5
    corrections = {
        "gjrq": "归集日期，格式 yyyyMMdd；与票面开票日期不同。日调度缺省查询前一归集日。",
        "source_index": "包内序号，从 1 开始；与来源记录键中的最后一段一致。",
        "retry_count": "同一归集日、主体、票类、包号的重复记账计数；首次为 0，覆盖记账加 1，不等于失败次数。",
        "seller_nsrsbh": "从 xsfnsrsbh / xsfsbh 归一。税号字段的安全处置与访问范围需遵循最终安全口径。",
        "is_blue": "保留 sflzfp / sflzfpbz；当前代码在缺失时按价税合计符号补 Y/N，金额缺失仍为 NULL。不是官方作废状态。",
        "ext_json": "当前代码将 EXT_PATHS 中取得的要素封装为 type/data 集合；未纳入路径的内容仍留在 STG，不承诺全部要素已映射。",
        "invoice_key": "当前乐企键：有 fpdm 时为 fpdm-fphm，否则为 fphm。作为本表 MERGE 键；统一核心身份仍需规范化核对。",
        "record_status": "READY 表示可进入标准化；REVIEW 表示需要复核。此状态不代表验真、税检或占用通过。",
        "payload_hash": "safe_payload 的 SHA-256 内容摘要，用于核对来源内容版本。",
    }
    meanings = {
        "source_record_id": "来源记录键", "fetch_mode": "采集方式", "gjrq": "归集日期",
        "payload_schema": "报文结构版本", "safe_payload": "安全票面 JSON", "payload_hash": "安全内容摘要",
        "ingest_batch_id": "采集批次", "record_status": "标准化准入状态", "safe_error_code": "过滤问题码",
        "retry_count": "重复记账计数", "status": "本包最新采集状态", "active_flag": "日常采集开关",
        "is_blue": "红蓝票标识", "ext_json": "已映射业务要素集合", "items": "实际商品服务明细集合",
    }
    for fields, _nested in result.values():
        for definition in fields:
            if definition.name in corrections:
                definition.rule = corrections[definition.name]
            if definition.name in meanings:
                definition.meaning = meanings[definition.name]
    return result


def workbook_field(row, core=False):
    cells = list(row)[0 if core else 1:]
    group, name, display_type, meaning, required, transform, writer, safety, evidence, state = [cell.value for cell in cells]
    sql_type = str(display_type).split("（", 1)[0]
    if cells[2].comment:
        comment = cells[2].comment.text.strip()
        if comment.startswith(("ARRAY<", "STRUCT<")):
            sql_type = comment
    rule = str(transform or "").split("转换：", 1)[-1].strip()
    return Field(str(name), sql_type, str(meaning or ""), rule, sample(str(name), sql_type),
                 str(required or "可空").split("\n", 1)[0], str(group or "基本字段"),
                 f"字段设计基线；写入：{writer}；安全：{safety}；依据：{evidence}；定义：{state}")


def baseline_fields():
    book = load_workbook(BASELINE, data_only=True)
    result = {}
    for title in ("05-原15表字段基线", "04-其他新增表字段"):
        for row in book[title].iter_rows(min_row=2):
            if row[0].value:
                result.setdefault(row[0].value, []).append(workbook_field(row))
    result["iih_invoice_summary"] = [workbook_field(row, core=True)
                                      for row in book["02-核心顶层字段"].iter_rows(min_row=2)]
    nested = {}
    for row in book["03-集合子字段"].iter_rows(min_row=2):
        if row[0].value:
            nested.setdefault(row[0].value, []).append(workbook_field(row))
    additions = []
    for row in book["07-最小变更提案"].iter_rows(min_row=2, values_only=True):
        if row[1] == "iih_occupy_result":
            additions.append(Field(row[2], row[3], row[4], row[6], sample(row[2], row[3]), row[5],
                                   "补充候选", "字段设计基线：CH-01；待评审"))
    book.close()
    return result, nested, additions


def proposed(name, sql_type, meaning, rule="", need="可空", group="标准字段"):
    return Field(name, sql_type, meaning, rule, sample(name, sql_type), need, group, "本版整理的设计候选；待评审")


def make_tables():
    built = implemented_fields()
    baseline, nested, additions = baseline_fields()
    book = load_workbook(EXCEL_BASELINE, data_only=True)
    excel_stg = [Field(row[1], row[2], row[6], row[5], sample(row[1], row[2]),
                       "业务必需" if row[3] == "N" else "可空", source="历史 Excel 导入开发文档：STG 字段")
                 for row in book["03-STG字段-iih_stg_excel_record"].iter_rows(min_row=2, values_only=True)]
    excel_cstg = [proposed("invoice_key", "STRING", "标准发票键", "数电号码；或规范化的代码-号码。缺键保留异常记录，不生成随机键。", "业务必需")]
    for row in book["06-CSTG表与映射"].iter_rows(min_row=2, values_only=True):
        for name in row[1].split("/"):
            name = name.strip()
            data_type = row[2].replace("(JSON)", "")
            excel_cstg.append(Field(name, data_type, row[3], f"{row[4]}；{row[5]}。{row[6] or ''}",
                                    sample(name, data_type), source="历史 Excel 导入开发文档：CSTG 字段与映射"))
    excel_file = [Field(row[1], row[2], row[4], "", sample(row[1], row[2]),
                        "业务必需" if row[3] == "N" else "可空", source="历史 Excel 导入开发文档：文件台账")
                  for row in book["04-文件台账-iih_ops_excel_file"].iter_rows(min_row=2, values_only=True)]
    book.close()

    te_fields = [
        proposed("source_record_id", "STRING", "T&E 来源记录键", "取 te_r_invoice.invoice_id；保留原始引用，不按票号直接删重。", "业务必需", "引用身份"),
        proposed("report_header_id", "STRING", "报销单头关联键", "直连 te_r_report_header.report_header_id；不能假设它一定是历史版本键。", "业务必需", "引用身份"),
        proposed("report_id", "STRING", "报销单业务号", "通过报销单头关联取得；重复头表的版本判定、排序键待源方确认。", group="引用身份"),
        proposed("invoice_key", "STRING", "规范票据身份候选", "数电票按有效号码；传统票需有效代码及号码。其他票据身份规则待确认，不强套长度规则。", group="引用身份"),
        proposed("invoice_no", "STRING", "发票号码", "去空格并识别明确占位文本；疑似异常编号保留问题标记，不能仅含字母就判假号。"),
        proposed("invoice_code", "STRING", "发票代码", "保持字符串及前导零；传统票缺代码时不得仅按 8 位号码跨票归并。"),
        proposed("invoice_type_std", "STRING", "标准票种", "采用受控映射；没有明确依据则 UNKNOWN。保留源端原文，不凭一个关键词强行映射。"),
        proposed("invoice_category_std", "STRING", "标准票据大类", "VAT_E / VAT_P / NON_VAT / UNKNOWN 为候选枚举；票据大类不单独决定所有检查适用性。"),
        proposed("is_electronic", "BOOLEAN", "电子票据标识", "结合票种及源标识核对；非增值税不等于非电子票据，未知保持 NULL。"),
        proposed("invoice_date", "DATE", "开票日期", "解析无效或明确占位值时置空；未来日期标异常并核查，不据此认定 OCR 失败原因。"),
        proposed("seller_name", "STRING", "销售方名称"),
        proposed("seller_tax_id", "STRING", "销售方税号", "安全检查后保留；不以调用方税号补造。"),
        proposed("buyer_name", "STRING", "购买方名称"),
        proposed("buyer_tax_id", "STRING", "购买方税号", "与机构参考表核对，缺失及冲突显式标记。"),
        proposed("total_amount", "DECIMAL(18,2)", "价税合计", "保留真实零金额；同票零值与非零值并存时标异常。没有识别失败依据不得直接把 0 改 NULL。"),
        proposed("tax_amount", "DECIMAL(18,2)", "票面税额", "票头税额与商品行税额不得混用；聚合口径需与新明细表核对。"),
        proposed("amount_excluding_tax", "DECIMAL(18,2)", "不含税金额候选", "源表同名字段可能为明细金额，票头可参考 subtotal_amount；待源方明确，不直接当合计。"),
        proposed("tax_rate_std", "STRING", "标准化税率表达", "数值税率与免税、不征税分开保留；多税率发票以 items 中逐行税率为准。"),
        proposed("traveler_name", "STRING", "出行人姓名", "T&E 来源按安全口径审核，不直接继承其他来源的豁免。"),
        proposed("traveler_id_no", "STRING", "处理后的证件号码", "明文不进入我方结果；已脱敏值按获批口径保留。"),
        proposed("ocr_status_std", "STRING", "OCR 处理状态", "枚举映射待对方确认；未知值标记，不等同于验真结果。", group="质量与追溯"),
        proposed("ocr_confidence", "DECIMAL(5,4)", "OCR 置信度候选", "需确认源值量纲及范围；不凭置信度直接裁决同票金额冲突。", group="质量与追溯"),
        proposed("items", built["cstg.iih_cstg_leqi_invoice"][0][17].sql_type, "商品服务明细集合", "读取对方新增商品明细表，按明确票关联键先聚合再连接；表未到位为 NULL，不用费用行伪造商品行。"),
        proposed("quality_issues", "ARRAY<STRING>", "质量问题集合", "如 TYPE_UNKNOWN、AMOUNT_CONFLICT、SOURCE_ITEM_MISSING；空集合须在检查完成后形成。", group="质量与追溯"),
        proposed("source_created_at", "TIMESTAMP", "来源创建时间", "当前票头增量依据；新商品明细表的迟到、更新和回补机制需单独确认。", group="质量与追溯"),
        proposed("record_hash", "STRING", "标准内容摘要", "覆盖票头及集合内容，用于识别标准化结果变化。", group="质量与追溯"),
        proposed("normalization_version", "STRING", "标准化规则版本", "由我方维护；规则升级后支持对存量重新处理。", group="质量与追溯"),
        proposed("cstg_loaded_at", "TIMESTAMP", "标准化时间", need="业务必需", group="质量与追溯"),
    ]
    core = baseline["iih_invoice_summary"]
    core_overrides = {
        "verify_status": "基线状态为 NOT_CHECKED / PENDING / VERIFIED / NEGATIVE / ERROR。官方源可按来源依据接受；非电票免验的状态编码列为待确认，不能用未实施代替不适用。",
        "verify_basis": "区分官方来源免验、池内官方票对照及乐企定向查询；OFFICIAL_SOURCE 是来源依据，不表示实际调用过验真接口。",
        "verify_detail": "写入一致、不一致、缺要素、查无或技术异常的安全说明；查无和超时不直接认定假票。",
        "occupancy_status": "UNKNOWN / FREE / OCCUPIED。已确认的历史初始化范围首次设 FREE；后续导入已占用清单，不从抵扣字段推导，不重置已有占用。",
        "tax_results": "每条规则按业务轨道保留结果及原因：triggered / not_triggered / not_applicable，技术问题记录 error。保留全部已触发规则；不能从空集合推定检查通过。",
        "tax_flag_purchase": "采购轨道 ALLOW / WARN / BLOCK / UNKNOWN。按规则的实际处置聚合，不能只凭“提示型”名称认定允许；规则11等处置需逐条确认。",
        "tax_flag_te": "T&E 轨道独立聚合 ALLOW / WARN / BLOCK / UNKNOWN；与采购分开，禁止默认沿用另一轨结论。",
        "source_records": "一票多个来源的定位集合。T&E 的源记录键保留 invoice_id；用于回溯，不能把来源记录数量直接等同于已报销次数。",
    }
    for definition in core:
        if definition.name in core_overrides:
            definition.rule = core_overrides[definition.name]
        if definition.name in {"occupancy_status", "occupy_source", "occupy_doc_id", "occupy_request_id",
                               "occupied_at", "occupancy_version", "occupancy_event_id"}:
            definition.source += "；最新初始化口径：核定历史范围首次未占用，已有占用禁止被 WF-B 覆盖。"
    for definition in nested["iih_invoice_summary"]:
        if definition.name == "tax_results[].execution_status":
            definition.rule = "结果为 triggered / not_triggered / not_applicable / error；生命周期完成条件由 tax_status_* 承载。"
            definition.example = "not_triggered"
    for root_field in core:
        children = [item for item in nested["iih_invoice_summary"]
                    if item.name.startswith(root_field.name + "[].")]
        if children:
            root_field.sql_type = "ARRAY<STRUCT<" + ",".join(
                item.name.split("[].", 1)[1] + ":" + item.sql_type for item in children) + ">>"

    view_fields = [
        proposed("invoice_key", "STRING", "统一票键", "来自核心 inv_key。", "业务必需"),
        proposed("invoice_no", "STRING", "发票号码", "来自 fphm / zzfphm，按票种选择。"),
        proposed("invoice_code", "STRING", "发票代码", "来自 zzfpDm。"),
        proposed("invoice_type", "STRING", "标准票种", "明确使用 request_fplx 还是 fppzDm；契约代码域待确认，二者不得混用。"),
        proposed("invoice_date", "DATE", "开票日期", "来自 kprq 的日期部分。"),
        proposed("seller_name", "STRING", "销售方名称", "来自 xsfmc。"),
        proposed("seller_tax_id", "STRING", "销售方税号", "来自 xsfnsrsbh，按访问权限提供。"),
        proposed("buyer_tax_id", "STRING", "购买方税号", "来自 gmfnsrsbh。"),
        proposed("total_amount", "DECIMAL(18,2)", "价税合计", "来自 jshj。"),
        proposed("is_blue", "STRING", "红蓝票标识", "来自 sflzfp；不能替代官方状态。"),
        proposed("invoice_status", "STRING", "官方状态的规范表达", "正常、红冲、作废及未知需受控映射，未知不得默认正常。"),
        proposed("verify_status", "STRING", "验真状态", "免验依据与验真通过区分；具体编码随核心契约定稿。"),
        proposed("tax_check_status", "STRING", "本业务轨道税检结论", "按采购 / T&E 轨道派生；普通视图不接收参数，按轨道分视图或同时返回双轨字段，待定稿。"),
        proposed("tax_check_hits", "STRING", "全部触发规则的 JSON 表达", "由 tax_results 筛选产生；含规则号、轨道、结果、原因。复杂字段格式在契约评审时确定。"),
        proposed("duplicate_refs", "INT", "有效业务引用数候选", "保留同票多引用线索；不等于已占用数量。去重及状态过滤口径待明确。"),
        proposed("occupy_status", "STRING", "当前占用状态", "来源 occupancy_status；必须保留 UNKNOWN，不能只给未占用 / 已占用两值。"),
        proposed("occupied_by", "STRING", "占用归属摘要", "来自 occupy_source 和 occupy_doc_id；仅向授权调用方展示。"),
        proposed("usable", "STRING", "当前轨道可用性候选", "检查完成且输入版本有效、身份与票面合格、本轨处置允许并且未被占用。重复引用处置规则仍需确认。", "业务必需"),
        proposed("unusable_reasons", "STRING", "不可用原因集合", "保留所有阻断原因；预查是快照，最终占用由 WF-C 重新复核。"),
    ]
    request_fields = [
        proposed("request_id", "STRING", "请求批次号候选", "业务端生成；同一业务重试沿用，禁止每次重试重新生成。原基线名为 request_batch_id。", "业务必需", "业务端写"),
        proposed("source_system", "STRING", "申请来源系统", "与真实受权调用身份核对，不信任任意来源字符串。", "业务必需", "业务端写"),
        proposed("business_type", "STRING", "业务类型", "与已占用历史清单衔接；新增请求字段待契约评审。", "业务必需", "业务端写"),
        proposed("doc_id", "STRING", "申请业务单据号", "原基线名为 business_doc_id；同系统不同单据仍需判冲突。", "业务必需", "业务端写"),
        proposed("voucher_no", "STRING", "凭证号", "按业务可获得阶段填写。", group="业务端写"),
        proposed("invoice_no", "STRING", "申请票号", "原基线名为 invoice_number。票据身份不足时返回缺参，不强占。", "业务必需", "业务端写"),
        proposed("invoice_code", "STRING", "发票代码", "传统票条件必需；保留前导零。", group="业务端写"),
        proposed("invoice_id", "STRING", "源系统发票行标识", "不是全池票据键；与请求项键和批内重复规则一并定稿。", group="业务端写"),
        proposed("submitted_at", "TIMESTAMP", "提交时间", "原基线名为 requested_at；不可用时间戳单独作为幂等键。", "业务必需", "业务端写"),
        proposed("row_status", "STRING", "请求项处理状态候选", "PENDING / SUCCESS / CONFLICT / NOT_FOUND / CHECK_INCOMPLETE / NOT_ELIGIBLE / INVALID_REQUEST；技术失败与未决需明确。", "业务必需", "WF-C 写"),
        proposed("result_detail", "STRING", "安全结果说明", "说明缺参、冲突或不可用原因；与当前全局占用状态区分。", group="WF-C 写"),
        proposed("processed_at", "TIMESTAMP", "请求项处理时间", "成功状态只能在权威占用提交后给出。", group="WF-C 写"),
        proposed("processed_by_run_id", "STRING", "处理运行标识", "扫表攒批模式下运行与请求不一一对应，回写实际处理的运行标识供排查审计；详见 WF-C 占用服务契约。", group="WF-C 写"),
    ]

    tables = []

    def add(name, sheet_name, title, layer, state, grain, keys, purpose, writer, consumer, basis, note, fields, child_fields=None, candidates=None):
        tables.append(Table(name, sheet_name, title, layer, state, grain, keys, purpose, writer, consumer,
                            basis, note, fields, child_fields or [], candidates or []))

    code_basis = "本地建表及标准化代码；未连接远端核对线上 schema"
    baseline_basis = "既有字段设计基线；尚未执行本册 DDL"
    add("stg.iih_stg_leqi_record", "03-STG乐企记录", "乐企安全记录", "STG", "已实现", "一包内一条票记录", "source_record_id（逻辑 MERGE 键）",
        "留存经过敏感过滤的乐企票面报文及采集定位。", "WF-A；WF-F 扩展待实施", "乐企标准化、审计", code_basis,
        "READY 不代表业务可用；数据表未声明数据库唯一约束。", *built["stg.iih_stg_leqi_record"])
    add("stg.iih_stg_excel_record", "04-STG历史Excel记录", "历史 Excel 安全行", "STG", "设计稿", "一文件一工作表一数据行", "source_record_id（候选）",
        "保存每个业务工作表的安全行及文件定位，支持重导与对账。", "WF-D", "Excel 标准化", "历史 Excel 导入开发文档",
        "客户仍在核对敏感字段；实际表头和安全范围到货后复核，不把文件标为已安全放行。", excel_stg)
    add("cstg.iih_cstg_leqi_invoice", "05-CSTG乐企标准票", "乐企标准发票", "CSTG", "已实现", "一票一行", "invoice_key（逻辑 MERGE 键）",
        "归一票头字段，将实际商品明细和已映射要素收进同一行。", "WF-A 标准化 task", "WF-B", code_basis,
        "26 个顶层列以代码为准；当前列名和 DWD 基线不同，需显式映射。传统票票种转码仍有待确认项。", *built["cstg.iih_cstg_leqi_invoice"])
    add("cstg.iih_cstg_excel_invoice", "06-CSTG历史标准票", "历史 Excel 标准发票", "CSTG", "设计稿", "一票一行", "invoice_key（候选）",
        "按票关联基础、明细和特定业务工作表，形成单行标准票。", "WF-D 标准化", "WF-B", "历史 Excel 导入开发文档及本版逐字段展开",
        "多 Sheet 先各自按票聚合再连接；不得把票头金额重复求和。以下集合采用标准形态，映射待文件到位复核。", excel_cstg,
        [Field(item.name, item.sql_type, item.meaning, "按 Excel 明细列映射；未取得保持 NULL。", item.example, group="商品明细")
         for item in built["cstg.iih_cstg_leqi_invoice"][1]])
    add("cstg.iih_cstg_te_invoice", "07-CSTG费用报销标准票", "T&E 标准发票引用", "CSTG", "候选设计", "一来源发票引用一行", "source_record_id = invoice_id（待契约验证）",
        "直读 T&E 票头和报销关联，把商品明细聚合为 items；本层不另建商品明细表。", "WF-B 的 T&E 标准化步骤", "WF-B 业务整合", "已有 T&E 字段清单及本次沟通",
        "对方新增商品明细表的名称、主外键及迟到策略未交接；历史与新增数据均经过我方校验，不依赖源端改造上线。", te_fields,
        [Field(item.name, item.sql_type, item.meaning, "目标子字段候选；对方明细交接后核对映射。", item.example, group="商品明细")
         for item in built["cstg.iih_cstg_leqi_invoice"][1]])
    dwd_metadata = [
        ("iih_invoice_header", "08-DWD统一票头", "统一发票头", "一票一行", "inv_key", "形成跨来源规范票头，统一票据身份与主体归属。"),
        ("iih_invoice_item", "09-DWD商品明细", "统一商品服务明细", "一票一条实际商品明细", "inv_key + 明细定位（按基线核对）", "保留实际商品行；选择一个可信来源的整组明细，不将多来源明细相加。"),
        ("iih_invoice_ext", "10-DWD业务要素", "统一特定业务要素", "一票一类业务要素记录", "inv_key + 要素类型及定位", "保存建筑、运输、不动产等规则所需的安全业务要素。"),
        ("iih_invoice_status_chain", "11-DWD官方状态历史", "官方状态变化记录", "一票一个官方状态版本", "inv_key + start_date（基线）", "保留已取得的官方状态变化；当前有效状态汇入 DWS。"),
    ]
    for name, sheet_name, title, grain, keys, purpose in dwd_metadata:
        add("dwd." + name, sheet_name, title, "DWD", "设计稿", grain, keys, purpose, "WF-B", "DWS 核心组装", baseline_basis,
            "保留既有 DWD 分层，物理 schema 为目标落位。业务侧从 DWS 获取当前完整信息，不需重新拼 DWD。", baseline[name])
    add("dws.iih_invoice_summary", "12-DWS发票核心", "发票池当前核心信息", "DWS", "设计稿", "一票一行", "inv_key（全池唯一身份）",
        "承载当前票面、明细、要素、验真、双轨税检、占用及发布依据，是当前业务结果的统一来源。", "WF-B 写票面/检查；WF-C 写占用", "预查视图、WF-C", baseline_basis,
        "73 个顶层字段和 52 个集合子字段全部展开；不是完整历史流水。两类写入必须限定更新列并协调并发，WF-B 不得覆盖有效占用；占用域 7 字段（状态+完整归属）是唯一权威，提交顺序与恢复协议见 WF-C 占用服务契约。", core, nested["iih_invoice_summary"])
    add("dws.v_invoice_precheck", "13-SRV预查视图", "业务预查视图", "服务", "候选设计", "一票一行（按授权轨道）", "invoice_key",
        "为业务端提供票据状态和可用性快照；需要明细时可由核心集合进一步派生。", "视图，不落第二份当前数据", "T&E、采购业务端", "原 V2.0 服务契约草案，未冻结",
        "本页 19 列是候选。轨道表达、未知状态和重复引用处置需定稿；预查结果不是锁定，不能绕过 WF-C 占用。", view_fields)
    add("dws.iih_occupy_request", "14-SRV占用提交", "业务占用请求", "服务", "候选设计", "一请求一票一项", "批次号不是行主键；请求项键待定稿",
        "接收授权业务端的候选票清单，供 WF-C 复核并返回逐票结果。", "业务端写请求；WF-C 回写候选", "WF-C、业务端", "既有 7 列基线 + 原 V2.0 的 12 列草案",
        "字段改名、购方税号去留、请求项键、回写权限与内容不可变校验需评审。表为交互通道：增量写入、不每天清空、按保留期清理（策略在 WF-C 契约评审）；本页不宣布已冻结，也不执行建表。", request_fields,
        candidates=[Field(item.name, item.sql_type, item.meaning, item.rule, item.example, item.need,
                          "原定义参照", item.source) for item in baseline["iih_occupy_request"]])
    add("dws.iih_occupy_result", "15-SRV占用判定日志", "占用判定与动作留痕", "服务", "设计稿", "一请求项一次判定/动作阶段", "event_id + log_phase（补充候选）",
        "保留占用判定、提交及恢复依据；当前权威占用仍由核心表承载。", "WF-C", "业务回执、审计、恢复", baseline_basis,
        "原 9 列逐项保留，13 个动作留痕候选单独列出。是否只增不改按阶段协议定稿；释放规则未批准，不自动释放。", baseline["iih_occupy_result"], candidates=additions)
    add("stg.iih_ref_org", "16-REF主体", "采集主体配置", "REF", "已实现", "一主体一行", "nsrsbh（逻辑键）",
        "维护主体名称、公司代码、平台编号和日常采集开关。", "授权配置维护", "WF-A、机构映射", code_basis,
        "种子只插不改；active_flag 是运行配置。指定主体补采按参数选择，不改变日常开关。", *built["stg.iih_ref_org"])
    add("stg.iih_ref_fplx", "17-REF票种", "乐企采集票种", "REF", "已实现", "一采集票种一行", "fplx（逻辑键）",
        "维护乐企归集请求的 19 类票种代码和名称。", "setup / 授权维护", "WF-A", code_basis,
        "当前实际只有 fplx、fplx_name 两列；不等同于票面 fppzDm 映射，旧 4 列设计不冒充已实现。", *built["stg.iih_ref_fplx"])
    for name, sheet_name, title, count, keys, purpose in [
        ("iih_ref_tax_rule", "18-REF税检规则", "税检规则配置", 8, "rule_no", "维护 14 项规则及采购/T&E 的类型与业务处置。"),
        ("iih_ref_result_code", "19-REF结果码", "统一业务结果码", 6, "result_code + 业务场景（需确认唯一性）", "对齐查重、验真、税检的业务结果表达；与 Job 状态及接口返回码分开。"),
        ("iih_ref_tax_rate", "20-REF税率", "税率校验参考", 18, "税收分类编码 + 机构 + 有效期（待定）", "为分类编码与税率匹配校验提供有版本的参考数据。"),
    ]:
        assert len(baseline[name]) == count
        if name == "iih_ref_tax_rate":
            for definition in baseline[name]:
                if definition.name == "allowed_rates":
                    definition.meaning = "允许税率集合候选"
                    definition.rule = "保留候选字段；税率与征收率的适用条件尚待确认，不能未经确认直接取并集作为允许集合。"
        add("stg." + name, sheet_name, title, "REF", "设计稿", "见业务键与字段定义", keys, purpose,
            "授权规则 / 参考数据维护", "WF-B 检查", baseline_basis,
            "本册给出目标落位；配置内容、有效版本及适用条件需评审后加载。", baseline[name])
    add("stg.iih_ops_ingest_batch", "21-OPS采集台账", "乐企采集包台账", "OPS", "已实现", "一归集日一主体一票类一包", "nsrsbh + fplx + gjrq + packageno",
        "记录每个采集包的最新成功、无数据或失败状态及记账计数。", "WF-A", "巡检、补采", code_basis,
        "同键覆盖保存最新状态，不是完整尝试历史；只统计成功主体数不能证明所有票类/分包齐全。", *built["stg.iih_ops_ingest_batch"])
    lookup = {item.name: item for key in ("stg.iih_ops_ingest_batch", "stg.iih_ref_org", "stg.iih_ref_fplx") for item in built[key][0]}
    log_view_fields = [lookup[name] for name in ("gjrq", "nsrsbh", "org_name", "company_code", "fplx", "fplx_name", "packageno", "status", "invoice_count", "retry_count", "last_attempt_at", "error_detail")]
    add("stg.iih_ops_ingest_batch_v", "22-OPS台账可读视图", "采集台账可读视图", "OPS", "已实现", "与采集包台账一致", "沿用包台账业务键",
        "通过主体、票种参考表显示公司名和票种名，不增加事实副本。", "视图，查询时关联", "运维巡检", code_basis,
        "LEFT JOIN 的参考键必须唯一；名称反映当前参考值。视图不改变 TIMESTAMP 的时区显示规则。", log_view_fields)
    add("stg.iih_ops_excel_file", "23-OPS历史文件台账", "历史 Excel 文件台账", "OPS", "设计稿", "一文件内容版本一行", "file_name + file_hash（当前设计）",
        "记录文件、工作表数量及源行数与入库行数对账结果。", "WF-D", "导入巡检、重导", "历史 Excel 导入开发文档",
        "与旧 iih_ops_file_registry 的采用关系需明确；不建议两张表同时成为同一导入过程的权威台账。", excel_file)
    add("stg.iih_ops_backfill_task", "24-OPS定向回查", "乐企定向查询任务", "OPS", "设计稿", "一请求项一个回查任务", "按 task_id / 请求项关联（基线）",
        "跟踪池内未命中后的乐企定向查询、取得票面及后续加工阶段。", "WF-F", "WF-B、请求端", baseline_basis,
        "F 不办理占用。查询成功还须经安全落地、标准化与检查；查无、缺参和技术异常不能混为假票。", baseline["iih_ops_backfill_task"])
    assert len(tables) == 22
    return tables, baseline


def make_diagrams(tables):
    names = {table.name: table.sheet for table in tables}
    main = Diagram("01 业务主链路：来源、分层与占用", 1720, 920)
    for title, left, width, layer in [("外部数据源", 20, 238, "REF"), ("STG 安全接入", 278, 263, "STG"),
                                      ("CSTG 来源标准化", 561, 270, "CSTG"), ("DWD 业务粒度", 861, 250, "DWD"),
                                      ("DWS 当前核心", 1131, 280, "DWS"), ("服务与受控写入", 1431, 270, "服务")]:
        accent, tint = LAYERS[layer]
        main.band(title, (left, 100, width, 712), "#" + accent, "#" + tint)
    main.node("leqi", "乐企接口", "日归集 / 定向查询\n官方票面来源", (32, 175, 214, 120))
    main.node("excel", "历史 Excel", "官方系统导出\n敏感字段待安全核对", (32, 375, 214, 120))
    main.node("te", "T&E 客户表", "te_r_invoice\nte_r_report_header\nte_r_report_item\n新增商品明细表待交接", (32, 590, 214, 176))
    main.node("stg_l", "乐企安全记录", "stg.iih_stg_leqi_record\nWF-A 采集及来源定位", (290, 175, 239, 120), "STG")
    main.node("stg_x", "历史安全行", "stg.iih_stg_excel_record\nWF-D 安全过滤及导入", (290, 375, 239, 120), "STG")
    main.node("cstg_l", "乐企标准票", "cstg.iih_cstg_leqi_invoice\n票头 / items / ext_json", (573, 175, 246, 120), "CSTG")
    main.node("cstg_x", "历史标准票", "cstg.iih_cstg_excel_invoice\n按票聚合多工作表", (573, 375, 246, 120), "CSTG")
    main.node("cstg_t", "T&E 标准引用", "cstg.iih_cstg_te_invoice\n保留引用；商品行聚入 items\n我方不另建商品明细源表", (573, 590, 246, 155), "CSTG")
    main.node("merge", "WF-B 跨源整合", "统一身份；分别组装\n票头、实际明细与业务要素", (873, 157, 226, 122), "DWD")
    main.node("header", "统一发票头", "dwd.iih_invoice_header\n一票一行", (873, 330, 226, 113), "DWD")
    main.node("item", "统一实际商品明细", "dwd.iih_invoice_item\n一票多条实际商品行", (873, 480, 226, 113), "DWD")
    main.node("ext", "统一业务要素", "dwd.iih_invoice_ext\n按票及要素类型保留", (873, 630, 226, 113), "DWD")
    main.node("core", "发票池当前核心", "dws.iih_invoice_summary\n一票一行\n票面 + 集合 + 验真\n双轨税检 + 占用 + 发布依据", (1143, 388, 256, 210), "DWS")
    main.node("view", "业务预查视图", "dws.v_invoice_precheck\n只读快照；不代表已锁定", (1443, 220, 246, 126), "服务")
    main.node("request", "占用请求", "dws.iih_occupy_request\n业务端写请求\nWF-C 复核并提交占用", (1443, 435, 246, 149), "服务")
    main.node("result", "占用判定及动作留痕", "dws.iih_occupy_result\n支持回执、审计和恢复", (1443, 650, 246, 131), "服务")
    for source, target, horizontal, vertical in [("leqi", "stg_l", (246, 290), 235), ("excel", "stg_x", (246, 290), 435),
                                                ("stg_l", "cstg_l", (529, 573), 235), ("stg_x", "cstg_x", (529, 573), 435)]:
        main.edge(source, target, points=[(horizontal[0], vertical), (horizontal[1], vertical)])
    main.edge("te", "cstg_t", "直读、校验、聚合", [(246, 670), (573, 670)])
    for source, vertical in [("cstg_l", 235), ("cstg_x", 435), ("cstg_t", 670)]:
        main.edge(source, "merge", points=[(819, vertical), (845, vertical), (845, 212), (873, 212)])
    for target, vertical in [("header", 386), ("item", 536), ("ext", 686)]:
        main.edge("merge", target, points=[(986, 279), (986, 302), (860, 302), (860, vertical), (873, vertical)])
        main.edge(target, "core", points=[(1099, vertical), (1119, vertical), (1119, 485), (1143, 485)])
    main.edge("core", "view", points=[(1399, 425), (1419, 425), (1419, 283), (1443, 283)])
    main.edge("view", "request", "业务端筛选并提交", [(1566, 346), (1566, 435)])
    main.edge("request", "core", points=[(1443, 508), (1399, 508)], color="#B16B21")
    main.edge("core", "result", points=[(1399, 564), (1419, 564), (1419, 710), (1443, 710)], color="#B16B21")
    main.node("boundary", "职责边界", "T&E 商品明细由客户建表；我方 CSTG 仍聚合为一行。DWS 保存当前完整结果；历史与请求审计不以无限集合追加到核心行。", (22, 838, 1678, 72), "REF")

    operations = Diagram("02 参照、台账与定向回查", 1720, 1160)
    operations.band("参考配置", (20, 100, 325, 1030), "#546575", "#F3F6F8")
    operations.band("受控处理", (385, 100, 325, 1030), "#246A9F", "#F0F6FA")
    operations.band("台账 / 历史记录", (750, 100, 390, 1030), "#9B5C54", "#FAF3F0")
    operations.band("读取 / 回流", (1180, 100, 520, 1030), "#3D7B50", "#F2F7F3")
    operations.node("org", "主体配置", "stg.iih_ref_org\n税号 / 平台编号 / 日常开关", (34, 165, 297, 115), "REF")
    operations.node("fplx", "采集票种", "stg.iih_ref_fplx\n请求 fplx 代码及名称", (34, 335, 297, 115), "REF")
    operations.node("rules", "税检规则及结果码", "stg.iih_ref_tax_rule\nstg.iih_ref_result_code\n规则判断与双轨处置分开", (34, 535, 297, 145), "REF")
    operations.node("rates", "税率参考", "stg.iih_ref_tax_rate\n来自客户税率参考数据\n关联及有效期口径待核对", (34, 780, 297, 145), "REF")
    operations.node("daily", "WF-A 采集", "日常：active 主体 × 票类\n补采：日期 + 指定主体\n结果分 success / empty / failed", (399, 165, 297, 155), "STG")
    operations.node("check", "WF-B 检查与发布", "官方数据免验 / 官方源对照\n必要时乐企定向查询\n双轨税检及有效版本核对", (399, 535, 297, 155), "DWD")
    operations.node("import", "WF-D 历史导入", "逐文件校验及安全落地\n按票归并后送标准化 / 整合", (399, 945, 297, 123), "STG")
    operations.node("batch", "采集包台账", "stg.iih_ops_ingest_batch\n主体 + 票类 + 日期 + 包号\n记录最新状态，不是尝试流水", (764, 165, 362, 145), "OPS")
    operations.node("status", "官方状态历史", "dwd.iih_invoice_status_chain\n已取得的官方状态变化\n不等于当前业务占用", (764, 535, 362, 145), "DWD")
    operations.node("backfill", "定向查询任务", "stg.iih_ops_backfill_task\nWF-F：池内未命中时查询\n缺参 / 查无 / 技术失败分开", (764, 750, 362, 145), "OPS")
    operations.node("file", "历史文件台账", "stg.iih_ops_excel_file\n文件内容版本与行数对账", (764, 945, 362, 123), "OPS")
    operations.node("opsview", "可读台账视图", "stg.iih_ops_ingest_batch_v\nLEFT JOIN 主体税号、票类代码\n显示当前公司名及票种名", (1194, 165, 492, 145), "OPS")
    operations.node("core", "当前业务结果", "dws.iih_invoice_summary\n当前官方状态及检查结论\n参照版本与输入摘要一并保存", (1194, 535, 492, 145), "DWS")
    operations.node("return", "官方票面回流", "安全 STG → 乐企 CSTG → WF-B → DWS\nF 查询到票不自动占用\n检查完成后由业务端发起 WF-C", (1194, 750, 492, 145), "CSTG")
    operations.node("fileout", "历史标准票", "cstg.iih_cstg_excel_invoice\n文件到位后复核结构及安全口径", (1194, 945, 492, 123), "CSTG")
    operations.edge("org", "daily", points=[(331, 222), (399, 222)])
    operations.edge("fplx", "daily", points=[(331, 392), (367, 392), (367, 282), (399, 282)])
    operations.edge("daily", "batch", points=[(696, 240), (764, 240)])
    operations.edge("batch", "opsview", points=[(1126, 240), (1194, 240)])
    operations.edge("org", "opsview", points=[(183, 165), (183, 145), (1440, 145), (1440, 165)], dashed=True)
    operations.edge("fplx", "opsview", points=[(331, 392), (1162, 392), (1162, 286), (1194, 286)], dashed=True)
    operations.edge("rules", "check", points=[(331, 610), (399, 610)])
    operations.edge("rates", "check", points=[(331, 850), (367, 850), (367, 655), (399, 655)])
    operations.edge("check", "core", "当前检查结果", [(696, 570), (727, 570), (727, 490), (1360, 490), (1360, 535)])
    operations.edge("check", "status", points=[(696, 610), (764, 610)])
    operations.edge("status", "core", points=[(1126, 610), (1194, 610)])
    operations.edge("check", "backfill", "池内未命中", [(547, 690), (547, 825), (764, 825)], dashed=True)
    operations.edge("backfill", "return", points=[(1126, 825), (1194, 825)])
    operations.edge("return", "core", points=[(1440, 750), (1440, 680)])
    operations.edge("import", "file", points=[(696, 1006), (764, 1006)])
    operations.edge("import", "fileout", "标准化输出", [(696, 962), (732, 962), (732, 917), (1300, 917), (1300, 945)])
    operations.edge("file", "fileout", points=[(1126, 1006), (1194, 1006)], dashed=True)
    for diagram in (main, operations):
        for node in diagram.nodes:
            node["sheet"] = next((sheet for name, sheet in names.items() if name in node["detail"]), "")
        diagram.validate()
    return [main, operations]


RELATIONSHIPS = [
    ("stg.iih_stg_leqi_record", "cstg.iih_cstg_leqi_invoice", "按归集日处理 READY；票键归一，集合随票保存；source_record_id 回溯。", "WF-A"),
    ("stg.iih_stg_excel_record", "cstg.iih_cstg_excel_invoice", "基础、明细及特定业务工作表先各按票聚合，再按票键连接。", "WF-D"),
    ("客户 te_r_invoice + te_r_report_header", "cstg.iih_cstg_te_invoice", "按 report_header_id 关联。新增商品明细表需明确票关联键后聚合，不直接把多明细 JOIN 成重复票头。", "WF-B 标准化"),
    ("cstg.iih_cstg_leqi_invoice", "dwd.iih_invoice_header", "invoice_key 映射统一 inv_key；明确官方来源及字段优先级。", "WF-B"),
    ("cstg.iih_cstg_excel_invoice", "dwd.iih_invoice_header", "同票多来源不重复累加票头金额；保留来源定位。", "WF-B"),
    ("cstg.iih_cstg_te_invoice", "dwd.iih_invoice_header", "T&E 引用按统一票身份整合；无法判定的身份和字段冲突显式保留。", "WF-B"),
    ("三源 CSTG 的 items", "dwd.iih_invoice_item", "选择有据的整组实际商品明细后展开；不把各来源明细直接相加。", "WF-B"),
    ("三源 CSTG 的业务要素", "dwd.iih_invoice_ext", "按票及要素类型归一；未纳入标准列的允许属性放安全集合。", "WF-B"),
    ("dwd.iih_invoice_header", "dws.iih_invoice_summary", "inv_key 一对一组装当前票头。", "WF-B"),
    ("dwd.iih_invoice_item", "dws.iih_invoice_summary", "按 inv_key 先聚合为 items；不得与业务要素直接做多对多连接。", "WF-B"),
    ("dwd.iih_invoice_ext", "dws.iih_invoice_summary", "按 inv_key 聚合为 business_elements；与票头一对一装配。", "WF-B"),
    ("dwd.iih_invoice_status_chain", "dws.iih_invoice_summary", "读取有依据的当前官方状态与观察时间；不从审批或付款状态推导。", "WF-B"),
    ("dws.iih_invoice_summary", "dws.v_invoice_precheck", "字段及集合派生；按授权业务轨道输出当前快照。", "视图"),
    ("dws.iih_occupy_request", "dws.iih_invoice_summary", "复核身份、必要检查及有效占用，再限定更新占用域；请求幂等及并发协议须一起落实。", "WF-C"),
    ("dws.iih_occupy_request", "dws.iih_occupy_result", "请求项关联判定/动作回执；已提交未回执时按权威状态恢复。", "WF-C"),
    ("stg.iih_ops_ingest_batch", "stg.iih_ops_ingest_batch_v", "台账 LEFT JOIN 机构和票种；业务粒度不变。", "运维视图"),
    ("stg.iih_ref_org", "stg.iih_ops_ingest_batch_v", "nsrsbh 对应 org_name / company_code；参考键必须唯一。", "运维视图"),
    ("stg.iih_ref_fplx", "stg.iih_ops_ingest_batch_v", "fplx 对应 fplx_name；不能与 fppzDm 混用。", "运维视图"),
    ("stg.iih_ref_tax_rule", "dws.iih_invoice_summary", "规则执行后形成 tax_results，并按业务轨道汇总完成状态及处置。", "WF-B"),
    ("stg.iih_ref_result_code", "dws.iih_occupy_result", "业务结果映射须保留场景区别；不将 Job 成功直接映射为占用成功。", "WF-C"),
    ("stg.iih_ref_tax_rate", "dws.iih_invoice_summary", "按分类编码、机构及有效期支撑税率检查，记录参考版本。", "WF-B"),
    ("stg.iih_ops_excel_file", "stg.iih_stg_excel_record", "用文件内容摘要、名称及批次追踪导入并核对源行与落库行。", "WF-D"),
    ("stg.iih_ops_backfill_task", "stg.iih_stg_leqi_record", "乐企定向查询取得票面后安全落地；通过 query_request_id 关联请求。", "WF-F"),
]


def supplementary_pages(workbook, baseline):
    widths = [15, 40, 55, 65]
    worksheet = setup_sheet(workbook, "25-来源与待确认", widths)
    page_title(worksheet, "来源责任与待确认项", "源表由客户维护；本册只定义我方目标表和必要的对接边界。", 4)
    rows = [
        ("T&E 发票", "cdp_dev / cdp_prod.stg.te_r_invoice", "已取得列清单：invoice_id、report_header_id、invoice_number、invoice_code 等。", "T&E 维护；我方读取、校验及标准化。"),
        ("T&E 单据头", "cdp_dev / cdp_prod.stg.te_r_report_header", "通过 report_header_id 关联；report_id 是业务单据号。", "同 report_id 多行的形成原因、当前行判定及稳定排序键待源方确认；不能仅按 created_at 擅自丢行。"),
        ("T&E 费用行", "cdp_dev / cdp_prod.stg.te_r_report_item", "现有费用行不自动等同于发票上的商品服务明细。", "不得将费用分摊行冒充商品行；实际用途按字段契约核对。"),
        ("新增商品明细", "表名待 T&E 交接", "客户建设；我方按票关联键聚入 CSTG items，不新增我方 CSTG item 表。", "需明确：明细主键、invoice_id 关联、行号、数量/单价/金额/税率/税额、税收分类编码、迟到/变更/删除语义。"),
        ("历史 Excel", "landing 历史初始化目录", "客户正在核对敏感字段，实物文件尚未完成交接。", "模板、期间、实体、文件版本、安全白名单和明细结构到货后复核；本册不能替代安全部门放行。"),
        ("税率源表", "digital_invoice_tax_classification_code_mapping\ndigital_invoice_tax_authority_rate_product\ndigital_invoice_product_tax", "已有客户结构材料；我方税率参考目标沿 iih_ref_tax_rate 基线。", "三表连接关系、机构维度、有效期及税率/征收率适用条件待确认，不自造关联键。"),
        ("官方源验真", "乐企接口 + 历史官方导出", "免于重复验真，但仍保留来源、观察时间及入库质量校验。", "T&E 及后续采购来源的数电票先与池内官方源对照；时差未命中时发起定向查询。查无及异常不直接认定假票。"),
        ("非电票", "验真及14项税检范围", "客户确认非电票不参加 14 项税检；无官方参照时免于该项验真。", "免验与未检查不能混用；NOT_APPLICABLE 等最终编码、电子/非电业务边界在接口评审时统一。"),
        ("服务契约", "预查 + 占用请求 + 占用日志", "本册提供候选字段与原定义对照，不宣布冻结；调用协议详见《WF-C 占用服务契约 V0.1》。", "需定：业务轨道表达、请求项唯一键、购方/调用身份、不可变请求、回写权限、重复引用处置、技术失败及未决恢复；另见契约待确认清单：请求表保留清理、冲突归属跨端可见范围、已占票状态恶化通知、批内同票裁决顺序。"),
        ("状态归并", "tax_results + tax_status_* + tax_flag_*", "分项保存触发/没触发/不参与，技术问题另记 error；双轨聚合分开。", "必需规则未完成不算可用；按实际处置聚合，不能把提示型自动等同可占用。"),
        ("集合与历史", "DWS 当前行 / 原始与审计记录", "当前税检集合的展开视图不是历史流水；核心更新后旧结果不会由视图自动保留。", "历史保留期、审计方式与 Delta 保留策略需明确；本次不擅自新增税检流水表。"),
    ]
    grid(worksheet, 6, ["主题", "对象", "当前设计", "待确认 / 实施条件"], rows, widths)
    worksheet.freeze_panes = "B7"
    worksheet.print_title_rows = "6:6"

    worksheet = setup_sheet(workbook, "26-设计边界与验收", widths)
    page_title(worksheet, "设计边界与验收", "区分结构已实现、设计已表达和行为已验收。文档生成不执行数据写入。", 4)
    rows = [
        ("结构覆盖", "5 张已实现表 + 台账视图", "字段名、类型、可空按代码逐项比对；乐企 CSTG 26 列。", "远端 schema 与本地代码的同步仍需部署时核对。"),
        ("核心完整性", "DWS 73 顶层 + 52 子字段", "所有字段逐行呈现；集合子字段不计作新物理列。", "核心完整业务字段以基线为准，缺失来源映射逐项保留，不以示例冒充采集结果。"),
        ("连接膨胀", "商品明细 / 业务要素", "两侧分别按 inv_key 聚合，再与票头一对一拼装。", "验收：票头数不因明细或要素数量翻倍；金额不得重复累计。"),
        ("同票冲突", "官方票面 / OCR 引用", "来源引用保留；有官方参照时核对字段，金额冲突不按最新时间或置信度直接覆盖。", "同号不同金额是冲突线索，不能仅据共享金额断言 OCR 串位或重复报销。"),
        ("占用一致性", "WF-B / WF-C", "限定各自更新列；先复核当前检查依据及占用，再提交。", "验收：B 重跑不覆盖 C 占用；同请求重试可恢复；提交后回执失败不重新分配。仅配置单 Job 并发数不能代替跨 Job 协调。"),
        ("覆盖验收", "采集主体 × 票类 × 包", "对照预期组合及预期分包核对 success/empty/failed；REVIEW 单独列示。", "有一个票类成功不等于整家主体完整；每日总行数相等也不能替代按票键和版本对账。"),
        ("补采安全", "指定日期与主体", "沿用现有主体筛选入口；历史与增量均经过同一处理。", "采集幂等依赖包内身份稳定；跨日回放不得以旧数据覆盖更新依据，需按实际 MERGE 规则验收。"),
        ("初始化", "核定历史数据", "首次未占用，后续由已占用清单补入归属；参考表种子不覆盖运行开关。", "不能重新初始化已占用行；凭证/业务类型/申请单/发票ID需在清单契约中明确。"),
        ("容量与演进", "集合宽表 + 派生视图", "本方案是当前业务聚合设计，不是所有行业都必须使用的唯一标准。", "按扫描量、集合大小和并发实测评估；历史不无限追加到单行，高频状态需要时可独立演进。"),
    ]
    grid(worksheet, 6, ["验收项", "范围", "设计要求", "检查或边界"], rows, widths)
    worksheet.freeze_panes = "B7"
    worksheet.print_title_rows = "6:6"

    retained = []
    for name in ("iih_tax_check_hit", "iih_check_log", "iih_ops_file_registry"):
        for definition in baseline[name]:
            retained.append(Field(definition.name, definition.sql_type, definition.meaning, definition.rule,
                                  definition.example, definition.need, name, definition.source))
    worksheet = setup_sheet(workbook, "27-旧定义保留", [13, 33, 22, 18, 27, 43, 31])
    page_title(worksheet, "旧定义保留对照", "不自动删除或改写旧模型。以下对象不作为当前 DWS 业务结论的独立权威来源。", 7)
    merged_text(worksheet, 5, 1, 7, "iih_tax_check_hit / iih_check_log：历史定义保留，是否用于长期审计另定。iih_ops_file_registry：与新 Excel 文件台账的采用关系待确认。")
    worksheet.row_dimensions[5].height = 36
    field_grid(worksheet, 7, retained)
    worksheet.freeze_panes = "C8"
    worksheet.print_title_rows = "7:7"


def validate_model(tables):
    expected = implemented_fields()
    indexed = {table.name: table for table in tables}
    assert len(indexed) == len(tables)
    assert len({table.sheet for table in tables}) == len(tables)
    for name, (fields, _nested) in expected.items():
        assert [(item.name, item.sql_type) for item in indexed[name].fields] == [(item.name, item.sql_type) for item in fields]
    assert len(indexed["dws.iih_invoice_summary"].fields) == 73
    assert len(indexed["dws.iih_invoice_summary"].nested) == 52
    assert len(indexed["cstg.iih_cstg_leqi_invoice"].fields) == 26
    assert [len(indexed["dwd." + name].fields) for name in ("iih_invoice_header", "iih_invoice_item", "iih_invoice_ext")] == [53, 26, 22]
    for table in tables:
        assert len(table.sheet) <= 31
        assert len({item.name for item in table.fields}) == len(table.fields), table.name
        for definition in table.fields + table.nested + table.candidates:
            assert re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.\[\]]*", definition.name), definition.name
            assert definition.sql_type and "×" not in definition.sql_type and definition.sql_type != "—", definition.name
            assert definition.meaning and definition.need and definition.example is not None


def validate_workbook(path, tables):
    book = load_workbook(path, data_only=False)
    assert book.sheetnames[:2] == ["01-总览与目录", "02-分层关系图"]
    assert len(book["02-分层关系图"]._images) == 2
    for table in tables:
        worksheet = book[table.sheet]
        actual = [worksheet.cell(row, 2).value for row in range(13, 13 + len(table.fields))]
        assert actual == [definition.name for definition in table.fields], table.name
        assert worksheet.auto_filter.ref == f"A12:G{12 + len(table.fields)}"
        assert worksheet.freeze_panes == "C13"
    links = 0
    for worksheet in book:
        assert not worksheet.sheet_view.showGridLines
        assert worksheet.print_area
        assert worksheet.page_setup.fitToWidth == 1
        for row in worksheet:
            for cell in row:
                assert cell.data_type != "e", (worksheet.title, cell.coordinate)
                if cell.hyperlink and cell.hyperlink.target.startswith("#"):
                    target = re.fullmatch(r"#'(.+)'!([A-Z]+[0-9]+)", cell.hyperlink.target)
                    assert target and target.group(1).replace("''", "'") in book.sheetnames
                    links += 1
    book.close()
    return links


def generate(check_only=False):
    tables, baseline = make_tables()
    validate_model(tables)
    diagrams = make_diagrams(tables)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="layer-design-") as staging_directory:
        staging = Path(staging_directory)
        image_paths = [staging / f"relationship-{index}.png" for index in range(1, 3)]
        diagram_root = ET.Element("mxfile", host="app.diagrams.net", type="device", version="24.7.17")
        for index, (diagram, image_path) in enumerate(zip(diagrams, image_paths), 1):
            diagram.export_png(image_path)
            diagram.xml(diagram_root, f"page-{index}")
        ET.ElementTree(diagram_root).write(staging / DRAWIO_NAME, encoding="utf-8", xml_declaration=True)
        parsed = ET.parse(staging / DRAWIO_NAME)
        assert len(parsed.findall("diagram")) == 2
        book = Workbook()
        book.remove(book.active)
        overview_page(book, tables)
        diagram_page(book, diagrams, image_paths, tables, RELATIONSHIPS, DRAWIO_NAME)
        for table in tables:
            table_page(book, table)
        supplementary_pages(book, baseline)
        book.active = 0
        book.calculation.fullCalcOnLoad = True
        book.save(staging / BOOK_NAME)
        link_count = validate_workbook(staging / BOOK_NAME, tables)
        print(f"VALIDATED: {len(book.sheetnames)} sheets, {len(tables)} tables/views, {link_count} internal links")
        print("CORE: 73 top-level fields + 52 nested fields; LEQI CSTG: 26 fields; DWD: 53 / 26 / 22 fields")
        if not check_only:
            backup = REVIEW_DIR / datetime.now().strftime("%Y%m%d-%H%M%S")
            backup.mkdir(parents=True, exist_ok=True)
            for name in (BOOK_NAME, DRAWIO_NAME):
                destination = OUTPUT / name
                if destination.exists():
                    shutil.copy2(destination, backup / name)
                temporary = destination.with_name(destination.name + ".new")
                shutil.copy2(staging / name, temporary)
                os.replace(temporary, destination)
            REVIEW_DIR.mkdir(parents=True, exist_ok=True)
            for index, image_path in enumerate(image_paths, 1):
                shutil.copy2(image_path, REVIEW_DIR / f"relationship-{index}.png")
            print("SAVED:", OUTPUT / BOOK_NAME)
            print("SAVED:", OUTPUT / DRAWIO_NAME)
        print("CHECK COMPLETE" if check_only else "GENERATION COMPLETE")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Validate without replacing deliverables")
    generate(parser.parse_args().check)