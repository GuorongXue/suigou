"""发票池 V3 交付物共用模型；不修改已确认的 DDL。"""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from _build_detail_design import load_tax_rules


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / '02-我方产出'
VERSION = 'V3.0'
WORD_PATH = OUTPUT / '艺康发票池-整体架构设计方案-V3.0.docx'
PPT_PATH = OUTPUT / '艺康发票池-整体架构设计汇报-V3.0.pptx'
DRAWIO_PATH = OUTPUT / '艺康发票池-整体架构与流程-V3.0.drawio'
IMAGE_DIR = OUTPUT / '图表' / '整体架构-V3.0'
OVERVIEW_PATH = OUTPUT / '艺康发票池-整体架构总览-V3.0.png'
DDL_PATH = OUTPUT / '艺康发票池-建表DDL草案-v0.sql'
NOTE_PATH = '发票池/艺康发票池-新方案讨论记录.md'
PRESERVED = '沿用已确认定义'
PROPOSED = '新增建议，待确认'
CONTROL = '控制能力，优先复用'


def object_row(identifier, layer, name, title, grain, writer, purpose, update, status=PRESERVED):
    return dict(id=identifier, layer=layer, name=name, title=title, grain=grain,
                writer=writer, purpose=purpose, update=update, status=status)


OBJECTS = [
    object_row('O01', 'DWD', 'iih_invoice_header', '统一发票头', '统一发票键对应的票头', 'WF-B', '三源共用的票面事实，不重复累计金额', '按已确认键与归并规则更新；完整性核对后供消费'),
    object_row('O02', 'DWD', 'iih_invoice_item', '统一发票明细', '发票的一条实际货物/服务明细', 'WF-B', '支持项目、金额与行级税检', '头子关联核对；禁止把三源明细简单拼接'),
    object_row('O03', 'DWD', 'iih_invoice_ext', '统一业务要素', '发票的某类业务要素记录', 'WF-B', '容纳建筑、运输等异构字段与安全扩展', '沿用原类型与字段定义，不把非适用要素补成事实'),
    object_row('O04', '状态历史', 'iih_invoice_status_chain', '官方状态历史', '发票的官方状态有效区间', '约定的状态处理入口', '保留官方状态变更，不存业务占用', '原定义及地址保持；主动刷新范围另行确认'),
    object_row('O05', 'DWS相关', 'iih_occupy_request', '业务请求明细', '调用批次内的请求票/业务单据', '获授权的调用方', '传递业务上下文与票清单', '就绪后消费；补查输入不足见 P-13'),
    object_row('O06', 'DWS相关', 'iih_occupy_result', '当次占用判定', '某次请求的一张票', 'WF-C', '保存当时判断与占用证据，不充当当前占用表', '重试按原请求恢复；历史含义不随释放覆盖'),
    object_row('O07', 'DWS相关', 'iih_tax_check_hit', '税检规则证据', '发票/检查批次/规则/轨道', 'WF-B 规则实现', '保存规则检查证据，支持解释与审计', '绑定完成与有效性控制；无命中不代表已检查'),
    object_row('O08', 'DWS相关', 'iih_check_log', '检查结果流水', '一次检查的安全结果', '对应检查入口', '区分查重、验真、税检结果', '仅允许的证据；接口成功不等于验真通过'),
    object_row('O09', 'REF', 'iih_ref_org', '机构配置', '税号/Company Code/平台编号', '获授权的配置维护', '匹配请求机构、限定归属', '不在报文或日志中暴露秘密'),
    object_row('O10', 'REF', 'iih_ref_fplx', '票种映射', '请求码/票面码/来源票种映射', '获授权的配置维护', '避免三套票种编码直接等值使用', '未知映射显式返回，不猜测归类'),
    object_row('O11', 'REF', 'iih_ref_tax_rule', '合规规则', '规则及采购/T&E默认处置', '获授权的规则维护', '14 项规则的适用与处置依据', '规则谓词及规则11动作仍按确认版本执行'),
    object_row('O12', 'REF', 'iih_ref_result_code', '业务结果码', '业务结论与上游处置', '获授权的配置维护', '统一表达，不混同接口返回码', '总体码不能掩盖分项未完成'),
    object_row('O13', 'REF', 'iih_ref_tax_rate', '税率参考', '分类编码/机构/适用区间', '获授权的参考数据维护', '支撑规则1的适用税率判断', '全量覆盖及税率/征收率适用规则需确认'),
    object_row('O14', 'OPS', 'iih_ops_ingest_batch', '乐企采集台账', '税号/票类/归集日/包号', 'WF-A', '断点、计数和缺口补偿依据', '安全数据成功后登记；新增控制字段须另批'),
    object_row('O15', 'OPS', 'iih_ops_file_registry', '文件登记台账', '一个文件的登记记录', 'WF-D', '防重复投放、记录解析和对账', '修订先区分补充或替换；处理版本由获批控制契约承载'),
    object_row('N01', 'STG', 'iih_stg_leqi_record', '乐企安全记录', '一次取得的一张来源票记录', 'WF-A / WF-C 接口适配', '共用增量与单张回查入口，支持下游重跑', '保留获取方式和请求关联；单张不伪造包号', PROPOSED),
    object_row('N02', 'STG', 'iih_stg_excel_row', 'Excel 安全行记录', '文件/sheet/原始行', 'WF-D', '保存实际安全字段值和来源定位', '识别票头/项目/要素/合计；文件修订另设范围', PROPOSED),
    object_row('N03', 'CSTG', '', '乐企票头标准表', '一条乐企来源票头', 'WF-B 标准化', '统一票头字段、类型、机构和票种', '按来源批次处理，保留来源身份', PROPOSED),
    object_row('N04', 'CSTG', '', '乐企明细标准表', '一条实际 hwxx 明细', 'WF-B 标准化', '展开并规范项目、数量、税率和金额', '不对业务字段简单 DISTINCT', PROPOSED),
    object_row('N05', 'CSTG', '', '乐企业务要素标准表', '某来源票的一条适用要素', 'WF-B 标准化', '统一特定业务类型及安全字段', '不按每一种要素再拆一套表', PROPOSED),
    object_row('N06', 'CSTG', '', 'Excel 票头标准表', '一条有效来源票头', 'WF-B 标准化', '识别基础信息并统一字段', '合计/说明不是发票记录', PROPOSED),
    object_row('N07', 'CSTG', '', 'Excel 明细标准表', '一条实际来源项目记录', 'WF-B 标准化', '按模板处理信息汇总等 sheet', '同票关联不能按行号硬拼', PROPOSED),
    object_row('N08', 'CSTG', '', 'Excel 业务要素标准表', '一条来源扩展记录', 'WF-B 标准化', '按票据标识关联适用要素', '保留文件及原始行定位', PROPOSED),
    object_row('N09', 'CSTG', '', 'T&E 发票标准化宽表', '一条来源发票记录', 'WF-B 直读并标准化', '规范现有宽表实际具有的票面信息', '不为对称补造明细；费用行不等于票面明细', PROPOSED),
    object_row('N10', 'DWS', '', '当前发票综合信息', '一张票的当前综合摘要', '统一投影维护入口（待定）', '提供票面/官方状态/分轨税检/验真/占用总览', '投影非占用裁决源；按领域归属更新', PROPOSED),
    object_row('N11', 'DWS', '', '请求综合结果', '调用方/批次/单据/请求项', 'WF-C', '上游直接读取本次分项及总体结论', '历史结果不被后续状态覆盖；发布前核对覆盖', PROPOSED),
    object_row('N12', 'DWS支撑', '', '当前占用及变更记录', '票/所有者/占用变更依据', 'WF-C 统一受控入口', '查询并写占用的权威依据', '当前态/事件合表或拆分待定；不能绕过受控入口', PROPOSED),
    object_row('N13', 'DWS支撑', 'iih_tax_check_run', '税检运行与完成记录', '票/轨道/依据版本/运行', '共用规则执行入口', '区分通过、命中、未执行、失败和不适用', '匹配票面/规则/参考版本后才可复用', PROPOSED),
    object_row('C01', 'OPS', '', '来源水位控制', '来源对象与处理范围', '对应处理 Job', '固定上界、晚到及独立对象变更捕获', '优先复用现有元数据；失败不提前推进', CONTROL),
    object_row('C02', 'OPS', '', '请求受理与批次控制', '调用方/批次/请求摘要', 'WF-C', 'READY、执行、失败、结果覆盖与幂等', '技术成功、业务通过与占用成功分开', CONTROL),
    object_row('C03', 'OPS', '', '发布与完成控制', '处理批次/模型范围', 'WF-B / 约定发布入口', '避免跨表半成品对外可见', '在不改原表定义下给出具体发布协议', CONTROL),
]
BY_ID = {row['id']: row for row in OBJECTS}

