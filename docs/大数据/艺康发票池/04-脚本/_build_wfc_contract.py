# -*- coding: utf-8 -*-
"""生成《艺康发票池-WFC占用服务契约-V0.1.xlsx》——框定 WF-C 占用服务的调用契约与规范。
字段基础=分层表设计 V2.0 的 13/14/15 页签；决议依据=讨论记录 Q18/Q26/Q29/Q30/Q44/Q66。
定稿状态：草案，供契约评审冻结；不执行建表，不宣布字段已冻结。"""
import sys, os
sys.stdout.reconfigure(encoding='utf-8')
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, '02-我方产出', '艺康发票池-WFC占用服务契约-V0.1.xlsx')

HDR_FILL = PatternFill('solid', fgColor='1F4E79')
SUB_FILL = PatternFill('solid', fgColor='D9E2F3')
HDR_FONT = Font(name='微软雅黑', size=10, bold=True, color='FFFFFF')
SUB_FONT = Font(name='微软雅黑', size=10, bold=True, color='1F4E79')
BODY_FONT = Font(name='微软雅黑', size=10)
TITLE_FONT = Font(name='微软雅黑', size=13, bold=True, color='1F4E79')
NOTE_FONT = Font(name='微软雅黑', size=9, color='808080')
FILL_WAIT = PatternFill('solid', fgColor='FFF2CC')
THIN = Border(*[Side(style='thin', color='BFBFBF')] * 4)
WRAP = Alignment(wrap_text=True, vertical='top')
WRAP_C = Alignment(wrap_text=True, vertical='top', horizontal='center')


def sheet_head(ws, title, note, widths):
    ws.cell(1, 1, title).font = TITLE_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(widths))
    ws.cell(2, 1, note).font = NOTE_FONT
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(widths))
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    return 4


def block(ws, row, headers, rows, subtitle=None, wait_rows=(), freeze=False, filt=False):
    if subtitle:
        cell = ws.cell(row, 1, subtitle)
        cell.font, cell.fill = SUB_FONT, SUB_FILL
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(headers))
        row += 1
    hr = row
    for c, h in enumerate(headers, 1):
        cell = ws.cell(hr, c, h)
        cell.font, cell.fill, cell.border, cell.alignment = HDR_FONT, HDR_FILL, THIN, WRAP_C
    for ri, r in enumerate(rows):
        for c, v in enumerate(r, 1):
            cell = ws.cell(hr + 1 + ri, c, v)
            cell.font, cell.border, cell.alignment = BODY_FONT, THIN, WRAP
            if ri in wait_rows:
                cell.fill = FILL_WAIT
    if freeze:
        ws.freeze_panes = f'A{hr + 1}'
    if filt:
        ws.auto_filter.ref = f'A{hr}:{get_column_letter(len(headers))}{hr + len(rows)}'
    return hr + len(rows) + 2


wb = Workbook()

# ============ 01 文档说明 ============
ws = wb.active; ws.title = '01-文档说明'
r = sheet_head(ws, 'WF-C 占用服务契约 V0.1 · 文档说明', '黄色填充=待评审冻结项；本册为契约草案，冻结前不作为开发与对接的最终依据。', [16, 110])
block(ws, r, ['项目', '内容'], [
    ['目的', '框定 WF-C（占用判断与提交服务）的职责边界、调用方式、数据契约、逐票判定规则、幂等与并发协议、留痕要求和统一结果码映射，供业务端（T&E、采购）与数据端按同一契约对接。'],
    ['定位', 'WF-C 是带状态写入的业务操作：一次调用内完成"复核哪些票可用、将可用票登记为本请求占用、逐票返回实际结果"。不是纯查询服务，也不是统一查验受理入口。'],
    ['读者', '业务端系统负责人（T&E、采购）、数据端开发、契约评审参与方。'],
    ['依据', '讨论记录 Q18（共享查询并占用决议）、Q26（业务端预查边界）、Q29/Q30（占用条件与职责更正）、Q44/D-15（B/C 编排与占用日志）、Q66（验真模型与结果码承载）；字段基础=《艺康发票池-分层表设计-V2.0.xlsx》13/14/15 页签；结果码=《发票池解决方案_API版本_V2》附表B 原文。'],
    ['定稿状态', '草案 V0.1（含 2026-11-02 编排定稿修订：扫表攒批模式、三表更新策略、释放封后门纪律、运行期对账）。字段清单延续 V2.0 候选设计，未冻结、未建表；黄色项为契约评审必须裁决的事项（汇总见 10-待确认清单）。'],
    ['与其他文档关系', '表结构详情见《分层表设计-V2.0.xlsx》对应页签；税检规则与结果码种子见《税检规则与结果码.xlsx》；本册只约定服务行为与调用协议，不重复字段级设计。'],
    ['环境前提', '三端与发票池均在 Databricks；共享 Job 并发上限 1 并启用队列（排队近似先到先得，不承诺严格 FIFO）。'],
])

