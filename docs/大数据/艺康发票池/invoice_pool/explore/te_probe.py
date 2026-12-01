# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · T&E 数据探针（只读）
# MAGIC
# MAGIC 用实际数据回答取数契约问题，能自答的不问客户：
# MAGIC ① 各表规模与时间范围 ② 明细单组存首行还是汇总（金额关系+与乐企 CSTG 同票交叉验证）
# MAGIC ③ 增量字段可用性（updated_at 行为）④ 状态字段实际取值分布
# MAGIC ⑤ 号码质量（空值率/重复）⑥ 身份证脱敏实证 ⑦ report_id 重复更新行为
# MAGIC 环境使用 Constants；先确认实际结构及新增商品明细表，不用报销费用行冒充商品明细。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

from pyspark.sql import functions as F

spark.catalog.setCurrentCatalog(CDP_CAT)  # use catalog（CSTG 交叉验证的两段名依赖）

TE_DB = f"{CDP_CAT}.{STG_DB}"
for t in ["te_r_invoice", "te_r_report_header", "te_r_report_item"]:
    assert spark.catalog.tableExists(f"{TE_DB}.{t}"), f"{TE_DB}.{t} 不存在，核对 te_db 参数"

inv = spark.table(f"{TE_DB}.te_r_invoice")
hdr = spark.table(f"{TE_DB}.te_r_report_header")
item = spark.table(f"{TE_DB}.te_r_report_item")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 0. 当前字段结构与商品明细表发现

# COMMAND ----------

print(f"T&E 来源环境: {TE_DB}")
for name, frame in (("te_r_invoice", inv), ("te_r_report_header", hdr),
                    ("te_r_report_item", item)):
    print(f"来源结构: {TE_DB}.{name}")
    frame.printSchema()

# te_r_report_item 是报销费用行，不能据其名称判定为商品明细表。
for table in spark.catalog.listTables(TE_DB):
    if table.name.startswith("te_") and any(
            word in table.name.lower() for word in ("invoice", "product", "item", "line", "detail")):
        if table.name not in {"te_r_invoice", "te_r_report_item"}:
            print(f"待确认的明细关联对象: {TE_DB}.{table.name}")
            spark.table(f"{TE_DB}.{table.name}").printSchema()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 规模与时间范围

# COMMAND ----------

for name, df, ts in [("te_r_invoice", inv, "created_at"), ("te_r_report_header", hdr, "created_at"),
                     ("te_r_report_item", item, "created_at")]:
    stats = df.agg(F.count("*").alias("rows"),
                   F.min(ts).alias("min_created"), F.max(ts).alias("max_created"),
                   F.min("updated_at").alias("min_updated"), F.max("updated_at").alias("max_updated")).first()
    print(f"{name}: rows={stats.rows}  created=[{stats.min_created} ~ {stats.max_created}]  "
          f"updated=[{stats.min_updated} ~ {stats.max_updated}]")

