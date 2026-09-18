"""开发环境资源：图纸和配置清单共用，磁盘用十进制 GB，内存用 GiB。"""
from dataclasses import dataclass


RESOURCE_DATE = "2026-09-18"
HOST_CORES = 56
HOST_THREADS = 112
HOST_MEMORY_GIB = 1536
SSD_POOL_GB = 5600
HDD_POOL_GB = 7200
HOST_OS_SSD_GB = 150


@dataclass(frozen=True)
class DevVM:
    name: str
    label: str
    group: str
    vcpu: int
    memory_gib: int
    system_ssd_gb: int
    data_ssd_gb: int
    data_hdd_gb: int
    disk_purpose: str
    services: str
    note: str

    @property
    def data_disk_label(self) -> str:
        if self.data_hdd_gb:
            return f"HDD {self.data_hdd_gb}GB（HDFS）+ SSD {self.data_ssd_gb}GB（{self.disk_purpose}）"
        if self.data_ssd_gb:
            return f"SSD {self.data_ssd_gb}GB（{self.disk_purpose}）"
        return "不另配；512GB 已含系统与应用"


DEV_VMS = (
    DevVM("datalake-dev-gw-01", "接入网关", "接入网关", 8, 128, 100, 200, 0,
          "scratch/缓冲/日志", "HMS/HS2/Kyuubi/Knox/APISIX/SeaTunnel Master/提交客户端/PLC4X·数据API按需",
          "入口单实例；客户端任务计入本机预算"),
    DevVM("datalake-dev-master-01", "主控与管理", "HDP 核心集群", 8, 128, 100, 300, 0,
          "元数据/历史/管理", "Ambari/ZK-1/NN/RM/Spark·Flink History/Timeline",
          "NN/RM 单实例"),
    DevVM("datalake-dev-worker-01", "存算-1", "HDP 核心集群", 16, 192, 100, 400, 2000,
          "Doris/临时", "ZK-2/DN-1/NM-1/Doris BE-1/Zeta Worker-1/DolphinScheduler Worker-1",
          "Spark/Flink/Tez 经 YARN 容器运行"),
    DevVM("datalake-dev-worker-02", "存算-2", "HDP 核心集群", 16, 192, 100, 400, 2000,
          "Doris/临时", "ZK-3/DN-2/NM-2/Doris BE-2/Zeta Worker-2/DolphinScheduler Worker-2",
          "Spark/Flink/Tez 经 YARN 容器运行"),
    DevVM("datalake-dev-worker-03", "存算-3", "HDP 核心集群", 16, 192, 100, 400, 2000,
          "Doris/临时", "DN-3/NM-3/Doris BE-3/Zeta Worker-3/客户端与 Python 环境",
          "Spark/Flink/Tez 经 YARN 容器运行"),
    DevVM("datalake-dev-util-00", "平台服务", "外围服务", 8, 128, 100, 600, 0,
          "元库/监控/检查点/备份暂存", "PG/DolphinScheduler 控制/SeaTunnel Web/Ranger·KMS/监控告警/SNN",
          "全部平台库在本机 PG；日志及暂存分别限额"),
    DevVM("datalake-dev-util-01", "消息与分析治理", "外围服务", 8, 128, 100, 800, 0,
          "Kafka/检索索引/FE 元数据", "Doris FE/Kafka Controller+Broker/OpenMetadata/Elasticsearch 或 OpenSearch",
          "Kafka 单副本；搜索后端二选一"),
    DevVM("datalake-dev-win-01", "Windows 虚拟机", "Windows 独立 VM", 16, 32, 512, 0, 0,
          "系统与应用", "Windows（用途及版本另定，不部署 HDP 组件）",
          "四段名为资产/DNS标识；ComputerName 建议 dl-dev-win-01（≤15字符）"),
)
DEV_VM_BY_NAME = {vm.name: vm for vm in DEV_VMS}
TOTAL_VCPU = sum(vm.vcpu for vm in DEV_VMS)
TOTAL_MEMORY_GIB = sum(vm.memory_gib for vm in DEV_VMS)
VM_SYSTEM_SSD_GB = sum(vm.system_ssd_gb for vm in DEV_VMS)
VM_DATA_SSD_GB = sum(vm.data_ssd_gb for vm in DEV_VMS)
VM_SSD_GB = VM_SYSTEM_SSD_GB + VM_DATA_SSD_GB
VM_HDD_GB = sum(vm.data_hdd_gb for vm in DEV_VMS)
SSD_UNALLOCATED_GB = SSD_POOL_GB - HOST_OS_SSD_GB - VM_SSD_GB
HDD_UNALLOCATED_GB = HDD_POOL_GB - VM_HDD_GB
UNASSIGNED_MEMORY_GIB = HOST_MEMORY_GIB - TOTAL_MEMORY_GIB
HDFS_LOGICAL_TB = VM_HDD_GB / 1000 * 0.6 / 2

assert len(DEV_VMS) == len(DEV_VM_BY_NAME) == 8
assert all(vm.vcpu > 0 and vm.memory_gib > 0 and vm.system_ssd_gb > 0 for vm in DEV_VMS)
assert (TOTAL_VCPU, TOTAL_MEMORY_GIB, VM_SSD_GB, VM_HDD_GB) == (96, 1120, 4312, 6000)
assert SSD_UNALLOCATED_GB >= SSD_POOL_GB * 0.2
assert HDD_UNALLOCATED_GB >= HDD_POOL_GB * 0.1
assert TOTAL_MEMORY_GIB <= HOST_MEMORY_GIB * 0.8