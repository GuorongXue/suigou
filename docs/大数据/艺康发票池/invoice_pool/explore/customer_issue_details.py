# Databricks notebook source
# MAGIC %md
# MAGIC # 发票池数据问题明细（客户核对用）
# MAGIC 对应《数据处理逻辑与DWS现状说明》里的 C-01~C-12（需客户确认）和 D-01~D-04（数据问题）。只读，不写任何表。
# MAGIC
# MAGIC ## 怎么读这份结果
# MAGIC - **每一项都按同样顺序**：问题是什么 → 涉及多少 → 来源里是不是已经这样 → 具体是哪几张发票、哪一行。
# MAGIC - **发票数**是发票张数，**商品行数**是发票上的商品明细行数，一张发票可以有多行。
# MAGIC - **来源系统**：历史Excel（税务局导出文件，经客户加工成源视图）、乐企（接口归集）、乐企定向查验、T&E（报销系统）。
# MAGIC - **每张明细表都带这几列**：开票日期、开票时间、公司代码、机构税号、机构名称、乐企平台编号。后四列是购方机构（实体），取自 `stg.iih_ref_org`，按发票购方所属公司代码关联；开票时间是来源给出的实际开票时间，T&E 只有日期时为空。
# MAGIC - **展示数量**：每种问题按“来源系统 × 公司代码（CN）× 品名 × 税收分类编码”各取最多 5 行，不足 5 行全部保留；没有商品维度的问题按“来源系统 × 公司代码”取样。子问题分别取样，不先截取发票；汇总仍使用全量数据。组合很多时，样例总数仍可能较多。
# MAGIC - **来源记录号**：历史Excel是客户历史库里的发票身份号（`srv.vw_invoice_query.invoice_identity_id`），乐企是乐企记录号，T&E是报销系统发票号。拿它可以回到来源里找到原记录。
# MAGIC - **“来源里是不是已经这样”的对照表**：把同一个问题在**客户提供的源视图**和**我方加工后的数据**里各数一遍。两边比例一样，说明问题在来源里就存在，不是我方加工造成；源视图里有、我方没有，才是我方的问题。
# MAGIC
# MAGIC ## 数据从哪里来（数据经过的几层）
# MAGIC | 层 | 内容 | 负责 |
# MAGIC |---|---|---|
# MAGIC | ① 原始文件 | 税务局导出的 Excel | 客户 |
# MAGIC | ② 客户源视图 | `srv.vw_invoice_query`（票头）、`srv.vw_invoice_line_query`（商品行）、`cstg.invoice_business_attribute`（业务属性，带原始文件名、工作表、行号） | 客户，由原始 Excel 加工而来 |
# MAGIC | ③ 我方标准化 | 各来源统一格式 | 我方 |
# MAGIC | ④ 我方合并 | 同一张发票的多来源合并成一条 | 我方 |
# MAGIC | ⑤ 税检结果 | 14 条规则的判定 | 我方 |
# MAGIC
# MAGIC 本笔记本能对比 ② 与 ④⑤。② 与 ① 的对比需要原始文件，另见 `raw_excel_inspect`。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

# MAGIC %md
# MAGIC ## 0. 读表与公共函数

# COMMAND ----------

from pyspark.sql import Window, functions as F

spark.catalog.setCurrentCatalog(CDP_CAT)
SAMPLES_PER_GROUP = 5

summary = spark.table(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}")
header = spark.table(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}")
items = spark.table(f"{DWD_DB}.{DWD_INVOICE_ITEM_TBL}").filter("is_selected = true")
elements = spark.table(f"{DWD_DB}.{DWD_INVOICE_ELEMENT_TBL}").filter("is_selected = true")
reference = spark.table(f"{CSTG_DB}.{TAX_CLASSIFICATION_REF_TBL}").filter(F.col("is_deleted") == 0)
rules = spark.table(f"{DWS_DB}.{REF_TAX_RULE_TBL}").select("rule_no", F.col("rule_text").alias("规则内容"))
org_raw = spark.table(f"{STG_DB}.{ORG_REF_TBL}").select("nsrsbh", "company_code", "org_name", "sydwptbh")
# 一个公司代码对应多个税号时合并列出，不重复发票行
entity = (org_raw.groupBy(F.col("company_code").alias("公司代码")).agg(
    F.concat_ws(",", F.collect_set("nsrsbh")).alias("机构税号"),
    F.concat_ws(",", F.collect_set("org_name")).alias("机构名称"),
    F.concat_ws(",", F.collect_set("sydwptbh")).alias("乐企平台编号")))
src_header = spark.table(f"{CDP_CAT}.srv.vw_invoice_query")
src_line = spark.table(f"{CDP_CAT}.srv.vw_invoice_line_query")
src_attr = spark.table(f"{CDP_CAT}.cstg.invoice_business_attribute")
dwd_excel_items = items.filter(F.col("source_system_code") == "excel")

SOURCE_NAMES = {"excel": "历史Excel", "leqi": "乐企", "leqi_check": "乐企定向查验", "te": "T&E"}
TRACK_NAMES = {"purchase": "采购", "te": "T&E"}
ACTION_NAMES = {"BLOCK": "拦截", "WARN": "提示", "ALLOW": "通过", "UNKNOWN": "未知"}
STATUS_NAMES = {"COMPLETED": "已完成", "INCOMPLETE": "待业务确认", "DATA_INSUFFICIENT": "数据不足",
    "NOT_CHECKED": "不参与税检", "ERROR": "程序异常"}


def label(column, mapping):
    return F.create_map(*[F.lit(part) for pair in mapping.items() for part in pair])[column]


