# Databricks notebook source
# MAGIC %md
# MAGIC # Setup · 建表与参照数据初始化（一次性）
# MAGIC
# MAGIC WF-A 运行前提：安全 STG、包级台账、两张参照表。重复运行安全（createIfNotExists / 参照数据 MERGE）。
# MAGIC 同时创建 WF-D 历史标准发票表和 WF-B T&E 标准引用表；已存在的表不自动迁移字段。
# MAGIC 注意：列结构以《WF-C状态变更开发及下游对接说明》02-06/08/14/15 页目标契约为准；请求表为精确重建，运行会清空请求历史。
# MAGIC 环境在 Constants.ENV 切换。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 建表（DeltaTable builder，幂等）

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import types as T

spark.catalog.setCurrentCatalog(CDP_CAT)  # use catalog
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {CSTG_DB}")  # schema 无 builder API，运维 DDL 例外

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{STG_DB}.{LEQI_REC_TBL}")
    .comment("乐企安全STG：过滤后的报文记录，一包一票一行")
    .addColumn("source_record_id", T.StringType())
    .addColumn("fetch_mode", T.StringType())
    .addColumn("nsrsbh", T.StringType())
    .addColumn("fplx", T.StringType())
    .addColumn("gjrq", T.StringType())
    .addColumn("packageno", T.IntegerType())
    .addColumn("packagecount", T.IntegerType())
    .addColumn("query_request_id", T.StringType())
    .addColumn("source_index", T.IntegerType())
    .addColumn("payload_schema", T.StringType())
    .addColumn("safe_payload", T.StringType())
    .addColumn("payload_hash", T.StringType())
    .addColumn("ingest_batch_id", T.StringType())
    .addColumn("received_at", T.TimestampType())
    .addColumn("record_status", T.StringType())
    .addColumn("safe_error_code", T.StringType())
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{STG_DB}.{INGEST_BATCH_TBL}")
    .comment("采集包级台账：success/empty/failed 与重试计数")
    .addColumn("nsrsbh", T.StringType())
    .addColumn("fplx", T.StringType())
    .addColumn("gjrq", T.StringType())
    .addColumn("packageno", T.IntegerType())
    .addColumn("status", T.StringType())
    .addColumn("invoice_count", T.IntegerType())
    .addColumn("retry_count", T.IntegerType())
    .addColumn("last_attempt_at", T.TimestampType())
    .addColumn("error_detail", T.StringType())
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{STG_DB}.{ORG_REF_TBL}")
    .comment("主体参照：14税号、SAP Company Code 与乐企平台编号，active_flag=Y 参与采集")
    .addColumn("nsrsbh", T.StringType())
    .addColumn("company_code", T.StringType())
    .addColumn("org_name", T.StringType())
    .addColumn("sydwptbh", T.StringType())
    .addColumn("active_flag", T.StringType())
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{STG_DB}.{FPLX_REF_TBL}")
    .comment("票种参照：19种 fplx 代码与官方名称")
    .addColumn("fplx", T.StringType())
    .addColumn("fplx_name", T.StringType())
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{CSTG_DB}.{CSTG_LEQI_TBL}")
    .comment("乐企标准发票：一票一行，标准票头+实际集合+来源定位（Daily Job 标准化 task 写入）")
    .addColumn("invoice_key", T.StringType(), comment="票键：数电 fphm / 传统 fpdm-fphm")
    .addColumn("invoice_no", T.StringType())
    .addColumn("fpdm", T.StringType())
    .addColumn("fppz_dm", T.StringType())
    .addColumn("fplx", T.StringType())
    .addColumn("tdyslx_dm", T.StringType())
    .addColumn("kprq", T.TimestampType())
    .addColumn("is_blue", T.StringType())
    .addColumn("red_blue_ref", T.StringType())
    .addColumn("seller_nsrsbh", T.StringType())
    .addColumn("seller_name", T.StringType())
    .addColumn("buyer_nsrsbh", T.StringType())
    .addColumn("buyer_name", T.StringType())
    .addColumn("amount", T.DecimalType(18, 2))
    .addColumn("tax", T.DecimalType(18, 2))
    .addColumn("total", T.DecimalType(18, 2))
    .addColumn("remark", T.StringType())
    .addColumn("items", T.ArrayType(T.StructType([
        T.StructField("xh", T.StringType()),
        T.StructField("name", T.StringType()),
        T.StructField("spec", T.StringType()),
        T.StructField("unit", T.StringType()),
        T.StructField("qty", T.StringType()),
        T.StructField("price", T.StringType()),
        T.StructField("rate", T.StringType()),
        T.StructField("amount", T.DecimalType(18, 2)),
        T.StructField("tax", T.DecimalType(18, 2)),
        T.StructField("tax_code", T.StringType()),
        T.StructField("kce", T.StringType()),
    ])))
    .addColumn("ext_json", T.StringType(), comment='特定要素集合 [{"type":…,"data":…}]')
    .addColumn("source_record_id", T.StringType())
    .addColumn("gjrq", T.StringType())
    .addColumn("fetch_mode", T.StringType())
    .addColumn("query_nsrsbh", T.StringType())
    .addColumn("payload_hash", T.StringType())
    .addColumn("ingest_batch_id", T.StringType())
    .addColumn("cstg_loaded_at", T.TimestampType())
    .execute())

# COMMAND ----------

# MAGIC %md
# MAGIC ### 历史标准发票表（结构与 wf_d_excel_standardize 保持一致）
# MAGIC 本节只创建新表；已有表的一次性增列使用 explore/excel_cstg_once，不删除数据。

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import types as T

EXCEL_TABLE_COMMENT = "历史Excel标准发票：一来源身份一行，保存标准票头、商品明细集合、业务属性和质量问题；WF-D写入，来源身份ID幂等，业务票键冲突保留待核，不承载验真、税检或占用结论"
(DeltaTable.createIfNotExists(spark)
    .tableName(f"{CSTG_DB}.{CSTG_EXCEL_TBL}")
    .comment(EXCEL_TABLE_COMMENT)
    .addColumn("source_record_id", T.StringType(), comment="来源invoice_identity_id，本层MERGE键，不是跨来源发票业务键")
    .addColumn("invoice_key", T.StringType(), comment="业务匹配键：数电规范号码或传统规范代码-号码；缺键保持NULL，冲突不自动合并")
    .addColumn("invoice_no", T.StringType(), comment="规范发票号码，优先数电号码，保留前导零")
    .addColumn("fpdm", T.StringType(), comment="规范发票代码，空串转NULL")
    .addColumn("fppz_name", T.StringType(), comment="来源票种名称invoice_type_name，保留原文")
    .addColumn("fppz_dm", T.StringType(), comment="来源票种代码invoice_type_code；缺失保持NULL，不按名称猜码")
    .addColumn("invoice_source", T.StringType(), comment="来源系统标识source_system，来源类型另见source_header.source_type")
    .addColumn("invoice_status", T.StringType(), comment="来源官方状态official_status，历史快照不等于当前业务占用状态")
    .addColumn("is_positive", T.StringType(), comment="按来源is_red归一：false为Y、true为N、未知为NULL，不按金额符号重判")
    .addColumn("risk_level", T.StringType(), comment="来源发票风险等级原值")
    .addColumn("kprq", T.DateType(), comment="开票日期issue_date，不作为乐企归集日期")
    .addColumn("seller_nsrsbh", T.StringType(), comment="销售方税号seller_tax_id，保留法定票面要素")
    .addColumn("seller_name", T.StringType(), comment="销售方名称seller_name")
    .addColumn("buyer_nsrsbh", T.StringType(), comment="购买方税号buyer_tax_id，不用所属实体税号补造")
    .addColumn("buyer_name", T.StringType(), comment="购买方名称buyer_name")
    .addColumn("amount", T.DecimalType(18, 2), comment="票头不含税金额amount_total，缺失保持NULL，不由明细合计补造")
    .addColumn("tax", T.DecimalType(18, 2), comment="票头税额tax_amount_total，缺失保持NULL")
    .addColumn("total", T.DecimalType(18, 2), comment="票头价税合计total_amount，不用明细合计覆盖")
    .addColumn("remark", T.StringType(), comment="净化后的业务备注；来源：srv.vw_invoice_query.remark；保留业务语义，不读取源端未净化备注")
    .addColumn("special_biz_type", T.StringType(), comment="明细特定业务类型去重后仅有一个值时取值；无值或多类型保持NULL")
    .addColumn("items", T.ArrayType(T.StructType([
        T.StructField("xh", T.StringType(), metadata={"comment": "来源明细行号line_no的字符串表达"}),
        T.StructField("name", T.StringType(), metadata={"comment": "商品或应税服务名称goods_name"}),
        T.StructField("spec", T.StringType(), metadata={"comment": "规格型号spec_model，缺失保持NULL"}),
        T.StructField("unit", T.StringType(), metadata={"comment": "计量单位unit，缺失保持NULL"}),
        T.StructField("qty", T.StringType(), metadata={"comment": "数量quantity的字符串表达，保留来源精度"}),
        T.StructField("price", T.StringType(), metadata={"comment": "单价unit_price的字符串表达，保留来源精度"}),
        T.StructField("rate", T.StringType(), metadata={"comment": "来源税率原文tax_rate_raw，保留百分比、免税、不征税及***，不归零"}),
        T.StructField("amount", T.DecimalType(18, 2), metadata={"comment": "本条明细不含税金额amount"}),
        T.StructField("tax", T.DecimalType(18, 2), metadata={"comment": "本条明细税额tax_amount"}),
        T.StructField("tax_code", T.StringType(), metadata={"comment": "税收分类编码tax_category_code，保留前导零，不自动补位"}),
        T.StructField("kce", T.StringType(), metadata={"comment": "扣除金额deduction_amount的字符串表达，缺失保持NULL"}),
        T.StructField("source_line", T.StructType([
            T.StructField("amount", T.DecimalType(18, 2), metadata={"comment": "来源明细不含税金额"}),
            T.StructField("deduction_amount", T.DecimalType(18, 2), metadata={"comment": "来源扣除金额，当前缺失不补零"}),
            T.StructField("discount_amount", T.DecimalType(18, 2), metadata={"comment": "来源折扣金额，当前缺失不补零"}),
            T.StructField("entity_code", T.StringType(), metadata={"comment": "该明细来源所属实体代码"}),
            T.StructField("goods_name", T.StringType(), metadata={"comment": "来源商品或应税服务名称"}),
            T.StructField("goods_name_normalized", T.StringType(), metadata={"comment": "上游规范化商品或服务名称"}),
            T.StructField("line_no", T.IntegerType(), metadata={"comment": "来源明细行号，不假定它单独唯一"}),
            T.StructField("line_type", T.StringType(), metadata={"comment": "来源明细行类型原值"}),
            T.StructField("observation_count", T.IntegerType(), metadata={"comment": "上游该明细关联的来源观察记录数"}),
            T.StructField("quantity", T.DecimalType(20, 8), metadata={"comment": "来源数量，保留8位小数精度"}),
            T.StructField("source_sheet_families", T.StringType(), metadata={"comment": "上游明细来源工作表族信息原值"}),
            T.StructField("spec_model", T.StringType(), metadata={"comment": "来源规格型号"}),
            T.StructField("special_business_type", T.StringType(), metadata={"comment": "该明细特定业务类型原值"}),
            T.StructField("tax_amount", T.DecimalType(18, 2), metadata={"comment": "来源明细税额"}),
            T.StructField("tax_category_code", T.StringType(), metadata={"comment": "来源税收分类编码，不补位或转数字"}),
            T.StructField("tax_category_name", T.StringType(), metadata={"comment": "来源税收分类名称，缺失保持NULL"}),
            T.StructField("tax_rate_pct", T.DecimalType(10, 4), metadata={"comment": "上游数值税率原值，量纲未逐行确认，不盲目除以100"}),
            T.StructField("tax_rate_raw", T.StringType(), metadata={"comment": "来源税率原文，特殊税收表达与数值税率分开保留"}),
            T.StructField("total_amount", T.DecimalType(18, 2), metadata={"comment": "来源本条明细价税合计，不代替票头价税合计"}),
            T.StructField("unit", T.StringType(), metadata={"comment": "来源计量单位"}),
            T.StructField("unit_price", T.DecimalType(20, 8), metadata={"comment": "来源单价，保留8位小数精度"}),
        ]), metadata={"comment": "该条商品明细的来源字段，供追溯和后续显式映射，不是独立表"}),
    ])), comment="按来源身份聚合的商品明细集合，按行号及内容确定性排序；无明细为空数组，不伪造商品行")
    .addColumn("ext_json", T.StringType(), comment="业务属性兼容JSON集合：type取attribute_group、data为该属性JSON字符串；未读取属性时不作为完整依据")
    .addColumn("entity_code", T.StringType(), comment="来源票头所属实体代码，不等于已验证的购方主体归属")
    .addColumn("source_header", T.StructType([
        T.StructField("amount_total", T.DecimalType(18, 2), metadata={"comment": "来源票头不含税金额，缺失保持NULL"}),
        T.StructField("buyer_name", T.StringType(), metadata={"comment": "来源购买方名称"}),
        T.StructField("buyer_tax_id", T.StringType(), metadata={"comment": "来源购买方税号，保留法定票面要素"}),
        T.StructField("currency", T.StringType(), metadata={"comment": "来源币种，当前缺失不默认人民币"}),
        T.StructField("e_invoice_no", T.StringType(), metadata={"comment": "来源数电发票号码原值"}),
        T.StructField("e_invoice_no_norm", T.StringType(), metadata={"comment": "上游规范化数电号码，空串由我方匹配键逻辑识别"}),
        T.StructField("entity_code", T.StringType(), metadata={"comment": "来源票头所属实体代码"}),
        T.StructField("has_line_detail", T.BooleanType(), metadata={"comment": "来源是否有明细标志，实际关联数另见actual_line_count"}),
        T.StructField("historical_line_source_status", T.StringType(), metadata={"comment": "历史明细来源状态原值，如AVAILABLE或NOT_PROVIDED"}),
        T.StructField("invoice_category", T.StringType(), metadata={"comment": "来源发票类别原值，不直接代替统一票种代码"}),
        T.StructField("invoice_code", T.StringType(), metadata={"comment": "来源发票代码原值"}),
        T.StructField("invoice_code_norm", T.StringType(), metadata={"comment": "上游规范化发票代码"}),
        T.StructField("invoice_no", T.StringType(), metadata={"comment": "来源传统发票号码原值"}),
        T.StructField("invoice_no_norm", T.StringType(), metadata={"comment": "上游规范化传统发票号码"}),
        T.StructField("invoice_type_code", T.StringType(), metadata={"comment": "来源票种代码，当前缺失不猜码"}),
        T.StructField("invoice_type_name", T.StringType(), metadata={"comment": "来源票种名称原文"}),
        T.StructField("is_difference_tax", T.BooleanType(), metadata={"comment": "来源差额征税标志，未知保持NULL"}),
        T.StructField("is_digital", T.BooleanType(), metadata={"comment": "来源数电票标志，保留原值"}),
        T.StructField("is_red", T.BooleanType(), metadata={"comment": "来源红字标志，保留原值"}),
        T.StructField("is_reversed", T.BooleanType(), metadata={"comment": "来源冲销标志，保留原值，不作为我方占用释放指令"}),
        T.StructField("is_void", T.BooleanType(), metadata={"comment": "来源作废标志，保留原值"}),
        T.StructField("issue_date", T.DateType(), metadata={"comment": "来源开票日期"}),
        T.StructField("issue_datetime", T.TimestampType(), metadata={"comment": "来源开票时间，保留时间精度"}),
        T.StructField("line_count", T.IntegerType(), metadata={"comment": "来源声明明细数，与我方实际关联数单独对账"}),
        T.StructField("official_status", T.StringType(), metadata={"comment": "来源官方发票状态历史快照"}),
        T.StructField("risk_level", T.StringType(), metadata={"comment": "来源发票风险等级"}),
        T.StructField("seller_name", T.StringType(), metadata={"comment": "来源销售方名称"}),
        T.StructField("seller_tax_id", T.StringType(), metadata={"comment": "来源销售方税号，保留法定票面要素"}),
        T.StructField("source_system", T.StringType(), metadata={"comment": "来源系统标识"}),
        T.StructField("source_type", T.StringType(), metadata={"comment": "来源类型标识，与source_system分别保留"}),
        T.StructField("tax_amount_total", T.DecimalType(18, 2), metadata={"comment": "来源票头合计税额，缺失保持NULL"}),
        T.StructField("total_amount", T.DecimalType(18, 2), metadata={"comment": "来源票头价税合计，不由明细重算覆盖"}),
    ]), comment="来源票头字段结构，保存服务视图当前已映射字段，不包含来源身份ID；不是独立票头表")
    .addColumn("business_attributes", T.ArrayType(T.StructType([
        T.StructField("attribute_group", T.StringType(), metadata={"comment": "业务属性所属分组原值"}),
        T.StructField("attribute_id", T.StringType(), metadata={"comment": "上游业务属性记录ID"}),
        T.StructField("attribute_name", T.StringType(), metadata={"comment": "来源业务属性名称"}),
        T.StructField("attribute_seq", T.IntegerType(), metadata={"comment": "来源属性序号，不单独作为唯一键"}),
        T.StructField("attribute_value", T.StringType(), metadata={"comment": "来源业务属性值，仅使用已按当前口径安全放行的数据"}),
        T.StructField("batch_id", T.StringType(), metadata={"comment": "该业务属性来源批次ID"}),
        T.StructField("created_at", T.TimestampType(), metadata={"comment": "该业务属性上游创建时间，不是本次加工时间"}),
        T.StructField("entity_code", T.StringType(), metadata={"comment": "该业务属性来源所属实体代码"}),
        T.StructField("source_file", T.StringType(), metadata={"comment": "该业务属性来源文件定位"}),
        T.StructField("source_row_no", T.IntegerType(), metadata={"comment": "该业务属性来源行号"}),
        T.StructField("source_sheet", T.StringType(), metadata={"comment": "该业务属性来源工作表名称"}),
        T.StructField("source_sheet_family", T.StringType(), metadata={"comment": "该业务属性来源工作表族原值"}),
    ])), comment="按来源身份聚合的业务属性集合，独立于商品明细聚合；空数组需结合attributes_loaded判断是否已读取")
    .addColumn("attributes_loaded", T.BooleanType(), comment="本次是否读取业务属性；false表示不完整预览，不能据空集合断言无业务属性")
    .addColumn("actual_line_count", T.LongType(), comment="本次按来源身份实际关联的商品明细行数，无明细为0")
    .addColumn("line_amount_sum", T.DecimalType(28, 2), comment="关联商品明细不含税金额合计，仅用于对账，不覆盖票头金额；无明细为NULL")
    .addColumn("line_tax_sum", T.DecimalType(28, 2), comment="关联商品明细税额合计，仅用于对账；无明细为NULL")
    .addColumn("line_total_sum", T.DecimalType(28, 2), comment="关联商品明细价税合计，仅用于对账；无明细为NULL")
    .addColumn("quality_issues", T.ArrayType(T.StringType()), comment="本次标准化发现的问题码集合，如缺票键、来源票键冲突、缺明细或金额差异；不是税检结果")
    .addColumn("normalization_version", T.StringType(), comment="我方历史标准化规则版本，支持规则变更后重新加工")
    .addColumn("record_hash", T.StringType(), comment="标准内容SHA-256摘要，覆盖票头与排序后的集合，排除本次加载时间；变化时更新")
    .addColumn("cstg_loaded_at", T.TimestampType(), comment="本次内容写入CSTG的时间；内容未变的重跑不刷新，会话按北京时间显示")
    .addColumn("seller_tax_id_context", T.StringType(), comment="销方税号的来源分类；来源：srv.vw_invoice_query.seller_tax_id_context；保留原值，不作为验真结论")
    .addColumn("seller_tax_id_masked", T.StringType(), comment="用于查询展示的掩码销方税号；来源：srv.vw_invoice_query.seller_tax_id_masked；不用于精确关联、去重或补全真实税号")
    .execute())

