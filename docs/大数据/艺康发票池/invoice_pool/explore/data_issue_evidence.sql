-- Databricks notebook source
-- MAGIC %md
-- MAGIC # 发票池数据核实事项：明细与证据
-- MAGIC
-- MAGIC ## 目的
-- MAGIC 本笔记本配合《发票池数据核实事项》邮件使用。每个事项给出汇总数量和明细样例，数据来自发票池各层表或数据源原表，供各方自行核对。
-- MAGIC 全部为只读查询，不修改任何表。
-- MAGIC
-- MAGIC ## 说明
-- MAGIC - 汇总数量为运行时的结果，数据更新后数量会变化。
-- MAGIC - 明细样例限制了行数，需要全量清单时，把末尾的 `LIMIT` 去掉后导出。
-- MAGIC - 税号形态与居民身份证号一致的值（个人购方），输出时已隐藏中间部分。
-- MAGIC - 本笔记本不输出姓名、证件号码、备注原文。
-- MAGIC - 5c/5d全量导出例外：保留已脱敏DWD的完整字段，票头和商品分别为invoice/item结构，不截样。
-- MAGIC
-- MAGIC ## 目录
-- MAGIC | 编号 | 事项 | 责任方 |
-- MAGIC |---|---|---|
-- MAGIC | 1.1 | Excel 票种缺失 | Excel 数据源方 |
-- MAGIC | 1.2 | Excel 缺少金额和商品明细 | Excel 数据源方 |
-- MAGIC | 1.3 | Excel 开票日期早一天 | Excel 数据源方 |
-- MAGIC | 1.4 | Excel 航空票价税合计与官方不一致 | Excel 数据源方 |
-- MAGIC | 2.1 | T&E 关键信息缺失 | T&E 数据维护方 |
-- MAGIC | 2.2 | T&E 官方查验未通过 | T&E 数据维护方 |
-- MAGIC | 2.3 | T&E 同一报销单号对应多个报销头 | T&E 数据维护方 |
-- MAGIC | 3.1 | 同一张发票用于多个报销单 | 业务部门 |
-- MAGIC | 3.2 | 购方不在主体参照表 | 主体参照维护方 |
-- MAGIC | 4.1 | 乐企查验返回码 09 | 乐企 / 邮链 |
-- MAGIC | 4.2 | 乐企要素字段说明缺失 | 乐企 / 邮链 |
-- MAGIC | 4.3 | 乐企接口调用并发限制 | 乐企 / 邮链 |

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 5c. 缺分类编码的选用商品行：完整发票和商品字段
-- MAGIC 全来源、不限行数；NULL、空白、nan、none、null均视为缺码。无商品明细的票不混入。

-- COMMAND ----------

SELECT struct(h.*) AS invoice, struct(i.*) AS item
FROM cdp_dev.dwd.iih_invoice_header AS h
JOIN cdp_dev.dwd.iih_invoice_item AS i ON h.invoice_id = i.invoice_id
WHERE i.is_selected = true
  AND lower(trim(coalesce(i.tax_classification_code, ''))) IN ('', 'nan', 'none', 'null');

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 5d. 整票选用商品均缺码：完整发票和全部来源商品字段
-- MAGIC 沿原222口径：主来源Excel或乐企，至少一行选用商品，所有选用行均缺码，销方不含“税务局”。
-- MAGIC 输出包括未选中来源行，这些行可能有编码；不能据此认定选用商品不是整票缺码。无明细另列。

-- COMMAND ----------

WITH whole_missing AS (
    SELECT invoice_id
    FROM cdp_dev.dwd.iih_invoice_item
    WHERE is_selected = true
    GROUP BY invoice_id
    HAVING SUM(CASE WHEN lower(trim(coalesce(tax_classification_code, '')))
                        IN ('', 'nan', 'none', 'null') THEN 0 ELSE 1 END) = 0
)
SELECT struct(h.*) AS invoice, struct(i.*) AS item
FROM cdp_dev.dwd.iih_invoice_header AS h
JOIN whole_missing AS m ON h.invoice_id = m.invoice_id
JOIN cdp_dev.dwd.iih_invoice_item AS i ON h.invoice_id = i.invoice_id
WHERE h.source_system_code IN ('excel', 'leqi')
  AND coalesce(h.seller_name, '') NOT LIKE '%税务局%';

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 1.1 Excel 票种缺失
-- MAGIC 票种名称无法对应乐企票种代码的发票，按票种名称汇总。

