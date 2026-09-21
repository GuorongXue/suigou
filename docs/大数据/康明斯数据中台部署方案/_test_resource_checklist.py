"""校验交付模板的基线、填写区、公式缓存和Excel结构；不改动任何文件。"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries

from _dev_resources import DEV_VMS
from _resource_checklist_data import CHECKS, CAPACITY_INPUTS, RESOURCE_TESTS, DELIVERABLES


HERE = Path(__file__).resolve().parent
SOURCE = HERE / "康明斯数据中台-配置清单.xlsx"
TARGET = HERE / "康明斯数据中台-资源核对与交付清单.xlsx"
SHEETS = [
    "00-使用说明", "01-客户核对", "02-生产资源", "03-开发资源",
    "04-网络地址", "05-存储挂载", "06-现场检查", "07-容量性能",
    "08-软件依赖", "09-问题跟踪", "10-交付目录", "11-确认签署", "_选项",
]


def verify(path, require_cached=False):
    checks = 0

    def require(condition, message):
        nonlocal checks
        assert condition, message
        checks += 1

    with ZipFile(path) as archive:
        require(archive.testzip() is None, "工作簿ZIP校验失败")
        for name in archive.namelist():
            if name.endswith((".xml", ".rels")):
                ET.fromstring(archive.read(name))
            require(not name.startswith("xl/externalLinks/"), "不得含外部工作簿链接")
            require("vbaProject" not in name, "不得含宏")
    wb = load_workbook(path, data_only=False)
    cached = load_workbook(path, data_only=True)
    source = load_workbook(SOURCE, read_only=True, data_only=True)
    try:
        require(wb.sheetnames == SHEETS, "工作表目录不一致")
        require(wb["_选项"].sheet_state == "hidden", "选项表应隐藏")
        meta = {wb["_选项"].cell(r, 13).value: wb["_选项"].cell(r, 14).value for r in range(1, 15)}
        source_hash = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        require(meta["source_sha256"] == source_hash, "源配置已变化或模板基线不一致")
        require(meta["production_hosts"] == 17 and meta["development_vms"] == 8, "环境数量错误")
        recorded_inputs = []
        for row in wb["_选项"].iter_rows(min_row=41, max_col=3, values_only=True):
            sheet, address, expected = row
            if not sheet:
                continue
            actual = wb[sheet][address].value
            require(actual == expected or (actual in (None, "") and expected in (None, "")), "模板填写区被填入现场结论：%s!%s" % (sheet, address))
            color = wb[sheet][address].fill.fgColor
            require(color.type == "rgb" and str(color.rgb)[-6:] == "FFF4D6", "填写区底色不一致")
            recorded_inputs.append((sheet, address))
        require(len(recorded_inputs) == len(set(recorded_inputs)), "填写区重复登记")
        require(len(recorded_inputs) > 2000, "填写区登记不完整")

        tables = []
        for row in wb["_选项"].iter_rows(min_row=41, min_col=13, max_col=13, values_only=True):
            if row[0]:
                tables.append(json.loads(row[0]))
        all_ids = []
        for spec in tables:
            ws = wb[spec["sheet"]]
            require(spec["name"] in ws.tables, "缺少筛选表")
            table = ws.tables[spec["name"]]
            min_col, min_row, max_col, max_row = range_boundaries(table.ref)
            require((min_col, min_row, max_col, max_row) == (1, spec["start"], spec["columns"], spec["end"]), "筛选范围有误")
            headers = [ws.cell(min_row, c).value for c in range(1, max_col + 1)]
            require(all(isinstance(h, str) and h for h in headers), "表头必须非空")
            require(len(set(headers)) == len(headers), "表头不得重复")
            ids = [ws.cell(r, 1).value for r in range(min_row + 1, max_row + 1)]
            require(all(isinstance(x, str) and x for x in ids), "缺少条目编号")
            all_ids.extend(ids)
        require(len(all_ids) == len(set(all_ids)), "条目编号重复")

        for ws in wb.worksheets[:-1]:
            require(ws.sheet_view.showGridLines is False, "未关闭网格线")
            require(bool(ws.freeze_panes), "缺少冻结窗格")
            require(bool(ws.print_area), "缺少打印范围")
            # Excel省略fitToWidth=1这一OOXML默认值，仍须启用按页宽缩放。
            require(ws.page_setup.fitToWidth in (None, 1) and ws.sheet_properties.pageSetUpPr.fitToPage is True, "打印不得横向拆页")
            require(bool(ws.print_title_rows), "缺少重复打印表头")
            for row in ws.iter_rows():
                for cell in row:
                    if cell.data_type == "f":
                        require("#REF!" not in cell.value, "公式有坏引用")
                        value = cached[ws.title][cell.coordinate]
                        require(value.data_type != "e", "Excel计算错误")

        check_ws = wb["01-客户核对"]
        require([check_ws.cell(r, 1).value for r in range(6, 6 + len(CHECKS))] == [c[0] for c in CHECKS], "客户条目缺失")
        deliverable_ids = {d[0] for d in DELIVERABLES}
        for c in CHECKS:
            require(c[7] in deliverable_ids, "交付编号不存在")

        prod_source = {row[0]: row for row in source["存算分离-物理配置清单"].iter_rows(values_only=True) if isinstance(row[0], str) and row[0].startswith("datalake-prod-")}
        prod_ws = wb["02-生产资源"]
        require(len(prod_source) == 17, "源生产节点数变化")
        for r in range(6, 23):
            name = prod_ws.cell(r, 2).value
            require(name in prod_source, "生产主机未在源文件中")
            row = prod_source[name]
            require(prod_ws.cell(r, 8).value == row[5] and prod_ws.cell(r, 9).value == row[6], "生产磁盘规格与源文件不符")
            require(prod_ws.cell(r, 5).value is None and prod_ws.cell(r, 7).value is None, "生产实测值不得预填")
        require(sum(prod_ws.cell(r, 4).value for r in range(6, 23)) == 496, "生产CPU合计错误")
        require(sum(prod_ws.cell(r, 6).value for r in range(6, 23)) == 3264, "生产内存合计错误")

        dev_ws = wb["03-开发资源"]
        for r, vm in enumerate(DEV_VMS, 6):
            require(dev_ws.cell(r, 2).value == vm.name, "开发命名不一致")
            require(tuple(dev_ws.cell(r, c).value for c in range(4, 9)) == (vm.vcpu, vm.memory_gib, vm.system_ssd_gb, vm.data_ssd_gb, vm.data_hdd_gb), "开发资源与单源不一致")
            require(all(dev_ws.cell(r, c).value is None for c in range(9, 14)), "开发实测值不得预填")
        require("Windows Server 2025" in dev_ws["C13"].value, "未引用实际Excel中的Windows版本")
        require(dev_ws["F13"].value == 512 and dev_ws["G13"].value == 0, "Windows磁盘重复计算")

        vol_ws = wb["05-存储挂载"]
        vol_table = list(vol_ws.tables.values())[0]
        _, first, _, last = range_boundaries(vol_table.ref)
        require(last - first == 91, "卷映射数量错误")
        prod_volumes = [r for r in range(first + 1, last + 1) if vol_ws.cell(r, 2).value == "生产"]
        require(len(prod_volumes) == 70, "生产卷明细数错误")
        non_system = [r for r in prod_volumes if not str(vol_ws.cell(r, 5).value).startswith("系统盘")]
        require(sum(vol_ws.cell(r, 6).value for r in non_system) == 150000, "生产RAID后非系统容量错误")
        worker_data = [r for r in non_system if "-worker-" in vol_ws.cell(r, 3).value]
        require(len(worker_data) == 24 and sum(vol_ws.cell(r, 6).value for r in worker_data) == 96000, "生产Worker磁盘错误")
        require(not any("NVMe" in vol_ws.cell(r, 5).value for r in worker_data), "Worker错误混入BE NVMe")

        site = wb["06-现场检查"]
        require(len([site.cell(r, 1).value for r in range(6, 32) if site.cell(r, 1).value]) == 26, "逐台检查未覆盖宿主和全部主机")
        net = wb["04-网络地址"]
        require(all(net.cell(r, c).value is None for r in range(6, 33) for c in (4, 5, 6, 7, 8, 9)), "实际地址/域名不得预填")
        require(net["C32"].value == "网关VIP（由客户审批）", "生产VIP记录缺失")

        text = "\n".join(str(cell.value) for ws in wb.worksheets[:-1] for row in ws.iter_rows() for cell in row if cell.value is not None and cell.data_type != "f")
        for obsolete in ("ccec-master", "Rocky Linux 9.8", "6台开发", "7台VM", "17台BE", "无超配", "一键搞定"):
            require(obsolete not in text, "包含过期或不合适表述：" + obsolete)
        for expected in ("Oracle Linux 9.6", "Windows Server 2025", "CLI", "Airflow", "原生存算分离", "凭据", "RPO/RTO"):
            require(expected in text, "关键边界缺失：" + expected)
        require(len(CHECKS) == 61 and len(CAPACITY_INPUTS) == 21 and len(RESOURCE_TESTS) == 8 and len(DELIVERABLES) == 17, "条目计数变化，请核对交付说明")

        if require_cached:
            planned = [96, 1120, 4312, 6000, 1138, 1200, 416, 96 / 56, 1138 / 5600, 1200 / 7200]
            for row, expected in enumerate(planned, 31):
                value = cached["03-开发资源"].cell(row, 4).value
                require(isinstance(value, (float, int)) and abs(value - expected) < 1e-7, "公式缓存错误：D" + str(row))
                require(cached["03-开发资源"].cell(row, 9).value in (None, ""), "空白实测不得计算为0或通过")
            require(cached["02-生产资源"]["D23"].value == 496, "生产核数公式缓存不正确")
            for row in range(33, 41):
                require(cached["00-使用说明"].cell(row, 8).value == 0, "默认通过计数不为0")
                require(cached["00-使用说明"].cell(row, 6).value == cached["00-使用说明"].cell(row, 4).value, "待核对数量不正确")

        print(json.dumps({"result": "PASS", "checks": checks, "input_cells": len(recorded_inputs), "tables": len(tables), "unique_item_ids": len(all_ids), "cached_formulas_checked": require_cached, "source_sha256": source_hash}, ensure_ascii=False, indent=2))
    finally:
        source.close()
        cached.close()
        wb.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path, nargs="?", default=TARGET)
    parser.add_argument("--require-cached", action="store_true")
    arguments = parser.parse_args()
    verify(arguments.workbook.resolve(), arguments.require_cached)