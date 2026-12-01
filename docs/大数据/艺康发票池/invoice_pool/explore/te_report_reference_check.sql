-- Databricks notebook source
-- MAGIC %md
-- MAGIC # T&E 报销单发票引用核对
-- MAGIC
-- MAGIC ## 目的
-- MAGIC 发票池按“一张发票一条记录”保存发票，并用 T&E 的报销引用判断发票被报销单使用的情况。
-- MAGIC 本笔记本只读，不修改任何表，用于定位 T&E 数据中会让同一张发票出现多次引用的记录，便于核实和处理。
-- MAGIC
-- MAGIC ## 术语
-- MAGIC | 名称 | 含义 |
-- MAGIC |---|---|
-- MAGIC | 报销单号 | 业务报销单编号，对应 `report_id` |
-- MAGIC | 报销头 | 一条报销单头记录，对应 `report_header_id`；同一报销单号可能有多条 |
-- MAGIC | 发票引用 | 某张发票挂在某个报销头下的一条记录，对应 `te_r_invoice` 的 `invoice_id` |
-- MAGIC
-- MAGIC ## 两类情况
-- MAGIC | 类别 | 判断 | 处理方 |
-- MAGIC |---|---|---|
-- MAGIC | 同一报销单号对应多个报销头 | 报销单号相同，报销头不同，金额与费用内容相同 | T&E 数据维护方核实原因，确认有效版本 |
-- MAGIC | 同一张发票用于多个报销单号 | 发票号码相同，报销单号不同 | 业务部门核实是否重复报销、替换或误挂 |
-- MAGIC
-- MAGIC ## 使用顺序
-- MAGIC 1. 运行第 1 节查看分布。
-- MAGIC 2. 第 2 节导出同一报销单号多个报销头的清单。
-- MAGIC 3. 第 3 节导出同一张发票用于多个报销单号的清单。
-- MAGIC 4. 第 4 节检查同一个报销头内是否重复挂同一张发票。
-- MAGIC
-- MAGIC 数据处理后，需要通知数据团队重新同步 T&E 数据：已从 T&E 删除的记录，不会自动从发票池同步删除。

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 1. 分布概览
-- MAGIC 统计同一张发票出现多条 T&E 引用的情况，按引用方式分类。
-- MAGIC
-- MAGIC | 字段 | 含义 |
-- MAGIC |---|---|
-- MAGIC | `duplicate_pattern` | 分类：同单不同头、跨报销单、同一报销头内重复、关联信息缺失 |
-- MAGIC | `primary_source` | 发票池中该发票的主来源（按来源优先级确定），不代表重复发生在该来源内 |
-- MAGIC | `te_reference_count` | 该发票的 T&E 引用条数 |
-- MAGIC | `report_count` | 涉及的不同报销单号个数 |
-- MAGIC | `header_count` | 涉及的不同报销头个数 |
-- MAGIC | `max_references_in_one_header` | 同一报销头内引用该发票的最大条数 |
-- MAGIC | `invoice_count` | 符合该情形的发票张数 |
-- MAGIC | `te_reference_rows` | 对应的 T&E 引用条数合计 |

-- COMMAND ----------

WITH te_refs AS (
  SELECT h.invoice_id,
         h.source_system_code AS primary_source,
         nullif(trim(ref.report_number), '') AS report_number,
         nullif(trim(ref.report_header_id), '') AS report_header_id
  FROM (
    SELECT invoice_id, source_system_code, source_references
    FROM cdp_dev.dwd.iih_invoice_header
    WHERE invoice_key IS NOT NULL
      AND exists(source_references, x -> x.source_system_code = 'te')
  ) h
  LATERAL VIEW explode(h.source_references) expanded AS ref
  WHERE ref.source_system_code = 'te'
),
header_groups AS (
  SELECT invoice_id,
         primary_source,
         report_number,
         report_header_id,
         count(*) AS references_in_header
  FROM te_refs
  GROUP BY invoice_id, primary_source, report_number, report_header_id
),
invoice_stats AS (
  SELECT invoice_id,
         primary_source,
         sum(references_in_header) AS te_reference_count,
         count(DISTINCT report_number) AS report_count,
         count(DISTINCT report_header_id) AS header_count,
         max(references_in_header) AS max_references_in_one_header,
         sum(CASE
           WHEN report_number IS NULL OR report_header_id IS NULL
           THEN references_in_header ELSE 0
         END) AS incomplete_reference_count
  FROM header_groups
  GROUP BY invoice_id, primary_source
  HAVING sum(references_in_header) > 1
),
classified AS (
  SELECT *,
         CASE
           WHEN incomplete_reference_count > 0 THEN '关联信息缺失'
           WHEN report_count > 1 THEN '跨报销单重复引用'
           WHEN max_references_in_one_header > 1 THEN '同一报销单头内重复引用'
           WHEN header_count > 1 THEN '同单不同头：待核版本'
           ELSE '其他：待核实'
         END AS duplicate_pattern
  FROM invoice_stats
)
SELECT duplicate_pattern,
       primary_source,
       te_reference_count,
       report_count,
       header_count,
       max_references_in_one_header,
       count(*) AS invoice_count,
       sum(te_reference_count) AS te_reference_rows