# COMMAND ----------

# MAGIC %md
# MAGIC ### T&E 标准引用表（结构与 wf_b_te_standardize 保持一致）
# MAGIC 一来源 invoice_id 一行；商品与匹配聚成集合，源字段仅保留安全版本。

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import types as T

TE_TABLE_COMMENT = "T&E标准引用：一来源invoice_id一行，归一与脱敏后保留真实商品及费用匹配集合；WF-B写入，DWD对照官方源验真补全；本表不承载税检或占用结论"

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{CSTG_DB}.{CSTG_TE_TBL}")
    .comment(TE_TABLE_COMMENT)
    .addColumn("source_record_id", T.StringType(), comment="来源invoice_id及本层MERGE键，保留每次报销引用，不按发票业务键删重")
    .addColumn("report_header_id", T.StringType(), comment="来源报销头代理键，关联具体报销头，不按report_id随意丢掉头记录")
    .addColumn("report_id", T.StringType(), comment="关联报销头的业务单据号，允许多个头代理键拥有相同业务号")
    .addColumn("invoice_key", T.StringType(), comment="增值税票跨来源匹配候选键：数电号码或传统代码-号码；非增值税、未知或冲突不造通用键")
    .addColumn("invoice_no", T.StringType(), comment="规范发票号码，占位值及增值税票非法格式置NULL，合法前导零保留，安全来源原文可追溯")
    .addColumn("invoice_code", T.StringType(), comment="来源发票代码，保持字符串及前导零，空串置NULL")
    .addColumn("fplx", T.StringType(), comment="我方白名单映射的乐企19类票种代码，不是fppz_dm；非增值税或未知为NULL")
    .addColumn("invoice_type_std", T.StringType(), comment="标准票种名称或已识别的非增值税票据类型，未映射为UNKNOWN")
    .addColumn("invoice_category_std", T.StringType(), comment="增值税电子发票、增值税纸质发票、非增值税票据或UNKNOWN，不直接承载税检适用结论")
    .addColumn("is_electronic", T.BooleanType(), comment="来源电子票据标志，保留原值；矛盾另标问题，不把非增值税等同非电子")
    .addColumn("invoice_date", T.DateType(), comment="规范开票日期，1900占位、缺失或未来日期置NULL，安全来源原值保留")
    .addColumn("seller_name", T.StringType(), comment="安全处理后的销售方名称")
    .addColumn("seller_tax_id", T.StringType(), comment="销售方税号，法定票面要素保留，不按身份证形态误删")
    .addColumn("buyer_name", T.StringType(), comment="安全处理后的购买方名称")
    .addColumn("buyer_tax_id", T.StringType(), comment="购买方税号，缺失不以报销单位或调用方税号补造")
    .addColumn("total_amount", T.DecimalType(18, 2), comment="来源票头价税合计，保留合法0，不用费用匹配金额或商品合计覆盖")
    .addColumn("tax_amount", T.DecimalType(18, 2), comment="仅取来源subtotal_tax_amount合计税额，缺失保持NULL，不把单组商品税额当合计")
    .addColumn("amount_excluding_tax", T.DecimalType(18, 2), comment="仅取来源subtotal_amount合计不含税金额，缺失保持NULL，不冒用单组商品金额")
    .addColumn("tax_rate_std", T.StringType(), comment="标准税率小数或免税、不征税、出口零税率；缺失NULL、未知UNKNOWN，多税率以商品行判断")
    .addColumn("traveler_name", T.StringType(), comment="安全处理后的旅客姓名，按现行口径保留")
    .addColumn("traveler_id_no", T.StringType(), comment="旅客明文身份证置NULL，已经脱敏的值按当前口径保留，不视作全链路安全认证")
    .addColumn("ocr_status_std", T.StringType(), comment="我方六态白名单或UNKNOWN，需人工核对不当成验真通过")
    .addColumn("ocr_confidence", T.DecimalType(5, 2), comment="来源OCR置信度原数值及精度，量纲未确认，不自动除以100")
    .addColumn("remark", T.StringType(), comment="安全处理后的来源remarks，内嵌敏感号码打码")
    .addColumn("currency_std", T.StringType(), comment="明确映射的币种码如CNY，未知为UNKNOWN，不默认人民币或换算金额")
    .addColumn("approval_status_std", T.StringType(), comment="我方审批状态白名单，未知为UNKNOWN，安全原文见source_report")
    .addColumn("payment_status_std", T.StringType(), comment="我方付款状态白名单，统一已付款等表达，不等于发票占用状态")
    .addColumn("receipt_status", T.IntegerType(), comment="收单状态来源整数原值，当前实测0、1、2、4，其他值标异常，不猜业务含义")
    .addColumn("items", T.ArrayType(T.StructType([
        T.StructField("xh", T.StringType(), metadata={"comment": "来源商品line_no的字符串表达"}),
        T.StructField("name", T.StringType(), metadata={"comment": "安全处理后的商品或服务名称"}),
        T.StructField("spec", T.StringType(), metadata={"comment": "安全处理后的规格型号"}),
        T.StructField("unit", T.StringType(), metadata={"comment": "安全处理后的计量单位"}),
        T.StructField("qty", T.StringType(), metadata={"comment": "数量字符串，保留来源4位小数精度"}),
        T.StructField("price", T.StringType(), metadata={"comment": "单价字符串，保留来源6位小数精度"}),
        T.StructField("rate", T.StringType(), metadata={"comment": "逐行规范税率小数或特殊税收表达，缺失NULL、未知UNKNOWN"}),
        T.StructField("amount", T.DecimalType(18, 2), metadata={"comment": "来源商品行不含税金额，保留空值和合法0"}),
        T.StructField("tax", T.DecimalType(18, 2), metadata={"comment": "来源商品行税额，缺失保持NULL，不当免税0"}),
        T.StructField("tax_code", T.StringType(), metadata={"comment": "共用商品契约的税收分类码，当前TE来源未提供，等待DWD官方源补全"}),
        T.StructField("kce", T.StringType(), metadata={"comment": "共用商品契约的扣除额，当前来源未提供，不补零"}),
        T.StructField("invoice_line_id", T.StringType(), metadata={"comment": "真实来源商品明细身份键，确定性排序及追溯用"}),
        T.StructField("is_discount_line", T.BooleanType(), metadata={"comment": "来源折扣行标志，不擅自取反或修改该行金额"}),
        T.StructField("source_line", T.StringType(), metadata={"comment": "白名单商品来源字段的安全JSON，包含原税率及创建更新时间"}),
    ])), comment="真实商品明细集合，独立聚合后连接票头，无明细为空数组，不用费用行伪造")
    .addColumn("business_links", T.ArrayType(T.StructType([
        T.StructField("match_id", T.StringType(), metadata={"comment": "来源invoice_report_item_match_id匹配身份"}),
        T.StructField("report_item_id", T.StringType(), metadata={"comment": "关联费用行身份，不等于商品行身份"}),
        T.StructField("match_type", T.StringType(), metadata={"comment": "实测1票1费、多票1费、1票多费，未识别为UNKNOWN"}),
        T.StructField("match_status", T.StringType(), metadata={"comment": "实测已匹配或部分匹配，未识别为UNKNOWN"}),
        T.StructField("matched_amount", T.DecimalType(18, 2), metadata={"comment": "费用关联金额，不当票面价税合计，不修改发票金额"}),
        T.StructField("match_score", T.DecimalType(5, 2), metadata={"comment": "来源匹配分值，不按未经确认的量纲换算"}),
        T.StructField("source_match", T.StringType(), metadata={"comment": "匹配关系安全JSON，保留原始状态和创建更新时间"}),
        T.StructField("source_expense", T.StringType(), metadata={"comment": "本匹配实际引用费用行的安全JSON，业务目的和comment等文本已处理"}),
    ])), comment="每票真实费用匹配集合，多匹配保留，不直接一对多连接扩票头，不将匹配金额冒充票面")
    .addColumn("source_invoice", T.StringType(), comment="白名单来源票字段的安全JSON，保留原票种、候选单组金额、航空保险费等；不含二维码等不透明载荷")
    .addColumn("source_report", T.StringType(), comment="实际关联报销头的安全JSON，保留头修改时间、原始状态和金额，不按report_id擅自选版本")
    .addColumn("source_created_at", T.TimestampType(), comment="来源票头创建时间，仅供追溯，不单独用作子表变化的增量水位")
    .addColumn("source_updated_at", T.TimestampType(), comment="来源票头更新时间；头和商品费用变化另由安全JSON及摘要覆盖")
    .addColumn("actual_line_count", T.LongType(), comment="实际聚入该票的来源商品行数，无明细为0")
    .addColumn("actual_match_count", T.LongType(), comment="实际聚入该票的来源匹配关系条数，无匹配为0")
    .addColumn("line_amount_sum", T.DecimalType(28, 2), comment="商品金额部分合计，空值不补零；仅对账，不覆盖票头，须结合不完整行数")
    .addColumn("line_tax_sum", T.DecimalType(28, 2), comment="商品税额部分合计，空值不补零；不能把部分合计当完整票头税额")
    .addColumn("line_incomplete_count", T.LongType(), comment="商品金额或税额缺失的行数，大于0时不进行完整价税合计差异判断")
    .addColumn("quality_issues", T.ArrayType(T.StringType()), comment="归一与关联质量问题码，不是验真、税检或占用结果；缺商品可在DWD补全")
    .addColumn("record_hash", T.StringType(), comment="标准内容及安全来源JSON的SHA-256，覆盖头修改及子表回补，排除本次加载时间")
    .addColumn("normalization_version", T.StringType(), comment="我方TE字典及安全规则版本，规则升级可全量重新加工")
    .addColumn("cstg_loaded_at", T.TimestampType(), comment="本次内容实际写入时间，内容未变的重跑不刷新")
    .execute())

print("来源接入表就绪")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 乐企状态刷新与单票查验（WF-E 状态链 / WF-B 定向查验缓存 / 运行台账）
# MAGIC 状态来自独立接口 getInvUseStatusInfo（增量归集票面基本不带状态，2026-10-29 普查实证）；
# MAGIC 查验结果表是 WF-B 定向查验的幂等缓存，避免重复调接口；运行台账承载 WF-B 增量水位与并发护栏。

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import types as T

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{STG_DB}.{LEQI_STATUS_REC_TBL}")
    .comment("乐企状态刷新观察日志：一次查询一行，保留历史状态观测；WF-E写入，非00返回码仅留本表不进当前状态表")
    .addColumn("source_record_id", T.StringType(), comment="幂等主键 STATUS:查询日yyyyMMdd:票键，同日重查覆盖")
    .addColumn("invoice_key", T.StringType(), comment="票键：数电fphm/传统fpdm-fphm，与CSTG口径一致")
    .addColumn("nsrsbh", T.StringType(), comment="查询主体税号（票面购方，须在ref_org开通平台编号）")
    .addColumn("fplx", T.StringType(), comment="查询票种代码（接口必填，取DWD invoice_query_type_code）")
    .addColumn("fpdm", T.StringType(), comment="查询用发票代码（传统票必填，数电票不传）")
    .addColumn("fphm", T.StringType(), comment="查询用发票号码")
    .addColumn("kprq_input", T.StringType(), comment="查询用开票日期yyyyMMdd")
    .addColumn("returncode", T.StringType(), comment="接口返回码原值；非00不默认正常，按返回码代码表核对")
    .addColumn("fpzt", T.StringType(), comment="发票状态0正常/2作废/3已红冲/7部分红冲/8全额冲红；来源：getInvUseStatusInfo.fpzt")
    .addColumn("ycpzzt", T.StringType(), comment="异常凭证状态01正常/02异常/03疑似异常；来源：ycpzzt")
    .addColumn("hzsdbs", T.StringType(), comment="红字锁定标识Y/N；来源：hzsdbs")
    .addColumn("fpyt", T.StringType(), comment="发票用途0未使用/1已申请抵扣等；来源：fpyt；官方用途不等于我方业务占用")
    .addColumn("rzzt", T.StringType(), comment="入账状态01未入账/02已入账/03已入账撤销；来源：rzzt")
    .addColumn("cpyycbs", T.StringType(), comment="成品油异常标识原值；来源：cpyycbs")
    .addColumn("cktsldm", T.StringType(), comment="出口退税类代码原值；来源：cktsldm")
    .addColumn("zzsyhyt", T.StringType(), comment="增值税优惠用途原值；来源：zzsyhyt")
    .addColumn("xfsyt", T.StringType(), comment="消费税用途原值；来源：xfsyt")
    .addColumn("jdcycbs", T.StringType(), comment="机动车异常标识原值；来源：jdcycbs")
    .addColumn("kprq_returned", T.StringType(), comment="接口返回开票日期原文，不覆盖票面开票日期")
    .addColumn("status_hash", T.StringType(), comment="状态字段SHA-256，用于判断状态是否变化")
    .addColumn("ingest_batch_id", T.StringType(), comment="刷新批次 WFE-日期-随机8位")
    .addColumn("checked_at", T.TimestampType(), comment="本次状态查询发生时间，不是官方状态生效时间")
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{CSTG_DB}.{CSTG_LEQI_STATUS_TBL}")
    .comment("乐企发票当前状态：一票一行最近一次成功查询的状态快照；WF-E写入，WF-B只读消费；历史观测见STG日志表；状态新鲜度受刷新频率限制，不是实时状态")
    .addColumn("invoice_key", T.StringType(), comment="票键，MERGE主键，与CSTG/DWD口径一致")
    .addColumn("nsrsbh", T.StringType(), comment="最近一次查询的主体税号")
    .addColumn("fplx", T.StringType(), comment="最近一次查询的票种代码")
    .addColumn("fpdm", T.StringType(), comment="查询用发票代码")
    .addColumn("fphm", T.StringType(), comment="查询用发票号码")
    .addColumn("returncode", T.StringType(), comment="最近一次成功查询返回码（本表只收returncode=00）")
    .addColumn("fpzt", T.StringType(), comment="发票状态0正常/2作废/3已红冲/7部分红冲/8全额冲红；快照值不是实时状态")
    .addColumn("ycpzzt", T.StringType(), comment="异常凭证状态01正常/02异常/03疑似异常")
    .addColumn("hzsdbs", T.StringType(), comment="红字锁定标识Y/N")
    .addColumn("fpyt", T.StringType(), comment="发票用途；官方用途不等于我方业务占用")
    .addColumn("rzzt", T.StringType(), comment="入账状态01未入账/02已入账/03已入账撤销")
    .addColumn("cpyycbs", T.StringType(), comment="成品油异常标识原值")
    .addColumn("cktsldm", T.StringType(), comment="出口退税类代码原值")
    .addColumn("zzsyhyt", T.StringType(), comment="增值税优惠用途原值")
    .addColumn("xfsyt", T.StringType(), comment="消费税用途原值")
    .addColumn("jdcycbs", T.StringType(), comment="机动车异常标识原值")
    .addColumn("kprq_returned", T.StringType(), comment="接口返回开票日期原文")
    .addColumn("status_hash", T.StringType(), comment="状态字段SHA-256；变化才刷新status_changed_at")
    .addColumn("first_checked_at", T.TimestampType(), comment="首次成功查询时间")
    .addColumn("status_changed_at", T.TimestampType(), comment="最近一次观测到状态变化的查询时间，不是官方变更时间")
    .addColumn("last_checked_at", T.TimestampType(), comment="最近一次成功查询时间，状态未变也刷新")
    .addColumn("cstg_loaded_at", T.TimestampType(), comment="本行内容写入时间，WF-B增量水位依据")
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{CSTG_DB}.{CSTG_LEQI_CHECK_TBL}")
    .comment("乐企单张查验结果缓存：一票一行最近一次查验结果；WF-B定向查验写入并作验真证据；查无/异常/缺参不等于假票，命中也不等于当前有效或可占用")
    .addColumn("invoice_key", T.StringType(), comment="票键，MERGE主键")
    .addColumn("source_record_id", T.StringType(), comment="证据记录标识 CHK:票键，DWD验真引用")
    .addColumn("nsrsbh", T.StringType(), comment="查验主体税号（票面购方）")
    .addColumn("fplx_queried", T.StringType(), comment="实际命中或最后尝试的票种代码")
    .addColumn("fphm", T.StringType(), comment="查验用发票号码")
    .addColumn("fpdm", T.StringType(), comment="查验用发票代码（传统票）")
    .addColumn("kprq_input", T.StringType(), comment="查验用开票日期yyyyMMdd")
    .addColumn("returncode", T.StringType(), comment="查验返回码原值；不能照搬增量接口的04空包语义")
    .addColumn("found", T.BooleanType(), comment="是否取得成功票面（returncode=00且有cyjgxx）；false不等于假票")
    .addColumn("flagged", T.BooleanType(), comment="敏感过滤器是否发现未知键敏感形态，true待人工定性")
    .addColumn("seller_nsrsbh", T.StringType(), comment="查验票面销方税号；来源：xsfnsrsbh/xsfsbh归一（查验文档V1.023）")
    .addColumn("buyer_nsrsbh", T.StringType(), comment="查验票面购方税号；来源：gmfnsrsbh/gmfsbh归一")
    .addColumn("kprq", T.DateType(), comment="查验票面开票日期；来源：kprq前10位，解析失败留空不猜")
    .addColumn("amount", T.DecimalType(18, 2), comment="查验票面合计金额；来源：hjje/je归一；接口定义单位为元（人民币）")
    .addColumn("tax", T.DecimalType(18, 2), comment="查验票面合计税额；来源：hjse/se归一")
    .addColumn("total", T.DecimalType(18, 2), comment="查验票面价税合计；来源：jshj")
    .addColumn("fpztbz", T.StringType(), comment="查验票面状态标识原值（部分票类提供）；不等于状态刷新链的fpzt")
    .addColumn("safe_payload", T.StringType(), comment="敏感过滤后的完整查验票面JSON，未解析字段的单一事实源")
    .addColumn("payload_hash", T.StringType(), comment="safe_payload的SHA-256")
    .addColumn("checked_at", T.TimestampType(), comment="本次查验发生时间，验真证据时效依据")
    .addColumn("lookup_attempt_count", T.IntegerType(), comment="官方明确否定(02/03/04/09)累计次数，达上限不再自动重查；EXC不计；规则调整时间前的结果不计入")
    .addColumn("lookup_error_count", T.IntegerType(), comment="网关异常(EXC)累计次数，达上限不再自动重查；规则调整时间前的结果不计入")
    .addColumn("cstg_loaded_at", T.TimestampType(), comment="本行内容写入时间，WF-B增量水位依据")
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{STG_DB}.{DWD_RUN_TBL}")
    .comment("DWD归并运行台账：一次运行一行，承载增量水位、快照版本与并发护栏；外部系统触发WF-B前后可按run_id核对状态")
    .addColumn("run_id", T.StringType(), comment="运行标识 WFB-时间戳-随机8位，MERGE主键")
    .addColumn("workflow", T.StringType(), comment="工作流标识，当前WF-B")
    .addColumn("run_mode", T.StringType(), comment="full=全量 / incremental=仅处理水位后变化的票")
    .addColumn("dictionary_version", T.StringType(), comment="本次运行的字段字典版本；版本切换后首次必须全量")
    .addColumn("status", T.StringType(), comment="RUNNING/SUCCESS/FAILED；RUNNING残留超6小时视为异常退出待人工核")
    .addColumn("started_at", T.TimestampType(), comment="运行开始时间")
    .addColumn("finished_at", T.TimestampType(), comment="运行结束时间，未结束为NULL")
    .addColumn("leqi_version", T.LongType(), comment="本次固定读取的乐企CSTG Delta版本")
    .addColumn("excel_version", T.LongType(), comment="本次固定读取的Excel CSTG Delta版本")
    .addColumn("te_version", T.LongType(), comment="本次固定读取的TE CSTG Delta版本")
    .addColumn("org_version", T.LongType(), comment="本次固定读取的主体参照版本；与上次不同时强制全量")
    .addColumn("leqi_watermark", T.TimestampType(), comment="乐企CSTG已处理的最大cstg_loaded_at；增量运行只处理更晚的行所属票")
    .addColumn("excel_watermark", T.TimestampType(), comment="Excel CSTG已处理的最大cstg_loaded_at")
    .addColumn("te_watermark", T.TimestampType(), comment="TE CSTG已处理的最大cstg_loaded_at")
    .addColumn("status_watermark", T.TimestampType(), comment="乐企状态当前表已消费的最大cstg_loaded_at")
    .addColumn("check_watermark", T.TimestampType(), comment="查验结果表已消费的最大cstg_loaded_at（含本轮定向查验写入）")
    .addColumn("processed_invoice_count", T.LongType(), comment="本次实际评估并写入的票数（0=无增量空跑）")
    .addColumn("error_detail", T.StringType(), comment="失败异常类型名，不含报文明细")
    .execute())

