# Databricks notebook source
# MAGIC %md
# MAGIC # Constants · 发票池常量池
# MAGIC
# MAGIC 只登记独立常量，**不做任何拼接**：catalog、库名、表名各自独立。
# MAGIC 逻辑本用法：先 `spark.catalog.setCurrentCatalog(CDP_CAT)`，读/存表时自行拼 `f"{STG_DB}.{XXX_TBL}"`。
# MAGIC 环境切换只改 `ENV` 一行。
# MAGIC
# MAGIC 命名规范（沿用 Scala 框架）：Catalog `*_CAT` ｜ 库 `*_DB` ｜ 表 `*_TBL` ｜ 接口 `*_URL` ｜ 路径 `*_DIR`

# COMMAND ----------

ENV = "dev"          # 上线切 "prod"

##############################################
# CATALOG
##############################################
CDP_CAT = f"cdp_{ENV}"

##############################################
# DATABASE（分层 schema；调整只改本文件）
##############################################
STG_DB  = "stg"
CSTG_DB = "cstg"
DWD_DB  = "dwd"
DWS_DB  = "dws"

##############################################
# TABLE（短名，不含 catalog/库前缀）
##############################################
# stg
LEQI_REC_TBL        = "leqi_invoice_record"
EXCEL_REC_TBL       = "iih_stg_excel_record"
LEQI_STATUS_REC_TBL = "leqi_invoice_status"
# cstg
CSTG_LEQI_TBL       = "leqi_invoice_detail"
CSTG_EXCEL_TBL      = "excel_invoice_detail"
CSTG_TE_TBL         = "te_invoice_detail"
CSTG_LEQI_STATUS_TBL = "leqi_invoice_status"
CSTG_LEQI_CHECK_TBL  = "leqi_invoice_check"
# dwd（统一业务字段；当前态，不冒充来源事件历史）
DWD_INVOICE_HEADER_TBL = "iih_invoice_header"
DWD_INVOICE_ITEM_TBL = "iih_invoice_item"
DWD_INVOICE_ELEMENT_TBL = "iih_invoice_ext"
# ref / ops
ORG_REF_TBL         = "iih_ref_org"
FPLX_REF_TBL        = "iih_ref_fplx"
INGEST_BATCH_TBL    = "iih_ops_ingest_batch"
DWD_RUN_TBL         = "iih_ops_dwd_run"
# dws（D-13 一票一行核心输出）
INVOICE_SUMMARY_TBL = "iih_invoice_summary"
OCCUPY_REQUEST_TBL  = "iih_occupy_request"
OCCUPY_RESULT_TBL   = "iih_occupy_result"
REF_TAX_RULE_TBL    = "iih_ref_tax_rule"
REF_RESULT_CODE_TBL = "iih_ref_result_code"
WFC_STATUS_POLICY = dict(normal=["0"], denied=["2", "3", "7", "8"],
	abnormal_clear=["01"], red_lock_clear=["N"], abnormal_denied=["02", "03"], red_lock_denied=["Y"],
	require_confirmed=False)
# 客户侧同步表（cstg schema 下，我方只读不写，不随我方表一起迁移/建表）
TAX_CLASSIFICATION_REF_TBL = "dgvat_tax_classification_code_mapping"

##############################################
# API（乐企网关明文维护；sydwptbh 按税号存 ref_org 表）
##############################################
LEQI_URL = "https://ECL-ITS-CDP-APPSERVICE-LEQI-P.chinacloudsites.cn/leqchannel/redirect"

##############################################
# PATH（ADLS landing：历史 Excel 等手工文件）
##############################################
LANDING_BASE = "abfss://landing-zone@eclitscdpdatalaken301d.dfs.core.chinacloudapi.cn"
INITIAL_DATA_DIR = f"{LANDING_BASE}/manual/invoice_intelligence_hub/initial_data"

# serverless 会话时区缺省 Etc/UTC，统一改北京时间（TIMESTAMP 显示为 +08:00，存储 instant 不变）
spark.conf.set("spark.sql.session.timeZone", "Asia/Shanghai")  # noqa: F821 — spark 为 notebook 内置

print(f"[Constants] ENV={ENV} CAT={CDP_CAT} DB={STG_DB}/{CSTG_DB}/{DWD_DB}/{DWS_DB} TZ=Asia/Shanghai")
