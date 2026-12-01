# -*- coding: utf-8 -*-
"""生成/更新《艺康发票池-项目总台账.xlsx》——项目唯一大一统文档。

sheet 所有权设计（可扩展性核心）：
- 0x 设计与确认类：脚本管理；06 非空答复及状态、08 字段确认按稳定键保留
- 1x 执行跟踪类（任务拆分/工时统计/开发进度）：手工维护，脚本仅首次建骨架，重跑永不覆盖
- 其他未知 sheet：原样保留
新增脚本管理 sheet：加入 OWNED 并在下方编写生成段；新增手工 sheet：加入 MANUAL_SHEETS 定义表头。
"""
import sys, os
from argparse import ArgumentParser
sys.stdout.reconfigure(encoding='utf-8')
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, '02-我方产出', '艺康发票池-项目总台账.xlsx')
parser = ArgumentParser(description=__doc__)
parser.add_argument('--output', default=OUT)
OUT = os.path.abspath(parser.parse_args().output)

OWNED = ['01-项目总览', '02-材料清单与分析', '03-数据源与接入设计', '04-架构与数据分层',
         '05-业务规则（池能力）', '06-待确认问题清单', '07-开发就绪度', '08-视图字段草案v0', '09-架构图', '10-字段映射总账']

HDR_FILL = PatternFill('solid', fgColor='1F4E79')
HDR_FONT = Font(name='微软雅黑', size=10, bold=True, color='FFFFFF')
BODY_FONT = Font(name='微软雅黑', size=10)
TITLE_FONT = Font(name='微软雅黑', size=13, bold=True, color='1F4E79')
BLOCK_FONT = Font(name='微软雅黑', size=11, bold=True, color='1F4E79')
FILL_YELLOW = PatternFill('solid', fgColor='FFF2CC')
FILL_GREEN = PatternFill('solid', fgColor='E2EFDA')
FILL_GRAY = PatternFill('solid', fgColor='EDEDED')
THIN = Border(*[Side(style='thin', color='BFBFBF')]*4)
WRAP = Alignment(wrap_text=True, vertical='top')
WRAP_C = Alignment(wrap_text=True, vertical='top', horizontal='center')

def sheet_title(ws, text, ncols):
    ws.cell(1, 1, text).font = TITLE_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
    return 3

def block(ws, row, title, headers, rows, widths=None, fills=None):
    """写一个带标题的表块，返回下一可用行。fills: {行索引(0基): fill} 用于状态着色。"""
    if title:
        ws.cell(row, 1, title).font = BLOCK_FONT
        row += 1
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row, c, h)
        cell.font, cell.fill, cell.border, cell.alignment = HDR_FONT, HDR_FILL, THIN, WRAP_C
    hdr_row = row
    row += 1
    for ri, r in enumerate(rows):
        for c, v in enumerate(r, 1):
            cell = ws.cell(row, c, v)
            cell.font, cell.border, cell.alignment = BODY_FONT, THIN, WRAP
            if fills and ri in fills:
                cell.fill = fills[ri]
        row += 1
    if widths:
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
    return row + 1, hdr_row

# 加载现有工作簿（保留手工 sheet），只重建脚本管理的 sheet
saved_questions = {}
saved_view_choices = {}
saved_catalog_notes = {}
if os.path.exists(OUT):
    wb = load_workbook(OUT)
    if '06-待确认问题清单' in wb.sheetnames:
        for values in wb['06-待确认问题清单'].iter_rows(min_row=4, max_col=8, values_only=True):
            if values[0]:
                saved_questions[values[0]] = list(values)
    if '08-视图字段草案v0' in wb.sheetnames:
        for values in wb['08-视图字段草案v0'].iter_rows(min_row=5, max_col=9, values_only=True):
            if values[0] and values[1] and values[0] != '分组':
                saved_view_choices[(values[0], values[1])] = list(values[5:9])
    if '10-字段映射总账' in wb.sheetnames:
        for values in wb['10-字段映射总账'].iter_rows(min_row=5, max_col=11, values_only=True):
            if values[1] and values[3] and values[10] not in (None, ''):
                saved_catalog_notes[(values[1], values[3], values[4])] = values[10]
    for name in OWNED:
        if name in wb.sheetnames:
            del wb[name]
else:
    wb = Workbook()
    del wb['Sheet']

# ============ Sheet1 项目总览 ============
ws = wb.create_sheet('01-项目总览')
r = sheet_title(ws, '艺康发票池 · 数据端方案总览（2026-10-19）', 2)
rows = [
    ['工作方针', '目的是开发，路径是设计先行：信息到位 → 详细完善的设计 → 各方确认 → 开发。当前为方案梳理与需求澄清；技术确认不等于开工承诺，开发启动仍以设计确认及商务流程完成为前提。'],
    ['项目目标', '建设发票数据池：归集进项发票形成统一底座，提供查重、验真、税检（14项合规检查）及批次占用状态查询，结果以视图供直采/间采/T&E 查询。占用状态取自业务源，池不承担实时锁票与业务处置。'],
    ['技术路线', 'Azure Databricks（中国区）批处理，每天 2 次；放弃 API 实时交互（9.24 会议定案，API 版 PDF 仅作业务语义参考）。'],
    ['平台规范', '对齐客户《数据仓库来源系统与数据域设计》：Unity Catalog，Catalog=cdp_dev/cdp_prod，Schema=stg/cstg/dwd/dws，发票归 FINANCE 域；landing 只落 Blob landing-zone 不建 Delta 表。'],
    ['数据来源（三路）', '① 三年历史 Excel（税务局手工导出，开发导入程序）② 乐企 7 天增量（邮链渠道接口，每日定时）③ T&E 源库直连（非数电票五要素）。'],
    ['数据量级', '天翼 1 年约 76 万张，直采每天 200~300 张，全年合计不超过 100 万张。'],
    ['范围不做', 'OCR/AI 文件解析、六个 Open API、APIM、RBAC、查询门户 Web、红冲/作废主动同步与监控。'],
    ['关键机制', '统一主键 inv_key=发票号+购方税号；多源同票 MERGE 合并（乐企>Excel>T&E）；状态历史 cstg 拉链；增量水位按归集日期 gjrq（绝不用开票日期）；7 天窗口缺口补偿+告警。'],
    ['占用判断口径', '10-20 会议：两方案待选——方案一=按批处理时点查询各业务源占用状态；方案二=各系统攒批待查发票、以参数形式传入 Databricks 程序判定。底层共用同一套判定逻辑；方案选型、方案二参数契约与归并边界（K1/K1.1）待定。票面去重和是否被他单占用是两类判断。'],
    ['工时口径', '上线前 22~28 人天交付可用版本，上线后 8 人天收尾，总量 30~36 人天；11.15 上线节点；五条前提须书面附报价。'],
]
r, _ = block(ws, r, None, ['条目', '内容'], rows, widths=[18, 110])
ws.freeze_panes = 'A4'

