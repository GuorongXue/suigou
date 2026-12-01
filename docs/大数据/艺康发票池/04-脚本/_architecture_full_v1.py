"""Build the complete architecture and per-layer field design without DDL."""
import argparse
from collections import Counter
from hashlib import sha256
import html
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from openpyxl import load_workbook
from lxml import html as html_parser
from PIL import Image
from docx import Document
from docx.enum.section import WD_SECTION_START, WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import _table_field_design_v1 as fields
from _architecture_v3_diagrams import Diagram, VIEWER, CHROME, GREEN, BLUE, AMBER, MUTED


ROOT = fields.ROOT
OUTPUT = fields.OUTPUT
STEM = '艺康发票池-整体架构与分层表字段详细设计-V1.0'
DOCX_PATH = OUTPUT / (STEM + '.docx')
PDF_PATH = OUTPUT / (STEM + '.pdf')
DRAWIO_PATH = OUTPUT / (STEM + '.drawio')
IMAGE_DIR = OUTPUT / '图表' / '整体架构与字段-V1.0'
MANIFEST_PATH = OUTPUT / (STEM + '-校验.json')


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def protected_inputs():
    paths = {path for _, path, _ in fields.design_sources()}
    paths.update({fields.XLSX_PATH, fields.DOC_PATH, fields.DESIGN_XLSX, fields.DESIGN_DOCX,
                  fields.INPUT / '税号&Entity附表：公司信息.xlsx'})
    paths.update(path for path in OUTPUT.glob('*.sql') if not path.name.startswith('~$'))
    return {str(path): digest(path) for path in sorted(paths) if path.is_file()}


def workbook_reviews():
    workbook = load_workbook(fields.XLSX_PATH, read_only=True, data_only=False)
    reviews = []
    try:
        worksheet = workbook['07-最小变更提案']
        for values in worksheet.iter_rows(min_row=2, values_only=True):
            status, note = str(values[8] or ''), str(values[9] or '')
            if status not in ('', '待确认') or note.strip():
                reviews.append(dict(table=str(values[1]), field=str(values[2]), status=status, note=note))
    finally:
        workbook.close()
    return reviews


def load_model():
    definitions, rows, mappings, links = fields.linked_field_rows()
    tables = fields.field_table_plan()
    return dict(definitions=definitions, rows=rows, mappings=mappings, links=links,
                tables=tables, active=[table for table in tables if not table['historical_only']],
                reviews=workbook_reviews())


def check_inputs():
    before = protected_inputs()
    model = load_model()
    assert len(model['active']) == 20
    assert len(model['definitions'][fields.CORE_TABLE]) == 73
    assert len([row for row in model['rows'] if row['status'] == '原定义冻结']) == 199
    assert len([row for row in model['rows'] if row['status'] == '新增列提案，未改原DDL']) == 19
    assert len({(row['table'], row['path']) for row in model['rows']}) == len(model['rows'])
    assert len([row for row in model['rows'] if row['table'] == fields.CORE_TABLE and row['depth'] > 0]) == 52
    workbook = load_workbook(fields.XLSX_PATH, read_only=True, data_only=False)
    try:
        actual_core = [values[1] for values in workbook['02-核心顶层字段'].iter_rows(min_row=2, values_only=True)]
        assert actual_core == [field['name'] for field in model['definitions'][fields.CORE_TABLE]]
        assert workbook['05-原15表字段基线'].max_row == 200
        assert workbook['06-来源字段映射'].max_row == len(model['mappings']) + 1
    finally:
        workbook.close()
    assert before == protected_inputs()
    print(json.dumps(dict(active_tables=len(model['active']), all_field_paths=len(model['rows']),
                          core_root=73, core_nested=52, frozen_fields=199,
                          source_descriptions=len(model['mappings']), lineage=len(model['links']),
                          manual_reviews=len(model['reviews'])), ensure_ascii=False))
    print('FULL DOCUMENT INPUT CHECK OK; source workbook and old artifacts unchanged')
    return model


def diagram_page(document, identifier, title, subtitle, width=1920, height=1080):
    page = Diagram(document, identifier, title, subtitle, width, height)
    page.root.find("mxCell[@id='brand']").set('value', 'ECOLAB / 整体架构与字段详细设计 / V1.0')
    page.root.find("mxCell[@id='footer']").set('value', '绿色实线：数据交接　蓝色虚线：调用/就绪　橙色：定向回流　浅色虚框：预留或待批　非已部署证明')
    return page


