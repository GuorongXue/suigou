# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 乐企接口探测（只看不存）
# MAGIC
# MAGIC 对单税号扫 19 票类的首包：打印 returncode / packagecount / 票数汇总；
# MAGIC 对有数据的票类展示解码后的字段结构与过滤后样例。不写任何表。
# MAGIC 纪律：样例经 sanitize 过滤后展示；原始报文不落盘、不外发。
# MAGIC 参数：`gjrq` 归集日（缺省 T-1；空包多时改 20261016 样例日）；`fplx` 指定单票类（缺省扫全部）。

# COMMAND ----------

dbutils.widgets.text("gjrq", "")
dbutils.widgets.text("fplx", "")

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import base64
import gzip
import json

API_URL = LEQI_URL
GJRQ = dbutils.widgets.get("gjrq") or get_beijing_time(-1)

# 首轮固定艺康中国；探其他主体改这两行即可
NSRSBH = "913100006958274416"
SYDWPTBH = "41a5ad2e1beb15b24bd5"

ALL_FPLX = ["01", "02", "03", "04", "08", "10", "11", "14", "15",
            "81", "82", "85", "86", "51", "61", "83", "84", "87", "88"]
FPLX_LIST = [dbutils.widgets.get("fplx")] if dbutils.widgets.get("fplx") else ALL_FPLX

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 扫首包：各票类 returncode / 包数 / 票数

# COMMAND ----------

def probe(fplx):
    envelope = http_post_json(API_URL, {
        "to": "/customize/getIncreInvDownApply", "sydwptbh": SYDWPTBH,
        "nsrsbh": NSRSBH, "gjrq": GJRQ, "sjlx": "1", "fplx": fplx, "packageno": "1"})
    if envelope.get("error"):
        return {"fplx": fplx, "returncode": f"ERROR:{envelope.get('errorCode')}", "invoices": []}
    result = envelope["result"]
    invoices = []
    if result.get("returncode") == "00" and result.get("sjl"):
        invoices = json.loads(gzip.decompress(base64.b64decode(result["sjl"])).decode("utf-8"))
    return {"fplx": fplx, "returncode": result.get("returncode"),
            "packagecount": result.get("packagecount"), "invoices": invoices}


probes = [probe(fplx) for fplx in FPLX_LIST]
print(f"gjrq={GJRQ} nsrsbh={NSRSBH}")
for p in probes:
    print(f"fplx={p['fplx']}  returncode={p['returncode']}  "
          f"packagecount={p.get('packagecount')}  首包票数={len(p['invoices'])}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 有数据的票类：字段结构与过滤后样例

# COMMAND ----------

for p in probes:
    if not p["invoices"]:
        continue
    first = p["invoices"][0]
    print(f"\n===== fplx={p['fplx']} 首票顶层字段（{len(first)} 个）=====")
    print(sorted(first.keys()))
    safe, flagged = sanitize(first)
    print(f"\n----- 过滤后样例（flagged={flagged}）-----")
    print(json.dumps(safe, ensure_ascii=False, indent=2)[:3000])