-- COMMAND ----------

SELECT coalesce(invoice_type_name, '（票种名称为空）') AS invoice_type_name,
       count(*) AS invoice_count
FROM cdp_dev.dwd.iih_invoice_header
WHERE source_system_code = 'excel'
  AND array_contains(review_reasons, 'TYPE_MAPPING_REQUIRED')
GROUP BY coalesce(invoice_type_name, '（票种名称为空）')
ORDER BY invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（20 张）。

-- COMMAND ----------

SELECT invoice_key,
       invoice_number,
       invoice_date,
       invoice_type_name,
       total_amount
FROM cdp_dev.dwd.iih_invoice_header
WHERE source_system_code = 'excel'
  AND array_contains(review_reasons, 'TYPE_MAPPING_REQUIRED')
ORDER BY invoice_key
LIMIT 20;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 1.2 Excel 缺少金额和商品明细
-- MAGIC 按票种汇总。类型 10、11、04 的查验需要校验码后六位；类型 01 的查验需要不含税金额。

-- COMMAND ----------

SELECT coalesce(invoice_query_type_code, '未知') AS invoice_query_type_code,
       count_if(array_contains(review_reasons, 'ITEMS_MISSING')) AS items_missing_count,
       count_if(array_contains(review_reasons, 'HEADER_FIELD_MISSING:amount_excluding_tax')) AS amount_missing_count,
       count_if(array_contains(review_reasons, 'HEADER_FIELD_MISSING:tax_amount')) AS tax_missing_count,
       count(*) AS invoice_count
FROM cdp_dev.dwd.iih_invoice_header
WHERE source_system_code = 'excel'
  AND (array_contains(review_reasons, 'ITEMS_MISSING')
    OR array_contains(review_reasons, 'HEADER_FIELD_MISSING:amount_excluding_tax'))
GROUP BY coalesce(invoice_query_type_code, '未知')
ORDER BY invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（每个票种至多 10 张）。

-- COMMAND ----------

WITH scoped AS (
  SELECT coalesce(invoice_query_type_code, '未知') AS invoice_query_type_code,
         invoice_key,
         invoice_number,
         invoice_date,
         invoice_type_name,
         total_amount,
         amount_excluding_tax,
         tax_amount
  FROM cdp_dev.dwd.iih_invoice_header
  WHERE source_system_code = 'excel'
    AND (array_contains(review_reasons, 'ITEMS_MISSING')
      OR array_contains(review_reasons, 'HEADER_FIELD_MISSING:amount_excluding_tax'))
),
ranked AS (
  SELECT *,
         row_number() OVER (PARTITION BY invoice_query_type_code ORDER BY invoice_key) AS rn
  FROM scoped
)
SELECT invoice_query_type_code, invoice_key, invoice_number, invoice_date,
       invoice_type_name, total_amount, amount_excluding_tax, tax_amount
FROM ranked
WHERE rn <= 10
ORDER BY invoice_query_type_code, invoice_key;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 1.3 Excel 开票日期早一天
-- MAGIC 以乐企官方数据为准，对比 Excel 和官方都有的发票。官方数据包括乐企归集的票面，以及单张查验命中的票面。
-- MAGIC Excel 的开票时刻（`issue_datetime`）以 UTC 时刻保存，北京时间 = UTC + 8 小时。下面用固定加 8 小时的方式计算北京时间的日期和小时，不受查询环境时区设置影响。
-- MAGIC - `issue_beijing_date_same_as_official`：Excel 开票时刻换算成北京时间后的日期，是否与官方开票日期一致。
-- MAGIC - `kprq_same_as_official`：Excel 开票日期字段（`kprq`）是否与官方一致。

-- COMMAND ----------

