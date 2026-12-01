# 从 0 到 1 企业级 Cloud Native 大数据平台架构建议

## 1. 架构定位

本平台是一个从 0 到 1 建设的全新企业级大数据平台，不建议再以传统 HDP/HDFS/YARN 架构作为设计基线，而应直接采用 **Cloud Native Data Platform / Lakehouse** 思路。

核心设计原则：

- Kubernetes 负责计算编排、资源调度、服务治理和故障恢复。
- Ozone 负责独立的对象存储，不与 Kubernetes 生命周期强绑定。
- Iceberg 作为统一 Lakehouse 表格式。
- Spark 负责批处理，Flink 负责实时处理。
- Kafka 负责实时数据总线。
- Doris 负责高并发、低延迟 OLAP/BI 查询。
- Kyuubi + Spark 负责大规模、复杂和 Ad-hoc SQL。
- Gravitino 负责 Catalog / Metadata Access。
- OpenMetadata 负责数据资产治理、血缘、搜索和数据目录。
- Keycloak 负责统一身份认证。
- ArgoCD 负责 GitOps。
- Prometheus + Loki 负责可观测性。
- DolphinScheduler 负责 DAG、依赖、补数和告警。

---

## 2. 总体架构

```text
                         用户 / BI / 应用
                                │
                    ┌───────────┼───────────┐
                    ↓           ↓           ↓
                Superset      Doris       API
                    │                       │
                    │                    APISIX
                    │                       │
                    └───────────┬───────────┘
                                ↓
                       Iceberg Lakehouse
                                │
                          Gravitino
                                │
                                ↓
                         Apache Ozone
                        Object Storage
                                ↑
              ┌─────────────────┼─────────────────┐
              │                 │                 │
              ↓                 ↓                 ↓
            Spark             Flink           SeaTunnel
              │                 │                 │
              └─────────────────┼─────────────────┘
                                │
                              Kafka
                                │
                         MySQL / Oracle
```

底层平台：

```text
                         RKE2 Kubernetes
                                │
          ┌─────────────────────┼─────────────────────┐
          ↓                     ↓                     ↓
   Spark Operator        Flink K8s Operator       Strimzi
          │                     │                     │
       Spark                  Flink                  Kafka
          │                     │                     │
          └─────────────────────┼─────────────────────┘
                                │
                         Platform Services
                                │
       ┌────────────────────────┼────────────────────────┐
       ↓                        ↓                        ↓
    ArgoCD                   Harbor                  Keycloak
       ↓                        ↓                        ↓
    GitOps                  Registry                   SSO

       ┌────────────────────────┼────────────────────────┐
       ↓                        ↓                        ↓
 Prometheus/Loki          OpenMetadata            DolphinScheduler
  Monitoring/Logging       Governance                 Workflow
```

---

## 3. 为什么不采用传统 HDP/HDFS/YARN

传统 HDP：

```text
HDP
├── HDFS       → 存储
├── YARN       → 资源调度
├── Hive       → SQL
└── Spark      → 计算
```

现代架构：

```text
Kubernetes
├── Spark
├── Flink
├── Trino/Doris
└── Platform Services

Object Storage
├── Ozone
├── S3
└── ADLS

Lakehouse
├── Iceberg
└── Catalog
```

需要明确：

> Kubernetes 不是 HDFS 的直接替代品。

更准确的对应关系：

| 传统组件 | 新架构 |
|---|---|
| HDFS | Ozone / S3 / ADLS / Ceph |
| YARN | Kubernetes |
| NodeManager | Kubelet |
| YARN Container | Pod |
| ResourceManager | Kubernetes Scheduler |
| Spark on YARN | Spark on Kubernetes |
| Hive | Trino / Spark SQL / Lakehouse SQL |
| Hive Metastore | Catalog / REST Catalog |
| HDFS Block | Object |
| Hadoop Cluster | Kubernetes + Storage Platform |

---

## 4. 核心架构原则

### 4.1 计算与存储分离

推荐：

```text
Kubernetes
    │
    ├── Spark
    ├── Flink
    ├── Doris
    └── 其他计算服务
             │
             ↓
       Object Storage
             │
        Ozone / S3 / ADLS
```

