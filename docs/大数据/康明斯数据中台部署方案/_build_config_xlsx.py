"""生成配置清单 Excel：存算分离物理清单 / 组件版本与EOL / 开发环境物理清单。"""
import pathlib
import sys

from _dev_resources import (
    DEV_VMS, HDD_POOL_GB, HDD_UNALLOCATED_GB, HDFS_LOGICAL_TB,
    HOST_CORES, HOST_MEMORY_GIB, HOST_OS_SSD_GB, HOST_THREADS, RESOURCE_DATE,
    SSD_POOL_GB, SSD_UNALLOCATED_GB, TOTAL_MEMORY_GIB, TOTAL_VCPU,
    UNASSIGNED_MEMORY_GIB, VM_DATA_SSD_GB, VM_HDD_GB, VM_SSD_GB, VM_SYSTEM_SSD_GB,
)
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

sys.stdout.reconfigure(encoding="utf-8")
HERE = pathlib.Path(__file__).parent
TARGET = HERE / "康明斯数据中台-配置清单.xlsx"
CHECK_DATE = "2026-09-14"

HEADER_FILL = PatternFill("solid", fgColor="27435F")
GROUP_FILL = PatternFill("solid", fgColor="E8EEF4")
WARN_FILL = PatternFill("solid", fgColor="FDEBD0")
TOTAL_FILL = PatternFill("solid", fgColor="EFEFEF")
THIN = Side(style="thin", color="B7C1CA")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def sheet_init(wb, title, columns, widths, note_lines):
    ws = wb.create_sheet(title)
    ws.append([f"重庆康明斯数据中台 · {title}（核对日期 {CHECK_DATE}）"])
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(columns))
    ws.cell(1, 1).font = Font(bold=True, size=13)
    ws.append(columns)
    for c in range(1, len(columns) + 1):
        cell = ws.cell(2, c)
        cell.fill = HEADER_FILL
        cell.font = Font(bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(c)].width = widths[c - 1]
    ws.freeze_panes = "A3"
    ws._note_lines = note_lines
    return ws


def add_rows(ws, rows, fill=None):
    for row in rows:
        ws.append(row)
        for c in range(1, ws.max_column + 1):
            cell = ws.cell(ws.max_row, c)
            cell.border = BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            if fill is not None:
                cell.fill = fill


def add_group(ws, label):
    ws.append([label])
    ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=ws.max_column)
    cell = ws.cell(ws.max_row, 1)
    cell.fill = GROUP_FILL
    cell.font = Font(bold=True)


def finish(ws):
    ws.append([])
    for line in ws._note_lines:
        ws.append([line])
        ws.merge_cells(start_row=ws.max_row, start_column=1, end_row=ws.max_row, end_column=ws.max_column)
        ws.cell(ws.max_row, 1).font = Font(size=9, color="555555")


wb = Workbook()
wb.remove(wb.active)

# ---------- Sheet 1：存算分离架构 · 物理配置清单（17 台） ----------
ws1 = sheet_init(
    wb, "存算分离-物理配置清单",
    ["主机名", "角色", "机柜", "CPU", "内存", "系统盘", "数据盘", "业务网络", "备注"],
    [16, 22, 8, 16, 20, 20, 34, 18, 30],
    ["· 全部主机另配 1GbE 独立带外接口；服务器需满足企业级掉电保护与耐写量要求。",
     "· 与 14 台混部基线的差异：Doris BE 独立为 3 台专用主机，Worker 不再配置 NVMe；主机地址由甲方统一分配。",
     "· 网络设备：SW-DATA-01/02（48 口 25GbE、100G 上联、堆叠 LACP）×2，SW-MGMT-01（48 口 1GbE 带外）×1，边界防火墙主备 ×2。"])

