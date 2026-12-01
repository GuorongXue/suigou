# -*- coding: utf-8 -*-
"""生成《艺康发票池-数据处理逻辑与DWS现状说明-V1.0.docx》（客户交付）。

用法：python _build_pipeline_logic_doc.py [--verify]
--verify：用 Word 原生导出 PDF，检查页数与近空白页，并输出各页 PNG 供目检。
"""
import argparse
import sys
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

OUTPUT = Path(__file__).resolve().parent.parent / '02-我方产出'
DOC_VERSION = 'V1.0'
DOC_PATH = OUTPUT / ('艺康发票池-数据处理逻辑与DWS现状说明-' + DOC_VERSION + '.docx')
ACCENT = '205E54'

VERSIONS = [
    ('DWD 统一发票', 'invoice-business-v32', 'WFB-20261112133106-6a947d6a（全量）'),
    ('DWS 发票汇总', 'invoice-summary-v5', '已运行批次 DWSB-20261112170916-cffddbb8（v4，状态名称见第 4 章说明）'),
    ('T&E 标准化', 'te-v6', '—'),
    ('历史 Excel 标准化', 'srv-history-v5', '—'),
]

LAYERS = [
    ('STG', '来源接入与安全留存', '乐企安全记录、包级台账、发票状态观察日志', 'WF-A 乐企增量采集；WF-E 发票状态刷新'),
    ('CSTG', '按来源标准化，字段、类型、票种统一', '乐企标准化发票、历史 Excel 标准化发票、T&E 标准化发票、定向查验结果、官方状态当前表', '乐企标准化；WF-D 历史 Excel；T&E 标准化'),
    ('DWD', '跨来源归并为统一发票，验真、查重', 'iih_invoice_header / iih_invoice_item / iih_invoice_ext', 'WF-B 三来源归并'),
    ('DWS', '一票一行汇总，税检，占用初始状态', 'iih_invoice_summary，税检规则与结果码参照表', 'DWS 汇总作业'),
]

RULES = [
    ('1', '税收分类编码与税率/征收率匹配',
     '按商品行税收分类编码在客户税率参考表取税率和征收率，票面税率不在其中即命中。减按 1%、免税、不征税、0% 暂不判定，记为待确认。',
     '拒绝入账', '提示', '已启用；部分情形待确认（C-01、C-02）'),
    ('2', '购方名称与税号对应机构一致',
     '购方税号映射到机构主数据后，比较票面购方名称与机构主数据名称。全半角符号、空白、“名称：”标签差异不算不一致。',
     '拒绝入账', '提示', '已启用（C-05）'),
    ('3', '品名不得仅为“办公用品/服务费”',
     '品名去掉“*分类简称*”前缀后仅为上述两词即命中；去掉前缀后为空时，取分类简称本身判断。',
     '拒绝入账', '提示', '已启用（C-10）'),
    ('4', '品名须含汉字',
     '品名去掉前缀后不含汉字即命中；去掉前缀后为空时，取分类简称本身判断。',
     '拒绝入账', '提示', '已启用（C-10）'),
    ('5', '单位为空或“批/批次/P”（服务类豁免）',
     '商品行单位为空或批/批次/P，且税收分类编码为 19 位数字、首位为 1（货物）时命中；首位 2～6 豁免。编码缺失或格式无效时无法判定。',
     '拒绝入账', '提示', '已启用；豁免范围待确认（C-04）'),
    ('6', '单位为“套”需补充支持性文件',
     '任一商品行计量单位为“套”即命中。',
     'Tax 人工审核', '不启用', '已启用'),
    ('7', '建筑服务发票备注：项目地址与名称',
     '存在建筑服务要素时，项目地址和项目名称均须有值。历史 Excel 的要素按单字段分行保存，按字段有值行数对齐后判断。',
     'Tax 人工审核', '提示', '已启用；当前无命中'),
    ('8', '货物运输发票备注：起运地、到达地、车种车号、货物',
     '存在货物运输要素时，五项均须有值；判断方式同规则 7。',
     'Tax 人工审核', '提示', '已启用；当前无命中'),
    ('9', '销售不动产发票备注：详细地址',
     '存在不动产要素时须有详细地址。当前要素类型未区分销售与出租，规则 9 与规则 10 结果相同。',
     'Tax 人工审核', '提示', '已启用（C-07）'),
    ('10', '出租不动产发票备注：详细地址',
     '同规则 9。',
     'Tax 人工审核', '提示', '已启用（C-07）'),
    ('11', '差额征税发票备注“差额征税”字样',
     '商品行扣除金额大于 0 或备注已含“差额征税”视为适用；适用且备注不含该字样即命中。未检出差额征税迹象为不适用。',
     '拒绝入账', '提示', '已启用（C-08）'),
    ('12', '预付卡发票：提示提交消费证明',
     '品名含“预付卡”即命中。',
     'Tax 审核·补资料', '提示', '已启用'),
    ('13', '代开、代扣代缴及个税字样：提示个税完税证明',
     '备注含“代开”“代扣代缴”“个人所得税”之一即命中。',
     'Tax 审核·补资料', '提示', '已启用'),
    ('14', '品名含“佣金”：提示提交计算表',
     '品名含“佣金”即命中。',
     'Tax 人工审核', '不启用', '已启用'),
]

