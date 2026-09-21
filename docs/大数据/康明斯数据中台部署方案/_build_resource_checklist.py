"""生成新的客户资源核对工作簿，不修改配置清单或覆盖已填写的交付件。"""
import argparse
import hashlib
import json
import math
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.workbook.properties import CalcProperties
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.pagebreak import Break
from openpyxl.worksheet.table import Table, TableStyleInfo
from openpyxl.formatting.rule import CellIsRule, FormulaRule

from _dev_resources import DEV_VMS, HOST_CORES, HOST_THREADS, HOST_MEMORY_GIB
from _dev_resources import SSD_POOL_GB, HDD_POOL_GB, HOST_OS_SSD_GB
from _resource_checklist_data import (
    CHECKS, NETWORK_SERVICES, FIELD_METHODS, CAPACITY_INPUTS,
    RESOURCE_TESTS, DELIVERABLES,
)


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "康明斯数据中台-配置清单.xlsx"
TARGET = HERE / "康明斯数据中台-资源核对与交付清单.xlsx"
DOC_ID = "DL-RES-001"
VERSION = "1.0"
ISSUE_DATE = date(2026, 9, 21)

NAVY = "193B57"
TEAL = "146B78"
PALE = "EAF1F5"
INK = "233747"
MUTED = "536877"
INPUT = "FFF4D6"
CALC = "EDF2F5"
GREEN = "E2F0E7"
RED = "FBE5E5"
LINE = "CDD8DF"
WHITE = "FFFFFF"
FONT = "Microsoft YaHei"
THIN = Side(style="thin", color=LINE)
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


class Formula(str):
    """只允许显式标记的字符串成为公式，源文档文本按字面保存。"""


def literal(cell, value):
    cell.value = value
    if isinstance(value, str) and not isinstance(value, Formula):
        cell.data_type = "s"
    return cell


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def number(text, pattern):
    match = re.search(pattern, str(text))
    if not match:
        raise ValueError("无法解析基线：%r / %s" % (text, pattern))
    return int(match.group(1))


def disk_spec(text):
    match = re.search(r"(\d+)×(\d+(?:\.\d+)?)\s*(TB|GB)", str(text))
    if not match:
        raise ValueError("无法解析磁盘规格：" + str(text))
    count = int(match.group(1))
    size = float(match.group(2)) * (1000 if match.group(3) == "TB" else 1)
    return count, int(size)


def read_baseline():
    source_hash = digest(SOURCE)
    wb = load_workbook(SOURCE, read_only=True, data_only=True)
    try:
        prod = []
        for values in wb["存算分离-物理配置清单"].iter_rows(values_only=True):
            if isinstance(values[0], str) and values[0].startswith("datalake-prod-"):
                name, role, rack, cpu, memory, system, data_disk, network, note = values[:9]
                prod.append({
                    "name": name, "role": role, "rack": rack,
                    "cores": number(cpu, r"共\s*(\d+)\s*C"),
                    "memory": number(memory, r"(\d+)\s*GB"),
                    "system": system, "data": data_disk, "network": network, "note": note,
                })
        assert len(prod) == 17, "生产主机数量已变化，需重新确认范围"
        assert len({p["name"] for p in prod}) == 17
        assert sum(p["cores"] for p in prod) == 496
        assert sum(p["memory"] for p in prod) == 3264
        assert sum(disk_spec(p["data"])[0] * disk_spec(p["data"])[1] for p in prod) == 156000
        assert sum("-doris-" in p["name"] for p in prod) == 3
        for p in prod:
            if "-worker-" in p["name"]:
                assert "NVMe" not in p["data"] and "6×4TB" in p["data"]

        versions = {
            row[0]: str(row[1])
            for row in wb["组件版本清单"].iter_rows(values_only=True)
            if row[0] and row[1] and row[0] != "组件"
        }
        assert versions["Oracle Linux"] == "9.6 x86_64"
        assert versions["HiDataPlus 发行版栈"] == "3.4.2"
        dev_rows = {
            row[0]: row
            for row in wb["开发环境-物理配置清单"].iter_rows(values_only=True)
            if isinstance(row[0], str) and row[0].startswith("datalake-dev-")
        }
        assert len(dev_rows) == 8
        for vm in DEV_VMS:
            row = dev_rows[vm.name]
            assert number(row[3], r"(\d+)\s*vCPU") == vm.vcpu
            assert number(row[4], r"(\d+)\s*GiB") == vm.memory_gib
            assert number(row[5], r"(\d+)\s*GB") == vm.system_ssd_gb
            if vm.data_ssd_gb:
                assert number(row[6], r"SSD\s*(\d+)GB") == vm.data_ssd_gb
            if vm.data_hdd_gb:
                assert number(row[6], r"HDD\s*(\d+)GB") == vm.data_hdd_gb
        win_text = str(dev_rows["datalake-dev-win-01"][1])
        win_match = re.search(r"Windows Server\s+\d{4}", win_text)
        windows = win_match.group(0) if win_match else "Windows（版本待客户确认）"
        return prod, versions, windows, source_hash
    finally:
        wb.close()


def display_width(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(text))


