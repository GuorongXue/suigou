# -*- coding: utf-8 -*-
"""生成技术设计，并为架构图及演示稿提供共用的分层和作业清单。"""
import argparse
from io import BytesIO
from pathlib import Path
import sys

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT / '02-我方产出'
OUT = OUTPUT_DIR / '艺康发票池-数据端详细技术设计-V2.2.docx'
FIG = OUTPUT_DIR / '艺康发票池-分层流向图.png'
VERSION = 'V2.2'

LAYERS = [
    ('STG', '安全贴源', '过滤后的结构化数据、来源定位与批次信息', '结构解析与业务转换分离；作为下游重跑起点'),
    ('CSTG', '标准化', '统一字段、票种、税率、机构及状态', '保留来源与质量标记；不在此裁决跨来源占用'),
    ('DWD', '整合模型', '发票头、明细、扩展及版本关联', '同票归并；按已发布模型版本读取'),
    ('DWS', '结果服务', '发票视图、占用结果、税检结论与批次状态', '对外提供稳定字段；内部表不直接开放'),
]
JOBS = [
    ('WF-A', '乐企采集', 'T+1 定时', '接口调用、内存解析过滤、写安全 STG 与采集台账', '只做抽取；不执行标准化与合规检查'),
    ('WF-B', '池内处理', '采集或 STG 批次就绪后触发', '标准化、同票整合、税检、版本发布', '唯一的整合模型写入作业'),
    ('WF-C', '共享发票能力', '上游 Job 经 Workflow/Task 衔接触发', '查重、占用登记（先到先得）、验证兜底、汇总结果', '并发度 1 串行执行；不写回上游系统'),
    ('WF-D', '历史导入', '按文件批次触发', '检查文件、结构解析、过滤后写 STG', '后续标准化与整合交由 WF-B'),
    ('WF-E', '对账与补偿', '定时', '采集覆盖、数据质量、来源差异分析；登记补跑', '复用 WF-A / WF-B / WF-C 的处理逻辑'),
]
EXISTING_TABLES = [
    ('DWD', 'iih_invoice_header', '发票头；以 inv_key 识别业务票，补充 model_version'),
    ('DWD', 'iih_invoice_item', '票内明细；inv_key + model_version + 行标识'),
    ('DWD', 'iih_invoice_ext', '特定业务扩展；与同版票头关联，只保留安全字段'),
    ('CSTG', 'iih_invoice_status_chain', '权威状态观测历史；区分业务生效时间与采集时间'),
    ('DWS', 'iih_occupy_request', '批次请求明细；补充 request_item_id 与请求摘要'),
    ('DWS', 'iih_occupy_result', '逐请求行判定结果；补充判定版本与证据时点'),
    ('DWS', 'iih_tax_check_hit', '税检命中明细；关联检查批次与规则版本'),
    ('DWS', 'iih_check_log', '查验过程记录；仅记录允许留存的证据与结果'),
    ('REF', 'iih_ref_org', '税号、Company Code、平台编号及有效范围'),
    ('REF', 'iih_ref_fplx', '请求票种、票面票种和 T&E 原值的显式映射'),
    ('REF', 'iih_ref_tax_rule', '规则编号、适用轨道、处置级别、版本与启用状态'),
    ('REF', 'iih_ref_result_code', '业务结果码；与接口 returncode 分开管理'),
    ('REF', 'iih_ref_tax_rate', '客户税率表字段、适用范围、有效期及参考版本'),
    ('OPS', 'iih_ops_ingest_batch', '包级采集台账；补充尝试版本、写入状态及计数'),
    ('OPS', 'iih_ops_file_registry', '文件摘要、来源定位、解析状态与对账结果'),
]
PROPOSED_TABLES = [
    ('STG', 'iih_stg_leqi_record', '一条过滤后的接口票记录；保留安全嵌套载荷'),
    ('STG', 'iih_stg_excel_row', '一条过滤后的工作表记录；文件摘要 + sheet + 原始行号'),
    ('STG', 'iih_stg_te_invoice', 'T&E 发票白名单投影；来源主键 + 来源版本'),
    ('OPS', 'iih_ops_watermark', '按来源对象保存已提交水位及本批上下界'),
    ('OPS', 'iih_ops_request', '请求受理、运行与结果发布状态；幂等请求登记'),
    ('OPS', 'iih_ops_publish_batch', '记录已发布 inv_key / model_version 与批次关系'),
    ('DWS', 'iih_tax_check_run', '记录检查完成状态，含无命中、未执行与失败情形'),
]
STANDARD_VIEWS = ['v_iih_invoice_header_std', 'v_iih_invoice_item_std', 'v_iih_invoice_ext_std']
SERVICE_VIEWS = ['v_iih_invoice_current', 'v_iih_tax_check_current', 'v_iih_occupy_result', 'v_iih_request_status']
TE_APPROVAL_ROWS = [
    ('已审批并在审计审核中 / 已审批 并在审计审核中 / Approved & In Accounting Review', 2002, 'APPROVED_IN_REVIEW'),
    ('Approved & In Accounting', 101, 'APPROVED_IN_ACCOUNTING'),
    ('已审批 / 已批准 / Approved', 210, 'APPROVED'),
    ('未提交', 1, 'DRAFT'),
]
TE_PAYMENT_ROWS = [
    ('未支付 / Not Paid', 2298, 'UNPAID'),
    ('已安排付款', 6, 'SCHEDULED'),
    ('已支付 / Paid', 10, 'PAID'),
]
TBD = [
    ('01', '作业触发与权限', '上游 Job 触发共享 Workflow 的方式（run_job_task 等）、运行身份、请求表写入与结果读取授权。'),
    ('02', '请求传递方式', '票清单经任务参数还是请求表传递；容量分界按序列化大小及平台限制确认。'),
    ('03', '数据保留', '安全 STG、检查证据、请求及结果表的保留、清理和访问期限。'),
    ('04', '排队与超时', '共享 Workflow 并发度 1 的队列深度、等待超时、失败重试与告警处理。'),
    ('05', '占用释放与归并', '先到先得已确认；释放条件、退回处理、冲突处置及本单据排除规则待定。'),
    ('06', '表落位与命名', '逻辑四层对应的物理 schema；增补对象及 v0 DDL 的修订确认。'),
    ('07', '税率参考数据', '全量覆盖、机构语义、有效期、税率/征收率适用条件、特殊税制及空值。'),
    ('08', '生产同步节奏', 'T&E 与业务源的生产同步频率、可见延迟和新鲜度要求。'),
    ('09', '变更捕获', 'updated_at 是否覆盖全部更新、时区、迟到及删除/解绑机制；是否提供变更流。'),
    ('10', '状态与匹配字典', '审批、付款、match_status 值全集；退回、取消和重新提交的真实语义。'),
    ('11', '直采与间采输入', '权威状态表或回传数据集；生效/释放时点、业务单据键、事件ID、状态时间及版本字段。'),
    ('12', '历史文件', '清除敏感值后的真实文件、上传路径、覆盖期间、分组结构及拆分清单。'),
    ('13', '工程接入', 'ADO 仓库、DAB 发布、网络及依赖；直调接口与现有采集框架的适配。'),
    ('14', '服务字段与结果码', '逐项状态和总体结果码的映射、优先级、过期规则、调用方权限与异常处理。'),
    ('15', '单张查验', '接口必填项、返回内容、频控、超时和异步完成条件。'),
    ('16', '税务状态刷新', '是否纳入本期及其范围、频率；未确认前不安排主动全池扫描。'),
    ('17', '增量包语义', '多包终止标志、包稳定性、日期窗口边界、同日追加和空结果回看策略。'),
    ('18', '方案范围', 'fin_ai 与本项目的边界；不因文档并存增加 OCR、门户或业务回写。'),
    ('19', '作业运行参数', 'T+1 批次的具体时刻、补偿频率、队列及运行资源配置。'),
    ('20', '安全字段策略', '字段白名单、递归过滤、自由文本处理、未知字段处置及日志/运行时检查。'),
    ('21', 'T&E 唯一键缺失调查', 'invoice_unique_key 约 74% 为空的原因（OCR/流程/规则），以及联合键在缺字段时的处理。'),
    ('22', '来源差异分析规则', 'T&E 有而乐企没有的电子发票的识别口径、异常标记与原因分类（时间差/规则/业务）。'),
]