inv_dates = inv.agg(F.min("invoice_date"), F.max("invoice_date")).first()
print(f"票面开票日期范围: {inv_dates[0]} ~ {inv_dates[1]}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 明细单组：首行还是汇总？
# MAGIC 判据 A：明细金额 amount_excluding_tax vs 票面合计 subtotal_amount 的关系分布；
# MAGIC 判据 B：与乐企 CSTG 同票（20 位数电号码）交叉验证——CSTG 多明细票在 T&E 的明细值。

# COMMAND ----------

cmp_df = (inv.filter(F.col("amount_excluding_tax").isNotNull() & F.col("subtotal_amount").isNotNull())
          .withColumn("rel", F.when(F.abs(F.col("amount_excluding_tax") - F.col("subtotal_amount")) < 0.01, "明细=合计")
                             .when(F.col("amount_excluding_tax") < F.col("subtotal_amount"), "明细<合计（疑似首行）")
                             .otherwise("明细>合计（异常）")))
display(cmp_df.groupBy("rel").count())
display(cmp_df.filter(F.col("rel") == "明细<合计（疑似首行）")
        .select("invoice_number", "invoice_type", "item_name", "quantity",
                "amount_excluding_tax", "subtotal_amount", "total_amount").limit(20))

# COMMAND ----------

# 判据 B：与乐企 CSTG 同票交叉（仅当开票日期与已采集归集日重叠时有命中）
cstg = spark.table(f"{CSTG_DB}.{CSTG_LEQI_TBL}").select(
    F.col("invoice_no"), F.size("items").alias("leqi_item_rows"),
    F.col("amount").alias("leqi_amount"), F.col("total").alias("leqi_total"))
cross = (inv.select("invoice_number", "item_name", "amount_excluding_tax", "subtotal_amount", "total_amount")
         .join(cstg, inv.invoice_number == cstg.invoice_no, "inner"))
n_cross = cross.count()
print(f"与乐企 CSTG 同票命中 = {n_cross}")
if n_cross:
    display(cross.filter(F.col("leqi_item_rows") > 1).limit(20))  # 多明细票的 T&E 存储形态＝一锤定音
else:
    print("无同票重叠（日期范围不交叉），以判据 A 为准")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 增量字段行为：updated_at 是否可靠

# COMMAND ----------

upd = inv.withColumn("was_updated", F.col("updated_at") > F.col("created_at"))
display(upd.groupBy("was_updated").count())
# header 的 report_id 重复（字典称允许重复入库支持更新）
dup_report = hdr.groupBy("report_id").count().filter(F.col("count") > 1)
print(f"report_id 重复条数 = {dup_report.count()}（>0 说明更新=新增版本行，增量取数需按最新版去重）")
display(dup_report.limit(10))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 状态字段实际分布（取数门槛候选）

# COMMAND ----------

for col in ["approval_status", "payment_status", "receipt_status"]:
    print(f"── {col}")
    display(hdr.groupBy(col).count())
for col in ["ocr_status", "invoice_category", "invoice_type"]:
    print(f"── {col}")
    display(inv.groupBy(col).count().orderBy(F.desc("count")))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 号码质量与查重场景

# COMMAND ----------

q = inv.agg(
    F.count("*").alias("total"),
    F.sum(F.when(F.col("invoice_number").isNull() | (F.trim("invoice_number") == ""), 1).otherwise(0)).alias("no_number"),
    F.sum(F.when(F.col("invoice_code").isNull(), 1).otherwise(0)).alias("no_code"),
    F.countDistinct("invoice_number").alias("distinct_numbers")).first()
print(f"总票数={q.total}  号码为空={q.no_number}  代码为空={q.no_code}  去重号码数={q.distinct_numbers}")
print(f"同号码多条 = {q.total - q.no_number - q.distinct_numbers}（>0 即同票多报销单/多版本——查重业务场景实证）")
dup_inv = (inv.filter(F.col("invoice_number").isNotNull())
           .groupBy("invoice_number").count().filter(F.col("count") > 1))
display(dup_inv.orderBy(F.desc("count")).limit(10))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. 身份证脱敏实证 + 敏感四类对照抽检

# COMMAND ----------

idno = inv.filter(F.col("traveler_id_no").isNotNull())
n_id = idno.count()
n_masked = idno.filter(F.col("traveler_id_no").contains("*")).count()
n_plain18 = idno.filter(F.col("traveler_id_no").rlike(r"^\d{17}[\dXx]$")).count()
print(f"traveler_id_no 非空={n_id}  带*脱敏={n_masked}  明文18位={n_plain18}" +
      ("  ✔ 全部脱敏" if n_id == n_masked and n_plain18 == 0 else "  ✘ 存在明文，需过滤处理"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. 历史票种兼容后人工确认（独立只读）
# MAGIC 先运行 te-v8 标准化，再只运行本节的 Constants 加载单元和查询单元。
# MAGIC 第一张表按原票种、原类别、当前映射和问题码汇总来源记录数；第二张表每组最多5条。
# MAGIC 仅展示安全来源字段，不查原始敏感载荷、不调接口、不写表；来源记录数不是独立发票数。

# COMMAND ----------

# MAGIC %run ../include/Constants

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import functions as F, Window

te_review_table = f"{CDP_CAT}.{CSTG_DB}.{CSTG_TE_TBL}"
te_review_version = int(DeltaTable.forName(spark, te_review_table).history(1)
    .select("version").first()["version"])
te_review_source = spark.read.option("versionAsOf", te_review_version).table(te_review_table)
if te_review_source.where(~F.col("normalization_version").eqNullSafe(F.lit("te-v8"))).limit(1).count():
    raise ValueError("CSTG 中仍有非 te-v8 记录，先运行新版 T&E 标准化；不要按旧映射确认")

te_review_codes = ["TYPE_UNKNOWN", "CATEGORY_UNKNOWN", "TYPE_CATEGORY_CONFLICT", "ELECTRONIC_FLAG_CONFLICT"]
te_review = (te_review_source
    .withColumn("待确认原因", F.sort_array(F.filter("quality_issues", lambda issue: issue.isin(*te_review_codes))))
    .where(F.size("待确认原因") > 0)
    .select("source_record_id", "report_id", "invoice_no", "invoice_code", "invoice_date", "total_amount",
        F.get_json_object("source_invoice", "$.invoice_type").alias("原始票种"),
        F.get_json_object("source_invoice", "$.invoice_category").alias("原始类别"),
        F.col("invoice_type_std").alias("当前标准票种"),
        F.col("invoice_category_std").alias("当前标准类别"),
        F.col("fplx").alias("当前查询票种码"), "is_electronic", "待确认原因"))
te_review_groups = ["原始票种", "原始类别", "当前标准票种", "当前标准类别", "当前查询票种码",
    "is_electronic", "待确认原因"]
print(f"人工确认读取：{te_review_table}，Delta v{te_review_version}，标准化 te-v8")
display(te_review.groupBy(*te_review_groups).agg(F.count("*").alias("来源记录数"))
    .orderBy(F.desc("来源记录数")))
display(te_review.withColumn("组内序号", F.row_number().over(
        Window.partitionBy(*te_review_groups).orderBy("source_record_id")))
    .where(F.col("组内序号") <= 5).orderBy("原始票种", "原始类别", "组内序号"))