separated_hosts = (
    [(f"datalake-prod-master-0{i}", "管理节点（主控/仲裁/Doris FE）", rack, "2×16 核，共 32C", "256GB DDR5",
      "2×512GB SSD RAID1", "2×2TB NVMe，RAID1", "双 25GbE LACP",
      "NN/RM 主备、ZK/JN/FE 元数据") for i, rack in ((1, "Rack-A"), (2, "Rack-B"), (3, "Rack-B"))]
    + [(f"datalake-prod-util-0{i}", "平台服务（管理/调度/治理/监控）", rack, "2×16 核，共 32C", "128GB DDR5",
        "2×512GB SSD RAID1", "2×2TB NVMe，独立盘", "双 25GbE LACP",
        "util-01 含 PG 单实例；util-02 含 DolphinScheduler 控制/治理") for i, rack in ((1, "Rack-A"), (2, "Rack-B"))]
    + [(f"datalake-prod-gw-0{i}", "接入网关（SQL/API/采集入口）", rack, "2×16 核，共 32C", "128GB DDR5",
        "2×512GB SSD RAID1", "2×1TB SSD，独立盘", "双 25GbE LACP",
        "keepalived 仅管理入口 VIP") for i, rack in ((1, "Rack-A"), (2, "Rack-B"))]
    + [(f"datalake-prod-worker-0{i}", "数据计算（HDFS/YARN/DS/Zeta）", rack, "2×16 核，共 32C", "256GB DDR5",
        "2×512GB SSD RAID1", "6×4TB SATA HDD JBOD", "双 25GbE LACP",
        "不部署 Doris BE") for i, rack in ((1, "Rack-A"), (2, "Rack-A"), (3, "Rack-B"), (4, "Rack-B"))]
    + [(f"datalake-prod-doris-0{i}", "Doris BE 独立集群", rack, "2×16 核，共 32C", "256GB DDR5",
        "2×512GB SSD RAID1", "2×2TB NVMe（查询缓存/临时数据）", "双 25GbE LACP",
        "湖仓数据存 HDFS，BE 侧重计算与缓存") for i, rack in ((1, "Rack-A"), (2, "Rack-B"), (3, "Rack-A"))]
    + [(f"datalake-prod-kafka-0{i}", "消息队列（KRaft）", rack, "2×8 核，共 16C", "64GB DDR5",
        "2×512GB SSD RAID1", "4×2TB SATA SSD，独立盘", "双 25GbE LACP",
        "Controller 与 Broker 分进程、分盘") for i, rack in ((1, "Rack-A"), (2, "Rack-B"), (3, "Rack-A"))]
)
assert len(separated_hosts) == 17
add_rows(ws1, separated_hosts)
add_rows(ws1, [("合计", "17 台（Master×3 / Utility×2 / Gateway×2 / Worker×4 / Doris×3 / Kafka×3）",
                "A:9 B:8", "496 物理核", "3,264GB", "34×512GB SSD", "数据盘原始 156TB", "—",
                "十进制 GB/TB；逻辑容量按副本与水位另算")], fill=TOTAL_FILL)
finish(ws1)

# ---------- Sheet 2：组件版本清单（含 EOL 核实） ----------
ws2 = sheet_init(
    wb, "组件版本清单",
    ["组件", "规划版本", "部署方式", "部署位置（存算分离口径）", "EOL / 支持状态（核对 2026-09-14）", "依据"],
    [24, 22, 14, 34, 46, 26],
    ["· 栈内组件补丁跟随 HiDataPlus 发行版；“无正式 EOL 政策”指该 Apache/社区项目不发布固定支持终止日期，按社区活跃分支滚动维护。",
     "· EOL 数据来源：endoflife.date（2026-09-14 查询）、prometheus.io 发布周期页、hdp.link、rockylinux 官方发布页。",
     "· 精确补丁版本、构建号与校验和在安装前的软件包清单中固定，禁止使用 SNAPSHOT/最新版作为生产标识。"])