print("状态/查验/运行台账表就绪")

# COMMAND ----------

# MAGIC %md
# MAGIC ### DWD 统一业务模型（当前态；字段备注包含来源映射）
# MAGIC 发票头保留全部来源引用；商品和业务要素按来源分别保留，由合并本标记选用组。
# MAGIC 缺键记录按来源引用保留待识别，不冒充已确认的统一发票。
# MAGIC 不复制未映射来源 JSON；未映射字段留在 CSTG，DWD 记录问题及来源定位。
# MAGIC invoice-business-v5：字段补全、来源整组选优、有限范围业务查重、官方源免验+池内快照/定向查验证据验真、乐企状态快照列；已有旧结构需单独重建，本节不自动删表。

# COMMAND ----------

from delta.tables import DeltaTable
from pyspark.sql import types as T

spark.catalog.setCurrentCatalog(CDP_CAT)
spark.sql(f"CREATE SCHEMA IF NOT EXISTS {DWD_DB}")

DWD_REFERENCE_TYPE = T.StructType([
    T.StructField("source_system_code", T.StringType(), metadata={"comment": "本条发票引用的来源通道编码，取leqi/excel/te；来源：WF-B按实际CSTG输入表赋值；多来源同票保留每条引用"}),
    T.StructField("source_record_id", T.StringType(), metadata={"comment": "本条来源引用的记录标识，用于回查原来源，不是统一票键；来源：乐企CSTG source_record_id、Excel invoice_identity_id→CSTG source_record_id、TE invoice_id→CSTG source_record_id"}),
    T.StructField("source_invoice_key", T.StringType(), metadata={"comment": "来源记录提供的原发票匹配候选键；来源：三源CSTG invoice_key→source_invoice_key；不以来源身份键冒充票键"}),
    T.StructField("source_delta_version", T.LongType(), metadata={"comment": "本次读取来源CSTG的Delta快照版本号，用于固定取数范围；来源：WF-B读取各来源Delta history版本；各表分别固定，不代表同一业务批次"}),
    T.StructField("source_content_hash", T.StringType(), metadata={"comment": "来源安全内容的摘要，用于追溯本次采用的来源版本；来源：乐企payload_hash、Excel/TE record_hash→source_content_hash"}),
    T.StructField("source_loaded_at", T.TimestampType(), metadata={"comment": "来源标准记录实际写入CSTG的时间，不是开票日期；来源：三源cstg_loaded_at→source_loaded_at"}),
    T.StructField("source_quality_issues", T.ArrayType(T.StringType()), metadata={"comment": "来源标准化过程中发现的质量问题码集合；来源：Excel/TE quality_issues→source_quality_issues，乐企当前无对应集合；原来源问题不因票面补全清空"}),
    T.StructField("seller_tax_id_context", T.StringType(), metadata={"comment": "本条来源销方税号的分类说明；来源：Excel CSTG seller_tax_id_context；保留原值，其他来源为空，不改变既有税号比较规则或作为验真结论"}),
    T.StructField("seller_tax_id_masked", T.StringType(), metadata={"comment": "本条来源用于查询展示的掩码销方税号；来源：Excel CSTG seller_tax_id_masked；保留原值，其他来源为空，不用于精确关联、去重或补全真实税号"}),
    T.StructField("report_header_id", T.StringType(), metadata={"comment": "本条TE引用关联的报销头代理键，用于定位具体报销头版本；来源：TE report_header_id→report_header_id"}),
    T.StructField("report_number", T.StringType(), metadata={"comment": "本条TE引用关联的业务报销单号，不作为商品或发票身份键；来源：TE report_id→report_number"}),
    T.StructField("expense_matches", T.ArrayType(T.StructType([
        T.StructField("match_id", T.StringType(), metadata={"comment": "发票与费用行匹配关系的来源标识；来源：TE business_links.match_id→match_id"}),
        T.StructField("expense_item_id", T.StringType(), metadata={"comment": "匹配关系指向的报销费用行标识，费用行不是商品行；来源：TE business_links.report_item_id→expense_item_id"}),
        T.StructField("match_type", T.StringType(), metadata={"comment": "发票与费用行的标准匹配关系类型；来源：TE business_links.match_type→match_type"}),
        T.StructField("match_status", T.StringType(), metadata={"comment": "发票与费用行的匹配状态，不代表验真或占用状态；来源：TE business_links.match_status→match_status"}),
        T.StructField("matched_amount", T.DecimalType(18, 2), metadata={"comment": "本匹配关系分配给费用行的金额，不作为发票票面金额；来源：TE business_links.matched_amount→matched_amount"}),
        T.StructField("match_score", T.DecimalType(5, 2), metadata={"comment": "来源系统记录的匹配评分；来源：TE business_links.match_score→match_score；不猜测评分量纲"}),
    ])), metadata={"comment": "本条发票引用关联的全部报销费用匹配关系集合；来源：TE business_links→expense_matches；原安全JSON仅留CSTG，全部费用匹配身份保留"}),
])