WITH official AS (
  SELECT invoice_key, kprq
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  UNION ALL
  SELECT invoice_key, kprq
  FROM cdp_dev.cstg.iih_cstg_leqi_check
  WHERE found = true
)
SELECT date_add(DATE'1970-01-01',
         CAST(floor((unix_timestamp(e.source_header.issue_datetime) + 28800) / 86400) AS INT))
         = to_date(o.kprq) AS issue_beijing_date_same_as_official,
       to_date(e.kprq) = to_date(o.kprq) AS kprq_same_as_official,
       count(*) AS pair_count
FROM cdp_dev.cstg.iih_cstg_excel_invoice e
JOIN official o ON e.invoice_key = o.invoice_key
GROUP BY 1, 2
ORDER BY pair_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 开票日期不一致的发票，按北京时间的开票小时汇总。看日期不一致的发票，开票时刻是否都在北京时间 0 点至 8 点。

-- COMMAND ----------

WITH official AS (
  SELECT invoice_key, kprq
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  UNION ALL
  SELECT invoice_key, kprq
  FROM cdp_dev.cstg.iih_cstg_leqi_check
  WHERE found = true
)
SELECT CAST(floor(((unix_timestamp(e.source_header.issue_datetime) + 28800) % 86400) / 3600) AS INT)
         AS issue_beijing_hour,
       datediff(to_date(e.kprq), to_date(o.kprq)) AS excel_kprq_minus_official_days,
       count(*) AS pair_count
FROM cdp_dev.cstg.iih_cstg_excel_invoice e
JOIN official o ON e.invoice_key = o.invoice_key
WHERE to_date(e.kprq) <> to_date(o.kprq)
GROUP BY 1, 2
ORDER BY issue_beijing_hour;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（50 张）。`issue_beijing_date` 和 `issue_beijing_hour` 是开票时刻换算成北京时间后的日期和小时。

-- COMMAND ----------

WITH official AS (
  SELECT invoice_key, kprq
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  UNION ALL
  SELECT invoice_key, kprq
  FROM cdp_dev.cstg.iih_cstg_leqi_check
  WHERE found = true
)
SELECT e.invoice_key,
       e.kprq AS excel_kprq,
       date_add(DATE'1970-01-01',
         CAST(floor((unix_timestamp(e.source_header.issue_datetime) + 28800) / 86400) AS INT)) AS issue_beijing_date,
       CAST(floor(((unix_timestamp(e.source_header.issue_datetime) + 28800) % 86400) / 3600) AS INT)
         AS issue_beijing_hour,
       to_date(o.kprq) AS official_kprq
FROM cdp_dev.cstg.iih_cstg_excel_invoice e
JOIN official o ON e.invoice_key = o.invoice_key
WHERE to_date(e.kprq) <> to_date(o.kprq)
ORDER BY e.invoice_key
LIMIT 50;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 1.4 Excel 航空票价税合计与官方不一致
-- MAGIC 官方数据来自乐企归集和单张查验命中的票面。先看官方航空票的价税合计与“合计金额加合计税额”的关系。

-- COMMAND ----------

WITH official AS (
  SELECT 'leqi归集' AS source_name, total, amount, tax
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  WHERE fplx = '61'
  UNION ALL
  SELECT '查验命中' AS source_name, total, amount, tax
  FROM cdp_dev.cstg.iih_cstg_leqi_check
  WHERE found = true AND fplx_queried = '61'
)
SELECT source_name,
       CASE WHEN abs(total - (amount + tax)) <= 0.01 THEN '价税合计等于金额加税额'
            ELSE '价税合计不等于金额加税额' END AS relation,
       count(*) AS invoice_count
FROM official
GROUP BY source_name, relation
ORDER BY source_name, invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC Excel 的价税合计与官方的差额分布（官方价税合计减 Excel 价税合计）。

-- COMMAND ----------

WITH official AS (
  SELECT invoice_key, total, amount, tax
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  WHERE fplx = '61'
  UNION ALL
  SELECT invoice_key, total, amount, tax
  FROM cdp_dev.cstg.iih_cstg_leqi_check
  WHERE found = true AND fplx_queried = '61'
)
SELECT round(o.total - e.total, 2) AS official_minus_excel_total,
       abs(e.amount - o.amount) <= 0.01 AS amount_same,
       abs(e.tax - o.tax) <= 0.01 AS tax_same,
       count(*) AS invoice_count
