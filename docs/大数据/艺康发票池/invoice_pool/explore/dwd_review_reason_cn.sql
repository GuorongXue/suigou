-- Databricks notebook source
-- MAGIC %md
-- MAGIC # DWD 复核原因中文对照与分布
-- MAGIC
-- MAGIC ## 目的
-- MAGIC `cdp_dev.dwd.iih_invoice_header.review_reasons` 保存英文原因码，程序和下游查询依赖这些代码。
-- MAGIC 本笔记本不修改任何表，只在当前会话创建临时视图，用中文展示原因并统计分布，便于排查。
-- MAGIC
-- MAGIC ## 临时视图
-- MAGIC | 视图 | 内容 |
-- MAGIC |---|---|
-- MAGIC | `v_reason_dict` | 原因码中文对照 |
-- MAGIC | `v_field_dict` | 原因码后缀中的字段名中文对照 |
-- MAGIC | `v_invoice_reason_cn` | 每张发票每个原因一行，含中文说明 |
-- MAGIC
-- MAGIC 临时视图只在当前会话有效，会话结束后自动消失；最后一节提供手动删除语句。
-- MAGIC
-- MAGIC ## 说明
-- MAGIC - 一张发票可以同时有多个原因，各原因的票数不能相加。
-- MAGIC - “是否影响复核状态”为“否”的原因只作留痕或技术跟踪，不会让发票进入待处理状态。
-- MAGIC - 原因码带 `:` 的，冒号后是字段名，例如 `FIELD_VARIANTS:remarks` 表示备注字段各来源不一致。

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 1. 原因码中文对照

-- COMMAND ----------

CREATE OR REPLACE TEMP VIEW v_reason_dict AS
SELECT * FROM VALUES
  ('HEADER_FIELD_MISSING', '票头金额字段缺失', '缺少输入', '是', '数据源补充，或通过乐企查验补齐'),
  ('BUYER_TAX_ID_MISSING', '购方税号缺失', '缺少输入', '是', '数据源补充，或通过乐企查验补齐'),
  ('SELLER_TAX_ID_MISSING', '销方税号缺失', '缺少输入', '是', '数据源补充，或通过乐企查验补齐'),
  ('INVOICE_DATE_MISSING', '开票日期缺失', '缺少输入', '是', '数据源补充，或通过乐企查验补齐'),
  ('IDENTITY_INPUT_MISSING', '缺少可用的发票号码或票键，无法跨来源合并', '缺少输入', '是', '数据源补充'),
  ('ITEMS_MISSING', '有官方来源但没有可用的商品明细', '缺少输入', '是', '乐企查验补齐，或确认票据无明细'),
  ('SELECTED_ITEMS_FIELD_MISSING', '选用的商品明细缺少必填字段', '明细问题', '是', '数据源补充'),
  ('SELECTED_ITEMS_SOURCE_QUALITY_DIFFERENCE', '选用的商品明细带有来源质量差异标记', '明细问题', '是', '核对来源明细'),
  ('SELECTED_ITEMS_SUM_DIFFERENCE', '商品明细合计与票头不一致', '明细问题', '是', '核对来源明细与票头'),
  ('SELECTED_ITEMS_INCOMPLETE_OR_INCONSISTENT', '选用的商品明细不完整或不一致（汇总标记，具体原因见其他明细类原因）', '明细问题', '是', '看同一张发票的其他明细类原因'),
  ('ELEMENT_MAPPING_REQUIRED', '业务要素中有尚未映射到标准字段的内容', '技术适配', '否', '数据团队适配，不单独触发复核'),
  ('TYPE_MAPPING_REQUIRED', '票种查询码和票据类型码均缺失，无法确定票种', '需要映射', '否', '仅记录：票种名称已保留，查询码只用于向乐企查验，不触发复核'),
  ('COMPANY_MAPPING_REQUIRED', '购方税号没有唯一对应的公司代码', '需要映射', '是', '主体参照表补充或核对'),
  ('CURRENCY_MAPPING_REQUIRED', '各来源币种不一致', '需要映射', '是', '核对币种'),
  ('OFFICIAL_VERIFICATION_PENDING', '尚无官方证据，待验真', '官方查验', '是', '等待乐企查验'),
  ('OFFICIAL_CHECK_NOT_FOUND', '乐企查验返回查无此票（不等于假票）', '官方查验', '是', '核对票面信息后重新查验'),
  ('OFFICIAL_CHECK_MISMATCH', '乐企查验返回信息不一致（接口不区分具体字段）', '官方查验', '是', '核对开票日期、金额等入参'),
  ('OFFICIAL_CHECK_NOT_OWN_INVOICE', '乐企查验返回非本单位开具或取得', '官方查验', '是', '核对购方信息'),
  ('OFFICIAL_STATUS_VARIANTS', '来源自带的官方状态不一致', '来源差异', '是', '核对状态来源'),
  ('SOURCE_IDENTITY_CONFLICT', '来源记录的票键冲突', '身份冲突', '是', '核对来源票键'),
  ('SOURCE_TYPE_CATEGORY_CONFLICT', '来源的票种与类别矛盾', '身份冲突', '是', '核对来源票种'),
  ('IDENTITY_VARIANTS', '各来源的身份字段不一致', '身份冲突', '是', '核对该字段各来源取值'),
  ('TYPE_CODE_VARIANTS', '各来源的票种码不一致', '来源差异', '否', '仅记录，不触发复核'),
  ('FIELD_VARIANTS', '各来源该字段取值不一致', '来源差异', '否', '仅记录，不触发复核'),
  ('AMOUNT_VARIANTS', '各来源金额不一致（币种已确认）', '来源差异', '是', '核对金额'),
  ('CURRENCY_UNCONFIRMED_DIFFERENT_NUMBER', '各来源金额数值不同，且币种未确认', '来源差异', '是', '确认币种后核对金额'),
  ('HEADER_AMOUNT_PARITY', '不含税金额加税额与价税合计不符（容差0.01元）', '金额勾稽', '是', '核对票面金额'),
  ('REPEATED_BUSINESS_REFERENCE', '同一张发票被多个报销单使用，或在同一报销头内重复引用', '重复使用', '是', '业务核实'),
  ('OFFICIAL_CORRECTION', '官方值已纠正来源差异（仅留痕）', '仅留痕', '否', '无需处理')
