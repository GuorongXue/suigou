# -*- coding: utf-8 -*-
"""一次性勘察：10-26 客户新附件（3个税率csv + v4.4字典两份）。只读，不改任何交付物。"""
import sys, csv, hashlib, json
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8')

BASE = Path(r'c:\Users\wk074\PersonalData\vsCodeProject\suigou\docs\大数据\艺康发票池\01-客户材料')

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

# ---------- 1. 两份 v4.4 是否同一文件 ----------
f44a = BASE / 'DBR_T&E表结构字典_job_v4.4.xlsx'
f44b = BASE / 'DBR_T&E表结构字典_job_v4.4_1_.xlsx'
f43  = BASE / 'T&E表结构字典_v4.3.xlsx'
print('== v4.4 双文件摘要 ==')
for f in (f44a, f44b, f43):
    print(f'  {f.name}  size={f.stat().st_size}  sha256={sha(f)[:16]}...')
print('  v4.4 两份内容相同:', sha(f44a) == sha(f44b))

# ---------- 2. 三个 csv：编码探测 + 全文打印 ----------
def read_csv_any(p: Path):
    raw = p.read_bytes()
    for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            text = raw.decode(enc)
            return enc, text
        except UnicodeDecodeError:
            continue
    return 'latin-1', raw.decode('latin-1')

for name in ('digital_invoice_tax_classification_code_mapping表结构清单.csv',
             'digital_invoice_product_tax表结构.csv',
             'digital_invoice_tax_authority_rate_product表结构.csv'):
    p = BASE / name
    enc, text = read_csv_any(p)
    rows = list(csv.reader(text.splitlines()))
    print(f'\n== {name}  enc={enc}  rows={len(rows)} ==')
    for i, r in enumerate(rows):
        cells = [c.strip() for c in r]
        print(f'  {i:3d} | ' + ' | '.join(cells))
        if i > 80:
            print('  ...(截断)')
            break
