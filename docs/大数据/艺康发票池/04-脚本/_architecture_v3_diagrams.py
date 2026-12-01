"""生成可编辑的 V3 总览及分解图，并在本机渲染。"""
import argparse
from functools import lru_cache
import html
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from lxml import html as html_parser
from PIL import Image, ImageFont

from _architecture_v3_model import (
    BY_ID, CONTROL, DRAWIO_PATH, IMAGE_DIR, JOBS, OBJECTS, OUTPUT,
    OVERVIEW_PATH, PRESERVED, PROPOSED, validate_model,
)


VIEWER = OUTPUT.parents[1] / '康明斯数据中台部署方案' / 'viewer-static.min.js'
CHROME = Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
INK = '#203B3A'
GREEN = '#167C70'
BLUE = '#356C9A'
AMBER = '#AD6D22'
MUTED = '#617271'
PAGE_IDS = ['overview', 'ingest', 'cstg-dwd', 'dws', 'jobs', 'occupancy', 'backfill', 'reference', 'control']
PAGE_TITLES = [
    '整体架构与运行闭环', '接入边界：三类来源与两类安全记录',
    'CSTG 与 DWD：保留来源、再做同票整合', 'DWS：当前综合信息与请求结果',
    'Workflow 编排与写入责任', '共享查询并占用：一次调用内完成',
    '缺票定向回查：复用主链并入池', '参考数据：口径、轨道与规则依据',
    '运行控制：就绪、提交与恢复',
]


@lru_cache(maxsize=64)
def label_font(size):
    return ImageFont.truetype('C:/Windows/Fonts/msyh.ttc', size)


def wrapped_lines(value, size, width):
    font = label_font(size)
    count = 0
    for paragraph in value.split('\n'):
        line = ''
        count += 1
        for character in paragraph:
            if line and font.getlength(line + character) > width:
                count += 1
                line = character
            else:
                line += character
    return count


