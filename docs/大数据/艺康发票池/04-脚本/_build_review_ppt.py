# -*- coding: utf-8 -*-
"""根据 V2.1 技术设计生成可编辑的技术汇报演示稿。"""
import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from docx import Document
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

from _build_detail_design import OUT as WORD_PATH, OUTPUT_DIR, VERSION, LAYERS, JOBS, TE_APPROVAL_ROWS, TE_PAYMENT_ROWS, load_tax_rules, text_of
from _build_table_flow import OUT as DRAWIO_PATH, IMAGE_DIR, PAGE_IDS, TABLES, validate as validate_diagrams

OUT = OUTPUT_DIR / '艺康发票池-技术方案汇报.pptx'
INK, MUTED, GREEN = '243630', '596B63', '206A57'
PALE, LINE, WHITE, ROSE = 'EFF5F1', 'D7E1DB', 'FFFFFF', '9A4C61'
SLIDE_WIDTH, SLIDE_HEIGHT = 13.333333, 7.5


def color(value):
    return RGBColor.from_string(value)


def remove_effects(shape):
    shape._element.spPr.append(OxmlElement('a:effectLst'))
    for effect in shape._element.iter('{http://schemas.openxmlformats.org/drawingml/2006/main}effectRef'):
        effect.set('idx', '0')


def add_text(slide, left, top, width, height, value, size=20, bold=False, shade=INK, align=PP_ALIGN.LEFT):
    shape = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
    remove_effects(shape)
    shape.name = 'text:' + value.split('\n')[0][:36]
    frame = shape.text_frame
    frame.margin_left = frame.margin_right = 0
    frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.text = value
    for paragraph in frame.paragraphs:
        paragraph.alignment = align
        paragraph.space_after = Pt(5)
        paragraph.line_spacing = 1.1
        for run in paragraph.runs:
            run.font.name = 'Aptos'
            run.font.size = Pt(size)
            run.font.bold = bold
            run.font.color.rgb = color(shade)
            east_asia = OxmlElement('a:ea')
            east_asia.set('typeface', '微软雅黑')
            run._r.get_or_add_rPr().append(east_asia)
    return shape


def rectangle(slide, left, top, width, height, fill=PALE, outline=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(left), Inches(top), Inches(width), Inches(height))
    remove_effects(shape)
    shape.name = 'surface'
    shape.fill.solid()
    shape.fill.fore_color.rgb = color(fill)
    if outline:
        shape.line.color.rgb = color(outline)
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    return shape


def line(slide, start, end, shade=LINE, arrow=False, width=1.4):
    shape = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(start[0]), Inches(start[1]), Inches(end[0]), Inches(end[1]))
    remove_effects(shape)
    shape.line.color.rgb = color(shade)
    shape.line.width = Pt(width)
    if arrow:
        arrow_end = OxmlElement('a:tailEnd')
        arrow_end.set('type', 'triangle')
        arrow_end.set('w', 'sm')
        arrow_end.set('len', 'sm')
        shape._element.spPr.get_or_add_ln().append(arrow_end)
    return shape


def new_slide(presentation, title, section, reference, notes):
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = color(WHITE)
    add_text(slide, 0.65, 0.34, 9.5, 0.28, 'ECOLAB   /   发票池数据端   /   ' + section, 11, shade=MUTED)
    add_text(slide, 0.65, 0.88, 12.0, 0.62, title, 30, True)
    rectangle(slide, 0.65, 1.64, 0.62, 0.045, GREEN)
    line(slide, (0.65, 7.08), (12.68, 7.08))
    add_text(slide, 0.65, 7.17, 11.2, 0.2, '数据端技术设计 ' + VERSION + '  |  ' + reference, 10, shade=MUTED)
    add_text(slide, 12.1, 7.14, 0.55, 0.26, str(len(presentation.slides)).zfill(2), 12, shade=MUTED, align=PP_ALIGN.RIGHT)
    slide.notes_slide.notes_text_frame.text = reference + '\n\n' + notes
    return slide


def note(slide, value, top=6.61):
    add_text(slide, 0.65, top, 12.0, 0.35, value, 13, shade=MUTED)


