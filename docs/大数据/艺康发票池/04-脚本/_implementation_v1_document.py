# -*- coding: utf-8 -*-
"""生成《艺康发票池-详细实施设计方案-V1.0.docx》。

依据：讨论记录 Q01~Q24（含 10-26 客户邮件确认 D-07 与运行拓扑决议 D-08）。
原则：原 15 表 DDL 冻结只读；新增对象标候选；4 处硬阻塞按统一插桩格式标注。
用法：python _implementation_v1_document.py [--verify]
"""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from _architecture_v3_model import (
    DRAWIO_PATH, IMAGE_DIR, OUTPUT, load_tax_rules, protection_hashes, validate_model,
)

DOC_VERSION = 'V1.0'
DOC_PATH = OUTPUT / ('艺康发票池-详细实施设计方案-' + DOC_VERSION + '.docx')

ENVIRONMENTS = [
    ('Unity Catalog', 'dev=cdp_dev / prod=cdp_prod', '两环境结构一致；本方案示例均写 dev，上线前按同构替换'),
    ('Schema 分层', 'stg / cstg / dwd / dws', '客户已有 schema 规范（Q14 决议：CSTG 实体落表）'),
    ('历史 Excel landing', 'dev=abfss://landing-zone@eclitscdpdatalaken301d.dfs.core.chinacloudapi.cn/\nprod=abfss://landing-zone@eclitscdpdatalaken301p.dfs.core.chinacloudapi.cn/', '客户 10-26 邮件确认（D-07）；上传责任人 Yuli，14 家按 Entity 文件夹、文件按期间命名'),
    ('T&E 物理表', 'cdp_dev.stg.te_r_report_header / te_r_report_item / te_r_invoice / te_r_support_attachment / te_r_invoice_report_item_match', 'v4.4 字典截图实证（dev）；prod 侧 catalog 与表名待确认，不据 dev 推定'),
    ('T&E 维护 Job', 'TE_Convert_structured_data（task 链 Convert→ETL），无 Schedule', 'v4.4 截图实证；触发链在 T&E 侧，推模式契约见 P-15'),
    ('税率参考源', 'digital_invoice_tax_classification_code_mapping / digital_invoice_product_tax / digital_invoice_tax_authority_rate_product', '三表无显式外键，连通关系待客户确认（P-14）；税率值仅在 tax_authority_rate_product.tax_percentage'),
]

SOURCES = [
    ('乐企 7 天增量', '已确认', 'WF-A', 'N01 乐企安全记录（STG）', 'getIncreInvDownApply 按 packagecount 取包；T+1 归集日 + 7 天窗口补偿'),
    ('历史 Excel', '已确认（P-06 剩 3 项）', 'WF-D', 'N02 Excel 安全行（STG）', '路径 / 责任人 / 时间 / 文件组织已确认；模板角色、合计对账、修订语义待定'),
    ('T&E', '已确认（P-15 契约待签）', 'T&E Job 完成后推送调用 WF-B', 'N09 直读 te_r_* 标准化（CSTG）', '白名单直读，不复制五表副本；推送传来源标识 + 增量水位'),
    ('直采（预留）', '未开发', '沿用来源注册模式', 'CSTG 预留扩展位，不提前建空表', '接入时按 T&E 同款契约注册：标准化表 + 推送调用 + 传参'),
    ('间采（预留）', '未开发', '沿用来源注册模式', 'CSTG 预留扩展位，不提前建空表', '同上；本方案不为其设计具体字段'),
]

