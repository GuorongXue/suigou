# Databricks notebook source
# MAGIC %md
# MAGIC # Utils · 发票池公共方法
# MAGIC
# MAGIC 头部链式引入 Constants，逻辑本只需 `%run …/include/Utils` 一条。
# MAGIC HTTP 请求（连接池+重试）、敏感过滤、北京时间、DeltaTable 幂等 MERGE。
# MAGIC 数据操作走 PySpark/DeltaTable API，不写 SQL 语句；表名由调用方拼好传入。
# MAGIC 安全纪律：请求失败抛异常但不回显响应报文；敏感口径待客户确认后更新 DENY_KEYS。

# COMMAND ----------

# MAGIC %run ./Constants

# COMMAND ----------

import base64
import gzip
import json
import re
import time
from datetime import datetime, timedelta, timezone
from functools import reduce

import requests
from delta.tables import DeltaTable
from pyspark.sql import functions as F
from requests.adapters import HTTPAdapter

# COMMAND ----------

# MAGIC %md
# MAGIC ## HTTP

# COMMAND ----------

CONNECT_TIMEOUT = 10     # 连接超时（秒）
SOCKET_TIMEOUT = 90      # 读取超时（秒），覆盖乐企冷启动实测 32.6s
RETRY_COUNT = 3          # 连接/超时类异常重试次数
RETRY_INTERVAL = 1.0     # 重试间隔（秒）
POOL_SIZE = 20           # 连接池大小

_session = requests.Session()
_session.mount("https://", HTTPAdapter(pool_connections=POOL_SIZE, pool_maxsize=POOL_SIZE))


def http_post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    """POST JSON 请求并解析 JSON 响应。

    连接池复用；仅对连接/超时类异常重试 RETRY_COUNT 次；HTTP 状态非 2xx 直接抛错。
    失败抛 RuntimeError（调用方台账需要失败原因），异常信息只含 URL 与异常类名，不含响应报文。

    :param url: 请求地址
    :param payload: JSON 请求体
    :param headers: 自定义请求头，缺省 Content-Type: application/json
    :return: 响应 JSON（dict）
    """
    last_exc = None
    for attempt in range(1, RETRY_COUNT + 1):
        try:
            reply = _session.post(url, json=payload, headers=headers,
                                  timeout=(CONNECT_TIMEOUT, SOCKET_TIMEOUT))
            reply.raise_for_status()
            return reply.json()
        except (requests.ConnectionError, requests.Timeout) as exc:
            last_exc = exc
            print(f"[Utils] 连接/超时异常，第 {attempt} 次重试: {type(exc).__name__}")
            time.sleep(RETRY_INTERVAL)
    raise RuntimeError(f"[Utils] 重试 {RETRY_COUNT} 次仍失败 url={url} "
                       f"reason={type(last_exc).__name__}")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 敏感过滤

# COMMAND ----------

# 客户确认口径（2026-11-03 三轮，覆盖 10-29 保留条款）：乐企/Excel 同规则——
# ① 身份证号、银行账号（含企业账户）、手机号、带区号座机号均脱敏，无论独立字段还是文本内嵌；
# ② 策略：身份证字段置 NULL（沿用既定口径），账号/电话打 *（保留位数，区分源头无值与已脱敏）；
# ③ 含 * 不代表整值安全，账号/电话仍按字段规则处理；税号含身份证形态（自然人代开/个体户） 2026-11-11 起池内不保留明文，统一在 STG/CSTG 掩码。
DENY_KEYS = set()
# 已知身份证键=键名以 zjhm（证件号码）结尾：zjhm/sfzjhm/hzsfzjhm(医疗要素患者证件号,2026-10-29实测)等；
# 明文置 NULL 不标 REVIEW（预期内）；带*脱敏值不命中正则自然保留
ID_KEY_SUFFIX = "zjhm"
ID_KEYS = {"traveler_id_no"}
# 自由文本键（乐企备注 bz；Excel 中文列"备注"）：做内嵌号码打码
FREE_TEXT_KEYS = {"bz", "备注", "remark", "remarks", "business_purpose", "comment"}
# 独立账号/电话键（普查实锤键名，不按后缀猜：jydh=28位交易单号会被误伤）：整值打 *
ACCOUNT_KEYS = {"xsfzh", "gmfzh"}
PHONE_KEYS = {"xsfdh", "gmfdh"}
# 传统票合一键（开户行+账号 / 地址+电话）：语境内 ≥7 位连续数字（含内嵌-）全打 *，
# 保留开户行名/地址；实测 xsfdzdh 存在裸 8 位座机（无区号），门牌/楼层数字短不命中
COMBO_MASK_KEYS = {"xsfdzdh", "gmfdzdh", "xsfyhzh", "gmfyhzh",
                   "buyer_address_phone", "seller_address_phone",
                   "buyer_bank_account", "seller_bank_account"}
