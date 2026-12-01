# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · OFD 清单定向查询（31 张，不写表）
# MAGIC
# MAGIC 主体映射来自用户提供的税号/平台编号清单；按购买方匹配，不按销售方匹配。
# MAGIC 31 张票的号码、日期、购买方税号、合计金额及税额已与 20261104.zip 内各 OFD 的 OFD.xml 逐票核对。
# MAGIC 日期为开票日期，不是文件名日期或归集日；原清单“成功”仅表示 OFD 提取成功。
# MAGIC 默认查询全部 31 张；若已有 invoice_limit 控件，请手工确认其值为 31（旧值可能保留）。
# MAGIC 每张依次尝试 81/82，取得成功票面即停止；kpje 传该票价税合计，校验码和代码不传。
# MAGIC 金额使用 Decimal 计算：价税合计 = 合计金额 + 合计税额，红票负号原样保留；不是复用第一张金额。
# MAGIC 31 张最多 62 次逻辑请求，HTTP 公共方法可能对连接/超时重试；全程串行，不写表或文件。
# MAGIC 两类均未取得票面不等于假票或发票不存在，按脱敏 returnmsg 排查；网关/通信异常停止整批。
# MAGIC 安全票面保存在当前会话 safe_invoices 中；show_payload=true 时在查询过程中额外打印脱敏票面，汇总及详细 DataFrame 始终展示。
# MAGIC 最后一个单元格生成 invoice_details_df，可单独重跑，不重新请求接口；在展示表中下载 CSV。
# MAGIC 一票一行，对象字段按路径展开，数组（含 hwxx 商品明细）保留为 JSON 文本；safe_payload_json 保留完整脱敏票面。
# MAGIC 动态票面列统一为字符串以避免跨票类型冲突；票号/税号下载后应按文本导入 Excel，避免长数字失真。

# COMMAND ----------

dbutils.widgets.text("invoice_limit", "31")
dbutils.widgets.dropdown("show_payload", "false", ["false", "true"])

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import base64
import gzip
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal

ORGS = {
    "ecolab_china": ("艺康（中国）投资有限公司", "913100006958274416", "41a5ad2e1beb15b24bd5"),
    "ecolab_taicang": ("艺康（太仓）科技有限公司", "913205855502468226", "43c3c87289b3d889c294"),
    "nalco_nanjing": ("纳尔科工业服务（南京）有限公司", "91320100793747402A", "43c3c8728610862809d8"),
    "nalco_china": ("纳尔科（中国）环保技术服务有限公司", "91310000555933381E", "41a5ad2e1beb15b3fa3b"),
}

INVOICES = [
    ("26312000006588992311", "2026-10-19", "ecolab_china"),
    ("26327000001848075884", "2026-11-03", "ecolab_taicang"),
    ("26212000001709111116", "2026-11-03", "ecolab_taicang"),
    ("26112000004708998991", "2026-11-03", "ecolab_taicang"),
    ("26112000004708123201", "2026-11-03", "ecolab_taicang"),
    ("26112000004708410061", "2026-11-03", "ecolab_taicang"),
    ("26422000003930161581", "2026-11-03", "ecolab_china"),
    ("26422000003930044386", "2026-11-03", "ecolab_china"),
    ("26422000003930756166", "2026-11-03", "ecolab_china"),
    ("26322000009056173126", "2026-11-03", "nalco_nanjing"),
    ("26322000008253724291", "2026-10-08", "ecolab_china"),
    ("26322000008296955506", "2026-10-09", "ecolab_china"),
    ("26322000008493998026", "2026-10-15", "ecolab_china"),
    ("26322000009151534636", "2026-11-03", "ecolab_china"),
    ("26322000009149894416", "2026-11-03", "ecolab_china"),
    ("26322000009149663341", "2026-11-03", "ecolab_china"),
    ("26322000009150315241", "2026-11-03", "ecolab_china"),
    ("26322000009147591646", "2026-11-03", "ecolab_china"),
    ("26372000005457432871", "2026-11-03", "nalco_nanjing"),
    ("26322000009152843776", "2026-11-03", "nalco_nanjing"),
    ("26322000009147949126", "2026-11-03", "nalco_nanjing"),
    ("26322000009148542136", "2026-11-03", "nalco_nanjing"),
    ("26312000007014722641", "2026-11-03", "nalco_china"),
    ("26312000007012481086", "2026-11-03", "ecolab_china"),
    ("26312000007014059131", "2026-11-03", "ecolab_china"),
    ("26312000007014310501", "2026-11-03", "ecolab_china"),
    ("26312000006773982391", "2026-10-26", "ecolab_china"),
    ("26372000005460346756", "2026-11-03", "ecolab_china"),
    ("26372000005460837196", "2026-11-03", "ecolab_china"),
    ("26372000005464028086", "2026-11-03", "ecolab_china"),
    ("26372000005464155151", "2026-11-03", "ecolab_china"),
]

