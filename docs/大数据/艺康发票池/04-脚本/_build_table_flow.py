# -*- coding: utf-8 -*-
"""从技术设计清单生成可编辑的分层表设计 drawio。"""
import argparse
import html
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from lxml import html as html_parser

from _build_detail_design import OUTPUT_DIR, EXISTING_TABLES, PROPOSED_TABLES, STANDARD_VIEWS, SERVICE_VIEWS

OUT = OUTPUT_DIR / '艺康发票池-分层表设计与数据流转.drawio'
IMAGE_DIR = OUTPUT_DIR / '图表' / '分层表设计'
VIEWER = OUTPUT_DIR.parents[1] / '康明斯数据中台部署方案' / 'viewer-static.min.js'
CHROME = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
WIDTH, HEIGHT = 1920, 1080
PAGE_IDS = ['table-overview', 'table-ingest', 'table-model', 'table-service', 'table-reference', 'table-control']
PAGE_TITLES = ['分层表设计总览', 'STG / CSTG：安全贴源与标准化', 'DWD：统一模型与版本发布', 'DWS：请求、检查与结果服务', 'REF：参考数据与规则依据', 'OPS：批次、水位与过程控制']
TABLES = {name: (layer, 'v0草案') for layer, name, _ in EXISTING_TABLES}
TABLES.update({name: (layer, '建议新增') for layer, name, _ in PROPOSED_TABLES})

DETAILS = {
    'iih_stg_leqi_record': ('乐企安全记录', '保存过滤后的接口票记录', '支持下游重跑，不保存原包', '按来源记录与批次幂等写入'),
    'iih_stg_excel_row': ('Excel 安全行', '保存票头/明细/扩展行及定位', '解析可核对，错误能定位到行', '按文件摘要/工作表/行号写入'),
    'iih_stg_te_invoice': ('T&E 票面投影', '只读批准列并记录来源版本', '独立捕获票面变更，不复制敏感列', '按源主键与可靠变更轴更新'),
    'iih_invoice_status_chain': ('官方状态历史', '记录官方票面状态的历次观测', '保留状态历史，不充当业务占用', '同状态去重，变更记录新版本'),
    'iih_invoice_header': ('发票头', '一票一个模型版本的票面主信息', '同票三源归并，金额不重复累计', '较新完整版本校验后发布'),
    'iih_invoice_item': ('发票明细', '记录同版票头的多条商品/服务行', '支持行级税检与票面金额对账', '按完整票面版本形成明细集合'),
    'iih_invoice_ext': ('特定业务扩展', '保存不同业务类型的安全扩展', '容纳异构字段及检查证据', '与票头使用同一模型版本'),
    'iih_occupy_request': ('占用请求明细', '记录批次内各行发票及业务单据', 'WF-C 串行消费；未占用则登记本单据占用', '批次就绪后消费；按策略保留'),
    'iih_occupy_result': ('占用判定结果', '记录逐请求行的占用和证据状态', '结果可追溯，区分未知与未占用', '同运行幂等；新判定保留新版本'),
    'iih_tax_check_hit': ('税检命中明细', '保存命中的规则、轨道与证据', '解释触发原因和两端处置', '按检查运行与规则幂等写入'),
    'iih_tax_check_run': ('税检运行记录', '记录应查/已查数量与完成状态', '区分无命中、未执行和失败', '绑定票面/规则/参考数据版本'),
    'iih_check_log': ('查验过程记录', '记录安全的查验结果及过程时点', '区别调用失败、查无与业务否定', '运行内去重，保留查验历史'),
    'iih_ref_org': ('机构参考', '税号、Company Code 与平台编号', '限定机构范围，匹配调用身份', '经确认维护；保留有效范围'),
    'iih_ref_fplx': ('票种映射', '请求码、票面码与 T&E 原值映射', '三套编码可对照，未知不猜测', '显式映射与版本维护'),
    'iih_ref_tax_rule': ('税检规则', '规则适用轨道、类型与处置配置', '统一检查口径和两端默认动作', '批准后发布新的规则版本'),
    'iih_ref_result_code': ('业务结果码', '业务结论与上游处置的映射', '不混用接口码、任务状态与业务码', '确认码义及显示优先级后维护'),
    'iih_ref_tax_rate': ('税率参考', '分类编码、税率、征收率及有效期', '为规则1提供适用条件与参考值', '全量与适用条件确认后导入'),
    'iih_ops_ingest_batch': ('采集批次台账', '按税号/票种/日期/包记录尝试', '定位缺口、失败及可补跑范围', '安全STG成功后登记本次结果'),
    'iih_ops_file_registry': ('文件登记', '文件摘要、解析状态与对账信息', '识别重复交付并追踪解析过程', '登记、解析、核对分阶段更新'),
    'iih_ops_watermark': ('来源水位', '对象水位、本批上下界及状态', '防止失败后提前推进变更范围', '对应数据成功并核对后才提交'),
    'iih_ops_request': ('请求受理台账', '请求摘要、行数、运行和发布状态', '批次幂等受理，判断结果是否齐全', 'READY → 运行 → 发布/失败'),
    'iih_ops_publish_batch': ('模型发布台账', '每票已发布版本及关联处理批次', '不让下游读到跨表半成品', '票头、明细、扩展核对后发布'),
}

