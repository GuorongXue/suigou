"""新增/更新资源池版两页（物理+软件），其余页面字节保持不变。"""
import base64
import io
import pathlib
import re
import sys
import xml.etree.ElementTree as ET

from _pool_resources import (
    POOL_DATE, POOL_FREE_GB, POOL_FREE_MEMORY_GIB, POOL_FREE_VCPU,
    POOL_HDFS_LOGICAL_TB, POOL_MEMORY_GIB, POOL_STORAGE_GB, POOL_TOTAL_GB,
    POOL_TOTAL_MEMORY_GIB, POOL_TOTAL_VCPU, POOL_VCPU, POOL_VM_BY_NAME, POOL_VMS,
)
from PIL import Image

sys.stdout.reconfigure(encoding="utf-8")
HERE = pathlib.Path(__file__).parent
LOGOS = HERE.parent / "logos"
TARGET = HERE / "康明斯数据中台-物理软件拓扑图.drawio"
FONT = "fontFamily=Microsoft YaHei;"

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

# ---------- 软件部署拓扑图-资源池版 ----------
cells.append(f'<mxCell id="titlePool" value="重庆康明斯数据中台 — 资源池版软件部署拓扑（超融合资源池 / 16 台 VM / Doris BE 独立）" style="{FONT}text;html=1;fontSize=26;fontStyle=1;align=center;" vertex="1" parent="1"><mxGeometry x="40" y="15" width="1700" height="40" as="geometry" /></mxCell>')

zone("plGwZone", "接入网关 ×2（SQL / REST / API、采集与提交入口，入口主备）", 40, 80, 1140, 575, "#dae8fc", "#6c8ebf", 24)
zone("plMasterZone", "管理节点 ×3 · HDFS / YARN 主控与 ZooKeeper、JournalNode、Doris FE", 40, 685, 1700, 420, "#d5e8d4", "#82b366", 30)
zone("plWorkerZone", "存算节点 ×3 · HDFS / YARN 存算（Spark / Flink / Tez 以 YARN 容器运行，不部署 Doris BE）", 40, 1135, 1700, 520, "#f8cecc", "#b85450", 24)
zone("plUtilZone", "平台服务 ×2（元库、调度控制、安全、监控告警、治理检索）", 40, 1685, 1140, 610, "#fff2cc", "#d6b656", 30)
zone("plKafkaZone", "消息队列 ×3（KRaft）", 1220, 1685, 520, 330, "#e1d5e7", "#9673a6", 30)
zone("plDorisZone", "Doris 独立集群 · BE ×3（FE 位于管理节点）", 1220, 2035, 520, 260, "#ffe6cc", "#d79b00", 30)