# ============ Sheet2 材料清单与分析 ============
ws = wb.create_sheet('02-材料清单与分析')
r = sheet_title(ws, '入场材料逐份分析（9 份）', 7)
mat = [
    ['1', '机构数据.txt', '业务输入', '调乐企接口的身份清单：14 行 = 纳税人识别号+机构名称+sydwptbh（使用单位平台编号）', '每次调接口必传税号+平台编号，轮询维度=机构×票种/天', 'ref_org 参考表；遗留：税号↔Entity 映射待客户邮件（10-20 会议口径 15 税号，原清单 14，以邮件为准）', '有效'],
    ['2', '全量发票查询导出结果-示例.xlsx', '业务输入', '税务局手工导出的存量数据样本：10 sheet 三层结构（明细行/发票头/7 类特定业务扩展）+数据说明', '存量导入程序的输入规格；硬约束：单次导出限 1 万条、sheet 名带组号需遍历、特定业务 sheet 种类不固定、敏感字段入库待定', 'stg_manual_* 三张贴源表按它建；实证税率有"免税"等文本形态→税率字段 STRING', '有效'],
    ['3', '乐企归集能力说明文档 V2.017', '接口规范', '国家税务总局乐企平台官方基础规范：16 接口×4 场景，本项目用发票归集场景', '业务规则真理源（返回码/申请次数/7 天校验）；附件一 14 种票面 JSON 字段定义=建表 DDL 直接依据', 'cstg/dwd 全部业务字段清单来源；字段命名沿用乐企拼音标识符小写', '有效'],
    ['4', '邮链乐企接口说明 v3', '接口规范', '渠道商封装说明，实际可调仅 3 接口：增量下载 getIncreInvDownApply、状态查询 getInvUseStatusInfo、单张查验 checkInputInvoice', '采集器开发直接规格。四个硬约束：无全量批量下载（存量只能 Excel）、gjrq 仅 7 天内、超 2000 条分包断点续跑、sjl=gzip+base64', '整个调度与幂等设计围绕其约束反推（Job-1/2、ops_ingest_batch 包级台账）', '有效'],
    ['5', '乐企发票查验能力说明文档 V1.023', '接口规范', '查验能力官方规范，邮链查验接口的基础', '验真能力业务规则：校验码取后 6 位、开票金额按票种传不同口径（专票不含税/数电票价税合计）', 'Job-4 验真队列实现规格；dws 验真结果表', '有效'],
    ['6', '乐企接口查询成功示例', '连通性证明', '生产环境已用艺康中国税号调通增量接口（fplx=81）的一页纸证明', '链路可行性背书；URL 待安全部署后提供→采集器先 mock 开发、URL 到位换配置', '排期策略依据', '有效'],
    ['7', '数据仓库来源系统与数据域设计.pdf', '客户规范', '客户数仓现行总规范：平台/分层/命名模板/技术字段/md_* 元数据体系/SCD 与接入策略', '必须服从的约束（非参考）：cdp catalog、stg/cstg/dwd/dws、landing 不建表、表名模板、技术字段清单', '架构 v1.0→v1.1 重修依据；md_ingestion_strategy 回刷窗口与乐企 7 天窗口同构', '有效（强制）'],
    ['8', 'Ecolab_PEMDM主数据_数据模型设计_V2.1.pdf', '客户规范', '同平台先行项目（主数据管理）设计文档，规范在真实项目的落地样板', '三个直接复用：管道范式（COPY INTO→MERGE+AttrHash 拉链→MERGE CurrentVersion）、拉链标准字段、环境情报（Azure 中国区/ADLS/多 Workspace）', '状态拉链表照用其字段；参考 DDL 在客户 Workspace mdm_mvp_ddl_v2', '有效'],
    ['9', '发票池解决方案_API版本_V2.pdf', '业务方案', '9.11 客户方案（16 页）：五能力、占用状态、ER 一主五从、14 条税检规则（附表A）、统一结果码（附表B）、方案A/B', '架构方向不采用；附表A/B 按用户确认作为完整规则源。旧实时占用描述不再直接套用，占用口径改为批次判定', '规则和结果码保持原文；占用判断详见 05、K1/K1.1；最终业务设计以澄清结果为准', '规则有效/占用口径更新'],
    ['10', '税号&Entity附表：公司信息.xlsx', '业务输入(10-21)', '14 税号 ↔ 14 Company Code（CN 系列）1:1 对照表', 'ref_org 增加 company_code(Entity) 列；与机构数据.txt 的平台编号三表合一入库', 'Q3 销项依据；旧说法 10 Entity/会议口径 15 均废弃', '有效'],
    ['11', 'T&E表结构字典_v4.3.xlsx', '业务输入(10-21)', 'T&E 5 表完整字典：header 27/item 17/invoice 80/attachment 11/match 9 字段 + FK 关系 + 状态字典', '占用判定 T&E 侧输入定案：approval_status（已退回(拒绝)=释放）+payment_status+updated_at+match 表；invoice_unique_key 不含购方税号需映射补齐', 'K2 大部分销项；T&E 字段可入字段总账；注意 r_invoice 含 traveler_id_no（池侧读取时不取该列）', '有效'],
    ['12', '全量发票查询导出结果-示例表头.xlsx', '业务输入(10-21)', '历史导出表头样例 5 组（组内 sheet 种类不定：组 4 无建筑/航空）', 'Excel 解析器开发直接输入；实证多组遍历必须按存在性不假设齐全', 'R1 销项依据', '有效'],
]
r, hr = block(ws, r, None, ['序号', '文件名', '类别', '这是什么', '设计怎么用', '设计落点', '有效性'],
              mat, widths=[5, 30, 10, 42, 46, 40, 14])
ws.auto_filter.ref = f'A{hr}:G{hr + len(mat)}'
ws.freeze_panes = f'A{hr+1}'