优势：

- 计算资源可以独立扩缩容。
- 存储容量与计算资源解耦。
- Kubernetes 升级不会直接影响核心数据存储。
- 不需要因为存储容量增长而同步扩展计算节点。
- 不需要因为计算高峰而同步扩展存储节点。

---

## 5. Ozone 设计建议

Ozone 建议保持在 Kubernetes 外部，作为独立存储基础设施。

```text
Kubernetes
   │
   ├── Spark
   ├── Flink
   ├── Doris
   └── Trino/Kyuubi
          │
          ↓
        Ozone
          │
          ↓
    Parquet / Iceberg
```

原因：

- 存储层不应该与 K8s 生命周期强绑定。
- K8s 升级不应影响核心数据。
- K8s 故障不应直接导致数据存储不可用。
- Ozone 本身是一个独立的分布式存储系统，应独立设计容量、HA、网络和灾备。

当前方案中的 EC(6+3) 可以作为容量效率方案，但需要进一步做：

- 容量规划
- EC 与副本策略比较
- 小文件处理
- 网络带宽规划
- Ozone OM/SCM/服务 HA
- 磁盘故障恢复
- 快照和灾备
- S3/OFS 访问性能测试

---

## 6. Iceberg 作为 Lakehouse 核心表格式

推荐将核心数据统一沉淀为：

```text
Ozone
  ↓
Iceberg
  ↓
Bronze / Silver / Gold
```

Iceberg 提供：

- ACID
- Schema Evolution
- Partition Evolution
- Time Travel
- Snapshot
- 多计算引擎访问

建议重点验证：

```text
Spark
Flink
Doris
Kyuubi
Gravitino
Ozone
```

之间的兼容性。

---

## 7. Iceberg vs Delta 的考虑

由于平台不是 Databricks 专属平台，不建议一开始把平台强绑定到单一计算引擎。

如果目标是：

```text
Spark
Flink
Doris
Trino
BI
其他计算引擎
```

共同访问 Lakehouse 数据，则应该重点评估 Iceberg。

推荐优先考虑：

```text
Ozone
  +
Iceberg
  +
Catalog
```

而不是把平台设计成强依赖：

```text
某单一计算引擎
  +
Delta
```

---

## 8. Gravitino 与 OpenMetadata 的职责边界

两者不要定义成两个“元数据中心”。

### Gravitino

定位：

> Catalog / Metadata Access Layer

负责：

- Iceberg REST Catalog
- 多数据源 Catalog
- Fileset
- 跨源访问
- 数据访问入口

### OpenMetadata

定位：

> Data Governance / Data Asset Catalog

负责：

- 数据资产目录
- 数据发现
- 数据血缘
- 数据质量
- Owner
- Tag
- Description
- 数据搜索

建议：

```text
                    OpenMetadata
                         │
              数据资产 / 血缘 / 治理
                         │
                         ↓
                     Gravitino
                         │
                 Catalog / Metadata
                         │
                         ↓
                      Iceberg
                         │
                         ↓
                       Ozone
```

需要明确一个原则：

> OpenMetadata 是治理视角的元数据中心，Gravitino 是计算引擎访问数据时的 Catalog/Metadata 层。

避免出现“哪个系统才是真正的元数据源”的职责冲突。

---

## 9. Spark / Flink 版本策略

架构文档中不要写：

```text
Spark 3.5.x / 4.0
```

应该明确生产基线。

建议：

```text
Production Baseline
Spark 3.5.x

Spark 4.x
→ PoC / Compatibility Testing
→ 后续升级
```

需要重点验证：

- Iceberg
- Celeborn
- Spark Operator
- Ozone Connector
- Kyuubi
- JDBC
- Python
- Scala

Flink 同样需要把 Runtime 和 Operator 分开描述：

```text
Flink Runtime       1.20.x
Flink Kubernetes Operator   xxx
Flink CDC           3.3.x
```

不要把不同组件版本混写成：

```text
Flink 1.20.x / 1.10
```

---

