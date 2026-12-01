# 本地化云原生数据平台方案（K8s 路线）

> 约束：完全本地部署、全开源（Apache 2.0 系）

---

## 一、设计理念

以 Kubernetes 为统一底座，S3 对象存储 + Iceberg 为唯一数据底盘，计算全部无状态弹性化——用 2026 年的主航道技术建平台。

四条核心原则：

1. **存算分离是地基**：存储走 S3 协议（Apache Ozone），计算（Spark/Flink/Doris 计算组）无状态、随起随停。扩容 = 加白盒机器，不再有 DataNode 数据搬迁。
2. **Iceberg 是唯一表格式**：所有引擎读写同一份数据，元数据经 REST Catalog 统一。数据只有一份，消灭"数据在哪个引擎里"的问题。
3. **K8s 取代 YARN + Ambari**：部署 = Helm/Operator，监控 = Prometheus，HA/扩缩容 = 调度器职责。大数据组件、治理平台、API 服务、自研模块、未来的 AI 推理负载**全部跑在同一个底座上，用同一套运维体系管理**。
4. **协议洁癖**：核心组件全部 Apache 2.0，无 AGPL（MinIO）雷区，无私有发行版锁定，任何组件可独立升级替换。
5. **一次性到位**：目标形态第一天建成，不设"二期再补"的架构欠账——EC 纠删码、存算分离、统一元数据、SSO、入口 TLS 与敏感链路加密均自首日启用；后续只                   扩容不改架构。（加密采分层策略而非笼统"全链路 mTLS"，见第七章）

与 Ambari 路线的本质区别：

| | Ambari + Hadoop 路线 | 本方案（K8s 云原生） |
|---|---|---|
| 底座 | Ambari 管大数据组件，其余（治理/API/自研）体外散养 | K8s 统一管所有工作负载 |
| 存储 | HDFS 3 副本，仅 HDFS 协议 | Ozone EC RS(3,2) 首日启用（同容量省约 45% 磁盘），S3 + OFS 双协议 |
| 计算弹性 | YARN 队列级，静态 | Pod 级，在离线混部、按需伸缩 |
| 组件升级 | 绑定发行版整体升级 | 各组件独立 Helm 升级、可灰度可回滚 |
| Doris 形态 | 本地盘存算一体 | 存算分离模式，数据落对象存储，计算组按业务隔离 |
| 人才市场 | 存量大、增量萎缩 | 增量全在这边（云原生 + 大数据双技能） |

---

## 二、总体架构

```
┌─────────────────────────────────────────────────────────────────┐
│  应用与服务层    BI(Power BI/Superset) │ 数据API网关 │ 数据门户  │
├─────────────────────────────────────────────────────────────────┤
│  分析层          Apache Doris 4.1（存算分离模式，计算组×N）      │
├─────────────────────────────────────────────────────────────────┤
│  计算层(K8s)     Spark Operator(批) │ Flink Operator(流)         │
│                  Celeborn(remote shuffle) │ Kyuubi(SQL网关)      │
├─────────────────────────────────────────────────────────────────┤
│  表格式层        Apache Iceberg + REST Catalog(Gravitino)        │
├─────────────────────────────────────────────────────────────────┤
│  存储层          Apache Ozone（S3 + OFS 双接口，EC 纠删码）      │
├─────────────────────────────────────────────────────────────────┤
│  接入层          SeaTunnel(批/CDC) │ Flink CDC 3.x │ Kafka(KRaft)│
│                  PLC4X 工业网关(OPC UA/Modbus → JSON → Kafka)    │
├─────────────────────────────────────────────────────────────────┤
│  治理与支撑      OpenMetadata │ DolphinScheduler │ Keycloak(SSO) │
│                  Prometheus+Grafana+Loki │ Velero(备份)          │
├─────────────────────────────────────────────────────────────────┤
│  底座            Kubernetes(RKE2) │ ArgoCD(GitOps) │ Harbor(镜像)│
└─────────────────────────────────────────────────────────────────┘
```

数据流（流批一体，与 Ambari 方案语义等价）：

- **批**：SeaTunnel 定时抽取（JDBC/文件/API）→ Iceberg RAW 层 → Spark 加工 → Iceberg DWD/DWS → Doris 加速层
- **流**：Flink CDC 3.6 整库同步（YAML 配置即管道，schema 变更自动跟随）→ Kafka 缓冲 → Flink 清洗 → 双写 Iceberg（全量留存）+ Doris（实时查询）
- **查**：**查询路由纪律**——BI/看板/高并发点查/固定报表一律走 Doris（MySQL 协议）；Ad-hoc/大规模扫描/复杂 Join/数据工程走 Kyuubi → Spark SQL 直读 Iceberg。**绝不让 BI 查询直接打到 Spark**，也不让千万行级扫描压向 Doris——两条路径看到的是同一份数据

---

## 三、技术选型清单

全部 Apache 2.0 或同等宽松协议，可免费商用，无传染风险。**版本已逐一核实各项目官方 Release 页，为编写时最新稳定版；实施日应重新核对 patch 版本**：