WF_SPECS = [
    dict(
        code='WF-A', name='乐企增量采集', chapter='5',
        position='唯一的乐企批量接口采集入口，产出安全 STG 与包级台账；只做接入，不更新整合票面。',
        attrs=[
            ('触发', '每日定时（T+1 查询前一天归集日期，非开票日期）；7 天窗口内缺口补偿运行'),
            ('并发', 'max_concurrent_runs=1；补偿运行与日批同队列'),
            ('输入', 'O09 机构配置（14 税号）、O10 票种映射（19 请求票类）、O14 台账（断点）'),
            ('输出', 'N01 乐企安全记录、O14 包级台账；完成后链式触发 WF-B(source=leqi)'),
        ],
        steps=[
            ('1', '生成请求矩阵', '14 税号 × 19 票类 × 归集日 → 请求清单；已在台账登记成功的组合跳过', '配置缺失即中止并告警，不猜税号或票类'),
            ('2', '调接口取包', '每组合按首包返回的 packagecount 循环取完 → 原始载荷（仅内存）', '单包重试 3 次后登记缺口，不阻塞其余组合；接口整体不可用告警并留给补偿窗口'),
            ('3', '内存解析过滤', 'base64/gzip 解码 → 白名单字段提取 → 禁止值过滤 → 安全记录集', '发现禁止值中止该包并安全告警；未过滤内容禁止落盘 / 缓存 / 入日志'),
            ('4', '写入安全 STG', '按 归集日+税号+票类+包号 幂等覆盖写 N01', '写失败该包不登记台账，重跑覆盖同范围'),
            ('5', '登记台账', 'O14 记录包级计数与状态（空结果与失败分别记录）', '台账登记在数据落盘成功之后，不提前'),
            ('6', '范围对账', '请求矩阵 vs 台账覆盖 → 缺口清单', '窗口内缺口进补偿；窗口外移交 WF-E 登记处理'),
            ('7', '触发 WF-B', '传参 source=leqi、batch_ref=归集日水位、mode=incremental', '触发失败告警；WF-B 可由调度兜底拉起，不静默丢批'),
        ],
        notes=['幂等键 = 归集日+税号+票类+包号；重跑覆盖同范围，不重复累计。',
               '缺票单张回查不在本 Job（见 WF-F）；按需请求没有增量包语义，不混入包级台账。'],
    ),
    dict(
        code='WF-D', name='历史 Excel 按需导入', chapter='6',
        position='初始化、补录与修订文件的受理入口；文件登记防重、安全行入表、对账后交 WF-B 统一加工。',
        attrs=[
            ('触发', '按需（上传通知 / 人工发起）；上传时间 = 7 天增量接口数据收集前，等客户通知启动（D-07）'),
            ('并发', 'max_concurrent_runs=1，按文件顺序处理'),
            ('输入', 'landing 容器（dev 301d / prod 301p）；O15 文件登记台账'),
            ('输出', 'N02 Excel 安全行、O15 登记与对账记录；完成后触发 WF-B(source=excel)'),
        ],
        steps=[
            ('1', '扫描 landing', '列出新文件；从路径解析 Entity（文件夹名，如 CN10）、从文件名解析声称期间', '解析失败的文件登记为待人工确认，不猜测归属'),
            ('2', '防重登记', '计算文件 sha256，与 O15 比对；新文件登记 received 状态', '同 sha 同路径跳过并记录；同名不同 sha 按修订版本登记（语义待 P-06）'),
            ('3', 'Sheet 识别', '区分基础信息 / 项目 / 业务要素 / 合计 / 说明；项目级字段在信息汇总表', '未识别的 sheet 留痕跳过，不按行号硬拼'),
            ('4', '内存过滤入表', '白名单字段 → N02 安全行（保留文件 / sheet / 原始行定位）', '禁止值处理同 WF-A 步骤 3'),
            ('5', '文件内对账', '行数核对；声称期间 vs 实际行日期范围；合计核对（口径待 P-06）', '对账不平登记差异并阻断该文件交接，不带病下传'),
            ('6', '交接触发', '更新 O15 状态 → 触发 WF-B(source=excel, batch_ref=文件批次)', '触发语义同 WF-A 步骤 7'),
        ],
        notes=['衔接要求（D-07）：历史覆盖截止日 = 增量起始日 − 1，启动通知时显式登记，由 WF-E 验证无缝隙；重叠期由同票归并幂等吸收。',
               '期间命名是声称范围（202601-202604 为示例），以内容对账为准，不假定固定跨度。'],
    ),
    dict(
        code='WF-B', name='统一加工（CSTG/DWD/DWS）', chapter='7',
        position='全架构唯一的标准化、同票整合、合规检查与 DWS 发布实现；多触发方共用同一实现，严禁各端复制加工逻辑。',
        attrs=[
            ('触发（四入口）', '① 每日批：WF-A 完成后链式；② WF-D 文件对账完成后；③ T&E Job 完成后推送调用（P-15 契约）；④ WF-F 缺票定向批次'),
            ('参数契约', 'source ∈ {leqi, excel, te, backfill} + batch_ref（水位 / 文件批次 / 票键集合）+ mode ∈ {incremental, targeted}'),
            ('并发', 'max_concurrent_runs=1 并显式启用排队；后到触发排队执行，不并行跑后段'),
            ('输出', 'CSTG N03~N09、DWD O01~O03、证据 O07/N13、投影 N10、发布控制 C03'),
        ],
        steps=[
            ('1', '受理与范围锁定', '按 source+batch_ref 经 C01 水位确定本批输入范围', '范围为空直接完成登记，不空转全池'),
            ('2', '前段：按来源标准化', 'leqi→N03/N04/N05；excel→N06/N07/N08；te→白名单直读 cdp_dev.stg.te_r_* 写 N09；backfill→N03~N05 单票范围', '标准化失败记录该来源批次失败，不污染其他来源；直采 / 间采未来在此注册分派'),
            ('3', '后段：DWD 同票归并', '按已确认业务键匹配比较补充，核对头子关系与金额 → O01/O02/O03', '缺键、冲突、优先级规则见 P-08；不让后到记录无条件覆盖'),
            ('4', '适用规则预检', '14 项按票头 / 明细 / 要素三组执行；证据入 O07，运行与版本入 N13', '规则 1 等 P-14 税率三表关系确认后启用；未执行与不适用分别登记，不默认通过'),
            ('5', 'DWS 投影更新', '按字段归属更新 N10 当前发票综合信息', '只更新本批涉及票；不整行覆盖 WF-C 维护的占用字段'),
            ('6', '发布控制', 'C03 核对头 / 明细 / 扩展 / 检查结果对应范围完整后发布', '失败批次不发布不推水位；消费者不读半批'),
            ('7', '完成登记', '推进 C01 水位；targeted 批次回写 WF-F 任务引用', '占用状态不在本 Job 写，缺票结果由 WF-C/WF-F 闭环'),
        ],
        notes=['增量幂等：后段只处理本批新到安全行，重跑同 batch_ref 覆盖同范围——这是"每次触发都完整跑 WF-B"不产生重复检查与成本失控的前提（D-08）。',
               '推模式下仍保留新鲜度自检兜底（Jobs Runs API / etl_date 水位），T&E 推送缺席超过阈值时告警（P-07）。',
               '不反向等待正在运行的 WF-C，防止循环等待。'],
    ),
    dict(
        code='WF-C', name='共享查询并占用', chapter='8',
        position='三端（T&E / 直采 / 间采）调用的唯一占用裁决入口；同步排队完成查询、检查复用与占用提交，秒级返回逐票结果。',
        attrs=[
            ('触发', '三端各自 Job 内以 Run Job task 调用同一个共享 Job（Q18 决议）'),
            ('并发', 'max_concurrent_runs=1 并显式启用排队；顺序按实际执行，不承诺业务时间排序'),
            ('输入', 'O05 请求明细（调用方 / 单据 / 批次 / 票清单）、O09 授权、N12 权威占用、N13 检查有效性'),
            ('输出', 'N12 占用写入、O06 当次判定、N11 请求综合结果、N14 缺票任务登记'),
        ],
        steps=[
            ('1', '受理与幂等', 'C02 核对批次摘要；同请求重试恢复既有受理，不重复分配', '同批次不同内容拒绝或按明确版本处理，不隐式覆盖'),
            ('2', '授权核验', '调用方身份 × 机构授权（O09），不任意声明他方机构', '越权请求整批拒绝并审计'),
            ('3', '业务查重', '批内同票不同单据控制 + 与既有有效占用比对（N12）', '存在他方有效占用保留原关系，本票返回不可用'),
            ('4', '检查有效性复用', '票面 / 验真 / 合规结论按 N13 版本匹配复用；缺项或失效走补检（复用 WF-B 实现）', '未知、缺证、未执行不默认可用'),
            ('5', '缺票分流', '池内未命中 → 校验 P-13 输入齐备性 → 写 N14 缺票任务表', '本票返回"未命中、已登记回查"；输入不全标记待补，不编造票种 / 日期'),
            ('6', '占用提交', '符合当前轨道可用规则（门槛 P-09）→ 写 N12 权威占用', '返回取得占用时池内已是已占用；写失败该票返回失败，不半提交'),
            ('7', '结果发布', 'O06 逐票判定 + N11 批次结果，完整后发布供上游后续 Task 读取', '占用已提交但结果发布失败 → 恢复结果，禁止重新分配或自动释放'),
        ],
        notes=['平台 Job 成功 ≠ 业务全部通过 ≠ 占用已提交，三个条件分别判定；父 Job 后续失败不自动释放（释放权限与条件见 P-09）。',
               '串行不是多表事务：批内每票的占用提交独立生效，部分成功契约在 N11 分项表达。'],
    ),
    dict(
        code='WF-F', name='缺票定向回查', chapter='9',
        position='异步消费缺票任务表，单票调乐企接口回查并复用主链入池；与 WF-C 分离，使乐企接口故障不拖垮占用服务（D-08）。',
        attrs=[
            ('触发', '默认建议：定时轮询 N14 任务表（初始间隔 10 分钟，可配）；事件式触发为演进项——两案待拍板（P-16）'),
            ('并发', 'max_concurrent_runs=1；单票请求可在 Job 内有界并行'),
            ('输入', 'N14 待处理任务（含 P-13 契约输入：票种 / 开票日期 / 代码号码 / 条件金额校验码）'),
            ('输出', 'N01 安全记录（单张模式）、WF-B targeted 批次、N14 任务状态闭环'),
        ],
        steps=[
            ('1', '取任务', '读 N14 status=registered 且 attempt<上限 的任务', '超上限任务转死信并告警，不无限循环'),
            ('2', '输入校验', '按票种校验 P-13 要求的字段齐备与格式', '缺输入标记 invalid_input 待补，不调接口、不猜字段'),
            ('3', '单票回查', 'checkInputInvoice 组装要素调用，内存解析过滤 cyjgxx', '查无 / 超时 / 业务否定分别记录，查无不算失败'),
            ('4', '安全入池', '写 N01（记录获取方式与请求关联；不伪造归集日期与包号）', '安全过滤同 WF-A 步骤 3'),
            ('5', '定向加工', '触发 WF-B(source=backfill, mode=targeted, 票键集合)', '定向批次排队执行，不重扫全池'),
            ('6', '状态闭环', '更新 N14：succeeded / no_result / timeout / invalid_input / failed + 尝试计数', '完成时间与结果引用可追溯'),
            ('7', '端侧衔接', '三端按约定二次查询（或通知机制，契约与 P-13 一并约定）', '调用端首轮拿不到即时结果是本设计的明确契约，不隐瞒'),
        ],
        notes=['安全入池不等于检查通过：合规失败的真实票面保留在池中，不为"池内都是好票"而丢弃。',
               '次日增量重逢同票时按已确认键更新，不新增第二张业务票，不清除已登记占用。'],
    ),
    dict(
        code='WF-E', name='对账、告警与补偿', chapter='10',
        position='横向核对计划 / 台账 / 模型 / 请求结果，发现缺口后重走各受控入口补偿；自身不写模型、不碰占用。',
        attrs=[
            ('触发', '每日定时 + 异常事件'),
            ('核对范围', '乐企计划覆盖、Excel 衔接、分层行数金额、未完请求、回查死信'),
            ('补偿原则', '重走 WF-A/B/C/D/F 原受控入口；不独立写 DWD、不绕过 N12 修占用状态'),
            ('输出', '差异清单、补偿调度记录、告警'),
        ],
        steps=[
            ('1', '采集覆盖核对', '请求矩阵 vs O14 台账：缺组合 / 缺包 / 空结果异常聚集', '窗口内调 WF-A 补偿；窗口外登记人工决策'),
            ('2', '衔接核对', '历史 Excel 覆盖截止 = 增量起始 − 1（D-07）；O15 声称期间 vs 实际范围', '缝隙 / 重叠告警并给出责任来源'),
            ('3', '分层对账', 'STG→CSTG→DWD 行数与金额口径核对，差异定位到来源批次', '差异批次冻结发布标记，交 WF-B 重跑'),
            ('4', '请求扫描', 'C02 未完请求、已提交占用但结果未发布（恢复结果不释放）', '恢复走 WF-C 幂等重试路径'),
            ('5', '回查治理', 'N14 死信、超期未处理、invalid_input 积压统计', '积压超阈值告警，输入缺口反馈三端'),
        ],
        notes=['"规则通过 / 对账平"不等于承重认证式的业务验收；验收证据链单独按第 14 章组织。'],
    ),
]

