from math import ceil
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter


OUTPUT = Path(__file__).resolve().parents[1] / "02-我方产出/艺康发票池-T&E发票占用操作手册-V2.3.xlsx"
WF_B_JOB = "IIH_WFB_Daily_Process"
WF_C_JOB = "IIH_WF-C_Invoice_Occupy"
REQUEST_TABLE = "cdp_dev.dws.iih_occupy_request"
PRECHECK_VIEW = "cdp_dev.dws.v_invoice_precheck"
RECEIPT_VIEW = "cdp_dev.dws.v_invoice_occupy_receipt"

CHECK_CTE = f"""WITH te_invoice AS (
  -- 替换为 T&E 本批待占用发票：一张票一行
  SELECT * FROM VALUES
    ('EXP-DEMO-001', 'L01', '25312000000163932879', CAST(NULL AS STRING)),
    ('EXP-DEMO-001', 'L02', '13003983', '031002500111')
  AS t(doc_id, invoice_line_id, invoice_no, invoice_code)
),
checked AS (
  SELECT i.doc_id, i.invoice_line_id,
         i.invoice_no AS req_invoice_no, i.invoice_code AS req_invoice_code,
         v.*,
         COUNT(v.pool_invoice_id) OVER (PARTITION BY i.doc_id, i.invoice_line_id) AS match_count
  FROM te_invoice i
  LEFT JOIN {PRECHECK_VIEW} v
    ON v.invoice_no = i.invoice_no
   AND (i.invoice_no RLIKE '^[0-9]{{20}}$'
        OR (i.invoice_no RLIKE '^[0-9]{{8}}$'
            AND i.invoice_code RLIKE '^([0-9]{{10}}|[0-9]{{12}})$'
            AND v.invoice_code = i.invoice_code))
)"""

QUERY_SQL = CHECK_CTE + """
SELECT doc_id, invoice_line_id, req_invoice_no, req_invoice_code, match_count,
       CASE WHEN match_count = 1 AND occupy_status = 'FREE' AND usable = 'Y'
            THEN 'Y' ELSE 'N' END AS can_submit,
       invoice_type_name, invoice_date, company_code, buyer_name, seller_name,
       total_amount, currency_code,
       occupy_status, occupied_by, occupy_source, occupy_doc_id, occupy_request_id, occupied_at,
       invoice_status, verify_status, usable, unusable_reasons, warnings,
       tax_status_te, tax_flag_te, usable_te, unusable_reasons_te
FROM checked
ORDER BY doc_id, invoice_line_id;"""

INSERT_SQL = CHECK_CTE + f"""
INSERT INTO {REQUEST_TABLE} (
  request_id, source_system, business_type, doc_id, voucher_no,
  invoice_no, invoice_code, invoice_id, submitted_at, row_status
)
SELECT 'REQ-20261119-001', 'TE', 'EXPENSE_REIMBURSEMENT', doc_id, CAST(NULL AS STRING),
       req_invoice_no, req_invoice_code, invoice_line_id, current_timestamp(), 'PENDING'
FROM checked
WHERE match_count = 1 AND occupy_status = 'FREE' AND usable = 'Y';"""

RECEIPT_SQL = f"""SELECT request_id, doc_id, invoice_id AS invoice_line_id, invoice_no, invoice_code,
       row_status,
       CASE row_status WHEN 'SUCCESS' THEN '占用成功'
                       WHEN 'PENDING' THEN '处理中'
                       ELSE '占用失败' END AS occupy_result,
       get_json_object(result_detail, '$.reason_code') AS reason_code,
       get_json_object(result_detail, '$.result_code') AS result_code,
       get_json_object(result_detail, '$.warnings') AS warnings,
       result_detail, processed_at, processed_by_run_id
FROM {RECEIPT_VIEW}
WHERE source_system = 'TE'
  AND request_id = 'REQ-20261119-001'
ORDER BY doc_id, invoice_id;"""

THIN = Side(style="thin", color="D5E3DC")


def row_height(values, widths):
    lines = 1
    for value, width in zip(values, widths):
        if value is None:
            continue
        cell_lines = 0
        for part in str(value).split("\n"):
            units = sum(2 if ord(char) > 127 else 1 for char in part)
            cell_lines += max(1, ceil(units / max(width - 2, 1)))
        lines = max(lines, cell_lines)
    return min(409, 15 * lines + 8)