def graph_overview(document):
    page = diagram_page(document, 'overview', '总体架构：对外一个完整核心，内部按职责分层',
                        '三个现有来源接入；直采/间采预留。B/C统一错峰，F定向查询不自动占用。', 3000, 1800)
    page.box('leqi', '乐企增量接口', 'T+1与窗口补偿\n按归集日/票种/总包数', (50, 600, 285, 155), border=GREEN)
    page.box('excel', '历史 Excel', 'Entity/期间文件\n导入、补录、修订', (50, 890, 285, 155), border=GREEN)
    page.box('single', '乐企单张查验', '按票种提供必要要素\n接口成功不等于入池完成', (50, 1370, 285, 170), border=AMBER)
    platform = page.group('databricks', 'Azure Databricks / Unity Catalog：三端业务任务与发票池位于同一平台',
                          (375, 225, 2550, 1440), fill='#FFFFFF', border='#91ABA6', size=30)
    consumers = page.group('consumers', '业务端职责：数据准备、预查筛选、发起占用或定向查询、维护后续业务流程',
                           (35, 65, 2465, 235), platform, fill='#F2F6FA', border=BLUE, size=26)
    page.box('te', 'T&E（当前）', '现有源表就绪后交B\n读取核心；候选交C、查无交F', (20, 65, 745, 145), consumers, border=BLUE)
    page.box('direct', '直采（预留）', '未来沿用接入/调用合同\n不提前建空表', (845, 65, 745, 145), consumers, dashed=True, border=BLUE)
    page.box('indirect', '间采（预留）', '未来沿用接入/调用合同\n不提前建空表', (1665, 65, 745, 145), consumers, dashed=True, border=BLUE)
    page.box('job-a', 'WF-A', '乐企增量采集\n解析、过滤、安全写入', (35, 375, 245, 180), platform, border=BLUE, size=22)
    page.box('job-d', 'WF-D', '历史文件接入\n登记、解析、过滤、对账', (35, 680, 245, 180), platform, border=BLUE, size=21)
    page.box('job-e', 'WF-E', '对账、告警、补偿\n仅调用原受控入口', (35, 915, 245, 175), platform, border=BLUE, size=21)
    stg = page.group('stg', 'STG / 安全重跑起点', (345, 370, 400, 660), platform, size=25)
    page.box('stg-leqi', '乐企安全记录', 'iih_stg_leqi_record\nA/F共用，保留获取模式\n不保存未过滤原包', (15, 70, 370, 210), stg,
             size=21, refs=('iih_stg_leqi_record',))
    page.box('stg-excel', 'Excel安全行', 'iih_stg_excel_row\n文件/Sheet/行定位\n不是只存文件名', (15, 375, 370, 210), stg,
             size=21, refs=('iih_stg_excel_row',))
    job_b = page.group('job-b', '共享 WF-B：限定本批范围 → 来源标准化 → 同票整合 → 验真/适用税检 → 核心发布',
                       (795, 370, 1720, 715), platform, fill='#F7FAF9', border=BLUE, size=27)
    cstg = page.group('cstg', 'CSTG / 三张来源整票', (20, 70, 500, 550), job_b, size=25)
    for index, (identifier, title) in enumerate([
        ('iih_cstg_leqi_invoice', '乐企标准发票'), ('iih_cstg_excel_invoice', '历史Excel标准发票'),
        ('iih_cstg_te_invoice', 'T&E标准发票')]):
        page.box(identifier, title, identifier + '\n标准票头 + 实际集合 + 来源定位', (15, 70 + index * 150, 470, 130), cstg,
                 size=21, title_size=25, refs=(identifier,))
    dwd = page.group('dwd', 'DWD / 统一事实三种粒度', (565, 70, 490, 550), job_b, size=25)
    for index, (identifier, title) in enumerate([
        ('iih_invoice_header', '统一票头 / 一票一条'), ('iih_invoice_item', '实际商品服务明细'),
        ('iih_invoice_ext', '适用业务要素')]):
        page.box(identifier, title, identifier + '\n同票归并，不重复计金额', (15, 70 + index * 150, 460, 130), dwd,
                 size=22, title_size=25, refs=(identifier,))
    dws = page.group('dws', 'DWS / 唯一当前业务核心', (1100, 70, 595, 550), job_b, border=GREEN, size=26)
    page.box('core', 'iih_invoice_summary', '一票一条当前记录\n票面及业务所需明细/要素\n验真 + 分轨税检分项/原因\n完成依据 + 当前占用\n不依赖下游拼接结果表',
             (20, 85, 555, 360), dws, fill='#EAF4EF', border=GREEN, size=26, title_size=29, refs=(fields.CORE_TABLE,))
    page.label('b-rule', 'B唯一创建/归并核心；C只更新已有占用。明细、要素、规则先分别按票归集，不直接多重JOIN。',
               (25, 643, 1660, 48), 23, BLUE, parent=job_b)
    page.box('job-f', 'WF-F / 定向查询', '业务端查无后直接调用\n安全票面 → 共用STG → B\nB发布后业务端重查，不自动占用',
             (350, 1160, 795, 240), platform, border=AMBER, size=25, title_size=31, refs=('iih_ops_backfill_task',))
    page.box('job-c', 'WF-C / 占用判断与提交', 'B实际完成后执行；按当前轨道和占用复核\n仅更新核心占用，允许部分成功\n占用动作留痕；核心与日志非跨表原子事务',
             (1585, 1160, 915, 240), platform, border=BLUE, size=25, title_size=31,
             refs=('iih_occupy_request', 'iih_occupy_result'))
    page.edge('leqi', 'job-a')
    page.edge('excel', 'job-d')
    page.edge('job-a', 'stg-leqi')
    page.edge('job-d', 'stg-excel')
    page.edge('stg-leqi', 'iih_cstg_leqi_invoice')
    page.edge('stg-excel', 'iih_cstg_excel_invoice')
    page.edge('cstg', 'dwd')
    page.edge('dwd', 'dws')
    page.edge('consumers', 'job-b', '数据就绪 / 固定范围', kind='control', exit_point=(.53, 1), entry_point=(.45, 0))
    page.edge('consumers', 'job-c', '提交占用候选', kind='control', points=((2910, 430), (2910, 1470)), exit_point=(1, .6), entry_point=(1, .45))
    page.edge('consumers', 'job-f', '查无后调用F', kind='control', points=((665, 560), (665, 1330), (950, 1330)), exit_point=(.09, 1), entry_point=(.28, 0))
    page.edge('job-f', 'single', '单票要素', kind='backfill', exit_point=(0, .78), entry_point=(1, .78))
    page.edge('single', 'stg-leqi', '经F解析过滤', kind='backfill', points=((685, 1385), (685, 770)), exit_point=(1, .2), entry_point=(0, .66))
    page.edge('core', 'job-c', '读取 / 条件更新核心占用', kind='control', exit_point=(.55, 1), entry_point=(.65, 0))
    page.edge('core', 'consumers', kind='data', points=((2945, 895), (2945, 368)), exit_point=(1, .4), entry_point=(1, .33))
    page.label('core-query', '授权读取核心', (2700, 548, 250, 32), 22, GREEN)
    page.edge('job-e', 'job-b', '受控补偿', kind='control', points=((1090, 1325), (1160, 1325)), exit_point=(1, .8), entry_point=(0, .94))
    page.label('query-note', '业务端预查直接读取核心（可选授权视图）；图中调用和分层均为目标设计，非已部署证明。',
               (60, 1700, 2820, 32), 24, MUTED)
    return page


def graph_merge(document):
    page = diagram_page(document, 'merge', '分层合并：来源分开，事实统一，核心一票一行',
                        '图中记录数量为合成示意。DWD独立粒度方便税检，业务端只读最终核心。')
    sources = [('leqi', '乐企 CSTG', 'iih_cstg_leqi_invoice'), ('excel', '历史 Excel CSTG', 'iih_cstg_excel_invoice'),
               ('te', 'T&E CSTG', 'iih_cstg_te_invoice')]
    for index, (identifier, title, name) in enumerate(sources):
        page.box(identifier, title, name + '\n保留来源及真实集合', (65 + index * 625, 235, 555, 135), size=22, refs=(name,))
    page.box('identity', '同票身份与冲突处理', '固定本批范围，核票种/代码号码/购方\n同票关键矛盾待核，不取最后到达覆盖', (65, 455, 515, 160), border=BLUE, size=22)
    page.box('header', '统一票头', 'iih_invoice_header\nK1：1条票头，整票金额一次', (635, 455, 365, 160), refs=('iih_invoice_header',))
    page.box('items', '实际明细', 'iih_invoice_item\nK1：3条真实项目，不跨源相加', (1055, 455, 365, 160), refs=('iih_invoice_item',), size=22)
    page.box('elements', '业务要素', 'iih_invoice_ext\nK1：2条适用要素', (1475, 455, 365, 160), refs=('iih_invoice_ext',))
    page.box('checks', 'B：验真与适用税检', '在真实票头/明细/要素上计算\n分项、原因、完成与有效依据归集', (65, 670, 515, 125), border=BLUE, size=21, title_size=25)
    page.box('header-ready', '票头：每票1条', '不按明细行重复求整票合计', (635, 670, 365, 125), size=21, title_size=25)
    page.box('items-ready', '明细集合：每票1条', '3条明细按稳定顺序收集', (1055, 670, 365, 125), size=21, title_size=25)
    page.box('elements-ready', '要素集合：每票1条', '2条要素按类型及来源收集', (1475, 670, 365, 125), size=21, title_size=25)
    page.box('core', 'iih_invoice_summary：K1只有1条当前业务记录',
             '票头 + 明细集合 + 要素集合 + 验真/分轨税检分项 + 当前占用；不是3×2条结果。',
             (65, 875, 1775, 110), fill='#EAF4EF', border=GREEN, size=25, title_size=30, refs=(fields.CORE_TABLE,))
    for index, (identifier, _, _) in enumerate(sources):
        page.edge(identifier, 'identity', kind='data', points=((340 + index * 625, 410 + index * 12), (320, 410 + index * 12)),
                  exit_point=(.5, 1), entry_point=(.5, 0))
    page.edge('identity', 'header')
    page.edge('header', 'items', kind='control')
    page.edge('items', 'elements', kind='control')
    page.edge('identity', 'checks', kind='control', exit_point=(.5, 1), entry_point=(.5, 0))
    for source, target in [('header', 'header-ready'), ('items', 'items-ready'), ('elements', 'elements-ready')]:
        page.edge(source, target, exit_point=(.5, 1), entry_point=(.5, 0))
    for index, identifier in enumerate(['checks', 'header-ready', 'items-ready', 'elements-ready']):
        page.edge(identifier, 'core', exit_point=(.5, 1), entry_point=(.14 + index * .23, 0))
    return page


