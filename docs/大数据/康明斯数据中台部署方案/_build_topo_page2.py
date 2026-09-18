"""更新17台生产与8台开发VM拓扑；--development-only仅改开发页，保留其他页面。"""
import argparse
import base64
import io
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

from _dev_resources import (
    DEV_VMS, DEV_VM_BY_NAME, HDD_POOL_GB, HDD_UNALLOCATED_GB, HDFS_LOGICAL_TB,
    HOST_CORES, HOST_MEMORY_GIB, HOST_OS_SSD_GB, HOST_THREADS,
    SSD_POOL_GB, SSD_UNALLOCATED_GB, TOTAL_MEMORY_GIB, TOTAL_VCPU,
    UNASSIGNED_MEMORY_GIB, VM_HDD_GB, VM_SSD_GB,
)
from PIL import Image

sys.stdout.reconfigure(encoding="utf-8")
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--development-only", action="store_true")
args = parser.parse_args()
HERE = pathlib.Path(__file__).parent
LOGOS = HERE.parent / "logos"
TARGET = HERE / "康明斯数据中台-物理软件拓扑图.drawio"

FONT = "fontFamily=Microsoft YaHei;"
WORKER_COUNT = 4
DORIS_BE_COUNT = 3
PAGE_WIDTH = 2240
PAGE_HEIGHT = 1700

_cache = {}
def data_uri(key):
    if key is None:
        return None
    if key in _cache:
        return _cache[key]
    for ext, mime in ((".svg", "image/svg+xml"), (".png", "image/png")):
        p = LOGOS / f"{key}{ext}"
        if p.exists():
            data = p.read_bytes()
            if ext == ".png":
                with Image.open(io.BytesIO(data)) as image:
                    image.thumbnail((96, 96))
                    buffer = io.BytesIO()
                    image.convert("RGBA").save(buffer, format="PNG")
                    data = buffer.getvalue()
            uri = f"data:{mime},{base64.b64encode(data).decode()}"
            _cache[key] = uri
            return uri
    print("logo missing:", key)
    _cache[key] = None
    return None

def esc(s):
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "&#xa;")

cells = []

def zone(cid, label, x, y, w, h, fill, stroke, opacity=45):
    cells.append(f'<mxCell id="{cid}" value="{esc(label)}" style="{FONT}rounded=1;arcSize=8;whiteSpace=wrap;html=1;verticalAlign=top;align=left;spacingLeft=16;spacingTop=12;fontSize=16;fontStyle=1;fillColor={fill};strokeColor={stroke};fillOpacity={opacity};" vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry" /></mxCell>')

def host(cid, parent, label, x, y, w, h, stroke):
    cells.append(f'<mxCell id="{cid}" value="{esc(label)}" style="{FONT}rounded=1;arcSize=8;whiteSpace=wrap;html=1;verticalAlign=top;spacingTop=10;fontSize=14;fontStyle=1;fillColor=#FFFFFF;strokeColor={stroke};" vertex="1" parent="{parent}"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry" /></mxCell>')

def chip(cid, parent, label, x, y, w, h, stroke, logo=None, fill="#FAFAFA", dashed=False):
    uri = data_uri(logo)
    if uri:
        style = (f"{FONT}shape=label;whiteSpace=wrap;html=1;rounded=1;fillColor={fill};strokeColor={stroke};"
                 f"align=left;verticalAlign=middle;spacingLeft=32;spacingRight=6;fontSize=12;"
                 f"imageWidth=22;imageHeight=22;imageAlign=left;imageVerticalAlign=middle;image={uri}")
    else:
        style = f"{FONT}rounded=1;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};align=center;verticalAlign=middle;fontSize=12;"
    if dashed:
        style += ";dashed=1;"
    cells.append(f'<mxCell id="{cid}" value="{esc(label)}" style="{style}" vertex="1" parent="{parent}"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry" /></mxCell>')

def note(cid, parent, label, x, y, w, h, fs=13):
    cells.append(f'<mxCell id="{cid}" value="{esc(label)}" style="{FONT}text;html=1;whiteSpace=wrap;fontSize={fs};align=left;verticalAlign=middle;spacing=6;" vertex="1" parent="{parent}"><mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry" /></mxCell>')

def edge(cid, src, dst, label, color, exit_xy, entry_xy, points=None, dashed=0, extra=""):
    ds = "dashed=1;" if dashed else ""
    ex, ey = exit_xy; nx, ny = entry_xy
    pts = ""
    if points:
        arr = "".join(f'<mxPoint x="{px}" y="{py}"/>' for px, py in points)
        pts = f'<Array as="points">{arr}</Array>'
    cells.append(
        f'<mxCell id="{cid}" value="{esc(label)}" style="edgeStyle=orthogonalEdgeStyle;html=1;strokeWidth=2;strokeColor={color};jumpStyle=arc;jumpSize=10;{ds}{extra}fontSize=14;{FONT}labelBackgroundColor=#ffffff;'
        f'exitX={ex};exitY={ey};exitDx=0;exitDy=0;entryX={nx};entryY={ny};entryDx=0;entryDy=0;" edge="1" parent="1" source="{src}" target="{dst}">'
        f'<mxGeometry relative="1" as="geometry">{pts}</mxGeometry></mxCell>')

cells.append(f'<mxCell id="title2" value="重庆康明斯数据中台 — 新建集群 · 软件部署拓扑图（存算分离：Doris BE 独立主机）" style="{FONT}text;html=1;fontSize=26;fontStyle=1;align=center;" vertex="1" parent="1"><mxGeometry x="40" y="15" width="2120" height="40" as="geometry" /></mxCell>')