class DeliveryBook:
    def __init__(self):
        self.wb = Workbook()
        self.wb.remove(self.wb.active)
        self.wb.properties.creator = "项目实施组"
        self.wb.properties.title = "重庆康明斯数据中台资源核对与交付清单"
        self.wb.properties.subject = "客户资源确认、现场检查与交付签认"
        self.wb.properties.description = "规划基线预填；实际配置、核验结论及签署由双方现场记录。"
        self.wb.calculation = CalcProperties(calcId=191029, fullCalcOnLoad=True, forceFullCalc=True)
        self.inputs = []
        self.tables = []
        self.status_ranges = []
        self.table_index = 0
        self.options = self.wb.create_sheet("_选项")
        choices = {
            "CheckResult": ["待核对", "符合", "有差异", "不适用"],
            "Environment": ["待确认", "开发", "生产", "开发与生产"],
            "Stage": ["资源方案确认", "基础资源交接", "部署前复核", "整改复核"],
            "IssueImpact": ["待评估", "阻断下一阶段", "不阻断下一阶段"],
            "IssueState": ["待处理", "处理中", "待复核", "已关闭", "经批准保留"],
            "DeliveryState": ["待提交", "已提交", "已接收", "不适用"],
            "TestState": ["待安排", "已安排", "已执行", "不适用"],
            "HandoverResult": ["待确认", "同意进入约定下一阶段", "整改后复核", "暂缓"],
        }
        for col, (name, items) in enumerate(choices.items(), 1):
            literal(self.options.cell(1, col), name)
            for row, item in enumerate(items, 2):
                literal(self.options.cell(row, col), item)
            letter = get_column_letter(col)
            self.wb.defined_names.add(DefinedName(name, attr_text="'_选项'!$%s$2:$%s$%d" % (letter, letter, len(items) + 1)))
        self.options.sheet_state = "hidden"

    def sheet(self, name, title, subtitle, widths, paper="A3"):
        ws = self.wb.create_sheet(name)
        ws.sheet_view.showGridLines = False
        ws.sheet_view.zoomScale = 85
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.sheet_properties.outlinePr.summaryRight = False
        ws.sheet_properties.tabColor = TEAL if name.startswith(("00", "10", "11")) else NAVY
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = ws.PAPERSIZE_A3 if paper == "A3" else ws.PAPERSIZE_A4
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.page_margins.left = 0.25
        ws.page_margins.right = 0.25
        ws.page_margins.top = 0.45
        ws.page_margins.bottom = 0.4
        ws.page_margins.header = 0.15
        ws.page_margins.footer = 0.15
        ws.print_options.horizontalCentered = True
        ws.oddHeader.left.text = "重庆康明斯数据中台"
        ws.oddHeader.right.text = DOC_ID + "  /  V" + VERSION
        ws.oddFooter.left.text = "客户资源核对与交付记录"
        ws.oddFooter.right.text = "第 &P 页 / 共 &N 页"
        for part in (ws.oddHeader.left, ws.oddHeader.right, ws.oddFooter.left, ws.oddFooter.right):
            part.size = 8
            part.font = "Microsoft YaHei"
            part.color = MUTED
        for col, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(col)].width = width
        self.merge(ws, 1, 1, len(widths), title, fill=NAVY, font_color=WHITE, bold=True, size=17)
        self.merge(ws, 2, 1, len(widths), subtitle, fill=PALE, size=10)
        self.merge(ws, 3, 1, 2, "返回目录", font_color=TEAL, bold=True)
        ws["A3"].hyperlink = Hyperlink(ref="A3", location="'00-使用说明'!A1", display="返回目录")
        self.merge(ws, 3, 3, len(widths), "浅黄底：现场填写    灰底：自动计算    日期：YYYY-MM-DD    凭据经受控渠道另行交接", font_color=MUTED, size=9)
        ws.row_dimensions[1].height = 36
        ws.row_dimensions[2].height = 46
        ws.row_dimensions[3].height = 25
        ws.row_dimensions[4].height = 8
        ws.freeze_panes = "D6"
        ws.print_title_rows = "1:5"
        return ws

    def merge(self, ws, row, start, end, value=None, fill=None, font_color=INK, bold=False, size=10, input_cell=False, choice=None):
        if end > start:
            ws.merge_cells(start_row=row, start_column=start, end_row=row, end_column=end)
        cell = literal(ws.cell(row, start), value)
        for col in range(start, end + 1):
            current = ws.cell(row, col)
            current.fill = PatternFill("solid", fgColor=INPUT if input_cell else (fill or WHITE))
            current.border = BORDER
        cell.font = Font(name=FONT, size=size, bold=bold, color=font_color)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        if isinstance(value, Formula):
            cell.fill = PatternFill("solid", fgColor=CALC)
        if input_cell:
            self.remember(ws, cell)
        if choice:
            self.validate(ws, cell.coordinate, choice)
        return cell

    def remember(self, ws, cell):
        self.inputs.append((ws.title, cell.coordinate, cell.value))

    def validate(self, ws, ref, choice):
        dv = DataValidation(type="list", formula1="=" + choice, allow_blank=True)
        dv.errorTitle = "请选择列表中的值"
        dv.error = "如不适用，请在记录或附件栏说明原因。"
        dv.promptTitle = "填写提示"
        dv.prompt = "按现场事实选择；规划值不能代替实测结论。"
        dv.showErrorMessage = True
        dv.errorStyle = "stop"
        dv.showInputMessage = True
        dv.showDropDown = False
        ws.add_data_validation(dv)
        dv.add(ref)
        colors = {"符合": GREEN, "有差异": RED, "已关闭": GREEN, "已接收": GREEN, "不适用": CALC}
        for text, color in colors.items():
            ws.conditional_formatting.add(ref, CellIsRule(operator="equal", formula=['"' + text + '"'], fill=PatternFill("solid", fgColor=color)))

    def numeric(self, ws, ref, integer=False):
        dv = DataValidation(type="whole" if integer else "decimal", operator="greaterThanOrEqual", formula1="0", allow_blank=True)
        dv.showErrorMessage = True
        dv.errorStyle = "stop"
        dv.errorTitle = "数值格式不正确"
        dv.error = "请填写非负数；不配置的数据盘应明确填0，尚未核对的数值留空。"
        ws.add_data_validation(dv)
        dv.add(ref)

    def date_validation(self, ws, ref):
        dv = DataValidation(type="date", operator="between", formula1="DATE(2020,1,1)", formula2="DATE(2099,12,31)", allow_blank=True)
        dv.showErrorMessage = True
        dv.errorStyle = "stop"
        dv.error = "请填写有效日期，例如2026-09-21。"
        ws.add_data_validation(dv)
        dv.add(ref)

    def table(self, ws, row, headers, rows, inputs=(), choices=None, numbers=(), dates=(), summary_status=None, min_height=52):
        choices = choices or {}
        for col, heading in enumerate(headers, 1):
            cell = literal(ws.cell(row, col), heading)
            cell.font = Font(name=FONT, size=9.5, bold=True, color=WHITE)
            cell.fill = PatternFill("solid", fgColor=NAVY)
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = BORDER
        ws.row_dimensions[row].height = 38
        for r, values in enumerate(rows, row + 1):
            assert len(values) == len(headers), (ws.title, r, len(values), len(headers))
            height = min_height
            for col, value in enumerate(values, 1):
                cell = literal(ws.cell(r, col), value)
                cell.font = Font(name=FONT, size=9.5, color=INK)
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                cell.border = BORDER
                fill = INPUT if col in inputs else (WHITE if (r - row) % 2 else "F5F8FA")
                if isinstance(value, Formula):
                    fill = CALC
                cell.fill = PatternFill("solid", fgColor=fill)
                if col in inputs:
                    self.remember(ws, cell)
                    if r == row + 1:
                        cell.comment = Comment("填写现场实测或客户确认的信息；未核验保留空白或待核对。不适用项注明原因。不得记录密码、私钥或Token。", "项目实施组")
                if isinstance(value, (int, float)) or col in numbers:
                    cell.number_format = "#,##0" if isinstance(value, int) else "General"
                    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                if col in dates:
                    cell.number_format = "yyyy-mm-dd"
                if value is not None and not isinstance(value, Formula):
                    width = max(4, ws.column_dimensions[get_column_letter(col)].width - 2)
                    lines = sum(max(1, math.ceil(display_width(part) / width)) for part in str(value).split("\n"))
                    height = max(height, lines * 14 + 12)
            ws.row_dimensions[r].height = min(255, height)
        end = row + len(rows)
        self.table_index += 1
        table_name = "ResourceTable%02d" % self.table_index
        ref = "A%d:%s%d" % (row, get_column_letter(len(headers)), end)
        table = Table(displayName=table_name, ref=ref)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showFirstColumn=False, showLastColumn=False, showRowStripes=False, showColumnStripes=False)
        ws.add_table(table)
        self.tables.append({"sheet": ws.title, "name": table_name, "start": row, "end": end, "columns": len(headers)})
        for col, choice in choices.items():
            self.validate(ws, "%s%d:%s%d" % (get_column_letter(col), row + 1, get_column_letter(col), end), choice)
        for col in numbers:
            if col in inputs:
                self.numeric(ws, "%s%d:%s%d" % (get_column_letter(col), row + 1, get_column_letter(col), end))
        for col in dates:
            self.date_validation(ws, "%s%d:%s%d" % (get_column_letter(col), row + 1, get_column_letter(col), end))
        if summary_status:
            self.status_ranges.append((ws.title, table_name, headers[summary_status - 1], len(rows)))
        return row + 1, end

    def note(self, ws, row, text, cols=None, height=40):
        self.merge(ws, row, 1, cols or ws.max_column, text, fill=PALE, font_color=MUTED, size=9)
        ws.row_dimensions[row].height = height

    def section(self, ws, row, text):
        self.merge(ws, row, 1, ws.max_column, text, fill=TEAL, font_color=WHITE, bold=True, size=11)
        ws.row_dimensions[row].height = 28

    def finish(self, source_hash):
        for ws in self.wb.worksheets:
            if ws.title == "_选项":
                continue
            ws.print_area = "A1:%s%d" % (get_column_letter(ws.max_column), ws.max_row)
        metadata = [
            ("document_id", DOC_ID), ("version", VERSION), ("issue_date", ISSUE_DATE.isoformat()),
            ("source_file", SOURCE.name), ("source_sha256", source_hash),
            ("source_mode", "只读引用；不代表现场验收"),
            ("production_hosts", 17), ("development_vms", 8),
            ("production_cores", 496), ("production_memory_gb", 3264),
            ("development_vcpu", 96), ("development_memory_gib", 1120),
            ("vm_ssd_gb", 4312), ("vm_hdd_gb", 6000),
        ]
        for row, (key, value) in enumerate(metadata, 1):
            literal(self.options.cell(row, 13), key)
            literal(self.options.cell(row, 14), value)
        self.options.append([])
        for col, name in enumerate(["sheet", "cell", "initial_value"], 1):
            literal(self.options.cell(40, col), name)
        for row, record in enumerate(self.inputs, 41):
            for col, value in enumerate(record, 1):
                literal(self.options.cell(row, col), value)
        for row, spec in enumerate(self.tables, 41):
            literal(self.options.cell(row, 13), json.dumps(spec, ensure_ascii=False))
        self.wb._sheets.remove(self.options)
        self.wb._sheets.append(self.options)
        self.wb.active = 0
        assert digest(SOURCE) == source_hash, "构建期间源配置发生变化，停止交付"