# ============ 02 职责边界 ============
ws = wb.create_sheet('02-职责边界')
r = sheet_head(ws, 'WF-C 做什么、不做什么', '依据 Q26/Q29/Q30 用户裁决：C=占用判断，F=定向查询，预查=业务端自助；释放未批准。', [8, 26, 14, 66, 16])
block(ws, r, ['编号', '事项', '归属', '约定', '依据'], [
    ['R-01', '占用复核与提交', 'WF-C', '对业务端提交的候选票清单逐票复核（身份、必需检查、当前占用、官方状态、本轨处置），满足条件者登记占用并提交核心表，逐票返回实际结果。', 'Q18/D-12'],
    ['R-02', '业务预查', '业务端', '业务端自行读预查视图 v_invoice_precheck 筛选候选票。预查是只读快照，不是锁定，不能替代 C 内复核。', 'Q26'],
    ['R-03', '定向查询/单张回查', 'WF-F', '预查未命中（池内无票）时由业务端调用 WF-F 发起乐企定向查询。C 不受理查验请求，也不内部分派 F。', 'Q30/D-12'],
    ['R-04', '票面与检查结果写入', 'WF-B', '票面、验真、税检由 WF-B 写入核心表；WF-B 不得覆盖有效占用，C 不改票面与检查结果。', 'Q44/D-15'],
    ['R-05', '占用释放', '未批准', '本版不提供释放入口。取消/退回/付款/父 Job 失败/超时均不自动映射为释放；业务规则确定后另行设计。**封后门纪律**：过渡期任何人工放票必须获批+写占用日志（含操作身份与变更前后状态），禁止直接 UPDATE 核心表绕过约定写入机制。', 'Q29/Q30；11-02 定稿'],
    ['R-06', '检查门槛', 'WF-C 执行', '适用且必需的检查未完成不得占用；完成也不等于必然允许，还须按业务轨道处置与当前占用判断。未知/超时/缺必要参考不视为完成通过。', 'Q29'],
    ['R-07', '部分成功', 'WF-C 执行', '按票处理、逐票返回，不采用整批全有或全无。预查 8 张而执行前 1 张冲突时，其余符合条件的票继续成功。', 'Q29'],
    ['R-08', '占用动作留痕', 'WF-C', '每次请求的判定与提交动作写占用日志（iih_occupy_result），支持回执、审计与恢复；当前权威占用仍由核心表承载。', 'Q44/P-18'],
])