def load_tax_rules():
    path = OUTPUT_DIR / '艺康发票池-税检规则与结果码.xlsx'
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(workbook['01-税检规则14条'].iter_rows(min_row=5, max_row=18, max_col=9, values_only=True))
        rules = [dict(no=int(row[0]), rule=str(row[1]), object=str(row[3]), purchase_type=str(row[5]), purchase_action=str(row[6]), te_type=str(row[7]), te_action=str(row[8])) for row in rows]
    finally:
        workbook.close()
    assert [rule['no'] for rule in rules] == list(range(1, 15))
    assert rules[0]['purchase_type'] == '禁止型' and rules[0]['te_type'] == '提示型'
    assert rules[10]['purchase_type'] == '提示型' and rules[10]['purchase_action'] == '拒绝入账'
    assert rules[5]['te_action'] == rules[13]['te_action'] == '不启用'
    return rules


def text_of(document):
    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    for current_table in document.tables:
        paragraphs.extend(cell.text for row in current_table.rows for cell in row.cells)
    return '\n'.join(paragraphs)


def build_document(figure=True):
    document = Document()
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin, section.bottom_margin = Cm(2), Cm(1.9)
    section.left_margin, section.right_margin = Cm(2.1), Cm(2.1)
    section.header_distance, section.footer_distance = Cm(0.8), Cm(0.9)
    for style_name in ('Normal', 'Heading 1', 'Heading 2', 'Heading 3', 'List Bullet'):
        style = document.styles[style_name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
    normal = document.styles['Normal']
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.line_spacing = 1.2
    for name, size in [('Heading 1', 20), ('Heading 2', 13), ('Heading 3', 11)]:
        document.styles[name].font.size = Pt(size)
        document.styles[name].font.color.rgb = RGBColor.from_string('184B49')
    header = section.header.paragraphs[0]
    header.text = '艺康 Ecolab  /  发票池数据端技术设计'
    header.runs[0].font.size = Pt(9)
    header.runs[0].font.color.rgb = RGBColor.from_string('64716F')
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run('技术评审稿  |  ' + VERSION + '  |  ')
    page_number = OxmlElement('w:fldSimple')
    page_number.set(qn('w:instr'), 'PAGE')
    footer._p.append(page_number)
    for run in footer.runs:
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor.from_string('64716F')

    def heading(level, title):
        document.add_heading(title, level=level)

    def paragraph(value, bold=False):
        current = document.add_paragraph()
        current.add_run(value).bold = bold
        return current

    def bullets(values):
        for value in values:
            document.add_paragraph(value, style='List Bullet')

    def table(headers, rows, widths):
        current = document.add_table(rows=1, cols=len(headers))
        current.autofit = False
        for index, width in enumerate(widths):
            current.columns[index].width = Cm(width)
        repeat = OxmlElement('w:tblHeader')
        current.rows[0]._tr.get_or_add_trPr().append(repeat)
        for row_index, values in enumerate([headers] + list(rows)):
            row = current.rows[0] if row_index == 0 else current.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
            for index, value in enumerate(values):
                cell = row.cells[index]
                cell.width = Cm(widths[index])
                cell.text = str(value)
                shading = OxmlElement('w:shd')
                shading.set(qn('w:fill'), 'E9F1EF' if row_index == 0 else ('F6F8F8' if row_index % 2 else 'FFFFFF'))
                cell._tc.get_or_add_tcPr().append(shading)
                for current_paragraph in cell.paragraphs:
                    current_paragraph.paragraph_format.space_before = Pt(4)
                    current_paragraph.paragraph_format.space_after = Pt(4)
                    current_paragraph.paragraph_format.line_spacing = 1.1
                    for run in current_paragraph.runs:
                        run.font.size = Pt(9.5)
                        run.bold = row_index == 0
        document.add_paragraph().paragraph_format.space_after = Pt(0)
        return current

    def page(title):
        document.add_page_break()
        heading(1, title)

    paragraph('技术方案 / 架构与实施设计')
    document.add_paragraph().paragraph_format.space_after = Pt(60)
    cover = document.add_paragraph()
    cover.add_run('艺康发票池\n数据端技术设计').font.size = Pt(30)
    paragraph('数据接入与分层处理\n表模型与更新策略\n作业编排与下游对接')
    paragraph(VERSION + '  技术评审稿', True)
    paragraph('本版按 10-22 方案设计澄清会结论修订：采集由 Databricks 直调乐企接口，增量按 T+1 每日一批；抽取与合规检查分属不同作业；'
              'T&E、直采、间采均为 Databricks 内 Job，经 Workflow/Task 衔接调用发票池共享能力；占用采用串行先到先得。')
    paragraph('接口响应在内存解析、敏感字段过滤后直接写入 STG，不设置原始报文存储层。')
    paragraph('未确认参数以“待补充”列示；流程和表结构为设计方案，不代表已部署或已验收。')

    page('1  总体架构')
    paragraph('接入作业在写入前完成安全处理。过滤后的数据按 STG、CSTG、DWD、DWS 四个逻辑层流转；参考数据与运行台账独立支撑各层。')
    if figure:
        document.add_picture(str(FIG), width=Cm(16.8))
    table(['逻辑层', '主要产物', '职责边界'], [(name + ' ' + label, output, boundary) for name, label, output, boundary in LAYERS], [3.0, 6.8, 7.0])
    paragraph('物理落位暂按 cdp_dev.stg 规划，最终 schema 与命名按客户规范确认（TBD-06）。逻辑分层不等于已经建立四套物理 schema；迁移仍需重验授权、依赖、作业配置与数据。')

    page('2  接口接入与安全边界')
    heading(2, '2.1 乐企响应直接进入安全 STG')
    table(['步骤', '处理', '结果'], [
        ('1 请求', '按税号、票种、归集日期及包号发起接口调用。', '仅登记请求标识和必要参数。'),
        ('2 解码', '在接入进程内存中进行 base64 解码、gzip 解压和 JSON 解析。', '未过滤内容不进入 Spark DataFrame。'),
        ('3 过滤', '按白名单输出字段；递归处理对象、数组、扩展要素与自由文本。', '删除禁止留存值；未知字段不自动入库。'),
        ('4 校验', '检查允许字段、敏感残留及报文结构；策略不明确时阻断相关记录。', '异常只记安全元数据，不保存原文。'),
        ('5 入表', '安全数据直接写 iih_stg_leqi_record，附来源、批次和策略版本。', '一次写入完成后才标记采集成功。'),
        ('6 下传', '后续 Task 仅接收批次号和表中安全数据的位置。', '不通过 Task 参数或输出传递原包。'),
    ], [1.6, 9.0, 6.2])
    heading(2, '2.2 禁止留存的载体')
    paragraph('gzip/base64 不属于加密。接口原包及未过滤内容不得写入对象存储、DBFS/Volume、driver 临时文件、缓存、检查点、Notebook 输出或错误日志。HTTP 调试、响应正文打印和异常对象序列化必须关闭。')
    paragraph('身份证号等禁止字段不建列、不留值，也不得转存到 sanitized_payload_json、备注、审计证据或错误详情。自由文本必须执行批准的策略；无法保证时整字段不保留（TBD-20）。')
    paragraph('运行时限制也是验收内容：未过滤数据只在有界内存中处理；限制单包大小与解压后大小，确认无临时写盘、溢写或转储。不能把“代码未主动保存”作为不落地的唯一证明。')

    page('3  历史 Excel 与 T&E 接入')
    heading(2, '3.1 Excel：结构解析发生在进入 STG 之前')
    table(['环节', '处理约定'], [
        ('文件交接', '客户上传前清除禁止留存值。原有 manual/invoice_intelligence_hub/initial_data 仅作为输入交接位置，不作为本方案的数据分层或原始归档层。'),
        ('解析过程', '按存在的 sheet 及组号遍历，识别票头、明细、特定业务和合计行。仅做结构拆解与安全过滤，不在此执行税率判断或业务归并。'),
        ('STG 记录', '保存安全列值、单元格类型/必要格式、文件摘要、sheet 名、原始行号和记录类型。日期及数值的序列化规则需明确，避免以显示文本冒充原值。'),
        ('异常与对账', '合计行用于对账而非发票记录。禁止记录敏感单元格值；文件不符合交接要求时停止导入并通知提供方，不复制问题原文件。'),
    ], [2.6, 14.2])
    paragraph('实测边界：容器与 manual 可列出，但约定项目目录返回 404；尚未验证目标文件读取权限、文件内容或完整性。不能据此断定文件未上传到任何位置。真实文件及范围清单待补充（TBD-12）。')
    heading(2, '3.2 T&E：源表不改写，按用途读取')
    bullets([
        '定位（澄清会确认）：乐企主要覆盖电子发票，T&E 补充乐企未覆盖的非电子发票，目标是形成完整的发票池；完整性与验证解耦——先保证该进池的票进池，再按票种执行验证。',
        'T&E 有而乐企没有的电子发票不能忽略：标记为异常并分析原因（时间差/规则/业务），识别口径待确认（TBD-22），由 WF-E 差异分析承接。',
        '票面入池：从 te_r_invoice 显式选择批准列，排除 traveler_id_no 等字段后形成安全投影，按来源版本写 STG；禁止 SELECT * 后再删除。',
        '占用处理：按本次请求涉及的发票/单据，读取 invoice、report_header、report_item、match 的必要字段；不依赖票面入池水位。',
        'support_attachment 仅按批准用途读取结构化元数据，不全量读取 content；pipeline_error_log 仅用于诊断，不是票面输入。',
        '现有唯一键约 74% 为空，不宜直接作统一键，缺失原因待调查（TBD-21）；联合键（号码+代码+购方税号）仍需检查空值、有效性及重复后才能归并。',
    ])

    page('4  分层处理与对象职责')
    table(['层', '处理内容', '对象及使用方式'], [
        ('STG', '安全贴源、来源定位、批次留痕。业务规则变化时不重复请求接口。', '建议新增乐企记录、Excel 行、T&E 发票投影三张表；保留期限待补充。'),
        ('CSTG', '统一字段、金额/税率类型、机构、票种、状态；记录不完整和未识别项。', '优先以三张标准化视图表达票头/明细/扩展；需要物化时再评估。状态历史单独存表。'),
        ('DWD', '识别同票、选择来源、合并完整版本；票头与子表使用一致 model_version。', '沿用 iih_invoice_header / item / ext；字段级来源与版本元数据需补充。'),
        ('DWS', '输出已发布票面、版本有效的税检结论、占用判定及请求状态。', '提供四类服务视图；请求和结果均可按批次定位。'),
    ], [2.0, 7.5, 7.3])
    heading(2, '4.1 标准化规则')
    bullets([
        '编码按字符串处理，保留前导零；保留来源值与映射版本，不用模糊关键词把未知票种自动归类。',
        '税率采用十进制定点数；数值、百分号文本和集合型参考值分别解析。免税、不征税、零税率分别保留，不互相等同。',
        '状态先规范空格与大小写，再按已确认字典映射；已安排付款与已支付分别保留。未知值为 UNKNOWN，不默认释放。',
        '购方机构、日期及金额校验生成质量标记。缺购方税号不直接拼统一键，不将所有空值票合并到同一个键。',
        '字段保全以安全策略为前提；JSON 扩展只能保存过滤后允许留存的内容。',
    ])

    page('5  统一模型与关联关系')
    heading(2, '5.1 业务键与记录粒度')
    paragraph('数电票按发票号码与购方税号识别；纸质票增加发票代码。建议对有版本标记的规范化字段元组生成 inv_key，保留组成字段并检查碰撞。不是无分隔符的简单字符串拼接。特殊票种和缺字段场景单列待确认。')
    table(['对象', '粒度/关联', '设计目的'], [
        ('票头', 'inv_key + model_version；服务视图每票一条当前已发布版本。', '区分同票来源补全与真正新增发票。'),
        ('明细', '同版票头 1:N 明细；行标识仅在本票版本内有效。', '保存一票多项，不将头部金额重复累计。'),
        ('特定业务扩展', '同版票头 1:N 类型记录；类型 + 行标识定位。', '异构字段隔离；安全 JSON 与判定列并存。'),
        ('官方状态历史', '同一 inv_key 可有多次状态观测。', '查询观测历史；不把采集时间当业务发生时间。'),
        ('请求与判定', '一个批次多行；request_item_id 关联逐行结果。', '相同发票可能出现在不同请求单据中，不以 inv_key 独占结果键。'),
    ], [2.8, 7.0, 7.0])
    heading(2, '5.2 约束及补充元数据')
    paragraph('Delta 中的业务唯一性、逻辑外键、子表完整性由写入与对账实现，不能仅靠声明主键。建议补充 model_version、source_updated_at、read_at、policy_version、parser_version、source_record_id 与 record_hash。')
    paragraph('现有 v0 DDL 是字段草案，不包含全部版本、发布、水位和请求控制字段。本版补充对象详见附录 A；DDL 在确认后同步修订，不能把草案直接视为可部署终态。')

    page('5  表的拆分依据')
    heading(2, '5.3 按记录粒度、变化方式与生命周期拆分')
    table(['对象组', '为什么独立', '不拆分会出现什么问题'], [
        ('安全贴源（3 表）', '三路输入结构与来源定位不同；保留过滤后的事实，供规则变化后重跑。', '直接入整合表会丢来源，无法区分解析错误和业务规则变化。'),
        ('票面与官方状态（4 表）', '一票多行、多类扩展；票面版本和官方状态历史分别变化。', '展开为宽表会重复票头金额；状态覆盖会丢历史。税务状态也不能当业务占用。'),
        ('请求与检查结果（5 表）', '请求按单据/批次/行组织；税检按票面与规则版本组织；查验有独立过程。', '只在票头放一个结果会混淆不同请求和版本；没有命中行也无法证明检查已执行。'),
        ('参考字典（5 表）', '机构、票种、规则、结果码和税率低频维护，可设置版本与有效范围。', '将业务口径写死在多份 SQL 中，修改后难以定位哪些结论需要重算。'),
        ('运行控制（5 表）', '包、文件、水位、请求受理和模型发布的成功条件不同。', '一张表写成功不代表整条链成功；会出现重复受理、提前推进水位或发布不完整数据。'),
    ], [3.3, 6.7, 6.8])
    heading(2, '5.4 两组容易混淆的表')
    bullets([
        'iih_occupy_request 是一批多张票的请求明细；iih_ops_request 是一批一个受理状态。前者保存查哪些票，后者保存这批是否就绪、运行及完成。',
        'iih_tax_check_hit 保存命中规则的证据；iih_tax_check_run 保存本次是否完成、应查/已查规则数及版本。无命中与未执行必须可区分。',
        'iih_invoice_status_chain 记录官方票面状态；iih_occupy_result 记录业务单据占用判定。正常票也可能已被报销，未占用的票也可能已作废。',
    ])
    paragraph('22 张是当前逻辑对象建议，不是必须逐层复制数据的要求。标准化可先用视图，控制对象可按客户既有元数据框架归并；是否合表取决于粒度、权限、保留期及写入责任，不为减少表数牺牲语义。当前未增加申请占用/锁票台账。')

    page('6  数据更新与发布')
    heading(2, '6.1 更新方式')
    table(['数据', '处理方式', '防护条件'], [
        ('票面整合', '建议以乐企、历史官方导出、T&E 为来源优先级起点；同来源再比较版本与完整度。', '来源缺字段不能清空较完整值；清空与删除必须有明确源端语义。优先级仍需确认。'),
        ('明细与扩展', '接受完整、较新票面版本后生成同版完整子集；不先删现有行再等待插入。', '来源部分返回、解析失败或低优先级数据不得冲掉有效明细。'),
        ('状态历史', '按权威状态观测去重，变更才记新版本。', '空字段不是状态回退；红字关联不直接等价于蓝票全额红冲。'),
        ('检查与判定', '按业务运行标识幂等写入，新检查版本追加。', '同一尝试重试不重复记录；无命中与未执行分别记录。'),
    ], [2.5, 7.2, 7.1])
    heading(2, '6.2 同一票面版本发布后才对外可见')
    bullets([
        '准备：WF-B 作为整合模型单写入入口，将票头、明细、扩展写成候选 model_version；版本由输入快照与规则版本确定。',
        '核对：检查主子键、条数、金额和处理完整性；各表写入是独立事务，不宣称跨表原子提交。',
        '发布：仅在全部成功后更新发布台账。DWS 按每票最新已发布 model_version 关联三表；不直接展示候选版本。',
        '恢复：部分写入失败不推进发布标记，旧版继续可读；同版本幂等重跑，验证后再发布。子表留存与回收随版本保留策略执行。',
    ])

    page('7  增量、水位与重跑')
    heading(2, '7.1 乐企：T+1 每日一批，按归集日期和包级台账推进')
    bullets([
        '澄清会确认：正常增量按 T+1 每日一批拉取前一天（gjrq=T-1）数据，不每天重复拉完整 7 天；具体运行时刻待定（TBD-19）。',
        'gjrq 是归集日期，不是开票日期。按 14 税号 × 19 票种生成任务矩阵，记录请求尝试、结果码、安全记录数与写入状态；实测整轮约 4～9 分钟。',
        '接口 7 天窗口作为漏跑补偿余地：某日批次失败或缺失时，在窗口内由 WF-E 登记并补跑对应 gjrq；窗口过期即永久缺口，升级告警。',
        '同日可能新增数据；success/empty 只说明本次查询结果。开放日期回看策略按确认后执行，避免当天首次空结果后永不再查。',
        '接口响应通过过滤并成功写 STG 后才提交采集台账；必须先验证包号及包内序号的稳定性，不能仅凭包号盲目覆盖。',
        '分包终止条件以接口实际字段为准。当前峰值约 1,100 张，超过 2,000 张的多包循环尚待实测（TBD-17）；超过接口窗口后的缺口须申请合法补录来源。',
    ])
    heading(2, '7.2 T&E：按来源对象设置水位')
    bullets([
        '首次处理范围按公司、期间和有效记录要求确认；后续按各来源对象的可靠变更轴读取，不用开票日期代替更新时间。',
        '每批固定读取上界，从上次成功水位减去回看窗口读取到该上界；同时间戳记录用稳定主键消歧。回看时长按实际迟到特征确定，不写死 24 小时。',
        '只在对应数据安全写入并通过本批对账后提交水位；失败保持旧值。票头、费用和匹配关系独立更新时应分别捕获，不能只看 invoice.updated_at。',
        'created_at 不能捕获已有记录更新或删除。若 updated_at 不可靠，选择获批变更流、版本化快照差异或定期全量核对，并确认解绑/删除规则。',
    ])
    heading(2, '7.3 重跑边界')
    paragraph('STG 后失败：从安全 STG 重跑标准化与发布；STG 前失败：在允许窗口内重新请求或重新提供合规文件。过滤掉的字段不能从 STG 恢复；需要新增字段时先审批策略，再确认来源是否仍可提供。')
    paragraph('占用请求按相关票/单据读取源表当时可见状态，不等待入池水位。数据新鲜度仍受源系统同步延迟限制，必须记录源状态时间与读取时间。主动存量状态扫描未默认纳入本期（TBD-16）。')

    page('8  作业编排')
    table(['作业', '触发与职责', '写入边界'], [(code + '\n' + name, trigger + '；' + responsibility, boundary) for code, name, trigger, responsibility, boundary in JOBS], [3.0, 9.0, 4.8])
    heading(2, '8.1 采集与处理分属不同作业（澄清会确认）')
    paragraph('WF-A 只负责接口调用、解析过滤和写 STG；标准化、整合与合规检查由 WF-B 基于落表数据执行，不在同一个 Job 内。'
              'WF-D 与验证兑底查回的票面同样只生成安全 STG 数据并登记待处理批次，统一交 WF-B 处理，不复制整合逻辑。')
    paragraph('WF-B 按统一队列串行推进 DWD 发布；WF-E 发现差异并登记补偿任务，不独立改写票面。')
    heading(2, '8.2 共享能力 Workflow 串行执行（澄清会确认）')
    paragraph('WF-C 的并发度设为 1：不同上游 Job 即使同时触发，也进入队列，后触发的任务处于 pending，按顺序处理占用——先到先得。'
              '同一调用方、批次和请求摘要只形成一个受理记录；平台重试与业务重算使用不同标识。队列深度、等待超时与失败处理待确认（TBD-04）。')
    heading(2, '8.3 Task 之间只传控制信息')
    paragraph('解码、过滤和首次写 STG 必须在同一接入 Task 内完成。Task 间传 batch_id、状态和安全记录数；不得把接口原文作为 Task Value、作业参数或异常返回值。')
    paragraph('所有生产频率、并发上限、补偿策略和超时均为配置项；现阶段不据此承诺上线日期或响应 SLA。')

    page('9  采集与导入的执行顺序')
    heading(2, '9.1 WF-A 采集与 WF-B 处理的两段链路')
    table(['Task', '输入与处理', '完成条件'], [
        ('A1 计划', '读取机构、票种、T-1 及待补偿的归集日期。', '固定本轮请求矩阵。'),
        ('A2 接入', '接口内存解析及过滤后写 STG；分包循环取完。', '安全 STG 写入及计数核对成功。'),
        ('A3 登记', '按税号/票种/日期/包号提交采集台账并登记待处理批次。', '台账与 STG 记录数一致。'),
        ('B1 标准化', '读取待处理 STG 批次（含 T&E 投影与导入批次），执行映射、类型转换与质量标记。', '分类记录有效、未变化、范围外及异常计数。'),
        ('B2 整合', '生成候选票面版本，写票头、明细、扩展及有效状态历史。', '同版三表完整，不以单表成功判定。'),
        ('B3 检查', '对新增/变更票执行已启用税检，生成完整检查状态与命中证据。', '未配置、失败和不适用单独表达。'),
        ('B4 发布', '完成对账后发布模型及可用检查结果，提交进度并告警。', '发布状态可由服务视图查询。'),
    ], [2.1, 9.2, 5.5])
    heading(2, '9.2 WF-D：结构解析与业务加工分开')
    paragraph('登记文件摘要和范围清单 → 按 sheet 组解析 → 在内存过滤及校验 → 写安全 STG → 登记批次就绪 → 触发 WF-B 处理 → 核对文件合计与处理分类。重复文件不重复受理；解析器升级需显式产生新处理版本。')
    paragraph('Excel 单次导出条数限制不代表工作簿内存上限。实现前应测真实文件大小、sheet 数量与解压规模，再确定流式读取和分批写入方式。')

    page('10  占用处理与状态回传')
    heading(2, '10.1 WF-C 的串行处理顺序（先到先得）')
    paragraph('排队受理（并发度 1，后到批次 pending）→ 请求校验与幂等登记 → 解析票和请求单据 → 读取池内占用台账与来源状态 → 未被占用则登记本批占用（先成功者获得该票）→ 已被占用则返回占用方与单据 → 关联有效税检 → 写逐行结果 → 发布批次完成状态。')
    paragraph('串行化消除了跨系统并发互斥问题：后处理的批次必然看到在其之前成功登记的占用。代价是长批次会阻塞后续请求，队列深度、等待超时与失败恢复需设计确认（TBD-04）。', True)
    heading(2, '10.2 T&E 关联路径')
    bullets([
        '直接路径：invoice.report_header_id → report_header，读取审批/付款状态。',
        '匹配路径：invoice.invoice_id → match.invoice_id → report_item.report_item_id → report_header；必须按真实外键而非匹配表主键关联。',
        '两条路径去重到来源/业务单据；核对 match_status、无效关联、孤儿键及两路径冲突。当前统计的是关联行数，不能直接替代去重后的有效票费基数。',
    ])
    heading(2, '10.3 归并规则与结果边界')
    paragraph('建议按“来源系统 + 业务单据 + 发票”判断有效状态，释放只影响对应关系。检查“其他单据占用”时排除本请求的同源同单据。多条有效占用保留全部证据；未知值、源读取失败或关联缺失不能解释为未占用（TBD-05）。')
    paragraph('票面不在池中不等于没有占用。若业务键足够仍可查业务源；税检和验真单独返回 PENDING/NOT_AVAILABLE。四类结果应分别表达，不能用一个布尔值掩盖缺证。')

    page('10  占用默认值与初始化')
    heading(2, '10.4 默认状态与未占用的成立条件')
    paragraph('建议初始值为“未判定”：occupancy_status=NOT_CHECKED、is_occupied=NULL、evidence_status=pending。新票入池、历史 Excel 导入、未查到某来源记录，均不直接赋值为未占用。以下为评审建议值，确认后写入字段契约，不代表现有表已经配置默认值。')
    table(['情形', '占用结果', '说明'], [
        ('尚未执行有效查询', 'NOT_CHECKED / NULL', '默认状态，不得返回可用或查验通过。'),
        ('至少一条已确认的其他单据有效占用', 'OCCUPIED / TRUE', '可确认已占用；其他来源缺失仍单独标记证据不完整。'),
        ('必要来源均可用、范围完整且无其他有效占用', 'NOT_OCCUPIED / FALSE', '仅对本次读取时点、业务范围及本请求单据成立，不等于税检/验真通过。'),
        ('来源缺失、过期或状态未识别，且无确定占用证据', 'UNKNOWN / NULL', '不能用无记录、接口超时或未付款推断未占用。'),
        ('多个其他单据有效占用或证据相互矛盾', 'CONFLICT / NULL', '返回全部安全证据，由已确认规则处置，不以最新一条覆盖其他来源。'),
    ], [6.0, 4.5, 6.3])
    heading(2, '10.5 占用台账与两个方向的对接')
    paragraph('澄清会后的占用模型：池内维护占用台账，占用登记在 WF-C 串行执行内完成，先到先得。占用记录含来源系统、业务单据、登记时点与批次；释放仍由来源侧提供明确事件或状态变更（退回/取消/解绑），释放条件与审计待确认（TBD-05）。')
    paragraph('池内台账与来源状态互补：台账回答“谁先登记了这张票”，来源状态回答“该单据现在是否仍有效”。两者矛盾时保留冲突证据交业务处置，不自动释放。发票池不写回上游系统；上游在自身流程内读取结果表并合并输出。')
    heading(2, '10.6 首次导入与存量初始化')
    paragraph('乐企及历史 Excel 只提供票面或官方状态，不提供跨系统业务占用结论，入池时保持未判定。T&E 存量按有效关联及源状态生成证据，不把所有导入票一律置为已占用。首次基线需覆盖约定公司和存量期间；来源尚未接齐时显式返回覆盖清单与不完整标记。')

    page('10  T&E 状态映射依据')
    heading(2, '10.7 开发环境观测值与建议标准码')
    paragraph('以下来自已提供的 te_r_report_header 开发环境探测结果，共 2,314 张单据。数量只说明样本分布，不推断生产更新频率，也不据此认为状态字典完整。标准码为设计建议，审批与付款保留两个独立维度。')
    table(['approval_status 实测原值', '单据数', '建议标准码'], [(raw, count, code) for raw, count, code in TE_APPROVAL_ROWS], [8.1, 1.5, 7.2])
    table(['payment_status 实测原值', '单据数', '建议标准码'], [(raw, count, code) for raw, count, code in TE_PAYMENT_ROWS], [8.1, 1.5, 7.2])
    paragraph('“已退回(拒绝)”见来源字典，当前样本未出现；释放分支仍需真实样例验证。Approved & In Accounting 独立保留，不未经确认就与 In Accounting Review 合并。未知值、空值和状态矛盾均不能默认为可用。')
    paragraph('占用状态不在 te_r_invoice 中直接取值。必须结合 report_header 审批/付款、有效 match_status、单据关联和源数据时点判定。发票只关联本请求单据时，排除自身仅用于“其他单据重复”判断，不抹除本单据已支付或不可重复提交的业务限制。')

    page('10  T&E 联合判定与业务生命周期')
    heading(2, '10.8 审批与付款的联合判定（待业务确认）')
    table(['源端组合', '建议关系状态', '判定条件'], [
        ('有效报销关系，已审批/审核中，未支付', 'ACTIVE：形成占用', '未支付不等于未占用；不能等到付款后才防重复。'),
        ('有效报销关系，已安排付款', 'ACTIVE：形成占用', '付款计划不等于已支付，保留 SCHEDULED 原语义。'),
        ('合法有效单据已支付', 'USED：已使用', '历史已支付也需防重复；不因流程结束自动释放。'),
        ('未提交，且未支付', '建议不形成正式占用', '草稿是否预占、何时开始占用待确认，未确认时 UNKNOWN。'),
        ('已退回/取消、未支付且关系已失效', 'RELEASED：本关系释放', '仅影响同源同单据；需核实释放时点和其他仍活跃关系。'),
        ('已支付同时退回、关联冲突或未知组合', '待核实 / CONFLICT', '不按一条状态覆盖另一条，不自动释放。'),
    ], [6.3, 4.1, 6.4])
    heading(2, '10.9 三端通用的生命周期')
    paragraph('草稿 → 提交/生效 → 审批/支付 → 历史已使用，是建议的状态识别顺序；各端真正的占用生效时点需确认。退回、撤销、作废业务单据或解绑，均由该源提供明确事件或状态变更；票面红冲/作废不自动代替业务释放。')
    paragraph('对直采、间采和 T&E 采用相同证据字段：来源系统、业务单据 ID、发票键、关系状态、原始状态、event_id/版本、状态时间及读取时间。以源端权威时间/版本防止迟到“占用”覆盖较新的“释放”；相同时间无序号时保留冲突。')

    page('11  查重、验真与合规检查')
    heading(2, '11.1 输入与结论分别管理')
    table(['检查', '依据', '能回答的问题 / 不能替代的结论'], [
        ('技术去重', '来源记录、发票键、模型版本、批次与请求摘要', '避免同票重复入池或请求重试重复执行；不是拒绝报销的理由。'),
        ('业务查重 / 占用', '同票关联的有效业务单据和来源状态', '是否被其他单据使用；不能证明真实性或税务合规。'),
        ('验真', '乐企查验接口的业务结果、票面及官方状态', '是否获得有效的官方查验结论；接口通、池内有票不等于验真通过。'),
        ('税检', '安全票面、14 条规则、机构和税率等参考数据', '是否触发已配置的检查规则；不代替验真或业务审批。'),
    ], [3.1, 6.1, 7.6])
    heading(2, '11.2 查重的三个范围')
    bullets([
        '入池去重：三源识别为同一张票时合并来源和版本，不因池内已有记录返回业务重复码 2。',
        '请求幂等：同一调用方、批次及相同摘要的重试复用已有受理结果，不新增一次业务占用。相同批次不同摘要拒绝。',
        '业务重复：检查同一 inv_key 是否关联其他有效单据；返回来源、单据及安全证据。本单据应按已认证的调用方身份排除，不接受调用方随意声明他方单据身份。',
    ])
    paragraph('判定前先去重匹配关系；一票多费用行不等于多张票，同一报销单的多条费用证据不重复算多次占用。缺业务键、关联不全和未知状态返回不完整，不将其拼接为空键后误判冲突或未占用。')

    page('11  验真执行与异常处理')
    heading(2, '11.3 单张查验接口的实际约束')
    paragraph('按《邮链乐企接口说明v3》第三节，调用 /customize/checkInputInvoice。输入至少包括 sydwptbh、nsrsbh、fplx、fphm、kprq；日期为 YYYYMMDD。票种映射到请求码后再组装参数，不直接传 T&E 自由文本票种。')
    table(['要素', '处理原则'], [
        ('fpdm 与 fphm', '01/02/03/04/08/10/11/14/15 类按文档传代码和对应号码；51/61/81/82/83/84/85/86/87/88 类传 20 位数字化号码。'),
        ('jym', '文档为可选的校验码后六位；具体票种的必填组合需联调确认，不用缺值猜测。'),
        ('kpje', '金额口径随票种变化：可能是不含税金额、车价合计或价税合计。不能统一填 total_amount；采用定点数。'),
        ('返回层次', '依次检查 HTTP/封装层 error、result.returncode，再解析 cyjgxx 业务载荷。调用成功不是业务验真通过。'),
    ], [3.1, 13.7])
    paragraph('cyjgxx 按文档为 gzip/base64 JSON，需在内存解析并过滤；只记录安全结果码、必要证据与时点。查询成功且拿到完整票面时进入 STG，经 WF-B 标准化入池；后续增量同票到达按统一键与来源版本合并。')
    heading(2, '11.4 处理状态与业务结论分开')
    paragraph('建议分别记录 verify_status（NOT_CHECKED/PENDING/SUCCEEDED/FAILED/STALE）与 verify_result（VERIFIED/INCONSISTENT/NOT_FOUND/INVALID_STATUS/UNKNOWN）。超时或网络失败表示未完成，不表示假票；查无票也先返回对应状态，不能直接等价于伪造。红冲、作废与票面要素不一致分别保留依据。')
    paragraph('单张查验的业务码需按该接口附件确认，不能套用增量归集 returncode=04 的空结果语义。旧 API 方案中的每小时重试、持续 24h 为历史设计输入，本 Job 方案的频率、时限、有效期与升级处理仍待确认，不自动采用。')

    page('11  税检执行与版本复用')
    heading(2, '11.5 复用同版本、已完成的检查结果')
    paragraph('税检结果绑定发票 model_version/record_hash、规则版本、参考数据版本和适用业务轨道。全部一致且检查成功完成时，WF-C 可复用；不能仅按 inv_key 取最后一条命中记录。')
    table(['情形', '处理'], [
        ('首次入池或票面补全/纠错', 'WF-B 执行受影响税检；保留前后版本。'),
        ('规则、税率参考或适用条件变更', '登记受影响范围并批量重检；旧结果标记失效。'),
        ('检查缺失、执行失败或结果过期', '返回 PENDING / FAILED / STALE，按约定补检，不当成通过。'),
        ('全部规则完成且无命中', '由 iih_tax_check_run 记录完成；仅无 hit 不能证明通过。'),
    ], [5.0, 11.8])
    paragraph('规则1的税率与征收率不能未经确认直接取并集。机构列的含义、计税适用条件、生效区间与特殊税制待确认；没有参考数据应返回 NOT_EVALUATED，而非静默通过。配置驱动处置级别不等于新增规则无需开发。')
    heading(2, '11.6 规则覆盖、输入不足和处置')
    paragraph('按票种和业务轨道先确定适用规则集合，再分别检查头、明细及扩展。每条规则保留 PASS/HIT/NOT_APPLICABLE/NOT_EVALUATED/ERROR；缺数据、缺字典或执行异常不能按 PASS 处理。运行记录需有应执行、已完成、未执行及失败规则数。')
    paragraph('规则1～5在现有附表中为采购禁止、T&E提示；6和14在T&E不启用；7～10、12～13按提示及资料审核处理。规则11原文为“提示型 / 采购拒绝入账”，需单独确认其显示码与执行动作，不能由类型字段自动推导放行。完整14条及两端处置见附录C。')
    paragraph('发票池负责检测、证据和建议处置；上游执行审批与业务动作。原附表允许上游覆写默认属性，应限定为获批配置并记录版本，不能让任意请求参数直接降低控制级别。')
    heading(2, '11.7 验证兑底与入池链路的衔接')
    paragraph('验证兑底是 WF-C 共享能力的一部分（澄清会 Q20）：池内已有该票则直接使用已有数据与结论；池内没有时按 11.3 节调用查验接口，安全票面完整时写 STG 并交 WF-B 入池，否则仅保存可用的安全查验结果。各类未完成或否定原因分别返回。')

    page('11  组合结果与业务处置')
    heading(2, '11.8 分项结果完整后再生成总体结果')
    paragraph('返回值保留占用、查重、验真、税检四项独立状态。总体码采用既有附表B作为业务映射依据；接口returncode、作业运行状态和最终业务码是三套不同编码，不混用。')
    table(['既有码', '业务含义', '适用边界'], [
        ('0', '查验成功', '该请求要求的查重、验真和税检均完成通过，且无占用冲突或缺证；不代表已申请占用。'),
        ('-1', '处理中 / 当前无法验真', '保留明确的未完成状态、原因与下一步；重试策略另行确认。'),
        ('1', '验真否定意见', '按获批否定条件生成；区分官方不一致、红冲/作废、查无和调用失败，不把网络故障判为假票。'),
        ('2', '其他单据占用导致业务重复', '返回占用来源和业务单据；不是“发票已在池中”的同义码。'),
        ('3', '禁止型税检命中', '按采购/T&E各自规则及处置生成，明细证据保留。'),
        ('4', '提示型税检命中', '保留提示及处置动作；规则11等动作例外需确认，不能只看4就统一放行。'),
    ], [1.5, 5.4, 9.9])
    paragraph('原附表只明确否定与警示同时命中时总体显示否定、明细全留；2/1/3等多个否定之间的显示优先级尚需确认。即使总体展示已知否定，也必须保留其他项目未完成的标记；缺证、冲突或未执行时绝不返回0。')

    page('12  三端衔接契约（Workflow/Task）')
    heading(2, '12.1 调用与结果获取（澄清会确认）')
    paragraph('T&E、直采、间采本身都是 Databricks 内的数据处理 Job/Workflow，不是外部应用；对接属于批处理任务衔接，不需要 Azure Function 包装或外部 API 契约。')
    table(['环节', '契约'], [
        ('触发方式', '上游 Job 完成自身处理后，在自己的 Workflow 内触发发票池共享 Workflow（建议 run_job_task，具体方式 TBD-01）。'),
        ('请求标识', 'caller_system、request_batch_id、request_item_id、business_doc_id；发票要素含号码、必要代码及购方税号。'),
        ('票清单传递', '小批经任务参数、大批写 iih_occupy_request 后传批次号（分界 TBD-02）；不得把含身份证号等内容的原始票面放入参数，参数会被平台记录。'),
        ('排队执行', '共享 Workflow 并发度 1；同时触发的批次排队 pending，按到达顺序串行处理（队列与超时 TBD-04）。'),
        ('结果获取', '上游在自身流程内增加后续 Task/Notebook：共享 Workflow 完成后读 v_iih_request_status 与 v_iih_occupy_result，与自身处理结果合并输出；发票池不写回上游。'),
        ('重试去重', '同一调用方/批次、相同摘要返回既有受理；相同批次不同摘要拒绝。平台重试与业务重算使用不同标识。'),
    ], [3.0, 13.8])
    heading(2, '12.2 返回内容')
    paragraph('每行包含 request_item_id、inv_key（无法识别时允许为空）、占用状态、证据完整性、查重结果、税检状态/结论、查验状态、规则/模型版本及源状态时间/读取时间。批次状态与单行业务状态分别提供；清单待逐列确认（TBD-14）。')
    paragraph('平台异常可重试；业务证据不完整不能无条件重复调用，应按源更新或补充数据重新判定。服务视图按调用方和机构授权；业务端不直接修改 DWD 或判定结果。')

    page('12  三端调用与占用管理边界')
    heading(2, '12.3 全流程：触发、占用登记与状态回传')
    table(['业务动作', '业务系统职责', '发票池处理'], [
        ('任务内触发', '自身处理完成后触发共享 Workflow，携来源、单据及票清单。', '排队串行受理；执行查重、验证与占用处理。'),
        ('占用登记', '无需自建锁表；以请求单据身份参与先到先得。', '未被占用则登记本单据占用；已被占用则返回占用方与码 2。'),
        ('状态回传', '通过权威表/批准数据集发布审批、支付、退回及解绑变更。', '校验来源权限、幂等和事件顺序；不把日志当权威状态。'),
        ('退回 / 取消 / 解绑', '发布明确的失效或释放事件，保留原单据身份。', '仅结束对应占用关系；释放条件与审计待确认（TBD-05）。'),
        ('已支付 / 历史已使用', '保留使用记录，调整或冲销按业务流程执行。', '不因结案、数据变旧或未支付标记而自动释放。'),
        ('重试与再次提交', '技术重试用原请求；业务变化后发新请求。', '技术幂等与业务重判分开，不重复登记占用。'),
    ], [3.3, 6.9, 6.6])
    heading(2, '12.4 串行先到先得的边界')
    paragraph('澄清会已确认排队串行、先到先得；共享 Workflow 并发度 1 消除并发互斥问题，不再需要单独的锁票服务。仍须确认：队列深度上限与溢出处理、长批次阻塞时的等待超时、失败批次是否重新排队（TBD-04）。')
    paragraph('先到先得的公平性以平台队列顺序为准，不承诺严格按业务发生时间排序；占用登记与释放的完整规则（含退回、人工释放归属与审计）按 TBD-05 确认后补入契约。')

    page('12  典型场景的预期结果')
    table(['场景', '预期结果', '判断原因'], [
        ('同一票来自乐企和Excel，三端均无有效单据', '同票整合；完整查询后才可判未占用。', '入池重复与业务重复不同。'),
        ('T&E已审批、未支付，直采提交同票查询', '若关系已生效，返回T&E占用及码2。', '未支付不能作为释放理由。'),
        ('T&E已退回并有效释放，直采仍有有效单据', '继续返回直采占用，不返回未占用。', '释放仅影响同源同单据。'),
        ('同一单据技术重试', '复用受理结果；查其他占用时排除自身。', '不新增占用，不绕过本单据支付/重复提交限制。'),
        ('直采/间采来源不可读，T&E未发现有效关系', 'UNKNOWN / NULL，证据不完整。', '未查到不等于所有业务端均未占用。'),
        ('两个业务端同时触发同票占用', '串行排队：先处理批次登记占用，后处理批次返回已被占用。', '共享 Workflow 并发度 1，先到先得（澄清会确认）。'),
        ('验真成功，但采购禁止型规则命中', '验真保留通过；税检否定及明细返回。', '真实发票不等于符合本业务使用规则。'),
        ('票面已入池但税检未执行，或规则版本已变化', '税检未完成或过期，不能返回总体成功0。', '没有命中记录不等于检查通过。'),
    ], [6.0, 6.4, 4.4])
    paragraph('以上为建议验收场景，不是生产实测结果。正式用例应补齐多票种、状态矛盾、并行请求、迟到事件和缺字段，并由业务方确认期望值。')

    page('13  对账、运维与验收')
    table(['检查项', '设计要求'], [
        ('安全', '合成敏感样本不得出现在 Delta、JSON、日志、Notebook 输出或临时文件；覆盖嵌套、自由文本和异常路径。'),
        ('采集完整性', '按请求矩阵核对本轮/允许窗口内的有效结果；空结果与失败分开，缺口形成补偿任务。'),
        ('处理计数', '输入分别归类为新增、变更、未变化、重复、范围外、未识别和拒绝；STG 总行数不直接等于 DWD 新增行数。'),
        ('金额与结构', '按票种和适用条件核对票头/明细；精度与容差待确认，缺明细与真实不平分别报告。'),
        ('版本一致性', '发布视图只读完整同版票头与子表；失败批次不切换版本。'),
        ('重跑与并发', '重复包/文件、边界时间戳、Task 中断、同批次重试与来源并发均需验证不重复、不漏发。'),
        ('来源差异', 'T&E 有而乐企没有的电子票按确认规则识别并标记异常（TBD-22）；差异分类（时间差/规则/业务）供业务分析，不默认丢弃。'),
        ('占用与税检', '验证释放、取消、重提、未知状态、自身单据、重复匹配、来源缺失及规则升级；跨时点结果不同不直接算对账异常。'),
    ], [3.0, 13.8])
    heading(2, '13.1 工程与权限')
    paragraph('使用客户 ADO 与 DAB 流程管理部署。调用身份、作业运行身份与 CICD 身份分离；凭据使用批准的密钥管理机制，不写入代码、参数或交付文档。UC 最小授权覆盖来源投影、请求写入和结果读取。')
    paragraph('安全边界包含接口直调对现有采集框架的适配、运行时存储与日志检查。表保留和 VACUUM 与回退/审计期限一起确认，不承诺永久留存或无限重放。')

    page('14  验证依据与待补充事项')
    heading(2, '14.1 现有验证依据')
    bullets([
        '接口测试共 55 次调用；串行样本 p50=789ms、p95=981ms，并发 2/4/8 测试未观察到限流；14×19 整轮约 4～9 分钟。澄清会据此确认 Databricks 直调；该结果是本轮样本，不代表生产 SLA。',
        '19 种票类请求已覆盖；04 样本表示本次无数据。当前峰值约 1,100 张，大于 2,000 张的多包场景尚未实测（澄清会确认继续验证）。',
        'T&E 开发环境五张业务表及一张错误日志表可读；状态位于 report_header。unique_key 约 74% 为空，原因待调查（澄清会确认跟进）。',
        '税收分类样例有 17 列真实表头、5 行示例数据，足以设计解析结构，不能证明全量覆盖或业务适用规则。',
    ])
    heading(2, '14.2 接入与对接待补充')
    table(['编号', '事项', '需要确认的内容'], [('TBD-' + code, name, detail) for code, name, detail in TBD[:10]], [2.0, 3.7, 11.1])

    page('14  待补充事项（续）')
    table(['编号', '事项', '需要确认的内容'], [('TBD-' + code, name, detail) for code, name, detail in TBD[10:]], [2.0, 3.7, 11.1])
    paragraph('各事项按影响范围确认后更新设计与 DDL；不以已有草案替代字段、状态与权限验收，也不附带上线日期承诺。')

    page('附录 A  表与视图清单')
    paragraph('v0 DDL 含 15 张表。本版保留其业务对象，并建议增加 3 张安全 STG 表、4 张过程/检查控制表，共 22 张设计表；新增对象与补充字段尚未写入 v0 DDL，确认后同步。')
    table(['层', '现有草案表名', '本版职责或待补字段'], EXISTING_TABLES[:8], [1.7, 6.9, 8.2])
    heading(2, '服务视图')
    table(['视图', '返回内容'], [
        (SERVICE_VIEWS[0], '每票最新已发布票面；按 model_version 关联明细与扩展。'),
        (SERVICE_VIEWS[1], '当前票面及规则/参考版本对应的完整税检状态。'),
        (SERVICE_VIEWS[2], '调用方、批次与请求行对应的判定结果。'),
        (SERVICE_VIEWS[3], '请求受理、执行、发布状态与完整性计数。'),
    ], [7.4, 9.4])

    page('附录 A  参考、台账及新增对象')
    table(['层', '现有草案表名', '职责'], EXISTING_TABLES[8:], [1.7, 6.9, 8.2])
    table(['层', '建议新增表名', '粒度与职责'], PROPOSED_TABLES, [1.7, 6.9, 8.2])
    paragraph('CSTG 标准化视图建议为 ' + '、'.join(STANDARD_VIEWS) + '。输入仅为安全 STG，输出保留来源身份；对象最终名称按客户规范确认。')

    page('附录 B  关键元数据与版本约定')
    table(['对象', '必须补充或明确的字段/约束'], [
        ('安全 STG', 'source_system_code、source_record_id、source_version、etl_batch_id、read_at、policy_version、parser_version、sanitized_payload_json；记录级去重键。'),
        ('票面模型', 'inv_key、model_version、record_hash、来源字段溯源、完整度、source_updated_at；三表保持同版。'),
        ('发布台账', 'etl_batch_id、inv_key、model_version、published_at、核对计数与状态；只发布完整版本。'),
        ('水位', 'source_object、lower_bound、upper_bound、committed_watermark、回看窗口、批次状态；提交有前置条件。'),
        ('请求台账', 'caller_system、request_batch_id、payload_hash、expected_count、ready_at、run_id、result_count、status；唯一受理键。'),
        ('检查批次', 'check_run_id、inv_key、model_version、rule_version、reference_version、track、status、checked_at；记录零命中完成。'),
        ('占用证据', 'request_item_id、source_system、business_doc_id、原状态、标准状态、source_status_time、read_at、source_version；仅获批证据。'),
    ], [3.1, 13.7])
    heading(2, '与 v0 DDL 的衔接')
    paragraph('接口记录不再填写原包 source_file_path；仅 Excel 保留获批文件定位信息。所有 JSON 和证据列均受字段策略约束。现有税率 allowed_rates 的无条件并集、单纯追加判定、逐表覆盖式更新不能直接作为本版实现。')
    paragraph('本次为技术方案及汇报材料，不执行建表、接口采集或生产数据修改。依据：客户数仓规范、乐企报文字段说明、T&E 字典 v4.3、税收分类样例及已提供的开发环境探测结果。')

    tax_rules = load_tax_rules()
    for start, stop in [(0, 7), (7, 14)]:
        page('附录 C  税检规则与两端处置（' + str(start + 1) + '～' + str(stop) + '）')
        paragraph('规则名称与两端默认处置沿用原方案附表A及现有规则种子。明细比较条件、豁免、有效期和规则11的类型/动作差异仍须评审确认；本表不是新增税务认定。')
        table(['规则', '检查内容', '采购默认处置', 'T&E默认处置'], [
            (str(rule['no']), rule['rule'], rule['purchase_type'] + '\n' + rule['purchase_action'], rule['te_type'] + '\n' + rule['te_action'])
            for rule in tax_rules[start:stop]
        ], [1.1, 7.1, 4.3, 4.3])
        if start == 0:
            paragraph('执行依赖：规则1需完整税率参考和适用条件；规则2需机构名称/税号有效映射；规则3/4需明确分类前缀、语言和空值处理；规则5的服务发票豁免需明确依据。输入不足分别记录未执行，不改写为通过。')
        else:
            paragraph('执行依赖：规则7～10需适用票种及对应扩展要素；规则11需明确差额征税识别依据；规则12/13需确认特征和关键词；6/14在T&E不启用，记录不适用而非通过。只保留获批的安全证据。')
    return document


def validate_document(document):
    text = text_of(document)
    for phrase in ('直接写入 STG', 'gzip/base64 不属于加密', 'sanitized_payload_json', '过滤掉的字段不能从 STG 恢复', 'model_version', 'TBD-22', 'occupancy_status=NOT_CHECKED、is_occupied=NULL', '必要来源均可用、范围完整且无其他有效占用', '并发度 1', '先到先得', 'T+1 每日一批', 'run_job_task', '不需要 Azure Function'):
        assert phrase in text, phrase
    for phrase in ('原包永久保留', '写 landing', 'landing→', '上线安排', '11.15', '密文不含明文', '同步等待输出', 'created_at 或全量', 'run-now', '每日两批', '异步受理'):
        assert phrase not in text, phrase
    assert len(EXISTING_TABLES) == 15 and len(PROPOSED_TABLES) == 7
    assert len({row[1] for row in EXISTING_TABLES + PROPOSED_TABLES}) == 22
    assert len(JOBS) == 5 and [layer[0] for layer in LAYERS] == ['STG', 'CSTG', 'DWD', 'DWS']
    assert len(TBD) == 22
    assert sum(row[1] for row in TE_APPROVAL_ROWS) == sum(row[1] for row in TE_PAYMENT_ROWS) == 2314
    for phrase in ('5.3 按记录粒度', '10.7 开发环境观测值', '未支付不等于未占用', '12.4 串行先到先得的边界', '11.2 查重的三个范围', 'cyjgxx', '附录 C  税检规则', '已支付同时退回'):
        assert phrase in text, phrase
    assert '提示型 / 采购拒绝入账' in text
    assert len(load_tax_rules()) == 14
    assert all(sum(column.width.cm for column in current_table.columns) < 17 for current_table in document.tables)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--text-only-check', action='store_true')
    arguments = parser.parse_args()
    document = build_document(figure=not arguments.text_only_check)
    validate_document(document)
    stream = BytesIO()
    document.save(stream)
    stream.seek(0)
    reopened = Document(stream)
    validate_document(reopened)
    if not arguments.text_only_check:
        assert len(reopened.inline_shapes) == 1
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_bytes(stream.getvalue())
        print('OUTPUT:', arguments.output)
    print('PASS: content, layer/job/table inventory and DOCX round-trip.')
    print('TABLES:', len(reopened.tables), 'PICTURES:', len(reopened.inline_shapes))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()