def build_cover(book):
    ws = book.sheet("00-使用说明", "重庆康明斯数据中台｜资源核对与交付清单", "用于客户资源确认、基础环境交接和部署前复核。规划值已预填，实际配置、检查记录及签署由双方填写。", [14, 19, 20, 20, 22, 22, 22, 22, 17, 17, 17, 17])
    book.merge(ws, 5, 1, 2, "文件编号 / 版本", fill=PALE, bold=True)
    book.merge(ws, 5, 3, 6, DOC_ID + " / V" + VERSION)
    book.merge(ws, 5, 7, 8, "编制日期", fill=PALE, bold=True)
    c = book.merge(ws, 5, 9, 12, ISSUE_DATE)
    c.number_format = "yyyy-mm-dd"
    fields = [
        (6, "本次核对环境", "Environment", "本次阶段", "Stage"),
        (7, "客户单位/部门", None, "核对地点/日期", None),
        (8, "客户负责人", None, "实施负责人", None),
        (9, "IT/网络联系人", None, "安全/业务联系人", None),
        (10, "计划交接日期", None, "关联会议/工单", None),
    ]
    for row, left, left_choice, right, right_choice in fields:
        book.merge(ws, row, 1, 2, left, fill=PALE, bold=True)
        book.merge(ws, row, 3, 6, "待确认" if left_choice == "Environment" else None, input_cell=True, choice=left_choice)
        book.merge(ws, row, 7, 8, right, fill=PALE, bold=True)
        book.merge(ws, row, 9, 12, input_cell=True, choice=right_choice)
        ws.row_dimensions[row].height = 28
    book.section(ws, 12, "使用顺序")
    instructions = [
        "1. 会前确认：填写01-客户核对、07-容量性能和08-软件依赖，明确资源范围、提供方及待确认条件。",
        "2. 现场核查：按02～06逐台登记实配、地址、卷与检查结果；附件使用统一编号，保留原始输出或截图。",
        "3. 差异处理：有差异项转09-问题跟踪，记录是否阻断下一阶段、责任人、期限和复核证据。",
        "4. 资料交接：按10-交付目录登记版本、存放位置和接收人；完成11-确认签署，另存带日期的签认版。",
    ]
    for row, text in enumerate(instructions, 13):
        book.note(ws, row, text, height=26)
    book.section(ws, 18, "工作表目录")
    return ws


def build_checklist(book):
    ws = book.sheet("01-客户核对", "客户资源核对事项", "每项记录客户答复或现场事实。“共同”适用于开发和生产；不适用项说明原因。具体数值和逐台记录见后续资源表。", [10, 8, 11, 22, 43, 36, 14, 11, 28, 12, 12, 12, 17])
    headers = ["编号", "环境", "完成时点", "核对项目", "约定要求/判定依据", "核验方式/应留记录", "资料提供方", "关联交付", "客户答复/现场情况", "结论", "核对人", "核对日期", "问题/附件编号"]
    rows = [list(c) + [None, "待核对", None, None, None] for c in CHECKS]
    book.table(ws, 5, headers, rows, inputs=range(9, 14), choices={10: "CheckResult"}, dates=(12,), summary_status=10, min_height=66)
    book.note(ws, ws.max_row + 2, "判定：符合＝要求已有记录支持；有差异＝与计划或批准值不一致，需登记影响；不适用＝经双方确认不在本次范围。未核验或证据不足保留“待核对”。")


def build_production(book, prod):
    ws = book.sheet("02-生产资源", "生产主机实配核对｜17台", "计划来自当前配置清单。每台双25GbE业务口、独立1GbE带外口；内存按DIMM标称GB核对，OS可见内存另留原始记录。", [9, 32, 23, 8, 8, 11, 11, 20, 28, 32, 22, 12, 16, 16])
    headers = ["编号", "计划主机名", "角色/计划机柜", "计划物理核", "实配物理核", "计划内存GB", "实配内存GB", "计划系统盘", "计划数据盘", "实配磁盘/网卡/机柜", "型号/序列号", "结论", "问题/附件编号", "核对人/日期"]
    rows = []
    for index, p in enumerate(prod, 1):
        role = p["name"].split("-")[2]
        rows.append(["PRD-%02d" % index, p["name"], role + " / " + p["rack"], p["cores"], None, p["memory"], None, p["system"], p["data"], None, None, "待核对", None, None])
    start, end = book.table(ws, 5, headers, rows, inputs=(5, 7, 10, 11, 12, 13, 14), choices={12: "CheckResult"}, numbers=(4, 5, 6, 7), summary_status=12, min_height=70)
    total = end + 1
    book.merge(ws, total, 1, 3, "合计（实配值齐全后汇总）", fill=PALE, bold=True)
    for col, formula in {
        4: "SUM(D%d:D%d)" % (start, end),
        5: 'IF(COUNT(E%d:E%d)=17,SUM(E%d:E%d),"")' % (start, end, start, end),
        6: "SUM(F%d:F%d)" % (start, end),
        7: 'IF(COUNT(G%d:G%d)=17,SUM(G%d:G%d),"")' % (start, end, start, end),
    }.items():
        cell = literal(ws.cell(total, col), Formula("=" + formula))
        cell.fill = PatternFill("solid", fgColor=CALC)
        cell.font = Font(name=FONT, bold=True, color=NAVY)
        cell.number_format = "#,##0"
        cell.border = BORDER
    book.merge(ws, total, 8, 14, "系统卷：每台RAID1约512GB；非系统盘原始156TB，扣Master镜像后约150TB。", fill=PALE)
    ws.row_dimensions[total].height = 34
    book.note(ws, total + 2, "150TB尚未扣文件系统、预留和应用副本。Worker不部署BE、不配置Doris NVMe；Doris BE的3台独立主机用于查湖计算与缓存，不能据此判断为Doris原生存算分离。")


