# -*- coding: utf-8 -*-
"""dump 分层表设计的两个字段来源：历史Excel导入文档 CSTG 页签 + 字段设计 V1.0 核心表全量。"""
import io
out = io.StringIO()
from openpyxl import load_workbook

# 1) 历史 Excel 导入文档：CSTG 23 列 + 其他表设计页签
wb1 = load_workbook(r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-历史Excel导入开发文档-V1.0.xlsx", data_only=True)
print("【历史Excel导入文档】页签:", wb1.sheetnames, file=out)
for ws in wb1.worksheets:
    if not any(k in ws.title for k in ("CSTG", "cstg", "06", "05", "表", "STG", "stg")):
        continue
    print(f"\n==== [{ws.title}] {ws.max_row}x{ws.max_column} ====", file=out)
    for row in ws.iter_rows(max_row=min(ws.max_row, 40)):
        cells = [str(c.value) if c.value is not None else "" for c in row]
        line = " | ".join(cells).rstrip(" |")
        if line.strip():
            print(line[:220], file=out)

# 2) 字段设计 V1.0：02 核心顶层字段（全量 74 行，紧凑格式：分组|字段|类型|含义）
wb2 = load_workbook(r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-表与字段详细设计-V1.0.xlsx", data_only=True)
ws = wb2["02-核心顶层字段"]
print(f"\n==== [02-核心顶层字段 全量紧凑] {ws.max_row}行 ====", file=out)
for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
    g, f_, t, m = (row[i].value or "" for i in range(4))
    if str(f_).strip():
        print(f"{g} | {f_} | {t} | {str(m)[:40]}", file=out)

# 3) 04-其他新增表字段（占用日志等新增表）
ws4 = wb2["04-其他新增表字段"]
print(f"\n==== [04-其他新增表字段] {ws4.max_row}x{ws4.max_column} ====", file=out)
for row in ws4.iter_rows(max_row=min(ws4.max_row, 60)):
    cells = [str(c.value) if c.value is not None else "" for c in row]
    line = " | ".join(cells[:5]).rstrip(" |")
    if line.strip():
        print(line[:200], file=out)

with open(r"docs\大数据\艺康发票池\04-脚本\_layer_design_sources.txt", "w", encoding="utf-8") as f:
    f.write(out.getvalue())
print("dumped", len(out.getvalue()))