VIEW_DETAILS = {
    'v_iih_invoice_header_std': ('标准票头视图', '统一来源字段与发票要素', '为同票归并提供规范输入'),
    'v_iih_invoice_item_std': ('标准明细视图', '统一金额、税率及票内行标识', '供行级对账与整合处理'),
    'v_iih_invoice_ext_std': ('标准扩展视图', '规范安全扩展类型与判定字段', '避免异构字段混入主表'),
    'v_iih_invoice_current': ('当前票面服务', '关联同版票头、明细与扩展', '只读取已发布模型'),
    'v_iih_tax_check_current': ('当前税检服务', '汇总检查运行与命中明细', '只复用有效版本的完整结论'),
    'v_iih_occupy_result': ('占用结果服务', '按调用方、批次和请求行查结果', '授权隔离及结果追溯'),
    'v_iih_request_status': ('请求状态服务', '返回批次状态与完成计数', '区分任务成功与结果已发布'),
}


class Page:
    def __init__(self, document, identifier, title, subtitle):
        diagram = ET.SubElement(document, 'diagram', id=identifier, name=title)
        model = ET.SubElement(diagram, 'mxGraphModel', dx=str(WIDTH), dy=str(HEIGHT), grid='1', gridSize='10', page='1', pageScale='1', pageWidth=str(WIDTH), pageHeight=str(HEIGHT), math='0', shadow='0')
        self.root = ET.SubElement(model, 'root')
        ET.SubElement(self.root, 'mxCell', id='0')
        ET.SubElement(self.root, 'mxCell', id='1', parent='0')
        self.ids = {'0', '1'}
        self.positions = {}
        self.vertex('canvas', '', (0, 0, WIDTH, HEIGHT), 'fillColor=#FFFFFF;strokeColor=none;', role='background')
        self.label('brand', 'ECOLAB / 发票池数据端 / 表设计', (55, 25, 1700, 35), 20, '#607269')
        self.label('title', title, (55, 75, 1800, 66), 48, '#243630', True)
        self.label('subtitle', subtitle, (55, 145, 1800, 48), 24, '#596B63')
        self.label('legend', '实框：v0 DDL 草案   ·   虚框：建议新增   ·   视图单独标注   |   所有对象均为设计口径，非部署证明', (55, 1018, 1800, 40), 20, '#596B63')

    def vertex(self, identifier, value, bounds, style, role='node', **attributes):
        assert identifier not in self.ids, identifier
        self.ids.add(identifier)
        left, top, width, height = bounds
        cell = ET.SubElement(self.root, 'mxCell', id=identifier, value=value, style='html=1;whiteSpace=wrap;shadow=0;fontFamily=Microsoft YaHei;' + style, vertex='1', parent='1', role=role, **attributes)
        ET.SubElement(cell, 'mxGeometry', x=str(left), y=str(top), width=str(width), height=str(height), attrib={'as': 'geometry'})
        self.positions[identifier] = bounds
        return identifier

    def label(self, identifier, text, bounds, size=26, shade='#243630', bold=False):
        return self.vertex(identifier, html.escape(text).replace('\n', '<br>'), bounds, f'text;align=left;verticalAlign=middle;spacing=0;fontSize={size};fontColor={shade};fontStyle={int(bold)};', role='label')

    def table(self, name, bounds):
        title, function, purpose, update = DETAILS[name]
        layer, status = TABLES[name]
        proposed = status == '建议新增'
        border = '#B18A46' if proposed else '#487260'
        value = (
            f'<div style="text-align:left;padding:8px 16px;line-height:1.25">'
            f'<div style="font-size:32px;font-weight:bold;color:#243630">{html.escape(title)}</div>'
            f'<div style="font-size:24px;color:#206A57">{html.escape(name)}</div>'
            f'<div style="font-size:18px;color:#6B786F">{layer} / {status}</div>'
            f'<div style="font-size:28px;margin-top:8px">用途：{html.escape(function)}</div>'
            f'<div style="font-size:28px">目的：{html.escape(purpose)}</div>'
            f'<div style="font-size:24px;color:#596B63">更新：{html.escape(update)}</div></div>'
        )
        return self.vertex(name, value, bounds, f'rounded=0;align=left;verticalAlign=top;spacing=0;fillColor=#F8FAF8;strokeColor={border};strokeWidth=2;dashed={int(proposed)};', object_name=name, object_type='table', logical_layer=layer, design_status=status, purpose=purpose, function=function)

    def view(self, name, bounds):
        title, function, purpose = VIEW_DETAILS[name]
        layer = 'CSTG' if name in STANDARD_VIEWS else 'DWS'
        value = f'<div style="text-align:left;padding:12px 16px;line-height:1.35"><div style="font-size:27px;font-weight:bold">{title}</div><div style="font-size:21px;color:#416978">{name}</div><div style="font-size:20px;color:#607269">{layer} / 视图建议</div><div style="font-size:24px;margin-top:8px">用途：{function}</div><div style="font-size:24px">目的：{purpose}</div></div>'
        return self.vertex(name, value, bounds, 'rounded=0;align=left;verticalAlign=top;spacing=0;fillColor=#F1F6F7;strokeColor=#6F8F99;strokeWidth=2;', object_name=name, object_type='view', logical_layer=layer, purpose=purpose, function=function)

    def box(self, identifier, title, text, bounds, fill='#EFF5F1'):
        value = f'<div style="padding:12px 16px;line-height:1.35;text-align:left"><div style="font-size:29px;font-weight:bold;color:#206A57">{html.escape(title)}</div><div style="font-size:24px;margin-top:8px">' + html.escape(text).replace('\n', '<br>') + '</div></div>'
        return self.vertex(identifier, value, bounds, f'rounded=0;align=left;verticalAlign=top;spacing=0;fillColor={fill};strokeColor=#D7E1DB;strokeWidth=1;')

    def edge(self, source, target, label='', kind='data', points=(), exit_point=(0.5, 1), entry_point=(0.5, 0)):
        identifier = f'edge-{len(self.ids)}'
        self.ids.add(identifier)
        shade = '#206A57' if kind == 'data' else '#7B8680'
        style = f'edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;endFill=1;strokeWidth=2;fontSize=21;fontFamily=Microsoft YaHei;fontColor=#596B63;labelBackgroundColor=#FFFFFF;strokeColor={shade};dashed={int(kind != "data")};exitX={exit_point[0]};exitY={exit_point[1]};entryX={entry_point[0]};entryY={entry_point[1]};'
        edge = ET.SubElement(self.root, 'mxCell', id=identifier, value=label, style=style, edge='1', parent='1', source=source, target=target, flow_kind=kind)
        geometry = ET.SubElement(edge, 'mxGeometry', relative='1', attrib={'as': 'geometry'})
        if points:
            vertices = ET.SubElement(geometry, 'Array', attrib={'as': 'points'})
            for left, top in points:
                ET.SubElement(vertices, 'mxPoint', x=str(left), y=str(top))