FROM cdp_dev.cstg.iih_cstg_excel_invoice e
JOIN official o ON e.invoice_key = o.invoice_key
GROUP BY 1, 2, 3
ORDER BY invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（50 张，Excel 与官方价税合计不同）。

-- COMMAND ----------

WITH official AS (
  SELECT invoice_key, total, amount, tax
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  WHERE fplx = '61'
  UNION ALL
  SELECT invoice_key, total, amount, tax
  FROM cdp_dev.cstg.iih_cstg_leqi_check
  WHERE found = true AND fplx_queried = '61'
)
SELECT e.invoice_key,
       e.total AS excel_total,
       e.amount AS excel_amount,
       e.tax AS excel_tax,
       o.total AS official_total,
       o.amount AS official_amount,
       o.tax AS official_tax
FROM cdp_dev.cstg.iih_cstg_excel_invoice e
JOIN official o ON e.invoice_key = o.invoice_key
WHERE abs(e.total - o.total) > 0.01
ORDER BY e.invoice_key
LIMIT 50;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 2.1 T&E 关键信息缺失
-- MAGIC 汇总每类问题的发票张数。

-- COMMAND ----------

SELECT reason AS reason_code,
       CASE reason
         WHEN 'IDENTITY_INPUT_MISSING' THEN '缺发票号码或票键'
         WHEN 'BUYER_TAX_ID_MISSING' THEN '缺购方税号'
         WHEN 'SELLER_TAX_ID_MISSING' THEN '缺销方税号'
         WHEN 'INVOICE_DATE_MISSING' THEN '缺开票日期'
         WHEN 'TYPE_MAPPING_REQUIRED' THEN '票种缺失或无法判断'
         WHEN 'SOURCE_TYPE_CATEGORY_CONFLICT' THEN '票种与类别矛盾'
       END AS reason_cn,
       count(DISTINCT invoice_id) AS invoice_count
FROM (
  SELECT invoice_id, r AS reason
  FROM cdp_dev.dwd.iih_invoice_header
  LATERAL VIEW explode(review_reasons) e AS r
  WHERE source_system_code = 'te'
) x
WHERE reason IN ('IDENTITY_INPUT_MISSING', 'BUYER_TAX_ID_MISSING', 'SELLER_TAX_ID_MISSING',
                 'INVOICE_DATE_MISSING', 'TYPE_MAPPING_REQUIRED', 'SOURCE_TYPE_CATEGORY_CONFLICT')
GROUP BY reason
ORDER BY invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（每类至多 10 张），来自 T&E 标准化后的发票记录，可按报销单号回查 T&E 原始数据。

-- COMMAND ----------

WITH scope AS (
  SELECT source_references, r AS reason
  FROM cdp_dev.dwd.iih_invoice_header
  LATERAL VIEW explode(review_reasons) e AS r
  WHERE source_system_code = 'te'
    AND r IN ('IDENTITY_INPUT_MISSING', 'BUYER_TAX_ID_MISSING', 'SELLER_TAX_ID_MISSING',
              'INVOICE_DATE_MISSING', 'TYPE_MAPPING_REQUIRED', 'SOURCE_TYPE_CATEGORY_CONFLICT')
),
refs AS (
  SELECT s.reason, ref.source_record_id
  FROM scope s
  LATERAL VIEW explode(s.source_references) x AS ref
  WHERE ref.source_system_code = 'te'
),
detail AS (
  SELECT refs.reason,
         t.source_record_id,
         t.report_id AS report_number,
         t.invoice_no,
         t.invoice_date,
         t.invoice_type_std,
         t.invoice_category_std,
         CASE WHEN t.buyer_tax_id RLIKE '^[1-9][0-9]{5}(19|20)[0-9]{2}(0[1-9]|1[0-2])(0[1-9]|[12][0-9]|3[01])[0-9]{3}[0-9Xx]$'
              THEN concat(substr(t.buyer_tax_id, 1, 6), '********', substr(t.buyer_tax_id, -4))
              ELSE t.buyer_tax_id END AS buyer_tax_id,
         t.seller_tax_id,
         t.total_amount
  FROM refs
  JOIN cdp_dev.cstg.iih_cstg_te_invoice t ON refs.source_record_id = t.source_record_id
),
ranked AS (
  SELECT *, row_number() OVER (PARTITION BY reason ORDER BY report_number, source_record_id) AS rn
  FROM detail
)
SELECT reason, report_number, source_record_id, invoice_no, invoice_date,
       invoice_type_std, invoice_category_std, buyer_tax_id, seller_tax_id, total_amount