COMBO_NUM = re.compile(r"\d[\d-]{5,}\d")
# 整值形态：任意键值恰为手机号/带区号座机 → 打 *（"无论在哪个字段"的兜底）
PHONE_VALUE = re.compile(r"1[3-9]\d{9}")
TEL_VALUE = re.compile(r"0\d{2,3}-\d{7,8}")
# 身份证形态：出生日期段必须合法，避免误杀 18 位纯数字税号（实测 913100006958274416 曾全量误标）
ID_18 = re.compile(r"^\d{6}(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}[\dXx]$")
ID_15 = re.compile(r"^\d{6}\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}$")
# 自由文本内嵌形态（前后非数字边界，防截断单号子串）
EMBED_ID = re.compile(r"(?<!\d)\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")
EMBED_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
EMBED_TEL = re.compile(r"(?<![\d-])0\d{2,3}-\d{7,8}(?![\d-])")
EMBED_CARD = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
EMBED_ACCOUNT = re.compile(
    r"(?P<label>(?:银行|信用社)(?:[^\d\s:：,，;；]{0,30}(?:支行|分行|营业部|分理处))?"
    r"[ \t]*[:：][ \t]*|(?:银行账号|银行账户|开户账号|收款账号|付款账号|账户号码|账号|帐号|卡号)"
    r"[ \t]*[:：=]?[ \t]*)(?P<number>[\d*](?:[ \t-]?[\d*]){6,})(?![\d*])")
# 税号/信用代码类键不做值形态检查与置NULL（nsrsbh/sbh 结尾）：企业税号原值保留；身份证形态（自然人代开/个体户）按 mask_personal_tax_id 掩码
ID_SKIP_KEY_SUFFIX = ("nsrsbh", "sbh")
ID_SKIP_KEYS = {"buyer_tax_id", "seller_tax_id"}
# 身份证形态税号：18位身份证（出生日期段合法）可带≤⁠2位字母数字后缀（个体户）。统一社会信用代码以 9/Y 开头，身份证行政区划首位不会是9，以此避免误模企业税号
PERSONAL_TAX_ID = re.compile(
    r"^(\d{6})(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(\d{3}[\dXx])([A-Z0-9]{0,2})$")


def mask_personal_tax_id(value):
    """身份证形态税号→前6位+8个*+后4位(+后缀)；其余原样返回。STG/CSTG统一处理，池内不存自然人证件号明文。"""
    if not isinstance(value, str):
        return value
    text = value.strip()
    matched = PERSONAL_TAX_ID.fullmatch(text)
    if matched is None or text.startswith("9"):
        return value
    return f"{matched.group(1)}********{matched.group(2)}{matched.group(3)}"


def _luhn_ok(digits: str) -> bool:
    """无明确账号语境的 13-19 位候选须过 Luhn 校验，避免订单号误伤。"""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def _mask_free_text(text: str) -> str:
    """文本内嵌号码打码；明确银行/账号语境不依赖 Luhn，其余卡号候选仍须校验。"""
    text = EMBED_ACCOUNT.sub(
        lambda match: match.group("label") + re.sub(r"\d", "*", match.group("number")), text)
    text = EMBED_ID.sub(lambda m: "*" * len(m.group()), text)
    text = EMBED_PHONE.sub(lambda m: "*" * len(m.group()), text)
    text = EMBED_TEL.sub(lambda m: "*" * len(m.group()), text)
    return EMBED_CARD.sub(
        lambda m: "*" * len(m.group()) if _luhn_ok(m.group()) else m.group(), text)