| 层级 | 组件 | 版本（已核实） | 部署方式 | 功能定位 |
|---|---|---|---|---|
| 底座 | Kubernetes (RKE2) | v1.36.3+rke2r1（K8s 1.36.3） | 裸金属安装 | 统一编排、HA、资源隔离 |
| 底座 | ArgoCD | 3.5.1 | Helm | GitOps 持续交付，全部配置进 Git |
| 底座 | Harbor | 2.15.2 | Helm | 私有镜像仓库（离线环境必需） |
| 底座 | MetalLB + Ingress-NGINX | 随 RKE2 内置/部署日锁定 | Helm | 裸金属 LoadBalancer / 统一入口 |
| 存储 | Apache Ozone | 2.2.0 | 物理机部署（存储层不进 K8s） | S3+OFS 双协议对象存储，EC RS(3,2) |
| 存储 | OpenEBS LocalPV / TopoLVM | 部署日锁定 | Helm | K8s 有状态组件的本地盘供给 |
| 表格式 | Apache Iceberg | 1.11.0 | 库 | ACID 湖仓表格式、Time Travel、Schema 演进 |
| 元数据 | Apache Gravitino（轻量替代：Lakekeeper） | 1.3.0（已 1.x 毕业两个大版，含 Glue/视图/多级命名空间） | Helm | 统一元数据湖：Iceberg REST Catalog + 跨源联邦（MySQL/Doris/Kafka）+ Fileset 非表资产 + Databricks Unity Catalog 联邦挂载点 |
| 批计算 | Apache Spark + Spark Operator | 3.5.8（主力 LTS）/ 4.0.2（新作业） | Operator | 批 ETL、SQL 分析、主数据清洗 |
| Shuffle | Apache Celeborn | 0.7.0（发布未满月，求稳可退 0.6 线最新 patch） | Helm | Remote shuffle，executor 完全无状态 |
| 流计算 | Apache Flink + Flink K8s Operator | 1.20.5（LTS 末代 patch）/ Operator 1.15.0 | Operator | 实时清洗、CEP、AGV 解析 |
| CDC | Flink CDC | 3.6.0（适配 Flink 1.20.x） | Flink 作业 | MySQL/Oracle Binlog 整库同步 |
| 集成 | Apache SeaTunnel | 2.3.13 | K8s Job / Flink 引擎 | 离线批同步、文件/API 采集 |
| 消息 | Apache Kafka (KRaft) + Strimzi Operator | Kafka 4.3.1 + Strimzi 1.2.0（Strimzi 1.x 仅支持 Kafka 4.2/4.3） | Operator | 流缓冲总线，KRaft 无 ZooKeeper |
| OLAP | Apache Doris | 4.1.3（4.x 已是稳定线，存算分离成熟度较 3.0 时代大幅提升） | Doris Operator | 存算分离模式：FE×3 + 计算组，数据落 Ozone S3 |
| SQL 网关 | Apache Kyuubi | 1.12.0 | Helm | 多租户 JDBC 入口，BI/取数统一接 Spark |
| 调度 | Apache DolphinScheduler | 3.4.2 | Helm | DAG 调度、依赖、补数、告警 |
| 治理 | OpenMetadata | 1.13.3 | Helm | 元数据/血缘/质量/资产目录 |
| 认证 | Keycloak | 26.7.2 | Helm | 统一 SSO，对接 AD/LDAP，OIDC 发 token |
| 监控 | kube-prometheus-stack + Loki | 部署日锁定 Chart 版本 | Helm | 指标 + 日志 + 告警（邮件/钉钉/企微） |
| 备份 | Velero + Ozone 快照 | Velero 1.18.2 | Helm | K8s 资源与数据双备份 |
| API 网关 | Apache APISIX | 3.18.0 | Helm | 数据 API 全生命周期：限流/熔断/鉴权/审计，OIDC 对接 Keycloak |
| BI/SQL 工作台 | Apache Superset | 6.1.0 | Helm | 看板 + SQL Lab 在线取数（接 Doris/Kyuubi），兼容 Power BI 并存 |
| 元数据库 | PostgreSQL (CloudNativePG Operator) | PG 18.4 + CNPG 1.30.0 | Operator | 承载 DolphinScheduler/OpenMetadata/Keycloak/Superset 后端，主从 HA |

**特意不选的**

| 组件 | 理由 |
|---|---|
| HDFS / YARN / Ambari | 整层被 K8s + Ozone 取代；Ambari 2.7 栈已冻结，新栈实为私有发行版锁定 |
| MinIO | AGPLv3 + 2025 年社区版功能阉割、发布停滞，商用打包有法务风险 |
| Hive / HiveServer2 | 表格式职责归 Iceberg，SQL 入口归 Kyuubi/Doris，Hive 只剩历史包袱 |
| ZooKeeper | Kafka 走 KRaft；其余组件用 K8s 原生选主 |
| Ranger | 去 Hadoop 后主战场消失。权限体系定案且不再变更：Keycloak 统一认证 + Gravitino 元数据层授权 + Doris 内置 RBAC（行/列/脱敏）+ Kyuubi 多租户 + Ozone IAM，不引入 Ranger |

---

## 四、硬件与集群规划（一次到位：9 台物理机 + 3 台控制面虚机）

> 原则：存储与计算物理隔离（对齐"计算与 OLAP 仓隔离"的思路，但隔离线划在存/算之间，更彻底）；EC 纠删码自第一天启用，不走"先 3 副本后换 EC"的过渡态。

| 角色 | 数量 | 建议配置 | 承载 |
|---|---|---|---|
| K8s 控制面 | 3 台虚机（寄宿于计算节点或独立小机） | 8C/32G/SSD 500G | RKE2 Server（etcd 内置），反亲和分布在不同物理机 |
| 存储节点（Ozone） | 5 台 | 16C/64G/HDD 12×8T + NVMe 1T（元数据/缓存） | Ozone OM(HA×3)/SCM(HA×3)/DataNode，**EC RS(3,2) 首日启用**：容忍任意 2 节点故障，磁盘占用 167%（vs 3 副本 300%，同容量省约 45% 磁盘） |
| 计算工作节点 | 4 台 | 32C/128G/NVMe 2T（本地缓存盘） | Spark/Flink Pod、Doris 计算组、Kafka、Celeborn、治理与调度组件 |

要点：
- 控制面 3 台解决了 Ambari 方案"2 台管理节点放不下 ZK×3/JournalNode×3/FE×3"的拓扑硬伤——etcd 天然三节点，所有组件的 HA 由 K8s 保证。
- Doris 存算分离模式下计算组不落数据，节点故障秒级重调度；热数据靠计算组本地 NVMe 缓存保住查询延迟。
- 存储与计算独立扩容：数据涨了加存储节点，任务多了加计算节点，互不牵连。

### 4.1 计算节点内存预算表（硬约束，防超卖 OOM）

