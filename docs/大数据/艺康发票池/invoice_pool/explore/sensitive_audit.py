# Databricks notebook source
# MAGIC %md
# MAGIC # Audit · safe_payload 敏感值残留扫描（只读）
# MAGIC
# MAGIC 按客户确认口径（2026-11-03：账号含企业户/手机/带区号座机均脱敏）审计 STG 落库数据：
# MAGIC ① 任意位置明文 18 位身份证（含出生日期段校验；仅豁免税号键，
# MAGIC 　税号含身份证=自然人代开/个体户税号形态，发票法定要素保留）；
# MAGIC ② 证件键（…zjhm 结尾）的 15 位明文残留；
# MAGIC ③ 备注 bz 中明文手机号/带区号座机；④ 备注 bz 中过 Luhn 的银行卡号；
# MAGIC ⑤ 账号/电话/合一键（xsfzh/gmfzh/xsfdh/gmfdh/dzdh/yhzh）值内 ≥7 位连续数字明文残留。
# MAGIC 命中只展示打码片段与定位键（source_record_id），不回显完整敏感值。
# MAGIC 参数：`gjrq` 留空=全表。

# COMMAND ----------

dbutils.widgets.text("gjrq", "")

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

from pyspark.sql import functions as F

spark.catalog.setCurrentCatalog(CDP_CAT)  # use catalog
GJRQ = dbutils.widgets.get("gjrq")

stg = spark.table(f"{STG_DB}.{LEQI_REC_TBL}")
if GJRQ:
    stg = stg.filter(F.col("gjrq") == GJRQ)
total = stg.count()
print(f"扫描范围: gjrq={GJRQ or '全表'}  记录数={total}")

# Java 正则（rlike 用；与 Utils 的 EMBED_* 同口径）
# ① 豁免与 sanitize 同构：仅税号类键按 sbh 后缀（有界变宽 lookbehind，Java 支持）；
# 11-03 口径账号键不再豁免（xsfzh/gmfzh 应已打星，出现明文即残留）
J_ID18 = (r'(?<!\d)(?<!"[\w]{0,30}sbh": ")'
          r'\d{6}(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)')
J_ZJHM15 = r'"\w*zjhm": "\d{15}"'
J_PHONE = r'(?<!\d)1[3-9]\d{9}(?!\d)'
J_TEL = r'(?<![\d-])0\d{2,3}-\d{7,8}(?![\d-])'
J_CARD = r'(?<!\d)\d{13,19}(?!\d)'
# ⑤ 账号/电话/合一键值内 ≥7 位连续数字（打码后应为星号，出现即漏网）
J_PLAIN_KEYS = r'"(xsfzh|gmfzh|xsfdh|gmfdh|xsfdzdh|gmfdzdh|xsfyhzh|gmfyhzh)": "[^"]*\d{7}'


def mask(value: str) -> str:
    return value[:4] + "*" * (len(value) - 6) + value[-2:] if len(value) > 6 else "*" * len(value)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 全 payload：明文 18 位身份证

# COMMAND ----------

id_hits = stg.filter(F.col("safe_payload").rlike(J_ID18))
n_id = id_hits.count()
print(f"① 明文18位身份证命中 = {n_id}")
if n_id:
    display(id_hits.select(
        "source_record_id", "fplx", "gjrq", "record_status",
        F.regexp_extract("safe_payload", J_ID18, 0).alias("hit_raw"))
        .withColumn("hit_masked", F.expr("concat(substring(hit_raw,1,4), '****', substring(hit_raw,-2,2))"))
        .drop("hit_raw").limit(50))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 身份证键的 15 位明文残留

# COMMAND ----------

z15_hits = stg.filter(F.col("safe_payload").rlike(J_ZJHM15))
n_z15 = z15_hits.count()
print(f"② zjhm/sfzjhm 键 15 位明文命中 = {n_z15}")
if n_z15:
    display(z15_hits.select("source_record_id", "fplx", "gjrq").limit(50))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 备注 bz：明文手机号 / 银行卡号（Luhn 驱动端复核）

# COMMAND ----------

bz_df = (stg.select("source_record_id", "fplx", "gjrq",
                    F.get_json_object("safe_payload", "$.bz").alias("bz"))
         .filter(F.col("bz").isNotNull()))

phone_hits = bz_df.filter(F.col("bz").rlike(J_PHONE) | F.col("bz").rlike(J_TEL))
n_phone = phone_hits.count()
print(f"③ 备注明文手机号/带区号座机命中 = {n_phone}")
if n_phone:
    display(phone_hits.select("source_record_id", "fplx", "gjrq").limit(50))

# 卡号候选先正则粗筛，驱动端 Luhn 复核（候选量小，collect 安全上限 2000）
card_cand = bz_df.filter(F.col("bz").rlike(J_CARD)).limit(2000).collect()
card_hits = []
for row in card_cand:
    for m in EMBED_CARD.finditer(row.bz):
        if _luhn_ok(m.group()):
            card_hits.append((row.source_record_id, row.fplx, row.gjrq, mask(m.group())))
            break
print(f"④ 备注银行卡号（过 Luhn）命中 = {len(card_hits)}  （候选 {len(card_cand)} 行）")
for h in card_hits[:20]:
    print("  ", h)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3b. 账号/电话/合一键明文残留（11-03 新口径）

# COMMAND ----------

plain_hits = stg.filter(F.col("safe_payload").rlike(J_PLAIN_KEYS))
n_plain = plain_hits.count()
print(f"⑤ 账号/电话/合一键明文残留 = {n_plain}")
if n_plain:
    display(plain_hits.select(
        "source_record_id", "fplx", "gjrq", "record_status",
        F.regexp_extract("safe_payload", J_PLAIN_KEYS, 1).alias("hit_key")).limit(50))

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 审计结论

# COMMAND ----------

violations = n_id + n_z15 + n_phone + len(card_hits) + n_plain
print(f"记录数={total}  ①18位身份证={n_id}  ②15位键残留={n_z15}  ③备注电话={n_phone}  ④备注银行卡={len(card_hits)}  ⑤账号电话键残留={n_plain}")
print("✔ 审计通过：safe_payload 无敏感残留" if violations == 0
      else f"✘ 共 {violations} 处残留——确认采集代码为最新口径后，按命中 gjrq 重跑 WF-A 覆盖")
