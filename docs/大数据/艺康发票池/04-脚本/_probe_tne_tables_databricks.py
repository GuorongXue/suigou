# Databricks notebook source
# MAGIC %md
# MAGIC # T&E 五表实勘（只读）
# MAGIC 目的：真实表结构 vs 字典 v4.3 对账 + K2 四尾巴取证（updated_at 语义/同步频率线索/unique_key 构成）+ 占用输入字段枚举实测。
# MAGIC 纪律：只读；traveler_id_no 等敏感列只确认存在不取值；输出为紧凑文本，跑完全选复制即可。

# COMMAND ----------

CATALOG, SCHEMA = "cdp_dev", "stg"

# COMMAND ----------

# MAGIC %md ## 1. 定位五张表（模糊匹配防命名偏差）

# COMMAND ----------

tables = [r.tableName for r in spark.sql(f"SHOW TABLES IN {CATALOG}.{SCHEMA}").collect()]
KEYS = ["invoice", "report_header", "report_item", "matching", "attachment", "error_log"]
te = sorted(t for t in tables if ("te" in t.lower() or "concur" in t.lower()) and any(k in t.lower() for k in KEYS))
print(f"{CATALOG}.{SCHEMA} 共 {len(tables)} 表，疑似 T&E：")
for t in te:
    print(" -", t)

# COMMAND ----------

# MAGIC %md ## 2. 全列结构（列名/类型/注释）+ 行数

# COMMAND ----------

for t in te:
    full = f"{CATALOG}.{SCHEMA}.{t}"
    cols = spark.sql(f"DESCRIBE TABLE {full}").collect()
    cnt = spark.sql(f"SELECT COUNT(*) c FROM {full}").collect()[0].c
    print(f"\n===== {t}  ({cnt:,} 行, {len([c for c in cols if c.col_name and not c.col_name.startswith('#')])} 列) =====")
    for c in cols:
        if c.col_name and not c.col_name.startswith("#"):
            print(f"  {c.col_name:<36} {c.data_type:<16} {c.comment or ''}")

# COMMAND ----------

# MAGIC %md ## 3. 占用输入字段枚举实测（approval_status / payment_status 真实值分布）

# COMMAND ----------

inv = next((t for t in te if "invoice" in t.lower() and "match" not in t.lower()), None)
hdr = next((t for t in te if "report_header" in t.lower()), None)
for t, cols_to_probe in [(inv, ["approval_status", "payment_status", "invoice_type", "source_system"]),
                         (hdr, ["approval_status", "payment_status"])]:
    if not t:
        continue
    actual = [f.name for f in spark.table(f"{CATALOG}.{SCHEMA}.{t}").schema.fields]
    print(f"\n----- {t} -----")
    for col in cols_to_probe:
        hit = next((a for a in actual if a.lower() == col), None)
        if not hit:
            print(f"  {col}: (列不存在)")
            continue
        rows = spark.sql(f"SELECT {hit} v, COUNT(*) c FROM {CATALOG}.{SCHEMA}.{t} GROUP BY 1 ORDER BY c DESC LIMIT 20").collect()
        print(f"  {hit}: " + " | ".join(f"{r.v!r}×{r.c}" for r in rows))

# COMMAND ----------

# MAGIC %md ## 4. K2 尾巴取证：updated_at 时间分布（同步频率线索）+ unique_key 构成抽样

# COMMAND ----------

from pyspark.sql import functions as F

if inv:
    df = spark.table(f"{CATALOG}.{SCHEMA}.{inv}")
    names = {f.name.lower(): f.name for f in df.schema.fields}
    upd = next((names[n] for n in names if "updated_at" in n or "update_time" in n), None)
    if upd:
        print(spark.sql(f"SELECT MIN({upd}) mn, MAX({upd}) mx, COUNT(DISTINCT DATE({upd})) d FROM {CATALOG}.{SCHEMA}.{inv}").collect()[0])
        print("最近 10 个 " + upd + " 日期分布（判断同步节奏）：")
        for r in spark.sql(f"SELECT DATE({upd}) d, COUNT(*) c FROM {CATALOG}.{SCHEMA}.{inv} GROUP BY 1 ORDER BY d DESC LIMIT 10").collect():
            print(f"  {r.d}  {r.c}")
    uk = next((names[n] for n in names if "unique_key" in n), None)
    if uk:
        print(f"\n{uk} 构成抽样（长度分布 + 3 条样例，核实'代码+号码不含税号'）：")
        for r in spark.sql(f"SELECT LENGTH({uk}) l, COUNT(*) c FROM {CATALOG}.{SCHEMA}.{inv} GROUP BY 1 ORDER BY c DESC LIMIT 5").collect():
            print(f"  长度{r.l}: {r.c} 条")
        for r in spark.sql(f"SELECT {uk} FROM {CATALOG}.{SCHEMA}.{inv} WHERE {uk} IS NOT NULL LIMIT 3").collect():
            print("  例:", r[0])
    sens = [names[n] for n in names if "id_no" in n or "idcard" in n or "sfz" in n]
    print(f"\n敏感列存在性（只报名字不取值）: {sens or '未发现'}")

# COMMAND ----------

# MAGIC %md ## 5. matching 表粒度实测（1票1费/多票1费/1票多费 真实占比）

# COMMAND ----------

mt = next((t for t in te if "match" in t.lower()), None)
if mt:
    df = spark.table(f"{CATALOG}.{SCHEMA}.{mt}")
    names = {f.name.lower(): f.name for f in df.schema.fields}
    ik = next((names[n] for n in names if "invoice" in n and ("id" in n or "key" in n)), None)
    rk = next((names[n] for n in names if ("report" in n or "item" in n) and ("id" in n or "key" in n) and n != (ik or "").lower()), None)
    print(f"matching 表 {df.count():,} 行；invoice 键={ik}  费用键={rk}")
    if ik and rk:
        print("每张发票对应费用条数分布：")
        for r in df.groupBy(ik).count().groupBy("count").count().orderBy("count").limit(8).collect():
            print(f"  1票对{r[0]}费: {r[1]} 张")
        print("每条费用对应发票张数分布：")
        for r in df.groupBy(rk).count().groupBy("count").count().orderBy("count").limit(8).collect():
            print(f"  1费对{r[0]}票: {r[1]} 条")