RULE_STATS = [
    ('1', '2,632', '无法判定：无明细 16,250；参考表无对应编码或无税率 26,282；商品行缺税收分类编码 1,224；税率无法识别 706。待政策确认：452,600'),
    ('2', '11,964', '—'),
    ('3', '6,019', '无明细 16,250'),
    ('4', '5,614', '无明细 16,250；品名缺失 1'),
    ('5', '117,126', '无明细 16,250；编码缺失 507；编码无效 1'),
    ('6', '7,321', '无明细 16,250'),
    ('7', '0', '存在要素的票 1,991，均完整'),
    ('8', '0', '存在要素的票 4,714，均完整'),
    ('9 / 10', '0', '地址完整 1,633；要素无任何地址值、无法判定 35,747'),
    ('11', '13', '备注含“差额征税”且未命中的票 60'),
    ('12', '5,781', '无明细 16,250'),
    ('13', '3,518', '—'),
    ('14', '467', '无明细 16,250'),
]

DISTRIBUTION = [
    ('COMPLETED', 'COMPLETED', 'ALLOW', 'ALLOW', '1,198,223', '适用规则均已判定，未发现命中'),
    ('COMPLETED', 'COMPLETED', 'BLOCK', 'WARN', '107,335', '采购拦截规则命中，T&E 按提示'),
    ('COMPLETED', 'COMPLETED', 'WARN', 'ALLOW', '3,984', '命中仅采购适用的提示规则（规则 6、14）'),
    ('COMPLETED', 'COMPLETED', 'WARN', 'WARN', '102', '两个场景均为提示'),
    ('INCOMPLETE', 'INCOMPLETE', 'UNKNOWN', 'UNKNOWN', '413,460', '无命中，存在待政策确认的商品行'),
    ('INCOMPLETE', 'INCOMPLETE', 'BLOCK', 'WARN', '29,219', '已有拦截命中，另有待政策确认的商品行'),
    ('INCOMPLETE', 'INCOMPLETE', 'WARN', 'WARN', '7,283', '已有提示命中，另有待政策确认的商品行'),
    ('INCOMPLETE', 'INCOMPLETE', 'WARN', 'UNKNOWN', '2,045', '命中仅采购适用的提示规则，另有待政策确认的商品行'),
    ('DATA_INSUFFICIENT', 'DATA_INSUFFICIENT', 'UNKNOWN', 'UNKNOWN', '77,942', '存在因数据缺失无法判定的规则，无已知命中'),
    ('DATA_INSUFFICIENT', 'DATA_INSUFFICIENT', 'BLOCK', 'UNKNOWN', '2,174', '存在因数据缺失无法判定的规则，已有采购拦截命中'),
    ('NOT_CHECKED', 'NOT_CHECKED', 'UNKNOWN', 'UNKNOWN', '4,589', '按适用范围不参与税检'),
]