## 10. Spark + Celeborn

采用 Remote Shuffle 是合理的。

传统：

```text
Spark Executor
     ↓
Local Disk
     ↓
Shuffle
```

目标：

```text
Spark Executor
     ↓
Celeborn
     ↓
Remote Shuffle
```

优势：

- Executor 更容易做弹性伸缩。
- Executor 本身更加无状态。
- Shuffle 数据与 Executor 生命周期解耦。

但必须注意：

> Executor 无状态不代表整个 Spark 平台无状态。

Celeborn 本身需要重点设计：

- HA
- 磁盘
- 容量
- 网络
- 故障恢复
- GC
- Shuffle 数据生命周期
- 扩缩容

---

## 11. Doris 与 Kyuubi + Spark 的职责边界

建议保留两套查询路径，但必须明确职责。

### Doris

主要用于：

- BI
- Dashboard
- 高并发查询
- 低延迟查询
- 固定模型
- 聚合分析
- 宽表查询

### Kyuubi + Spark

主要用于：

- Ad-hoc SQL
- 大规模扫描
- 复杂 Join
- 数据工程
- 大规模 ETL
- Lakehouse 数据分析

推荐：

```text
Power BI / Superset
       │
       ├────────────→ Doris
       │
       └────────────→ Kyuubi
                          │
                         Spark
                          │
                       Iceberg
                          │
                         Ozone
```

原则：

> 不要让所有 BI 查询都直接打到 Spark。

---

## 12. Kafka 设计

Kafka + Strimzi + KRaft 是合理方向。

核心链路：

```text
MySQL / Oracle
       │
       ↓
    CDC
       │
       ↓
     Kafka
       │
       ├────────→ Flink
       │
       └────────→ 其他消费者
```

第一期可以使用：

```text
Kafka
+
Strimzi
+
KRaft
```

如果后续 Kafka 成为平台级核心基础设施，需要重新评估是否应该独立于 K8s 生命周期。

重点关注：

- Broker HA
- Controller HA
- Disk
- Network
- Replication
- Recovery
- Topic 生命周期
- 数据保留策略

---

## 13. PostgreSQL / CloudNativePG

建议使用：

```text
CloudNativePG
       ↓
PostgreSQL
```

承载：

- DolphinScheduler
- OpenMetadata
- Keycloak
- Superset

至少做到数据库级逻辑隔离：

```text
PostgreSQL Cluster
├── database: keycloak
├── database: superset
├── database: dolphinscheduler
└── database: openmetadata
```

第一期不一定需要拆成多个 PostgreSQL Cluster。

后续根据 SLA 再决定是否拆分。

---

## 14. Keycloak 认证架构

推荐：

```text
AD / LDAP
    ↓
Keycloak
    ↓
OIDC
    ↓
Superset
APISIX
DolphinScheduler
OpenMetadata
其他平台服务
```

Keycloak 主要负责：

> Authentication / Identity

而不是负责所有数据权限。

---

## 15. 权限体系必须提前设计

未来用户访问一个 Iceberg 表，可能涉及：

```text
Keycloak
    ↓
身份认证
    ↓
OpenMetadata
    ↓
数据资产
    ↓
Gravitino
    ↓
Catalog
    ↓
Iceberg
    ↓
Ozone
```

因此必须提前定义：

### Authentication

由：

```text
Keycloak
```

负责。

### Authorization

由各数据系统结合自身 RBAC/ACL 负责。

不要试图让 Keycloak 单独解决所有数据权限问题。

---

## 16. 组件数量控制

当前方案组件较多，建议按优先级实施。

### P0：平台基础闭环

```text
RKE2
ArgoCD
Harbor
Ozone
Iceberg
Spark
Flink
Kafka
Doris
PostgreSQL
Keycloak
Prometheus
```

目标：

> 先把数据采集 → 计算 → 存储 → 查询 → 认证 → 监控完整跑通。

### P1：生产能力

```text
Gravitino
Celeborn
Flink CDC
SeaTunnel
DolphinScheduler
OpenMetadata
Loki
Velero
```

### P2：平台增强

