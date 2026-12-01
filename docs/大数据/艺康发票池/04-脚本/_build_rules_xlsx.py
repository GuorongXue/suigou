# -*- coding: utf-8 -*-
"""生成《艺康发票池-税检规则与结果码.xlsx》——从《发票池解决方案_API版本_V2》附表A/B 转录，
作为 ref_tax_rule / ref_result_code 参考数据种子。判定要点列为我方开发口径初拟，需评审确认。"""
import sys, os
sys.stdout.reconfigure(encoding='utf-8')
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, '02-我方产出', '艺康发票池-税检规则与结果码.xlsx')

HDR_FILL = PatternFill('solid', fgColor='1F4E79')
HDR_FONT = Font(name='微软雅黑', size=10, bold=True, color='FFFFFF')
BODY_FONT = Font(name='微软雅黑', size=10)
TITLE_FONT = Font(name='微软雅黑', size=13, bold=True, color='1F4E79')
NOTE_FONT = Font(name='微软雅黑', size=9, color='808080')
FILL_WAIT = PatternFill('solid', fgColor='FFF2CC')
THIN = Border(*[Side(style='thin', color='BFBFBF')]*4)
WRAP = Alignment(wrap_text=True, vertical='top')
WRAP_C = Alignment(wrap_text=True, vertical='top', horizontal='center')

def fill_sheet(ws, title, note, headers, rows, widths, wait_rows=()):
    ws.cell(1, 1, title).font = TITLE_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    ws.cell(2, 1, note).font = NOTE_FONT
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
    hr = 4
    for c, h in enumerate(headers, 1):
        cell = ws.cell(hr, c, h)
        cell.font, cell.fill, cell.border, cell.alignment = HDR_FONT, HDR_FILL, THIN, WRAP_C
    for ri, r in enumerate(rows):
        for c, v in enumerate(r, 1):
            cell = ws.cell(hr + 1 + ri, c, v)
            cell.font, cell.border, cell.alignment = BODY_FONT, THIN, WRAP
            if ri in wait_rows:
                cell.fill = FILL_WAIT
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.auto_filter.ref = f'A{hr}:{get_column_letter(len(headers))}{hr + len(rows)}'
    ws.freeze_panes = f'A{hr+1}'

wb = Workbook()

# ============ Sheet1 税检规则 14 条 ============
ws = wb.active; ws.title = '01-税检规则14条'
rules = [
    # 号, 规则, 判定要点(开发口径初拟), 校验对象, 依赖数据, 采购类型, 采购处置, TE类型, TE处置, 可开发性
    ['1', '税收分类编码与税率/征收率匹配校验', '明细行 tax_class_code 对照税率字典的允许税率集合，税率/征收率不在集合内则命中', '明细行', '税收分类编码-税率对照表（K4，客户 10.20 提供）', '禁止型', '拒绝入账', '提示型', '仅前端展示', '待字典'],
    ['2', '购方名称与税号同机构信息一致', '票面 gmfmc/gmfnsrsbh 与 ref_org 机构主数据逐对比对，任一不一致命中', '发票头', 'ref_org（机构数据.txt 已有）', '禁止型', '拒绝入账', '提示型', '仅前端展示', '可开发'],
    ['3', '品名不得仅为"办公用品/服务费"', '明细行 goods_name 去除 *分类前缀* 后等于"办公用品"或"服务费"命中', '明细行', '无', '禁止型', '拒绝入账', '提示型', '仅前端展示', '可开发'],
    ['4', '品名不得仅为英语、须含汉字', 'goods_name 去除分类前缀后不含任何汉字（[\\u4e00-\\u9fa5]）命中', '明细行', '无', '禁止型', '拒绝入账', '提示型', '仅前端展示', '可开发'],
    ['5', '单位为空或"批/批次/P"（服务发票豁免）', 'unit 为空或 ∈{批,批次,P} 命中；服务类发票豁免（服务类判定口径待明确：按税收分类编码大类 or 票面特征）', '明细行', '服务类判定口径（待评审）', '禁止型', '拒绝入账', '提示型', '仅前端展示', '可开发（豁免口径待定）'],
    ['6', '单位为"套"需补充支持性文件', 'unit="套" 命中（仅提示，池只打标）', '明细行', '无', '提示型', 'Tax 人工审核', '—', '不启用', '可开发'],
    ['7', '建筑服务发票备注：项目地址与名称', '特定业务=建筑服务时，扩展字段"建筑服务发生地/建筑项目名称"任一为空命中', '特定业务扩展', '无（乐企 ext 自带字段）', '提示型', 'Tax 人工审核', '提示型', '仅前端展示', '可开发'],
    ['8', '货物运输发票备注：起运地/到达地/车种车号/货物', '特定业务=货物运输时，扩展字段四要素（起运地/到达地/运输工具种类+牌号/运输货物名称）任一为空命中', '特定业务扩展', '无', '提示型', 'Tax 人工审核', '提示型', '仅前端展示', '可开发'],
    ['9', '销售不动产发票备注：详细地址', '特定业务=销售不动产时，扩展字段不动产地址为空命中', '特定业务扩展', '无', '提示型', 'Tax 人工审核', '提示型', '仅前端展示', '可开发'],
    ['10', '出租不动产发票备注：详细地址', '特定业务=不动产经营租赁时，扩展字段不动产地址为空命中', '特定业务扩展', '无', '提示型', 'Tax 人工审核', '提示型', '仅前端展示', '可开发'],
    ['11', '差额征税发票备注"差额征税"字样', '差额征税票（按特定要素类型/征税方式判定）备注 bz 不含"差额征税"字样命中', '发票头', '差额征税票判定口径（待评审）', '提示型', '拒绝入账', '提示型', '仅前端展示', '可开发（判定口径待定）'],
    ['12', '预付卡发票：提示提交消费证明', '命中预付卡特征（品名/税收分类编码含预付卡类）即提示', '明细行', '预付卡判定特征清单（待评审）', '提示型', 'Tax 审核·补资料', '提示型', '仅前端展示', '可开发（特征口径待定）'],
    ['13', '代开代扣代缴及个税字样：提示个税完税证明', '备注 bz 含"代开/代扣代缴/个人所得税"等关键词命中', '发票头', '关键词清单（待评审）', '提示型', 'Tax 审核·补资料', '提示型', '仅前端展示', '可开发'],
    ['14', '品名含"佣金"：提示提交计算表', 'goods_name 含"佣金"命中', '明细行', '无', '提示型', 'Tax 人工审核', '—', '不启用', '可开发'],
]
wait = tuple(i for i, r in enumerate(rules) if '待' in r[9])
fill_sheet(ws, '税检规则 14 条双轨矩阵（ref_tax_rule 种子）',
           '来源：《发票池解决方案_API版本_V2》附表A（2026-09-11，用户裁决即完整规则源）。口径：警示与否定同命中时总体显示否定、明细全留；禁止/提示与处置为默认属性，上游可覆写。"判定要点"列为我方开发口径初拟（黄色=口径待评审），需与客户确认后冻结。',
           ['规则号', '税务检查规则（原文）', '判定要点（开发口径初拟）', '校验对象', '依赖数据', '采购侧类型', '采购侧处置', 'T&E 类型', 'T&E 处置', '可开发性'],
           rules, [7, 34, 48, 12, 30, 11, 14, 11, 13, 20], wait_rows=wait)

