# -*- coding: utf-8 -*-
"""从 V2.017 提取文本中拆解附件一第1节（数电票）188 字段的分组结构。"""
import sys, re, os
sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
lines = open(os.path.join(ROOT, '03-提取文本', '乐企归集能力说明文档-V2.017 2.txt'), encoding='utf-8').read().split('\n')
seg = '\n'.join(lines[3391:5515])
pat = re.compile(r'\|\s*([\u4e00-\u9fa5][^|\n]*?)\s*\n\s*\|\s*([a-zA-Z][a-zA-Z0-9]*)\s*\n\s*\|\s*([YN])\s*\n\s*\|\s*([A-Z]+)\s*\n\s*\|\s*([\d,]+)')
out, pos = [], 0
for m in pat.finditer(seg):
    gap = seg[pos:m.start()]
    for t in re.findall(r'^([\u4e00-\u9fa5][\u4e00-\u9fa5a-zA-Z0-9（）()、/：:]{3,40})$', gap, re.M):
        if '说明' not in t and '报文' not in t:
            out.append(('HDR', t))
    nullable = '可空' if m.group(3) == 'Y' else '必填'
    out.append(('F', f'{m.group(2)}  {m.group(1)}  {m.group(4)}({m.group(5)})  {nullable}'))
    pos = m.end()
dst = os.path.join(ROOT, '03-提取文本', '_附件一数电票字段清单.txt')
with open(dst, 'w', encoding='utf-8') as f:
    n = 0
    for kind, v in out:
        if kind == 'HDR':
            f.write(f'\n== {v} ==\n')
        else:
            n += 1
            f.write(f'  {n:>3}. {v}\n')
print('groups:', sum(1 for k, _ in out if k == 'HDR'), 'fields:', sum(1 for k, _ in out if k == 'F'))
print(dst)