集群可用 4×128G=512G，按 GB/日量级定额分配，全部组件设 requests=limits 防驱逐雪崩：

| 组件 | 内存限额（集群总计） | 说明 |
|---|---|---|
| 系统/kubelet/控制面虚机预留 | 96G（每节点 24G） | 含 OS cache 余量 |
| Doris 计算组 | 64G（2×32G，反亲和） | GB/日两副本足够 |
| Kafka | 24G（3×8G，固定节点亲和+LocalPV） | 有状态，声明在案 |
| Flink（JM+TM 常驻） | 32G | 三条实时链路宽裕 |
| Spark（弹性，跑完即销） | 峰值 128G | 与其他余量分时复用 |
| Celeborn | 16G（2×8G） | 可摘除 |
| PG（CNPG 主从） | 16G（2×8G，WAL 与数据分盘） | 任务历史 90 天归档 |
| 治理/调度/门户（OM/DS/Keycloak/Superset/APISIX/Gravitino） | 48G | 各 4~12G 定额 |
| 监控日志（Prom/Loki/Grafana） | 24G | 保留 15 天热数据 |
| **合计常驻** | **≈320G + Spark 弹性 128G** | 总额内，留 64G 余量 |

**有状态组件声明清单**（固定节点亲和，不参与自由漂移）：Kafka、PG、Prometheus/Loki、Celeborn——"计算无状态"指 Spark/Flink/Doris 计算组，不指全部 Pod，不做过度宣传。

### 高可用清单

| 组件 | HA 机制 |
|---|---|
| K8s 控制面 | 3 节点 etcd Raft，API Server 多活 |
| Ozone | OM×3 Ratis(Raft)、SCM×3、数据 EC RS(3,2)（容任意 2 节点故障） |
| Kafka | KRaft Controller×3、分区 3 副本 min.insync=2 |
| Doris | FE Follower×3 Raft；计算组无状态多副本 |
| Flink | JobManager HA(K8s ConfigMap 选主) + Ozone 上的 checkpoint |
| DolphinScheduler / OpenMetadata / Keycloak | 多副本 Deployment + 后端 PG 主从（CloudNativePG Operator） |
| 全部无状态服务 | ReplicaSet ≥2 + Pod 反亲和 |

---

## 五、部署实施（GitOps 化，镜像安检 + 六阶段部署 + 分批验收）

与"Ambari 点鼠标装集群"对应的现代做法是**声明式部署**：全部集群状态定义在 Git 仓库中，ArgoCD 自动同步。可重建、可审计、可回滚，交付物就是 Git 仓库本身。实施节奏由三部分构成：离线镜像包制作与安检（与环境准备并行）→ 下表六阶段部署 → 分批次验收与调优缓冲；具体排期按项目规模与环境约束评估。

| 阶段 | 内容 | 交付物 |
|---|---|---|
| 1 基础环境 | OS 统一 **Ubuntu 24.04 LTS**（RKE2 验证矩阵内，支持至 2029；信创场景可换 openEuler 22.03 LTS）、内核参数、时间同步、离线镜像同步至 Harbor | 环境检查表 |
| 2 K8s 底座 | RKE2 三控制面 + 工作节点、MetalLB、Ingress、存储类、ArgoCD | 集群就绪报告 |
| 3 存储层 | Ozone 部署与 HA、S3 网关、桶规划（raw/dwd/dws/ckpt/backup）、基准测试 | 存储性能基线 |
| 4 数据引擎 | Strimzi Kafka、Spark/Flink Operator、Celeborn、Kyuubi、Gravitino、Doris Operator（存算分离接 Ozone S3） | 引擎冒烟测试记录 |
| 5 治理与安全 | OpenMetadata、DolphinScheduler、Keycloak 对接 AD、NetworkPolicy、TLS 全链路 | 安全基线报告 |
| 6 验收调优 | 端到端链路（CDC→Kafka→Flink→Iceberg/Doris）、HA 故障演练（杀节点/杀 Pod）、TPC-H 基线、监控大盘 | 环境验收报告 |

环境验收标准（示例基线，具体阈值按项目 SLA 调整）：

| 验收项 | 标准 |
|---|---|
| 组件健康 | 全部 Pod Running，ArgoCD 全绿 |
| HA 演练 | 任杀一台计算节点，业务 Pod ≤60s 重调度恢复；杀 Doris FE Leader ≤30s 选主；**杀任意 2 台存储节点，数据零丢失且可读**（EC 容错验收） |
| 存储性能 | Ozone S3 顺序写 ≥200MB/s/节点；Doris 单表聚合 ≤2s（TPC-H 基线） |
| 端到端延迟 | MySQL 写入 → Doris 可查 ≤5s |
| 安全 | AD SSO 生效、跨命名空间 NetworkPolicy 拦截、TLS 全覆盖、审计日志可查 |
| 可重建性 | **从空机器 + Git 仓库 + Harbor 镜像，一天内完整重建平台**（Ambari 路线做不到的验收项） |

### 5.1 实施顺序：架构一次到位 ≠ 组件同时上线

"一次性到位"约束的是**架构决策**（EC 首日启用、存算分离、Catalog 选型、权限模型——这些后补必返工）；组件上线则按依赖分三批串行，避免 26 个组件同时点火、故障定位无从下手：

| 批次 | 组件 | 目标 |
|---|---|---|
| 第一批：最小数据闭环 | RKE2/ArgoCD/Harbor + Ozone + Iceberg + **Gravitino** + Kafka + Flink(CDC) + Spark + Doris + PG + Keycloak + Prometheus | 采集→计算→存储→查询→认证→监控全链路走通。**Gravitino 必须在第一批**——Catalog 是第一张表建在哪的问题，后补 = 迁表返工 |
| 第二批：生产能力 | SeaTunnel + DolphinScheduler + OpenMetadata + Celeborn + Loki + Velero | 批量接入、调度、治理、备份就位 |
| 第三批：平台增强 | APISIX + Superset + 自研模块（API 管理/指标 UI/主数据） | 对外服务与门户体验 |