# ============ Sheet2 统一结果码 ============
ws = wb.create_sheet('02-统一结果码')
codes = [
    ['0', '查验成功', '查重、验真、税务检查全部通过', '查验通过', '查验税检通过', '查验税检通过', ''],
    ['-1', '查验处理中', '乐企接口异常（504/连接不通/系统异常）：不当场返回错误码，每小时重试、持续 24h', '接口异常', '开发介入', '开发介入', '对外消息："当前无法验真"，记异常日志，等上游二次请求'],
    ['1', '验真失败', '24h 超期仍查无此票', '处理超时', '待 AP 介入', '—', ''],
    ['1', '验真失败', '01 失败 / 02 查无 / 03 查验不一致 / 04 非本单位开具取得', '验真否定意见', '待 AP 介入', '—', ''],
    ['1', '验真失败', '文件破损打不开 / 打开需密码 / OCR 票面校验失败', 'OCR 识别失败', '待 AP 介入', '—', 'OCR 链路本期不做，此分支预留'],
    ['1', '验真失败', '乐企返回票面状态为红冲或作废', '验真否定意见', '待 AP 介入', '—', ''],
    ['2', '数据重复', '发票重复：已被其他申请单占用（返回占用来源-申请单ID-发票ID/报销单ID）', '查重否定意见', '拒绝入账 rejected', '—', '2/3 为拒绝入账依据'],
    ['3', '税查失败', '禁止型触发规则项（规则见 01-税检规则14条）', '税检否定意见', '拒绝入账 rejected', '无', ''],
    ['4', '税查警示', '提示型触发规则项（仅提示不拦截）', '税检提示意见', '待 Tax 核查', '—', ''],
]
fill_sheet(ws, '查重/验真/税检统一结果码（ref_result_code 种子）',
           '来源：《发票池解决方案_API版本_V2》附表B。码值=BA 附表原文不变；无票面→"无票面信息，无法做合规性校验"（合规状态未出，等票面到达）；全部码值与消息落查验流水（只增不改）。',
           ['编码', '数据状态', '结果含义', '性质', '采购端操作', 'T&E 操作', '备注'],
           codes, [7, 12, 52, 15, 18, 14, 36])

wb.save(OUT)

wb2 = load_workbook(OUT)
assert wb2.sheetnames == ['01-税检规则14条', '02-统一结果码']
assert wb2['01-税检规则14条'].max_row == 4 + 14
assert wb2['02-统一结果码'].max_row == 4 + 9
print('OK:', OUT)
