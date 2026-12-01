from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation


OUTPUT = Path(__file__).resolve().parents[1] / "02-我方产出/艺康发票池-TE查询与占用联调说明-V1.6.xlsx"
WF_B_JOB = "IIH_WFB_Daily_Process"
JOB_NAME = "IIH_WF-C_Invoice_Occupy"

PRECHECK = """SELECT invoice_no, invoice_code, invoice_date, company_code,
       seller_name, total_amount, currency_code,
       invoice_status, verify_status,
       occupy_status, occupied_by, occupy_source, occupy_doc_id, occupy_request_id, occupied_at,
       usable, unusable_reasons, warnings,
       tax_status_te, tax_flag_te, usable_te, unusable_reasons_te
FROM cdp_dev.dws.v_invoice_precheck
WHERE invoice_no = :invoice_no
  AND (:invoice_no RLIKE '^[0-9]{20}$'
       OR (:invoice_no RLIKE '^[0-9]{8}$'
           AND :invoice_code RLIKE '^([0-9]{10}|[0-9]{12})$'
           AND invoice_code = :invoice_code));"""
INSERT = """INSERT INTO cdp_dev.dws.iih_occupy_request (
    request_id, source_system, business_type, doc_id, voucher_no,
    invoice_no, invoice_code, invoice_id, submitted_at, row_status
) VALUES (
    :request_id, :source_system, :business_type, :doc_id, :voucher_no,
    :invoice_no, :invoice_code, :invoice_id, CAST(:submitted_at AS TIMESTAMP), 'PENDING'
);"""
RECEIPT = """SELECT request_id, source_system, doc_id, invoice_no, invoice_code, invoice_id,
       row_status, get_json_object(result_detail, '$.reason_code') AS reason_code,
       get_json_object(result_detail, '$.result_code') AS result_code,
       get_json_object(result_detail, '$.warnings') AS warnings,
       processed_at, processed_by_run_id, result_detail
FROM cdp_dev.dws.v_invoice_occupy_receipt
WHERE source_system = :source_system AND request_id = :request_id
ORDER BY doc_id, invoice_no, invoice_code, invoice_id;"""