zone("srcZone", "数据源", 40, 80, 240, 360, "#f5f5f5", "#666666", 100)
sources = [
    ("Oracle（EBS）", "oracle"),
    ("MySQL（CMES/MMES）", "mysql"),
    ("SQL Server / E-HR / SRM", None),
    ("IIoT（OPC UA / Modbus）", None),
    ("文件 TXT / .map（AGV）", None),
    ("视频 / 图片（相机/NVR）", None),
]
for i, (label, logo) in enumerate(sources):
    chip(f"src{i+1}", "srcZone", label, 15, 48 + i * 48, 210, 40, "#666666", logo)

zone("gwZone", "Gateway ×2 · 接入与提交服务（入口主备）", 380, 80, 790, 360, "#dae8fc", "#6c8ebf")
host("gw1", "gwZone", "datalake-prod-gw-01", 15, 48, 370, 295, "#6c8ebf")
for i, (lbl, lg) in enumerate([("Hive · HiveServer2", "hive"), ("Kyuubi（SQL网关）", "apache"),
                                ("Knox（REST网关）", "apache"), ("Hive · Metastore", "hive"),
                                ("SeaTunnel · Master（唯一）", "seatunnel"),
                                ("PLC4X 采集（主）", "plc4x"), ("APISIX 网关-1", "apisix"),
                                ("keepalived（入口主）", None), ("Spark Client（提交）", "spark")]):
    col, row = i % 2, i // 2
    chip(f"gw1c{i}", "gw1", lbl, 10 + col * 180, 36 + row * 48, 170, 40, "#6c8ebf", lg)
host("gw2", "gwZone", "datalake-prod-gw-02", 405, 48, 370, 295, "#6c8ebf")
for i, (lbl, lg) in enumerate([("Hive · HiveServer2", "hive"), ("Kyuubi（SQL网关）", "apache"),
                                ("Knox（REST网关）", "apache"), ("Hive · Metastore", "hive"),
                                ("APISIX 网关-2", "apisix"),
                                ("数据 API 后端（单实例）", None), ("Spark Client（提交）", "spark"),
                                ("PLC4X 采集（冷备）", "plc4x"), ("keepalived（入口备）", None)]):
    col, row = i % 2, i // 2
    chip(f"gw2c{i}", "gw2", lbl, 10 + col * 180, 36 + row * 48, 170, 40, "#6c8ebf", lg)

zone("utilZone", "Utility ×2 · 管理、调度、治理与监控", 1260, 80, 900, 360, "#fff2cc", "#d6b656")
host("ut1", "utilZone", "datalake-prod-util-01 · 元库与监控", 15, 48, 420, 295, "#d6b656")
for i, (lbl, lg) in enumerate([("Ambari Server", "apache"), ("Ambari Metrics", "apache"),
                                ("Prometheus（监控）", "prometheus"), ("Grafana（大屏）", "grafana"),
                                ("Alertmanager（告警）", "prometheus"), ("PostgreSQL（单实例）", "postgresql"),
                                ("PG 定时备份 / 监控", "postgresql"), ("rsyslog（日志汇聚）", None)]):
    col, row = i % 2, i // 2
    chip(f"ut1c{i}", "ut1", lbl, 10 + col * 205, 36 + row * 48, 195, 40, "#d6b656", lg)
host("ut2", "utilZone", "datalake-prod-util-02 · 调度与治理", 455, 48, 430, 295, "#d6b656")
for i, (lbl, lg) in enumerate([("DolphinScheduler · Master（唯一）", "dolphinscheduler"), ("DolphinScheduler · API Server（唯一）", "dolphinscheduler"),
                                ("DolphinScheduler · Alert Server（唯一）", "dolphinscheduler"), ("OpenMetadata · Server", "openmetadata"),
                                ("Elasticsearch / OpenSearch（检索·二选一）", "elasticsearch"), ("Ranger（权限）", "apache"),
                                ("Ranger KMS（密钥）", "apache"), ("异机备份目录（非从库）", None),
                                ("SeaTunnel · Web（唯一）\n元库：PostgreSQL", "seatunnel"),
                                ("OpenMetadata · 采集任务", "openmetadata")]):
    col, row = i % 2, i // 2
    chip(f"ut2c{i}", "ut2", lbl, 10 + col * 210, 36 + row * 48, 200, 40, "#d6b656", lg)

zone("clusterA", "Hadoop 存算主机组 · Worker ×4（存算分离，不部署 Doris BE）", 40, 540, 1500, 780, "#f8cecc", "#b85450", 28)
note("quorum", "clusterA", "Master ×3  ·  HDFS / YARN 主控与 ZooKeeper、JournalNode、Doris FE", 25, 42, 1450, 30, 14)

masters = [
    ("m1", "datalake-prod-master-01", [("HDFS · NameNode（主）", "hadoop"), ("YARN · ResourceMgr（备）", "hadoop"),
                              ("HDFS · ZKFC", "hadoop"), ("ZooKeeper-1", "apache"),
                              ("HDFS · JournalNode-1", "hadoop"), ("Doris · FE-1", "doris")]),
    ("m2", "datalake-prod-master-02", [("HDFS · NameNode（备）", "hadoop"), ("YARN · ResourceMgr（主）", "hadoop"),
                              ("HDFS · ZKFC", "hadoop"), ("ZooKeeper-2", "apache"),
                              ("HDFS · JournalNode-2", "hadoop"), ("Doris · FE-2", "doris")]),
    ("m3", "datalake-prod-master-03", [("ZooKeeper-3", "apache"), ("HDFS · JournalNode-3", "hadoop"),
                              ("Doris · FE-3", "doris"), ("Spark · History", "spark"),
                              ("Flink · History", "flink"), ("YARN · Timeline", "hadoop")]),
]
for mi, (cid, name, comps) in enumerate(masters):
    host(cid, "clusterA", name, 25 + mi * 495, 85, 460, 240, "#82b366")
    for i, (lbl, lg) in enumerate(comps):
        col, row = i % 2, i // 2
        chip(f"{cid}c{i}", cid, lbl, 12 + col * 222, 42 + row * 55, 212, 44, "#d79b00" if lg == "doris" else "#82b366", lg)