RULE_GROUPS = [
    ('票头组', '2、11、13', 'O01 统一票头', 'WF-B 步骤 4 预检；WF-C 复用有效结论'),
    ('明细组', '1、3、4、5、6、12、14', 'O02 统一明细', '同上；规则 1 待 P-14 税率三表关系后启用'),
    ('业务要素组', '7、8、9、10', 'O03 统一业务要素', '仅对适用票种 / 业务类型执行，不适用显式登记'),
]

PENDING_V1 = [
    ('P-06', '历史 Excel 交接', '部分销项：路径 / 责任人（Yuli）/ 时间 / 文件组织已确认（D-07）。剩余：模板角色、合计对账口径、相同文件重跑与修订替换语义。', '业务/数据方', 'WF-D 步骤 2/5'),
    ('P-07', 'T&E 就绪与新鲜度', '触发机制已由推模式承接（D-08→P-15）；保留新鲜度自检兜底的阈值与告警口径待定。', 'T&E/我方', 'WF-B 注意事项'),
    ('P-08', '整合与发布', '缺键、明细对齐、字段优先级、冲突与跨表完整发布规则。', '我方/业务方', 'WF-B 步骤 3/6'),
    ('P-09', '可用与生命周期', '分轨可用门槛、规则 11 处置、预占/失败、部分成功、存量占用初始化、释放权限与审计。', '业务/三端', 'WF-C 步骤 6 与阶段 S3'),
    ('P-13', '缺票查验输入契约', '票种/开票日期/代码号码/条件金额校验码的来源、格式、传递与缺值处理；端侧二次查询交互契约一并约定。', '三端/接口方', 'WF-C 步骤 5、WF-F 步骤 2/7'),
    ('P-14', '税率三表关系', 'mapping（无税率列）×product_tax（优惠/零税率标识）×tax_authority_rate_product（唯一税率值）三表无显式外键；连通关系与同步任务待客户下周确认；5 个口径问题（形态/汇总项/免税零税率/19 位匹配/标签 04-11-17）开放。确认后单列 iih_ref_tax_rate 变更提案。', '客户（娇娇/金华）', '第 11 章规则 1'),
    ('P-15', 'T&E 推送契约（跨团队）', 'T&E Job 末尾新增调用 WF-B 的步骤及传参（来源标识+增量水位/批次范围）；现有 Job 只有 Convert→ETL 两个 task，需 T&E 团队确认改造。直采/间采未来沿用同一注册契约。', 'T&E 团队/我方', 'WF-B 触发入口 ③'),
    ('P-16', '回查触发频率', '事件式（来一条跑一条）vs 攒批定时（初始 10 分钟）；影响三端等待体验与乐企接口调用频度。本方案默认按定时轮询实现，事件式为演进项。', '三端/我方', 'WF-F 触发'),
]