def sanitize(node, key: str = ""):
    """递归过滤票面 JSON 中的敏感内容（2026-11-03 客户口径，乐企/Excel 共用）。

    ① 身份证键（zjhm 结尾）明文（18/15 位）→ 置 None，不标记（预期内）；
    ② 自由文本键（FREE_TEXT_KEYS）→ 内嵌身份证/手机/座机/银行卡子串打 *，保留其余文本；
    ③ 账号/电话键（ACCOUNT_KEYS/PHONE_KEYS）→ 整值打 *；合一键（COMBO_MASK_KEYS）→ ≥7 位数字段打 *；
    ④ 任意键整值恰为手机号/带区号座机 → 打 *；未知键 18 位身份证形态 → 置 None + REVIEW 待核；
    ⑤ 含 * 仍执行上述规则，不作整值豁免；税号类键（nsrsbh/sbh 结尾）跳过值检，仅对身份证形态税号做 mask_personal_tax_id 掩码。

    :param node: 任意 JSON 节点（dict/list/标量）
    :param key: 当前节点的键名（递归内部使用）
    :return: (过滤后的节点, flagged)；flagged=True 表示未知键命中身份证形态，调用方应标记 REVIEW
    """
    if isinstance(node, dict):
        clean, flagged = {}, False
        for k, value in node.items():
            if k in DENY_KEYS:
                continue
            clean[k], hit = sanitize(value, k)
            flagged = flagged or hit
        return clean, flagged
    if isinstance(node, list):
        pairs = [sanitize(item, key) for item in node]
        return [value for value, _ in pairs], any(hit for _, hit in pairs)
    if isinstance(node, str) and not key.endswith(ID_SKIP_KEY_SUFFIX) and key not in ID_SKIP_KEYS:
        if key in FREE_TEXT_KEYS:
            return _mask_free_text(node), False
        v = node.strip()
        if key in ACCOUNT_KEYS or key in PHONE_KEYS:
            return ("*" * len(v), False) if v else (node, False)
        if key in COMBO_MASK_KEYS:
            return COMBO_NUM.sub(lambda m: "*" * len(m.group()), node), False
        if PHONE_VALUE.fullmatch(v) or TEL_VALUE.fullmatch(v):
            return "*" * len(v), False
        if ID_18.fullmatch(v):
            return None, not (key.endswith(ID_KEY_SUFFIX) or key in ID_KEYS)
        if (key.endswith(ID_KEY_SUFFIX) or key in ID_KEYS) and ID_15.fullmatch(v):
            return None, False
    if isinstance(node, str) and (key.endswith(ID_SKIP_KEY_SUFFIX) or key in ID_SKIP_KEYS):
        return mask_personal_tax_id(node), False
    return node, False

# COMMAND ----------

# MAGIC %md
# MAGIC ## 时间

# COMMAND ----------

BEIJING = timezone(timedelta(hours=8))


def get_beijing_time(offset_days: int = 0, fmt: str = "%Y%m%d") -> str:
    """取北京时间日期字符串（serverless 会话时区为 UTC，不能用本地时间）。

    :param offset_days: 偏移天数，-1 为昨天
    :param fmt: strftime 格式，缺省 yyyyMMdd
    :return: 格式化日期字符串
    """
    return (datetime.now(BEIJING) + timedelta(days=offset_days)).strftime(fmt)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 存表

# COMMAND ----------

def merge_upsert(df, target_table: str, key_cols: list[str]):
    """按业务键对目标 Delta 表做幂等 upsert（命中更新全列，未命中插入全列）。

    要求目标表已存在；df 列集与目标表一致。重跑同键数据结果不变。

    :param df: 源 DataFrame
    :param target_table: 目标表名（调用方拼好，如 f"{STG_DB}.{XXX_TBL}"，依赖已 use catalog）
    :param key_cols: 业务键列名列表，逐列相等联合匹配
    """
    condition = reduce(lambda a, b: a & b,
                       [F.col(f"t.{c}") == F.col(f"s.{c}") for c in key_cols])
    (DeltaTable.forName(spark, target_table).alias("t")  # noqa: F821 — spark 为 notebook 内置
        .merge(df.alias("s"), condition)
        .whenMatchedUpdateAll()
        .whenNotMatchedInsertAll()
        .execute())

# COMMAND ----------

# MAGIC %md
# MAGIC ## 乐企单票接口（WF-B 定向查验 / WF-E 状态刷新 / explore 探针共用）
# MAGIC 增量归集链仍在 wf_a_leqi_ingest；这里只提供单票能力，调用方自行控制调用量与落表。
# MAGIC 查无/异常/缺参不等于假票；单张查验返回码不能照搬增量接口的 04 空包语义。

# COMMAND ----------

