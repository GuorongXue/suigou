# Databricks notebook source
# MAGIC %md
# MAGIC # 历史 Excel 初始数据验证（只读勘察）
# MAGIC 验证 landing-zone 下 initial_data 目录：**存在性 → 可列出 → 可读取 → 是合法 xlsx → sheet 组结构**。
# MAGIC 只读不写不删；逐级验证，哪级失败打印诊断就停。

# COMMAND ----------

BASE = "abfss://landing-zone@eclitscdpdatalaken301p.dfs.core.chinacloudapi.cn"
INITIAL = f"{BASE}/manual/invoice_intelligence_hub/initial_data"

# COMMAND ----------

# MAGIC %md ## 1. 容器与上级目录可达性（逐级下钻，定位权限/路径问题在哪一层）

# COMMAND ----------

for p in [BASE, f"{BASE}/manual", f"{BASE}/manual/invoice_intelligence_hub", INITIAL]:
    try:
        entries = dbutils.fs.ls(p)
        print(f"OK   {p}  ->  {len(entries)} 项")
    except Exception as e:
        msg = str(e).splitlines()[0][:200]
        kind = "权限不足(403/PERMISSION)" if any(k in str(e) for k in ("403", "PERMISSION", "AuthorizationPermissionMismatch")) \
            else "路径不存在(404/FileNotFound)" if any(k in str(e) for k in ("404", "FileNotFound", "does not exist")) \
            else "其他"
        print(f"FAIL {p}\n     [{kind}] {msg}")
        break

# COMMAND ----------

# MAGIC %md ## 2. initial_data 文件清单（名称/大小/修改时间）

# COMMAND ----------

import datetime

files = dbutils.fs.ls(INITIAL)
total = 0
print(f"{'文件名':<60} {'大小':>12} {'修改时间'}")
for f in sorted(files, key=lambda x: x.name):
    ts = datetime.datetime.fromtimestamp(f.modificationTime / 1000).strftime("%Y-%m-%d %H:%M") if f.modificationTime else "-"
    print(f"{f.name:<60} {f.size:>12,} {ts}")
    total += f.size
xlsx = [f for f in files if f.name.lower().endswith((".xlsx", ".xls"))]
print(f"\n合计 {len(files)} 项 / {total/1024/1024:.1f} MB；其中 Excel {len(xlsx)} 个")
assert files, "目录存在但为空——客户尚未上传"

# COMMAND ----------

# MAGIC %md ## 3. 可读性 + xlsx 魔数校验（取第一个 Excel 读前 4 字节，应为 PK\x03\x04）

# COMMAND ----------

probe = xlsx[0] if xlsx else files[0]
head = dbutils.fs.head(probe.path, 4)
raw = head.encode("latin-1", errors="replace")[:4] if isinstance(head, str) else head[:4]
print(f"探测文件: {probe.name}  前4字节: {raw!r}")
print("合法 xlsx(zip) 头" if raw[:2] == b"PK" else "警告: 非 zip 头——可能是 .xls 旧格式或非 Excel 文件，解析器需另行适配")

# COMMAND ----------

# MAGIC %md ## 4. sheet 组结构勘察（仅第一个文件：拷到本地临时目录读 sheet 名，不解析数据）

# COMMAND ----------

import os, tempfile, re
from openpyxl import load_workbook  # DBR runtime 自带

local = os.path.join(tempfile.mkdtemp(), probe.name)
dbutils.fs.cp(probe.path, f"file:{local}")
wb = load_workbook(local, read_only=True)
names = wb.sheetnames
print(f"{probe.name}: {len(names)} 个 sheet")
for n in names:
    print(" -", n)
groups = sorted({m.group(1) for n in names if (m := re.search(r"(\d+)\s*$", n))})
print(f"\n按尾号识别 sheet 组: {groups or '无数字尾号（与表头样例的组结构不同，解析器需核对）'}")
wb.close()
os.remove(local)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 结论登记（人工填写）
# MAGIC - [ ] 目录可达、文件 __ 个 / __ MB
# MAGIC - [ ] 全部为合法 xlsx（PK 头）
# MAGIC - [ ] sheet 组结构与表头样例 5 组一致 / 不一致（差异：__）
# MAGIC - [ ] 文件覆盖的 Entity 范围：__（对照 14 家 Company Code）
# MAGIC
# MAGIC 结果回传台账 06（R1/历史导入行）；若目录为空或权限失败 → 联系客户确认上传状态/UC external location 授权。
