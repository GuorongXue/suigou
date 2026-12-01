# -*- coding: utf-8 -*-
"""扫描 TE 标准化清单 V0.1/V0.2 全部页签内容，核对票种枚举。"""
import io, sys
out = io.StringIO()
from openpyxl import load_workbook

for ver in ("V0.1", "V0.2"):
    p = rf"docs\大数据\艺康发票池\02-我方产出\艺康发票池-TE字段标准化需求清单-{ver}.xlsx"
    try:
        wb = load_workbook(p, data_only=True)
    except FileNotFoundError:
        print(f"== {ver} 不存在 ==", file=out)
        continue
    print(f"\n{'='*20} {ver} {'='*20}", file=out)
    for ws in wb.worksheets:
        print(f"\n--- [{ws.title}] {ws.max_row}行 x {ws.max_column}列 ---", file=out)
        for row in ws.iter_rows(max_row=min(ws.max_row, 40)):
            cells = [str(c.value) if c.value is not None else "" for c in row]
            line = " | ".join(cells).rstrip(" |")
            if line.strip():
                print(line[:400], file=out)

with open(r"docs\大数据\艺康发票池\04-脚本\_te_std_dump.txt", "w", encoding="utf-8") as f:
    f.write(out.getvalue())
print("dumped", len(out.getvalue()), "chars")
