# -*- coding: utf-8 -*-
"""生成《艺康发票池-架构评审会材料.xlsx》——2026-10-22 上午架构评审用。
三 sheet：01 议程与讲解路线 / 02 待决事项决策卡（现场结论列可填写） / 03 材料与数据速查。
全量重建；现场填写请另存副本或会后把结论转录台账 06。"""
import os, sys
sys.stdout.reconfigure(encoding='utf-8')
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, '02-我方产出', '艺康发票池-架构评审会材料.xlsx')

TITLE_FILL = PatternFill('solid', fgColor='1F4E79')
HEAD_FILL = PatternFill('solid', fgColor='D9E2F3')
FILL_YELLOW = PatternFill('solid', fgColor='FFF2CC')   # 现场填写
FILL_KEY = PatternFill('solid', fgColor='FCE4D6')      # 必须拍板
THIN = Border(*[Side(style='thin', color='999999')] * 4)
WRAP = Alignment(wrap_text=True, vertical='top')

def sheet_init(ws, title, widths):
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(widths))
    c = ws.cell(1, 1, title)
    c.font = Font(bold=True, size=14, color='FFFFFF')
    c.fill = TITLE_FILL
    c.alignment = Alignment(vertical='center')
    ws.row_dimensions[1].height = 28
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w

def write_rows(ws, start, header, rows, key_rows=()):
    for j, h in enumerate(header, 1):
        c = ws.cell(start, j, h)
        c.font = Font(bold=True)
        c.fill = HEAD_FILL
        c.border = THIN
        c.alignment = WRAP
    for i, row in enumerate(rows, start + 1):
        for j, v in enumerate(row, 1):
            c = ws.cell(i, j, v)
            c.border = THIN
            c.alignment = WRAP
        if i - start in key_rows:
            for j in range(1, len(header) + 1):
                ws.cell(i, j).fill = FILL_KEY
    return start + 1 + len(rows)

wb = Workbook()

# ---------- 01 议程 ----------
ws = wb.active
ws.title = '01-议程与讲解路线'
sheet_init(ws, '架构评审会 · 议程与讲解路线（2026-10-22 上午 · 预计 70 分钟）', [6, 10, 16, 52, 34])
rows = [
    ('1', '5 分钟', '方案一章', '开场：目标/范围/五原则。重点念范围红线：不做 OCR、门户、红冲扫描、回写 EBS；量级 ≤100w 张/年', '范围共识（结合 fin_ai 定位顺带问一句）'),
    ('2', '10 分钟', '方案二章+架构图', '总体架构：三路来源→landing→stg→标准化→池→视图/API 供三端。对齐客户数仓规范（catalog/schema/技术字段/md_* 体系）', '架构方向认可'),
    ('3', '15 分钟', '方案三章 3.3~3.6', '三路接入细讲：乐企七步（7天窗口/分包/断点）、Excel 五步、T&E 直读。收尾抛 K8 实测数据 → 给出"Databricks Job 直调串行"结论', '★ 拍板 Q4 采集承载选型'),
    ('4', '10 分钟', '方案四章+DDL 草案+表关系图', '数据模型：inv_key 主键、四级字段保全、15 表四区（核心/判定/参考/运维）、更新策略（MERGE/整票替换/拉链/只增不改）', '★ 确认 Q5 落位 + 表前缀命名规范'),
    ('5', '15 分钟', '方案五章 5.1~5.4', '池能力：查重两类/单张查验五要点/税检表驱动/占用判定。重点讲 5.4：方案二 Jobs API 主路径 + 方案一兜底对账', '★ 拍板 K1 四件套（见决策卡 D3）'),
    ('6', '5 分钟', '方案七章/九章', '工程落地：ADO 独立 repo + DAB + CICD SP + 五阶段实施（11.15 上线）', '确认建仓与 SP 授权责任人'),
    ('7', '10 分钟', '方案八章+决策卡', '待决事项逐项收口：对照 sheet 02 决策卡现场填结论', '每项要么拍板、要么定责任人+时限'),
]
r = write_rows(ws, 3, ['序', '时长', '对应材料', '讲解要点', '本段目标'], rows, key_rows=(3, 4, 5))
ws.cell(r + 1, 1, '提示：★ 三段是必须带走结论的；时间不够先砍 2/6 段，不砍 3/4/5。').font = Font(italic=True, color='C00000')