pool_hosts = [
    ("plgw1", "plGwZone", "datalake-prod-gw-01 · 接入网关-1", "#6c8ebf", 30, 55, [
        ("Hive · Metastore", "hive", False),
        ("Hive · HiveServer2", "hive", False),
        ("Kyuubi（SQL网关）", "apache", False),
        ("Knox（REST网关）", "apache", False),
        ("APISIX 网关-1", "apisix", False),
        ("keepalived（入口主）", None, False),
        ("SeaTunnel · Master（唯一）", "seatunnel", False),
        ("PLC4X 采集（主）", "plc4x", False),
        ("Spark Client（提交）", "spark", False),
    ]),
    ("plgw2", "plGwZone", "datalake-prod-gw-02 · 接入网关-2", "#6c8ebf", 585, 55, [
        ("Hive · Metastore", "hive", False),
        ("Hive · HiveServer2", "hive", False),
        ("Kyuubi（SQL网关）", "apache", False),
        ("Knox（REST网关）", "apache", False),
        ("APISIX 网关-2", "apisix", False),
        ("keepalived（入口备）", None, False),
        ("数据 API 后端（单实例）", None, False),
        ("PLC4X 采集（冷备）", "plc4x", False),
        ("Spark Client（提交）", "spark", False),
    ]),
    ("plm1", "plMasterZone", "datalake-prod-master-01 · 管理节点-1", "#82b366", 30, 55, [
        ("HDFS · NameNode（主）", "hadoop", False),
        ("YARN · ResourceMgr（备）", "hadoop", False),
        ("HDFS · ZKFC", "hadoop", False),
        ("ZooKeeper-1", "apache", False),
        ("HDFS · JournalNode-1", "hadoop", False),
        ("Doris · FE-1", "doris", False),
    ]),
    ("plm2", "plMasterZone", "datalake-prod-master-02 · 管理节点-2", "#82b366", 585, 55, [
        ("HDFS · NameNode（备）", "hadoop", False),
        ("YARN · ResourceMgr（主）", "hadoop", False),
        ("HDFS · ZKFC", "hadoop", False),
        ("ZooKeeper-2", "apache", False),
        ("HDFS · JournalNode-2", "hadoop", False),
        ("Doris · FE-2", "doris", False),
    ]),
    ("plm3", "plMasterZone", "datalake-prod-master-03 · 管理节点-3", "#82b366", 1140, 55, [
        ("ZooKeeper-3", "apache", False),
        ("HDFS · JournalNode-3", "hadoop", False),
        ("Doris · FE-3", "doris", False),
        ("Spark · History", "spark", False),
        ("Flink · History", "flink", False),
        ("YARN · Timeline", "hadoop", False),
    ]),
    ("plw1", "plWorkerZone", "datalake-prod-worker-01 · 存算节点-1", "#b85450", 30, 55, [
        ("HDFS · DataNode-1", "hadoop", False),
        ("YARN · NodeManager-1", "hadoop", False),
        ("Spark · Driver / Executor（YARN 容器）", "spark", False),
        ("Flink · JM / TM（YARN 容器）", "flink", False),
        ("Tez · AM / Task（YARN 容器）", "apache", False),
        ("SeaTunnel · Zeta Worker-1", "seatunnel", False),
        ("DolphinScheduler · 执行 Worker-1 / 作业客户端", "dolphinscheduler", False),
    ]),
    ("plw2", "plWorkerZone", "datalake-prod-worker-02 · 存算节点-2", "#b85450", 585, 55, [
        ("HDFS · DataNode-2", "hadoop", False),
        ("YARN · NodeManager-2", "hadoop", False),
        ("Spark · Driver / Executor（YARN 容器）", "spark", False),
        ("Flink · JM / TM（YARN 容器）", "flink", False),
        ("Tez · AM / Task（YARN 容器）", "apache", False),
        ("SeaTunnel · Zeta Worker-2", "seatunnel", False),
        ("DolphinScheduler · 执行 Worker-2 / 作业客户端", "dolphinscheduler", False),
    ]),
    ("plw3", "plWorkerZone", "datalake-prod-worker-03 · 存算节点-3", "#b85450", 1140, 55, [
        ("HDFS · DataNode-3", "hadoop", False),
        ("YARN · NodeManager-3", "hadoop", False),
        ("Spark · Driver / Executor（YARN 容器）", "spark", False),
        ("Flink · JM / TM（YARN 容器）", "flink", False),
        ("Tez · AM / Task（YARN 容器）", "apache", False),
        ("SeaTunnel · Zeta Worker-3", "seatunnel", False),
        ("DolphinScheduler · 执行 Worker-3 / 作业客户端", "dolphinscheduler", False),
    ]),
    ("plu1", "plUtilZone", "datalake-prod-util-01 · 元库与监控", "#d6b656", 30, 55, [
        ("Ambari Server + Metrics", "apache", False),
        ("PostgreSQL（单实例）", "postgresql", False),
        ("Prometheus（监控）", "prometheus", False),
        ("Grafana（大屏）", "grafana", False),
        ("Alertmanager（告警）", "prometheus", False),
        ("PG 定时备份", "postgresql", False),
        ("rsyslog（日志汇聚）", None, False),
    ]),
    ("plu2", "plUtilZone", "datalake-prod-util-02 · 调度与治理", "#d6b656", 585, 55, [
        ("DolphinScheduler · Master（唯一）", "dolphinscheduler", False),
        ("DolphinScheduler · API Server（唯一）", "dolphinscheduler", False),
        ("DolphinScheduler · Alert Server（唯一）", "dolphinscheduler", False),
        ("SeaTunnel · Web（唯一）\n元库：PostgreSQL", "seatunnel", False),
        ("OpenMetadata · Server", "openmetadata", False),
        ("OpenMetadata · 采集任务", "openmetadata", False),
        ("OpenSearch（检索）", "elasticsearch", False),
        ("Ranger（权限）", "apache", False),
        ("Ranger KMS（密钥）", "apache", False),
        ("PG 异机备份目录（非从库）", None, False),
    ]),
]
for cid, parent, name, stroke, hx, hy, comps in pool_hosts:
    height = 42 + len(comps) * 50 + 8
    host(cid, parent, name, hx, hy, 520, height, stroke)
    for j, (lbl, lg, dashed) in enumerate(comps):
        c_stroke = "#d79b00" if lg == "doris" else stroke
        chip(f"{cid}c{j}", cid, lbl, 15, 42 + j * 50, 490, 42, c_stroke, lg, dashed=dashed)