批次间隔以前一批验收通过为准；全部批次的 Helm/CR 声明第一天就全量进 Git——什么时候 apply 是施工节奏，长什么样子是架构定案。

---

## 六、典型业务场景实施示例（制造业三类常见链路）

### 场景一：测试台架数据采集（离线，周期性批量）
- SeaTunnel JDBC Source 读 MySQL 5 表 → Iceberg RAW（首次全量 + update_time 增量）
- DolphinScheduler Cron `0 0 */8 * * ?` 调度，失败重试 3 次 + 钉钉告警，支持手动补数
- 一致性：同步后自动跑行数 + checksum 对账任务，偏差 >0.01% 告警
- Doris 建 Iceberg Catalog 外表直查，热表物化为内表加速

### 场景二：MES 生产过程实时采集（CDC）
- Flink CDC 3.6 YAML 管道整库同步 5 表 → Kafka（3 副本）→ Flink → **双写 Iceberg + Doris**
- 一致性语义明确承诺：**端到端 Exactly-Once 到 Iceberg**（Flink checkpoint 两阶段提交）；**At-Least-Once + Unique Key 幂等到 Doris**（启用 Merge-on-Write，避免逻辑删除带来的幽灵数据）——两条链路语义分开写清，不含糊
- **双路径 SLA 分工（小文件防线）**：实时可见性由 Doris 路径承担（秒级）；Iceberg 路径 checkpoint 拉长到 **5 分钟**（GB/日量级下单 commit 仍仅 MB 级，日增文件数从 8640 降到 288）；DolphinScheduler 每日例行作业：Iceberg rewrite_data_files（小文件合并）+ expire_snapshots（快照保留 7 天）+ remove_orphan_files（周级）——三个治理作业与链路同日上线，不是事后补丁
- schema 变更（加列）由 CDC 3.6 自动同步，无需停管道

### 场景三：AGV 实时坐标解析（TXT/.map 文件）
- 轻量采集端（Filebeat/Vector）监控目录 → Kafka（一行一消息）
- Flink FlatMap 定制解析：TXT 正则提取时间戳/AGV_ID/X/Y/Z/速度；.map 按确认格式写反序列化器
- 写入 Doris Duplicate 表（分区=dthour，分桶=agv_id）供实时查询 + Grafana 轨迹可视化
- 生命周期：Doris 动态分区保 30 天热数据；全量明细同步落 Iceberg，历史查询走 Spark/Doris 外表——**冷热分层天然完成，无需额外归档作业**

---

## 七、数据治理与安全

- **元数据职责边界（避免双中心打架）**：**Gravitino 是引擎视角的 Catalog 真源**——Spark/Flink/Doris 访问数据时问它；**OpenMetadata 是治理视角的资产目录**——人找数据/看血缘/管质量时问它，其内容从 Gravitino 及各引擎**单向采集**而来。流向固定：Gravitino(访问层真源) → OpenMetadata(治理展示)，反向不成立，从制度上消灭"哪个系统才是元数据真源"的职责冲突
- **元数据/血缘/质量**：OpenMetadata 连接器覆盖 Doris/Kafka/Iceberg(经 REST Catalog)/DolphinScheduler；表级+列级血缘自动生成；Profiler + Test Suite 落完整性/唯一性/及时性等规则，失败经 Webhook 推钉钉/企微
- **数据标准/主数据**：此两项开源世界无完整方案，需自研模块（Spark 清洗 + 模糊匹配去重 + DolphinScheduler 审批流），部署为 K8s 上的普通服务——**自研模块与平台同底座同监控同发布流水线**，这是 K8s 路线的隐性红利
- **认证（账号与登录一次到位）**：Keycloak 对接 AD/LDAP（用户/组自动同步），全部入口统一走 AD 账号，一处禁用全线失效：

  | 入口 | 对接方式 |
  |---|---|
  | Superset / Grafana / OpenMetadata / ArgoCD / Harbor | 原生 OIDC 插件直连 Keycloak |
  | DolphinScheduler | OAuth2/SSO 登录对接 Keycloak |
  | Kyuubi（JDBC 取数） | LDAP 直连 AD，与页面端同一套账号 |
  | Doris（BI/JDBC） | LDAP 认证插件对接 AD，库表权限映射 AD 组 |
  | 数据 API（APISIX） | OIDC token / API Key，网关统一验签 |
  | K8s 集群本身 | kubectl OIDC 登录，运维操作同样走 AD 身份 |

- **授权**：Gravitino 在元数据层统一挂载授权策略；Doris 内置 RBAC（库/表/行/列 + 脱敏）覆盖分析侧；Kyuubi 多租户隔离取数侧；Ozone ACL/IAM 管桶级；K8s RBAC + NetworkPolicy 管平台侧——权限体系首日定案，无后补项
- **审计**：各组件审计日志统一进 Loki，不可篡改留存
- **加密（分层策略，拒绝过度承诺）**：首日启用——Ingress TLS 终结、数据库 JDBC TLS、Ozone S3 网关 TLS、Kafka 客户端 TLS、Ozone 静态加密；集群内引擎间/存储内部 mTLS 在内网物理隔离 + NetworkPolicy 前提下**按安全评估按需启用**（部分组件 OFS/Thrift 链路 TLS 成熟度不足，强行全开是实施陷阱）；证书由 cert-manager 内部 CA 签发，轮换告警接入监控

---

## 八、数据服务、指标管理与开发门户

### 8.1 数据服务（API 全生命周期）

- **API 全生命周期**：APISIX 网关（限流/熔断/IP 控制/鉴权/审计日志）+ 自研 API 管理服务（注册→开发→测试→发布→授权→监控→下线），与平台同底座同监控
- **五类 API**：指标 API = Doris 物化视图查询；明细/查询 API = Doris SQL / Kyuubi；文件 API = Ozone S3 预签名 URL；实时 API = Kafka 消费组订阅
- **事件驱动推送**：Flink CDC 变更事件 → Kafka → 规则匹配（Flink）→ Webhook/消息推送下游系统，支持每秒百次级
- **多协议**：JDBC/ODBC 大批量查询走 Doris（MySQL 协议）/ Kyuubi（Thrift）；OData/GraphQL 在 APISIX 后接协议转换服务（自研轻适配层）
- **BI 对接**：Power BI/任意 BI 通过 MySQL 协议直连 Doris；Superset 作为平台内置看板