def build_development(book, windows):
    ws = book.sheet("03-开发资源", "开发宿主与虚拟机资源核对", "基线：1台Hyper-V独占宿主；56物理核/112线程、1536GiB，8台VM。磁盘用十进制GB、内存用GiB。实配数据盘不配置时填0。", [9, 32, 25, 8, 10, 10, 10, 10, 8, 10, 10, 10, 10, 27, 14, 12, 16, 16])
    headers = ["编号", "计划资产标识", "系统/用途基线", "计划vCPU", "计划内存GiB", "计划系统SSD_GB", "计划数据SSD_GB", "计划数据HDD_GB", "实配vCPU", "实配内存GiB", "实配系统SSD_GB", "实配数据SSD_GB", "实配数据HDD_GB", "实配OS/VM标识/备注", "数值比对", "结论", "问题/附件编号", "核对人/日期"]
    rows = []
    for index, vm in enumerate(DEV_VMS, 1):
        row = index + 5
        os_text = windows + "\n用途由客户确认" if "-win-" in vm.name else "Oracle Linux 9.6\n" + vm.label
        comparison = Formula('=IF(COUNT(I{0}:M{0})<5,"待填写",IF(AND(D{0}=I{0},E{0}=J{0},F{0}=K{0},G{0}=L{0},H{0}=M{0}),"与计划一致","存在差异"))'.format(row))
        rows.append(["DEV-%02d" % index, vm.name, os_text, vm.vcpu, vm.memory_gib, vm.system_ssd_gb, vm.data_ssd_gb, vm.data_hdd_gb, None, None, None, None, None, None, comparison, "待核对", None, None])
    book.table(ws, 5, headers, rows, inputs=(9, 10, 11, 12, 13, 14, 16, 17, 18), choices={16: "CheckResult"}, numbers=range(4, 14), summary_status=16, min_height=70)
    book.merge(ws, 14, 1, 3, "VM合计", fill=PALE, bold=True)
    for col in range(4, 14):
        letter = get_column_letter(col)
        formula = "=SUM(%s6:%s13)" % (letter, letter) if col < 9 else '=IF(COUNT(%s6:%s13)=8,SUM(%s6:%s13),"")' % (letter, letter, letter, letter)
        cell = literal(ws.cell(14, col), Formula(formula))
        cell.fill = PatternFill("solid", fgColor=CALC)
        cell.font = Font(name=FONT, bold=True, color=NAVY)
        cell.border = BORDER
        cell.number_format = "#,##0" if col < 9 else "General"
    book.merge(ws, 14, 14, 18, "Windows 512GB为系统与应用合计，不再增加100GB系统盘。", fill=PALE)
    ws.row_dimensions[14].height = 32
    book.note(ws, 15, "数值比对只检查CPU/内存/虚拟磁盘额度，不能代替整体结论。虚拟盘额度与宿主已占用文件大小分别登记；本表不授权在线缩盘。", height=30)
    book.section(ws, 17, "Hyper-V宿主资料与实测")
    spans = [(1, 3), (4, 8), (9, 11), (12, 14), (15, 16), (17, 18)]
    for span, title in zip(spans, ["资源项", "当前资料值", "实测/批准值", "附件编号", "结论", "核对人/日期"]):
        book.merge(ws, 18, *span, title, fill=NAVY, font_color=WHITE, bold=True)
    ws.row_dimensions[18].height = 26
    host_rows = [
        ("物理核（核）", HOST_CORES), ("逻辑线程（个）", HOST_THREADS),
        ("安装内存（GiB）", HOST_MEMORY_GIB), ("SSD池容量（GB）", SSD_POOL_GB),
        ("HDD池容量（GB）", HDD_POOL_GB), ("宿主系统SSD额度（GB）", HOST_OS_SSD_GB),
        ("宿主OS/补丁/许可", "由客户登记，不能由VM系统版本推定"),
        ("宿主资产名/序列号", "由客户登记"),
        ("内存/NUMA/共享策略", "项目独占宿主，VM资源共享调度；配置由客户批准"),
    ]
    for r, (title, value) in enumerate(host_rows, 19):
        book.merge(ws, r, 1, 3, title, fill=PALE)
        book.merge(ws, r, 4, 8, value)
        actual = book.merge(ws, r, 9, 11, input_cell=True)
        if r <= 24:
            book.numeric(ws, actual.coordinate)
            actual.number_format = "General"
        book.merge(ws, r, 12, 14, input_cell=True)
        book.merge(ws, r, 15, 16, "待核对", input_cell=True, choice="CheckResult")
        book.merge(ws, r, 17, 18, input_cell=True)
        ws.row_dimensions[r].height = 33
    book.section(ws, 29, "资源额度复算（自动计算，不作为实测结论）")
    for span, title in [((1, 3), "指标"), ((4, 8), "规划计算值"), ((9, 13), "按实配额度计算"), ((14, 18), "口径说明")]:
        book.merge(ws, 30, *span, title, fill=NAVY, font_color=WHITE, bold=True)
    ws.row_dimensions[30].height = 26
    budget = [
        ("VM vCPU合计", "SUM(D6:D13)", 'IF(COUNT(I6:I13)=8,SUM(I6:I13),"")', "与物理核共享；不以线程差额承诺独占核"),
        ("VM内存合计 GiB", "SUM(E6:E13)", 'IF(COUNT(J6:J13)=8,SUM(J6:J13),"")', "配置额度，不是运行时内存占用"),
        ("VM SSD合计 GB", "SUM(F6:G13)", 'IF(COUNT(K6:L13)=16,SUM(K6:L13),"")', "包含Windows 512GB，仅计一次"),
        ("VM HDD合计 GB", "SUM(H6:H13)", 'IF(COUNT(M6:M13)=8,SUM(M6:M13),"")', "3台Worker各2000GB"),
        ("SSD额度余量 GB", "D22-D24-SUM(F6:G13)", 'IF(COUNT(I22,I24,K6:L13)=18,I22-I24-SUM(K6:L13),"")', "池容量−宿主系统−VM上限；其他开销还需核查"),
        ("HDD额度余量 GB", "D23-SUM(H6:H13)", 'IF(COUNT(I23,M6:M13)=9,I23-SUM(M6:M13),"")', "以实配池容量和虚拟盘上限计，不等于实时空闲"),
        ("内存额度余量 GiB", "D21-SUM(E6:E13)", 'IF(COUNT(I21,J6:J13)=9,I21-SUM(J6:J13),"")', "宿主开销及未分配余量，不继续直接承诺业务"),
        ("vCPU/物理核", "SUM(D6:D13)/D19", 'IF(AND(COUNT(I19,I6:I13)=9,I19>0),SUM(I6:I13)/I19,"")', "96/56约1.71，仅表示分配比例"),
        ("SSD额度预留比例", "(D22-D24-SUM(F6:G13))/D22", 'IF(AND(COUNT(I22,I24,K6:L13)=18,I22>0),(I22-I24-SUM(K6:L13))/I22,"")', "规划约20.3%；实测格式化及占用另核"),
        ("HDD额度预留比例", "(D23-SUM(H6:H13))/D23", 'IF(AND(COUNT(I23,M6:M13)=9,I23>0),(I23-SUM(M6:M13))/I23,"")', "规划约16.7%；最终下限由客户确认"),
    ]
    for r, (title, planned, actual, note) in enumerate(budget, 31):
        book.merge(ws, r, 1, 3, title, fill=PALE)
        p = book.merge(ws, r, 4, 8, Formula("=" + planned), fill=CALC)
        a = book.merge(ws, r, 9, 13, Formula("=" + actual), fill=CALC)
        p.number_format = a.number_format = "0.0%" if r >= 39 else ("0.00" if r == 38 else "General")
        book.merge(ws, r, 14, 18, note)
        ws.row_dimensions[r].height = 30
    book.note(ws, 42, "开发HDFS：6000GB×60%÷2副本≈1800GB，未扣文件系统及目录预留，只作测算参考。单宿主为同一故障域；CPU、内存、存储超分配政策及可用空间须由客户确认。")
    ws.print_title_rows = "1:3"
    ws.row_breaks.append(Break(id=16))