note("workerTitle", "clusterA", "Worker ×4  ·  DolphinScheduler / Zeta 执行服务各四份，不部署 Doris BE；计算容器共享 YARN 配额", 25, 340, 1450, 30, 14)
wcomps = [("HDFS · DataNode", "hadoop"), ("YARN · NodeManager", "hadoop"),
          ("Spark · Driver / Executor（YARN 容器）", "spark"),
          ("Flink · JM / TM（YARN 容器）", "flink"), ("Tez · AM / Task（YARN 容器）", "apache"),
          ("DolphinScheduler · 执行 Worker / Client", "dolphinscheduler"),
          ("SeaTunnel · Zeta Worker", "seatunnel")]
for wi in range(WORKER_COUNT):
    cid = f"w{wi+1}"
    host(cid, "clusterA", f"datalake-prod-worker-0{wi+1}", 25 + wi * 366, 385, 344, 300, "#b85450")
    for i, (lbl, lg) in enumerate(wcomps):
        chip(f"{cid}c{i}", cid, lbl, 12, 36 + i * 36, 320, 30, "#b85450", lg)

chip("storeIce", "clusterA", "HDFS 三副本 · Iceberg 表与 media 文件共享存储预算；Doris BE 使用独立集群主机与专用盘，容量独立计账。\n当前 4 个 DataNode 不启用 EC。Spark / Flink / Tez 容器位置随作业调度，图中表示可运行角色。",
     25, 700, 1450, 60, "#b85450", "iceberg", fill="#FFF8F8")

zone("kafkaZone", "Kafka ×3 · 独立主机组（KRaft）", 1650, 540, 510, 330, "#e1d5e7", "#9673a6")
for i in range(3):
    chip(f"k{i+1}", "kafkaZone", f"datalake-prod-kafka-0{i+1}\nController + Broker（独立进程，同机）", 18, 52 + i * 70, 474, 58, "#9673a6", "kafka", fill="#FFFFFF")
note("kafkaNote", "kafkaZone", "JMX / kafka_exporter → Prometheus\n同机双进程仍属于一个硬件故障域", 18, 263, 474, 52)

zone("dorisZone", "Doris 独立集群 · BE ×3（FE 位于 Master）", 1650, 890, 510, 270, "#ffe6cc", "#d79b00")
for i in range(DORIS_BE_COUNT):
    chip(f"dor{i+1}", "dorisZone", f"datalake-prod-doris-0{i+1}\nDoris · BE-{i+1}", 18, 52 + i * 70, 474, 58, "#d79b00", "doris", fill="#FFFFFF")

zone("biZone", "数据消费与互通", 40, 1340, 1500, 145, "#f5f5f5", "#666666", 100)
chip("bi1", "biZone", "Power BI / 报表看板", 25, 58, 345, 60, "#666666", "powerbi", fill="#FFFFFF")
chip("bi2", "biZone", "数据服务 API\nAPISIX → API 后端 → 数据引擎", 395, 58, 345, 60, "#666666", "apisix", fill="#FFFFFF")
chip("bi3", "biZone", "AI / LLM 接口预留\n不计入本期计算资源", 765, 58, 345, 60, "#666666", fill="#FFFFFF", dashed=True)
chip("bi4", "biZone", "总部 Databricks\n双向传输 / 合规审批", 1135, 58, 340, 60, "#666666", "databricks", fill="#FFFFFF")

