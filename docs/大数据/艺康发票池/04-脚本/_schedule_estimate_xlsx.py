# -*- coding: utf-8 -*-
"""为 项目工作量估算.xlsx 写入排期日期（工作日串行，起点2026-10-28），修正图表数据页签。先备份。"""
import sys, shutil
sys.stdout.reconfigure(encoding="utf-8")

from datetime import date, timedelta
from openpyxl import load_workbook
from openpyxl.styles import Font, Alignment

PATH = r"c:\Users\wk074\Downloads\项目工作量估算.xlsx"
BAK = PATH + ".bak-20261028"

shutil.copy2(PATH, BAK)
print("backup ->", BAK)

wb = load_workbook(PATH)
ws = wb["Sheet1"]


def add_workdays(start: date, n: int) -> tuple[date, date]:
    """返回占用 n 个工作日的 (首日, 末日)，start 若落周末先顺延。"""
    d = start
    while d.weekday() >= 5:
        d += timedelta(days=1)
    first = d
    remaining = n - 1
    while remaining > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            remaining -= 1
    return first, d


def next_workday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


# 表头
ws["F1"], ws["G1"] = "开始日期", "结束日期"
for c in ("F1", "G1"):
    ws[c].font = Font(bold=True)

# 行号 -> (是否排期, 备注)；r2/r3 已完成不占日程
notes = {
    2: (False, "已完成：详细设计/字段设计V1.0已交付"),
    3: (False, "设计与DDL草案已交付，建表执行并入首个Job"),
    4: (True, ""),  # 历史Excel导入（排期起点）
    5: (True, "采集代码草稿已完成，本段做建表+联调"),
    6: (True, "依赖T&E推送契约与错号合并机制确认，偏紧"),
    7: (True, ""),
    8: (True, "依赖查验接口要素契约（待客户确认）"),
    9: (True, "释放规则已定延期，本段只做占用+查重"),
    10: (True, "依赖客户提供税率/征收品目对照表"),
    11: (True, ""),
    12: (True, ""),
    13: (True, ""),
    14: (True, ""),
    15: (True, ""),
}

cursor = date(2026, 10, 28)
phase_bounds: dict[str, list[date]] = {}
for r in range(2, 16):
    days = int(ws.cell(r, 4).value)
    scheduled, note = notes[r]
    if note and not ws.cell(r, 5).value:
        ws.cell(r, 5).value = note
    if not scheduled:
        ws.cell(r, 6).value = "已完成"
        ws.cell(r, 6).alignment = Alignment(horizontal="center")
        continue
    first, last = add_workdays(cursor, days)
    ws.cell(r, 6).value = first.isoformat()
    ws.cell(r, 7).value = last.isoformat()
    phase = str(ws.cell(r, 2).value)
    phase_bounds.setdefault(phase, [first, last])[1] = last
    cursor = next_workday(last)
    print(f"r{r} {ws.cell(r,3).value}: {days}d {first} ~ {last}")

p1, p2 = phase_bounds["第一阶段"], phase_bounds["第二阶段"]
ws["F18"], ws["G18"] = p1[0].isoformat(), p1[1].isoformat()
ws["F19"], ws["G19"] = p2[0].isoformat(), p2[1].isoformat()
ws["F20"], ws["G20"] = p1[0].isoformat(), p2[1].isoformat()
for r in (18, 19, 20):
    for c in (6, 7):
        ws.cell(r, c).font = Font(bold=True)

# 列宽
ws.column_dimensions["E"].width = 42
ws.column_dimensions["F"].width = 12
ws.column_dimensions["G"].width = 12

# 修正图表数据页签（原35/4与小计25/8不符）
ws2 = wb["图表数据"]
ws2["B2"].value = 25
ws2["B3"].value = 8
print("图表数据修正: 第一阶段=25, 第二阶段=8")

wb.save(PATH)
print("saved:", PATH)

# 回读核对
wb2 = load_workbook(PATH)
w = wb2["Sheet1"]
print("\n回读:")
for r in range(2, 21):
    vals = [w.cell(r, c).value for c in (3, 4, 5, 6, 7)]
    if any(v is not None for v in vals):
        print(r, vals)
print("图表数据:", wb2["图表数据"]["B2"].value, wb2["图表数据"]["B3"].value)