def add_sheet(book, name, subtitle, headers, widths, rows, code_column=None):
    sheet = book.create_sheet(name)
    last_col = get_column_letter(len(headers))
    for row_number, text, color, size, bold in ((1, name, "16352F", 16, True), (2, subtitle, "2D594E", 10, False)):
        sheet.merge_cells(f"A{row_number}:{last_col}{row_number}")
        cell = sheet.cell(row_number, 1, text)
        cell.fill = PatternFill("solid", fgColor=color)
        cell.font = Font(name="Microsoft YaHei", size=size, bold=bold, color="FFFFFF")
        cell.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    sheet.row_dimensions[1].height = 32
    sheet.row_dimensions[2].height = row_height([subtitle], [sum(widths)])
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for index, header in enumerate(headers, 1):
        cell = sheet.cell(4, index, header)
        cell.fill = PatternFill("solid", fgColor="DCF0E7")
        cell.font = Font(name="Microsoft YaHei", size=10, bold=True, color="16352F")
        cell.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
        cell.border = Border(bottom=THIN)
    sheet.row_dimensions[4].height = 26
    for row_number, values in enumerate(rows, 5):
        sheet.row_dimensions[row_number].height = row_height(values, widths)
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row_number, column, value)
            is_code = column == code_column and value and "\n" in str(value)
            cell.fill = PatternFill("solid", fgColor="EFF5F8" if is_code else ("F7FAF8" if row_number % 2 else "FFFFFF"))
            cell.font = Font(name="Consolas" if is_code else "Microsoft YaHei", size=10, bold=column == 1, color="203A36")
            cell.alignment = Alignment(vertical="top", wrap_text=True, indent=0 if is_code else 1)
            cell.border = Border(bottom=THIN)
            cell.number_format = "@"
    sheet.freeze_panes = "B5"
    sheet.auto_filter.ref = f"A4:{last_col}{sheet.max_row}"
    sheet.sheet_view.showGridLines = False
    sheet.print_title_rows = "1:4"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    return sheet


