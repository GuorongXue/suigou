# Databricks notebook source
# MAGIC %md
# MAGIC # 客户五项补充取证与导出
# MAGIC 只读现有表，不运行 ETL、不写查验缓存。先运行取数，再按需要导出。
# MAGIC `run_sample_lookup=true` 仅查每类最多2张、合计最多6张三号码票；不会查询全量。
# MAGIC `output_dir` 填已有写权限的 `/Volumes/目录` 才导出 Excel；留空只展示结果。
# MAGIC 导出使用已脱敏 CSTG/DWD。全部字段保留，结构字段展开、数组/映射转 JSON；超长单元格在长值页分段保留。

# COMMAND ----------

dbutils.widgets.dropdown("run_sample_lookup", "false", ["false", "true"])
dbutils.widgets.text("output_dir", "")

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

from datetime import datetime
from decimal import Decimal
from pathlib import Path
import json
import re
import shutil
import tempfile
import uuid

from pyspark.sql import Window, functions as F, types as T

spark.catalog.setCurrentCatalog(CDP_CAT)
excel = spark.table(f"{CSTG_DB}.{CSTG_EXCEL_TBL}")
te = spark.table(f"{CSTG_DB}.{CSTG_TE_TBL}")
leqi = spark.table(f"{CSTG_DB}.{CSTG_LEQI_TBL}")
header = spark.table(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}")
items = spark.table(f"{DWD_DB}.{DWD_INVOICE_ITEM_TBL}")
summary = spark.table(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}")
reference = spark.table(f"cdp_prod.{CSTG_DB}.{TAX_CLASSIFICATION_REF_TBL}")
orgs = spark.table(f"{STG_DB}.{ORG_REF_TBL}")
exports = {}


def present(column):
    return ~F.lower(F.trim(F.coalesce(column.cast("string"), F.lit("")))).isin("", "nan", "none", "null")


def flat_for_excel(frame):
    columns = []

    def expand(fields, path=(), prefix=""):
        for field in fields:
            parts = (*path, field.name)
            name = prefix + field.name
            column = F.col(".".join(f"`{part}`" for part in parts))
            if isinstance(field.dataType, T.StructType):
                expand(field.dataType.fields, parts, name + "__")
            elif isinstance(field.dataType, (T.ArrayType, T.MapType)):
                columns.append(F.to_json(column, {"ignoreNullFields": "false"}).alias(name))
            else:
                columns.append(column.alias(name))

    expand(frame.schema.fields)
    result = frame.select(*columns)
    if len(set(result.columns)) != len(result.columns):
        raise ValueError("展开后的字段重名，停止导出")
    return result