def add_drawio_slide(presentation, identifier, notes):
    document = ET.parse(DRAWIO_PATH).getroot()
    diagram = next(page for page in document.findall('diagram') if page.get('id') == identifier)
    image_path = IMAGE_DIR / (identifier + '.png')
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    picture = slide.shapes.add_picture(str(image_path), 0, 0, width=presentation.slide_width, height=presentation.slide_height)
    picture.name = 'drawio:' + identifier
    picture._element.nvPicPr.cNvPr.set('descr', diagram.get('name') + ' | ' + DRAWIO_PATH.name + ' | sha256=' + sha256(DRAWIO_PATH.read_bytes()).hexdigest())
    add_text(slide, 12.85, 7.18, 0.35, 0.22, str(len(presentation.slides)).zfill(2), 10, shade=MUTED, align=PP_ALIGN.RIGHT)
    descriptions = [cell.get('object_name') + '：' + cell.get('function', '') + '；目的：' + cell.get('purpose', '') for cell in diagram.findall('.//mxCell') if cell.get('object_name')]
    slide.notes_slide.notes_text_frame.text = '图源：' + DRAWIO_PATH.name + ' / ' + diagram.get('name') + '\n\n' + notes + '\n\n' + '\n'.join(descriptions)
    return slide


def stage(slide, left, top, width, title, detail, identifier=None, height=2.0):
    rectangle(slide, left, top, width, height, 'F7F9F7')
    rectangle(slide, left, top, width, 0.04, GREEN)
    title_top = top + 0.24
    if identifier:
        add_text(slide, left + 0.18, top + 0.2, width - 0.36, 0.28, identifier, 14, True, GREEN)
        title_top = top + 0.67
    add_text(slide, left + 0.18, title_top, width - 0.36, 0.45, title, 22, True)
    add_text(slide, left + 0.18, title_top + 0.64, width - 0.36, height - (title_top - top) - 0.78, detail, 18, shade=MUTED)