def build_network(book, prod):
    ws = book.sheet("04-网络地址", "网络地址与基础服务登记", "所有实际地址、域名及网段由客户IT提供。表内不使用历史示例IP；开发不配置VIP，生产VIP仅用于已批准的网关入口。", [10, 11, 32, 20, 18, 23, 32, 18, 27, 20, 12, 18])
    headers = ["编号", "环境/类型", "资产或主机标识", "业务IP/前缀", "默认网关", "VLAN/vSwitch", "正式主机名/FQDN", "带外IP", "网卡/MAC/交换端口", "问题/附件编号", "结论", "核对人/日期"]
    rows = [["NET-H01", "开发/宿主", "Hyper-V宿主（名称待登记）"] + [None] * 7 + ["待核对", None]]
    for index, vm in enumerate(DEV_VMS, 1):
        rows.append(["NET-D%02d" % index, "开发/VM", vm.name] + [None] * 7 + ["待核对", None])
    for index, p in enumerate(prod, 1):
        rows.append(["NET-P%02d" % index, "生产/物理", p["name"]] + [None] * 7 + ["待核对", None])
    rows.append(["NET-V01", "生产/VIP", "网关VIP（由客户审批）"] + [None] * 7 + ["待核对", None])
    book.table(ws, 5, headers, rows, inputs=range(4, 13), choices={11: "CheckResult"}, summary_status=11, min_height=50)
    start = ws.max_row + 3
    book.section(ws, start, "基础服务地址及接口")
    rows = [["SVC-%02d" % i, condition, service, None, None, requirement, None, None, owner, None, "待核对", None] for i, (service, condition, requirement, owner) in enumerate(NETWORK_SERVICES, 1)]
    book.table(ws, start + 1, ["编号", "适用条件", "基础服务", "服务地址/FQDN", "协议/端口", "应提供的信息", "认证/TLS要求", "审批/申请编号", "提供方", "附件编号", "结论", "确认人/日期"], rows, inputs=(4, 5, 7, 8, 10, 11, 12), choices={11: "CheckResult"}, min_height=62)
    book.note(ws, ws.max_row + 2, "只登记服务地址及申请信息，不填写口令、私钥、keytab或Token。最终端口矩阵作为DEL-06提交，包含源、目标、协议、端口、用途和审批结果。")
    ws.print_title_rows = "1:3"
    ws.row_breaks.append(Break(id=start - 1))


def storage_rows(prod):
    rows = []

    def add(env, host, level, purpose, capacity):
        rows.append(["VOL-%03d" % (len(rows) + 1), env, host, level, purpose, capacity, None, None, None, None, "待核对", None, None])

    add("开发", "Hyper-V宿主", "父级/SSD阵列", "9×800GB RAID6；含下列宿主及VM分配", SSD_POOL_GB)
    add("开发", "Hyper-V宿主", "父级/HDD阵列", "6×1800GB RAID6；含VM HDD分配", HDD_POOL_GB)
    add("开发", "Hyper-V宿主", "子级/宿主分配", "系统卷，从SSD池分配", HOST_OS_SSD_GB)
    for vm in DEV_VMS:
        add("开发", vm.name, "子级/VM SSD", "Windows系统与应用合计" if "-win-" in vm.name else "Linux系统卷", vm.system_ssd_gb)
        if vm.data_ssd_gb:
            add("开发", vm.name, "子级/VM SSD", vm.disk_purpose, vm.data_ssd_gb)
        if vm.data_hdd_gb:
            add("开发", vm.name, "子级/VM HDD", "HDFS DataNode", vm.data_hdd_gb)
    for p in prod:
        add("生产", p["name"], "物理/RAID1卷", "系统盘2×512GB SSD，镜像后容量", 512)
        count, size = disk_spec(p["data"])
        if "RAID1" in p["data"]:
            add("生产", p["name"], "物理/RAID1卷", p["data"] + "；元数据", size)
        else:
            for index in range(1, count + 1):
                media = "NVMe" if "NVMe" in p["data"] else ("HDD" if "HDD" in p["data"] else "SSD")
                purpose = "数据盘%02d / %s" % (index, media)
                if "-worker-" in p["name"]:
                    purpose += " / HDFS与YARN目录按预算划分"
                elif "-doris-" in p["name"]:
                    purpose += " / 查湖缓存及临时数据"
                elif "-kafka-" in p["name"]:
                    purpose += " / Broker日志或Controller元数据，落位另定"
                add("生产", p["name"], "物理/独立数据盘", purpose, size)
    return rows


def build_storage(book, prod):
    ws = book.sheet("05-存储挂载", "存储卷、设备与挂载核对", "每个计划卷一行；实配新增或调整须关联变更。开发阵列、宿主分配和VM虚拟盘存在父子关系，本表不得跨层汇总。计划容量为镜像后/配置额度，非格式化实测值。", [11, 8, 32, 21, 37, 13, 29, 14, 28, 29, 12, 18, 17])
    headers = ["卷编号", "环境", "主机/资产标识", "层级/归属", "计划用途及规格", "计划容量GB", "实配设备/UUID/VHDX/父池", "实测可用容量GB", "文件系统/挂载点", "属主/选项/持久配置", "结论", "问题/附件编号", "核对人/日期"]
    book.table(ws, 5, headers, storage_rows(prod), inputs=range(7, 14), choices={11: "CheckResult"}, numbers=(6, 8), summary_status=11, min_height=58)
    book.note(ws, ws.max_row + 2, "容量登记：阵列逻辑卷、格式化文件系统、VHDX配置上限和当前文件大小分别留证。生产系统盘镜像按512GB而非1024GB计；开发VM SSD总额度4312GB不另加Windows系统盘。")