# 票类口径（查验/状态接口文档）：传统票需传 fpdm；数电等票类传 20 位 fphm
LEQI_TRADITIONAL_FPLX = {"01", "02", "03", "04", "08", "10", "11", "14", "15"}
LEQI_DIGITAL_FPLX = {"51", "61", "81", "82", "83", "84", "85", "86", "87", "88"}
# 状态接口返回字段白名单（邮链乐企接口说明 v3），returnmsg 不回传防敏感回显
LEQI_STATUS_FIELDS = ("returncode", "fpdm", "fphm", "kprq", "fpzt", "ycpzzt", "hzsdbs",
                      "fpyt", "rzzt", "cpyycbs", "cktsldm", "zzsyhyt", "xfsyt", "jdcycbs")


def leqi_call(to: str, sydwptbh: str, **params) -> dict:
    """乐企网关单次调用：剥信封返回 result；网关失败只抛 errorCode，不回显报文。

    :param to: 接口路径，如 /customize/checkInputInvoice
    :param sydwptbh: 使用单位平台编号
    :param params: 其余请求参数；值为 None 或空串的键不发送
    :return: 接口 result dict
    """
    payload = {"to": to, "sydwptbh": sydwptbh,
               **{k: v for k, v in params.items() if v not in (None, "")}}
    envelope = http_post_json(LEQI_URL, payload)
    if envelope.get("error"):
        raise RuntimeError(f"乐企网关失败 to={to} errorCode={envelope.get('errorCode')}")
    result = envelope.get("result")
    if not isinstance(result, dict):
        raise RuntimeError(f"乐企接口 result 结构异常 to={to}，不回显原始报文")
    return result


def leqi_platform_number(nsrsbh: str) -> str:
    """按主体税号取乐企平台编号；要求 ref_org 有且仅有一条，不受 active_flag 限制。"""
    rows = (spark.table(f"{STG_DB}.{ORG_REF_TBL}")  # noqa: F821 — spark 为 notebook 内置
            .filter(F.col("nsrsbh") == nsrsbh).select("sydwptbh").limit(2).collect())
    if len(rows) != 1 or not rows[0].sydwptbh:
        raise ValueError(f"ref_org 中主体 {nsrsbh} 的平台编号记录不是恰好一条有效值")
    return rows[0].sydwptbh


def leqi_check_invoice(sydwptbh: str, nsrsbh: str, fphm: str, kprq: str,
                       fplx: str | None = None, fpdm: str | None = None,
                       jym: str | None = None, kpje: float | None = None) -> dict:
    """单张查验 /customize/checkInputInvoice：内存解码 cyjgxx 并敏感过滤后返回票面。

    fplx 留空时依次尝试 81/82（仅覆盖这两类，不覆盖其他票类）；传统票类调用方必须传 fpdm。
    :return: {"fplx": 实际命中票类, "returncode": 最后一次返回码,
              "invoice": 脱敏票面 dict 或 None, "flagged": 过滤器是否发现未知键敏感形态}
    """
    if not (fphm and kprq):
        raise ValueError("单张查验必须提供 fphm 与 kprq（yyyyMMdd）")
    outcome = {"fplx": None, "returncode": None, "invoice": None, "flagged": False}
    for invoice_type in ([fplx] if fplx else ["81", "82"]):
        result = leqi_call("/customize/checkInputInvoice", sydwptbh, nsrsbh=nsrsbh,
                           fplx=invoice_type, fphm=fphm, kprq=kprq, fpdm=fpdm, jym=jym, kpje=kpje)
        outcome.update(fplx=invoice_type, returncode=result.get("returncode"))
        if result.get("returncode") == "00" and result.get("cyjgxx"):
            try:
                invoice = json.loads(gzip.decompress(base64.b64decode(result["cyjgxx"])).decode("utf-8"))
            except Exception:
                raise RuntimeError("查验票面解码失败，不回显原始报文") from None
            safe_invoice, flagged = sanitize(invoice)
            outcome.update(invoice=safe_invoice, flagged=flagged)
            return outcome
    return outcome


def leqi_invoice_status(sydwptbh: str, nsrsbh: str, fplx: str, fphm: str, kprq: str,
                        fpdm: str | None = None) -> dict:
    """发票用途状态查询 /customize/getInvUseStatusInfo：按文档白名单返回状态字段。

    fpzt 发票状态 / ycpzzt 异常凭证状态 / hzsdbs 红字锁定 / fpyt 用途 / rzzt 入账状态等；
    非 00 返回码时状态字段可为空，调用方按 returncode 判定，不默认正常。
    """
    result = leqi_call("/customize/getInvUseStatusInfo", sydwptbh,
                       nsrsbh=nsrsbh, fplx=fplx, fphm=fphm, kprq=kprq, fpdm=fpdm)
    return {name: result.get(name) for name in LEQI_STATUS_FIELDS}
