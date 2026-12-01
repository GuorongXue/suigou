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
       v.verify_status, v.invoice_status,
       v.usable, v.unusable_reasons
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

RECEIPT_SQL = """SELECT request_id, source_system, doc_id,
       invoice_no, invoice_code, invoice_id,
       row_status,
       get_json_object(result_detail, '$.reason_code') AS reason_code,
       get_json_object(result_detail, '$.result_code') AS result_code,
       get_json_object(result_detail, '$.warnings') AS warnings,
       processed_at, processed_by_run_id, result_detail
FROM cdp_dev.dws.v_invoice_occupy_receipt
WHERE source_system = 'TE'
  AND request_id = 'REQ-20261119-001'
ORDER BY doc_id, invoice_no, invoice_code, invoice_id;"""

DIGITAL_SAMPLES = (
    ("25312000000163932879", None, "电子发票（增值税专用发票）", "2025-05-28", "CN52", "赢创特种化学（上海）有限公司", 27464.42),
    ("25447000001128183465", None, "电子发票（普通发票）", "2025-09-17", "CN10", "广州滴滴出行科技有限公司", 148.15),
    ("26322000000018242221", None, "电子发票（普通发票）", "2026-01-02", "CN17", "无锡上青餐饮管理有限公司", 159.00),
    ("26927901040600062457", None, "电子发票（普通发票）", "2026-06-24", "CN17", "青岛国信城市信息科技有限公司", 47.50),
    ("26952000000421950721", None, "电子发票（普通发票）", "2026-02-02", "CN10", "深圳市活力天汇科技股份有限公司", 144.00),
)

