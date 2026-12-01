# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 222 张整票缺税收分类编码的乐企查验
# MAGIC
# MAGIC 默认只预览目标清单，不发起接口请求。先核对目标数为222及购方主体映射，再将 run_lookup 改为 true。
# MAGIC 按同票 CSTG 来源参数查验，包括校验码未读取到值的请求；结论以接口实际返回为准。
# MAGIC 查验结果先展示；仅当 write_positive_cache=true 时，把成功且至少有一条分类编码的票面写入既有查验缓存，后续需核对 WF-B 是否采用该商品组。
# MAGIC 不直接改写 CSTG 来源数据或 DWD 当前态。查无、字段缺失、缺参及接口异常均保留为结果，不推断为假票。

# COMMAND ----------

dbutils.widgets.dropdown("run_lookup", "false", ["false", "true"])
dbutils.widgets.dropdown("write_positive_cache", "false", ["false", "true"])

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import re

from pyspark.sql import functions as F

spark.catalog.setCurrentCatalog(CDP_CAT)

SUMMARY_TABLE = f"{DWS_DB}.{INVOICE_SUMMARY_TBL}"
DWD_HEADER_TABLE = f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}"
ORG_TABLE = f"{STG_DB}.{ORG_REF_TBL}"
CHECK_TABLE = f"{CSTG_DB}.{CSTG_LEQI_CHECK_TBL}"
EXPECTED_TARGET_COUNT = 222
LOOKUP_WORKERS = 2
RUN_LOOKUP = dbutils.widgets.get("run_lookup") == "true"
WRITE_POSITIVE_CACHE = dbutils.widgets.get("write_positive_cache") == "true"

if not spark.catalog.tableExists(SUMMARY_TABLE):
    raise RuntimeError(f"缺少目标汇总表：{SUMMARY_TABLE}")
if not spark.catalog.tableExists(DWD_HEADER_TABLE):
    raise RuntimeError(f"缺少 DWD 票头表：{DWD_HEADER_TABLE}")
if not spark.catalog.tableExists(ORG_TABLE):
    raise RuntimeError(f"缺少购方主体参照表：{ORG_TABLE}")
if not spark.catalog.tableExists(CHECK_TABLE):
    raise RuntimeError(f"缺少查验缓存表：{CHECK_TABLE}；请先运行 setup/create_tables")
if WRITE_POSITIVE_CACHE and not RUN_LOOKUP:
    raise ValueError("write_positive_cache=true 前必须先设置 run_lookup=true")

# 诊断全来源候选；T&E商品行按来源契约没有税收分类编码，不属于本次历史票面查验范围。
summary_with_source_df = (spark.table(SUMMARY_TABLE)
    .join(spark.table(DWD_HEADER_TABLE).select("invoice_id", "source_system_code"), "invoice_id", "inner"))
all_candidates_df = (summary_with_source_df
    .filter(F.size("items") > 0)
    .filter(F.expr("forall(items, x -> coalesce(trim(x.tax_classification_code), '') = '')"))
    .filter(~F.lower(F.coalesce(F.col("seller_name"), F.lit("")).cast("string")).contains("税务局"))
    .select("invoice_id", "invoice_key", "invoice_number", "invoice_code", "invoice_date",
        "invoice_query_type_code", "seller_name", "buyer_tax_id", "amount_excluding_tax",
        "tax_amount", "total_amount", "source_system_code", "items")
    .dropDuplicates(["invoice_id"]))
print("全来源候选分布（用于排除 T&E 等结构性无分类编码来源）：")
display(all_candidates_df.groupBy("source_system_code").count().orderBy("source_system_code"))

# 目标定义：Excel/乐企来源、有商品行、所有选用商品行分类编码均为空，且销方名称不含“税务局”。
targets_df = (all_candidates_df
    .filter(F.col("source_system_code").isin("excel", "leqi"))
    .drop("source_system_code"))

target_count = targets_df.count()
if target_count != EXPECTED_TARGET_COUNT:
    raise RuntimeError(f"目标数应为{EXPECTED_TARGET_COUNT}张，当前为{target_count}张；停止查验，请先核对筛选条件")
duplicate_keys = (targets_df.filter(F.col("invoice_key").isNotNull()).groupBy("invoice_key")
    .count().filter(F.col("count") > 1).limit(1).count())