class Diagram:
    def __init__(self, document, identifier, title, subtitle, width=1920, height=1080):
        self.width, self.height = width, height
        self.diagram = ET.SubElement(document, 'diagram', id=identifier, name=title)
        model = ET.SubElement(self.diagram, 'mxGraphModel', dx=str(width), dy=str(height), grid='1',
                              gridSize='10', page='1', pageScale='1', pageWidth=str(width),
                              pageHeight=str(height), math='0', shadow='0')
        self.root = ET.SubElement(model, 'root')
        ET.SubElement(self.root, 'mxCell', id='0')
        ET.SubElement(self.root, 'mxCell', id='1', parent='0')
        self.bounds = {'1': (0, 0, width, height)}
        self.ids = {'0', '1'}
        self.node('background', '', (0, 0, width, height), fill='#FFFFFF', border='none', role='background')
        self.label('brand', 'ECOLAB  /  发票池数据端  /  V3.0 架构评审', (50, 22, width - 100, 30), 19, MUTED)
        self.label('title', title, (50, 68, width - 100, 65), 47 if width == 1920 else 56, INK, True)
        self.label('subtitle', subtitle, (50, 144, width - 100, 48), 23 if width == 1920 else 26, MUTED)
        self.label('footer', '实线：数据流    蓝色虚线：作业调用 / 就绪控制    橙色：缺票回流    虚框：新增建议    原表定义与已确认地址保持',
                   (50, height - 48, width - 100, 32), 17 if width == 1920 else 21, MUTED)

    def node(self, identifier, value, bounds, parent='1', fill='#FFFFFF', border='#CBD9D6',
             dashed=False, role='node', style='', **attributes):
        assert identifier not in self.ids, identifier
        self.ids.add(identifier)
        left, top, width, height = bounds
        parent_left, parent_top, _, _ = self.bounds[parent]
        self.bounds[identifier] = (parent_left + left, parent_top + top, width, height)
        cell = ET.SubElement(self.root, 'mxCell', id=identifier, value=value, vertex='1', parent=parent,
                             role=role, style=f'rounded=0;html=1;whiteSpace=wrap;shadow=0;fontFamily=Microsoft YaHei;'
                             f'fillColor={fill};strokeColor={border};strokeWidth=2;dashed={int(dashed)};'
                             'align=left;verticalAlign=top;spacing=0;' + style, **attributes)
        ET.SubElement(cell, 'mxGeometry', x=str(left), y=str(top), width=str(width), height=str(height), attrib={'as': 'geometry'})
        return identifier

    def label(self, identifier, text, bounds, size=25, shade=INK, bold=False, parent='1'):
        return self.node(identifier, html.escape(text).replace('\n', '<br>'), bounds, parent=parent,
                         fill='none', border='none', role='label',
                         style=f'text;fontSize={size};fontColor={shade};fontStyle={int(bold)};verticalAlign=middle;')

    def group(self, identifier, title, bounds, parent='1', fill='#F7FAF9', border='#CBD9D6', dashed=False, size=27):
        return self.node(identifier, html.escape(title), bounds, parent=parent, fill=fill, border=border,
                         dashed=dashed, role='group', style=f'swimlane;startSize=52;horizontal=1;collapsible=0;'
                         f'container=1;fontSize={size};fontStyle=1;fontColor={INK};spacingLeft=16;verticalAlign=middle;')

    def box(self, identifier, title, body, bounds, parent='1', fill='#FFFFFF', border='#CBD9D6',
            dashed=False, size=23, title_size=27, refs=()):
        width, height = bounds[2:]
        padding, gap = (6, 5) if height < 130 else (12, 8)
        while True:
            required = (wrapped_lines(title, title_size, width - 36) * title_size
                        + wrapped_lines(body, size, width - 36) * size) * 1.25 + padding * 2 + gap
            if required <= height - 3:
                break
            assert size > 16, (identifier, 'text too dense', required, height)
            size -= 1
            title_size = max(19, title_size - 1)
        content = f'<div style="padding:{padding}px 16px;line-height:1.25;color:{INK}">' \
                  f'<div style="font-size:{title_size}px;font-weight:bold">{html.escape(title)}</div>' \
                  f'<div style="font-size:{size}px;margin-top:{gap}px;color:{MUTED}">' \
                  + html.escape(body).replace('\n', '<br>') + '</div></div>'
        return self.node(identifier, content, bounds, parent=parent, fill=fill, border=border,
                         dashed=dashed, refs=','.join(refs))

    def object(self, identifier, bounds, parent='1', compact=False):
        row = BY_ID[identifier]
        name = row['name'] or 'iih_ 命名约定 / 新增名称待确认'
        body = name + '\n' + row['grain']
        if not compact:
            body += '\n' + row['purpose'] + '\n写入：' + row['writer']
        return self.box(identifier, identifier + '  ' + row['title'], body, bounds, parent,
                        fill='#FFFFFF' if row['status'] == PRESERVED else '#FFFCF5',
                        border=GREEN if row['status'] == PRESERVED else AMBER,
                        dashed=row['status'] != PRESERVED, size=20 if compact else 23,
                        title_size=24 if compact else 28, refs=(identifier,))

    def edge(self, source, target, label='', kind='data', points=(), exit_point=(1, .5), entry_point=(0, .5)):
        assert source in self.ids and target in self.ids, (source, target)
        identifier = 'edge-' + str(len(self.ids))
        self.ids.add(identifier)
        shade = {'data': GREEN, 'control': BLUE, 'backfill': AMBER}[kind]
        edge = ET.SubElement(self.root, 'mxCell', id=identifier, value=html.escape(label), edge='1', parent='1',
                             source=source, target=target, flow_kind=kind,
                             style='edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;endFill=1;'
                             f'strokeColor={shade};strokeWidth=2.5;dashed={int(kind == "control")};'
                             f'fontFamily=Microsoft YaHei;fontSize=20;fontColor={shade};labelBackgroundColor=#FFFFFF;'
                             f'exitX={exit_point[0]};exitY={exit_point[1]};entryX={entry_point[0]};entryY={entry_point[1]};')
        geometry = ET.SubElement(edge, 'mxGeometry', relative='1', attrib={'as': 'geometry'})
        if points:
            vertices = ET.SubElement(geometry, 'Array', attrib={'as': 'points'})
            for left, top in points:
                ET.SubElement(vertices, 'mxPoint', x=str(left), y=str(top))