TRADITIONAL_SAMPLES = (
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
)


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
            cell.fill = PatternFill("solid", fgColor="EFF5F8" if column == code_column else ("F4F8F6" if row_number % 2 else "FFFFFF"))
            cell.font = Font(name="Consolas" if column == code_column else "Microsoft YaHei", size=10,
                             bold=column == 1, color="203A36")
            cell.alignment = Alignment(vertical="top", wrap_text=True, indent=0 if column == code_column else 1)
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

    add_sheet(book, "01-执行流程", "T&E Workflow 逐步执行；每一步只看完成条件，不需要理解发票池内部实现。",
        ("步骤", "在 T&E 做什么", "填写内容", "完成条件 / 下一步"), (12, 34, 64, 64), [
        ("1", "确认源数据已同步", "使用本次需要占用的 T&E 发票来源数据。", "源表同步任务成功；已生成需要查询的票号和代码。"),
        ("2", "添加 WF-B Task", "Run Job；Job 名称填写下方值；参数填 source=te。", "WF-B 状态为成功后才能继续预查。"),
        ("3", "执行发票预查", "按票号、票种和发票代码执行 02 页 SQL。", "数电票返回唯一一行；传统票按票号 + 发票代码返回唯一一行。"),
        ("4", "筛选可占用票", "看 03 页判定表，保留唯一匹配且 occupy_status=FREE、usable=Y 的票。", "票面信息核对公司、金额和销方后，筛选结果可进入请求表。"),
        ("5", "写入占用请求", "每张票一行，填写 04 页字段，row_status 固定为 PENDING。", "整批数据写入成功；记录本批 request_id。"),
        ("6", "添加 WF-C Task", "Run Job；Job 名称填写下方值；Job parameters 留空。", "请求写入 Task 成功后触发一次 WF-C。"),
        ("7", "增加回执查询 Task", "按 source_system=TE 和本批 request_id 查询回执视图。", "逐票查看 row_status；只有 SUCCESS 才是占用成功。"),
    ])

    add_sheet(book, "02-完整操作流程", "按“WF-B → 发票预查 → 写请求表 → WF-C → 查回执”顺序执行；每张票一行。",
        ("步骤", "T&E 操作", "对象 / 填写值", "执行动作与完成标准"), (16, 34, 56, 92), [
        ("1", "运行 WF-B 刷新发票池", "Run Job；Job=" + WF_B_JOB,
         "Job 参数只有 source=te（小写）。依赖源表同步 Task；Run if=All succeeded。WF-B 成功后才能预查刚同步的票。已有且无需刷新的票可直接预查。"),
        ("2", "查询数电票和传统票", "cdp_dev.dws.v_invoice_precheck", PRECHECK_SQL),
        ("说明", "传统票批量查询", "只按票号+发票代码匹配", TRADITIONAL_SQL),
        ("说明", "预查输入格式", "invoice_no / invoice_code", "数电票：invoice_no=20位纯数字字符串，invoice_code=NULL。传统票：invoice_no=8位纯数字字符串，invoice_code=10位或12位纯数字字符串。票号、代码保留前导零，禁止首尾空格、数字类型转换或空串。"),
        ("说明", "预查结果匹配状态", "match_status", "已匹配=按票号及传统票代码找到记录；未匹配=未找到；恰好1行才可继续，0行核对入池，多行禁止提交。"),
        ("说明", "预查占用状态", "occupy_status", "FREE=未占用；OCCUPIED=已占用；UNKNOWN或NULL=占用状态异常或未就绪。FREE后仍须看usable。"),
        ("说明", "预查可用状态", "usable", "Y=基础门槛通过，可进入提交判定；N=至少一项基础门槛未通过。usable不含T&E税检结论。"),
        ("说明", "预查票面状态", "invoice_status / verify_status", "invoice_status：NORMAL正常、ABNORMAL作废红冲或异常、UNKNOWN未确认。verify_status：VERIFIED已验真、NEGATIVE验真否定、PENDING/NOT_CHECKED/CONFLICT/NULL未完成或待核实。"),
        ("说明", "预查归属字段", "occupy_source / occupy_doc_id / occupy_request_id / occupied_at", "OCCUPIED时依次表示占用来源、占用业务单号、占用请求号、占用时间；FREE时应为空。occupied_by只是“来源:单据号”，不是人员姓名。"),
        ("说明", "预查票面字段", "invoice_no / invoice_code / invoice_date / company_code / seller_name / total_amount / currency_code", "票号、票代码、开票日期、购方映射公司、销方名称、价税合计、币种。T&E须核对报销单的公司、金额、销方和币种；池侧不替代业务核对。"),
        ("说明", "T&E税检状态", "tax_status_te / tax_flag_te / usable_te", "tax_status_te：COMPLETED已完成、NOT_CHECKED未检查、INCOMPLETE待确认、DATA_INSUFFICIENT数据不足、ERROR异常。tax_flag_te：ALLOW允许、WARN提示、BLOCK禁止、UNKNOWN未知。usable_te：Y可申请、N不可申请；正式启用税检后以usable_te为准。"),
        ("说明", "预查不可用原因", "unusable_reasons / unusable_reasons_te / warnings", "均为竖线分隔的原因码；空字符串表示无该类原因。unusable_reasons为基础门槛；unusable_reasons_te额外包含税检门槛；warnings为不阻断提示。"),
        ("3", "筛选可提交票", "occupy_status=FREE、usable=Y；启用税检后再满足usable_te=Y", "唯一匹配且票面核对一致才保留。FREE和Y只是当前快照允许申请，不锁票、不代表占用成功。"),
        ("4", "向请求表写一行", "cdp_dev.dws.iih_occupy_request", "受控入口逐票INSERT；每张票一行、row_status='PENDING'；禁止直接MODIFY、UPDATE或DELETE已有请求行。下方列出全部字段。"),
        ("字段", "request_id", "STRING，必填", "整批请求号。整批票共用；重试原请求沿用原值；不得有首尾空格。"),
        ("字段", "source_system", "STRING，必填", "申请来源，T&E固定TE（大写）。这是请求表字段，不是WF-B的Job参数。"),
        ("字段", "business_type", "STRING，必填", "业务类型，建议EXPENSE_REIMBURSEMENT（以最终确认值为准）。只记录业务场景，不是税检轨道参数。"),
        ("字段", "doc_id", "STRING，必填", "T&E报销单号或实际业务单号。占用成功后用于展示该票归属的业务单据。"),
        ("字段", "voucher_no", "STRING，可空", "财务凭证号；尚未生成时传SQL NULL，不要传空字符串。"),
        ("字段", "invoice_no", "STRING，必填", "发票号码。数电票20位、传统票8位；字符串且保留前导零，不带空格。"),
        ("字段", "invoice_code", "STRING，传统票必填", "传统票10位或12位纯数字代码；数电票传SQL NULL。传统票必须票号和代码一起匹配。"),
        ("字段", "invoice_id", "STRING，可空", "T&E发票明细行号，用于逐行对回；不是发票池内部pool_invoice_id。"),
        ("字段", "submitted_at", "TIMESTAMP，必填", "提交时间；多请求抢票按提交时间裁决。北京时区时间格式YYYY-MM-DD HH:mm:ss；重试保留原值。"),
        ("字段", "row_status", "STRING，固定PENDING", "首次写入固定PENDING。WF-C回写SUCCESS/CONFLICT/NOT_FOUND/CHECK_INCOMPLETE/NOT_ELIGIBLE/INVALID_REQUEST；T&E不得自行写终态。"),
        ("字段", "result_detail", "STRING，WF-C回写", "处理结果JSON，不含敏感值；T&E入口不填。进入回执视图后可取reason_code、result_code和warnings。"),
        ("字段", "processed_at", "TIMESTAMP，WF-C回写", "WF-C完成该行判定的时间；未处理时为NULL。"),
        ("字段", "processed_by_run_id", "STRING，WF-C回写", "处理该请求行的Databricks Job Run ID，用于排障，不是业务幂等键。"),
        ("写入示例", "占用请求INSERT", "每张票一行", INSERT_SQL),
        ("5", "运行 WF-C", "Run Job；Job=" + WF_C_JOB,
         "请求写入Task成功后触发一次WF-C。Job parameters留空，不传source、request_id或票号；WF-C扫描启动时的共享PENDING队列。"),
        ("6", "查询逐票回执", "cdp_dev.dws.v_invoice_occupy_receipt", RECEIPT_SQL),
        ("回执字段", "request_id / source_system / business_type / doc_id / voucher_no", "回显提交值", "本批请求号、申请来源、业务类型、报销单号、凭证号；用它们核对提交批次。"),
        ("回执字段", "invoice_no / invoice_code / invoice_id", "回显票面与业务行", "发票号码、传统票代码、T&E发票行号；逐票对回申请明细。"),
        ("回执字段", "submitted_at", "回显提交时间", "原请求提交时间；重试和冲突排序依据。"),
        ("回执字段", "row_status", "PENDING/SUCCESS/CONFLICT/NOT_FOUND/CHECK_INCOMPLETE/NOT_ELIGIBLE/INVALID_REQUEST", "PENDING待处理；SUCCESS占用成功；CONFLICT冲突；NOT_FOUND池内查无；CHECK_INCOMPLETE数据未就绪；NOT_ELIGIBLE票据不合格；INVALID_REQUEST请求参数或内容非法。"),
        ("回执字段", "result_detail", "JSON字符串", "包含reason_code、result_code和warnings等判定结果；T&E不直接修改。"),
        ("回执字段", "processed_at / processed_by_run_id", "处理时间 / Job Run ID", "处理完成时间和执行作业标识；PENDING时通常为空。"),
        ("回执枚举", "reason_code", "稳定原因码", "INVOICE_NOT_IN_POOL查无票；OCCUPIED_BY_OTHER_REQUEST已被占；OFFICIAL_STATUS_DENIED官方状态否定；REVERSED_BY_RED_INVOICE红票冲销；VERIFICATION_NEGATIVE验真否定；TAX_BLOCK税检禁止；VERIFICATION_INCOMPLETE验真未完成；TAX_CHECK_INCOMPLETE税检未完成；ALREADY_OWNED幂等重放原占用。"),
        ("回执枚举", "result_code", "0/1/2/3/4/NULL", "0通过；1状态或验真否定；2占用冲突；3税检BLOCK；4税检WARN或当前策略跳过税检；NULL未到终态或未就绪。只有row_status=SUCCESS且可核对Job运行才确认占用成功。"),
        ("回执枚举", "warnings", "OFFICIAL_STATUS_NOT_CHECKED / TAX_CHECK_BYPASSED / JSON数组文本", "前者官方状态未确认但未触发已知否定；后者当前策略跳过税检。warnings只提示，不替代row_status和reason_code。"),
    ], code_column=3)

    add_sheet(book, "03-预查判定", "必须同时满足下面的结果；否则不要写占用请求。",
        ("字段 / 条件", "允许提交的值", "含义", "不允许提交时的处理"), (34, 28, 52, 58), [
        ("匹配行数", "恰好 1 行", "票号（传统票再加发票代码）已唯一找到一张票。", "0 行：核对票号或等待入池；多行：核对票号和代码，禁止提交。"),
        ("match_status", "已匹配", "池内查到该票。", "未匹配时不得占用。"),
        ("occupy_status", "FREE", "当前没有被占用。", "OCCUPIED：不可再次申请；到回执或归属字段核对原占用。"),
        ("usable", "Y", "基础可用门槛全部通过。", "N：读取 unusable_reasons，不提交。"),
        ("verify_status", "VERIFIED", "验真通过。", "非 VERIFIED：等待验真或核对票面，不提交。"),
        ("invoice_status", "NORMAL", "票据状态正常。", "ABNORMAL 或 UNKNOWN：按 unusable_reasons 和票池规则处理，不提交。"),
        ("invoice_no", "原样保留前导零", "发票号码是字符串。", "不要去零、不要转数字、不要首尾带空格。"),
        ("invoice_code", "传统票为 10 或 12 位；数电票为 NULL", "传统票和票号一起定位；数电票不使用代码。", "传统票缺代码时不得提交；不要传空串或文本 'NULL'。"),
        ("票面核对", "公司、金额、销方与报销单一致", "预查只负责池内状态，不能替代业务核对。", "不一致时不得占用。"),
        ("usable_te", "启用税检后看 Y", "基础门槛和 T&E 税检都通过。", "当前跳过税检时只看 usable；正式启用后以 usable_te 为准。"),
    ])

    add_sheet(book, "04-请求表填写", "目标表：cdp_dev.dws.iih_occupy_request；每张票插入一行 PENDING。",
        ("字段", "填写值", "必填要求", "常见错误"), (24, 38, 48, 60), [
        ("request_id", "整批唯一号，例如 REQ-20261119-001", "整批内所有票共用；重试原请求保留原值。", "使用空值或每张票各自编号。"),
        ("source_system", "TE", "固定填写大写 TE。", "不要使用 te 小写；该字段不是 WF-B Job 参数。"),
        ("business_type", "EXPENSE_REIMBURSEMENT", "固定填写建议值；以 T&E 最终确认值为准。", "不要填写报销单号。"),
        ("doc_id", "T&E 报销单号", "必填；占用成功后显示该票属于哪张业务单。", "不要填空、不要填工作流名。"),
        ("voucher_no", "无凭证号时填 NULL", "可空；不要填空字符串。", "凭证号尚未生成时不要猜值。"),
        ("invoice_no", "发票号码字符串", "数电票 20 位；传统票 8 位；保留前导零。", "不要去零、不要转数字、不要带空格。"),
        ("invoice_code", "传统票 10 或 12 位；数电票填 NULL", "传统票必填且和票号一起匹配。", "不要传空串或字符串 'NULL'。"),
        ("invoice_id", "T&E 发票明细行号", "可空；填写后便于逐行核对回执。", "不要填池内技术主键。"),
        ("submitted_at", "北京时间 YYYY-MM-DD HH:mm:ss", "必填时间戳。重试原请求保留原提交时间。", "不要传文本而不转 TIMESTAMP。"),
        ("row_status", "PENDING", "第一次写入固定值。终态由 WF-C 回写。", "T&E 不要在入口写 SUCCESS 或 CONFLICT。"),
    ])

    add_sheet(book, "04A-写入SQL示例", "每张票一行；数电票代码传 NULL，传统票代码和票号一起写。",
        ("用途", "可复制 SQL", "填写说明"), (24, 120, 54), [
        ("批量追加 PENDING 请求", INSERT_SQL, "整批共用 request_id、source_system、business_type；submitted_at 可统一填写本批提交时间。"),
    ], code_column=2)

    add_sheet(book, "05-WF-C和回执", "WF-C Task 不传参数；回执逐票查询。只有 SUCCESS 表示占用成功。",
        ("对象", "配置 / 字段", "含义或操作", "判定结果"), (24, 40, 68, 50), [
        ("WF-C Task", "Job 名称", WF_C_JOB, "请求写入成功后触发；Job parameters 留空。"),
        ("WF-C Task", "依赖", "Depends on：占用请求写入成功的 Task", "Run if：按 T&E Workflow 要求使用 All succeeded 或 All done。"),
        ("回执查询", "可复制 SQL", RECEIPT_SQL, "替换 request_id 后逐票查询。"),
        ("PENDING", "等待状态", "尚未处理或尚未得到终态。", "不算成功；继续等待，必要时把 Run ID 和请求号交给运维。"),
        ("SUCCESS", "占用成功", "该请求行已确认占用。", "可以确认占用成功；跳过税检模式可能 result_code=4。"),
        ("CONFLICT", "占用冲突", "票已被其他请求占用，或并发抢占失败。", "不算成功；重新预查，查看原占用归属。"),
        ("NOT_FOUND", "池内未找到", "票号或传统票代码未匹配到池内记录。", "核对票号、代码和入池状态。"),
        ("NOT_ELIGIBLE", "票据不合格", "官方状态、验真或税检等门槛不通过。", "不允许占用；按 reason_code 提示。"),
        ("CHECK_INCOMPLETE", "数据未就绪", "验真、税检、发布或占用状态未就绪。", "等待就绪；新申请使用新 request_id。"),
        ("INVALID_REQUEST", "请求参数错误", "必填缺失、格式错误或请求内容被篡改。", "修正参数后使用新 request_id，不更新原请求行。"),
        ("ACQUIRE", "预演判定", "只读预演允许占用，不回写票或回执。", "不算正式占用成功。"),
    ], code_column=3)

    digital_headers = ("invoice_no", "invoice_code", "invoice_type_name", "invoice_date", "company_code", "seller_name", "total_amount", "match_status", "occupy_status", "usable", "是否提交")
    digital_rows = [(number, code, kind, date, company, seller, amount, "已匹配", "FREE", "Y", "待填写")
                    for number, code, kind, date, company, seller, amount in DIGITAL_SAMPLES]
    add_sheet(book, "06-数电票实查", "联调回传结果；FREE 和 Y 表示查询时可申请，不表示占用成功。",
        digital_headers, (24, 16, 32, 16, 16, 42, 16, 14, 16, 12, 16), digital_rows)

    traditional_headers = ("invoice_no", "invoice_code", "invoice_type_name", "invoice_date", "company_code", "seller_name", "total_amount", "match_status", "occupy_status", "usable", "是否提交")
    traditional_rows = [(number, code, kind, date, company, seller, amount, "已匹配", "FREE", "Y", "待填写")
                        for number, code, kind, date, company, seller, amount in TRADITIONAL_SAMPLES]
    add_sheet(book, "07-传统票实查", "联调回传结果；票号和发票代码必须一起核对。",
        traditional_headers, (16, 18, 30, 16, 16, 44, 16, 14, 16, 12, 16), traditional_rows)

    return book