add_group(ws2, "Ambari 栈内组件（HiDataPlus HDP 3.4.2 · JDK 21）")
add_rows(ws2, [
    ("HiDataPlus 发行版栈", "3.4.2", "栈内", "全部 17 台", "发行版滚动维护；环境要求只支持 JDK 21", "hdp.link 官网"),
    ("Apache Ambari", "3.0.0", "栈内", "util-01（Server）+ 全部主机 Agent", "随发行版维护；上游无固定 EOL", "发行版配套"),
    ("Apache Hadoop", "3.4.3", "栈内", "HDFS/YARN：Master×3、Worker×4", "3.4 分支社区活跃（最新 3.4.3），无已宣布 EOL", "endoflife.date"),
    ("Apache ZooKeeper", "3.9.4", "栈内", "master-01～03", "3.9 分支支持中（最新 3.9.5）", "endoflife.date"),
    ("Apache Hive", "4.1.1", "栈内", "gw-01/02（HMS、HS2）", "无正式 EOL 政策；4.x 为当前主线", "Apache 社区"),
    ("Apache Tez", "0.10.5", "栈内", "YARN 容器（Hive SQL 引擎）", "无正式 EOL 政策，随 Hive 服务包", "Apache 社区"),
    ("Apache Spark", "4.0.2", "栈内", "YARN 容器", "上游 4.0 分支 2026-11-23 结束维护；后续补丁依赖发行版", "endoflife.date"),
    ("Apache Flink", "1.20.3", "栈内", "YARN 容器", "1.20 为 1.x LTS，支持中（最新 1.20.5）", "endoflife.date"),
    ("Apache Iceberg", "1.10.1", "栈内", "Spark/Flink runtime、HDFS 表目录", "无正式 EOL 政策；1.10 为当前主线", "Apache 社区"),
    ("Apache Doris", "4.0.4", "栈内", "FE×3（Master）、BE×3（独立集群）", "无正式 EOL 政策；4.0 为当前主线", "Apache 社区"),
    ("Apache DolphinScheduler", "3.4.0", "栈内", "util-02（Master/API/Alert）+ Worker×4", "无正式 EOL 政策", "Apache 社区"),
    ("Apache SeaTunnel（Zeta）", "2.3.13", "栈内", "Master×1（gw-01）、Worker×4", "无正式 EOL 政策；2.3.x 为当前维护线", "Apache 社区"),
    ("Apache SeaTunnel Web", "发行版配套构建", "栈内", "util-02，元库 PostgreSQL", "随发行版维护，构建号在软件包清单登记", "发行版配套"),
    ("Apache Kyuubi", "1.11.0", "栈内", "gw-01/02", "无正式 EOL 政策；1.11 为当前主线", "Apache 社区"),
    ("Apache Ranger / KMS", "2.8.0", "栈内", "util-02", "无正式 EOL 政策", "Apache 社区"),
    ("Apache Knox", "2.1.0", "栈内", "gw-01/02", "无正式 EOL 政策", "Apache 社区"),
    ("Ambari Metrics", "随 Ambari 3.0.0", "栈内", "util-01", "随 Ambari 维护", "发行版配套"),
])
add_group(ws2, "独立部署组件")
add_rows(ws2, [
    ("Apache Kafka", "4.2.1", "独立", "kafka-01～03（Controller/Broker 分进程）", "4.2 支持中（社区维护最近数个 minor，最新 4.3.1）", "endoflife.date"),
    ("PostgreSQL", "16.15", "独立", "util-01 单实例", "16 系支持至 2028-11-09", "endoflife.date"),
    ("OpenMetadata", "2.0.1（Server/CLI 同版）", "独立", "util-02", "无正式 EOL 政策，按版本升级维护", "官方发布"),
    ("Elasticsearch", "9.3.0", "独立", "util-02", "检索后端与 OpenSearch 二选一；风险：许可为 SSPL/ELv2/AGPLv3（非 Apache 2.0），需甲方开源合规确认；OM 兼容按官方矩阵核对", "endoflife.date"),
    ("OpenSearch", "3.3.2", "独立", "util-02", "检索后端与 Elasticsearch 二选一；风险：部分 ES 生态插件/客户端不通用；许可 Apache 2.0 无合规争议，3.3.2 为 OM 最低兼容参考", "endoflife.date"),
    ("Apache APISIX", "3.18.0", "独立", "gw-01/02（standalone 文件配置）", "3.18 为当前版本，支持中", "endoflife.date"),
    ("PLC4X 采集程序", "PLC4X 0.13.1", "独立", "gw-01 主 / gw-02 冷备", "无正式 EOL 政策；程序版本单独登记", "Apache 社区"),
    ("数据 API 后端", "按应用发布包", "独立", "gw-02", "按提供方发布与维护策略", "应用提供方"),
])
add_group(ws2, "监控与运行环境")
add_rows(ws2, [
    ("Prometheus", "3.13.3（LTS）", "独立", "util-01", "LTS 支持至 2027-07-31（3.5 LTS 已于 2026-07-31 EOL）", "prometheus.io"),
])
add_rows(ws2, [
    ("Grafana", "12.4.10", "独立", "util-01", "⚠ 12.2/12.3 已 EOL；12 系仅 12.4 安全维护至 2027-05-24", "endoflife.date"),
], fill=WARN_FILL)
add_rows(ws2, [
    ("Alertmanager", "0.34.0", "独立", "util-01", "无 LTS 政策，社区滚动维护（当前最新）", "GitHub 发布"),
    ("node_exporter 等 Exporter", "node_exporter 1.12.1 / kafka_exporter 1.10.0 / postgres_exporter 0.20.1 / blackbox_exporter 0.28.0 / JMX Agent 1.6.0", "独立", "对应主机", "社区滚动维护（均为当前最新正式版）", "GitHub 发布"),
    ("keepalived", "2.4.3", "独立", "gw-01/02（仅网关 VIP）", "社区滚动维护（当前最新）", "GitHub 发布"),
    ("PostgreSQL JDBC", "42.7.13", "运行依赖", "对应数据库客户端组件", "随驱动发布更新，按组件支持版本核对", "GitHub 发布"),
    ("JDK", "21（HiDataPlus 配套构建）", "运行环境", "全部主机", "21 为 LTS；Temurin 21 支持至 2029-12-31，实际以所选构建厂商为准", "endoflife.date"),
    ("Rocky Linux", "9.8 x86_64", "操作系统", "全部主机", "9 系安全维护至 2032-05-31（active support 至 2027-05-31）", "rockylinux 官方"),
])
finish(ws2)