def graph_schedule(document):
    page = diagram_page(document, 'schedule', '统一错峰编排：B实际完成后，才进入C执行窗口',
                        '调度约束适用于日批、T&E推送、F回查交接和补跑，不只比较两个cron时间。')
    sources = [('source-a', 'A：日常增量', '包级范围就绪'), ('source-d', 'D：历史文件', '文件核对完成'),
               ('source-te', 'T&E：源表更新', '独立对象就绪'), ('source-f', 'F：定向返回', '安全来源已落地'),
               ('source-e', 'E：受控补偿', '固定缺口范围')]
    for index, (identifier, title, body) in enumerate(sources):
        page.box(identifier, title, body + '\n只传安全定位/范围', (60 + index * 365, 240, 340, 155),
                 border=BLUE, size=22, title_size=26)
    stages = [
        ('ready', '1 就绪范围受理', '入口统一纳入错峰编排\n同请求范围固定，可重试'),
        ('job-b', '2 共享WF-B', '单运行排队、按本批加工\n组装并发布核心'),
        ('completed', '3 完成条件核验', '实际完成且对应范围可用\n失败/未完不进入C阶段'),
        ('job-c', '4 共享WF-C', '受理候选、复核并占用\n结束后再进入下一轮B'),
    ]
    for index, (identifier, title, body) in enumerate(stages):
        page.box(identifier, title, body, (60 + index * 470, 510, 395, 180), border=BLUE,
                 size=24, title_size=29)
        if index:
            page.edge(stages[index - 1][0], identifier, kind='control')
    for index, (identifier, _, _) in enumerate(sources):
        page.edge(identifier, 'ready', kind='control', points=((230 + index * 365, 440 + index * 8), (255, 440 + index * 8)),
                  exit_point=(.5, 1), entry_point=(.5, 0))
    page.box('failed', '失败与补跑', '保持未完成/不可用标记\n按原范围回到受控入口，不绕过B/C', (60, 825, 555, 150), border=AMBER, size=23)
    page.box('late', '新来源到达', 'C窗口内到达的新B请求先登记等待\n不在占用中途插入新的B写入', (680, 825, 555, 150), border=BLUE, size=23)
    page.box('timing', '时限与公平性', '队列超时、重试节奏、回执读取需合同\n不承诺秒级返回或固定10分钟', (1300, 825, 555, 150), border=BLUE, size=23)
    page.edge('completed', 'failed', kind='control', points=((1190, 750), (335, 750)), exit_point=(.3, 1), entry_point=(.5, 0))
    return page


def graph_consumer(document):
    page = diagram_page(document, 'consumer', '业务使用：预查由业务端，C占用，F定向查询',
                        '预查结果是候选，不是锁定。验真/税检未完成不占用，冲突不覆盖已有归属。')
    page.box('ready', '业务端准备源数据', '本期T&E；直采/间采预留\n已有表数据就绪后通知B', (65, 240, 550, 145), border=BLUE, size=24)
    page.box('job-b', '共享WF-B', '来源整合、验真/适用税检\n结果统一写核心', (685, 240, 550, 145), border=BLUE, size=24)
    page.box('query', '业务端预查核心', '直接读取iih_invoice_summary\n筛选候选并维护自身流程', (1305, 240, 550, 145), border=GREEN, size=24, refs=(fields.CORE_TABLE,))
    page.edge('ready', 'job-b', kind='control')
    page.edge('job-b', 'query')
    page.box('candidate', '有票：提交候选清单', '例如预查10张，选定8张\n携带真实调用方和业务单据', (65, 515, 550, 165), border=BLUE, size=24, refs=('iih_occupy_request',))
    page.box('claim', 'WF-C：复核后占用', '当前有效检查 + 真实归属\n条件更新核心并记录动作', (685, 515, 550, 165), border=BLUE, size=24)
    page.box('result', '逐票实际结果', '7张成功、1张冲突可分别返回\n只以实际提交结果继续业务', (1305, 515, 550, 165), border=BLUE, size=24)
    page.edge('candidate', 'claim', kind='control')
    page.edge('claim', 'result', kind='control')
    page.edge('query', 'candidate', '候选分支', kind='control', points=((1580, 448), (335, 448)), exit_point=(.5, 1), entry_point=(.5, 0))
    page.box('missing', '查无：业务端发起回查', '按票种提供日期/代码号码\n条件金额和校验码缺失则待补', (65, 820, 550, 155), border=AMBER, size=23)
    page.box('fetch', 'WF-F：定向查询', '调用乐企、解析过滤入安全STG\nF不占用、不插核心', (685, 820, 550, 155), border=AMBER, size=23, refs=('iih_ops_backfill_task',))
    page.box('publish', '交B定向加工并发布', '同一主链处理，不重扫全池\n完成后业务端重新预查', (1305, 820, 550, 155), border=AMBER, size=23)
    page.edge('missing', 'fetch', kind='control')
    page.edge('fetch', 'publish', kind='backfill')
    page.edge('query', 'missing', kind='control', points=((1890, 332), (1890, 758), (335, 758)), exit_point=(1, .65), entry_point=(.5, 0))
    page.edge('publish', 'query', kind='backfill', points=((1275, 880), (1275, 315)), exit_point=(0, .4), entry_point=(0, .52))
    return page


def graph_audit(document):
    page = diagram_page(document, 'audit', '占用动作留痕：当前状态与历史动作明确关联',
                        '拟议最小恢复合同。日志追加字段待批；核心与日志不是跨表原子事务。')
    stages = [
        ('accept', '受理与校验', '请求范围、权限、身份\n本轨必要检查及当前占用'),
        ('intent', '记录 INTENT', '稳定event_id与请求关联\n变更前安全状态 / 执行身份'),
        ('commit', '核心条件更新', 'iih_invoice_summary\n写占用和occupancy_event_id'),
        ('outcome', '记录 OUTCOME', 'iih_occupy_result\n实际动作结果及变更后依据'),
    ]
    for index, (identifier, title, body) in enumerate(stages):
        page.box(identifier, title, body, (65 + index * 470, 275, 395, 190), border=BLUE, size=23,
                 refs=(fields.CORE_TABLE,) if identifier == 'commit' else (('iih_occupy_result',) if identifier == 'outcome' else ()))
        if index:
            page.edge(stages[index - 1][0], identifier, kind='control')
    page.box('before-fail', '意图未记录', '不进入核心状态提交\n请求按原身份重试，不换号反复分配', (65, 640, 555, 190), border=AMBER, size=24)
    page.box('uncertain', '提交结果不确定', '先核核心event_id/请求关联和版本\n未决明确返回，不猜成功也不自动释放', (685, 640, 555, 190), border=AMBER, size=24)
    page.box('after-fail', '核心已提交、回执或日志失败', '依据已提交关联补记OUTCOME/恢复回执\n不能再次分配，不因父Job失败释放', (1305, 640, 555, 190), border=AMBER, size=24)
    page.edge('intent', 'before-fail', kind='control', points=((720, 550), (340, 550)), exit_point=(.5, 1), entry_point=(.5, 0))
    page.edge('commit', 'uncertain', kind='control', exit_point=(.3, 1), entry_point=(.65, 0))
    page.edge('outcome', 'after-fail', kind='control', exit_point=(.5, 1), entry_point=(.5, 0))
    page.box('limits', '边界', '占用日志原9列保留，13项追加字段是待批建议；当前态仍只在核心。释放和身份迁移的授权处置另行确认，不借日志自动执行。',
             (65, 900, 1790, 90), fill='#F2F6F5', size=22, title_size=25)
    return page


GRAPH_BUILDERS = [('overview', graph_overview), ('merge', graph_merge), ('schedule', graph_schedule),
                  ('consumer', graph_consumer), ('audit', graph_audit)]


