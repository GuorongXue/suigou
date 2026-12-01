# -*- coding: utf-8 -*-
"""字段映射总账数据源：解析 V2.017 附件全部报文字段 + PDF ER 业务字段静态清单。
供 _build_design_xlsx.py 生成"10-字段映射总账"sheet；也可独立运行查看统计。
字段均提取自客户文档，类型/可空以原文为准；敏感/税检/落表三列为我方初拟，需评审。"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, '03-提取文本', '乐企归集能力说明文档-V2.017 2.txt')

# 附件一（数电票）分组边界：按字段序（1 基）划分，依据 _附件一数电票字段清单.txt 人工核对
S1_GROUPS = [
    (1, 37, '主信息'), (38, 53, '货物信息(hwxx)'), (54, 60, '特定要素-建筑服务'),
    (61, 66, '特定要素-货物运输'), (67, 75, '特定要素-不动产销售'), (76, 81, '特定要素-不动产租赁'),
    (82, 88, '特定要素-车船税/保险'), (89, 97, '特定要素-旅客运输'), (98, 140, '特定要素-医疗住院'),
    (141, 169, '特定要素-医疗门诊'), (170, 174, '特定要素-机动车/二手车关联'), (175, 183, '特定要素-通行费'),
    (184, 999, '其他段（以原文为准）'),
]

SENSITIVE_PAT = re.compile(r'身份证|证件|患者|出行人|医保|病例|住院|门诊|性别|开票人|复核人|收款人|交款人|旅客|姓名')
# 标识符 → 命中税检规则号（我方初拟判定字段）
TAX_RULE_FIELDS = {
    'sphfwssflhbbm': '1,12', 'slv': '1', 'sl1': '1',
    'gmfmc': '2', 'gmfnsrsbh': '2',
    'xmmc': '3,4,12,14', 'hwhyslwfwmc': '3,4,14', 'spfwjc': '3,4',
    'dw': '5,6',
    'jzfwfsd': '7', 'jzxmmc': '7',
    'qyd': '8', 'ddd': '8', 'ysgjzl': '8', 'ysgjph': '8', 'yshwmc': '8',
    'bdczldz': '9,10',
    'bz': '11,13',
}
# 附件1 主信息标识符集合（其他票种同名字段 → 头表映射）
HEADER_IDENTS = {
    'fphm', 'zzfpDm', 'zzfphm', 'fpdm', 'kprq', 'fppzDm', 'tdyslxDm', 'sflzfp',
    'kjhzfpdydlzfphm', 'kjhzfpdydzzfpDm', 'kjhzfpdydzzfphm',
    'xsfnsrsbh', 'xsfmc', 'xhfdz', 'gmfnsrsbh', 'gmfmc', 'gmfdz',
    'hjje', 'hjse', 'jshj', 'jshjdx', 'kce', 'jsfsDm', 'kpr', 'bz', 'xmmxhs',
    'zzsjzjtDm', 'cktslDm', 'fhrxm', 'skrxm', 'xsfdh', 'xsfkhh', 'xsfzh',
    'gmfdh', 'gmfkhh', 'gmfzh', 'xfnsrlxdm', 'cpyycbs', 'jym', 'fpzt',
}

FIELD_PAT = re.compile(
    r'\|\s*([\u4e00-\u9fa5][^|\n]*?)\s*\n\s*\|\s*([a-zA-Z][a-zA-Z0-9]*)\s*\n'
    r'\s*\|\s*([YN])\s*\n\s*\|\s*([A-Z]+)\s*\n\s*\|\s*([\d,]+)')


def _sections(lines):
    found = []
    for i, line in enumerate(lines):
        if i > 3380 and re.match(r'^(\d{1,2})\.(取得|增值税代扣|消费税代扣)', line.strip()):
            found.append((i, line.strip()))
    return found


def parse_v2017():
    lines = open(SRC, encoding='utf-8').read().split('\n')
    sections = _sections(lines)
    rows = []
    for idx, (start, title) in enumerate(sections):
        end = sections[idx + 1][0] if idx + 1 < len(sections) else len(lines)
        seg = '\n'.join(lines[start:end])
        is_s1 = title.startswith('1.')
        for n, m in enumerate(FIELD_PAT.finditer(seg), 1):
            name, ident, nullable, ftype, flen = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            if is_s1:
                group = next(g for lo, hi, g in S1_GROUPS if lo <= n <= hi)
            else:
                group = '全段'
            rows.append({'source': f'乐企V2.017 附件一 {title}', 'group': group, 'ident': ident,
                         'name': name, 'type': f'{ftype}({flen})', 'nullable': '可空' if nullable == 'Y' else '必填'})
    return rows


def _landing(row):
    src, group, ident = row['source'], row['group'], row['ident']
    if '附件一 1.' in src:
        if group == '主信息':
            return 'dwd_finance_invoice 平铺'
        if group.startswith('货物信息'):
            return 'dwd_finance_invoice_line 平铺'
        if ident in TAX_RULE_FIELDS:
            return 'ext JSON 保留 + 提升为实体列（税检判定）'
        return 'dwd_finance_invoice_ext JSON 保留'
    if row.get('pdf'):
        return row['landing']
    if ident in HEADER_IDENTS:
        return 'dwd_finance_invoice 同名映射'
    if ident in TAX_RULE_FIELDS:
        return 'ext JSON 保留 + 提升为实体列（税检判定）'
    return 'ext JSON 保留（票种专属）'


def enrich(rows):
    out = []
    for r in rows:
        sensitive = '个人敏感' if SENSITIVE_PAT.search(r['name']) else ''
        if r['ident'] in ('xsfzh', 'gmfzh', 'xsfkhh', 'gmfkhh', 'xsfdh', 'gmfdh'):
            sensitive = '商业信息(待定)'
        out.append([r['source'], r['group'], r['ident'], r['name'], r['type'], r['nullable'],
                    _landing(r), sensitive, TAX_RULE_FIELDS.get(r['ident'], ''), ''])
    return out


def synthetic_rows():
    """文档表格之外、真实样例/文档正文实证存在的结构字段。"""
    rows = [
        ['乐企V2.017 附件一 1.（样例实证）', '标签/附加', 'fpbqMap', '发票标签集合', 'JSON', '可空',
         '头表 JSON 列保留', '', '', ''],
        ['乐企V2.017 附件一 1.（样例实证）', '标签/附加', 'fjysxx', '附加要素信息', 'JSON', '可空',
         '头表 JSON 列保留', '', '', ''],
    ]
    return rows


TNE_SENSITIVE = {'traveler_id_no': '个人敏感(读取时不取该列)', 'traveler_name': '个人敏感',
                 'employee_name': '个人敏感', 'drawer': '个人敏感', 'payee': '个人敏感',
                 'reviewer': '个人敏感', 'receipt_user': '个人敏感'}
TNE_TAX_RULE = {'item_name': '3,4,12,14', 'tax_rate': '1', 'unit': '5,6',
                'buyer_name': '2', 'buyer_tax_id': '2', 'remarks': '11,13'}
TNE_OCCUPY = {'approval_status', 'payment_status', 'updated_at', 'report_header_id',
              'invoice_unique_key', 'match_type', 'match_status', 'matched_amount',
              'invoice_id', 'report_item_id', 'report_id'}


def parse_tne():
    """解析《T&E表结构字典_v4.3.xlsx》5 张表的字段清单（10-21 客户提供）。"""
    from openpyxl import load_workbook
    path = os.path.join(ROOT, '01-客户材料', 'T&E表结构字典_v4.3.xlsx')
    wb = load_workbook(path, read_only=True, data_only=True)
    ident_pat = re.compile(r'^[a-z][a-z0-9_]*$')
    rows = []
    for sheet in wb.sheetnames:
        m = re.match(r'^\d-(r_[a-z_]+)$', sheet)
        if not m:
            continue
        tname = m.group(1)
        for values in wb[sheet].iter_rows(min_row=2, values_only=True):
            name, ident, ftype, required = values[1], values[2], values[3], values[4]
            if not ident or not ident_pat.match(str(ident)):
                continue
            ident = str(ident)
            if ident in TNE_SENSITIVE and ident == 'traveler_id_no':
                landing = '不读取（敏感不落地）'
            elif ident in TNE_OCCUPY:
                landing = '占用判定输入（平台表直读）'
            else:
                landing = '平台表直读，映射 cstg 统一字段'
            rows.append([f'T&E字典v4.3 {tname}', tname, ident, str(name or ''), str(ftype or ''),
                         '必填' if required == '是' else '可空', landing,
                         TNE_SENSITIVE.get(ident, ''), TNE_TAX_RULE.get(ident, ''), ''])
    wb.close()
    return rows


def pdf_er_rows():
    """PDF《发票池解决方案_API版本_V2》ER 业务字段（逻辑保留，承载改批处理）。"""
    def r(table, ident, name, ftype, note):
        return [f'PDF方案V2 ER {table}', '业务字段', ident, name, ftype, '—', note, '', '', '']
    return [
        r('invoice_header', 'invoice_id', '发票ID', 'BIGINT', 'dws 业务区主键（池内代理键）'),
        r('invoice_header', 'source_system', '数据来源', 'VARCHAR(16)', '对齐 source_system_code（LEQ/MANUAL/TNE/历史）'),
        r('invoice_header', 'issuer_party_id / recipient_party_id', '开票方/受票方ID', 'BIGINT', '关联 company_master 双FK'),
        r('invoice_header', 'occupy_source', '占用来源', 'VARCHAR(16)', 'dws 占用快照（直采/间采/T&E）'),
        r('invoice_header', 'apply_id / reimburse_id', '申请单/报销单ID', 'VARCHAR(64)', 'dws 占用快照·单据粒度'),
        r('invoice_header', 'occupy_time', '占用时间', 'DATETIME', 'dws 占用快照·取源端业务时间'),
        r('invoice_header', 'verify_status', '验真状态', 'INT', '0待查/1成功/2失败；dws 验真结果'),
        r('invoice_header', 'tax_status', '官方发票状态', 'INT', '0正常/1红冲/2作废；对齐乐企 fpzt'),
        r('invoice_header', 'is_occupied', '占用状态', 'TINYINT', 'dws 占用快照 bool（批次口径）'),
        r('invoice_header', 'is_posted', '入账状态', 'TINYINT', '独立回传；带EBS凭证号'),
        r('invoice_header', 'completeness', '记录完整度', 'TINYINT', '0仅状态/1完整（两阶段记录语义）'),
        r('invoice_header', 'tax_flag_purchase / tax_flag_te', '合规标识(采购/T&E)', 'TINYINT', '0无/1提示/2禁止；dws 合规结果'),
        r('invoice_header', 'ebs_voucher_no / posting_date', 'EBS凭证号/入账日期', 'VARCHAR(40)/DATE', '入账回传必带，冲销清空'),
        r('invoice_header', 'create/update user/time', '审计四件套', '—', '全表必备'),
        r('invoice_item', 'line_no/goods_name/tax_class_code/tax_rate/unit/amount', '明细行字段', '—', '与附件一 hwxx 合一，不另建'),
        r('invoice_retry_queue', 'invoice_key/retry_count/next_retry_time/status', '验真重试队列', '—', '批处理化承载；策略待设计确认'),
        r('invoice_status_event', 'source_system+source_event_id', '事件幂等键', 'VARCHAR', '占用/释放/入账/冲销事件，只增不改'),
        r('invoice_status_event', 'operation_type/business_result/receipt_time', '操作/结果/回执时间', '—', '批处理模式下来自业务源快照比对'),
        r('invoice_tax_check_hit', 'rule_no/track/flag', '税检命中明细', '—', '规则1-14×双轨，只增不改'),
        r('invoice_check_log', 'check_type/result_code/result_detail/check_source/check_time', '查验结果流水', '—', '附表B全码值落库，只增不改'),
        r('company_master', 'party_id/taxpayer_no+party_type/name', '公司主数据', '—', '同一公司双身份两行；可对接 ref_org/MDM'),
    ]


def get_catalog():
    return enrich(parse_v2017()) + synthetic_rows() + parse_tne() + pdf_er_rows()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    rows = get_catalog()
    by_src = {}
    for row in rows:
        by_src[row[0]] = by_src.get(row[0], 0) + 1
    for k, v in by_src.items():
        print(f'{v:>4}  {k}')
    print('TOTAL', len(rows))