def overview(document):
    page = Diagram(document, PAGE_IDS[0], PAGE_TITLES[0],
                   '三类来源安全接入，CSTG 实际落表；三端共用同一个排队作业，缺票回查复用主链。', 3000, 1800)
    page.label('source-heading', '外部来源', (55, 255, 300, 45), 32, INK, True)
    page.box('leqi-source', '乐企增量接口', 'getIncreInvDownApply\n14税号 × 19票类\nT+1 / 按总包数取包', (55, 520, 285, 170), border=GREEN)
    page.box('excel-source', '历史 Excel', '客户先清除禁止值\n初始化 / 补录 / 修订\n按 sheet 角色识别', (55, 770, 285, 170), border=GREEN)
    page.box('safety', '首次持久化前', '解析、递归过滤、校验\n不保存未过滤原包\n日志只留安全元数据', (55, 1005, 285, 160), fill='#F2F6F5', size=21, title_size=25)
    page.box('single-api', '乐企单张查验', 'checkInputInvoice\n响应 cyjgxx\n输入契约待确认 P-13', (55, 1245, 285, 170), border=AMBER)
    platform = page.group('databricks', 'Azure Databricks  /  Unity Catalog  /  发票池与三端业务任务位于同一平台',
                          (400, 225, 2560, 1375), fill='#FFFFFF', border='#93AFAB', size=31)
    page.box('te-source', 'T&E 现有源表：白名单直读', '票面与业务状态分用途读取；不另建搬运 Job',
             (520, 62, 600, 95), platform, fill='#EEF5FA', border='#BCD0DF', size=21, title_size=25)
    page.label('te-trigger', '源同步就绪后处理；T&E 更新不依赖乐企当日有票', (1160, 76, 950, 55), 23, BLUE, parent=platform)
    stg = page.group('stg', 'STG  /  安全来源', (40, 215, 420, 600), platform)
    job_a = page.group('job-a', 'WF-A  乐企定时采集', (15, 65, 390, 220), stg, border=BLUE, dashed=True, size=24)
    page.object('N01', (12, 65, 366, 140), job_a, compact=True)
    job_d = page.group('job-d', 'WF-D  Excel 按需导入', (15, 315, 390, 220), stg, border=BLUE, dashed=True, size=24)
    page.object('N02', (12, 65, 366, 140), job_d, compact=True)
    page.label('stg-note', '2 张新增建议；保存实际安全载荷', (20, 550, 380, 35), 20, MUTED, parent=stg)
    job_b = page.group('job-b', 'WF-B  标准化 → 同票整合 → 合规检查 → 发布',
                       (500, 165, 1025, 680), platform, fill='#F8FBFA', border=BLUE, dashed=True, size=27)
    cstg = page.group('cstg', 'CSTG  /  持久化标准化', (20, 65, 520, 555), job_b)
    page.box('cstg-leqi', '乐企标准化 · 3 张', 'N03 票头 / N04 实际明细 / N05 业务要素\n统一字段、类型和票种，保留来源', (15, 65, 490, 125), cstg,
             dashed=True, border=AMBER, size=21, title_size=25, refs=('N03', 'N04', 'N05'))
    page.box('cstg-excel', 'Excel 标准化 · 3 张', 'N06 票头 / N07 实际明细 / N08 业务要素\n按真实模板关联，不以组号或行号硬拼', (15, 210, 490, 125), cstg,
             dashed=True, border=AMBER, size=21, title_size=25, refs=('N06', 'N07', 'N08'))
    page.box('cstg-te', 'T&E 标准化 · 1 张', 'N09 发票标准化宽表\n费用行不是发票商品明细，不补造行', (15, 355, 490, 125), cstg,
             dashed=True, border=AMBER, size=21, title_size=25, refs=('N09',))
    page.label('cstg-note', '7 张候选实体表；不是临时视图替代落表', (18, 500, 484, 35), 21, MUTED, parent=cstg)
    dwd = page.group('dwd', 'DWD  /  统一票面', (595, 65, 410, 555), job_b)
    for position, identifier in enumerate(['O01', 'O02', 'O03']):
        page.object(identifier, (15, 65 + 135 * position, 380, 120), dwd, compact=True)
    page.label('dwd-note', '原 3 表共用，不按来源复制\n头 / 明细 / 扩展完整核对后消费', (20, 480, 370, 62), 20, MUTED, parent=dwd)
    dws = page.group('dws', 'DWS  /  综合信息与请求结果', (1560, 230, 560, 555), platform)
    page.box('current', 'N10  当前发票综合信息', '票面摘要 + 官方状态 + 分轨检查 + 当前占用\n查询投影，不替代权威占用控制', (15, 65, 530, 125), dws,
             dashed=True, border=AMBER, size=22, title_size=26, refs=('N10',))
    page.box('request-result', 'N11  请求综合结果', 'WF-C 写入：调用方 / 批次 / 单据 / 请求项\n分项结论 + 本次占用动作 + 完成状态', (15, 210, 530, 125), dws,
             dashed=True, border=AMBER, size=22, title_size=26, refs=('N11',))
    page.box('dws-support', '原表与状态支撑', 'O05 iih_occupy_request   O06 iih_occupy_result\nO07 iih_tax_check_hit   O08 iih_check_log\nN12 权威占用及变更   N13 税检运行完成', (15, 355, 530, 175), dws,
             size=20, title_size=24, refs=('O05', 'O06', 'O07', 'O08', 'N12', 'N13'))
    page.label('b-completion', '同版票面与检查就绪后发布；不覆盖已有占用', (25, 635, 975, 30), 22, BLUE, parent=job_b)
    consumers = page.group('consumers', '三端业务 Job', (2190, 215, 330, 1060), platform, fill='#F5F8FC', border='#B9CCDF')
    for index, name in enumerate(['T&E', '直采', '间采']):
        page.box('caller-' + str(index), name + ' Job', '自身处理\n调用同一个共享 WF-C', (16, 75 + index * 195, 298, 155), consumers,
                 fill='#FFFFFF', border=BLUE, size=23, title_size=28)
    page.box('upstream-next', '各端后续 Task', '按本批次 / 请求项读结果\n与自身处理输出合并\n发票池不写回上游', (16, 780, 298, 205), consumers,
             fill='#FFFFFF', border=GREEN, size=23, title_size=27)
    shared = page.group('job-c', 'WF-C  共享查询并占用  /  同一个 Job：并发上限 1 + 显式启用排队',
                        (40, 935, 2080, 335), platform, fill='#F5F9FD', border=BLUE, dashed=True, size=28)
    steps = [
        ('accept', '受理与幂等', '来源 / 单据 / 批次\n请求准备好才消费'),
        ('duplicate', '业务查重', '当前权威占用\n同单据重试不重分配'),
        ('verify', '缺票 / 验真', '有效结论可复用\n缺项进入定向回查'),
        ('compliance', '核验合规结果', '票面 / 规则 / 轨道\n缺失或失效安排补检'),
        ('eligible', '按规则判可用', '禁止 / 提示 / 未完成\n可用门槛待业务确认'),
        ('claim', '提交占用', '写入所属系统与单据\n提交成功才返回取得'),
        ('publish', '发布本批结果', '逐票覆盖核对\n状态与动作分开表达'),
    ]
    for index, (identifier, title, body) in enumerate(steps):
        page.box(identifier, title, body, (25 + index * 292, 80, 265, 150), shared,
                 border=BLUE, size=21, title_size=25)
        if index:
            page.edge(steps[index - 1][0], identifier, kind='control')
    page.label('shared-note', '可用不等于仅未占用；必要检查未完成不默认通过。释放、部分成功与失败补偿仍需业务及技术契约。',
               (28, 256, 2010, 46), 22, MUTED, parent=shared)
    page.edge('leqi-source', 'N01', points=((375, 605), (375, 640)))
    page.edge('excel-source', 'N02', points=((365, 855), (365, 890)))
    page.edge('N01', 'cstg-leqi')
    page.edge('N02', 'cstg-excel')
    page.edge('te-source', 'cstg-te', points=((880, 335), (880, 872)), exit_point=(0, .5), entry_point=(0, .5))
    page.edge('cstg', 'dwd')
    page.edge('dwd', 'dws')
    for index in range(3):
        page.edge('caller-' + str(index), 'job-c', kind='control', points=((2550 + index * 8, 592 + index * 195), (2550 + index * 8, 1192 + index * 24)),
                  exit_point=(0, .5), entry_point=(1, .1 + .07 * index))
    page.edge('request-result', 'upstream-next', '授权读取', points=((2540, 725), (2540, 1320)))
    page.edge('publish', 'request-result', points=((2530, 1315), (2530, 752)), exit_point=(1, .5), entry_point=(1, .7))
    page.edge('verify', 'single-api', '缺票定向查询', kind='backfill', points=((1169, 1540), (355, 1540), (355, 1330)),
              exit_point=(.5, 1), entry_point=(1, .5))
    page.edge('single-api', 'N01', '安全票面回流', kind='backfill', points=((380, 1280), (380, 640)),
              exit_point=(1, .2), entry_point=(0, .5))
    page.edge('verify', 'job-b', '就绪安全批次 → 定向 WF-B', kind='control', points=((1169, 1120), (1300, 1120)),
              exit_point=(.5, 0), entry_point=(.25, 1))
    page.edge('job-b', 'compliance', '读已完成批次；不循环等待', kind='control', points=((2030, 1100), (1461, 1100)),
              exit_point=(.69, 1), entry_point=(.5, 0))
    page.box('reference-strip', 'REF  /  原 5 张参考表',
             'iih_ref_org · iih_ref_fplx · iih_ref_tax_rule · iih_ref_result_code · iih_ref_tax_rate\n14 项规则按采购 / T&E 分轨；参考版本与适用条件须明确',
             (50, 1640, 1390, 112), fill='#F4F8F6', size=20, title_size=24,
             refs=('O09', 'O10', 'O11', 'O12', 'O13'))
    page.box('control-strip', 'OPS / 状态历史 / WF-E  对账与补偿',
             'O14 采集台账 · O15 文件登记 · C01水位 / C02请求 / C03发布（优先复用）\nO04 官方状态历史原定义保留；WF-E 核对缺口，重走受控入口',
             (1480, 1640, 1480, 112), fill='#F5F7FA', size=20, title_size=24,
             refs=('O14', 'O15', 'C01', 'C02', 'C03', 'O04'))
    return page