if duplicate_keys:
    raise RuntimeError("目标清单存在重复 invoice_key，停止查验以避免缓存主键冲突")

display(targets_df.select("invoice_id", "invoice_key", "invoice_number", "invoice_code", "invoice_date",
    "invoice_query_type_code", "seller_name", "buyer_tax_id", "total_amount").orderBy("invoice_id"))

source_frames = []
for source, table, mapping in (
    ("excel", CSTG_EXCEL_TBL, {"invoice_number": "invoice_no", "invoice_code": "fpdm",
        "invoice_date": "kprq", "buyer_tax_id": "buyer_nsrsbh", "total_amount": "total",
        "amount_excluding_tax": "amount", "tax_amount": "tax"}),
    ("leqi", CSTG_LEQI_TBL, {"invoice_number": "invoice_no", "invoice_code": "fpdm",
        "invoice_date": "kprq", "buyer_tax_id": "buyer_nsrsbh", "total_amount": "total",
        "amount_excluding_tax": "amount", "tax_amount": "tax", "invoice_query_type_code": "fplx"}),
    ("te", CSTG_TE_TBL, {"invoice_number": "invoice_no", "invoice_code": "invoice_code",
        "invoice_date": "invoice_date", "buyer_tax_id": "buyer_tax_id", "total_amount": "total_amount",
        "amount_excluding_tax": "amount_excluding_tax", "tax_amount": "tax_amount",
        "invoice_query_type_code": "fplx"}),
):
    frame = spark.table(f"{CSTG_DB}.{table}").join(targets_df.select("invoice_key"), "invoice_key", "inner")
    code_columns = [F.col(name).cast("string") for name in ("check_code", "jym") if name in frame.columns]
    if "source_header" in frame.columns:
        code_columns.extend(F.col(f"source_header.{field.name}").cast("string")
            for field in frame.schema["source_header"].dataType.fields if field.name in ("check_code", "jym"))
    if "source_invoice" in frame.columns:
        code_columns.append(F.get_json_object("source_invoice", "$.check_code"))
    check_code = F.coalesce(*code_columns) if code_columns else F.lit(None).cast("string")
    date_alt = F.lit(None).cast("date")
    if source == "excel":
        date_alt = F.date_add(F.lit("1970-01-01").cast("date"),
            F.floor((F.unix_timestamp("source_header.issue_datetime") + 28800) / 86400).cast("int"))
    source_frames.append(frame.select("invoice_key", F.struct(
        F.lit(source).alias("source"), F.col("source_record_id"),
        *[F.col(path).cast("date" if name == "invoice_date" else "string").alias(name)
            for name, path in mapping.items()],
        *([] if "invoice_query_type_code" in mapping else [F.lit(None).cast("string").alias("invoice_query_type_code")]),
        date_alt.alias("invoice_date_alt"), check_code.alias("check_code")).alias("input")))
source_inputs = source_frames[0].unionByName(source_frames[1]).unionByName(source_frames[2])
query_df = targets_df.join(source_inputs.groupBy("invoice_key")
    .agg(F.collect_list("input").alias("source_inputs")), "invoice_key", "left")
print(f"目标发票：{target_count} 张；按同票 CSTG 来源构造请求，不因已有成功缓存而跳过。")

# COMMAND ----------

# 以下票种参数与 WF-B 的正式查验规则保持一致。
AMOUNT_BASIS = {
    "81": "total", "82": "total", "51": "total", "61": "total", "83": "total", "84": "total",
    "15": "total", "88": "total", "01": "amount", "02": "amount", "03": "amount", "08": "amount",
    "85": "amount", "87": "amount",
}
CHECK_CODE_TYPES = {"04", "10", "11", "14", "86"}
INVOICE_CODE_TYPES = {"01", "02", "03", "04", "08", "10", "11", "14", "15", "85", "86", "87", "88"}
DIGITAL_TYPES = ["51", "61", "81", "82", "83", "84"]

org_rows = (spark.table(ORG_TABLE)
    .filter(F.col("sydwptbh").isNotNull() & (F.trim("sydwptbh") != ""))
    .select(F.upper(F.trim("nsrsbh")).alias("nsrsbh"), "sydwptbh").collect())