for i in range(3):
    chip(f"plk{i+1}", "plKafkaZone", f"datalake-prod-kafka-0{i+1}\nController + Broker（独立进程，同机）", 18, 52 + i * 70, 484, 58, "#9673a6", "kafka", fill="#FFFFFF")
note("plKafkaNote", "plKafkaZone", "JMX / kafka_exporter → Prometheus\n主题副本按需 1～3（三 Broker）", 18, 263, 484, 52)
for i in range(3):
    chip(f"pld{i+1}", "plDorisZone", f"datalake-prod-doris-0{i+1}\nDoris · BE-{i+1}（独立）", 18, 52 + i * 70, 484, 58, "#d79b00", "doris", fill="#FFFFFF")

note("plNote", "1", "资源池版边界（16 台 VM，组件与生产 17 台裸机版同集）：\n"
     "• 与 17 台存算分离版差异：Worker 4→3，Kafka 缩为小规格 VM；Doris BE 保持独立主机（VM×3），其余角色分布保持一致（NN/RM 主备、ZK/JN×3、FE×3、入口 keepalived 主备）。\n"
     "• HDFS 共 3 个 DataNode，副本数按 2 配置以适配 12TB 池容量；若资源池存储层无冗余保护或后续扩容，应将副本调整为 3 并重新核算容量。\n"
     "• 超融合同池的 VM 分布不等于物理故障隔离，反亲和/宿主分布需资源池管理方配置并确认；本图不承诺物理 HA。\n"
     "• 服务管理：SeaTunnel（Web / Master / Worker）纳入 Ambari；Kafka、PostgreSQL 等按独立方式管理。公共服务：node_exporter · chrony · rsyslog。", 40, 2330, 1700, 150)

page_pool_soft = ('<diagram id="pool-topo" name="软件部署拓扑图-资源池版">'
                  '<mxGraphModel dx="1400" dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1780" pageHeight="2530" math="0" shadow="0">'
                  '<root><mxCell id="0" /><mxCell id="1" parent="0" />' + "".join(cells) + '</root></mxGraphModel></diagram>')