DWD_HEADER_COMMENT = "财务域统一发票当前态：可靠候选按票归并、无可靠身份按来源保留待识别；完整来源引用留存，非税检或占用认证"
DWD_HEADER_COLUMNS = [
    ("invoice_id", T.StringType(), "DWD票头的统一技术标识，用于关联商品和业务要素；来源：WF-B对规范候选票键或来源通道加记录标识分域生成SHA-256；承接原模型inv_key的关联职责，不是将原键直接改名复制"),
    ("invoice_key", T.StringType(), "跨来源发票匹配候选键，数电为20位号码、传统为代码-8位号码；来源：三源CSTG invoice_key规范化→invoice_key；仅候选形态，不等于验真"),
    ("invoice_number", T.StringType(), "发票票面号码，用于票据识别和查询；来源：乐企fphm→CSTG invoice_no、Excel invoice_no、TE invoice_no→invoice_number；保留前导零"),
    ("invoice_code", T.StringType(), "发票票面代码，与传统发票号码共同识别票据；来源：乐企fpdm、Excel fpdm、TE invoice_code→invoice_code；保持字符串"),
    ("invoice_date", T.DateType(), "发票票面开票日期，不是采集日或加载时间；来源：乐企/Excel kprq、TE invoice_date→invoice_date；1900及以前、未来日期置空，不造开票时间"),
    ("invoice_datetime", T.TimestampType(), "来源实际开票时间；来源：乐企kprq、Excel source_header.issue_datetime；TE仅有日期不补午夜伪装时间精度"),
    ("invoice_query_type_code", T.StringType(), "乐企19类发票查询类型代码，用于识别查询接口的票种口径；来源：乐企/TE fplx→invoice_query_type_code，Excel按fppz_name白名单映射（WF-B 代码内 FPLX_RULES.excel_aliases；数电发票（通行费发票）经乐企交叉证实为82，道路通行费电子普通发票未映射待证据）；TE传统票种码配20位数电号码且无发票代码时按数电票种归一；Excel fppz_dm不得当此码"),
    ("invoice_document_type_code", T.StringType(), "发票票面票证类型代码，与查询票种代码属于不同口径；来源：乐企fppzDm→CSTG fppz_dm、Excel fppz_dm→invoice_document_type_code；不与fplx混用"),
    ("invoice_type_name", T.StringType(), "发票票种的业务名称；来源：查询码已知时统一取票种参照标准名（消除来源写法差异），未映射时保留Excel fppz_name/TE invoice_type_std原文；不按名称反推Excel代码"),
    ("special_element_type_code", T.StringType(), "发票特定业务要素的类型代码，用于区分适用业务场景；来源：乐企tdyslxDm→CSTG tdyslx_dm→special_element_type_code；不猜未知业务类型"),
    ("is_blue_invoice", T.BooleanType(), "蓝字发票标志，true为蓝字、false为红字、未知为空；来源：乐企sflzfp/sflzfpbz→CSTG is_blue、Excel is_positive的Y/N转布尔→is_blue_invoice；TE无对应，不按金额猜"),
    ("referenced_blue_invoice_number", T.StringType(), "红字发票对应的原蓝字发票号码，用于红蓝票关联；来源：乐企kjhzfpdydlzfphm→CSTG red_blue_ref→referenced_blue_invoice_number"),
    ("seller_tax_id", T.StringType(), "销售方纳税人识别号，属于法定票面身份要素；来源：乐企xsfnsrsbh/xsfsbh→CSTG seller_nsrsbh、Excel seller_nsrsbh、TE seller_tax_id→seller_tax_id"),
    ("seller_name", T.StringType(), "发票票面销售方名称；来源：乐企xsfmc→CSTG seller_name、Excel/TE seller_name→seller_name"),
    ("buyer_tax_id", T.StringType(), "购买方纳税人识别号，用于核对票面购买主体；来源：乐企gmfnsrsbh/gmfsbh→CSTG buyer_nsrsbh、Excel buyer_nsrsbh、TE buyer_tax_id→buyer_tax_id；不拿调用方税号补造"),
    ("buyer_name", T.StringType(), "发票票面购买方名称；来源：乐企gmfmc→CSTG buyer_name、Excel/TE buyer_name→buyer_name"),
    ("amount_excluding_tax", T.DecimalType(18, 2), "整张发票合计不含税金额，不是单条商品或费用金额；来源：乐企hjje/je→CSTG amount、Excel amount、TE amount_excluding_tax→amount_excluding_tax；缺失不补0，不跨未知币种补金额"),
    ("tax_amount", T.DecimalType(18, 2), "整张发票合计税额；来源：乐企hjse/se→CSTG tax、Excel tax、TE tax_amount→tax_amount；缺失不当免税0"),
    ("total_amount", T.DecimalType(18, 2), "整张发票价税合计，包含不含税金额和税额；来源：乐企jshj→CSTG total、Excel total、TE total_amount→total_amount；不使用费用匹配金额覆盖"),
    ("currency_code", T.StringType(), "发票金额使用的币种代码，如CNY；来源：Excel source_header.currency、TE currency_std白名单校验→currency_code；乐企无对应，未知不默认CNY"),
    ("remarks", T.StringType(), "发票票面或来源记录提供的安全备注文本；来源：乐企bz→CSTG remark、Excel/TE remark→remarks；沿用安全处理结果"),
    ("company_code", T.StringType(), "票面购方对应的公司代码；来源：购方税号与固定版本iih_ref_org映射；不使用Excel entity_code或报销单位补造"),
    ("company_mapping_status", T.StringType(), "公司归属映射状态MAPPED/MAPPED_BY_ORG_CODE/UNMAPPED/AMBIGUOUS；MAPPED_BY_ORG_CODE=15位旧税号按组织机构码(第7-15位=统一社会信用代码第9-17位)唯一匹配；来源：购方税号参照匹配及唯一性；不是调用权限认证"),
    ("organization_reference_version", T.LongType(), "公司归属参照的Delta快照版本；来源：本票最近一次归并固定读取的iih_ref_org history；增量运行下各票版本可不同，参照变更后由全量运行对齐"),
    ("official_invoice_status", T.StringType(), "已取得的来源官方发票状态原值；来源：Excel invoice_status；乐企票面不带该字段，状态链见official_invoice_status_code；不默认正常"),
    ("is_void", T.BooleanType(), "来源作废标志；来源：Excel source_header.is_void；未知留空，不从付款或审批状态推导"),
    ("is_reversed", T.BooleanType(), "来源冲销标志；来源：Excel source_header.is_reversed；不等于业务占用释放指令"),
    ("risk_level", T.StringType(), "来源发票风险等级原值；来源：Excel risk_level；不猜统一等级或业务处置"),
    ("official_status_source", T.StringType(), "当前官方状态快照的来源通道；excel=Excel自带状态，leqi_status=乐企状态链快照（状态代码在official_invoice_status_code等列）；都没有则为空；与票头主来源可以不同"),
    ("official_status_record_id", T.StringType(), "当前官方状态快照的来源记录标识；来源：实际选用状态记录source_record_id；冲突保留待核"),
    ("official_snapshot_loaded_at", T.TimestampType(), "所用状态快照在CSTG的写入时间；来源：对应source_loaded_at；不是官方状态生效时间或实时查询时间"),
    ("official_invoice_status_code", T.StringType(), "乐企状态链发票状态代码0正常/2作废/3已红冲/7部分红冲/8全额冲红；来源：leqi_invoice_status.fpzt按票键连接；未刷新的票留空不默认正常，快照不是实时状态"),
    ("official_abnormal_status", T.StringType(), "官方异常凭证状态01正常/02异常/03疑似异常；来源：leqi_invoice_status.ycpzzt；未刷新留空"),
    ("red_lock_flag", T.StringType(), "红字锁定标识Y/N；来源：leqi_invoice_status.hzsdbs；未刷新留空"),
    ("official_usage_status", T.StringType(), "官方发票用途代码；来源：leqi_invoice_status.fpyt；官方用途不等于我方业务占用裁决"),
    ("official_registration_status", T.StringType(), "官方入账状态01未入账/02已入账/03已入账撤销；来源：leqi_invoice_status.rzzt；未刷新留空"),
    ("official_status_checked_at", T.TimestampType(), "乐企状态快照最近一次成功查询时间；来源：leqi_invoice_status.last_checked_at；评估状态新鲜度用，不是官方生效时间"),
    ("duplicate_status", T.StringType(), "报销占用查重结果NOT_CHECKED/INSUFFICIENT_INPUT/POTENTIAL_DUPLICATE/NO_DUPLICATE_IN_SCOPE；来源：TE同票键跨报销单/重复引用，及同号码+开票日期+价税合计指纹；风险命中不等于确认重复报销"),
    ("duplicate_check_scope", T.StringType(), "本次业务查重覆盖范围；来源：CURRENT_CSTG_TE_REPORT_REFERENCES_AND_FINGERPRINT；Excel与乐企不承载报销引用；不包含未接入采购请求或完整占用历史"),
    ("duplicate_report_numbers", T.ArrayType(T.StringType()), "本票关联的去重业务报销单号；来源：所有TE来源引用report_number；保留跨单据风险依据"),
    ("verify_status", T.StringType(), "验真处理结果VERIFIED/PENDING/CONFLICT/NOT_CHECKED；来源：有乐企来源或定向查验命中票面时以官方为准即VERIFIED（各来源差异见verification_results），否则Excel免验、OCR源对照Excel，冲突即CONFLICT；不等于当前有效或可占用认证"),
    ("verify_basis", T.StringType(), "核验方法或缺失依据原因；来源：OFFICIAL_SOURCE/OFFICIAL_POOL_SNAPSHOT_COMPARISON/TARGETED_CHECK_RESULT/NO_OFFICIAL_EVIDENCE；官方来源不因票面缺字段重复查询；定向查验证据来自查验结果缓存，查无不等于假票"),
    ("verify_evidence_source", T.StringType(), "本次核验采用的官方证据来源通道；来源：实际选用leqi/excel，定向查验证据为leqi_check；来源证据不等于实时状态"),
    ("verify_evidence_record_id", T.StringType(), "本次核验的证据记录标识；来源：官方记录source_record_id或查验缓存CHK:票键；配合来源引用回查"),
    ("verify_evidence_loaded_at", T.TimestampType(), "核验依据的取得时间；来源：官方记录source_loaded_at或查验checked_at；不是外部查验发生时间以外的官方生效时间"),
    ("verify_input_hash", T.StringType(), "本次各来源规范票面及查验证据的核验输入摘要；来源：按来源稳定排序的票面字段SHA-256；内容变化重新核验，不复用旧结论"),
    ("verification_results", T.ArrayType(T.StructType([
        T.StructField("source_system_code", T.StringType()),
        T.StructField("source_record_id", T.StringType()),
        T.StructField("status", T.StringType()),
        T.StructField("basis", T.StringType(), metadata={"comment": "该来源的验真依据；来源：官方来源免验或池内票面对照；与完整度分开，不表示实时状态"}),
        T.StructField("missing_source_fields", T.ArrayType(T.StringType()), metadata={"comment": "本来源缺失无法对照的字段名；来源：本来源票面字段为空；缺失记完整度待补，不等于对照冲突"}),
        T.StructField("missing_evidence_fields", T.ArrayType(T.StringType()), metadata={"comment": "证据侧缺失无法对照的字段名；来源：所选官方证据字段为空；证据缺字段不等于票面有误"}),
        T.StructField("difference_fields", T.ArrayType(T.StringType())),
        T.StructField("conflict_reasons", T.ArrayType(T.StringType()), metadata={"comment": "该来源判CONFLICT的原因码FIELD_DIFFERENCE/IDENTITY_CONFLICT/QUERY_TYPE_VARIANTS；来源：WF-B验真判定；空数组表示非冲突，身份冲突不等于假票"}),
    ])), "逐来源的验真结果及依据；来源：官方来源免重复验真，OCR对照所选官方记录的购销方、日期和三金额；区分本来源与证据侧缺失并记冲突原因码，不回显敏感原值"),
    ("completeness", T.IntegerType(), "本轮可核对的必需票面与商品完整标志0/1；来源：票键、购销方、日期、三金额与完整明细组选取；不替代验真、税检或占用结论"),
    ("item_selection_reason", T.StringType(), "当前商品来源组选取依据；OFFICIAL_SOURCE=乐企或定向查验票面商品组，否则按一致性、必需字段完整性与固定来源优先级；不跨源拼接"),
    ("source_system_code", T.StringType(), "当前选用票面主来源的通道编码，取leqi/excel/te；来源：WF-B根据票面来源选择结果赋值；其他来源见source_references，不以单值丢弃多来源"),
    ("source_references", T.ArrayType(DWD_REFERENCE_TYPE), "参与本票归并的全部来源引用集合，用于追溯来源记录和报销关联；来源：WF-B按invoice_id收集三源身份、快照版本、质量问题、Excel销方税号分类及掩码值、TE报销匹配→source_references；每条引用均保留，不因主票头采用其他来源而丢失Excel说明"),
    ("field_sources", T.ArrayType(T.StructType([
        T.StructField("field_name", T.StringType(), metadata={"comment": "本条取值依据对应的DWD标准字段名；来源：WF-B处理的标准票头字段清单；不写来源缩写"}),
        T.StructField("source_system_code", T.StringType(), metadata={"comment": "该字段采用值的实际来源通道编码；leqi/excel/te，定向查验票面纠正的字段为leqi_check"}),
        T.StructField("source_record_id", T.StringType(), metadata={"comment": "该字段采用值的实际来源记录标识；来源：被选用票头的source_record_id"}),
    ])), "票头字段级取值依据集合，用于追溯每个采用值来自哪条记录；来源：WF-B为已采用的非空字段生成field_sources；不能只记录整票主来源而隐藏补全来源"),
    ("identity_status", T.StringType(), "发票身份处理状态：CANDIDATE为匹配候选、CONFLICT为身份冲突、UNRESOLVED为未识别、NON_VAT为非增值税单独识别；来源：WF-B按票键、来源类别及身份差异判定；候选命中不等于同票已验真"),
    ("review_status", T.StringType(), "初次归并后的处理分流状态：NOT_REQUIRED无当前待办、AUTO_PENDING待自动查验、PENDING_INPUT待补参、MAPPING_PENDING待映射或核对；来源：WF-B按剩余问题和主来源判定；ELEMENT_MAPPING_REQUIRED属我方字典待适配，不参与本状态；不冒充最终人工复核结论，人工状态接入前禁止覆盖人工结果"),
    ("review_reasons", T.ArrayType(T.StringType()), "本次归并后仍待解决的关键问题原因码集合；来源：WF-B身份、字段完整性、要素及跨源比较检查；币种未知的数值差异不宣称已确认金额冲突"),
    ("dictionary_version", T.StringType(), "本记录采用的统一字段字典版本；来源：WF-B常量DICTIONARY_VERSION，当前invoice-business-v6；修改命名及语义须升级"),
    ("record_hash", T.StringType(), "DWD标准票头内容摘要，用于判断内容是否变化；来源：WF-B对标准内容生成SHA-256，排除加载时间；变化才更新"),
    ("loaded_at", T.TimestampType(), "DWD当前票头内容实际写入时间，不是来源事件时间；来源：WF-B current_timestamp，内容未变的重跑不更新"),
    ("linked_red_invoice_count", T.IntegerType(), "池内指向本蓝票的红字发票张数；仅蓝票且号码为20位数电号时有值，0=未见红字票，NULL=不适用（红字票、传统票号码跨代码会重号）；来源：WF-B按红字票referenced_blue_invoice_number关联推导，不改来源冲销标志"),
    ("linked_red_total_amount", T.DecimalType(18, 2), "池内指向本蓝票的红字发票价税合计绝对值之和；没有关联红字票为NULL；来源：WF-B汇总红字票total_amount"),
    ("reversal_derived_type", T.StringType(), "池内红字票推导的冲红类型：FULL红字金额合计覆盖蓝票、PARTIAL未覆盖、UNKNOWN蓝票金额缺失；无关联红字票为NULL；与来源状态、冲销标志并存，不覆盖来源原值"),
    ("source_invoice_key", T.StringType(), "主来源原始数电发票号码，未加工；来源：Excel CSTG source_header.e_invoice_no；乐企fphm、T&E invoice_number 在票键为20位数电号时取原值；传统票、老票为NULL"),
]

header_builder = (DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}").comment(DWD_HEADER_COMMENT))
for column_name, column_type, column_comment in DWD_HEADER_COLUMNS:
    header_builder = header_builder.addColumn(column_name, column_type, comment=column_comment)
header_builder.execute()

# 只追加明确允许的可空列，不删表、不改存量值；其余差异仍由下方结构校验停止
HEADER_ADDED_COLUMNS = ("linked_red_invoice_count", "linked_red_total_amount", "reversal_derived_type", "source_invoice_key")
existing_header_columns = set(spark.table(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}").columns)
for column_name, column_type, column_comment in DWD_HEADER_COLUMNS:
    if column_name in HEADER_ADDED_COLUMNS and column_name not in existing_header_columns:
        escaped = column_comment.replace("'", "''")
        spark.sql(f"ALTER TABLE {DWD_DB}.{DWD_INVOICE_HEADER_TBL} ADD COLUMNS "
            f"({column_name} {column_type.simpleString()} COMMENT '{escaped}')")
        print(f"DWD票头补列：{column_name}")

DWD_ITEM_COLUMNS = [
    ("invoice_id", T.StringType(), "本商品行所属发票的统一技术标识，用于关联票头；来源：WF-B归并生成的invoice_id；承接原模型inv_key关联职责"),
    ("source_system_code", T.StringType(), "本商品组的来源通道编码，取leqi/excel/te/leqi_check（定向查验票面）；来源：WF-B按实际输入赋值；各来源分别保留，不合并相加"),
    ("source_record_id", T.StringType(), "本商品组所属的来源发票记录标识；来源：三源CSTG source_record_id→source_record_id"),
    ("item_position", T.IntegerType(), "商品行在来源明细集合中的位置，用于保留合法相同行；来源：WF-B posexplode三源items生成，从0开始；不按内容去重"),
    ("line_number", T.StringType(), "发票商品明细的来源行号，不等于数组位置；来源：乐企xh/mxxh→CSTG items.xh、Excel/TE items.xh→line_number；原xh标准化，保留原行号"),
    ("item_name", T.StringType(), "本条商品或应税服务的名称；来源：乐企xmmc/mc→CSTG items.name、Excel/TE items.name→item_name"),
    ("specification", T.StringType(), "本条商品或服务的规格型号；来源：乐企ggxh→CSTG items.spec、Excel/TE items.spec→specification"),
    ("unit_of_measure", T.StringType(), "本条商品数量使用的计量单位；来源：乐企dw→CSTG items.unit、三源items.unit→unit_of_measure"),
    ("quantity", T.StringType(), "本条商品或服务的交易数量；来源：乐企fpjysl/sl→CSTG items.qty、三源items.qty→quantity；保留字符串精度"),
    ("unit_price", T.StringType(), "本条商品或服务的来源交易单价；来源：乐企fpjydj/dj→CSTG items.price、三源items.price→unit_price；保留来源精度，不猜含税口径"),
    ("tax_rate_expression", T.StringType(), "本条商品的来源税率或免税、不征税等税收表达；来源：乐企slv/sl1→CSTG items.rate、三源items.rate→tax_rate_expression；特殊表达不归零，跨源量纲未统一"),
    ("amount_excluding_tax", T.DecimalType(18, 2), "本条商品明细的不含税金额，不是整票合计；来源：乐企je→CSTG items.amount、三源items.amount→amount_excluding_tax"),
    ("tax_amount", T.DecimalType(18, 6), "本条商品明细的税额，不是整票合计税额；来源：三源items.tax；目标保留6位小数，不恢复来源已经损失的精度"),
    ("tax_classification_code", T.StringType(), "本条商品或服务的税收分类编码；来源：乐企sphfwssflhbbm/spbm→CSTG items.tax_code、三源items.tax_code→tax_classification_code；TE缺失不补造"),
    ("deduction_amount", T.StringType(), "本条商品明细的扣除金额；来源：乐企kce→CSTG items.kce、三源items.kce→deduction_amount；缺失不补零，保持来源字符串精度"),
    ("tax_rate_decimal", T.DecimalType(16, 6), "来源量纲明确的税率小数；来源：带百分号原文或乐企/TE已明确小数；Excel无单位数值不猜量纲，特殊表达留在原文"),
    ("total_amount", T.DecimalType(18, 2), "本商品行来源价税合计；来源：Excel items.source_line.total_amount；其他来源未提供留空，不反算"),
    ("discount_amount", T.DecimalType(18, 2), "本商品行来源折扣金额；来源：Excel items.source_line.discount_amount；不从负数金额猜折扣"),
    ("line_type", T.StringType(), "来源商品行类型；来源：Excel items.source_line.line_type；未知不推导"),
    ("special_business_type", T.StringType(), "来源商品行特定业务类型；来源：Excel items.source_line.special_business_type；不按名称猜测"),
    ("tax_classification_name", T.StringType(), "来源税收分类名称；来源：Excel items.source_line.tax_category_name；缺失不猜编码名称"),
    ("source_line_id", T.StringType(), "来源实际商品行身份；来源：TE items.invoice_line_id；Excel行号不冒充唯一身份"),
    ("is_discount_line", T.BooleanType(), "来源折扣行标志；来源：TE items.is_discount_line；其他来源未提供留空，不改行金额"),
    ("is_selected", T.BooleanType(), "本商品行是否属于当前选用的完整来源商品组；来源：WF-B按整组来源选择结果生成，true为选用、false为保留但未选用；不跨来源拼接商品行"),
    ("record_hash", T.StringType(), "本条标准商品内容摘要，用于判断内容是否变化；来源：WF-B对标准商品内容生成SHA-256，排除加载时间"),
    ("loaded_at", T.TimestampType(), "本条商品当前内容实际写入DWD的时间；来源：WF-B current_timestamp，内容未变的重跑不更新"),
]
item_builder = (DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWD_DB}.{DWD_INVOICE_ITEM_TBL}")
    .comment("财务域发票商品当前态：一来源引用一条实际商品；保留来源各组，is_selected标记当前选用组，不跨源求和"))
for column_name, column_type, column_comment in DWD_ITEM_COLUMNS:
    item_builder = item_builder.addColumn(column_name, column_type, comment=column_comment)
item_builder.execute()

DWD_ELEMENT_COLUMNS = [
    ("invoice_id", T.StringType(), "本业务要素所属发票的统一技术标识，用于关联票头；来源：WF-B归并生成的invoice_id；承接原模型inv_key关联职责"),
    ("source_system_code", T.StringType(), "本业务要素的来源通道编码，取leqi/excel/te/leqi_check；来源：WF-B按实际输入赋值；来源属性不混为同一编号空间"),
    ("source_record_id", T.StringType(), "本业务要素所属的来源发票记录标识；来源：三源CSTG source_record_id→source_record_id"),
    ("element_position", T.IntegerType(), "本业务子记录在来源展开结果中的连续位置；来源：WF-B按来源对象遍历生成，从0开始；原组位置和对象路径另列，不删除合法重复记录"),
    ("element_type", T.StringType(), "本记录所属的标准特定业务要素类型，如客运、货运或通行费；来源：乐企/Excel ext_json[].type经WF-B显式类型字典映射→element_type，Excel原组名来自business_attributes[].attribute_group；未知类型不猜译"),
    ("source_group_position", T.IntegerType(), "要素在来源ext_json集合中的原组位置；来源：JSON数组下标；多个子记录可属于同一组"),
    ("source_record_path", T.StringType(), "业务子记录在来源组data内的JSON Pointer路径；来源：实际对象及数组位置；不跨父子对象拼接或删除合法重复记录"),
    ("construction_service_location", T.StringType(), "建筑服务发生地；来源：乐企/Excel CSTG ext_json[].data中的jzfwfsd→construction_service_location；不适用或缺失留空"),
    ("construction_project_name", T.StringType(), "建筑项目名称；来源：乐企/Excel CSTG ext_json[].data中的jzxmmc→construction_project_name；不适用或缺失留空"),
    ("departure_location", T.StringType(), "运输业务起运地；来源：乐企/Excel CSTG ext_json[].data中的qyd→departure_location；不适用或缺失留空"),
    ("arrival_location", T.StringType(), "运输业务到达地；来源：乐企/Excel CSTG ext_json[].data中的ddd→arrival_location；不适用或缺失留空"),
    ("transport_vehicle_type", T.StringType(), "运输工具种类；来源：乐企/Excel CSTG ext_json[].data中的ysgjzl→transport_vehicle_type；保留来源表达，不猜类别"),
    ("transport_vehicle_number", T.StringType(), "运输工具牌号；来源：乐企/Excel CSTG ext_json[].data中的ysgjph→transport_vehicle_number；保持字符串，不补造号码"),
    ("transported_goods_name", T.StringType(), "运输货物名称，属于运输业务要素，不作为商品明细行；来源：乐企/Excel CSTG ext_json[].data中的yshwmc→transported_goods_name"),
    ("property_address", T.StringType(), "不动产坐落地址；来源：乐企/Excel CSTG ext_json[].data中的bdczldz→property_address；不适用或缺失留空"),
    ("vehicle_plate_number", T.StringType(), "通行业务车牌号码；来源：乐企/Excel CSTG ext_json[].data中的cphm→vehicle_plate_number；保持字符串，不与运输工具牌号混用"),
    ("passage_start_date", T.StringType(), "通行日期起始值；来源：乐企/Excel CSTG ext_json[].data中的txrqq→passage_start_date；保留来源字符串格式，不推断日期精度"),
    ("passage_end_date", T.StringType(), "通行日期截止值；来源：乐企/Excel CSTG ext_json[].data中的txrqz→passage_end_date；保留来源字符串格式，不推断日期精度"),
    ("other_attributes", T.MapType(T.StringType(), T.StringType()), "本要素对象中没有固定列的其余来源字段，键为来源字段标识符（如铁路车次cccc、航班号hbh），值为来源原值转字符串；来源：乐企/Excel CSTG ext_json[].data中未映射到固定列的叶子属性；字段含义见乐企归集能力说明文档附件一，文档未说明的字段保留原值不猜译；证件号码类键在上游入库时已清空"),
    ("unmapped_attribute_count", T.LongType(), "本要素无法处理的属性数：来源要素类型未登记、结构解析异常或Excel属性包络不完整，零表示叶子属性已全部落入固定列或other_attributes；来源：WF-B standardize_elements计数，解析异常记1"),
    ("is_selected", T.BooleanType(), "本业务要素是否属于当前选用的来源组；来源：WF-B按整组来源选择结果生成，true为选用、false为保留但未选用；只选同来源整组，不跨来源拼接"),
    ("record_hash", T.StringType(), "本条标准业务要素内容摘要，用于判断内容是否变化；来源：WF-B对标准业务要素内容生成SHA-256，排除加载时间"),
    ("loaded_at", T.TimestampType(), "本条业务要素当前内容实际写入DWD的时间；来源：WF-B current_timestamp，内容未变的重跑不更新"),
]
element_builder = (DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWD_DB}.{DWD_INVOICE_ELEMENT_TBL}")
    .comment("财务域发票业务要素当前态：按来源业务对象拆行，平铺已确认属性，其余叶子属性存入other_attributes；保留原组与对象路径，不复制来源JSON"))