OPEN_ITEMS = [
    ('C-01', '规则 1：减按 1%、免税、不征税、0% 的商品行',
     '票面税率与参考表不一致，但属于政策或税收待遇口径。涉及 452,600 张票。',
     '不判违规，整票记“待确认”。',
     '请明确这几类商品行是否视为与参考表匹配；如不匹配，采购与 T&E 分别如何处置。'),
    ('C-02', '规则 1：参考表缺编码、汇总编码无税率',
     '26,282 张票的商品编码在参考表中无法取得税率：参考表完全没有的编码，主要为 3040409040000000000（18,796 张）、4069900000000000000（5,167 张）、1030402010000000000（682 张）；另有汇总级编码在参考表中存在但无税率，如 3030000000000000000（399 张）、3030100000000000000（230 张）。',
     '记为无法判定。',
     '请补充参考表，或说明此类编码如何处理（视为通过、提示或拦截）。'),
    ('C-03', '规则 1：不匹配结果确认',
     '2,632 张票命中。典型形态：票面 9%、参考 13%/3%（800 张）；票面 3%、参考 9%/5%（759 张）；票面 13%、参考 9%/3%（271 张）。',
     '按参考表命中，采购拦截。',
     '请抽样确认这些命中是否符合预期，参考表的税率和征收率是否即为允许范围。'),
    ('C-04', '规则 5：货物类商品行单位为空',
     '117,126 张票命中，其中约 98% 来自历史 Excel。历史 Excel 商品行约 43% 单位为空；乐企与 Excel 同票同行的 5,778 行对照中，单位有无一致的占 91.8%。',
     '货物编码（首位 1）命中；首位 2～6 的服务类豁免。',
     '请确认：1）历史 Excel 来源是否适用本规则；2）服务类豁免范围；3）货物类商品行单位为空是否一律拦截。'),
    ('C-05', '规则 2：购方名称不一致',
     '11,964 张票命中。已忽略全半角括号、空白、“名称：”标签差异；其余差异（漏字、缺括号、简称、旧名称）仍判不一致。',
     '以机构主数据名称为准。',
     '请确认机构主数据名称是否为唯一标准，哪些差异（简称、旧名称等）可视为一致。'),
    ('C-06', '历史 Excel 无商品明细',
     '16,250 张历史 Excel 发票无商品明细，规则 1、3、4、5、6、12、14 无法检查。',
     '记为无法判定。',
     '请确认源头能否补充明细；无法补充时这些票的处理方式。'),
    ('C-07', '规则 9、10：不动产地址缺失；销售与出租区分',
     '35,747 张历史 Excel 不动产发票的要素只有车牌、产权证号，没有地址字段，无法判定；乐企及定向查验的 1,633 张地址完整。现有要素类型不区分销售与出租。',
     '无地址时记为无法判定，不当作缺地址命中。',
     '请确认历史 Excel 能否提供不动产地址，销售与出租如何区分。'),
    ('C-08', '规则 11：差额征税的识别方式',
     '当前以商品行扣除金额大于 0 或备注含“差额征税”识别：扣除金额大于 0 的 13 张，均未写“差额征税”并命中；备注含该字样的 60 张（均为历史 Excel）。历史 Excel 另有差额征税标志，当前未使用。',
     '按上述线索判定，无线索视为不适用。',
     '请确认识别方式；是否以历史 Excel 的差额征税标志或其他字段作为判定依据。'),
    ('C-09', '税检适用范围',
     '乐企与历史 Excel 来源参与税检。T&E 来源的发票经乐企或定向查验确认后纳入，共 88 张；仅有 T&E 来源且未经官方确认的 4,589 张不参与。',
     '按上述范围执行。',
     '请确认 T&E 来源但已由乐企或定向查验确认的发票是否参与税检。'),
    ('C-10', '规则 3、4：品名只有分类简称',
     '部分品名只有“*餐饮服务*”这类分类简称，去掉前缀后为空，共 10 张。',
     '取分类简称本身判断，含汉字且不属于“办公用品/服务费”则通过。',
     '请确认该处理方式。'),
    ('C-11', '各税检状态在占用时的处理',
     '汇总结果包含 COMPLETED/INCOMPLETE/ERROR/NOT_CHECKED 与 ALLOW/WARN/BLOCK/UNKNOWN。占用服务（WF-C）尚未实现。',
     '汇总只给出结果，不裁决可否占用。',
     '请明确：BLOCK、WARN、INCOMPLETE、ERROR 状态的发票提交占用时分别允许、提示还是拒绝。'),
    ('C-12', '票面税率的表达形式',
     '历史 Excel 税率有 0.09、0.13 等小数形式，乐企为 9%、13%。',
     '0 到 0.3 的小数按百分比理解（0.09 即 9%）。',
     '请确认该理解正确。'),
]