AS t(base_code, reason_cn, reason_class, drives_status, handling);

-- COMMAND ----------

CREATE OR REPLACE TEMP VIEW v_field_dict AS
SELECT * FROM VALUES
  ('invoice_number', '发票号码'),
  ('invoice_code', '发票代码'),
  ('invoice_date', '开票日期'),
  ('invoice_datetime', '开票时间'),
  ('invoice_query_type_code', '查询票种码'),
  ('invoice_document_type_code', '票据类型码'),
  ('invoice_type_name', '票种名称'),
  ('special_element_type_code', '特殊要素类型码'),
  ('referenced_blue_invoice_number', '红冲对应蓝字号码'),
  ('seller_tax_id', '销方税号'),
  ('seller_name', '销方名称'),
  ('buyer_tax_id', '购方税号'),
  ('buyer_name', '购方名称'),
  ('amount_excluding_tax', '不含税金额'),
  ('tax_amount', '税额'),
  ('total_amount', '价税合计'),
  ('remarks', '备注'),
  ('currency_code', '币种'),
  ('is_blue_invoice', '蓝字标志'),
  ('items', '商品明细'),
  ('source_identity_issue', '来源身份问题')
AS t(field_code, field_cn);

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 2. 每张发票每个原因一行（中文）
-- MAGIC 字典里没有的原因码，`reason_text` 会显示为“未登记：原码”，在第 6 节集中检查。

-- COMMAND ----------