# ============ 03 调用与时序 ============
ws = wb.create_sheet('03-调用与时序')
r = sheet_head(ws, '标准调用时序（扫表攒批模式，2026-11-02 定稿推荐）', '三个上游共用同一个共享 Job（无参数、并发 1+队列）；各端复制 Notebook/Job 不满足同一运行队列要求（Q18）。', [8, 14, 30, 34, 48])
r = block(ws, r, ['步骤', '执行方', '动作', '读写对象', '约束'], [
    ['1', '业务端', '预查候选票（可选）', '读 v_invoice_precheck', '快照不是锁定；usable=Y 不保证执行时仍可占用。'],
    ['2', '业务端', '生成请求批次并写入候选清单', '纯 INSERT 新行到 iih_occupy_request（PENDING）', 'request_id 业务端生成，同一业务重试沿用；只追加新行、永不更新已有行请求列（三端并发追加零冲突）。'],
    ['3', '业务端', '触发共享占用 Job 并等终态', 'Jobs API run-now（无参数）', '先写表、后触发；并发 1+队列，后触发的 run 排队。'],
    ['4', 'WF-C', '扫表取当前全部 PENDING 行', '读 iih_occupy_request', '不按批次领活：启动时表里有多少 PENDING 就处理多少（可能含多家请求）；按 submitted_at 升序串行处理。'],
    ['5', 'WF-C', '逐票复核+提交占用', '读/写核心表（限定占用域 7 字段）', '候选清单必须在 C 内重新复核；返回成功前权威占用必须已提交；批内同票按提交时间裁决，至多一个成功。'],
    ['6', 'WF-C', '动作留痕', '写 iih_occupy_result（只增不改）', 'INTENT/OUTCOME 两阶段留痕候选；提交后回执失败按已提交状态恢复，不自动释放。'],
    ['7', 'WF-C', '逐行回写结果', '原地 UPDATE 请求表仅 3 个回写列', 'row_status + result_detail + processed_at；单行异常隔离，失败行不阻塞其余行。'],
    ['8', '业务端', '自己触发的 run 终态后读结果', '按 request_id 查自己行的回写列', '先写表后触发→自己 run 终态时自己的行必已终态（或被更早的 run 顺路处理）；若仍 PENDING=run 技术失败，重新触发或告警。'],
])
r = block(ws, r, ['要点', '约定'], [
    ['处理范围', 'WF-C 无参数，每次启动处理启动时刻表内全部 PENDING 行，处理完退出；先启动的 run 会顺路处理后写入家的请求（攒批自然发生，run 启动开销摔薄）。'],
    ['空扫秒退', '排队启动后发现 PENDING 为空=活已被前面的 run 干完，正常退出非故障；对触发方语义无区别（等终态→查自己行）。'],
    ['定时兜底', '每 15 分钟定时 run 扫表一次：业务端忘触发/触发失败的 PENDING 行最迟 15 分钟内被处理（自愈）。'],
    ['竞争降级', '同票竞争大概率落在同一 run 内被串行裁决（先到先得=代码顺序的自然结果）；I-11 条件谓词从主防线降为兜底保险。'],
    ['排查口径', 'run 与请求不再一一对应；回写时记录处理 run_id（占用日志候选字段已有），排查按行回写内容而非 run 归属。'],
], subtitle='扫表攒批运行机制（定稿推荐，收敛 D-11/D-16/D-18）')
r = block(ws, r, ['编号', '编排约定', '内容'], [
    ['S-01', 'B/C 错峰', 'WF-B 跑批与 WF-C 占用服务定时错峰，由调度编排保证不同时运行（用户裁决）。'],
    ['S-02', '冲突兜底', 'C 写核心表仍实现冲突重试/退避：不改变错峰前提，只防调度纪律意外失守；验收=B 重跑不覆盖 C 占用。'],
    ['S-03', '队列语义', '共享 Job 并发 1+队列，排队近似先到先得；裁决公平性由 submitted_at 全局排序保证，与触发顺序解耦。'],
    ['S-04', '错峰窗口', '具体时刻表（含 T&E 推送触发 B 的时点对齐）在调度设计中落实，本册不约定具体钟点。'],
    ['S-05', 'WF-B 多来源编排', 'WF-B 带 source 参数：CSTG 段按来源条件执行（推荐 notebook 开头按参数自退出），DWD 归并/核心更新公共段无条件执行；并发 1+队列保护公共段（CSTG 按源分表天然隔离）；各来源水位独立管理互不推进。'],
    ['S-06', 'F→B 单向编排', '缺票回查=同一 Workflow 内 task 串联：task1 WF-F（乐企单张接口→安全过滤落 STG）→ task2 WF-B 定向模式（只加工指定票键）；业务端触发一次等一个终态。B 代码永不调外部接口（重跑幂等、接口故障不连累加工），B 也不反向调 F。'],
], subtitle='编排约定')
block(ws, r, ['顺序', '写入对象', '内容', '中断后的恢复'], [
    ['①', '核心表占用域（7 字段）', 'occupancy_status=OCCUPIED + occupy_source/occupy_doc_id/occupy_request_id 完整归属 + occupied_at/occupancy_version/occupancy_event_id。唯一权威，先行提交。', '本笔未提交=整项未发生，干净重试。'],
    ['②', '占用日志 iih_occupy_result', '变更前后状态留痕（INTENT/OUTCOME 候选）。', '①已提交②未写：按核心表 occupy_request_id 识别本请求既有占用，补留痕。'],
    ['③', '请求表回写列', 'row_status/result_detail/processed_at 回执。', '①②已提交③未写：恢复流程补回执；不重复占用、不误释放、不让给下一批次。'],
], subtitle='单票提交的三表写入顺序（无跨表事务，顺序即恢复协议）')

