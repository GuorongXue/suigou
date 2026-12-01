# -*- coding: utf-8 -*-
"""dump 表与字段详细设计 V1.0 的页签结构与 DWS 相关内容。"""
import io
out = io.StringIO()
from openpyxl import load_workbook

wb = load_workbook(r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-表与字段详细设计-V1.0.xlsx", data_only=True)
print("页签:", wb.sheetnames, file=out)
for ws in wb.worksheets:
    title = ws.title
    if not any(k in title for k in ("dws", "DWS", "汇总", "summary", "核心", "occupy", "占用", "检查", "说明", "清单")):
        continue
    print(f"\n==== [{title}] {ws.max_row}行 x {ws.max_column}列 ====", file=out)
    for row in ws.iter_rows(max_row=min(ws.max_row, 80)):
        cells = [str(c.value) if c.value is not None else "" for c in row]
        line = " | ".join(cells).rstrip(" |")
        if line.strip():
            print(line[:260], file=out)

with open(r"docs\大数据\艺康发票池\04-脚本\_dws_design_dump.txt", "w", encoding="utf-8") as f:
    f.write(out.getvalue())
print("dumped", len(out.getvalue()))