TABLE_DETAILS = {
    'iih_stg_leqi_record': (
        'source_record_id定位一次安全来源记录；A/F经fetch_mode区分，统一供B读取。增量通过机构、票种、归集日、包号与O14关联；定向通过请求关联N14。',
        'A/F先内存解析及安全过滤，再按稳定来源键幂等写入。仅安全内容已落地且计数核对后交B；重试相同范围不重复追加，不将定向记录伪装成增量包。',
        '定向返回一张票：fetch_mode=TARGETED，query_request_id=QUERY-DEMO，gjrq和packageno均为NULL。次日增量取得同票可形成另一条来源记录，B仍归为一个业务发票键。'),
    'iih_stg_excel_row': (
        '来源行由文件摘要、Sheet、原物理行号定位；file_sha256/file_path关联文件登记。B按票据标识与票种关联跨Sheet记录，sheet_group只作模板定位。',
        'D按真实表头识别行角色并过滤后落地。模板不识别或归属冲突留安全定位并待核；总计、说明不转成票面。修订前先固定影响范围，不根据文件变少自动删除。',
        '一个示例文件含1条票头、3条项目、2条要素和1条合计，共7条来源安全行。合计用于对账，标准化后只有1张票及真实的3条项目、2条要素。'),
    'iih_cstg_leqi_invoice': (
        '读取N01安全票面，header/items/business_elements保留同一来源整票。source_record_id保持来源粒度，inv_key是待核准的业务身份候选；不能在本层丢掉不同取得记录。',
        'B映射类型、票种、日期、机构和实际集合；按来源记录重建标准化版本。关键身份不足保留质量问题，不生成正常DWD票。映射规则变化时重算受影响范围。',
        '同票由增量和定向各取得一次，可保留两份来源整票及取得依据；DWD选定可靠票头和完整明细组，不把两组明细相加。'),
    'iih_cstg_excel_invoice': (
        '读取N02中本次导入范围；按已核对票键关联票头、项目和要素。来源身份应能回到全部参与的文件/Sheet/行，而不是只保留一个模糊文件名。',
        'B排除说明/合计行、解析数值并组装集合。无可靠跨Sheet关联键则待核，不能用同一行号或相同Sheet尾号连接。补录和替换须按获批范围分别处理。',
        '票头K1对应项目序号1、2、3和要素序号1、2，本表仅一条来源整票。某要素Sheet无坐落地址时保持缺失，不能用产权证或车牌号替代。'),
    'iih_cstg_te_invoice': (
        '以现有te_r_invoice实际源键定位，必要时读取header/item/match的业务上下文。business_links保存真实多对多关系，te_item_candidate仅为宽表项目线索。',
        'B仅投影允许字段；T&E独立对象的变化需纳入交接范围。OCR身份可疑先待核，不能直接依invoice_unique_key或近似金额合并；审批/付款快照不覆盖核心占用。',
        '一张源发票匹配两条费用行：保留一张来源票、两条business_links，不造两条发票商品明细。没有税收分类编码时，相关必要规则保持输入不足。'),
    'iih_invoice_header': (
        'CSTG三来源按已核准inv_key整合为统一票头；DWD明细和要素引用同一键，B再组装核心。关键购方、票号、票种或金额矛盾不得静默取最后到达。',
        'B是事实维护入口。仅变更确定的票面/来源列；原占用相关旧列不形成第二份当前状态。旧敏感列保留定义但未批准不赋原值；部分写入失败时核心不正常发布。',
        'K1有3条明细，票头价税合计只记录一次；统计整票金额取票头，不将整票合计在每条项目行重复累计。'),
    'iih_invoice_item': (
        '按inv_key与实际行序号xh保持项目粒度，属于选定来源的完整明细组；按行执行分类/税率等检查，向核心输出有序items集合。',
        'B按整组选择、核对后替换相应票的项目，不跨来源直接UNION追加。合法相同行由各自来源行/序号区别，不能按内容DISTINCT；删除或少行修订须有范围依据。',
        'K1两条不同序号项目恰好同名同金额，两条都保留。另一来源又提供同一完整清单时，不把2条变为4条，也不误删成1条。'),
    'iih_invoice_ext': (
        '按inv_key、tdyslx_dm、xh保留适用业务要素，提升列服务明确规则，ext_json仅保存已过滤的专属属性。与项目表分别按票聚合，不逐行交叉连接。',
        'B按类型适用性及真实来源写入；不适用为NULL，未知不猜。专属JSON须有路径允许清单，类型或安全策略变化时重算相应要素并使相关旧检查失效。',
        'K1有两条真实运输要素、三条项目，分别保留2和3条；组装核心时是一个含两个集合的记录，而非6条结果。'),
    'iih_invoice_summary': (
        '本表是唯一当前业务实体。B将票头、分别归集的项目/要素和检查分项按inv_key一对一组装；业务端或可选授权视图直接读取本表，不另拼日志恢复结论。',
        'B唯一创建并维护票面/检查，首次占用状态为UNKNOWN；C仅条件更新已有行的占用列及技术更新时间。重算先使受影响检查失效，完成时本版内容和依据同次发布；已有占用及事件关联保留。',
        '一票3条项目、2条要素、若干适用规则仍只有1行。T&E必要规则已完成但采购资料不足时，两轨状态独立；是否占用由C依据本次轨道和当前真实占用判断。'),
    'iih_ref_org': (
        '以授权税号映射Company Code/Entity及平台机构信息，供A/D/B/C/F核机构和权限。目录声明、票面购方和真实调用身份须相互核对。',
        '授权人员维护，变更先检查重复、缺映射和生效范围；不能由业务端自报机构直接覆盖配置。原字段不追加隐含审批状态，本轮不改变原定义。',
        '文件目录声明某Entity但票面购方税号映射至另一Entity，记录归属冲突并待核，不以目录优先强行归入。'),
    'iih_ref_fplx': (
        '区分乐企请求码、返回票面类型码和T&E自由文本类型；供标准化、身份解析、查验参数和适用规则选择。映射粒度以真实枚举关系核对。',
        '授权维护并验证一对多映射不致重复展开发票。未知类型先保留原值与质量问题，不凭号码长度猜测；映射变化要评估受影响票及检查失效。',
        'T&E同一票种存在两个文本变体，只有经确认后才映射至统一类型；不能把所有带“电子”字样的类型都映射成同一个请求码。'),
    'iih_ref_tax_rule': (
        '14条规则定义与票据执行结果分开。B在固定规则快照上按票种及采购/T&E轨道计算，结果和分项原因写核心。规则停用不等于已完成必要检查。',
        '授权维护谓词、适用范围和轨道处置。原表没有版本列时可形成确定性配置摘要绑定rule_version，不未经批准改表。规则11等未决处置按待确认处理。',
        '同一规则在采购轨道要求阻断、T&E轨道只提示时，核心分别表达各轨道处置；不能用一个布尔值将两轨合并。'),
    'iih_ref_result_code': (
        '用于统一业务结果解释，不承载某张票的当前状态。调用层按真实业务条件选择代码；接口码、HTTP状态和Job运行状态另行保留。',
        '授权维护码值及含义，既有定义不静默重写。新增子情形先核兼容性；遇未配置情况返回明确技术异常，不借成功码掩盖。',
        'HTTP 200但业务检查未完成：接口访问成功不转译成占用成功；逐票返回未就绪及安全原因。'),
    'iih_ref_tax_rate': (
        '客户三张税率相关表作为参考输入，不能未经确认直接连成最终税率。原18列保留；编码、机构、适用日期、政策和税率量纲共同决定后续匹配。',
        'P-14明确关系、数值单位及有效范围后再加工；无可靠依据时不得生成allowed_rates或把增值税率与征收率直接取并集。参考缺失使必要规则待处理，不默认通过。',
        '某输入值为13.00，仅凭字段名无法断言是13%还是小数13；必须确认量纲。分类编码相同但政策/日期不同，不能简单择任意一条参考。'),
    'iih_ops_ingest_batch': (
        '按机构、请求票种、归集日、包号跟踪A增量采集；关联N01安全落地范围。只服务增量，不写getInvUseStatusInfo或F定向查询控制码。',
        '先核安全数据及计数，再标相应包完成。空结果、取包失败、未就绪分别记录；有限窗口内允许补偿重试。新增批次/预期包数/安全计数为CH-02待批缺口，先核平台可复用能力。',
        '接口告知3包只安全落地2包，范围尚未齐备，不推进为全部成功。空返回不永久封死该归集日未来的补偿机会。'),
    'iih_ops_file_registry': (
        '以文件摘要与受控路径登记D受理，关联N02安全行。文件名只表达声明机构/期间，不构成唯一文件身份或已验证业务范围。',
        '同内容重复投放幂等；同名不同内容走修订合同。空文件、失败文件也要可定位。CH-03建议补受控路径、批次和修订模式，未批准前不擅改原8列。',
        '同名文件第二版少了10张票，先确认是补充、范围替换还是导出遗漏，不据此自动删除核心10张票。'),
    'iih_ops_backfill_task': (
        'caller_system、query_request_id、request_item_id限定定向请求项；source_record_id关联N01，processing_batch_id和published_inv_key串起B回流。输入要素不产生占用。',
        'F登记固定安全请求摘要、参数校验、受控尝试及阶段；同请求换内容拒绝。缺参/查无/失败/WAITING_B区分，只有B对应发布依据存在才PUBLISHED；禁止F直接创建核心。',
        '乐企已返回安全票面但B尚在队列：task_status=WAITING_B，不能返回已入池或已占用。业务端在发布完成后重新读取核心。'),
    'iih_occupy_request': (
        '业务端预查筛选后提交固定候选清单，真实调用身份、批次、业务单据和票据标识一起限定作用域。C读输入而非把它当当前业务真相。',
        '授权写入，C核请求内容未变、批内重复及同票多单据冲突。重试沿用原范围；缺票不由C自动调F。请求项回执、内容摘要及保留位置需P-02，不预建通用请求中台。',
        '业务端预查10张选8张提交，C仍逐张复核。若其中1张已被其他有效单据占用，其余符合条件的7张可成功，不能覆盖冲突票的原归属。'),
    'iih_invoice_status_chain': (
        '保存有证据的官方状态区间及历史，当前投影由B写核心。关联键为票据身份及状态起点；官方用途/入账/异常状态与内部业务占用分离。',
        '有新官方依据才更新有效区间，校验同票当前区间不重叠。保留接口取得时间语义，不把任务启动时间冒充源状态发生时刻；本表存在不意味着新增全池主动轮询任务。',
        '官方状态有变化并取得时间依据后，历史保留前状态、核心投影当前状态；这不触发占用自动释放或自动改变报销归属。'),
    'iih_occupy_result': (
        '占用动作需要留痕，本版优先评估复用此原表。原9列保存判定快照，原occupy_source/doc表示当时所有者；申请方和实际动作另由待批字段表达。',
        '拟追加event_id关联INTENT/OUTCOME，核心提交后记录实际结果，发生未决先对账再补记。不把日志与核心当跨表原子事务；字段、日志键、回执及保留期批准后实施。',
        '申请方A请求一张已属B的票：原占用快照仍为B，新申请字段为A，动作结果CONFLICT。不能把原所有者列写成A来假装申请归属。'),
}