def chinese(frame, mapping):
    return frame.select(*[F.col(old).alias(new) for old, new in mapping.items() if old in frame.columns])


invoices = header.select("invoice_id", "invoice_number", "invoice_code", "invoice_date", "source_system_code",
    "buyer_name", "total_amount", "company_code",
    F.concat_ws(" | ", F.transform("source_references", lambda ref: F.concat_ws(":", ref["source_system_code"], ref["source_record_id"]))).alias("来源记录号"))
reference_by_code = (reference.groupBy("merged_tax_category_code").agg(
    F.concat_ws(",", F.collect_set("vat_rate")).alias("参考表税率"),
    F.concat_ws(",", F.collect_set("levy_rate")).alias("参考表征收率")))
invoice_info = (header.select("invoice_id", F.col("invoice_date").alias("开票日期"), F.col("invoice_datetime").alias("开票时间"),
    F.col("company_code").alias("公司代码")).join(entity, "公司代码", "left"))
INFO_NAMES = {name: name for name in ("开票日期", "开票时间", "公司代码", "机构税号", "机构名称", "乐企平台编号")}
LINE_NAMES = {"invoice_number": "发票号码", "invoice_code": "发票代码", **INFO_NAMES, "来源系统": "来源系统", "source_record_id": "来源记录号",
    "line_number": "来源行号", "item_name": "品名", "unit_of_measure": "单位", "tax_classification_code": "税收分类编码",
    "tax_rate_expression": "票面税率", "deduction_amount": "扣除金额"}


def rule_hits(rule_no, reasons, track="purchase"):
    return (summary.select("invoice_id", F.explode("tax_results").alias("r"))
        .filter((F.col("r.rule_no") == rule_no) & (F.col("r.track") == track) & F.col("r.reason_code").isin(*reasons))
        .select("invoice_id", F.col("r.reason_code").alias("reason_code"), F.col("r.evidence_json").alias("evidence_json")))


def invoice_ids(hits):
    return hits.select("invoice_id").distinct()


def display_samples(frame, problem, variants=()):
    groups = ["问题", "来源系统", "公司代码"]
    groups += [name for name in ("品名", "税收分类编码") if name in frame.columns]
    groups += list(variants)
    details = frame.withColumn("问题", F.lit(problem))
    ordering = [F.col(name).cast("string").asc_nulls_last() for name in frame.columns]
    window = Window.partitionBy(*groups).orderBy(*ordering)
    sampled = (details.withColumn("_sample_row", F.row_number().over(window))
        .filter(F.col("_sample_row") <= SAMPLES_PER_GROUP).drop("_sample_row"))
    display(sampled.select("问题", *frame.columns).orderBy(*groups, *ordering))


def count_by_source(hits):
    return (hits.select("invoice_id").distinct().join(invoices.select("invoice_id", "source_system_code"), "invoice_id")
        .groupBy("source_system_code").agg(F.count("*").alias("发票数"))
        .select(label(F.col("source_system_code"), SOURCE_NAMES).alias("来源系统"), "发票数").orderBy(F.col("发票数").desc()))


def line_base(ids=None):
    selected = items if ids is None else items.join(ids, "invoice_id", "left_semi")
    return (selected.join(invoices.select("invoice_id", "invoice_number", "invoice_code"), "invoice_id")
        .join(invoice_info, "invoice_id", "left")
        .withColumn("来源系统", label(F.col("source_system_code"), SOURCE_NAMES)))


def show_layers(rows):
    data = [(name, int(total), int(bad), round(bad / total * 100, 2) if total else None) for name, total, bad in rows]
    display(spark.createDataFrame(data, "`统计范围` STRING, `总数` BIGINT, `有这种情况的数量` BIGINT, `占比百分比` DOUBLE"))


def rate_kind(column):
    text = F.trim(F.coalesce(column, F.lit("")))
    return (F.when(text.contains("免税"), "免税").when(text.contains("不征税"), "不征税").when(text.contains("零税率"), "零税率")
        .when(text.rlike(r"^0(\.0+)?%?$"), "0%").when(text.rlike(r"^(1(\.0+)?%|0\.01)$"), "减按1%"))


def unit_invalid(column):
    return F.trim(F.coalesce(column, F.lit(""))).isin("", "批", "批次", "P")


def is_goods(column):
    return F.trim(F.coalesce(column, F.lit(""))).startswith("1")


def blank(column):
    return F.trim(F.coalesce(column.cast("string"), F.lit(""))) == ""


N = dict(src_invoices=src_header.count(), src_lines=src_line.count(), dwd_excel_lines=dwd_excel_items.count())
print(f"客户源视图：{N['src_invoices']:,} 张发票、{N['src_lines']:,} 行商品；我方DWD选用历史Excel的商品行 {N['dwd_excel_lines']:,} 行")
display(summary.join(invoices.select("invoice_id", "source_system_code"), "invoice_id").groupBy("source_system_code").agg(F.count("*").alias("发票数"))
    .select(label(F.col("source_system_code"), SOURCE_NAMES).alias("主来源系统"), "发票数").orderBy(F.col("发票数").desc()))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 税检结果总览（采购轨道）
# MAGIC **这张表说明什么**：14 条税检规则各出现了几种结果。“已触发”是命中规则；“无法判定”表示数据不足或待业务确认，不等于违规；“不适用”表示这张发票不涉及该规则。
# MAGIC 下面各项的数字都来自这里。

# COMMAND ----------

EXECUTION_NAMES = {"triggered": "已触发（命中规则）", "not_triggered": "未触发（通过）", "not_applicable": "不适用",
    "data_insufficient": "无法判定：数据不足", "pending_confirmation": "无法判定：待业务确认", "error": "程序异常"}
