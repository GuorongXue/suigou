# -*- coding: utf-8 -*-
"""生成《艺康发票池-历史Excel导入开发文档-V1.0.xlsx》：WF-D 链路独立开发文档（landing → STG，CSTG 前）。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-历史Excel导入开发文档-V1.0.xlsx"

HDR_FILL = PatternFill("solid", fgColor="1F4E79")
HDR_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(vertical="top", wrap_text=True)


def sheet(wb, title, headers, rows, widths):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HDR_FILL, HDR_FONT
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


wb = Workbook()
wb.remove(wb.active)

# ── 01 开发说明 ──
sheet(wb, "01-开发说明", ["项", "内容"], [
    ("文档目的", "历史 Excel 存量发票导入链路（WF-D）开发交接：文件结构、STG/台账表、CSTG 表与字段映射、敏感过滤、工作流规格与验收。"),
    ("STG 设计口径", "STG 物理列故意少（15 列）：业务列不拆列、整行进 safe_payload JSON（含汇总表 27 列与各 Sheet 特有列，零丢失），物理列只管定位/幂等/安全/审计，与乐企 STG 16 列同构；拆业务列在 CSTG（见 06 页签）。"),
    ("来源", "客户按 Entity/期间导出的《全量发票查询导出结果》Excel，上传至 landing。"),
    ("landing 路径", "abfss://landing-zone@eclitscdpdatalaken301d.dfs.core.chinacloudapi.cn/manual/invoice_intelligence_hub/initial_data（Constants.INITIAL_DATA_DIR）"),
    ("运行环境与框架", "同乐企链路：Databricks serverless Python notebook；%run include/Constants + include/Utils；setCurrentCatalog(CDP_CAT) 后自拼 f\"{STG_DB}.{表名}\"；数据处理 PySpark/DeltaTable API 不写 SQL。"),
    ("文件组织", "每文件含多个期间组，组内 9~10 个 Sheet（信息汇总表N/发票基础信息N/7 个特定业务N/数据说明）；Sheet 名后缀 N=期间组号。"),
    ("同票关联键", "跨 Sheet 用 数电发票号码（数电票）或 发票代码+发票号码（传统票）；两者二选一非空。"),
    ("两个实证坑", "① 正式样例比表头模板多列（旅客运输/航空/铁路多\"有效身份证号\"）——必须按表头名动态映射列，严禁按列序取数；② 敏感列是中文列名，与乐企拼音键是两套，过滤需中文列名映射。"),
    ("幂等键", "source_record_id = EXC:{文件hash8}:{sheet名}:{行号}；重导同文件 MERGE 覆盖；文件台账按 file_name+file_hash 登记对账。"),
    ("实测依据", "本地客户样例《全量发票查询导出结果-示例/示例表头.xlsx》（9 业务 Sheet×5 期间组模板）；landing 实际文件清单待核对（见 06 页签待办）。"),
    ("版本", "V1.0 · 2026-10-29 · 开发交接版"),
], [22, 110])

# ── 02 文件结构 ──
sheet(wb, "02-文件结构",
      ["Sheet（每期间一组，后缀1~N）", "列数", "粒度", "公共票头列", "特有列", "敏感列", "备注"], [
    ("信息汇总表", "27", "一行=一明细行", "序号/发票代码/发票号码/数电发票号码/销方识别号/销方名称/购方识别号/购买方名称/开票日期/发票来源/发票票种/发票状态/是否正数发票/发票风险等级/开票人/备注", "税收分类编码/特定业务类型/货物或应税劳务名称/规格型号/单位/数量/单价/金额/税率/税额/价税合计", "开票人", "明细级唯一来源，行级金额在此表"),
    ("发票基础信息", "19", "一行=一票", "同上 16 列", "金额/税额/价税合计", "开票人", "票头级，整票金额"),
    ("建筑服务", "19", "一行=一票", "同上", "跨区域涉税事项报验管理编号/建筑服务发生地/建筑项目名称", "开票人", ""),
    ("不动产经营租赁服务", "18", "一行=一票", "同上", "产权证书·不动产权证号/车牌号", "开票人；产权证号待客户确认", "样例缺坐落地址列"),
    ("旅客运输服务", "22~23", "一行=一票", "同上", "出行人/出行日期/出发地/到达地/等级/交通工具类型（样例多:有效身份证号）", "出行人/有效身份证号/开票人", "⚠样例比模板多 1 列，须按表头动态映射"),
    ("货物运输服务", "21", "一行=一票", "同上", "运输工具种类/运输工具牌号/起运地/到达地/运输货物名称", "运输工具牌号待确认/开票人", ""),
    ("航空运输电子客票行程单", "23~24", "一行=一票", "同上", "旅客姓名/出发地/到达地/承运人/航班号/日期/时间（样例多:有效身份证号）", "旅客姓名/有效身份证号/开票人", "⚠同旅客运输"),
    ("铁路电子客票", "22~23", "一行=一票", "同上", "旅客姓名/出发地/到达地/出行车次/日期/时间（样例多:有效身份证号）", "旅客姓名/有效身份证号/开票人", "⚠同旅客运输"),
    ("通行费数电发票", "20", "一行=一票", "同上", "车牌号码/车辆类型/通行日期起/通行日期止", "车牌号码待确认/开票人", ""),
    ("数据说明", "3", "说明页", "-", "维度/说明/备注", "-", "不入库"),
], [26, 8, 14, 60, 56, 30, 36])

# ── 03 STG 字段 ──
sheet(wb, "03-STG字段-iih_stg_excel_record",
      ["#", "字段", "类型", "可空", "来源", "取数/生成方式", "含义与操作"], [
    (1, "source_record_id", "STRING", "N", "程序生成", 'f"EXC:{文件hash8}:{sheet名}:{行号}"', "幂等键；文件/Sheet/行三级定位，重导 MERGE 覆盖"),
    (2, "file_name", "STRING", "N", "文件系统", "os.path.basename", "来源文件名，对账用"),
    (3, "file_hash", "STRING", "N", "程序生成", "文件内容 sha256", "文件级变更检测；同名不同内容可识别"),
    (4, "sheet_name", "STRING", "N", "读取", "原 Sheet 名（含期间后缀）", "原始定位"),
    (5, "sheet_type", "STRING", "N", "程序推导", "去期间后缀归一：汇总/基础/建筑/不动产/旅客运输/货运/航空/铁路/通行费", "决定 payload 解析分支，跨期间统一处理"),
    (6, "row_no", "INT", "N", "程序生成", "Sheet 内数据行号（表头后从 1 起）", "定位与对账"),
    (7, "invoice_no_digital", "STRING", "Y", "列[数电发票号码]", "按实际表头名取列", "同票跨 Sheet 关联主键（数电票）"),
    (8, "fpdm", "STRING", "Y", "列[发票代码]", "按表头名取列", "传统票联合键之一"),
    (9, "fphm", "STRING", "Y", "列[发票号码]", "按表头名取列", "传统票联合键之二；与数电号码二选一非空"),
    (10, "safe_payload", "STRING(JSON)", "N", "整行", "整行按表头名转 dict → 中文列敏感过滤 → json.dumps(ensure_ascii=False, sort_keys)", "行级全字段保留（含特有列）；过滤口径见 05 页签"),
    (11, "payload_hash", "STRING", "N", "程序生成", "sha256(safe_payload)", "行级变更检测"),
    (12, "ingest_batch_id", "STRING", "N", "程序生成", 'f"WFD-{日期}-{uuid8位}"', "批次号"),
    (13, "received_at", "TIMESTAMP", "N", "程序生成", "datetime.now(UTC)", "入库时间"),
    (14, "record_status", "STRING", "N", "程序生成", "敏感值形态命中→REVIEW，否则 READY", "同乐企口径；REVIEW 不进下游自动加工"),
    (15, "safe_error_code", "STRING", "Y", "程序生成", "命中时原因码，否则 NULL", "REVIEW 原因码"),
], [5, 22, 13, 7, 22, 52, 50])

# ── 04 文件台账 ──
sheet(wb, "04-文件台账-iih_ops_excel_file",
      ["#", "字段", "类型", "可空", "口径"], [
    (1, "file_name", "STRING", "N", "业务键1：文件名"),
    (2, "file_hash", "STRING", "N", "业务键2：内容 sha256（同名重传不同内容=新记录）"),
    (3, "sheet_count", "INT", "N", "业务 Sheet 数（不含数据说明页）"),
    (4, "source_row_count", "INT", "N", "源文件数据总行数（各业务 Sheet 表头后行数之和）"),
    (5, "loaded_row_count", "INT", "N", "实际落 STG 行数"),
    (6, "reconcile_status", "STRING", "N", "matched / mismatched；不一致必须人工处理，不静默通过"),
    (7, "ingest_batch_id", "STRING", "N", "批次号 WFD-…"),
    (8, "loaded_at", "TIMESTAMP", "N", "导入完成时间"),
    (9, "error_detail", "STRING", "Y", "仅异常类名/对账差异摘要，不含票面内容"),
], [5, 20, 12, 7, 80])

# ── 05 敏感过滤（客户 2026-10-29 确认口径）──
sheet(wb, "05-敏感过滤口径",
      ["#", "规则", "范围", "处置", "说明"], [
    (1, "客户确认总口径", "全部", "-", "敏感=个人身份证号、个人经纬度定位地址、手机号、银行卡信息；除身份证号外其余列（出行人/旅客姓名/开票人/车牌/产权证号等）全部保留"),
    (2, "有效身份证号列（旅客运输/航空/铁路 Sheet）", "中文列名映射到 ID 处理", "明文（18/15 位）置 NULL；带 * 脱敏值保留不处理（客户明确）", "与乐企 ID_KEYS 同策略"),
    (3, "18 位明文值形态兑底", "全部单元格", "置 NULL + record_status=REVIEW", "含出生日期校验防税号/编号误杀；15 位不全局拦（防账号误伤）"),
    (4, "备注列内嵌号码打码（客户第二轮确认）", "备注列", "内嵌完整身份证/手机号/银行卡号→子串打码，带 * 不处理；银行卡须过 Luhn", "与乐企 FREE_TEXT_KEYS 同一套实现"),
    (5, "客户上传版本已预处理", "全部", "客户确认上传的历史数据为处理后版本（身份证已脱敏）", "我侧规则作兑底扫描，双保险；上传计划：全部实体历史数据于确认次日下班前到 landing"),
    (6, "实施方式", "-", "复用 Utils.sanitize（中文列名→ID 处理映射 dict），过滤发生在拼 safe_payload 前", "口径收紧只改 Utils"),
], [5, 36, 28, 50, 50])

# ── 06 Excel→CSTG 映射（iih_cstg_excel_invoice，跨 Sheet 同票归并）──
sheet(wb, "06-CSTG表与映射",
      ["#", "CSTG 目标列", "类型", "含义", "来源 Sheet · 中文列", "取数操作", "备注"], [
    (1, "invoice_no", "STRING", "发票号码", "全 Sheet · 数电发票号码（缺失时取 发票号码）", "coalesce → trim", "同票归并键；传统票需与 fpdm 联合唯一"),
    (2, "fpdm", "STRING", "发票代码（传统票）", "全 Sheet · 发票代码", "取值，空串→NULL", "数电票恒 NULL"),
    (3, "fppz_name", "STRING", "发票票种（原文）", "全 Sheet · 发票票种", "取值", "Excel 给中文名称非代码"),
    (4, "fppz_dm", "STRING", "票种代码（映射）", "由 fppz_name 映射表转码", "映射 dict，未知名称→NULL+异常标记", "映射表随实际数据补全，不预先猜码"),
    (5, "invoice_source", "STRING", "发票来源", "全 Sheet · 发票来源", "取值", "Excel 特有（乐企无）"),
    (6, "invoice_status", "STRING", "发票状态", "全 Sheet · 发票状态", "取值", "对应核心官方状态维度的历史快照"),
    (7, "is_positive", "STRING", "是否正数发票", "全 Sheet · 是否正数发票", "取值归一 Y/N", "语义对应乐企 is_blue（正数≈蓝字），口径差异保留原列名"),
    (8, "risk_level", "STRING", "发票风险等级", "全 Sheet · 发票风险等级", "取值", "Excel 特有"),
    (9, "kprq", "DATE", "开票日期", "全 Sheet · 开票日期", "to_date（兼容 Excel 日期/文本两种存储）", "实际格式以真实文件为准"),
    (10, "seller_nsrsbh", "STRING", "销方识别号", "全 Sheet · 销方识别号", "trim", ""),
    (11, "seller_name", "STRING", "销方名称", "全 Sheet · 销方名称", "取值", ""),
    (12, "buyer_nsrsbh", "STRING", "购方识别号", "全 Sheet · 购方识别号", "trim", "14 主体归属主键"),
    (13, "buyer_name", "STRING", "购买方名称", "全 Sheet · 购买方名称", "取值", "兼容全角/括号写法差异"),
    (14, "amount", "DECIMAL(18,2)", "金额（不含税，整票）", "发票基础信息 · 金额", "cast DECIMAL", "票头金额以基础信息 Sheet 为准"),
    (15, "tax", "DECIMAL(18,2)", "税额（整票）", "发票基础信息 · 税额", "cast", ""),
    (16, "total", "DECIMAL(18,2)", "价税合计", "发票基础信息 · 价税合计", "cast", "校验 amount+tax=total，不符标异常不阻断"),
    (17, "remark", "STRING", "备注", "全 Sheet · 备注", "取值", "PO 匹配来源，保留原文"),
    (18, "special_biz_type", "STRING", "特定业务类型", "信息汇总表 · 特定业务类型", "同票去重取值", "决定 ext 解析分支之一"),
    (19, "items", "ARRAY<STRUCT>", "商品服务明细集合", "信息汇总表 · 按同票聚合多行：序号/税收分类编码/货物或应税劳务名称/规格型号/单位/数量/单价/金额/税率/税额", "groupBy 票键 → collect_list(STRUCT)，金额列 cast", "与乐企 items STRUCT 同构（name/spec/unit/qty/price/rate/amount/tax/tax_code）"),
    (20, "ext_json", "STRING(JSON)", "特定业务要素集合", "7 个特定业务 Sheet · 按票键关联，按 sheet_type 封装", '[{"type":"铁路电子客票","data":{…}},…]；已过滤敏感列', "与乐企 ext_json 同构；可能缺（非特定业务票无记录）"),
    (21, "header_source_id", "STRING", "票头来源定位", "发票基础信息行的 source_record_id", "col", "回溯 STG；明细/要素行由票键反查"),
    (22, "file_name / file_hash / ingest_batch_id", "STRING", "文件来源/批次", "STG 列直取", "col", ""),
    (23, "cstg_loaded_at", "TIMESTAMP", "加工时间", "程序生成", "current_timestamp()", ""),
], [5, 26, 14, 24, 56, 50, 46])

# ── 06b 同票归并规则 ──
sheet(wb, "06b-同票归并规则", ["#", "规则", "说明"], [
    (1, "票键", "invoice_key = 数电发票号码；缺失时 = 发票代码+发票号码；两者均缺→不进 CSTG，标异常待核"),
    (2, "票头", "以 发票基础信息 Sheet 行为准（每票必有一行）；同键多行=关键矛盾待核，不取最后到达覆盖"),
    (3, "明细", "信息汇总表按票键聚合成 items 集合；明细金额合计与票头 amount 核对，不符标异常不阻断"),
    (4, "要素", "7 个特定业务 Sheet 按票键关联封装 ext_json；无关联记录属正常（非特定业务票）"),
    (5, "孤儿", "汇总表/要素 Sheet 有票键但基础信息无 → 孤儿记录标异常清单，不造票头"),
    (6, "跨期间组", "同一票可能出现在多个期间组/多文件 → 按票键全局归并，payload_hash 不同时留最新批次并记变更；金额不重复计"),
], [5, 14, 110])

# ── 07 WF-D 规格与任务 ──
sheet(wb, "07-WF-D规格与任务", ["项", "内容"], [
    ("触发", "手工/一次性（排期：历史导入）；后续客户补传按文件增量重跑"),
    ("输入", "INITIAL_DATA_DIR 下全部 .xlsx（跳过 ~$ 临时文件与数据说明页）"),
    ("处理", "逐文件：算 file_hash → 台账查重（同 hash 已 matched 则跳过）→ 逐 Sheet 按表头名动态映射 → 逐行过滤拼 safe_payload → MERGE STG → 行数对账写台账"),
    ("输出", "iih_stg_excel_record + iih_ops_excel_file"),
    ("幂等", "行级 MERGE（EXC:… 键）+ 文件级 hash 查重；重跑不增重复"),
    ("对账", "source_row_count 必须等于 loaded_row_count，mismatched 不静默通过；STG 按 file_name 聚合行数与台账互验"),
    ("失败处置", "单文件失败不阻塞其余文件；台账留 error_detail；按文件范围重跑"),
    ("验收标准", "① 全部文件 reconcile_status=matched ② 重跑任一文件 STG 行数不变 ③ 敏感列抽查：出行人/身份证号/开票人在 safe_payload 中为 NULL ④ 数电发票号码非空率统计出报告（同票关联可行性）"),
    ("待办（启动前）", "① landing 实际文件清单核对（walk(INITIAL_DATA_DIR)，确认与样例模板同构、期间组数、总量）② 数电发票号码非空率在真实数据验证③ 车牌/产权证号保留与否待客户确认单 ④ fppz_name→fppz_dm 映射表按实际出现值补全"),
], [16, 120])

import os
os.makedirs(os.path.dirname(OUT), exist_ok=True)
wb.save(OUT)
print("saved:", OUT)

from openpyxl import load_workbook
rb = load_workbook(OUT)
print("sheets:", rb.sheetnames)
for name in rb.sheetnames:
    print(f"  {name}: {rb[name].max_row-1} 行")
print("VERIFY OK")
