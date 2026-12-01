# Databricks notebook source
# MAGIC %md
# MAGIC # 历史 Excel 问题票导出
# MAGIC 从已完成 WF-D 的质量标记回查当前上游票头视图，一票一行；只生成 DF，不写表。
# MAGIC 同一票的多项问题放在一个字段，不包含跨来源差异、税检或查验入参不足分流。
# MAGIC 运行期间不要刷新上游或重跑 WF-D。商品/属性原始行不在本票头 DF 中。
# MAGIC 下载 CSV 后用 Excel 的“从文本/CSV”导入，将号码、代码及税号列指定为文本，避免长数字精度损失。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

from pyspark.sql import functions as F

issue_labels = {
    "INVOICE_KEY_MISSING": "缺少业务票键",
    "SOURCE_BUSINESS_KEY_CONFLICT": "来源业务票键冲突",
    "SOURCE_ITEM_MISSING": "缺少商品明细",
    "HEADER_AMOUNT_INCOMPLETE": "票头税前金额或税额缺失",
    "HEADER_AMOUNT_PARITY": "票头税前金额加税额不等于价税合计",
    "LINE_HEADER_AMOUNT_DIFFERENCE": "明细税前合计与票头不一致",
    "LINE_HEADER_TAX_DIFFERENCE": "明细税额合计与票头不一致",
    "LINE_HEADER_TOTAL_DIFFERENCE": "明细价税合计与票头不一致",
    "SOURCE_LINE_COUNT_DIFFERENCE": "来源声明明细数与实际不一致",
}

# COMMAND ----------

# MAGIC %md
# MAGIC ## 问题票分布
# MAGIC 分母为历史 Excel CSTG 全部来源票，按 source_record_id 去重；各类问题可重叠，比例不能相加。
# MAGIC “存在任一问题”为去重后的问题票总量；“明细与票头金额差异（合并）”包含税前、税额、价税合计任一差异。

# COMMAND ----------

quality = spark.table(f"{CDP_CAT}.{CSTG_DB}.{CSTG_EXCEL_TBL}")
quality_codes = F.coalesce(F.col("quality_issues"), F.array().cast("array<string>"))
metric_specs = [
    ("存在任一问题", F.size(quality_codes) > 0),
    *[(label, F.array_contains(quality_codes, code)) for code, label in issue_labels.items()],
    ("明细与票头金额差异（合并）", F.size(F.array_intersect(quality_codes, F.array(*[
        F.lit(code) for code in (
            "LINE_HEADER_AMOUNT_DIFFERENCE", "LINE_HEADER_TAX_DIFFERENCE",
            "LINE_HEADER_TOTAL_DIFFERENCE",
        )
    ]))) > 0),
]
quality_counts = quality.agg(
    F.countDistinct("source_record_id").alias("total_invoice_count"),
    *[F.countDistinct(F.when(condition, F.col("source_record_id"))).alias(f"metric_{position}")
      for position, (_, condition) in enumerate(metric_specs)],
)
distribution = (quality_counts.select("total_invoice_count", F.explode(F.array(*[
    F.struct(F.lit(label).alias("issue_type"), F.col(f"metric_{position}").alias("invoice_count"))
    for position, (label, _) in enumerate(metric_specs)
])).alias("metric"))
    .select(
        F.col("metric.issue_type").alias("问题类型"),
        F.col("metric.invoice_count").alias("问题票数"),
        F.col("total_invoice_count").alias("全部历史票数"),
        F.when(F.col("total_invoice_count") > 0,
            F.round(F.col("metric.invoice_count") * F.lit(100.0) / F.col("total_invoice_count"), 4)
        ).alias("占全部历史票比例(%)"),
    ))
display(distribution)

# COMMAND ----------

label_map = F.create_map(*[F.lit(value) for pair in issue_labels.items() for value in pair])
issues = (spark.table(f"{CDP_CAT}.{CSTG_DB}.{CSTG_EXCEL_TBL}")
    .where(F.size("quality_issues") > 0)
    .select(
        F.col("source_record_id").alias("invoice_identity_id"),
        F.concat_ws("；", F.transform("quality_issues", lambda code:
            F.coalesce(label_map[code], code))).alias("问题类型"),
        F.col("actual_line_count").alias("实际商品行数"),
        F.col("line_amount_sum").alias("明细税前合计"),
        F.col("line_tax_sum").alias("明细税额合计"),
        F.col("line_total_sum").alias("明细价税合计"),
    ).alias("issues"))

headers = spark.table(f"{CDP_CAT}.srv.vw_invoice_query").alias("headers")
safe_text = F.udf(lambda value: sanitize(value, "remark")[0], "string")
df = (headers.join(issues, "invoice_identity_id", "inner")
    .select(
        F.col("issues.问题类型"),
        *[(safe_text(F.col(f"headers.`{name}`")) if name in {
            "remark", "buyer_name", "seller_name"
        } else F.col(f"headers.`{name}`")).alias(name) for name in headers.columns],
        F.col("issues.实际商品行数"), F.col("issues.明细税前合计"),
        F.col("issues.明细税额合计"), F.col("issues.明细价税合计"),
    ))

display(df)