FROM classified
GROUP BY duplicate_pattern, primary_source,
         te_reference_count, report_count, header_count,
         max_references_in_one_header
ORDER BY duplicate_pattern, invoice_count DESC, primary_source;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 2. 同一报销单号对应多个报销头
-- MAGIC 只使用 T&E 原始表，列出有多个报销头的报销单号。
-- MAGIC
-- MAGIC | 字段 | 含义 |
-- MAGIC |---|---|
-- MAGIC | `version_count` | 该报销单号的报销头个数 |
-- MAGIC | `invoice_count` | 该报销头下挂的发票引用条数 |
-- MAGIC | `created_at` / `updated_at` | 报销头创建和更新时间 |
-- MAGIC
-- MAGIC 核实要点：
-- MAGIC - 同一报销单号下各报销头的金额、审批状态、支付状态是否一致。
-- MAGIC - 各报销头的创建时间是否分批出现，是否对应重复导入、重新提交或历史快照。
-- MAGIC - 确认应保留的有效报销头，其余按 T&E 的数据规则处理。

-- COMMAND ----------

WITH headers AS (
  SELECT h.report_id,
         h.report_header_id,
         h.created_at,
         h.updated_at,
         h.approval_status,
         h.payment_status,
         h.report_total,
         count(i.invoice_id) AS invoice_count
  FROM cdp_dev.stg.te_r_report_header h
  LEFT JOIN cdp_dev.stg.te_r_invoice i
    ON h.report_header_id = i.report_header_id
  GROUP BY h.report_id, h.report_header_id, h.created_at,
           h.updated_at, h.approval_status, h.payment_status, h.report_total
),
versioned AS (
  SELECT *,
         count(*) OVER (PARTITION BY report_id) AS version_count
  FROM headers
)
SELECT *
FROM versioned
WHERE version_count > 1
ORDER BY report_id, created_at;

-- COMMAND ----------

-- MAGIC %md
-- MAGIC ## 3. 同一张发票用于多个报销单号
-- MAGIC 列出出现在不同报销单号下的发票，一张发票在每个报销头下各占一行。
-- MAGIC
-- MAGIC | 字段 | 含义 |
-- MAGIC |---|---|
-- MAGIC | `matched_amount_sum` | 该报销头下分配给这张发票的费用金额合计 |
-- MAGIC | `expense_match_count` | 该报销头下关联的费用行数 |
-- MAGIC | `approval_status` / `payment_status` | 报销单审批和支付状态 |
-- MAGIC
-- MAGIC 核实要点：
-- MAGIC - 是否为同一笔费用被重复提交，需作废其中一张报销单。
-- MAGIC - 是否为报销单重新提交，旧单应作废。
-- MAGIC - 是否为一张发票按金额拆分到多张报销单，属于正常情况。
-- MAGIC - 是否为发票误挂，需要更正。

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
-- MAGIC ## 4. 同一个报销头内重复挂同一张发票
-- MAGIC 同一报销头下，同一张发票被引用多次。没有结果表示不存在这种情况。
-- MAGIC 有结果时需要核实是否同一张发票被重复添加到同一份报销单。

-- COMMAND ----------

WITH refs AS (
  SELECT h.invoice_key,
         ref.report_number,
         ref.report_header_id,
         ref.source_record_id
  FROM (
    SELECT invoice_key, source_references
    FROM cdp_dev.dwd.iih_invoice_header
    WHERE invoice_key IS NOT NULL
      AND exists(source_references, x -> x.source_system_code = 'te')
  ) h
  LATERAL VIEW explode(h.source_references) expanded AS ref
  WHERE ref.source_system_code = 'te'
)
SELECT invoice_key,
       report_number,
       report_header_id,
       count(*) AS reference_count,
       collect_list(source_record_id) AS reference_ids
FROM refs
GROUP BY invoice_key, report_number, report_header_id
HAVING count(*) > 1
ORDER BY reference_count DESC, invoice_key;