# ============ Sheet3 数据源与接入设计 ============
ws = wb.create_sheet('03-数据源与接入设计')
r = sheet_title(ws, '三路数据来源与接入设计', 6)
src = [
    ['历史存量', '税务局导出 Excel（3 年）', '人工投放 + 导入程序解析（多文件×多组 sheet×三层结构）', 'Manual_Inv_STA_Historical（10-21 客户定稿）', 'abfss://landing-zone@eclitscdpdatalaken301p.dfs.core.chinacloudapi.cn/manual/invoice_intelligence_hub/initial_data/（10-21 客户定稿）', 'stg_manual_invoice_header / _item / _special'],
    ['每日增量', '乐企归集接口（邮链渠道，生产 URL=App Service LEQI-P 已提供）', '采集器每日定时：14 税号×19 票种轮询 → 分包循环 → 解码+敏感过滤 → 落盘', '乐企（英文码按开发规范，建议 LEQI）', 'landing-zone 容器 system/invoice_intelligence_hub/ 下（DBR 处理数据区，细分目录我方定）', 'stg_leq_invoice'],
    ['T&E 数据', 'Concur 报销数据（T&E 业务链路）', '平台内读取既有表（cdp_dev.stg te_r_* 5 表，字典 v4.3 已到手）', 'Concur（10-21 客户定稿；二级来源字段由 T&E 维护）', '无 landing（平台表直读）', 'stg 层 te_r_* 直接作为输入'],
]
r, _ = block(ws, r, '一、三路来源总览', ['来源', '渠道', '接入方式', '来源系统编码', 'landing 路径', '贴源表'],
             src, widths=[10, 26, 46, 20, 44, 34])
cons = [
    ['归集日期 gjrq 仅限当天或前 7 天', '错过 7 天窗口即永久缺口（仅剩人工导出兜底）→ 每日调度 + 专门的缺口补偿作业 + 第 6 天失败告警升级'],
    ['超 2000 条分包', 'packageno 从 1 起循环，packagecount 动态更新；报错从断点包号续跑 → ops_ingest_batch 包级台账'],
    ['sjl 数据流 = gzip + base64 压缩 JSON', '采集器解码后落 landing；JSON 格式见乐企 V2.017 附件一'],
    ['数据包按发票上传入库时间生成', '开票日期与归集日期错位 → 增量水位必须用 gjrq，绝不用开票日期'],
    ['调用维度 = 机构 × 发票类型 × 归集日期', '已确认(10-20)：19 种票类全部归集；15 税号×19 票种/天≈285 次调用起步（+分包），乐企"申请次数校验"限流预案必做'],
    ['敏感信息不落地（10-20 会议确认）', '接口中身份证号等敏感字段直接过滤不存——过滤点前移到采集器解码后、落盘前；landing 不存未过滤原包（重放完整性让位合规）；过滤清单以字段总账 52 处敏感标记为草案，明细范围（姓名/开票人等）待客户书面确认'],
    ['乐企有申请次数校验规则', '调用频次设计需预留限流处理（异常重试每小时≤24h，超期置失败）'],
]
r, _ = block(ws, r, '二、乐企增量接口硬约束', ['约束', '设计应对'], cons, widths=None)
r, _ = block(ws, r, '三、业务占用状态输入（独立于票面来源）',
             ['来源', '用途', '读取时点', '必要字段', '时点一致性', '待确认项'], [
                 ['直采/间采/T&E', '判断同票在各业务源是否仍被业务单据占用', '每次任务执行时读取', '发票标识、业务单据号、原始状态、状态更新时间、事件序号（如有）', '建议记录批次截止时间和各源实际读取时间；是否支持历史/一致快照待核', 'K2：源表及状态映射；K1.1：最新时间分组及跨源归并'],
             ])
ws.freeze_panes = 'A4'

# ============ Sheet4 架构与数据分层 ============
ws = wb.create_sheet('04-架构与数据分层')
r = sheet_title(ws, '架构与数据分层设计（对齐客户数仓规范 v1.1）', 4)
layers = [
    ['landing-zone', 'Blob 文件区（不建 Delta 表）', '—', '原始 Excel / 解压后 JSON 包，按 来源/日期 归档，不可变，审计与重放的根'],
    ['stg 贴源层', 'stg_leq_invoice', '—', '增量包拆开一行一票原始 JSON（payload + fphm/fplx/gjrq 提升列），append-only，COPY INTO'],
    ['stg 贴源层', 'stg_manual_invoice_header / _item / _special', '—', 'Excel 三层原样落表，special 用 sheet_type 区分+专属字段 MAP'],
    ['stg 贴源层', 'stg_tne_invoice', '—', 'T&E 五要素原样'],
    ['cstg 标准化层', 'cstg_leq_finance_invoice / cstg_manual_finance_invoice / cstg_tne_finance_invoice', 'inv_key', '三源各自标准化：字段统一到乐企标识符、类型转换、打码置 NULL'],
    ['cstg 标准化层', 'cstg_finance_invoice_status_chain', 'inv_key+start_date', '发票状态拉链表（fpzt/fpyt/rzzt 变更历史）：start_date/end_date(9999-12-31)/is_current/update_time/attr_hash（PEMDM 范式）'],
    ['dwd 域整合层', 'dwd_finance_invoice', 'inv_key', '发票头，跨三源 MERGE 整合（Current Version），多源优先级 LEQ>MANUAL>TNE'],
    ['dwd 域整合层', 'dwd_finance_invoice_line', 'inv_key+行号', '明细行（税检 14 规则主要跑此表）'],
    ['dwd 域整合层', 'dwd_finance_invoice_ext', 'inv_key+tdyslx_dm', '特定业务扩展（建筑/不动产/旅客/货运/航空/铁路/通行费…），JSON 列起步'],
    ['dwd 域整合层', 'dwd_finance_invoice_status', 'inv_key', '当前状态（拉链 is_current=Y 投影）'],
    ['dws 服务层', 'dws_finance_invoice_pool', 'inv_key', '池统一查询视图（供直采/间采/T&E）'],
    ['dws 服务层', 'dws_finance_invoice_occupy', 'inv_key+批次时点（草案）', '业务源占用快照与来源明细；记录原始状态、状态更新时间、读取时间及完整性，不作为实时锁票台账。归并规则待 K1.1 确认'],
    ['dws 服务层', 'dws_finance_invoice_compliance', 'inv_key+rule_no', '14 项合规检查命中结果（双轨标识+证据）'],
    ['dws 服务层', 'dws_finance_invoice_verify', 'inv_key', '验真结果（池内命中/乐企补查+结果码）'],
    ['元数据/参考', 'md_source_system / md_ingestion_strategy / md_model_registry 等', '—', '对齐客户 md_* 体系；md_ingestion_strategy 登记增量字段 gjrq、回刷窗口 7 天'],
    ['元数据/参考', 'ref_org / ref_fplx / ref_tax_rule / ref_result_code / ref_tax_rate 等', '—', '机构 14 税号、19 票种、14 规则、结果码、税率字典（待客户）'],
    ['运行台账', 'ops_ingest_batch / ops_file_registry / ops_run_log', '批次键', '采集包级状态（断点续跑+缺口告警依据）、Excel 文件登记（sha256 对账）、管道运行记录'],
]
r, hr = block(ws, r, '一、分层对象清单', ['层', '对象', '主键', '说明'], layers, widths=[14, 44, 18, 70])
ws.auto_filter.ref = f'A{hr}:D{hr + len(layers)}'
std = [
    ['统一主键', 'inv_key = 发票号 fphm + 购方税号 gmfnsrsbh（数电）；纸质 = fpdm + fphm + gmfnsrsbh。对齐客户 API 版 ER 三套唯一键口径（均带税号）'],
    ['技术字段', '按客户规范：source_system_code / source_object_name / source_record_id / source_file_path / domain_code=FINANCE / etl_batch_id / load_time / is_deleted / record_hash'],
    ['业务字段命名', '沿用乐企数据项标识符小写（fphm/kprq/gmfnsrsbh…），列注释中文名——真理源 V2.017 对账零翻译'],
    ['类型标准', '金额 DECIMAL(18,2)；税率 STRING（实证有"免税"等文本）+派生数值列；开票日期 TIMESTAMP；税号 STRING 不 TRIM'],
    ['打码处理', 'Excel 的 *** 打码值与 - 占位统一置 NULL + masked_cols 记录，不把 *** 当真值入库'],
    ['敏感数据（10-20 确认）', '敏感信息不落地：接口中身份证号等直接过滤不存，过滤点在采集器解码后落盘前；字段总账 52 处敏感标记为过滤清单草案，明细范围待客户书面确认'],
    ['多源合并', '同 inv_key 多源 MERGE（非删行）：字段优先级 乐企 > Excel > T&E，来源标记保留可追溯（record_hash 判变更）'],
]
r, _ = block(ws, r, '二、字段标准', ['项', '标准'], std, widths=None)
jobs = [
    ['Job-1 增量管道', '每日 2 次', '采集器拉当日包 → landing → stg → cstg → dwd → 能力计算 → dws'],
    ['Job-2 缺口补偿', '每日 1 次', '扫 ops_ingest_batch 近 7 天：缺（机构×票种×gjrq）组合补跑；第 6 天仍失败告警升级（过窗即永久缺口）'],
    ['Job-3 存量导入', '手动触发', 'Excel 登记 → 解析 → stg → cstg → dwd（与增量共用 MERGE 路径）'],
    ['Job-4 验真补查（草案）', '按需批处理', 'checkInputInvoice 补查；触发范围、失败重试和超期规则需设计确认。本期不安排主动红冲/作废扫描，占用快照另行取业务源状态'],
    ['批次占用快照', '随批任务执行', '读取直采/间采/T&E 状态及最后更新时间，形成带批次时点的占用结果。组内取最新、跨源归并与读取失败处理先完成设计确认，不向业务源回写锁票'],
]
r, _ = block(ws, r, '三、调度作业', ['作业', '频率', '内容'], jobs, widths=None)
ws.freeze_panes = 'A4'