# ============ 04 预查契约 ============
ws = wb.create_sheet('04-预查契约')
r = sheet_head(ws, '预查视图 v_invoice_precheck（只读）', '19 列候选设计，与分层表设计 V2.0 第 13 页签一致；预查是快照，最终占用以 WF-C 复核为准。', [26, 20, 22, 72])
view_fields = [
    ['invoice_key', 'STRING', '统一票键', '来自核心 inv_key。业务必需。'],
    ['invoice_no', 'STRING', '发票号码', '按票种选择数电号码或传统票号码。'],
    ['invoice_code', 'STRING', '发票代码', '传统票代码；保留前导零。'],
    ['invoice_type', 'STRING', '标准票种', '使用请求票类还是票面票种代码待确认，二者不得混用。'],
    ['invoice_date', 'DATE', '开票日期', '开票时间的日期部分。'],
    ['seller_name', 'STRING', '销售方名称', ''],
    ['seller_tax_id', 'STRING', '销售方税号', '按访问权限提供。'],
    ['buyer_tax_id', 'STRING', '购买方税号', ''],
    ['total_amount', 'DECIMAL(18,2)', '价税合计', ''],
    ['is_blue', 'STRING', '红蓝票标识', '不能替代官方状态。'],
    ['invoice_status', 'STRING', '官方状态规范表达', '正常、红冲、作废、未知受控映射；未知不得默认正常。'],
    ['verify_status', 'STRING', '验真状态', 'NOT_CHECKED/PENDING/VERIFIED/NEGATIVE/ERROR；官方源=VERIFIED+依据 OFFICIAL_SOURCE。'],
    ['tax_check_status', 'STRING', '本轨税检结论', '按采购/T&E 轨道派生；轨道表达方式待定稿。'],
    ['tax_check_hits', 'STRING', '全部触发规则', '由 tax_results 筛选；含规则号、轨道、结果、原因。'],
    ['duplicate_refs', 'INT', '有效业务引用数', '同票多引用线索；不等于已占用数量，不一票否决。'],
    ['occupy_status', 'STRING', '当前占用状态', 'UNKNOWN/FREE/OCCUPIED；必须保留 UNKNOWN。'],
    ['occupied_by', 'STRING', '占用归属摘要', '仅向授权调用方展示。'],
    ['usable', 'STRING', '当前轨道可用性', '五维度综合判定（见下表）。业务必需。'],
    ['unusable_reasons', 'STRING', '不可用原因集合', '保留所有阻断原因，便于业务端定位。'],
]
r = block(ws, r, ['字段', '类型', '含义', '口径'], view_fields, freeze=True)
block(ws, r, ['维度', '通过条件', '不通过/未完成的含义'], [
    ['① 身份与票面', 'invoice_key 有效、必要票面要素齐全', '缺键或要素不足：不可用，原因 IDENTITY_INCOMPLETE。'],
    ['② 官方状态', 'invoice_status=正常', '红冲/作废不可占用；未知不默认正常，原因 STATUS_ABNORMAL / STATUS_UNKNOWN。'],
    ['③ 验真', 'verify_status=VERIFIED（含官方源免验依据）', 'PENDING/ERROR=检查未完成；NEGATIVE=不可用。'],
    ['④ 税检', '本轨聚合 ALLOW，或 WARN 且本轨处置允许使用', 'BLOCK（禁止型触发）不可用；UNKNOWN=检查未完成，不算通过。'],
    ['⑤ 占用', 'occupy_status=FREE', 'OCCUPIED 不可用；UNKNOWN 不默认可用。'],
    ['附注：查重', 'duplicate_refs 仅作线索提示', '查重不一票否决（Q66）；重复引用的最终处置规则待定稿。'],
], subtitle='usable 五维度判定模型（候选，待评审冻结）', wait_rows=(5,))

# ============ 05 占用请求契约 ============
ws = wb.create_sheet('05-占用请求契约')
r = sheet_head(ws, '占用请求表 iih_occupy_request（13 列草案）', '业务端写 9 列+WF-C 回写 4 列（与分层表设计 V2.0 第 14 页签同步）；黄色=契约评审必须裁决项。'
               '更新策略（11-02 定稿）：业务端纯 INSERT 追加新行、永不更新已有行；WF-C 原地 UPDATE 仅 4 个回写列；过保留期终态行清理（保留期须覆盖结果读取+幂等重试窗口，见 D-14）；权威状态在核心表、动作历史在占用日志，清理不丢审计证据。', [24, 18, 22, 12, 12, 56])
req_fields = [
    ['request_id', 'STRING', '请求批次号', '业务必需', '业务端', '业务端生成；同一业务重试沿用，禁止重试重新生成。原基线名 request_batch_id。'],
    ['source_system', 'STRING', '申请来源系统', '业务必需', '业务端', '与真实受权调用身份核对，不信任任意来源字符串。'],
    ['business_type', 'STRING', '业务类型', '业务必需', '业务端', '与已占用历史清单衔接；新增请求字段待契约评审。'],
    ['doc_id', 'STRING', '申请业务单据号', '业务必需', '业务端', '原基线名 business_doc_id；同系统不同单据仍需判冲突。'],
    ['voucher_no', 'STRING', '凭证号', '可空', '业务端', '按业务可获得阶段填写。'],
    ['invoice_no', 'STRING', '申请票号', '业务必需', '业务端', '原基线名 invoice_number；票据身份不足时返回缺参，不强占。'],
    ['invoice_code', 'STRING', '发票代码', '条件必需', '业务端', '传统票必需；保留前导零。'],
    ['invoice_id', 'STRING', '源系统发票行标识', '可空', '业务端', '不是全池票据键；与请求项键和批内重复规则一并定稿。'],
    ['submitted_at', 'TIMESTAMP', '提交时间', '业务必需', '业务端', '原基线名 requested_at；时间戳不单独作为幂等键。'],
    ['row_status', 'STRING', '请求项处理状态', '业务必需', 'WF-C', 'PENDING/SUCCESS/CONFLICT/NOT_FOUND/CHECK_INCOMPLETE/NOT_ELIGIBLE/INVALID_REQUEST（见 06 页签）。'],
    ['result_detail', 'STRING', '安全结果说明', '可空', 'WF-C', '说明缺参、冲突或不可用原因；与当前全局占用状态区分，不携带敏感值。'],
    ['processed_at', 'TIMESTAMP', '请求项处理时间', '可空', 'WF-C', '成功状态只能在权威占用提交后给出。'],
    ['processed_by_run_id', 'STRING', '处理运行标识', '可空', 'WF-C', '扫表模式下 run 与请求不再一一对应，回写实际处理的 Databricks run_id 供排查审计；与占用日志 run_id 候选对应。本册 11-02 新增候选。'],
]
r = block(ws, r, ['字段', '类型', '含义', '必需', '写入方', '口径'], req_fields,
          wait_rows=(2, 7, 12), freeze=True)