# ---------- Sheet 3：开发环境 · Hyper-V 独占宿主 / 8 台 VM ----------
ws3 = sheet_init(
    wb, "开发环境-物理配置清单",
    ["主机 / 资产标识", "角色与服务", "分组", "CPU", "内存", "系统盘 / 总盘", "数据盘", "备注"],
    [32, 46, 20, 16, 18, 24, 44, 45],
    ["· Hyper-V 独占宿主：硬件支持、固定IP/DNS/NTP及开发VLAN由客户IT确认；宿主版本另登记。本次只调整资源，不改变Linux系统选型，不指定Windows版本或用途。",
     "· VM内存以GiB表示、磁盘以十进制GB/TB计量；创建VHDX时按字节换算。7台Linux各100GB系统盘，Windows共512GB已包含系统与应用，不再额外加系统盘。",
     f"· 共{TOTAL_VCPU} vCPU共享{HOST_CORES}物理核/{HOST_THREADS}逻辑线程；按核约{TOTAL_VCPU / HOST_CORES:.2f}:1，不承诺无调度等待。客户80%–90%是资源预算意向，vCPU配额与运行限额由IT核定。",
     f"· VM合计{TOTAL_MEMORY_GIB}GiB，占标称内存约{TOTAL_MEMORY_GIB / HOST_MEMORY_GIB:.1%}；余{UNASSIGNED_MEMORY_GIB}GiB为宿主开销及未分配余量，不等同于CPU或内存的独占预留。",
     "· SSD/HDD均为无热备盘的RAID6池，按客户说明目前无其他数据。宿主150GB从SSD扣除；池余量用于文件系统、管理组件、模板、运行状态及检查点，不继续分配给业务。",
     "· Kafka、PG、Doris、检索、YARN临时目录落SSD池；DataNode落HDD池。虚拟盘/目录分开仍共用阵列IO；缩小的暂存/历史/监控预算需配套保留期和目录限额。",
     f"· HDFS为3×2000GB虚拟数据盘、副本2；未扣文件系统/目录预留时，60%水位逻辑约{HDFS_LOGICAL_TB:.1f}TB。单宿主为单故障域；Linux服务数量不变，Windows不计入HDP节点。",
     "· 表内尺寸是新建规划，不授权在线缩小已创建的虚拟磁盘；实际可用空间、动态扩展盘上限和运行开销在创建前复核。"])