FROM ranked
WHERE rn <= 10
ORDER BY reason, report_number;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 2.2 T&E 官方查验未通过
-- MAGIC 乐企返回码：`02` 查无数据，`03` 查验不一致，`04` 此发票非本单位开具或取得。以下为发票池提交查验的入参与 T&E 记录的对照。
-- MAGIC `kprq_input` 为提交查验的开票日期。

-- COMMAND ----------

SELECT c.returncode,
       CASE c.returncode
         WHEN '02' THEN '查无数据'
         WHEN '03' THEN '查验不一致'
         WHEN '04' THEN '非本单位开具或取得'
       END AS returncode_cn,
       count(DISTINCT c.invoice_key) AS invoice_count
FROM cdp_dev.cstg.iih_cstg_leqi_check c
JOIN (SELECT DISTINCT invoice_key
      FROM cdp_dev.cstg.iih_cstg_te_invoice
      WHERE invoice_key IS NOT NULL) t ON c.invoice_key = t.invoice_key
WHERE c.found = false
  AND c.returncode IN ('02', '03', '04')
GROUP BY c.returncode
ORDER BY c.returncode;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（每类至多 10 张）。

-- COMMAND ----------

WITH detail AS (
  SELECT c.returncode,
         c.invoice_key,
         c.fplx_queried,
         c.kprq_input,
         c.checked_at,
         t.report_id AS report_number,
         t.invoice_no,
         t.invoice_date AS te_invoice_date,
         t.invoice_type_std,
         t.total_amount AS te_total_amount
  FROM cdp_dev.cstg.iih_cstg_leqi_check c
  JOIN cdp_dev.cstg.iih_cstg_te_invoice t ON c.invoice_key = t.invoice_key
  WHERE c.found = false
    AND c.returncode IN ('02', '03', '04')
),
ranked AS (
  SELECT *, row_number() OVER (PARTITION BY returncode ORDER BY invoice_key) AS rn
  FROM detail
)
SELECT returncode, invoice_key, fplx_queried, kprq_input, checked_at,
       report_number, invoice_no, te_invoice_date, invoice_type_std, te_total_amount
FROM ranked
WHERE rn <= 10
ORDER BY returncode, invoice_key;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 2.3 T&E 同一报销单号对应多个报销头
-- MAGIC 按报销单号汇总报销头个数，并核对各报销头的费用行数、费用金额合计、报销总额是否一致。

-- COMMAND ----------

WITH items AS (
  SELECT report_header_id, count(*) AS item_count, sum(amount) AS item_amount
  FROM cdp_dev.stg.te_r_report_item
  GROUP BY report_header_id
),
headers AS (
  SELECT h.report_id,
         h.report_header_id,
         h.created_at,
         h.report_total,
         coalesce(i.item_count, 0) AS item_count,
         coalesce(i.item_amount, 0) AS item_amount
  FROM cdp_dev.stg.te_r_report_header h
  LEFT JOIN items i ON h.report_header_id = i.report_header_id
),
versioned AS (
  SELECT *, count(*) OVER (PARTITION BY report_id) AS version_count
  FROM headers
),
by_report AS (
  SELECT report_id,
         max(version_count) AS version_count,
         count(DISTINCT item_count) AS distinct_item_counts,
         count(DISTINCT item_amount) AS distinct_item_amounts,
         count(DISTINCT report_total) AS distinct_report_totals,
         min(created_at) AS first_created_at,
         max(created_at) AS last_created_at
  FROM versioned
  WHERE version_count > 1
  GROUP BY report_id
)
SELECT count(*) AS report_count_with_multiple_headers,
       count_if(distinct_item_counts = 1 AND distinct_item_amounts = 1
                AND distinct_report_totals = 1) AS reports_with_identical_content