```text
APISIX
Superset
```

不要第一阶段让所有组件同时上线。

---

## 17. 建议的 MVP 数据链路

第一版先实现一个完整闭环：

```text
业务数据源
    ↓
SeaTunnel / CDC
    ↓
Kafka（实时） / Job（离线）
    ↓
Spark / Flink
    ↓
Iceberg
    ↓
Ozone
    ↓
Doris / Kyuubi
    ↓
Superset / Power BI
```

其中：

```text
实时：
MySQL
 ↓
Flink CDC
 ↓
Kafka
 ↓
Flink
 ↓
Iceberg
 ↓
Ozone
```

离线：

```text
File / DB
 ↓
SeaTunnel
 ↓
Spark
 ↓
Iceberg
 ↓
Ozone
```

查询：

```text
BI
 ↓
Doris
```

复杂分析：

```text
Data Engineer
 ↓
Kyuubi
 ↓
Spark
 ↓
Iceberg
```

---

## 18. 平台最终职责划分

| 组件 | 核心职责 |
|---|---|
| RKE2 | K8s 底座 |
| ArgoCD | GitOps |
| Harbor | 镜像仓库 |
| MetalLB | 裸金属 LB |
| Ingress-NGINX | 入口 |
| Ozone | 对象存储 |
| OpenEBS / TopoLVM | K8s 本地盘 |
| Iceberg | Lakehouse 表格式 |
| Gravitino | Catalog / Metadata Access |
| Spark | 批计算 |
| Celeborn | Remote Shuffle |
| Flink | 实时计算 |
| Flink CDC | CDC |
| SeaTunnel | 数据集成 |
| Kafka | 消息总线 |
| Doris | OLAP / BI |
| Kyuubi | Spark SQL Gateway |
| DolphinScheduler | 工作流调度 |
| OpenMetadata | 数据治理 |
| Keycloak | 身份认证 |
| Prometheus | Metrics |
| Loki | Logs |
| Velero | K8s 资源备份 |
| APISIX | API Gateway |
| Superset | BI / SQL 工作台 |
| PostgreSQL | 平台元数据库 |

---

## 19. 最终推荐架构

平台的核心主线应该保持简单：

```text
                     RKE2 Kubernetes
                            │
       ┌────────────────────┼────────────────────┐
       │                    │                    │
   Batch Compute       Streaming Compute       Query
       │                    │                    │
     Spark                Flink                Doris
       │                    │                    │
       └────────────────────┼────────────────────┘
                            ↓
                     Iceberg Lakehouse
                            │
                         Gravitino
                            │
                            ↓
                         Ozone
                     Object Storage
```

旁路能力：

```text
Kafka
  ↓
实时数据入口

DolphinScheduler
  ↓
任务编排

Keycloak
  ↓
统一身份

OpenMetadata
  ↓
数据治理

Prometheus + Loki
  ↓
可观测性

ArgoCD
  ↓
GitOps

Harbor
  ↓
镜像管理
```

---

## 20. 最终架构判断

这套方案的定位不应该是：

> “用 K8s 替代 HDP。”

而应该定义为：

> **从 0 到 1 建设 Kubernetes-based Cloud Native Data Lakehouse Platform。**

核心技术路线：

```text
Kubernetes
    +
Spark / Flink
    +
Ozone
    +
Iceberg
    +
Kafka
    +
Doris
    +
Catalog
    +
Data Governance
```

其中最重要的不是继续增加组件，而是把以下内容设计清楚：

1. 数据流
2. 控制流
3. 网络流
4. 存储边界
5. 计算边界
6. Catalog 真源
7. 权限模型
8. HA 边界
9. 故障域
10. 数据备份与灾备
11. 容量规划
12. 组件升级策略

当前最大的架构风险不是“缺组件”，而是：

> **组件数量较多导致职责重叠、依赖复杂、故障域不清晰和运维成本过高。**

因此建议后续进入实施阶段时，优先围绕 **Ozone + Iceberg + Spark + Flink + Kafka + Doris + K8s** 建立最小数据闭环，再逐步增加治理、调度、API、BI 等平台能力。