DATA_ISSUES = [
    ('D-01', '历史 Excel 税收分类编码格式异常', '1 张票的商品编码为 0000000000103030302，为左侧补零形式，不是 19 位标准编码。', '请核对源数据并更正。'),
    ('D-02', '历史 Excel 空值写成字符串“nan”', '车牌号、备注、跨区域报告号等字段中存在“nan”文本。我方判定时按空值处理。', '请在源头修正导出。'),
    ('D-03', '商品行缺税收分类编码', '1,224 张票存在缺编码的商品行，规则 1 无法判定。', '请核对并补充。'),
    ('D-04', '税率表达无法识别', '706 张票存在无法识别的税率表达（如“***”）。', '请核对源数据。'),
]


def build():
    document = Document()
    document.core_properties.title = '艺康发票池 数据处理逻辑与 DWS 现状说明 ' + DOC_VERSION
    document.core_properties.author = '上北智信'
    document.core_properties.subject = '链路处理逻辑、税检规则、DWS 现状与待确认事项'
    for style_name in ['Normal', 'Heading 1', 'Heading 2', 'Heading 3', 'List Bullet']:
        style = document.styles[style_name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
    normal = document.styles['Normal']
    normal.font.size = Pt(10)
    normal.paragraph_format.line_spacing = 1.15
    normal.paragraph_format.space_after = Pt(6)
    for style_name, size in [('Heading 1', 18), ('Heading 2', 12.5), ('Heading 3', 10.5)]:
        document.styles[style_name].font.size = Pt(size)
        document.styles[style_name].font.color.rgb = RGBColor.from_string(ACCENT)

    def setup(section, landscape=False):
        if landscape:
            section.page_width, section.page_height = Cm(29.7), Cm(21)
        else:
            section.page_width, section.page_height = Cm(21), Cm(29.7)
        section.top_margin = section.bottom_margin = Cm(1.8 if not landscape else 1.3)
        section.left_margin = section.right_margin = Cm(1.8 if not landscape else 1.5)
        section.header_distance = section.footer_distance = Cm(.75)

    setup(document.sections[0])
    header = document.sections[0].header.paragraphs[0]
    header.text = 'ECOLAB  /  发票池  /  数据处理逻辑与 DWS 现状说明'
    header.runs[0].font.size = Pt(8.5)
    footer = document.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run(DOC_VERSION + '  |  ').font.size = Pt(8.5)
    number = OxmlElement('w:fldSimple')
    number.set(qn('w:instr'), 'PAGE')
    footer._p.append(number)

    def paragraph(value, bold=False):
        current = document.add_paragraph()
        current.add_run(value).bold = bold
        return current

    def bullet(value):
        current = document.add_paragraph(style='List Bullet')
        current.add_run(value)
        current.paragraph_format.space_after = Pt(3)

    def heading(value, level=1, page=False):
        current = document.add_heading(value, level=level)
        current.paragraph_format.page_break_before = page
        current.paragraph_format.keep_with_next = True

    def table(headers, rows, widths, size=9, pad=2):
        current = document.add_table(rows=1, cols=len(headers))
        current.style = 'Table Grid'
        current.autofit = False
        for column, width in zip(current.columns, widths):
            column.width = Cm(width)
        current.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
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
                    current_paragraph.paragraph_format.space_before = Pt(pad)
                    current_paragraph.paragraph_format.space_after = Pt(pad)
                    current_paragraph.paragraph_format.line_spacing = 1.08
                    for run in current_paragraph.runs:
                        run.font.size = Pt(size)
                        run.bold = row_index == 0
        document.add_paragraph().paragraph_format.space_after = Pt(2)
        return current

    # 标题块
    paragraph('ECOLAB  /  发票池', True).paragraph_format.space_after = Pt(18)
    cover = document.add_paragraph()
    cover.add_run('数据处理逻辑与 DWS 现状说明').font.size = Pt(24)
    paragraph(DOC_VERSION + '  |  2026-11-12', True)
    paragraph('本文档说明发票池从来源接入到 DWS 汇总的处理逻辑、14 条税检规则的判定方式，以及 DWS 当前运行结果和需要客户确认的事项。')
    table(['项目', '内容'], [
        ('数据来源', '乐企增量与定向查验、历史 Excel、T&E'),
        ('覆盖层级', 'STG、CSTG、DWD、DWS'),
        ('不含内容', '占用服务（WF-C）的请求处理与历史已占用清单导入，二者尚未实现'),
    ], [3.5, 13.9])
    table(['对象', '代码版本', '最近一次运行'], VERSIONS, [4.0, 5.0, 8.4])

    # 1 总体流程
    heading('1  总体处理流程', 1, page=True)
    paragraph('来源数据依次经过 STG、CSTG、DWD、DWS 四层，各层职责如下。')
    table(['层级', '职责', '主要对象', '处理作业'], LAYERS, [1.8, 4.6, 6.2, 4.8])
    heading('贯穿各层的原则', 2)
    for text in [
        '敏感信息在进入池前处理：身份证形态的税号保留前 6 位与后 4 位，其余掩码；手机号、座机、银行账号打码；旅客证件号置空。池内不保存明文。',
        '来源数据不相互覆盖：每个来源的引用和原值保留；官方来源与其他来源不同时，以官方值为准并留痕。',
        '验真、税检、官方状态与占用相互独立：验真通过不等于发票当前有效，不等于税检通过，也不等于可以占用。',
        '作业可重复执行：写入按固定键幂等覆盖；写入后核对票数守恒和主键唯一，不符即停止。',
    ]:
        bullet(text)

    # 2 各层逻辑
    heading('2  各层处理逻辑', 1, page=True)
    heading('2.1  STG：来源接入与安全留存', 2)
    for text in [
        '乐企增量采集（WF-A）：每日按归集日（缺省前一日）对 14 个税号、19 类票种请求增量包；包内容在内存中解码并过滤为白名单字段，再写入安全 STG。按“归集日、税号、票类、包号”幂等覆盖；包级台账分别记录成功、空结果和失败，缺口进入补偿。',
        '发票状态刷新（WF-E）：调用乐企发票用途状态接口。候选为票键、开票日期、票种齐全且购方主体已开通的发票，近 30 天内查询过的跳过。观察日志保留历史，当前状态表一票一行，仅查询成功的结果进入当前表。状态是查询时点的快照，不等于业务占用。',
        '历史 Excel 与 T&E：历史 Excel 读取已落库的历史票头、明细和属性服务视图；T&E 直接读取五张源表的白名单字段，不复制源表副本。',
    ]:
        bullet(text)
    heading('2.2  CSTG：按来源标准化', 2)
    for text in [
        '乐企：按 14 个页签映射解析拆列，跨票类字段名归一，商品明细和业务要素封装为集合，一票一行。票键为数电票 20 位号码，传统票为“发票代码-发票号码”。同一张票重复到达时，内容变化则覆盖，保留最新批次。含疑似敏感值需人工复核的记录暂不进入标准化。',
        '历史 Excel：全量读取历史票头、明细、属性，文本脱敏后聚合。业务要素属性按单字段分行保存；商品明细来自信息汇总表，部分发票没有明细。开票日期按北京时间换算。',
        'T&E：全量读取，按发票保留每次报销引用；商品明细与费用匹配分别聚合。源头未采集的金额和商品字段保持空值，不补造。',
        '本层不做验真、税检、占用，也不做跨来源合并。',
    ]:
        bullet(text)
    heading('2.3  DWD：统一发票', 2)
    paragraph('WF-B 把三个来源归并为统一的票头、商品明细和业务要素三张表。', False)
    table(['处理环节', '逻辑'], [
        ('发票身份', '票键为数电票 20 位号码或传统票“代码-号码”，同一票键视为同一张票。发票标识 invoice_id 由票键按固定规则生成，用于下游回查。没有可靠票键的 T&E 发票，按号码、开票日期、价税合计与官方票唯一匹配后归入；仍无法匹配的按来源身份保留，销方冲突的不合并。'),
        ('官方事实优先', '有乐企来源取乐企，否则取定向查验命中的票面。票头字段以官方值为准；其他来源与官方不同时记“官方纠正”留痕，不进入人工复核，来源原值保留在来源引用中。'),
        ('商品与要素选用', '各来源的商品明细和业务要素全部保留，并选定一组作为当前组（is_selected）。官方来源有内容时优先，其余按一致性和完整度选定。'),
        ('购方机构映射', '购方税号映射到机构主数据；15 位旧税号按组织机构代码（第 7～15 位，对应统一社会信用代码第 9～17 位）唯一匹配；状态为 MAPPED、MAPPED_BY_ORG_CODE、AMBIGUOUS、UNMAPPED。'),
        ('验真', '有官方事实即票级 VERIFIED，其他来源逐条对照，不一致记该来源 CONFLICT。无官方事实时，历史 Excel 按既有约定免验。'),
        ('定向查验', '对无乐企来源且仍有待解决原因的发票（含 T&E 引用），以及上轮查验返回不一致的历史 Excel 发票，逐票调用官方查验。查无、不一致、接口异常不等于假票；设有重试间隔和次数上限。'),
        ('业务查重', 'T&E 同票键跨报销单重复引用；同号码、开票日期、价税合计相同的指纹重复。结果为 NO_DUPLICATE_IN_SCOPE、POTENTIAL_DUPLICATE、INSUFFICIENT_INPUT、NOT_CHECKED。'),
        ('官方状态', '由 WF-E 维护，DWD 按票键连接快照；未刷新留空，不默认为正常。'),
        ('运行保护', '同输入重跑结果不变；全量与增量由运行台账自动裁定；写入后核对票数守恒、invoice_id 与票键唯一；存在人工复核状态的发票不被自动覆盖。'),
    ], [3.2, 14.2])
    paragraph('最近一次全量运行（WFB-20261112133106-6a947d6a）：票头 1,846,356，商品明细 2,901,449，业务要素 1,258,596，来源引用 1,866,156；invoice_id、票键重复均为 0；身份证形态明文残留 0。')
    heading('2.4  DWS：发票汇总', 2)
    paragraph('DWS 汇总作业读取 DWD 当前态，写入 iih_invoice_summary，一张发票一行。')
    table(['步骤', '处理'], [
        ('1', '读取前核对 WF-B 运行台账：最近一次运行须成功且无运行中记录，并固定票头、商品明细、业务要素三张表的读取版本；读取选用的商品明细和业务要素，按 invoice_id 汇总为集合；关联机构主数据取机构名称。'),
        ('2', '读取客户税率参考表（未删除记录），按税收分类编码得到允许的税率和征收率；读取税检规则启用开关。'),
        ('3', '逐张发票判定适用范围，对适用的发票执行 14 条规则，分别产出采购和 T&E 两套逐条结果。'),
        ('4', '汇总为整票的税检状态和结论（第 4 章），连同每条规则的原因和依据一并保存。'),
        ('5', '核对输出结构、invoice_id 唯一、票数与 DWD 一致，写入前再次核对运行台账，通过后按 invoice_id 合并写入。'),
    ], [1.6, 15.8])
    paragraph('占用状态：新发票首次写入汇总表时，occupancy_status 初始化为 FREE，已存在发票的占用字段不会被汇总作业改写，占用由占用服务（WF-C）受控更新。FREE 只是初始状态，不表示税检通过或可以占用；汇总表的“就绪”也不表示发票可用。')

    # 3 规则（横向）
    setup(document.add_section(WD_SECTION.NEW_PAGE), landscape=True)
    heading('3  税检规则', 1)
    paragraph('适用范围：乐企和历史 Excel 来源的发票参与税检；T&E 来源但 DWD 已验真、证据来自乐企、历史 Excel 或定向查验的发票也参与；其余 T&E 发票不参与，来源缺失或无法识别记为无法判定。各规则按采购和 T&E 两个场景分别处置，T&E 的提示仅在前端展示，规则 6、14 对 T&E 不启用。命中只表示满足规则的字面条件，不等同最终税务结论。')
    table(['规则', '内容', '当前判定方式', '采购处置', 'T&E 处置', '当前状态'],
          RULES, [1.2, 5.4, 11.6, 2.5, 1.8, 4.2], size=8, pad=1)

    # 4 结果口径
    setup(document.add_section(WD_SECTION.NEW_PAGE))
    heading('4  税检结果口径', 1)
    paragraph('每条规则的执行状态：triggered（命中）、not_triggered（未命中）、not_applicable（不适用）、data_insufficient（数据不足，如缺明细、参考表无编码）、pending_confirmation（待业务确认）、error（程序异常）。整票汇总采购和 T&E 两组字段：')
    table(['字段', '取值', '含义'], [
        ('tax_status_*', 'COMPLETED', '所有适用规则均已判定'),
        ('', 'INCOMPLETE', '存在待业务确认的情形，已判定的部分结果有效'),
        ('', 'DATA_INSUFFICIENT', '至少一条规则因源头或参考数据缺失无法判定'),
        ('', 'ERROR', '程序异常或来源未知，正常情况下不出现'),
        ('', 'NOT_CHECKED', '按适用范围不参与税检'),
        ('tax_flag_*', 'ALLOW', '已判定的规则无命中'),
        ('', 'WARN', '命中提示规则'),
        ('', 'BLOCK', '命中拦截规则（采购侧规则 1～5、11）'),
        ('', 'UNKNOWN', '尚无明确结论'),
    ], [3.2, 3.6, 10.6])
    paragraph('已命中的 BLOCK、WARN 在状态为 INCOMPLETE 或 ERROR 时仍然保留，不因其他规则无法判定而隐藏。')

    # 5 当前状态
    heading('5  DWS 当前运行状态', 1, page=True)
    paragraph('最近一次运行批次 DWSB-20261112170916-cffddbb8，汇总发票 1,846,356 张，与 DWD 票头数量一致。该批次按 v4 运行，状态名称为 ERROR 的发票均为数据缺失所致，v5 起统一显示为 DATA_INSUFFICIENT，数量不变。')
    table(['采购状态', 'T&E 状态', '采购结论', 'T&E 结论', '发票数', '含义'],
          DISTRIBUTION, [3.3, 3.3, 1.9, 1.9, 1.9, 5.1], size=8.5)
    table(['合计', '发票数', '占比'], [
        ('税检完成（COMPLETED）', '1,309,644', '70.9%'),
        ('其中完整通过（采购、T&E 均 ALLOW）', '1,198,223', '64.9%'),
        ('待业务确认（INCOMPLETE）', '452,007', '24.5%'),
        ('数据不足（DATA_INSUFFICIENT）', '80,116', '4.3%'),
        ('不参与税检（NOT_CHECKED）', '4,589', '0.2%'),
        ('采购侧结论为 BLOCK（含上列各状态）', '138,728', '7.5%'),
    ], [9.0, 4.2, 4.2])
    heading('各规则命中情况（采购轨，按发票数）', 2)
    table(['规则', '命中', '无法判定及说明'], RULE_STATS, [2.0, 2.4, 13.0], size=8.5)
    heading('当前限制', 2)
    for text in [
        '占用服务（WF-C）的请求处理、逐票返回和历史已占用清单导入尚未实现，汇总表的占用字段仅为初始状态。',
        '规则 9 与规则 10 当前不区分销售和出租；历史 Excel 的不动产要素没有地址。',
        '规则 1 中减按 1%、免税、不征税、0% 的商品行，以及参考表缺失的编码，需要客户确认后才能给出明确结论。',
        '汇总表保留判定所需的商品和要素字段，完整明细回查 DWD。',
    ]:
        bullet(text)

    # 6 待确认（横向）
    setup(document.add_section(WD_SECTION.NEW_PAGE), landscape=True)
    heading('6  待客户确认事项', 1)
    paragraph('以下事项涉及业务口径或客户侧数据，我方无法自行确认。每项列出当前数据、我方当前处理方式和需要客户答复的内容。')
    heading('6.1  业务口径确认', 2)
    table(['编号', '事项', '现状与数据', '当前处理方式', '请客户确认', '客户答复'],
          [item + ('',) for item in OPEN_ITEMS], [1.3, 3.6, 8.2, 4.0, 6.0, 3.6], size=8.5)
    heading('6.2  数据问题反馈', 2, page=True)
    table(['编号', '问题', '现状', '请客户处理', '客户答复'],
          [item + ('',) for item in DATA_ISSUES], [1.3, 5.0, 11.4, 5.5, 3.5], size=8.5)

    OUTPUT.mkdir(parents=True, exist_ok=True)
    document.save(str(DOC_PATH))
    return DOC_PATH


KEY_PHRASES = [
    'invoice-business-v32', 'invoice-summary-v5', 'DATA_INSUFFICIENT', 'DWSB-20261112170916-cffddbb8', '1,846,356', '1,198,223',
    '452,007', '80,116', 'C-12', 'D-04', 'WF-C', '待客户确认事项',
]


def all_text(path):
    document = Document(str(path))
    values = [p.text for p in document.paragraphs]
    for t in document.tables:
        values.extend(cell.text for row in t.rows for cell in row.cells)
    return '\n'.join(values)


def validate():
    text = all_text(DOC_PATH)
    missing = [phrase for phrase in KEY_PHRASES if phrase not in text]
    assert not missing, missing
    assert len(RULES) == 14
    # 汇总数字自洽
    values = [int(row[4].replace(',', '')) for row in DISTRIBUTION]
    assert sum(values) == 1846356, sum(values)
    assert sum(values[:4]) == 1309644
    assert sum(values[4:8]) == 452007
    assert sum(values[8:10]) == 80116
    assert values[10] == 4589
    assert values[1] + values[5] + values[9] == 138728
    print('validate: OK  rules=14 distribution=1,846,356 doc=%s' % DOC_PATH.name)


def verify_office():
    """Word 原生导出 PDF，检查近空白页，并渲染 PNG 供目检。"""
    import win32com.client
    import fitz
    temp_dir = Path(tempfile.mkdtemp(prefix='invoice-logic-'))
    pdf_path = temp_dir / 'logic.pdf'
    word = win32com.client.DispatchEx('Word.Application')
    word.Visible = False
    try:
        opened = word.Documents.Open(str(DOC_PATH), ReadOnly=True)
        opened.ExportAsFixedFormat(str(pdf_path), 17)
        opened.Close(False)
    finally:
        word.Quit()
    pdf = fitz.open(str(pdf_path))
    sparse = []
    for index in range(pdf.page_count):
        page = pdf.load_page(index)
        chars = len(page.get_text().strip())
        page.get_pixmap(dpi=70).save(str(temp_dir / ('page-%02d.png' % (index + 1))))
        if chars < 150:
            sparse.append((index + 1, chars))
    count = pdf.page_count
    pdf.close()
    print('verify: pages=%d sparse=%s dir=%s' % (count, sparse, temp_dir))
    assert not sparse, sparse


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    print('built:', build())
    validate()
    if args.verify:
        verify_office()


if __name__ == '__main__':
    sys.exit(main())