### 8.2 指标管理

- **定义层**：原子/派生/复合指标、维度、口径说明统一登记在 OpenMetadata（Glossary + Metrics 实体），变更全程留痕
- **计算层**：指标 SQL 模板化管理（Git 版本化），YTD/MTD/同比/环比/占比/排名由 Doris 窗口函数 + 物化视图预计算，秒级响应
- **血缘与权限**：指标 SQL 自动解析血缘入 OpenMetadata；指标级权限走 Doris RBAC；指标服务经 8.1 的指标 API 输出
- 诚实说明：开源世界无开箱即用的完整指标平台，此处需要轻量自研（指标定义 UI + SQL 模板引擎），任何技术路线工作量相同

### 8.3 开发工作台与统一门户

- **在线 SQL 开发**：Superset SQL Lab（接 Doris + Kyuubi），语法检查/结果导出；SQL 脚本 Git 版本管理
- **可视化 ETL**：SeaTunnel Web 配置同步任务 + DolphinScheduler 拖拽式 DAG 编排
- **统一门户**：轻门户页（自研静态入口 + Keycloak SSO）聚合资产目录(OpenMetadata)/开发(DolphinScheduler/Superset)/监控(Grafana)/API 管理四大工作台，登录一次全线通行

---

## 九、与云端 Databricks 互通（原生联邦，无需导出中转）

本方案的互通是**原生的**，无需导出中转：

- **北向（本地 → Databricks）**：Databricks Unity Catalog 直接联邦挂载本地 **Iceberg REST Catalog**，经安全通道读 Ozone S3 端点——零拷贝、零格式转换（传统路线需导 Parquet 到 S3 兼容存储中转）
- **南向（Databricks → 本地）**：Delta Sharing 协议消费，Spark on K8s 作业落 Iceberg
- 传输 TLS 1.3，认证 OAuth2/Token；网络与数据出境合规需与相关 IT 治理方前置确认（这一点任何路线都绕不开）

---

## 十、监控运维、升级与团队要求

**监控覆盖矩阵（逐层无死角）**：

| 监控层 | 采集方式 | 关键指标 |
|---|---|---|
| 服务器 | node-exporter | CPU/内存/磁盘/网络/磁盘 SMART 健康 |
| K8s 平台 | kube-state-metrics + 事件 | Pod 重启/Pending、节点压力、etcd 健康 |
| 组件 | JMX exporter（Kafka/Flink/Spark）、Doris FE/BE 内置 Metrics、Ozone JMX、APISIX Prometheus 插件 | 吞吐/延迟/队列/连接数/查询 P99 |
| 任务 | DolphinScheduler 任务状态 + Flink checkpoint 指标 | 成功率、耗时、失败重试、checkpoint 时长 |
| 数据链路 | 时间戳探针 + Kafka consumer lag + 定时采集作业 | CDC 端到端延迟、积压条数、**每日数据增量（Ozone 桶容量/Doris 表行数）** |
| 数据质量 | OpenMetadata Test Suite 结果推 Prometheus | 质量分趋势、规则失败数 |
| 黑盒拨测 | Blackbox exporter | API 端点/Doris 查询/SSO 登录链路存活与响应时间 |
| 备份与证书 | Velero/快照任务状态 + 证书到期 exporter | 备份失败即告警、TLS 证书剩余天数 |

- **告警**：AlertManager 分级（P1 电话/短信级、P2 钉钉/企微、P3 邮件），支持值班轮换与静默窗口
- **大盘**：Grafana 分层（集群→组件→业务链路），首页一屏看健康度，对齐 Ambari 首页监控体验
- **日志**：Loki + Promtail 全组件日志集中检索，替代逐台机器翻日志；审计日志不可篡改留存
- **备份**：Velero 备 K8s 资源与配置；Ozone 快照 + 跨桶复制备数据；PG 逻辑备份；RPO<15min

**升级机制（后期演进的制度化保障）**：
- **组件级**：每个组件独立 Helm Chart 版本化，升级 = Git 改版本号提 PR → ArgoCD 同步；先升副本灰度验证，异常一键回滚（Git revert），升级历史即 Git 历史
- **引擎级**：Spark/Flink 多版本镜像可共存，新作业用新版、存量作业不动，逐作业迁移——Hadoop 发行版"全家桶一起升"的风险不存在
- **底座级**：K8s 按节点滚动升级（cordon/drain），业务 Pod 自动漂移零停机；Ozone 滚动重启 DataNode，EC 保证升级期间数据可读写
- **离线环境**：新版镜像经内网 Harbor 同步（离线镜像包导入），升级不依赖外网
- **数据兼容**：Iceberg 表格式向后兼容 + Schema 演进，引擎升级不动数据；各组件元数据库迁移脚本随 Chart 自动执行

**团队技能要求（本方案唯一的真实门槛）**：
- 需要 1~2 名具备 K8s 运维能力的工程师（或送培 CKA）
- 大数据开发技能（Spark/Flink/SQL）与 Hadoop 路线完全相同，无额外要求
- 缓解措施：交付时提供 Runbook（故障场景→操作步骤）、全部操作 GitOps 化（多数运维动作 = 改 Git 提 PR）、呵护期内定期联合值班带教

---

## 十一、风险与应对

