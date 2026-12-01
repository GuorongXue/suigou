"""从共用模型和 draw.io 图源生成 V3 Word、PPT，并提供原生 Office 验证。"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from pptx import Presentation
from pptx.util import Inches, Pt as PptPt

import _build_review_ppt as deck_style
from _architecture_v3_model import (
    BY_ID, CONTROL, DDL_PATH, DRAWIO_PATH, IMAGE_DIR, JOBS, OBJECTS,
    OUTPUT, PATHS, PENDING, PPT_PATH, PRESERVED, PROPOSED, VERSION,
    WORD_PATH, load_tax_rules, protection_hashes, validate_model,
)
from _architecture_v3_diagrams import PAGE_IDS, PAGE_TITLES, validate_diagrams, wrapped_lines


CHAPTERS = [
    ('1  设计范围与固定约束', None, '本方案将来源接入、分层处理、共享检查与占用服务组织为一套数据端架构。它是可实施路线的评审稿，不是已部署或已验收的证明。', [
        ('范围', '纳入乐企增量、历史 Excel、T&E 票面与必要业务状态；三端通过 Databricks Workflow/Task 使用共享能力。缺票时定向查回安全票面并复用主链。'),
        ('固定约束', '原 15 张 iih_ 表的名称、字段定义和用途保持；本版不重写 DDL、不迁移已确认原表地址。图中 STG/CSTG/DWD/DWS 表达处理职责，新增对象的物理落位单列评审。'),
        ('设计口径', 'O01~O15 表示原对象，N01~N13 表示新增实体候选，C01~C03 表示优先复用的控制能力。对象编号是文档索引，不是物理表名；空白名称不代表缺失字段已获批准。'),
        ('取舍', '采集与检查拆 Job，数据就绪后交接；CSTG 利用客户已有 schema 实体落表。T&E 原数据已在 Databricks，不为搬运再建立一套五表副本。'),
    ]),
    ('3  来源接入与安全 STG', 'ingest', '三类来源采用各自的解析方式，但统一遵守首次持久化前的安全边界。接入阶段保留足够的来源与批次信息，不在此裁决跨系统占用。', [
        ('乐企增量', 'WF-A 按 T+1 查询前一天归集日期，而非开票日期。14 个税号与 19 种请求票类形成基础矩阵，按返回的 packagecount 取完数据包。7 天窗口用于缺口补偿，空结果和失败分别记录。'),
        ('历史 Excel', 'WF-D 按文件摘要、范围和处理版本受理。读取真实存在的 sheet 及组号；样例的项目级字段位于信息汇总表，不能只认货物清单。基础信息、项目、业务要素、合计与说明分别识别。'),
        ('T&E 直读', 'WF-B 显式选择允许的发票列；report_header、report_item、match 按业务状态用途读取。报销费用行不等于发票商品明细；附件正文与错误日志不作为常规票面源。T&E 同步完成衔接或独立调度方式见 P-07。'),
        ('为什么保留安全记录', '乐企按取得的来源票记录保存，Excel 按来源行保存；JSON 载荷必须已经过滤。下游映射调整或整合失败，可以从安全记录重跑，而不是重新调用接口或重新打开原文件。'),
        ('安全实现条件', 'base64/gzip 不是加密。未过滤内容只在接入任务有界内存解析，禁止进入 DataFrame 缓存、临时文件、任务参数和日志。自由文本、未知字段、解压规模与运行时行为纳入安全验收。'),
    ]),
    ('4  CSTG 与 DWD 的职责分离', 'cstg-dwd', 'CSTG 保存来源明确的标准化中间数据，DWD 形成跨来源共用的票面。两层由 WF-B 编排，但通过实际落表、批次就绪与发布条件区分执行阶段。', [
        ('CSTG 七表候选', '乐企票头/明细/要素三张，Excel 三张，T&E 标准化宽表一张。该数量基于已知来源结构，尚未批准新增名称；T&E 多行商品明细完整性未证实，因此不为对称强拆三表。'),
        ('标准化处理', '完成结构拆解、字段映射、日期与金额类型转换、机构和票种映射、来源质量标记与技术去重。号码及代码保留前导零；免税、不征税和零税率不合并成一个 0。'),
        ('DWD 三表沿用', 'iih_invoice_header 保存统一票头，iih_invoice_item 保存实际明细，iih_invoice_ext 保存适用业务要素。原字段、用途和已确认地址保持；不按来源再复制三套整合模型。'),
        ('整合考虑', '按已确认业务键匹配后比较内容、选择或补充，再核对头子关系和金额。不能让后来记录无条件覆盖，不能把三份明细直接相加。缺键、冲突、来源优先级、明细对齐和删除/修订语义见 P-08。'),
        ('状态历史', 'iih_invoice_status_chain 保持官方状态历史定义，单列支撑。通用数仓规范与 PEMDM 主数据专案对 CSTG 的 SCD 做法不同，适用性待确认；不以本图重定义原状态表，也不把审批/付款写成官方状态。'),
        ('发布边界', 'CSTG 写完不等于 DWD 完整，头表成功不等于明细/扩展齐全。发布控制须使消费者读取完整对应范围，失败不宣布新批次可用；需要的控制对象优先复用已确认机制。'),
    ]),
    ('5  DWS 主输出与支撑记录', 'dws', 'DWS 面向三端提供统一当前信息和本次请求结果，不让下游自行拼内部日志。当前状态、一次判断和权威占用是不同粒度，必须分开管理。', [
        ('当前发票综合信息', 'N10 按当前票汇集票面摘要、明确的官方状态、有效验真、采购/T&E 分轨税检、当前占用和更新时间。它是服务投影，不是第二套整合事实源，不作抢占的唯一依据。'),
        ('请求综合结果', 'N11 按调用方、批次、业务单据和请求项记录当次结果。字段包含分项完成/结论及占用动作；A 单据重试与 B 单据使用同票不能用一个全局可用布尔值表达。后续释放不覆盖旧请求历史。'),
        ('原四表不改用途', 'O05 请求明细是输入，O06 是该次占用判定，O07 是规则证据，O08 是检查流水。不能把 iih_occupy_result 擅自扩成所有票面与状态的宽表；缺少的服务能力通过新增候选或获批复用承载。'),
        ('新增状态能力', 'N12 表示权威当前占用及变更，N13 表示税检运行/完成与版本依据。占用当前态与事件合表或拆分仍需设计；新能力不能隐藏在最终表数中。无命中记录或单个 flag=0 不足以证明全项完成。'),
        ('视图与权限', '正式服务视图封装当前信息、有效检查、本次结果和批次状态；普通视图不额外复制数据。按调用身份与机构授权，不只按发票键取各表最新一行。头、明细和命中直接多重 JOIN 会重复累计金额。'),
        ('更新责任', 'WF-B 提供票面与适用税检依据，WF-C 提供请求、占用与查验结果；当前综合信息通过统一投影维护或明确字段归属更新，不能由两作业各自整行覆盖。具体维护入口须落入写入责任矩阵。'),
    ]),
    ('6  Workflow 与 Task 编排', 'jobs', '五类 Job 表达职责边界，不等于每层一个 Job，也不等于三个业务端各复制一套检查程序。Task 之间传递批次与安全记录位置，不传原始报文。', [
        ('WF-A 与 WF-D', 'WF-A 定时采集乐企；WF-D 按需处理初始化、补录与修订文件。二者生成安全 STG 及接入记录，不直接更新最终整合票面。'),
        ('WF-B 共用加工', '同一个加工实现服务日常就绪批次、T&E 变化及缺票定向批次。必须能限定输入范围，不为补一票重扫全池；T&E 有变化时不能依赖乐企当天恰好有新票。'),
        ('WF-C 共享调用', '三端在各自 Job 内调用同一个共享 Job，建议以 Run Job task 衔接。共享作业并发上限 1 且显式启用排队；顺序按实际执行理解，不承诺严格按业务发生时间排序。'),
        ('WF-E 对账补偿', '对照计划、接入台账、模型与请求结果识别失败和缺失范围，重走 A/B/C/D 的受控入口。它不独立写一套 DWD，也不绕过占用控制直接修状态。'),
        ('控制与数据分开', '数据已落表、来源范围就绪、任务运行成功、检查通过、占用提交成功是不同条件。消费者只读取与请求匹配且明确完成的结果，不能看见几行就认为整批完成。'),
    ]),
    ('7  共享查询并占用', 'occupancy', '业务决议已明确：三端在一次共享调用中查询哪些票可用，由发票池提交有效占用后返回逐票结果。可用门槛、预占及释放细节仍单列确认。', [
        ('请求与受理', '请求需携带真实调用方、业务单据、批次和票清单，并核对获授权机构。原请求表字段不足以完成单张回查，不能凭请求时间或号码长度编造票种/开票日期。'),
        ('查询与检查', '先处理幂等及本次业务查重，再核验票面、验真和合规结论的有效性；缺票或缺项进入补查/补检。存在其他有效占用时保留原关系；未知、缺证或未执行不默认可用。'),
        ('提交与返回', '符合当前轨道可用规则后写权威占用，记录所属来源、单据和请求依据。返回本次取得占用时，池内状态已是已占用；它不是“仍未占用”的同义表达。结果完整后发布，上游后续 Task 读取本批输出。'),
        ('重试与故障', '同请求重试恢复既有受理，不能重复分配；已提交占用但结果发布失败，恢复对应结果，不自动释放。串行不是多表事务，批内同票不同单据也需控制。'),
        ('生命周期', '历史票入池不等于历史占用已初始化。首次开放前需要存量已用证据；退回、取消、解绑、人工更正及父 Job 后续失败分别定义释放条件、权限、版本和审计。'),
    ]),
    ('8  缺票定向查询与入池复用', 'backfill', '单张回查是同一条主链的新触发入口。查询得到的安全票面应进入池中，后续重复查询和次日增量都按统一识别与更新规则处理。', [
        ('接口适配', '日常增量使用 getIncreInvDownApply 的 sjl；按需查询使用 checkInputInvoice 的 cyjgxx。两种载荷均按文档解码后安全处理，但封装、返回码和实际字段完整性分别验证，不能直接视为完全一致。'),
        ('成功路径', 'WF-C 核对请求/票据/机构 → 接口内存解析过滤 → 共用乐企安全 STG → WF-B 定向 CSTG/DWD/适用合规 → 发布对应范围 → WF-C 继续可用判断并提交占用。'),
        ('为什么入池', '保留正式安全事实、复用有效检查、减少重复接口查询并支持证据追溯。安全入池不等于检查通过；不应为了让池只剩通过票而丢掉合规失败的真实票面。'),
        ('异常边界', '只有结论或票面不完整时安全留痕并标记，不假装全项完成；查无、超时、缺参数与业务否定分开。按需请求没有增量包语义，不伪造归集日期和包号写包级台账。'),
        ('调度条件', 'WF-B 不反向等待正在运行的 WF-C，防止循环等待。短时等待、超时转待处理和队列重入需契约；不把子 Job 成功直接当可用，也不让共享队列无界等待。'),
        ('后续增量', '次日归集重逢同票，只按已确认键与内容/版本更新，不新增第二张业务票。模型更新和综合投影均不能清掉已经登记的占用。'),
    ]),
    ('9  参考数据与十四项合规', 'reference', '规则执行与业务动作分开，按票种和采购/T&E 轨道选择适用集合。参考信息缺失、检查失败、未执行与不适用均应有独立状态。', [
        ('执行位置', 'WF-B 对同版整合票面做适用合规预检；WF-C 检查已有结果是否有效，缺项或失效时复用同一实现补检。入池技术去重不是业务查重，池中有票也不是验真通过。'),
        ('规则分组', '票头：2、11、13；明细：1、3、4、5、6、12、14；业务要素：7、8、9、10。三组共14项，不为每条建立独立 Job，不要求每票必执行全部14项。'),
        ('分轨处置', '原附表1~5采购禁止、T&E提示；6和14在T&E不启用。规则11原文为提示型但采购拒绝入账，必须确认动作映射，不仅凭提示标签自动放行。'),
        ('有效性', '复用须票面、规则、参考数据及业务轨道匹配，并证明全部适用规则完成。只有命中明细不能证明运行完成；输入或参考数据不足不能返回通过。'),
        ('验真区别', '单张接口按票种组装要素并检查业务载荷；HTTP成功不是验真通过，超时也不是假票。归集是否作为免再次验真的依据需业务确认，不能把增量04空码套入单张接口。'),
    ]),
    ('10  运行控制与失败恢复', 'control', '运行控制横跨四层，关注处理范围、提交顺序、消费条件与恢复证据。优先评估客户已有元数据框架，不把所有能力机械建成新表。', [
        ('水位', '各独立变更对象固定本批上界并保留可靠来源身份。只有数据安全落地且范围核对完成才推进；发票水位不能覆盖独立变化的审批、付款和匹配关系。'),
        ('请求就绪', '批次需要预期行数/摘要和就绪条件，防止上游尚未写完即被消费。同一批次不同请求内容应拒绝或按明确版本处理，不能隐式覆盖。'),
        ('发布完整性', '控制头/明细/扩展及检查结果的对应范围，消费者不混读半批数据。具体策略在不改原定义前提下选定；不把单张表的Delta事务宣传成跨表原子事务。'),
        ('占用已提交、结果失败', '以已提交占用与请求受理依据恢复结果，禁止重新分配或误释放。当前综合信息是投影，可以滞后，但不得成为绕过权威登记的抢占依据。'),
        ('上游后续失败', '这是不同于共享作业技术失败的业务事件。是否释放及谁有权限释放必须确认，不能统一设置“失败就释放”。'),
        ('回退', '失败批次不宣布发布；从安全输入重跑或在接口窗口内补取。已提交的业务占用不随代码回退撤销，需受控补偿与审计；历史数据保留策略必须支持已承诺的恢复范围。'),
    ]),
]

ACCEPTANCE = [
    ('接入安全', '合成禁止值覆盖嵌套/自由文本/异常路径', 'Delta、JSON、日志与临时载体均无禁止值；计数及安全错误可追溯'),
    ('来源与更新', '乐企多包/空结果、Excel重复与修订、T&E独立变化', '无漏包、无重复计票、无误删；来源就绪与水位分别有证据'),
    ('标准化与整合', '同票三源、缺键、明细不全、冲突、半批中断', 'CSTG保留来源；DWD按确认规则整合；消费者不读半批结果'),
    ('检查覆盖', '通过/命中/不适用/未执行/失败及规则变更', '适用集合与结果版本可核对；采购/T&E轨道和规则11处置正确'),
    ('共享占用', '两端同票、同单据重试、批内重复、已占未返', '唯一有效取得、原占用不被覆盖、结果可恢复；实际排队可观察'),
    ('缺票回流', '缺票成功、缺输入、查无、超时、不完整、次日同票', '同链入池并处理；失败状态明确；不重复、不循环等待、不重置占用'),
    ('授权与审计', '跨机构/伪造调用方/越权写入/人工释放', '只读授权结果；占用只能走受控入口；事件与操作者可追溯'),
]


def all_word_text(document):
    values = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        values.extend(cell.text for row in table.rows for cell in row.cells)
    return '\n'.join(values)


def build_word():
    document = Document()
    document.core_properties.title = '艺康发票池整体架构设计方案 ' + VERSION
    document.core_properties.author = '上北智信'
    document.core_properties.subject = '数据源、分层模型、共享查询并占用、缺票回流与实施契约'
    for style_name in ['Normal', 'Heading 1', 'Heading 2', 'Heading 3', 'List Bullet']:
        style = document.styles[style_name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
    normal = document.styles['Normal']
    normal.font.size = Pt(10)
    normal.paragraph_format.line_spacing = 1.15
    normal.paragraph_format.space_after = Pt(6)
    for style_name, size in [('Heading 1', 19), ('Heading 2', 12), ('Heading 3', 10.5)]:
        document.styles[style_name].font.size = Pt(size)
        document.styles[style_name].font.color.rgb = RGBColor.from_string('205E54')

    def setup(section, landscape=False):
        section.page_width, section.page_height = (Cm(42), Cm(29.7)) if landscape else (Cm(21), Cm(29.7))
        section.top_margin = section.bottom_margin = Cm(1.4 if landscape else 1.8)
        section.left_margin = section.right_margin = Cm(1.4 if landscape else 1.8)
        section.header_distance = section.footer_distance = Cm(.75)

    setup(document.sections[0])
    header = document.sections[0].header.paragraphs[0]
    header.text = 'ECOLAB  /  发票池数据端  /  整体架构设计'
    header.runs[0].font.size = Pt(8.5)
    footer = document.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run(VERSION + '  架构评审稿  |  ').font.size = Pt(8.5)
    number = OxmlElement('w:fldSimple')
    number.set(qn('w:instr'), 'PAGE')
    footer._p.append(number)

    def paragraph(value, bold=False):
        current = document.add_paragraph()
        current.add_run(value).bold = bold
        return current

    def title(value, page=True):
        current = document.add_heading(value, level=1)
        current.paragraph_format.page_break_before = page

    def table(headers, rows, widths, size=9):
        current = document.add_table(rows=1, cols=len(headers))
        current.autofit = False
        for column, width in zip(current.columns, widths):
            column.width = Cm(width)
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
                shading.set(qn('w:fill'), 'E5EFEB' if row_index == 0 else ('F5F8F7' if row_index % 2 else 'FFFFFF'))
                cell._tc.get_or_add_tcPr().append(shading)
                for current_paragraph in cell.paragraphs:
                    current_paragraph.paragraph_format.space_before = Pt(3)
                    current_paragraph.paragraph_format.space_after = Pt(3)
                    current_paragraph.paragraph_format.line_spacing = 1.08
                    for run in current_paragraph.runs:
                        run.font.size = Pt(size)
                        run.bold = row_index == 0
        return current

    def figure(identifier, width=17.4):
        image = IMAGE_DIR / (identifier + '.png')
        picture = document.add_picture(str(image), width=Cm(width))
        picture._inline.docPr.set('descr', 'drawio:' + identifier + '|sha256=' + sha256(DRAWIO_PATH.read_bytes()).hexdigest())
        caption = paragraph('图源：' + DRAWIO_PATH.name + ' / ' + PAGE_TITLES[PAGE_IDS.index(identifier)])
        caption.runs[0].font.size = Pt(8)

    paragraph('ECOLAB  /  数据端架构评审', True).paragraph_format.space_after = Pt(35)
    cover = document.add_paragraph()
    cover.add_run('发票池\n整体架构设计方案').font.size = Pt(30)
    paragraph(VERSION + '  |  分层模型、作业编排与共享服务', True)
    paragraph('以乐企、历史 Excel 和 T&E 三类输入为起点，统一标准化与同票整合；由同一个共享 Workflow 完成业务查重、有效检查和占用登记，面向三端发布当前综合信息与当次请求结果。')
    table(['设计边界', '本版口径'], [
        ('固定对象', '原15张 iih_ 表名称、字段定义和用途保持，不因新流程重命名或重定义。'),
        ('新增对象', '安全STG、正式CSTG、服务主输出及状态/控制能力分别标为候选，不代表已建表。'),
        ('交付组织', '一个总体架构图，八张分解图；按分层和Job解释输入、处理、作用与失败边界。'),
        ('确认范围', 'P-13输入契约及状态生命周期等未定项单列；不承诺未经验证的响应SLA或上线日期。'),
    ], [3.2, 14.2])
    paragraph('文档中的对象编号仅供图、清单和流程互相定位；中文用途名不是已批准的物理名称。整套交付使用同一份对象与Job模型，现有规则种子和原DDL保持只读。')

    for chapter_index, (chapter_title, image_id, intro, sections) in enumerate(CHAPTERS):
        if chapter_index == 1:
            setup(document.add_section(WD_SECTION.NEW_PAGE), landscape=True)
            title('2  总体架构与两类流向', page=False)
            paragraph('绿色实线为数据流，蓝色虚线为作业调用或就绪控制，橙色为缺票回流。Workflow 边界与数据层不是一一对应；三端与发票池均位于 Databricks。')
            figure('overview', width=38.5)
            setup(document.add_section(WD_SECTION.NEW_PAGE))
        title(chapter_title, page=chapter_index != 1)
        paragraph(intro)
        if image_id:
            figure(image_id)
        for detail_index, (subtitle, detail) in enumerate(sections):
            current_heading = document.add_heading(subtitle, level=2)
            if image_id and detail_index == 2:
                current_heading.paragraph_format.page_break_before = True
            paragraph(detail)
        if chapter_index == 4:
            table(['Job', '触发', '主要产物', '边界'], [(code + ' ' + name, trigger, output, boundary) for code, name, trigger, _, output, boundary in JOBS], [3.1, 4.1, 4.6, 5.6], size=8.8)

    title('11  总对象清单与计数边界')
    paragraph('当前模型含原对象15项、新增实体候选13项、可复用控制能力3项。它是31项设计对象清单，不是“必须新增31张表”。若全部候选独立物化，服务相关对象会增多；复用或拆分必须在评审后更新统一清单。', True)
    for status in [PRESERVED, PROPOSED, CONTROL]:
        document.add_heading(status, level=2)
        rows = [row for row in OBJECTS if row['status'] == status]
        table(['编号/层', '对象', '记录粒度', '写入责任', '目的与更新边界'], [
            (row['id'] + '\n' + row['layer'], row['name'] or row['title'] + '\n名称待确认', row['grain'], row['writer'], row['purpose'] + '；' + row['update'])
            for row in rows
        ], [1.6, 4.0, 3.0, 3.1, 5.7], size=8.5)
    paragraph('CSTG 七张候选与原官方状态历史表分别计数；原表按既有清单归层不构成迁移授权。DWS 原四表、四项新增候选与OPS控制必须分开统计，不把视图计成另一份业务存储。')

    title('12  运行衔接与完成条件')
    paragraph('每条路径统一说明触发、读取范围、产物、消费与恢复。数据到表不会自动触发Job；T&E独立变化、旧请求恢复和模型重检都需要明确调度入口。')
    table(['路径', '触发', '交接', '完成/恢复'], PATHS, [2.0, 4.2, 5.5, 5.7], size=9)
    for subtitle, detail in [
        ('分层交接', '安全STG完整就绪后交标准化；CSTG对应范围完整后交整合；模型与检查满足发布条件后供消费。原表不增加字段时，必须用获批的伴随控制或现有框架证明完成，而非假设天然跨表事务。'),
        ('共同字段契约', '来源身份、请求批次、处理尝试和发布范围需要可关联。哪些字段已有、哪些需新增对象或受控参数承载，应在字段契约中明确，不把示意名直接当成已存在列。'),
        ('单一写入责任', '模型、权威占用、检查依据和当前综合投影分别指定唯一受控入口。WF-B不得整行抹除WF-C维护的状态，WF-E不得绕过原入口“修数据”。'),
    ]:
        document.add_heading(subtitle, level=2)
        paragraph(detail)

    title('13  实施条件与待确认事项')
    paragraph('主架构可以成稿，但以下业务口径、接口能力和实施协议未全部冻结。业务输入由相关方确认；幂等、发布、权限和恢复由我方先给出具体方案再评审，不把工程设计全部留给客户。')
    table(['编号', '事项', '确认内容', '建议参与方'], PENDING, [1.3, 3.0, 9.0, 4.1], size=8.8)
    document.add_heading('P-13  缺票定向查验输入契约', level=2).paragraph_format.page_break_before = True
    paragraph('请T&E、直采、间采与接口对接人逐项确认：每条缺票请求能否提供fplx、kprq、号码/必要代码，以及票种约定的金额或校验码；字段从哪里取得、格式是什么、如何传递、缺失怎样处理。原iih_occupy_request没有票种与开票日期，不能取requested_at冒充开票日期。')
    table(['输入组', '确认要求'], [
        ('发票号码与代码', '字符串、前导零、传统票与数电票对应关系；不拼造缺失代码。'),
        ('票种与日期', '请求fplx映射、YYYYMMDD的kprq及来源字段，未知明确待补。'),
        ('金额与校验码', 'kpje按票种确认不含税/价税合计/车价等口径；jym的条件使用联调验证。'),
        ('机构与权限', '税号与平台编号来自受控映射，身份与可查询范围绑定，不任意声明他方机构。'),
        ('关联与传递', '原表不默改；参数或获批伴随对象承接补充字段，包含请求项及异常返回约定。'),
    ], [3.4, 14.0], size=9)

    title('14  验收与阶段推进')
    paragraph('验收使用合成敏感值和获批业务样本，逐条保存输入范围、运行标识、数据/结果对账与失败恢复证据。图已画通或Job为成功，不能替代业务闭环验证。')
    table(['验证域', '场景', '通过证据'], ACCEPTANCE, [2.5, 6.0, 8.9], size=9)
    document.add_heading('推进顺序', level=2)
    paragraph('先确认新增对象、数据合同与可用/释放规则；再实现接入和CSTG/DWD的单一路径；以一张缺票金样本验证查询、入池、检查、占用及返回；最后扩展三端并发、历史初始化和故障恢复。不得跳过存量占用初始化后直接把历史票开放为可用。')
    document.add_heading('不变与未验证项', level=2)
    paragraph('本版未修改原DDL与规则种子，未调用生产API或执行实际Databricks部署。新增表与控制对象、单张各票种返回、多包行为、队列时限与公平性、跨表发布、权限正负向及完整恢复仍需按上表验收。')

    rules = load_tax_rules()
    for first, last in [(0, 7), (7, 14)]:
        title('附录  合规规则与两端处置 ' + str(first + 1) + '-' + str(last))
        paragraph('规则名称及默认处置来自现有规则种子；开发判定谓词与特殊适用条件仍按评审确认。处理结果同时保留命中证据和完成状态。')
        table(['规则', '内容', '检查对象', '采购默认', 'T&E默认'], [
            (rule['no'], rule['rule'], rule['object'], rule['purchase_type'] + ' / ' + rule['purchase_action'], rule['te_type'] + ' / ' + rule['te_action'])
            for rule in rules[first:last]
        ], [1.0, 7.1, 2.2, 3.5, 3.6], size=9)
        paragraph('规则11的提示类型与采购拒绝入账动作不能自动合并；税率与征收率不能未经确认直接取并集。业务总体码、接口返回码和作业运行状态分别解释。')
    return document


def ppt_text(slide, left, top, width, height, value, size=20, bold=False, shade=deck_style.INK):
    while (wrapped_lines(value, size, width * 72 * .92) * size * 1.3) > height * 72:
        assert size > 14, (value[:50], 'PPT text too dense')
        size -= 1
    shape = deck_style.add_text(slide, left, top, width, height, value, size, bold, shade)
    for paragraph in shape.text_frame.paragraphs:
        paragraph.space_after = PptPt(0)
        paragraph.line_spacing = 1.12
    return shape


def ppt_rows(slide, headers, rows, widths, top=2.15, row_height=.72, size=18):
    positions = [0.65]
    for width in widths[:-1]:
        positions.append(positions[-1] + width)
    for left, width, value in zip(positions, widths, headers):
        ppt_text(slide, left + .08, top, width - .18, .38, value, 15, True, deck_style.GREEN)
    for index, values in enumerate(rows):
        current_top = top + .55 + index * row_height
        for left, width, value in zip(positions, widths, values):
            ppt_text(slide, left + .08, current_top, width - .18, row_height - .09, str(value), size, bold=left == positions[0])
        deck_style.line(slide, (0.65, current_top + row_height - .06), (12.68, current_top + row_height - .06))


def add_figure_slide(presentation, identifier, notes):
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    width, height = (3000, 1800) if identifier == 'overview' else (1920, 1080)
    scale = min(13.333333 / width, 7.5 / height)
    picture_width, picture_height = width * scale, height * scale
    picture = slide.shapes.add_picture(str(IMAGE_DIR / (identifier + '.png')),
                                      Inches((13.333333 - picture_width) / 2), Inches((7.5 - picture_height) / 2),
                                      width=Inches(picture_width), height=Inches(picture_height))
    picture.name = 'drawio:' + identifier
    picture._element.nvPicPr.cNvPr.set('descr', 'sha256=' + sha256(DRAWIO_PATH.read_bytes()).hexdigest())
    diagram = next(page for page in ET.parse(DRAWIO_PATH).getroot().findall('diagram') if page.get('id') == identifier)
    refs = sorted({value for cell in diagram.findall('.//mxCell') for value in cell.get('refs', '').split(',') if value})
    objects = '\n'.join(value + ' ' + (BY_ID[value]['name'] or BY_ID[value]['title']) + '；' + BY_ID[value]['purpose'] for value in refs)
    slide.notes_slide.notes_text_frame.text = PAGE_TITLES[PAGE_IDS.index(identifier)] + '\n' + notes + '\n\n对象说明：\n' + objects
    return slide


def build_ppt():
    deck_style.VERSION = VERSION
    presentation = Presentation()
    presentation.slide_width, presentation.slide_height = Inches(13.333333), Inches(7.5)
    presentation.core_properties.title = '艺康发票池整体架构设计汇报 ' + VERSION
    presentation.core_properties.author = '上北智信'
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    ppt_text(slide, .8, .65, 10, .4, 'ECOLAB   /   整体架构设计评审', 15, shade=deck_style.MUTED)
    deck_style.rectangle(slide, .8, 1.75, .8, .05, deck_style.GREEN)
    ppt_text(slide, .8, 2.15, 9.4, 1.8, '发票池\n整体架构设计', 43, True)
    ppt_text(slide, .85, 4.75, 11.4, .7, '数据来源与分层   ·   Workflow 编排   ·   共享查询并占用', 20, shade=deck_style.MUTED)
    ppt_text(slide, .85, 6.35, 11.4, .55, VERSION + '  架构评审稿  /  原 iih_ 定义保持，新增对象单列确认', 15, shade=deck_style.MUTED)
    slide.notes_slide.notes_text_frame.text = '从总体架构解释分层、对象与作业责任。主链已成型，但输入、生命周期、发布和恢复仍需具体实施契约；不宣称生产验收完成。'

    slide = deck_style.new_slide(presentation, '两条主线，共用一套核心处理', '总体设计', '方案第1、2章',
                                '一条是来源到模型，一条是业务请求到占用结果；缺票分支回到同一模型链，不重复实现标准化、整合和14项检查。')
    for left, number, heading, body in [
        (.65, '01', '数据主线', '乐企 / Excel / T&E\n安全接入与标准化\n同票整合、合规与发布'),
        (4.85, '02', '共享业务能力', '同一共享 Job 排队\n查重、验真与有效检查\n写入占用后返回逐票结果'),
        (9.05, '03', '共同约束', '原 iih_ 定义保持\n状态、版本与证据可追溯\n新增对象及未决条件明确'),
    ]:
        ppt_text(slide, left, 2.1, 1.0, .65, number, 34, True, 'C4D6CE')
        ppt_text(slide, left, 3.05, 3.55, .5, heading, 25, True)
        ppt_text(slide, left, 3.9, 3.55, 1.75, body, 21, shade=deck_style.MUTED)
    deck_style.note(slide, 'CSTG 实际落表；T&E 直接读取；DWS 同时提供当前综合信息和本次请求结果。')

    add_figure_slide(presentation, 'overview', '总体图同时表达数据流、Job控制流、缺票回流和三端结果读取。蓝色虚框为工作流边界；并发1不替代完整提交和失败恢复。')
    add_figure_slide(presentation, 'ingest', CHAPTERS[1][2] + '\n' + '\n'.join(value for _, value in CHAPTERS[1][3]))

    slide = deck_style.new_slide(presentation, '三类输入，保留各自的真实粒度', '接入设计', '方案第3章',
                                '乐企是嵌套票面，Excel是带组号的多sheet，T&E是已结构化宽表及业务关系。不能用同一模板假装覆盖所有来源，也不能把费用行当商品明细。')
    ppt_rows(slide, ['来源', '结构与特点', '设计考虑'], [
        ('乐企', '票头 + hwxx + 特定要素\n增量与单张接口封装不同', '先适配再复用；未知字段不直接落地'),
        ('Excel', '基础信息 / 信息汇总 / 业务要素\n另有合计与说明', '按实际模板识别；文件修订有范围'),
        ('T&E', '发票宽表 + 报销/费用/匹配\n唯一键缺失及状态变体需处理', '直接白名单读；票面与占用证据分工'),
    ], [1.4, 5.45, 5.15], row_height=1.12, size=20)
    deck_style.note(slide, '采集阶段新增建议为两类安全记录；来源水位与控制状态优先核对已有元数据能力。')

    add_figure_slide(presentation, 'cstg-dwd', '\n'.join(value for _, value in CHAPTERS[2][3]))
    slide = deck_style.new_slide(presentation, '标准化保留差异，整合形成一张票', '模型设计', '方案第4章',
                                '同票三源在CSTG仍是三份可追溯来源记录，DWD才按已确认键和字段规则归并。头子金额不重复累计，明细选择需要证据。')
    ppt_rows(slide, ['阶段', '处理', '不能混淆'], [
        ('CSTG', '字段 / 类型 / 编码统一\n按来源保存质量与定位', '不是跨来源直接去重，也不是三份金额相加'),
        ('DWD', '识别同票、比较内容、选择或补充\n核对头 / 明细 / 扩展', '不能无条件“后到覆盖”，也不能补造缺失明细'),
        ('发布', '确认同一处理范围完整可用\n由约定控制机制对外发布', '单表写入成功不等于整张票已完成'),
    ], [1.4, 5.45, 5.15], row_height=1.12, size=20)
    deck_style.note(slide, '新增CSTG名称待确认；原三张统一票面表及官方状态历史定义不动。')

    add_figure_slide(presentation, 'dws', '\n'.join(value for _, value in CHAPTERS[3][3]))
    slide = deck_style.new_slide(presentation, '当前状态与当次请求，两个粒度', '服务设计', '方案第5章',
                                '当前综合信息可随状态更新，请求结果保留当时含义。A单据重试与B单据请求同票不同；采购与TE税检轨道不同，不能压成全局可用布尔值。')
    for left, heading, body in [
        (.65, '当前发票综合信息', '一张票的当前摘要\n票面、官方状态、分轨检查及占用\n用于查询，不替代权威占用登记'),
        (7.05, '请求综合结果', '调用方 / 批次 / 单据 / 请求项\n当次分项结论及占用动作\n释放后也不改写过去请求含义'),
    ]:
        ppt_text(slide, left, 2.2, 5.5, .55, heading, 25, True, deck_style.GREEN)
        ppt_text(slide, left, 3.15, 5.5, 2.25, body, 22, shade=deck_style.MUTED)
    deck_style.line(slide, (6.65, 2.15), (6.65, 5.8))
    deck_style.note(slide, '不能由两个作业分别整行覆盖汇总；字段归属或统一投影维护机制必须明确。')

    add_figure_slide(presentation, 'jobs', '五类Job按职责区分；T&E独立变化必须可触发；WF-B支持定向范围；缺票时WF-B不得反向等待当前WF-C。')
    slide = deck_style.new_slide(presentation, '触发、就绪、提交、消费分别定义', '运行设计', '方案第6、12章',
                                '表有新数据不会自动启动任务。T&E来源同步、Excel文件登记、共享请求就绪及发布完成各有协议；不能把技术运行成功作为全部业务可用。')
    ppt_rows(slide, ['路径', '触发与交接', '完成/恢复'], [(row[0], row[1] + '\n' + row[2], row[3]) for row in PATHS],
             [1.6, 6.2, 4.2], top=1.95, row_height=.65, size=17)
    deck_style.note(slide, 'T&E 更新不能被“乐企今天没新票”或“乐企接口失败”永久挡住。')

    add_figure_slide(presentation, 'occupancy', '\n'.join(value for _, value in CHAPTERS[5][3]))
    slide = deck_style.new_slide(presentation, '占用提交成功，才返回本次取得', '业务流程', '方案第7章',
                                '可用门槛待确认。此示例假设三票均满足可用规则且TE先执行。共享Job串行不会自动解决跨表事务、权限旁路或批内重复。')
    ppt_rows(slide, ['执行顺序', '请求票', '结果'], [
        ('T&E / 单据A', '001、002', '均提交给 A；返回本次取得占用'),
        ('间采 / 单据B', '002、003', '002 已被 A 占用；003 提交给 B'),
        ('A 的原请求重试', '001、002', '恢复既有受理/结果，不重新分配'),
        ('A 后续合法释放', '按获批范围', '改变当前关系，保留旧请求历史'),
    ], [2.5, 2.1, 7.4], row_height=.82, size=19)
    deck_style.note(slide, '已占未返不能自动释放；父Job后续失败是否释放，必须按业务事实确认。')

    slide = deck_style.new_slide(presentation, '十四项合规与查重验真分工', '检查设计', '方案第9章',
                                '规则种子按票头2/11/13、明细1/3/4/5/6/12/14、扩展7/8/9/10分组。WF-B主算税检，WF-C重判当前业务查重、验真及核对结果有效性。')
    ppt_rows(slide, ['能力', '执行位置', '依据与边界'], [
        ('入池去重', 'WF-B 标准化 / 整合', '避免重复事实，不等于拒绝报销'),
        ('业务查重', 'WF-C 每次请求', '当前权威占用 + 单据身份；不复用昨日未占用'),
        ('验真', 'WF-C 共享查验能力', '有效证据可复用；缺失/失效再按接口契约查询'),
        ('14项合规', 'WF-B 主算 / 复用实现补检', '按票种与轨道适用；缺数据、未执行不默认通过'),
    ], [2.0, 3.7, 6.3], row_height=.82, size=19)
    deck_style.note(slide, '1~5采购禁止/T&E提示；6、14在T&E不启用；规则11类型与动作差异保留确认。')

    slide = deck_style.new_slide(presentation, '检查结果可以复用，但必须有效', '检查设计', '方案第9章',
                                '匹配票面、规则、参考版本和轨道，并证明适用规则完成才能复用。无hit不等于通过，HTTP成功不等于验真成功。整体结果不能掩盖分项状态。')
    for index, (title_text, detail) in enumerate([
        ('依据一致', '票面内容 / 规则 / 参考版本 / 业务轨道'),
        ('范围完成', '适用规则完成，未执行和失败单独表达'),
        ('业务当前', '占用必须结合当前有效关系与本次单据'),
        ('变化重检', '票面补全、规则变化或结论失效时补检'),
    ]):
        top = 2.15 + index * .94
        ppt_text(slide, .75, top, 2.2, .42, title_text, 23, True, deck_style.GREEN)
        ppt_text(slide, 3.35, top, 9.1, .55, detail, 21)
        deck_style.line(slide, (.65, top + .73), (12.65, top + .73))
    deck_style.note(slide, '入池、检查通过、占用成功分别记录；合规失败的安全真实票面不因失败被丢弃。')

    add_figure_slide(presentation, 'backfill', '\n'.join(value for _, value in CHAPTERS[6][3]))
    slide = deck_style.new_slide(presentation, 'P-13：补查请求需要完整查询要素', '实施条件', '方案第13章',
                                '原occupy_request有号码代码购方税号，但没有票种和开票日期。补充字段通过受控参数或获批伴随对象承载，不能默改原表，也不能用请求日期替代开票日期。')
    ppt_rows(slide, ['要素', '需要明确', '边界'], [
        ('号码 / 代码', '来源字段、传统票/数电票对应', '保留字符串与前导零'),
        ('fplx / kprq', '票类映射、真实开票日期', '原请求表未包含，不能推测'),
        ('kpje / jym', '票种条件及金额/校验码口径', '不是全部票种统一传价税合计'),
        ('身份 / 传递', '机构授权、批次/请求项、参数通道', '缺值明确待补，不当查无或通过'),
    ], [2.0, 5.0, 5.0], row_height=.82, size=19)
    deck_style.note(slide, '确认方：三端技术负责人 + 乐企接口对接人；产物：字段契约和脱敏样例。')

    add_figure_slide(presentation, 'control', '\n'.join(value for _, value in CHAPTERS[8][3]))
    slide = deck_style.new_slide(presentation, '六个闭环决定方案能否稳定运行', '实施条件', '方案第10、14章',
                                '架构主干可解释不等于详细设计冻结或验收通过。业务门槛和释放需客户确认，幂等发布监控由我方提出具体实现，不把所有工程问题留空。')
    ppt_rows(slide, ['闭环', '需要补实'], [
        ('触发与就绪', 'T&E独立变化、读取范围、READY与完成信号'),
        ('占用生命周期', '存量初始化、退回取消解绑、人工释放与审计'),
        ('一致性与恢复', '日批/按需重叠、半批、已占未返、重试与排队超时'),
        ('可用与结果', '分轨处置、未完成/部分成功、有效期与重算语义'),
        ('对象与写入', '原表/新增/视图/OPS分开，明确粒度与唯一维护入口'),
        ('安全与验收', '白名单、授权、日志、保留、告警及恢复金样本'),
    ], [2.6, 9.4], top=1.95, row_height=.65, size=19)
    deck_style.note(slide, '历史票入池 ≠ 存量占用已初始化；并发度1 ≠ 多表事务。')

    slide = deck_style.new_slide(presentation, '总对象清单：不把候选数量当定案', '模型范围', '方案第11章',
                                '15个原对象、13个新增实体候选、3个控制能力统一编号。统计的是设计对象，不是承诺全部新增31表。状态历史和逻辑分层不意味着迁移原地址。')
    ppt_rows(slide, ['类别', '本版数量', '解释'], [
        ('沿用原定义', '15', '原iih_名称、字段、用途及已确认地址保持'),
        ('新增实体候选', '13', '安全STG 2 + CSTG 7 + DWS主输出/状态 4'),
        ('控制能力', '3', '水位、请求、发布；优先核对企业元数据复用'),
        ('服务视图', '另列契约', '授权封装及查询定义，不额外复制业务事实'),
    ], [3.0, 1.7, 7.3], row_height=.84, size=20)
    deck_style.note(slide, '当前占用/事件若拆表，或控制能力独立落表，应显式更新总清单。')

    for first, last in [(0, 7), (7, 13)]:
        slide = deck_style.new_slide(presentation, '待确认清单  ' + PENDING[first][0] + ' 至 ' + PENDING[last - 1][0],
                                     '实施条件', '方案第13章', '问题编号与Word共用。状态为待确认/待实施，不因写入本汇报就视为客户批准。')
        ppt_rows(slide, ['编号', '事项', '需要确认的内容'], [(code, title_text, detail) for code, title_text, detail, _ in PENDING[first:last]],
                 [1.0, 2.6, 8.4], top=1.95, row_height=.55, size=17)
        deck_style.note(slide, '固定约束：iih_ 原定义不动；任何必要变更单列影响并获批。')

    slide = deck_style.new_slide(presentation, '以金样本验证完整业务链', '验证安排', '方案第14章',
                                '从一张缺票开始，记录接口结果、来源安全记录、整合票面、检查依据、占用提交与上游结果；次日增量再次出现不重复且不清占用。再覆盖失败分支。')
    ppt_rows(slide, ['验证域', '需要的证据'], [(name, evidence) for name, _, evidence in ACCEPTANCE],
             [2.2, 9.8], top=1.95, row_height=.55, size=17)
    deck_style.note(slide, '本交付验证的是设计内容与展示一致性；生产链路按获批环境和样本另行执行。')

    add_figure_slide(presentation, 'reference', '\n'.join(value for _, value in CHAPTERS[7][3]))
    rules = load_tax_rules()
    for first, last in [(0, 7), (7, 14)]:
        slide = deck_style.new_slide(presentation, '合规规则与两端处置  ' + str(first + 1) + '-' + str(last),
                                     '备查附录', '方案附录 / 规则种子', '规则名与采购/T&E处置从现有规则种子读取，与Word同源。规则11动作差异保留，输入不足与未执行不能作为通过。')
        ppt_rows(slide, ['编号', '规则', '采购', 'T&E'], [
            (str(rule['no']), rule['rule'], rule['purchase_type'] + '\n' + rule['purchase_action'], rule['te_type'] + '\n' + rule['te_action'])
            for rule in rules[first:last]
        ], [0.7, 6.1, 2.6, 2.6], top=1.95, row_height=.65, size=16)
    return presentation


def validate_word(document):
    text = all_word_text(document)
    for value in ['CSTG 利用客户已有 schema 实体落表', '当前发票综合信息', '请求综合结果', 'P-13', 'checkInputInvoice', 'cyjgxx', '并发上限 1', '同一个共享 Job', '14项', '历史票入池不等于历史占用已初始化']:
        assert value in text, value
    for row in OBJECTS:
        assert row['id'] in text and (row['name'] or row['title']) in text, row['id']
    for rule in load_tax_rules():
        assert rule['rule'] in text
    assert len(document.inline_shapes) == len(PAGE_IDS), len(document.inline_shapes)
    assert any(abs(section.page_width.cm - 42) < .1 for section in document.sections)
    assert 'run-now 返回 run_id' not in text


def validate_ppt(presentation):
    diagrams = ET.parse(DRAWIO_PATH).getroot()
    text, seen_pages = [], set()
    digest = sha256(DRAWIO_PATH.read_bytes()).hexdigest()
    for slide in presentation.slides:
        assert slide.has_notes_slide
        text.append(slide.notes_slide.notes_text_frame.text)
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0
            assert shape.left + shape.width <= presentation.slide_width + 3
            assert shape.top + shape.height <= presentation.slide_height + 3
            if shape.has_text_frame:
                text.append(shape.text)
            if shape.name.startswith('drawio:'):
                identifier = shape.name.split(':', 1)[1]
                assert identifier not in seen_pages
                seen_pages.add(identifier)
                assert shape.image.blob == (IMAGE_DIR / (identifier + '.png')).read_bytes()
                assert digest in shape._element.nvPicPr.cNvPr.get('descr', '')
                diagram = next(page for page in diagrams.findall('diagram') if page.get('id') == identifier)
                text.extend(cell.get('value', '') for cell in diagram.findall('.//mxCell'))
    assert seen_pages == set(PAGE_IDS)
    assert validate_diagrams(diagrams) == len(OBJECTS)
    content = '\n'.join(text)
    for value in ['P-13', 'CSTG 实际落表', '当前发票综合信息', '请求综合结果', '并发上限1', '同一个共享', 'checkInputInvoice']:
            assert ''.join(value.split()) in ''.join(content.split()), value
    for row in OBJECTS:
        assert row['id'] in content and (row['name'] or row['title']) in content, row['id']
    for rule in load_tax_rules():
        assert rule['rule'] in content
    assert 20 <= len(presentation.slides) <= 32, len(presentation.slides)


def validate_packages(word=True, ppt=True):
    if word:
        validate_word(Document(WORD_PATH))
        with ZipFile(WORD_PATH) as package:
            assert package.testzip() is None
            actual = {sha256(package.read(name)).hexdigest() for name in package.namelist() if name.startswith('word/media/')}
            expected = {sha256((IMAGE_DIR / (identifier + '.png')).read_bytes()).hexdigest() for identifier in PAGE_IDS}
            assert actual == expected, 'Word embedded images differ from current diagram exports'
    if ppt:
        validate_ppt(Presentation(PPT_PATH))
        with ZipFile(PPT_PATH) as package:
            assert package.testzip() is None


def verify_office(directory):
    import fitz
    import win32com.client
    import _verify_design_outputs as legacy

    directory.mkdir(parents=True, exist_ok=True)
    application = win32com.client.DispatchEx('Word.Application')
    application.Visible = False
    application.DisplayAlerts = 0
    document = None
    pdf_path = directory / 'word.pdf'
    try:
        document = application.Documents.Open(str(WORD_PATH), ReadOnly=True, AddToRecentFiles=False)
        document.Repaginate()
        document.ExportAsFixedFormat(str(pdf_path), 17)
    finally:
        if document is not None:
            document.Close(False)
        application.Quit(False)
    pages, images = [], []
    with fitz.open(pdf_path) as pdf:
        for index, page in enumerate(pdf):
            text = page.get_text().strip()
            image_count = len(page.get_images())
            assert len(text) > 150 or (image_count and len(text) > 40), ('near-blank Word page', index + 1, len(text))
            filename = directory / ('word-' + str(index + 1).zfill(2) + '.png')
            page.get_pixmap(matrix=fitz.Matrix(1.25, 1.25)).save(filename)
            images.append(filename)
            pages.append(dict(page=index + 1, characters=len(text), images=image_count, width=page.rect.width, height=page.rect.height))
    legacy.contact_sheet(images, directory / 'word-contact.png', columns=4, tile=(300, 420))
    legacy.PPT_PATH = PPT_PATH
    overflows = legacy.render_ppt(directory)
    report = dict(word_pages=pages, ppt_slides=len(Presentation(PPT_PATH).slides), ppt_overflows=overflows,
                  drawio_sha256=sha256(DRAWIO_PATH.read_bytes()).hexdigest())
    (directory / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('OFFICE_DIR:', directory, flush=True)
    print('WORD_PAGES:', len(pages), 'PPT_SLIDES:', report['ppt_slides'], flush=True)
    print('PPT_OVERFLOWS:', json.dumps(overflows, ensure_ascii=False), flush=True)
    assert not overflows, 'Native PowerPoint text overflow'
    print('PASS: native Office pages and text bounds.', flush=True)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--word-only', action='store_true')
    group.add_argument('--ppt-only', action='store_true')
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--verify-only', action='store_true')
    parser.add_argument('--render-dir', type=Path)
    arguments = parser.parse_args()
    before = protection_hashes()
    validate_model()
    validate_diagrams(ET.parse(DRAWIO_PATH).getroot())
    assert all((IMAGE_DIR / (identifier + '.png')).is_file() for identifier in PAGE_IDS)
    if not arguments.verify_only:
        if not arguments.ppt_only:
            document = build_word()
            validate_word(document)
            document.save(WORD_PATH)
            print('WORD:', WORD_PATH, flush=True)
        if not arguments.word_only:
            presentation = build_ppt()
            validate_ppt(presentation)
            presentation.save(PPT_PATH)
            print('PPT:', PPT_PATH, 'slides=', len(presentation.slides), flush=True)
    validate_packages(word=not arguments.ppt_only, ppt=not arguments.word_only)
    assert before == protection_hashes(), 'Protected original DDL or rule workbook changed'
    print('PASS: model, content, packages, embedded diagrams and protected originals.', flush=True)
    if arguments.verify or arguments.verify_only:
        assert not arguments.word_only and not arguments.ppt_only
        directory = arguments.render_dir or Path(tempfile.mkdtemp(prefix='invoice-v3-office-'))
        verify_office(directory)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()