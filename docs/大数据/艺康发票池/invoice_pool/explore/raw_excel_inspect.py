# Databricks notebook source
# MAGIC %md
# MAGIC # 原始Excel结构探查（只读）
# MAGIC 用途：先看清客户提供的**原始Excel文件**有哪些文件、工作表、列，再决定怎样和客户源视图（`srv.vw_invoice_query` 等）逐项对比，
# MAGIC 用来判断“币种为空、没有商品明细、没有不动产地址”这些问题，是原始文件里就有，还是客户加工成源视图时丢的。
# MAGIC
# MAGIC **使用方法**：在上方输入框填写目录地址（不含 `?` 后面的参数）和访问签名。签名只用于本次，用完请清空输入框，不要写进代码，也不要发到聊天里。
# MAGIC - 访问签名至少要有**读取和列表**权限（`sp=rl`）。只有读取权限时无法列出目录，可以改填“指定文件名”。
# MAGIC - 签名有有效期，过期后重新向客户索取。
# MAGIC - 本笔记本只读取每个文件的工作表名、表头和行数，不展示任何票面内容。

# COMMAND ----------

dbutils.widgets.text("raw_dir_url", "", "目录地址（不含?后面的参数）")
dbutils.widgets.text("sas", "", "访问签名（?后面的参数）")
dbutils.widgets.text("file_names", "", "指定文件名，逗号分隔（可空，空则列目录）")
dbutils.widgets.text("max_mb", "300", "单个文件大小上限MB")

# COMMAND ----------

import io
import tempfile
from urllib.parse import quote, urlparse

import requests

raw_dir_url = dbutils.widgets.get("raw_dir_url").strip()
sas = dbutils.widgets.get("sas").strip().lstrip("?")
file_names = [name.strip() for name in dbutils.widgets.get("file_names").split(",") if name.strip()]
max_bytes = int(dbutils.widgets.get("max_mb") or "300") * 1024 * 1024

if not raw_dir_url or not sas:
    raise ValueError("请先在输入框填写目录地址和访问签名")
parsed = urlparse(raw_dir_url)
account = parsed.netloc.split(".")[0]
filesystem, _, directory = parsed.path.strip("/").partition("/")
dfs_root = f"https://{account}.dfs.core.chinacloudapi.cn/{quote(filesystem)}"


def call(url, **kwargs):
    response = requests.get(url, timeout=120, **kwargs)
    if response.status_code != 200:
        raise RuntimeError(f"访问失败：HTTP {response.status_code}（403通常是签名过期或权限不足，404是路径不对）")
    return response


if file_names:
    entries = [(f"{directory}/{name}", None) for name in file_names]
else:
    listing = call(f"{dfs_root}?resource=filesystem&recursive=false&directory={quote(directory)}&{sas}").json()
    entries = [(path["name"], int(path.get("contentLength", 0))) for path in listing.get("paths", []) if path.get("isDirectory") != "true"]
print(f"待探查文件 {len(entries)} 个：", [name.rsplit("/", 1)[-1] for name, _ in entries][:20])

# COMMAND ----------

# MAGIC %md
# MAGIC ## 每个文件的工作表与表头

# COMMAND ----------

from openpyxl import load_workbook

rows = []
for name, size in entries:
    short = name.rsplit("/", 1)[-1]
    if size and size > max_bytes:
        rows.append((short, size // 1024 // 1024, "（超过大小上限，未读取）", None, ""))
        continue
    with tempfile.NamedTemporaryFile(suffix=".xlsx") as local:
        with call(f"{dfs_root}/{quote(name)}?{sas}", stream=True) as response:
            downloaded = 0
            for chunk in response.iter_content(1024 * 1024):
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    raise RuntimeError(f"{short} 超过大小上限，已停止")
                local.write(chunk)
        local.flush()
        workbook = load_workbook(local.name, read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            first = next(sheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
            rows.append((short, downloaded // 1024 // 1024, sheet.title, sheet.max_row, " | ".join("" if cell is None else str(cell) for cell in first)))
        workbook.close()
display(spark.createDataFrame(rows, "文件 STRING, 文件大小MB BIGINT, 工作表 STRING, 行数 BIGINT, 表头（第一行） STRING"))
