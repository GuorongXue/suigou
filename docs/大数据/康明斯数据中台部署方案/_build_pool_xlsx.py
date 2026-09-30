"""向现有配置清单 xlsx 追加“资源池版-配置清单”sheet；其余 sheet（含手工修改）不动。"""
import pathlib
import sys

from _pool_resources import (
    POOL_DATE, POOL_FREE_GB, POOL_FREE_MEMORY_GIB, POOL_FREE_VCPU,
    POOL_HDFS_LOGICAL_TB, POOL_MEMORY_GIB, POOL_STORAGE_GB, POOL_TOTAL_GB,
    POOL_TOTAL_MEMORY_GIB, POOL_TOTAL_VCPU, POOL_VCPU, POOL_VMS,
)
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

sys.stdout.reconfigure(encoding="utf-8")
HERE = pathlib.Path(__file__).parent
TARGET = HERE / "康明斯数据中台-配置清单.xlsx"
SHEET = "资源池版-配置清单"

HEADER_FILL = PatternFill("solid", fgColor="27435F")
TOTAL_FILL = PatternFill("solid", fgColor="EFEFEF")
THIN = Side(style="thin", color="B7C1CA")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

COLUMNS = ["主机名", "角色", "vCPU", "内存", "系统盘", "数据盘", "主要服务", "备注"]
WIDTHS = [24, 20, 8, 10, 10, 26, 56, 26]

wb = load_workbook(TARGET)
before = set(wb.sheetnames)
if SHEET in wb.sheetnames:
    wb.remove(wb[SHEET])
ws = wb.create_sheet(SHEET)

ws.append([f"重庆康明斯数据中台 · {SHEET}（超融合资源池 {POOL_VCPU} vCPU / {POOL_MEMORY_GIB}GiB / {POOL_STORAGE_GB / 1000:g}TB · 口径日期 {POOL_DATE}）"])
ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(COLUMNS))
ws.cell(1, 1).font = Font(bold=True, size=13)
ws.append(COLUMNS)
for c in range(1, len(COLUMNS) + 1):
    cell = ws.cell(2, c)
    cell.fill = HEADER_FILL
    cell.font = Font(bold=True, color="FFFFFF")
    cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.column_dimensions[get_column_letter(c)].width = WIDTHS[c - 1]
ws.freeze_panes = "A3"


def add_row(row, fill=None):
    ws.append(row)
    for c in range(1, len(COLUMNS) + 1):
        cell = ws.cell(ws.max_row, c)
        cell.border = BORDER
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        if fill is not None:
            cell.fill = fill


for vm in POOL_VMS:
    add_row([vm.name, f"{vm.label}（{vm.group}）", vm.vcpu, f"{vm.memory_gib}GiB",
             f"{vm.system_gb}GB", vm.data_disk_label, vm.services, vm.note])
add_row(["合计", "16 台（管理×3 / 平台×2 / 网关×2 / 存算×3 / Doris×3 / 消息×3）",
         POOL_TOTAL_VCPU, f"{POOL_TOTAL_MEMORY_GIB}GiB", f"{sum(vm.system_gb for vm in POOL_VMS)}GB",
         f"数据盘 {sum(vm.data_gb for vm in POOL_VMS)}GB", f"存储合计 {POOL_TOTAL_GB}GB（系统盘+数据盘）",
         f"池内余量 vCPU {POOL_FREE_VCPU} / 内存 {POOL_FREE_MEMORY_GIB}GiB / 存储 {POOL_FREE_GB}GB"], fill=TOTAL_FILL)

ws.append([])
for line in (
    "· 本 sheet 为按超融合资源池申请资源的口径；磁盘用十进制 GB/TB、内存用 GiB；vCPU 配比与超分策略由资源池管理方核定。全部 VM 系统盘 150GB。",
    "· 与 17 台存算分离版差异：Worker 4→3、Kafka 缩为小规格 VM；Doris BE 保持独立主机（×3）；组件集不变。",
    f"· HDFS 3×DataNode、副本 2、60% 水位理论逻辑约 {POOL_HDFS_LOGICAL_TB:.2f}TB（未扣文件系统/目录预留）；若池存储层无冗余保护或扩容，应改副本 3 重新核算。",
    "· 超融合同池不等于物理故障隔离；VM 反亲和/宿主分布、存储冗余级别需资源池管理方确认。池内余量用于快照/模板/运行开销，不再分配业务 VM。",
):
    ws.append([line])
    ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=len(COLUMNS))
    ws.cell(ws.max_row, 1).font = Font(size=9, color="555555")

assert set(wb.sheetnames) - before <= {SHEET} and before <= set(wb.sheetnames), "other sheets must stay"
wb.save(TARGET)
print(f"sheet '{SHEET}' written: {len(POOL_VMS)} VMs, {POOL_TOTAL_VCPU}/{POOL_VCPU} vCPU, "
      f"{POOL_TOTAL_MEMORY_GIB}/{POOL_MEMORY_GIB}GiB, {POOL_TOTAL_GB}/{POOL_STORAGE_GB}GB; sheets={wb.sheetnames}")