FROM by_report;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（200 个报销单号）。费用行数、费用金额、报销总额的“不同取值个数”均为 1，表示各报销头内容一致。

-- COMMAND ----------

WITH items AS (
  SELECT report_header_id, count(*) AS item_count, sum(amount) AS item_amount
  FROM cdp_dev.stg.te_r_report_item
  GROUP BY report_header_id
),
headers AS (
  SELECT h.report_id,
         h.report_header_id,
         h.created_at,
         h.report_total,
         coalesce(i.item_count, 0) AS item_count,
         coalesce(i.item_amount, 0) AS item_amount
  FROM cdp_dev.stg.te_r_report_header h
  LEFT JOIN items i ON h.report_header_id = i.report_header_id
),
versioned AS (
  SELECT *, count(*) OVER (PARTITION BY report_id) AS version_count
  FROM headers
)
SELECT report_id AS report_number,
       max(version_count) AS version_count,
       count(DISTINCT item_count) AS distinct_item_counts,
       count(DISTINCT item_amount) AS distinct_item_amounts,
       count(DISTINCT report_total) AS distinct_report_totals,
       min(created_at) AS first_created_at,
       max(created_at) AS last_created_at
FROM versioned
WHERE version_count > 1
GROUP BY report_id
ORDER BY version_count DESC, report_id
LIMIT 200;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 3.1 同一张发票用于多个报销单
-- MAGIC 同一张发票出现在不同报销单号下，一个报销头一行。`matched_amount_sum` 为该报销头分配给这张发票的费用金额合计。

-- COMMAND ----------

WITH refs AS (
  SELECT h.invoice_key,
         h.invoice_number,
         h.invoice_date,
         h.seller_name,
         h.total_amount,
         ref.report_number,
         ref.report_header_id,
         size(ref.expense_matches) AS expense_match_count,
         aggregate(
           ref.expense_matches,
           cast(0 AS decimal(28, 2)),
           (acc, x) -> cast(
             acc + coalesce(x.matched_amount, cast(0 AS decimal(18, 2)))
             AS decimal(28, 2)
           )
         ) AS matched_amount_sum
  FROM (
    SELECT invoice_key, invoice_number, invoice_date, seller_name,
           total_amount, source_references
    FROM cdp_dev.dwd.iih_invoice_header
    WHERE invoice_key IS NOT NULL
      AND exists(source_references, x -> x.source_system_code = 'te')
  ) h
  LATERAL VIEW explode(h.source_references) expanded AS ref
  WHERE ref.source_system_code = 'te'
),
cross_report AS (
  SELECT invoice_key
  FROM refs
  GROUP BY invoice_key
  HAVING count(DISTINCT report_number) > 1
)
SELECT r.invoice_key,
       r.invoice_number,
       r.invoice_date,
       r.seller_name,
       r.total_amount,
       r.report_number,
       r.expense_match_count,
       r.matched_amount_sum,
       s.approval_status,
       s.payment_status,
       s.report_total,
       s.created_at AS report_created_at
FROM refs r
JOIN cross_report c ON r.invoice_key = c.invoice_key
LEFT JOIN cdp_dev.stg.te_r_report_header s
  ON r.report_header_id = s.report_header_id
ORDER BY r.invoice_key, s.created_at, r.report_number;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 3.2 购方不在主体参照表
-- MAGIC 发票的购方税号没有对应的主体参照记录（或没有乐企平台编号），无法归属公司，也无法通过乐企查验。
-- MAGIC 以下按购方税号汇总。

-- COMMAND ----------

SELECT CASE WHEN h.buyer_tax_id RLIKE '^[1-9][0-9]{5}(19|20)[0-9]{2}(0[1-9]|1[0-2])(0[1-9]|[12][0-9]|3[01])[0-9]{3}[0-9Xx]$'
            THEN concat(substr(h.buyer_tax_id, 1, 6), '********', substr(h.buyer_tax_id, -4))
            ELSE h.buyer_tax_id END AS buyer_tax_id,
       h.source_system_code AS primary_source,
       count(*) AS invoice_count