lookup_orgs = {}
for org in org_rows:
    if org.nsrsbh in lookup_orgs and lookup_orgs[org.nsrsbh] != org.sydwptbh:
        raise RuntimeError(f"主体参照中税号 {org.nsrsbh} 对应多个乐企平台编号，停止")
    lookup_orgs[org.nsrsbh] = org.sydwptbh


def as_decimal(value):
    if value is None:
        return None
    result = Decimal(str(value))
    return result if result.is_finite() else None


def make_attempts(row, orgs):
    attempts = []
    seen = set()
    for source_input in sorted(row.get("source_inputs") or [],
            key=lambda entry: (entry["source"], entry["source_record_id"] or "")):
        buyer = (source_input.get("buyer_tax_id") or "").strip().upper()
        number = (source_input.get("invoice_number") or "").strip()
        code = (source_input.get("invoice_code") or "").strip() or None
        if buyer not in orgs or not number:
            continue
        fplx = (source_input.get("invoice_query_type_code") or row.get("invoice_query_type_code") or "").strip()
        types = [fplx] if fplx in AMOUNT_BASIS or fplx in CHECK_CODE_TYPES else []
        if not types and not code and re.fullmatch(r"[0-9]{20}", number):
            types = DIGITAL_TYPES
        dates = dict.fromkeys(value for value in (source_input.get("invoice_date"),
            source_input.get("invoice_date_alt")) if value is not None)
        digits = re.sub(r"[^0-9]", "", source_input.get("check_code") or "")
        check_code = digits[-6:] if len(digits) >= 6 else None
        for query_type in types:
            amounts = [None] if query_type in CHECK_CODE_TYPES else [as_decimal(
                source_input.get("total_amount" if AMOUNT_BASIS[query_type] == "total" else "amount_excluding_tax"))]
            if query_type == "61":
                net, tax = as_decimal(source_input.get("amount_excluding_tax")), as_decimal(source_input.get("tax_amount"))
                if net is not None and tax is not None:
                    amounts.append(net + tax)
            for issue_date in dates:
                for amount in dict.fromkeys(amounts):
                    jym = check_code if query_type in CHECK_CODE_TYPES else None
                    signature = (buyer, number, code, query_type, issue_date, amount, jym)
                    if signature in seen:
                        continue
                    seen.add(signature)
                    attempts.append({"buyer": buyer, "number": number, "code": code, "query_type": query_type,
                        "issue_date": issue_date, "amount": amount, "jym": jym,
                        "source": source_input["source"], "source_record_id": source_input["source_record_id"]})
    return attempts, None if attempts else "NO_CSTG_REQUEST_WITH_ENABLED_BUYER_DATE_AND_TYPE"


_probe_source = {"source": "excel", "source_record_id": "SELF_CHECK", "buyer_tax_id": "TEST",
    "invoice_number": "00000001", "invoice_code": "000000000001", "invoice_date": datetime(2026, 1, 1).date()}
_probe = {"invoice_query_type_code": "10", "source_inputs": [_probe_source]}
assert make_attempts(_probe, {"TEST": "TEST"})[0][0]["jym"] is None
assert make_attempts({**_probe, "source_inputs": [{**_probe_source, "check_code": "123456789012"}]},
    {"TEST": "TEST"})[0][0]["jym"] == "789012"
assert make_attempts({**_probe, "invoice_query_type_code": "01",
    "source_inputs": [{**_probe_source, "amount_excluding_tax": "0"}]}, {"TEST": "TEST"})[0][0]["amount"] == Decimal("0")
assert not make_attempts(_probe, {})[0]


query_rows = [row.asDict(recursive=True) for row in query_df.orderBy("invoice_id").toLocalIterator()]
prepared, skipped = [], []
for row in query_rows:
    attempts, reason = make_attempts(row, lookup_orgs)
    if attempts and row.get("invoice_key"):
        prepared.append((row, attempts))
    else:
        skipped.append({"invoice_id": row["invoice_id"], "invoice_number": row["invoice_number"],
            "reason": reason or "MISSING_INVOICE_KEY"})

print(f"可发起 CSTG 查验请求：{len(prepared)} 张，共 {sum(len(entry[1]) for entry in prepared)} 个参数组合；未构造请求：{len(skipped)} 张")
if skipped:
    display(spark.createDataFrame(skipped, "invoice_id string, invoice_number string, reason string"))