OFD_AMOUNTS = {
    "26312000006588992311": ("9676.00", "1257.88"),
    "26327000001848075884": ("20592.00", "2676.96"),
    "26212000001709111116": ("43065.60", "5598.53"),
    "26112000004708998991": ("25400.00", "3302.00"),
    "26112000004708123201": ("5679.50", "738.34"),
    "26112000004708410061": ("16377.00", "2129.01"),
    "26422000003930161581": ("734.00", "66.06"),
    "26422000003930044386": ("2202.00", "198.18"),
    "26422000003930756166": ("15953.60", "2044.61"),
    "26322000009056173126": ("-345213.73", "-44877.79"),
    "26322000008253724291": ("21841.52", "2839.40"),
    "26322000008296955506": ("250681.67", "32588.62"),
    "26322000008493998026": ("29650.70", "3854.59"),
    "26322000009151534636": ("4000.00", "520.00"),
    "26322000009149894416": ("1200.00", "156.00"),
    "26322000009149663341": ("12520.00", "1627.60"),
    "26322000009150315241": ("1160.00", "150.80"),
    "26322000009147591646": ("4530.00", "588.90"),
    "26372000005457432871": ("246468.00", "32040.84"),
    "26322000009152843776": ("359733.24", "46765.32"),
    "26322000009147949126": ("47979.18", "6237.29"),
    "26322000009148542136": ("54793.28", "7123.13"),
    "26312000007014722641": ("9505.21", "1235.68"),
    "26312000007012481086": ("10624.53", "1381.19"),
    "26312000007014059131": ("2487.96", "323.43"),
    "26312000007014310501": ("16066.30", "2088.62"),
    "26312000006773982391": ("4042.08", "525.47"),
    "26372000005460346756": ("43899.29", "5706.91"),
    "26372000005460837196": ("450.44", "58.56"),
    "26372000005464028086": ("42796.46", "5563.54"),
    "26372000005464155151": ("57832.25", "7518.19"),
}
OFD_AMOUNTS = {number: (Decimal(net), Decimal(tax), Decimal(net) + Decimal(tax))
               for number, (net, tax) in OFD_AMOUNTS.items()}

if len(INVOICES) != 31 or len({invoice[0] for invoice in INVOICES}) != 31:
    raise ValueError("清单应为 31 张且号码不重复")
if set(OFD_AMOUNTS) != {invoice[0] for invoice in INVOICES}:
    raise ValueError("每张发票必须有对应的 OFD 金额，不能漏填或复用其他票金额")
for amounts in OFD_AMOUNTS.values():
    if any(not amount.is_finite() or amount != amount.quantize(Decimal("0.01")) for amount in amounts):
        raise ValueError("OFD 金额必须为有效的最多两位小数金额")
if OFD_AMOUNTS["26327000001848075884"][2] != Decimal("23268.96"):
    raise ValueError("OFD 显式价税合计与合计金额加税额不符")