def build_diagrams():
    document = ET.Element('mxfile', host='app.diagrams.net', compressed='false')
    page = Page(document, PAGE_IDS[0], PAGE_TITLES[0], '15 张原 DDL 草案表 + 7 个建议新增对象；分层视图另计。REF / OPS 为横向支撑，不是额外加工层。')
    page.box('input', '数据来源与安全接入', '乐企接口 / 合规 Excel / T&E 白名单投影：在内存完成解析、敏感过滤与校验后，直接写 STG。', (55, 220, 1810, 115))
    overview = [
        ('STG', '安全贴源', 'iih_stg_leqi_record\niih_stg_excel_row\niih_stg_te_invoice\n\n3 张建议新增表\n保留安全来源，支持重跑'),
        ('CSTG', '标准化', 'v_iih_invoice_header_std\nv_iih_invoice_item_std\nv_iih_invoice_ext_std\niih_invoice_status_chain\n\n3 个视图 + 1 张状态历史表'),
        ('DWD', '统一模型', 'iih_invoice_header\niih_invoice_item\niih_invoice_ext\n\n按 inv_key + model_version\n关联同版票面'),
        ('DWS', '结果服务', 'iih_occupy_request\niih_occupy_result\niih_tax_check_run（建议）\niih_tax_check_hit\niih_check_log\n\n4 个授权视图供业务端读取'),
    ]
    for index, (layer, title, detail) in enumerate(overview):
        left = 55 + 465 * index
        page.box(layer, layer + ' / ' + title, detail, (left, 400, 415, 355))
        if index:
            page.edge(overview[index - 1][0], layer, exit_point=(1, 0.5), entry_point=(0, 0.5))
    page.edge('input', 'STG', '', points=((262, 365),), exit_point=(0.115, 1))
    page.box('support-ref', 'REF / 5 张参考表', 'iih_ref_org / iih_ref_fplx / iih_ref_tax_rule\niih_ref_result_code / iih_ref_tax_rate', (55, 805, 880, 145))
    page.box('support-ops', 'OPS / 2 张草案 + 3 张建议', 'iih_ops_ingest_batch / iih_ops_file_registry / iih_ops_watermark\niih_ops_request / iih_ops_publish_batch', (985, 805, 880, 145))
    page.label('flow-legend', '实线：数据处理方向    虚线：逻辑关联 / 查询参考 / 控制依赖    物理 schema 与对象命名仍待确认', (55, 963, 1800, 35), 22)

    page = Page(document, PAGE_IDS[1], PAGE_TITLES[1], 'STG 保存安全来源记录；CSTG 统一字段，不直接裁决跨来源业务占用。')
    stg = ['iih_stg_leqi_record', 'iih_stg_excel_row', 'iih_stg_te_invoice']
    for index, name in enumerate(stg):
        page.table(name, (55 + index * 620, 235, 570, 258))
    page.box('normalize', 'WF-B / 标准化处理', '依据机构与票种映射，拆解票头、明细与扩展；业务字段不足或映射未知时保留质量标记。', (55, 550, 1810, 100))
    for index, name in enumerate(stg):
        page.edge(name, 'normalize', '', entry_point=((index * 620 + 285) / 1810, 0))
    for index, name in enumerate(STANDARD_VIEWS):
        page.view(name, (55 + index * 620, 715, 570, 225))
        page.edge('normalize', name, '', exit_point=((index * 620 + 285) / 1810, 1))
    page.label('to-model', '标准视图供 DWD 整合；有权威官方状态时另记录状态历史。处理不需要把每一层重复存一份。', (55, 960, 1800, 40), 24)

    page = Page(document, PAGE_IDS[2], PAGE_TITLES[2], '票头、明细、扩展按 inv_key + model_version 关联；对外只读取已发布版本。')
    for index, name in enumerate(['iih_invoice_header', 'iih_invoice_item', 'iih_invoice_ext']):
        page.table(name, (55 + index * 620, 245, 570, 258))
    page.box('merge', 'WF-B / 同票归并与完整性核对', '标准化视图 → 候选票面版本 → 核对主子关系、条数及金额 → 记录发布；失败时不切换对外版本。', (55, 550, 1810, 100))
    for index, name in enumerate(['iih_invoice_header', 'iih_invoice_item', 'iih_invoice_ext']):
        page.edge('merge', name, '写入候选', kind='data', exit_point=((index * 620 + 285) / 1810, 0), entry_point=(0.5, 1))
    page.table('iih_invoice_status_chain', (55, 715, 570, 258))
    page.table('iih_ops_publish_batch', (675, 715, 570, 258))
    page.view('v_iih_invoice_current', (1295, 715, 570, 258))
    page.edge('merge', 'iih_invoice_status_chain', '权威状态观测', exit_point=(0.157, 1))
    page.edge('merge', 'iih_ops_publish_batch', '核对后登记', exit_point=(0.5, 1))
    page.edge('iih_ops_publish_batch', 'v_iih_invoice_current', kind='control', exit_point=(1, 0.5), entry_point=(0, 0.5))
    page.label('relation', '票头 1:N 明细 / 扩展；状态历史按 inv_key 关联，不是扩展表的子表。', (55, 201, 1810, 35), 23)

    page = Page(document, PAGE_IDS[3], PAGE_TITLES[3], '请求行、批次受理、税检运行与命中明细分别存放；WF-C 串行处理，占用登记先到先得。')
    rows = [
        ['iih_occupy_request', 'iih_occupy_result', 'iih_check_log'],
        ['iih_ops_request', 'iih_tax_check_run', 'iih_tax_check_hit'],
    ]
    for row_index, names in enumerate(rows):
        for column, name in enumerate(names):
            page.table(name, (55 + column * 620, 235 + row_index * 365, 570, 240))
    page.edge('iih_occupy_request', 'iih_occupy_result', exit_point=(1, 0.5), entry_point=(0, 0.5))
    page.edge('iih_ops_request', 'iih_occupy_request', 'READY 后消费', kind='control', exit_point=(0.5, 0), entry_point=(0.5, 1))
    page.edge('iih_tax_check_run', 'iih_occupy_result', '有效版本结论', kind='lookup', exit_point=(0.5, 0), entry_point=(0.5, 1))
    page.edge('iih_tax_check_run', 'iih_tax_check_hit', kind='relation', exit_point=(1, 0.5), entry_point=(0, 0.5))
    page.label('service-note', '写入方：WF-C → 占用结果与查验记录；WF-B → 税检运行/命中。', (55, 197, 1800, 32), 20)
    page.box('views', 'DWS 授权服务视图', 'v_iih_occupy_result：逐行判定   |   v_iih_request_status：批次完成状态   |   v_iih_tax_check_current：版本有效的税检结论', (55, 885, 1810, 125))

    page = Page(document, PAGE_IDS[4], PAGE_TITLES[4], '参考表负责判断依据及生效范围；虚线表示参与查询和计算，不代表复制到业务表。')
    reference_names = [name for layer, name, _ in EXISTING_TABLES if layer == 'REF']
    reference_targets = ['接入身份 / 机构校验', '请求参数 / 票种归一', 'WF-B 适用规则与处置', 'DWS 业务结果映射', '税检规则1参考值']
    for index, name in enumerate(reference_names):
        left = 55 + (index % 3) * 620
        top = 235 + (index // 3) * 390
        page.table(name, (left, top, 570, 258))
        page.label('ref-target-' + str(index), '作用于：' + reference_targets[index], (left, top + 280, 570, 65), 24, '#206A57')
        page.edge(name, 'ref-target-' + str(index), kind='lookup')
    page.box('ref-guidance', '引用边界', '机构身份与权限匹配\n票种未知不猜测\n税率与征收率不直接取并集\n规则11类型与动作差异待确认', (1295, 625, 570, 300))

    page = Page(document, PAGE_IDS[5], PAGE_TITLES[5], '台账的完成条件不同；某张表写入成功，不等于整批完成或对外结果可用。')
    control_names = ['iih_ops_ingest_batch', 'iih_ops_file_registry', 'iih_ops_watermark', 'iih_ops_request', 'iih_ops_publish_batch']
    control_targets = ['WF-A 采集 / WF-E 缺口补偿', 'WF-D 文件导入与对账', 'WF-A 采集 / T&E 增量范围', 'WF-C 幂等受理与结果完成', 'DWD 发布 / 当前票面视图']
    for index, name in enumerate(control_names):
        left = 55 + (index % 3) * 620
        top = 235 + (index // 3) * 390
        page.table(name, (left, top, 570, 258))
        page.label('ops-target-' + str(index), '控制：' + control_targets[index], (left, top + 280, 570, 65), 24, '#206A57')
        page.edge(name, 'ops-target-' + str(index), kind='control')
    page.box('ops-guidance', '提交顺序', '过滤后写 STG，再记采集结果\n对应数据核对成功，再推进水位\n同版模型完整，再更新发布记录\n请求逐行结果齐全，再标记完成', (1295, 625, 570, 300))
    return document


def validate(document):
    diagrams = document.findall('diagram')
    assert [diagram.get('id') for diagram in diagrams] == PAGE_IDS
    seen_tables, seen_views = set(), set()
    for diagram in diagrams:
        cells = diagram.findall('./mxGraphModel/root/mxCell')
        identifiers = {cell.get('id') for cell in cells}
        assert len(identifiers) == len(cells)
        for cell in cells:
            if cell.get('edge') == '1':
                assert cell.get('source') in identifiers and cell.get('target') in identifiers
            geometry = cell.find('mxGeometry')
            if cell.get('vertex') == '1':
                assert geometry is not None
                left, top, width, height = [float(geometry.get(key, '0')) for key in ('x', 'y', 'width', 'height')]
                assert left >= 0 and top >= 0 and left + width <= WIDTH and top + height <= HEIGHT, cell.get('id')
            name = cell.get('object_name')
            if cell.get('object_type') == 'table':
                assert cell.get('purpose') and cell.get('function')
                assert (cell.get('logical_layer'), cell.get('design_status')) == TABLES[name]
                seen_tables.add(name)
            if cell.get('object_type') == 'view':
                seen_views.add(name)
    assert seen_tables == set(TABLES), sorted(set(TABLES) - seen_tables)
    assert set(STANDARD_VIEWS).issubset(seen_views)
    ddl = (OUTPUT_DIR / '艺康发票池-建表DDL草案-v0.sql').read_text(encoding='utf-8')
    ddl_names = set(re.findall(r'CREATE TABLE IF NOT EXISTS\s+(\w+)', ddl))
    assert ddl_names == {name for _, name, _ in EXISTING_TABLES}
    assert len(ddl_names) == 15 and len(TABLES) == 22
    assert 'landing' not in ET.tostring(document, encoding='unicode').lower()


def render_pages(document, viewer, selected=None):
    assert viewer.is_file(), str(viewer)
    assert CHROME.is_file(), str(CHROME)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    xml = ET.tostring(document, encoding='unicode')
    for index, diagram in enumerate(document.findall('diagram')):
        if selected and diagram.get('id') != selected:
            continue
        configuration = {'xml': xml, 'page': index, 'border': 0, 'nav': False, 'toolbar': None, 'resize': False, 'zoom': 1}
        page_html = '<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;background:#fff;overflow:hidden"><div class="mxgraph" data-mxgraph="' + html.escape(json.dumps(configuration, ensure_ascii=False), quote=True) + '"></div><script src="' + viewer.as_uri() + '"></script></body></html>'
        output = IMAGE_DIR / (diagram.get('id') + '.png')
        with tempfile.TemporaryDirectory(prefix='invoice-drawio-') as directory:
            work = Path(directory)
            page_path = work / 'diagram.html'
            page_path.write_text(page_html, encoding='utf-8')
            result = subprocess.run([str(CHROME), '--headless=new', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=2', f'--user-data-dir={work / "profile"}', f'--window-size={WIDTH},{HEIGHT}', '--virtual-time-budget=10000', f'--screenshot={output}', '--dump-dom', page_path.as_uri()], capture_output=True, encoding='utf-8', check=True, timeout=120)
            dom = html_parser.fromstring(result.stdout)
            graphics = dom.xpath('//*[local-name()="svg"]')
            assert graphics, 'drawio did not render an SVG graph'
            rendered_text = ' '.join(' '.join(graphic.itertext()) for graphic in graphics)
            expected = [cell.get('object_name') for cell in diagram.findall('.//mxCell') if cell.get('object_name')]
            if diagram.get('id') == PAGE_IDS[0]:
                expected += list(TABLES) + STANDARD_VIEWS
            if diagram.get('id') == PAGE_IDS[3]:
                expected += SERVICE_VIEWS[1:]
            assert all(name in rendered_text for name in expected), (diagram.get('id'), expected)
            assert output.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        print('RENDERED:', diagram.get('id'), 'objects=', len(expected), 'bytes=', output.stat().st_size, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--render', action='store_true')
    parser.add_argument('--viewer', type=Path, default=VIEWER)
    parser.add_argument('--page-id', choices=PAGE_IDS)
    arguments = parser.parse_args()
    document = build_diagrams()
    validate(document)
    ET.indent(document, space='  ')
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(document).write(arguments.output, encoding='utf-8', xml_declaration=True)
    validate(ET.parse(arguments.output).getroot())
    print('OUTPUT:', arguments.output)
    print('PASS: 6 drawio pages; 15 original DDL tables + 7 explicit proposals; purposes and references checked.')
    if arguments.render:
        render_pages(document, arguments.viewer, arguments.page_id)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()