| 风险 | 等级 | 应对 |
|---|---|---|
| 团队无 K8s 经验 | 高 | 送培 + Runbook + GitOps 降低日常操作门槛；呵护期带教 |
| Ozone 生产案例少于 HDFS | 中 | EC RS(3,2) 首日启用 + 验收阶段做拔盘/杀双节点数据完整性演练；另有 Iceberg 快照 + 跨桶备份兜底；Ozone 由 Hadoop 同源团队维护，运维心智接近 |
| Doris 存算分离模式较新 | 中 | 该模式自 Doris 3.x 起为官方主推方向，4.x 已大规模生产铺开；应急预案（非分期计划）：切回本地盘存算一体模式，架构其余部分不变 |
| 离线环境镜像管理复杂 | 低 | Harbor 私有仓库 + 镜像清单化，交付离线镜像包 |
| 自研模块（数据标准/主数据）工作量 | 中 | 开源生态共性缺口，任何技术路线都存在，非本路线新增；建议合同中单列里程碑 |
| Celeborn 本身是有状态组件 | 中 | "Executor 无状态 ≠ 平台无状态"——shuffle 状态转移到了 Celeborn，其磁盘/容量/HA/扩缩容需单独设计（多副本 + 专用 NVMe + shuffle 数据生命周期策略）；它始终可摘除，Spark 退回本地盘 shuffle 即可 | 

**兜底设计**：本方案所有数据资产（Iceberg 表 + Ozone S3）与计算底座解耦。极端情况下即使放弃 K8s 退回 YARN，或未来迁移公有云，**数据一字节不用动**——这是对业主方最实在的投资保护。

---

## 十二、方案对比总结（给决策者的一页纸）

| 维度 | Ambari + Hadoop 方案 | 本方案（K8s 云原生） |
|---|---|---|
| 技术生命周期 | 存量技术，社区萎缩，5 年内面临二次迁移 | 主航道技术，5~10 年演进路径清晰 |
| 磁盘成本 | 3 副本（300% 占用） | EC RS(3,2)（167% 占用），同容量省约 45% 磁盘 |
| 供应商锁定 | Ambari 新栈实为私有发行版，升级绑定乙方 | 全组件社区版 + Git 化配置，任何具备 K8s 能力的团队可接手 |
| 弹性与隔离 | 队列级 | Pod 级 + 计算组级，在离线混部 |
| 统一管控范围 | 仅大数据组件 | 大数据 + 治理 + API + 自研 + 未来 AI 负载 |
| Databricks 互通 | 导出中转 | Catalog 联邦原生互通 |
| 可重建性 | 依赖手工部署记录 | Git + 镜像仓库一天重建 |
| 团队上手 | 传统运维零门槛 | 需 K8s 技能（可送培补齐） |
| 短期交付风险 | 低 | 中（初期部署调优要求高） |

**结论**：如果只看短期交付，两条路线都能到终点；如果看 5 年 TCO 与技术延续性，K8s 路线在磁盘成本、人才供给、扩展空间、互通能力上全面占优，唯一代价是团队需要建立 K8s 能力——而这项能力本身就是企业数字化团队未来无论如何都要补的课。

---

## 十三、典型需求覆盖对照表（8 大模块逐项）

| 需求模块 | 本方案落地组件 | 覆盖度 |
|---|---|---|
| 数据集成与接入（全量/增量/CDC/文件/API/IIoT） | SeaTunnel（JDBC/文件/SFTP/HTTP）+ Flink CDC 3.6（MySQL/Oracle）+ Kafka + PLC4X | ✅ 完整 |
| 数据存储与计算（湖仓一体/批流/分层/冷热分离） | Ozone + Iceberg + Spark + Flink + Doris，RAW/DWD/DWS 分层，Doris 动态分区冷热 | ✅ 完整 |
| 数据治理（元数据/血缘/质量/资产） | OpenMetadata + Gravitino | ✅ 完整 |
| 数据治理（数据标准/主数据） | 自研模块（Spark 清洗 + DolphinScheduler 审批流） | ⚠️ 自研，两路线相同 |
| 数据开发与任务调度 | DolphinScheduler + SeaTunnel Web + Superset SQL Lab + Git | ✅ 完整 |
| 指标管理 | OpenMetadata 定义 + Doris 物化视图计算 + 轻量自研 UI | ⚠️ 轻自研，两路线相同 |
| 数据服务与共享（五类 API/事件推送/OData/GraphQL/BI） | APISIX + 自研 API 管理 + Kafka 事件推送 + Doris 多协议 | ✅ 完整 |
| 安全监管（SSO/RBAC/脱敏/审计/加密） | Keycloak(AD) + Gravitino/Doris RBAC + Loki 审计 + mTLS | ✅ 完整 |
| 运维监控（监控/告警/备份/灾备） | Prometheus + Grafana + Loki + Velero + Ozone 快照 | ✅ 完整 |
| 三大业务场景 | 第六章逐一落地 | ✅ 完整 |
| 多源系统接入（关系库 CDC/手工文件/API/远端数据湖） | Flink CDC(MySQL/Oracle LogMiner) / SeaTunnel(SFTP/HTTP) / Spark+Iceberg 读写远端湖 | ✅ 能力具备 |
| Databricks 互通 | Gravitino Iceberg REST 联邦 + Delta Sharing | ✅ 原生互通 |
| 非功能（99.9% 可用/延迟≤5s/并发/水平扩展） | 全 HA + EC 容 2 节点故障 + 存算独立扩容，验收标准见第五章 | ✅ 完整 |

两处 ⚠️（数据标准/主数据、指标 UI）是**开源世界本身的空白**，与选哪条技术路线无关——任何路线都靠自研补齐，且本方案的自研模块与平台同底座同监控同发布流水线，维护成本更低。

---

## 十六、方案评审结论与修正清单

组织了一轮内部技术评审（11 维度 30+ 条质询，逐条裁决）。裁决结果：**接受必改 20 条、降级处理 6 条、转商务 6 条、驳回 0 条**。已直接修入正文的：内存预算表（4.1）、小文件防线（场景二）、mTLS 分层策略（第七章）、实施节奏与分批验收（第五章）、Doris MoW（场景二）。其余接受项汇总如下，实施前必须逐条销项：