for invoice_number, issue_date, org_key in INVOICES:
    if not re.fullmatch(r"\d{20}", invoice_number) or org_key not in ORGS:
        raise ValueError("清单票号或主体映射异常")
    datetime.strptime(issue_date, "%Y-%m-%d")

print("购买方匹配汇总：")
for org_key, count in Counter(invoice[2] for invoice in INVOICES).items():
    print(f"{ORGS[org_key][0]}：{count} 张，税号 {ORGS[org_key][1]}")

# COMMAND ----------

def query_invoice(invoice_number, issue_date, org_key):
    buyer_name, tax_number, platform_id = ORGS[org_key]
    attempts = []
    for invoice_type in ("81", "82"):
        try:
            envelope = http_post_json(LEQI_URL, {
                "to": "/customize/checkInputInvoice",
                "nsrsbh": tax_number, "sydwptbh": platform_id,
                "fphm": invoice_number,
                "kprq": datetime.strptime(issue_date, "%Y-%m-%d").strftime("%Y%m%d"),
                "fplx": invoice_type,
                "kpje": float(OFD_AMOUNTS[invoice_number][2]),
            })
        except Exception:
            attempts.append(f"{invoice_type}:HTTP_ERROR")
            return (invoice_number, issue_date, buyer_name, tax_number, "", "STOPPED", "; ".join(attempts), False), None
        if not isinstance(envelope, dict) or envelope.get("error"):
            attempts.append(f"{invoice_type}:GATEWAY_ERROR")
            return (invoice_number, issue_date, buyer_name, tax_number, "", "STOPPED", "; ".join(attempts), False), None
        result = envelope.get("result")
        if not isinstance(result, dict):
            attempts.append(f"{invoice_type}:INVALID_RESULT")
            return (invoice_number, issue_date, buyer_name, tax_number, "", "STOPPED", "; ".join(attempts), False), None
        returncode = str(result.get("returncode", ""))
        safe_code = returncode if re.fullmatch(r"[A-Za-z0-9_-]{1,32}", returncode) else "INVALID_CODE"
        attempts.append(f"{invoice_type}:{safe_code}")
        if returncode != "00" or not result.get("cyjgxx"):
            message = result.get("returnmsg")
            if isinstance(message, str) and message:
                safe_message, _ = sanitize({"bz": message})
                message_text = re.sub(r"\d{7,}", "[REDACTED]", safe_message["bz"])
                print(f"fphm={invoice_number} fplx={invoice_type} returncode={safe_code} "
                      f"returnmsg={json.dumps(message_text[:1000], ensure_ascii=False)}")
            else:
                print(f"fphm={invoice_number} fplx={invoice_type} returncode={safe_code} returnmsg=<empty or non-text>")
            continue
        try:
            invoice = json.loads(gzip.decompress(base64.b64decode(result["cyjgxx"])).decode("utf-8"))
            if not isinstance(invoice, (dict, list)) or not invoice:
                raise ValueError("empty or invalid invoice")
            safe_invoice, flagged = sanitize(invoice)
        except Exception:
            return (invoice_number, issue_date, buyer_name, tax_number, invoice_type, "DECODE_ERROR", "; ".join(attempts), False), None
        return (invoice_number, issue_date, buyer_name, tax_number, invoice_type, "FETCHED", "; ".join(attempts), flagged), safe_invoice
    return (invoice_number, issue_date, buyer_name, tax_number, "", "NO_SUCCESS", "; ".join(attempts), False), None

# COMMAND ----------

invoice_limit = int(dbutils.widgets.get("invoice_limit"))
if not 1 <= invoice_limit <= len(INVOICES):
    raise ValueError("invoice_limit 请填写 1 至 31")