# ============ Sheet5 业务规则（池能力） ============
ws = wb.create_sheet('05-业务规则（池能力）')
r = sheet_title(ws, '池能力业务规则（占用按 2026-10-19 澄清；税检与结果码保留 PDF 原文）', 6)
occ = [
    ['已确认方向', '任务执行时查询不同业务源是否占用，参考各源状态的最后更新时间判断；池提供批次状态结果，不接管实时占用申请或原子锁票。'],
    ['最新时间的范围', '设计建议（待 K1.1 确认）：同一发票、业务来源、业务单据内取截至批次时点的最新状态，再跨来源汇总；不能未经确认就对所有来源的事件取全局最后一条。'],
    ['占用与释放', '提交、退回、撤销等源状态如何映射占用/释放，以各源字段口径为准。建议释放只结束对应来源/单据的占用，不能清除其他单据的占用。'],
    ['批次时点', '建议记录 occupancy_as_of 与 source_observed_at。若源只提供当前表且无历史/快照能力，只能报告实际读取状态，不能承诺跨源严格同一时点。'],
    ['跨源状态归并', '建议：各源读取完整且均释放才判未占用；唯一有效占用则报告来源/单据；多个有效占用保留明细并标冲突，不擅自先到先得或最后者赢。'],
    ['时间并列或取数失败', '建议：同一来源/单据的更新时间并列时用可信事件序号判序；无序号或任一业务源取数失败时标待核对/不完整，不能当作释放。'],
    ['入账与税务状态', '入账、验真、税检与业务占用分开保存，不能把已入账直接当作占用终态。入账/EBS 凭证号的来源与状态关系仍需设计确认。'],
    ['两类查重', '票面多源去重识别同一张票；业务查重判断其是否被其他业务单据占用。同单据重读不应直接等同码2，结果码与请求单据关系纳入 K3。'],
    ['用户样例', '同票0001：T&E 10:01提交，直采10:02提交，T&E 10:05释放，10:30执行任务。按各来源/单据独立生效的建议，T&E已释放、直采仍占用；该归并结论待用户核对。'],
]
r, _ = block(ws, r, '一、批次占用判断（已确认方向与设计建议分列）', ['规则项', '内容'], occ, widths=[16, 110])
rules = [
    ['1', '税收分类编码与税率/征收率匹配校验', '禁止型', '拒绝入账', '提示型', '仅前端展示'],
    ['2', '购方名称与税号同机构信息一致', '禁止型', '拒绝入账', '提示型', '仅前端展示'],
    ['3', '品名不得仅为"办公用品/服务费"', '禁止型', '拒绝入账', '提示型', '仅前端展示'],
    ['4', '品名不得仅为英语、须含汉字', '禁止型', '拒绝入账', '提示型', '仅前端展示'],
    ['5', '单位为空或"批/批次/P"（服务发票豁免）', '禁止型', '拒绝入账', '提示型', '仅前端展示'],
    ['6', '单位为"套"需补充支持性文件', '提示型', 'Tax 人工审核', '—', '不启用'],
    ['7', '建筑服务发票备注：项目地址与名称', '提示型', 'Tax 人工审核', '提示型', '仅前端展示'],
    ['8', '货物运输发票备注：起运地/到达地/车种车号/货物', '提示型', 'Tax 人工审核', '提示型', '仅前端展示'],
    ['9', '销售不动产发票备注：详细地址', '提示型', 'Tax 人工审核', '提示型', '仅前端展示'],
    ['10', '出租不动产发票备注：详细地址', '提示型', 'Tax 人工审核', '提示型', '仅前端展示'],
    ['11', '差额征税发票备注"差额征税"字样', '提示型', '拒绝入账', '提示型', '仅前端展示'],
    ['12', '预付卡发票：提示提交消费证明', '提示型', 'Tax 审核·补资料', '提示型', '仅前端展示'],
    ['13', '代开代扣代缴及个税字样：提示个税完税证明', '提示型', 'Tax 审核·补资料', '提示型', '仅前端展示'],
    ['14', '品名含"佣金"：提示提交计算表', '提示型', 'Tax 人工审核', '—', '不启用'],
]
r, hr = block(ws, r, '二、14 条税检规则双轨矩阵（附表A，口径：警示与否定同命中时总体显示否定、明细全留；上游可覆写）',
              ['#', '税务检查规则', '采购侧类型', '采购侧处置', 'T&E 类型', 'T&E 处置'],
              rules, widths=[5, 50, 12, 16, 12, 16])