CREATE OR REPLACE TEMP VIEW v_invoice_reason_cn AS
WITH exploded AS (
  SELECT invoice_id,
         invoice_key,
         source_system_code,
         identity_status,
         review_status,
         verify_status,
         duplicate_status,
         reason_code
  FROM cdp_dev.dwd.iih_invoice_header
  LATERAL VIEW explode(review_reasons) e AS reason_code
),
parsed AS (
  SELECT *,
         split(reason_code, ':')[0] AS base_code,
         get(split(reason_code, ':'), 1) AS field_code
  FROM exploded
)
SELECT p.invoice_id,
       p.invoice_key,
       p.source_system_code AS primary_source,
       p.review_status,
       CASE p.review_status
         WHEN 'NOT_REQUIRED' THEN '无需复核'
         WHEN 'AUTO_PENDING' THEN '待自动验真'
         WHEN 'PENDING_INPUT' THEN '缺少输入'
         WHEN 'MAPPING_PENDING' THEN '待映射或核实'
         ELSE p.review_status
       END AS review_status_cn,
       CASE p.verify_status
         WHEN 'VERIFIED' THEN '已验真'
         WHEN 'PENDING' THEN '待验真'
         WHEN 'CONFLICT' THEN '有冲突'
         WHEN 'NOT_CHECKED' THEN '未核验'
         ELSE p.verify_status
       END AS verify_status_cn,
       p.reason_code,
       coalesce(d.reason_class, '未登记') AS reason_class,
       CASE
         WHEN d.reason_cn IS NULL THEN concat('未登记：', p.reason_code)
         WHEN f.field_cn IS NOT NULL THEN concat(d.reason_cn, '（', f.field_cn, '）')
         WHEN p.field_code IS NOT NULL THEN concat(d.reason_cn, '（', p.field_code, '）')
         ELSE d.reason_cn
       END AS reason_text,
       coalesce(d.drives_status, '未知') AS drives_status,
       d.handling
FROM parsed p
LEFT JOIN v_reason_dict d ON p.base_code = d.base_code
LEFT JOIN v_field_dict f ON p.field_code = f.field_code;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 3. 复核状态总体分布
-- MAGIC 全部发票，含没有任何原因的发票。

-- COMMAND ----------

SELECT source_system_code AS primary_source,
       review_status,
       CASE review_status
         WHEN 'NOT_REQUIRED' THEN '无需复核'
         WHEN 'AUTO_PENDING' THEN '待自动验真'
         WHEN 'PENDING_INPUT' THEN '缺少输入'
         WHEN 'MAPPING_PENDING' THEN '待映射或核实'
         ELSE review_status
       END AS review_status_cn,
       count(*) AS invoice_count
FROM cdp_dev.dwd.iih_invoice_header
GROUP BY source_system_code, review_status
ORDER BY primary_source, invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 4. 原因分类分布（只看影响复核状态的原因）
-- MAGIC 先看大类，再进入第 5 节看具体原因。同一张发票可有多个大类，票数不能相加。

-- COMMAND ----------

SELECT primary_source,
       reason_class,
       count(DISTINCT invoice_id) AS invoice_count
FROM v_invoice_reason_cn
WHERE drives_status <> '否'
GROUP BY primary_source, reason_class
ORDER BY primary_source, invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 5. 具体原因分布
-- MAGIC `drives_status` 为“否”的原因也一并列出，只作参考，不会让发票进入待处理状态。

-- COMMAND ----------

SELECT primary_source,
       reason_class,
       reason_text,
       drives_status,
       handling,
       count(DISTINCT invoice_id) AS invoice_count
FROM v_invoice_reason_cn
GROUP BY primary_source, reason_class, reason_text, drives_status, handling
ORDER BY primary_source, drives_status DESC, invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 6. 字典外原因码检查
-- MAGIC 没有结果表示所有原因码都已有中文对照。有结果时，把原因码发给数据团队补充对照。

-- COMMAND ----------

SELECT reason_code,
       count(DISTINCT invoice_id) AS invoice_count
FROM v_invoice_reason_cn
WHERE reason_class = '未登记'
GROUP BY reason_code
ORDER BY invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 7. 查看某一原因的发票明细
-- MAGIC 把下面的 `reason_code` 改成要查的原因码，例如 `COMPANY_MAPPING_REQUIRED`、`HEADER_AMOUNT_PARITY`，
-- MAGIC 带字段的原因写完整，例如 `FIELD_VARIANTS:remarks`。最多显示 200 张。

-- COMMAND ----------

SELECT invoice_key,
       primary_source,
       review_status_cn,
       verify_status_cn,
       reason_text,
       handling
FROM v_invoice_reason_cn
WHERE reason_code = 'COMPANY_MAPPING_REQUIRED'
ORDER BY invoice_key
LIMIT 200;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 8. 清理临时视图
-- MAGIC 排查结束后运行。不运行也可以，会话结束后会自动消失。

-- COMMAND ----------

DROP VIEW IF EXISTS v_invoice_reason_cn;
DROP VIEW IF EXISTS v_field_dict;
DROP VIEW IF EXISTS v_reason_dict;