def build():
    book = Workbook()
    book.remove(book.active)

    add_sheet(book, "01-操作说明", "T&E 按下面 5 步执行。每一步的配置和 SQL 见 02 页；字段和取值含义见 03、04、05 页。",
        ("步骤", "做什么", "在哪里做", "开始条件", "完成标志", "明细位置"), (8, 30, 30, 34, 46, 24), [
        ("1", "调用 WF-B，刷新发票池", "T&E Workflow 新增 Run Job Task", "T&E 发票源数据同步成功", "WF-B Task 运行成功（Succeeded）", "02 页 步骤1"),
        ("2", "查询发票状态，过滤出可占用的发票", "T&E Workflow 新增 SQL Task，或在 Notebook 执行", "步骤1成功", "每张待占用发票都有一行结果；can_submit=Y 的发票可以占用", "02 页 步骤2；字段含义见 03 页"),
        ("3", "把可占用的发票写入占用请求表", "T&E Workflow 新增 SQL Task", "步骤2有 can_submit=Y 的发票", "每张可占用发票写入一行，row_status=PENDING", "02 页 步骤3；写入规范见 04 页"),
        ("4", "调用 WF-C，执行发票占用", "T&E Workflow 新增 Run Job Task", "步骤3写入成功", "WF-C Task 运行结束", "02 页 步骤4"),
        ("5", "查询占用回执，确认每张票是否占用成功", "T&E Workflow 新增 SQL Task", "步骤4运行结束（成功或失败都要查）", "每张票拿到最终 row_status；SUCCESS=占用成功", "02 页 步骤5；结果含义见 05 页"),
        ("注意", "当前 WF-C 为只读预演", "—", "—", "预演期间不实际占票，回执保持 PENDING；正式开启写入后才会出现 SUCCESS 等结果", "05 页 PENDING"),
    ])

    add_sheet(book, "02-操作明细", "按步骤配置。步骤2和步骤3使用同一份 te_invoice 输入；可把 te_invoice 改为从 T&E 自己的待占用发票表读取。",
        ("步骤", "操作项", "配置值 / SQL", "说明"), (10, 22, 100, 52), [
        ("1 调用WF-B", "Task 类型", "Run Job", "在 T&E Workflow 中点 Add task，Type 选 Run Job。"),
        ("1 调用WF-B", "Job", WF_B_JOB, "选择已存在的共享 Job，不要复制新建。"),
        ("1 调用WF-B", "Job parameters", "Key: source\nValue: te", "只传这一个参数，te 为小写。"),
        ("1 调用WF-B", "Depends on / Run if", "Depends on：T&E 源数据同步 Task\nRun if：All succeeded", "源数据同步成功后才刷新发票池。"),
        ("1 调用WF-B", "完成判断", "Task 状态 = Succeeded", "失败时不要继续步骤2，先排查 WF-B 运行日志。"),
        ("2 查询并过滤", "Task 类型", "SQL Task（或 Notebook 中执行 SQL）", "Depends on：步骤1；Run if：All succeeded。"),
        ("2 查询并过滤", "查询 SQL", QUERY_SQL, "te_invoice 每行一张票：doc_id=报销单号，invoice_line_id=T&E发票行号，invoice_no=发票号码，invoice_code=传统票代码（数电票写 NULL）。"),
        ("2 查询并过滤", "可占用条件", "match_count = 1\nAND occupy_status = 'FREE'\nAND usable = 'Y'", "三个条件同时满足时 can_submit=Y。启用 T&E 税检后再加 usable_te = 'Y'。"),
        ("2 查询并过滤", "业务核对", "company_code / total_amount / seller_name / currency_code", "can_submit=Y 后再与报销单核对公司、金额、销方、币种；不一致的票不要写入步骤3。"),
        ("3 写请求表", "Task 类型", "SQL Task", "Depends on：步骤2；Run if：All succeeded。"),
        ("3 写请求表", "写入 SQL", INSERT_SQL, "只写入 can_submit=Y 的票。request_id 每批换一个新值；source_system、business_type 按示例填写。"),
        ("3 写请求表", "写入后核对", f"SELECT request_id, doc_id, invoice_no, invoice_code, row_status\nFROM {RECEIPT_VIEW}\nWHERE source_system = 'TE' AND request_id = 'REQ-20261119-001';", "写入的每张票都能查到，row_status=PENDING。"),
        ("4 调用WF-C", "Task 类型", "Run Job", "Add task，Type 选 Run Job。"),
        ("4 调用WF-C", "Job", WF_C_JOB, "选择已存在的共享 Job。"),
        ("4 调用WF-C", "Job parameters", "留空", "不传 source、request_id 或票号；WF-C 自动处理请求表中所有 PENDING 请求。"),
        ("4 调用WF-C", "Depends on / Run if", "Depends on：步骤3\nRun if：All succeeded", "本批请求全部写入后，只调用一次。"),
        ("5 查询回执", "Task 类型", "SQL Task", "Depends on：步骤4；Run if：All done（WF-C 成功或失败都要查回执）。"),
        ("5 查询回执", "回执 SQL", RECEIPT_SQL, "request_id 换成步骤3写入的值。每张票一行结果。"),
        ("5 查询回执", "结果判断", "row_status = 'SUCCESS' → 占用成功\nrow_status = 'PENDING' → 处理中\n其他值 → 占用失败", "失败原因看 reason_code；完整取值见 05 页。"),
    ], code_column=3)

    add_sheet(book, "03-查询结果字段", "步骤2查询结果的每个字段含义（来源：cdp_dev.dws.v_invoice_precheck）。有固定取值的字段，每个取值单列一行。",
        ("字段名", "中文含义", "取值", "取值含义", "能否占用"), (24, 22, 30, 60, 28), [
        ("doc_id", "报销单号", "T&E 输入值", "原样返回 te_invoice 中的报销单号。", "—"),
        ("invoice_line_id", "T&E 发票行号", "T&E 输入值", "原样返回 te_invoice 中的发票行号，用于对回 T&E 明细。", "—"),
        ("req_invoice_no", "输入的发票号码", "20 位或 8 位数字字符串", "20 位=数电票；8 位=传统票。", "—"),
        ("req_invoice_code", "输入的发票代码", "10/12 位数字字符串，或 NULL", "传统票填发票代码；数电票为 NULL。", "—"),
        ("match_count", "发票池匹配条数", "1", "发票池中唯一找到这张票。", "继续看其他条件"),
        ("match_count", "发票池匹配条数", "0", "发票池中找不到这张票。检查票号、代码是否输入正确，或发票尚未进入发票池。", "不能占用"),
        ("match_count", "发票池匹配条数", "2 及以上", "同一票号匹配到多张票，无法确定是哪一张。", "不能占用"),
        ("can_submit", "是否可以提交占用", "Y", "match_count=1、occupy_status=FREE、usable=Y 同时满足。", "可以占用"),
        ("can_submit", "是否可以提交占用", "N", "上述任一条件不满足；原因看 match_count、occupy_status、unusable_reasons。", "不能占用"),
        ("invoice_type_name", "发票类型", "文本，如：电子发票（普通发票）、增值税普通发票", "发票票种名称，仅供查看。", "—"),
        ("invoice_date", "开票日期", "日期", "发票开具日期。", "—"),
        ("company_code", "购方公司代码", "如 CN10、CN17", "购方对应的 SAP 公司代码；与报销单公司核对。", "不一致时不要写入"),
        ("buyer_name / seller_name", "购方名称 / 销方名称", "文本", "发票上的购方、销方名称。", "—"),
        ("total_amount", "价税合计", "金额", "发票总金额；与报销金额核对。", "不一致时不要写入"),
        ("currency_code", "币种", "文本或 NULL", "币种；为空表示来源未提供。", "—"),
        ("occupy_status", "占用状态", "FREE", "未被占用。", "继续看 usable"),
        ("occupy_status", "占用状态", "OCCUPIED", "已被占用；占用方看 occupied_by 等字段。", "不能占用"),
        ("occupy_status", "占用状态", "NULL", "未匹配到发票（match_count=0），或占用状态异常。", "不能占用"),
        ("occupied_by", "占用方", "来源:单据号，如 TE:EXP-10001；或 NULL", "OCCUPIED 时显示被哪个系统的哪张单据占用；FREE 时为 NULL。不是人员姓名。", "—"),
        ("occupy_source", "占用来源系统", "如 TE；或 NULL", "占用这张票的系统。FREE 时为 NULL。", "—"),
        ("occupy_doc_id", "占用单据号", "文本或 NULL", "占用这张票的业务单据号。FREE 时为 NULL。", "—"),
        ("occupy_request_id", "占用请求号", "文本或 NULL", "占用这张票的请求批次号。FREE 时为 NULL。", "—"),
        ("occupied_at", "占用时间", "时间或 NULL", "占用成功的时间。FREE 时为 NULL。", "—"),
        ("invoice_status", "发票状态", "NORMAL", "官方状态已确认正常。", "不影响"),
        ("invoice_status", "发票状态", "UNKNOWN", "官方状态未确认，但没有发现作废、红冲等问题；warnings 会显示 OFFICIAL_STATUS_NOT_CHECKED。", "不影响（看 usable）"),
        ("invoice_status", "发票状态", "ABNORMAL", "作废、红冲、红字发票、异常凭证或已被红票冲销。", "不能占用"),
        ("verify_status", "验真状态", "VERIFIED", "验真通过。", "继续看 usable"),
        ("verify_status", "验真状态", "NEGATIVE", "验真否定，如查无此票、信息不一致。", "不能占用"),
        ("verify_status", "验真状态", "其他值或 NULL", "验真未完成或待核实。", "不能占用"),
        ("usable", "基础条件是否通过", "Y", "占用状态、发票状态、验真等基础条件全部通过。", "可以占用"),
        ("usable", "基础条件是否通过", "N", "至少一项基础条件不通过，原因见 unusable_reasons。", "不能占用"),
        ("usable", "基础条件是否通过", "NULL", "未匹配到发票。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "空", "没有阻断原因。", "—"),
        ("unusable_reasons", "不能占用的原因", "OCCUPIED_BY_OTHER_REQUEST", "已被其他单据占用。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "OCCUPANCY_STATE_UNKNOWN", "占用状态未知。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "OCCUPANCY_STATE_INCONSISTENT", "状态为 FREE 但残留占用信息，数据需核查。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "INVOICE_VERSION_UNKNOWN", "发票数据版本缺失。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "INVOICE_NOT_PUBLISHED", "发票数据未发布或已失效。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "IDENTITY_INCOMPLETE", "缺少开票日期、购方税号或金额等关键信息。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "OFFICIAL_STATUS_DENIED", "官方状态为作废、红冲、异常或红字锁定。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "REVERSED_BY_RED_INVOICE", "已被红字发票冲销。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "VERIFICATION_NEGATIVE", "验真否定。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "VERIFICATION_INCOMPLETE", "验真未完成。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "OFFICIAL_STATUS_UNCONFIRMED", "严格模式下官方状态未确认（当前未启用严格模式）。", "不能占用"),
        ("unusable_reasons", "不能占用的原因", "多个原因用 | 分隔", "例：VERIFICATION_INCOMPLETE|OFFICIAL_STATUS_DENIED。", "不能占用"),
        ("warnings", "提示", "空", "无提示。", "不影响"),
        ("warnings", "提示", "OFFICIAL_STATUS_NOT_CHECKED", "官方状态尚未确认；仅提示。", "不影响"),
        ("tax_status_te", "T&E 税检执行状态", "COMPLETED", "T&E 税检已完成。", "当前不影响"),
        ("tax_status_te", "T&E 税检执行状态", "NOT_CHECKED", "该票不在税检范围或未执行税检。", "当前不影响"),
        ("tax_status_te", "T&E 税检执行状态", "INCOMPLETE", "部分规则待业务确认，税检未完整完成。", "当前不影响"),
        ("tax_status_te", "T&E 税检执行状态", "DATA_INSUFFICIENT", "源数据不足，部分规则无法判断。", "当前不影响"),
        ("tax_status_te", "T&E 税检执行状态", "ERROR", "税检执行异常。", "当前不影响"),
        ("tax_flag_te", "T&E 税检结论", "ALLOW", "税检通过。", "当前不影响"),
        ("tax_flag_te", "T&E 税检结论", "WARN", "触发提示型规则，需要前端提示或人工关注。", "当前不影响"),
        ("tax_flag_te", "T&E 税检结论", "BLOCK", "触发禁止型规则。", "当前不影响"),
        ("tax_flag_te", "T&E 税检结论", "UNKNOWN 或 NULL", "税检结论未知。", "当前不影响"),
        ("usable_te", "含税检是否通过", "Y", "基础条件和 T&E 税检都通过。", "启用税检后：可以占用"),
        ("usable_te", "含税检是否通过", "N", "基础条件或 T&E 税检不通过，原因见 unusable_reasons_te。", "启用税检后：不能占用"),
        ("unusable_reasons_te", "含税检不能占用的原因", "unusable_reasons 的全部取值", "含义同 unusable_reasons。", "—"),
        ("unusable_reasons_te", "含税检不能占用的原因", "TAX_BLOCK", "T&E 税检结论为 BLOCK。", "启用税检后：不能占用"),
        ("unusable_reasons_te", "含税检不能占用的原因", "TAX_CHECK_INCOMPLETE", "T&E 税检未完成。", "启用税检后：不能占用"),
        ("unusable_reasons_te", "含税检不能占用的原因", "TAX_DISPOSITION_UNKNOWN", "T&E 税检结论未知。", "启用税检后：不能占用"),
        ("说明", "当前税检开关", "WF-C 当前跳过税检", "税检相关字段（tax_status_te、tax_flag_te、usable_te）当前只做参考，不影响能否占用；启用后以 usable_te 判断。", "—"),
    ])

    add_sheet(book, "04-写入表字段与规范", f"写入表：{REQUEST_TABLE}。T&E 只写前 10 个字段，后 3 个由 WF-C 回写。",
        ("字段名", "中文含义", "类型", "是否必填", "填写规则", "正确示例", "错误示例"), (22, 18, 12, 14, 52, 30, 30), [
        ("写入规范 1", "只追加", "—", "—", "只能 INSERT。禁止 UPDATE、DELETE 已写入的请求行。", "INSERT INTO ...", "UPDATE ... SET row_status"),
        ("写入规范 2", "一票一行", "—", "—", "每张发票写一行；同一张票在同一批中只写一次。", "2 张票写 2 行", "同一张票写 2 行"),
        ("写入规范 3", "只写可占用的票", "—", "—", "只写步骤2中 can_submit=Y 且业务核对一致的票。", "can_submit=Y", "can_submit=N 的票也写入"),
        ("写入规范 4", "同批共用请求号", "—", "—", "同一批写入的所有票使用同一个 request_id；下一批换新号。", "整批 REQ-20261119-001", "每批都用同一个号"),
        ("写入规范 5", "空值写 NULL", "—", "—", "无值时写 SQL NULL，不写空字符串，也不写文本 'NULL'。", "NULL", "''、'NULL'"),
        ("写入规范 6", "文本不带空格", "—", "—", "所有文本字段首尾不能有空格。", "'13003983'", "' 13003983 '"),
        ("写入规范 7", "写完再调 WF-C", "—", "—", "整批写入成功后再执行步骤4。", "步骤3成功 → 步骤4", "边写边调 WF-C"),
        ("写入规范 8", "失败后重新申请", "—", "—", "回执失败后需要重新申请时，用新的 request_id 重新写入；不要修改原来的行。", "新 request_id", "改原行后重跑"),
        ("request_id", "请求批次号", "STRING", "必填", "T&E 生成，每批唯一；查回执用这个值。建议：TE-日期-序号。", "REQ-20261119-001", "NULL、空字符串"),
        ("source_system", "来源系统", "STRING", "必填", "固定填 TE（大写）。", "TE", "te、T&E"),
        ("business_type", "业务类型", "STRING", "必填", "固定填 EXPENSE_REIMBURSEMENT（待 T&E 确认）。", "EXPENSE_REIMBURSEMENT", "报销单号"),
        ("doc_id", "报销单号", "STRING", "必填", "T&E 报销单号。占用成功后，发票池用它显示占用方。", "EXP-10001", "NULL"),
        ("voucher_no", "凭证号", "STRING", "可空", "有凭证号就填，没有就写 NULL。", "NULL", "''"),
        ("invoice_no", "发票号码", "STRING", "必填", "数电票 20 位；传统票 8 位。按文本写入，保留前导 0。", "'02751561'", "2751561（丢了前导0）"),
        ("invoice_code", "发票代码", "STRING", "传统票必填", "传统票填 10 位或 12 位代码；数电票写 NULL。", "'023002200105'；数电票 NULL", "传统票写 NULL"),
        ("invoice_id", "T&E 发票行号", "STRING", "建议填写", "T&E 发票明细行号，用于把回执对回 T&E 明细。", "L01", "发票池内部 ID"),
        ("submitted_at", "提交时间", "TIMESTAMP", "必填", "写入时间。多张请求抢同一张票时，先提交的优先。", "current_timestamp()", "'2026/11/19'（文本）"),
        ("row_status", "处理状态", "STRING", "必填", "写入时固定 PENDING。之后由 WF-C 改成结果状态。", "PENDING", "SUCCESS"),
        ("result_detail", "处理结果", "STRING", "不填", "WF-C 回写，含失败原因。含义见 05 页。", "不写", "—"),
        ("processed_at", "处理时间", "TIMESTAMP", "不填", "WF-C 回写。", "不写", "—"),
        ("processed_by_run_id", "处理作业 Run ID", "STRING", "不填", "WF-C 回写，用于排查问题。", "不写", "—"),
    ])

    add_sheet(book, "05-回执结果说明", f"回执视图：{RECEIPT_VIEW}。是否成功看 row_status；失败原因看 reason_code（从 result_detail 中取出）。",
        ("字段", "值（长什么样）", "含义", "占用结果", "T&E 处理"), (20, 40, 54, 14, 46), [
        ("row_status", "SUCCESS", "占用成功。", "成功", "完成；该票已归属本报销单。"),
        ("row_status", "PENDING", "还没处理完。当前只读预演阶段会一直保持 PENDING。", "处理中", "等待 WF-C 下次运行后再查；不能当作成功。"),
        ("row_status", "CONFLICT", "这张票已被其他单据占用。", "失败", "该票不能用；重新执行步骤2查看占用方。"),
        ("row_status", "NOT_FOUND", "发票池中找不到这张票。", "失败", "核对票号、代码；发票入池后用新 request_id 重新申请。"),
        ("row_status", "NOT_ELIGIBLE", "发票不符合使用条件（作废、红冲、验真否定、税检禁止等）。", "失败", "该票不能用，提示用户换票。"),
        ("row_status", "CHECK_INCOMPLETE", "发票数据未准备好（验真未完成、数据未发布等）。", "失败（暂时）", "等数据就绪后，用新 request_id 重新申请。"),
        ("row_status", "INVALID_REQUEST", "写入的请求不符合规范。", "失败", "按 04 页修正后，用新 request_id 重新写入。"),
        ("result_detail", '{"reason_code": "ACQUIRED", "result_code": 4, "row_status": "SUCCESS", "warnings": ["TAX_CHECK_BYPASSED"]}', "成功时的样子。", "成功", "—"),
        ("result_detail", '{"reason_code": "OCCUPIED_BY_OTHER_REQUEST", "result_code": 2, "row_status": "CONFLICT"}', "冲突时的样子。", "失败", "—"),
        ("result_detail", '{"reason_code": "INVOICE_NOT_IN_POOL", "result_code": null, "row_status": "NOT_FOUND"}', "找不到发票时的样子。", "失败", "—"),
        ("result_detail", "NULL", "还没处理（row_status=PENDING）。", "处理中", "—"),
        ("reason_code", "ACQUIRED", "占用成功（row_status=SUCCESS）。", "成功", "—"),
        ("reason_code", "OCCUPIED_BY_OTHER_REQUEST", "已被其他单据占用（CONFLICT）。", "失败", "提示用户该票已被使用。"),
        ("reason_code", "CONDITIONAL_WRITE_CONFLICT", "同一时间被其他请求抢先占用（CONFLICT）。", "失败", "同上。"),
        ("reason_code", "INVOICE_NOT_IN_POOL", "发票池中没有这张票（NOT_FOUND）。", "失败", "核对票号、代码。"),
        ("reason_code", "OFFICIAL_STATUS_DENIED", "官方状态为作废、红冲、异常或红字锁定（NOT_ELIGIBLE）。", "失败", "该票不能用。"),
        ("reason_code", "REVERSED_BY_RED_INVOICE", "已被红字发票冲销（NOT_ELIGIBLE）。", "失败", "该票不能用。"),
        ("reason_code", "VERIFICATION_NEGATIVE", "验真否定（NOT_ELIGIBLE）。", "失败", "该票不能用。"),
        ("reason_code", "TAX_BLOCK", "税检禁止（NOT_ELIGIBLE）。当前跳过税检，不会出现。", "失败", "该票不能用。"),
        ("reason_code", "VERIFICATION_INCOMPLETE", "验真未完成（CHECK_INCOMPLETE）。", "失败（暂时）", "等验真完成后重新申请。"),
        ("reason_code", "OFFICIAL_STATUS_UNCONFIRMED", "严格模式下官方状态未确认（CHECK_INCOMPLETE）。当前不启用。", "失败（暂时）", "等状态确认后重新申请。"),
        ("reason_code", "TAX_CHECK_INCOMPLETE / TAX_DISPOSITION_UNKNOWN", "税检未完成 / 结论未知（CHECK_INCOMPLETE）。当前跳过税检，不会出现。", "失败（暂时）", "等税检完成后重新申请。"),
        ("reason_code", "OCCUPANCY_STATE_UNKNOWN / OCCUPANCY_STATE_INCONSISTENT / INVOICE_VERSION_UNKNOWN / INVOICE_NOT_PUBLISHED / IDENTITY_INCOMPLETE", "发票池数据异常或未就绪（CHECK_INCOMPLETE）。", "失败（暂时）", "联系发票池侧排查。"),
        ("reason_code", "TAX_POLICY_INVALID / TAX_TRACK_NOT_CONFIGURED", "发票池占用配置异常（CHECK_INCOMPLETE）。", "失败（暂时）", "联系发票池侧排查。"),
        ("reason_code", "REQUEST_FIELDS_MISSING", "request_id、source_system、business_type、doc_id、invoice_no 有空值（INVALID_REQUEST）。", "失败", "补齐后用新 request_id 重写。"),
        ("reason_code", "REQUEST_TEXT_INVALID", "文本字段首尾有空格（INVALID_REQUEST）。", "失败", "去掉空格后用新 request_id 重写。"),
        ("reason_code", "SUBMITTED_AT_INVALID", "submitted_at 不是合法时间（INVALID_REQUEST）。", "失败", "改为时间类型后重写。"),
        ("reason_code", "INVOICE_IDENTITY_INVALID", "票号不是 20 位，或传统票 8 位票号缺少 10/12 位代码（INVALID_REQUEST）。", "失败", "修正票号、代码后重写。"),
        ("reason_code", "INVOICE_MATCH_AMBIGUOUS", "一个票号匹配到多张发票（INVALID_REQUEST）。", "失败", "联系发票池侧核查。"),
        ("reason_code", "REQUEST_CONTENT_CHANGED", "已提交的请求行被修改过（INVALID_REQUEST）。", "失败", "不要修改原行；用新 request_id 重写。"),
        ("result_code", "0", "通过，无提示。", "成功", "—"),
        ("result_code", "1", "发票状态或验真否定。", "失败", "—"),
        ("result_code", "2", "占用冲突。", "失败", "—"),
        ("result_code", "3", "税检禁止。", "失败", "—"),
        ("result_code", "4", "成功但有提示（税检 WARN 或当前跳过税检）。", "成功", "看 warnings。"),
        ("result_code", "NULL", "未处理或无对应结果码（如 NOT_FOUND、CHECK_INCOMPLETE、INVALID_REQUEST）。", "以 row_status 为准", "—"),
        ("warnings", '["TAX_CHECK_BYPASSED"]', "本次占用跳过了税检。", "不影响", "仅记录。"),
        ("warnings", '["OFFICIAL_STATUS_NOT_CHECKED"]', "官方状态尚未确认，但未发现作废、红冲等问题。", "不影响", "仅记录。"),
        ("warnings", "NULL", "无提示。", "不影响", "—"),
        ("occupy_result", "占用成功 / 处理中 / 占用失败", "回执 SQL 根据 row_status 生成的中文结果。", "—", "直接给业务展示。"),
        ("request_id / doc_id / invoice_line_id / invoice_no / invoice_code", "写入时的值", "原样返回，用于对回 T&E 的报销单和发票行。", "—", "—"),
        ("processed_at", "时间或 NULL", "WF-C 处理时间；PENDING 时为 NULL。", "—", "—"),
        ("processed_by_run_id", "Run ID 或 NULL", "处理这条请求的 WF-C 运行编号。", "—", "排查问题时提供给发票池侧。"),
    ])
    return book


if __name__ == "__main__":
    build().save(OUTPUT)
    saved = load_workbook(OUTPUT)
    assert saved.sheetnames == ["01-操作说明", "02-操作明细", "03-查询结果字段", "04-写入表字段与规范", "05-回执结果说明"]
    detail = [cell.value for row in saved["02-操作明细"].iter_rows(min_row=5) for cell in row]
    assert QUERY_SQL in detail and INSERT_SQL in detail and RECEIPT_SQL in detail
    assert WF_B_JOB in detail and WF_C_JOB in detail and "Key: source\nValue: te" in detail
    fields = {row[0].value for row in saved["04-写入表字段与规范"].iter_rows(min_row=5)}
    assert {"request_id", "source_system", "business_type", "doc_id", "voucher_no", "invoice_no",
            "invoice_code", "invoice_id", "submitted_at", "row_status"} <= fields
    statuses = {row[1].value for row in saved["05-回执结果说明"].iter_rows(min_row=5) if row[0].value == "row_status"}
    assert statuses == {"SUCCESS", "PENDING", "CONFLICT", "NOT_FOUND", "NOT_ELIGIBLE", "CHECK_INCOMPLETE", "INVALID_REQUEST"}
    saved.close()
    print(f"Workbook created: {OUTPUT.name}")