ws.auto_filter.ref = f'A{hr}:F{hr + len(rules)}'
codes = [
    ['0', '查重、验真、税务检查全部通过', '查验通过', '查验税检通过', '查验税检通过'],
    ['-1', '乐企接口异常（504/连接不通/系统异常）：不当场返回错误码，每小时重试、持续 24h', '接口异常', '开发介入', '开发介入'],
    ['1', '验真失败：24h 超期查无 / 01失败 / 02查无 / 03不一致 / 04非本单位 / 红冲作废', '验真否定意见', '待 AP 介入', '—'],
    ['2', '数据重复：已被其他申请单占用（返回占用来源-申请单ID-发票ID/报销单ID）', '查重否定意见', '拒绝入账 rejected', '—'],
    ['3', '税查失败：禁止型触发规则项', '税检否定意见', '拒绝入账 rejected', '无'],
    ['4', '税查警示：提示型触发规则项（仅提示不拦截）', '税检提示意见', '待 Tax 核查', '—'],
]
r, _ = block(ws, r, '三、统一结果码（附表B，全部码值与消息落查验流水，只增不改）',
             ['编码', '含义', '性质', '采购端操作', 'T&E 操作'], codes, widths=None)
ws.freeze_panes = 'A4'

# ============ Sheet6 待确认问题清单 ============
ws = wb.create_sheet('06-待确认问题清单')
r = sheet_title(ws, '待确认问题清单（黄色列待客户/会议填写）', 8)
q = [
    # 编号, 分类, 问题, 背景, 我们的建议, 答复方, 状态, 答复
    ['Q1', '邮件确认-业务', '需要归集哪些类型的发票？', '乐企支持 19 种票类，每天按"机构×票类"轮询，归集类型越多调用越多', '19 种全部归集；限流预案必做（15×19≈285 次/天起步）', '业务', '已确认(10-20)', '10-20 会议：乐企支持的 19 种类型全部处理、全部归集'],
    ['Q2', '邮件确认-业务', '发票上的个人敏感信息是否入库？', '示例数据说明标注"还在确认中"；影响字段设计与采集器过滤逻辑', '按"不落地"设计：采集解码后落盘前过滤；过滤字段明细清单（身份证号之外是否含姓名/开票人）请书面确认', '业务', '已确认(10-20)', '10-20 会议：敏感信息直接不落地，接口中身份证号等直接过滤掉不存'],
    ['Q3', '邮件确认-业务', '税号与 Entity 的对应关系？', '附表《公司信息.xlsx》已提供：14 税号 ↔ 14 个 Company Code（CN10/CN12/CN13/CN14/CN17/CN18/CN19/CN21/CN22/CN30/CN32/CN52/CN53/CN57）1:1 对应；会议口径 15 未兑现以附表 14 为准；旧说法"10 个 Entity"废弃', 'ref_org 增加 company_code(Entity) 列入库；与机构数据.txt 的 sydwptbh 平台编号三表合一', '业务', '已确认(10-21)', '10-21 客户附件：14 税号 1:1 对应 Company Code，Entity 需入库'],
    ['Q4', '邮件确认-IT', '乐企接口采集由谁承载：Databricks Job / Azure Function / ADF？', '10-21 性能实测（K8）：p95<1s、并发 8 零限流、全量一轮估算≈4~9 分钟——Databricks 空转成本忽略不计，引入 Function/ADF 反增运维成本', '建议：**Databricks Job 直调（串行）**，采集/解析解耦分层保留；待评审确认', 'IT/平台', '实测完成/待评审确认', '10-21 实测：P1 p95=981ms，P4 并发 2/4/8 全成功零限流，冷启动首调 32.6s；建议 Databricks Job 直调'],
    ['Q5', '邮件确认-IT', '发票池的表规划在哪个 Catalog / 分层？', '10-21 内部暂定：按 cdp_dev.stg.*** 规划起步（对齐 T&E 五表实践也在 stg），后期不行再调整', '注意：按客户数仓规范整合模型应在 dwd/dws，若数仓负责人要求大概率是"贴源留 stg、模型迁 dwd"——表名设计留迁移余地，逻辑不硬编码 schema', 'IT/我方', '暂定(10-21 内部)', '10-21：先按 cdp_dev.stg.*** 规划，后期不行再调整'],
    ['Q6', '邮件确认-IT', '来源系统编码（含 T&E 是否细分）', '10-21 客户定稿三类：Concur（T&E 来源，且 T&E 数据自带来源字段=二级细分由 T&E 维护）/ Manual_Inv_STA_Historical（历史 Excel）/ 乐企（接口）；DBR 内命名按开发规范', '登记进 md_source_system；乐企英文码建议沿用客户 App Service 命名 LEQI（开发规范确认）', 'IT/平台', '已确认(10-21)', '10-21：Concur / Manual_Inv_STA_Historical / 乐企三类；命名按开发规范'],
    ['K1', '占用方案', '占用判定方案选型', '10-21 内部定案：采用方案二——下游系统调 Databricks Jobs API（run-now 带参数）触发主程序；参数量大时改为：先写临时表→调 API 触发→程序读临时表运行（小批走参数/大批走表的混合策略）', '方案一（定时全量）降为兜底对账；待细化：Jobs API 调用身份/权限（SP token）、参数上限阈值、临时表约定与清理、结果返回通道；K1.1 归并边界仍开', '我方', '已定(10-21 内部)', '10-21：按方案二定——下游调 DBR Workflow API 传数据运行主程序；量大写临时表再触发 API 读表运行'],
    ['K1.1', '规则细化', '最新时间按各来源/业务单据分别取，还是所有来源合在一起取？10:30样例的最终占用方是谁？', '样例：T&E 10:01提交、直采10:02提交、T&E 10:05释放。跨源全局最后事件会得到未占用，逐来源归并则直采仍占用，两者结果不同', '建议来源/单据内取最新，释放只影响对应占用；多个仍占用标冲突。需一并明确同时间事件、状态码、延迟和缺源时的处理，不擅自定先到先得', '业务+IT', '待细化', ''],
    ['K2', 'KT会议', 'T&E 票面及占用数据的字段口径', '10-21《T&E表结构字典v4.3》到手：5 表全字段（header 27/item 17/invoice 80/attachment 11/match 9）+FK 关系+状态字典。占用输入落定：approval_status（已审批/审计中/已退回(拒绝)=释放语义/未提交）+ payment_status + updated_at + match 表', '剩余尾巴：①updated_at 是否=状态变更时间②T&E 表同步频率③直采/间采有无同类占用表④invoice_unique_key 不含购方税号→与池 inv_key 映射时补税号', '各业务系统IT', '大部分已确认', '10-21：字典 v4.3 已提供；剩 4 个尾巴待核'],
    ['K3', 'KT会议', '消费视图字段结构确认：请按08页逐列确认；占用需展示批次时点、源更新时间、读取时间、状态完整性/冲突标识及来源单据明细吗？另确认查询键/接入方式/时效/量级', '视图是三端对接契约。批次结果不是实时锁票保证；码2要区分同单据重读和被其他单据占用，不能仅看整票bool', '我方给出草案，三端确认字段与空值/未知/冲突语义，以及按业务单据查询结果的规则', '业务+IT', '待确认', ''],
    ['K4', 'KT会议', '税率字典/税收分类编码对照表提供', '税检规则 1（税收分类编码与税率/征收率匹配校验）必须依赖此字典才能开发；工时评估前提清单 10.20 项', '请提供编码-税率对照表（Excel 即可），登记进 ref_tax_rate', '业务/Tax', '待确认', ''],
    ['K5', '新增-会议2', '单张实时查验=池的共享能力：7 天增量有时间差，当天票查不到时单张查验兑底（低频）；统一由池提供供三端复用', '会议方向：查回的票提前入池（后续增量再来时去重）；查不到时最好验真+查重+税检一并返回完整结果', '实现待设计：共享 Task/Job 形态、触发与返回通道；与方案二的攒批传参机制可考虑合并设计', '我方+IT', '方向明确/实现待设计', '10-20 会议：定位低频兑底；统一池内共享；查回提前入池'],
    ['K6', '新增-会议2', '核心状态存储：Databricks 还是 SQL Server？', '会议前半段倾向 SQLS；澄清均为批处理后方向变化：业务处理都在 Databricks 批次执行则无必要转 SQLS；SQLS 价值=Dashboard/异常人工处理/前端（后续阶段）', '核心状态留在 Databricks（对齐我方 dws 设计）；避免双向同步，如需 SQLS 展示层做单向推送；最终架构随详细设计确认', 'IT/我方', '方向变化/待最终设计', '10-20 会议：高频前提被推翻后 SQLS 转展示/交互定位；Databricks 可经 JDBC 改 SQLS 状态'],
    ['K7', '新增-会议2', '异常人工释放占用机制（占错流程：如直采占用应归另一流程的票）', '极端异常场景，需人工介入释放使票进入正确流程；会议倾向不为此建双向状态机制，用单独人工处理机制经 Databricks 完成释放', '本期设计预留释放入口（审计留痕），详细机制后续设计', '我方', '暂缓/后续详设', '10-20 会议：需求成立、暂缓；先完成批处理方案'],
    ['K8', '新增-会议2', '乐企接口性能测试（并发/响应耗时/限流）', '10-21 完成（总 55 次调用）：白名单排障（403→x-ms-forbidden-ip 143.64.57.196 补白）后 P0~P4 全通。P1 p50=789/p95=981ms；P2 19 票种全成功（空票种 returncode=04）；P4 并发 2/4/8 零错误；冷启动首调 32.6s；CN10 当日 1147 张（82 票种 999 张/单包）', '设计输入：①timeout≥60s+预热调用（冷启动）②returncode 04=正常空不重试③多包日未遇到，分包循环留待 >2000 张归集日实测（诚实未验证项）', '我方+IT', '已完成(10-21)', 'p95<1s、并发8零限流、全量一轮≈4~9分钟→指向 Databricks Job 直调'],
    ['R1', '资料-会议2', '更多票种的历史数据结构模板', '10-21《全量发票查询导出结果-示例表头.xlsx》到手：5 组 sheet 纯表头；实证组内 sheet 种类不定（组 4 无建筑/航空）——解析器按存在性遍历不假设每组齐全', '作为 Excel 解析器开发输入；字段映射总账可回馈客户抵充结构对比待办', '客户业务', '已提供(10-21)', '10-21：表头样例 5 组已提供'],
    ['D1', '内部决策', '特定业务扩展表：按类型分表 vs 单表 JSON 列', '7+ 类特定业务 sheet 种类随 Entity 不固定', 'JSON 列起步，量大再拆（内部决策，无需客户确认）', '我方', '已定', 'JSON 列起步'],
    ['D2', '已确认', 'T&E 与乐企是否会取到同一张票', '同票双来源会导致池内重复', '同 inv_key MERGE 合并（非删行），乐企>T&E，来源标记保留', '—', '已确认(10-19)', '确认存在双来源，按建议合并'],
    ['D3', '已确认', '查重/占用/合规结果表放哪一层', '客户规范 dws 为汇总服务层，ADS 可选', '放 dws 层（ADS 未启用）', '—', '已确认(10-19)', '分层我方自定→dws'],
    ['D4', '已确认', '税检规则/结果码是否需要 xlsx 原件', 'API 版 PDF 附表 A/B 已含完整矩阵与码表', 'PDF 即完整规则源，直接提取使用', '—', '已确认(10-19)', '不再要原件'],
]
question_ids = {row[0] for row in q}
for row in q:
    previous = saved_questions.get(row[0])
    if not previous:
        continue
    # 脚本自带答复时以脚本为准；仅在脚本未给答复时保留手填
    if not row[7] and previous[7] not in (None, ''):
        row[6:8] = previous[6:8]
    elif not row[7] and row[6] in ('待确认', '待细化', '等邮件') and previous[6] not in (None, '', '待确认', '待细化', '等邮件'):
        row[6] = previous[6]