# ---------- 物理拓扑图-资源池版 ----------
cells = []
cells.append(f'<mxCell id="titlePoolPhys" value="重庆康明斯数据中台 — 资源池版资源分配（超融合资源池 / 16 台 VM）" style="{FONT}text;html=1;fontSize=26;fontStyle=1;align=center;" vertex="1" parent="1"><mxGeometry x="40" y="15" width="1700" height="50" as="geometry" /></mxCell>')
chip("plPoolBox", "1", f"超融合资源池（甲方提供，{POOL_DATE} 口径）｜可用 vCPU {POOL_VCPU} ｜ 内存 {POOL_MEMORY_GIB}GiB ｜ 存储 {POOL_STORAGE_GB / 1000:g}TB（单一存储池，含系统盘）\n"
     "宿主规格、存储冗余级别与超分策略由资源池管理方提供；VM 反亲和 / 宿主分布需另行确认", 140, 85, 1500, 70, "#666666", fill="#F5F5F5")
chip("plNet", "1", "生产 VLAN · 固定主机名 / IP / DNS / NTP 由客户 IT 提供", 240, 175, 1300, 45, "#6c8ebf", fill="#EDF2FA")

zone("plPhysGw", "接入网关 VM ×2", 40, 250, 1130, 220, "#dae8fc", "#6c8ebf", 24)
zone("plPhysMaster", "管理节点 VM ×3", 40, 500, 1700, 220, "#d5e8d4", "#82b366", 30)
zone("plPhysWorker", "存算节点 VM ×3（不含 Doris BE）", 40, 750, 1700, 220, "#f8cecc", "#b85450", 24)
zone("plPhysDoris", "Doris BE 独立 VM ×3", 40, 1000, 1700, 220, "#ffe6cc", "#d79b00", 30)
zone("plPhysUtil", "平台服务 VM ×2", 40, 1250, 1130, 220, "#fff2cc", "#d6b656", 30)
zone("plPhysKafka", "消息队列 VM ×3", 40, 1500, 1700, 220, "#e1d5e7", "#9673a6", 30)

pool_specs = [
    ("plpgw1", "plPhysGw", "datalake-prod-gw-01", "#6c8ebf", 30, 60),
    ("plpgw2", "plPhysGw", "datalake-prod-gw-02", "#6c8ebf", 585, 60),
    ("plpm1", "plPhysMaster", "datalake-prod-master-01", "#82b366", 30, 60),
    ("plpm2", "plPhysMaster", "datalake-prod-master-02", "#82b366", 585, 60),
    ("plpm3", "plPhysMaster", "datalake-prod-master-03", "#82b366", 1140, 60),
    ("plpw1", "plPhysWorker", "datalake-prod-worker-01", "#b85450", 30, 60),
    ("plpw2", "plPhysWorker", "datalake-prod-worker-02", "#b85450", 585, 60),
    ("plpw3", "plPhysWorker", "datalake-prod-worker-03", "#b85450", 1140, 60),
    ("plpd1", "plPhysDoris", "datalake-prod-doris-01", "#d79b00", 30, 60),
    ("plpd2", "plPhysDoris", "datalake-prod-doris-02", "#d79b00", 585, 60),
    ("plpd3", "plPhysDoris", "datalake-prod-doris-03", "#d79b00", 1140, 60),
    ("plpu1", "plPhysUtil", "datalake-prod-util-01", "#d6b656", 30, 60),
    ("plpu2", "plPhysUtil", "datalake-prod-util-02", "#d6b656", 585, 60),
    ("plpk1", "plPhysKafka", "datalake-prod-kafka-01", "#9673a6", 30, 60),
    ("plpk2", "plPhysKafka", "datalake-prod-kafka-02", "#9673a6", 585, 60),
    ("plpk3", "plPhysKafka", "datalake-prod-kafka-03", "#9673a6", 1140, 60),
]
for cid, parent, name, stroke, px, py in pool_specs:
    vm = POOL_VM_BY_NAME[name]
    description = (f"{name} · {vm.label}\n{vm.vcpu} vCPU / {vm.memory_gib}GiB ｜ 系统盘 {vm.system_gb}GB\n"
                   f"数据盘 {vm.data_disk_label}")
    chip(cid, parent, description, px, py, 520, 120, stroke, fill="#FFFFFF")