def ingest(document):
    page = Diagram(document, 'ingest', PAGE_TITLES[1], '接入只负责完整、安全、可追溯；T&E 直接读取现有表，不再复制一套 STG。')
    columns = [(50, 'leqi-in', '乐企', 'WF-A / T+1', 'getIncreInvDownApply\nsjl / packagecount'),
               (680, 'excel-in', '历史 Excel', 'WF-D / 按需', '初始化 / 补录 / 修订\n信息汇总、基础信息、业务要素'),
               (1310, 'te-in', 'T&E 现有表', 'WF-B / 直读', 'invoice 票面\nreport / item / match 供业务关系')]
    for left, identifier, title, job, body in columns:
        page.box(identifier, title + '  ·  ' + job, body, (left, 235, 560, 150), border=GREEN)
        page.box(identifier + '-safe', '安全边界', '明确字段白名单，禁止值不进入载荷/日志\n未知结构或缺字段按策略标记/阻断', (left, 445, 560, 145), fill='#F1F6F3', size=23)
        page.edge(identifier, identifier + '-safe', exit_point=(.5, 1), entry_point=(.5, 0))
    page.object('N01', (50, 650, 560, 220))
    page.object('N02', (680, 650, 560, 220))
    page.box('te-target', '直接进入标准化', '允许列 → CSTG T&E 标准宽表 N09\n不默认复制 iih_stg_te_invoice\n附件正文和错误日志不是常规票面源', (1310, 650, 560, 220), refs=('N09',))
    for source, target in [('leqi-in-safe', 'N01'), ('excel-in-safe', 'N02'), ('te-in-safe', 'te-target')]:
        page.edge(source, target, exit_point=(.5, 1), entry_point=(.5, 0))
    page.box('ingest-control', '就绪与重跑', 'O14 采集台账  /  O15 文件登记  /  C01 来源水位：安全数据与计数核对成功后提交进度；T&E 独立变化必须能触发处理。',
             (50, 920, 1820, 100), size=21, title_size=25, refs=('O14', 'O15', 'C01'))
    return page