ws3.cell(1, 1, f"重庆康明斯数据中台 · 开发环境资源分配（核对日期 {RESOURCE_DATE}）")
add_rows(ws3, [("宿主机（物理）", "承载8台VM：7台Linux平台节点＋1台Windows", "Hyper-V（独占）",
                f"2×至强铂金8176\n{HOST_CORES}物理核/{HOST_THREADS}线程", "1536GiB（64GiB×24，按实机核对）",
                f"{HOST_OS_SSD_GB}GB（SSD池）", "SSD 9×800GB RAID6=5600GB\nHDD 6×1800GB RAID6=7200GB",
                "无热备盘、无既有数据；操作系统版本本次不调整")])
add_rows(ws3, [
    (vm.name, f"{vm.label}（{vm.services}）", vm.group, f"{vm.vcpu} vCPU", f"{vm.memory_gib}GiB",
     f"{vm.system_ssd_gb}GB（SSD池）", vm.data_disk_label, vm.note)
    for vm in DEV_VMS
])
add_rows(ws3, [("合计（VM）", "8台VM：接入网关1＋HDP核心4＋外围2＋Windows1", "—",
                f"{TOTAL_VCPU} vCPU", f"{TOTAL_MEMORY_GIB}GiB",
                f"7×100GB＋512GB\n合计{VM_SYSTEM_SSD_GB}GB",
                f"数据SSD {VM_DATA_SSD_GB}GB＋HDD {VM_HDD_GB}GB",
                f"VM总SSD {VM_SSD_GB}GB；Windows只计一次512GB")], fill=TOTAL_FILL)
add_rows(ws3, [("剩余 / 预留", "宿主开销及未分配资源，不是第二套可承诺业务容量", "—",
                "共享调度，不按线程差额承诺独占核", f"{UNASSIGNED_MEMORY_GIB}GiB",
                f"宿主系统{HOST_OS_SSD_GB}GB已扣",
                f"SSD {SSD_UNALLOCATED_GB}GB（{SSD_UNALLOCATED_GB / SSD_POOL_GB:.1%}）\nHDD {HDD_UNALLOCATED_GB}GB（{HDD_UNALLOCATED_GB / HDD_POOL_GB:.1%}）",
                "已覆盖客户10%–20%预留建议；按实际格式化容量复核")], fill=WARN_FILL)
finish(ws3)
for row in ws3.iter_rows():
    for cell in row:
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws3.row_dimensions[row[0].row].height = 84 if 3 <= row[0].row <= 13 else 32

wb.save(TARGET)
print("sheets:", wb.sheetnames)
print("rows:", [wb[s].max_row for s in wb.sheetnames], "->", TARGET.name)
