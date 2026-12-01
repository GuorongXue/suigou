from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


OUTPUT = Path(__file__).resolve().parents[1] / "02-我方产出/艺康发票池-T&E发票占用操作手册-V2.2.xlsx"
WF_B_JOB = "IIH_WFB_Daily_Process"
WF_C_JOB = "IIH_WF-C_Invoice_Occupy"

PRECHECK_SQL = """%sql
WITH input AS (
  SELECT * FROM VALUES
    ('25312000000163932879', CAST(NULL AS STRING)),
    ('13003983', '031002500111'),
    ('02751561', '023002200105')
  AS t(invoice_no, invoice_code)
)
SELECT i.invoice_no,
       CASE WHEN v.invoice_no IS NULL THEN '未匹配' ELSE '已匹配' END AS match_status,
       v.invoice_no, v.invoice_code, v.invoice_type_name, v.invoice_date,
       v.company_code, v.seller_name, v.total_amount, v.currency_code,
       v.occupy_status, v.occupy_source, v.occupy_doc_id,
       v.occupy_request_id, v.occupied_at,
       v.verify_status, v.invoice_status,
       v.usable, v.unusable_reasons,
       v.usable_te, v.unusable_reasons_te
FROM input i
LEFT JOIN cdp_dev.dws.v_invoice_precheck v
  ON v.invoice_no = i.invoice_no
 AND (
      i.invoice_no RLIKE '^[0-9]{20}$'
      OR (
          i.invoice_no RLIKE '^[0-9]{8}$'
          AND i.invoice_code RLIKE '^([0-9]{10}|[0-9]{12})$'
          AND v.invoice_code = i.invoice_code
      )
 )
ORDER BY i.invoice_no;"""

TRADITIONAL_SQL = """%sql
WITH input AS (
  SELECT * FROM VALUES
    ('13003983', '031002500111'),
    ('29334620', '065002400111'),
    ('29336337', '065002400111'),
    ('85578248', '052001600211'),
    ('02751561', '023002200105')
  AS t(invoice_no, invoice_code)
)
SELECT i.invoice_no,
       CASE WHEN v.invoice_no IS NULL THEN '未匹配' ELSE '已匹配' END AS match_status,
       v.invoice_type_name, v.invoice_code, v.invoice_date, v.company_code,
       v.seller_name, v.total_amount, v.currency_code,
       v.occupy_status, v.occupy_source, v.occupy_doc_id,
       v.occupy_request_id, v.occupied_at,
       v.verify_status, v.invoice_status, v.usable, v.unusable_reasons
FROM input i
LEFT JOIN cdp_dev.dws.v_invoice_precheck v
  ON v.invoice_no = i.invoice_no
 AND i.invoice_no RLIKE '^[0-9]{8}$'
 AND i.invoice_code RLIKE '^([0-9]{10}|[0-9]{12})$'
 AND v.invoice_code = i.invoice_code
ORDER BY i.invoice_no;"""

INSERT_SQL = """INSERT INTO cdp_dev.dws.iih_occupy_request (
  request_id, source_system, business_type, doc_id, voucher_no,
  invoice_no, invoice_code, invoice_id, submitted_at, row_status
) VALUES
  ('REQ-20261119-001', 'TE', 'EXPENSE_REIMBURSEMENT',
   'EXP-10001', NULL,
   '25312000000163932879', NULL, 'LINE-10001',
   CAST('2026-11-19 10:30:00' AS TIMESTAMP), 'PENDING'),
  ('REQ-20261119-001', 'TE', 'EXPENSE_REIMBURSEMENT',
   'EXP-10002', NULL,
   '13003983', '031002500111', 'LINE-10002',
   CAST('2026-11-19 10:30:00' AS TIMESTAMP), 'PENDING');"""

RECEIPT_SQL = """SELECT request_id, source_system, business_type, doc_id, voucher_no,
       invoice_no, invoice_code, invoice_id, submitted_at,
       row_status, result_detail, processed_at, processed_by_run_id
FROM cdp_dev.dws.v_invoice_occupy_receipt
WHERE source_system = 'TE'
  AND request_id = 'REQ-20261119-001'
ORDER BY doc_id, invoice_no, invoice_code, invoice_id;"""