STAGES = [
    ('S1 接入基础', '环境与权限、原 15 表建表（已批 DDL）、N01/N02 安全 STG、O14/O15 台账、WF-A、WF-D', '无硬阻塞，可立即开工', '乐企一天真实增量 + 一份历史文件入 STG，台账与对账证据齐'),
    ('S2 加工链', 'CSTG 七表、DWD 归并、13 项规则（除规则 1）、O07/N13 证据、C01/C03 控制、WF-B 四入口', 'P-08 可边实现边评审；规则 1 等 P-14', '三来源金样本走通 STG→CSTG→DWD→检查→发布，重跑幂等证据'),
    ('S3 占用服务', 'N10/N11/N12、WF-C、三端 Run Job 衔接', 'P-09 可用门槛与存量占用初始化必须先确认', '两端同票 / 重试 / 已占未返场景全过；排队可观察'),
    ('S4 缺票回查', 'N14 任务表、WF-F、checkInputInvoice 适配、端侧二次查询契约', 'P-13 / P-16 确认后开工', '一张缺票金样本：登记→回查→入池→检查→占用→返回全链证据'),
    ('S5 对账验收', 'WF-E、监控告警、安全正负向、验收矩阵执行', '依赖 S1~S4 产物', '第 14 章验收域逐条留痕；衔接日核对通过'),
]