| # | 修正项 | 设计决策 |
|---|---|---|
| 1 | 冷启动顺序 | 整机房断电重启脚本化：存储物理机(Ozone OM→SCM→DN) → K8s 控制面 → 工作节点 → PG/Keycloak → Kafka → 引擎 → 门户；每步带 health check 门禁；写入 Runbook 并在验收阶段实演一次 |
| 2 | Ozone OM 元数据保护 | OM RocksDB 每日 checkpoint 备份至异节点 + 引擎侧访问超时/重试参数显式配置（fail-fast 而非无限 hang） |
| 3 | 版本兼容基线 | Iceberg 锁定 format v2，禁用 v3 特性直至全引擎支持；升级铁律：读引擎先升、写引擎后升；交付物含一页"引擎×表格式兼容矩阵"与升级回归清单 |
| 4 | 网络前置条件清单 | 与甲方网络部对齐并签字：内网 DNS 转发/ndots 策略、内网 NTP 源（时钟漂移 <1s）、MetalLB ARP 与交换机风暴控制的互掘验证（或改 BGP）、防火墙端口清单；**带宽规格：存算节点间万兆起步、同交换机低跳数、零丢包**（本架构网络风险是小请求延迟而非带宽——GB/日业务流量 <万兆的 1%，EC 写放大 1.67× 反而低于 HDFS 3 副本的 3×） |
| 5 | 审计不可篡改 | Loki 之外，审计日志每日归档至 Ozone 专用桶（只写账号 + 版本锁定）满足等保证据要求 |
| 6 | AD→Doris 权限同步 | 定时作业拉 AD 组差异自动生成 GRANT/REVOKE（离职自动回收），纳入第二批交付 |
| 7 | PG 运维基线 | WAL 与数据分盘；DolphinScheduler 任务历史 90 天归档策略；各服务独立 database + 独立连接池配额 |
| 8 | Gravitino 逃生门 | Catalog 后端用 PG（非 memory）+ 每日备份；故障时引擎可临时直连 Iceberg JDBC Catalog 只读逃生（预置配置模板随 Runbook 交付） |
| 9 | EC 恢复纪律 | 降级期间（任一节点故障未恢复）禁止一切计划内维护；recovery 限速配置防打满内网；GB/日量级下恢复实际分钟级，风险可控但纪律必须成文 |
| 10 | Runbook 交付标准 | 不少于 10 个具体故障剧本（含冷启动/Flink checkpoint 风暴/Doris OOM/PG 连接满/证书过期），step-by-step + 回滚点，验收时甲方运维照剧本实操通过才算交付 |

**转商务条款（技术文档不承诺、合同必须写）**：自研模块单列 SOW（含 UI 原型/验收标准/人天）、呵护期与驻场安排按项目商定、开源组件 SBOM + License 清单供甲方合规审查、Databricks 互通的数据出境安全评估由甲方法务前置发起、P0 事故响应 SLA 与责任界定。

**评审后的最终风险画像**：技术方向正确且在 GB/日规模下容量宽裕；真实风险集中在**人（团队 K8s 能力）、运营纪律（小文件/快照/权限的持续治理）、交付节奏（镜像安检与验收窗口）**三处——全部可用流程和合同手段封闭，无需改变架构。

---

## 附录A：组件集成边成熟度矩阵

26 个组件的真实数据通路只有 15 条集成边（Celeborn 只存本地盘 shuffle，与 Ozone 零接触）。逐边交底：

### 🟢 绿边（工业级大规模生产验证）

| 集成边 | 生产背书 |
|---|---|
| Spark ↔ Iceberg | Netflix/Apple/国内全部大厂 |
| Flink ↔ Iceberg | 字节/腾讯大规模生产 |
| Flink CDC ↔ MySQL/Kafka | 国内 CDC 事实标准 |
| Spark/Flink ↔ Celeborn | 阿里/网易/小米生产（阿里 EMR 内部件开源） |
| Spark/Flink ↔ Ozone（ofs:// 或 S3A） | Ozone 立身之本，Hadoop 社区亲儿子 |
| Doris ↔ Iceberg 外表（REST Catalog） | Doris 2.1 起官方主打场景 |
| Spark/Flink ↔ Gravitino（Iceberg REST） | 标准协议，引擎不感知后端 |
| Kafka ↔ Strimzi / 各 Operator ↔ K8s | CNCF 主流 |
| Keycloak/PG/Prometheus/ArgoCD 系 | 各自领域事实标准，与大数据无耦合 |

### 🟡 黄边（可行但生产案例少，验收必测，各有逃生门）

| # | 集成边 | 风险实质 | 逃生门 |
|---|---|---|---|
| 1 | **Doris 存算分离 ↔ Ozone S3 网关** | 全栈最薄弱边：Doris 官方测试对象为 S3/OSS/MinIO/HDFS，Ozone S3G 协议兼容约九成（multipart/ETag 历史坑），组合生产案例少；且社区反馈 Doris 存算分离对对象存储请求量级不小（数天可达千万级请求），S3G 高频小对象压力未知 | ① 换 ofs:// 走 HDFS 协议底座（更成熟）；② 切回本地盘存算一体（第十一章预案）；**专项测试见 poc/ozone-doris/** |
| 2 | Gravitino ↔ Doris（经 REST Catalog） | 双新组件组合案例少，但协议是标准 Iceberg REST | 引擎直连 Iceberg JDBC Catalog 只读逃生（第十六章 #8） |
| 3 | Ozone S3 网关自身 | 2.x S3G Phase 4 刚大改，新代码 | 验收跑 s3-tests 协议兼容套件 + 高频小对象压测基线 |

### 🔴 红边：无

无任何"发明创造式"的连接——最激进的黄边 1 也有官方支持的双协议通道。**黄边 1 的专项测试为合同验收项**：不通过则启用 ofs:// 路径，风险从"未知"变为"有预案的已知"。

---

## 十四、组件获取与离线部署流程

本地内网环境下，全部制品预先在外网准备机打包，经安全检查后导入内网——平台建设与后续升级共用同一条流水线。