def write_workbook(sheets, destination):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    destination = Path(destination)
    if destination.exists():
        raise FileExistsError(str(destination))
    workbook = Workbook(write_only=True)
    long_values = workbook.create_sheet("长值分段")
    long_values.append(["工作表", "数据行号", "字段", "分段序号", "原值片段"])
    counts = {}

    def text_cell(sheet, value):
        cell = WriteOnlyCell(sheet, value=value)
        cell.data_type = "s"
        return cell

    for title, frame in sheets.items():
        sheet = None
        count = 0
        for row in frame.toLocalIterator():
            if count % 1048575 == 0:
                number = count // 1048575 + 1
                sheet = workbook.create_sheet(f"{title[:25]}_{number}")
                sheet.freeze_panes = "A2"
                sheet.append(frame.columns)
            values = []
            for name, value in zip(frame.columns, row):
                text = None if value is None else str(value)
                if text is not None and len(text) > 32767:
                    for offset in range(0, len(text), 30000):
                        long_values.append([text_cell(long_values, sheet.title), str(count + 1),
                            text_cell(long_values, name), str(offset // 30000 + 1),
                            text_cell(long_values, text[offset:offset + 30000])])
                    text = f"[原值见长值分段：{sheet.title} / 数据行{count + 1} / {name}]"
                values.append(text_cell(sheet, text))
            sheet.append(values)
            count += 1
        if sheet is None:
            sheet = workbook.create_sheet(title[:25] + "_1")
            sheet.append(frame.columns)
        counts[title] = count
    with tempfile.TemporaryDirectory() as temporary:
        local = Path(temporary) / "export.xlsx"
        workbook.save(local)
        with local.open("rb") as source, destination.open("xb") as target:
            shutil.copyfileobj(source, target)
    return counts

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 三号码都有值：先取小批样例，核对两种号码路径
# MAGIC 三号码分别取历史 `source_header.invoice_no / invoice_code / e_invoice_no`，不使用已择优的 invoice_no 冒充原始三列。
# MAGIC 数电路径用 e_invoice_no；传统路径用 invoice_code + invoice_no。购方/日期/金额均取同一来源行。
# MAGIC 查询票种来自该来源记录在DWD对应票头的已映射值；85/86的数电路径分别试81/82，其余传统类型不能确定数电子类时并列试81/82，仅属探测，不修改票种。
# MAGIC 每个票种最多2张、总共最多6张；结果含请求路径、返回码、是否返回票面、商品行数、票面明细。查验结果不等于已回填。

# COMMAND ----------

excel_links = (header.select("invoice_id", "invoice_query_type_code", F.explode("source_references").alias("ref"))
    .filter(F.col("ref.source_system_code") == "excel")
    .select("invoice_id", "invoice_query_type_code", F.col("ref.source_record_id").alias("source_record_id")).distinct())
ambiguous_links = excel_links.groupBy("source_record_id").count().filter(F.col("count") > 1)
if ambiguous_links.limit(1).count():
    raise ValueError("同一Excel来源对应多个DWD票头或查询票种，停止取样，请先核对来源引用")
three_numbers = (excel.filter(present(F.col("source_header.invoice_no")) &
    present(F.col("source_header.invoice_code")) & present(F.col("source_header.e_invoice_no")))
    .join(excel_links, "source_record_id", "left"))
display(three_numbers.groupBy("fppz_name", "invoice_query_type_code").count().orderBy(F.desc("count")))
sample = (three_numbers.withColumn("_rank", F.row_number().over(Window.partitionBy("fppz_name")
    .orderBy("source_record_id"))).filter(F.col("_rank") <= 2).drop("_rank")
    .orderBy("fppz_name", "source_record_id").limit(6))
exports["01_三号码样例"] = {"历史来源全字段": flat_for_excel(sample)}
display(exports["01_三号码样例"]["历史来源全字段"])
platforms = {}
for org in orgs.select("nsrsbh", "sydwptbh").collect():
    tax_id = (org.nsrsbh or "").strip().upper()
    platform = (org.sydwptbh or "").strip()
    if tax_id and platform:
        if tax_id in platforms and platforms[tax_id] != platform:
            raise ValueError("同一购方对应多个平台编号")
        platforms[tax_id] = platform


def dual_number_requests(row):
    source = row["source_header"]
    query_type = row.get("invoice_query_type_code")
    digital_types = [query_type] if query_type in {"51", "61", "81", "82", "83", "84"} else (
        ["81"] if query_type == "85" else ["82"] if query_type == "86" else ["81", "82"])
    requests = [{"path": "数电号码", "fplx": code, "fphm": source["e_invoice_no"], "fpdm": None,
        "kpje": row.get("total"), "jym": None} for code in digital_types]
    if query_type in {"01", "02", "03", "04", "08", "10", "11", "14", "15", "85", "86", "87", "88"}:
        code = source.get("check_code") or source.get("jym") or row.get("check_code") or row.get("jym")
        digits = re.sub(r"[^0-9]", "", str(code or ""))
        basis = None if query_type in {"04", "10", "11", "14", "86"} else (
            row.get("total") if query_type in {"15", "88"} else row.get("amount"))
        requests.append({"path": "代码加传统号码", "fplx": query_type, "fphm": source["invoice_no"],
            "fpdm": source["invoice_code"], "kpje": basis,
            "jym": digits[-6:] if len(digits) >= 6 else None})
    return requests


_test = {"source_header": {"e_invoice_no": "1" * 20, "invoice_no": "00000001", "invoice_code": "0" * 12},
    "invoice_query_type_code": "86", "total": Decimal("0"), "amount": Decimal("0")}
assert [entry["fplx"] for entry in dual_number_requests(_test)] == ["82", "86"]
assert dual_number_requests(_test)[1]["kpje"] is None
assert dual_number_requests({**_test, "invoice_query_type_code": "85"})[1]["kpje"] == Decimal("0")

sample_results = []
run_sample_lookup = dbutils.widgets.get("run_sample_lookup") == "true"
if run_sample_lookup:
    for record in sample.toLocalIterator():
        row = record.asDict(recursive=True)
        buyer = (row.get("buyer_nsrsbh") or "").strip().upper()
        issue_date = row.get("kprq")
        if buyer not in platforms or issue_date is None:
            sample_results.append({"source_record_id": row["source_record_id"], "status": "NOT_CALLED_BUYER_OR_DATE"})
            continue
        for request in dual_number_requests(row):
            detail = {"source_record_id": row["source_record_id"], "path": request["path"],
                "fplx": request["fplx"], "fphm": request["fphm"], "fpdm": request["fpdm"],
                "buyer_tax_id": buyer, "kprq": issue_date.strftime("%Y%m%d"),
                "kpje": str(request["kpje"]) if request["kpje"] is not None else None,
                "has_jym": str(request["jym"] is not None)}
            try:
                outcome = leqi_check_invoice(platforms[buyer], buyer, request["fphm"], detail["kprq"],
                    fplx=request["fplx"], fpdm=request["fpdm"], jym=request["jym"],
                    kpje=float(request["kpje"]) if request["kpje"] is not None else None)
                invoice = outcome.get("invoice")
                raw_lines = invoice.get("hwxx") if isinstance(invoice, dict) else None
                if isinstance(raw_lines, str):
                    raw_lines = json.loads(raw_lines)
                detail.update(returncode=outcome.get("returncode"), status="INVOICE_RETURNED" if invoice is not None else "NO_INVOICE_RETURNED",
                    item_count=str(len(raw_lines)) if isinstance(raw_lines, list) else "0",
                    flagged=str(outcome.get("flagged")), safe_invoice=json.dumps(invoice, ensure_ascii=False, default=str) if invoice is not None else None)
            except Exception as exc:
                detail.update(returncode="EXC", status=type(exc).__name__)
            sample_results.append(detail)
else:
    print("未请求接口。确认样例后仅将 run_sample_lookup 改为 true；本本没有全量查验入口。")

# COMMAND ----------

if sample_results:
    request_columns = ["source_record_id", "path", "fplx", "fphm", "fpdm", "buyer_tax_id", "kprq", "kpje",
        "has_jym", "returncode", "status", "item_count", "flagged", "safe_invoice"]
    results_df = spark.createDataFrame([{name: str(row[name]) if row.get(name) is not None else None
        for name in request_columns} for row in sample_results],
        T.StructType([T.StructField(name, T.StringType()) for name in request_columns]))
    exports["01_三号码样例"]["接口实际结果"] = results_df
    display(results_df)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. Q6：原始输入与标准化结果对照
# MAGIC 20位数电号满足票类条件时直接作键；传统票为10/12位代码加8位号码，中间用“-”连接。
# MAGIC 类型/类别冲突会阻断生成键，即使号码有20位也不能据此认定号码错误。
# MAGIC “号码正常”只表示键已生成，不代表 TYPE_UNKNOWN 或重复报销引用等其他问题已解决。

# COMMAND ----------

Q6_REASONS = {
    "INVOICE_NUMBER_INVALID": "号码为空、占位文本或全零；无法用于发票身份匹配，不代表假票。",
    "INVOICE_NUMBER_FORMAT": "VAT来源号码不是8位或20位数字；标准化号码置空，不自动删位、补零或猜号。",
    "TYPE_CATEGORY_CONFLICT": "来源票种映射与来源发票类别冲突；先核原始invoice_type及invoice_category，不直接归责号码。",
    "INVOICE_KEY_MISSING": "未满足生成键条件，是结果码；具体原因需结合号码、代码、票种及类别判断。",
    "TYPE_UNKNOWN": "来源票种未映射；单独出现时不证明号码无效，类别及号码可能仍足以生成键。",
    "REPEATED_INVOICE_REFERENCE": "同键有多条来源引用，需核对报销单；不等于已经重复报销。",
    "INVOICE_DATE_INVALID": "日期缺失、占位或超出允许范围；与号码格式是独立问题。",
    "PARTIAL_EXPENSE_MATCH": "费用匹配不完整；与号码格式是独立问题。",
}
reason_map = F.create_map(*[F.lit(value) for pair in Q6_REASONS.items() for value in pair])
q6 = (te.withColumn("原始发票号码", F.get_json_object("source_invoice", "$.invoice_number"))
    .withColumn("原始发票代码", F.get_json_object("source_invoice", "$.invoice_code"))
    .withColumn("原始票种", F.get_json_object("source_invoice", "$.invoice_type"))
    .withColumn("原始类别", F.get_json_object("source_invoice", "$.invoice_category"))
    .withColumn("说明", F.concat_ws("；", F.transform("quality_issues", lambda code: F.coalesce(reason_map[code], code))))
    .withColumn("号码与键判定", F.when(present(F.col("invoice_key")), "已生成键，仅此项正常")
        .when(F.array_contains("quality_issues", "TYPE_CATEGORY_CONFLICT"), "票种与类别冲突，暂停生成键")
        .otherwise("未生成键，结合原始字段与问题码核对")))
exports["02_Q6逐条对照"] = {"TE来源全字段": flat_for_excel(q6)}
display(q6.groupBy("号码与键判定").count())

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 历史无商品明细：全量来源数据
# MAGIC 按CSTG历史来源 items 为空筛选，不因乐企后来补齐而排除历史源记录。保留历史信息汇总表 source_header 的全部已接入字段。
# MAGIC “特定业务类型”取历史标准化 special_biz_type；多种类型及原属性仍保留在完整字段中，不编造空字段。

# COMMAND ----------

history_no_items = (excel.filter(F.coalesce(F.size("items"), F.lit(0)) <= 0)
    .withColumn("发票代码", F.col("source_header.invoice_code"))
    .withColumn("发票号码", F.col("source_header.invoice_no"))
    .withColumn("数电发票号码", F.col("source_header.e_invoice_no"))
    .withColumn("销方识别号", F.col("seller_nsrsbh")).withColumn("销方名称", F.col("seller_name"))
    .withColumn("购方识别号", F.col("buyer_nsrsbh")).withColumn("购买方名称", F.col("buyer_name"))
    .withColumn("开票日期", F.col("kprq")).withColumn("特定业务类型", F.col("special_biz_type"))
    .withColumn("发票来源", F.col("invoice_source")).withColumn("发票票种", F.col("fppz_name"))
    .withColumn("备注", F.col("remark")))
exports["03_历史无商品明细全量"] = {"历史来源全字段": flat_for_excel(history_no_items)}
print(f"历史来源无商品明细：{history_no_items.count()} 条来源记录；不截样。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 缺税收分类编码：发票层级与商品层级
# MAGIC 以选用商品行至少一行缺编码定位，区分整票全缺和部分缺；不将无商品明细混入。
# MAGIC 工作簿保留完整DWD票头、全部来源商品行（含is_selected）、完整DWS、关联的三源CSTG。
# MAGIC 222口径另列：主来源Excel/乐企、整票全缺、销方不含“税务局”；不将其与全部缺码发票混称。

# COMMAND ----------

missing_stats = (items.filter(F.col("is_selected") == True).groupBy("invoice_id")
    .agg(F.count("*").alias("选用商品行数"), F.sum((~present(F.col("tax_classification_code"))).cast("long")).alias("缺编码商品行数"))
    .filter(F.col("缺编码商品行数") > 0)
    .withColumn("缺码范围", F.when(F.col("选用商品行数") == F.col("缺编码商品行数"), "整票全缺").otherwise("部分商品缺失")))
missing_headers = (header.join(missing_stats, "invoice_id", "inner")
    .withColumn("属于原222筛选口径", F.col("source_system_code").isin("excel", "leqi") &
        (F.col("缺码范围") == "整票全缺") & ~F.coalesce(F.col("seller_name"), F.lit("")).contains("税务局")))
missing_ids = missing_headers.select("invoice_id")
missing_references = (missing_headers.select(F.explode("source_references").alias("ref"))
    .select(F.col("ref.source_system_code").alias("source"), F.col("ref.source_record_id").alias("source_record_id")).distinct())
missing_lines = (items.join(missing_ids, "invoice_id", "left_semi")
    .withColumn("本行缺编码", ~present(F.col("tax_classification_code"))))
exports["04_缺编码发票详细数据"] = {"DWD发票全字段": flat_for_excel(missing_headers),
    "DWD全部商品来源行": flat_for_excel(missing_lines),
    "DWS全字段": flat_for_excel(summary.join(missing_ids, "invoice_id", "left_semi"))}
for source, frame in (("excel", excel), ("leqi", leqi), ("te", te)):
    exports["04_缺编码发票详细数据"][f"CSTG_{source}全字段"] = flat_for_excel(frame.join(
        missing_references.filter(F.col("source") == source).select("source_record_id"), "source_record_id", "left_semi"))
display(missing_headers.groupBy("source_system_code", "缺码范围", "属于原222筛选口径").count())

missing_selected_lines = (items.filter((F.col("is_selected") == True) & ~present(F.col("tax_classification_code")))
    .alias("item").join(header.alias("invoice"), "invoice_id", "inner")
    .select(F.struct("invoice.*").alias("invoice"), F.struct("item.*").alias("item")))
whole_missing_ids = missing_headers.filter(F.col("属于原222筛选口径")).select("invoice_id")
whole_missing_lines = (items.join(whole_missing_ids, "invoice_id", "left_semi").alias("item")
    .join(header.alias("invoice"), "invoice_id", "inner")
    .select(F.struct("invoice.*").alias("invoice"), F.struct("item.*").alias("item")))
exports["04_5c缺码商品全字段"] = {"发票及缺码选用商品": flat_for_excel(missing_selected_lines)}
exports["04_5d整票缺码全字段"] = {"发票及全部来源商品": flat_for_excel(whole_missing_lines)}
display(missing_selected_lines)
display(whole_missing_lines)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 参考表缺编码与税率/征收率均空：分别列全
# MAGIC 限采购轨规则1当前原因为 TAX_REFERENCE_UNRESOLVED 的发票，逐商品编码与未删除参考记录对照。
# MAGIC 缺编码=有效参考记录不存在；双空=编码存在，但全部有效记录税率和征收率均无非空值。0不按空处理。
# MAGIC 36/14为前次统计，本次打印实数；不可解析税率等其他情况不混入这两份清单。
# MAGIC 使用当前PROD参考表的CN10未删除记录对照，不冒充原税检历史版本复算。

# COMMAND ----------

unresolved_ids = (summary.select("invoice_id", F.explode("tax_results").alias("rule"))
    .filter((F.col("rule.track") == "purchase") & (F.col("rule.rule_no") == 1) &
        (F.col("rule.reason_code") == "TAX_REFERENCE_UNRESOLVED")).select("invoice_id").distinct())
rate_text = F.regexp_replace(F.regexp_replace(F.col("tax_rate_expression"), "％", "%"), r"\s+", "")
exempt_rate = rate_text.isin("***", "免税") | rate_text.rlike(
    r"^(?:0\.(?:01|02|015|05)0*|(?:1|2|5)(?:\.0+)?%|1\.50*%)$")
deduction = F.trim(F.col("deduction_amount"))
positive_deduction = F.when(deduction.rlike(r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$"),
    deduction.cast("decimal(38,10)") > 0).otherwise(F.lit(False))
usage = (items.filter(F.col("is_selected") == True).join(unresolved_ids, "invoice_id", "left_semi")
    .filter(~F.coalesce(exempt_rate | positive_deduction, F.lit(False)))
    .withColumn("编码", F.trim("tax_classification_code")).filter(present(F.col("编码")))
    .groupBy("编码").agg(F.countDistinct("invoice_id").alias("涉及发票数"), F.count("*").alias("商品行数")))
active_reference = reference.filter((F.col("is_del") == 0) & (F.col("company_code") == "CN10"))\
    .withColumn("编码", F.trim("sphfwssflhbbm"))
reference_state = (active_reference.groupBy("编码").agg(F.count("*").alias("有效参考行数"),
    F.max((present(F.col("zzssl")) | present(F.col("zsl"))).cast("int")).alias("存在税率或征收率"),
    F.concat_ws(" | ", F.sort_array(F.collect_set("zzssl"))).alias("参考税率原文"),
    F.concat_ws(" | ", F.sort_array(F.collect_set("zsl"))).alias("参考征收率原文")))
missing_reference_codes = usage.join(reference_state.select("编码"), "编码", "left_anti").orderBy("编码")
empty_rate_codes = (usage.join(reference_state, "编码", "inner").filter(F.col("存在税率或征收率") == 0).orderBy("编码"))
exports["05_参考编码清单"] = {"参考表缺编码": missing_reference_codes, "税率征收率均空": empty_rate_codes,
    "双空编码参考原行全字段": flat_for_excel(active_reference.join(empty_rate_codes.select("编码"), "编码", "left_semi"))}
display(missing_reference_codes)
display(empty_rate_codes)
print(f"缺编码：{missing_reference_codes.count()} 个（前次36）；税率与征收率均空：{empty_rate_codes.count()} 个（前次14）。")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. 生成 Excel 文件
# MAGIC 填写有权限的output_dir后可单独重跑本单元，不重复接口请求。若未安装openpyxl，先在独立单元执行 `%pip install openpyxl`，会话重启后保持run_sample_lookup=false。
# MAGIC 全量逐行导出，不经toPandas；长号码和编码全部写文本，防科学计数法及公式执行。文件名含随机后缀，不覆盖原文件。

# COMMAND ----------

output_dir = dbutils.widgets.get("output_dir").strip()
if output_dir:
    directory = Path(output_dir)
    if not output_dir.startswith("/Volumes/") or not directory.is_dir():
        raise ValueError("output_dir必须为已存在且有写权限的/Volumes/目录")
    suffix = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:8]
    for name, sheets in exports.items():
        destination = directory / f"{name}_{suffix}.xlsx"
        print(str(destination), write_workbook(sheets, destination))
else:
    print("未填写output_dir，尚未生成Excel。各表已保留在exports；填写有写权限的/Volumes/目录后仅重跑本单元。")