summary_rows = []
safe_invoices = {}
for invoice_number, issue_date, org_key in INVOICES[:invoice_limit]:
    summary, safe_invoice = query_invoice(invoice_number, issue_date, org_key)
    summary_rows.append(summary)
    print(f"{len(summary_rows)}/{invoice_limit} fphm={invoice_number} "
          f"kpje={OFD_AMOUNTS[invoice_number][2]:.2f} status={summary[5]} attempts={summary[6]}")
    if safe_invoice is not None:
        safe_invoices[invoice_number] = safe_invoice
        if dbutils.widgets.get("show_payload") == "true":
            print(json.dumps(safe_invoice, ensure_ascii=False, indent=2))
    if summary[5] == "STOPPED":
        print("网关/通信/响应结构异常，已停止整批；未查询的剩余发票不作结论。")
        break

display(spark.createDataFrame([(*row, *OFD_AMOUNTS[row[0]]) for row in summary_rows],
    "fphm STRING, kprq STRING, buyer_name STRING, nsrsbh STRING, "
    "matched_fplx STRING, status STRING, attempts STRING, flagged BOOLEAN, "
    "ofd_hjje DECIMAL(18,2), ofd_hjse DECIMAL(18,2), kpje DECIMAL(18,2)"))
print(f"计划 {invoice_limit} 张，已处理 {len(summary_rows)} 张，取得票面 {len(safe_invoices)} 张。")
print("FETCHED 仅表示取得并脱敏票面，不等于税检通过或允许占用；NO_SUCCESS 不代表假票或不存在。")

# COMMAND ----------

def flatten_invoice_fields(value, path="invoice"):
    if isinstance(value, dict) and value:
        fields = {}
        for key, child in value.items():
            escaped_key = str(key).replace("~", "~0").replace("/", "~1")
            fields.update(flatten_invoice_fields(child, f"{path}/{escaped_key}"))
        return fields
    if value is None:
        return {path: None}
    if isinstance(value, str):
        return {path: value}
    return {path: json.dumps(value, ensure_ascii=False, allow_nan=False)}


summary_by_number = {row[0]: row for row in summary_rows}
detail_records = []
for invoice_number, issue_date, org_key in INVOICES[:invoice_limit]:
    summary = summary_by_number.get(invoice_number)
    if summary is None:
        buyer_name, tax_number, _ = ORGS[org_key]
        summary = (invoice_number, issue_date, buyer_name, tax_number,
                   "", "NOT_QUERIED", "", None)
    safe_invoice = safe_invoices.get(invoice_number)
    fields = flatten_invoice_fields(safe_invoice) if safe_invoice is not None else {}
    payload_json = (json.dumps(safe_invoice, ensure_ascii=False, allow_nan=False)
                    if safe_invoice is not None else None)
    detail_records.append((summary, OFD_AMOUNTS[invoice_number], payload_json, fields))

detail_columns = sorted({key for _, _, _, fields in detail_records for key in fields})
detail_schema = (
    "fphm STRING, kprq STRING, buyer_name STRING, nsrsbh STRING, "
    "matched_fplx STRING, status STRING, attempts STRING, flagged BOOLEAN, "
    "ofd_hjje DECIMAL(18,2), ofd_hjse DECIMAL(18,2), kpje DECIMAL(18,2), "
    "safe_payload_json STRING"
)
if detail_columns:
    detail_schema += ", " + ", ".join(
        f"`{column.replace('`', '``')}` STRING" for column in detail_columns
    )

invoice_details_df = spark.createDataFrame(
    [(*summary, *amounts, payload_json, *(fields.get(column) for column in detail_columns))
     for summary, amounts, payload_json, fields in detail_records],
    detail_schema,
).orderBy("fphm")

print(f"明细导出：计划 {invoice_limit} 张，取得票面 {len(safe_invoices)} 张；"
      f"其余请查看 status。DataFrame = invoice_details_df。")
print("invoice/ 开头的列为脱敏票面字段；数组为 JSON 文本，safe_payload_json 为完整脱敏票面。")
print("NOT_QUERIED 表示整批停止后未请求的票；失败/未查询的票没有票面数据，不视为查询成功。")
display(invoice_details_df)