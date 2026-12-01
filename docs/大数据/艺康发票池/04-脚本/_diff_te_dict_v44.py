# -*- coding: utf-8 -*-
"""v4.3 → v4.4 字典差异比对（只读）。"""
import sys
from pathlib import Path
from openpyxl import load_workbook
sys.stdout.reconfigure(encoding='utf-8')

BASE = Path(r'c:\Users\wk074\PersonalData\vsCodeProject\suigou\docs\大数据\艺康发票池\01-客户材料')

def dump(p: Path):
    wb = load_workbook(p, read_only=True, data_only=True)
    info = {}
    for ws in wb.worksheets:
        rows = []
        for r in ws.iter_rows(values_only=True):
            rows.append(tuple('' if c is None else str(c).strip() for c in r))
        info[ws.title] = rows
    wb.close()
    return info

v43 = dump(BASE / 'T&E表结构字典_v4.3.xlsx')
v44 = dump(BASE / 'DBR_T&E表结构字典_job_v4.4.xlsx')

print('== sheet 清单 ==')
print('  v4.3:', list(v43))
print('  v4.4:', list(v44))
print('  新增 sheet:', [s for s in v44 if s not in v43])
print('  删除 sheet:', [s for s in v43 if s not in v44])

for s in v44:
    a = v43.get(s)
    b = v44[s]
    if a is None:
        print(f'\n== 新 sheet [{s}] rows={len(b)} 全文 ==')
        for i, r in enumerate(b):
            line = ' | '.join(c for c in r)
            if line.strip():
                print(f'  {i:3d} | {line[:260]}')
            if i > 120:
                print('  ...(截断)')
                break
    elif a != b:
        print(f'\n== 变更 sheet [{s}] v4.3 rows={len(a)} -> v4.4 rows={len(b)} ==')
        sa, sb = set(a), set(b)
        for r in b:
            if r not in sa and any(r):
                print('  + ' + (' | '.join(r))[:260])
        for r in a:
            if r not in sb and any(r):
                print('  - ' + (' | '.join(r))[:260])
    else:
        print(f'\n== sheet [{s}] 无变化 rows={len(b)}')