display(summary.select(F.explode("tax_results").alias("r")).filter(F.col("r.track") == "purchase")
    .select(F.col("r.rule_no").alias("rule_no"), F.col("r.execution_status").alias("状态"), F.col("r.reason_code").alias("原因码"))
    .groupBy("rule_no", "状态", "原因码").agg(F.count("*").alias("发票数"))
    .join(rules, "rule_no").select(F.col("rule_no").alias("规则号"), "规则内容", label(F.col("状态"), EXECUTION_NAMES).alias("结果"), "原因码", "发票数")
    .orderBy("规则号", F.col("发票数").desc()))

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-01 规则1：减按1%、免税、不征税、0% 的商品行
# MAGIC **问题**：规则1核对“票面税率”与“税收分类编码参考表”里的税率是否一致。有些商品行票面写的是减按1%、免税、不征税或0%，和参考表（例如 13%、3%）不一样，但这属于税收政策口径。
# MAGIC **我们怎么处理**：不判违规，整张发票记“待业务确认”。
# MAGIC **需要客户确认**：这几类是否视为与参考表匹配；如果不匹配，采购和 T&E 分别怎么处置。
# MAGIC
# MAGIC **下面几张表**：① 各类别涉及的发票数和商品行数；② 这些发票来自哪个来源系统；③ 来源对照；④ 各来源、公司、商品、税率类别各取 5 行（“参考表税率”是参考表对该编码给出的税率）。

# COMMAND ----------

policy = rule_hits(1, ["TAX_RATE_POLICY_PENDING"])
POLICY_NAMES = {"reduced_levy_1pct": "减按1%征收率", "exempt": "免税", "non_taxable": "不征税", "zero_rate": "零税率", "zero_percent": "0%"}
display(policy.select("invoice_id", F.explode(F.from_json("evidence_json", "policy_lines MAP<STRING,INT>").getField("policy_lines")).alias("kind", "lines"))
    .groupBy("kind").agg(F.countDistinct("invoice_id").alias("发票数"), F.sum("lines").alias("商品行数"))
    .select(label(F.col("kind"), POLICY_NAMES).alias("税率类别"), "发票数", "商品行数").orderBy(F.col("发票数").desc()))
display(count_by_source(policy))
show_layers([
    ("客户源视图：这几类税率的商品行", N["src_lines"], src_line.filter(rate_kind(F.col("tax_rate_raw")).isNotNull()).count()),
    ("我方：选用历史Excel的商品行", N["dwd_excel_lines"], dwd_excel_items.filter(rate_kind(F.col("tax_rate_expression")).isNotNull()).count())])
sample = (line_base(invoice_ids(policy)).join(reference_by_code, F.trim(F.col("tax_classification_code")) == F.col("merged_tax_category_code"), "left")
    .withColumn("判断类别", rate_kind(F.col("tax_rate_expression"))).filter(F.col("判断类别").isNotNull()))