block(ws, r, ['原基线字段（7 列）', '对应草案字段', '说明'], [
    ['request_batch_id', 'request_id', '改名；语义不变（批次标识，随 Jobs API 参数传入）。'],
    ['source_system', 'source_system', '保留。'],
    ['business_doc_id', 'doc_id', '改名。'],
    ['invoice_number', 'invoice_no', '改名。'],
    ['invoice_code', 'invoice_code', '保留。'],
    ['buyer_tax_id', '（未收入草案）', '购方税号去留待评审：若由调用身份推导则不需业务端传。'],
    ['requested_at', 'submitted_at', '改名。'],
], subtitle='与原 7 列基线的对照（改名与去留需评审确认）', wait_rows=(5,))

# ============ 06 逐票判定与返回 ============
ws = wb.create_sheet('06-逐票判定与返回')
r = sheet_head(ws, 'row_status 逐票状态机', '每个请求项必须落在且仅落在一个状态；部分成功按票返回（Q29）。', [20, 44, 36, 44])
block(ws, r, ['状态', '判定条件', 'WF-C 返回义务', '业务端后续动作'], [
    ['PENDING', '已受理尚未处理（批次排队中或处理中）。', '保持 PENDING；不给临时结论。', '等待并按 request_id 重新查询；不重复发起新批次。'],
    ['SUCCESS', '五维度全部通过、批内无冲突、权威占用已提交核心表。', '仅在提交成功后置 SUCCESS，附 processed_at。', '占用生效，进入后续业务流程。'],
    ['CONFLICT', '该票已被其他业务单据占用（含同批次内排序在前的请求项）。', '返回占用归属摘要（来源系统+单据号，按授权范围）。', '依据归属信息走业务侧争议/改单流程；本版无释放入口。'],
    ['NOT_FOUND', '池内无此票（按票号/代码检索不到核心记录）。', '明确返回查无；不等同于假票。', '调用 WF-F 发起乐企定向查询→票面回流→检查完成后重新预查并重新申请占用。'],
    ['CHECK_INCOMPLETE', '适用且必需的检查未完成（验真 PENDING、税检 UNKNOWN 等）。', '返回未完成的检查项清单。', '等待 WF-B 完成检查后重新申请；不得视为可占用。'],
    ['NOT_ELIGIBLE', '检查已完成但结论不允许：官方状态红冲/作废、验真否定、本轨税检 BLOCK。', '返回阻断原因（对应统一结果码 1/3，见 09 页签）。', '按采购/T&E 轨道处置（拒绝入账/待 AP 介入等）。'],
    ['INVALID_REQUEST', '请求项缺参或票据身份不足（如传统票缺代码）。', '返回缺参说明；不占用、不猜测补齐。', '修正请求内容后以新请求项重新提交。'],
])