for column_name, column_type, column_comment in DWD_ELEMENT_COLUMNS:
    element_builder = element_builder.addColumn(column_name, column_type, comment=column_comment)
element_builder.execute()

for table_name, columns in [
    (DWD_INVOICE_HEADER_TBL, DWD_HEADER_COLUMNS),
    (DWD_INVOICE_ITEM_TBL, DWD_ITEM_COLUMNS),
    (DWD_INVOICE_ELEMENT_TBL, DWD_ELEMENT_COLUMNS),
]:
    actual_schema = spark.table(f"{DWD_DB}.{table_name}").schema
    expected_schema = T.StructType([T.StructField(name, data_type) for name, data_type, _ in columns])
    if actual_schema.simpleString() != expected_schema.simpleString():
        raise ValueError(f"{table_name} 与统一字段字典不一致，停止，不自动迁移")
    for name, _, comment in columns:
        escaped_comment = comment.replace("'", "''")
        spark.sql(f"ALTER TABLE {DWD_DB}.{table_name} ALTER COLUMN {name} COMMENT '{escaped_comment}'")
print("DWD统一字段及映射备注就绪；未写业务数据")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 字段备注同步（单一事实源；ALTER 幂等，存量表同样生效）

# COMMAND ----------

FIELD_COMMENTS = {
    f"{STG_DB}.{LEQI_REC_TBL}": {
        "source_record_id": "幂等主键 INC:归集日:税号:票类:包号:包内序号，重拉覆盖同票",
        "fetch_mode": "采集方式：INCREMENTAL=日增量归集（预留 TARGETED=定向查验）",
        "nsrsbh": "查询主体税号（我方 14 主体之一，非票面买卖方）",
        "fplx": "查询票种代码（19 种，见 iih_ref_fplx）",
        "gjrq": "归集日 yyyyMMdd（T-1 开票数据）",
        "packageno": "分包号（单日单组合超 2000 张分包，从 1 起）",
        "packagecount": "该组合总包数（接口返回）",
        "query_request_id": "接口请求流水（预留，排障关联乐企侧日志）",
        "source_index": "票在包内的下标（从 0 起）",
        "payload_schema": "票面报文结构版本标记（乐企归集文档 V2.017）",
        "safe_payload": "敏感过滤后的票面 JSON（sanitize 处理：证件号置 NULL、备注内嵌号码打码）",
        "payload_hash": "safe_payload 的 SHA-256，变更检测用",
        "ingest_batch_id": "采集批次 WFA-归集日-随机8位",
        "received_at": "落库时间（UTC instant，会话时区显示 +08:00）",
        "record_status": "READY=可进标准化 / REVIEW=过滤器发现未知键敏感形态待人工定性",
        "safe_error_code": "过滤动作码：如 ID_VALUE_MASKED=证件形态值已置 NULL",
    },
    f"{STG_DB}.{INGEST_BATCH_TBL}": {
        "nsrsbh": "查询主体税号",
        "fplx": "查询票种代码",
        "gjrq": "归集日 yyyyMMdd",
        "packageno": "分包号",
        "status": "success=有数据 / empty=当日该组合无票 / failed=采集失败待补",
        "invoice_count": "该包落库票数",
        "retry_count": "重试次数（重跑同组合 +1）",
        "last_attempt_at": "最近一次尝试时间",
        "error_detail": "失败异常类型名（不含报文明细，防敏感回显）",
    },
    f"{STG_DB}.{ORG_REF_TBL}": {
        "nsrsbh": "主体税号（主键，14 家艺康中国关联公司）",
        "company_code": "SAP Company Code（客户公司信息附表，T&E/财务侧关联键）",
        "org_name": "主体名称",
        "sydwptbh": "乐企使用单位平台编号（接口 sydwptbh 参数，按税号一一对应）",
        "active_flag": "Y=参与每日采集 / N=暂停（扩面时逐家改 Y）",
    },
    f"{STG_DB}.{FPLX_REF_TBL}": {
        "fplx": "票种代码（乐企归集文档 V2.017 枚举 19 种）",
        "fplx_name": "票种官方名称",
    },
    f"{CSTG_DB}.{CSTG_LEQI_TBL}": {
        "invoice_key": "票键：数电票 fphm（20 位）/ 传统票 fpdm-fphm 拼接，全池查重主键",
        "invoice_no": "发票号码 fphm",
        "fpdm": "发票代码（仅传统票，数电票 NULL）",
        "fppz_dm": "发票票证代码（81→01 专票 / 82→02 普票 / 51→05 实证；传统票缺失待兑底映射）",
        "fplx": "采集票种代码（查询维度，≠票面 fppzDm）",
        "tdyslx_dm": "特定要素类型代码（医疗/旅客运输/建筑服务等场景标识）",
        "kprq": "开票日期",
        "is_blue": "蓝字标志（sflzfp/sflzfpbz 归一；10 类卷票无直接键暂 NULL）",
        "red_blue_ref": "红字对应的蓝字发票号码（红票关联）",
        "seller_nsrsbh": "销方税号（xsfnsrsbh/xsfsbh 归一；自然人代开=身份证号，客户口径保留）",
        "seller_name": "销方名称",
        "buyer_nsrsbh": "购方税号（gmfnsrsbh/gmfsbh 归一）",
        "buyer_name": "购方名称",
        "amount": "合计金额（不含税，hjje/je 归一）",
        "tax": "合计税额（hjse/se 归一）",
        "total": "价税合计 jshj（勾稽 amount+tax=total）",
        "remark": "备注 bz（自由文本已打码处理）",
        "items": "明细行数组（hwxx 跨票类键名归一：序号/名称/规格/单位/数量/单价/税率/金额/税额/税收分类编码/扣除额）",
        "ext_json": "特定要素集合 JSON [{type:要素名, data:原始内容}]（医疗/客运/通行费等 8 类）",
        "source_record_id": "溯源 STG 行主键",
        "gjrq": "归集日（同票重到刷为最新归集日）",
        "fetch_mode": "采集方式（继承 STG）",
        "query_nsrsbh": "采集时的查询主体税号",
        "payload_hash": "源报文哈希（继承 STG，变更覆盖判据）",
        "ingest_batch_id": "采集批次（继承 STG）",
        "cstg_loaded_at": "标准化落库时间",
    },
    f"{CSTG_DB}.{CSTG_EXCEL_TBL}": {
        "source_record_id": "来源invoice_identity_id，本层MERGE键，不是跨来源发票业务键",
        "invoice_key": "业务匹配键：数电规范号码或传统规范代码-号码；缺键保持NULL，冲突不自动合并",
        "invoice_no": "规范发票号码，优先数电号码，保留前导零",
        "fpdm": "规范发票代码，空串转NULL",
        "fppz_name": "来源票种名称invoice_type_name，保留原文",
        "fppz_dm": "来源票种代码invoice_type_code；缺失保持NULL，不按名称猜码",
        "invoice_source": "来源系统标识source_system，来源类型另见source_header.source_type",
        "invoice_status": "来源官方状态official_status，历史快照不等于当前业务占用状态",
        "is_positive": "按来源is_red归一：false为Y、true为N、未知为NULL，不按金额符号重判",
        "risk_level": "来源发票风险等级原值",
        "kprq": "开票日期issue_date，不作为乐企归集日期",
        "seller_nsrsbh": "销售方税号seller_tax_id，保留法定票面要素",
        "seller_name": "销售方名称seller_name",
        "buyer_nsrsbh": "购买方税号buyer_tax_id，不用所属实体税号补造",
        "buyer_name": "购买方名称buyer_name",
        "amount": "票头不含税金额amount_total，缺失保持NULL，不由明细合计补造",
        "tax": "票头税额tax_amount_total，缺失保持NULL",
        "total": "票头价税合计total_amount，不用明细合计覆盖",
        "remark": "净化后的业务备注；来源：srv.vw_invoice_query.remark；保留业务语义，不读取源端未净化备注",
        "special_biz_type": "明细特定业务类型去重后仅有一个值时取值；无值或多类型保持NULL",
        "items": "按来源身份聚合的商品明细集合，按行号及内容确定性排序；无明细为空数组，不伪造商品行",
        "ext_json": "业务属性兼容JSON集合：type取attribute_group、data为该属性JSON字符串；未读取属性时不作为完整依据",
        "entity_code": "来源票头所属实体代码，不等于已验证的购方主体归属",
        "source_header": "来源票头字段结构，保存服务视图当前已映射字段，不包含来源身份ID；不是独立票头表",
        "business_attributes": "按来源身份聚合的业务属性集合，独立于商品明细聚合；空数组需结合attributes_loaded判断是否已读取",
        "attributes_loaded": "本次是否读取业务属性；false表示不完整预览，不能据空集合断言无业务属性",
        "actual_line_count": "本次按来源身份实际关联的商品明细行数，无明细为0",
        "line_amount_sum": "关联商品明细不含税金额合计，仅用于对账，不覆盖票头金额；无明细为NULL",
        "line_tax_sum": "关联商品明细税额合计，仅用于对账；无明细为NULL",
        "line_total_sum": "关联商品明细价税合计，仅用于对账；无明细为NULL",
        "quality_issues": "本次标准化发现的问题码集合，如缺票键、来源票键冲突、缺明细或金额差异；不是税检结果",
        "normalization_version": "我方历史标准化规则版本，支持规则变更后重新加工",
        "record_hash": "标准内容SHA-256摘要，覆盖票头与排序后的集合，排除本次加载时间；变化时更新",
        "cstg_loaded_at": "本次内容写入CSTG的时间；内容未变的重跑不刷新，会话按北京时间显示",
        "seller_tax_id_context": "销方税号的来源分类；来源：srv.vw_invoice_query.seller_tax_id_context；保留原值，不作为验真结论",
        "seller_tax_id_masked": "用于查询展示的掩码销方税号；来源：srv.vw_invoice_query.seller_tax_id_masked；不用于精确关联、去重或补全真实税号",
    },
    f"{CSTG_DB}.{CSTG_TE_TBL}": {
        "source_record_id": "来源invoice_id及本层MERGE键，保留每次报销引用，不按发票业务键删重",
        "report_header_id": "来源报销头代理键，关联具体报销头，不按report_id随意丢掉头记录",
        "report_id": "关联报销头的业务单据号，允许多个头代理键拥有相同业务号",
        "invoice_key": "增值税票跨来源匹配候选键：数电号码或传统代码-号码；非增值税、未知或冲突不造通用键",
        "invoice_no": "规范发票号码，占位值及增值税票非法格式置NULL，合法前导零保留，安全来源原文可追溯",
        "invoice_code": "来源发票代码，保持字符串及前导零，空串置NULL",
        "fplx": "我方白名单映射的乐企19类票种代码，不是fppz_dm；非增值税或未知为NULL",
        "invoice_type_std": "标准票种名称或已识别的非增值税票据类型，未映射为UNKNOWN",
        "invoice_category_std": "增值税电子发票、增值税纸质发票、非增值税票据或UNKNOWN，不直接承载税检适用结论",
        "is_electronic": "来源电子票据标志，保留原值；矛盾另标问题，不把非增值税等同非电子",
        "invoice_date": "规范开票日期，1900占位、缺失或未来日期置NULL，安全来源原值保留",
        "seller_name": "安全处理后的销售方名称",
        "seller_tax_id": "销售方税号，法定票面要素保留，不按身份证形态误删",
        "buyer_name": "安全处理后的购买方名称",
        "buyer_tax_id": "购买方税号，缺失不以报销单位或调用方税号补造",
        "total_amount": "来源票头价税合计，保留合法0，不用费用匹配金额或商品合计覆盖",
        "tax_amount": "仅取来源subtotal_tax_amount合计税额，缺失保持NULL，不把单组商品税额当合计",
        "amount_excluding_tax": "仅取来源subtotal_amount合计不含税金额，缺失保持NULL，不冒用单组商品金额",
        "tax_rate_std": "标准税率小数或免税、不征税、出口零税率；缺失NULL、未知UNKNOWN，多税率以商品行判断",
        "traveler_name": "安全处理后的旅客姓名，按现行口径保留",
        "traveler_id_no": "旅客明文身份证置NULL，已经脱敏的值按当前口径保留，不视作全链路安全认证",
        "ocr_status_std": "我方六态白名单或UNKNOWN，需人工核对不当成验真通过",
        "ocr_confidence": "来源OCR置信度原数值及精度，量纲未确认，不自动除以100",
        "remark": "安全处理后的来源remarks，内嵌敏感号码打码",
        "currency_std": "明确映射的币种码如CNY，未知为UNKNOWN，不默认人民币或换算金额",
        "approval_status_std": "我方审批状态白名单，未知为UNKNOWN，安全原文见source_report",
        "payment_status_std": "我方付款状态白名单，统一已付款等表达，不等于发票占用状态",
        "receipt_status": "收单状态来源整数原值，当前实测0、1、2、4，其他值标异常，不猜业务含义",
        "items": "真实商品明细集合，独立聚合后连接票头，无明细为空数组，不用费用行伪造",
        "business_links": "每票真实费用匹配集合，多匹配保留，不直接一对多连接扩票头，不将匹配金额冒充票面",
        "source_invoice": "白名单来源票字段的安全JSON，保留原票种、候选单组金额、航空保险费等；不含二维码等不透明载荷",
        "source_report": "实际关联报销头的安全JSON，保留头修改时间、原始状态和金额，不按report_id擅自选版本",
        "source_created_at": "来源票头创建时间，仅供追溯，不单独用作子表变化的增量水位",
        "source_updated_at": "来源票头更新时间；头和商品费用变化另由安全JSON及摘要覆盖",
        "actual_line_count": "实际聚入该票的来源商品行数，无明细为0",
        "actual_match_count": "实际聚入该票的来源匹配关系条数，无匹配为0",
        "line_amount_sum": "商品金额部分合计，空值不补零；仅对账，不覆盖票头，须结合不完整行数",
        "line_tax_sum": "商品税额部分合计，空值不补零；不能把部分合计当完整票头税额",
        "line_incomplete_count": "商品金额或税额缺失的行数，大于0时不进行完整价税合计差异判断",
        "quality_issues": "归一与关联质量问题码，不是验真、税检或占用结果；缺商品可在DWD补全",
        "record_hash": "标准内容及安全来源JSON的SHA-256，覆盖头修改及子表回补，排除本次加载时间",
        "normalization_version": "我方TE字典及安全规则版本，规则升级可全量重新加工",
        "cstg_loaded_at": "本次内容实际写入时间，内容未变的重跑不刷新",
    },
}

spark.sql(f"COMMENT ON TABLE {CSTG_DB}.{CSTG_EXCEL_TBL} IS '{EXCEL_TABLE_COMMENT}'")
spark.sql(f"COMMENT ON TABLE {CSTG_DB}.{CSTG_TE_TBL} IS '{TE_TABLE_COMMENT}'")

for tbl, cols in FIELD_COMMENTS.items():
    for col, cmt in cols.items():
        spark.sql(f"ALTER TABLE {tbl} ALTER COLUMN {col} COMMENT '{cmt}'")  # 运维 DDL 例外
    print(f"备注同步: {tbl} {len(cols)} 列")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 参照数据（14 税号×19 票类；MERGE 幂等可反复执行）

# COMMAND ----------