display_samples(chinese(sample, {**LINE_NAMES, "参考表税率": "参考表税率", "参考表征收率": "参考表征收率", "判断类别": "判断类别"}),
    "C-01 税率政策待确认", ("判断类别",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-02 规则1：参考表缺编码，或编码没有税率
# MAGIC **问题**：商品行的税收分类编码在“税收分类编码参考表”里查不到税率：要么参考表没有这个编码，要么有这个编码（多为汇总级编码）但税率为空。
# MAGIC **我们怎么处理**：无法判定，整张发票记“数据不足”。
# MAGIC **需要客户确认**：补充参考表，或说明这类编码怎么处理（视为通过、提示、拦截）。参考表由客户提供，缺失需要客户补。
# MAGIC
# MAGIC **下面几张表**：① 哪些编码、涉及多少发票；② 来源系统分布；③ 样例商品行。

# COMMAND ----------

unresolved = rule_hits(1, ["TAX_REFERENCE_UNRESOLVED"])
unresolved_lines = (items.join(unresolved.select("invoice_id"), "invoice_id", "left_semi")
    .withColumn("code", F.trim(F.coalesce("tax_classification_code", F.lit("")))).filter(F.col("code") != "")
    .join(reference_by_code, F.col("code") == F.col("merged_tax_category_code"), "left")
    .filter(F.col("merged_tax_category_code").isNull() | ((F.col("参考表税率") == "") & (F.col("参考表征收率") == "")))
    .withColumn("原因", F.when(F.col("merged_tax_category_code").isNull(), "参考表里没有这个编码").otherwise("参考表里有编码但没有税率")))
display(unresolved_lines.groupBy(F.col("code").alias("税收分类编码"), "原因").agg(F.countDistinct("invoice_id").alias("发票数"), F.count("*").alias("商品行数"))
    .orderBy(F.col("发票数").desc()).limit(30))
display(count_by_source(unresolved))
display_samples(chinese(line_base(invoice_ids(unresolved_lines)).join(
        unresolved_lines.select("invoice_id", "source_record_id", "line_number", "原因"), ["invoice_id", "source_record_id", "line_number"]),
    {**LINE_NAMES, "原因": "原因"}), "C-02 参考表缺编码或税率", ("原因",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-03 规则1：票面税率不在参考允许范围
# MAGIC **问题**：票面税率和参考表给出的税率、征收率都对不上（例如票面 9%，参考表 13%/3%）。
# MAGIC **我们怎么处理**：判“命中”，采购拦截，T&E 提示。
# MAGIC **需要客户确认**：请抽样看下面的样例，确认这些命中是否符合预期，参考表的税率和征收率是否就是允许范围。
# MAGIC
# MAGIC **下面几张表**：① 最常见的“票面税率 vs 参考表税率”组合；② 来源系统分布；③ 样例商品行。

# COMMAND ----------

mismatch = rule_hits(1, ["TAX_RATE_MISMATCH"])
mismatch_codes = mismatch.select("invoice_id", F.explode(F.from_json("evidence_json", "codes ARRAY<STRING>").getField("codes")).alias("code"))
mismatch_lines = (items.join(mismatch_codes, (items["invoice_id"] == mismatch_codes["invoice_id"]) & (F.trim(items["tax_classification_code"]) == mismatch_codes["code"]), "left_semi")
    .join(reference_by_code, F.trim(F.col("tax_classification_code")) == F.col("merged_tax_category_code"), "left"))
display(mismatch_lines.groupBy(F.col("tax_rate_expression").alias("票面税率"), "参考表税率", "参考表征收率").agg(F.countDistinct("invoice_id").alias("发票数"))
    .orderBy(F.col("发票数").desc()).limit(30))
display(count_by_source(mismatch))
mismatch_detail = (mismatch_lines.join(invoices.select("invoice_id", "invoice_number", "invoice_code"), "invoice_id")
    .join(invoice_info, "invoice_id", "left")
    .withColumn("来源系统", label(F.col("source_system_code"), SOURCE_NAMES)))
display_samples(chinese(mismatch_detail, {**LINE_NAMES, "参考表税率": "参考表税率", "参考表征收率": "参考表征收率"}), "C-03 税率不在参考范围", ("票面税率",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-04 规则5：货物类商品行“单位”为空
# MAGIC **问题**：货物类商品（税收分类编码首位为 1）的“单位”是空、“批”、“批次”或“P”。
# MAGIC **我们怎么处理**：判“命中”，采购拦截；服务类（编码首位 2~6）豁免。
# MAGIC **需要客户确认**：① 历史Excel来源是否适用本规则；② 服务类豁免范围；③ 货物类单位为空是否一律拦截。
# MAGIC
# MAGIC **重点看对照表**：如果客户源视图里单位为空的比例本来就很高，说明是来源数据没有单位，而不是我方丢失。

# COMMAND ----------

unit_hits = rule_hits(5, ["GOODS_UNIT_INVALID"])
src_goods = src_line.filter(is_goods(F.col("tax_category_code")))
dwd_goods = dwd_excel_items.filter(is_goods(F.col("tax_classification_code")))
show_layers([
    ("客户源视图：全部商品行，单位为空/批/批次/P", N["src_lines"], src_line.filter(unit_invalid(F.col("unit"))).count()),
    ("客户源视图：货物类商品行，单位为空/批/批次/P", src_goods.count(), src_goods.filter(unit_invalid(F.col("unit"))).count()),
    ("我方：选用历史Excel的全部商品行", N["dwd_excel_lines"], dwd_excel_items.filter(unit_invalid(F.col("unit_of_measure"))).count()),
    ("我方：选用历史Excel的货物类商品行", dwd_goods.count(), dwd_goods.filter(unit_invalid(F.col("unit_of_measure"))).count())])
display(count_by_source(unit_hits))
display_samples(chinese(line_base(invoice_ids(unit_hits)).filter(unit_invalid(F.col("unit_of_measure")) & is_goods(F.col("tax_classification_code"))), LINE_NAMES),
    "C-04 货物单位无效", ("单位",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-05 规则2：购方名称与机构主数据名称不一致
# MAGIC **问题**：发票上的购买方名称，和我方机构主数据（`stg.iih_ref_org`）里同税号的名称对不上。
# MAGIC **我们怎么处理**：全半角括号、空白、“名称：”标签的差异已忽略；漏字、缺括号、简称、旧名称仍判不一致，采购拦截。
# MAGIC **需要客户确认**：机构主数据名称是否唯一标准，哪些差异（简称、旧名称）可视为一致。
# MAGIC
# MAGIC **下面几张表**：① 最常见的名称差异；② 来源系统分布；③ 样例发票。“票面购方名称”由来源系统提供，“机构主数据名称”是我方参照。

# COMMAND ----------

name_hits = rule_hits(2, ["BUYER_NAME_MISMATCH"])
display(name_hits.join(invoices, "invoice_id").join(invoice_info, "invoice_id", "left")
    .groupBy(F.col("buyer_name").alias("票面购方名称"), F.col("机构名称").alias("机构主数据名称")).agg(F.countDistinct("invoice_id").alias("发票数")).orderBy(F.col("发票数").desc()).limit(50))
display(count_by_source(name_hits))
display_samples(invoice_ids(name_hits).join(invoices, "invoice_id").join(invoice_info, "invoice_id", "left")
    .select(F.col("invoice_number").alias("发票号码"), F.col("invoice_code").alias("发票代码"), "开票日期", "开票时间", label(F.col("source_system_code"), SOURCE_NAMES).alias("来源系统"),
        "来源记录号", F.col("buyer_name").alias("票面购方名称"), F.col("机构名称").alias("机构主数据名称"), "公司代码", "机构税号", "乐企平台编号"),
    "C-05 购方名称不一致")

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-06 历史Excel发票没有商品明细
# MAGIC **问题**：一批历史Excel发票只有票头，没有商品明细，规则 1、3、4、5、6、12、14 都无法检查。
# MAGIC **我们怎么处理**：无法判定，记“数据不足”。
# MAGIC **需要客户确认**：源头能不能补明细；补不了的这批发票怎么处理。
# MAGIC
# MAGIC **重点看对照表**：客户源视图里这批发票本来就没有明细（以及客户自己标注的原因），就是来源问题。

# COMMAND ----------

no_items = rule_hits(1, ["NO_ITEM_DATA"])
src_no_lines = src_header.join(src_line.select("invoice_identity_id").distinct(), "invoice_identity_id", "left_anti")
show_layers([
    ("客户源视图：没有任何商品行的发票", N["src_invoices"], src_no_lines.count()),
    ("我方税检：规则1因无商品明细无法判定的发票", summary.count(), no_items.select("invoice_id").distinct().count())])
display(src_no_lines.groupBy(F.col("historical_line_source_status").alias("客户标注的明细来源状态"), F.col("has_line_detail").alias("客户标注是否有明细"))
    .agg(F.count("*").alias("发票数")).orderBy(F.col("发票数").desc()))
display_samples(invoice_ids(no_items).join(invoices, "invoice_id").join(invoice_info, "invoice_id", "left")
    .select(F.col("invoice_number").alias("发票号码"), F.col("invoice_code").alias("发票代码"), "开票日期", "开票时间",
        label(F.col("source_system_code"), SOURCE_NAMES).alias("来源系统"), "来源记录号", F.col("total_amount").alias("价税合计"),
        "公司代码", "机构税号", "机构名称", "乐企平台编号"), "C-06 无商品明细")

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-07 规则9、10：不动产发票地址缺失；销售与出租无法区分
# MAGIC **问题**：不动产（销售或出租）发票要求备注里有详细地址。历史Excel的不动产发票只有车牌、产权证号等属性，**没有地址**；乐企和定向查验的不动产发票地址是齐的。另外现有要素类型不区分销售和出租。
# MAGIC **我们怎么处理**：没有地址的记“数据不足”，不当作缺地址命中。
# MAGIC **需要客户确认**：历史Excel能不能提供不动产地址；销售和出租怎么区分。
# MAGIC
# MAGIC **下面几张表**：① 各来源的不动产发票里有地址的数量；② 客户源属性表里到底有哪些属性（看有没有地址）；③ 样例发票在**原始Excel里的文件、工作表、行号**，拿它可以直接打开原文件核对。

# COMMAND ----------

address_missing = rule_hits(9, ["PROPERTY_ADDRESS_UNAVAILABLE"])
property_elements = elements.filter(F.col("element_type") == "property_transaction_or_lease")
has_address = ~F.lower(F.trim(F.coalesce("property_address", F.lit("")))).isin("", "nan")
display(property_elements.groupBy("source_system_code").agg(F.countDistinct("invoice_id").alias("不动产发票数"),
    F.countDistinct(F.when(has_address, F.col("invoice_id"))).alias("其中有地址的发票数"))
    .select(label(F.col("source_system_code"), SOURCE_NAMES).alias("来源系统"), "不动产发票数", "其中有地址的发票数"))
display(src_attr.groupBy(F.col("source_sheet_family").alias("原始工作表类别"), F.col("attribute_group").alias("属性组"), F.col("attribute_name").alias("属性名"))
    .agg(F.count("*").alias("属性行数"), F.sum((~blank(F.col("attribute_value"))).cast("int")).alias("有值的行数")).orderBy("原始工作表类别", F.col("属性行数").desc()).limit(100))
address_like = src_attr.filter(F.col("attribute_name").rlike("地址|坐落|address|dz"))
print(f"客户源属性表中，属性名含“地址/坐落”的行数：{address_like.count():,}（为0表示源头属性里根本没有地址这一项）")
excel_ids = (property_elements.filter(F.col("source_system_code") == "excel").join(invoice_ids(address_missing), "invoice_id", "left_semi")
    .select("invoice_id", F.col("source_record_id").alias("invoice_identity_id")).distinct())
display_samples(src_attr.join(excel_ids, "invoice_identity_id").join(invoices.select("invoice_id", "invoice_number"), "invoice_id").join(invoice_info, "invoice_id", "left")
    .select(F.col("invoice_number").alias("发票号码"), F.lit("历史Excel").alias("来源系统"), "开票日期", "开票时间", "公司代码", "机构税号", "机构名称", "乐企平台编号",
        F.col("source_file").alias("原始文件"), F.col("source_sheet").alias("工作表"), F.col("source_row_no").alias("原始行号"),
        F.col("attribute_group").alias("属性组"), F.col("attribute_name").alias("属性名"), (~blank(F.col("attribute_value"))).alias("该行是否有值")),
    "C-07 不动产地址缺失")

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-08 规则11：差额征税的识别方式
# MAGIC **问题**：差额征税发票的备注要写“差额征税”。我们目前用两条线索识别：商品行“扣除金额”大于 0，或备注里已有“差额征税”字样。客户历史库还有一个“差额征税标志”，目前没有使用。
# MAGIC **我们怎么处理**：有扣除金额但备注没写的判“命中”；备注写了的通过；两条线索都没有的视为不适用。
# MAGIC **需要客户确认**：识别方式是否合适，是否改用历史库的“差额征税标志”。
# MAGIC
# MAGIC **下面几张表**：① 客户历史库里三条线索（差额征税标志、备注、扣除金额）如何交叉，用来判断标志和我们的线索是否一致；② 命中的发票明细。

# COMMAND ----------

deduction = src_line.groupBy("invoice_identity_id").agg(F.max((F.col("deduction_amount") > 0).cast("int")).alias("has_deduction"))
display(src_header.select("invoice_identity_id", F.coalesce("is_difference_tax", F.lit(False)).alias("flag"), F.coalesce(F.col("remark").contains("差额征税"), F.lit(False)).alias("phrase"))
    .join(deduction, "invoice_identity_id", "left")
    .select(F.col("flag").alias("历史库差额征税标志"), F.col("phrase").alias("备注含差额征税"), (F.coalesce("has_deduction", F.lit(0)) == 1).alias("有扣除金额的商品行"))
    .groupBy("历史库差额征税标志", "备注含差额征税", "有扣除金额的商品行").agg(F.count("*").alias("发票数")).orderBy(F.col("发票数").desc()))
difference_hits = rule_hits(11, ["DIFFERENCE_TAX_REMARK_MISSING"])
display(count_by_source(difference_hits))
display_samples(chinese(line_base(invoice_ids(difference_hits)).filter(F.col("deduction_amount").cast("decimal(18,2)") > 0), LINE_NAMES),
    "C-08 差额征税备注缺失")

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-09 税检适用范围
# MAGIC **问题**：乐企和历史Excel来源的发票参与税检。T&E 来源的发票，只有经乐企或定向查验确认后才参与；仅有 T&E 来源且未经官方确认的不参与。
# MAGIC **需要客户确认**：T&E 来源但已由乐企或定向查验确认的发票，是否参与税检。
# MAGIC
# MAGIC **下面两张表**：① 各来源的税检参与情况；② 来源为 T&E、但已参与税检的发票，和确认它们的官方依据。

# COMMAND ----------

scope = (summary.select("invoice_id", "tax_status_purchase", "verify_status", "verify_basis", "verify_evidence_source", "verify_evidence_loaded_at")
    .join(invoices.select("invoice_id", "invoice_number", "source_system_code"), "invoice_id"))
display(scope.groupBy("source_system_code", "tax_status_purchase").agg(F.count("*").alias("发票数"))
    .select(label(F.col("source_system_code"), SOURCE_NAMES).alias("主来源系统"), label(F.col("tax_status_purchase"), STATUS_NAMES).alias("采购税检状态"), "发票数")
    .orderBy("主来源系统", F.col("发票数").desc()))
display_samples(scope.filter((F.col("source_system_code") == "te") & (F.col("tax_status_purchase") != "NOT_CHECKED")).join(invoice_info, "invoice_id", "left")
    .select(F.col("invoice_number").alias("发票号码"), label(F.col("source_system_code"), SOURCE_NAMES).alias("来源系统"), "开票日期", "开票时间", "公司代码", "机构税号", "机构名称", "乐企平台编号",
        F.col("verify_status").alias("验真状态"), F.col("verify_basis").alias("验真依据"),
        F.col("verify_evidence_source").alias("官方依据来源"), F.col("verify_evidence_loaded_at").alias("依据取得时间")), "C-09 T&E参与税检")

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-10 规则3、4：品名只有分类简称
# MAGIC **问题**：个别商品名称只有 `*餐饮服务*` 这样的分类简称，去掉前缀后没有内容。
# MAGIC **我们怎么处理**：取分类简称本身判断，含汉字且不属于“办公用品/服务费”则通过。
# MAGIC **需要客户确认**：该处理方式是否合适。
# MAGIC
# MAGIC **下面几张表**：① 来源对照；② 品名只有分类简称的商品行；③ 命中规则3（品名为办公用品/服务费）和规则4（品名不含汉字）的最常见品名。

# COMMAND ----------

pure_prefix = r"^\*[^*]*\*$"
show_layers([
    ("客户源视图：品名只有分类简称的商品行", N["src_lines"], src_line.filter(F.col("goods_name").rlike(pure_prefix)).count()),
    ("我方：选用历史Excel的商品行", N["dwd_excel_lines"], dwd_excel_items.filter(F.col("item_name").rlike(pure_prefix)).count())])
display_samples(chinese(line_base(invoice_ids(items.filter(F.col("item_name").rlike(pure_prefix)))).filter(F.col("item_name").rlike(pure_prefix)), LINE_NAMES),
    "C-10 品名只有分类简称")
generic_hits = rule_hits(3, ["GENERIC_ITEM_NAME"])
display(items.join(generic_hits.select("invoice_id"), "invoice_id", "left_semi").filter(F.col("item_name").contains("办公用品") | F.col("item_name").contains("服务费"))
    .groupBy(F.col("item_name").alias("品名（规则3命中）")).agg(F.countDistinct("invoice_id").alias("发票数")).orderBy(F.col("发票数").desc()).limit(30))
display_samples(chinese(line_base(invoice_ids(generic_hits)).filter(F.col("item_name").contains("办公用品") | F.col("item_name").contains("服务费")), LINE_NAMES),
    "C-10 规则3品名笼统")
non_chinese = rule_hits(4, ["NON_CHINESE_ITEM_NAME"])
display(items.join(non_chinese.select("invoice_id"), "invoice_id", "left_semi")
    .filter(~F.regexp_replace("item_name", r"^\*[^*]*\*", "").rlike("[\u4e00-\u9fa5]"))
    .groupBy(F.col("item_name").alias("品名（规则4命中）")).agg(F.countDistinct("invoice_id").alias("发票数")).orderBy(F.col("发票数").desc()).limit(30))
display_samples(chinese(line_base(invoice_ids(non_chinese)).filter(~F.regexp_replace("item_name", r"^\*[^*]*\*", "").rlike("[\u4e00-\u9fa5]")), LINE_NAMES),
    "C-10 规则4品名不含汉字")

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-11 各税检状态在占用时的处理
# MAGIC **问题**：税检给出“拦截/提示/通过”和“已完成/待业务确认/数据不足”等结果，但**结果不等于能不能占用**，占用要由业务裁决。
# MAGIC **需要客户确认**：拦截、提示、待业务确认、数据不足的发票，提交占用时分别允许、提示还是拒绝；每条规则命中后的占用处置。
# MAGIC
# MAGIC **下面两张表**：① 每条规则命中的发票数（按轨道和处置）——可以直接在这张表上标注每条规则的占用处置；② 各种税检状态组合的发票数。

# COMMAND ----------

display(summary.select(F.explode("tax_results").alias("r")).filter(F.col("r.execution_status") == "triggered")
    .select(F.col("r.rule_no").alias("rule_no"), F.col("r.track").alias("track"), F.col("r.action").alias("action"))
    .groupBy("rule_no", "track", "action").agg(F.count("*").alias("命中发票数"))
    .join(rules, "rule_no").select(F.col("rule_no").alias("规则号"), "规则内容", label(F.col("track"), TRACK_NAMES).alias("轨道"),
        label(F.col("action"), ACTION_NAMES).alias("税检处置"), "命中发票数").orderBy("规则号", "轨道"))
display(summary.groupBy("tax_status_purchase", "tax_flag_purchase", "tax_status_te", "tax_flag_te").agg(F.count("*").alias("发票数"))
    .select(label(F.col("tax_status_purchase"), STATUS_NAMES).alias("采购状态"), label(F.col("tax_flag_purchase"), ACTION_NAMES).alias("采购结论"),
        label(F.col("tax_status_te"), STATUS_NAMES).alias("T&E状态"), label(F.col("tax_flag_te"), ACTION_NAMES).alias("T&E结论"), "发票数")
    .orderBy(F.col("发票数").desc()))

# COMMAND ----------

# MAGIC %md
# MAGIC ## C-12 票面税率的表达形式
# MAGIC **问题**：不同来源的税率写法不一样：历史Excel有 0.09、0.13 这样的小数，乐企是 9%、13%。
# MAGIC **我们怎么处理**：0 到 0.3 之间的小数按百分比理解（0.09 即 9%）。
# MAGIC **需要客户确认**：该理解是否正确。
# MAGIC
# MAGIC **下面两张表**：① 客户源视图和我方各来源里，最常见的税率写法（每个来源前 15 种）；② 我方各来源、公司、商品、税率写法各取 5 行。

# COMMAND ----------

forms = (src_line.groupBy(F.col("tax_rate_raw").alias("票面税率")).agg(F.count("*").alias("商品行数")).withColumn("来源", F.lit("客户源视图（历史Excel）"))
    .unionByName(items.groupBy("source_system_code", F.col("tax_rate_expression").alias("票面税率")).agg(F.count("*").alias("商品行数"))
        .withColumn("来源", F.concat(F.lit("我方："), label(F.col("source_system_code"), SOURCE_NAMES))).drop("source_system_code")))
display(forms.withColumn("排名", F.row_number().over(Window.partitionBy("来源").orderBy(F.col("商品行数").desc()))).filter(F.col("排名") <= 15)
    .select("来源", "排名", "票面税率", "商品行数").orderBy("来源", "排名"))
display_samples(chinese(line_base(), LINE_NAMES), "C-12 税率表达形式", ("票面税率",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## D-01 税收分类编码格式异常
# MAGIC **问题**：标准编码是 19 位数字（首位 1~6）。个别商品行的编码不是（例如 0000000000103030302 前面补了零）。
# MAGIC **需要客户**：核对源数据并更正。
# MAGIC
# MAGIC **下面几张表**：① 来源对照；② 客户源视图里的异常编码行（带历史库发票号码和来源工作表）；③ 我方对应的商品行。

# COMMAND ----------

code_pattern = r"^[1-6][0-9]{18}$"


def bad_code(column):
    return (~blank(column)) & (~F.trim(column).rlike(code_pattern))


show_layers([
    ("客户源视图：编码格式异常的商品行", N["src_lines"], src_line.filter(bad_code(F.col("tax_category_code"))).count()),
    ("我方：选用历史Excel的商品行", N["dwd_excel_lines"], dwd_excel_items.filter(bad_code(F.col("tax_classification_code"))).count())])
src_org = org_raw.select(F.upper(F.trim("nsrsbh")).alias("_tax"), F.col("company_code").alias("公司代码"), F.col("nsrsbh").alias("机构税号"),
    F.col("org_name").alias("机构名称"), F.col("sydwptbh").alias("乐企平台编号"))
source_headers = (src_header.select("invoice_identity_id", "invoice_no", "invoice_code", F.col("issue_date").alias("开票日期"), F.col("issue_datetime").alias("开票时间"),
    F.col("entity_code").alias("历史库实体编码"), F.upper(F.trim("buyer_tax_id")).alias("_tax")).join(src_org, "_tax", "left"))
display_samples(src_line.filter(bad_code(F.col("tax_category_code"))).join(source_headers, "invoice_identity_id")
    .select(F.col("invoice_no").alias("发票号码"), F.col("invoice_code").alias("发票代码"), "开票日期", "开票时间", "历史库实体编码", "公司代码", "机构税号", "机构名称", "乐企平台编号",
        F.lit("历史Excel").alias("来源系统"), F.col("goods_name").alias("品名"),
        F.col("invoice_identity_id").alias("来源记录号"), F.col("source_sheet_families").alias("来源工作表类别"),
        F.col("line_no").alias("来源行号"), F.col("tax_category_code").alias("税收分类编码")), "D-01 源视图编码格式异常")
display_samples(chinese(line_base(invoice_ids(items.filter(bad_code(F.col("tax_classification_code")))))
    .filter(bad_code(F.col("tax_classification_code"))), LINE_NAMES), "D-01 DWD编码格式异常")

# COMMAND ----------

# MAGIC %md
# MAGIC ## D-02 空值被写成文字“nan”
# MAGIC **问题**：车牌号、备注、跨区域报告号等字段里，有的空值被写成了文字 `nan`。我方判定时按空值处理。
# MAGIC **需要客户**：在源头修正导出。
# MAGIC
# MAGIC **下面的表**：先列各层各表里“值恰好是 nan”的记录数，再按来源、公司、商品、异常字段各取 5 行。客户源视图和我方分别展示，保留原始文件或来源行号方便定位。

# COMMAND ----------

def nan_counts(layer, name, frame):
    columns = [field.name for field in frame.schema.fields if field.dataType.simpleString() == "string"]
    row = frame.agg(*[F.sum((F.lower(F.trim(F.col(column))) == "nan").cast("int")).alias(column) for column in columns]).first().asDict()
    return [(layer, name, column, int(count)) for column, count in row.items() if count]


nan_rows = (nan_counts("客户源视图", "票头", src_header) + nan_counts("客户源视图", "商品行", src_line) + nan_counts("客户源视图", "业务属性", src_attr)
    + nan_counts("我方", "合并后票头", header) + nan_counts("我方", "合并后商品行", items) + nan_counts("我方", "合并后业务要素", elements))
display(spark.createDataFrame(nan_rows or [("无", "无", "无", 0)], "`所在层` STRING, `表` STRING, `字段` STRING, `nan记录数` INT").orderBy("所在层", F.col("nan记录数").desc()))


def nan_details(frame, keys):
    columns = [field.name for field in frame.schema.fields if field.dataType.simpleString() == "string"]
    fields = [F.when(F.lower(F.trim(F.col(name))) == "nan", F.struct(F.lit(name).alias("field"), F.col(name).alias("value"))) for name in columns]
    return (frame.withColumn("_nan", F.explode(F.filter(F.array(*fields), lambda entry: entry.isNotNull())))
        .select(*keys, F.col("_nan.field").alias("异常字段"), F.col("_nan.value").alias("字段原值")))


for table_name, frame, keys in (
    ("源票头", src_header, ("invoice_identity_id",)),
    ("源商品行", src_line, ("invoice_identity_id", "line_no", "goods_name", "tax_category_code")),
    ("源业务属性", src_attr, ("invoice_identity_id", "source_file", "source_sheet", "source_row_no", "attribute_name")),
):
    detail = (nan_details(frame, keys).join(source_headers, "invoice_identity_id", "left")
        .withColumn("来源系统", F.lit("历史Excel")))
    display_samples(chinese(detail, {"invoice_no": "发票号码", "invoice_code": "发票代码", **INFO_NAMES, "历史库实体编码": "历史库实体编码",
        "来源系统": "来源系统", "invoice_identity_id": "来源记录号", "line_no": "来源行号", "goods_name": "品名", "tax_category_code": "税收分类编码",
        "source_file": "原始文件", "source_sheet": "工作表", "source_row_no": "原始行号", "attribute_name": "属性名",
        "异常字段": "异常字段", "字段原值": "字段原值"}), f"D-02 {table_name}文字nan", ("异常字段",))

for table_name, frame, keys in (
    ("DWD票头", header, ("invoice_id", "source_system_code")),
    ("DWD商品行", items, ("invoice_id", "source_system_code", "source_record_id", "line_number", "item_name", "tax_classification_code")),
    ("DWD业务要素", elements, ("invoice_id", "source_system_code", "source_record_id", "element_type")),
):
    detail = (nan_details(frame, keys).join(invoices.select("invoice_id", "invoice_number", "invoice_code", "来源记录号"), "invoice_id")
        .join(invoice_info, "invoice_id", "left").withColumn("来源系统", label(F.col("source_system_code"), SOURCE_NAMES)))
    display_samples(chinese(detail, {**LINE_NAMES, "来源记录号": "票头来源记录号", "element_type": "要素类型", "异常字段": "异常字段", "字段原值": "字段原值"}),
        f"D-02 {table_name}文字nan", ("异常字段",))

# COMMAND ----------

# MAGIC %md
# MAGIC ## D-03 商品行缺税收分类编码
# MAGIC **问题**：个别商品行没有税收分类编码，规则 1 无法判定。
# MAGIC **需要客户**：核对并补充。
# MAGIC
# MAGIC **下面几张表**：① 来源对照；② 来源系统分布；③ 样例商品行。

# COMMAND ----------

missing_code = rule_hits(1, ["ITEM_MISSING_TAX_CODE"])
show_layers([
    ("客户源视图：税收分类编码为空的商品行", N["src_lines"], src_line.filter(blank(F.col("tax_category_code"))).count()),
    ("我方：选用历史Excel的商品行", N["dwd_excel_lines"], dwd_excel_items.filter(blank(F.col("tax_classification_code"))).count())])
display(count_by_source(missing_code))
display_samples(chinese(line_base(invoice_ids(missing_code)).filter(blank(F.col("tax_classification_code"))), LINE_NAMES), "D-03 缺税收分类编码")

# COMMAND ----------

# MAGIC %md
# MAGIC ## D-04 税率表达无法识别
# MAGIC **问题**：个别商品行的税率写法我们认不出来（例如 `***`）。
# MAGIC **需要客户**：核对源数据。
# MAGIC
# MAGIC **下面几张表**：① 这些发票里出现的税率写法；② 来源系统分布；③ 样例商品行。

# COMMAND ----------

unparseable = rule_hits(1, ["ITEM_RATE_UNPARSEABLE"])
display(items.join(unparseable.select("invoice_id"), "invoice_id", "left_semi").groupBy(F.col("tax_rate_expression").alias("票面税率"))
    .agg(F.countDistinct("invoice_id").alias("发票数")).orderBy(F.col("发票数").desc()).limit(30))
display(count_by_source(unparseable))
display_samples(chinese(line_base(invoice_ids(unparseable)), LINE_NAMES), "D-04 税率表达无法识别")