# ---------- 02 决策卡 ----------
ws = wb.create_sheet('02-待决事项决策卡')
sheet_init(ws, '待决事项决策卡（现场在黄色列填结论；会后转录台账 06）', [6, 14, 40, 40, 26, 30])
header = ['编号', '事项', '背景与选项', '我方建议', '需客户给的输入', '现场结论（填写）']
rows = [
    ('D1', 'Q4 采集承载选型确认', '三选一：Databricks Job / Azure Function / ADF。K8 实测（55 次调用）：p50=789ms、p95=981ms、19 票种全通、并发 8 零限流、全量一轮≈4~9 分钟；冷启动 32.6s 已有对策（timeout≥60s+预热）',
     'Databricks Job 直调串行——空转成本可忽略，Function/ADF 反增运维；唯一未验证项=单日>2000 张的多包循环（留真实大归集日验证，不阻塞选型）', '确认选型；认可"分包循环后验"的诚实边界', ''),
    ('D2', 'Q5 schema 落位', '暂定 cdp_dev.stg 起步（对齐 T&E 五表实践）；规范上整合模型应在 dwd/dws。代码不硬编码 schema，留迁移余地', '先 stg 起步跑通，分层细化随 V1.4 对齐规范；请 Xu Jinhua 给最终落位', 'schema 落位确认 + 表前缀命名规范（我方暂用 iih_）', ''),
    ('D3', 'K1 四件套（占用判定对接契约）', '方案二已定：下游调 Jobs API run-now 传参触发；大批写 iih_occupy_request 临时表→触发→程序读表。未定四件：①调用身份 ②参数/临时表切换阈值 ③临时表清理约定 ④结果返回通道',
     '①用客户 CICD SP 或新建专用 SP（客户定）②阈值建议 100 张（超过走临时表）③处理完成后保留 N 天由池清理 ④返回通道两案：A=下游轮询 iih_occupy_result（简单，推荐起步）B=run-now 同步等待输出（实时性好但占用下游连接）', '①SP 名称与授权责任人 ②阈值认可 ③保留天数 ④返回通道选 A/B 或提第三案', ''),
    ('D4', 'K1.1 占用归并边界', '同一张票多来源占用记录，"最新状态"按什么口径归并：按来源/业务单据内独立取最新 vs 跨源全局取最新。用户样例：T&E 10:01 占用→10:05 释放，直采 10:02 占用——全局口径会误判全票释放',
     '按来源/单据独立口径：释放只影响对应来源；多源同时占用=冲突态保留（evidence_status=conflict），不自动裁决', '确认口径；冲突态的业务处置方式（人工？优先级？）', ''),
    ('D5', 'K4 税率对照表（样例已到 10-21）', '真实表头 17 列已拿到（含编码/双税率列/启停日期/机构维度/不征税标志），结构与池 ref_tax_rate 设计吻合、可直接精确 join 明细编码。六项待确认：①税率列混合形态（0.13 数值 vs "13%、9%"顿号多值文本）②汇总项(是否汇总项=Y)无税率是否不参与校验 ③免税/零税率的表达形态 ④确认合并编码精确匹配（非前缀）⑤全量规模与覆盖（样例仅 CN10 5 行；14 机构各一份还是共用？已用编码还是全字典？）⑥"特定要素标签归类"列含义（04/11/17）', 'ref_tax_rate 已按真实表头重构 18 列；允许税率=增值税∪征收率并集、提示型起步避免误报；规则 1 建表待全量灌入后启用', '六项形态确认 + 全量数据提供时间与责任人', ''),
    ('D6', 'K2 T&E 实测后续（10-21 五表实勘完成）', '实测销项：结构与字典 v4.3 一致（invoice 80 列等）；占用状态在 report_header 单据级（join 链=invoice.report_header_id→header 取 approval/payment_status+updated_at）；unique_key 74% NULL 不可用→池侧用 invoice_number+code+buyer_tax_id 自拼（列齐备）；多票1费实证（1费最多对19票）。新发现三件：①状态值中英混杂+空格变体≥5 种写法（归一化字典必建）且"已退回(拒绝)"释放态 2314 单零出现=释放路径未实证 ②**updated_at 停在 9/3，已 7 周零更新**（此前节奏≈每2~3天批量）③invoice_type 为 OCR 自由文本 20+ 种写法',
     '状态归一化字典进标准化层；释放语义按字典实现并标"待实证"；inv_key 自拼不依赖 unique_key', '①T&E 生产环境同步频率与节奏（当前为测试环境、数据至 9/3，占用判定依赖其新鲜度）②updated_at 是否=状态变更时间 ③approval_status 值全集（含释放态写法）④直采/间采有无同类状态表', ''),
    ('D7', 'K3 池视图清单', '下游读池的视图逐列确认（含批次时点/源更新时间/完整性标记列）', '评审后我方出视图清单初稿（V1.4 一部分），客户逐列确认', '确认节奏：视图清单何时评审', ''),
    ('D8', 'fin_ai 定位', '客户侧"财务AI自动化"设计（OCR/AI/UiPath 回写）与本项目确认范围冲突', '问一句话定位：蓝图/并行项目/愿景稿？我方范围以合同为准', '一句话定位', ''),
    ('D9', '工程就绪两件', '独立 ADO repo 建仓 + CICD SP 对新 repo 的授权', '评审通过即可启动（阻塞开发开工）', '建仓责任人 + 时间', ''),
    ('D10', '历史 Excel 上传（10-21 实勘：未上传）', '已在 DBR 实测 landing-zone 访问链路：容器/manual 均可达（权限 OK），但 manual/invoice_intelligence_hub 目录不存在（404），manual 下仅 MIRO/SG&A/EBS 三项其他业务——约定路径 initial_data 尚无数据',
     '目录由首次上传自动创建，无需预建；请客户按约定路径上传（路径已写入方案 3.4）；上传后我方当天即可跑解析勘察（验证脚本已备好）', '上传责任人 + 时间点；确认导出口径（14 家×3 年、单次 1 万条限制的拆分方式）', ''),
]
r = write_rows(ws, 3, header, rows, key_rows=(1, 2, 3, 4))
for i in range(4, 4 + len(rows)):
    ws.cell(i, 6).fill = FILL_YELLOW