def cstg_dwd(document):
    page = Diagram(document, 'cstg-dwd', PAGE_TITLES[2], 'CSTG 保存标准化来源记录；DWD 保存统一票面。新增标准表名称待确认，原 iih_ 三表定义不改。')
    left = page.group('standard', 'WF-B 第一阶段 / CSTG：7 张新增建议', (50, 225, 865, 735), border=BLUE, dashed=True)
    for index, identifier in enumerate(['N03', 'N04', 'N05', 'N06', 'N07', 'N08', 'N09']):
        row = BY_ID[identifier]
        page.box(identifier, identifier + '  ' + row['title'], row['grain'] + '；' + row['update'],
                 (18, 65 + index * 91, 829, 81), left, dashed=True, border=AMBER, size=20, title_size=23, refs=(identifier,))
    right = page.group('integrated', 'WF-B 第二阶段 / DWD：原 3 表共用', (1040, 225, 830, 735), border=BLUE, dashed=True)
    for index, identifier in enumerate(['O01', 'O02', 'O03']):
        page.object(identifier, (20, 65 + index * 190, 790, 170), right)
    page.box('merge-boundary', '整合不是金额相加', '同票映射 → 内容比较 → 来源规则 → 头子核对\n发布控制另行落实，不能读到半批结果。', (20, 635, 790, 85), right, size=20, title_size=23)
    page.edge('standard', 'integrated', '按同票规则整合', points=((977, 595),), exit_point=(1, .5), entry_point=(0, .5))
    page.label('state-note', 'O04 iih_invoice_status_chain 单列保留官方状态历史；CSTG 的历史策略不直接照搬 PEMDM，旧定义与地址不动。',
               (50, 980, 1820, 44), 22, MUTED)
    return page