def shared_structures(model):
    groups, references, signatures = [], {}, {}
    ordered_tables = [fields.CORE_TABLE] + [name for name in model['definitions'] if name != fields.CORE_TABLE]
    for table_name in ordered_tables:
        for root in model['definitions'][table_name]:
            if not root['children']:
                continue
            signature = json.dumps([{key: child[key] for key in ('name', 'type', 'title', 'rule', 'required', 'default', 'security')}
                                    for child in root['children']], ensure_ascii=False, sort_keys=True)
            if signature not in signatures:
                group = dict(id=f'CS{len(groups) + 1:02d}', table=table_name, root=root, uses=[])
                signatures[signature] = group
                groups.append(group)
            group = signatures[signature]
            group['uses'].append((table_name, root['name'], root['type'].startswith('ARRAY<')))
            references[(table_name, root['name'])] = group
    return groups, references


class FullDocument:
    def __init__(self, model):
        self.model = model
        self.document = Document()
        self.coverage = {}
        self.bookmark_names = set()
        self.groups, self.references = shared_structures(model)
        self.sources = {row['id']: row for row in model['mappings']}
        self.tables = {table['name']: table for table in model['tables']}
        self.document.core_properties.title = '艺康发票池整体架构与分层表字段详细设计 V1.0'
        self.document.core_properties.author = '上北智信'
        for name in ['Normal', 'Heading 1', 'Heading 2', 'Heading 3', 'Caption', 'Title', 'Subtitle']:
            style = self.document.styles[name]
            style.font.name = 'Calibri'
            style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
        normal = self.document.styles['Normal']
        normal.font.size = Pt(10)
        normal.paragraph_format.line_spacing = 1.15
        normal.paragraph_format.space_after = Pt(6)
        for name, size in [('Heading 1', 18), ('Heading 2', 13), ('Heading 3', 11)]:
            self.document.styles[name].font.size = Pt(size)
            self.document.styles[name].font.color.rgb = RGBColor.from_string('205E54')
            self.document.styles[name].paragraph_format.keep_with_next = True
        self.page(False, initial=True)
        header = self.document.sections[0].header.paragraphs[0]
        header.text = 'ECOLAB  /  发票池数据端  /  整体架构与分层字段设计'
        header.runs[0].font.size = Pt(8)
        footer = self.document.sections[0].footer.paragraphs[0]
        footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        footer.add_run('V1.0  设计评审稿  |  ').font.size = Pt(8)
        for instruction in ['PAGE', 'NUMPAGES']:
            if instruction == 'NUMPAGES':
                footer.add_run(' / ').font.size = Pt(8)
            element = OxmlElement('w:fldSimple')
            element.set(qn('w:instr'), instruction)
            footer._p.append(element)

    def page(self, landscape=False, initial=False):
        section = self.document.sections[0] if initial else self.document.add_section(WD_SECTION_START.NEW_PAGE)
        section.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
        section.page_width, section.page_height = (Cm(29.7), Cm(21)) if landscape else (Cm(21), Cm(29.7))
        section.top_margin = section.bottom_margin = Cm(1.4)
        section.left_margin = section.right_margin = Cm(1.7)
        section.header_distance = section.footer_distance = Cm(.65)
        self.width = 26.3 if landscape else 17.6

    def text(self, value, bold=False):
        paragraph = self.document.add_paragraph()
        paragraph.add_run(str(value)).bold = bold
        return paragraph

    def bookmark(self, paragraph, name):
        assert name not in self.bookmark_names, name
        identifier = str(len(self.bookmark_names) + 1)
        self.bookmark_names.add(name)
        start = OxmlElement('w:bookmarkStart')
        start.set(qn('w:id'), identifier)
        start.set(qn('w:name'), name)
        end = OxmlElement('w:bookmarkEnd')
        end.set(qn('w:id'), identifier)
        paragraph._p.insert(0, start)
        paragraph._p.append(end)

    def link(self, paragraph, anchor, label):
        link = OxmlElement('w:hyperlink')
        link.set(qn('w:anchor'), anchor)
        run = OxmlElement('w:r')
        properties = OxmlElement('w:rPr')
        color = OxmlElement('w:color')
        color.set(qn('w:val'), '205E54')
        properties.append(color)
        run.append(properties)
        value = OxmlElement('w:t')
        value.text = label
        run.append(value)
        link.append(run)
        paragraph._p.append(link)

    def heading(self, value, level=1, anchor=None):
        paragraph = self.document.add_heading(value, level=level)
        if anchor:
            self.bookmark(paragraph, anchor)
        return paragraph

    def chapter(self, number, title, landscape=False):
        self.page(landscape)
        self.heading(f'{number}  {title}', anchor=f'chapter_{number}')

    def grid(self, headers, rows, widths=None, size=9):
        widths = widths or [self.width / len(headers)] * len(headers)
        current = self.document.add_table(rows=1, cols=len(headers))
        current.autofit = False
        for column, width in zip(current.columns, widths):
            column.width = Cm(width)
        current.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
        for row_index, values in enumerate([headers] + list(rows)):
            assert len(values) == len(headers)
            row = current.rows[0] if row_index == 0 else current.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
            for cell, value, width in zip(row.cells, values, widths):
                cell.width = Cm(width)
                cell.text = str(value)
                shading = OxmlElement('w:shd')
                shading.set(qn('w:fill'), 'E5EFEB' if row_index == 0 else ('F4F7F6' if row_index % 2 else 'FFFFFF'))
                cell._tc.get_or_add_tcPr().append(shading)
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.keep_with_next = False
                    paragraph.paragraph_format.space_before = Pt(3)
                    paragraph.paragraph_format.space_after = Pt(3)
                    paragraph.paragraph_format.line_spacing = 1.06
                    for run in paragraph.runs:
                        run.font.size = Pt(size)
                        run.bold = row_index == 0
        return current

    def figure(self, identifier, caption):
        self.page(True)
        self.heading(caption, level=2, anchor='figure_' + identifier)
        paragraph = self.document.add_paragraph()
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.add_run().add_picture(str(IMAGE_DIR / (identifier + '.png')), width=Cm(self.width))
        self.text('图中平台边界、对象与调用为目标设计；箭头表达数据或控制关系，不构成现场部署、接口时限或权限验收证明。')

    def source_description(self, row):
        source = row['source']
        if row['table'].startswith('iih_cstg_'):
            source = self.tables[row['table']]['source'] + '；按实际来源路径映射。'
        elif row['status'] == '原定义冻结':
            source = self.tables[row['table']]['source'] + '；原定义见冻结基线。'
        evidence = [self.sources[identifier] for identifier in row['evidence_ids']]
        if evidence:
            paths = list(dict.fromkeys(item['family'] + '/' + item['object'] + '.' + item['name'] for item in evidence))
            source += '\n候选来源：' + '；'.join(paths[:2])
            source += '\n证据：' + ', '.join(row['evidence_ids'][:6])
            if len(evidence) > 6:
                source += f' 等{len(evidence)}项；各票种路径见来源索引。'
        else:
            source += '\n依据：字段合同/原定义；未登记直接外部字段映射，不代表已验证自动赋值。'
        return source + '\n转换/更新：' + row['rule']

    def field_rows(self, records, shared_id=None):
        rendered = []
        for row in records:
            group = self.references.get((row['table'], row['path']))
            datatype = row['type']
            if group:
                datatype = ('ARRAY<STRUCT>' if datatype.startswith('ARRAY<') else 'STRUCT') + ' / ' + group['id']
            first = row['path'] + '\n' + datatype + '\n' + row['title']
            evidence = [self.sources[identifier] for identifier in row['evidence_ids']]
            source_required = '；'.join(sorted({item['required'] for item in evidence})) if evidence else '外部源未直接声明/运行生成'
            physical = ('允许NULL' if row['physical_nullable'] else 'NOT NULL') if 'physical_nullable' in row else '建议定义；尚未建立物理约束'
            business = row['required']
            if row['status'] == '原定义冻结':
                business = '按本表粒度、适用票种和规则输入合同校验；原表可空不表示业务正常使用时可缺失。'
            properties = '\n'.join(['源声明：' + source_required, '物理：' + physical, '业务：' + business,
                                     '默认/缺失：' + row['default'], '写入：' + row['writer'], '安全：' + row['security'], '状态：' + row['status']])
            rendered.append((first, self.source_description(row), properties))
        table = self.grid(['字段 / 类型 / 含义', '来源证据 / 转换与更新', '必需条件 / 缺失 / 责任与安全'], rendered, [5.3, 11.0, 10.0], size=8.5)
        for row, word_row in zip(records, table.rows[1:]):
            key = row['table'] + '.' + row['path']
            anchor = 'field_' + sha256(key.encode('utf-8')).hexdigest()[:20]
            self.bookmark(word_row.cells[0].paragraphs[0], anchor)
            self.coverage[key] = anchor
            group = self.references.get((row['table'], row['path']))
            if group:
                self.link(word_row.cells[0].add_paragraph(), 'schema_' + group['id'], '完整子结构：附录A ' + group['id'])
        return table

    def table_section(self, name, number, archived=False):
        table = self.tables[name]
        self.heading(f"{number}  {table['title']} / {name}", 2, anchor='table_' + table['id'])
        if archived:
            self.text('仅保留原定义，不是当前业务查询或主链强制写入对象；本节不授权删除、改名或迁移。')
            detail = ('按原票据及批次关联，仅供获批历史用途。', '无本轮新增写入要求；当前业务结果完整保存在核心，不依赖本表。', '旧历史记录可继续保留；业务端不据此还原当前可用状态。')
        else:
            detail = TABLE_DETAILS[name]
        reason = table['reason']
        if name == 'iih_occupy_result':
            reason = '用户已确认占用动作需要日志；核心当前态无法还原全部历史动作。优先复用原表并保持原列语义，最小追加另行评审。'
        original = table['id'].startswith('O')
        location = ('原DDL草案地址，非本轮现场建表证明：' if original else '建议开发地址，待平台确认：') + table['physical']
        values = [
            ('定位与粒度', table['layer'] + '；' + table['grain']),
            ('定义及落位', table['status'] + '。' + location + '。逻辑层级不自动改变物理schema；生产落位需单独核准。'),
            ('输入及写入者', table['source'] + '；写入责任：' + table['writer']),
            ('独立保留理由', reason), ('关联与读取', detail[0]), ('写入、失效及异常', detail[1]),
            ('合成示例', detail[2] + '（仅说明粒度/状态，不是实际发票或验收证据。）'),
        ]
        self.grid(['设计项', '内容'], values, [3.1, 23.2])
        if name == 'iih_occupy_result':
            self.text('以下仅列原9列。申请方、动作结果、操作者及前后状态等13项追加候选在第12章独立列示；未批前不视为原表已有。', True)
        records = [row for row in self.model['rows'] if row['table'] == name and row['depth'] == 0 and row['status'] in ('原定义冻结', '新增建议')]
        self.heading('字段逐项定义', 3)
        self.field_rows(records)

    def shared_appendix(self):
        self.page(True)
        self.heading('附录A  共用集合与STRUCT子字段', anchor='appendix_a')
        self.text('共用子字段只定义一次，使用表、容器形态和完整字段前缀逐项列明。每张表的来源路径、写入规则及缺失语义仍以所属表为准；引用不意味着CSTG从DWD反向读取。')
        for group in self.groups:
            self.heading(group['id'] + '  ' + group['root']['title'], 2, anchor='schema_' + group['id'])
            self.grid(['使用表', '根字段及容器', '前缀与读取方法'], [
                (table_name, root_name + ('：ARRAY<STRUCT>' if array else '：STRUCT'), root_name + ('[].' if array else '.') + '子字段名')
                for table_name, root_name, array in group['uses']
            ], [10.5, 6.6, 9.2])
            root = group['root']
            prefix = root['name'] + ('[].' if root['type'].startswith('ARRAY<') else '.')
            records = [row for row in self.model['rows'] if row['table'] == group['table'] and row['path'].startswith(prefix)]
            self.field_rows(records, shared_id=group['id'])
            for table_name, root_name, array in group['uses']:
                use_prefix = root_name + ('[].' if array else '.')
                for row in self.model['rows']:
                    if row['table'] == table_name and row['path'].startswith(use_prefix):
                        canonical = group['table'] + '.' + prefix + row['path'][len(use_prefix):]
                        self.coverage[row['table'] + '.' + row['path']] = self.coverage[canonical]