# 首轮联调建议仅艺康中国 active_flag='Y'，跳通后再批量改 Y 扩面；
# company_code 来自客户《税号&Entity附表：公司信息.xlsx》，T&E/财务侧主体关联键
orgs = [
    ("91110105562060187F", "CN12", "艺康（中国）投资有限公司北京分公司", "174ba8fa83cf8cdbdf1c", "N"),
    ("91110105MA01XEA77W", "CN18", "纳尔科（中国）环保技术服务有限公司北京分公司", "174baa5dc947e76839de", "N"),
    ("91120000MA05K62P4G", "CN22", "艺康（中国）投资有限公司有害生物防治天津分公司", "1969c2dbceb03376a18d", "N"),
    ("91310000555933381E", "CN17", "纳尔科（中国）环保技术服务有限公司", "41a5ad2e1beb15b3fa3b", "N"),
    ("913100006958274416", "CN10", "艺康（中国）投资有限公司", "41a5ad2e1beb15b24bd5", "Y"),
    ("91320100793747402A", "CN57", "纳尔科工业服务（南京）有限公司", "43c3c8728610862809d8", "N"),
    ("91320400251013025T", "CN21", "江海环保有限公司", "43c3c87288cb03e49871", "N"),
    ("913205855502468226", "CN53", "艺康（太仓）科技有限公司", "43c3c87289b3d889c294", "N"),
    ("91330100MABYBURA3P", "CN30", "艺康（广州）化工有限公司杭州分公司", "45e1e3b6f036a375516a", "N"),
    ("91330800MAD6YNE46X", "CN19", "漂莱特（浙江）科技有限公司", "45e1e3b6f69473ebe871", "N"),
    ("9142000055974705X4", "CN14", "艺康（中国）投资有限公司武汉分公司", "58f0cb3df4da201db9f3", "N"),
    ("9144010156395772XE", "CN13", "艺康（中国）投资有限公司广州分公司", "5d2cff003e35ab99ecfe", "N"),
    ("91440116769513753E", "CN52", "艺康（广州）化工有限公司", "5d2cff003e35ab9c8390", "N"),
    ("91440300MA5HK4G70E", "CN32", "艺康（中国）投资有限公司深圳分公司", "5d3d43b9a007d41150db", "N"),
]

# 19 票类官方名称（乐企归集文档 V2.017 枚举）
fplxs = [
    ("01", "增值税专用发票"),
    ("02", "货物运输业增值税专用发票"),
    ("03", "机动车销售统一发票"),
    ("04", "增值税普通发票"),
    ("08", "增值税电子专用发票"),
    ("10", "增值税电子普通发票"),
    ("11", "卷式发票"),
    ("14", "通行费发票"),
    ("15", "二手车销售统一发票"),
    ("81", "电子发票（增值税专用发票）"),
    ("82", "电子发票（普通发票）"),
    ("85", "纸质发票（增值税专用发票）"),
    ("86", "纸质发票（普通发票）"),
    ("51", "电子发票（铁路电子客票）"),
    ("61", "电子发票（航空运输客票电子行程单）"),
    ("83", "机动车销售电子统一发票"),
    ("84", "二手车销售电子统一发票"),
    ("87", "纸质发票（机动车销售统一发票）"),
    ("88", "纸质发票（二手车销售统一发票）"),
]

# ref_org 种子只插不改：active_flag 是运行态开关（UPDATE 管理），重跑本脚本不得回刷
org_df = spark.createDataFrame(
    orgs, "nsrsbh STRING, company_code STRING, org_name STRING, sydwptbh STRING, active_flag STRING")
(DeltaTable.forName(spark, f"{STG_DB}.{ORG_REF_TBL}").alias("t")
    .merge(org_df.alias("s"), "t.nsrsbh = s.nsrsbh")
    .whenNotMatchedInsertAll()
    .execute())
merge_upsert(spark.createDataFrame(fplxs, "fplx STRING, fplx_name STRING"), f"{STG_DB}.{FPLX_REF_TBL}", ["fplx"])

display(spark.table(f"{STG_DB}.{ORG_REF_TBL}"))
display(spark.table(f"{STG_DB}.{FPLX_REF_TBL}"))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 运维视图：台账带主体/票种名称（星型 JOIN，不冗余进事实表）

# COMMAND ----------

spark.sql(f"""
CREATE OR REPLACE VIEW {STG_DB}.iih_ops_ingest_batch_v AS
SELECT b.gjrq, b.nsrsbh, o.org_name, o.company_code, b.fplx, f.fplx_name,
       b.packageno, b.status, b.invoice_count, b.retry_count, b.last_attempt_at, b.error_detail
FROM {STG_DB}.{INGEST_BATCH_TBL} b
LEFT JOIN {STG_DB}.{ORG_REF_TBL} o ON b.nsrsbh = o.nsrsbh
LEFT JOIN {STG_DB}.{FPLX_REF_TBL} f ON b.fplx = f.fplx
""")  # 运维 DDL 例外
print(f"视图就绪: {STG_DB}.iih_ops_ingest_batch_v")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. DWS 核心与税检/结果码参照
# MAGIC 本节建 iih_ref_tax_rule / iih_ref_result_code（客户附表A/B原文种子）、iih_invoice_summary（核心汇总表）及 WF-C 的
# MAGIC iih_occupy_request（请求通道，目标契约18列）/ iih_occupy_result（动作日志）。请求表精确重建会清空历史；POST/RELEASE/VOID 处理逻辑尚未实现。
# MAGIC 种子内容=《艺康发票池-税检规则与结果码.xlsx》原文转录，不是我方新拟规则；te_type/te_action 为 NULL 表示该规则对
# MAGIC T&E 轨道“不启用”（规则6、14），不是遗漏。

# COMMAND ----------

spark.sql(f"CREATE SCHEMA IF NOT EXISTS {DWS_DB}")

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWS_DB}.{REF_TAX_RULE_TBL}")
    .comment("税检规则14条双轨矩阵参照（附表A原文种子）：规则号、原文、双轨类型与处置；enabled=false的规则暂不计入税检完成判断")
    .addColumn("rule_no", T.IntegerType(), comment="规则号1-14")
    .addColumn("rule_text", T.StringType(), comment="税务检查规则原文")
    .addColumn("purchase_type", T.StringType(), comment="采购侧类型：block=禁止型 / warn=提示型")
    .addColumn("purchase_action", T.StringType(), comment="采购侧默认处置原文，如拒绝入账、Tax人工审核")
    .addColumn("te_type", T.StringType(), comment="T&E侧类型：block/warn；NULL=该规则对T&E不启用")
    .addColumn("te_action", T.StringType(), comment="T&E侧默认处置原文；NULL=不启用")
    .addColumn("enabled", T.BooleanType(), comment="是否参与本轮税检完成判断；规则1待税率参考表关联口径确认后启用")
    .execute())

(DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWS_DB}.{REF_RESULT_CODE_TBL}")
    .comment("查重/验真/税检统一结果码参照（附表B原文种子），对外接口返回码以本表为准")
    .addColumn("code", T.IntegerType(), comment="结果码，-1/0/1/2/3/4")
    .addColumn("status_name", T.StringType(), comment="数据状态原文，如验真失败、税查警示")
    .addColumn("meaning", T.StringType(), comment="结果含义原文")
    .addColumn("nature", T.StringType(), comment="性质原文，如验真否定意见、税检提示意见")
    .addColumn("purchase_action", T.StringType(), comment="采购端操作原文")
    .addColumn("te_action", T.StringType(), comment="T&E操作原文；—=不适用")
    .execute())

tax_rules = [
    (1, "税收分类编码与税率/征收率匹配校验", "block", "拒绝入账", "warn", "仅前端展示", True),
    (2, "购方名称与税号同机构信息一致", "block", "拒绝入账", "warn", "仅前端展示", True),
    (3, "品名不得仅为\"办公用品/服务费\"", "block", "拒绝入账", "warn", "仅前端展示", True),
    (4, "品名不得仅为英语、须含汉字", "block", "拒绝入账", "warn", "仅前端展示", True),
    (5, "单位为空或\"批/批次/P\"（服务发票豁免）", "block", "拒绝入账", "warn", "仅前端展示", True),
    (6, "单位为\"套\"需补充支持性文件", "warn", "Tax人工审核", None, None, True),
    (7, "建筑服务发票备注：项目地址与名称", "warn", "Tax人工审核", "warn", "仅前端展示", True),
    (8, "货物运输发票备注：起运地/到达地/车种车号/货物", "warn", "Tax人工审核", "warn", "仅前端展示", True),
    (9, "销售不动产发票备注：详细地址", "warn", "Tax人工审核", "warn", "仅前端展示", True),
    (10, "出租不动产发票备注：详细地址", "warn", "Tax人工审核", "warn", "仅前端展示", True),
    (11, "差额征税发票备注\"差额征税\"字样", "warn", "拒绝入账", "warn", "仅前端展示", True),
    (12, "预付卡发票：提示提交消费证明", "warn", "Tax审核·补资料", "warn", "仅前端展示", True),
    (13, "代开代扣代缴及个税字样：提示个税完税证明", "warn", "Tax审核·补资料", "warn", "仅前端展示", True),
    (14, "品名含\"佣金\"：提示提交计算表", "warn", "Tax人工审核", None, None, True),
]
merge_upsert(spark.createDataFrame(tax_rules,
    "rule_no INT, rule_text STRING, purchase_type STRING, purchase_action STRING, te_type STRING, te_action STRING, enabled BOOLEAN"),
    f"{DWS_DB}.{REF_TAX_RULE_TBL}", ["rule_no"])

result_codes = [
    (0, "查验成功", "查重、验真、税务检查全部通过", "查验通过", "查验税检通过", "查验税检通过"),
    (-1, "查验处理中", "乐企接口异常（504/连接不通/系统异常）：不当场返回错误码，每小时重试、持续24h", "接口异常", "开发介入", "开发介入"),
    (1, "验真失败", "24h超期仍查无此票 / 01失败 / 02查无 / 03查验不一致 / 04非本单位开具取得 / 文件破损或OCR校验失败 / 红冲或作废", "验真否定意见", "待AP介入", "—"),
    (2, "数据重复", "发票重复：已被其他申请单占用（占用来源-申请单ID-发票ID/报销单ID）", "查重否定意见", "拒绝入账 rejected", "—"),
    (3, "税查失败", "禁止型触发规则项（规则见iih_ref_tax_rule）", "税检否定意见", "拒绝入账 rejected", "无"),
    (4, "税查警示", "提示型触发规则项（规则见iih_ref_tax_rule）", "税检提示意见", "待Tax核查", "—"),
]
merge_upsert(spark.createDataFrame(result_codes,
    "code INT, status_name STRING, meaning STRING, nature STRING, purchase_action STRING, te_action STRING"),
    f"{DWS_DB}.{REF_RESULT_CODE_TBL}", ["code"])
print("税检规则/结果码参照就绪")

# COMMAND ----------

# MAGIC %md
# MAGIC ### DWS 核心汇总表（当前态；下游优先读本表，完整来源明细经invoice_id回查DWD）

# COMMAND ----------

DWS_ITEM_TYPE = T.StructType([
    T.StructField("item_name", T.StringType(), metadata={"comment": "商品或服务名称；来源：DWD选用商品组item_name"}),
    T.StructField("unit_of_measure", T.StringType(), metadata={"comment": "计量单位；来源：DWD unit_of_measure"}),
    T.StructField("quantity", T.StringType(), metadata={"comment": "交易数量，保留来源精度；来源：DWD quantity"}),
    T.StructField("unit_price", T.StringType(), metadata={"comment": "交易单价，保留来源精度；来源：DWD unit_price"}),
    T.StructField("tax_classification_code", T.StringType(), metadata={"comment": "税收分类编码；来源：DWD tax_classification_code"}),
    T.StructField("tax_rate_expression", T.StringType(), metadata={"comment": "来源税率原文表达，含免税/不征税等特殊表达；来源：DWD tax_rate_expression"}),
    T.StructField("tax_rate_decimal", T.DecimalType(16, 6), metadata={"comment": "量纲明确的税率小数；来源：DWD tax_rate_decimal，量纲不明不填"}),
    T.StructField("amount_excluding_tax", T.DecimalType(18, 2), metadata={"comment": "本行不含税金额；来源：DWD amount_excluding_tax"}),
    T.StructField("tax_amount", T.DecimalType(18, 6), metadata={"comment": "本行税额；来源：DWD tax_amount"}),
    T.StructField("deduction_amount", T.StringType(), metadata={"comment": "扣除金额，保留来源精度；来源：DWD deduction_amount"}),
])
DWS_ELEMENT_TYPE = T.StructType([
    T.StructField("element_type", T.StringType(), metadata={"comment": "标准业务要素类型；来源：DWD element_type"}),
    T.StructField("construction_service_location", T.StringType(), metadata={"comment": "建筑服务发生地；来源：DWD同名字段"}),
    T.StructField("construction_project_name", T.StringType(), metadata={"comment": "建筑项目名称；来源：DWD同名字段"}),
    T.StructField("departure_location", T.StringType(), metadata={"comment": "起运地；来源：DWD同名字段"}),
    T.StructField("arrival_location", T.StringType(), metadata={"comment": "到达地；来源：DWD同名字段"}),
    T.StructField("transport_vehicle_type", T.StringType(), metadata={"comment": "运输工具种类；来源：DWD同名字段"}),
    T.StructField("transport_vehicle_number", T.StringType(), metadata={"comment": "运输工具牌号；来源：DWD同名字段"}),
    T.StructField("transported_goods_name", T.StringType(), metadata={"comment": "运输货物名称；来源：DWD同名字段"}),
    T.StructField("property_address", T.StringType(), metadata={"comment": "不动产坐落地址；当前口径下销售与出租共用同一要素组，见DWS建表本节说明；来源：DWD同名字段"}),
    T.StructField("vehicle_plate_number", T.StringType(), metadata={"comment": "通行业务车牌号码；来源：DWD同名字段"}),
    T.StructField("passage_start_date", T.StringType(), metadata={"comment": "通行日期起始值，保留来源字符串格式；来源：DWD同名字段"}),
    T.StructField("passage_end_date", T.StringType(), metadata={"comment": "通行日期截止值，保留来源字符串格式；来源：DWD同名字段"}),
])
DWS_TAX_RESULT_TYPE = T.StructType([
    T.StructField("rule_no", T.IntegerType(), metadata={"comment": "规则号1-14"}),
    T.StructField("track", T.StringType(), metadata={"comment": "业务轨道：purchase/te，分别表达不合并成一个可用布尔值"}),
    T.StructField("execution_status", T.StringType(), metadata={"comment": "triggered/not_triggered/not_applicable/data_insufficient/pending_confirmation/error；完成条件由tax_status_*承载"}),
    T.StructField("action", T.StringType(), metadata={"comment": "ALLOW/WARN/BLOCK/UNKNOWN；not_applicable为NULL，提示项不自动等于禁止"}),
    T.StructField("reason_code", T.StringType(), metadata={"comment": "稳定技术原因码，与业务结果码分开"}),
    T.StructField("reason", T.StringType(), metadata={"comment": "安全原因说明，模板化描述"}),
    T.StructField("evidence_json", T.StringType(), metadata={"comment": "安全判定依据，仅业务必需的允许值，不复制未过滤来源报文"}),
])

DWS_SUMMARY_COMMENT = ("发票核心汇总：一票一行，承载当前票面、选用明细/要素、验真、双轨税检及当前占用，是当前业务结果的统一来源；"
    "下游不依赖独立命中/流水表，完整来源明细按invoice_id回查DWD三表；occupancy_*仅WF-C受控更新，本表写入方不得覆盖")