KEY_PHRASES = [
    'WF-F', 'max_concurrent_runs=1', 'source=leqi', 'mode=targeted',
    'cdp_dev.stg.te_r_report_header', 'eclitscdpdatalaken301d', 'eclitscdpdatalaken301p',
    'TE_Convert_structured_data', 'P-14', 'P-15', 'P-16',
    '未命中、已登记回查', '历史覆盖截止日 = 增量起始日 − 1',
    'tax_authority_rate_product', '来源注册模式', '增量幂等',
]


def build():
    validate_model()
    document = Document()
    document.core_properties.title = '艺康发票池详细实施设计方案 ' + DOC_VERSION
    document.core_properties.author = '上北智信'
    document.core_properties.subject = '六 Workflow 实施规格、来源接入契约、插桩清单与阶段计划'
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
    header.text = 'ECOLAB  /  发票池数据端  /  详细实施设计'
    header.runs[0].font.size = Pt(8.5)
    footer = document.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run(DOC_VERSION + '  实施设计稿  |  ').font.size = Pt(8.5)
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
                    current_paragraph.paragraph_format.space_before = Pt(3)
                    current_paragraph.paragraph_format.space_after = Pt(3)
                    current_paragraph.paragraph_format.line_spacing = 1.08
                    for run in current_paragraph.runs:
                        run.font.size = Pt(size)
                        run.bold = row_index == 0
        return current

    # 封面
    paragraph('ECOLAB  /  数据端实施设计', True).paragraph_format.space_after = Pt(35)
    cover = document.add_paragraph()
    cover.add_run('发票池\n详细实施设计方案').font.size = Pt(30)
    paragraph(DOC_VERSION + '  |  六 Workflow 规格、来源契约与阶段计划', True)
    paragraph('本方案在 V3.0 整体架构（评审稿）基础上，把已确认决议落到可实施深度：五来源接入契约、WF-A~WF-F 六个 Workflow 的触发 / 步骤 / 幂等 / 恢复规格、十四项规则执行位置与阶段计划。四处依赖客户答复的内容按统一插桩格式标注，答复后发布 V1.1。')
    table(['本版口径', '说明'], [
        ('设计基线', 'Q01~Q24 已确认决议（含 10-26 客户邮件确认 D-07、运行拓扑决议 D-08）；对象编号沿用 V3.0 模型'),
        ('固定对象', '原 15 张 iih_ 表名称、字段定义和用途冻结（D-04）；iih_ref_tax_rate 的修订待 P-14 后单列变更提案'),
        ('插桩约定', 'P-13 / P-14 / P-15 / P-16 四处硬阻塞标注"依赖谁、影响哪节"；插桩不阻塞 S1/S2 阶段开工'),
        ('诚实边界', '本版未执行实际部署与生产 API 调用；"设计完成"不等于验收通过，验收证据链见第 14 章'),
    ], [3.2, 14.2])

    title('1  文档目的与使用方式')
    paragraph('给实施团队一份可以直接开工的规格：每个 Workflow 讲清触发、参数、步骤、失败处理与幂等恢复；每张表讲清写入责任。与 V3.0 的分工：V3.0 回答"为什么这样分层分 Job"，本方案回答"每个 Job 具体怎么跑、出错怎么办、什么顺序建"。')
    for subtitle, detail in [
        ('读者', '实施与评审双用途：客户按第 13 章逐项答复插桩；实施团队按第 15 章阶段顺序开工，S1/S2 不需要等待任何插桩。'),
        ('与 V3.0 的关系', '对象清单（O01~O15 / N01~N13 / C01~C03）与总览图沿用 V3.0；本方案新增 N14 缺票回查任务表候选与 WF-F，均标"新增建议，待确认"。'),
        ('版本推进', '客户答复 P-14（税率三表关系）与 P-15（T&E 推送契约）后发布 V1.1，补齐规则 1 实现与 T&E 触发联调细节。'),
    ]:
        document.add_heading(subtitle, level=2)
        paragraph(detail)

    # 第 2 章：A3 横向总览
    setup(document.add_section(WD_SECTION.NEW_PAGE), landscape=True)
    title('2  总体架构（沿用 V3.0 总览）', page=False)
    paragraph('绿色实线为数据流，蓝色虚线为作业调用或就绪控制，橙色为缺票回流。本方案在此图基础上补充两点运行口径（见第 7、9 章）：WF-B 四入口推模式触发与并发控制；缺票回查拆分为独立的 WF-F。')
    image = IMAGE_DIR / 'overview.png'
    picture = document.add_picture(str(image), width=Cm(38.5))
    picture._inline.docPr.set('descr', 'drawio:overview|sha256=' + sha256(DRAWIO_PATH.read_bytes()).hexdigest())
    caption = paragraph('图源：' + DRAWIO_PATH.name + ' / 总体架构与两类流向（V3.0）')
    caption.runs[0].font.size = Pt(8)
    setup(document.add_section(WD_SECTION.NEW_PAGE))

    title('3  环境与物理落位', page=False)
    paragraph('以下为当前已确认或已实证的落位事实；"待确认"项不据 dev 推定 prod。')
    table(['项', '取值', '依据与边界'], ENVIRONMENTS, [3.0, 7.6, 6.8], size=8.8)

    title('4  数据来源与接入契约（五来源）')
    paragraph('来源口径按 D-08 确认为五个：历史 Excel、乐企 7 天增量、T&E、直采（预留）、间采（预留）。直采 / 间采是"来源 + 消费"双角色预留：消费侧走 WF-C 共享调用，来源侧按来源注册模式接入——注册内容 = CSTG 标准化表 + 推送调用 WF-B 的契约 + 传参约定，T&E 是第一个实现。预留不建空表、不写死字段。')
    table(['来源', '状态', '接入方式', '首个落位', '契约要点'], SOURCES, [2.4, 3.0, 3.6, 4.0, 4.4], size=8.5)
    paragraph('新增对象候选：N14 缺票回查任务表（建议名 iih_ops_backfill_task，待批）。字段候选：任务标识、来源请求引用（调用方 / 批次 / 请求项）、P-13 契约输入（票种 / 开票日期 / 代码号码 / 条件金额校验码）、状态、尝试计数、登记 / 完成时间、结果引用、错误摘要。命名遵守 iih_ 约定，批准前不建表。')

    for spec in WF_SPECS:
        title(spec['chapter'] + '  ' + spec['code'] + '  ' + spec['name'])
        paragraph(spec['position'])
        document.add_heading('运行属性', level=2)
        table(['属性', '约定'], spec['attrs'], [3.2, 14.2], size=9)
        document.add_heading('执行步骤', level=2)
        table(['步骤', '动作', '输入 → 输出', '失败处理'], spec['steps'], [1.1, 2.9, 7.0, 6.4], size=8.5)
        document.add_heading('幂等与边界', level=2)
        for note in spec['notes']:
            bullet = document.add_paragraph(style='List Bullet')
            bullet.add_run(note)

    title('11  十四项规则执行设计')
    paragraph('规则在 WF-B 步骤 4 对同版整合票面预检，WF-C 按 N13 版本复用有效结论、缺项补检；两处共用同一实现。分轨处置（采购禁止 / T&E 提示）与规则 11 动作映射按已确认规则种子执行。')
    table(['分组', '规则号', '检查对象', '执行位置与状态'], RULE_GROUPS, [2.4, 4.0, 3.6, 7.4], size=9)
    document.add_heading('规则 1 插桩（P-14）', level=2)
    paragraph('规则 1（分类编码 × 允许税率）的参考数据从单表派生改为三表关联：digital_invoice_tax_classification_code_mapping 提供编码 / 机构 / 汇总项 / 不征税 / 差额征税 / 特定要素标签（无税率列），digital_invoice_product_tax 提供编码到优惠政策与零税率标识（无税率列），digital_invoice_tax_authority_rate_product.tax_percentage 是唯一税率数值。三表无显式外键，连通关系与同步任务待客户下周确认；读取须过滤 is_del 并处理 version / etl_date 快照语义。确认前规则 1 不启用、不编造 allowed_rates；确认后单列 iih_ref_tax_rate 变更提案并发布 V1.1。')

    title('12  安全与权限实施要点')
    for subtitle, detail in [
        ('首次持久化前过滤', '未过滤内容只在接入任务有界内存解析，禁止进入 DataFrame 缓存、临时文件、任务参数和日志；base64/gzip 不是加密。合成禁止值样本纳入 S1 验收。'),
        ('白名单与未知结构', '乐企 / Excel / T&E 均按白名单字段提取；未知字段、自由文本与异常嵌套留痕拒绝，不静默透传。'),
        ('写入授权', '每张表唯一受控写入入口（第 4~10 章写入责任）；N12 权威占用只允许 WF-C 写，WF-E 补偿也必须走原入口。'),
        ('调用授权', 'WF-C 按调用方身份 × 机构授权核验（O09），越权整批拒绝并审计；服务视图按身份授权，不裸开底表。'),
        ('凭据管理', '接口凭据走 Databricks Secret Scope，不落配置文件与日志；台账与结果表不保存请求明文载荷。'),
    ]:
        document.add_heading(subtitle, level=2)
        paragraph(detail)

    title('13  待确认事项与插桩清单')
    paragraph('下表是 V1 发布时点的全部开放项与状态。P-01~P-05、P-10~P-12 沿用 V3.0 清单原文（本表不重复），此处列出有状态变化或新增的条目。业务口径由相关方确认；幂等、发布、权限、恢复由我方先给方案再评审。')
    table(['编号', '事项', '当前状态与确认内容', '责任方', '影响章节'], PENDING_V1, [1.2, 2.7, 8.1, 2.4, 2.9], size=8.5)

    title('14  验收证据链')
    paragraph('每阶段验收保存输入范围、运行标识、数据 / 结果对账与失败恢复证据；Job 成功不能替代业务闭环验证。验收域沿用 V3.0 第 14 章七域矩阵，本方案补充两条实施级要求。')
    for subtitle, detail in [
        ('金样本法', '每条链路至少一组端到端金样本：乐企一天真实增量、一份历史文件、一张 T&E 票、一张缺票回查票；金样本结果冻结为基线，改动后回归比对。'),
        ('衔接日核对', '历史 Excel 覆盖截止日 = 增量起始日 − 1 作为 WF-E 固定核对项；启动通知时登记，验收时出无缝隙 / 无重复计票证据。'),
        ('幂等回归', '对 WF-A 同包重跑、WF-D 同文件重放、WF-B 同批次重跑、WF-C 同请求重试四个场景分别留存"重跑前后行数与金额不变"的证据。'),
    ]:
        document.add_heading(subtitle, level=2)
        paragraph(detail)

    title('15  实施阶段建议')
    paragraph('按依赖关系排五个阶段；S1/S2 不等待任何插桩即可开工，P-14/P-15 答复后在 S2 内回填规则 1 与 T&E 推送联调。不得跳过存量占用初始化直接把历史票开放为可用（S3 前置）。')
    table(['阶段', '内容', '阻塞与前置', '验收口径'], STAGES, [2.2, 6.2, 4.4, 4.6], size=8.5)
    paragraph('本方案未修改原 DDL 与规则种子，未调用生产 API，未执行实际 Databricks 部署。新增对象（N01~N14）全部为候选，建表前逐一走命名与结构批准。', True)

    document.save(DOC_PATH)
    return DOC_PATH


