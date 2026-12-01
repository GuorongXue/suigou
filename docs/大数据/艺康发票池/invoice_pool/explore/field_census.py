# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 乐企字段普查（统一合并存表的前置）
# MAGIC
# MAGIC 扫指定主体×19 票类×多归集日的**全部包**，递归收集每个票类的字段路径全集：
# MAGIC 出现率 / 类型 / 样例值 / 敏感嫌疑标记。**不做敏感过滤、不写任何表**。
# MAGIC 输出用于《乐企接口开发文档》06 页签与客户敏感字段确认。
# MAGIC ⚠️ 输出含敏感样例，仅限内部与客户确认使用，不外发、不截图传播。
# MAGIC 参数：`gjrq_list` 逗号分隔多日（缺省 T-1）；`nsrsbh` 单税号或 ALL（缺省艺康中国）。

# COMMAND ----------

dbutils.widgets.text("gjrq_list", "")
dbutils.widgets.text("nsrsbh", "913100006958274416")

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import base64
import gzip
import json
from collections import defaultdict

GJRQ_LIST = [d.strip() for d in dbutils.widgets.get("gjrq_list").split(",") if d.strip()] \
            or [get_beijing_time(-1)]

spark.catalog.setCurrentCatalog(CDP_CAT)  # use catalog

ORGS = {row.nsrsbh: row.sydwptbh for row in spark.table(f"{STG_DB}.{ORG_REF_TBL}").collect()}
pick = dbutils.widgets.get("nsrsbh")
if pick != "ALL":
    ORGS = {pick: ORGS[pick]}

ALL_FPLX = ["01", "02", "03", "04", "08", "10", "11", "14", "15",
            "81", "82", "85", "86", "51", "61", "83", "84", "87", "88"]

# 键名含这些片段即标敏感嫌疑（人工再审，不作为最终口径）
SUSPECT_HINTS = {"kpr": "开票人", "xm": "姓名", "zjhm": "证件号", "sfzjhm": "证件号",
                 "dh": "电话", "khh": "开户行", "zh": "账号", "dz": "地址", "kph": "客票号"}

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 全包取数 + 递归收集字段路径

# COMMAND ----------

def fetch_all(nsrsbh, sydwptbh, fplx, gjrq):
    packageno, packagecount = 1, 1
    while packageno <= packagecount:
        envelope = http_post_json(LEQI_URL, {
            "to": "/customize/getIncreInvDownApply", "sydwptbh": sydwptbh,
            "nsrsbh": nsrsbh, "gjrq": gjrq, "sjlx": "1",
            "fplx": fplx, "packageno": str(packageno)})
        if envelope.get("error"):
            print(f"  !! {fplx}/{gjrq} errorCode={envelope.get('errorCode')}")
            return
        result = envelope["result"]
        if result.get("returncode") != "00" or not result.get("sjl"):
            return
        packagecount = int(result.get("packagecount") or packageno)
        yield from json.loads(gzip.decompress(base64.b64decode(result["sjl"])).decode("utf-8"))
        packageno += 1


def collect_paths(node, prefix, sink):
    """sink[path] = (出现次数, 样例值)；数组用 [] 表示，不展开下标。"""
    if isinstance(node, dict):
        for key, value in node.items():
            collect_paths(value, f"{prefix}.{key}" if prefix else key, sink)
    elif isinstance(node, list):
        for item in node:
            collect_paths(item, f"{prefix}[]", sink)
    else:
        count, sample = sink[prefix]
        sink[prefix] = (count + 1, sample if sample is not None else node)


census = {}   # fplx -> {path: (count, sample)}
tickets = defaultdict(int)
for gjrq in GJRQ_LIST:
    for nsrsbh, sydwptbh in ORGS.items():
        for fplx in ALL_FPLX:
            sink = census.setdefault(fplx, defaultdict(lambda: (0, None)))
            n = 0
            for invoice in fetch_all(nsrsbh, sydwptbh, fplx, gjrq) or []:
                collect_paths(invoice, "", sink)
                n += 1
            tickets[fplx] += n
            if n:
                print(f"gjrq={gjrq} nsrsbh={nsrsbh} fplx={fplx}: {n} 张")

print("\n各票类累计票数：", dict(tickets))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 普查结果（复制到开发文档 06 页签 / 发客户确认）

# COMMAND ----------

rows = []
for fplx, sink in sorted(census.items()):
    if not sink:
        continue
    total = tickets[fplx]
    for path, (count, sample) in sorted(sink.items()):
        hint = next((f"疑似敏感:{label}" for frag, label in SUSPECT_HINTS.items()
                     if path.split(".")[-1].rstrip("[]").endswith(frag)), "")
        rows.append((fplx, path, count, total, type(sample).__name__,
                     str(sample)[:80] if sample is not None else None, hint))

census_df = spark.createDataFrame(
    rows, "fplx STRING, field_path STRING, occurrence INT, tickets INT, "
          "value_type STRING, sample STRING, suspect STRING")
display(census_df.orderBy("fplx", "field_path"))
