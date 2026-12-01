# -*- coding: utf-8 -*-
"""修正 WBS 合计行"""
from openpyxl import load_workbook
path = r"c:\Users\wk074\PersonalData\vsCodeProject\suigou\发票池工时评估-待确认问题清单.xlsx"
wb = load_workbook(path)
ws = wb["WBS草稿-按模块裁剪"]
for row in ws.iter_rows():
    for c in row:
        if c.value == "参考合计":
            ws.cell(row=c.row, column=3).value = (
                "数据端（模块0+A+D）约 46~78 人天，单人约2.5~3.5个月；"
                "加模块B（.Net应用层）约 64~110 人天；再加模块C（查询门户）约 79~135 人天"
            )
wb.save(path)
print("fixed")
