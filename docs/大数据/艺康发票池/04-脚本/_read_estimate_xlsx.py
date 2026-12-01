# -*- coding: utf-8 -*-
"""只读勘察 Downloads/项目工作量估算.xlsx：页签、维度、全量单元格值。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from openpyxl import load_workbook

PATH = r"c:\Users\wk074\Downloads\项目工作量估算.xlsx"

wb = load_workbook(PATH, data_only=True)
print("sheets:", wb.sheetnames)
for ws in wb.worksheets:
    print(f"\n===== [{ws.title}] dims={ws.dimensions} max_row={ws.max_row} max_col={ws.max_column}")
    for row in ws.iter_rows(min_row=1, max_row=min(ws.max_row, 200)):
        vals = [("" if c.value is None else str(c.value).replace("\n", "\\n")) for c in row]
        if any(v.strip() for v in vals):
            print(f"r{row[0].row}: " + " | ".join(vals))
    if ws.merged_cells.ranges:
        print("merged:", [str(r) for r in ws.merged_cells.ranges])