q.extend(values for key, values in saved_questions.items() if key not in question_ids)
fills = {}
for i, row_ in enumerate(q):
    if str(row_[6]).startswith('已'):
        fills[i] = FILL_GREEN
    elif str(row_[6]) in ('方向已确认', '两方案待选(10-20)', '处理中', '等邮件', '待测试后决策', '方向确认/落位待定', '方向明确/实现待设计', '方向变化/待最终设计', '暂缓/后续详设', '待测试', '待提供'):
        fills[i] = FILL_YELLOW
r, hr = block(ws, r, None,
              ['编号', '分类', '问题', '背景说明', '我们的建议', '答复方', '状态', '答复记录'],
              q, widths=[6, 12, 40, 44, 44, 10, 14, 30], fills=fills)
# 答复记录列（H）待填部分涂黄
for i in range(len(q)):
    if not q[i][7]:
        ws.cell(hr + 1 + i, 8).fill = FILL_YELLOW
ws.auto_filter.ref = f'A{hr}:H{hr + len(q)}'
ws.freeze_panes = f'A{hr+1}'

# ============ Sheet7 开发就绪度 ============
ws = wb.create_sheet('07-开发就绪度')
r = sheet_title(ws, '模块设计输入盘点（2026-10-19）——不代表开发启动；信息到位→设计→确认→开发', 4)
ready = [
    ['存量 Excel 导入', '待设计确认', '已有样例、头/行/扩展结构和多组sheet要求', '导入批次范围、对账/异常处理、机构映射及敏感字段口径'],
    ['增量采集器', '待设计确认', '已有邮链请求、分包与解码说明', 'URL/鉴权/限频、空包/补拉边界、字段样例与联调验收'],
    ['入池/MERGE/历史', '待设计确认', '已有平台分层规范与PEMDM参考模型', '统一键、来源映射、明细粒度、冲突覆盖及历史保留策略'],
    ['查重', '待设计确认', '区分票面同票合并与业务占用查重', 'K1.1 各源占用归并；K3 同单据与其他单据的结果语义'],
    ['验真', '待设计确认', '已有接口规则和PDF附表B', '批次触发范围、重试与超期口径、验真与占用独立处理'],
    ['税检 14 规则', '待设计确认', 'PDF附表A/B作为完整规则源，不再索要xlsx原件', 'K4 税率字典；服务豁免、特定业务识别等判定细节仍需设计评审'],
    ['批次占用判断', '两方案待选', '10-20 会议：方案一=批时点查各源状态快照；方案二=系统攒批传参批判定；判定逻辑两案共用', 'K1 方案选型；方案二参数契约（发票号清单 or 单据+发票对）；K1.1 归并边界'],
    ['主动税务状态刷新/红冲扫描', '本期范围外', '此前范围不包含主动红冲/作废同步与监控', '不得把业务占用快照变相扩大为主动税务扫描；范围调整须另确认'],
    ['消费视图', '草案待确认', '字段草案v0已拟，补充占用时点与状态完整性', '终版等三端逐列确认（K3）'],
]
fills = {}
for i, row_ in enumerate(ready):
    if row_[1] == '本期范围外':
        fills[i] = FILL_GRAY
    else:
        fills[i] = FILL_YELLOW