def all_word_text(path):
    document = Document(str(path))
    values = [p.text for p in document.paragraphs]
    for section in document.sections:
        values.extend(p.text for p in section.header.paragraphs)
        values.extend(p.text for p in section.footer.paragraphs)
    for t in document.tables:
        values.extend(cell.text for row in t.rows for cell in row.cells)
    return '\n'.join(values)


def validate():
    text = all_word_text(DOC_PATH)
    missing = [phrase for phrase in KEY_PHRASES if phrase not in text]
    assert not missing, missing
    for code in ['WF-A', 'WF-B', 'WF-C', 'WF-D', 'WF-E', 'WF-F']:
        assert code in text, code
    for spec in WF_SPECS:
        assert spec['name'] in text, spec['name']
    rules = load_tax_rules()
    assert len(rules) == 14
    print('validate: OK  key_phrases=%d jobs=6 doc=%s' % (len(KEY_PHRASES), DOC_PATH.name))


def verify_office():
    """Word 原生渲染检查：导 PDF 后断言无近空白正文页。"""
    import tempfile
    import win32com.client
    import fitz
    temp_dir = Path(tempfile.mkdtemp(prefix='invoice-impl-v1-'))
    pdf_path = temp_dir / 'impl-v1.pdf'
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
        has_image = bool(page.get_images())
        if chars < 150 and not (has_image and chars > 40):
            sparse.append((index + 1, chars))
    count = pdf.page_count
    pdf.close()
    assert not sparse, sparse
    print('verify: OK  pages=%d sparse=0  pdf=%s' % (count, pdf_path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify', action='store_true')
    parser.add_argument('--verify-only', action='store_true')
    args = parser.parse_args()
    before = protection_hashes()
    if not args.verify_only:
        path = build()
        print('built:', path)
        validate()
    if args.verify or args.verify_only:
        verify_office()
    assert protection_hashes() == before, '保护文件被修改'
    print('protected hashes unchanged')


if __name__ == '__main__':
    sys.exit(main())