def build_field(book, prod):
    ws = book.sheet("06-现场检查", "逐台资源与环境检查记录", "按对象逐项核验并关联原始证据；Linux、Windows及宿主按各自适用方法检查。不适用项注明原因。重启及性能试验需另获批准，未执行不得标符合。", [10, 8, 33, 10, 10, 12, 11, 13, 14, 11, 12, 15, 13, 12, 24, 13, 12])
    headers = ["编号", "环境", "检查对象", "CPU", "内存", "磁盘/挂载", "网络", "系统/内核", "命名/解析", "授时", "访问权限", "资源/安全策略", "配置持久性", "总体结论", "原始记录/问题编号", "核对人", "核对日期"]
    objects = [("开发", "Hyper-V宿主")] + [("开发", vm.name) for vm in DEV_VMS] + [("生产", p["name"]) for p in prod]
    rows = [["SITE-%02d" % i, env, host] + ["待核对"] * 11 + [None, None, None] for i, (env, host) in enumerate(objects, 1)]
    book.table(ws, 5, headers, rows, inputs=range(4, 18), choices={col: "CheckResult" for col in range(4, 15)}, dates=(17,), summary_status=14, min_height=56)
    start = ws.max_row + 3
    book.section(ws, start, "现场只读核验参考（由客户或获授权人员执行）")
    for i, (code, target, command, note) in enumerate(FIELD_METHODS, start + 1):
        book.merge(ws, i, 1, 2, code + "\n" + target, fill=PALE, bold=True)
        book.merge(ws, i, 3, 10, command, size=9)
        book.merge(ws, i, 11, 17, note, size=9)
        ws.row_dimensions[i].height = 64 if len(command) < 190 else 78
    book.note(ws, ws.max_row + 2, "命令仅作只读参考，不包含安装、改网、校时、格式化或重启。无权限或缺少命令时记录原因，由客户管理员提供等效证据；不得为完成核查擅自安装工具或提升权限。", height=40)
    ws.print_title_rows = "1:3"
    ws.row_breaks.append(Break(id=start - 1))


def build_capacity(book):
    ws = book.sheet("07-容量性能", "业务容量与资源试验条件", "先确认业务输入和判定标准，再安排测试。本页没有预设性能达标结论；开发单宿主结果不直接推定生产17台能力。", [11, 24, 17, 37, 35, 26, 26, 19, 13, 14, 13])
    rows = [["CAP-%02d" % i, title, unit, definition, use, None, None, None, "待核对", None, None] for i, (title, unit, definition, use) in enumerate(CAPACITY_INPUTS, 1)]
    book.table(ws, 5, ["编号", "需确认指标", "单位", "填写口径", "用于确定", "开发答复/批准值", "生产答复/批准值", "来源/附件编号", "结论", "确认人", "确认日期"], rows, inputs=range(6, 12), choices={9: "CheckResult"}, dates=(11,), summary_status=9, min_height=60)
    start = ws.max_row + 3
    book.section(ws, start, "资源试验安排与记录")
    rows = [[code, env, name, method, restriction, standard, None, None, "待安排", None, None] for code, env, name, method, restriction, standard in RESOURCE_TESTS]
    book.table(ws, start + 1, ["试验编号", "环境", "试验项目", "方法/工况", "执行条件", "判定依据", "批准目标/窗口", "实测结果/附件", "执行状态", "负责人", "执行日期"], rows, inputs=range(7, 12), choices={9: "TestState"}, dates=(11,), min_height=78)
    book.note(ws, ws.max_row + 2, "业务正确性、长稳、HA切换和整柜故障不由资源试验替代。需要执行时另定用例、指标及窗口；有负载试验不得写裸设备或覆盖现有数据。")
    ws.print_title_rows = "1:3"
    ws.row_breaks.append(Break(id=start - 1))