DWS_SUMMARY_COLUMNS = [
    ("invoice_id", T.StringType(), "统一技术标识，等于DWD invoice_id，用于回查完整票面/明细/要素"),
    ("invoice_key", T.StringType(), "跨来源匹配候选键；来源：DWD invoice_key"),
    ("invoice_number", T.StringType(), "发票号码；来源：DWD invoice_number"),
    ("invoice_code", T.StringType(), "发票代码；来源：DWD invoice_code"),
    ("invoice_date", T.DateType(), "开票日期；来源：DWD invoice_date"),
    ("invoice_query_type_code", T.StringType(), "乐企19类发票查询类型代码；来源：DWD invoice_query_type_code；当前税检适用范围判定依据，见本脚本税检规则注释"),
    ("invoice_document_type_code", T.StringType(), "发票票面票证类型代码；来源：DWD invoice_document_type_code"),
    ("invoice_type_name", T.StringType(), "票种业务名称；来源：DWD invoice_type_name"),
    ("is_blue_invoice", T.BooleanType(), "蓝字发票标志；来源：DWD is_blue_invoice"),
    ("seller_tax_id", T.StringType(), "销售方纳税人识别号；来源：DWD seller_tax_id"),
    ("seller_name", T.StringType(), "销售方名称；来源：DWD seller_name"),
    ("buyer_tax_id", T.StringType(), "购买方纳税人识别号；来源：DWD buyer_tax_id"),
    ("buyer_name", T.StringType(), "购买方名称；来源：DWD buyer_name"),
    ("amount_excluding_tax", T.DecimalType(18, 2), "整票不含税金额；来源：DWD amount_excluding_tax"),
    ("tax_amount", T.DecimalType(18, 2), "整票税额；来源：DWD tax_amount"),
    ("total_amount", T.DecimalType(18, 2), "整票价税合计；来源：DWD total_amount"),
    ("currency_code", T.StringType(), "币种代码；来源：DWD currency_code"),
    ("remarks", T.StringType(), "安全备注；来源：DWD remarks"),
    ("company_code", T.StringType(), "购方所属公司代码；来源：DWD company_code"),
    ("company_mapping_status", T.StringType(), "公司归属映射状态；来源：DWD company_mapping_status"),
    ("official_invoice_status_code", T.StringType(), "乐企状态链发票状态代码；来源：DWD official_invoice_status_code；未刷新留空不默认正常"),
    ("official_abnormal_status", T.StringType(), "官方异常凭证状态；来源：DWD official_abnormal_status"),
    ("red_lock_flag", T.StringType(), "红字锁定标识；来源：DWD red_lock_flag"),
    ("official_status_checked_at", T.TimestampType(), "官方状态快照查询时间；来源：DWD official_status_checked_at"),
    ("items", T.ArrayType(DWS_ITEM_TYPE), "当前选用商品明细集合（is_selected=true子集，税检/展示必需字段）；完整明细含全部来源组见DWD iih_invoice_item"),
    ("business_elements", T.ArrayType(DWS_ELEMENT_TYPE), "当前选用业务要素集合（is_selected=true子集）；完整要素含全部来源组见DWD iih_invoice_ext"),
    ("verify_status", T.StringType(), "验真状态；来源：DWD verify_status，原样透传，本表不重新判定"),
    ("verify_basis", T.StringType(), "验真依据；来源：DWD verify_basis"),
    ("verify_evidence_source", T.StringType(), "验真证据来源通道；来源：DWD verify_evidence_source"),
    ("verify_evidence_loaded_at", T.TimestampType(), "验真证据取得时间；来源：DWD verify_evidence_loaded_at"),
    ("duplicate_status", T.StringType(), "业务查重结果；来源：DWD duplicate_status，原样透传"),
    ("duplicate_report_numbers", T.ArrayType(T.StringType()), "关联去重报销单号；来源：DWD duplicate_report_numbers"),
    ("tax_status_purchase", T.StringType(), "采购侧税检完成状态：NOT_CHECKED/NOT_APPLICABLE(客户口径不参与税检，如数电纸质发票)/COMPLETED/INCOMPLETE(待业务确认)/DATA_INSUFFICIENT(源头或参考数据缺失)/ERROR(程序异常或来源未知)"),
    ("tax_status_te", T.StringType(), "T&E侧税检完成状态：取值同采购侧；与采购侧独立判断"),
    ("tax_flag_purchase", T.StringType(), "采购侧税检结论：ALLOW/WARN/BLOCK/UNKNOWN"),
    ("tax_flag_te", T.StringType(), "T&E侧税检结论：ALLOW/WARN/BLOCK/UNKNOWN"),
    ("tax_results", T.ArrayType(DWS_TAX_RESULT_TYPE), "14条规则双轨逐条结果；保留全部已评估规则，不从空集合推定检查通过"),
    ("tax_checked_at", T.TimestampType(), "本次税检执行时间"),
    ("rule_version", T.StringType(), "本次采用的iih_ref_tax_rule内容摘要版本"),
    ("tax_reference_version", T.StringType(), "本次采用的税收分类编码税率参考表Delta快照版本；规则1依赖，关联口径未完全确认前仅记录版本不代表已验收"),
    ("tax_input_hash", T.StringType(), "本次税检票面依据摘要，内容变化需重新核验"),
    ("occupancy_status", T.StringType(), "当前占用状态：UNKNOWN/FREE/OCCUPIED；本脚本仅在首次创建时置FREE，之后永不覆盖，由WF-C受控更新"),
    ("occupy_source", T.StringType(), "占用业务系统；WF-C写入"),
    ("occupy_doc_id", T.StringType(), "占用业务单据；WF-C写入"),
    ("occupy_request_id", T.StringType(), "取得占用的请求关联；WF-C写入"),
    ("occupied_at", T.TimestampType(), "占用提交时间；WF-C写入"),
    ("occupancy_version", T.LongType(), "占用变更序号；WF-C写入"),
    ("occupancy_event_id", T.StringType(), "本次占用日志关联；WF-C写入"),
    ("completeness", T.IntegerType(), "票面完整度；来源：DWD completeness，原样透传"),
    ("publication_status", T.StringType(), "处理发布状态：PROCESSING/READY/FAILED；READY不等于业务允许，仍看轨道税检和占用"),
    ("data_version", T.StringType(), "本次汇总内容版本摘要，排除占用与技术时间"),
    ("etl_batch_id", T.StringType(), "本次处理批次标识"),
    ("published_at", T.TimestampType(), "本版发布时间"),
    ("created_at", T.TimestampType(), "首次入核心时间；后续更新不重置"),
    ("updated_at", T.TimestampType(), "当前记录更新时间"),
    ("is_deleted", T.BooleanType(), "受控失效标记；本脚本不主动置真"),
    ("record_hash", T.StringType(), "本记录内容摘要（排除occupancy_*与管理时间戳），用于判断是否需要更新"),
    ("source_invoice_key", T.StringType(), "主来源原始数电发票号码，未加工；来源：DWD票头 source_invoice_key原样透传"),
    # WF-C 目标契约新增状态列（追加在末尾，兼容已存在表的 ADD COLUMNS 迁移）
    ("posting_status", T.StringType(), "当前确认状态：NOT_POSTED未确认/POSTED已确认/UNKNOWN历史未对齐；T&E表示审批确认，不强制存在凭证"),
    ("voucher_no", T.StringType(), "当前凭证号原文；来自本周期成功POST，允许连接符拼接多号；释放后NULL"),
    ("posting_date", T.DateType(), "当前入账日期；来自本周期POST，T&E未提交则NULL，释放后NULL"),
    ("approval_result", T.StringType(), "当前T&E审核结果；本周期成功POST为APPROVED，释放后NULL"),
    ("approval_time", T.TimestampType(), "当前T&E审批时间；原表审批时间原样提交，释放后NULL"),
    ("invalid_status", T.StringType(), "受控作废状态：ACTIVE未作废/VOID作废终态；区别于官方原始状态"),
    ("invalid_reason_code", T.StringType(), "作废或冲红类别：VOIDED_BY_SOURCE/RED_REVERSED_BY_SOURCE"),
    ("invalidated_at", T.TimestampType(), "受控作废提交时间；由WF-C成功提交时记录，不虚构业务生效时间"),
    ("invalid_event_id", T.StringType(), "作废事件ID；追溯作废回执，不隐式释放占用"),
]
summary_builder = (DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}").comment(DWS_SUMMARY_COMMENT))
for column_name, column_type, column_comment in DWS_SUMMARY_COLUMNS:
    summary_builder = summary_builder.addColumn(column_name, column_type, comment=column_comment)
summary_builder.execute()

# 已存在表补列（追加在末尾，与 DWS_SUMMARY_COLUMNS 尾部一致）；不删表、不改存量值
SUMMARY_ADDED_COLUMNS = ("posting_status", "voucher_no", "posting_date", "approval_result", "approval_time",
                         "invalid_status", "invalid_reason_code", "invalidated_at", "invalid_event_id")
existing_summary_columns = set(spark.table(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}").columns)
for column_name, column_type, column_comment in DWS_SUMMARY_COLUMNS:
    if column_name in SUMMARY_ADDED_COLUMNS and column_name not in existing_summary_columns:
        escaped = column_comment.replace("'", "''")
        spark.sql(f"ALTER TABLE {DWS_DB}.{INVOICE_SUMMARY_TBL} ADD COLUMNS "
                  f"({column_name} {column_type.simpleString()} COMMENT '{escaped}')")
        print(f"汇总补列：{column_name}")

actual_summary_schema = spark.table(f"{DWS_DB}.{INVOICE_SUMMARY_TBL}").schema
expected_summary_schema = T.StructType([T.StructField(name, data_type) for name, data_type, _ in DWS_SUMMARY_COLUMNS])
if actual_summary_schema.simpleString() != expected_summary_schema.simpleString():
    raise ValueError("iih_invoice_summary 与统一字段字典不一致，停止，不自动迁移")
for name, _, comment in DWS_SUMMARY_COLUMNS:
    escaped_comment = comment.replace("'", "''")
    spark.sql(f"ALTER TABLE {DWS_DB}.{INVOICE_SUMMARY_TBL} ALTER COLUMN {name} COMMENT '{escaped_comment}'")
print("DWS核心汇总表就绪；未写业务数据")

# COMMAND ----------

# MAGIC %md
# MAGIC ### WF-C 占用请求表 / 动作日志表
# MAGIC 请求表目标契约18列：入口写16列（含 operation_type/source_event_id/expected_occupancy_event_id 等），WF-C 回填 row_status/processed_at/processed_by_run_id；
# MAGIC invoice_id 是来源业务发票ID，不是全池ID。请求表精确重建会清空历史；日志表只增不改，event_id+log_phase 逻辑唯一。
# MAGIC Unity Catalog 无列级写权限，不得给不可信调用方直接 MODIFY；须经受控入口追加请求。

# COMMAND ----------

WFC_REQUEST_COLUMNS = [
    ("request_id", T.StringType(), "请求批次号；全部动作必填，一批可多票，不是逐行幂等键"),
    ("source_system", T.StringType(), "来源系统；全部动作必填；TE已有，DIRECT/INDIRECT/AGENCY为示例编码，不是已冻结客户码"),
    ("doc_id", T.StringType(), "原占用归属ID；T&E承载report_id，其他业务用单据ID或原ACQUIRE的request_id；后续POST/RELEASE原样回填"),
    ("voucher_no", T.StringType(), "凭证号（支持原拼接文本）；直采/间采/代理费POST必填，T&E为NULL"),
    ("invoice_no", T.StringType(), "标准发票号码；全部动作必填；禁止数值类型和科学计数法"),
    ("invoice_code", T.StringType(), "标准发票代码；传统票必填，20位数电票NULL"),
    ("invoice_id", T.StringType(), "来源业务发票ID；直采/间采为SharePoint内部发票ID，T&E/代理费不强制；非pool_invoice_id"),
    ("submitted_at", T.TimestampType(), "首次提交时间；全部动作必填，业务重试原样复用，不重新取current_timestamp"),
    ("operation_type", T.StringType(), "操作类型：ACQUIRE占用/POST确认/RELEASE释放/VOID作废；新行必填，未知拒绝"),
    ("source_event_id", T.StringType(), "逐行来源动作ID；source_system+source_event_id唯一标识一个请求项，不可跨票/跨动作/跨凭证行复用"),
    ("expected_occupancy_event_id", T.StringType(), "本次占用回执标识；POST/RELEASE必填，原ACQUIRE成功回执result_occupancy_event_id原样回填；ACQUIRE/VOID为NULL"),
    ("operation_reason_code", T.StringType(), "操作原因码；RELEASE/VOID必填，ACQUIRE/POST为NULL"),
    ("approval_result", T.StringType(), "T&E审批确认；T&E POST必填APPROVED，拒绝走RELEASE；其他动作为NULL"),
    ("approval_time", T.TimestampType(), "T&E审批时间；T&E POST必填，其他业务NULL"),
    ("posting_date", T.DateType(), "凭证记账日；凭证型POST必填，T&E无凭证NULL"),
    ("row_status", T.StringType(), "逐行处理状态；业务首次写PENDING，其后仅WF-C修改"),
    ("processed_at", T.TimestampType(), "处理确认时间；业务不填，PENDING为NULL"),
    ("processed_by_run_id", T.StringType(), "处理Run ID；业务不填，排障用，不作幂等键"),
]
WFC_LOG_COLUMNS = [
    ("request_batch_id", T.StringType(), "对应请求批次"),
    ("inv_key", T.StringType(), "统一发票键"),
    ("is_occupied", T.BooleanType(), "批次口径占用状态"),
    ("occupy_source", T.StringType(), "占用来源"),
    ("occupy_doc_id", T.StringType(), "占用单据号"),
    ("source_status_time", T.TimestampType(), "占用源状态最后更新时间"),
    ("decided_at", T.TimestampType(), "判定时点"),
    ("evidence_status", T.StringType(), "证据状态：complete/incomplete/conflict/pending"),
    ("conflict_detail", T.StringType(), "多重占用明细"),
    ("event_id", T.StringType(), "稳定占用事件标识；同动作重试沿用"),
    ("log_phase", T.StringType(), "留痕阶段：INTENT/OUTCOME"),
    ("request_source", T.StringType(), "申请业务系统"),
    ("request_doc_id", T.StringType(), "申请业务单据"),
    ("request_item_id", T.StringType(), "本次请求项"),
    ("action_type", T.StringType(), "动作类型：本期仅ACQUIRE"),
    ("action_result", T.StringType(), "动作结果：REQUESTED/ACQUIRED/CONFLICT等"),
    ("before_state_json", T.StringType(), "安全变更前占用状态"),
    ("after_state_json", T.StringType(), "安全变更后占用状态；确认提交才记录"),
    ("actor_id", T.StringType(), "受控执行身份"),
    ("run_id", T.StringType(), "作业运行标识，不作业务幂等键"),
    ("reason_code", T.StringType(), "稳定原因码"),
    ("related_inv_key", T.StringType(), "身份纠正关联键；本期不使用"),
    ("request_hash", T.StringType(), "请求内容摘要；用于识别同请求项被篡改"),
    ("decision_json", T.StringType(), "当时判定结果，重放时直接复用"),
    ("data_version", T.StringType(), "判定时核心汇总版本"),
]
# 请求表：目标契约18列，精确重建（会清空现有请求历史，须在业务低峰执行）
spark.sql(f"DROP VIEW IF EXISTS {DWS_DB}.v_invoice_occupy_receipt")  # 运维 DDL 例外
request_builder = (DeltaTable.createOrReplace(spark)
    .tableName(f"{DWS_DB}.{OCCUPY_REQUEST_TBL}")
    .comment("WF-C占用请求通道（目标契约18列）：入口写16列，WF-C回填2列；释放后请求历史仍保留"))
for column_name, column_type, column_comment in WFC_REQUEST_COLUMNS:
    request_builder = request_builder.addColumn(column_name, column_type, comment=column_comment)
request_builder.execute()
expected_request_schema = T.StructType([T.StructField(name, data_type) for name, data_type, _ in WFC_REQUEST_COLUMNS])
if spark.table(f"{DWS_DB}.{OCCUPY_REQUEST_TBL}").schema.simpleString() != expected_request_schema.simpleString():
    raise ValueError(f"{OCCUPY_REQUEST_TBL} 与字段字典不一致，停止")
for column_name, _, column_comment in WFC_REQUEST_COLUMNS:
    spark.sql(f"ALTER TABLE {DWS_DB}.{OCCUPY_REQUEST_TBL} ALTER COLUMN {column_name} COMMENT '{column_comment.replace(chr(39), chr(39) * 2)}'")

# 动作日志表：只增不改，保持幂等
log_builder = (DeltaTable.createIfNotExists(spark)
    .tableName(f"{DWS_DB}.{OCCUPY_RESULT_TBL}")
    .comment("WF-C占用动作日志：只增不改，event_id+log_phase逻辑唯一；INTENT固定请求摘要，OUTCOME确认提交后记录"))
for column_name, column_type, column_comment in WFC_LOG_COLUMNS:
    log_builder = log_builder.addColumn(column_name, column_type, comment=column_comment)
log_builder.execute()
expected_log_schema = T.StructType([T.StructField(name, data_type) for name, data_type, _ in WFC_LOG_COLUMNS])
if spark.table(f"{DWS_DB}.{OCCUPY_RESULT_TBL}").schema.simpleString() != expected_log_schema.simpleString():
    raise ValueError(f"{OCCUPY_RESULT_TBL} 与字段字典不一致，停止，不自动迁移")
for column_name, _, column_comment in WFC_LOG_COLUMNS:
    spark.sql(f"ALTER TABLE {DWS_DB}.{OCCUPY_RESULT_TBL} ALTER COLUMN {column_name} COMMENT '{column_comment.replace(chr(39), chr(39) * 2)}'")

spark.sql(f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_occupancy_reconcile AS
SELECT coalesce(s.invoice_key, a.inv_key) AS invoice_key,
       s.occupancy_event_id, a.event_id AS audit_event_id,
       CASE WHEN s.occupancy_event_id IS NULL THEN 'AUDIT_WITHOUT_CURRENT_OCCUPANCY'
            WHEN a.event_id IS NULL THEN 'OCCUPANCY_WITHOUT_OUTCOME'
            WHEN NOT (s.occupy_source <=> a.occupy_source) OR NOT (s.occupy_doc_id <=> a.occupy_doc_id)
                 OR NOT (s.occupy_request_id <=> a.request_batch_id) THEN 'OWNER_MISMATCH'
            ELSE 'MATCHED' END AS reconciliation_status
FROM (SELECT invoice_key, occupancy_event_id, occupy_source, occupy_doc_id, occupy_request_id
      FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} WHERE occupancy_status = 'OCCUPIED') s
FULL OUTER JOIN (SELECT inv_key, event_id, occupy_source, occupy_doc_id, request_batch_id
                 FROM {DWS_DB}.{OCCUPY_RESULT_TBL}
                 WHERE log_phase = 'OUTCOME' AND action_result = 'ACQUIRED') a
ON s.occupancy_event_id = a.event_id
""")  # 运维 DDL 例外
spark.sql(f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_occupied_abnormal AS
SELECT s.invoice_id, s.invoice_key, s.company_code, s.official_invoice_status_code, s.official_abnormal_status,
       s.red_lock_flag, h.official_invoice_status AS source_invoice_status, h.is_void, h.is_reversed,
       s.occupy_source, s.occupy_doc_id, s.occupied_at, s.occupancy_event_id
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
WHERE s.occupancy_status = 'OCCUPIED'
  AND (s.official_invoice_status_code IN ('2', '3', '7', '8') OR s.is_blue_invoice = false
       OR s.official_abnormal_status IN ('02', '03') OR s.red_lock_flag = 'Y'
       OR h.is_void = true OR h.is_reversed = true OR h.linked_red_invoice_count > 0)
""")  # 运维 DDL 例外
print("WF-C请求/日志表与对账视图就绪；未占用任何发票")

# COMMAND ----------

# MAGIC %md
# MAGIC ### 业务预查 / 占用回执只读视图
# MAGIC - 单独执行本节时，先运行下面的 Constants 加载单元，再运行视图代码；远端 Constants 须同步为最新版。
# MAGIC - 不维护调用方、身份、CN或业务类型白名单；视图不按 current_user() 或来源限制读取范围。此处不授予任何权限。
# MAGIC - 视图不读取 WF-C 的税检跳过开关，不选定单一轨道；WF-C 运行策略只在其 Notebook 开头配置。
# MAGIC - v_invoice_precheck：一票一行，返回票面、双轨税检、可申请性与原因；Y 仅为快照，最终以 WF-C 提交回执为准。
# MAGIC   usable/unusable_reasons 仅反映不含税检的基础门槛；usable_purchase/te 与 unusable_reasons_purchase/te 分别包含对应轨道的税检门槛。
# MAGIC   pool_invoice_id 是池内标识，不能填进占用请求 invoice_id（后者是业务端自己的行号）。
# MAGIC - v_invoice_occupy_receipt：返回请求和回执，不自动过滤来源；业务端按 source_system+request_id 查所需回执。
# MAGIC - 对外仅授予上述视图 SELECT 和共享 Job 必需的触发权限；请求追加走受控入口，不授予核心表/请求表 MODIFY。