r, hr = block(ws, r, None, ['模块', '就绪状态', '已具备', '卡点/依赖'], ready,
              widths=[20, 14, 52, 52], fills=fills)
ws.auto_filter.ref = f'A{hr}:D{hr + len(ready)}'
summary = [
    ['已明确方向', 'K1 已从占用请求通道改为批次查询业务源状态，不再当作方案方向空白。'],
    ['设计输入', 'K1.1 判定边界、K2 各源字段、K3 视图契约、K4 税率字典及原Q项仍需收口。'],
    ['开发门槛', '不再用七成可开发衡量；信息到位、详细设计及各方确认完成后，再按商务流程安排开发。'],
]
r, _ = block(ws, r, '结论', ['项', '说明'], summary, widths=None)
ws.freeze_panes = 'A4'

# ============ Sheet8 视图字段草案 v0 ============
ws = wb.create_sheet('08-视图字段草案v0')
r = sheet_title(ws, '消费视图字段草案 v0（dws_finance_invoice_pool）——请直采/间采/T&E 三端逐列确认（黄色列填写）', 9)
vf = [
    # 分组, 字段, 中文名, 类型, 说明
    ['标识', 'inv_key', '统一发票键', 'STRING', '发票号+购方税号（纸质含发票代码），池内唯一'],
    ['标识', 'fphm', '数电发票号码', 'STRING(20)', '20 位；纸质票为空'],
    ['标识', 'fpdm / zzfphm', '纸质发票代码/号码', 'STRING', '纸质票适用'],
    ['标识', 'fppz_dm / 票种名称', '发票票种', 'STRING', '19 种票类代码+中文名'],
    ['票面', 'kprq', '开票日期', 'TIMESTAMP', '乐企 19 位带时分秒'],
    ['票面', 'xsfnsrsbh / xsfmc', '销方税号/名称', 'STRING', ''],
    ['票面', 'gmfnsrsbh / gmfmc', '购方税号/名称', 'STRING', '关联 Entity（ref_org）'],
    ['票面', 'hjje / hjse / jshj', '合计金额/税额/价税合计', 'DECIMAL(18,2)', '金额口径以乐企票面为准'],
    ['票面', 'bz', '备注', 'STRING', '含建筑地址/差额征税等税检证据'],
    ['状态', 'fpzt', '发票状态（官方）', 'STRING', '正常/作废/已红冲(部分/全额)'],
    ['状态', 'verify_status / verify_code', '验真状态+结果码', 'STRING', '0 待查/1 成功/2 失败；结果码见附表B'],
    ['状态', 'tax_flag_purchase / tax_flag_te', '合规标识（采购/T&E 双轨）', 'TINYINT', '0 无命中/1 提示/2 禁止；命中明细另见合规结果表'],
    ['状态', 'rzzt / ycpzzt', '入账状态(乐企)/异常凭证状态', 'STRING', '乐企口径，信息展示'],
    ['占用', 'is_occupied', '批次占用状态', 'BOOLEAN', '基于业务源状态的快照，不是实时锁票；不完整/冲突时允许空并查看完整性标识，具体归并待K1.1'],
    ['占用', 'occupy_source', '占用来源', 'STRING', '唯一有效占用时填来源；多源冲突保留来源明细，不任意选一个'],
    ['占用', 'apply_id / reimburse_id', '占用单据号', 'STRING', '用于区分本单据与他单占用；释放不清除审计明细，跨来源归并待确认'],
    ['占用', 'occupy_time', '源端占用时间', 'TIMESTAMP', '取源端业务字段，不以任务运行时间代替'],
    ['占用', 'occupancy_as_of', '占用批次判断时点', 'TIMESTAMP', '本次判断的时点；严格截止快照是否可实现，取决于各源历史/快照能力'],
    ['占用', 'occupancy_source_update_time', '占用源状态更新时间', 'TIMESTAMP', '唯一占用记录的最新业务状态时间；跨源冲突时查来源明细'],
    ['占用', 'source_observed_at', '业务源读取时间', 'TIMESTAMP', '实际读取时间，与状态变更时间、入池时间区分；多源分别留明细'],
    ['占用', 'occupancy_evidence_status', '占用证据状态', 'STRING', '草案：完整/不完整/冲突/待核对。缺源不自动判未占用，枚举和归并待K1.1/K3确认'],
    ['占用', 'is_posted / ebs_voucher_no / posting_date', '入账状态/EBS凭证号/入账日期', 'BOOL/STRING/DATE', '入账独立回传，冲销清空'],
    ['管理', 'source_system_code', '数据来源', 'STRING', 'LEQ/MANUAL/TNE'],
    ['管理', 'completeness', '记录完整度', 'TINYINT', '0 仅状态（合规无法校验）/1 完整'],
    ['管理', 'load_time', '入池时间', 'TIMESTAMP', '上游判断数据新旧（批跑×2/天）'],
]
vrows = [values + saved_view_choices.get((values[0], values[1]), ['', '', '', '']) for values in vf]
r, hr = block(ws, r, '一、主视图字段（发票级）',
              ['分组', '字段', '中文名', '类型', '说明', '直采需要?', '间采需要?', 'T&E需要?', '备注/补充'],
              vrows, widths=[8, 30, 22, 16, 40, 10, 10, 10, 20])