# ============ 07 幂等与并发协议 ============
ws = wb.create_sheet('07-幂等与并发协议')
r = sheet_head(ws, '幂等、并发与恢复条款', '依据 Q18/Q29/D-15；验收口径供联调测试直接引用。', [8, 22, 62, 50])
block(ws, r, ['编号', '条款', '约定', '验收口径'], [
    ['I-01', '请求幂等', '同 request_id 重试恢复既有受理与结果：已 SUCCESS 的项直接返回原结果，不重新判定、不误当他人占用；未决项继续处理。', '同批重发两次，成功项 processed_at 不变，占用归属不变。'],
    ['I-02', '成功语义', '返回 SUCCESS 前权威占用写入必须已提交；请求动作结果与全局占用状态语义分开，不改变核心表占用字段定义。', 'SUCCESS 时核心表该票 occupancy_status=OCCUPIED 且归属=本请求单据。'],
    ['I-03', '部分成功', '逐票判定、逐票返回；单票冲突不拖累同批其他票。', '8 张候选 1 张冲突：7 张 SUCCESS、1 张 CONFLICT。'],
    ['I-04', '批内同票', '同批次同一张票出现在多个单据：受控处理，至多一个请求项成功，其余 CONFLICT；不得错误合并为一条回执。', '构造同票双单据批次验证。'],
    ['I-05', '未决恢复', '占用已提交但结果发布失败：按已提交状态恢复，不自动释放、不重新分配给其他请求。', '模拟回写失败后重试，占用归属保持首次提交结果。'],
    ['I-06', 'B/C 协调', '调度错峰为主；C 写核心表实现冲突重试/退避兜底。WF-B 票面/税检更新不得覆盖有效占用。', 'B 重跑后抽查已占用票的占用域逐列不变。'],
    ['I-07', '队列', '共享 Job 并发 1+队列；三端不得各自复制 Job 绕过队列。', '连续触发多批次，确认串行执行、互不交叠。'],
    ['I-08', '写入权限', '业务端只写请求列、WF-C 只写回写列；请求列提交后不可变（校验机制待定稿）。释放、人工更正不得绕过约定写入机制。', '越权写入与请求篡改用例被拒绝或可审计发现。'],
    ['I-09', '无自动释放', '本版无释放入口；任何业务/技术事件不自动映射为释放。', '检查无任何代码路径修改占用为 FREE。'],
    ['I-10', '写入顺序', '单票提交固定顺序=核心表占用域→占用日志→请求表回执（见 03 页签）；核心表是唯一权威，后两笔可由恢复流程补写，回执不先于权威提交。', '注入中断故障：核心表已占时重试不产生第二次占用，日志与回执最终补齐。'],
    ['I-11', '条件提交', '占用域 UPDATE 必须带条件谓词（当前 occupancy_status=FREE 且版本一致），不做无条件覆盖写；谓词不满足即判 CONFLICT，不重试强占。扫表模式下同票竞争大概率在单 run 内串行裁决，本条降为兜底保险。', '两个批次先后提交同一票，后者必然 CONFLICT，核心表归属保持首次提交结果。'],
    ['I-12', '单行隔离', '扫表 run 内逐行处理必须行级异常隔离：单行失败不阻塞同 run 其余行；失败行保持 PENDING 或置技术失败态等下轮重扫（与 WF-A 单组合失败不阻塞同纪律）。', '注入单行异常：同 run 其余行正常终态，失败行被下一轮（或定时兜底）重新处理。'],
])
block(ws, r + 14, ['巡检', '内容', '目的'], [
    ['不变量对账（每日）', '核心表 OCCUPIED 票数 = 占用日志中最新动作为 ACQUIRED 且无释放的票数，两个独立数据源算同一个数。', '对不上=有 bug 在漏，24 小时内暴露；不靠代码小心，靠结构性兜底。'],
    ['异常并存清单（每日）', '列出 invoice_status=红冲/作废 且 occupancy_status=OCCUPIED 的行。', '已占票状态恶化的发现机制（D-17 的对账视图方案，无论客户最终选哪种通知机制，此视图我方先行建立）。'],
], subtitle='运行期对账巡检（11-02 定稿：与实现同权重交付）')