def build_document():
    model = check_inputs()
    assert set(TABLE_DETAILS) == {table['name'] for table in model['active']}
    book = FullDocument(model)
    book.text('ECOLAB  /  发票池数据端', True)
    book.document.add_heading('整体架构与\n分层表字段详细设计', 0)
    book.text('V1.0  |  设计评审稿  |  上北智信', True)
    book.text('对外提供一个完整的当前发票业务实体，对内按安全接入、来源标准化、统一事实、核心发布及必要的配置/运行职责组织。本文将既定架构、逐表职责、完整目标字段、状态合同和实施条件集中说明。')
    book.grid(['范围', '本版口径'], [
        ('当前对象', '20项规划对象：13项沿用原定义，7项新增候选；另外2项仅保留历史定义。不是20张已建表。'),
        ('目标字段', '核心73个顶层、52个子路径；全部新候选表171个顶层、302个跨表子路径。原15表199列保留，19项追加提案独立评审。'),
        ('配套材料', fields.XLSX_PATH.name + '：12页签；1141条来源字段描述、3007条候选血缘可筛选；原工作簿及人工评审栏不覆盖。'),
        ('本轮边界', '只交付设计文档及图表，不生成DDL、不迁移schema、不调用生产接口、不宣称Databricks现场验收完成。'),
    ], [3.1, 14.5])
    book.text('事实来源与意见状态：采用字段设计V1.0及后续已确认的B/C错峰、占用留痕、T&E身份核对决议。字段、路径、安全策略和追加列中未决事项仍需批准，文档生成不改变其状态。')
    book.page()
    book.heading('目录', anchor='contents')
    paragraph = book.document.add_paragraph()
    field = OxmlElement('w:fldSimple')
    field.set(qn('w:instr'), 'TOC \\o "1-2" \\h \\z \\u')
    paragraph._p.append(field)
    book.text('使用说明：第4至8章按层查表和根字段，附录A给出所有共用子结构，附录B保留两项非主链历史表原字段。第12章独立列出19项未批准追加字段。')
    book.chapter(1, '设计范围、基线与实施边界')
    book.text('本期处理乐企、历史Excel与T&E三个现有来源，直采和间采保留来源与消费双角色，不提前创建空表。数据端负责受控接入、标准化、整合、验真、适用税检、核心发布、共享占用及对账；业务端负责预查、筛选和后续业务流程。')
    book.text('平台采用Azure Databricks中国区与Unity Catalog。开发/生产catalog分别为cdp_dev、cdp_prod，企业使用stg/cstg/dwd/dws分层。本次原15表仍按原草案stg地址列示，逻辑上归为DWD/REF/OPS不构成迁移授权。')
    book.text('原定义冻结与新增建议分开：原15表199列的名称、类型、可空声明和含义保持；占用日志13列、采集台账3列、文件登记3列为最小缺口候选，批准后才进入DDL。')
    book.grid(['检查口径', '解释'], [
        ('来源必填', '来源接口/字典声明，按票种与真实路径适用；同名字段在不同段可以声明不同。'),
        ('物理可空', '原DDL的NULL/NOT NULL声明。本版新类型及精度是建议，不表示约束已创建。'),
        ('业务必需', '正常标准化、发布、查验或本轨道占用所需的条件；可空不等于可缺失后仍放行。'),
        ('证据等级', '客户材料/原定义、已确认逻辑决议、设计候选、待确认输入、现场验收是不同层级，不互相替代。'),
    ], [3.1, 14.5])
    book.chapter(2, '整体架构与数据流')
    book.text('主链为STG两张安全承接表、CSTG三张来源整票表、DWD三张统一事实表，以及一个DWS核心。核心完整保留业务所需票面、实际明细/要素、官方状态、验真、分轨税检分项和原因、完成依据与当前占用。')
    book.text('A/D/F只负责各自接入与安全交接，所有来源经共享B整合；B按固定本批范围处理，不等待五来源全部到齐，不重扫全池。只有B可创建或归并核心，C只能更新已有行的占用。')
    book.text('业务端直接读取核心或仅读核心的授权视图。查到候选后调用C，查无则直接调用F，F经STG和B回到核心后业务端重查。F不经过C统一受理，也不自动占用。')
    book.figure('overview', '图1  总体架构与平台边界')
    book.figure('merge', '图2  分层合并与一票一行')
    book.chapter(3, '来源与接入合同')
    book.text('乐企增量按归集/上传入库日期gjrq请求并循环核对总包数，sjl仅在内存解码过滤。单张定向接口按票种条件提供号码、必要代码、日期、金额及校验码；官方状态查询与业务占用分开。')
    book.text('历史Excel保留受控Entity/期间声明和实际Sheet/行定位，先识别票头、明细、要素、合计和说明。历史过滤轴可能是开票日期，增量是归集日期，不能仅以相邻日期断言覆盖无缝。')
    book.text('T&E读取已有五张源表中的允许列及必要关联，不复制五表。源invoice_unique_key质量不足以直接充当业务主键；费用行不当发票商品明细，源审批/付款不等于核心占用。税率三表关系及量纲尚待P-14。')
    for chapter_number, layer, title in [(4, 'STG', 'STG安全接入层'), (5, 'CSTG', 'CSTG来源标准化层'),
                                        (6, 'DWD', 'DWD统一事实层'), (7, 'DWS/核心', 'DWS当前业务核心')]:
        book.chapter(chapter_number, title, True)
        names = [table['name'] for table in model['active'] if table['layer'] == layer]
        book.text('以下逐表给出定位、粒度、关联、写入及异常语义和全部根字段。ARRAY/STRUCT的全部子字段在附录A引用处展开；未取得、无记录与不适用不得混为同一空值。')
        for index, name in enumerate(names, 1):
            book.table_section(name, f'{chapter_number}.{index}')
    book.chapter(8, '参考配置、运行控制、请求与历史', True)
    remaining = [table for table in model['active'] if table['layer'] not in fields.MAIN_LAYERS]
    book.text('这些对象服务配置、受理、对账或历史追溯，不形成第二份当前业务状态。当前占用和检查结论仍只从核心获取。')
    for index, table in enumerate(remaining, 1):
        book.table_section(table['name'], f'8.{index}')
    book.chapter(9, 'Workflow职责与统一错峰编排')
    book.grid(['作业', '职责与交接', '边界'], [(code, purpose + '；' + trigger, boundary) for code, purpose, trigger, boundary in fields.WORKFLOWS], [2.2, 8.0, 7.4])
    book.text('D-15是当前设计前提：B实际结束后运行C，所有日批、T&E触发、F交接、人工补跑与重试都服从同一编排。仅两个Job各设并发1或不同cron时间不足以实现这一合同。异常冲突重读/限次重试是兜底，不以常态并发作为容量设计前提。')
    book.figure('schedule', '图3  B/C统一错峰时序')
    book.figure('consumer', '图4  业务预查、占用与定向查询')
    book.chapter(10, '合并、状态与身份纠正')
    book.text('同票识别沿既有代码/号码/购方及票种口径核准，来源UUID、批次和业务单据不能代替票据身份。缺关键字段或关键归属冲突先待核，不能随机补键或任意去重。明细/要素/规则各自按票聚合，最终一对一组装。')
    book.grid(['合同', '执行要求', '边界'], [(code + ' ' + title, rule, boundary) for code, title, rule, boundary in fields.FIELD_CONTRACTS[1:10]], [3.1, 7.5, 7.0])
    book.text('已发布身份纠正先阻断受影响票正常使用，核准同票证据、有效来源和当前占用，再在错峰窗口授权归并。两条记录存在不同有效所有者时待人工处置，不自动迁移。previous_inv_key/resolution_ref保留纠正关联，旧源重跑不能重建第二张正常票；纯身份修正审计载体仍需批准，不冒充占用动作。')
    book.figure('audit', '图5  占用留痕与失败恢复')
    book.chapter(11, '安全、异常、对账与验收')
    book.text('首次持久化前执行经批准的递归允许清单。禁止值不得出现在STG、核心、日志、临时文件、缓存或Job参数；医疗、商业信息及未知嵌套路径须单独评审。设计阶段的安全分类正则不是生产过滤器，旧字段存在也不等于授权填原值。')
    book.text('验收应分别证明来源范围完整、身份可用、明细及要素不乘积、核心唯一、检查绑定当前依据、错峰覆盖所有入口、部分占用正确以及已占未返可恢复。本轮本地文档检查不是这些现场验收的替代。')
    book.grid(['场景', '验收目标'], [(code + ' ' + title, expected) for code, title, expected in fields.FIELD_ACCEPTANCE], [4.3, 13.3])
    book.chapter(12, '待确认事项与最小变更', True)
    book.grid(['编号 / 事项', '待确认内容', '责任方 / 未决影响'], [(code + ' ' + title, question, owner + '；' + impact)
               for code, title, question, owner, impact in fields.FIELD_OPEN_ITEMS], [4.0, 13.0, 9.3])
    book.heading('12.1  19项追加字段提案', 2, anchor='changes')
    book.text('仅作为缺口与字段建议，未修改原DDL，未将提案计入原199列。平台已有经验证的台账能力可以承接时优先复用，不为完善图示重复建表。')
    proposals = [row for row in model['rows'] if row['status'] == '新增列提案，未改原DDL']
    for table_name in dict.fromkeys(row['table'] for row in proposals):
        book.heading(table_name + ' / 待批追加', 3)
        book.field_rows([row for row in proposals if row['table'] == table_name])
    book.heading('12.2  工作簿评审记录', 2)
    if model['reviews']:
        book.grid(['表 / 字段', '记录状态', '评审意见原文'], [(row['table'] + '.' + row['field'], row['status'], row['note']) for row in model['reviews']], [9.0, 4.0, 13.3])
    else:
        book.text('生成前核对配套Excel的07-最小变更提案页：审批仍为待确认，评审意见栏尚未填写。本版不自动批准任何追加项。')
    book.shared_appendix()
    book.page(True)
    book.heading('附录B  仅保留定义的历史对象', anchor='appendix_b')
    for index, table in enumerate([table for table in model['tables'] if table['historical_only']], 1):
        book.table_section(table['name'], f'B.{index}', archived=True)
    book.page()
    book.heading('附录C  来源、血缘与交付索引', anchor='appendix_c')
    book.text('每个字段的S编号可在配套Excel的06-来源字段映射、11-完整字段血缘页定位；包括真实来源文件/Sheet/字段或协议段。一个名字匹配多段时保留多个候选，不将同名字段当成已确认的一一映射。本文包含全部目标字段定义及共用子结构，Excel保留1141条来源描述和3007条候选血缘的全量筛选明细。')
    book.grid(['材料', '用途'], [(fields.XLSX_PATH.name, '字段主清单、来源、候选血缘、待确认安全项与人工评审栏；本次原文件不覆盖。'),
               (DRAWIO_PATH.name, '本版5页可编辑架构、合并、错峰、业务调用和审计恢复图。'),
               (DOCX_PATH.name, '本完整设计主文档，含目录和字段/结构内部跳转。'),
               ('Microsoft Learn / tables/constraints、delta/merge', 'Delta主键/唯一声明不强制去重；MERGE前需核自身输入唯一，不能靠MERGE清理目标历史重复。')], [8.0, 9.6])
    expected = {row['table'] + '.' + row['path'] for row in model['rows']}
    assert set(book.coverage) == expected, sorted(expected - set(book.coverage))
    book.document.save(DOCX_PATH)
    manifest = dict(status='generated_pending_native_layout', protected_inputs=protected_inputs(),
                    field_coverage=book.coverage, shared_structures=[dict(id=group['id'], uses=group['uses']) for group in book.groups],
                    stats=dict(active_tables=len(model['active']), target_paths=len(expected), core_roots=73, core_children=52,
                               frozen_fields=199, proposed_columns=19, source_descriptions=len(model['mappings']), lineage=len(model['links'])),
                    diagrams={identifier: digest(IMAGE_DIR / (identifier + '.png')) for identifier, _ in GRAPH_BUILDERS},
                    docx_sha256=digest(DOCX_PATH))
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print('DOCUMENT GENERATED', len(book.document.tables), 'tables;', len(expected), 'target paths', flush=True)


