# -*- coding: utf-8 -*-
"""dump 税检规则与结果码 xlsx。"""
import io
out = io.StringIO()
from openpyxl import load_workbook

wb = load_workbook(r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-税检规则与结果码.xlsx", data_only=True)
for ws in wb.worksheets:
    print(f"\n--- [{ws.title}] {ws.max_row}行 x {ws.max_column}列 ---", file=out)
    for row in ws.iter_rows(max_row=min(ws.max_row, 30)):
        cells = [str(c.value) if c.value is not None else "" for c in row]
        line = " | ".join(cells).rstrip(" |")
        if line.strip():
            print(line[:300], file=out)

with open(r"docs\大数据\艺康发票池\04-脚本\_tax_rules_dump.txt", "w", encoding="utf-8") as f:
    f.write(out.getvalue())
print("dumped", len(out.getvalue()))
