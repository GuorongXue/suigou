# Databricks notebook source
# MAGIC %md
# MAGIC # Explore · 单张发票查询（不写表）
# MAGIC
# MAGIC 调用 Utils 公共方法 `leqi_check_invoice`（与 WF-B 定向查验同一实现），仅展示脱敏票面。
# MAGIC 每次运行前核对全部 widget，避免沿用上次的发票参数。
# MAGIC `nsrsbh` 为已开通主体税号；平台编号从当前环境 ref_org 获取，不受 active_flag 限制。
# MAGIC `kprq` 为开票日期 yyyyMMdd，不是归集日。
# MAGIC 仅需填写 nsrsbh、fphm、kprq；fplx 留空时依次尝试 81（数电专票）、82（数电普票），取得成功票面即停止。
# MAGIC 未取得成功票面不等于假票或发票不存在；自动尝试仅覆盖 81/82，不覆盖其他票类。
# MAGIC `kpje` 依票种填写：81/82/51/61/83 为价税合计，01/02/03/08/85/87 为不含税金额，15/84/88 为车价合计。
# MAGIC 传统票类 01/02/03/04/08/10/11/14/15 必填 fpdm；jym 如需填写，传后六位。
# MAGIC 单张查验返回码不能照搬增量接口的 04 空包语义。

# COMMAND ----------

for parameter in ("nsrsbh", "fplx", "fphm", "kprq", "fpdm", "jym", "kpje"):
    dbutils.widgets.text(parameter, "")

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import json
import math
import re
from datetime import datetime

spark.catalog.setCurrentCatalog(CDP_CAT)

parameters = {name: dbutils.widgets.get(name).strip()
              for name in ("nsrsbh", "fplx", "fphm", "kprq", "fpdm", "jym", "kpje")}
if any(not parameters[name] for name in ("nsrsbh", "fphm", "kprq")):
    raise ValueError("请填写 nsrsbh、fphm、kprq；fplx 可留空尝试 81/82")
if not re.fullmatch(r"\d{8}", parameters["kprq"]):
    raise ValueError("kprq 必须为 yyyyMMdd")
datetime.strptime(parameters["kprq"], "%Y%m%d")

candidate_types = [parameters["fplx"]] if parameters["fplx"] else ["81", "82"]
if parameters["fplx"] and parameters["fplx"] not in LEQI_TRADITIONAL_FPLX | LEQI_DIGITAL_FPLX:
    raise ValueError("fplx 不在接口支持的 19 个票类中")
if parameters["fplx"] in LEQI_TRADITIONAL_FPLX and not parameters["fpdm"]:
    raise ValueError("该票类需填写 fpdm")
if any(invoice_type in LEQI_DIGITAL_FPLX for invoice_type in candidate_types) and not re.fullmatch(r"\d{20}", parameters["fphm"]):
    raise ValueError("该票类需填写 20 位发票号码")
if parameters["jym"] and not re.fullmatch(r"\d{6}", parameters["jym"]):
    raise ValueError("jym 请填写校验码后六位")

kpje_value = None
if parameters["kpje"]:
    if not re.fullmatch(r"-?\d+(?:\.\d{1,2})?", parameters["kpje"]):
        raise ValueError("kpje 应为最多两位小数的金额，不含逗号或货币符号")
    kpje_value = float(parameters["kpje"])
    if not math.isfinite(kpje_value):
        raise ValueError("kpje 超出有效数值范围")

sydwptbh = leqi_platform_number(parameters["nsrsbh"])

# COMMAND ----------

outcome = leqi_check_invoice(sydwptbh, parameters["nsrsbh"], parameters["fphm"], parameters["kprq"],
    fplx=parameters["fplx"] or None, fpdm=parameters["fpdm"] or None,
    jym=parameters["jym"] or None, kpje=kpje_value)
print(f"fplx={outcome['fplx']} returncode={outcome['returncode']}")
if outcome["invoice"] is not None:
    print(f"成功取得票面：fplx={outcome['fplx']} flagged={outcome['flagged']}")
    print(json.dumps(outcome["invoice"], ensure_ascii=False, indent=2))
else:
    print("所尝试票类均未取得成功票面，不代表假票或发票不存在；请按返回码核对，必要时补充金额或校验码。")