def validate_document():
    manifest = json.loads(MANIFEST_PATH.read_text(encoding='utf-8'))
    document = Document(DOCX_PATH)
    names = {element.get(qn('w:name')) for element in document.element.iter(qn('w:bookmarkStart'))}
    assert set(manifest['field_coverage'].values()) <= names
    assert all(f'chapter_{number}' in names for number in range(1, 13))
    assert {'appendix_a', 'appendix_b', 'appendix_c'} <= names
    for element in document.element.iter(qn('w:hyperlink')):
        anchor = element.get(qn('w:anchor'))
        if anchor:
            assert anchor in names, anchor
    model = load_model()
    assert set(manifest['field_coverage']) == {row['table'] + '.' + row['path'] for row in model['rows']}
    assert len(document.inline_shapes) == 5
    for table in model['tables']:
        assert 'table_' + table['id'] in names, table['name']
    assert manifest['protected_inputs'] == protected_inputs(), 'Protected source or old artifact changed'
    print('DOCUMENT COVERAGE CHECK OK', json.dumps(manifest['stats'], ensure_ascii=False), flush=True)


def build_diagrams():
    document = ET.Element('mxfile', host='app.diagrams.net', version='24.7.17')
    for _, builder in GRAPH_BUILDERS:
        builder(document)
    validate_diagrams(document)
    ET.indent(document, space='  ')
    ET.ElementTree(document).write(DRAWIO_PATH, encoding='utf-8', xml_declaration=True)
    return document