JOBS = [
    ('WF-A', '乐企定时采集', 'T+1 与窗口内补偿', '14税号×19票类，按 packagecount 取包；内存过滤后入安全 STG', 'N01、O14', '只做接入；缺票单张不等待次日日批'),
    ('WF-B', '标准化、整合与合规', '就绪批次、T&E独立变化、缺票定向批次', 'CSTG实体标准化 → DWD同票整合 → 适用14项合规 → 发布', 'N03~N09、O01~O03、O07、N13及发布依据', '定向范围处理；不覆盖占用，不反向等待正在运行的 WF-C'),
    ('WF-C', '共享查询并占用', '三端 Job 调用同一个共享 Job', '请求幂等、业务查重、有效验真/合规复用与补齐、提交占用、逐票结果', 'O06、O08、N11、N12及请求状态', '并发上限1并启用队列；写入占用成功后才返回取得占用'),
    ('WF-D', '历史 Excel 按需导入', '初始化、补录、修订文件', '登记摘要及范围、识别sheet、内存过滤、安全行入表、对账后交WF-B', 'N02、O15', '相同文件幂等；修订区分补充/替换，不覆盖整个池'),
    ('WF-E', '对账、告警与补偿', '定时及异常事件', '计划覆盖、行数/金额、来源差异、未完请求及失败范围核对', '补偿与审计记录；复用A/B/C/D入口', '不成为模型或占用旁路写入者'),
]