FROM cdp_dev.dwd.iih_invoice_header h
WHERE h.source_system_code IN ('te', 'excel')
  AND h.buyer_tax_id IS NOT NULL
  AND NOT EXISTS (
    SELECT 1
    FROM cdp_dev.stg.iih_ref_org o
    WHERE upper(trim(o.nsrsbh)) = h.buyer_tax_id
      AND o.sydwptbh IS NOT NULL
      AND trim(o.sydwptbh) <> ''
  )
GROUP BY 1, 2
ORDER BY invoice_count DESC
LIMIT 100;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 4.1 乐企查验返回码 09
-- MAGIC 乐企查验接口文档只定义了 `00`、`01`、`02`、`03`、`04`，未说明 `09`。

-- COMMAND ----------

SELECT fplx_queried AS invoice_query_type_code,
       count(*) AS invoice_count,
       min(checked_at) AS first_checked_at,
       max(checked_at) AS last_checked_at
FROM cdp_dev.cstg.iih_cstg_leqi_check
WHERE returncode = '09'
GROUP BY fplx_queried
ORDER BY invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC 明细样例（20 张）。

-- COMMAND ----------

SELECT invoice_key,
       fplx_queried,
       kprq_input,
       returncode,
       checked_at
FROM cdp_dev.cstg.iih_cstg_leqi_check
WHERE returncode = '09'
ORDER BY checked_at DESC
LIMIT 20;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 4.2 乐企要素字段说明缺失
-- MAGIC 以下字段出现在乐企返回的特定要素中，能力说明文档未给出含义。按要素类型和字段名汇总出现次数，不输出字段值。
-- MAGIC - `cpyfpmxbList`：成品油要素，全部字段无说明。
-- MAGIC - `fpbqMap`：发票标签，`jyxxlyqdDm`、`sfzsgmfyhzhbq`、`sfzsxsfyhzhbq`、`hkfphm` 无说明。

-- COMMAND ----------

WITH groups AS (
  SELECT invoice_key,
         g.type AS group_type,
         g.data AS group_data
  FROM cdp_dev.cstg.iih_cstg_leqi_invoice
  LATERAL VIEW explode(
    from_json(ext_json, 'array<struct<type:string,data:string>>')
  ) e AS g
  WHERE ext_json IS NOT NULL
    AND g.type IN ('cpyfpmxbList', 'fpbqMap')
),
leaf_keys AS (
  SELECT invoice_key,
         group_type,
         k AS leaf_key
  FROM groups
  LATERAL VIEW explode(
    regexp_extract_all(group_data, '"([^"\\\\]+)"\\s*:\\s*[^\\s\\[{]', 1)
  ) kk AS k
)
SELECT group_type,
       leaf_key,
       count(*) AS leaf_occurrences,
       count(DISTINCT invoice_key) AS invoice_count
FROM leaf_keys
GROUP BY group_type, leaf_key
ORDER BY group_type, invoice_count DESC;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 4.3 乐企接口调用并发限制
-- MAGIC 该事项的证据来自 2026-11-11 发票池运行日志，不在表中，摘录如下：
-- MAGIC
-- MAGIC | 并发 | 调用情况 | 结果 |
-- MAGIC |---|---|---|
-- MAGIC | 8 | 11,883 张票，共 17,408 次调用（含复查） | 1,960 张票出现网关错误 `errorCode=500`，共 5,148 次调用 |
-- MAGIC | 2 | 对上述 1,960 张票重新调用 | 全部成功，无异常 |
-- MAGIC
-- MAGIC 同一批票在并发 2 时成功、并发 8 时返回网关错误。另有一批航空票在并发 8 时返回“查验不一致”（`03`），
-- MAGIC 抽取其中 20 张，用 Excel 原表的金额和开票时刻日期在并发 2 时重新查验，20 张全部返回成功。
-- MAGIC 请说明查验接口允许的并发数或每秒调用次数，以及高并发时是否可能返回非 `500` 的错误码。