def build_presentation():
    word_text = text_of(Document(WORD_PATH))
    assert '直接写入 STG' in word_text and '先到先得' in word_text and '并发度 1' in word_text
    validate_diagrams(ET.parse(DRAWIO_PATH).getroot())
    presentation = Presentation()
    presentation.slide_width = Inches(SLIDE_WIDTH)
    presentation.slide_height = Inches(SLIDE_HEIGHT)
    presentation.core_properties.title = '艺康发票池数据端技术方案'
    presentation.core_properties.subject = '安全接入、分层模型、作业编排与下游对接'
    presentation.core_properties.author = '上北智信'

    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    add_text(slide, 0.8, 0.65, 8.5, 0.4, 'ECOLAB   /   技术评审', 14, shade=MUTED)
    rectangle(slide, 0.8, 2.1, 0.85, 0.055, GREEN)
    add_text(slide, 0.8, 2.48, 8.0, 1.95, '发票池数据端\n技术方案', 43, True)
    add_text(slide, 0.85, 5.0, 8.9, 0.5, '数据接入   ·   分层模型   ·   作业编排   ·   下游对接', 18, shade=MUTED)
    add_text(slide, 0.85, 6.65, 6.0, 0.3, VERSION + '  /  架构与实施设计', 13, shade=MUTED)
    for index, (name, label, _, _) in enumerate(LAYERS):
        top = 2.02 + 0.93 * index
        rectangle(slide, 10.0, top, 2.45, 0.68, PALE)
        add_text(slide, 10.18, top + 0.13, 1.0, 0.35, name, 19, True, GREEN)
        add_text(slide, 11.22, top + 0.17, 1.05, 0.32, label, 15, shade=MUTED)
        if index < 3:
            line(slide, (11.22, top + 0.71), (11.22, top + 0.90), GREEN, True)
    slide.notes_slide.notes_text_frame.text = '以技术设计为主线，说明数据如何安全进入 STG、各层职责、更新机制与作业编排。演示不包含需求背景、实施工期或上线承诺。'

    slide = new_slide(presentation, '处理流程与职责边界', '总体设计', '第 1、2、8、12 章',
        '先说明三段责任。接入处理必须在首次持久化之前完成敏感字段过滤；分层加工负责规范化和整合；服务输出负责对外契约。处理链由批次关联，不传原始报文。')
    for left, number, title, detail in [
        (0.65, '01', '接入处理', '接口内存解析\n敏感字段过滤\n安全数据直写 STG'),
        (4.85, '02', '分层加工', '统一字段与状态\n关联票头、明细、扩展\n完整版本校验后发布'),
        (9.05, '03', '结果服务', '发票查询与检查结论\n串行占用登记，先到先得\n结果表供上游 Task 读取'),
    ]:
        add_text(slide, left, 2.15, 1.2, 0.65, number, 36, True, 'C8D7CF')
        add_text(slide, left, 3.05, 3.55, 0.5, title, 25, True)
        add_text(slide, left, 3.86, 3.55, 1.55, detail, 21, shade=MUTED)
    line(slide, (4.05, 3.31), (4.55, 3.31), GREEN, True)
    line(slide, (8.25, 3.31), (8.75, 3.31), GREEN, True)
    rectangle(slide, 0.65, 5.92, 12.0, 0.47, PALE)
    add_text(slide, 0.85, 6.02, 11.6, 0.28, '接入只处理结构与安全；业务规则在标准化和判定阶段执行。', 16, shade=GREEN)

    add_drawio_slide(presentation, 'table-overview', '第1、4章：按四层定位具体表名。15张是原v0 DDL草案，7张为后续建议，视图另计；均不代表已部署。STG是安全数据首次持久化，CSTG统一字段，DWD形成同版票面，DWS提供授权结果。REF/OPS是支撑，不是额外加工层。')

    slide = new_slide(presentation, '接口响应直接写入 STG', '接入设计', '第 2、9 章',
        '未过滤内容在同一接入进程的有界内存中完成处理。gzip/base64 不是加密；原包不写文件，也不进入 Spark 缓存、Task 参数或日志。安全校验和 STG 写入成功之后，才提交该包的进度。')
    labels = [('请求接口', '税号 / 票种\n日期 / 包号'), ('解码解析', 'base64 / gzip\nJSON'), ('字段过滤', '白名单\n递归处理'), ('安全校验', '禁止值检查\n未知项阻断'), ('写入 STG', '安全载荷\n批次元数据'), ('登记成功', '记录计数\n提交进度')]
    for index, (title, detail) in enumerate(labels):
        left = 0.65 + 2.04 * index
        rectangle(slide, left, 2.56, 1.78, 1.9, 'F7F9F7')
        add_text(slide, left + 0.12, 2.8, 1.54, 0.42, title, 20, True)
        add_text(slide, left + 0.12, 3.49, 1.54, 0.74, detail, 16, shade=MUTED)
        if index < 5:
            line(slide, (left + 1.81, 3.08), (left + 2.0, 3.08), GREEN, True)
    rectangle(slide, 0.65, 4.72, 7.9, 0.055, GREEN)
    add_text(slide, 0.65, 4.97, 7.9, 0.4, '同一接入 Task 内完成，未过滤内容不跨 Task 传递', 17, True, GREEN)
    add_text(slide, 0.65, 5.74, 5.75, 0.68, '日志只记录请求标识、计数和安全错误码。', 18, shade=MUTED)
    add_text(slide, 7.12, 5.74, 5.5, 0.86, '过滤字段不进入 JSON 备用列。\n已删除的敏感信息不可恢复。', 18, shade=MUTED)

    slide = new_slide(presentation, '历史文件与 T&E 分别接入', '接入设计', '第 3、7 章',
        '历史 Excel 是输入交接文件，不是我方原始归档层。客户先清除敏感值，解析器再检查。T&E 票面按白名单增量入池，审批和付款状态则按请求范围读取。不能把错误日志或附件正文当作常规票面源全量复制。')
    line(slide, (6.63, 2.12), (6.63, 6.46))
    add_text(slide, 0.65, 2.1, 5.55, 0.48, '历史 Excel', 25, True, GREEN)
    add_text(slide, 7.13, 2.1, 5.55, 0.48, 'T&E 源表', 25, True, GREEN)
    left_rows = [('输入', '客户交付已清除敏感值的文件'), ('结构解析', '按工作表组识别票头、明细和扩展'), ('来源定位', '文件摘要、sheet 名与原始行号'), ('下游加工', '过滤后写 STG，再进入统一处理链')]
    right_rows = [('票面入池', '显式读取批准列，形成安全投影'), ('增量范围', '按公司、期间及可靠变更轴限定'), ('占用查询', '按请求涉及的票和单据读取状态'), ('读取边界', '不读取身份证列，不复制附件正文')]
    for left, rows in [(0.65, left_rows), (7.13, right_rows)]:
        for index, (label, detail) in enumerate(rows):
            top = 3.0 + 0.83 * index
            add_text(slide, left, top, 1.15, 0.4, label, 16, True)
            add_text(slide, left + 1.35, top, 4.15, 0.58, detail, 18, shade=MUTED)
    note(slide, '结构解析不等于业务加工；税率转换、字段映射与跨来源归并统一在后续处理。')

    add_drawio_slide(presentation, 'table-model', '第5、6章：三个票面表分别管理票头、明细与异构扩展，按inv_key和model_version关联。官方状态历史不是业务占用，也不是扩展表的子表。WF-B统一写入候选版本，核对后登记发布台账；当前票面服务只读取已发布版本。')
    add_drawio_slide(presentation, 'table-service', '第10～12章：请求明细和批次受理不是同一粒度；税检运行记录与命中明细分别证明检查完成和具体触发项。WF-C串行写逐行占用判定与查验记录，WF-B写税检运行和命中；上游后续 Task 经服务视图读取已发布结果。')

    slide = new_slide(presentation, '完整版本校验后再发布', '更新策略', '第 6 章',
        '不采用先删除明细再插入的中间可见状态。新版本写成候选，逐表完成后校验，最后切换发布台账。Delta 单表事务不等于跨表原子性；服务视图按已发布 model_version 关联头和子表，失败时保持旧版可读。')
    stages = [('候选版本', '票头、明细、扩展\n使用同一模型版本\n相同输入幂等写入'), ('一致性核对', '主子关系与条数\n金额及处理完整性\n失败不推进发布'), ('发布版本', '更新发布台账\n服务视图读取同版数据\n保留检查与来源信息')]
    for index, (title, detail) in enumerate(stages):
        left = 0.65 + 4.2 * index
        stage(slide, left, 2.28, 3.6, title, detail, height=2.65)
        if index < 2:
            line(slide, (left + 3.7, 3.38), (left + 4.08, 3.38), GREEN, True)
    add_text(slide, 0.65, 5.53, 5.75, 0.85, '成功\n对外切换完整的新版本。', 19, shade=GREEN)
    add_text(slide, 7.0, 5.53, 5.6, 0.85, '失败\n旧版本继续可读，按批次重跑。', 19, shade=MUTED)
    note(slide, '来源优先级、字段清空、删除和不完整票面处理规则仍需确认。')

    slide = new_slide(presentation, '增量、水位与重跑', '更新策略', '第 7 章',
        '三条读取路径分别管理。乐企按 T+1 每日一批拉取前一天数据，以归集日期和包级台账推进，回看窗口仅用于补偿；T&E 以可靠变更轴固定批次范围，成功后才提交水位；占用判定以池内台账为准，来源状态互补，仍受源同步时效限制。')
    rows = [
        ('乐企', 'T+1 归集日期 + 包级台账', '每日拉取前一天；窗口回看仅用于补偿\n开放日期不因一次空结果停止采集'),
        ('T&E', '对象水位 + 固定批次上界', '按范围读取，成功后提交水位\n更新时间、迟到和解绑语义需核实'),
        ('占用', '池内台账 + 来源状态互补', '登记与释放以台账为准\n记录状态时间与读取时间'),
    ]
    for index, (name, strategy, detail) in enumerate(rows):
        top = 2.15 + 1.28 * index
        add_text(slide, 0.65, top + 0.08, 1.15, 0.4, name, 23, True, GREEN)
        add_text(slide, 2.0, top + 0.1, 4.5, 0.54, strategy, 21, True)
        add_text(slide, 7.05, top + 0.07, 5.55, 0.85, detail, 18, shade=MUTED)
        line(slide, (0.65, top + 1.02), (12.65, top + 1.02))
    note(slide, 'STG 前失败：窗口内重新获取；STG 后失败：从安全数据重跑。被过滤字段不可恢复。')

    slide = new_slide(presentation, '作业编排与写入责任', '作业设计', '第 8、9 章',
        '澄清会确认抽取与检查拆分：WF-A 只做乐企抽取，标准化、整合与税检由 WF-B 承担，WF-B 是整合模型单写入口。历史导入只形成安全 STG 后交由 WF-B 处理。WF-C 是共享发票能力，只写占用与判定结果，不写回上游。WF-E 登记补偿任务，不另写一套模型更新逻辑。')
    for index, (identifier, name, trigger, responsibility, boundary) in enumerate(JOBS):
        top = 2.05 + 0.86 * index
        add_text(slide, 0.65, top + 0.02, 0.95, 0.35, identifier, 16, True, GREEN)
        add_text(slide, 1.9, top, 2.5, 0.4, name, 21, True)
        add_text(slide, 4.75, top + 0.01, 7.85, 0.32, responsibility, 18)
        add_text(slide, 4.75, top + 0.42, 7.85, 0.28, trigger + '  /  ' + boundary, 14, shade=MUTED)
        line(slide, (0.65, top + 0.76), (12.65, top + 0.76))
    note(slide, '共用处理代码、按批次交接；WF-C 并发度 1 串行，队列与调度参数在环境确认后配置。')

    slide = new_slide(presentation, '拆表依据：粒度、变化与生命周期', '设计依据', '第 5.3、5.4 节',
        '表数不是业务目标。三张安全贴源表保留不同来源的定位；四张票面及官方状态表处理一票多行和状态历史；五张请求及检查结果表区分请求、判定与完成状态；五张参考字典和五张运行控制表分别管理口径与进度。标准化可先用视图，元数据对象可按客户框架归并。')
    rationale_rows = [
        ('安全贴源', '保留来源与可重跑数据', '不把解析错误与业务规则变化混为一处。'),
        ('票面与官方状态', '一票多行，变化方式不同', '避免重复累计票头金额，保留状态历史。'),
        ('请求与检查结果', '一次请求不等于一张发票', '请求明细、受理状态、命中与检查完成分开。'),
        ('参考字典', '规则低频维护且需要版本', '变更时能定位受影响记录及重检范围。'),
        ('运行控制', '各阶段成功条件不同', '水位、请求受理与模型发布分别推进。'),
    ]
    for index, (name, principle, effect) in enumerate(rationale_rows):
        top = 2.12 + index * 0.84
        add_text(slide, 0.65, top, 2.75, 0.43, name, 21, True, GREEN)
        add_text(slide, 3.8, top, 8.8, 0.39, principle, 20, True)
        add_text(slide, 3.8, top + 0.45, 8.8, 0.31, effect, 16, shade=MUTED)
        line(slide, (0.65, top + 0.76), (12.65, top + 0.76))
    note(slide, '当前为逻辑对象建议；可按现有元数据框架归并，不为凑表数复制每层数据。')

    slide = new_slide(presentation, '三端调用与状态回传', '服务设计', '第 10、12.3、12.4 节',
        '澄清会确认：T&E、直采、间采都是 Databricks 内的 Job，在自身 Workflow 内触发发票池共享 Workflow；占用登记在共享 Workflow 内串行执行，先到先得。业务单据后续变化（退回、解绑、支付）由源端回传状态，作为释放与对账证据。')
    headings = ['任务内触发', '排队串行受理', '占用登记 / 返回', '上游 Task 读结果']
    for index, title in enumerate(headings):
        left = 0.65 + 3.12 * index
        rectangle(slide, left, 2.16, 2.64, 0.75, PALE)
        add_text(slide, left + 0.14, 2.36, 2.36, 0.35, title, 20, True, GREEN)
        if index < 3:
            line(slide, (left + 2.73, 2.53), (left + 3.02, 2.53), GREEN, True)
    add_text(slide, 0.65, 3.53, 5.6, 0.42, '串行先到先得：已确认', 23, True)
    add_text(slide, 0.65, 4.24, 5.5, 1.57, '共享 Workflow 并发度 1\n后到批次排队 pending\n先成功登记者获得该票', 19, shade=MUTED)
    line(slide, (6.65, 3.48), (6.65, 6.12))
    add_text(slide, 7.1, 3.53, 5.5, 0.42, '待确认细节', 23, True)
    add_text(slide, 7.1, 4.24, 5.5, 1.57, '队列深度与等待超时\n占用释放条件与审计\n失败批次是否重新排队', 19, shade=MUTED)
    note(slide, '并发度 1 消除跨系统并发互斥问题；释放仍依赖源端明确事件，不自动释放。')

    slide = new_slide(presentation, '占用默认值与判定条件', '业务细则', '第 10.4～10.6 节',
        '推荐初始化为未判定，而不是未占用。已知有效占用可报告已占用，同时保留其他来源缺失标记；只有必要来源可用、范围完整且没有其他有效关系时才能返回未占用。多方占用、矛盾、未知与初始值分别表达，默认值需评审确认后写入契约。')
    rectangle(slide, 0.65, 2.02, 12.0, 0.68, PALE)
    add_text(slide, 0.9, 2.2, 11.5, 0.37, '建议初始值：NOT_CHECKED     |     is_occupied = NULL', 22, True, GREEN)
    state_rows = [
        ('确认占用', 'TRUE', '存在已确认的其他单据有效占用；缺失来源仍标明。'),
        ('确认未占用', 'FALSE', '必要来源完整且无其他有效占用，仅对本次时点成立。'),
        ('不完整 / 未知', 'NULL', '来源不可读、过期、未识别；不以无记录推断可用。'),
        ('多方 / 矛盾', 'NULL', '保留冲突关系与证据，不让一条释放覆盖其他来源。'),
    ]
    for index, (name, boolean_value, condition) in enumerate(state_rows):
        top = 3.03 + index * 0.8
        add_text(slide, 0.65, top, 2.4, 0.4, name, 20, True)
        add_text(slide, 3.3, top, 1.2, 0.4, boolean_value, 18, True, GREEN)
        add_text(slide, 5.02, top, 7.55, 0.69, condition, 17, shade=MUTED)
        line(slide, (0.65, top + 0.7), (12.65, top + 0.7))
    note(slide, '未占用不等于验真或税检通过，也不等于已获得占用预留。')

    slide = new_slide(presentation, 'T&E 按审批与付款联合判定', '业务细则', '第 10.7～10.9 节',
        '以下为候选映射，不是已获批准的生产判定。开发环境审批分布：' + '；'.join(raw + '：' + str(count) for raw, count, _ in TE_APPROVAL_ROWS) + '。付款分布：' + '；'.join(raw + '：' + str(count) for raw, count, _ in TE_PAYMENT_ROWS) + '。状态必须结合有效关联、来源时点和业务生效规则；退回/拒绝在样本未出现。')
    te_rows = [
        ('已审批 / 审核中 + 未支付', '建议 ACTIVE', '有效关联已生效，未支付不等于未占用。'),
        ('已安排付款', '建议 ACTIVE', '保留 SCHEDULED，不与 PAID 合并。'),
        ('已支付', '建议 USED', '历史已使用也需防重复，不因结案释放。'),
        ('未提交 / 已退回或取消', '按条件确认', '草稿是否预占、释放何时生效须确认。'),
        ('未知 / 状态矛盾', '待核实', '返回 UNKNOWN / CONFLICT，不默认可用。'),
    ]
    for index, (raw, candidate, condition) in enumerate(te_rows):
        top = 2.14 + index * 0.82
        add_text(slide, 0.65, top, 4.7, 0.65, raw, 19, True)
        add_text(slide, 5.56, top + 0.02, 2.2, 0.64, candidate, 17, True, GREEN)
        add_text(slide, 8.05, top + 0.02, 4.58, 0.71, condition, 16, shade=MUTED)
        line(slide, (0.65, top + 0.74), (12.65, top + 0.74))
    note(slide, '开发样本 2,314 单据；退回/拒绝未出现。联合映射与生产状态全集待确认。')

    slide = new_slide(presentation, '查重、验真与税检的判断依据', '业务细则', '第 11.1～11.8 节',
        '先区分技术去重与业务重复：已有票面可以合并，不因此拒绝报销；其他有效单据使用才是业务重复。验真必须检查接口业务载荷与官方结论，HTTP成功不等于通过。税检依据适用规则和参考数据，不能替代真实性或占用判断。总体码0要求该请求所需检查均完成通过。')
    check_rows = [
        ('查重', '其他有效业务单据', '同票已在池中不等于业务重复。\n本单据重试与其他单据使用分别处理。'),
        ('验真', '乐企业务结果与票面', '接口成功不等于验真通过。\n超时、查无、不一致和无效状态分别返回。'),
        ('税检', '票面 + 规则 + 参考数据', '按采购 / T&E 轨道逐规则检查。\n输入不足、未执行或过期不默认通过。'),
    ]
    for index, (name, basis, boundary) in enumerate(check_rows):
        top = 2.17 + index * 1.26
        add_text(slide, 0.65, top + 0.05, 1.2, 0.44, name, 25, True, GREEN)
        add_text(slide, 2.35, top + 0.07, 4.0, 0.47, basis, 21, True)
        add_text(slide, 7.02, top + 0.05, 5.57, 0.94, boundary, 18, shade=MUTED)
        line(slide, (0.65, top + 1.03), (12.65, top + 1.03))
    note(slide, '总体结果与各项完成状态同时返回；真实发票仍可能存在重复使用或税检问题。')

    slide = new_slide(presentation, '税检结果按版本复用', '服务设计', '第 11 章',
        '不是每次占用请求都重新跑所有税检，也不是永远读旧标签。模型、规则、参考数据和业务轨道匹配且检查完成时可以复用；缺失或失效则返回相应状态并安排补检。无命中明细不能证明已执行通过，因此增加检查批次完成记录。')
    add_text(slide, 0.65, 2.16, 5.5, 0.45, '复用条件', 24, True, GREEN)
    for index, value in enumerate(['票面模型版本一致', '规则与参考数据版本一致', '适用业务轨道一致', '检查已成功完成']):
        top = 2.99 + index * 0.67
        rectangle(slide, 0.68, top + 0.1, 0.08, 0.08, GREEN)
        add_text(slide, 0.95, top, 5.05, 0.4, value, 20)
    rectangle(slide, 7.0, 2.16, 5.6, 1.64, PALE)
    add_text(slide, 7.24, 2.39, 5.1, 0.4, '条件满足', 22, True, GREEN)
    add_text(slide, 7.24, 3.05, 5.1, 0.43, '返回同版本的既有结论', 19)
    rectangle(slide, 7.0, 4.14, 5.6, 1.69, 'F8F4F5')
    add_text(slide, 7.24, 4.39, 5.1, 0.4, '缺失 / 失败 / 过期', 22, True, ROSE)
    add_text(slide, 7.24, 5.05, 5.1, 0.44, '明确标记并补检，不默认为通过', 18)
    note(slide, '参考数据未到位的规则返回“未执行”；税率与征收率不未经确认直接取并集。')

    slide = new_slide(presentation, '三端经 Workflow/Task 衔接调用', '对接设计', '第 12 章',
        '上游 Job 完成自身处理后触发发票池共享 Workflow（建议 run_job_task）；共享 Workflow 并发度 1，后到批次排队 pending。处理完成后写结果表，上游在自身流程内的后续 Task 读取结果并合并输出；发票池不写回上游系统。小批走任务参数、大批走请求表，分界阈值待确认。')
    lanes = [(1.55, '上游 Workflow'), (6.65, '共享 Workflow'), (11.55, '结果表 / 视图')]
    for center, title in lanes:
        add_text(slide, center - 1.5, 2.0, 3.0, 0.43, title, 18, True, GREEN, PP_ALIGN.CENTER)
        line(slide, (center, 2.69), (center, 6.34))
    line(slide, (1.55, 3.05), (6.65, 3.05), GREEN, True)
    add_text(slide, 2.1, 2.68, 4.05, 0.29, '触发（run_job_task）+ 票清单', 16, shade=MUTED, align=PP_ALIGN.CENTER)
    rectangle(slide, 4.85, 3.55, 3.6, 0.52, PALE)
    add_text(slide, 4.95, 3.68, 3.4, 0.29, '后到批次排队 pending，先到先得', 15, shade=GREEN, align=PP_ALIGN.CENTER)
    line(slide, (6.65, 4.56), (11.55, 4.56), GREEN, True)
    add_text(slide, 7.12, 4.17, 3.98, 0.29, '串行处理完成，发布逐行结果', 16, shade=MUTED, align=PP_ALIGN.CENTER)
    line(slide, (11.55, 5.38), (1.55, 5.38), GREEN, True)
    add_text(slide, 3.1, 4.99, 7.0, 0.29, '上游后续 Task 读批次状态与逐行结果', 16, shade=MUTED, align=PP_ALIGN.CENTER)
    add_text(slide, 0.3, 5.74, 4.3, 0.29, '与自身处理结果合并输出', 16, shade=MUTED, align=PP_ALIGN.CENTER)
    note(slide, '同批次相同摘要复用既有受理；同批次不同摘要拒绝。源数据状态和判定状态分别返回。')

    slide = new_slide(presentation, '待确认事项', '实施条件', '第 14 章',
        '本页只归纳六组实施输入，详细问题仍保留在 Word 的 TBD 清单。确认后更新数据字典、DDL、权限和验收用例，不在汇报材料中承诺上线日期。')
    groups = [
        ('安全策略', '字段白名单、自由文本与未知字段处置；\n运行时日志、临时存储及保留要求。'),
        ('表与物理落位', 'schema、命名和新增控制对象；\n现有 DDL 的版本与字段补充。'),
        ('业务状态', '生产同步节奏、解绑语义与来源差异规则；\nT&E unique_key 空值原因调查。'),
        ('规则与参考数据', '税率表全量覆盖和适用条件；\n状态、票种及税检版本管理。'),
        ('衔接契约', '触发方式、运行身份与批次容量；\n队列超时、占用释放与逐行字段。'),
        ('工程与运行', '代码仓库、发布身份与 T+1 运行时刻；\n大于 2,000 张多包场景验证及验收场景。'),
    ]
    for index, (title, detail) in enumerate(groups):
        left = 0.65 if index % 2 == 0 else 7.05
        top = 2.08 + (index // 2) * 1.43
        add_text(slide, left, top, 5.55, 0.42, title, 22, True, GREEN)
        add_text(slide, left, top + 0.64, 5.55, 0.7, detail, 17, shade=MUTED)
    rules = load_tax_rules()
    for start, stop in [(0, 7), (7, 14)]:
        slide = new_slide(presentation, '税检规则与两端处置  ' + str(start + 1) + '–' + str(stop), '备查附录', '附录 C / 原方案附表 A',
            '规则名称与采购/T&E默认处置从现有规则种子读取，与 Word 同源。规则1～5采购禁止、T&E提示；6和14在T&E不启用。规则11是提示型但采购拒绝入账，必须保留该原文差异并确认动作映射。规则输入不足不能当成通过。')
        for left, width, title in [(0.65, 0.6, '编号'), (1.4, 5.4, '检查规则'), (7.15, 2.25, '采购'), (9.95, 2.65, 'T&E')]:
            add_text(slide, left, 1.96, width, 0.32, title, 15, True, GREEN)
        for index, rule in enumerate(rules[start:stop]):
            top = 2.43 + index * 0.64
            add_text(slide, 0.65, top, 0.6, 0.4, str(rule['no']), 16, True)
            add_text(slide, 1.4, top, 5.4, 0.61, rule['rule'], 15)
            add_text(slide, 7.15, top, 2.45, 0.61, rule['purchase_type'] + '\n' + rule['purchase_action'], 15, shade=MUTED)
            add_text(slide, 9.95, top, 2.65, 0.61, rule['te_type'] + '\n' + rule['te_action'], 15, shade=MUTED)
            line(slide, (0.65, top + 0.61), (12.65, top + 0.61))

    return presentation


def validate(presentation):
    texts = []
    assert len(presentation.slides) == 23
    diagrams = ET.parse(DRAWIO_PATH).getroot()
    seen_diagrams, seen_tables = set(), set()
    diagram_digest = sha256(DRAWIO_PATH.read_bytes()).hexdigest()
    for slide in presentation.slides:
        for shape in slide.shapes:
            assert shape.left >= -2 and shape.top >= -2
            assert shape.left + shape.width <= presentation.slide_width + 2, shape.name
            assert shape.top + shape.height <= presentation.slide_height + 2, shape.name
            if shape.has_text_frame:
                texts.append(shape.text)
            if shape.name.startswith('drawio:'):
                identifier = shape.name.split(':', 1)[1]
                assert identifier not in seen_diagrams
                seen_diagrams.add(identifier)
                assert shape.image.blob == (IMAGE_DIR / (identifier + '.png')).read_bytes()
                assert diagram_digest in shape._element.nvPicPr.cNvPr.get('descr', '')
                width, height = shape.image.size
                assert abs(width / height - SLIDE_WIDTH / SLIDE_HEIGHT) < 0.001
                page = next(item for item in diagrams.findall('diagram') if item.get('id') == identifier)
                seen_tables.update(cell.get('object_name') for cell in page.findall('.//mxCell') if cell.get('object_type') == 'table')
        assert slide.has_notes_slide
    assert seen_diagrams == set(PAGE_IDS)
    assert seen_tables == set(TABLES)
    content = '\n'.join(texts)
    for phrase in ('原包永久保留', 'landing', '上线安排', '11.15', '扛起', '算一次', '一池一键', '拍板', '分钟', '同步等待', 'run-now', 'run_id', '异步批次'):
        assert phrase not in content, phrase
    for name, _, _, _ in LAYERS:
        assert name in content
    for identifier, _, _, _, _ in JOBS:
        assert identifier in content
    for phrase in ('接口响应直接写入 STG', 'run_job_task', '并发度 1', '先到先得', 'T+1', '敏感字段过滤', '完整版本校验后再发布'):
        assert phrase in content, phrase
    for phrase in ('拆表依据', '建议初始值', 'is_occupied = NULL', '未支付不等于未占用', '串行先到先得：已确认', '查重、验真与税检的判断依据'):
        assert phrase in content, phrase
    for rule in load_tax_rules():
        assert rule['rule'] in content


def append_table_appendices(presentation):
    add_drawio_slide(presentation, 'table-ingest', '表设计备查：安全STG经过标准化，形成票头、明细与扩展视图。')
    add_drawio_slide(presentation, 'table-reference', '表设计备查：参考表提供机构、票种、规则、业务码和税率依据。')
    add_drawio_slide(presentation, 'table-control', '表设计备查：安全写入后提交进度，模型完整后发布，结果齐全后确认请求完成。')
    return presentation


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=OUT)
    arguments = parser.parse_args()
    presentation = append_table_appendices(build_presentation())
    validate(presentation)
    stream = BytesIO()
    presentation.save(stream)
    stream.seek(0)
    validate(Presentation(stream))
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_bytes(stream.getvalue())
    print('OUTPUT:', arguments.output)
    print('PASS: 18 main slides + 5 appendices; six drawio images match source, all 22 design tables covered.')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()