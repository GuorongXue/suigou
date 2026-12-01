# -*- coding: utf-8 -*-
"""导出 T&E r_invoice 字段清单，供乐企对照。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
from openpyxl import load_workbook

wb = load_workbook(r"docs\大数据\艺康发票池\01-客户材料\DBR_T&E表结构字典_job_v4.4.xlsx", read_only=True)
with open(r"docs\大数据\艺康发票池\04-脚本\_te_invoice_fields.txt", "w", encoding="utf-8") as f:
    for sheet in ["3-r_invoice", "1-r_report_header", "2-r_report_item"]:
        ws = wb[sheet]
        f.write(f"===== {sheet} =====\n")
        for row in ws.iter_rows(min_row=2, values_only=True):
            if row[0] is None:
                continue
            vals = [str(v).replace("\n", " ") if v is not None else "" for v in row]
            f.write(" | ".join(vals) + "\n")
wb.close()
print("written")