DIGITAL_SAMPLES = (
        ("25312000000163932879", "电子发票（增值税专用发票）", "2025-05-28", "CN52", "赢创特种化学（上海）有限公司", 27464.42),
        ("25447000001128183465", "电子发票（普通发票）", "2025-09-17", "CN10", "广州滴滴出行科技有限公司", 148.15),
        ("26322000000018242221", "电子发票（普通发票）", "2026-01-02", "CN17", "无锡上青餐饮管理有限公司", 159.00),
        ("26927901040600062457", "电子发票（普通发票）", "2026-06-24", "CN17", "青岛国信城市信息科技股份有限公司", 47.50),
        ("26952000000421950721", "电子发票（普通发票）", "2026-02-02", "CN10", "深圳市活力天汇科技股份有限公司", 144.00),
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
TRADITIONAL_COLUMNS = ("invoice_no", "invoice_code", "invoice_type_name", "invoice_date", "company_code", "seller_name",
        "total_amount", "occupy_status", "occupy_source", "occupy_doc_id", "usable", "unusable_reasons")
RESULT_COLUMNS = ("invoice_no", "match_status", "invoice_type_name", "invoice_code", "invoice_date", "company_code",
        "seller_name", "total_amount", "currency_code", "occupy_status", "occupy_source", "occupy_doc_id",
        "occupy_request_id", "occupied_at", "verify_status", "invoice_status", "usable", "unusable_reasons")
SAMPLE_VALUES = ",\n".join(f"    ('{sample[0]}', {'NULL' if index else 'CAST(NULL AS STRING)'})"
        for index, sample in enumerate(DIGITAL_SAMPLES))
BATCH_PRECHECK = f"""%sql
WITH input AS (
    SELECT * FROM VALUES
{SAMPLE_VALUES}
    AS t(invoice_no, invoice_code)
)
SELECT i.invoice_no,
             CASE WHEN v.invoice_no IS NULL THEN '未匹配' ELSE '已匹配' END AS match_status,
             v.invoice_type_name, v.invoice_code, v.invoice_date, v.company_code,
             v.seller_name, v.total_amount, v.currency_code,
             v.occupy_status, v.occupy_source, v.occupy_doc_id, v.occupy_request_id, v.occupied_at,
             v.verify_status, v.invoice_status, v.usable, v.unusable_reasons
FROM input i
LEFT JOIN cdp_dev.dws.v_invoice_precheck v
    ON v.invoice_no = i.invoice_no
 AND (i.invoice_no RLIKE '^[0-9]{{20}}$'
            OR (i.invoice_no RLIKE '^[0-9]{{8}}$'
                    AND i.invoice_code RLIKE '^([0-9]{{10}}|[0-9]{{12}})$'
                    AND v.invoice_code = i.invoice_code))
ORDER BY i.invoice_no;"""
TRADITIONAL_SAMPLE_QUERY = """%sql
WITH candidates AS (
    SELECT invoice_no, invoice_code, invoice_type_name, invoice_date,
                 company_code, seller_name, total_amount, occupy_status,
                 occupy_source, occupy_doc_id, usable, unusable_reasons,
                 COUNT(*) OVER (PARTITION BY invoice_no, invoice_code) AS match_count
    FROM cdp_dev.dws.v_invoice_precheck
    WHERE invoice_no RLIKE '^[0-9]{8}$'
        AND invoice_code RLIKE '^([0-9]{10}|[0-9]{12})$'
)
SELECT invoice_no, invoice_code, invoice_type_name, invoice_date,
             company_code, seller_name, total_amount, occupy_status,
             occupy_source, occupy_doc_id, usable, unusable_reasons
FROM candidates
WHERE match_count = 1
ORDER BY invoice_date DESC NULLS LAST, invoice_no, invoice_code
LIMIT 10;"""


def add_sheet(book, name, subtitle, headers, widths, rows, heights, code_column=None):
    sheet = book.create_sheet(name)
    last_column = get_column_letter(len(headers))
    for row_number, text, fill, size in ((1, name, "16352F", 17), (2, subtitle, "2D594E", 11)):
        sheet.merge_cells(f"A{row_number}:{last_column}{row_number}")
        cell = sheet.cell(row_number, 1, text)
        cell.fill = PatternFill("solid", fgColor=fill)
        cell.font = Font(name="Microsoft YaHei", size=size, bold=row_number == 1, color="FFFFFF")
        cell.alignment = Alignment(vertical="center", wrap_text=True, indent=1)
        sheet.row_dimensions[row_number].height = 32
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for index, title in enumerate(headers, 1):
        cell = sheet.cell(4, index, title)
        cell.fill = PatternFill("solid", fgColor="DCF0E7")
        cell.font = Font(name="Microsoft YaHei", bold=True, color="16352F")
        cell.alignment = Alignment(vertical="center", indent=1)
    sheet.row_dimensions[4].height = 25
    if len(rows) != len(heights):
        raise ValueError(f"{name}: row heights do not match rows")
    for row_number, (values, height) in enumerate(zip(rows, heights), 5):
        sheet.row_dimensions[row_number].height = height
        for column, value in enumerate(values, 1):
            cell = sheet.cell(row_number, column, value)
            is_code = column == code_column
            cell.fill = PatternFill("solid", fgColor="EFF5F8" if is_code else ("F4F8F6" if row_number % 2 else "FFFFFF"))
            cell.font = Font(name="Consolas" if is_code else "Microsoft YaHei", size=10,
                bold=column == 1, color="203A36")
            cell.alignment = Alignment(vertical="top", wrap_text=True, indent=0 if is_code else 1)
            if is_code:
                cell.number_format = "@"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "B5"
    sheet.auto_filter.ref = f"A4:{last_column}{sheet.max_row}"
    sheet.print_title_rows = "1:4"
    sheet.print_options.horizontalCentered = True
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    return sheet


def build():
    book = Workbook()
    book.remove(book.active)
    add_sheet(book, "01-对接流程", "开发环境 cdp_dev｜先看 06 页的参数与 Workflow 编排，再按 08 页两票示例操作。当前为只读预演。",
        ("步骤", "执行方", "操作", "完成标准与边界"), (22, 18, 60, 66), [
        ("1. 同步数据并刷新发票池", "T&E", f"如本次要使用刚同步的 T&E 数据，等源表同步成功后，按 06 页在 T&E Workflow 加 Run Job 任务调用 {WF_B_JOB}。", "传 source=te；等 WF-B 成功后再预查。已有且无需刷新的池内票可直接查，不要求每笔占用重跑 WF-B。"),
        ("2. 发票预查与可占判定", "T&E", "单票参数绑定见 02 页；手工批量查票看 09 页，真实结果看 10、11 页。当前跳过税检看 usable='Y'，启用 T&E 税检后看 usable_te='Y'。", "未匹配先核对输入；同一输入多条匹配先核对，不提交；唯一匹配且可用只是当前可以申请，不锁票，最终以逐票回执为准。"),
        ("3. 追加占用请求", "T&E / 受控入口", "对预查判定可申请的发票，按 03 页字段要求经受控入口追加写入请求表，每张票一行，row_status 固定填 'PENDING'。", "02 页 INSERT 仅供受控入口或获批联调账号执行；禁止首尾带空格，禁止修改已提交请求行，禁止批量拿真实业务票试跑。"),
        ("4. 触发占用 Workflow", "T&E", f"整批请求写入成功后，按 06 页配置 Run Job 任务调用 {JOB_NAME}；手工联调可在同一 Job 点 Run now。", "不传 Job 参数；request_id 只写请求表和用于查回执。Job 扫描启动时的 PENDING，请求在启动后入队则留给下一轮。"),
        ("5. 查询回执确认终态", "T&E", "按提交时的 source_system + request_id 执行 02 页回执 SQL，逐票核对结果。写入模式下，Job 成功或失败都要查回执。", "只有对应请求行的 row_status='SUCCESS' 才确认本次占用成功。同批可以部分成功；未返回的明细不能当作成功。"),
        ("当前阶段：只读预演", "发票池 / T&E", "用确认的联调票走通“预查 → 追加 PENDING 请求 → 触发共享 Job”。运维看日志中的 write=False、counts 和 pending_errors。", "counts 是共享队列的汇总，不是逐票回执。ACQUIRE 表示预演允许，不占票、不回写，回执仍为 PENDING。切正式前由发票池侧核对并处理遗留测试请求。"),
        ("受控写入模式验收", "发票池 / T&E", "受控入口、共享串行排队、历史已占清单对齐及税检策略确认后开写入，按 07 页逐项验收成功、冲突、查无票、幂等重试。", "本阶段不提供释放接口（占错需人工审计处理）。真实写入验收必须使用双方确认的专用联调票或隔离表。"),
    ], [52, 56, 56, 54, 54, 62, 56])

    add_sheet(book, "02-SQL模板", "Databricks SQL 命名绑定参数 | :name 由客户端绑定；可空参数必须传 SQL NULL，禁止传字符串 'NULL' 或空串",
        ("操作", "传参规则与调用说明", "SQL 模板"), (22, 60, 102), [
        ("1. 统一发票预查",
         "数电票与传统票共用本条 SQL，均须绑定两个命名参数：\n"
         "• 数电票示例：:invoice_no = '24312000000012345678'（20位字符串），:invoice_code = NULL\n"
         "• 传统票示例：:invoice_no = '01234567'（8位字符串，保留前导0），:invoice_code = '031002100111'（10或12位字符串）\n"
         "匹配依据：20 位数电票号单独定位；8 位传统票号可能在不同发票代码下重复，必须用票号和代码一起定位，避免查错或占错票。\n"
         "返回结果逐字段含义及“能不能占用”的完整判断规则见 04 页。",
         PRECHECK),
        ("2. 写入占用请求",
         "预查通过后由受控入口执行，每张票插入一行（同一批多张票可共用同一个 :request_id）：\n"
         "• 数电票与传统票可以同批提交，共用同一请求表、同一个占用 Job；WF-C 仅在定位发票时按票号形态采用不同匹配条件。\n"
         "• 必填字符串：:request_id, :source_system, :business_type, :doc_id, :invoice_no（均不得含首尾空格）\n"
         "• 条件必填/可空：传统票必填 :invoice_code（数电票传 NULL）；无凭证号/行号时 :voucher_no, :invoice_id 传 NULL\n"
         "• 时间：:submitted_at 传北京时间字符串（如 '2026-11-18 10:30:00'）；重试原请求必须原样保留全部 9 个参数值。",
         INSERT),
        ("3. 查询占用回执",
         "Job 运行完成后由 T&E 执行，绑定与写入时完全一致的 :source_system 和 :request_id：\n"
         "• 返回每条请求的当前状态（含 PENDING）；已处理行可读取 reason_code、result_code、warnings\n"
         "• 批次内用 doc_id + invoice_no + invoice_code（或业务行号 invoice_id）对回报销单明细；状态与原因码字典见 05 页。",
         RECEIPT),
    ], [195, 165, 165], code_column=3)

    add_sheet(book, "03-请求表字段", "写入目标：cdp_dev.dws.iih_occupy_request | 逐票追加，严禁 UPDATE/DELETE 已有请求行",
        ("字段名", "类型", "填写方与必填要求", "格式约束与业务规则"), (24, 15, 24, 96), [
        ("request_id", "STRING", "业务必填", "业务请求批次号（同一张报销单的多张发票可共用同一 request_id）。新申请用新号；网络超时重试原申请须沿用原号。不得含首尾空格。"),
        ("source_system", "STRING", "业务必填", "申请来源系统编码，T&E 建议固定填 TE，待确认。用于记录占用来源和查回执；不是 WF-B 的 source=te 参数。"),
        ("business_type", "STRING", "业务必填", "申请业务类型，T&E 报销建议固定填 EXPENSE_REIMBURSEMENT，待确认。只记录业务场景，不决定税检轨道。"),
        ("doc_id", "STRING", "业务必填", "业务单据号（如 T&E 报销单号）。占用成功后写入发票汇总表 occupy_doc_id，用于展示该票被哪张单据占用。"),
        ("voucher_no", "STRING", "业务可空（无则传 NULL）", "财务凭证号。提交占用时若尚未生成凭证传 SQL NULL；注意提交后不可直接改表补填（会破坏请求指纹触发 REQUEST_CONTENT_CHANGED）。"),
        ("invoice_no", "STRING", "业务必填", "发票号码：数电票为 20 位纯数字，传统票为 8 位纯数字。必须按字符串传递以保留前导零，首尾不得有空格，否则报 INVOICE_IDENTITY_INVALID 或 REQUEST_TEXT_INVALID。"),
        ("invoice_code", "STRING", "传统票必填 / 数电票可空", "8 位传统票号可能在不同发票代码下重复，必须传 10 位或 12 位纯数字代码，与票号一起定位。20 位数电票按票号定位，无代码传 SQL NULL（不要传空串或 'NULL' 文本）。"),
        ("invoice_id", "STRING", "业务可空（无则传 NULL）", "T&E 业务系统自身的发票明细行号，用于把回执精确对回业务行；参与幂等事件键。切勿填入发票池内部技术主键 pool_invoice_id。"),
        ("submitted_at", "TIMESTAMP", "业务必填", "请求提交时间戳（建议北京时间 YYYY-MM-DD HH:mm:ss）。WF-C 遇多笔请求抢同一张票时按 submitted_at 先到先得排序；重试原请求必须保留原时间戳。"),
        ("row_status", "STRING", "写入固定填 'PENDING'", "INSERT 模板已写死为 'PENDING'（待处理）。后续仅由 WF-C 更新为终态（见 05 页），业务端严禁写入其他状态。"),
        ("result_detail", "STRING", "入口不填（WF-C 回写）", "WF-C 处理后回写的 JSON 字符串，包含 row_status、reason_code、result_code、warnings。INSERT 时不出现在列清单中，默认 NULL。"),
        ("processed_at", "TIMESTAMP", "入口不填（WF-C 回写）", "WF-C 完成该条请求判定的时间（只读预演模式不回写，保持 NULL）。"),
        ("processed_by_run_id", "STRING", "入口不填（WF-C 回写）", "处理该条请求的 Databricks Job Run ID，用于联调排障追溯运行日志。"),
    ], [42] * 13)

    add_sheet(book, "04-预查字段与可占判定", "02 页预查 SQL 返回的全部 22 个字段、所有状态取值，以及“什么状态能占用 / 不能占用”的精确判定表",
        ("字段名 / 判定维度", "返回取值 / 状态", "字段与状态含义", "当前能否占用（跳过税检）", "启用T&E税检能否占用", "T&E 系统判断逻辑与处理动作"),
        (26, 26, 46, 22, 22, 58), [
        ("【一、总判定规则】查询返回行数", "0 行", "池内按该票号（及代码）未查到发票记录；不等于假票，可能是尚未采集入池或参数传错。", "不可占（查无此票）", "不可占（查无此票）", "先核对 20 位票号或 8 位票号+10/12 位代码及前导零；无误则联系发票池侧走补采/回查，不要直接当成功入账。"),
        ("【一、总判定规则】查询返回行数", "> 1 行", "异常情况：同一票号（及代码）命中多条池内汇总记录。", "禁止占用", "禁止占用", "严禁挑第一行提交（WF-C 也会拦截报 INVOICE_MATCH_AMBIGUOUS）；记录票号通知发票池侧排查重票。"),
        ("【一、总判定规则】usable（当前主开关）", "'Y'", "唯一命中 1 行，且不含税检的 10 项基础门槛全部通过（未占用+已发布+身份完整+非异常坏票+无红票冲销+已验真通过）。", "可以申请占用", "需再看 usable_te", "当前联调 WF-C 配置 skip_tax_check=True，T&E 代码只需判断：返回 1 行 且 usable == 'Y' 即可提交占用请求！注意预查不锁票。"),
        ("【一、总判定规则】usable（当前主开关）", "'N'", "至少有一项基础门槛未通过（已被占、未验真、验真失败、作废/红冲等），具体原因已拼在 unusable_reasons。", "不可占用", "不可占用", "禁止发起占用；读取 unusable_reasons（按 '|' 拆分，对照 05 页原因码字典）直接向报销人展示具体拦截原因。"),
        ("【一、总判定规则】usable_te（含税检开关）", "'Y'", "基础门槛全部通过（usable='Y'），且 T&E 税检已完成（tax_status_te='COMPLETED'）且结论为允许或警示（tax_flag_te IN ('ALLOW','WARN')）。", "可以申请占用", "可以申请占用", "后续正式启用 T&E 税检门禁后，T&E 改为判断 usable_te == 'Y' 才提交占用；若 tax_flag_te='WARN' 前端按规则展示税检提示。"),
        ("【一、总判定规则】usable_te（含税检开关）", "'N'", "基础门槛未过，或 T&E 税检未完成 / 结论为 BLOCK / 结论未知，具体原因拼在 unusable_reasons_te。", "若 usable='Y' 当前仍可占", "不可占用", "当前跳过税检期：若 usable='Y' 而 usable_te='N'，说明仅税检未过/未完，当前 WF-C 仍允许占票（回执码4+TAX_CHECK_BYPASSED）；启用税检后禁止占票。"),
        ("occupy_status（核心占用状态）", "'FREE'", "当前空闲未被任何单据占用。注意：FREE 只代表没被占，不代表验真/票面合格，能否占仍须同时满足 usable='Y'。", "看 usable（Y可占/N不可）", "看 usable_te（Y可占/N不可）", "若 occupy_status='FREE' 且 usable='Y'，可提交占用；若 FREE 但 usable='N'，说明票未验真或状态异常，不能占。"),
        ("occupy_status（核心占用状态）", "'OCCUPIED'", "池内显示已占用；usable 和 usable_te 为 'N'。预查归属不等于本次请求的成功回执。", "不可再次申请", "不可再次申请", "归属为他方时提示冲突；归属与本请求一致时查原请求回执，只有对应行 SUCCESS 才确认成功。回执仍为 PENDING 时不要另提新请求。"),
        ("occupy_status（核心占用状态）", "'UNKNOWN' 或 NULL", "占用状态未知或占用版本号缺失（unusable_reasons 含 OCCUPANCY_STATE_UNKNOWN）。", "不可占用", "不可占用", "数据未就绪保护态，禁止占用，联系发票池运维核查汇总表初始化状态。"),
        ("occupied_by", "如 'TE:EXP20261118001' 或 NULL", "占用归属简写：occupy_status='OCCUPIED' 时为 '来源系统:业务单据号'；未占用时为 NULL。", "非空即已被占（不可占）", "非空即已被占（不可占）", "供前端提示“该发票已被【来源:单据号】占用”，无需业务自行拼接。"),
        ("occupy_source / occupy_doc_id / occupy_request_id / occupied_at", "占用方系统 / 单据号 / 请求号 / 占用时间", "4 个独立归属明细列：仅在 occupy_status='OCCUPIED' 时有值，FREE 时必须全为 NULL（若 FREE 却残留非空会触发 OCCUPANCY_STATE_INCONSISTENT 阻断）。", "非空代表已占或异常", "非空代表已占或异常", "用于展示占用归属或定位原请求；不能替代原请求的逐票回执。"),
        ("invoice_status（票据官方/红冲综合状态）", "'NORMAL'", "官方状态已确认正常：乐企状态链状态正常，或历史 Excel 状态为'正常'且未作废未冲销之蓝票。", "此项通过，仍看 usable", "此项通过，仍看 usable_te", "票据状态正常，无状态类 warning。"),
        ("invoice_status（票据官方/红冲综合状态）", "'UNKNOWN'", "官方状态未确认，目前没有已知作废/红冲/异常/红票迹象。", "此项不阻断，仍看 usable", "此项不阻断，仍看 usable_te", "当前 require_confirmed=False，warnings 返回 OFFICIAL_STATUS_NOT_CHECKED；若启用严格模式则阻断。"),
        ("invoice_status（票据官方/红冲综合状态）", "'ABNORMAL'", "已知坏票：红字发票(is_blue_invoice=false)、作废/红冲(fpzt IN 2,3,7,8 或文本'已作废*''已红冲*')、异常凭证(02/03)、红字锁定(Y)，或池内已有关联红票冲销(linked_red_count>0)。", "绝对不可占用", "绝对不可占用", "一票否决（usable='N'，原因码 OFFICIAL_STATUS_DENIED 或 REVERSED_BY_RED_INVOICE），前端直接拒绝用票。"),
        ("verify_status（验真状态）", "'VERIFIED'", "已验真通过（乐企官方通道采集命中或定向查验一致、Excel 历史免验规则确认）。", "此项通过，仍看 usable", "此项通过，仍看 usable_te", "验真通过不等于可申请占用。"),
        ("verify_status（验真状态）", "'NEGATIVE'", "验真明确失败/否定（查无此票超期、查验不一致、非本单位取得等）。", "绝对不可占用", "绝对不可占用", "一票否决（usable='N'，原因码 VERIFICATION_NEGATIVE），拒绝入账。"),
        ("verify_status（验真状态）", "'PENDING' / 'NOT_CHECKED' / 'CONFLICT' / NULL", "验真处理中、尚未查验，或多源票面冲突待核实。", "不可占用（验真未完成）", "不可占用（验真未完成）", "暂时阻断（usable='N'，原因码 VERIFICATION_INCOMPLETE）；等待验真完成变成 VERIFIED 后再申请。"),
        ("tax_status_te（T&E 税检执行进度）", "'COMPLETED'", "T&E 轨道的 14 条税务规则已计算完毕（是否放行看旁边的 tax_flag_te）。", "不影响（当前跳过税检）", "须 COMPLETED 才可占", "启用 T&E 税检后，只有 COMPLETED 才进入结论判断。"),
        ("tax_status_te（T&E 税检执行进度）", "'NOT_CHECKED' / 'INCOMPLETE' / 'DATA_INSUFFICIENT' / 'ERROR' / NULL", "T&E 税检未执行、待确认、源数据不足或执行异常（unusable_reasons_te 含 TAX_CHECK_INCOMPLETE）。", "当前跳过税检：不阻断", "不可占用", "当前联调不阻断；启用 T&E 税检后阻断占用，需等 WF-B 税检完成。"),
        ("tax_flag_te（T&E 税检处置结论）", "'ALLOW'", "T&E 税检规则全部通过，无警示项。", "可占（成功码 4，因跳过开关）", "可占（成功回执码 0）", "税务合规通过。"),
        ("tax_flag_te（T&E 税检处置结论）", "'WARN'", "触发 T&E 提示型税检规则（如品名办公用品、备注要素提示等，T&E 规则配置为仅前端展示提示）。", "可占（成功码 4）", "可占（成功回执码 4）", "允许占用，T&E 前端可展示税检提示信息提醒财务审核。"),
        ("tax_flag_te（T&E 税检处置结论）", "'BLOCK' / 'UNKNOWN' / NULL", "BLOCK=触发禁止入账规则；UNKNOWN/NULL=处置结论未明。", "当前跳过税检：仍可占", "不可占用（BLOCK 返码 3）", "当前跳过税检期可占；启用 T&E 税检后 BLOCK 直接拒绝（TAX_BLOCK），UNKNOWN 按未就绪阻断（TAX_DISPOSITION_UNKNOWN）。"),
        ("unusable_reasons / unusable_reasons_te", "''（空字符串） 或 '码1|码2'", "不可占用原因汇总：空字符串代表无阻断；非空时以竖线 '|' 拼接所有命中的阻断原因码。", "空串=可占；非空=不可占", "unusable_reasons_te 空串=可占", "代码判空或直接判 usable=='Y' 等价；非空时按 '|' 切分后查 05 页字典转成中文提示。"),
        ("warnings", "''（空字符串） 或 'OFFICIAL_STATUS_NOT_CHECKED'", "非阻断风险提示：当前官方状态尚未刷新确认时返回 OFFICIAL_STATUS_NOT_CHECKED。", "不影响可占（仅提示）", "不影响可占（仅提示）", "不阻断提交，仅作日志记录或审核提示。"),
        ("票面信息 7 列：invoice_no, invoice_code, invoice_date, company_code, seller_name, total_amount, currency_code", "实际票面值（字符串 / 日期 / 金额）", "依次为：发票号码、发票代码、开票日期、购方映射 SAP 公司代码、销方名称、价税合计、币种。", "缺失关键身份列时不可占", "缺失关键身份列时不可占", "重要边界：WF-C 只按票号(+代码)占票，不替业务核对报销单填报金额、公司号与票面是否一致！T&E 预查拿到这 7 列后须自行校验票单一致性。"),
    ], [54, 52, 58, 54, 58, 62, 52, 62, 46, 46, 58, 54, 58, 68, 44, 46, 50, 44, 54, 40, 48, 56, 50, 44, 68])

    add_sheet(book, "05-回执状态与原因码", "逐票判读：row_status 决定是否成功，result_code 和 reason_code 用于解释结果。",
        ("分类", "字段 / 状态 / 码值", "关联结果码", "精确含义", "是否占票成功 & T&E 处理动作"),
        (22, 34, 16, 56, 62), [
        ("回执查询字段", "request_id / source_system / doc_id / invoice_no / invoice_code / invoice_id", "—", "原样回显提交请求时的批次号、来源系统、单据号、票号、代码、业务发票行号。", "用于与 T&E 本地申请单明细逐行对齐（同一 request_id 多张票时切勿只看第一行）。"),
        ("回执查询字段", "row_status", "见下方 7 种状态", "本张发票占用申请的处理状态（唯一权威结论列）。", "严禁把“HTTP 触发 Job 成功”当成占票成功；必须查回 row_status == 'SUCCESS' 才算占用成功！"),
        ("回执查询字段", "reason_code / result_code / warnings", "0 / 1 / 2 / 3 / 4 / NULL", "02 页 SQL 将结果码取为字符串（如 '4'），warnings 取为 JSON 数组文本或 NULL；原始结果见 result_detail。", "用于解释结果、显示提示和记录审计，不替代 row_status。"),
        ("回执查询字段", "processed_at / processed_by_run_id / result_detail", "—", "WF-C 回写时间、执行的 Job Run ID、原始结果 JSON 全文。", "row_status='PENDING' 时这三列均为 NULL；排障时将 processed_by_run_id 发给发票池运维。"),
        ("回执状态 row_status", "SUCCESS", "0 或 4", "【占用成功】对应请求行已确认占用；重放已保存回执时保留原结果。", "只确认本次占用成功，不等于税检通过或允许入账。跳过税检模式中新占用成功返回 '4' 和 TAX_CHECK_BYPASSED。"),
        ("回执状态 row_status", "PENDING", "NULL", "【待处理/未出终态】可能未扫到、上游未就绪、处理未完成，或当前处于只读预演。", "写入模式下等待本轮结束再查；仍待处理则把 Run ID、来源、请求号和未完成行交给运维。不得修改原行或换号补提。"),
        ("回执状态 row_status", "CONFLICT", "2", "【占用冲突失败】该发票已被其他请求抢先占用（提交前已被占，或同轮按 submitted_at 排序晚于他人）。", "未占到票！拦截该报销单，再调一次预查读取 occupied_by / occupy_doc_id 告知用户被哪张单据占了。"),
        ("回执状态 row_status", "NOT_FOUND", "NULL", "【池内查无此票】发票池核心汇总表中未找到该票号（及代码）。", "未占到票！先核对票号/代码是否输错；确认无误则走发票补采入池后再用新 request_id 重新申请。"),
        ("回执状态 row_status", "NOT_ELIGIBLE", "1 或 3", "【票据不合规拒绝】发票本身不允许入账使用：官方作废/红冲/红票/异常/锁定(码1)、池内红票冲销(码1)、验真否定(码1)或税检禁止项 BLOCK(码3)。", "明确拒绝！禁止重试同一张问题发票，按 reason_code 提示报销人换票或人工核实。"),
        ("回执状态 row_status", "CHECK_INCOMPLETE", "NULL", "【校验或数据未就绪】验真尚未完成、税检未完成、票未发布 READY 或池内版本/占用状态异常。", "未占到票！等上游验真/税检跑完（预查看到 usable / usable_te 变 'Y'）后，使用新 request_id 重新发起占用申请。"),
        ("回执状态 row_status", "INVALID_REQUEST", "NULL", "【请求报文非法】必填缺失、字符串含首尾空格、票号代码位数不对、匹配多张票，或篡改了已提交同事件键的请求内容。", "未占到票！属于调用方传参错误；严禁 UPDATE 原错误行，修正参数后使用新 request_id 重新提交。"),
        ("数字结果码 result_code", "0", "0（查验成功）", "查重、验真、税务检查全部无警告通过（仅在启用税检且 tax_flag_te='ALLOW' 时出现）。", "占用成功，正常流转。"),
        ("数字结果码 result_code", "4", "4（税查警示/跳过提示）", "允许占用但附带提示：启用税检时触发 WARN 规则，或当前联调启用 skip_tax_check=True 跳过税检门槛。", "占用成功！查看 warnings 区分是 TAX_CHECK_BYPASSED 还是税检提示。"),
        ("数字结果码 result_code", "1 / 2 / 3", "1验真或状态否定 / 2重复占用 / 3税检禁止", "对齐附表B否定意见码：1=作废/红冲/红票/验真失败；2=已被其他单据占用；3=触发税检 BLOCK 禁止项。", "均代表占用失败，按对应业务规则拦截。"),
        ("成功原因码", "ACQUIRED", "0 / 4", "正式占用成功写入的原因码。原请求重跑恢复回执时不重复占用；已有回执直接沿用原结果。", "对外只以对应行的 SUCCESS 确认占用；预演日志的 ACQUIRE 不是回执。"),
        ("冲突原因码", "OCCUPIED_BY_OTHER_REQUEST / CONDITIONAL_WRITE_CONFLICT", "2", "前者为读取时已被他单占用；后者为条件更新瞬间被并发请求抢占。", "均对应 CONFLICT（预查 unusable_reasons 也会出现 OCCUPIED_BY_OTHER_REQUEST），按重复报销拦截。"),
        ("不合规原因码", "OFFICIAL_STATUS_DENIED / REVERSED_BY_RED_INVOICE / VERIFICATION_NEGATIVE / TAX_BLOCK", "1 / 1 / 1 / 3", "依次为：官方状态作废/红冲/异常/红锁或红票；池内检出关联红字发票冲销；验真结果为否定；税检结果为 BLOCK 禁止。", "预查 unusable_reasons(_te) 与回执共用这 4 个码；全部禁止用票。"),
        ("未就绪原因码", "VERIFICATION_INCOMPLETE / OFFICIAL_STATUS_UNCONFIRMED / TAX_CHECK_INCOMPLETE / TAX_DISPOSITION_UNKNOWN", "NULL", "依次为：验真未完成(非VERIFIED)；严格模式下官方状态未确认；税检未完成(非COMPLETED)；税检结论未知。", "预查与回执共用；等待数据就绪后再用新 request_id 申请。"),
        ("池内保护原因码", "INVOICE_NOT_IN_POOL / INVOICE_NOT_PUBLISHED / IDENTITY_INCOMPLETE / INVOICE_VERSION_UNKNOWN / OCCUPANCY_STATE_UNKNOWN / OCCUPANCY_STATE_INCONSISTENT", "NULL", "依次为：池内无此票(NOT_FOUND)；汇总未发布READY或已失效；缺key/开票日/购方税号/金额；缺data_version；占用态未知；FREE却残留归属。", "除 INVOICE_NOT_IN_POOL 为查无此票外，其余均为池内数据保护拦截，联系发票池侧核查。"),
        ("请求错误原因码", "REQUEST_FIELDS_MISSING / REQUEST_TEXT_INVALID / SUBMITTED_AT_INVALID / INVOICE_IDENTITY_INVALID / INVOICE_MATCH_AMBIGUOUS / REQUEST_CONTENT_CHANGED", "NULL", "依次为：5个必填项有空；字符串非文本或含首尾空格；提交时间非合法时间戳；非20位数电且非8位号+10/12位代码；命中多张票；同事件键9列内容被改动。", "仅出现在回执 INVALID_REQUEST；修复调用传参后换新 request_id 提交。"),
        ("非阻断提示码 warnings", "OFFICIAL_STATUS_NOT_CHECKED / TAX_CHECK_BYPASSED", "—", "前者表示官方状态暂未刷新确认（已知坏票仍已拦截）；后者表示本次占用按策略跳过了税检门槛。", "出现在 warnings 中不代表失败，是否占票成功只看 row_status 是否为 SUCCESS。"),
    ], [46, 44, 44, 46, 52, 54, 50, 48, 58, 52, 54, 40, 48, 48, 48, 48, 56, 52, 62, 62, 48])

    add_sheet(book, "06-接入与Job配置", "在 T&E 自有 Workflow 添加 Run Job 任务，引用下列现有共享 Job，不另建副本。",
        ("项目", "对象 / 字段", "配置或填写值", "何时执行 / 说明"), (25, 36, 68, 66), [
        ("读：发票预查", "预查视图", "cdp_dev.dws.v_invoice_precheck", "按 02 页预查 SQL 判断能否提交。"),
        ("读：占用回执", "回执视图", "cdp_dev.dws.v_invoice_occupy_receipt", "按 02 页回执 SQL 逐票确认状态。"),
        ("写：占用请求", "请求表", "cdp_dev.dws.iih_occupy_request", "经受控入口按 02、03 页逐票追加 PENDING，不修改已有请求。"),
        ("业务参数（建议值）", "source_system", "TE（大写）：本次占用申请来自 T&E 系统。", "请 T&E 确认。写在请求表，查回执用相同值；不是 Job 参数。"),
        ("业务参数（建议值）", "business_type", "EXPENSE_REIMBURSEMENT（大写）：T&E 费用报销；本次统一用一个值，不区分差旅或日常。", "请 T&E 确认。只写请求表，不作为 Job 参数，也不选择税检轨道。"),
        ("1. 刷新发票池（WF-B）", WF_B_JOB, "在 T&E Workflow 点 Add task → Type 选 Run Job → Job 选本行名称 → Job parameters 添加 Key: source，Value: te（小写）。", "Depends on 选 T&E 源表同步任务，Run if 选 All succeeded。子 Job 成功后再预查本次同步的票。WF-B 负责 T&E 标准化、归并与发票池汇总。"),
        ("2. 提交占用请求", "预查 / 提交任务", "逐票预查，符合条件的发票每张写一行 PENDING；同批共用 request_id。", "如与同步任务编在同一条链上，预查/提交须等 WF-B 成功。确认整批写入成功后再调用 WF-C。"),
        ("3. 占用发票（WF-C）", JOB_NAME, "Add task → Type 选 Run Job → Job 选本行名称 → Job parameters 留空。不传 source、request_id 或票号。", "Depends on 选请求提交任务，Run if 选 All succeeded。WF-C 负责占用，扫描启动时的共享 PENDING 队列，不只处理本次 T&E 批次。"),
        ("4. 查执行结果", "按请求批次查回执", "WF-C 结束后用 source_system + request_id 查回执，逐票看 row_status。手工联调可打开同名 Job 点 Run now，参数仍留空。", "若用下游任务查回执，Run if 选 All done，并确认提交任务已成功；WF-C 失败也要查已提交批次。当前预演不回写，回执仍为 PENDING。"),
        ("共用 Job 的运行约束", "发票池侧", "两个共享 Job 各自最大并发为 1，启用排队；WF-B 与 WF-C 需错峰。", "同条链的任务依赖不能约束其他流程触发的 Job。当前 WF-C 为只读预演，写入须经发票池侧确认后开启。"),
    ], [38, 38, 48, 55, 62, 82, 70, 75, 78, 62])

    checks = add_sheet(book, "07-联调验收清单", "按联调票逐项取证 | 状态列可直接下拉选择，右侧填写实际 Run ID、请求号与回执截图证据",
        ("编号", "环节", "验收用例", "通过标准（预期结果）", "状态", "实际结果 / Run ID / 证据"), (12, 18, 38, 64, 16, 44), [
        ("TE-01", "预查可占票", "按 08 页分别预查一张数电票和一张传统票。", "每票唯一返回 1 行，occupy_status='FREE'，usable='Y'；按返回的票面金额、购方公司代码等核对报销单。", "待验证", None),
        ("TE-02", "请求入队", "经受控入口按 02 页 INSERT 追加一条 PENDING 请求", "执行 02 页回执 SQL 能查到该行，row_status='PENDING'，processed_at 为 NULL。", "待验证", None),
        ("TE-03", "只读预演", f"保持 WRITE_ENABLED=False 触发 {JOB_NAME}", "Job 日志打印 counts 含 ACQUIRE（或预期判定）且 pending_errors=0；回执仍为 PENDING，预查仍为 FREE。", "待验证", None),
        ("TE-04", "正式占用成功", "在获批开启写入的联调环境运行共享 Job 消费 TE-02 请求", "回执变为 row_status='SUCCESS'（跳过税检期 result_code=4）；再跑预查看到 occupy_status='OCCUPIED'、occupied_by='来源:单据号'、usable='N'。", "待验证", None),
        ("TE-05", "重复占用冲突", "换新 request_id 和新 doc_id 再次申请同一张已被占的联调票", "回执变为 row_status='CONFLICT'，result_code=2，reason_code='OCCUPIED_BY_OTHER_REQUEST'；原占用归属不变。", "待验证", None),
        ("TE-06", "查无此票拦截", "提交格式合法但池内不存在的测试票号", "回执变为 row_status='NOT_FOUND'，reason_code='INVOICE_NOT_IN_POOL'；其余正常请求不受影响。", "待验证", None),
        ("TE-07", "原请求幂等恢复", "仅在隔离环境由运维原样追加已成功请求的 9 个参数，再触发 Job；单点重跑不会重扫终态行。", "新增 PENDING 行重放原 SUCCESS 回执；原占用归属和核心表 occupancy_version 不变。", "待验证", None),
    ], [48] * 7)
    validation = DataValidation(type="list", formula1='"待验证,通过,不通过,阻塞"', allow_blank=False)
    validation.showErrorMessage = True
    checks.add_data_validation(validation)
    validation.add(f"E5:E{checks.max_row}")

    add_sheet(book, "08-混批操作示例", "虚构参数，仅供演示。执行前换成 06 页确认的环境、编码和专用联调票；当前只读预演。",
        ("步骤", "数电票（业务行 L01）", "传统票（业务行 L02）", "执行动作与预期结果"), (22, 38, 38, 72), [
        ("1. 逐票预查", "invoice_no = '24312000000012345678'\ninvoice_code = NULL",
         "invoice_no = '01234567'\ninvoice_code = '031002100111'",
         "执行 02 页预查 SQL 两次。每票恰好返回一行、票面与单据一致，且当前策略下 usable='Y'，才提交该票。"),
        ("2. 设置同批参数", "使用右侧 6 个共用参数。", "使用右侧相同的 6 个参数。",
         "request_id = 'REQ-DEMO-001'；doc_id = 'EXP-DEMO-001'\n"
         "source_system = 'TE'；business_type = 'EXPENSE_REIMBURSEMENT'\n"
         "voucher_no = NULL；submitted_at = '2026-11-18 10:30:00'\n"
         "执行时用 06 页确认的编码及本次实际提交时间。"),
        ("3. 逐票提交", "填步骤 1 的数电票号和 SQL NULL 代码。\ninvoice_id = 'L01'",
         "填步骤 1 的传统票号和 12 位代码。\ninvoice_id = 'L02'",
         "配上步骤 2 的共同参数，经受控入口写入两行 PENDING；02 页 INSERT 仅供入口或获批联调账号使用。票号和代码都用字符串。"),
        ("4. 触发一次共享 Job", None, None,
         f"两行确认提交后，按 06 页调用一次 {JOB_NAME}，记录 Run ID。Job 参数留空；Job 扫描共享队列。"),
        ("5. 查同批回执", "source_system = 'TE'", "request_id = 'REQ-DEMO-001'",
         "用这两个参数执行 02 页回执 SQL。按 invoice_id 对回 L01、L02；没有对应行先核对提交结果和查询参数。"),
        ("当前：只读预演", "L01：PENDING", "L02：PENDING",
         "仍不占票。若本轮仅有本批两行且都符合条件，示例日志为 write=False、counts={'ACQUIRE': 2}、pending_errors=0；共享队列有其他请求时，汇总不能归到这两票。"),
        ("获批后：写入验收", "L01：SUCCESS / ACQUIRED / '4'\nwarnings 含 TAX_CHECK_BYPASSED",
         "L02：CONFLICT / OCCUPIED_BY_OTHER_REQUEST / '2'",
         "这是部分成功示意：假设 L02 预查后被另一请求先占。只确认 L01 成功，L02 不得按成功处理。Job 报错也不撤销已成功的行；遇 PENDING 按 05 页处理。"),
    ], [62, 100, 65, 60, 53, 68, 75])

    add_sheet(book, "09-批量预查实操", "在 Databricks Notebook 运行；若用 SQL 编辑器，去掉第一行 %sql。两条查询均只读，不占票。",
        ("步骤", "怎么填、怎么看", "可复制 SQL / 输入示例"), (22, 56, 106), [
        ("1. 按票号格式填值", "VALUES 一票一行，每行两个值：发票号码、发票代码。号码和代码用引号，保留前导零。20 位数电票只匹配号码，代码传 SQL NULL（不加引号）；传统票用 8 位号码及 10 或 12 位代码一起匹配。NULL 不要求视图中的代码也为空。不要仅凭票种名称里的“电子”区分传统票和数电票。",
         "('25312000000163932879', NULL),\n('13003983', '031002500111'),\n('02751561', '023002200105')"),
        ("2. 批量查当前占用", "直接运行右侧五票 SQL，或仅替换 VALUES 区域。保留 ON 里的等值匹配：RLIKE 只检查输入格式，不能定位发票。LEFT JOIN 会保留未匹配的输入票号。第 10 页是这五张数电票实际查到的结果。",
         BATCH_PRECHECK),
        ("3. 逐票读结果", "先看 match_status：未匹配不等于未占用；同一输入多条匹配先核对，不提交。唯一匹配后看 occupy_status：OCCUPIED 看 occupy_source、occupy_doc_id、occupy_request_id、occupied_at；FREE 且 usable='Y' 可申请，FREE 但 usable='N' 看 unusable_reasons。最终成功须查对应请求行的 SUCCESS（02 页回执 SQL）。",
         "FREE + usable='Y' = 当前可以申请，不代表已经占用。"),
        ("4. 取一批传统票", "右侧从预查视图取最近最多 10 张真实传统票，每组票号、代码在视图中唯一匹配。第 11 页为实查结果；将这两列按步骤 1 格式填回步骤 2 的 VALUES，可与数电票混查。这里只取样，不筛选可占状态。",
         TRADITIONAL_SAMPLE_QUERY),
    ], [113, 322, 128, 260], code_column=3)

    evidence_rows = [(number, "已匹配", kind, None, date, company, seller, amount, None, "FREE", None, None,
        None, "-", "VERIFIED", "NORMAL", "Y", None) for number, kind, date, company, seller, amount in DIGITAL_SAMPLES]
    evidence = add_sheet(book, "10-五张数电票实查", "来源：联调回传的 cdp_dev.dws.v_invoice_precheck 查询结果。五票均唯一匹配，FREE + Y 表示当时可申请。本页空白保留原结果的 NULL 或空值，- 为原显示。",
        RESULT_COLUMNS, (25, 16, 33, 17, 16, 16, 40, 16, 18, 19, 18, 18, 22, 16, 18, 18, 12, 24),
        evidence_rows, [30] * len(evidence_rows))
    evidence.freeze_panes = "C5"
    evidence.page_setup.fitToWidth = 2
    for row in range(5, evidence.max_row + 1):
        evidence.cell(row, 1).number_format = "@"
        evidence.cell(row, 8).number_format = "0.00"

    traditional = add_sheet(book, "11-十张传统票实查", "来源：联调回传的 cdp_dev.dws.v_invoice_precheck 传统票取样结果。取样键为票号 + 发票代码；十票当时均 FREE + Y，未发起占用。空白保留原结果的 NULL 或空值。",
        TRADITIONAL_COLUMNS, (16, 18, 30, 16, 16, 47, 16, 18, 18, 18, 12, 24),
        [sample + ("FREE", None, None, "Y", None) for sample in TRADITIONAL_SAMPLES], [35] * len(TRADITIONAL_SAMPLES))
    traditional.freeze_panes = "C5"
    for row in range(5, traditional.max_row + 1):
        for column in (1, 2):
            traditional.cell(row, column).number_format = "@"
        traditional.cell(row, 7).number_format = "0.00"
    return book


if __name__ == "__main__":
    workbook = build()
    workbook.save(OUTPUT)
    with OUTPUT.open("rb") as stream:
        saved = load_workbook(stream)
        assert saved.sheetnames == [
            "01-对接流程", "02-SQL模板", "03-请求表字段",
            "04-预查字段与可占判定", "05-回执状态与原因码", "06-接入与Job配置", "07-联调验收清单",
            "08-混批操作示例", "09-批量预查实操", "10-五张数电票实查", "11-十张传统票实查"]
        assert [saved["02-SQL模板"].cell(row, 3).value for row in range(5, 8)] == [PRECHECK, INSERT, RECEIPT]
        assert "occupied_by" in saved["02-SQL模板"]["C5"].value
        assert saved["04-预查字段与可占判定"]["D7"].value == "可以申请占用"
        assert saved["05-回执状态与原因码"]["B9"].value == "SUCCESS"
        jobs = saved["06-接入与Job配置"]
        assert jobs["B10"].value == WF_B_JOB and "Value: te" in jobs["C10"].value
        assert jobs["B12"].value == JOB_NAME and "Job parameters 留空" in jobs["C12"].value
        assert saved["07-联调验收清单"].auto_filter.ref == "A4:F11"
        assert str(saved["07-联调验收清单"].data_validations.dataValidation[0].sqref) == "E5:E11"
        example = saved["08-混批操作示例"]
        assert "'01234567'" in example["C5"].value
        assert example["B10"].value == "L01：PENDING" and example["C10"].value == "L02：PENDING"
        assert "SUCCESS / ACQUIRED" in example["B11"].value and "CONFLICT" in example["C11"].value
        batch = saved["09-批量预查实操"]
        assert batch["C6"].value == BATCH_PRECHECK and batch["C8"].value == TRADITIONAL_SAMPLE_QUERY
        evidence = saved["10-五张数电票实查"]
        assert tuple(cell.value for cell in evidence[4]) == RESULT_COLUMNS and evidence.max_row == 9
        for row, (number, kind, date, company, seller, amount) in enumerate(DIGITAL_SAMPLES, 5):
            assert tuple(cell.value for cell in evidence[row]) == (number, "已匹配", kind, None, date, company,
                seller, amount, None, "FREE", None, None, None, "-", "VERIFIED", "NORMAL", "Y", None)
            assert evidence.cell(row, 1).data_type == "s" and f"('{number}'," in batch["C6"].value
        traditional = saved["11-十张传统票实查"]
        assert tuple(cell.value for cell in traditional[4]) == TRADITIONAL_COLUMNS and traditional.max_row == 14
        for row, sample in enumerate(TRADITIONAL_SAMPLES, 5):
            assert tuple(cell.value for cell in traditional[row]) == sample + ("FREE", None, None, "Y", None)
            assert all(cell.data_type == "s" and cell.number_format == "@" for cell in traditional[row][:2])
        assert "('02751561', '023002200105')" in batch["C5"].value
        saved.close()
    print(f"Workbook verified: {OUTPUT.name}")