# COMMAND ----------

# MAGIC %run ../include/Constants

# COMMAND ----------

spark.catalog.setCurrentCatalog(CDP_CAT)


def build_wfc_read_view_sql(status_policy):
    def literal(value):
        return f"decode(unhex('{value.encode('utf-8').hex()}'), 'UTF-8')"

    def policy_values(name):
        values = status_policy.get(name, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
            raise ValueError(f"官方状态策略 {name} 必须为非空字符串列表")
        return ", ".join(literal(value) for value in values) or "NULL"

    require_confirmed = status_policy.get("require_confirmed", False)
    if not isinstance(require_confirmed, bool):
        raise ValueError("require_confirmed 必须为布尔值")

    precheck = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_precheck AS
WITH facts AS (
SELECT s.*,
       h.invoice_datetime,
       h.verify_evidence_record_id,
       h.verify_input_hash,
       h.official_status_source,
       h.official_status_record_id,
       h.official_snapshot_loaded_at,
       h.is_void,
       h.is_reversed,
       ar.occupy_invoice_id,
       CASE WHEN s.official_invoice_status_code IN ({policy_values('denied')})
                  OR s.official_abnormal_status IN ({policy_values('abnormal_denied')})
                  OR s.red_lock_flag IN ({policy_values('red_lock_denied')})
                  OR s.is_blue_invoice = false OR h.is_void = true OR h.is_reversed = true
                  OR h.official_invoice_status LIKE '已作废%' OR h.official_invoice_status LIKE '已红冲%'
            THEN true ELSE false END AS official_known_bad,
       CASE WHEN s.is_blue_invoice = true AND (
                 (s.official_status_checked_at IS NOT NULL AND s.official_invoice_status_code IN ({policy_values('normal')})
                  AND (coalesce(trim(s.official_abnormal_status), '') = '' OR s.official_abnormal_status IN ({policy_values('abnormal_clear')}))
                  AND (coalesce(trim(s.red_lock_flag), '') = '' OR s.red_lock_flag IN ({policy_values('red_lock_clear')})))
                 OR (h.official_invoice_status = '正常' AND h.is_void = false AND h.is_reversed = false))
            THEN true ELSE false END AS official_confirmed,
       coalesce(h.linked_red_invoice_count, 0) AS linked_red_count,
       array_union(array_union(
           array_distinct(transform(filter(s.items, x -> x.tax_rate_decimal IS NOT NULL), x -> x.tax_rate_decimal)),
           array_distinct(transform(filter(s.items, x -> x.tax_rate_expression RLIKE '^[0-9]+(\\.[0-9]+)?%$'),
                                    x -> cast(cast(regexp_replace(x.tax_rate_expression, '%', '') AS decimal(16,6)) / 100 AS decimal(16,6))))
       ), array_distinct(transform(filter(s.items, x -> x.tax_rate_expression RLIKE '^[0-9]+(\\.[0-9]+)?$'),
                                    x -> cast(x.tax_rate_expression AS decimal(16,6))))) AS rate_values,
       array_distinct(transform(filter(s.items, x -> x.tax_rate_expression IS NOT NULL
                                    AND trim(x.tax_rate_expression) <> ''
                                    AND NOT (x.tax_rate_expression RLIKE '^[0-9]+(\\.[0-9]+)?%?$')),
                              x -> trim(x.tax_rate_expression))) AS rate_special
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
LEFT JOIN (
    SELECT request_id, invoice_no, invoice_code, min(invoice_id) AS occupy_invoice_id
    FROM {DWS_DB}.{OCCUPY_REQUEST_TBL}
    WHERE operation_type = 'ACQUIRE' AND row_status = 'SUCCESS'
    GROUP BY request_id, invoice_no, invoice_code
) ar ON ar.request_id = s.occupy_request_id
     AND ar.invoice_no = s.invoice_number
     AND (ar.invoice_code = s.invoice_code OR (ar.invoice_code IS NULL AND s.invoice_code IS NULL))
), rates AS (
SELECT f.*,
       CASE WHEN rate_values IS NULL THEN 0 ELSE size(rate_values) END AS rate_value_count,
       CASE WHEN rate_special IS NULL THEN 0 ELSE size(rate_special) END AS rate_special_count
FROM facts f
), evaluated AS (
SELECT f.*,
       concat_ws('|',
           CASE WHEN occupancy_status = 'OCCUPIED' THEN 'OCCUPIED_BY_OTHER_REQUEST' END,
           CASE WHEN coalesce(occupancy_status, '') NOT IN ('FREE', 'OCCUPIED') OR occupancy_version IS NULL THEN 'OCCUPANCY_STATE_UNKNOWN' END,
           CASE WHEN occupancy_status = 'FREE' AND (occupy_source IS NOT NULL OR occupy_doc_id IS NOT NULL
                     OR occupy_request_id IS NOT NULL OR occupied_at IS NOT NULL OR occupancy_event_id IS NOT NULL)
                THEN 'OCCUPANCY_STATE_INCONSISTENT' END,
           CASE WHEN coalesce(trim(data_version), '') = '' THEN 'INVOICE_VERSION_UNKNOWN' END,
           CASE WHEN is_deleted IS NULL OR is_deleted <> false OR coalesce(publication_status, '') <> 'READY' THEN 'INVOICE_NOT_PUBLISHED' END,
           CASE WHEN coalesce(trim(invoice_key), '') = '' OR invoice_date IS NULL
                     OR coalesce(trim(buyer_tax_id), '') = '' OR total_amount IS NULL THEN 'IDENTITY_INCOMPLETE' END,
           CASE WHEN official_known_bad THEN 'OFFICIAL_STATUS_DENIED' END,
           CASE WHEN linked_red_count > 0 THEN 'REVERSED_BY_RED_INVOICE' END,
           CASE WHEN verify_status = 'NEGATIVE' THEN 'VERIFICATION_NEGATIVE' END,
           CASE WHEN {str(require_confirmed).lower()} AND NOT official_confirmed THEN 'OFFICIAL_STATUS_UNCONFIRMED' END,
           CASE WHEN coalesce(verify_status, '') <> 'VERIFIED' THEN 'VERIFICATION_INCOMPLETE' END
       ) AS unusable_reasons,
       concat_ws('|', CASE WHEN NOT official_confirmed THEN 'OFFICIAL_STATUS_NOT_CHECKED' END) AS warnings
FROM rates f
), tax_evaluated AS (
SELECT e.*,
       concat_ws('|', nullif(unusable_reasons, ''),
           CASE WHEN tax_flag_purchase = 'BLOCK' THEN 'TAX_BLOCK' END,
           CASE WHEN coalesce(tax_status_purchase, '') <> 'COMPLETED' THEN 'TAX_CHECK_INCOMPLETE' END,
           CASE WHEN coalesce(tax_flag_purchase, '') NOT IN ('ALLOW', 'WARN', 'BLOCK') THEN 'TAX_DISPOSITION_UNKNOWN' END
       ) AS unusable_reasons_purchase,
       concat_ws('|', nullif(unusable_reasons, ''),
           CASE WHEN tax_flag_te = 'BLOCK' THEN 'TAX_BLOCK' END,
           CASE WHEN coalesce(tax_status_te, '') <> 'COMPLETED' THEN 'TAX_CHECK_INCOMPLETE' END,
           CASE WHEN coalesce(tax_flag_te, '') NOT IN ('ALLOW', 'WARN', 'BLOCK') THEN 'TAX_DISPOSITION_UNKNOWN' END
       ) AS unusable_reasons_te
FROM evaluated e
)
SELECT
    company_code, invoice_id AS pool_invoice_id, invoice_key,
       invoice_number AS invoice_no, invoice_code, invoice_date, invoice_datetime,
       invoice_query_type_code, invoice_document_type_code, invoice_type_name,
       seller_name, seller_tax_id, buyer_name, buyer_tax_id,
       amount_excluding_tax, tax_amount, total_amount, currency_code,
       CASE WHEN rate_value_count = 1 AND rate_special_count = 0
                 THEN concat(cast(round(rate_values[0] * 100, 4) AS string), '%')
            WHEN rate_value_count = 0 AND rate_special_count = 1 THEN rate_special[0]
            WHEN rate_value_count = 0 AND rate_special_count = 0 THEN NULL
            ELSE concat_ws('、', array_union(rate_special,
                 transform(rate_values, v -> concat(cast(round(v * 100, 4) AS string), '%'))))
       END AS tax_rate,
       CASE WHEN rate_value_count = 0 AND rate_special_count = 0 THEN 'UNKNOWN'
            WHEN rate_value_count + rate_special_count = 1 THEN 'SINGLE'
            ELSE 'MULTIPLE' END AS tax_rate_status,
       CASE WHEN rate_value_count = 1 AND rate_special_count = 0 THEN rate_values[0] ELSE NULL END AS tax_rate_decimal,
       is_blue_invoice, official_invoice_status_code, official_abnormal_status, red_lock_flag, official_status_checked_at,
       CASE WHEN official_known_bad OR linked_red_count > 0 THEN 'ABNORMAL'
            WHEN official_confirmed THEN 'NORMAL' ELSE 'UNKNOWN' END AS invoice_status,
       CASE WHEN linked_red_count > 0 THEN 'LINKED_RED_INVOICE'
            WHEN official_known_bad THEN 'KNOWN_BAD_STATUS'
            WHEN official_confirmed AND official_status_checked_at IS NOT NULL
                 AND official_invoice_status_code IN ({policy_values('normal')}) THEN 'OFFICIAL_STATUS_CHAIN'
            WHEN official_confirmed THEN 'SOURCE_STATUS_CONFIRMATION'
            ELSE 'STATUS_NOT_CONFIRMED' END AS invoice_status_basis,
       official_status_source AS invoice_status_source,
       official_status_record_id AS invoice_status_record_id,
       official_snapshot_loaded_at AS invoice_status_snapshot_at,
       is_void, is_reversed,
       linked_red_count AS linked_red_invoice_count,
       verify_status, verify_basis,
       verify_evidence_source, verify_evidence_record_id, verify_evidence_loaded_at, verify_input_hash,
       tax_status_purchase, tax_flag_purchase, tax_status_te, tax_flag_te,
       rule_version, tax_reference_version, tax_input_hash, tax_checked_at,
       occupancy_status AS occupy_status,
       occupy_source, occupy_doc_id, occupy_invoice_id,
       CASE WHEN occupy_source = 'TE' THEN occupy_doc_id END AS report_id,
       occupy_request_id, occupied_at,
       CASE WHEN occupancy_status = 'OCCUPIED' THEN concat_ws(':', occupy_source, occupy_doc_id) END AS occupied_by,
       CASE WHEN unusable_reasons = '' THEN 'Y' ELSE 'N' END AS usable,
       CASE WHEN unusable_reasons_purchase = '' THEN 'Y' ELSE 'N' END AS usable_purchase,
       CASE WHEN unusable_reasons_te = '' THEN 'Y' ELSE 'N' END AS usable_te,
       unusable_reasons, unusable_reasons_purchase, unusable_reasons_te,
       warnings, data_version, published_at,
       occupancy_event_id, occupancy_version,
       posting_status, voucher_no, posting_date, approval_result, approval_time,
       CASE WHEN invalid_status = 'VOID' THEN 'VOIDED'
            WHEN invalid_reason_code = 'RED_REVERSED_BY_SOURCE' THEN 'RED_REVERSED'
            WHEN posting_status = 'POSTED' THEN 'POSTED'
            WHEN occupancy_status = 'FREE' OR (posting_status IS NULL AND invalid_status IS NULL) THEN NULL
            ELSE 'UNKNOWN' END AS business_status,
       invalid_status, invalid_reason_code, invalidated_at, invalid_event_id,
       tax_results
FROM tax_evaluated
"""
    receipt = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_occupy_receipt AS
SELECT r.request_id, r.source_system, r.doc_id, r.voucher_no,
       r.invoice_no, r.invoice_code, r.invoice_id, r.submitted_at,
       r.operation_type, r.source_event_id, r.expected_occupancy_event_id,
       r.operation_reason_code, r.approval_result, r.approval_time, r.posting_date,
       r.row_status, r.processed_at, r.processed_by_run_id,
       CAST(NULL AS STRING) AS reason_code,
       CAST(NULL AS STRING) AS reason_message,
       CAST(NULL AS STRING) AS warning_message,
       CAST(NULL AS STRING) AS result_occupancy_event_id
FROM {DWS_DB}.{OCCUPY_REQUEST_TBL} r
"""
    item_detail = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_item_detail AS
SELECT s.invoice_id AS pool_invoice_id, s.data_version,
       item_position + 1 AS item_position,
       item.item_name, item.unit_of_measure, item.quantity, item.unit_price,
       item.tax_classification_code, item.tax_rate_expression,
       item.tax_rate_decimal, item.amount_excluding_tax, item.tax_amount,
       item.deduction_amount
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LATERAL VIEW posexplode_outer(s.items) item_table AS item_position, item
"""
    tax_detail = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_tax_detail AS
SELECT s.invoice_id AS pool_invoice_id, s.data_version,
       s.rule_version, s.tax_reference_version, s.tax_input_hash, s.tax_checked_at,
       tax.track, tax.rule_no, tax.execution_status, tax.action,
       tax.reason_code, tax.reason
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LATERAL VIEW explode_outer(s.tax_results) tax_table AS tax
"""
    verification_detail = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_verification_detail AS
SELECT s.invoice_id AS pool_invoice_id, s.data_version, h.verify_input_hash,
       verification_position + 1 AS verification_position,
       verification.source_system_code, verification.source_record_id,
       verification.status, verification.basis,
       h.verify_evidence_source, h.verify_evidence_record_id, h.verify_evidence_loaded_at
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
LATERAL VIEW posexplode_outer(h.verification_results) verification_table AS verification_position, verification
"""
    verification_issue = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_verification_issue AS
SELECT s.invoice_id AS pool_invoice_id, s.data_version, h.verify_input_hash,
       verification_position + 1 AS verification_position,
       verification.source_system_code, verification.source_record_id,
       'MISSING_SOURCE_FIELD' AS issue_type, field_name AS field_name,
       CAST(NULL AS STRING) AS reason_code
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
LATERAL VIEW posexplode_outer(h.verification_results) verification_table AS verification_position, verification
LATERAL VIEW explode(verification.missing_source_fields) source_field_table AS field_name
UNION ALL
SELECT s.invoice_id AS pool_invoice_id, s.data_version, h.verify_input_hash,
       verification_position + 1 AS verification_position,
       verification.source_system_code, verification.source_record_id,
       'MISSING_EVIDENCE_FIELD' AS issue_type, field_name AS field_name,
       CAST(NULL AS STRING) AS reason_code
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
LATERAL VIEW posexplode_outer(h.verification_results) verification_table AS verification_position, verification
LATERAL VIEW explode(verification.missing_evidence_fields) evidence_field_table AS field_name
UNION ALL
SELECT s.invoice_id AS pool_invoice_id, s.data_version, h.verify_input_hash,
       verification_position + 1 AS verification_position,
       verification.source_system_code, verification.source_record_id,
       'DIFFERENCE_FIELD' AS issue_type, field_name AS field_name,
       CAST(NULL AS STRING) AS reason_code
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
LATERAL VIEW posexplode_outer(h.verification_results) verification_table AS verification_position, verification
LATERAL VIEW explode(verification.difference_fields) difference_field_table AS field_name
UNION ALL
SELECT s.invoice_id AS pool_invoice_id, s.data_version, h.verify_input_hash,
       verification_position + 1 AS verification_position,
       verification.source_system_code, verification.source_record_id,
       'CONFLICT_REASON' AS issue_type, CAST(NULL AS STRING) AS field_name,
       reason_code
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
LEFT JOIN {DWD_DB}.{DWD_INVOICE_HEADER_TBL} h ON h.invoice_id = s.invoice_id
LATERAL VIEW posexplode_outer(h.verification_results) verification_table AS verification_position, verification
LATERAL VIEW explode(verification.conflict_reasons) conflict_reason_table AS reason_code
"""
    posting_detail = f"""
CREATE OR REPLACE VIEW {DWS_DB}.v_invoice_posting_detail AS
SELECT s.invoice_id AS pool_invoice_id,
       s.occupancy_event_id,
       r.request_id AS posting_event_id,
       r.source_system, r.doc_id, r.invoice_id, r.voucher_no, r.posting_date
FROM {DWS_DB}.{INVOICE_SUMMARY_TBL} s
JOIN {DWS_DB}.{OCCUPY_REQUEST_TBL} r
  ON r.expected_occupancy_event_id = s.occupancy_event_id
 AND r.operation_type = 'POST'
 AND r.row_status = 'SUCCESS'
 AND r.voucher_no IS NOT NULL
 AND r.doc_id = s.occupy_doc_id
WHERE s.occupancy_status = 'OCCUPIED'
"""
    return {
        "v_invoice_precheck": precheck,
        "v_invoice_occupy_receipt": receipt,
        "v_invoice_item_detail": item_detail,
        "v_invoice_tax_detail": tax_detail,
        "v_invoice_verification_detail": verification_detail,
        "v_invoice_verification_issue": verification_issue,
        "v_invoice_posting_detail": posting_detail,
    }

for view_name, view_sql in build_wfc_read_view_sql(WFC_STATUS_POLICY).items():
    spark.sql(view_sql)
    print(f"只读业务视图就绪：{DWS_DB}.{view_name}")