def build_dependencies(book, versions, windows):
    v = versions
    items = [
        ("共同", "Linux系统与内核", "Oracle Linux " + v["Oracle Linux"], "7台开发Linux及17台生产主机", "ISO、精确内核/补丁、获批仓库、公钥、厂商支持及试点记录", "客户IT/发行方"),
        ("开发", "Hyper-V宿主", "版本/补丁由客户登记", "项目独占宿主", "宿主版本、许可、固件/驱动、安全代理及Oracle客机支持确认", "客户虚拟化"),
        ("开发", "Windows VM", windows, "16 vCPU / 32GiB / 512GB", "版本/补丁、许可与用途；若承载BI另补其运行依赖和资源", "客户IT/应用方"),
        ("共同", "HDP / Ambari", v["HiDataPlus 发行版栈"] + " / " + v["Apache Ambari"], "栈内服务由Ambari管理", "发行版介质、服务定义、安装脚本、构建号、摘要和OS支持确认", "发行方/实施方"),
        ("共同", "JDK", v["JDK"], "栈内Java及独立服务各自环境", "供应商/补丁/构建、离线包和摘要；提交端及执行端版本一致性", "发行方/实施方"),
        ("共同", "Hadoop / Hive / Tez", v["Apache Hadoop"] + " / " + v["Apache Hive"] + " / " + v["Apache Tez"], "HDFS/YARN及SQL/Catalog服务", "组件包、HMS/Tez客户端依赖、安全配置与目录预算", "发行方/实施方"),
        ("共同", "Spark / Flink / Iceberg", v["Apache Spark"] + " / " + v["Apache Flink"] + " / " + v["Apache Iceberg"], "匹配runtime，共用批准Catalog", "引擎、Iceberg runtime、HMS客户端和JDK组合验证；不套用其他版本功能", "发行方/实施方"),
        ("共同", "Doris", v["Apache Doris"], "生产3FE/3独立BE；开发1FE/3混部BE", "外部Catalog及缓存配置；4.0.4列名大小写相关补丁/限制核查和跨引擎对账安排", "发行方/实施方"),
        ("共同", "Kafka", v["Apache Kafka"], "生产3节点KRaft；开发单实例RF=1", "Controller/Broker配置、日志目录和认证；Kafka不依赖PG元库", "实施方"),
        ("共同", "PostgreSQL", v["PostgreSQL"], "生产util-01；开发util-00", "7个独立库/角色：Ambari、HMS、Ranger、KMS、DS、OM、SeaTunnel Web；连接与备份预算", "客户IT/实施方"),
        ("共同", "调度与集成", v["Apache DolphinScheduler"] + " / " + v["Apache SeaTunnel（Zeta）"], "DS编排；Zeta执行；YARN分配计算资源", "发行版配套Web构建、驱动/连接器、作业提交端及checkpoint目录", "发行方/实施方"),
        ("共同", "SQL及安全入口", v["Apache Kyuubi"] + " / " + v["Apache Knox"] + " / Ranger " + v["Apache Ranger / KMS"], "网关和各引擎匹配的认证/授权", "身份、插件及service definition配套、审计落点；不承诺所有组件自动由Ranger覆盖", "客户安全/实施方"),
        ("共同", "OpenMetadata Server", "2.0.1", "生产util-02；开发util-01", "Server介质、PG元库、搜索后端、认证和独立资源配额", "实施方"),
        ("共同", "治理检索后端", v["Elasticsearch"] + " 或 " + v["OpenSearch"], "Elasticsearch / OpenSearch二选一", "选型与许可审批、OM兼容性、索引容量及堆内存；不是默认业务全文检索资源", "客户安全/实施方"),
        ("共同", "OM外部采集", "Ingestion 2.0.1.0（对应Server 2.0.1）", "CLI由timer或批准的DS任务执行", "独立Python环境、连接器wheel依赖、只读身份和日志；原串行CLI预算不得用于完整Airflow", "实施方"),
        ("按需", "OM页面内编排", "官方Ingestion镜像2.0.1候选", "仅在页面内创建/调度采集被选用后实施", "配套Airflow、独立PG库、执行资源、持久目录/密钥和双向网络；重新核定同机预算", "客户/实施方"),
        ("按需", "容器运行时与镜像", "版本由客户IT批准", "仅在选定容器路线的Linux VM/主机", "批准Docker或Podman、依赖RPM、linux/amd64镜像摘要与离线演练；不在Hyper-V宿主装Docker Desktop", "客户IT/安全"),
        ("共同", "APISIX", v["Apache APISIX"], "standalone文件配置；容器方式另定", "可运行离线包/OpenResty/Lua依赖或批准镜像；standalone不默认增加etcd", "实施方"),
        ("按接入范围", "PLC4X与数据API", v["PLC4X 采集程序"] + "；应用版本另登记", "协议采集程序、媒体及数据API后端", "应用发布包、点位/接口、版本摘要、配置、缓存目录及运行资源；协议库不等于应用", "应用提供方"),
        ("按接入范围", "Flink CDC等连接器", "精确版本/构建待固定", "CDC/Kafka/Iceberg/JDBC/云存储等", "源版本、驱动和许可证、离线制品、部署节点、更新/删除/重放验证记录", "发行方/实施方"),
        ("按用途", "Python运行环境", "按PySpark与Ingestion分别锁定", "实际客户端及执行节点", "解释器小版本、wheelhouse、native依赖及分发方式；不覆盖系统Python", "实施方"),
        ("共同", "监控与告警", v["Prometheus"] + " / Grafana " + v["Grafana"], "另含Alertmanager和所选Exporter", "组件/规则、存储留存、指标访问、通知与外部探测；按配置表锁定其余版本", "客户运维/实施方"),
        ("按应用范围", "WinBI / Power BI", "产品版本及部署方式待确认", "消费端或新增应用服务器，须单独确认", "产品许可、驱动、元库、身份、刷新方式及资源；云服务与本地报表服务的网络条件分开核对", "客户业务/应用方"),
        ("共同", "备份、身份与通知服务", "接口及资源由客户登记", "平台外部依赖", "异机存储与恢复目标、KDC/IdP/CA、SMTP/Webhook的地址、容量、审批和维护人", "客户IT/安全"),
    ]
    ws = book.sheet("08-软件依赖", "安装所需软件及外部依赖核对", "本页核对资源、介质和支持条件，不代替组件功能验收。按需项目是否纳入本期由客户确认；不因存在下载地址或镜像名称即认定物料齐备。", [11, 13, 25, 34, 34, 49, 16, 32, 12, 13, 12, 17])
    rows = [["DEP-%02d" % i, env, title, version, scope, requirement, provider, None, "待核对", None, None, None] for i, (env, title, version, scope, requirement, provider) in enumerate(items, 1)]
    book.table(ws, 5, ["编号", "适用条件", "服务/物料", "当前版本/路线", "部署或使用范围", "应提供/确认的内容", "提供方", "实际版本/资源/审批记录", "结论", "责任人", "确认日期", "问题/附件编号"], rows, inputs=range(8, 13), choices={9: "CheckResult"}, dates=(11,), summary_status=9, min_height=80)
    book.note(ws, ws.max_row + 2, "完整物料包含来源、构建、摘要、签名/许可证、依赖、配置和试装记录。支持期限应以实际供应商说明为准，不把第三方版本网站的日期作为合同承诺。")


def build_issues(book):
    ws = book.sheet("09-问题跟踪", "差异及整改跟踪", "仅登记实际发现的差异或需决策事项。编号预留不代表已发现问题；填写事项后再评估是否阻断下一阶段。关闭必须有复核记录。", [11, 16, 10, 28, 40, 20, 36, 15, 13, 17, 33, 13, 16])
    rows = [["ISS-%02d" % i] + [None] * 12 for i in range(1, 21)]
    book.table(ws, 5, ["问题编号", "来源条目/卷号", "环境", "对象/位置", "差异或待决事项", "对下一阶段影响", "处理措施/批准限制", "责任人", "计划完成日期", "状态", "复核记录/附件编号", "关闭日期", "复核人"], rows, inputs=range(2, 14), choices={6: "IssueImpact", 10: "IssueState"}, dates=(9, 12), min_height=76)
    ws.conditional_formatting.add("I6:I25", FormulaRule(formula=['AND($E6<>"",ISNUMBER($I6),$I6<TODAY(),$J6<>"已关闭")'], fill=PatternFill("solid", fgColor=RED)))
    book.note(ws, 27, "“经批准保留”不等于已关闭。应记录批准人、限制范围和后续期限；下一阶段能否开展由双方在签署页确认。请勿在问题描述中粘贴凭据。")


def build_deliverables(book):
    ws = book.sheet("10-交付目录", "交付资料与接收登记", "先约定交付内容和责任，再记录实际文件及接收。附件建议按交付编号归档；只有资料接收人完成核对后才选择“已接收”。", [11, 28, 51, 17, 17, 23, 27, 31, 13, 13, 13, 15])
    rows = [[code, title, minimum, owner, stage, checks, None, None, None, None, "待提交", None] for code, title, minimum, owner, stage, checks in DELIVERABLES]
    book.table(ws, 5, ["交付编号", "资料名称", "最低交付内容", "提交方", "提交节点", "关联检查", "实际文件编号/版本", "受控存放位置/附件", "计划日期", "实际接收日期", "接收状态", "接收人/备注"], rows, inputs=range(7, 13), choices={11: "DeliveryState"}, dates=(9, 10), min_height=82)
    book.note(ws, ws.max_row + 2, "本表只记录资料位置及交接情况。密码、Token、keytab、私钥和加密密钥不作为普通Excel附件，应使用客户批准的独立渠道移交。")