if not RUN_LOOKUP:
    print("预览模式：未调用乐企。确认目标名单与待查数量后，将 run_lookup 设为 true。")

# COMMAND ----------


def parse_invoice_items(invoice):
    raw_items = invoice.get("hwxx")
    if isinstance(raw_items, str):
        try:
            raw_items = json.loads(raw_items)
        except Exception:
            return []
    return raw_items if isinstance(raw_items, list) else []


def cache_header_fields(invoice):
    def pick(*names):
        return next((invoice.get(name) for name in names if invoice.get(name) not in (None, "")), None)

    parsed_date = None
    raw_date = pick("kprq")
    if raw_date is not None:
        for pattern, width in (("%Y-%m-%d", 10), ("%Y%m%d", 8)):
            try:
                parsed_date = datetime.strptime(str(raw_date)[:width], pattern).date()
                break
            except ValueError:
                pass
    payload = json.dumps(invoice, ensure_ascii=False, sort_keys=True, default=str)

    def money(value):
        if value in (None, ""):
            return None
        try:
            amount = Decimal(str(value))
            if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
                return None
            return amount.quantize(Decimal("0.01"))
        except Exception:
            return None

    return {
        "seller_nsrsbh": pick("xsfnsrsbh", "xsfsbh"),
        "buyer_nsrsbh": pick("gmfnsrsbh", "gmfsbh"),
        "kprq": parsed_date,
        "amount": money(pick("hjje", "je")),
        "tax": money(pick("hjse", "se")),
        "total": money(pick("jshj")),
        "fpztbz": str(pick("fpztbz")) if pick("fpztbz") is not None else None,
        "safe_payload": payload,
        "payload_hash": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
    }


def lookup_one(entry):
    row, attempts = entry
    last_code, found_invoice, flagged = None, None, False
    request_results = []
    for attempt in attempts:
        buyer, amount = attempt["buyer"], attempt["amount"]
        request_result = {"invoice_id": row["invoice_id"], "source": attempt["source"],
            "source_record_id": attempt["source_record_id"], "query_type": attempt["query_type"],
            "issue_date": attempt["issue_date"].strftime("%Y%m%d"),
            "has_check_code": str(attempt["jym"] is not None), "has_invoice_code": str(attempt["code"] is not None),
            "amount_input": str(amount) if amount is not None else None}
        try:
            outcome = leqi_check_invoice(lookup_orgs[buyer], buyer, attempt["number"],
                request_result["issue_date"], fplx=attempt["query_type"], fpdm=attempt["code"],
                jym=attempt["jym"], kpje=float(amount) if amount is not None else None)
        except Exception as exc:
            request_results.append({**request_result, "returncode": "EXC", "error_type": type(exc).__name__})
            return {"invoice_id": row["invoice_id"], "invoice_key": row["invoice_key"],
                "invoice_number": row["invoice_number"], "returncode": "EXC",
                "status": "LOOKUP_ERROR_" + type(exc).__name__, "items": [], "cache_row": None,
                "requests": request_results}
        last_code = outcome.get("returncode")
        request_results.append({**request_result, "returncode": str(last_code) if last_code is not None else None,
            "error_type": None})
        if last_code == "00" and outcome.get("invoice") is not None:
            found_invoice, flagged = outcome["invoice"], outcome.get("flagged", False)
            break
    if found_invoice is None:
        return {"invoice_id": row["invoice_id"], "invoice_key": row["invoice_key"],
            "invoice_number": row["invoice_number"], "returncode": last_code,
            "status": "NO_INVOICE_RETURNED", "items": [], "cache_row": None, "requests": request_results}

    invoice_items = parse_invoice_items(found_invoice)
    result_items = []

    def display_text(value):
        return str(value) if value not in (None, "") else None

    for position, item in enumerate(invoice_items, 1):
        if not isinstance(item, dict):
            continue
        tax_code = item.get("sphfwssflhbbm") or item.get("spbm")
        result_items.append({
            "line_number": display_text(item.get("xh") or item.get("mxxh") or position),
            "item_name": display_text(item.get("xmmc") or item.get("mc")),
            "tax_classification_name": display_text(item.get("spfwjc")),
            "tax_code": display_text(tax_code.strip() if isinstance(tax_code, str) else tax_code),
            "tax_rate": display_text(item.get("slv") if item.get("slv") not in (None, "") else item.get("sl1")),
            "amount": display_text(item.get("je")),
        })
    code_count = sum(bool(item["tax_code"]) for item in result_items)
    status = "FOUND_WITH_CODE" if code_count else ("FOUND_NO_CODE" if result_items else "FOUND_NO_ITEM_LINES")
    cache_row = None
    if code_count:
        checked_at = datetime.now()
        cache_row = {
            "invoice_key": row["invoice_key"], "source_record_id": f"CHK:{row['invoice_key']}",
            "nsrsbh": attempt["buyer"], "fplx_queried": outcome.get("fplx") or attempt["query_type"],
            "fphm": attempt["number"], "fpdm": attempt["code"],
            "kprq_input": attempt["issue_date"].strftime("%Y%m%d"), "returncode": "00",
            "found": True, "flagged": bool(flagged), **cache_header_fields(found_invoice),
            "checked_at": checked_at, "cstg_loaded_at": checked_at,
            "lookup_attempt_count": 0, "lookup_error_count": 0,
        }
    return {"invoice_id": row["invoice_id"], "invoice_key": row["invoice_key"],
        "invoice_number": row["invoice_number"], "returncode": "00", "status": status,
        "items": result_items, "cache_row": cache_row, "requests": request_results}