def dws(document):
    page = Diagram(document, 'dws', PAGE_TITLES[3], '两类主输出面向消费，原四表与新增状态能力保存依据；普通视图不再复制一套数据。')
    for index, identifier in enumerate(['N10', 'N11']):
        page.object(identifier, (50 + index * 930, 225, 890, 220))
    identifiers = ['O05', 'O06', 'O07', 'O08', 'N12', 'N13']
    for index, identifier in enumerate(identifiers):
        page.object(identifier, (50 + (index % 3) * 620, 505 + (index // 3) * 230, 580, 200), compact=True)
    page.label('dws-boundary', '当前汇总是查询投影，不作抢占依据；结果按调用方 / 批次 / 请求项授权读取。OPS 请求完成状态另计，实体总数未冻结。',
               (50, 970, 1820, 55), 23, MUTED)
    return page


def jobs(document):
    page = Diagram(document, 'jobs', PAGE_TITLES[4], '一个 Job 可含多个 Task；分层落表不要求层层增加 Job。蓝色虚线表示编排，不代表数据已提交。')
    for index, (code, title, trigger, processing, output, boundary) in enumerate(JOBS):
        top = 225 + index * 153
        parent = page.group(code, code + '  ' + title, (50, top, 1820, 137), border=BLUE, dashed=True, size=24)
        page.label(code + '-trigger', '触发：' + trigger, (20, 59, 450, 62), 21, BLUE, parent=parent)
        page.label(code + '-process', processing, (490, 58, 760, 65), 22, INK, parent=parent)
        page.label(code + '-boundary', boundary, (1290, 58, 505, 65), 20, MUTED, parent=parent)
    return page


def occupancy(document):
    page = Diagram(document, 'occupancy', PAGE_TITLES[5], '三端调用同一个共享 Job；可用后写入占用，再发布本次结果。检查门槛、释放及部分成功规则仍需确认。')
    nodes = [
        ('caller', '三端 Job 内调用', '调用身份 / 业务单据\n批次 / 票清单'),
        ('queue', '同一个 WF-C', '并发上限1 + 开启队列\n不是三份 Notebook'),
        ('request', '受理与幂等', '请求就绪与摘要一致\n同请求恢复既有受理'),
        ('duplicate', '当前业务查重', '本单据重试 ≠ 他方占用\n未知不默认可用'),
        ('check', '验真与合规依据', '校验版本及业务轨道\n缺项补查 / 补检'),
        ('gate', '按规则判断可用', '必要检查完成\n禁止 / 提示分轨处理'),
    ]
    for index, (identifier, title, body) in enumerate(nodes):
        page.box(identifier, title, body, (50 + index * 310, 255, 270, 165), border=BLUE, size=22, title_size=25)
        if index:
            page.edge(nodes[index - 1][0], identifier, kind='control')
    page.box('example', '先后执行示例', 'T&E / 单据A 请求 001、002 → 两票提交给A\n间采 / 单据B 请求 002、003 → 002不可用，003给B\n顺序以实际执行为准，不承诺严格按业务时间 FIFO', (50, 530, 920, 225), fill='#F2F7F5', size=25)
    page.box('claim', 'N12  提交权威占用', '所属系统 / 单据 / 请求依据\n只有实际提交后才返回取得占用', (1110, 560, 350, 180), border=GREEN, refs=('N12',))
    page.box('result', 'N11  发布本批结果', 'O06 当次判断 / C02 完成控制\n逐票覆盖核对，状态与动作分开', (1520, 560, 350, 180), border=GREEN, refs=('N11', 'O06', 'C02'))
    page.edge('gate', 'claim', kind='control', exit_point=(.5, 1), entry_point=(.5, 0), points=((1735, 485), (1285, 485)))
    page.edge('claim', 'result')
    page.box('rejected', '否定 / 未完成分支', '其他单据占用：保留原关系，返回安全证据。\n缺参数、查无、超时、未检查：分别表达，不伪装通过。', (50, 815, 1050, 170), fill='#FFF9EF', border='#C8A46D', size=23)
    page.box('next-task', '上游后续 Task', '按本批次 / 请求项读取结果并继续处理\n上游后续失败是否释放，按业务规则确认', (1180, 815, 690, 170), border=BLUE, size=24)
    page.edge('result', 'next-task', '读取本批结果', exit_point=(.5, 1), entry_point=(.75, 0))
    return page


def backfill(document):
    page = Diagram(document, 'backfill', PAGE_TITLES[6], '入口不同，核心一致：单张查询获得的安全票面入池；不等次日日批，不另写整合和税检。')
    entries = [
        ('daily', 'WF-A 每日增量', 'getIncreInvDownApply / sjl\n按税号、票类、归集日与包号'),
        ('single', 'WF-C 单张回查', 'checkInputInvoice / cyjgxx\nP-13：票种、日期及条件要素'),
    ]
    for index, (identifier, title, body) in enumerate(entries):
        page.box(identifier, title, body, (50, 240 + index * 260, 510, 180), border=GREEN if index == 0 else AMBER)
    page.box('safe', '统一安全来源入口', '核对请求/票据/机构归属\n解码、递归过滤、安全校验\nN01 乐企安全记录\n区分获取方式，不伪造增量包号', (680, 350, 500, 270), border=GREEN, refs=('N01',))
    page.box('processing', 'WF-B 定向批次', 'CSTG实体标准化 → DWD整合\n适用14项检查 → 数据与结果就绪\n只处理指定范围，不重扫全池', (1320, 350, 550, 270), border=BLUE)
    page.edge('daily', 'safe', points=((620, 330), (620, 430)))
    page.edge('single', 'safe', kind='backfill', points=((620, 590), (620, 540)))
    page.edge('safe', 'processing')
    page.box('resume', '回到本次 WF-C', '读就绪结果 → 按可用规则提交占用 → 返回上游\nWF-B 不得反向等待正在运行的 WF-C', (1120, 735, 750, 150), border=BLUE)
    page.edge('processing', 'resume', kind='control', exit_point=(.5, 1), entry_point=(.65, 0))
    page.box('incomplete', '异常分支必须可解释', '仅有结论 / 票面不全：安全留痕并标记不完整\n查无 / 超时 / 缺输入：分别返回待处理或否定依据\n不编造票面，不把技术成功当成可用', (50, 755, 950, 205), fill='#FFF9EF', border='#C8A46D', size=24)
    page.label('same-invoice', '次日增量再次带来同票：按业务键与内容/版本归并，不重复计票，不覆盖已提交占用。', (1120, 920, 750, 75), 23, MUTED)
    return page


def support(document, identifier, title, identifiers, subtitle):
    page = Diagram(document, identifier, title, subtitle)
    for index, object_id in enumerate(identifiers):
        page.object(object_id, (50 + (index % 3) * 620, 235 + (index // 3) * 375, 580, 325))
    if len(identifiers) == 5:
        page.box('reference-boundary', '检查与业务动作分开', '14项是规则库范围，不是每票必跑14项。\n采购与T&E分轨，规则11类型与动作需确认。\n未执行、缺参考、失败不能记为通过。', (1290, 610, 580, 325), fill='#F2F6FA', size=26)
    return page


def build_diagrams():
    validate_model()
    document = ET.Element('mxfile', host='app.diagrams.net', compressed='false', agent='invoice-v3')
    overview(document)
    ingest(document)
    cstg_dwd(document)
    dws(document)
    jobs(document)
    occupancy(document)
    backfill(document)
    support(document, 'reference', PAGE_TITLES[7], ['O09', 'O10', 'O11', 'O12', 'O13'],
            '原五张参考表名称与定义保持；规则与机构依据受控维护，不把接口码直接当业务码。')
    support(document, 'control', PAGE_TITLES[8], ['O14', 'O15', 'C01', 'C02', 'C03', 'O04'],
            '原台账与状态表保留；新增控制能力优先复用企业元数据，具体字段和历史策略另行确认。')
    return document


def validate_diagrams(document):
    assert [page.get('id') for page in document.findall('diagram')] == PAGE_IDS
    seen = set()
    for page in document.findall('diagram'):
        model = page.find('mxGraphModel')
        width, height = float(model.get('pageWidth')), float(model.get('pageHeight'))
        cells = model.findall('root/mxCell')
        lookup = {cell.get('id'): cell for cell in cells}
        assert len(lookup) == len(cells), page.get('id')
        positions = {'1': (0, 0, width, height)}
        for cell in cells:
            if cell.get('vertex') == '1':
                geometry = cell.find('mxGeometry')
                left, top, cell_width, cell_height = [float(geometry.get(key, '0')) for key in ['x', 'y', 'width', 'height']]
                parent_left, parent_top, parent_width, parent_height = positions[cell.get('parent')]
                assert min(left, top, cell_width, cell_height) >= 0, cell.get('id')
                assert left + cell_width <= parent_width + 1 and top + cell_height <= parent_height + 1, (page.get('id'), cell.get('id'), 'parent bounds')
                positions[cell.get('id')] = (parent_left + left, parent_top + top, cell_width, cell_height)
                assert parent_left + left + cell_width <= width + 1 and parent_top + top + cell_height <= height + 1
                refs = [value for value in cell.get('refs', '').split(',') if value]
                assert set(refs).issubset(BY_ID), refs
                seen.update(refs)
            if cell.get('edge') == '1':
                assert cell.get('source') in lookup and cell.get('target') in lookup
        if page.get('id') == 'overview':
            assert {'job-a', 'job-b', 'job-c', 'job-d', 'databricks', 'consumers'}.issubset(lookup)
            assert any(cell.get('flow_kind') == 'backfill' for cell in cells)
    assert seen == set(BY_ID), set(BY_ID) - seen
    return len(seen)


def render_pages(document, selected=None):
    assert VIEWER.is_file() and CHROME.is_file()
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    xml = ET.tostring(document, encoding='unicode')
    rendered = []
    for index, diagram in enumerate(document.findall('diagram')):
        identifier = diagram.get('id')
        if selected and identifier != selected:
            continue
        model = diagram.find('mxGraphModel')
        width, height = int(model.get('pageWidth')), int(model.get('pageHeight'))
        settings = dict(xml=xml, page=index, border=0, nav=False, toolbar=None, resize=False, zoom=1)
        page_html = '<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;background:#fff;overflow:hidden">' \
                    '<div class="mxgraph" data-mxgraph="' + html.escape(json.dumps(settings, ensure_ascii=False), quote=True) + '"></div>' \
                    '<script src="' + VIEWER.as_uri() + '"></script></body></html>'
        output = IMAGE_DIR / (identifier + '.png')
        with tempfile.TemporaryDirectory(prefix='invoice-v3-graph-') as directory:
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
            text = ' '.join(' '.join(graphic.itertext()) for graphic in graphics)
            assert diagram.get('name') in text, identifier
            refs = {reference for cell in diagram.findall('.//mxCell') for reference in cell.get('refs', '').split(',') if reference}
            missing = [reference for reference in refs if reference not in text and not (BY_ID[reference]['name'] and BY_ID[reference]['name'] in text)]
            assert not missing, (identifier, missing)
            assert output.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')
        with Image.open(output) as image:
            assert image.size == (width * 2, height * 2), (identifier, image.size)
            colors = image.convert('RGB').resize((300, 180)).getcolors(54000)
            assert colors is not None and len(colors) > 30, 'blank diagram'
        if identifier == 'overview':
            shutil.copyfile(output, OVERVIEW_PATH)
        rendered.append(identifier)
        print('RENDERED:', identifier, output.stat().st_size, flush=True)
    return rendered


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--render', action='store_true')
    parser.add_argument('--page-id', choices=PAGE_IDS)
    arguments = parser.parse_args()
    document = build_diagrams()
    count = validate_diagrams(document)
    ET.indent(document, space='  ')
    DRAWIO_PATH.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(document).write(DRAWIO_PATH, encoding='utf-8', xml_declaration=True)
    assert validate_diagrams(ET.parse(DRAWIO_PATH).getroot()) == count
    print('PASS:', len(PAGE_IDS), 'editable pages;', count, 'objects covered;', DRAWIO_PATH, flush=True)
    if arguments.render:
        render_pages(document, arguments.page_id)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()