flow_descriptions = [
    "① 数据源接入：SeaTunnel / CDC / PLC4X",
    "② 事件与实时数据 → Kafka 缓冲",
    "③ Gateway / DS Worker 提交 → YARN / Zeta",
    "④ Flink / SeaTunnel 消费 Kafka 入湖/入仓",
    "⑤ Doris FE 接 SQL，独立 BE 集群计算并返回结果",
    "⑥ 数据 API 后端调用 Doris / Kyuubi / HDFS",
    "⑦ Spark 作业与总部双向传输（清单 7.7）",
    "⑧ 管控面：调度、治理、指标与日志（虚线）",
]
for i, label in enumerate(flow_descriptions):
    note(f"flowLegend{i+1}", "1", label, 40 + (i % 4) * 535, 1510 + (i // 4) * 48, 525, 42)
note("commonNote", "1", "服务管理：SeaTunnel（Web / Master / Worker）纳入 Ambari；Kafka、PostgreSQL 等按独立方式管理。公共服务：node_exporter · chrony · rsyslog。\n编号线表示主要逻辑链路。资源配置见清单第 6 章，监控备份见第 9 章，部署与验收见第 10～11 章，故障及扩展要求见附录 B。", 40, 1610, 2120, 58)

edge("f1", "srcZone", "gwZone", "①", "#333333", (1, 0.5), (0, 0.5))
edge("f2", "gwZone", "kafkaZone", "②", "#9673a6", (0.85, 1), (0.5, 0), points=[(1051.5, 482), (1905, 482)])
edge("f3", "gwZone", "clusterA", "③", "#333333", (0.25, 1), (0.35, 0))
edge("f4", "kafkaZone", "clusterA", "④", "#9673a6", (0, 0.65), (1, 0.58), points=[(1595, 754.5), (1595, 992.4)])
edge("f5", "clusterA", "bi1", "⑤", "#d79b00", (0.14, 1), (0.5, 0))
edge("f6", "clusterA", "bi2", "⑥", "#b85450", (0.39, 1), (0.5, 0))
edge("f7", "clusterA", "bi4", "⑦", "#0b5394", (0.88, 1), (0.5, 0), extra="startArrow=classic;startFill=1;")
edge("f8", "utilZone", "clusterA", "⑧", "#b58b24", (0, 0.65), (0.77, 0), points=[(1210, 314), (1210, 515), (1195, 515)], dashed=1)
edge("f9", "dorisZone", "clusterA", "FE ↔ BE", "#d79b00", (0, 0.5), (1, 0.15), points=[(1615, 1025), (1615, 657)], extra="startArrow=classic;startFill=1;")

page2 = ('<diagram id="soft-topo" name="软件部署拓扑图-存算分离">'
         f'<mxGraphModel dx="1600" dy="1200" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="{PAGE_WIDTH}" pageHeight="{PAGE_HEIGHT}" math="0" shadow="0">'
         '<root><mxCell id="0" /><mxCell id="1" parent="0" />' + "".join(cells) + '</root></mxGraphModel></diagram>')

# ---------- 开发环境（7台Linux平台节点 + 1台独立Windows VM） ----------
cells = []
cells.append(f'<mxCell id="titleDev" value="重庆康明斯数据中台 — 开发环境软件部署拓扑（Hyper-V：7 台 Linux + 1 台 Windows）" style="{FONT}text;html=1;fontSize=26;fontStyle=1;align=center;" vertex="1" parent="1"><mxGeometry x="40" y="15" width="1680" height="40" as="geometry" /></mxCell>')

zone("devGwZone", "接入网关 ×1（SQL / REST / API、采集与提交入口）", 40, 80, 1100, 575, "#dae8fc", "#6c8ebf", 24)
zone("devWinZone", "Windows 独立 VM ×1", 1160, 80, 560, 575, "#e1d5e7", "#9673a6", 24)
zone("devHdpZone", "HDP 核心集群 ×4 · Ambari 栈内（主控与存算；Spark / Flink / Tez 以 YARN 容器运行）", 40, 675, 1680, 1090, "#f8cecc", "#b85450", 24)
zone("devEdgeZone", "外围与平台服务 ×2（元库、调度控制、安全、监控告警、Doris / Kafka / 治理）", 40, 1785, 1680, 575, "#fff2cc", "#d6b656", 30)

dev_hosts = [
    ("devgw1", "devGwZone", "datalake-dev-gw-01 · 接入网关", "#6c8ebf", 30, 55, [
        ("Hive · Metastore", "hive", False),
        ("Hive · HiveServer2（Tez 执行）", "hive", False),
        ("Kyuubi（SQL网关）", "apache", False),
        ("Knox（REST网关）", "apache", False),
        ("APISIX 网关（单实例）", "apisix", False),
        ("SeaTunnel · Master", "seatunnel", False),
        ("Spark / Flink 提交客户端", "spark", False),
        ("PLC4X 采集程序（按需，测试点位）", "plc4x", True),
        ("数据 API 后端（按需，单实例）", None, True),
    ]),
    ("devm1", "devHdpZone", "datalake-dev-master-01 · 主控与管理", "#82b366", 30, 55, [
        ("Ambari Server + Metrics", "apache", False),
        ("ZooKeeper-1", "apache", False),
        ("HDFS · NameNode（单点）", "hadoop", False),
        ("YARN · ResourceManager（单点）", "hadoop", False),
        ("Spark · History Server", "spark", False),
        ("Flink · History Server", "flink", False),
        ("YARN · Timeline Server", "hadoop", False),
    ]),
    ("devw1", "devHdpZone", "datalake-dev-worker-01 · 存算-1", "#b85450", 585, 55, [
        ("ZooKeeper-2", "apache", False),
        ("HDFS · DataNode-1", "hadoop", False),
        ("YARN · NodeManager-1", "hadoop", False),
        ("Spark · Driver / Executor（YARN 容器）", "spark", False),
        ("Flink · JM / TM（YARN 容器）", "flink", False),
        ("Tez · AM / Task（YARN 容器）", "apache", False),
        ("Doris · BE-1（存算混部）", "doris", False),
        ("SeaTunnel · Zeta Worker-1", "seatunnel", False),
        ("DolphinScheduler · 执行 Worker-1 / 作业客户端", "dolphinscheduler", False),
    ]),
    ("devw2", "devHdpZone", "datalake-dev-worker-02 · 存算-2", "#b85450", 1140, 55, [
        ("ZooKeeper-3", "apache", False),
        ("HDFS · DataNode-2", "hadoop", False),
        ("YARN · NodeManager-2", "hadoop", False),
        ("Spark · Driver / Executor（YARN 容器）", "spark", False),
        ("Flink · JM / TM（YARN 容器）", "flink", False),
        ("Tez · AM / Task（YARN 容器）", "apache", False),
        ("Doris · BE-2（存算混部）", "doris", False),
        ("SeaTunnel · Zeta Worker-2", "seatunnel", False),
        ("DolphinScheduler · 执行 Worker-2 / 作业客户端", "dolphinscheduler", False),
    ]),
    ("devw3", "devHdpZone", "datalake-dev-worker-03 · 存算-3", "#b85450", 30, 570, [
        ("HDFS · DataNode-3", "hadoop", False),
        ("YARN · NodeManager-3", "hadoop", False),
        ("Spark · Driver / Executor（YARN 容器）", "spark", False),
        ("Flink · JM / TM（YARN 容器）", "flink", False),
        ("Tez · AM / Task（YARN 容器）", "apache", False),
        ("Doris · BE-3（存算混部）", "doris", False),
        ("SeaTunnel · Zeta Worker-3", "seatunnel", False),
        ("作业客户端与 Python 环境", "spark", False),
    ]),
    ("devu0", "devEdgeZone", "datalake-dev-util-00 · 平台服务", "#d6b656", 30, 55, [
        ("PostgreSQL（单实例，全部平台库）", "postgresql", False),
        ("DolphinScheduler · Master / API / Alert（各×1）", "dolphinscheduler", False),
        ("SeaTunnel · Web\n元库：PostgreSQL", "seatunnel", False),
        ("Ranger Admin / KMS（授权与密钥）", "apache", False),
        ("Prometheus + Grafana（监控）", "prometheus", False),
        ("Alertmanager（告警）", "prometheus", False),
        ("HDFS · SecondaryNameNode（检查点）", "hadoop", False),
        ("PG 定时备份 / rsyslog", "postgresql", False),
    ]),
    ("devu1", "devEdgeZone", "datalake-dev-util-01 · 消息与分析治理", "#d79b00", 585, 55, [
        ("Doris · FE ×1", "doris", False),
        ("Kafka · Controller ×1（KRaft）", "kafka", False),
        ("Kafka · Broker-1（单副本）", "kafka", False),
        ("OpenMetadata · Server", "openmetadata", False),
        ("OpenMetadata · 定时采集任务", "openmetadata", False),
        ("Elasticsearch / OpenSearch（检索·二选一）", "elasticsearch", False),
    ]),
    ("devwin1", "devWinZone", "datalake-dev-win-01 · Windows", "#9673a6", 15, 55, [
        ("Windows 虚拟机（版本另定）", None, False),
        ("独立资源，不部署 HDP 组件", None, False),
        ("用途及应用软件另行确认", None, False),
        ("ComputerName：dl-dev-win-01", None, False),
        ("四段名为资产标识 / DNS 别名", None, False),
    ]),
]
for cid, parent, name, stroke, hx, hy, comps in dev_hosts:
    host(cid, parent, name, hx, hy, 520, 500, stroke)
    for j, (lbl, lg, dashed) in enumerate(comps):
        chip(f"{cid}c{j}", cid, lbl, 15, 42 + j * 50, 490, 42, stroke, lg, dashed=dashed)

note("devNote", "1", "开发环境边界（8 台 VM：7 台 Linux + 1 台 Windows，共用 Hyper-V 独占宿主）：\n"
     "• ZooKeeper ×3 提供协调多数派；NameNode、ResourceManager、Metastore、HiveServer2、Kyuubi、Knox、APISIX、SeaTunnel Master、PostgreSQL、Doris FE、Kafka Controller 均为单实例，不配置 keepalived / VIP，故障恢复依赖重启、重建与备份；SecondaryNameNode 仅提供 NameNode 检查点，不自动接管。\n"
     "• HDFS 共 3 个 DataNode，副本数按 2 配置；Doris BE ×3 与存算节点混部（worker-01～03），建表副本按需 1～3；Kafka Broker×1 为单副本仅验证功能，内部主题与建表副本参数须显式按 1 配置。\n"
    "• Linux 角色分工保持不变，DolphinScheduler 执行节点安装同套客户端；Windows 不加入 HDP。单宿主不提供物理故障隔离，PG 备份应另复制到宿主机外。\n"
    "• 用于功能联调及本环境回归，不据此承诺生产性能或物理 HA；Kerberos 按需启用。资源见开发物理页，本次不调整操作系统选型。", 40, 2385, 1680, 150)

page_dev = ('<diagram id="dev-topo" name="软件部署拓扑图-开发环境">'
            '<mxGraphModel dx="1400" dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1760" pageHeight="2580" math="0" shadow="0">'
            '<root><mxCell id="0" /><mxCell id="1" parent="0" />' + "".join(cells) + '</root></mxGraphModel></diagram>')

# ---------- 开发环境物理拓扑页（Hyper-V独占宿主 / 8台VM） ----------
cells = []
cells.append(f'<mxCell id="titleDevPhys" value="重庆康明斯数据中台 — 开发环境资源分配（Hyper-V 独占宿主 / 8 台 VM）" style="{FONT}text;html=1;fontSize=26;fontStyle=1;align=center;" vertex="1" parent="1"><mxGeometry x="40" y="15" width="1680" height="50" as="geometry" /></mxCell>')
chip("devHostBox", "1", f"Hyper-V 独占宿主｜2×至强铂金 8176：{HOST_CORES} 物理核 / {HOST_THREADS} 线程｜内存 {HOST_MEMORY_GIB}GiB（64GiB×24）\n"
     f"SSD 9×800GB RAID6={SSD_POOL_GB}GB；HDD 6×1800GB RAID6={HDD_POOL_GB}GB（均无热备盘，无既有数据）\n"
     f"宿主系统 {HOST_OS_SSD_GB}GB 从 SSD 池扣除；操作系统选型本次不调整", 140, 85, 1480, 90, "#666666", fill="#F5F5F5")
chip("devNet", "1", "独立开发 VLAN · 固定主机名 / IP / DNS / NTP 由客户 IT 提供，与生产网络隔离", 240, 195, 1280, 45, "#6c8ebf", fill="#EDF2FA")

zone("devPhysGw", "接入网关 VM ×1", 40, 270, 1080, 220, "#dae8fc", "#6c8ebf", 24)
zone("devPhysWin", "Windows 独立 VM ×1", 1140, 270, 580, 220, "#e1d5e7", "#9673a6", 24)
zone("devPhysHdp", "HDP 核心集群 VM ×4", 40, 520, 1680, 395, "#f8cecc", "#b85450", 24)
zone("devPhysEdge", "外围与平台服务 VM ×2", 40, 945, 1680, 235, "#fff2cc", "#d6b656", 30)

dev_specs = [
    ("devpgw1", "devPhysGw", "datalake-dev-gw-01", "#6c8ebf", 30, 60),
    ("devpm1", "devPhysHdp", "datalake-dev-master-01", "#82b366", 30, 70),
    ("devpw1", "devPhysHdp", "datalake-dev-worker-01", "#b85450", 585, 70),
    ("devpw2", "devPhysHdp", "datalake-dev-worker-02", "#b85450", 1140, 70),
    ("devpw3", "devPhysHdp", "datalake-dev-worker-03", "#b85450", 30, 215),
    ("devpu0", "devPhysEdge", "datalake-dev-util-00", "#d6b656", 30, 70),
    ("devpu1", "devPhysEdge", "datalake-dev-util-01", "#d79b00", 585, 70),
    ("devpwin1", "devPhysWin", "datalake-dev-win-01", "#9673a6", 30, 60),
]
for cid, parent, name, stroke, px, py in dev_specs:
    vm = DEV_VM_BY_NAME[name]
    if vm.group == "Windows 独立 VM":
        description = f"{name} · Windows\n{vm.vcpu} vCPU / {vm.memory_gib}GiB ｜ SSD 共 {vm.system_ssd_gb}GB（含系统与应用）\nComputerName：dl-dev-win-01；用途及版本另定"
    else:
        description = f"{name} · {vm.label}\n{vm.vcpu} vCPU / {vm.memory_gib}GiB ｜ 系统盘 {vm.system_ssd_gb}GB（SSD）\n数据盘 {vm.data_disk_label}"
    chip(cid, parent, description, px, py, 520, 120, stroke, fill="#FFFFFF")
edge("devpeGw", "devNet", "devPhysGw", "", "#8FA6BD", (0.5, 1), (0.5, 0))
edge("devpeWin", "devNet", "devPhysWin", "", "#8FA6BD", (0.9, 1), (0.5, 0))
edge("devpeHdp", "devNet", "devPhysHdp", "", "#8FA6BD", (1, 0.35), (1, 0.5), points=[(1735, 210), (1735, 717.5)])
edge("devpeEdge", "devNet", "devPhysEdge", "", "#8FA6BD", (1, 0.7), (1, 0.5), points=[(1750, 227), (1750, 1062.5)])

chip("devTotals", "1", f"VM 合计：8 台 / {TOTAL_VCPU} vCPU / {TOTAL_MEMORY_GIB}GiB ｜ SSD {VM_SSD_GB}GB + 宿主系统 {HOST_OS_SSD_GB}GB ｜ HDD {VM_HDD_GB}GB\n"
     f"剩余 / 预留：内存 {UNASSIGNED_MEMORY_GIB}GiB ｜ SSD {SSD_UNALLOCATED_GB}GB（{SSD_UNALLOCATED_GB / SSD_POOL_GB:.1%}）｜ HDD {HDD_UNALLOCATED_GB}GB（{HDD_UNALLOCATED_GB / HDD_POOL_GB:.1%}）",
     40, 1200, 1680, 66, "#82b366", fill="#F3F8F1")
note("devPhysNote", "1", "• vCPU 共用宿主物理核与超线程，不承诺无调度等待；客户 80%–90% 为资源预算意向，最终配额由 IT 核定。\n"
     "• 磁盘用十进制 GB/TB、内存用 GiB；创建 VHDX 按字节换算。池余量用于文件系统、模板、管理及运行状态，不继续分配给业务；本表不授权在线缩盘。\n"
     f"• SSD 承载系统、元库、Kafka、检索、Doris 及临时目录；HDFS 使用 HDD 3×2000GB、副本2，60%水位理论逻辑约 {HDFS_LOGICAL_TB:.1f}TB（未扣文件系统/目录预留）。\n"
     "• 单宿主为单故障域，虚拟盘分开不等于物理隔离；Linux 服务分工不变。Windows 512GB 已含系统与应用，其四段名为资产/DNS标识。",
     40, 1285, 1680, 120, 12)

page_dev_phys = ('<diagram id="dev-phys" name="物理拓扑图-开发环境">'
                 '<mxGraphModel dx="1400" dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1780" pageHeight="1450" math="0" shadow="0">'
                 '<root><mxCell id="0" /><mxCell id="1" parent="0" />' + "".join(cells) + '</root></mxGraphModel></diagram>')

def physical_page(existing):
    diagram = ET.fromstring(existing)
    root = diagram.find("mxGraphModel/root")
    assert root is not None
    by_id = {cell.get("id"): cell for cell in root.findall("mxCell")}
    by_id["title1"].set("value", "重庆康明斯数据中台 — 新建集群物理拓扑图（17 台裸机 / 双机柜 / Doris BE 独立部署）")
    firewall = by_id["fw"].find("mxGeometry")
    assert firewall is not None
    for edge_id, source_id, entry_x, lane_y in (
        ("e1", "extOffice", 0.2, 165),
        ("e2", "extBiz", 0.5, 155),
        ("e3", "extHQ", 0.8, 175),
    ):
        link = by_id[edge_id]
        link.set("style", f"edgeStyle=orthogonalEdgeStyle;html=1;strokeWidth=2;strokeColor=#666666;exitX=0.5;exitY=1;entryX={entry_x};entryY=0;endArrow=none;")
        geometry = link.find("mxGeometry")
        source = by_id[source_id].find("mxGeometry")
        assert geometry is not None and source is not None
        geometry.clear()
        geometry.attrib.update({"relative": "1", "as": "geometry"})
        waypoints = ET.SubElement(geometry, "Array", {"as": "points"})
        start_x = float(source.get("x", "0")) + float(source.get("width", "0")) / 2
        end_x = float(firewall.get("x", "0")) + float(firewall.get("width", "0")) * entry_x
        for x in (start_x, end_x):
            ET.SubElement(waypoints, "mxPoint", {"x": str(x), "y": str(lane_y)})
    for cell in list(root):
        if cell.get("parent") in {"rackA", "rackB"}:
            root.remove(cell)
    racks = {
        "rackA": ["master-01", "util-01", "gw-01", "worker-01", "worker-02", "doris-01", "doris-03", "kafka-01", "kafka-03"],
        "rackB": ["master-02", "master-03", "util-02", "gw-02", "worker-03", "worker-04", "doris-02", "kafka-02"],
    }
    specs = {
        "master": ("32C/256G", "2×2TB NVMe RAID1", "#d5e8d4", "#82b366"),
        "util": ("32C/128G", "2×2TB NVMe 独立盘", "#fff2cc", "#d6b656"),
        "gw": ("32C/128G", "2×1TB SSD", "#dae8fc", "#6c8ebf"),
        "worker": ("32C/256G", "6×4TB SATA HDD JBOD", "#f8cecc", "#b85450"),
        "doris": ("32C/256G · Doris BE 独立", "2×2TB NVMe（查询缓存/临时数据）", "#ffe6cc", "#d79b00"),
        "kafka": ("16C/64G", "4×2TB SSD", "#e1d5e7", "#9673a6"),
    }
    for rack_id, names in racks.items():
        by_id[rack_id].set("value", f"机柜 Rack-{rack_id[-1]}（{len(names)} 节点）")
        by_id[rack_id].find("mxGeometry").set("height", str(45 + len(names) * 66 + 10))
        for i, name in enumerate(names):
            cpu, disk, fill, stroke = specs[name.rsplit("-", 1)[0]]
            label = f"datalake-prod-{name} ｜ {cpu} ｜ 2×25GbE\n系统 2×512GB SSD RAID1 ｜ {disk}"
            cell = ET.SubElement(root, "mxCell", {
                "id": f"{rack_id}-host-{i+1}", "parent": rack_id, "vertex": "1", "value": label,
                "style": f"{FONT}rounded=0;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};fontSize=12;",
            })
            ET.SubElement(cell, "mxGeometry", {"x": "15", "y": str(45 + i * 66), "width": "630", "height": "55", "as": "geometry"})
    by_id["lg4"].set("value", "Worker ×4（不含 Doris BE）")
    by_id["lg6"].set("value", "Doris BE×3 · 独立主机")
    by_id["lg8"].set("value", "每台双 25GbE 上联，1GbE 独立带外；PG×1 在 util-01；DS 控制服务各×1 在 util-02；SeaTunnel Master×1 在 gw-01。")
    by_id["legend"].find("mxGeometry").set("y", "1100")
    by_id["legend"].find("mxGeometry").set("height", "115")
    ET.indent(diagram, space="    ")
    return ET.tostring(diagram, encoding="unicode")


def validate_diagrams(xml):
    tree = ET.fromstring(xml)
    names = [d.get("name") for d in tree.findall("diagram")]
    assert len(names) == len(set(names)), "duplicate page name"
    for required in ("物理拓扑图-存算分离", "软件部署拓扑图-存算分离", "物理拓扑图-开发环境", "软件部署拓扑图-开发环境"):
        assert required in names, f"missing page: {required}"
    for diagram in tree.findall("diagram"):
        items = diagram.findall("mxGraphModel/root/mxCell")
        ids = {item.get("id") for item in items}
        assert len(ids) == len(items), f"duplicate id in {diagram.get('name')}"
        for cell in items:
            for attr in ("parent", "source", "target"):
                ref = cell.get(attr)
                assert not ref or ref in ids, f"missing {attr}: {ref}"
    software = tree.find("diagram[@id='soft-topo']")
    assert software is not None
    items = software.findall("mxGraphModel/root/mxCell")
    placements = {
        "DolphinScheduler · Master": {"ut2"},
        "DolphinScheduler · API Server": {"ut2"},
        "DolphinScheduler · Alert Server": {"ut2"},
        "SeaTunnel · Master": {"gw1"},
        "SeaTunnel · Web": {"ut2"},
        "PostgreSQL（单实例）": {"ut1"},
        "OpenMetadata · 采集任务": {"ut2"},
        "Doris · FE-": {"m1", "m2", "m3"},
    }
    worker_parents = {f"w{i}" for i in range(1, WORKER_COUNT + 1)}
    for prefix in ("DolphinScheduler · 执行 Worker", "SeaTunnel · Zeta Worker", "HDFS · DataNode",
                   "YARN · NodeManager", "Tez · AM / Task"):
        placements[prefix] = worker_parents
    for prefix, expected_parents in placements.items():
        matches = [c for c in items if c.get("value", "").startswith(prefix)]
        assert len(matches) == len(expected_parents), f"wrong role count: {prefix}"
        assert {c.get("parent") for c in matches} == expected_parents, f"wrong placement: {prefix}"
    be_chips = [c for c in items if "Doris · BE-" in c.get("value", "")]
    assert len(be_chips) == DORIS_BE_COUNT and {c.get("parent") for c in be_chips} == {"dorisZone"}, "Doris BE must form a standalone cluster zone"
    assert not any("Doris" in c.get("value", "") for c in items if c.get("parent") in worker_parents), "worker still hosts Doris role in separated page"
    for cell in items:
        label = cell.get("value", "")
        assert not re.search(r"Python|Superset|混部|Hue", label, re.I), f"excluded label: {label}"
        assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", label), f"IP in software page: {label}"
        assert not re.search(r"\b\d+\s*(?:GiB|MiB|GB|TB|GbE)\b", label), f"hardware spec in software page: {label}"
    web = next(c for c in items if c.get("value", "").startswith("SeaTunnel · Web"))
    assert "dashed=1" not in web.get("style", ""), "Web is a planned deployed service, not a deferred component"
    assert "元库：PostgreSQL" in web.get("value", ""), "Web PostgreSQL metadata store missing"
    assert not any(re.search(r"待适配|适配待验收|迁移|缩容|退役|已打通|项目方确认|用户确认|§", c.get("value", "")) for c in items), "non-customer-facing label"
    physical = tree.find("diagram[@id='phys-topo']")
    assert physical is not None
    hosts = [c for c in physical.findall(".//mxCell") if c.get("parent") in {"rackA", "rackB"}]
    assert len(hosts) == 14 + DORIS_BE_COUNT
    assert sum(c.get("parent") == "rackA" for c in hosts) == 9
    assert sum(c.get("parent") == "rackB" for c in hosts) == 8
    name_pattern = r"datalake-prod-(?:master|util|gw|worker|doris|kafka)-\d{2}"
    physical_names = {name for c in hosts for name in re.findall(name_pattern, c.get("value", ""))}
    software_names = {name for c in items for name in re.findall(name_pattern, c.get("value", ""))}
    assert len(physical_names) == 17 and physical_names == software_names, "host lists differ between pages"

    dev = tree.find("diagram[@id='dev-topo']")
    assert dev is not None
    dev_items = dev.findall("mxGraphModel/root/mxCell")
    dev_host_cells = [c for c in dev_items if c.get("value", "").startswith("datalake-dev-")]
    assert len(dev_host_cells) == len(DEV_VMS) == 8, "dev requires 7 Linux hosts plus 1 Windows VM"
    gw_hosts = [c for c in dev_host_cells if c.get("parent") == "devGwZone"]
    hdp_hosts = [c for c in dev_host_cells if c.get("parent") == "devHdpZone"]
    edge_hosts = [c for c in dev_host_cells if c.get("parent") == "devEdgeZone"]
    windows_hosts = [c for c in dev_host_cells if c.get("parent") == "devWinZone"]
    assert (len(gw_hosts), len(hdp_hosts), len(edge_hosts), len(windows_hosts)) == (1, 4, 2, 1), "dev groups must stay at 1 gateway + 4 HDP + 2 peripheral + 1 Windows"
    dev_counts = {"ZooKeeper-": 3, "HDFS · DataNode-": 3, "YARN · NodeManager-": 3,
                  "HDFS · NameNode": 1, "HDFS · SecondaryNameNode": 1,
                  "YARN · ResourceManager": 1, "YARN · Timeline": 1, "Ambari Server": 1,
                  "Hive · Metastore": 1, "Hive · HiveServer2": 1, "Kyuubi": 1, "Knox": 1,
                  "APISIX": 1, "PLC4X": 1, "数据 API 后端": 1,
                  "Spark · History": 1, "Flink · History": 1,
                  "Spark · Driver / Executor": 3, "Flink · JM / TM": 3, "Tez · AM / Task": 3,
                  "SeaTunnel · Master": 1, "SeaTunnel · Zeta Worker-": 3, "SeaTunnel · Web": 1,
                  "DolphinScheduler · Master / API / Alert": 1, "DolphinScheduler · 执行 Worker-": 2,
                  "Doris · FE": 1, "Doris · BE-": 3, "Kafka · Broker-": 1, "Kafka · Controller": 1,
                  "OpenMetadata · Server": 1, "OpenMetadata · 定时采集": 1,
                  "PostgreSQL（单实例": 1, "Ranger Admin": 1, "Prometheus": 1,
                  "Alertmanager": 1, "Elasticsearch": 1}
    for prefix, count in dev_counts.items():
        assert sum(c.get("value", "").startswith(prefix) for c in dev_items) == count, f"dev role count: {prefix}"
    dev_chips = [c for c in dev_items if c.get("parent", "") in {"devgw1", "devm1", "devw1", "devw2", "devw3", "devu0", "devu1"}]
    assert not any(re.search(r"keepalived|VIP|（主）|（备）|JournalNode|ZKFC|Hue", c.get("value", "")) for c in dev_chips), "HA-only or removed role in dev page"
    windows_chips = [c for c in dev_items if c.get("parent") == "devwin1"]
    assert not any(re.search(r"DataNode|NodeManager|ZooKeeper|Doris|SeaTunnel|Ambari", c.get("value", "")) for c in windows_chips), "Windows is not an HDP node"
    dev_phys = tree.find("diagram[@id='dev-phys']")
    assert dev_phys is not None
    phys_items = dev_phys.findall("mxGraphModel/root/mxCell")
    dev_name_pattern = r"datalake-dev-(?:gw|master|worker|util|win)-\d{2}"
    phys_names = {n for c in phys_items for n in re.findall(dev_name_pattern, c.get("value", ""))}
    soft_names = {n for c in dev_items for n in re.findall(dev_name_pattern, c.get("value", ""))}
    assert phys_names == soft_names == set(DEV_VM_BY_NAME), "dev host lists differ from the resource plan"
    for vm in DEV_VMS:
        vm_cells = [c for c in phys_items if c.get("value", "").startswith(vm.name + " ·")]
        assert len(vm_cells) == 1, f"missing resource card: {vm.name}"
        label = vm_cells[0].get("value", "")
        assert f"{vm.vcpu} vCPU / {vm.memory_gib}GiB" in label, f"CPU/memory mismatch: {vm.name}"
        assert f"{vm.system_ssd_gb}GB" in label, f"system disk mismatch: {vm.name}"
    assert not any(re.search(r"无超配|1\.4TB|虚拟化平台由甲方确定", c.get("value", "")) for c in phys_items), "obsolete dev resource claims"


content = TARGET.read_text(encoding="utf-8")
new_content = content
if not args.development_only:
    new_content, p = re.subn(r'<diagram\b[^>]*\bid="phys-topo"[^>]*>.*?</diagram>', lambda m: physical_page(m.group()), new_content, flags=re.S)
    assert p == 1, f"expect 1 phys-topo diagram, got {p}"
    new_content, n = re.subn(r'<diagram\b[^>]*\bid="soft-topo"[^>]*>.*?</diagram>', lambda _: page2, new_content, flags=re.S)
    assert n == 1, f"expect 1 soft-topo diagram, got {n}"
new_content, k = re.subn(r'<diagram\b[^>]*\bid="dev-phys"[^>]*>.*?</diagram>', lambda _: page_dev_phys, new_content, flags=re.S)
new_content, m = re.subn(r'<diagram\b[^>]*\bid="dev-topo"[^>]*>.*?</diagram>', lambda _: (page_dev if k else page_dev_phys + page_dev), new_content, flags=re.S)
if m == 0:
    new_content = new_content.replace("</mxfile>", (("" if k else page_dev_phys) + page_dev) + "</mxfile>")
validate_diagrams(new_content)
assert TARGET.read_text(encoding="utf-8") == content, "drawio changed while generating; reload and retry"
TARGET.write_text(new_content, encoding="utf-8")
print("updated dev physical/software pages: Hyper-V, 7 Linux + 1 Windows, 96 vCPU, 1120GiB; "
      + ("other pages preserved" if args.development_only else "production separated pages also regenerated"))