chip("plTotals", "1", f"VM 合计：16 台 / {POOL_TOTAL_VCPU} vCPU / {POOL_TOTAL_MEMORY_GIB}GiB ｜ 存储 {POOL_TOTAL_GB}GB（系统盘+数据盘）\n"
     f"池内余量：vCPU {POOL_FREE_VCPU} ｜ 内存 {POOL_FREE_MEMORY_GIB}GiB ｜ 存储 {POOL_FREE_GB}GB（{POOL_FREE_GB / POOL_STORAGE_GB:.1%}）",
     40, 1760, 1700, 66, "#82b366", fill="#F3F8F1")
note("plPhysNote", "1", "• 磁盘用十进制 GB/TB、内存用 GiB；vCPU 与宿主物理核的配比及超分策略由资源池管理方核定，不承诺无调度等待。全部 VM 系统盘 150GB。\n"
     f"• 每台存算节点数据盘 1600GB = HDFS 约 1400GB + 容器临时约 200GB；Doris BE 独立 VM 数据盘 400GB（查询缓存/临时数据，湖仓数据存 HDFS）；HDFS 3×1400GB、副本 2、60% 水位理论逻辑约 {POOL_HDFS_LOGICAL_TB:.2f}TB（未扣文件系统/目录预留）。\n"
     "• 池内余量用于快照、模板与运行开销，不再分配给业务 VM；容量按业务增长向资源池方申请扩容。\n"
     "• 本页为按资源池申请资源的口径；角色与组件分布见「软件部署拓扑图-资源池版」。", 40, 1845, 1700, 120, 12)

page_pool_phys = ('<diagram id="pool-phys" name="物理拓扑图-资源池版">'
                  '<mxGraphModel dx="1400" dy="900" grid="1" gridSize="10" guides="1" tooltips="1" connect="1" arrows="1" fold="1" page="1" pageScale="1" pageWidth="1780" pageHeight="2040" math="0" shadow="0">'
                  '<root><mxCell id="0" /><mxCell id="1" parent="0" />' + "".join(cells) + '</root></mxGraphModel></diagram>')