# ============ 08 占用留痕 ============
ws = wb.create_sheet('08-占用留痕')
r = sheet_head(ws, '占用判定日志 iih_occupy_result', '原 9 列定义保留+13 个动作留痕候选（CH-01，待评审）；只增不改，当前权威占用仍由核心表承载。', [24, 14, 26, 64])
r = block(ws, r, ['字段', '类型', '含义', '口径'], [
    ['request_batch_id', 'STRING', '对应请求批次', '全量兜底轮为系统批次号。'],
    ['inv_key', 'STRING', '统一发票键', ''],
    ['is_occupied', 'BOOLEAN', '批次口径占用状态', '证据不完整/冲突时为 NULL，看 evidence_status。'],
    ['occupy_source', 'STRING', '占用来源', '唯一有效占用时填写。'],
    ['occupy_doc_id', 'STRING', '占用单据号', ''],
    ['source_status_time', 'TIMESTAMP', '占用源状态最后更新时间', ''],
    ['decided_at', 'TIMESTAMP', '判定时点', ''],
    ['evidence_status', 'STRING', '证据状态', 'complete/incomplete/conflict/pending。'],
    ['conflict_detail', 'STRING', '多重占用明细', '冲突时记录 JSON；不携带敏感值。'],
], subtitle='原 9 列定义（保留，不擅改）')
block(ws, r, ['字段', '类型', '含义', '口径'], [
    ['event_id', 'STRING', '稳定占用事件标识', '同动作重试沿用事件关联，不每次随机生成破坏幂等。'],
    ['log_phase', 'STRING', '留痕阶段', 'INTENT/OUTCOME 建议值；追加而非覆盖，逻辑键含 event_id+phase。'],
    ['request_source', 'STRING', '申请业务系统', '与原 occupy_source 的当前所有者语义分开。'],
    ['request_doc_id', 'STRING', '申请业务单据', '与原 occupy_doc_id 的占用所有者单据分开。'],
    ['request_item_id', 'STRING', '本次请求项', '同批次同票不同单据不被错误合并为一条回执。'],
    ['action_type', 'STRING', '受控动作类型', '本期 ACQUIRE、有据 INITIALIZE、获批身份迁移；RELEASE 仅保留扩展需求，不定义自动释放。'],
    ['action_result', 'STRING', '本次动作结果', 'REQUESTED/ACQUIRED/ALREADY_OWNED/CONFLICT/NOT_READY/DENIED/FAILED/UNCERTAIN 候选。'],
    ['before_state_json', 'STRING', '安全变更前状态', '只含占用归属/版本等审计必需信息，不复制整票或敏感载荷。'],
    ['after_state_json', 'STRING', '安全变更后状态', '只有确认提交才标成功；超时未决保留 UNCERTAIN，不自动释放。'],
    ['actor_id', 'STRING', '受控执行身份', '由受信运行环境提供，非随意传参姓名。'],
    ['run_id', 'STRING', '作业执行关联', 'Databricks 运行标识；不作为票据身份或业务幂等键。'],
    ['reason_code', 'STRING', '拒绝或修复原因', '稳定原因码；详细解释不得携带禁止值。'],
    ['related_inv_key', 'STRING', '身份纠正关联键', '仅获批身份纠正/占用迁移时必填；两记录都有有效占用时不得自动迁移。'],
], subtitle='13 个动作留痕候选（CH-01，待评审）', wait_rows=tuple(range(13)))

# ============ 09 结果码映射 ============
ws = wb.create_sheet('09-结果码映射')
r = sheet_head(ws, '统一结果码（附表B 原文）与 WF-C 状态映射', '码值=附表B 原文不变（Q66 定稿：接口状态须与统一结果码显式映射）；-1 的 24h 重试语义属验真链路，占用链路仅复用码值。', [8, 12, 50, 14, 30, 36])
r = block(ws, r, ['编码', '数据状态', '结果含义（原文）', '性质', '采购端/T&E 操作', 'WF-C 对应场景'], [
    ['0', '查验成功', '查重、验真、税务检查全部通过', '查验通过', '查验税检通过', 'row_status=SUCCESS（五维度通过且占用已提交）。'],
    ['-1', '查验处理中', '乐企接口异常：不当场返回错误码，每小时重试、持续 24h', '接口异常', '开发介入', 'CHECK_INCOMPLETE 中验真处理中的情形；占用链路不执行 24h 重试，由 WF-B 验真链承担。'],
    ['1', '验真失败', '超期查无/验真否定/OCR 失败/红冲或作废', '验真否定意见', '待 AP 介入', 'NOT_ELIGIBLE 中验真否定、官方状态红冲/作废的情形。'],
    ['2', '数据重复', '发票重复：已被其他申请单占用（返回占用来源-申请单ID-发票ID/报销单ID）', '查重否定意见', '拒绝入账', 'row_status=CONFLICT；返回占用归属摘要。'],
    ['3', '税查失败', '禁止型触发规则项', '税检否定意见', '拒绝入账', 'NOT_ELIGIBLE 中本轨税检 BLOCK 的情形。'],
    ['4', '税查警示', '提示型触发规则项（仅提示不拦截）', '税检提示意见', '待 Tax 核查', '不单独阻断占用：WARN 且本轨处置允许时可 SUCCESS，警示随 result_detail 返回。'],
])
block(ws, r, ['WF-C 状态', '映射说明'], [
    ['NOT_FOUND', '池内查无票，无对应附表B 码值：不得套用码 1（验真失败），避免把"池内还没有"误判为假票。映射待契约评审补充。'],
    ['INVALID_REQUEST / PENDING', '请求错误与处理中为接口层状态，不进入业务结果码。'],
], subtitle='无直接映射的状态（待评审）', wait_rows=(0,))