for i in range(len(vrows)):
    for c in (6, 7, 8, 9):
        ws.cell(hr + 1 + i, c).fill = FILL_YELLOW
ws.auto_filter.ref = f'A{hr}:I{hr + len(vrows)}'
item_rows = [
    ['明细', 'line_no / goods_name', '行号/品名', 'INT/STRING', '税检规则 3/4/14 证据', '', '', '', ''],
    ['明细', 'tax_class_code', '税收分类编码', 'STRING(20)', '税检规则 1 证据', '', '', '', ''],
    ['明细', 'tax_rate / amount / tax', '税率/金额/税额', 'STRING, DECIMAL', '税率含"免税"等文本形态', '', '', '', ''],
]
for values in item_rows:
    values[5:9] = saved_view_choices.get((values[0], values[1]), values[5:9])
r, hr2 = block(ws, r, '二、明细视图字段（行级，可选——请确认是否需要）',
               ['分组', '字段', '中文名', '类型', '说明', '直采需要?', '间采需要?', 'T&E需要?', '备注/补充'],
               item_rows)
for i in range(len(item_rows)):
    for c in (6, 7, 8, 9):
        ws.cell(hr2 + 1 + i, c).fill = FILL_YELLOW
ws.freeze_panes = 'A4'

# ============ Sheet9 架构图 ============
from _draw_architecture import draw_architecture
from openpyxl.drawing.image import Image as XLImage
PNG = draw_architecture(os.path.join(os.path.dirname(OUT), '艺康发票池-架构图.png'))
ws = wb.create_sheet('09-架构图')
sheet_title(ws, '数据流向架构图（v1.1 对齐客户数仓规范；图源 _draw_architecture.py 可重生成）', 10)
img = XLImage(PNG)
img.width, img.height = 1320, 525
ws.add_image(img, 'A3')

# ============ Sheet10 字段映射总账 ============
from _field_catalog import get_catalog
ws = wb.create_sheet('10-字段映射总账')
ws.cell(1, 1, '字段映射总账（全量保留方针：存储全保留、视图按需暴露）').font = TITLE_FONT
ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=11)
note = ('字段自动提取自乐企 V2.017 附件一全部报文（类型/可空以原文为准）+ PDF 方案 ER 业务字段。'
        '落表建议/敏感标记/税检规则三列为我方初拟待评审；确认备注列（黄色）手填保留。'
        '海关缴款书（附件一 11/14 节）非发票场景未纳入；解析器 _field_catalog.py 可重跑。')
ws.cell(2, 1, note).font = Font(name='微软雅黑', size=9, color='808080')
ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=11)
catalog = get_catalog()
cat_rows = [[i + 1] + row[:9] + [saved_catalog_notes.get((row[0], row[2], row[3]), row[9])]
            for i, row in enumerate(catalog)]
hr = 4
headers = ['#', '来源报文', '分组', '标识符', '中文名', '类型', '可空', '落表建议（初拟）', '敏感标记', '税检规则', '确认备注']
for c, h in enumerate(headers, 1):
    cell = ws.cell(hr, c, h)
    cell.font, cell.fill, cell.border, cell.alignment = HDR_FONT, HDR_FILL, THIN, WRAP_C
for ri, row in enumerate(cat_rows):
    for c, v in enumerate(row, 1):
        cell = ws.cell(hr + 1 + ri, c, v)
        cell.font, cell.border, cell.alignment = BODY_FONT, THIN, WRAP
    if row[8]:
        ws.cell(hr + 1 + ri, 9).fill = FILL_GRAY
    ws.cell(hr + 1 + ri, 11).fill = FILL_YELLOW
for c, w in enumerate([6, 42, 20, 22, 26, 14, 7, 36, 12, 9, 24], 1):
    ws.column_dimensions[get_column_letter(c)].width = w
ws.auto_filter.ref = f'A{hr}:K{hr + len(cat_rows)}'
ws.freeze_panes = f'A{hr+1}'

# ============ 1x 执行跟踪类（手工维护，仅首次建骨架，重跑不覆盖） ============
MANUAL_SHEETS = {
    '11-任务拆分': ['编号', '阶段', '模块', '任务', '交付物', '依赖(问题/任务编号)', '预估人天', '负责人', '状态', '备注'],
    '12-工时统计': ['日期', '人员', '模块', '任务编号', '工时(人天)', '说明'],
    '13-开发进度': ['模块', '任务编号', '计划开始', '计划完成', '实际开始', '实际完成', '完成度%', '状态', '风险与阻塞'],
}
for name, headers in MANUAL_SHEETS.items():
    if name in wb.sheetnames:
        continue  # 手工数据，永不覆盖
    ws = wb.create_sheet(name)
    note = ws.cell(1, 1, f'{name}（手工维护 sheet：生成器不会覆盖本页内容，直接在 Excel 里编辑）')
    note.font = TITLE_FONT
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    for c, h in enumerate(headers, 1):
        cell = ws.cell(3, c, h)
        cell.font, cell.fill, cell.border, cell.alignment = HDR_FONT, HDR_FILL, THIN, WRAP_C
        ws.column_dimensions[get_column_letter(c)].width = 14
    ws.auto_filter.ref = f'A3:{get_column_letter(len(headers))}3'
    ws.freeze_panes = 'A4'

# sheet 排序：脚本管理在前、手工在后、未知保留末尾
ordered = OWNED + [n for n in MANUAL_SHEETS if n in wb.sheetnames] \
          + [n for n in wb.sheetnames if n not in OWNED and n not in MANUAL_SHEETS]
wb._sheets = [wb[n] for n in ordered]

wb.save(OUT)

# ---- 回读校验 ----
from openpyxl import load_workbook as _lw
wb2 = _lw(OUT)
names = wb2.sheetnames
assert names[:len(OWNED)] == OWNED, names
assert '11-任务拆分' in names and '12-工时统计' in names and '13-开发进度' in names, names
assert wb2['02-材料清单与分析'].max_row >= 12
assert wb2['06-待确认问题清单'].max_row >= 17
assert wb2['07-开发就绪度'].max_row >= 13
assert wb2['08-视图字段草案v0'].max_row >= 25
assert wb2['10-字段映射总账'].max_row >= 600
print('OK:', OUT)
print('sheets:', names)
for n in names:
    print(f'  {n}: {wb2[n].max_row} rows x {wb2[n].max_column} cols')