def validate(xml):
    tree = ET.fromstring(xml)
    names = [d.get("name") for d in tree.findall("diagram")]
    assert len(names) == len(set(names)), "duplicate page name"
    for required in ("物理拓扑图-资源池版", "软件部署拓扑图-资源池版"):
        assert required in names, f"missing page: {required}"
    for diagram in tree.findall("diagram"):
        items = diagram.findall("mxGraphModel/root/mxCell")
        ids = {item.get("id") for item in items}
        assert len(ids) == len(items), f"duplicate id in {diagram.get('name')}"
        for cell in items:
            for attr in ("parent", "source", "target"):
                ref = cell.get(attr)
                assert not ref or ref in ids, f"missing {attr}: {ref}"
    soft = tree.find("diagram[@id='pool-topo']")
    phys = tree.find("diagram[@id='pool-phys']")
    assert soft is not None and phys is not None
    soft_items = soft.findall("mxGraphModel/root/mxCell")
    phys_items = phys.findall("mxGraphModel/root/mxCell")
    pattern = r"datalake-prod-(?:master|util|gw|worker|doris|kafka)-\d{2}"
    soft_names = {n for c in soft_items for n in re.findall(pattern, c.get("value", ""))}
    phys_names = {n for c in phys_items for n in re.findall(pattern, c.get("value", ""))}
    assert soft_names == phys_names == set(POOL_VM_BY_NAME), "host lists differ from the resource plan"
    worker_parents = {"plw1", "plw2", "plw3"}
    be_chips = [c for c in soft_items if "Doris · BE-" in c.get("value", "")]
    assert len(be_chips) == 3 and {c.get("parent") for c in be_chips} == {"plDorisZone"}, "Doris BE must form a standalone zone"
    assert not any("Doris" in c.get("value", "") for c in soft_items if c.get("parent") in worker_parents), "worker must not host Doris roles"
    fe_chips = [c for c in soft_items if c.get("value", "").startswith("Doris · FE-")]
    assert len(fe_chips) == 3 and {c.get("parent") for c in fe_chips} == {"plm1", "plm2", "plm3"}
    counts = {"HDFS · DataNode-": 3, "YARN · NodeManager-": 3, "ZooKeeper-": 3, "HDFS · JournalNode-": 3,
              "HDFS · NameNode": 2, "YARN · ResourceMgr": 2, "Kyuubi": 2, "Knox": 2, "APISIX": 2,
              "keepalived": 2, "Hive · Metastore": 2, "Hive · HiveServer2": 2,
              "SeaTunnel · Master": 1, "SeaTunnel · Web": 1, "SeaTunnel · Zeta Worker-": 3,
              "DolphinScheduler · Master": 1, "DolphinScheduler · API Server": 1,
              "DolphinScheduler · Alert Server": 1, "DolphinScheduler · 执行 Worker-": 3,
              "PostgreSQL（单实例）": 1, "OpenMetadata · Server": 1, "OpenMetadata · 采集任务": 1,
              "OpenSearch": 1, "Ranger（权限）": 1, "Ranger KMS": 1}
    for prefix, count in counts.items():
        assert sum(c.get("value", "").startswith(prefix) for c in soft_items) == count, f"role count: {prefix}"
    for cell in soft_items:
        label = cell.get("value", "")
        assert not re.search(r"Hue|Superset|SecondaryNameNode", label), f"excluded label: {label}"
        assert not re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", label), f"IP in software page: {label}"
    for vm in POOL_VMS:
        vm_cells = [c for c in phys_items if c.get("value", "").startswith(vm.name + " ·")]
        assert len(vm_cells) == 1, f"missing resource card: {vm.name}"
        label = vm_cells[0].get("value", "")
        assert f"{vm.vcpu} vCPU / {vm.memory_gib}GiB" in label, f"CPU/memory mismatch: {vm.name}"
        assert f"系统盘 {vm.system_gb}GB" in label, f"system disk mismatch: {vm.name}"
    totals = next(c for c in phys_items if c.get("id") == "plTotals")
    assert f"{POOL_TOTAL_VCPU} vCPU / {POOL_TOTAL_MEMORY_GIB}GiB" in totals.get("value", "")


content = TARGET.read_text(encoding="utf-8")
new_content, k = re.subn(r'<diagram\b[^>]*\bid="pool-phys"[^>]*>.*?</diagram>', lambda _: page_pool_phys, content, flags=re.S)
new_content, m = re.subn(r'<diagram\b[^>]*\bid="pool-topo"[^>]*>.*?</diagram>', lambda _: page_pool_soft, new_content, flags=re.S)
if m == 0:
    new_content = new_content.replace("</mxfile>", (("" if k else page_pool_phys) + page_pool_soft) + "</mxfile>")
untouched = re.sub(r'<diagram\b[^>]*\bid="pool-(?:phys|topo)"[^>]*>.*?</diagram>', "", new_content, flags=re.S)
untouched_old = re.sub(r'<diagram\b[^>]*\bid="pool-(?:phys|topo)"[^>]*>.*?</diagram>', "", content, flags=re.S)
assert untouched == untouched_old, "non-pool pages must stay byte-identical"
validate(new_content)
assert TARGET.read_text(encoding="utf-8") == content, "drawio changed while generating; reload and retry"
TARGET.write_text(new_content, encoding="utf-8")
print(f"updated pool pages: 16 VMs, {POOL_TOTAL_VCPU}/{POOL_VCPU} vCPU, {POOL_TOTAL_MEMORY_GIB}/{POOL_MEMORY_GIB}GiB, {POOL_TOTAL_GB}/{POOL_STORAGE_GB}GB")