PENDING = [
    ('P-01', '安全来源承接', '安全STG粒度、允许字段、保留和接入元数据；新增对象须确认。', '我方/数据负责人'),
    ('P-02', '批次关联与幂等', '请求、来源记录、处理尝试与发布批次如何关联；恢复不能重复分配。', '我方'),
    ('P-03', '控制对象复用', '现有台账及企业元数据能否承接水位/请求/发布；不足另列扩展审批。', '我方/平台方'),
    ('P-04', '安全策略', '白名单、自由文本、未知结构、日志、权限及禁止值验证。', '安全/平台方'),
    ('P-05', '接口边界实测', '多包、同日追加、包稳定性、日期窗口、单张各票种返回与故障分支。', '接口方/我方'),
    ('P-06', '历史交接与修订', '文件覆盖范围、真实模板、合计对账、补充/替换及缺行语义。', '业务/数据方'),
    ('P-07', 'T&E更新', '同步就绪、独立触发、各对象变更轴、删除解绑、源版本及新鲜度。', 'T&E/平台方'),
    ('P-08', '整合与发布', '缺键、明细对齐、字段优先级、冲突与跨表完整发布。', '我方/业务方'),
    ('P-09', '可用与生命周期', '分轨可用门槛、规则11、预占/失败、部分成功、初始化、释放及人工审计。', '业务/三端'),
    ('P-10', '部署与总清单', '新增对象、物理地址、运行身份、资源、时限、告警责任及最终表数。', '我方/平台方'),
    ('P-11', 'CSTG正式对象', '采用实体落表；七表为候选，具体结构、来源粒度与更新方式另行评审。', '我方/架构方'),
    ('P-12', '历史策略适用', '通用规范与PEMDM主数据的SCD做法不同；不改既有状态历史定义。', '架构/业务方'),
    ('P-13', '缺票查验输入', '票种/开票日期/代码号码/条件金额与校验码的来源、格式、传递和缺值处理。', '三端/接口方'),
]

PATHS = [
    ('日常增量', 'WF-A 定时固定请求矩阵', '安全STG及计数就绪 → WF-B', 'DWS已发布数据；缺包窗口内补偿'),
    ('历史文件', 'WF-D 按文件与版本受理', '安全行与对账完成 → WF-B', '修订有范围；同文件同版本不重复'),
    ('T&E更新', '源同步完成衔接或WF-B独立调度，待定', '白名单固定范围 → CSTG/DWD', '不依赖乐企当天有新票；独立对象水位'),
    ('业务请求', '三端同一共享WF-C，显式启用排队', '本次查重/检查依据 → 权威占用提交', '逐票结果及批次完成，上游后续Task读取'),
    ('缺票补查', 'WF-C按票种校验P-13输入', 'checkInputInvoice → 安全STG → WF-B定向', '返回当前请求；不循环等待、不无界排队'),
    ('恢复补偿', 'WF-E核计划/台账/结果覆盖', '重走原受控入口', '已占未返恢复结果，不自动释放或再分配'),
]


def protection_hashes():
    paths = [DDL_PATH, OUTPUT / '艺康发票池-税检规则与结果码.xlsx']
    return {str(path): sha256(path.read_bytes()).hexdigest() for path in paths}


def validate_model():
    names = set(re.findall(r'CREATE TABLE IF NOT EXISTS\s+(\w+)', DDL_PATH.read_text(encoding='utf-8')))
    original = [row for row in OBJECTS if row['status'] == PRESERVED]
    assert len(original) == 15 and {row['name'] for row in original} == names
    assert len(BY_ID) == len(OBJECTS)
    assert all(not row['name'] or row['name'].startswith('iih_') for row in OBJECTS)
    assert sum(row['layer'] == 'CSTG' for row in OBJECTS) == 7
    assert sum(row['layer'] == 'STG' for row in OBJECTS) == 2
    assert sum(row['layer'] == 'DWD' for row in OBJECTS) == 3
    assert not any(row['name'] == 'iih_stg_te_invoice' for row in OBJECTS)
    assert [row[0] for row in JOBS] == ['WF-A', 'WF-B', 'WF-C', 'WF-D', 'WF-E']
    assert len(PENDING) == 13 and PENDING[-1][0] == 'P-13'
    rules = load_tax_rules()
    assert [rule['no'] for rule in rules] == list(range(1, 15))
    assert set([2, 11, 13] + [1, 3, 4, 5, 6, 12, 14] + [7, 8, 9, 10]) == set(range(1, 15))
    return dict(objects=dict(Counter(row['status'] for row in OBJECTS)), rules=len(rules), jobs=len(JOBS))


if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    print('PASS:', validate_model())
    print('PROTECTED:', protection_hashes())