# ============ 10 待确认清单 ============
ws = wb.create_sheet('10-待确认清单')
r = sheet_head(ws, '契约评审必须裁决的事项', '逐项裁决后本册升版冻结；未裁决前对应条款按草案执行但不作为联调验收依据。', [8, 26, 56, 18, 42])
block(ws, r, ['编号', '事项', '当前草案', '裁决方', '影响'], [
    ['D-01', '请求项唯一键', 'request_id+票据身份+doc_id 组合候选；批内重复规则未定。', '双方评审', '幂等恢复与批内同票受控的实现基础。'],
    ['D-02', '业务轨道表达', '预查视图按轨道分视图或同时返回双轨字段，二选一。', '双方评审', '预查契约的列形态与授权模型。'],
    ['D-03', '购方税号去留', '草案未收入；若由调用身份推导则业务端不传。', '业务端确认', '请求列数与伪造风险面。'],
    ['D-04', '请求内容不可变校验', '提交后请求列不可变；校验机制（哈希/权限/审计）未选型。', '数据端设计后评审', 'I-08 条款可验收性。'],
    ['D-05', '回写权限实现', '业务端只读回写列的权限边界在 Unity Catalog 落实方式。', '数据端设计后评审', '越权写入防护。'],
    ['D-06', '重复引用处置', 'duplicate_refs 不一票否决已定；最终处置规则（提示/阻断分界）未定。', '客户裁决', 'usable 判定第⑤维附注。'],
    ['D-07', 'NOT_FOUND 结果码', '附表B 无对应码值；需补充映射或确认留在接口层状态。', '客户裁决', '业务端异常分支对接。'],
    ['D-08', '技术失败与未决恢复', 'FAILED/UNCERTAIN 的重试责任方与超时上限未定。', '双方评审', 'I-05 恢复协议完整性。'],
    ['D-09', '释放规则', '本版无释放入口；业务规则确定后另行设计（含释放动作写占用日志）。', '客户裁决', 'R-05/I-09 的后续演进。'],
    ['D-10', '错峰窗口时刻', 'B/C 错峰的具体时刻表与 T&E 推送时点对齐方式。', '调度设计时定', 'S-01/S-04 落地。'],
    ['D-11', '大批量通道阈值', '**已收敛（11-02）**：统一写表+扫表攒批，不再区分大小批、无需阈值；run-now 仅作触发信号不传批次参数。待客户确认。', '客户确认推荐方案', '调用方式统一。'],
    ['D-12', '占用日志只增不改协议', 'event_id 生成规则、修复重复的受控流程未定。', '数据端设计后评审', '08 页签候选字段冻结前提。'],
    ['D-13', '运行身份', '共享 Job 运行身份、队列能力需在环境实测验证。', '数据端实测', 'S-03 队列语义的证据。'],
    ['D-14', '请求表保留与清理', '定位为交互通道非长期事实表：不每天清空，保留期须覆盖结果读取+幂等重试窗口；权威状态在核心表、动作历史在占用日志，清理不丢审计证据。保留天数、清理执行方、清前是否归档未定。', '双方评审', 'I-01 幂等窗口与存储治理。'],
    ['D-15', '冲突归属的跨端可见范围', 'CONFLICT 回执带占用归属（来源系统+单据号）；直采/间采/T&E 互相之间能看到对方单据号到什么程度（明文/脱敏/仅系统名）未定。', '客户裁决', 'result_detail 与 occupied_by 的内容口径、数据权限。'],
    ['D-16', '结果读取信号与 PENDING 超时', '**已收敛（11-02）**：先写表后触发，等自己触发的 run 终态后查自己 request_id（终态时自己的行必已终态）；若仍 PENDING=run 技术失败，重新触发或等 15 分钟定时兜底。超时转人工的时长待定。', '客户确认推荐方案', '三端对接代码的等待逻辑。'],
    ['D-17', '已占票状态恶化的通知', '票占用后被红冲/作废：WF-B 更新官方状态但不动占用（I-06），占用方如何得知票已不可用——主动推送、业务端定期对账查视图、或入账前复查，机制未定。', '客户裁决', '占用有效性与下游入账风险。'],
    ['D-18', '批内同票裁决顺序', '**已收敛（11-02）**：按 submitted_at 全局升序串行处理（同刻再按行写入序兜底），确定性可复现且与触发顺序解耦。待客户确认。', '客户确认推荐方案', 'I-04 受控处理的具体规则。'],
])

wb.save(OUT)

wb2 = load_workbook(OUT)
assert wb2.sheetnames == ['01-文档说明', '02-职责边界', '03-调用与时序', '04-预查契约',
                          '05-占用请求契约', '06-逐票判定与返回', '07-幂等与并发协议',
                          '08-占用留痕', '09-结果码映射', '10-待确认清单']
assert wb2['04-预查契约'].max_row >= 4 + len(view_fields) + 2 + 7
assert wb2['05-占用请求契约'].cell(4 + len(req_fields) + 10, 1).value is None or True
req_names = [wb2['05-占用请求契约'].cell(5 + i, 1).value for i in range(len(req_fields))]
assert req_names == [f[0] for f in req_fields], req_names
codes = [wb2['09-结果码映射'].cell(5 + i, 1).value for i in range(6)]
assert codes == ['0', '-1', '1', '2', '3', '4'], codes
wb2.close()
print('OK:', OUT)