if RUN_LOOKUP:
    results = []
    with ThreadPoolExecutor(max_workers=LOOKUP_WORKERS) as pool:
        for result in pool.map(lookup_one, prepared):
            results.append(result)
    print(f"接口请求单元完成：处理 {len(results)} 张，实际调用 {sum(len(result['requests']) for result in results)} 次。"
          "后续展示失败时，仅重跑下一个结果单元，不要重跑本单元。")

# COMMAND ----------

if RUN_LOOKUP:
    cache_rows = []
    if results:
        request_rows = [request for result in results for request in result["requests"]]
        request_df = spark.createDataFrame(request_rows,
            "invoice_id string, source string, source_record_id string, query_type string, issue_date string, "
            "has_check_code string, has_invoice_code string, amount_input string, returncode string, error_type string")
        display(request_df.groupBy("query_type", "returncode", "error_type").count().orderBy("query_type", "returncode"))
        display(request_df.orderBy("invoice_id"))
        output_rows = []
        for result in results:
            if result["cache_row"] is not None:
                cache_rows.append(result["cache_row"])
            if result["items"]:
                for item in result["items"]:
                    output_rows.append({key: result[key] for key in ("invoice_id", "invoice_key", "invoice_number", "returncode", "status")}
                        | item)
            else:
                output_rows.append({"invoice_id": result["invoice_id"], "invoice_key": result["invoice_key"],
                    "invoice_number": result["invoice_number"], "returncode": result["returncode"],
                    "status": result["status"], "line_number": None, "item_name": None,
                    "tax_classification_name": None, "tax_code": None, "tax_rate": None, "amount": None})
        result_df = spark.createDataFrame(output_rows,
            "invoice_id string, invoice_key string, invoice_number string, returncode string, status string, "
            "line_number string, item_name string, tax_classification_name string, tax_code string, tax_rate string, amount string")
        display(result_df.orderBy("invoice_number", "line_number"))
    else:
        print("没有构造出目标票请求；本次没有接口调用。")
    print(f"查验完成：返回记录 {len(results)} 张；返回分类编码的票 {sum(r['status'] == 'FOUND_WITH_CODE' for r in results)} 张；"
          f"待人工核对后可写入缓存 {len(cache_rows)} 张")

    if WRITE_POSITIVE_CACHE:
        if cache_rows:
            cache_schema = spark.table(CHECK_TABLE).schema
            cache_df = spark.createDataFrame(cache_rows, schema=cache_schema)
            merge_upsert(cache_df, CHECK_TABLE, ["invoice_key"])
            print(f"已将 {len(cache_rows)} 张含分类编码的成功票面幂等写入 {CHECK_TABLE}；后续需运行 WF-B 并核对商品组选用结果。")
        else:
            print("没有可写入的正向结果；缓存未改动。")
    else:
        print("只展示查验结果，未写入查验缓存、CSTG 或 DWD。")
