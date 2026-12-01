"""Build the source-grounded invoice-pool table and field design."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from openpyxl import load_workbook

from _field_catalog import SRC, S1_GROUPS, _sections, parse_v2017, synthetic_rows


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / '01-客户材料'
OUTPUT = ROOT / '02-我方产出'
FROZEN_DDL = OUTPUT / '艺康发票池-建表DDL草案-v0.sql'
RULES = OUTPUT / '艺康发票池-税检规则与结果码.xlsx'
TNE = INPUT / 'DBR_T&E表结构字典_job_v4.4.xlsx'
STEM = '艺康发票池-表与字段详细设计-V1.0'
XLSX_PATH = OUTPUT / (STEM + '.xlsx')
DOC_PATH = OUTPUT / (STEM + '.docx')
SQL_PATH = OUTPUT / '艺康发票池-新增表DDL评审草案-V1.0.sql'
MANIFEST_PATH = OUTPUT / (STEM + '-校验.json')

PLAN = [
    ('O01', 'DWD', 'iih_invoice_header', '统一发票头', 'inv_key', 'WF-B', 'CSTG各来源票头', '跨源同票归并；不覆盖业务占用'),
    ('O02', 'DWD', 'iih_invoice_item', '统一实际明细', 'inv_key,xh', 'WF-B', 'CSTG实际票面明细', '按选定来源的整组明细替换；不跨源相加'),
    ('O03', 'DWD', 'iih_invoice_ext', '统一业务要素', 'inv_key,tdyslx_dm,xh', 'WF-B', 'CSTG适用业务要素', '按类型保留安全字段与提升列'),
    ('O04', '官方状态历史', 'iih_invoice_status_chain', '官方状态历史', 'inv_key,start_date', 'WF-B状态适配步骤', '有证据的官方状态', '官方状态不等于业务占用；不扩成主动扫描承诺'),
    ('O05', '服务输入', 'iih_occupy_request', '占用请求明细', 'source_system,request_batch_id,business_doc_id,票据标识', '授权业务端', '业务端筛出的候选清单', '仅承接请求输入，不存当前发票业务结论；批次重用且内容不同拒绝'),
    ('O06', '历史定义保留', 'iih_occupy_result', '原占用判定历史', 'request_batch_id,inv_key,decided_at', '如需历史留痕另定', '原占用判定记录', '原字段及用途不改；退出当前业务查询依赖，不强制主链写入'),
    ('O07', '历史定义保留', 'iih_tax_check_hit', '原税检规则证据', 'etl_batch_id,inv_key,rule_no,track', '如需历史留痕另定', '原规则证据记录', '原字段及用途不改；当前税检总结果、分项和原因统一进核心表'),
    ('O08', '历史定义保留', 'iih_check_log', '原查验结果流水', 'inv_key,check_type,checked_at,批次关联', '如需历史留痕另定', '原安全查验流水', '原字段及用途不改；当前验真、税检、完成与有效依据不依赖此表'),
    ('O09', '参考表', 'iih_ref_org', '机构配置', 'nsrsbh', '授权配置维护', '公司信息与平台授权', '14税号对应机构；平台编号不由业务端任意声明'),
    ('O10', '参考表', 'iih_ref_fplx', '三套票种映射', 'fplx,te_invoice_type', '授权配置维护', '接口枚举及T&E类型', '未知票种待确认，不依号码长度猜测'),
    ('O11', '参考表', 'iih_ref_tax_rule', '合规规则', 'rule_no', '授权规则维护', '现有14条规则种子', '检查谓词和轨道处置分开'),
    ('O12', '参考表', 'iih_ref_result_code', '业务结果码', 'result_code,子情形', '授权配置维护', '原业务结果码种子', '不混同HTTP/接口码/Job状态'),
    ('O13', '参考表', 'iih_ref_tax_rate', '税率参考', '编码,机构,适用区间', '授权参考数据维护', '客户税率三表，关系待确认', '保留18列；禁止未经确认直接取增值税/征收率并集'),
    ('O14', '运行控制', 'iih_ops_ingest_batch', '乐企包级台账', 'nsrsbh,fplx,gjrq,packageno', 'WF-A', '增量接口控制字段', '空结果与失败分开；空结果不永久封死后续补偿'),
    ('O15', '运行控制', 'iih_ops_file_registry', '文件登记', 'file_sha256,受控路径', 'WF-D', '历史Excel受理', '原8列保留；修订范围由控制协议承接'),
    ('N01', 'STG', 'iih_stg_leqi_record', '乐企安全记录', 'source_record_id', 'WF-A / WF-F按获取模式', '增量sjl或定向cyjgxx解码后安全数据', '只存安全票面；F不伪造归集日和包号'),
    ('N02', 'STG', 'iih_stg_excel_row', 'Excel安全行', 'source_record_id', 'WF-D', '真实sheet与原始行', '保存允许字段值和定位；不是只存文件名'),
    ('N03', 'CSTG', 'iih_cstg_leqi_invoice', '乐企标准发票', 'source_record_id', 'WF-B', 'N01增量/定向安全票面', '标准票头与实际明细/要素集合一体承接；保留来源身份，DWD再展开归并'),
    ('N06', 'CSTG', 'iih_cstg_excel_invoice', '历史Excel标准发票', '导入批次,来源票据标识', 'WF-B', 'N02关联后的历史票面', '一张来源标准表保留实际明细/要素集合；排除合计说明，不横向拼乘金额'),
    ('N09', 'CSTG', 'iih_cstg_te_invoice', 'T&E标准发票宽表', 'source_record_id', 'WF-B', '现有te_r_invoice白名单列', '不复制五表；不把费用行当成票面商品明细'),
    ('N10', 'DWS/核心', 'iih_invoice_summary', '发票池当前核心信息', 'inv_key', 'WF-B票面及验真税检；WF-C占用', '统一票面、验真、适用税检与受控占用', '唯一当前业务结果源，含分轨税检分项/原因/完成依据和当前占用；B/C限定更新范围，禁止整行覆盖'),
    ('N14', '运行控制', 'iih_ops_backfill_task', '定向查询任务', 'caller_system,query_request_id,request_item_id', 'WF-F', '业务端定向查询参数', 'F查询→STG→B，不占用；结果与处理阶段分别表达'),
]

HISTORICAL_ONLY = {'O06', 'O07', 'O08'}

DESIGN_REASONS = {
    'O01': ('整票身份及合计是一票一条，不能随商品明细重复累计。', '各来源按同一票据身份比对；关键金额或归属冲突先待核，不按到达先后覆盖。'),
    'O02': ('税率、分类编码、金额等规则按实际项目行执行；独立行表让核对和规则SQL更直接。', '同票选定完整明细组后写入；不拼接三份来源清单。汇入核心前按票收集为有序明细集合。'),
    'O03': ('建筑、运输等要素有独立类型和行粒度；与明细互相展开会造成行数放大。', '按票、要素类型及实际记录归并；先形成每票要素集合，再与票头和明细集合一对一组装。'),
    'O04': ('当前官方状态和历史变更是不同用途，沿用原定义便于追溯。', '只有有证据的新状态才更新；当前投影写核心。不是占用历史，也不新增主动全量刷新承诺。'),
    'O05': ('批量候选清单需要固定请求范围，沿用原输入对象而不新造请求平台。', '业务端预查后提交；C核授权、重复请求及批内同票。本表只承接输入，不保存当前业务结论。'),
    'O09': ('机构配置由授权人员维护，不应散落到各Job代码或由调用方任意声明。', '以受控机构映射限定来源归属和调用权限；缺映射不猜测。'),
    'O10': ('乐企请求码、票面码与T&E票种不是同一套编码。', '统一映射后才识别票据和选择规则；未知类型保留原值并待确认。'),
    'O11': ('规则定义与每张票的执行结果不同；配置应可评审维护。', 'B按票种及采购/T&E轨道执行适用集合，所有当前结论和原因写核心，不让业务端自行拼配置得结论。'),
    'O12': ('业务结果与接口返回、作业状态必须分开解释。', '统一封装业务返回；不把HTTP成功或Job成功翻译为税检通过/占用成功。'),
    'O13': ('税率适用知识与发票票面分离，避免每个作业自行解释。', '三张客户源表只作为参考输入；关联、机构、日期及税率口径确认后加工，不猜关联键或取税率并集。'),
    'O14': ('乐企有包号和有限补偿窗口，必须知道哪些包取到、哪些未完成。', '安全数据成功后再登记；范围内缺包经A补采，补偿记录与空结果分开。'),
    'O15': ('历史文件需要防重复和范围对账，不应把文件状态混入每张发票的业务状态。', '按受控文件身份登记与核对；同名不同内容按明确修订策略处理，不默认少行就是删除。'),
    'N01': ('接口数据需在过滤后保留稳定重跑起点；后续失败不能依赖再次取得原报文。', 'A增量和F定向共用安全承接，获取方式/批次保持可辨；F不伪造归集日和包号。'),
    'N02': ('Excel跨sheet、含合计说明，按原始安全行留痕才能定位解析和对账问题。', 'D识别模板角色并过滤；B按真实票据标识关联，不以相同组号/行号当跨sheet业务键。'),
    'N03': ('来源结构较稳定且由B整票处理，CSTG无需先拆头/行/扩展三表。', '类型、机构、票种及安全要素标准化后保留整票集合；不同取得记录先保留来源，跨源整合交DWD。'),
    'N06': ('历史导入按需处理，以单表承接减少重复维护，同时保留正式CSTG标准化。', '把可关联的票头、实际项目和要素组成标准整票；合计/说明不入票面，不复制金额。'),
    'N09': ('现有T&E宽表可以直接适配，不复制五张源表或伪造完整商品明细。', '白名单读现有票面；审批/付款和匹配关系按需关联，费用行不当发票项目，缺少内容明确标记。'),
    'N10': ('对外统一业务数据源，不让消费方拼多张检查或占用结果表。', '一票一条当前记录，含业务所需明细/要素集合、验真、分轨税检分项及原因、完成依据、当前占用；只有B可创建，C仅受控更新已有行。'),
    'N14': ('定向查询有缺参、查无、超时、排队等阶段，需要可关联请求，不能只依赖一段临时输出。', '业务端直接发起F；F安全入STG后交B，只有核心已发布才报告对应处理完成，不自动占用。'),
}

VIEW_PLAN = [
    dict(name='v_iih_invoice_summary', layer='DWS', title='当前发票综合查询',
         source='iih_invoice_summary', optional=True,
         purpose='可选授权投影，仅读取核心实体，不拼接其他状态/结果表，不另存业务数据'),
]

CONTROL_REQUIREMENTS = [
    ('C01', '来源水位与范围', '优先核实平台现有增量水位与来源台账；缺失能力单列，不预建独立水位表'),
    ('C02', '请求就绪与幂等', '使用请求标识和固定输入范围；当前状态不能还原全部历史请求，冲突回执不得覆盖现有占用，不预建通用请求中台'),
    ('C03', '完整结果发布', '核心表明确当前票面对应的检查完成与有效依据；B只更新票面/检查不清占用，C条件更新占用，冲突重读，不能以Job成功代替业务完成'),
]

DESIGN_STEM = '艺康发票池-分层表与合并设计-V1.0'
DESIGN_DOCX = OUTPUT / (DESIGN_STEM + '.docx')
DESIGN_XLSX = OUTPUT / (DESIGN_STEM + '.xlsx')
MAIN_LAYERS = ('STG', 'CSTG', 'DWD', 'DWS/核心')
LAYER_DECISIONS = [
    ('STG', '2张', '按接口记录、Excel安全行分别承接。', '接入失败或下游变更可从安全数据重跑；不保留未过滤原包。'),
    ('CSTG', '3张', '乐企、历史Excel、T&E各一张标准化整票。', '保留来源语义，完成真实标准化；同一Job内部无需再重复拆三套头行表。'),
    ('DWD', '3张', '保留原统一票头、实际明细、业务要素。', '三种真实粒度便于行级税检、金额核对和类型化扩展；不是为对外消费再要求三表关联。'),
    ('DWS', '1张核心', '当前发票业务信息统一在iih_invoice_summary。', '票面、业务所需明细/要素、验真、税检分项原因及占用统一呈现，核心一票一行。'),
    ('REF', '5张原表', '机构、票种、规则、结果码、税率配置分别维护。', '定义与执行结果分开；配置是可复用输入，不是分散的发票状态。'),
    ('OPS/输入/历史', '5项', '3项任务台账、1项请求输入、1项原官方状态历史。', '仅控制处理与追溯，不形成第二套当前业务结论；不为每个控制概念另建表。'),
]

MERGE_STEPS = [
    ('M01', '接入交接', 'WF-A增量、WF-D历史、WF-F定向、T&E就绪范围', 'A/D/F安全过滤后入各自STG；T&E准备好源表后通知B。传受控范围，不传未过滤报文。', '来源范围与计数可核对，空结果、失败、未就绪分开', '未就绪不推进水位；不把Job成功当数据齐备'),
    ('M02', '来源标准化', '各安全来源范围', 'B映射日期、金额、票种、机构，关联同票明细/要素；分别落3张CSTG。', '有来源定位的标准整票，实际明细/要素集合不丢', '缺键、格式错误、未知映射显式标记，不编造值'),
    ('M03', '同票识别与冲突处理', '3张CSTG中本批涉及的票及关联来源', '沿既有inv_key口径核准票种、代码/号码、购方映射；同票比较关键字段。优先级须有权威性和完整性依据，不能取最后到达。', '每票一份可核对票头及选定来源明细组', '关键归属/金额冲突先待核；同号码归属矛盾不能生成两张正常票'),
    ('M04', '统一事实落表', '已确定身份与处理策略的来源票', '票头按票归并；实际明细按完整组选择/替换；业务要素按类型归并，写原DWD三表。', '统一票头、真实明细、适用要素，来源可追溯', '同票不同来源明细不直接UNION；T&E费用行不当发票明细'),
    ('M05', '验真与适用税检', '本版统一事实及本批固定的规则/参考依据', 'B执行或复用有效验真，按票种及采购/T&E轨道执行适用税检；记录分项、原因和完成情况。', '待发布的当前业务结论，结果归核心而非分散依赖表', '资料或参考不足标待处理；不通过保留事实，不默认通过'),
    ('M06', '组装一票一行', '票头、明细、要素及税检结果', '明细先按票聚成有序集合，要素先按票聚成集合；税检结果按票和轨道归集；这些一票一条的结果再关联票头。', '每个有效inv_key恰一条核心候选', '禁止原始头×明细×要素×规则直接JOIN造成乘积；金额不重复求和'),
    ('M07', '核心受控发布', '每票唯一且对应本版事实的核心候选', '只有B可创建核心行。按键更新B负责内容，并保留C占用；业务内容与完成/有效性标记在一次核心表写入中同步提交。', '可独立供业务端读取的核心记录', '受影响票重算时不再呈现旧检查为有效；失败保留不可用状态，不清既有占用'),
    ('M08', '预查与占用', '业务端从核心筛选后提交的候选清单', 'C核授权、请求重试、批内重复、当前检查与当前归属，条件更新已有核心行的占用并逐票返回。', '允许部分成功的实际占用结果', 'C不插入缺票，不自动调F；查无后续由业务端发起F，不把查询当锁定'),
]

BOUNDARIES = [
    ('B01', '唯一身份', 'inv_key是业务身份而非源UUID/文件批次。代码号码保留前导零；购方和票种差异按证据核对。', '身份缺失或矛盾保留来源并待核，不能随机键凑唯一；具体跨票种映射待确认。'),
    ('B02', '唯一新增入口', '核心只由同一WF-B创建和归并，并显式启用单运行排队；所有补偿走原入口。', '禁止旁路直接追加；C只更新已有行，F经B入池。MERGE输入先一键一条。'),
    ('B03', 'B/C并发更新', 'B仅写票面与检查，C仅条件更新占用；双方禁止整行覆盖，冲突后重新读取并校验。', '各Job并发1不等于跨Job安全。C提交时必须核对检查依据仍有效；需要真实并发测试。'),
    ('B04', '处理中与完整发布', '已知受影响票重算前使旧检查不再被当成当前有效；核心保留已有占用和可追溯内容，完成后原子发布本次业务结果。', '不能用DWD某一张写成功替代整票完成；失败不能恢复成默认可用，不依赖多表事务假设。'),
    ('B05', '历史与增量时间轴', '增量按归集/上传入库日期；历史导出的过滤时间轴需核对，可能是开票日期。', '两者不是同一日期字段，不能仅以“历史截止=增量起始-1”证明无缝；按机构、票种、票键及可得合计核对覆盖。'),
    ('B06', '来源选择与修订', '整票关键事实对照后选择可靠版本；明细按组处理，来源缺值不自动覆盖已知值。', '建议官方票面优先、历史补历史、T&E补已证实信息；优先级待业务确认且不能掩盖关键冲突。少行不自动当删除。'),
    ('B07', '占用返回与重试', '同请求重试不得重复分配；已占未返可依据核心中的本次占用关联恢复成功，批内不同单据争同票不任意覆盖。', '当前一票一条不能还原所有历史回执。失败重试原样复现还是按现态重判需契约；不默许用日志替代未设计的持久回执。'),
    ('B08', '已有占用初始化', '历史已用票须有授权证据和初始化范围；B不得用T&E审批/付款快照覆盖C维护的当前占用。', '未支付不等于未占用，缺少初始化证据不能默认可用；释放仍待业务后续定义。'),
    ('B09', '规则与参考缺失', '适用集合、执行完成、规则结果及业务处置分别表达；每票结果绑定当前依据。', '规则1缺税率关系、票种未知或必要明细不足时为待处理；不能通过关闭规则把未检查伪装成通过。'),
    ('B10', '定向查询与占用', '业务端查无后调用F；F记录缺参/查无/超时/入池处理中等结果，经B发布才形成当前业务信息。', 'F不占用，接口成功不等于B完成；异步回执和时限待联调，不承诺秒级或固定10分钟。'),
    ('B11', '安全与授权', '首次持久化前过滤，核心与嵌套集合也遵守白名单；运行身份、机构访问和写入路径受控。', '敏感值不得进临时文件、缓存、异常日志或Job参数；用户可预查不等于能直接UPDATE核心。'),
    ('B12', '唯一性与恢复门禁', '初始存量、待写数据和已写范围都核对身份非空、重复键0、头子关系及金额合理性。', '校验失败不对外正常发布；缺陷修复重走原入口。Delta主键/唯一约束不强制，MERGE不清理已有重复。'),
]

WORKFLOWS = [
    ('WF-A', '日常乐企增量及窗口内补偿', '安全STG与采集台账就绪后触发B', '不直接写DWD/DWS，不办占用'),
    ('WF-D', '历史Excel初始化、补录、修订', '文件防重、解析和对账后交B', '历史是按需通路，不另建持续业务系统'),
    ('WF-B', '统一来源适配、同票整合、验真/税检和核心发布', 'A/D/F就绪或T&E推送固定处理范围', '单一核心新增入口；不重跑全池，不改C占用'),
    ('WF-C', '共享占用判断与提交', '业务端预查后提交候选；按实际条件逐票返回', '不做缺票定向采集，不插新核心行；释放延期'),
    ('WF-F', '定向查询', '业务端直接调用；安全来源入STG后交B', '不默认同步等完整链、不自动取得占用'),
    ('WF-E', '覆盖、差异、未完任务对账与告警', '定时或异常触发，定位范围后调用原处理入口', '不绕过B/C直接修改事实或占用'),
]

PENDING_DESIGN = [
    ('P-08', '同票身份、来源冲突和明细对齐', '各票种身份及字段优先级、异常归属、完整明细组选择、修订删除语义。', '我方提出规则；业务/数据方确认关键冲突处置'),
    ('P-06', '历史覆盖与修订', '明确导出过滤轴、14机构范围、真实模板、合计口径、补充/替换及增量归集日覆盖。', '业务/数据方；上传责任Yuli按通知启动'),
    ('P-07/P-15', 'T&E就绪契约', 'Job加调用B的任务、传固定范围、各独立对象更新/删除捕获、prod物理表和新鲜度。', 'T&E/平台方与我方'),
    ('P-14', '税率三表关系与判定口径', '关联键/可能缺失关系表、同步任务、税率单位、汇总项、免税零税率、编码匹配、标签含义。', '客户参考数据负责人；规则1未满足前不能视为通过'),
    ('P-09', '业务处置与存量占用', '规则11等最终处置、历史已用证据和初始化范围；释放单列后续，不在本轮设计自动释放。', '业务/三端'),
    ('P-13/P-16', '定向查询合同', '票种条件要素来源、缺参返回、排队/超时/重试、异步结果读取；不新增定时10分钟默认。', '三端/接口/平台方'),
    ('P-02', '请求回执与失败恢复', '固定请求摘要与幂等范围；失败重试是否原样回放、回执保存位置和保留期限。', '我方给最小方案，与调用方确认；不以当前状态冒充历史结果'),
    ('P-03/P-10', '物理落位与平台复用', '原表地址不迁移；新对象schema/身份/权限/作业资源、现有水位和台账可承接程度。', '平台/架构方；缺口再单列最小补充'),
]

ACCEPTANCE_DESIGN = [
    ('A01', '多来源同票', '乐企/Excel/T&E重复到达，内容相同或部分缺失。', '核心一票一行；明细不累计成三份；保留来源定位。'),
    ('A02', '明细及要素多行', '同票3条实际明细、2条适用要素，包含重复内容但合法的明细行。', '不出现3×2行乘积；合法重复明细不被DISTINCT误删；核心一行。'),
    ('A03', '身份或金额冲突', '同票号但购方/OCR关键字段矛盾；不同来源金额不一致。', '显式待核，不静默最后覆盖、不拆成两张可用票。'),
    ('A04', '重跑与回查重逢', '同包/同文件/同B批次重跑；F查回后次日A又取到同票。', '无重复核心行或金额；相同请求无新增占用副作用。'),
    ('A05', '中途失败与核心发布', 'DWD某步或税检失败，已有核心票正被业务预查。', '受影响票不呈现旧检查为有效；已有占用不丢；未影响票继续使用。'),
    ('A06', 'B/C并发', 'B重算某票时C正在申请占用，双方交错提交。', '基于有效版本裁决；冲突重读；B不清占用、C不覆盖票面税检。'),
    ('A07', '多端同票与部分成功', '两个业务端同票；8张候选中1张冲突；批内同票不同单据。', '至多一个有效所有者；符合条件票可分别成功，逐票返回实际结果。'),
    ('A08', '检查状态与参考不足', '未执行、处理中、失败、不适用、通过、有命中；税率参考缺失。', '状态不混淆；必要检查未完成不占用，无命中不被当完成。'),
    ('A09', '定向查询异常', '缺参、查无、接口超时、只有结论无完整票面、B未发布。', '分别返回可追溯状态，不编造票面、不自动占用。'),
    ('A10', '权限与敏感数据', '越权机构请求、旁路写入、嵌套/自由文本包含合成禁止值。', '越权被拒；存储/日志/临时载体无禁止值，核心一并执行过滤。'),
    ('A11', '历史衔接与初始化', '历史开票日期范围与增量归集日期交叉；存量已有报销使用。', '按机构/票类/票键及可得合计核对，不仅比较日期；未知占用不默认未用。'),
    ('A12', '已占未返与重试', '核心占用已提交但结果返回失败、业务端同请求重试。', '恢复对应成功或按约定反馈，不重复分配、不自动释放；历史失败回执按合同验证。'),
]


def table_plan():
    frozen = {table['name']: table for table in frozen_tables()}
    tables = []
    for ident, layer, name, title, grain, writer, source, update in PLAN:
        original = ident.startswith('O')
        schema = 'stg' if original or layer in ('STG', '运行控制') else ('cstg' if layer == 'CSTG' else 'dws')
        status = '原定义冻结' if original else ('控制能力候选，优先复用' if ident.startswith('C') else '新增候选，待评审')
        tables.append(dict(id=ident, layer=layer, name=name, title=title, grain=grain,
                           writer=writer, source=source, update=update, status=status,
                           physical=f'cdp_dev.{schema}.{name}', schema=schema,
                           historical_only=ident in HISTORICAL_ONLY,
                           current_business_output=ident == 'N10',
                           reason=DESIGN_REASONS.get(ident, ('仅保留旧定义，是否作历史留存另定。', '不参与当前业务结果的组装。'))[0],
                           merge=DESIGN_REASONS.get(ident, ('仅保留旧定义，是否作历史留存另定。', '不参与当前业务结果的组装。'))[1],
                           version='v0原15表' if original else ('V1新增N14' if ident == 'N14' else 'V3对象落地'),
                           columns=[dict(column) for column in frozen[name]['columns']] if original else []))
    return tables


def source_inventory():
    fields = []

    def add(family, source_object, name, title, datatype, required, location, scope='本期设计输入'):
        fields.append(dict(id=f'S{len(fields) + 1:04d}', family=family, object=source_object,
                           name=name, title=title, type=datatype, required=required,
                           location=location, scope=scope))

    lines = Path(SRC).read_text(encoding='utf-8').split('\n')
    sections = _sections(lines)
    field_pattern = re.compile(
        r'\|\s*([\u4e00-\u9fa5][^|\n]*?)\s*\n\s*\|\s*([a-zA-Z][a-zA-Z0-9_]*)\s*\n'
        r'\s*\|\s*([YN])\s*\n\s*\|\s*([A-Za-z]+)\s*\n\s*\|[ \t]*([\d,]*)')
    for section_index, (start, title) in enumerate(sections):
        end = sections[section_index + 1][0] if section_index + 1 < len(sections) else len(lines)
        segment = '\n'.join(lines[start:end])
        section_number = int(title.split('.')[0])
        for ordinal, match in enumerate(field_pattern.finditer(segment), 1):
            group = next(group for lower, upper, group in S1_GROUPS if lower <= ordinal <= upper) if section_number == 1 else '票种专属段'
            length = match[5]
            datatype = match[4].upper() + (f'({length})' if length else '')
            scope = '当前19请求票类对应附件' if section_number not in (9, 10, 11, 14) else '扩展凭证，非当前19票类请求枚举'
            line_number = start + segment[:match.start()].count('\n') + 1
            add('LEQI', f'{title}/{group}', match[2], match[1], datatype,
                '必填' if match[3] == 'N' else '可空', f'{Path(SRC).name}:L{line_number}', scope)
    for row in synthetic_rows():
        add('LEQI', row[0] + '/' + row[1], row[2], row[3], row[4], row[5], '既有字段扫描器synthetic_rows；样例结构字段')

    excel_seen = {}
    for filename in ['全量发票查询导出结果-示例表头.xlsx', '全量发票查询导出结果-示例.xlsx']:
        workbook = load_workbook(INPUT / filename, read_only=True, data_only=True)
        try:
            for sheet in workbook:
                base = re.sub(r'\d+$', '', sheet.title)
                for cell in next(sheet.iter_rows(min_row=1, max_row=1)):
                    if cell.value is None:
                        continue
                    name = str(cell.value).strip()
                    key = (base, name)
                    location = f'{filename}/{sheet.title}!{cell.coordinate}'
                    if key in excel_seen:
                        excel_seen[key]['location'] += '\n' + location
                    else:
                        add('EXCEL', base, name, name, 'Excel无强制类型', '来源未声明', location,
                            '模板说明，不入票面' if base == '数据说明' else '本期设计输入')
                        excel_seen[key] = fields[-1]
        finally:
            workbook.close()
    for field in tne_fields():
        add('TE', field['table'], field['name'], field['title'], field['type'],
            field['required'], field['location'], '源表白名单/按需上下文；不是五表复制')
    for field in tax_fields():
        add('TAX', field['table'], field['name'], field['title'], field['type'],
            'CSV未给约束', field['location'], '客户现有参考源，关联待P-14')

    protocol_path = ROOT / '03-提取文本' / '邮链乐企接口说明v3.txt'
    protocol = protocol_path.read_text(encoding='utf-8')
    protocol_pattern = re.compile(
        r'(?m)^\s*\d+\s*\n\s*\|\s*([A-Za-z][A-Za-z0-9_]*)\s*\n\s*\|\s*([^|\n]+)\s*\n'
        r'\s*\|\s*([A-Za-z]+)\s*\n\s*\|\s*([^|\n]+)\s*\n\s*\|\s*(是|否)\s*\n')
    protocol_parts = re.split(r'(?m)^[一二三]、', protocol)[1:]
    for endpoint, part in zip(['getInvUseStatusInfo', 'getIncreInvDownApply', 'checkInputInvoice'], protocol_parts):
        for direction, marker, following in [('request', '3.1、参数说明', '3.2、请求报文示例'),
                                              ('response', '4.1、参数说明', '4.2、返回报文示例')]:
            segment = part.split(marker, 1)[1].split(following, 1)[0]
            for match in protocol_pattern.finditer(segment):
                add('API', endpoint + '.' + direction, match[1], match[2].strip(),
                    match[3] + '(' + match[4].strip() + ')', match[5],
                    f'{protocol_path.name}/{endpoint}/{direction}/{match[1]}')
    return fields


def validate_plan():
    tables = table_plan()
    assert len({table['name'] for table in tables}) == len(tables)
    assert {table['id'] for table in tables if table['id'].startswith('O')} == {f'O{number:02d}' for number in range(1, 16)}
    assert not any(table['id'].startswith('C') for table in tables)
    assert {table['name'] for table in tables if table['layer'] == 'CSTG'} == {
        'iih_cstg_leqi_invoice', 'iih_cstg_excel_invoice', 'iih_cstg_te_invoice',
    }
    assert not {'iih_invoice_occupancy', 'iih_check_run', 'iih_request_result'} & {table['name'] for table in tables}
    assert [table['name'] for table in tables if table['current_business_output']] == ['iih_invoice_summary']
    assert {table['id'] for table in tables if table['historical_only']} == HISTORICAL_ONLY
    assert set(DESIGN_REASONS) == {table['id'] for table in tables if not table['historical_only']}
    assert len(VIEW_PLAN) == 1 and VIEW_PLAN[0]['name'] == 'v_iih_invoice_summary'
    assert VIEW_PLAN[0]['source'] == 'iih_invoice_summary' and VIEW_PLAN[0]['optional']
    assert sum(len(table['columns']) for table in tables if table['id'].startswith('O')) == 199
    assert {item[0] for item in CONTROL_REQUIREMENTS} == {'C01', 'C02', 'C03'}
    fields = source_inventory()
    assert len({field['id'] for field in fields}) == len(fields)
    assert sum(field['family'] == 'TE' for field in fields) == 144
    assert sum(field['family'] == 'TAX' for field in fields) == 46
    assert any(field['family'] == 'EXCEL' and field['name'] == '有效身份证号' for field in fields)
    assert any(field['object'] == 'checkInputInvoice.request' and field['name'] == 'kpje' for field in fields)
    print(json.dumps(dict(documented_tables=len(tables), original_definitions=15, proposed=len(tables) - 15,
                          current_business_outputs=[table['name'] for table in tables if table['current_business_output']],
                          historical_only=[table['name'] for table in tables if table['historical_only']],
                          views=[view['name'] for view in VIEW_PLAN],
                          control_requirements_not_tables=len(CONTROL_REQUIREMENTS),
                          layers=dict(Counter(table['layer'] for table in tables)),
                          source_fields=dict(Counter(field['family'] for field in fields))), ensure_ascii=False))
    print('PLAN CHECK OK')


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def frozen_tables():
    text = FROZEN_DDL.read_text(encoding='utf-8-sig')
    tables = []
    pattern = r'CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\((.*?)\)\s+USING DELTA'
    for match in re.finditer(pattern, text, re.S | re.I):
        columns = []
        for line in match.group(2).splitlines():
            stripped = line.strip().rstrip(',')
            if not stripped or stripped.startswith('--'):
                continue
            column = re.fullmatch(
                r"(\w+)\s+([A-Z]+(?:\([\d, ]+\))?)(\s+NOT NULL)?\s+COMMENT\s+'((?:''|[^'])*)'",
                stripped, re.I,
            )
            assert column, (match.group(1), stripped)
            columns.append(dict(name=column[1], type=column[2],
                                nullable=not bool(column[3]), comment=column[4],
                                definition=stripped))
        assert len({column['name'].lower() for column in columns}) == len(columns)
        tables.append(dict(name=match[1], columns=columns))
    assert len(tables) == 15, len(tables)
    return tables


def tne_fields(path=TNE):
    workbook = load_workbook(path, read_only=True, data_only=True)
    fields = []
    try:
        for sheet in workbook.worksheets:
            match = re.fullmatch(r'\d-(r_[a-z_]+)', sheet.title)
            if not match:
                continue
            for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                if len(values) < 5 or not re.fullmatch(r'[a-z][a-z0-9_]*', str(values[2])):
                    continue
                fields.append(dict(table=match[1], name=str(values[2]),
                                   title=str(values[1] or ''), type=str(values[3] or ''),
                                   required=str(values[4] or ''),
                                   notes=' | '.join(str(value) for value in values[5:] if value is not None),
                                   location=f'{path.name}/{sheet.title}!C{row_number}'))
    finally:
        workbook.close()
    return fields


def tax_fields():
    fields = []
    for path in sorted(INPUT.glob('digital_invoice*.csv')):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            assert reader.fieldnames == ['col_name', 'data_type', 'comment'], reader.fieldnames
            for row_number, row in enumerate(reader, 2):
                fields.append(dict(table=path.name.split('表结构')[0], name=row['col_name'],
                                   title=row['comment'], type=row['data_type'],
                                   location=f'{path.name}:row{row_number}'))
    assert len({field['table'] for field in fields}) == 3
    return fields


def input_report():
    tables = frozen_tables()
    leqi = parse_v2017()
    current = tne_fields()
    previous = tne_fields(INPUT / 'T&E表结构字典_v4.3.xlsx')
    signature = lambda fields: [(field['table'], field['name'], field['type'], field['required']) for field in fields]
    assert signature(current) == signature(previous)
    files = []
    for path in sorted(INPUT.glob('*.xlsx')):
        if path.name.startswith('~$'):
            continue
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            files.append(dict(name=path.name, sha256=digest(path),
                              sheets=[dict(name=sheet.title, rows=sheet.max_row, columns=sheet.max_column)
                                      for sheet in workbook.worksheets]))
        finally:
            workbook.close()
    return dict(frozen_sha256=digest(FROZEN_DDL), rules_sha256=digest(RULES),
                frozen_tables={table['name']: len(table['columns']) for table in tables},
                leqi_fields=len(leqi), leqi_groups=dict(Counter(row['source'] for row in leqi)),
                leqi_additional=len(synthetic_rows()),
                tne_fields=dict(Counter(row['table'] for row in current)),
                tax_fields=dict(Counter(row['table'] for row in tax_fields())),
                workbooks=files)


def design_sources():
    sources = [
        ('原表定义', FROZEN_DDL, '原15表名称、字段、用途及既有地址保护；不代表本版新建DDL'),
        ('规则种子', RULES, '14项规则和业务结果码；业务谓词/处置仍按确认范围'),
        ('T&E字典', TNE, 'v4.4五表结构及Job截图；不等于生产链路已联调'),
        ('历史表头', INPUT / '全量发票查询导出结果-示例表头.xlsx', '真实sheet类型与表头；不是统一完整性保证'),
        ('历史示例', INPUT / '全量发票查询导出结果-示例.xlsx', '只核结构，不把客户原始数据复制进交付物'),
        ('乐企票面说明', Path(SRC), '按票种描述来源结构，不把所有票种强制同构'),
        ('乐企接口说明', ROOT / '03-提取文本' / '邮链乐企接口说明v3.txt', '增量归集日/分包与单张条件要素；实测边界另列'),
    ]
    sources.extend(('税率源结构', path, '三表字段结构；关联键及适用税率口径尚未确认')
                   for path in sorted(INPUT.glob('digital_invoice*.csv')))
    return sources


def write_design_workbook():
    import math
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.page import PageMargins
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    active = [table for table in table_plan() if not table['historical_only']]
    order = {layer: index for index, layer in enumerate((*MAIN_LAYERS, '参考表', '运行控制', '服务输入', '官方状态历史'))}
    active.sort(key=lambda table: order[table['layer']])

    def sheet(name, headers, rows, widths):
        worksheet = workbook.create_sheet(name)
        worksheet.append(headers)
        for values in rows:
            assert len(values) == len(headers), (name, values)
            worksheet.append([str(value) for value in values])
        worksheet.freeze_panes = 'B2'
        worksheet.auto_filter.ref = worksheet.dimensions
        worksheet.sheet_view.showGridLines = False
        worksheet.print_title_rows = '1:1'
        worksheet.print_options.horizontalCentered = True
        worksheet.sheet_properties.pageSetUpPr.fitToPage = True
        worksheet.page_setup.orientation = 'landscape'
        worksheet.page_setup.paperSize = worksheet.PAPERSIZE_A3
        worksheet.page_setup.fitToWidth = 1
        worksheet.page_setup.fitToHeight = 0
        worksheet.page_margins = PageMargins(left=.25, right=.25, top=.4, bottom=.4)
        worksheet.oddFooter.center.text = 'V1.0  |  &P / &N'
        worksheet.print_area = worksheet.dimensions
        for index, width in enumerate(widths, 1):
            worksheet.column_dimensions[get_column_letter(index)].width = width
        for row_index, cells in enumerate(worksheet.iter_rows(), 1):
            line_count = 1
            for cell, width in zip(cells, widths):
                cell.alignment = Alignment(vertical='top', wrap_text=True)
                cell.font = Font(name='微软雅黑', size=10, bold=row_index == 1,
                                 color='FFFFFF' if row_index == 1 else '243746')
                cell.fill = PatternFill('solid', fgColor='205E54' if row_index == 1 else ('F0F5F3' if row_index % 2 == 0 else 'FFFFFF'))
                cell.number_format = '@'
                value = str(cell.value or '')
                assert not value.startswith(('=', '+', '@')), (name, cell.coordinate)
                lines = sum(max(1, math.ceil(sum(2 if ord(char) > 127 else 1 for char in part) / max(6, width - 3)))
                            for part in value.split('\n'))
                line_count = max(line_count, lines)
            worksheet.row_dimensions[row_index].height = max(30, line_count * 16 + 12)
        return worksheet

    overview = [
        ('定位', '对外一张完整核心表；内部按真实粒度和维护便利性组织，不以少表为目标。'),
        ('交付范围', '分层、表职责、拆分理由、合并路径、边界及验收；不生成DDL、不展开字段定义。'),
        ('版本', 'V1.0 评审定稿；新增对象名称/物理落位和实施合同需评审，不代表已部署。'),
        ('数量口径', '业务主链9项、配置运行输入历史支撑10项，共19项；另3项旧定义仅保留，不计当前必建。'),
        ('新增与沿用', '当前规划沿用原12项、新增候选7项；原15表的定义文件不修改。'),
        ('核心读写', 'B是核心新增/归并唯一入口；C仅条件更新已有占用；F经STG和B入核心，不自动占用。'),
        ('核心完整内容', '票面与业务所需明细/要素集合、官方状态、验真、采购/T&E分轨税检分项及原因、完成依据、占用。'),
        ('不预建', '直采/间采空表、T&E五表副本、独立检查完成/占用状态/请求综合结果表、通用控制中台。'),
        ('唯一性', '一票一行是发布验收要求；Delta主键/唯一约束非强制，MERGE输入须先归并，不代表已实测。'),
        ('时间口径', '历史导出日期轴须确认；乐企增量按归集日，不能只比较两个日期是否相接。'),
        ('释放', '当前不定义自动释放；取消、退回、付款、父Job失败都不自动映射为释放。'),
        ('使用顺序', '先看01表清单、02拆分合并，再看03交接与04边界，最后核05实施条件和06验收。'),
    ]
    overview.extend((f'{layer} / {count}', choice + ' ' + reason) for layer, count, choice, reason in LAYER_DECISIONS)
    overview.extend((code + ' / ' + role, handoff + '；' + boundary) for code, role, handoff, boundary in WORKFLOWS)
    sheet('00-阅读说明', ['事项', '设计口径'], overview, [34, 118])
    sheet('01-分层表清单', ['逻辑分层', '表名', '主要职能', '记录粒度', '写入职责', '主要输入', '处理边界', '原/新'],
          [(table['layer'], table['name'], table['title'], table['grain'], table['writer'], table['source'], table['update'],
            '原定义沿用' if table['id'].startswith('O') else '新增候选') for table in active],
          [17, 34, 23, 35, 31, 40, 66, 16])
    sheet('02-拆分与合并', ['逻辑分层', '表名', '为什么这样拆分', '后续怎样合并或交接', '需要守住的边界'],
          [(table['layer'], table['name'], table['reason'], table['merge'], table['update']) for table in active],
          [17, 34, 65, 78, 60])
    sheet('03-处理交接', ['步骤', '阶段', '输入', '主要处理', '输出/完成条件', '失败或异常'], MERGE_STEPS,
          [12, 26, 47, 78, 57, 59])
    sheet('04-设计边界', ['编号', '主题', '设计约束', '失败边界/实施前提'], BOUNDARIES, [12, 28, 90, 96])
    sheet('05-实施条件', ['编号', '事项', '确认内容', '责任与推进方式'], PENDING_DESIGN, [18, 34, 102, 60])
    sheet('06-验收场景', ['编号', '场景', '输入或操作', '通过证据'], ACCEPTANCE_DESIGN, [12, 33, 80, 100])
    references = [(kind, path.name, scope, digest(path)) for kind, path, scope in design_sources()]
    references.extend(('旧定义', table['name'], table['update'], '不删除、不改列，是否作历史留存另定')
                      for table in table_plan() if table['historical_only'])
    references.append(('可选视图', 'v_iih_invoice_summary', '仅读核心作授权/展示，不拼接分散结果', '视图不计物理业务表'))
    references.extend([
        ('官方依据', 'Delta约束', '主键/唯一约束不强制去重', 'https://learn.microsoft.com/en-us/azure/databricks/tables/constraints'),
        ('官方依据', 'Delta MERGE', '输入自身须先去重，不自动清理目标已有重复', 'https://learn.microsoft.com/en-us/azure/databricks/delta/merge'),
    ])
    sheet('07-依据与旧对象', ['类别', '资料或对象', '用途及边界', 'SHA256或参考说明'], references, [20, 58, 88, 100])
    workbook.active = 0
    workbook.save(DESIGN_XLSX)
    workbook.close()


def write_design_document():
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    document = Document()
    document.core_properties.title = '发票池分层、表划分与合并设计 V1.0'
    document.core_properties.author = '上北智信'
    for name in ['Normal', 'Heading 1', 'Heading 2', 'List Bullet']:
        style = document.styles[name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
    document.styles['Normal'].font.size = Pt(10)
    document.styles['Normal'].paragraph_format.line_spacing = 1.12
    document.styles['Normal'].paragraph_format.space_after = Pt(6)
    for name, size in [('Heading 1', 18), ('Heading 2', 12)]:
        document.styles[name].font.size = Pt(size)
        document.styles[name].font.color.rgb = RGBColor.from_string('205E54')

    def setup(section, landscape=False):
        section.page_width, section.page_height = (Cm(42), Cm(29.7)) if landscape else (Cm(21), Cm(29.7))
        section.top_margin = section.bottom_margin = Cm(1.5 if landscape else 1.8)
        section.left_margin = section.right_margin = Cm(1.5 if landscape else 1.8)
        section.header_distance = section.footer_distance = Cm(.7)

    setup(document.sections[0])
    header = document.sections[0].header.paragraphs[0]
    header.text = 'ECOLAB  /  发票池数据端  /  分层与表职责'
    header.runs[0].font.size = Pt(8)
    footer = document.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run('V1.0  评审定稿  |  ').font.size = Pt(8)
    number = OxmlElement('w:fldSimple')
    number.set(qn('w:instr'), 'PAGE')
    footer._p.append(number)

    def text(value, bold=False):
        paragraph = document.add_paragraph()
        paragraph.add_run(value).bold = bold
        return paragraph

    def heading(value, new_page=True):
        paragraph = document.add_heading(value, level=1)
        paragraph.paragraph_format.page_break_before = new_page

    def table(headers, rows, widths, size=9):
        result = document.add_table(rows=1, cols=len(headers))
        result.autofit = False
        for column, width in zip(result.columns, widths):
            column.width = Cm(width)
        result.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
        for row_index, values in enumerate([headers] + list(rows)):
            assert len(values) == len(headers)
            row = result.rows[0] if row_index == 0 else result.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
            for cell, value, width in zip(row.cells, values, widths):
                cell.width = Cm(width)
                cell.text = str(value)
                shading = OxmlElement('w:shd')
                shading.set(qn('w:fill'), 'E5EFEB' if row_index == 0 else ('F2F6F4' if row_index % 2 else 'FFFFFF'))
                cell._tc.get_or_add_tcPr().append(shading)
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.space_before = Pt(3)
                    paragraph.paragraph_format.space_after = Pt(3)
                    paragraph.paragraph_format.line_spacing = 1.05
                    for run in paragraph.runs:
                        run.font.size = Pt(size)
                        run.bold = row_index == 0
        return result

    text('ECOLAB  /  数据端设计基线', True)
    cover = document.add_paragraph()
    cover.add_run('发票池\n分层、表划分与合并设计').font.size = Pt(27)
    text('V1.0  |  评审定稿（表职责级）', True)
    text('对外提供一张完整的发票业务核心表；对内按来源差异和真实数据粒度组织。以明确职责和可核对的合并规则减少复杂度，不以最少表数代替正确性。')
    table(['本版范围', '设计口径'], [
        ('业务主链', 'STG 2张、CSTG 3张、DWD 3张、DWS核心1张，共9项。'),
        ('辅助对象', '参考配置5项、运行台账3项、请求输入1项、官方历史1项，共10项。当前规划19项=沿用原12项+新增候选7项。'),
        ('旧定义', '原占用结果、税检命中、查验流水3项仅保留旧定义，不作为当前业务查询依赖；是否另作历史留存待定。'),
        ('固定约束', '原15表名称、字段、用途及既有物理地址不擅改；逻辑分层不等于迁移授权。新增名称/地址与实施合同仍需评审。'),
        ('交付边界', '提供表清单、拆分理由、合并流程、写入边界、实施条件与验收场景；不生成DDL、不展开字段定义，不执行生产部署。'),
    ], [3.2, 14.2])
    text('重点：iih_invoice_summary 是唯一当前业务输出，包含票面、业务所需明细/要素集合、验真、税检规则分项和原因、完成依据及当前占用；不是只放状态标志再让业务端拼别的结果表。', True)

    heading('1  分层职责与取舍')
    text('CSTG保留来源语义，DWD统一事实，DWS统一业务结果。内部允许合理拆分；对外单表不意味着内部也必须合成一张。')
    table(['层级', '数量', '方案', '理由'], LAYER_DECISIONS, [2.0, 2.0, 6.0, 7.4])
    text('参考配置、运行台账和官方历史是横向职责分类，不额外增加业务加工层。T&E现有源表、客户税率源表、可选授权视图不混算成本项目新增实体。')
    text('本期实现乐企增量、历史Excel、T&E三类输入；直采、间采预留相同接入/调用契约，不提前建空表。CSTG单表必须真正做标准化，不能只是重复保存STG JSON。')

    active = [item for item in table_plan() if not item['historical_only']]
    main = sorted([item for item in active if item['layer'] in MAIN_LAYERS], key=lambda item: MAIN_LAYERS.index(item['layer']))
    support = [item for item in active if item['layer'] not in MAIN_LAYERS]
    for chapter, title, objects in [('2', '业务主链表清单与拆分理由', main), ('3', '配置、输入与运行支撑', support)]:
        setup(document.add_section(WD_SECTION.NEW_PAGE), landscape=True)
        heading(chapter + '  ' + title, new_page=False)
        text('原=沿用已确认定义，新=新增候选；表名不代表已部署。逻辑分层不改变原表的既有物理落位。')
        table(['层级/状态', '对象与粒度', '写入职责', '为何拆分/主要作用', '后续合并与边界'], [
            (item['layer'] + '\n' + ('原' if item['id'].startswith('O') else '新'), item['name'] + '\n' + item['grain'],
             item['writer'], item['reason'], item['merge'] + '\n' + item['update']) for item in objects
        ], [2.4, 7.0, 5.0, 10.5, 14.1], size=9)
        text('下游业务读取以核心表为入口，不需拼接本页内部对象。内部保留来源和真实粒度，支持归并、核对及重跑；当前业务结论由核心统一提供。')

    setup(document.add_section(WD_SECTION.NEW_PAGE))
    heading('4  从来源到核心的合并流程', new_page=False)
    text('所有入口复用同一WF-B加工实现，只处理本批受影响票和必要关联数据，不等待五来源全部到齐、不为补一票重扫全池。')
    table(['步骤/阶段', '输入及处理', '输出与异常边界'], [
        (code + '\n' + phase, '输入：' + source + '\n处理：' + action, output + '\n边界：' + failure)
        for code, phase, source, action, output, failure in MERGE_STEPS
    ], [2.6, 8.0, 6.8], size=9)

    heading('5  同票合并示例与核心唯一性')
    text('以下为合成示意，不是客户数据或已完成的运行验证。同一张票在乐企、历史Excel、T&E重复出现，最后必须是一条核心记录。')
    table(['输入/阶段', '处理原则', '数量含义'], [
        ('乐企与Excel各有同票3条明细', '核对身份和关键金额后，按有依据的完整明细组选择，不将两份清单追加为6条。', 'DWD实际明细保持3条，而不是来源数乘3。'),
        ('T&E只有该票部分宽表信息', '可补充已证实信息，但不把费用行当商品明细、不覆盖更完整的实际清单。', '不以每个来源再新增一张业务票。'),
        ('同票另有2条适用业务要素', '要素按票和类型处理，分别汇成集合，不与3条明细直接交叉JOIN。', '不是3×2=6条核心记录。'),
        ('税检形成多项规则结论', '按本票适用规则和采购/T&E轨道归集分项及原因；未完成独立表达。', '规则条数不放大核心行数。'),
        ('写入核心', '票头 + 明细集合 + 要素集合 + 当前业务结论，一键一条；已有占用由C维护且不得清空。', 'iih_invoice_summary中该业务发票恰1行。'),
    ], [4.2, 8.0, 5.2])
    document.add_heading('键唯一不等于业务身份已经识别正确', level=2)
    text('沿既有inv_key约定核准号码、必要代码、票种差异和购方/机构归属。代码按字符串保留前导零，来源UUID和批次不加入跨源票身份。缺关键字段或同一票据出现归属矛盾时待核，不用随机键或不同来源键制造表面唯一。')
    document.add_heading('唯一性是发布门禁，不是DDL声明', level=2)
    text('输入、存量和发布范围都核验关键身份非空、重复键为0。Delta的主键/唯一约束不强制去重；MERGE也不保证新输入自身唯一、不清理目标旧重复。采用唯一新增入口B、写前归并、禁止旁路追加及失败阻断，不把这些设计描述当作现场验证结果。')

    heading('6  写入、发布与异常处理边界')
    text('核心表只保留一份当前业务真相。B与C是不同责任范围的写入者，不是互相覆盖整行的两个生产者；单Job串行也不自动提供跨Job安全。')
    table(['编号/主题', '设计约束', '失败边界与前提'], [(code + '\n' + title, rule, boundary) for code, title, rule, boundary in BOUNDARIES], [2.8, 7.2, 7.4], size=9)

    heading('7  Workflow 调用与业务使用')
    table(['Workflow', '主要职责', '交接方式', '边界'], WORKFLOWS, [2.0, 5.1, 5.1, 5.2], size=9)
    document.add_heading('业务端已有查询与后续流程', level=2)
    text('业务端查询核心后挑选候选，再调用C申请占用；预查未命中时由业务端直接调用F。预查不是锁定，C仍以提交时条件判断。若8张候选中1张已被其他单据占用，其余满足条件的票可成功，并逐票返回；冲突不覆盖别人的占用。')
    text('必要检查未完成不得占用。税检失败的真实票面仍保留，按轨道处置表达可用性；不把全部14项无差别套到每种票。父Job后续失败不自动释放，释放规则仍待业务后续定义。')

    heading('8  实施条件与待确认事项')
    text('架构与表职责可以作为实施设计基线；以下输入合同和业务处置仍须收敛。确认前不把假设当事实、不声称可直接上线，也不为补齐未知项预先创建复杂平台。')
    table(['编号/事项', '需确认内容', '责任与推进'], [(code + '\n' + title, question, owner) for code, title, question, owner in PENDING_DESIGN], [3.2, 8.8, 5.4], size=9)
    text('特别说明：历史文件可能按开票日期导出，乐企增量按归集日请求；“两个日期相接”不能证明覆盖无缝。启动通知要登记两套时间口径、机构/票类范围及对账结果。', True)

    heading('9  验收场景与恢复证据')
    text('每项留存输入范围、作业运行标识、核心前后结果及重试证据。平台任务成功、数据处理完成、业务允许使用、占用提交成功分别验收。')
    table(['编号/场景', '输入或操作', '通过证据'], [(code + '\n' + title, operation, evidence) for code, title, operation, evidence in ACCEPTANCE_DESIGN], [3.0, 6.6, 7.8], size=9)
    text('本版未执行Databricks读写、接口调用或故障演练。上述为验收要求，不能标注为已通过；本地文档生成与版式校验不替代数据唯一性、并发占用和安全验收。', True)

    heading('10  旧对象、配置复用与资料依据')
    table(['原对象', '本版处理'], [(item['name'], item['update']) for item in table_plan() if item['historical_only']], [6.0, 11.4])
    text('不删除、不改列，不把旧表名称视作实际部署事实。是否另作历史审计留存与保留期限另定；它们不再是当前发票判定的读取前提。')
    table(['能力', '处理原则'], [(title, detail) for _, title, detail in CONTROL_REQUIREMENTS], [4.0, 13.4])
    text('可选v_iih_invoice_summary仅直接读取核心做授权展示，不拼接其他状态表。普通业务端不直接写核心；原表需最小补充时单列变更获得批准。')
    document.add_heading('依据范围', level=2)
    table(['资料', '证据与边界'], [(path.name, scope) for _, path, scope in design_sources()], [7.4, 10.0], size=8.5)
    text('官方约束依据：learn.microsoft.com/en-us/azure/databricks/tables/constraints；MERGE依据：learn.microsoft.com/en-us/azure/databricks/delta/merge。精确运行时和目标环境行为仍需现场核对。')
    document.save(DESIGN_DOCX)


def validate_design_outputs():
    from docx import Document

    active = [table for table in table_plan() if not table['historical_only']]
    workbook = load_workbook(DESIGN_XLSX, read_only=False, data_only=False)
    try:
        assert len(workbook.sheetnames) == 8
        for name in ('01-分层表清单', '02-拆分与合并'):
            worksheet = workbook[name]
            assert worksheet.max_row == 20
            assert {worksheet.cell(row, 2).value for row in range(2, 21)} == {table['name'] for table in active}
        assert workbook['03-处理交接'].max_row == len(MERGE_STEPS) + 1
        assert workbook['04-设计边界'].max_row == len(BOUNDARIES) + 1
        assert workbook['05-实施条件'].max_row == len(PENDING_DESIGN) + 1
        assert workbook['06-验收场景'].max_row == len(ACCEPTANCE_DESIGN) + 1
        assert [tuple(row) for row in workbook['03-处理交接'].iter_rows(min_row=2, values_only=True)] == MERGE_STEPS
        for worksheet in workbook:
            assert worksheet.freeze_panes and worksheet.auto_filter.ref
            assert worksheet.sheet_properties.pageSetUpPr.fitToPage
            assert all(cell.data_type != 'f' for row in worksheet for cell in row)
    finally:
        workbook.close()
    document = Document(DESIGN_DOCX)
    content = '\n'.join([paragraph.text for paragraph in document.paragraphs]
                        + [cell.text for table in document.tables for row in table.rows for cell in row.cells])
    for table in active:
        assert table['name'] in content and table['reason'] in content and table['merge'] in content, table['name']
    for row in MERGE_STEPS + BOUNDARIES + PENDING_DESIGN + ACCEPTANCE_DESIGN:
        assert all(str(value) in content for value in row), row[0]
    for phrase in ('一票一行', '规则分项', '不生成DDL', '不展开字段定义', '不得占用', '不自动释放', '归集日', '当前业务真相'):
        assert phrase in content, phrase
    assert len(document.sections) == 4
    print('DESIGN OUTPUT CHECK OK: 8 sheets; 19 objects; reasons, merge rules and boundaries match Word')


def verify_design_office():
    import tempfile
    import fitz
    from PIL import Image, ImageDraw
    import win32com.client

    directory = Path(tempfile.mkdtemp(prefix='invoice-layer-design-'))
    pdf_path = directory / 'layer-design.pdf'
    word = win32com.client.DispatchEx('Word.Application')
    word.Visible = False
    opened = None
    try:
        opened = word.Documents.Open(str(DESIGN_DOCX), ReadOnly=True)
        opened.ExportAsFixedFormat(str(pdf_path), 17)
    finally:
        if opened is not None:
            opened.Close(False)
        word.Quit()
    sparse = []
    overflow = []
    images = []
    with fitz.open(pdf_path) as pdf:
        for index, page in enumerate(pdf):
            if len(page.get_text().strip()) < 150:
                sparse.append(index + 1)
            for block in page.get_text('blocks'):
                if block[0] < -2 or block[1] < -2 or block[2] > page.rect.width + 2 or block[3] > page.rect.height + 2:
                    overflow.append(index + 1)
            path = directory / f'page-{index + 1:02d}.png'
            page.get_pixmap(dpi=95).save(path)
            image = Image.open(path).convert('RGB')
            image.thumbnail((430, 610))
            images.append(image.copy())
        page_count = pdf.page_count
    contact = Image.new('RGB', (3 * 450, ((page_count + 2) // 3) * 650), '#dbe5e1')
    draw = ImageDraw.Draw(contact)
    for index, image in enumerate(images):
        left, top = (index % 3) * 450, (index // 3) * 650
        draw.text((left + 12, top + 8), f'Page {index + 1}', fill='#152f30')
        contact.paste(image, (left + 10, top + 30))
    contact_path = directory / 'contact.png'
    contact.save(contact_path)
    assert not sparse, ('sparse_pages', sparse)
    assert not overflow, ('overflow_pages', overflow)
    print(json.dumps(dict(office_pages=page_count, sparse_pages=sparse, overflow_pages=overflow,
                          pdf=str(pdf_path), contact=str(contact_path)), ensure_ascii=False))


def field_table_plan():
    tables = table_plan()
    for table in tables:
        if table['id'] == 'O06':
            table.update(layer='占用日志', title='占用判定与动作留痕候选',
                         writer='WF-C；身份修正动作经授权处理', historical_only=False,
                         update='Q44确认需要占用日志；原9列冻结，动作/操作者/前后依据等补充单列待批，不参与当前判定')
    return tables


def field_security(name, title):
    lowered = name.lower()
    if lowered in {'ext_json', 'fpbqmap', 'fpbq_map', 'fjysxx', 'safe_payload', 'safe_row_json', 'evidence_json'}:
        return '安全过滤后保留'
    if lowered in {'kpr', 'fhrxm', 'skrxm', 'drawer', 'reviewer', 'payee', 'traveler_name',
                   'traveler_id_no', 'employee_name', 'employee_id', 'receipt_user', 'attendees',
                   'password_area', 'qr_code'} or re.search(r'身份证|证件号码|证件号|患者|姓名|出行人|旅客名|医保|病历|性别|开票人|复核人|收款人|交款人', title):
        return '不采集（安全建议）'
    if re.search(r'bank|account|phone', lowered) or re.search(r'开户行|银行账号|电话|联系方式', title) or lowered in {'xsfzh', 'gmfzh', 'xsfkhh', 'gmfkhh', 'xsfdh', 'gmfdh'}:
        return '商业信息待确认'
    if re.search(r'remark|comment|content|purpose|allocation|error|message', lowered) or re.search(r'备注|原文|附加|标签|自由文本', title) or lowered in {'bz', 'fpbqmap', 'fjysxx'}:
        return '安全过滤后保留'
    return '按白名单保留'


def field_evidence():
    fields = source_inventory()
    for path, family, header_row in [(INPUT / '税号&Entity附表：公司信息.xlsx', 'ORG', 1), (RULES, 'RULE_CONFIG', 4)]:
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in workbook:
                for cell in next(sheet.iter_rows(min_row=header_row, max_row=header_row)):
                    if cell.value is not None:
                        fields.append(dict(id=f'S{len(fields) + 1:04d}', family=family, object=sheet.title,
                                           name=str(cell.value), title=str(cell.value), type='配置Excel表头',
                                           required='来源未声明', location=f'{path.name}/{sheet.title}!{cell.coordinate}',
                                           scope='既有配置输入；不复制示例业务值'))
        finally:
            workbook.close()
    index = {}
    for field in fields:
        field['security'] = field_security(field['name'], field['title'])
        if '医疗' in field['object'] and field['security'] == '按白名单保留':
            field['security'] = '医疗场景逐字段待确认'
        key = (field['family'], field['object'], field['name'])
        index.setdefault(key, []).append(field)
    return fields, index


def check_field_evidence():
    fields, index = field_evidence()
    assert sum(len(values) for values in index.values()) == len(fields)
    assert len({field['id'] for field in fields}) == len(fields)
    assert field_security('traveler_id_no', '有效身份证号') == '不采集（安全建议）'
    assert field_security('buyer_tax_id', '购买方税号') == '按白名单保留'
    assert field_security('bz', '备注') == '安全过滤后保留'
    assert field_security('xsfzh', '销售方账号') == '商业信息待确认'
    assert field_security('ext_json', '采集端已过滤身份证号等敏感键') == '安全过滤后保留'
    tables = field_table_plan()
    assert sum(not table['historical_only'] for table in tables) == 20
    assert next(table for table in tables if table['id'] == 'O06')['historical_only'] is False
    assert sum(len(table['columns']) for table in tables if table['id'].startswith('O')) == 199
    print(json.dumps(dict(source_fields=len(fields), ambiguous_source_keys=sum(len(values) > 1 for values in index.values()),
                          security=dict(Counter(field['security'] for field in fields)), current_objects=20,
                          original_columns=199), ensure_ascii=False))
    print('FIELD EVIDENCE CHECK OK; original definitions unchanged')


MGMT_FIELDS = {'source_system_code', 'source_record_id', 'source_file_path', 'etl_batch_id', 'load_time', 'record_hash', 'is_deleted'}
OFFICIAL_FIELDS = {'fpzt', 'fpyt', 'rzzt', 'ycpzzt', 'hzsdbs'}
CORE_TABLE = 'iih_invoice_summary'


def field_spec(name, datatype, title, group, source, rule, required='可空；缺失不补造',
               writer='WF-B', default='NULL', security=None, children=None):
    return dict(name=name, type=datatype, title=title, group=group, source=source, rule=rule,
                required=required, writer=writer, default=default,
                security=security or field_security(name, title), children=children or [])


def sql_struct(children, array=False):
    inner = 'STRUCT<' + ','.join(f"{child['name']}:{child['type']}" for child in children) + '>'
    return 'ARRAY<' + inner + '>' if array else inner


def invoice_shapes():
    frozen = {table['name']: table for table in frozen_tables()}
    header = []
    for column in frozen['iih_invoice_header']['columns']:
        name = column['name']
        if name in MGMT_FIELDS | OFFICIAL_FIELDS | {'inv_key', 'fpbq_map', 'fjysxx', 'completeness'}:
            continue
        if field_security(name, column['comment']) in ('不采集（安全建议）', '商业信息待确认'):
            continue
        rule = '来源映射后按票归并；同票关键字段冲突不按最后到达覆盖。'
        if name in {'fphm', 'zzfpDm', 'zzfphm', 'gmfnsrsbh', 'xsfnsrsbh'}:
            rule = '按字符串保留前导零；票种决定号码/代码语义。企业标识须排除个人证件值，不凭长度猜票种。'
        elif name == 'kprq':
            rule = '按源格式解析并统一时区；只有日期时午夜仅为技术表达，不冒充真实开票时刻。缺失不取请求时间。'
        elif column['type'].startswith('DECIMAL'):
            rule = 'TRY_CAST到既定精度，失败为NULL并标质量问题；不把缺失补0，不跨来源重复求和。'
        elif name in {'fppzDm', 'tdyslxDm', 'sflzfp'}:
            rule = '按受控票种/业务类型/红蓝票映射；未知值待确认，不直接等同接口请求票种。'
        elif name == 'bz':
            rule = '先按白名单及禁止值策略过滤，再供规则11/13使用；不得透传未审查自由文本。'
        required = '可空；缺失不补造'
        if name == 'fphm':
            required = '相应票种的主号码必填；与纸质票号映射核对'
        elif name in {'zzfpDm', 'zzfphm'}:
            required = '需纸质代码/号码的票种必填；其他可空'
        elif name == 'gmfnsrsbh':
            required = '身份规则需要时必填；不冒用调用方税号'
        elif name in {'kprq', 'fppzDm'}:
            required = '正常业务使用必需；缺失待补而非猜测'
        elif name in {'hjje', 'hjse', 'jshj'}:
            required = '对应金额核对/查验必需；缺失不补0'
        header.append(field_spec(name, column['type'], column['comment'].split('（')[0], '票面业务',
                                 '原DWD票头；乐企/Excel/T&E对应安全票面', rule, required))
    items = []
    for column in frozen['iih_invoice_item']['columns']:
        if column['name'] in MGMT_FIELDS | {'inv_key'}:
            continue
        rule = '选择已核对的完整明细组后按原序号保留；不同来源不追加相加，合法相同行不去重。'
        if column['name'] in {'slv', 'slv_num', 'slv_raw'}:
            rule = '小数/百分数字符串按来源语义转换；免税、不征税、零税率分别保留原语义，不一概转0。'
        items.append(field_spec(column['name'], column['type'], column['comment'].split('（')[0],
                                '实际商品明细', '原DWD实际明细', rule))
    items.append(field_spec('tax_treatment', 'STRING', '税收处理语义', '实际商品明细', '安全税率原值/业务标签',
                            'NORMAL/ZERO/EXEMPT/NON_TAXABLE/UNKNOWN为建议规范值；须按来源确认，UNKNOWN不视为通过。'))
    items.append(field_spec('source_line_ref', 'STRING', '来源明细定位', '实际商品明细', '来源记录及数组序号/Excel行',
                            '定位实际明细，不以内容指纹删除合法重复行。'))
    elements = [
        field_spec('element_type', 'STRING', '要素类型', '业务要素', '来源业务段及类型映射', '保留来源类型语义，未知类型不能猜测。', '每条要素必填'),
        field_spec('source_element_ref', 'STRING', '要素来源定位', '业务要素', '来源记录及段/行序号', '同票同类型多条记录分别保留。', '每条要素必填'),
    ]
    for column in frozen['iih_invoice_ext']['columns']:
        if column['name'] in MGMT_FIELDS | {'inv_key', 'tdyslx_dm', 'xh', 'ext_json'}:
            continue
        elements.append(field_spec(column['name'], column['type'], column['comment'].split('（')[0],
                                   '业务要素', '原DWD业务要素提升列', '仅来源实际存在且类型适用时填入；未知或不适用为NULL。'))
    elements.append(field_spec('safe_attributes_json', 'STRING', '安全专属属性', '业务要素', '该来源/票种的允许扩展字段',
                               '按来源、段、路径命名空间保留过滤后结构；不是原报文。未确认路径不自动同名映射。',
                               security='安全过滤后保留'))
    rules = [
        field_spec('rule_no', 'INT', '规则号', '税检分项', 'iih_ref_tax_rule.rule_no', '规则1~14。', '每分项必填'),
        field_spec('track', 'STRING', '业务轨道', '税检分项', '采购/T&E适用配置', 'purchase/te分别表达，不合并成一个可用布尔值。', '每分项必填'),
        field_spec('execution_status', 'STRING', '执行状态', '税检分项', '本次规则执行', 'NOT_EXECUTED/RUNNING/PASS/HIT/NOT_APPLICABLE/ERROR。', '每分项必填'),
        field_spec('action', 'STRING', '业务处置', '税检分项', '规则轨道处置配置', 'ALLOW/WARN/BLOCK/UNKNOWN；提示项不自动等于禁止。'),
        field_spec('reason_code', 'STRING', '原因码', '税检分项', '规则执行/输入完整性判断', '稳定技术原因与业务结果码分开。'),
        field_spec('reason', 'STRING', '安全原因说明', '税检分项', '规则解释模板', '模板化安全描述，禁止值不进入原因。', security='安全过滤后保留'),
        field_spec('evidence_json', 'STRING', '安全判定依据', '税检分项', '本次对应的安全票面/参考值', '仅业务必需的允许值；不能复制未过滤来源报文。'),
    ]
    references = [
        field_spec('source_system', 'STRING', '来源系统', '来源追溯', '实际接入系统', '保留T&E二级来源，如Concur；直采/间采不预建空数据。', '必填'),
        field_spec('source_record_id', 'STRING', '来源记录键', '来源追溯', '接入定位/源主键', '不是跨源业务发票键。', '必填'),
        field_spec('source_batch_id', 'STRING', '来源批次', '来源追溯', 'A/D/F或T&E交接范围', '固定来源处理范围，失败不提前推进。', '必填'),
        field_spec('content_hash', 'STRING', '安全内容指纹', '来源追溯', '过滤后的规范数据', '不能对未过滤敏感原文作持久化替代。'),
        field_spec('observed_at', 'TIMESTAMP', '取得时间', '来源追溯', '接入任务时钟', '技术取得时间，不冒充源更新时间或开票时间。'),
        field_spec('previous_inv_key', 'STRING', '获批纠正前的键', '来源追溯', '受控身份合并记录', '仅获批纠正后填，防止旧源记录再次形成第二张正常票。'),
        field_spec('resolution_ref', 'STRING', '身份处置依据', '来源追溯', '授权处理记录/审计关联', '不凭近似金额或相似号码自动合并；关联记录的承载方式待P-17批准。'),
    ]
    issues = [
        field_spec('issue_code', 'STRING', '问题码', '质量问题', '校验/归并步骤', '区分缺值、冲突、未知映射、日期精度及身份待核。', '必填'),
        field_spec('field_path', 'STRING', '问题字段路径', '质量问题', '当前字段模型', '指向标准字段或来源路径，不写原敏感值。'),
        field_spec('source_ref', 'STRING', '问题来源定位', '质量问题', '来源记录及字段位置', '可回到受控安全来源范围。'),
        field_spec('disposition', 'STRING', '处置', '质量问题', '质量规则', 'REVIEW/BLOCK/PENDING_INPUT等建议值，待业务批准映射。'),
    ]
    return dict(header=header, items=items, business_elements=elements, tax_results=rules,
                source_records=references, quality_issues=issues)


def core_field_specs():
    shapes = invoice_shapes()
    fields = [field_spec('inv_key', 'STRING', '统一发票键', '身份', '标准票据身份及购方映射',
                         '沿原口径核准；代码/号码保留前导零，缺键不随机补，来源/批次不加入跨源身份。', '必填且一票唯一')]
    fields.extend(dict(field) for field in shapes['header'])
    fields.extend([
        field_spec('company_code', 'STRING', '所属机构', '身份', '购方税号与iih_ref_org', '受控映射且与调用权限一致；目录声明需与票面核对。', '正常发布必填'),
        field_spec('request_fplx', 'STRING', '接口请求票种', '身份', '来源票种和iih_ref_fplx', '与fppzDm分开，未知映射不调用查验。', '需查验时必填'),
        field_spec('fpbq_map', 'STRING', '安全发票标签', '票面补充', '乐企fpbqMap', '只保留允许键及安全值，禁止原文透传。'),
        field_spec('fjysxx', 'STRING', '安全附加要素', '票面补充', '乐企fjysxx', '结构化清洗后序列化，未知结构先待核。'),
    ])
    for name, title in [('fpzt', '官方发票状态'), ('fpyt', '官方用途'), ('rzzt', '官方入账状态'),
                        ('ycpzzt', '官方异常凭证状态'), ('hzsdbs', '红字锁定标识')]:
        fields.append(field_spec(name, 'STRING', title, '官方状态', '有证据的官方返回/历史字段映射',
                                 '不从T&E审批/付款推导；未取得为NULL，不默认正常。'))
    fields.append(field_spec('official_observed_at', 'TIMESTAMP', '官方状态依据时间', '官方状态',
                             '对应状态取得记录', '与所用官方状态绑定，不用任意最新作业时间冒充。'))
    for name, title in [('items', '实际明细集合'), ('business_elements', '业务要素集合')]:
        fields.append(field_spec(name, sql_struct(shapes[name], array=True), title, '业务集合',
                                 'DWD按票分别聚集的实际记录', '先按票聚集再与票头一对一组装；NULL=未取得，空集合必须有无记录/不适用依据。',
                                 children=shapes[name], security='安全过滤后保留'))
    fields.extend([
        field_spec('verify_status', 'STRING', '验真状态', '验真', '有效查验结果或批准复用依据', 'NOT_CHECKED/PENDING/VERIFIED/NEGATIVE/ERROR；超时不是假票，HTTP成功不等于验真通过。', '必填', default='NOT_CHECKED'),
        field_spec('verified_at', 'TIMESTAMP', '验真时间', '验真', '对应有效查验', '仅已取得查验结果时赋值。'),
        field_spec('verify_basis', 'STRING', '验真依据', '验真', '接口及证据引用/批准复用策略', '区分单张查验、已有证据复用；不默认归集免验。'),
        field_spec('verify_detail', 'STRING', '安全验真说明', '验真', '查验返回的允许结果', '只存安全业务结论，不存原cyjgxx或身份证信息。', security='安全过滤后保留'),
        field_spec('verify_input_hash', 'STRING', '验真票面依据', '验真', '本次被验证的规范票据要素', '与当前数据不匹配时不得复用通过结果。'),
        field_spec('tax_status_purchase', 'STRING', '采购适用税检完成状态', '税检', '采购轨道本票适用且必要规则执行状态', 'NOT_CHECKED/RUNNING/COMPLETED/ERROR；完成不等于允许，禁用必要规则不算完成。', '必填', default='NOT_CHECKED'),
        field_spec('tax_status_te', 'STRING', 'T&E适用税检完成状态', '税检', 'T&E轨道本票适用且必要规则执行状态', '与采购轨道独立；C按本次业务轨道判断完成条件，不因另一轨道未知而误判本轨道。', '必填', default='NOT_CHECKED'),
        field_spec('tax_flag_purchase', 'STRING', '采购税检结论', '税检', '采购轨道适用规则和处置', 'ALLOW/WARN/BLOCK/UNKNOWN；规则11处置待确认。', '必填', default='UNKNOWN'),
        field_spec('tax_flag_te', 'STRING', 'T&E税检结论', '税检', 'T&E轨道适用规则和处置', 'ALLOW/WARN/BLOCK/UNKNOWN；不启用项按不适用而非假通过。', '必填', default='UNKNOWN'),
        field_spec('tax_results', sql_struct(shapes['tax_results'], array=True), '税检分项及原因', '税检',
                   '规则执行结果直接归集', '包含执行状态及原因，不只存命中；下游不依赖独立命中/流水表。', children=shapes['tax_results'], security='安全过滤后保留'),
        field_spec('tax_checked_at', 'TIMESTAMP', '税检执行时间', '税检', '对应本批执行', '与分项和依据版本同批赋值。'),
        field_spec('rule_version', 'STRING', '规则依据版本', '税检', '固定规则快照/规范化配置摘要', '原规则表无版本列时可在作业侧形成摘要，不擅改原表。'),
        field_spec('tax_reference_version', 'STRING', '参考依据版本', '税检', '固定税率/机构/票种等参考快照', '缺失或不一致时必要规则待处理；P-14关联未确认前不造版本。'),
        field_spec('tax_input_hash', 'STRING', '税检票面依据', '税检', '本批规范票面内容', '匹配当前data_version或明确的规则输入摘要才可使用。'),
    ])
    for name, datatype, title, rule in [
        ('occupancy_status', 'STRING', '当前占用状态', 'UNKNOWN/FREE/OCCUPIED；初始化范围与证据未核对不得默认FREE。'),
        ('occupy_source', 'STRING', '占用业务系统', '写获授权的实际调用系统，不信任任意来源字符串。'),
        ('occupy_doc_id', 'STRING', '占用业务单据', '与申请上下文一致；同系统不同单据也要判冲突。'),
        ('occupy_request_id', 'STRING', '取得占用的请求关联', '绑定调用方/批次/请求项的稳定关联，支持已占未返恢复。'),
        ('occupied_at', 'TIMESTAMP', '占用提交时间', '记录实际成功提交语义，不冒充源审批时间。'),
        ('occupancy_version', 'BIGINT', '占用变更序号', '受控操作递增，初始化/身份迁移需同样留痕；不因B重跑变化。'),
        ('occupancy_event_id', 'STRING', '本次占用日志关联', '与日志event_id关联；状态已提交但日志完成记录失败时据此恢复。'),
    ]:
        fields.append(field_spec(name, datatype, title, '占用', 'WF-C授权请求、初始化证据及审计关联', rule,
                                 '必填' if name == 'occupancy_status' else '成功占用或有据初始化时按合同必填', writer='WF-C；WF-B仅首次初始化UNKNOWN',
                                 default='UNKNOWN' if name == 'occupancy_status' else 'NULL'))
    fields.extend([
        field_spec('completeness', 'TINYINT', '票面完整度', '质量与发布', '适用票种必需票面集合', '沿0仅状态/1完整口径；完整不能替代验真/税检完成。', '必填', default='0'),
        field_spec('identity_status', 'STRING', '身份核对状态', '质量与发布', '跨源身份检查与受控纠错', 'CONFIRMED/PENDING/CONFLICT；可疑OCR不正常发布，身份迁移需授权及占用核对。', '必填', default='PENDING'),
        field_spec('quality_issues', sql_struct(shapes['quality_issues'], array=True), '质量问题集合', '质量与发布',
                   '标准化/归并规则', '仅代码与定位，不保存未过滤值。', children=shapes['quality_issues'], security='安全过滤后保留'),
        field_spec('publication_status', 'STRING', '处理发布状态', '质量与发布', '本批完整性与唯一性核对', 'PROCESSING/READY/FAILED；READY不等于业务允许，仍看轨道税检和占用。', '必填', default='PROCESSING'),
        field_spec('source_records', sql_struct(shapes['source_records'], array=True), '来源追溯集合', '管理',
                   '本票实际参与归并的来源记录', '保留当前有效来源关联及必要获批纠正链；重跑不无限追加，不把source_record_id当业务主键。', '正常发布必填', children=shapes['source_records']),
        field_spec('data_version', 'STRING', '安全票面内容版本', '管理', '规范票头、实际明细、业务要素的确定性摘要', '集合顺序稳定，排除占用和技术时间；用于检查失效判断。', '正常发布必填'),
        field_spec('etl_batch_id', 'STRING', 'B处理批次', '管理', '固定处理范围', '重试归属一致，不能只靠Job启动时间推断数据范围。', '必填'),
        field_spec('published_at', 'TIMESTAMP', '本版发布时间', '管理', 'B本次完成提交', '与本次业务内容及完成状态一并发布。'),
        field_spec('created_at', 'TIMESTAMP', '首次入核心时间', '管理', 'B首次创建', '后续归并及C操作不重置。', '必填'),
        field_spec('updated_at', 'TIMESTAMP', '当前记录更新时间', '管理', '最近受控写入', '技术时间不代替开票/源状态时间。', '必填', writer='WF-B/WF-C按实际写入'),
        field_spec('is_deleted', 'BOOLEAN', '受控失效标记', '管理', '获批修订/身份归并处置', '来源少行或付款完成不自动置真；已有占用先经授权处置并审计。', '必填', default='FALSE（初始）'),
    ])
    return fields


def other_new_field_specs():
    shapes = invoice_shapes()
    standard_header = shapes['header'] + [dict(field) for field in core_field_specs()
                                          if field['group'] in ('票面补充', '官方状态')]
    definitions = {}

    def specs(rows, group, writer):
        return [field_spec(name, datatype, title, group, source, rule, required, writer=writer)
                for name, datatype, title, source, rule, required in rows]

    definitions['iih_stg_leqi_record'] = specs([
        ('source_record_id', 'STRING', '安全来源记录键', '获取模式/批次/包或请求/记录位置', '稳定定位重跑范围，不作为业务发票唯一键。', '必填'),
        ('fetch_mode', 'STRING', '取得方式', '实际调用入口', 'INCREMENTAL/TARGETED，A/F分别赋值。', '必填'),
        ('nsrsbh', 'STRING', '授权机构税号', '受控机构配置', '与调用身份及票据归属核对。', '必填'),
        ('fplx', 'STRING', '接口请求票种', '接口请求', '保留实际请求码，不与票面码混用。', '必填'),
        ('gjrq', 'STRING', '归集日期', '增量接口请求', 'YYYYMMDD，定向查询必须NULL。', '增量必填'),
        ('packageno', 'INT', '包号', '增量请求', '从来源真实包号解析，定向查询必须NULL。', '增量必填'),
        ('packagecount', 'INT', '预期包数', '增量返回', '安全解析正整数；空包无票行时需台账另存，见变更提案。', '增量按返回'),
        ('query_request_id', 'STRING', '定向查询请求', 'F任务', '仅TARGETED填，与任务请求关联。', '定向必填'),
        ('source_index', 'INT', '包内或响应内序号', '解析顺序', '按实际取得顺序稳定生成，不能去掉合法重复。', '必填'),
        ('payload_schema', 'STRING', '来源结构标识', '接口票种及映射版本', '记录本次已识别格式；未知格式不盲目继续。', '必填'),
        ('safe_payload', 'STRING', '安全票面载荷', 'sjl/cyjgxx内存解码过滤', '仅允许字段及安全嵌套值，禁止原压缩流、身份证等落地。', '安全入STG必填'),
        ('payload_hash', 'STRING', '安全内容摘要', 'safe_payload规范化内容', '仅对过滤后数据计算，不能用原敏感值哈希替代删除。', '必填'),
        ('ingest_batch_id', 'STRING', '接入批次', 'A/F受控执行范围', '与台账和B范围关联，重试不混入新范围。', '必填'),
        ('received_at', 'TIMESTAMP', '取得时间', 'A/F时钟', '技术取得时点。', '必填'),
        ('record_status', 'STRING', '交接状态', '安全/结构校验', 'READY/REVIEW；不以READY表示业务检查通过。', '必填'),
        ('safe_error_code', 'STRING', '安全异常码', '解析/过滤校验', '只存代码与定位，不落原报文。', '异常时填'),
    ], '安全接入', 'WF-A/WF-F')
    definitions['iih_stg_excel_row'] = specs([
        ('source_record_id', 'STRING', '安全行键', '文件摘要/Sheet/原始行/处理版本', '稳定重放；源行号只定位，不充当同票关联键。', '必填'),
        ('file_sha256', 'STRING', '交接文件摘要', '受控上传文件', '识别重复投放；不对原敏感单元格另作持久摘要。', '必填'),
        ('file_path', 'STRING', '受控文件路径', 'landing相对路径', '路径按授权范围读取，不暴露签名URL或凭据。', '必填'),
        ('company_code', 'STRING', '目录声明机构', 'Entity文件夹', '与实际购方映射核对，不直接覆盖票面税号。', '受理时必填'),
        ('declared_period', 'STRING', '文件声明期间', '文件名', '仅作声称范围，不能假设固定4个月或等同归集日。', '可空待核'),
        ('sheet_name', 'STRING', '实际Sheet名称', '工作簿', '保留原名，支持多组不同Sheet。', '必填'),
        ('sheet_group', 'STRING', 'Sheet组标识', '模板名称及组号', '仅定位来源，不证明跨Sheet同票。', '可空'),
        ('source_row_number', 'BIGINT', '原始行号', '工作表行位置', '包含原物理行号，不按过滤后序号覆盖。', '必填'),
        ('row_role', 'STRING', '安全行角色', '已识别模板', 'HEADER/ITEM/ELEMENT/TOTAL/NOTE/UNKNOWN；未知不能当发票。', '必填'),
        ('header_signature', 'STRING', '表头结构签名', '真实表头列表', '用于检测模板变化，不采集示例敏感业务值。', '必填'),
        ('safe_row_json', 'STRING', '安全行内容', '允许列的单元格', '先过滤后持久化，保留语义而非未审查原文。', '必填'),
        ('template_version', 'STRING', '模板适配版本', 'WF-D解析配置', '变化需显式适配，不自动套旧列位。', '必填'),
        ('ingest_batch_id', 'STRING', '文件处理批次', 'WF-D受理范围', '同文件修订/替换按批准范围处理。', '必填'),
        ('loaded_at', 'TIMESTAMP', '安全行落地时间', 'WF-D时钟', '非开票日期。', '必填'),
        ('quality_code', 'STRING', '安全解析质量码', '格式/角色/归属校验', '异常留安全定位，不把未识别行静默丢弃。', '必填'),
    ], '历史安全接入', 'WF-D')
    for table in ['iih_cstg_leqi_invoice', 'iih_cstg_excel_invoice', 'iih_cstg_te_invoice']:
        roots = specs([
            ('source_system_code', 'STRING', '来源系统', '实际接入来源', '乐企/Manual_Inv_STA_Historical/T&E二级来源，按来源注册规范。', '必填'),
            ('source_record_id', 'STRING', '来源票记录键', 'STG定位或T&E invoice_id', '保留源身份，不以它替代跨源inv_key。', '必填'),
            ('source_batch_id', 'STRING', '来源范围批次', '接入/推送的固定范围', '可追溯本次读取边界，含不同业务对象就绪信息。', '必填'),
            ('inv_key', 'STRING', '规范发票身份候选', '已核准票种/号码/代码/购方', '缺键/冲突允许暂NULL留待核，不写入正常核心。', '满足身份条件后必填'),
            ('company_code', 'STRING', '所属机构', '购方与受控机构映射', '不使用源目录或任意请求值覆盖冲突购方。', '正常交DWD必填'),
        ], '来源标准化', 'WF-B')
        roots.append(field_spec('header', sql_struct(standard_header), '标准票头', '来源标准化', '来源实际票头及有证据状态',
                    '字段类型与票种/机构归一；状态/标签先过滤，无依据不默认正常。', children=standard_header))
        for name, title in [('items', '实际明细集合'), ('business_elements', '安全业务要素集合')]:
            roots.append(field_spec(name, sql_struct(shapes[name], array=True), title, '来源标准化', '来源实际对应结构',
                                    '未取得为NULL，不伪造一条空明细或用报销费用行充当商品明细。', children=shapes[name], security='安全过滤后保留'))
        roots.extend(specs([
            ('source_updated_at', 'TIMESTAMP', '来源真实更新时间', '实际源字段/固定快照依据', '来源没给则NULL，不以B启动时间补造；T&E独立关系变化也要捕获。', '按来源能力'),
            ('quality_status', 'STRING', '标准化质量状态', '结构/身份/金额校验', 'READY/INCOMPLETE/CONFLICT/UNKNOWN_MAPPING等建议值，READY不等于税检通过。', '必填'),
            ('record_hash', 'STRING', '安全标准内容指纹', '标准化安全内容', '固定排序后生成，保留合法重复项目。', '必填'),
            ('normalization_version', 'STRING', '标准化规则版本', '解析/映射配置', '重算时可识别使用了哪版映射。', '必填'),
            ('normalized_at', 'TIMESTAMP', '标准化时间', 'WF-B时钟', '技术处理时间。', '必填'),
        ], '来源标准化', 'WF-B'))
        roots.append(field_spec('quality_issues', sql_struct(shapes['quality_issues'], array=True), '质量问题定位', '来源标准化',
                                '本次校验', '不保存禁止值，缺字段/冲突/路径歧义需可定位。', children=shapes['quality_issues'], security='安全过滤后保留'))
        if table == 'iih_cstg_te_invoice':
            roots.append(field_spec('te_item_candidate', sql_struct(shapes['items']), 'T&E宽表项目候选', 'T&E边界',
                                    'r_invoice实际项目相关列', '仅保留宽表给出的项目线索，不据此承诺完整多行明细；确认后才形成实际items。',
                                    children=shapes['items'], security='安全过滤后保留'))
            links = specs([
                ('report_header_id', 'STRING', '源报销单键', 'header或invoice/match路径', '按真实关联键逐路径核对。', '关联存在时必填'),
                ('report_id', 'STRING', '源业务单据号', 'r_report_header.report_id', '业务字段非源唯一键。', '可空'),
                ('report_item_id', 'STRING', '源费用行键', 'r_report_item.report_item_id', '费用行不是发票明细。', '可空'),
                ('match_id', 'STRING', '匹配关系键', 'r_invoice_report_item_match主键', '按真实关系保留一票多费/多票一费，不重复计票金额。', '可空'),
                ('approval_status', 'STRING', '源审批状态', 'r_report_header.approval_status', '规范化已确认枚举；不是当前占用，退回不自动释放。', '可空'),
                ('payment_status', 'STRING', '源付款状态', 'r_report_header.payment_status', '未付款不等于未占用，付款完成不自动释放。', '可空'),
                ('matched_amount', 'DECIMAL(18,2)', '源匹配金额', 'r_invoice_report_item_match.matched_amount', '用于上下文核对，不与票面金额重复相加。', '可空'),
                ('updated_at', 'TIMESTAMP', '关系依据更新时间', '各独立源对象更新时间', '独立变化轴需契约，不只读取invoice更新时间。', '可空'),
            ], 'T&E业务上下文', 'WF-B')
            roots.append(field_spec('business_links', sql_struct(links, array=True), '源业务关联集合', 'T&E边界',
                                    '已有header/item/match按必要路径读取', '仅初始化、对账、身份核对的依据；不得覆盖C当前占用。', children=links))
        definitions[table] = roots
    definitions['iih_ops_backfill_task'] = specs([
        ('query_request_id', 'STRING', '定向请求批次', '业务端受控调用', '调用方作用域内固定，不因重试换号。', '必填'),
        ('request_item_id', 'STRING', '定向请求项', '调用方提供或受控生成', '能定位缺键/非法输入，不只依赖inv_key。', '必填'),
        ('caller_system', 'STRING', '实际调用方', '授权运行身份映射', '不信任任意传参声明。', '必填'),
        ('business_doc_id', 'STRING', '关联业务单据', '调用上下文', '仅关联查询，不产生占用。', '按业务提供'),
        ('company_code', 'STRING', '授权机构', '调用方授权及机构配置', '与nsrsbh/platform映射核对。', '必填'),
        ('fplx', 'STRING', '请求票种', '已确认来源票种映射', '按接口19请求码，不凭票号长度猜。', '调用前必填'),
        ('fpdm', 'STRING', '发票代码', '调用要素', '按票种条件必需，保留前导零。', '票种条件必填'),
        ('fphm', 'STRING', '发票号码', '调用要素', '字符串格式核对，不能用随机号替代。', '调用前必填'),
        ('kprq', 'DATE', '开票日期', '实际票面日期', '发接口时格式化YYYYMMDD，不取requested_at代替。', '调用前必填'),
        ('kpje', 'DECIMAL(18,2)', '查验金额', '对应票种定义的票面金额', '按票种分别取不含税/价税合计/车价等，契约未确认时不调用。', '票种条件必填'),
        ('jym', 'STRING', '查验校验码', '票面实际校验码', '只保留接口所需部分，受限访问/保留期限，禁止入普通日志。', '票种条件必填'),
        ('input_hash', 'STRING', '安全请求摘要', '规范请求要素', '同请求不同内容拒绝；不写密钥或完整未过滤载荷。', '必填'),
        ('task_status', 'STRING', '定向任务阶段', 'F及B交接', 'REGISTERED/RUNNING/WAITING_B/PUBLISHED/NO_RESULT/INVALID_INPUT/FAILED等；PUBLISHED须有B发布依据。', '必填'),
        ('attempt_count', 'INT', '尝试次数', 'F受控运行', '限次和退避可配置，不默认为10分钟。', '必填'),
        ('received_at', 'TIMESTAMP', '受理时间', 'F受理时钟', '非开票时间。', '必填'),
        ('started_at', 'TIMESTAMP', '开始时间', 'F运行', '排队未开始时NULL。', '可空'),
        ('finished_at', 'TIMESTAMP', '本次结束时间', '本次结果完成', '不是最终核心已可用的替代证据。', '可空'),
        ('api_result_code', 'STRING', '接口返回码', 'checkInputInvoice返回', '与增量空码、HTTP码和业务可用码分别解释。', '接口返回时填'),
        ('error_code', 'STRING', '安全异常码', '输入/网络/解析/B交接校验', '只存安全代码，超时不是假票。', '异常时填'),
        ('safe_result_detail', 'STRING', '安全处理说明', '允许的结果摘要', '不保存原cyjgxx，仅结论和安全定位。', '可空'),
        ('source_record_id', 'STRING', '安全STG关联', 'F安全写入N01', '无票面时不伪造STG行。', '取得票面时填'),
        ('processing_batch_id', 'STRING', 'B处理批次', 'B受控交接', '所有入口遵守B/C统一错峰。', '交B后填'),
        ('published_inv_key', 'STRING', '最终核心关联', 'B确认的业务发票键', '只有对应核心确实发布才写完成，不自动取得占用。', '发布后填'),
    ], '定向查询合同', 'WF-F；B只回传发布依据')
    return definitions


def flattened_fields(table, roots, status='新增建议'):
    records = []

    def visit(spec, prefix='', depth=0):
        path = prefix + spec['name']
        records.append(dict(table=table, path=path, depth=depth, status=status,
                            **{key: value for key, value in spec.items() if key != 'children'}))
        child_prefix = path + ('[].' if spec['type'].startswith('ARRAY<') else '.')
        for child in spec['children']:
            linked = dict(child)
            linked['writer'] = spec['writer']
            visit(linked, child_prefix, depth + 1)
    for root in roots:
        visit(root)
    return records


def new_field_model():
    definitions = other_new_field_specs()
    definitions[CORE_TABLE] = core_field_specs()
    return definitions, [row for table, roots in definitions.items() for row in flattened_fields(table, roots)]


def legacy_field_model():
    records = []
    for table in field_table_plan():
        if not table['id'].startswith('O'):
            continue
        for column in table['columns']:
            name = column['name']
            policy = field_security(name, column['comment'])
            rule = table['update']
            if policy == '不采集（安全建议）':
                rule += '；旧列保留定义，未获安全批准不填原值，ETL建议置NULL。'
            elif policy == '商业信息待确认':
                rule += '；商业字段未确认前不填，不能因旧列存在就默认允许。'
            elif policy == '安全过滤后保留':
                rule += '；仅保存允许字段和过滤后内容，不存未经审查原文。'
            if name == 'inv_key':
                rule += '；业务键需按票种/来源核准，缺键不随机补；不等于Delta强制主键。'
            if table['id'] == 'O06':
                rule += '；原is_occupied/occupy_source/doc保持判定时快照语义，不能冒充申请方或动作结果。'
            if table['id'] == 'O13' and name in {'vat_rates_raw', 'levy_rates_raw', 'allowed_rates'}:
                rule += '；现有三表未给出可靠关联，P-14前不编造；增值税与征收率不直接取并集。'
            row = field_spec(name, column['type'], column['comment'], table['layer'],
                             FROZEN_DDL.name + '/' + table['name'] + '.' + name,
                             rule, '原DDL可空' if column['nullable'] else '原DDL NOT NULL',
                             writer=table['writer'], default='原DDL未声明默认值', security=policy)
            row.update(table=table['name'], path=name, depth=0, status='原定义冻结',
                       physical_nullable=column['nullable'], definition=column['definition'])
            records.append(row)
    return records


def field_change_proposals():
    proposals = []

    def propose(table, name, datatype, title, source, rule, owner, change):
        row = field_spec(name, datatype, title, change, source, rule,
                         '按变更审批后的事件合同', writer=owner)
        if name in {'event_id', 'log_phase', 'request_source', 'request_item_id', 'action_type', 'action_result', 'actor_id', 'run_id', 'ingest_batch_id', 'file_path'}:
            row['required'] = '事件或受理记录必填'
        elif name in {'request_doc_id', 'before_state_json', 'after_state_json'}:
            row['required'] = '成功动作必填；拒绝/未决按实际已取得信息填写'
        elif name == 'related_inv_key':
            row['required'] = '仅获批身份纠正/占用迁移时必填'
        elif name == 'reason_code':
            row['required'] = '拒绝、异常或修复时必填'
        row.update(table=table, path=name, depth=0, status='新增列提案，未改原DDL', change_id=change)
        proposals.append(row)

    log = 'iih_occupy_result'
    for name, datatype, title, source, rule in [
        ('event_id', 'STRING', '稳定占用事件标识', '授权调用方/请求/请求项/动作', '同动作重试沿用事件关联，不用每次随机ID破坏幂等。'),
        ('log_phase', 'STRING', '留痕阶段', '受控操作阶段', 'INTENT/OUTCOME建议值；追加而非覆盖，逻辑键含event_id+phase，修复重复需受控。'),
        ('request_source', 'STRING', '申请业务系统', '调用方身份映射', '与原occupy_source的当前所有者语义分开。'),
        ('request_doc_id', 'STRING', '申请业务单据', '固定请求内容', '与原occupy_doc_id的占用所有者单据分开。'),
        ('request_item_id', 'STRING', '本次请求项', '调用方清单或规范派生', '同批次同票不同单据不能被错误合并为一条回执。'),
        ('action_type', 'STRING', '受控动作类型', '执行入口', '本期ACQUIRE、有据INITIALIZE、获批身份迁移关联动作；RELEASE仅保留扩展需求，不定义自动释放。'),
        ('action_result', 'STRING', '本次动作结果', '真实执行结果', 'REQUESTED/ACQUIRED/ALREADY_OWNED/CONFLICT/NOT_READY/DENIED/FAILED/UNCERTAIN为候选，与当前占用布尔值分开。'),
        ('before_state_json', 'STRING', '安全变更前状态', '提交前核心占用快照', '只含占用归属/版本等审计必需信息，不复制整票或敏感载荷。'),
        ('after_state_json', 'STRING', '安全变更后状态', '核心实际提交或拒绝时状态', '只有确认提交才能标成功，超时未决保留UNCERTAIN，不自动释放。'),
        ('actor_id', 'STRING', '受控执行身份', '运行主体/批准操作身份', '由受信运行环境提供，非随意传参姓名；权限及保留期按审计要求。'),
        ('run_id', 'STRING', '作业执行关联', 'Databricks运行标识', '用于技术追溯，不作为票据身份或业务幂等键。'),
        ('reason_code', 'STRING', '拒绝或修复原因', '授权/可用性/状态校验', '稳定原因码，详细解释不得携带禁止值。'),
        ('related_inv_key', 'STRING', '身份纠正关联键', '获批同票纠正处置', '仅用于旧键/新键关系追溯；两记录都有不同有效占用时不得自动迁移。'),
    ]:
        propose(log, name, datatype, title, source, rule, 'WF-C；身份处置另行授权', 'CH-01 占用日志最小补充候选')
    for name, datatype, title, source, rule in [
        ('ingest_batch_id', 'STRING', '接入处理范围', 'WF-A固定请求范围', '与STG和B交接关联，原包级业务键继续保留。'),
        ('expected_package_count', 'INT', '预期包数', 'getIncreInvDownApply.packagecount', '无票行时仍须记录完整包预期，不能仅依赖STG行中的包数。'),
        ('safe_record_count', 'BIGINT', '安全落地计数', '安全STG写入核对', '区别接口票数和实际可交接安全行，禁止过早标成功。'),
    ]:
        propose('iih_ops_ingest_batch', name, datatype, title, source, rule, 'WF-A', 'CH-02 接入交接字段缺口')
    for name, datatype, title, source, rule in [
        ('file_path', 'STRING', '受控文件路径', 'landing相对路径', '空文件/失败文件也可定位；不含签名令牌。'),
        ('ingest_batch_id', 'STRING', '文件处理范围', 'WF-D受理批次', '关联安全行和B处理范围。'),
        ('revision_mode', 'STRING', '获批修订模式', '交接合同/授权受理参数', 'INITIAL/SUPPLEMENT/REPLACE_SCOPE候选；未确认范围不删除旧票。'),
    ]:
        propose('iih_ops_file_registry', name, datatype, title, source, rule, 'WF-D', 'CH-03 文件修订定位缺口')
    return proposals


def check_field_model():
    definitions, rows = new_field_model()
    assert set(definitions) == {table['name'] for table in field_table_plan() if not table['id'].startswith('O')}
    assert len({(row['table'], row['path']) for row in rows}) == len(rows)
    core = definitions[CORE_TABLE]
    names = {field['name'] for field in core}
    assert {'inv_key', 'items', 'business_elements', 'tax_results', 'occupancy_status', 'occupancy_event_id', 'identity_status'} <= names
    assert {'tax_status_purchase', 'tax_status_te'} <= names and 'tax_status' not in names
    assert not {'kpr', 'fhrxm', 'skrxm', 'traveler_id_no', 'xsfzh', 'gmfzh'} & names
    assert next(field for field in core if field['name'] == 'occupancy_status')['default'] == 'UNKNOWN'
    assert all(row['type'] and row['source'] and row['rule'] and row['writer'] for row in rows)
    assert not any(row['security'] == '不采集（安全建议）' for row in rows)
    old_rows = legacy_field_model()
    assert len(old_rows) == 199
    assert {(row['table'], row['name'], row['type'], row['definition']) for row in old_rows} == {
        (table['name'], column['name'], column['type'], column['definition'])
        for table in frozen_tables() for column in table['columns']}
    proposals = field_change_proposals()
    assert not {(row['table'], row['name']) for row in proposals} & {(row['table'], row['name']) for row in old_rows}
    assert all(row['status'] == '新增列提案，未改原DDL' for row in proposals)
    assert 'fpbq_map' in {field['name'] for field in definitions['iih_cstg_leqi_invoice'][5]['children']}
    print(json.dumps(dict(new_tables=len(definitions), proposed_root_fields={table: len(fields) for table, fields in definitions.items()},
                          nested_fields=sum(row['depth'] > 0 for row in rows),
                          frozen_fields=len(old_rows), proposed_additions=len(proposals),
                          core_groups=dict(Counter(field['group'] for field in core))), ensure_ascii=False))
    print('FIELD MODEL CHECK OK; no DDL generated')


EXCEL_HEADER_MAP = {
    '发票代码': 'zzfpDm', '发票号码': 'zzfphm', '数电发票号码': 'fphm',
    '销方识别号': 'xsfnsrsbh', '销方名称': 'xsfmc', '购方识别号': 'gmfnsrsbh',
    '购买方名称': 'gmfmc', '开票日期': 'kprq', '发票票种': 'fppzDm',
    '特定业务类型': 'tdyslxDm', '是否正数发票': 'sflzfp', '备注': 'bz', '发票状态': 'fpzt',
}
EXCEL_ITEM_MAP = {
    '税收分类编码': 'sphfwssflhbbm', '货物或应税劳务名称': 'hwhyslwfwmc',
    '规格型号': 'ggxh', '单位': 'dw', '数量': 'fpjysl', '单价': 'fpjydj',
    '金额': 'je', '税额': 'se', '税率': 'slv_raw',
}
EXCEL_EXT_MAP = {
    '建筑服务发生地': 'jzfwfsd', '建筑项目名称': 'jzxmmc', '运输工具种类': 'ysgjzl',
    '运输工具牌号': 'ysgjph', '起运地': 'qyd', '到达地': 'ddd', '运输货物名称': 'yshwmc',
    '车牌号码': 'cphm', '通行日期起': 'txrqq', '通行日期止': 'txrqz',
}
TE_HEADER_MAP = {
    'invoice_number': 'fphm', 'invoice_code': 'zzfpDm', 'invoice_date': 'kprq',
    'invoice_type': 'fppzDm', 'buyer_name': 'gmfmc', 'buyer_tax_id': 'gmfnsrsbh',
    'seller_name': 'xsfmc', 'seller_tax_id': 'xsfnsrsbh', 'subtotal_amount': 'hjje',
    'subtotal_tax_amount': 'hjse', 'total_amount': 'jshj', 'total_amount_cn': 'jshjdx', 'remarks': 'bz',
}
TE_ITEM_MAP = {
    'item_name': 'xmmc', 'specification_model': 'ggxh', 'unit': 'dw', 'quantity': 'fpjysl',
    'unit_price': 'fpjydj', 'amount_excluding_tax': 'je', 'tax_rate': 'slv_raw', 'tax_amount': 'se',
}
TAX_REFERENCE_MAP = {
    'sphfwssflhbbm': 'sphfwssflhbbm', 'fjbm': 'parent_code', 'tdyslxdm': 'tdys_label',
    'sphfwmc': 'goods_name', 'hgjcksppm': 'hs_codes', 'sphfwfljc': 'short_name',
    'qyrq': 'enabled_date', 'tyrq': 'disabled_date', 'cezs': 'diff_levy', 'gjz': 'keywords',
    'sfhzx': 'is_summary', 'bzs': 'non_taxable', 'company_code': 'company_code',
    'company_name': 'org_name', 'company_taxcode': 'nsrsbh',
}


def source_field_mappings():
    sources, index = field_evidence()
    shapes = invoice_shapes()
    header_names = {field['name'].lower(): field['name'] for field in shapes['header']}
    item_names = {field['name'].lower(): field['name'] for field in shapes['items']}
    promoted = {column['name'] for table in frozen_tables() if table['name'] == 'iih_invoice_ext'
                for column in table['columns']} - MGMT_FIELDS - {'inv_key', 'tdyslx_dm', 'xh', 'ext_json'}
    mappings = []

    def append(field, treatment, targets, transform, confirmation='设计候选，需按样本验证'):
        mappings.append(dict(field, treatment=treatment, targets=targets,
                             transform=transform, confirmation=confirmation))

    def header_route(field, source_table, target, stage=None):
        prefix = [stage] if stage else []
        targets = prefix + [source_table + '.header.' + target,
                            'iih_invoice_header.' + target, CORE_TABLE + '.' + target]
        append(field, '标准字段映射', targets,
               '经类型/票种/机构映射与同票归并，不直接最后覆盖；号码代码须按实际票种选择，非全部同名直拷。')

    def extension_route(field, source_table, stage=None, reason='来源专属信息按来源/段/路径命名空间保留，禁止未知结构直接透传。'):
        suffix = '#' + field['object'] + '.' + field['name']
        targets = ([stage] if stage else []) + [source_table + '.business_elements[].safe_attributes_json' + suffix,
                   'iih_invoice_ext.ext_json' + suffix, CORE_TABLE + '.business_elements[].safe_attributes_json' + suffix]
        append(field, '安全扩展映射', targets, reason, '精确结构路径/允许字段待逐项确认，未确认不得投产')

    for field in sources:
        family, obj, name = field['family'], field['object'], field['name']
        if '非当前19' in field['scope'] or field['scope'] == '模板说明，不入票面':
            append(field, '范围外或模板说明', [], '仅保留字段证据，不进入本期票面。', '范围登记')
            continue
        if field['security'] == '不采集（安全建议）':
            append(field, '默认不采集', [], '安全建议：不读入业务DataFrame，不进入STG/核心/日志；原列保留定义不填原值。', '需安全负责人确认允许清单')
            continue
        if field['security'] in ('商业信息待确认', '医疗场景逐字段待确认'):
            append(field, '安全审批待定', [], '本版不默认放行；允许后再补目标映射，不能先落原文再过滤。', '安全审批前阻断该字段持久化')
            continue
        if family == 'LEQI':
            stage = 'iih_stg_leqi_record.safe_payload#' + obj + '.' + name
            standard = 'iih_cstg_leqi_invoice'
            ambiguous = len(index[(family, obj, name)]) > 1
            if name in ('fpbqMap', 'fjysxx'):
                header_route(field, standard, 'fpbq_map' if name == 'fpbqMap' else 'fjysxx', stage)
            elif not ambiguous and '/货物信息' in obj and name.lower() in item_names:
                target = item_names[name.lower()]
                append(field, '实际明细映射', [stage, standard + '.items[].' + target,
                       'iih_invoice_item.' + target, CORE_TABLE + '.items[].' + target],
                       '保留真实项目粒度；同票明细整组选取，税率及金额按源单位解析。')
            elif not ambiguous and '/主信息' in obj and name.lower() in header_names:
                header_route(field, standard, header_names[name.lower()], stage)
            elif not ambiguous and name in promoted:
                append(field, '业务要素提升', [stage, standard + '.business_elements[].' + name,
                       'iih_invoice_ext.' + name, CORE_TABLE + '.business_elements[].' + name],
                       '仅对应适用业务类型与真实路径提升，未提供为NULL，不把其他票种同名字段强行合一。')
            elif not ambiguous and name.lower() in header_names:
                target = header_names[name.lower()]
                append(field, '跨票种候选映射', [stage, standard + '.header.' + target,
                       'iih_invoice_header.' + target, CORE_TABLE + '.' + target],
                       '同名不是语义证明；逐票种核对金额、票种、号码以及字段层级后才启用。', '按票种样本待确认')
            else:
                extension_route(field, standard, stage,
                                '同名字段层级有歧义，按源段/位置核对后才映射。' if ambiguous else '票种专属字段保留安全命名空间，不靠名字猜业务含义。')
        elif family == 'EXCEL':
            standard = 'iih_cstg_excel_invoice'
            stage = 'iih_stg_excel_row.safe_row_json#' + obj + '.' + name
            if name in EXCEL_HEADER_MAP:
                header_route(field, standard, EXCEL_HEADER_MAP[name], stage)
            elif obj == '发票基础信息' and name in {'金额', '税额', '价税合计'}:
                header_route(field, standard, {'金额': 'hjje', '税额': 'hjse', '价税合计': 'jshj'}[name], stage)
            elif obj == '信息汇总表' and name in EXCEL_ITEM_MAP:
                target = EXCEL_ITEM_MAP[name]
                append(field, '实际明细映射', [stage, standard + '.items[].' + target,
                       'iih_invoice_item.' + target, CORE_TABLE + '.items[].' + target],
                       '识别实际明细而非合计/说明；数量单价原值按原DWD类型承接，百分比与免税语义分别解析。')
            elif name in EXCEL_EXT_MAP and obj in {'建筑服务', '货物运输服务', '通行费数电发票'}:
                target = EXCEL_EXT_MAP[name]
                append(field, '业务要素提升', [stage, standard + '.business_elements[].' + target,
                       'iih_invoice_ext.' + target, CORE_TABLE + '.business_elements[].' + target],
                       '按真实Sheet业务类型匹配，不把旅客到达地冒充货运到达地。')
            elif name == '序号':
                append(field, '仅来源定位', [stage], '原始序号作为来源定位保留，不能直接当跨Sheet发票键或DWD全局明细序号。')
            else:
                extension_route(field, standard, stage,
                                '信息汇总表的价税合计不直接当整票合计；不动产中的产权证/车牌号不得代替坐落地址；按真实语义保留待核。')
        elif family == 'TE':
            standard = 'iih_cstg_te_invoice'
            if obj == 'r_invoice' and name == 'invoice_number':
                append(field, '票号条件映射', [standard + '.header.fphm', standard + '.header.zzfphm',
                       'iih_invoice_header.fphm', 'iih_invoice_header.zzfphm',
                       CORE_TABLE + '.fphm', CORE_TABLE + '.zzfphm'],
                       '按已确认票种和代码/号码语义分流；传统纸质票号不能因字段同名被当成数电号码，不无条件同时填两列。',
                       'P-08/P-13票种与号码分流需样本确认')
            elif obj == 'r_invoice' and name in TE_HEADER_MAP:
                header_route(field, standard, TE_HEADER_MAP[name])
            elif obj == 'r_invoice' and name in TE_ITEM_MAP:
                target = TE_ITEM_MAP[name]
                append(field, 'T&E项目线索', [standard + '.te_item_candidate.' + target,
                       standard + '.business_elements[].safe_attributes_json#TE_ITEM_CANDIDATE.' + name,
                       'iih_invoice_ext.ext_json#TE_ITEM_CANDIDATE.' + name,
                       CORE_TABLE + '.business_elements[].safe_attributes_json#TE_ITEM_CANDIDATE.' + name],
                       '仅宽表项目线索，不据此认定完整实际明细；不能把费用行拼进items。', '完整项目粒度待来源样本确认')
            elif obj == 'r_invoice' and name == 'invoice_id':
                append(field, '来源主键', [standard + '.source_record_id', CORE_TABLE + '.source_records[].source_record_id'],
                       '保留源UUID定位；不能作为跨源发票身份。')
            elif name == 'updated_at' and obj != 'r_support_attachment':
                append(field, '独立变化依据', [standard + '.source_updated_at', standard + '.business_links[].updated_at'],
                       '发票、单据和匹配分别捕获变化；单个MAX不能证明删除或解绑已捕获。', 'P-07/P-15水位及删除合同待确认')
            elif obj in {'r_report_header', 'r_report_item', 'r_invoice_report_item_match', 'r_invoice'} and name in {
                    'report_header_id', 'report_id', 'report_item_id', 'invoice_report_item_match_id',
                    'approval_status', 'payment_status', 'matched_amount'}:
                target = 'match_id' if name == 'invoice_report_item_match_id' else name
                append(field, 'T&E业务上下文', [standard + '.business_links[].' + target],
                       '按真实关系保留；供身份核对/初始化/对账，不自动写核心占用或释放。')
            elif obj == 'r_invoice_report_item_match' and name == 'invoice_id':
                append(field, '仅源关联', [standard + '.source_record_id'], '关联到实际源invoice_id，不拿匹配行号冒充发票身份。')
            elif obj == 'r_invoice':
                extension_route(field, standard, reason='按原票种专属语义保存安全线索；invoice_unique_key不作权威键，OCR状态不作验真通过。')
            else:
                append(field, '留在原业务系统', [], '费用、附件正文及非必要报销信息不复制到票池；不把报销金额当票面金额。', '按需读取上下文，其余不搬运')
        elif family == 'TAX':
            if obj == 'digital_invoice_tax_classification_code_mapping' and name in TAX_REFERENCE_MAP:
                append(field, '参考字段候选', ['iih_ref_tax_rate.' + TAX_REFERENCE_MAP[name]],
                       '按机构、编码及适用日期规则整理；仅字段可对应，不证明税率关系已成立。', 'P-14关系/业务语义待确认')
            elif name == 'tax_percentage':
                append(field, '税率关系阻塞', ['iih_ref_tax_rate.allowed_rates'],
                       '必须先确认关联与量纲0.13/13.00；不能凭数值列存在就直接生成允许税率集合。', 'P-14未答前不得执行派生')
            elif name in {'product_tax_category_code', 'product_tax_category_code_version', 'preferential_policy',
                          'preferential_policy_id', 'zero_rate_id', 'product_tax_category_name'}:
                append(field, '参考关系待核', [], '源表保留，关联/零税率/优惠政策语义确认后参与规则1，不新增假外键。', 'P-14业务口径待确认')
            else:
                append(field, '参考版本与有效性', [CORE_TABLE + '.tax_reference_version'],
                       '创建/更新/删除/版本等只参与受控参考快照及有效性判断，不把整行参考数据复制给每张票。', '有效状态/同步合同待确认')
        elif family == 'API':
            endpoint, direction = obj.split('.')
            if name in {'sjl', 'cyjgxx'}:
                append(field, '内存解码后过滤', ['iih_stg_leqi_record.safe_payload'],
                       'gzip/base64不是加密；原值不落地，解码与递归过滤后才写安全载荷。')
            elif direction == 'request' and endpoint == 'checkInputInvoice' and name in {'fplx', 'fpdm', 'fphm', 'kprq', 'kpje', 'jym'}:
                append(field, '定向请求参数绑定', ['iih_ops_backfill_task.' + name],
                       '这是请求合同而非新票面事实；日期格式YYYYMMDD，金额/代码/校验码按票种条件组装。', 'P-13要素来源及格式待联调')
            elif name == 'sydwptbh':
                append(field, '受控配置输入', ['iih_ref_org.sydwptbh'], '平台编号由授权机构配置取得，不接受任意声明，不写业务核心。')
            elif name == 'to':
                append(field, '仅接口路由', [], '由固定接口配置设置，不作为发票业务字段。')
            elif name == 'packagecount':
                append(field, '采集完整性', ['iih_stg_leqi_record.packagecount', 'iih_ops_ingest_batch.expected_package_count'],
                       '安全转INT；空数据无STG行仍须登记预期包数，原台账补列待批。')
            elif endpoint == 'getInvUseStatusInfo' and direction == 'response' and name in OFFICIAL_FIELDS:
                targets = ['iih_cstg_leqi_invoice.header.' + name, 'iih_invoice_header.' + name, CORE_TABLE + '.' + name]
                if name != 'hzsdbs':
                    targets.append('iih_invoice_status_chain.' + name)
                append(field, '官方状态映射', targets,
                       '仅有明确返回依据才更新；无值不默认正常，不由报销审批/付款推断。', '实际状态接口调用范围另行确认')
            elif endpoint == 'getIncreInvDownApply' and name in {'nsrsbh', 'fplx', 'gjrq', 'packageno'}:
                append(field, '增量控制元数据', ['iih_stg_leqi_record.' + name, 'iih_ops_ingest_batch.' + name],
                       '按真实归集日/包号/机构关联；不把请求归集日当开票日。')
            elif name == 'returncode':
                target = {'checkInputInvoice': 'iih_ops_backfill_task.api_result_code',
                          'getIncreInvDownApply': 'iih_ops_ingest_batch.status'}.get(endpoint)
                append(field, '接口结果控制', [target] if target else [],
                       '按接口分别解释原码；官方状态查询不写增量包台账，单张查验不套用增量04为空；Job状态另计。')
            elif name == 'returnmsg':
                append(field, '安全技术说明', [], '仅经过安全模板化后进入相应运行错误说明，不能原文透传日志。')
            else:
                append(field, '接口合同/附加依据', [], '按接口方向绑定既有业务或控制信息；未明确语义的返回值先登记，不自动填当前结论。', '接口适配待逐项核对')
        elif family == 'ORG':
            target = {'Company Code': 'company_code', '名称': 'org_name', '纳税人识别号': 'nsrsbh'}.get(name)
            append(field, '机构配置', ['iih_ref_org.' + target] if target else [], '按授权配置维护，实际值不复制进设计文档。', '结构已核对；配置内容另验收')
        elif family == 'RULE_CONFIG':
            if obj.startswith('01-'):
                mapping = {'规则号': 'rule_no', '税务检查规则（原文）': 'rule_desc', '校验对象': 'check_object',
                           '采购侧类型': 'purchase_type', '采购侧处置': 'purchase_action', 'T&E 类型': 'te_type', 'T&E 处置': 'te_action'}
                table = 'iih_ref_tax_rule'
            else:
                mapping = {'编码': 'result_code', '数据状态': 'status_name', '结果含义': 'meaning', '性质': 'nature',
                           '采购端操作': 'purchase_action', 'T&E 操作': 'te_action'}
                table = 'iih_ref_result_code'
            append(field, '既有规则配置', [table + '.' + mapping[name]] if name in mapping else [],
                   '原种子作为输入；开发判定要点/特殊处置待业务确认，不允许任意上游覆盖。', '规则定义与本票执行结果分开')
        else:
            raise AssertionError(field)
    return mappings


def check_field_mappings():
    definitions, new_rows = new_field_model()
    old_rows = legacy_field_model()
    proposals = field_change_proposals()
    targets = {row['table'] + '.' + row['path'] for row in new_rows + old_rows + proposals}
    mappings = source_field_mappings()
    sources, _ = field_evidence()
    assert len(mappings) == len(sources)
    assert {row['id'] for row in mappings} == {row['id'] for row in sources}
    for row in mappings:
        assert row['transform'] and row['treatment'] and row['confirmation']
        for target in row['targets']:
            assert target.split('#', 1)[0] in targets, (row['id'], target)
        if row['treatment'] in {'默认不采集', '安全审批待定', '范围外或模板说明'}:
            assert not row['targets'], row['id']
    assert not any(row['family'] == 'TE' and row['name'] in {'tax_class_code', 'sphfwssflhbbm'} for row in sources)
    assert any(row['name'] == 'tax_percentage' and row['confirmation'] == 'P-14未答前不得执行派生' for row in mappings)
    assert not any(target.startswith('iih_ops_ingest_batch.') for row in mappings
                   if row['object'].startswith('getInvUseStatusInfo.') for target in row['targets'])
    assert all('te_item_candidate' in ' '.join(row['targets']) for row in mappings if row['treatment'] == 'T&E项目线索')
    invoice_number = next(row for row in mappings if row['family'] == 'TE' and row['object'] == 'r_invoice' and row['name'] == 'invoice_number')
    assert invoice_number['treatment'] == '票号条件映射' and CORE_TABLE + '.zzfphm' in invoice_number['targets']
    print(json.dumps(dict(evidence=len(sources), source_groups=dict(Counter(row['family'] for row in sources)),
                          dispositions=dict(Counter(row['treatment'] for row in mappings)),
                          mapped_target_paths=len({target.split('#', 1)[0] for row in mappings for target in row['targets']})), ensure_ascii=False))
    print('FIELD MAPPING CHECK OK: every source accounted for; all candidate target paths declared')


FIELD_CONTRACTS = [
    ('FC-01', '数量与定义边界', '核心73个顶层字段为本版实际清单；集合内部路径另计。原15表199列按原DDL回读，不将补列提案混作既有字段。', '新增字段为评审建议，未执行建表、迁移或类型变更。'),
    ('FC-02', '业务键与安全值', 'inv_key沿既有票据身份口径核准。来源UUID、文件批次、请求号不是跨源票键；缺关键身份不随机补。', '代码号码保持字符串及前导零；纯格式校验不能替代验真，不假定每票种都有可计算校验位。'),
    ('FC-03', '错峰编排', '按用户确定的B结束后C运行；A/D/F/T&E触发的B均服从同一调度编排和就绪条件，补跑/重试也不能越过。', '本版不以常态并发为设计前提；实际完成信号及异常冲突重试兜底需联调，不承诺绝对零冲突或秒级响应。'),
    ('FC-04', '核心写入归属', 'B唯一创建核心行并更新票面、验真、税检和来源依据；C只受控更新占用。字段分组标明写入者，禁止UPDATE SET *覆盖整行。', '核心创建时occupancy_status=UNKNOWN，不能默认FREE；已有占用和事件关联不得被B重跑清空。'),
    ('FC-05', '当前可用性', '授权及身份有效、publication_status=READY、必要票面齐备、必要验真有效、本次轨道税检完成且处置允许、当前无他方有效占用才可提交。', '采购和T&E完成状态分开；提示按轨道政策，不默认拒绝；未知、超时、缺参考不当通过。'),
    ('FC-06', '失效与重新发布', '相关票面/规则/参考发生变化时旧检查先失效；处理结束后对应数据、分项结果、依据与发布状态一起提交。', 'READY仅代表本次数据处理结果已发布，不等于税检允许或占用成功；失败不清除已有占用。'),
    ('FC-07', '集合与金额', 'items仅来自已确认实际明细，T&E宽表项目先存te_item_candidate；业务要素按类型及来源定位保留。集合先按票聚合再与票头关联。', 'NULL表示未取得，空集合需无记录/不适用证据；不将费用明细当商品明细，不跨来源相加或删除合法重复行。'),
    ('FC-08', '占用日志与恢复', '建议event_id关联INTENT和OUTCOME追加记录；先记录受理/变更前依据，核心受控提交后记实际结果，核心occupancy_event_id可用于已占未返核对。', '这是待批协议而非跨表原子事务。意图记录失败不提交，结果留痕失败由受控对账恢复；不能仅因日志缺失重复分配或自动释放。'),
    ('FC-09', '身份纠正与合并', '格式/官方证据比对只形成候选；可疑票不正常放行。获批同票后先阻断受影响票的正常使用，核对新旧身份、来源和当前占用，再在错峰窗口受控归并。', '两条已有不同有效所有者时必须待人工处置，不自动迁移。previous_inv_key/resolution_ref用于防止旧源再次生成重复票，旧记录退役/清理合同仍需批准。'),
    ('FC-10', '核心与历史', '核心保存当前完整业务结果，原占用结果拟复用作动作历史；原tax_check_hit/check_log仅保留定义，不成为当前判定的必读表。', '当前核心不能原样重建所有过去失败回执，回执重试/保留期限由调用合同确定；纯身份修正审计不擅自冒充占用事件。'),
    ('FC-11', '安全审核', '本版安全分类是设计建议而非生产过滤器。禁止值不入业务DataFrame/临时文件/日志；医疗场景、商业信息和未知嵌套路径逐项审批。', 'JSON/集合必须递归白名单；不因原列存在就允许敏感值，也不把所有非命中正则字段视为已获授权。'),
    ('FC-12', '发布与验收', '源范围就绪、关键字段非空、同票归并、核心重复键0、头子关联和金额对账分别验收；字段映射候选需实际票种样本验证。', '本地字段文档校验不等于Databricks唯一性、权限、错峰、验真或审计验收，DDL仍未生成。'),
]

FIELD_OPEN_ITEMS = [
    ('G-01', '安全允许清单', '个人字段默认不采集建议、商业信息和医疗专属字段的允许范围与保留方式。', '安全/业务', '未批准字段不进入生产允许清单'),
    ('G-02', '同名字段路径', '25组同名来源字段存在段内上下文歧义；按真实嵌套路径及票种核对，不只按名称连接。', '接口/我方', '来源映射页按确认状态筛选'),
    ('G-03', 'T&E项目完整性', 'T&E字典没有税收分类编码；宽表项目不证明完整多行明细，不能以report_item替代。', 'T&E/业务', '规则1等必要输入不足需补票面或明确待处理'),
    ('G-04', '历史不动产要素', '现有不动产Sheet列为产权证/车牌号，未见坐落地址；不能借其中一列补bdczldz。', '业务/数据方', '对应规则9/10缺输入不默认通过'),
    ('G-05', '税率三表关系', '分类编码、政策/零税率与tax_percentage的关联、量纲、机构/日期和有效性语义。', '客户参考数据负责人', 'P-14确认前不派生allowed_rates'),
    ('G-06', '占用日志变更', 'CH-01的13项补列候选、事件阶段/回执恢复/访问权限/保留期限及原列语义保持。', '我方/业务/平台', '逐项批准后再改DDL，未批准不声称审计已完整'),
    ('G-07', '台账最小补充', 'CH-02/03共6项接入范围、预期包数和文件修订定位缺口，先核平台现有能力。', '平台/我方', '能由已验证平台元数据承接则不重复加列'),
    ('G-08', 'T&E触发与错峰', '源对象独立更新/删除、就绪范围、prod实际表名、推送调用与补跑均服从B/C错峰。', 'T&E/平台/我方', '调度依赖验证，不仅看不同cron时间'),
    ('G-09', '身份纠正合同', '保留哪条事实、源修正如何持续生效、冲突占用如何人工处置、旧核心记录如何退役。', '我方/业务', '不通过相似号码/金额自动认定同票'),
    ('G-10', '初始化与释放', '存量已用证据与初始化范围；释放事件、授权、日志和自动化后续专题确认。', '业务/三端', 'UNKNOWN不默认FREE，付款或任务失败不自动释放'),
    ('G-11', '实际票种映射', '19请求票类与票面结构/代码/号码/日期/金额字段逐项核对；缺资料类型不能猜填。', '接口/我方/业务', '跨票种候选仅为评审映射，不等于已实现适配'),
]

FIELD_ACCEPTANCE = [
    ('F01', '同源同票重复及跨源同票', '主键映射一致，核心一票一行；合法重复明细保留而金额不重复计。'),
    ('F02', '采购/T&E分轨', 'TE必要规则完成、采购缺资料时，分别表达完成/未知；C按本次轨道判定。'),
    ('F03', '敏感及未知嵌套', '合成身份证/个人信息/自由文本覆盖各路径；无禁止值落STG、核心、日志或临时载体。'),
    ('F04', '原表兼容', '15表199原列名称、类型、可空声明和定义原文一致；补列只在变更提案中出现。'),
    ('F05', '来源和配置缺失', '无分类编码、税率关系未知、必要要素不全、参考版本失效时，不产生假通过。'),
    ('F06', '占用与日志失败', '部分成功、同请求重试、已占未返、日志完成记录失败均不重复分配、不自动释放。'),
    ('F07', '错峰与异常兜底', 'A/D/F/T&E触发及补跑均经同一编排；B实际结束后C执行，异常重叠按受控重读处理。'),
    ('F08', '已发布身份纠正', '不同有效占用不自动迁移；获批合并后旧来源不再次生成第二张正常票，动作可追溯。'),
    ('F09', '日期与金额形态', '日期不以请求时间补造，百分比/零税率/免税/不征税不混淆；小数精度失配可定位。'),
    ('F10', '接口控制分离', '官方状态查询不写增量包台账，定向请求不伪造gjrq/packageno，HTTP/接口/业务结果分别解释。'),
]


def linked_field_rows():
    definitions, new_rows = new_field_model()
    rows = new_rows + legacy_field_model() + field_change_proposals()
    mappings = source_field_mappings()
    links = []
    by_target = {}
    for source in mappings:
        for target in source['targets']:
            base = target.split('#', 1)[0]
            links.append((source['id'], source['family'], source['object'], source['name'],
                          base.split('.', 1)[0], base.split('.', 1)[1], target,
                          source['treatment'], source['confirmation']))
            by_target.setdefault(base, set()).add(source['id'])
    for row in rows:
        row['evidence_ids'] = sorted(by_target.get(row['table'] + '.' + row['path'], set()))
    return definitions, rows, mappings, links


def check_field_contracts():
    definitions, rows, mappings, links = linked_field_rows()
    assert len(FIELD_CONTRACTS) == 12 and len(FIELD_OPEN_ITEMS) == 11 and len(FIELD_ACCEPTANCE) == 10
    assert len({row['table'] + '.' + row['path'] for row in rows}) == len(rows)
    source_ids = {source['id'] for source in mappings}
    assert all(set(row['evidence_ids']) <= source_ids for row in rows)
    assert len(links) == sum(len(source['targets']) for source in mappings)
    assert len(definitions[CORE_TABLE]) == 73
    print(json.dumps(dict(core_root_fields=len(definitions[CORE_TABLE]), field_rows=len(rows),
                          source_rows=len(mappings), lineage_rows=len(links),
                          contracts=len(FIELD_CONTRACTS), open_items=len(FIELD_OPEN_ITEMS)), ensure_ascii=False))
    print('FIELD CONTRACT CHECK OK')


def display_field_type(datatype):
    if datatype.startswith('ARRAY<STRUCT<'):
        return 'ARRAY<STRUCT>（子项见03）'
    if datatype.startswith('STRUCT<'):
        return 'STRUCT（子项见03）'
    return datatype


def field_statistics():
    definitions, rows, mappings, links = linked_field_rows()
    return dict(core_fields=len(definitions[CORE_TABLE]),
                core_nested=sum(row['table'] == CORE_TABLE and row['depth'] > 0 for row in rows),
                new_root_fields=sum(len(fields) for fields in definitions.values()),
                nested_paths=sum(row['depth'] > 0 for row in rows),
                frozen_fields=len(legacy_field_model()), changes=len(field_change_proposals()),
                source_fields=len(mappings), lineage_rows=len(links),
                current_tables=sum(not table['historical_only'] for table in field_table_plan()))


def write_field_workbook():
    import math
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.page import PageMargins

    definitions, records, mappings, links = linked_field_rows()
    stats = field_statistics()
    workbook = Workbook()
    workbook.remove(workbook.active)

    def sheet(name, headers, values, widths, type_column=None, types=None):
        worksheet = workbook.create_sheet(name)
        worksheet.append(headers)
        for row in values:
            assert len(row) == len(headers), (name, row)
            worksheet.append([str(value) if value is not None else '' for value in row])
        worksheet.freeze_panes = 'C2'
        worksheet.auto_filter.ref = worksheet.dimensions
        worksheet.sheet_view.showGridLines = False
        worksheet.print_title_rows = '1:1'
        worksheet.sheet_properties.pageSetUpPr.fitToPage = True
        worksheet.page_setup.orientation = 'landscape'
        worksheet.page_setup.paperSize = worksheet.PAPERSIZE_A3
        worksheet.page_setup.fitToWidth = 1
        worksheet.page_setup.fitToHeight = 0
        worksheet.page_margins = PageMargins(left=.25, right=.25, top=.4, bottom=.4)
        worksheet.oddFooter.center.text = '字段设计 V1.0  |  &P / &N'
        worksheet.print_area = worksheet.dimensions
        for index, width in enumerate(widths, 1):
            worksheet.column_dimensions[get_column_letter(index)].width = width
        for row_index, cells in enumerate(worksheet.iter_rows(), 1):
            line_count = 1
            for cell, width in zip(cells, widths):
                value = str(cell.value or '')
                assert len(value) <= 32000, (name, cell.coordinate)
                cell.data_type = 's'
                cell.number_format = '@'
                cell.font = Font(name='微软雅黑', size=10, bold=row_index == 1,
                                 color='FFFFFF' if row_index == 1 else '243746')
                cell.fill = PatternFill('solid', fgColor='205E54' if row_index == 1 else ('F0F5F3' if row_index % 2 == 0 else 'FFFFFF'))
                cell.alignment = Alignment(vertical='top', wrap_text=True)
                lines = sum(max(1, math.ceil(sum(2 if ord(character) > 127 else 1 for character in part) / max(8, width - 3)))
                            for part in value.split('\n'))
                line_count = max(line_count, lines)
            height = max(30, line_count * 16 + 12)
            assert height <= 409, (name, row_index, height)
            worksheet.row_dimensions[row_index].height = height
        if type_column and types:
            for row_index, datatype in enumerate(types, 2):
                if datatype.startswith(('ARRAY<STRUCT<', 'STRUCT<')):
                    worksheet.cell(row_index, type_column).comment = Comment(datatype, '字段设计')
        return worksheet

    overview = [
        ('定位', '字段设计评审稿；核心为唯一当前业务数据源，内部按原粒度组织。没有生成DDL或实际修改任何数据表。'),
        ('核心顶层字段', str(stats['core_fields']) + '；是逐列结果，不以此前约70列估算凑数。采购/T&E完成门槛分开。'),
        ('核心集合子项', str(stats['core_nested']) + '个子路径另计；主表items/business_elements等仍各计1个顶层字段。'),
        ('7个新增候选表', str(stats['new_root_fields']) + '个顶层字段，跨表嵌套子路径' + str(stats['nested_paths']) + '项；不是同一表的列数。'),
        ('原表冻结', '15张原表共199列，名称/类型/可空声明/定义原文回读不变；旧敏感列存在不表示允许填原值。'),
        ('占用日志', '按Q44确认需要留痕，原iih_occupy_result拟恢复为日志承载；原9列与13项补列候选分开，不自动改用途或执行DDL。'),
        ('其他补列', '采集和文件台账共6项最小缺口候选；先核平台已有元数据能否承接，所有变更需审批。'),
        ('来源覆盖', str(stats['source_fields']) + '个来源描述均有映射或不采集/留源/待确认处置；包含20个配置表头。不是全部已获生产放行。'),
        ('血缘', str(stats['lineage_rows']) + '条候选来源到目标关系在11页签；02~05的证据栏仅摘要，完整关系按目标字段筛选。'),
        ('类型阅读', '复杂类型单元格缩写为STRUCT/ARRAY<STRUCT>，完整类型在批注，所有子字段在03；未写建表SQL。'),
        ('可空阅读', '原DDL可空、来源文档必填、业务发布必需是三个不同概念；新字段的条件必填不等于已经建了NOT NULL约束。'),
        ('状态原则', 'UNKNOWN/NULL不默认可用；READY表示处理发布，不等于验真/本轨税检允许，更不等于占用成功。'),
        ('安全', '安全分类仅为设计审核建议，不是生产正则过滤器。医疗/商业/未知嵌套逐项审批；不复制真实样本值。'),
        ('错峰', '按B实际结束后C执行，所有A/D/F/T&E触发与补跑服从同一编排；保留异常重试兜底。'),
        ('使用顺序', '先看01/02/03，再看07补列提案和09状态合同；06/11用于逐字段来源核对，08列未决项，10列现场验收。'),
        ('保护范围', '旧分层设计V1.0、原DDL、规则种子和客户资料保持不变；本版只新增字段设计Word/Excel。'),
    ]
    overview.extend(('核心分组：' + group, str(count)) for group, count in Counter(field['group'] for field in definitions[CORE_TABLE]).items())
    sheet('00-说明与统计', ['项目', '口径'], overview, [35, 120])
    table_rows = []
    for table in field_table_plan():
        root_count = len(definitions[table['name']]) if table['name'] in definitions else len(table['columns'])
        addition_count = sum(row['table'] == table['name'] for row in field_change_proposals())
        table_rows.append((table['layer'], table['name'], '历史定义保留' if table['historical_only'] else '当前字段设计对象',
                           table['title'], root_count, addition_count, table['writer'], table['update']))
    sheet('01-表对象与字段数', ['逻辑类别', '表名', '使用范围', '职责', '原/建议顶层列数', '待批追加列数', '写入职责', '边界'],
          table_rows, [20, 36, 23, 28, 17, 17, 38, 85])

    def evidence_summary(row):
        evidence = row.get('evidence_ids', [])
        if not evidence:
            return '运行派生/合同/配置；见来源与转换说明'
        return ', '.join(evidence[:8]) + (f'；共{len(evidence)}项，完整见11' if len(evidence) > 8 else '')

    def definition_values(row, with_table=False):
        values = (row['group'], row['path'], display_field_type(row['type']), row['title'],
                  row['required'] + '\n默认/缺失：' + row['default'], row['source'] + '\n转换：' + row['rule'],
                  row['writer'], row['security'], evidence_summary(row), row['status'])
        return (row['table'],) + values if with_table else values

    headers = ['分组', '字段或路径', '数据类型', '含义', '必需条件与缺失', '来源与转换', '写入者', '安全处置建议', '来源证据摘要', '定义状态']
    core_rows = [row for row in records if row['table'] == CORE_TABLE and row['depth'] == 0]
    sheet('02-核心顶层字段', headers, [definition_values(row) for row in core_rows],
          [19, 29, 28, 27, 45, 97, 43, 28, 53, 25], 3, [row['type'] for row in core_rows])
    nested_rows = [row for row in records if row['depth'] > 0]
    sheet('03-集合子字段', ['表名'] + headers, [definition_values(row, True) for row in nested_rows],
          [35, 22, 53, 27, 30, 45, 96, 32, 28, 53, 25], 4, [row['type'] for row in nested_rows])
    new_rows = [row for row in records if row['table'] != CORE_TABLE and row['depth'] == 0 and row['status'] == '新增建议']
    sheet('04-其他新增表字段', ['表名'] + headers, [definition_values(row, True) for row in new_rows],
          [35, 21, 35, 28, 28, 45, 97, 43, 28, 53, 25], 4, [row['type'] for row in new_rows])
    frozen_rows = [row for row in records if row['status'] == '原定义冻结']
    sheet('05-原15表字段基线', ['表名'] + headers, [definition_values(row, True) for row in frozen_rows],
          [35, 22, 31, 25, 70, 34, 103, 43, 28, 53, 25])
    sheet('06-来源字段映射', ['证据ID', '来源类别', '来源对象', '来源字段', '来源名称', '来源类型/必需', '安全建议', '处理结论', '目标链路（#后为安全属性定位）', '转换及边界', '确认状态', '材料位置'],
          [(row['id'], row['family'], row['object'], row['name'], row['title'], row['type'] + '\n' + row['required'],
            row['security'], row['treatment'], '\n'.join(row['targets']) or '不写目标表，见处理说明',
            row['transform'], row['confirmation'], row['location']) for row in mappings],
          [13, 18, 72, 39, 39, 27, 30, 28, 112, 92, 66, 115])
    proposal_rows = [row for row in records if row['status'] == '新增列提案，未改原DDL']
    changes = sheet('07-最小变更提案', ['变更组', '原表', '建议新增列', '建议类型', '含义', '必需条件', '依据与规则', '写入者', '审批状态', '评审意见'],
                    [(row['change_id'], row['table'], row['path'], row['type'], row['title'], row['required'],
                      row['source'] + '\n' + row['rule'], row['writer'], '待确认', '') for row in proposal_rows],
                    [35, 36, 32, 24, 29, 46, 104, 40, 18, 65])
    choices = DataValidation(type='list', formula1='"待确认,同意,需调整,暂不采用"', allow_blank=False)
    changes.add_data_validation(choices)
    choices.add(f'I2:I{changes.max_row}')
    sheet('08-安全与字段缺口', ['编号', '事项', '待核内容', '负责方', '处理边界'], FIELD_OPEN_ITEMS, [14, 33, 110, 30, 95])
    sheet('09-写入与状态合同', ['编号', '主题', '设计约定', '边界/验证要求'], FIELD_CONTRACTS, [14, 31, 115, 115])
    sheet('10-验收场景', ['编号', '场景', '预期证据', '执行状态', '实际记录'],
          [(code, title, detail, '待环境验证', '') for code, title, detail in FIELD_ACCEPTANCE], [14, 40, 120, 23, 80])
    sheet('11-完整字段血缘', ['证据ID', '来源类别', '来源对象', '来源字段', '目标表', '目标字段路径', '目标含属性定位', '映射性质', '确认状态'],
          links, [14, 18, 71, 40, 38, 65, 114, 30, 78])
    workbook.active = 0
    workbook.save(XLSX_PATH)
    workbook.close()


def write_field_document():
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    definitions, records, mappings, links = linked_field_rows()
    stats = field_statistics()
    document = Document()
    document.core_properties.title = '艺康发票池表与字段详细设计 V1.0'
    document.core_properties.author = '上北智信'
    for name in ['Normal', 'Heading 1', 'Heading 2', 'List Bullet']:
        style = document.styles[name]
        style.font.name = 'Calibri'
        style.element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'), '微软雅黑')
    document.styles['Normal'].font.size = Pt(10)
    document.styles['Normal'].paragraph_format.line_spacing = 1.12
    document.styles['Normal'].paragraph_format.space_after = Pt(6)
    for name, size in [('Heading 1', 18), ('Heading 2', 12)]:
        document.styles[name].font.size = Pt(size)
        document.styles[name].font.color.rgb = RGBColor.from_string('205E54')
    section = document.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(1.6)
    section.left_margin = section.right_margin = Cm(1.7)
    section.header_distance = section.footer_distance = Cm(.7)
    header = section.header.paragraphs[0]
    header.text = 'ECOLAB  /  发票池数据端  /  字段级设计'
    header.runs[0].font.size = Pt(8)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run('V1.0  字段评审稿  |  ').font.size = Pt(8)
    page_number = OxmlElement('w:fldSimple')
    page_number.set(qn('w:instr'), 'PAGE')
    footer._p.append(page_number)

    def text(value, bold=False):
        paragraph = document.add_paragraph()
        paragraph.add_run(value).bold = bold
        return paragraph

    def heading(value):
        paragraph = document.add_heading(value, level=1)
        paragraph.paragraph_format.page_break_before = True

    def table(headers, rows, widths, size=9):
        current = document.add_table(rows=1, cols=len(headers))
        current.autofit = False
        for column, width in zip(current.columns, widths):
            column.width = Cm(width)
        current.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
        for index, values in enumerate([headers] + list(rows)):
            assert len(values) == len(headers)
            row = current.rows[0] if index == 0 else current.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
            for cell, value, width in zip(row.cells, values, widths):
                cell.width = Cm(width)
                cell.text = str(value)
                shade = OxmlElement('w:shd')
                shade.set(qn('w:fill'), 'E5EFEB' if index == 0 else ('F2F6F4' if index % 2 else 'FFFFFF'))
                cell._tc.get_or_add_tcPr().append(shade)
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.space_before = Pt(3)
                    paragraph.paragraph_format.space_after = Pt(3)
                    paragraph.paragraph_format.line_spacing = 1.03
                    for run in paragraph.runs:
                        run.font.size = Pt(size)
                        run.bold = index == 0

    text('ECOLAB  /  数据端字段设计', True)
    cover = document.add_paragraph()
    cover.add_run('发票池\n表与字段详细设计').font.size = Pt(29)
    text('V1.0  |  逐列评审、来源映射与最小变更', True)
    text('核心表提供完整的当前发票业务信息，内部按已确定分层组织。字段来自客户资料、冻结原DDL及已确认业务职责；新增定义和补列仅为本版评审建议，不执行任何建表或迁移。')
    table(['本版统计', '口径'], [
        ('核心字段', f"{stats['core_fields']}个顶层字段，{stats['core_nested']}个集合子路径另计；不沿用约70列估算。"),
        ('新增候选表', f"7张，{stats['new_root_fields']}个顶层字段；跨表嵌套子路径{stats['nested_paths']}项。"),
        ('原定义', '15表199列按原文冻结回填，新增字段不夹进原定义。'),
        ('补列提案', '占用日志13项、采集台账3项、文件台账3项，共19项，逐项待批。'),
        ('来源与血缘', f"{stats['source_fields']}个字段描述均有处置，{stats['lineage_rows']}条候选血缘可追溯；不等于全部映射已获生产放行。"),
        ('交付组织', 'Excel为逐列主清单，本说明给出核心总表、集合、冻结边界、日志和状态合同。'),
    ], [3.3, 14.3])
    text('B/C按用户确定的错峰编排；T&E身份检查与受控合并纳入合同；占用动作需要留痕。保留的现场前提不通过新增复杂框架回避。', True)

    heading('1  对象范围与字段口径')
    text('本版当前规划20项对象：沿用原定义13项（含拟复用的占用日志）及新增候选7项。原税检命中、查验流水2项仅保留旧定义，不是当前业务结果的读取前提。物理落位及原表定义不因逻辑分层自动变化。')
    table(['新增候选对象', '顶层数', '用途'], [(table_name, len(fields), next(table['title'] for table in field_table_plan() if table['name'] == table_name))
          for table_name, fields in definitions.items()], [8.0, 1.7, 7.9], size=9)
    text('可空有三层含义：来源是否必填、原DDL是否允许NULL、业务正常发布/占用是否必需。新字段以业务条件描述，不能把来源声明直接当作目标表已建NOT NULL。空集合也不等于未知：NULL表示未取得，[]必须有无记录或不适用依据。')
    table(['核心分组', '顶层字段数'], list(Counter(field['group'] for field in definitions[CORE_TABLE]).items()), [10, 7.6])

    core = definitions[CORE_TABLE]
    for start in range(0, len(core), 15):
        end = min(start + 15, len(core))
        heading(f'2  核心顶层字段 {start + 1}-{end}')
        text('字段全量来源、转换、写入归属、缺失处理和安全意见见Excel 02；复杂类型全定义在单元格批注，子字段见03。当前占用、验真和税检分项均在核心，不由下游拼接其他结果表。')
        table(['分组', '字段', '类型', '含义与必需条件'], [
            (field['group'], field['name'], display_field_type(field['type']).split('（')[0],
             field['title'] + '\n' + field['required']) for field in core[start:end]
        ], [2.2, 5.2, 3.0, 7.2], size=8.8)
        text('所有列为本版建议定义，非已建结构；UNKNOWN/NULL不能作为通过或可占用。税检状态分采购与T&E轨道，避免跨轨道误用完成结果。')

    heading('3  集合结构与来源标准化')
    table(['核心集合', '子字段数', '边界'], [
        (field['name'], len(field['children']), field['rule']) for field in core if field['children']
    ], [4.2, 1.7, 11.7])
    text('STG只接收安全来源数据；CSTG每源一张标准整票，header/items/business_elements承接真实结构。DWD保留头/实际明细/要素三表用于逐行规则和核对；写核心前分别按票聚合，不能直接多重JOIN放大行数和金额。')
    text('T&E宽表项目先进入te_item_candidate，不能假定一票只有一行商品；r_report_item是费用行，不冒充发票明细。business_links仅保留必要单据/匹配上下文，用于身份核对、初始化和对账，不自动覆盖C维护的当前占用。')
    text('来源专属属性通过带来源/段/路径命名空间的safe_attributes_json承接。它不是未经审查的原JSON；未明确路径或安全允许范围的条目仍须待确认。医疗专属、商业信息和自由文本尤其不能只靠字段名正则放行。')

    heading('4  原表保持与最小变更')
    table(['原表', '原列数', '本版边界'], [(table['name'], len(table['columns']),
          '仅旧定义保留' if table['historical_only'] else ('原9列冻结；占用日志扩展待批' if table['id'] == 'O06' else '原定义不改'))
          for table in field_table_plan() if table['id'].startswith('O')], [8.1, 1.6, 7.9], size=8.8)
    text('源资料有字段不代表允许采集，原DDL有列也不代表授权填敏感值。旧个人信息列保持定义，ETL建议不读取/置NULL；商业信息待明确授权。原header的37项只是某类票面模板，不能作为所有票种无筛选全量平铺清单。')
    text('CH-02/03仅指出现有台账缺少的关联和恢复依据。若平台现有元数据可以可靠承接，应优先复用；不为补齐每个概念单独建表。字段增改和用途扩展都须评审后才能进入DDL。')

    heading('5  占用日志与失败恢复')
    text('用户已确认需要占用日志。本版优先评估复用iih_occupy_result，保留原9列的当次判定快照含义；不能把occupy_source/occupy_doc_id偷偷改成申请方，新增信息以13项补列候选单列。')
    table(['建议追加列', '类型', '用途'], [(row['name'], row['type'], row['title'] + '；' + row['rule'])
          for row in field_change_proposals() if row['table'] == 'iih_occupy_result'], [4.5, 2.6, 10.5], size=8.8)
    text('建议用event_id关联INTENT与OUTCOME追加记录，核心occupancy_event_id关联实际提交。意图未记录则不进入状态提交；核心已提交但完成日志失败时由受控对账补记，不能重复分配或自动释放。这是拟议恢复合同，不是已经实现的跨表原子事务。')
    text('释放操作仅保留后续需求，未定义取消、退回、付款、父Job失败或超时的自动释放行为。纯身份修正的审计载体与旧记录退役方式仍须P-17确认，不能未经批准把所有数据修正都当成占用动作。')

    heading('6  写入、错峰与状态合同')
    table(['编号/主题', '设计约定', '边界'], [(code + '\n' + title, rule, boundary) for code, title, rule, boundary in FIELD_CONTRACTS], [2.6, 7.5, 7.5], size=8.8)
    text('核心创建初态不是未占用，而是UNKNOWN；历史已用票的初始化需要实际证据及授权范围。成功占用必须核对当前请求所属轨道的完成与处置，不能以一个全局税检已完成代替两个轨道。')

    heading('7  来源覆盖与待确认缺口')
    table(['来源类别', '字段描述数'], list(Counter(row['family'] for row in mappings).items()), [10, 7.6])
    text('每个来源字段都有目标链路或不采集/留源/范围外/待确认结论。血缘只证明设计引用的字段路径存在，不证明每条跨票种转换已经通过业务样本验证。旧解析器遗漏的小写类型和空长度类型已在来源清单中补入，但非当前19票类的凭证段仍单列范围外。')
    table(['编号/事项', '待确认内容', '负责方与边界'], [(code + '\n' + title, question, owner + '；' + boundary)
          for code, title, question, owner, boundary in FIELD_OPEN_ITEMS], [3.2, 8.4, 6.0], size=8.8)

    heading('8  验证与交付边界')
    table(['编号/场景', '预期证据'], [(code + '\n' + title, detail) for code, title, detail in FIELD_ACCEPTANCE], [4.5, 13.1], size=9)
    text('本地已校验字段路径唯一、核心必需分组、采购/T&E门槛分离、原199列完全保持、所有来源字段处置覆盖及目标路径可解析。未运行Databricks建表/更新、未调用真实接口，也未完成错峰、权限、唯一性和日志恢复的现场验收。', True)
    text('文件：艺康发票池-表与字段详细设计-V1.0.xlsx（逐列主清单）与本说明。19项补列提案可在Excel中填写评审结论；本版不生成SQL、不修改原表、也不覆盖既有分层设计V1.0交付物。')
    document.save(DOC_PATH)


def validate_field_outputs():
    from docx import Document

    definitions, records, mappings, links = linked_field_rows()
    workbook = load_workbook(XLSX_PATH, read_only=False, data_only=False)
    try:
        expected_rows = {'02-核心顶层字段': 73, '03-集合子字段': 302, '04-其他新增表字段': 98,
                         '05-原15表字段基线': 199, '06-来源字段映射': len(mappings),
                         '07-最小变更提案': 19, '08-安全与字段缺口': 11, '09-写入与状态合同': 12,
                         '10-验收场景': 10, '11-完整字段血缘': len(links)}
        assert len(workbook.sheetnames) == 12
        for name, count in expected_rows.items():
            assert workbook[name].max_row == count + 1, (name, workbook[name].max_row, count)
        core_names = [workbook['02-核心顶层字段'].cell(row, 2).value for row in range(2, 75)]
        assert core_names == [field['name'] for field in definitions[CORE_TABLE]]
        assert not {'kpr', 'fhrxm', 'skrxm', 'traveler_id_no', 'xsfzh', 'gmfzh'} & set(core_names)
        originals = workbook['05-原15表字段基线']
        assert {(originals.cell(row, 1).value, originals.cell(row, 3).value, originals.cell(row, 4).value)
                for row in range(2, 201)} == {(row['table'], row['name'], row['type']) for row in legacy_field_model()}
        for name in ['02-核心顶层字段', '03-集合子字段', '04-其他新增表字段']:
            type_column = 3 if name == '02-核心顶层字段' else 4
            for row in workbook[name].iter_rows(min_row=2):
                cell = row[type_column - 1]
                if '子项见03' in str(cell.value):
                    assert cell.comment and cell.comment.text.startswith(('ARRAY<STRUCT<', 'STRUCT<'))
        for worksheet in workbook:
            assert worksheet.freeze_panes and worksheet.auto_filter.ref
            assert worksheet.sheet_properties.pageSetUpPr.fitToPage
            assert all(cell.data_type != 'f' for row in worksheet for cell in row)
            assert all((dimension.height or 30) <= 409 for dimension in worksheet.row_dimensions.values())
    finally:
        workbook.close()
    document = Document(DOC_PATH)
    content = '\n'.join([paragraph.text for paragraph in document.paragraphs]
                        + [cell.text for table in document.tables for row in table.rows for cell in row.cells])
    for field in definitions[CORE_TABLE]:
        assert field['name'] in content, field['name']
    for row in field_change_proposals():
        if row['table'] == 'iih_occupy_result':
            assert row['name'] in content, row['name']
    for phrase in ['73', '199', '错峰', 'UNKNOWN', '税收分类编码', '坐落地址', '不生成SQL', '分轨', '逐列主清单']:
        assert phrase in content, phrase
    print('FIELD OUTPUT CHECK OK: 12 sheets; core73; original199; proposals19; evidence and lineage complete')


def verify_field_office():
    import tempfile
    import fitz
    from PIL import Image, ImageDraw
    import win32com.client

    directory = Path(tempfile.mkdtemp(prefix='invoice-field-design-'))
    pdf_path = directory / 'field-design.pdf'
    word = win32com.client.DispatchEx('Word.Application')
    word.Visible = False
    opened = None
    try:
        opened = word.Documents.Open(str(DOC_PATH), ReadOnly=True)
        opened.ExportAsFixedFormat(str(pdf_path), 17)
    finally:
        if opened is not None:
            opened.Close(False)
        word.Quit()
    sparse, overflow, images = [], [], []
    with fitz.open(pdf_path) as pdf:
        for index, page in enumerate(pdf):
            if len(page.get_text().strip()) < 150:
                sparse.append(index + 1)
            for block in page.get_text('blocks'):
                if block[0] < -2 or block[1] < -2 or block[2] > page.rect.width + 2 or block[3] > page.rect.height + 2:
                    overflow.append(index + 1)
            path = directory / f'page-{index + 1:02d}.png'
            page.get_pixmap(dpi=95).save(path)
            image = Image.open(path).convert('RGB')
            image.thumbnail((430, 610))
            images.append(image.copy())
        page_count = pdf.page_count
    contact = Image.new('RGB', (1350, ((page_count + 2) // 3) * 650), '#dbe5e1')
    draw = ImageDraw.Draw(contact)
    for index, image in enumerate(images):
        left, top = (index % 3) * 450, (index // 3) * 650
        draw.text((left + 12, top + 8), f'Page {index + 1}', fill='#152f30')
        contact.paste(image, (left + 10, top + 30))
    contact_path = directory / 'contact.png'
    contact.save(contact_path)
    assert not sparse, ('sparse_pages', sparse)
    assert not overflow, ('overflow_pages', overflow)
    print(json.dumps(dict(office_pages=page_count, sparse=sparse, overflow=overflow,
                          pdf=str(pdf_path), contact=str(contact_path)), ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check-inputs', action='store_true')
    parser.add_argument('--check-plan', action='store_true')
    parser.add_argument('--build-design', action='store_true')
    parser.add_argument('--validate-design', action='store_true')
    parser.add_argument('--verify-design', action='store_true')
    parser.add_argument('--check-field-evidence', action='store_true')
    parser.add_argument('--check-fields', action='store_true')
    parser.add_argument('--check-field-mappings', action='store_true')
    parser.add_argument('--check-field-contracts', action='store_true')
    parser.add_argument('--build-fields', action='store_true')
    parser.add_argument('--validate-fields', action='store_true')
    parser.add_argument('--verify-fields', action='store_true')
    args = parser.parse_args()
    if args.check_inputs:
        before = {path: digest(path) for path in [FROZEN_DDL, RULES, TNE]}
        print(json.dumps(input_report(), ensure_ascii=False, indent=2))
        assert before == {path: digest(path) for path in before}
        print('INPUT CHECK OK; frozen inputs unchanged')
    if args.check_plan:
        validate_plan()
    if args.check_field_evidence:
        check_field_evidence()
    if args.check_fields:
        check_field_model()
    if args.check_field_mappings:
        check_field_mappings()
    if args.check_field_contracts:
        check_field_contracts()
    if args.build_fields or args.validate_fields or args.verify_fields:
        protected_paths = {path for _, path, _ in design_sources()} | {
            INPUT / '税号&Entity附表：公司信息.xlsx', DESIGN_DOCX, DESIGN_XLSX}
        protected = {path: digest(path) for path in protected_paths if path.exists()}
        sql_before = {path.name: digest(path) for path in OUTPUT.glob('*.sql')}
        check_field_model()
        check_field_mappings()
        check_field_contracts()
        if args.build_fields:
            write_field_workbook()
            write_field_document()
        validate_field_outputs()
        if args.verify_fields:
            verify_field_office()
        assert protected == {path: digest(path) for path in protected}
        assert sql_before == {path.name: digest(path) for path in OUTPUT.glob('*.sql')}
        print('FIELD DESIGN: PROTECTED INPUTS AND PREVIOUS DELIVERABLES UNCHANGED; NO SQL CREATED')
        print(str(XLSX_PATH))
        print(str(DOC_PATH))
    if args.build_design or args.validate_design or args.verify_design:
        protected = {path: digest(path) for _, path, _ in design_sources()}
        sql_before = {path.name: digest(path) for path in OUTPUT.glob('*.sql')}
        if args.build_design:
            write_design_workbook()
            write_design_document()
        validate_design_outputs()
        if args.verify_design:
            verify_design_office()
        assert protected == {path: digest(path) for path in protected}
        assert sql_before == {path.name: digest(path) for path in OUTPUT.glob('*.sql')}
        print('PROTECTED INPUTS UNCHANGED; NO SQL CREATED OR MODIFIED')
        print(str(DESIGN_XLSX))
        print(str(DESIGN_DOCX))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()