if __name__ == "__main__":
    workbook = build()
    workbook.save(OUTPUT)

    saved = load_workbook(OUTPUT)
    expected = ["01-执行流程", "02-查询与WF配置", "03-预查判定", "04-请求表填写",
                "04A-写入SQL示例", "05-WF-C和回执", "06-数电票实查", "07-传统票实查"]
    assert saved.sheetnames == expected
    sheet02 = saved["02-查询与WF配置"]
    sheet02_values = [cell.value for row in sheet02.iter_rows() for cell in row]
    assert PRECHECK_SQL in sheet02_values
    assert TRADITIONAL_SQL in sheet02_values
    assert INSERT_SQL in sheet02_values
    assert RECEIPT_SQL in sheet02_values
    assert any("source=te" in str(value) for value in sheet02_values)
    assert all(field in sheet02_values for field in (
        "request_id", "source_system", "business_type", "doc_id", "voucher_no",
        "invoice_no", "invoice_code", "invoice_id", "submitted_at", "row_status",
        "result_detail", "processed_at", "processed_by_run_id"))
    assert saved["04A-写入SQL示例"]["B5"].value == INSERT_SQL
    assert any(RECEIPT_SQL == cell.value for row in saved["05-WF-C和回执"].iter_rows() for cell in row)
    assert saved["06-数电票实查"].max_row == 9
    assert saved["07-传统票实查"].max_row == 14
    for row in range(5, saved["06-数电票实查"].max_row + 1):
        saved["06-数电票实查"].cell(row, 1).number_format = "@"
    for row in range(5, saved["07-传统票实查"].max_row + 1):
        saved["07-传统票实查"].cell(row, 1).number_format = "@"
        saved["07-传统票实查"].cell(row, 2).number_format = "@"
    saved.save(OUTPUT)
    saved.close()
    print(f"Workbook created: {OUTPUT.name}")
