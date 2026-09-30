"""资源池版（生产·超融合）资源：图纸和配置清单共用。磁盘十进制 GB，内存 GiB。"""
from dataclasses import dataclass


POOL_DATE = "2026-09-30"
POOL_VCPU = 140
POOL_MEMORY_GIB = 700
POOL_STORAGE_GB = 12000


@dataclass(frozen=True)
class PoolVM:
    name: str
    label: str
    group: str
    vcpu: int
    memory_gib: int
    system_gb: int
    data_gb: int
    disk_purpose: str
    services: str
    note: str

    @property
    def data_disk_label(self) -> str:
        if self.data_gb:
            return f"{self.data_gb}GB（{self.disk_purpose}）"
        return "不另配"


POOL_VMS = (
    PoolVM("datalake-prod-master-01", "管理节点-1", "管理节点", 10, 48, 150, 200,
           "NN/JN/ZK/FE 元数据", "NN（主）/RM（备）/ZKFC/ZK-1/JN-1/Doris FE-1",
           "HDFS/YARN 主备跨 master-01/02"),
    PoolVM("datalake-prod-master-02", "管理节点-2", "管理节点", 10, 48, 150, 200,
           "NN/JN/ZK/FE 元数据", "NN（备）/RM（主）/ZKFC/ZK-2/JN-2/Doris FE-2",
           "HDFS/YARN 主备跨 master-01/02"),
    PoolVM("datalake-prod-master-03", "管理节点-3", "管理节点", 10, 48, 150, 200,
           "ZK/JN/FE 元数据与历史", "ZK-3/JN-3/Doris FE-3/Spark·Flink History/Timeline",
           "仲裁第三票与历史服务"),
    PoolVM("datalake-prod-util-01", "平台服务-元库与监控", "平台服务", 8, 48, 150, 500,
           "元库/监控/日志/备份暂存", "Ambari+Metrics/PostgreSQL 单实例/Prometheus/Grafana/Alertmanager/PG 定时备份/rsyslog",
           "全部平台库在本机 PG"),
    PoolVM("datalake-prod-util-02", "平台服务-调度与治理", "平台服务", 8, 48, 150, 500,
           "调度/治理/检索索引", "DolphinScheduler Master·API·Alert（各×1）/SeaTunnel Web/OpenMetadata Server+采集/OpenSearch/Ranger·KMS/PG 异机备份目录",
           "PG 备份异机副本在本机"),
    PoolVM("datalake-prod-gw-01", "接入网关-1", "接入网关", 6, 32, 150, 100,
           "scratch/缓冲/日志", "HMS/HS2/Kyuubi/Knox/APISIX-1/keepalived（主）/SeaTunnel Master/PLC4X（主）/Spark Client",
           "入口 VIP 主"),
    PoolVM("datalake-prod-gw-02", "接入网关-2", "接入网关", 6, 32, 150, 100,
           "scratch/缓冲/日志", "HMS/HS2/Kyuubi/Knox/APISIX-2/keepalived（备）/数据 API 后端/PLC4X（冷备）/Spark Client",
           "入口 VIP 备"),
    PoolVM("datalake-prod-worker-01", "存算节点-1", "存算节点", 12, 64, 150, 1600,
           "HDFS/容器临时", "DN-1/NM-1/Spark·Flink·Tez（YARN 容器）/Zeta Worker-1/DolphinScheduler Worker-1",
           "不部署 Doris BE"),
    PoolVM("datalake-prod-worker-02", "存算节点-2", "存算节点", 12, 64, 150, 1600,
           "HDFS/容器临时", "DN-2/NM-2/Spark·Flink·Tez（YARN 容器）/Zeta Worker-2/DolphinScheduler Worker-2",
           "不部署 Doris BE"),
    PoolVM("datalake-prod-worker-03", "存算节点-3", "存算节点", 12, 64, 150, 1600,
           "HDFS/容器临时", "DN-3/NM-3/Spark·Flink·Tez（YARN 容器）/Zeta Worker-3/DolphinScheduler Worker-3",
           "不部署 Doris BE"),
    PoolVM("datalake-prod-doris-01", "Doris BE-1", "Doris BE", 10, 48, 150, 400,
           "查询缓存/临时数据", "Doris BE-1（独立）", "湖仓数据存 HDFS，BE 侧重计算与缓存"),
    PoolVM("datalake-prod-doris-02", "Doris BE-2", "Doris BE", 10, 48, 150, 400,
           "查询缓存/临时数据", "Doris BE-2（独立）", "湖仓数据存 HDFS，BE 侧重计算与缓存"),
    PoolVM("datalake-prod-doris-03", "Doris BE-3", "Doris BE", 10, 48, 150, 400,
           "查询缓存/临时数据", "Doris BE-3（独立）", "湖仓数据存 HDFS，BE 侧重计算与缓存"),
    PoolVM("datalake-prod-kafka-01", "消息队列-1", "消息队列", 4, 16, 150, 200,
           "Kafka 日志段", "Kafka Controller-1 + Broker-1（KRaft）", "三节点多数派"),
    PoolVM("datalake-prod-kafka-02", "消息队列-2", "消息队列", 4, 16, 150, 200,
           "Kafka 日志段", "Kafka Controller-2 + Broker-2（KRaft）", "三节点多数派"),
    PoolVM("datalake-prod-kafka-03", "消息队列-3", "消息队列", 4, 16, 150, 200,
           "Kafka 日志段", "Kafka Controller-3 + Broker-3（KRaft）", "三节点多数派"),
)
POOL_VM_BY_NAME = {vm.name: vm for vm in POOL_VMS}
POOL_TOTAL_VCPU = sum(vm.vcpu for vm in POOL_VMS)
POOL_TOTAL_MEMORY_GIB = sum(vm.memory_gib for vm in POOL_VMS)
POOL_SYSTEM_GB = sum(vm.system_gb for vm in POOL_VMS)
POOL_DATA_GB = sum(vm.data_gb for vm in POOL_VMS)
POOL_TOTAL_GB = POOL_SYSTEM_GB + POOL_DATA_GB
POOL_FREE_VCPU = POOL_VCPU - POOL_TOTAL_VCPU
POOL_FREE_MEMORY_GIB = POOL_MEMORY_GIB - POOL_TOTAL_MEMORY_GIB
POOL_FREE_GB = POOL_STORAGE_GB - POOL_TOTAL_GB
# 每 Worker 数据盘 1600GB：HDFS 约 1400 + 容器临时约 200；Doris BE 独立 VM 数据盘 400GB
HDFS_PER_WORKER_GB = 1400
POOL_HDFS_LOGICAL_TB = HDFS_PER_WORKER_GB * 3 / 1000 * 0.6 / 2

assert len(POOL_VMS) == len(POOL_VM_BY_NAME) == 16
assert all(vm.vcpu > 0 and vm.memory_gib > 0 and vm.system_gb == 150 for vm in POOL_VMS)
assert (POOL_TOTAL_VCPU, POOL_TOTAL_MEMORY_GIB, POOL_TOTAL_GB) == (136, 688, 10800)
assert POOL_TOTAL_VCPU <= POOL_VCPU
assert POOL_TOTAL_MEMORY_GIB <= POOL_MEMORY_GIB
assert POOL_FREE_GB >= POOL_STORAGE_GB * 0.1
counts = {}
for vm in POOL_VMS:
    counts[vm.group] = counts.get(vm.group, 0) + 1
assert counts == {"管理节点": 3, "平台服务": 2, "接入网关": 2, "存算节点": 3, "Doris BE": 3, "消息队列": 3}