### 14.1 三类制品的来源（全部免费公开渠道）

| 制品类型 | 官方渠道 | 国内加速（可选） |
|---|---|---|
| 容器镜像 | Docker Hub / quay.io / ghcr.io（各项目官方镜像：apache/doris、apache/seatunnel、flink、spark、bitnami 等） | m.daocloud.io、阿里云/华为云镜像仓代理 |
| Helm Chart / Operator | 各项目官方 Chart 仓（artifacthub.io 可检索） | Chart 体积小，直接 vendor 进 Git 仓，不依赖在线仓 |
| 二进制/安装包 | Apache 官方 dist（downloads.apache.org）、RKE2 GitHub Release（自带 airgap 包） | 清华 TUNA、阿里开源镜像站（Apache 全量同步） |

### 14.2 离线制品包制作流水线（外网准备机）

1. **清单化**：`images.lock`（镜像名+digest）/ `charts.lock` / `binaries.lock` 三份清单进 Git，版本变更即改清单提 PR，可审计可回溯
2. **拉取**：skopeo 按清单批量 `copy docker://… oci-archive:…`（免 Docker 守护进程，支持多架构）
3. **安检**：sha256 校验 + Trivy 扫描（高危 CVE 阻断入库）+ 镜像签名（cosign，可选）
4. **打包**：镜像 tar + Chart + 二进制 + OS rpm 依赖（createrepo 本地源）→ 单个离线包（首次约 30~50GB，升级增量包 GB 级）
5. **导入内网**：离线包经安全摆渡进内网 → skopeo 批量推 Harbor → Chart 入内网 Git → rpm 源挂内网 HTTP

### 14.3 首次部署与升级的同一条路

- **首次部署**：OS 装机（本地 rpm 源）→ RKE2 airgap 安装（官方自带离线 tarball）→ Harbor 先行拉起（docker-compose 或预置镜像）→ ArgoCD 指向内网 Git → 其余全部组件由 ArgoCD 按声明自动拉起（镜像全部指向内网 Harbor）
- **后续升级**：外网准备机更新清单 → 同一流水线出增量包 → 导入 Harbor → Git 改 Chart 版本号提 PR → ArgoCD 灰度同步——**升级不需要任何机器连外网**
- **可重建性保证**：内网 Git（全部声明）+ Harbor（全部镜像）+ 离线包归档 = 从零重建平台的全部依赖，与第五章"一天重建"验收项闭环

---

## 十五、AI 扩展集成设计（底座已就绪，加节点即启用）

> 原则：AI 不是外挂系统，是同底座上的新负载。本章为预留设计——平台建成后随时可启动，**不需要改动任何已有架构**。

### 15.1 三样地基已经存在

| AI 需要 | 平台已提供 |
|---|---|
| 算力编排 | K8s 加 GPU 节点池（NVIDIA gpu-operator），与数据负载同集群、独立 node pool + 资源配额隔离；DCGM 指标直接进现有 Prometheus |
| 训练/推理数据 | Iceberg 湖仓直读（Spark/Ray 原生支持），Time Travel 保证训练集可复现；语料/模型权重存 Ozone S3，Gravitino Fileset/Model Catalog 登记为资产 |
| 入口与安全 | 推理 API 走 APISIX 同一套鉴权/限流/审计；账号仍是 Keycloak/AD；模型部署走 ArgoCD 同一条 GitOps 流水线 |

对比 Ambari 路线：做 AI 需体外另建 GPU/K8s 环境，两套运维体系——本方案是同一张架构图上多画一列。

### 15.2 四类场景落地路径（按价值排序）

| 场景 | 技术组合 | 与数据平台的咬合点 |
|---|---|---|
| ChatBI / Text2SQL | 本地 LLM（vLLM + Qwen 系开源权重）+ Doris MySQL 协议执行 | **OpenMetadata 的表结构/字段注释/指标口径喂给 LLM 做 schema grounding**——治理质量直接决定 Text2SQL 准确率，治理投入的二次回报 |
| RAG 知识问答（设备手册/工艺文档/故障案例） | Embedding 服务 + 向量检索（Doris 向量索引或 Milvus）+ LLM | 语料入 Ozone，向量化管道 DolphinScheduler 编排，血缘进 OpenMetadata |
| 预测类 ML（预测性维护/质量预测） | Spark ML / Ray on K8s 训练 + MLflow 注册 + KServe 推理 | 特征直读 Iceberg DWS 层；Iceberg 快照 = 训练集版本化 |
| 云端模型协同 | Databricks 训练 → Delta Sharing/S3 下发权重 → 本地推理 | 数据不出厂、模型进厂，合规路径最短 |

### 15.3 增补清单（全部 Apache 2.0，Helm 装进现有集群）

NVIDIA gpu-operator（GPU 调度/监控）、vLLM（LLM 推理，OpenAI 兼容 API）、KServe（模型 Serving，弹性缩零）、MLflow（实验跟踪+模型注册）、Ray Operator（可选，分布式训练）、Milvus 或 Doris 向量索引（向量检索）。

硬件：按需增 1~2 台 GPU 节点（推理级 L20 起步可跑 32B 级模型），存储层零改动；模型权重按第十四章流水线当制品管理（进清单、过安检、入 Ozone/Harbor）。

mount -t cifs //10.177.19.34/AppSoft /mnt/share -o username=work

649IwWm%*Bi%





CCECSLSDMPGTW01 192.168.248.46  work   &FrtYMcuNXBW

CCECSLSDMPMGT01 192.168.248.47  work   649IwWm%*Bi%

CCECSLSDMPWRK01 192.168.248.48  work   d86jZCeyPP2J

CCECSLSDMPWRK02 192.168.248.49  work   wJCyJ3#ksGiQ

CCECSLSDMPWRK03 192.168.248.50  work   !$pjl7dwm*W$

CCECSLSDMPPLT01 192.168.248.51  work   uqofXRw#Ofkv

CCECSLSDMPMAG01 192.168.248.52  work   1I%lC3zLM%R5