ws.cell(r + 1, 1, '红底 D1~D4 = 阻塞详细设计/开发的关键项，必须带走结论；D5~D9 可接受"责任人+时限"。').font = Font(italic=True, color='C00000')

# ---------- 03 速查 ----------
ws = wb.create_sheet('03-材料与数据速查')
sheet_init(ws, '材料包清单 + 答问速查（客户现场提问时翻这页）', [30, 60, 24])
rows_m = [
    ('架构方案 V1.3.docx', '主讲材料，九章 13 表 1 图；3.6=实测结论、5.4=K1 定案、八章=待决 6 项', '02-我方产出/'),
    ('项目总台账.xlsx', '13 sheet：06 问题清单 20 项、10 字段映射总账 816 行', '02-我方产出/'),
    ('建表 DDL 草案 v0.sql', '15 表（设计深化草案非开工）；头 37/明细 16 列与字段总账同源', '02-我方产出/'),
    ('表关系与更新策略.drawio', '四区关系图+更新模式色标（讲第 4 段时投屏）', '02-我方产出/'),
    ('税检规则与结果码.xlsx', '14 规则判定要点（黄色=口径待评审）+9 结果码', '02-我方产出/'),
    ('性能测试 CSV', 'K8 实测 55 次调用明细（被问细节时打开）', '用户 Downloads/_leq_perf_test_databricks.csv'),
]
r = write_rows(ws, 3, ['材料', '用途', '位置'], rows_m)
r += 1
ws.cell(r, 1, '关键数字速查').font = Font(bold=True, size=12)
rows_q = [
    ('机构', '14 税号 ↔ 14 Company Code（CN10~CN57）1:1，含乐企平台编号三列合一'),
    ('票种', '19 种全归集（样例是删减版不能定范围）；请求 fplx 与票面 fppzDm 是两套码表'),
    ('量级', '≤100w 张/年；CN10 实测单日峰值 1147 张（82 普票 999 张仍单包<2000）'),
    ('性能', 'p50=789ms / p95=981ms / 并发 8 零限流 / 冷启动首调 32.6s / 压缩比≈5:1（b64 24KB→JSON 118KB）'),
    ('增量窗口', 'gjrq 仅当天~前 7 天，错过=永久缺口 → 每日 2 次调度+ops 台账补偿；returncode 04=查无数据正常空码'),
    ('主键', 'inv_key=发票号码+购方税号（纸质含代码）；T&E unique_key 不含税号需映射补齐'),
    ('敏感', '身份证号等不落地：乐企解码后落盘前过滤 + 历史 Excel 客户删值保留表头，双重保险'),
    ('税率', '接口=0.06 小数 / Excel="3%"文本 → slv_num+slv_raw 双列标准化'),
    ('占用判定输入', 'T&E：approval_status（已退回(拒绝)=释放）+ payment_status + updated_at + match 表（1票1费/多票1费/1票多费）'),
    ('landing 落位', 'abfss://landing-zone@…/：手工=manual/invoice_intelligence_hub/initial_data、程序=system/invoice_intelligence_hub'),
    ('工时与节点', '上线前 22~28 人天 + 上线后 8，总 30~36；11.15 上线节点'),
    ('诚实边界', '未验证：>2000 张多包循环；"规则通过"≠承重认证式的合规承诺——税检规则口径仍以评审确认为准'),
]
write_rows(ws, r + 1, ['主题', '口径（一句话）'], rows_q)

wb.save(OUT)
print(f'OK: {OUT}')
print(f"sheets: {wb.sheetnames}")