def add_sheet(book, name, subtitle, headers, widths, rows, code_column=None):
    sheet = book.create_sheet(name)
    last_col = get_column_letter(len(headers))
    sheet.merge_cells(f"A1:{last_col}1")
    sheet["A1"] = name
    sheet["A1"].fill = PatternFill("solid", fgColor="16352F")
    sheet["A1"].font = Font(name="Microsoft YaHei", size=17, bold=True, color="FFFFFF")
    sheet["A1"].alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[1].height = 34
    sheet.merge_cells(f"A2:{last_col}2")
    sheet["A2"] = subtitle
    sheet["A2"].fill = PatternFill("solid", fgColor="2D594E")
    sheet["A2"].font = Font(name="Microsoft YaHei", size=10, color="FFFFFF")
    sheet["A2"].alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    sheet.row_dimensions[2].height = 32
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for index, header in enumerate(headers, 1):
        cell = sheet.cell(4, index, header)
        cell.fill = PatternFill("solid", fgColor="DCF0E7")
        cell.font = Font(name="Microsoft YaHei", size=10, bold=True, color="16352F")
        cell.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
    sheet.row_dimensions[4].height = 28
    for row_number, values in enumerate(rows, 5):
        sheet.row_dimensions[row_number].height = 46
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row_number, column, value)
            is_code = column == code_column
            cell.fill = PatternFill("solid", fgColor="EFF5F8" if is_code else ("F4F8F6" if row_number % 2 else "FFFFFF"))
            cell.font = Font(name="Consolas" if is_code else "Microsoft YaHei", size=10, bold=column == 1, color="203A36")
            cell.alignment = Alignment(vertical="top", wrap_text=True, indent=0 if is_code else 1)
            if column in (1, 2):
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

    add_sheet(book, "01-执行流程", "先看此页，按步骤完成一批发票的预查、请求和占用回执。",
        ("步骤", "T&E操作", "填写或执行", "完成标准"), (12, 34, 68, 64), [
        ("1", "确认T&E源数据同步成功", "准备本批需要占用的发票号。", "同步任务成功；数电票保留20位票号，传统票保留票号和发票代码。"),
        ("2", "添加WF-B Task", "Type=Run Job；Job=" + WF_B_JOB + "；参数 source=te。", "依赖源表同步成功；WF-B状态为SUCCESS后再预查。已有票无需刷新可跳过。"),
        ("3", "执行发票预查", "数电票和传统票按02页SQL查询视图。", "每张票的票号和代码唯一匹配1行；核对票面信息。"),
        ("4", "筛选可提交票", "筛选 match_status=已匹配、occupy_status=FREE、usable=Y。", "启用税检后还须usable_te=Y；票面不一致时不提交。FREE和Y不代表占用成功。"),
        ("5", "写入占用请求", "受控入口向iih_occupy_request每张票插入1行。", "共用本批request_id；row_status固定PENDING；保留票号和代码字符串格式。"),
        ("6", "添加WF-C Task", "Type=Run Job；Job=" + WF_C_JOB + "；Job parameters留空。", "依赖占用请求写入成功；触发一次共享占用作业，不按票号传参。"),
        ("7", "添加回执查询Task", "按source_system=TE和本批request_id查回执视图。", "逐票查看row_status；只有SUCCESS确认占用成功。"),
    ])

    add_sheet(book, "02-完整操作流程", "本页把整个链路串起来；字段含义和参数枚举看03、04、05页。",
        ("阶段", "做什么", "SQL、对象或Task配置", "执行动作"), (18, 38, 112, 64), [
        ("WF-B", "刷新发票池", "Run Job=" + WF_B_JOB + "；参数 source=te", "依赖源表同步；状态All succeeded后继续。"),
        ("预查", "批量查询数电票和传统票", PRECHECK_SQL, "数电票传invoice_code=NULL；传统票传票号+发票代码；只保留唯一匹配。"),
        ("预查", "传统票只读模板", TRADITIONAL_SQL, "只用于传统票；票号和发票代码同时匹配，保留前导零。"),
        ("判定", "筛选可提交票", "match_status=已匹配；occupy_status=FREE；usable=Y", "启用税检时再看usable_te=Y；核对票面。"),
        ("写表", "向请求表追加PENDING请求", "cdp_dev.dws.iih_occupy_request", "受控入口执行下列INSERT；同批共用request_id；禁止更新已有请求。"),
        ("写表SQL", "逐票写入", INSERT_SQL, "每张票一行；传统票填发票代码，数电票填SQL NULL。"),
        ("WF-C", "触发占用作业", "Run Job=" + WF_C_JOB + "；Job parameters留空", "依赖请求写入成功；不传source、request_id或票号。"),
        ("回执", "查询本批逐票结果", RECEIPT_SQL, "替换request_id；按invoice_id或doc_id逐行核对。"),
        ("终态", "确认占用成功", "row_status=SUCCESS", "只有SUCCESS确认占用成功；PENDING继续等待，其他终态按原因处理。"),
    ], code_column=3)

    precheck_fields = [
        ("invoice_no", "发票号码", "STRING", "数电票20位；传统票8位；与发票代码共同定位传统票。保留前导零。"),
        ("invoice_code", "发票代码", "STRING或NULL", "传统票必填，通常10位或12位；数电票为NULL。"),
        ("invoice_type_name", "票种名称", "STRING", "发票票面名称，如电子普通发票、增值税普通发票；不作为匹配规则。"),
        ("invoice_date", "开票日期", "DATE", "核对报销日期和票面，不是占用匹配键。"),
        ("company_code", "购方公司代码", "STRING", "SAP公司代码。核对报销主体。"),
        ("seller_name", "销方名称", "STRING", "核对报销票面销方。"),
        ("seller_tax_id", "销方税号", "STRING", "核对销方税号。"),
        ("buyer_name", "购方名称", "STRING", "核对购方主体名称。"),
        ("buyer_tax_id", "购方税号", "STRING", "核对购方税号和公司映射。"),
        ("total_amount", "价税合计", "DECIMAL", "核对报销金额。"),
        ("currency_code", "币种", "STRING", "核对报销币种。"),
        ("match_status", "查询匹配状态", "派生字段", "已匹配=找到池内票；未匹配=没有找到；仅展示，不是视图原字段。"),
        ("occupy_status", "占用状态", "FREE/OCCUPIED/UNKNOWN或NULL", "FREE未占用；OCCUPIED已占用；UNKNOWN或NULL状态未就绪。"),
        ("occupy_source", "占用来源", "STRING或NULL", "占用来源系统；未占用时应为空。"),
        ("occupy_doc_id", "占用业务单号", "STRING或NULL", "占用该票的业务单据号；未占用时应为空。"),
        ("occupy_request_id", "占用请求号", "STRING或NULL", "占用该票的请求批次号；未占用时应为空。"),
        ("occupied_at", "占用时间", "TIMESTAMP或NULL", "票被占用的时间；未占用时应为空。"),
        ("occupied_by", "占用归属简写", "STRING或NULL", "占用时为“来源:业务单号”；不是人员姓名。"),
        ("invoice_status", "票据综合状态", "NORMAL/ABNORMAL/UNKNOWN", "NORMAL正常；ABNORMAL作废红冲异常；UNKNOWN官方状态未确认。"),
        ("verify_status", "验真状态", "VERIFIED/NEGATIVE/PENDING/NOT_CHECKED/CONFLICT/NULL", "VERIFIED验真通过；NEGATIVE验真否定；其他为未完成或待核实。"),
        ("verify_basis", "验真依据", "STRING或NULL", "验真的依据或来源说明，不是验真状态。"),
        ("usable", "基础可用状态", "Y/N", "Y=基础门槛全部通过；N=基础门槛至少一项未通过；不含税检结论。"),
        ("unusable_reasons", "基础不可用原因", "竖线分隔字符串或空串", "空串表示无基础阻断；多个原因用竖线分隔。"),
        ("tax_status_te", "T&E税检执行状态", "COMPLETED/NOT_CHECKED/INCOMPLETE/DATA_INSUFFICIENT/ERROR/NULL", "COMPLETED已完成；其他值表示未检查、待确认、数据不足或异常。"),
        ("tax_flag_te", "T&E税检处置", "ALLOW/WARN/BLOCK/UNKNOWN/NULL", "ALLOW允许；WARN提示；BLOCK禁止；UNKNOWN或NULL结论未知。"),
        ("usable_te", "T&E含税检可用状态", "Y/N", "启用T&E税检后：Y可申请；N不可申请。当前跳过税检时以usable为主。"),
        ("unusable_reasons_te", "含税检不可用原因", "竖线分隔字符串或空串", "包含基础和T&E税检门槛；空串表示无该类阻断。"),
        ("warnings", "非阻断提示", "竖线分隔字符串或空串", "如OFFICIAL_STATUS_NOT_CHECKED；只提示，不替代usable。"),
        ("tax_results", "税检明细", "ARRAY", "逐规则执行状态、原因和处置；不作为占用最终回执。"),
    ]
    add_sheet(book, "03-预查字段字典", "字段说明来自cdp_dev.dws.v_invoice_precheck；用户按字段含义筛选，不需要理解内部计算。",
        ("字段名", "中文含义", "类型或取值", "用途和注意事项"), (30, 36, 54, 78), precheck_fields)

    request_fields = [
        ("request_id", "请求批次号", "STRING，必填", "整批票共用；重试原请求沿用原值；不得含首尾空格。"),
        ("source_system", "申请来源系统", "STRING，必填", "T&E填写TE（大写），不是WF-B参数。用于记录来源和查回执。"),
        ("business_type", "业务类型", "STRING，必填", "建议EXPENSE_REIMBURSEMENT，以最终确认值为准。"),
        ("doc_id", "业务单据号", "STRING，必填", "T&E报销单号或实际业务单号。占用成功后用于归属展示。"),
        ("voucher_no", "凭证号", "STRING或NULL，可空", "尚无凭证时传SQL NULL，不传空字符串。提交后不要自行修改。"),
        ("invoice_no", "发票号码", "STRING，必填", "数电票20位、传统票8位；保留前导零，禁止空格。"),
        ("invoice_code", "发票代码", "STRING或NULL", "传统票10位或12位必填；数电票传SQL NULL。"),
        ("invoice_id", "T&E发票行标识", "STRING或NULL，可空", "用于逐行对回回执，不是pool_invoice_id。"),
        ("submitted_at", "提交时间", "TIMESTAMP，必填", "多请求抢票按提交时间排序；重试保留原时间。"),
        ("row_status", "请求处理状态", "PENDING/SUCCESS/CONFLICT/NOT_FOUND/CHECK_INCOMPLETE/NOT_ELIGIBLE/INVALID_REQUEST", "T&E首次写入只填PENDING；终态由WF-C回写。"),
        ("result_detail", "结果详情", "JSON字符串，WF-C回写", "入口不填；处理后由WF-C写入。"),
        ("processed_at", "处理时间", "TIMESTAMP或NULL，WF-C回写", "未处理时为NULL。"),
        ("processed_by_run_id", "处理作业Run ID", "STRING或NULL，WF-C回写", "用于排障，不是业务幂等键。"),
    ]
    add_sheet(book, "04-请求表字段字典", "目标表cdp_dev.dws.iih_occupy_request；T&E每张票追加一行。",
        ("字段名", "中文含义", "类型或取值", "填写要求和注意事项"), (30, 36, 58, 78), request_fields)

    receipt_fields = [
        ("request_id", "请求批次号", "STRING", "与提交时完全一致，用于查询整批回执。"),
        ("source_system", "申请来源", "STRING", "T&E应为TE，用于按来源过滤回执。"),
        ("business_type", "业务类型", "STRING", "提交时填写的业务类型。"),
        ("doc_id", "业务单号", "STRING", "逐票核对报销单或业务单。"),
        ("voucher_no", "凭证号", "STRING或NULL", "提交时的凭证号；未生成时为NULL。"),
        ("invoice_no", "发票号码", "STRING", "逐票核对发票号码。"),
        ("invoice_code", "发票代码", "STRING或NULL", "传统票为代码，数电票为NULL。"),
        ("invoice_id", "T&E发票行号", "STRING或NULL", "用于将回执对回T&E发票明细行。"),
        ("submitted_at", "提交时间", "TIMESTAMP", "原请求提交时间。"),
        ("row_status", "逐票处理状态", "PENDING/SUCCESS/CONFLICT/NOT_FOUND/CHECK_INCOMPLETE/NOT_ELIGIBLE/INVALID_REQUEST", "权威回执状态。只有SUCCESS表示占用成功。"),
        ("result_detail", "处理结果JSON", "STRING", "包含reason_code、result_code、warnings等原始判定结果。"),
        ("processed_at", "处理时间", "TIMESTAMP或NULL", "PENDING时通常为NULL。"),
        ("processed_by_run_id", "处理作业Run ID", "STRING或NULL", "排障时定位WF-C运行记录。"),
        ("reason_code", "结果原因码", "见下方枚举", "由result_detail解析：说明为什么成功、冲突或失败。"),
        ("result_code", "结果数字码", "0/1/2/3/4/NULL", "0通过；1否定；2冲突；3税检禁止；4提示或跳过税检；NULL未就绪。"),
        ("warnings", "警告", "见下方枚举或NULL", "OFFICIAL_STATUS_NOT_CHECKED状态未确认；TAX_CHECK_BYPASSED跳过税检。警告不替代row_status。"),
    ]
    add_sheet(book, "05-回执字段字典", "回执视图cdp_dev.dws.v_invoice_occupy_receipt；逐票按source_system和request_id查询。",
        ("字段名", "中文含义", "类型或取值", "T&E使用说明"), (30, 36, 66, 78), receipt_fields)

    enum_rows = [
        ("row_status", "PENDING", "待处理，尚未得到终态。继续等待，不得判定成功。"),
        ("row_status", "SUCCESS", "占用成功。必须结合原请求逐票核对。"),
        ("row_status", "CONFLICT", "已被其他请求占用或并发抢占失败。该票未占到。"),
        ("row_status", "NOT_FOUND", "池内按票号或传统票代码查无该票。核对参数和入池状态。"),
        ("row_status", "NOT_ELIGIBLE", "官方状态、验真或税检门槛不通过。该票不可占用。"),
        ("row_status", "CHECK_INCOMPLETE", "验真、税检、数据发布或占用状态未就绪。等待后使用新request_id。"),
        ("row_status", "INVALID_REQUEST", "必填缺失、格式或请求内容非法。修正参数后使用新request_id。"),
        ("reason_code", "ACQUIRED", "正式占用成功。只在对应行row_status=SUCCESS时确认。"),
        ("reason_code", "ALREADY_OWNED", "本请求已拥有该票，幂等重放或恢复原回执。"),
        ("reason_code", "OCCUPIED_BY_OTHER_REQUEST", "该票已被其他请求占用，回执为CONFLICT。"),
        ("reason_code", "OFFICIAL_STATUS_DENIED", "官方状态作废、红冲、异常或红锁，回执为NOT_ELIGIBLE。"),
        ("reason_code", "REVERSED_BY_RED_INVOICE", "关联红票冲销该票，回执为NOT_ELIGIBLE。"),
        ("reason_code", "VERIFICATION_NEGATIVE", "验真否定，回执为NOT_ELIGIBLE。"),
        ("reason_code", "VERIFICATION_INCOMPLETE", "验真未完成，回执为CHECK_INCOMPLETE。"),
        ("reason_code", "TAX_BLOCK", "税检BLOCK禁止，回执为NOT_ELIGIBLE。"),
        ("reason_code", "TAX_CHECK_INCOMPLETE", "税检未完成，回执为CHECK_INCOMPLETE。"),
        ("reason_code", "INVOICE_NOT_IN_POOL", "池内查无票，回执为NOT_FOUND。"),
        ("reason_code", "OCCUPANCY_STATE_UNKNOWN", "占用状态未知或版本缺失，回执为CHECK_INCOMPLETE。"),
        ("result_code", "0", "启用税检且ALLOW，通过无警告。"),
        ("result_code", "1", "官方状态或验真否定。"),
        ("result_code", "2", "占用冲突。"),
        ("result_code", "3", "税检BLOCK禁止。"),
        ("result_code", "4", "税检WARN或当前策略跳过税检；需看warnings。"),
        ("warnings", "OFFICIAL_STATUS_NOT_CHECKED", "官方状态未确认，但未触发已知否定；只提示。"),
        ("warnings", "TAX_CHECK_BYPASSED", "当前WF-C策略跳过税检；不表示税检已通过。"),
    ]
    add_sheet(book, "05A-回执枚举字典", "回执状态、原因码和结果码的逐值说明。",
        ("字段名", "取值", "含义和T&E处理"), (26, 44, 86), enum_rows)

    digital_rows = [
        ("25312000000163932879", None, "电子发票（增值税专用发票）", "2025-05-28", "CN52", "赢创特种化学（上海）有限公司", 27464.42, "已匹配", "FREE", "Y", "待填写"),
        ("25447000001128183465", None, "电子发票（普通发票）", "2025-09-17", "CN10", "广州滴滴出行科技有限公司", 148.15, "已匹配", "FREE", "Y", "待填写"),
        ("26322000000018242221", None, "电子发票（普通发票）", "2026-01-02", "CN17", "无锡上青餐饮管理有限公司", 159.00, "已匹配", "FREE", "Y", "待填写"),
        ("26927901040600062457", None, "电子发票（普通发票）", "2026-06-24", "CN17", "青岛国信城市信息科技股份有限公司", 47.50, "已匹配", "FREE", "Y", "待填写"),
        ("26952000000421950721", None, "电子发票（普通发票）", "2026-02-02", "CN10", "深圳市活力天汇科技股份有限公司", 144.00, "已匹配", "FREE", "Y", "待填写"),
    ]
    add_sheet(book, "06-数电票实查", "联调回传结果；FREE和Y表示查询时可申请，不表示占用成功。",
        ("invoice_no", "invoice_code", "invoice_type_name", "invoice_date", "company_code", "seller_name", "total_amount", "match_status", "occupy_status", "usable", "是否提交"),
        (24, 16, 32, 16, 16, 42, 16, 14, 16, 12, 16), digital_rows)

    traditional_rows = [
        ("13003983", "031002500111", "增值税电子普通发票", "2026-11-18", "CN17", "上海华铁旅客服务有限公司", 30.00),
        ("29334620", "065002400111", "增值税电子普通发票", "2026-11-18", "CN10", "新疆疆新美大酒店管理有限公司乌鲁木齐第一分公司", 48.00),
        ("29336337", "065002400111", "增值税电子普通发票", "2026-11-18", "CN10", "新疆马三元餐饮投资管理有限公司第二分公司", 33.00),
        ("85578248", "052001600211", "增值税电子普通发票", "2026-11-18", "CN10", "贵阳轨道交通三号线建设运营有限公司", 7.00),
        ("02751561", "023002200105", "增值税普通发票", "2026-11-17", "CN10", "国家税务总局哈尔滨市道外区税务局代开发票十二", 2400.00),
        ("02751562", "023002200105", "增值税普通发票", "2026-11-17", "CN10", "国家税务总局哈尔滨市道外区税务局代开发票十二", 2400.00),
        ("03231731", "031002500105", "增值税普通发票", "2026-11-17", "CN10", "国家税务总局上海市浦东新区税务局第四十一税务所", 45600.00),
        ("13013659", "031002500111", "增值税电子普通发票", "2026-11-17", "CN17", "上海华铁旅客服务有限公司", 80.00),
        ("13032202", "031002500111", "增值税电子普通发票", "2026-11-14", "CN19", "上海华铁旅客服务有限公司", 60.00),
        ("13011537", "031002500111", "增值税电子普通发票", "2026-11-13", "CN10", "上海华铁旅客服务有限公司", 48.00),
    ]
    traditional_rows = [row + ("已匹配", "FREE", "Y", "待填写") for row in traditional_rows]
    add_sheet(book, "07-传统票实查", "票号和发票代码一起核对；FREE和Y不表示占用成功。",
        ("invoice_no", "invoice_code", "invoice_type_name", "invoice_date", "company_code", "seller_name", "total_amount", "match_status", "occupy_status", "usable", "是否提交"),
        (16, 18, 30, 16, 16, 44, 16, 14, 16, 12, 16), traditional_rows)

    return book


if __name__ == "__main__":
    workbook = build()
    workbook.save(OUTPUT)
    saved = load_workbook(OUTPUT)
    expected = ["01-执行流程", "02-完整操作流程", "03-预查字段字典", "04-请求表字段字典",
                "05-回执字段字典", "05A-回执枚举字典", "06-数电票实查", "07-传统票实查"]
    assert saved.sheetnames == expected
    assert saved["02-完整操作流程"].max_row == 13
    assert saved["03-预查字段字典"].max_row == 33
    assert saved["04-请求表字段字典"].max_row == 17
    assert saved["05-回执字段字典"].max_row == 20
    assert saved["05A-回执枚举字典"].max_row == 29
    assert saved["06-数电票实查"].max_row == 9
    assert saved["07-传统票实查"].max_row == 14
    saved.close()
    print(f"Workbook created: {OUTPUT.name}")