def validate_diagrams(document):
    assert [page.get('id') for page in document.findall('diagram')] == [identifier for identifier, _ in GRAPH_BUILDERS]
    valid_refs = {table['name'] for table in fields.field_table_plan()}
    for page in document.findall('diagram'):
        model = page.find('mxGraphModel')
        width, height = float(model.get('pageWidth')), float(model.get('pageHeight'))
        cells = model.findall('root/mxCell')
        lookup = {cell.get('id'): cell for cell in cells}
        assert len(lookup) == len(cells)
        bounds = {'1': (0, 0, width, height)}
        for cell in cells:
            if cell.get('vertex') == '1':
                geometry = cell.find('mxGeometry')
                left, top, cell_width, cell_height = [float(geometry.get(key, '0')) for key in ['x', 'y', 'width', 'height']]
                parent_left, parent_top, parent_width, parent_height = bounds[cell.get('parent')]
                assert min(left, top, cell_width, cell_height) >= 0
                assert left + cell_width <= parent_width + 1 and top + cell_height <= parent_height + 1, (page.get('id'), cell.get('id'))
                bounds[cell.get('id')] = (parent_left + left, parent_top + top, cell_width, cell_height)
                assert set(filter(None, cell.get('refs', '').split(','))) <= valid_refs
            if cell.get('edge') == '1':
                assert cell.get('source') in lookup and cell.get('target') in lookup
    return len(document.findall('diagram'))


def render_diagrams(document, selected=None):
    assert VIEWER.is_file() and CHROME.is_file()
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    xml = ET.tostring(document, encoding='unicode')
    for page_index, diagram in enumerate(document.findall('diagram')):
        identifier = diagram.get('id')
        if selected and identifier != selected:
            continue
        model = diagram.find('mxGraphModel')
        width, height = int(model.get('pageWidth')), int(model.get('pageHeight'))
        settings = dict(xml=xml, page=page_index, border=0, nav=False, toolbar=None, resize=False, zoom=1)
        page_html = '<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;background:#fff;overflow:hidden">' \
                    '<div class="mxgraph" data-mxgraph="' + html.escape(json.dumps(settings, ensure_ascii=False), quote=True) + '"></div>' \
                    '<script src="' + VIEWER.as_uri() + '"></script></body></html>'
        output = IMAGE_DIR / (identifier + '.png')
        with tempfile.TemporaryDirectory(prefix='invoice-full-graph-') as directory:
            work = Path(directory)
            page_path = work / 'diagram.html'
            page_path.write_text(page_html, encoding='utf-8')
            result = subprocess.run([str(CHROME), '--headless=new', '--disable-gpu', '--hide-scrollbars',
                                     '--force-device-scale-factor=2', f'--user-data-dir={work / "profile"}',
                                     f'--window-size={width},{height}', '--virtual-time-budget=10000',
                                     f'--screenshot={output}', '--dump-dom', page_path.as_uri()],
                                    capture_output=True, encoding='utf-8', check=True, timeout=120)
            dom = html_parser.fromstring(result.stdout)
            graphics = dom.xpath('//*[local-name()="svg"]')
            assert graphics, identifier
            graphic_text = ' '.join(' '.join(graphic.itertext()) for graphic in graphics)
            assert diagram.get('name') in graphic_text, identifier
            visible_refs = {reference for cell in diagram.findall('.//mxCell') for reference in cell.get('refs', '').split(',') if reference}
            labels = ' '.join(html.unescape(cell.get('value', '')) for cell in diagram.findall('.//mxCell'))
            for reference in visible_refs:
                if reference in labels:
                    assert reference in graphic_text, (identifier, reference)
        with Image.open(output) as image:
            assert image.size == (width * 2, height * 2)
            colors = image.convert('RGB').resize((300, 180)).getcolors(54000)
            assert colors and len(colors) > 30, (identifier, 'blank')
        print('RENDERED', identifier, output.stat().st_size, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-inputs', action='store_true')
    parser.add_argument('--build-diagrams', action='store_true')
    parser.add_argument('--render-diagrams', action='store_true')
    parser.add_argument('--page-id')
    parser.add_argument('--build-document', action='store_true')
    parser.add_argument('--validate-document', action='store_true')
    args = parser.parse_args()
    before = protected_inputs()
    if args.check_inputs:
        check_inputs()
    if args.build_diagrams:
        document = build_diagrams()
        print('DIAGRAM MODEL CHECK OK', validate_diagrams(document))
    if args.render_diagrams:
        document = ET.parse(DRAWIO_PATH).getroot()
        render_diagrams(document, args.page_id)
    if args.build_document:
        build_document()
    if args.validate_document:
        validate_document()
    assert before == protected_inputs(), 'Existing inputs or deliverables changed'


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()