def build_signature(book):
    ws = book.sheet("11-确认签署", "资源核对与交付确认单", "确认仅覆盖下述环境、对象和阶段；不构成业务数据正确性、性能、HA或生产投产验收。保留事项必须列明影响和批准限制。", [14, 17, 18, 18, 18, 18, 18, 18, 17, 17, 17, 17])
    fields = [
        (5, "本次环境", Formula("='00-使用说明'!C6"), "本次阶段", Formula('=IF(\'00-使用说明\'!I6="","待填写",\'00-使用说明\'!I6)')),
        (6, "交接对象/批次", None, "现场核对日期", None),
        (7, "下一阶段及范围", None, "计划开始日期", None),
    ]
    for row, label1, value1, label2, value2 in fields:
        book.merge(ws, row, 1, 2, label1, fill=PALE, bold=True)
        book.merge(ws, row, 3, 6, value1, input_cell=row != 5)
        book.merge(ws, row, 7, 8, label2, fill=PALE, bold=True)
        book.merge(ws, row, 9, 12, value2, input_cell=row != 5)
        ws.row_dimensions[row].height = 31
    book.section(ws, 9, "核对结果与交付范围")
    areas = [
        (10, "已核对的资源及附件版本", 64),
        (12, "不在本次范围或未执行的检查", 60),
        (14, "未结事项、影响及限制（列ISS编号）", 76),
        (16, "整改责任人、期限及复核安排", 64),
    ]
    for row, label, height in areas:
        book.merge(ws, row, 1, 12, label, fill=PALE, bold=True)
        book.merge(ws, row + 1, 1, 12, input_cell=True)
        ws.row_dimensions[row].height = 24
        ws.row_dimensions[row + 1].height = height
    book.merge(ws, 19, 1, 3, "本次交接结论", fill=PALE, bold=True)
    book.merge(ws, 19, 4, 12, "待确认", input_cell=True, choice="HandoverResult")
    ws.row_dimensions[19].height = 35
    book.note(ws, 20, "签署条件：范围已明确；实配与记录可追溯；阻断事项已处理或明确暂缓；资料接收、未结事项与下一阶段限制均经双方确认。进度统计不自动决定交接结论。", height=42)
    book.section(ws, 22, "双方确认")
    signers = ["客户基础设施负责人", "客户网络/安全负责人", "客户项目/业务负责人", "实施负责人", "资料接收人"]
    for row, signer in enumerate(signers, 24):
        book.merge(ws, row, 1, 3, signer, fill=PALE)
        book.merge(ws, row, 4, 6, input_cell=True)
        book.merge(ws, row, 7, 9, input_cell=True)
        book.merge(ws, row, 10, 12, input_cell=True)
        ws.row_dimensions[row].height = 40
    for span, title in [((1, 3), "角色"), ((4, 6), "姓名/部门"), ((7, 9), "签字/电子确认编号"), ((10, 12), "确认日期")]:
        book.merge(ws, 23, *span, title, fill=NAVY, font_color=WHITE, bold=True)
    ws.row_dimensions[23].height = 26
    book.note(ws, 30, "签认后另存“项目-环境-资源核对-日期-版本”的归档副本。需要调整规划或交接结论时，保留原版并关联变更及重新确认记录。", height=34)
    ws.page_setup.fitToHeight = 1


def finish_cover(book, ws, source_hash):
    descriptions = [
        ("01-客户核对", "会议逐项核对范围、要求、提供方及答复"),
        ("02-生产资源", "17台生产主机计划与实配"),
        ("03-开发资源", "宿主与8台VM，自动复算额度与余量"),
        ("04-网络地址", "逐台地址、域名、VIP及基础服务接口"),
        ("05-存储挂载", "卷、设备、UUID、VHDX、挂载与权限"),
        ("06-现场检查", "逐台检查矩阵及只读方法"),
        ("07-容量性能", "业务规模、客户目标及批准的试验记录"),
        ("08-软件依赖", "安装物料、许可、支持及条件性依赖"),
        ("09-问题跟踪", "差异、影响、责任、期限及复核"),
        ("10-交付目录", "资料内容、文件版本及接收登记"),
        ("11-确认签署", "范围、保留事项和双方签认"),
    ]
    for row, (name, detail) in enumerate(descriptions, 19):
        c = book.merge(ws, row, 1, 3, name, font_color=TEAL, bold=True)
        c.hyperlink = Hyperlink(ref=c.coordinate, location="'%s'!A1" % name, display=name)
        book.merge(ws, row, 4, 12, detail)
        ws.row_dimensions[row].height = 24
    book.section(ws, 31, "填写进度（自动汇总，不代表资源通过验收）")
    for span, title in [((1, 3), "核对范围"), ((4, 5), "条目数"), ((6, 7), "待核对"), ((8, 9), "符合"), ((10, 12), "有差异 / 不适用")]:
        book.merge(ws, 32, *span, title, fill=NAVY, font_color=WHITE, bold=True)
    ws.row_dimensions[32].height = 26
    for row, (sheet, table, column, count) in enumerate(book.status_ranges, 33):
        book.merge(ws, row, 1, 3, sheet)
        book.merge(ws, row, 4, 5, count, fill=CALC)
        ref = table + "[" + column + "]"
        book.merge(ws, row, 6, 7, Formula('=COUNTIF(%s,"待核对")' % ref), fill=CALC)
        book.merge(ws, row, 8, 9, Formula('=COUNTIF(%s,"符合")' % ref), fill=CALC)
        book.merge(ws, row, 10, 12, Formula('=COUNTIF(%s,"有差异")&" / "&COUNTIF(%s,"不适用")' % (ref, ref)), fill=CALC)
        ws.row_dimensions[row].height = 25
    row = 33 + len(book.status_ranges)
    book.merge(ws, row, 1, 3, "问题/交付资料")
    book.merge(ws, row, 4, 7, Formula('="已登记问题 "&COUNTIF(\'09-问题跟踪\'!E6:E25,"?*")&" 项"'), fill=CALC)
    book.merge(ws, row, 8, 12, Formula('="已接收资料 "&COUNTIF(\'10-交付目录\'!K6:K22,"已接收")&" / 17 项"'), fill=CALC)
    ws.row_dimensions[row].height = 27
    book.note(ws, row + 2, "基线：当前配置清单的17台生产页、8台开发页及组件版本页；生产CPU 496物理核/内存3264GB标称，开发VM 96 vCPU/1120GiB。Linux为Oracle Linux 9.6，Windows VM条目为Windows Server 2025。", height=42)
    book.note(ws, row + 3, "资料版本以本工作簿编制时的配置清单为依据；规划值需客户复核，实际配置/地址/内核/许可及业务指标以双方签认记录为准。源文件SHA256：" + source_hash, height=42)
    ws.freeze_panes = "C6"
    ws.print_title_rows = "1:3"
    ws.page_setup.fitToHeight = 1


def build(output):
    if output.exists():
        raise FileExistsError("目标已存在，请另指定文件名，避免覆盖现场记录：" + str(output))
    prod, versions, windows, source_hash = read_baseline()
    book = DeliveryBook()
    cover = build_cover(book)
    build_checklist(book)
    build_production(book, prod)
    build_development(book, windows)
    build_network(book, prod)
    build_storage(book, prod)
    build_field(book, prod)
    build_capacity(book)
    build_dependencies(book, versions, windows)
    build_issues(book)
    build_deliverables(book)
    build_signature(book)
    finish_cover(book, cover, source_hash)
    book.finish(source_hash)
    output.parent.mkdir(parents=True, exist_ok=True)
    book.wb.save(output)
    assert digest(SOURCE) == source_hash
    print(json.dumps({
        "output": str(output), "visible_sheets": len(book.wb.worksheets) - 1,
        "customer_checks": len(CHECKS), "storage_rows": len(storage_rows(prod)),
        "site_objects": len(prod) + len(DEV_VMS) + 1,
        "capacity_inputs": len(CAPACITY_INPUTS), "resource_tests": len(RESOURCE_TESTS),
        "deliverables": len(DELIVERABLES), "input_cells": len(book.inputs),
        "windows_baseline": windows, "source_sha256": source_hash,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=TARGET, help="新工作簿的输出路径；已存在则停止")
    args = parser.parse_args()
    build(args.output.resolve())