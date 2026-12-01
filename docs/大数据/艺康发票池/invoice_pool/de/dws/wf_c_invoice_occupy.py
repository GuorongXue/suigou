# Databricks notebook source
# MAGIC %md
# MAGIC # WF-C · 共享占用服务
# MAGIC **作用**：统一处理T&E、采购等业务端的发票占用申请，登记占用归属并返回逐票结果，防止同票被不同请求重复占用。
# MAGIC 每批最多100条，批量读取、提交日志、条件占用和回执；同票请求按原顺序分轮处理，逐批输出进度。
# MAGIC
# MAGIC **输入与输出**（catalog和表名取Constants）：
# MAGIC - 读取`dws.iih_occupy_request`启动快照中的全部`PENDING`，按提交时间及确定性字段顺序处理，不限最近一批或某个来源。
# MAGIC - 从`dws.iih_invoice_summary`读取票面、验真、税检及当前占用；从DWD票头补读官方状态和红蓝关联。
# MAGIC - 条件更新核心表的7个占用字段；向`dws.iih_occupy_result`追加日志；向请求表回写状态、原因、处理时间和运行号。不覆盖票面、验真或税检结果。
# MAGIC
# MAGIC **处理流程**：校验请求和WF-B就绪状态→匹配池内唯一发票→核对身份、发布状态、验真、坏票及占用归属→INTENT日志→条件占用→OUTCOME日志→请求回执。
# MAGIC - 结果包括`SUCCESS`、`CONFLICT`、`NOT_FOUND`、`CHECK_INCOMPLETE`、`NOT_ELIGIBLE`、`INVALID_REQUEST`；具体原因见`result_detail`。
# MAGIC - 同请求重试按事件恢复，已占用但回执未完成时补写，不重复增加占用版本；其他请求不能覆盖原占用。
# MAGIC - 单项异常保留`PENDING`，继续处理其余请求；最后报告失败，已成功提交的结果不回滚。重跑沿用原请求，不重新提交。
# MAGIC
# MAGIC **当前策略**：开启税检，按请求source_system选择已落库的采购/T&E轨道；TE走T&E，未配置来源不默认放行。WARN仅提示，BLOCK或税检未完成不得占用；身份、验真、坏票、红蓝关联与占用冲突仍校验。
# MAGIC **运行边界**：整本运行会真实占用并回写，无预演模式。共享Job须并发1、开启排队并与WF-B错峰；请求写入权限和历史占用基线由部署侧落实。本程序不提供释放、查验或税检重算。

# COMMAND ----------

# MAGIC %run ../../include/Utils

# COMMAND ----------

import hashlib
import json
import re
from datetime import datetime
from itertools import islice
from delta.tables import DeltaTable
from pyspark.sql import functions as F, types as T

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 业务策略

# COMMAND ----------

# 仅配置税检轨道，不限制调用权限；采购来源码确认后映射到purchase。
TAX_POLICY = dict(skip_tax_check=False, track_by_source={"TE": "te"})
BATCH_SIZE = 100

STATUS_POLICY = WFC_STATUS_POLICY

# 兼容 Excel 等来源的中文状态文本：按前缀匹配，“已红冲-部分”等扩展文本也按坏票拦截。
DENIED_SOURCE_STATUS_PREFIXES = ("已作废", "已红冲")
# 来源文本须精确为“正常”，并且未作废、未冲销且为蓝票，才构成来源侧正常确认；空值不视为正常。
NORMAL_SOURCE_STATUS = "正常"

# 业务端提交的 9 列：共同构成请求内容指纹，回写回执时也逐列匹配，避免写到内容已变更的请求。
# 内容指纹包含全部 9 列；幂等事件键只取其中 6 列，不含 business_type、voucher_no、submitted_at。
REQUEST_FIELDS = (
    "request_id",       # 业务请求号；同一批请求可有多张票，不是每张票在池内的唯一标识。
    "source_system",    # 申请来源系统，作为事件键和占用归属的一部分；不用于调用授权。
    "business_type",    # 业务类型，作为请求内容保留；不据此猜测采购/T&E税检轨道。
    "doc_id",           # 业务单据号，成功占用后写入 occupy_doc_id；同单据换请求号不自动视为幂等。
    "voucher_no",       # 可选凭证号；不参与事件键，但提交后变更仍会改变请求内容指纹。
    "invoice_no",       # 发票号码：20位数电号，或8位传统票号；须用字符串保留前导零。
    "invoice_code",     # 传统票必填10/12位代码，与票号一起定位；20位数电号定位不依赖此列。
    "invoice_id",       # 可选的业务端发票行号，参与事件键；不是池内 invoice_id，也不是 pool_invoice_id。
    "submitted_at",     # 必填 datetime，作为请求排序的首要依据；不参与事件键，但参与内容指纹。
)

# 核心表占用域的 7 列：用于记录提交前后快照，实际占用也只更新这些列，不覆盖票面、验真或税检字段。
# data_version 是额外的条件提交校验项，用于防止票面/税检已变化后仍按旧判断占用，不属于此占用快照。
OCCUPANCY_FIELDS = (
    "occupancy_status",     # FREE=空闲，OCCUPIED=已占；未知状态不可直接占用，FREE残留归属也会拦截。
    "occupy_source",        # 当前占用来源，对应成功请求的 source_system。
    "occupy_doc_id",        # 当前占用单据，对应成功请求的 doc_id。
    "occupy_request_id",    # 当前占用请求号，对应成功请求的 request_id。
    "occupied_at",          # 核心表成功占用时的时间，不使用业务提交时间代替。
    "occupancy_version",    # 占用版本号；条件提交须与读取时一致，成功占用后加 1，防止并发覆盖。
    "occupancy_event_id",   # 确定性幂等事件键；与归属一起确认同一事件，供中断恢复时避免重复占用。
)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 请求契约：身份、校验与幂等摘要
# MAGIC - request_identity：稳定事件键（来源+请求号+单据+票据身份），同一请求项重试得到同一 event_id，是恢复协议的锚点；
# MAGIC   故意不含 voucher_no/submitted_at，补填凭证号不改变事件身份。
# MAGIC - request_fingerprint：全部 9 列的内容摘要，用于识别“同一请求项被篡改”（REQUEST_CONTENT_CHANGED）。
# MAGIC - validate_request 只做格式校验：必填字段、票号形态（20位数电 或 8位传统号+10/12位代码）；
# MAGIC   不碰池内数据，池内判定全部在 decide_occupancy。

# COMMAND ----------


def text(value):
    return str(value).strip() if value is not None else ""


def stable_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
        separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def request_identity(request):
    return stable_hash([text(request.get(name)) for name in
        ("source_system", "request_id", "doc_id", "invoice_no", "invoice_code", "invoice_id")])


def request_fingerprint(request):
    return stable_hash({name: request.get(name) for name in REQUEST_FIELDS})


def validate_request(request):
    if any(not text(request.get(name)) for name in
            ("request_id", "source_system", "business_type", "doc_id", "invoice_no")):
        return "REQUEST_FIELDS_MISSING"
    if any(request.get(name) is not None and (not isinstance(request[name], str) or
            request[name] != request[name].strip()) for name in REQUEST_FIELDS if name != "submitted_at"):
        return "REQUEST_TEXT_INVALID"
    if not isinstance(request.get("submitted_at"), datetime):
        return "SUBMITTED_AT_INVALID"
    number, code = text(request.get("invoice_no")), text(request.get("invoice_code"))
    if not (re.fullmatch(r"[0-9]{20}", number) or
            (re.fullmatch(r"[0-9]{8}", number) and re.fullmatch(r"(?:[0-9]{10}|[0-9]{12})", code))):
        return "INVOICE_IDENTITY_INVALID"
    return None


def validate_tax_policy(tax_policy):
    if not isinstance(tax_policy.get("skip_tax_check", False), bool):
        return "TAX_POLICY_INVALID"
    tracks = tax_policy.get("track_by_source", {})
    if not isinstance(tracks, dict) or any(not isinstance(source, str) or not text(source)
            or track not in {"purchase", "te"} for source, track in tracks.items()):
        return "TAX_POLICY_INVALID"
    if not tax_policy.get("skip_tax_check", False) and tax_policy.get("track") not in {"purchase", "te"} and not tracks:
        return "TAX_TRACK_NOT_CONFIGURED"
    return None

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 占用判定纯函数（不碰 Spark，离线可测）
# MAGIC decide_occupancy 的判定顺序即业务优先级，每张票只返回第一个命中的结论：
# MAGIC 1. 池内无此票 → NOT_FOUND（不等于假票，业务端走 WF-F 回查）；
# MAGIC 2. 不按调用方、公司或业务类型限制请求；
# MAGIC 3. 已被占：同事件同归属=ALREADY_OWNED（幂等恢复），否则 CONFLICT 码2；
# MAGIC 4. 占用域形态异常（FREE 却残留归属/版本缺失）→ CHECK_INCOMPLETE，宁可不占不误覆盖；
# MAGIC 5. 未发布/身份不全 → CHECK_INCOMPLETE；
# MAGIC 6. 官方状态已知坏（红字票/作废/红冲/异常/锁定，含 Excel 自带标志）→ NOT_ELIGIBLE 码1；
# MAGIC 7. 池内红字票指向本蓝票（DWD linked_red_invoice_count>0）→ NOT_ELIGIBLE REVERSED_BY_RED_INVOICE；
# MAGIC 8. 验真否定 → NOT_ELIGIBLE 码1；未启用 skip_tax_check 时本轨税检 BLOCK → NOT_ELIGIBLE 码3；
# MAGIC 9. 严格模式且状态未确认 → CHECK_INCOMPLETE；验真未完成必拦截，税检未完成仅在未跳过时拦截；
# MAGIC 10. 联调 skip_tax_check=True 时不要求税检完成或允许，ACQUIRE 码4并附 TAX_CHECK_BYPASSED；其余按税检正常判定。
# MAGIC 11. 正常通过 → ACQUIRE（WARN 轨道给码4，否则码0；状态未确认时附 OFFICIAL_STATUS_NOT_CHECKED 提示）。
# MAGIC 码值 0/1/2/3/4 对齐客户附表B统一结果码；track 来自税检策略而非发票来源。

# COMMAND ----------


def decision(status, reason, code=None, warnings=None):
    result = dict(row_status=status, reason_code=reason, result_code=code)
    if warnings:
        result["warnings"] = list(warnings)
    return result


def official_status_facts(invoice, status_policy):
    official = text(invoice.get("official_invoice_status_code"))
    abnormal = text(invoice.get("official_abnormal_status"))
    red_lock = text(invoice.get("red_lock_flag"))
    source_status = text(invoice.get("official_invoice_status"))
    known_bad = bool(official in status_policy.get("denied", []) or
        abnormal in status_policy.get("abnormal_denied", []) or red_lock in status_policy.get("red_lock_denied", []) or
        invoice.get("is_blue_invoice") is False or invoice.get("is_void") is True or invoice.get("is_reversed") is True or
        source_status.startswith(DENIED_SOURCE_STATUS_PREFIXES))
    chain_normal = bool(invoice.get("official_status_checked_at") is not None and
        official in status_policy.get("normal", []) and
        (abnormal in status_policy.get("abnormal_clear", []) or not abnormal) and
        (red_lock in status_policy.get("red_lock_clear", []) or not red_lock))
    source_normal = bool(source_status == NORMAL_SOURCE_STATUS and invoice.get("is_void") is False and
        invoice.get("is_reversed") is False)
    return known_bad, (chain_normal or source_normal) and invoice.get("is_blue_invoice") is True


def owns_event(request, invoice, event_id):
    return bool(invoice and invoice.get("occupancy_status") == "OCCUPIED" and
        invoice.get("occupancy_event_id") == event_id and invoice.get("occupy_source") == request.get("source_system") and
        invoice.get("occupy_doc_id") == request.get("doc_id") and invoice.get("occupy_request_id") == request.get("request_id"))


def decide_occupancy(request, invoice, tax_policy, status_policy, event_id):
    if invoice is None:
        return decision("NOT_FOUND", "INVOICE_NOT_IN_POOL")
    if invoice.get("occupancy_status") == "OCCUPIED":
        if owns_event(request, invoice, event_id):
            return decision("SUCCESS", "ALREADY_OWNED")
        return decision("CONFLICT", "OCCUPIED_BY_OTHER_REQUEST", 2)
    if invoice.get("occupancy_status") != "FREE" or invoice.get("occupancy_version") is None:
        return decision("CHECK_INCOMPLETE", "OCCUPANCY_STATE_UNKNOWN")
    if any(invoice.get(name) is not None for name in
            ("occupy_source", "occupy_doc_id", "occupy_request_id", "occupied_at", "occupancy_event_id")):
        return decision("CHECK_INCOMPLETE", "OCCUPANCY_STATE_INCONSISTENT")
    if not text(invoice.get("data_version")):
        return decision("CHECK_INCOMPLETE", "INVOICE_VERSION_UNKNOWN")
    if invoice.get("is_deleted") is not False or invoice.get("publication_status") != "READY":
        return decision("CHECK_INCOMPLETE", "INVOICE_NOT_PUBLISHED")
    if not all(invoice.get(name) is not None and text(invoice.get(name)) for name in
            ("invoice_key", "invoice_date", "buyer_tax_id", "total_amount")):
        return decision("CHECK_INCOMPLETE", "IDENTITY_INCOMPLETE")
    known_bad, status_confirmed = official_status_facts(invoice, status_policy)
    if known_bad:
        return decision("NOT_ELIGIBLE", "OFFICIAL_STATUS_DENIED", 1)
    if (invoice.get("linked_red_count") or 0) > 0:
        return decision("NOT_ELIGIBLE", "REVERSED_BY_RED_INVOICE", 1)
    if invoice.get("verify_status") == "NEGATIVE":
        return decision("NOT_ELIGIBLE", "VERIFICATION_NEGATIVE", 1)
    error = validate_tax_policy(tax_policy)
    if error:
        return decision("CHECK_INCOMPLETE", error)
    track = tax_policy.get("track_by_source", {}).get(text(request.get("source_system")), tax_policy.get("track"))
    skip_tax_check = tax_policy.get("skip_tax_check", False)
    if not skip_tax_check and track not in {"purchase", "te"}:
        return decision("CHECK_INCOMPLETE", "TAX_TRACK_NOT_CONFIGURED")
    tax_flag = invoice.get(f"tax_flag_{track}")
    if tax_flag == "BLOCK" and not skip_tax_check:
        return decision("NOT_ELIGIBLE", "TAX_BLOCK", 3)
    if status_policy.get("require_confirmed", False) and not status_confirmed:
        return decision("CHECK_INCOMPLETE", "OFFICIAL_STATUS_UNCONFIRMED")
    if invoice.get("verify_status") != "VERIFIED":
        return decision("CHECK_INCOMPLETE", "VERIFICATION_INCOMPLETE")
    warnings = [] if status_confirmed else ["OFFICIAL_STATUS_NOT_CHECKED"]
    if skip_tax_check:
        return decision("ACQUIRE", "ELIGIBLE_TAX_CHECK_BYPASSED", 4, warnings + ["TAX_CHECK_BYPASSED"])
    if invoice.get(f"tax_status_{track}") == "NOT_APPLICABLE":
        return decision("ACQUIRE", "ELIGIBLE_TAX_NOT_APPLICABLE", 4, warnings + ["TAX_CHECK_NOT_APPLICABLE"])
    if invoice.get(f"tax_status_{track}") != "COMPLETED":
        return decision("CHECK_INCOMPLETE", "TAX_CHECK_INCOMPLETE")
    if tax_flag not in {"ALLOW", "WARN"}:
        return decision("CHECK_INCOMPLETE", "TAX_DISPOSITION_UNKNOWN")
    return decision("ACQUIRE", "ELIGIBLE", 4 if tax_flag == "WARN" else 0,
        warnings or None)

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 池内读取与运行防护
# MAGIC - assert_wfb_idle：台账最近一次 WF-B 必须 SUCCESS 且无 RUNNING，否则整轮不处理（请求保持 PENDING），
# MAGIC   避免读到半成品汇总；每批提交前在acquire_batch内再次检查。
# MAGIC - get_invoice：按票号（传统票加代码）查唯一汇总记录，命中多张直接报 INVOICE_MATCH_AMBIGUOUS 不猜；
# MAGIC   额外按 invoice_id 补读 DWD 票头的 Excel 自带状态（official_invoice_status/is_void/is_reversed）
# MAGIC   和红蓝关联列 linked_red_invoice_count（WF-B 归并时推导，详见 wf_b_invoice_merge）。
# MAGIC - get_log：按 event_id+log_phase 读占用日志，逻辑键重复即停本项（只增不改被破坏的信号）。

# COMMAND ----------


def request_condition(request):
    condition = F.lit(True)
    for name in REQUEST_FIELDS:
        condition = condition & F.col(name).eqNullSafe(F.lit(request.get(name)))
    return condition


def occupancy_state(invoice):
    if invoice is None:
        return None
    return {name: invoice.get(name) for name in OCCUPANCY_FIELDS}


def assert_wfb_idle(spark_session):
    latest = (spark_session.table(f"{STG_DB}.{DWD_RUN_TBL}").filter(F.col("workflow") == "WF-B")
        .orderBy(F.col("started_at").desc()).select("status").first())
    active = (spark_session.table(f"{STG_DB}.{DWD_RUN_TBL}").filter(
        (F.col("workflow") == "WF-B") & (F.col("status") == "RUNNING")).limit(1).count())
    if latest is None or latest["status"] != "SUCCESS" or active:
        raise RuntimeError("WF-B台账未就绪；本次不处理占用，保留PENDING")


def get_invoice(spark_session, summary_table, request):
    condition = F.col("invoice_number") == F.lit(text(request.get("invoice_no")))
    if len(text(request.get("invoice_no"))) != 20 and text(request.get("invoice_code")):
        condition = condition & (F.col("invoice_code") == F.lit(text(request["invoice_code"])))
    rows = spark_session.table(summary_table).filter(condition).limit(2).collect()
    if len(rows) > 1:
        raise ValueError("INVOICE_MATCH_AMBIGUOUS")
    if not rows:
        return None
    invoice = rows[0].asDict(recursive=True)
    source_status = (spark_session.table(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}")
        .filter(F.col("invoice_id") == invoice["invoice_id"])
        .select("official_invoice_status", "is_void", "is_reversed", "linked_red_invoice_count").limit(1).collect())
    invoice.update(source_status[0].asDict() if source_status else dict(official_invoice_status=None,
        is_void=None, is_reversed=None, linked_red_invoice_count=None))
    invoice["linked_red_count"] = invoice.pop("linked_red_invoice_count")
    return invoice


def get_log(spark_session, log_table, event_id, phase):
    rows = spark_session.table(log_table).filter(
        (F.col("event_id") == event_id) & (F.col("log_phase") == phase)).limit(2).collect()
    if len(rows) > 1:
        raise RuntimeError("占用日志逻辑键重复，停止本项")
    return rows[0].asDict(recursive=True) if rows else None

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 三表写入：日志 INTENT → 核心条件提交 → 日志 OUTCOME → 请求回执
# MAGIC 无跨表事务，固定顺序即恢复协议：
# MAGIC - append_log：只增不改（MERGE 仅 whenNotMatchedInsert）；已存在同键日志时比对 request_hash，
# MAGIC   不一致即请求被篡改；写后回读确认才继续，未确认即报错保留 PENDING。
# MAGIC - acquire_invoice：核心表条件更新（CAS）：必须同时满足 FREE + occupancy_version 未变 + data_version 未变，
# MAGIC   只写 7 个占用列；谓词不满足写不进去，回读按 owns_event 确认归属后才算成功；
# MAGIC   data_version 条件保证“判定时看的票面”与“提交时的票面”一致，防止拿陈旧税检结论占票。
# MAGIC - write_receipt：只更新请求表 4 个回写列且仅限 PENDING 行；写后回读校验，失败报错但占用不释放，
# MAGIC   由下轮按原请求恢复补回执。

# COMMAND ----------


def append_log(spark_session, log_table, request, invoice, event_id, phase, outcome, before, actor, run_id):
    existing = get_log(spark_session, log_table, event_id, phase)
    fingerprint = request_fingerprint(request)
    if existing:
        if existing["request_hash"] != fingerprint:
            raise ValueError("REQUEST_CONTENT_CHANGED")
        return existing
    row = dict(request_batch_id=request.get("request_id"), inv_key=(invoice or {}).get("invoice_key"),
        is_occupied=(invoice or {}).get("occupancy_status") == "OCCUPIED" if invoice else None,
        occupy_source=(invoice or {}).get("occupy_source"), occupy_doc_id=(invoice or {}).get("occupy_doc_id"),
        source_status_time=(invoice or {}).get("occupied_at"), decided_at=datetime.now(),
        evidence_status="pending" if phase == "INTENT" else "complete", conflict_detail=None,
        event_id=event_id, log_phase=phase, request_source=request.get("source_system"),
        request_doc_id=request.get("doc_id"), request_item_id=event_id, action_type="ACQUIRE",
        action_result="REQUESTED" if phase == "INTENT" else (
            "ACQUIRED" if outcome["row_status"] == "SUCCESS" else outcome["row_status"]),
        before_state_json=json.dumps(before, default=str, sort_keys=True),
        after_state_json=json.dumps(occupancy_state(invoice), default=str, sort_keys=True) if phase == "OUTCOME" else None,
        actor_id=actor, run_id=run_id, reason_code=outcome["reason_code"], related_inv_key=None,
        request_hash=fingerprint, decision_json=json.dumps(outcome, sort_keys=True),
        data_version=(invoice or {}).get("data_version"))
    source = spark_session.createDataFrame([row], spark_session.table(log_table).schema)
    (DeltaTable.forName(spark_session, log_table).alias("target")
        .merge(source.alias("source"), "target.event_id = source.event_id AND target.log_phase = source.log_phase")
        .whenNotMatchedInsertAll().execute())
    saved = get_log(spark_session, log_table, event_id, phase)
    if saved is None or saved["request_hash"] != fingerprint:
        raise RuntimeError("日志未确认提交，保留PENDING")
    return saved


def acquire_invoice(spark_session, summary_table, request, invoice, event_id):
    assert_wfb_idle(spark_session)
    condition = ((F.col("invoice_id") == invoice["invoice_id"]) &
        (F.col("occupancy_status") == "FREE") &
        (F.col("occupancy_version") == invoice["occupancy_version"]) &
        F.col("data_version").eqNullSafe(F.lit(invoice["data_version"])))
    changes = dict(occupancy_status=F.lit("OCCUPIED"), occupy_source=F.lit(request["source_system"]),
        occupy_doc_id=F.lit(request["doc_id"]), occupy_request_id=F.lit(request["request_id"]),
        occupied_at=F.current_timestamp(), occupancy_version=F.col("occupancy_version") + F.lit(1),
        occupancy_event_id=F.lit(event_id))
    DeltaTable.forName(spark_session, summary_table).update(condition=condition, set=changes)
    current = get_invoice(spark_session, summary_table, request)
    if owns_event(request, current, event_id):
        return current
    return None


def write_receipt(spark_session, request_table, request, outcome, processed_at, run_id):
    detail = json.dumps(outcome, sort_keys=True)
    DeltaTable.forName(spark_session, request_table).update(
        condition=request_condition(request) & (F.col("row_status") == "PENDING"),
        set=dict(row_status=F.lit(outcome["row_status"]),
            result_detail=F.lit(detail),
            processed_at=F.lit(processed_at), processed_by_run_id=F.lit(run_id)))
    rows = (spark_session.table(request_table).filter(request_condition(request))
        .select("row_status", "result_detail", "processed_at").collect())
    if not rows or any(row["row_status"] != outcome["row_status"] or row["result_detail"] != detail or
            row["processed_at"] is None for row in rows):
        raise RuntimeError("请求回执未确认或请求内容已变更；占用不释放，需原请求恢复")

# COMMAND ----------

# MAGIC %md
# MAGIC ## 6. 批量异常时的逐请求恢复
# MAGIC process_request 按“先查日志再判定”的顺序保证任意一步中断后重跑都收敛到同一结果：
# MAGIC - 已有 OUTCOME → 直接重放原结果与原时间戳，不重新判定（公司映射/授权/税检事后变化不影响已完成的动作）；
# MAGIC - 有 INTENT 且核心已是本事件占用 → 核心已提交但 OUTCOME 未落：按原 INTENT 补 OUTCOME+回执，不二次占用；
# MAGIC - 核心已占但无 INTENT → 异常状态，报错留 PENDING 转审计，不编造判定；
# MAGIC - 全新请求 → 校验→读票→判定→INTENT→（ACQUIRE 时）条件提交；提交落空时复读：别人抢到=CONFLICT，
# MAGIC   无人占用=票面被并发更新，报错留 PENDING 下轮重新复核。
# MAGIC is_delta_conflict 识别 Delta 并发异常，主流程对这类错误最多重试3次（其余异常不重试）。

# COMMAND ----------


def process_request(spark_session, request_table, summary_table, log_table, request, actor, run_id):
    event_id = request_identity(request)
    saved = get_log(spark_session, log_table, event_id, "OUTCOME")
    intent = get_log(spark_session, log_table, event_id, "INTENT")
    if any(log and log["request_hash"] != request_fingerprint(request) for log in (saved, intent)):
        outcome = decision("INVALID_REQUEST", "REQUEST_CONTENT_CHANGED")
        write_receipt(spark_session, request_table, request, outcome, datetime.now(), run_id)
        return outcome
    if saved:
        outcome = json.loads(saved["decision_json"])
        write_receipt(spark_session, request_table, request, outcome, saved["decided_at"], saved["run_id"])
        return outcome
    if intent:
        current = get_invoice(spark_session, summary_table, request)
        if owns_event(request, current, event_id):
            prior = json.loads(intent["decision_json"])
            if prior["row_status"] != "ACQUIRE":
                raise RuntimeError("核心占用与原INTENT不一致，需审计修复")
            outcome = decision("SUCCESS", "ACQUIRED", prior.get("result_code"), prior.get("warnings"))
            saved = append_log(spark_session, log_table, request, current, event_id, "OUTCOME", outcome,
                json.loads(intent["before_state_json"]), actor, run_id)
            write_receipt(spark_session, request_table, request, outcome, saved["decided_at"], run_id)
            return outcome
    error = validate_request(request)
    invoice = None
    if error:
        outcome = decision("INVALID_REQUEST", error)
    else:
        try:
            invoice = get_invoice(spark_session, summary_table, request)
        except ValueError:
            outcome = decision("INVALID_REQUEST", "INVOICE_MATCH_AMBIGUOUS")
        else:
            outcome = decide_occupancy(request, invoice, TAX_POLICY, STATUS_POLICY, event_id)
    if outcome["reason_code"] == "ALREADY_OWNED" and intent is None:
        raise RuntimeError("核心已占但缺原INTENT；保留PENDING，需审计修复，不编造原判定")
    before = json.loads(intent["before_state_json"]) if intent else occupancy_state(invoice)
    intent = append_log(spark_session, log_table, request, invoice, event_id, "INTENT", outcome, before, actor, run_id)
    if outcome["row_status"] == "ACQUIRE":
        acquired = acquire_invoice(spark_session, summary_table, request, invoice, event_id)
        if acquired is None:
            current = get_invoice(spark_session, summary_table, request)
            if current and current.get("occupancy_status") == "OCCUPIED":
                outcome = decision("CONFLICT", "CONDITIONAL_WRITE_CONFLICT", 2)
                invoice = current
            else:
                raise RuntimeError("条件提交未生效，保留PENDING，下次重新复核")
        else:
            invoice = acquired
            outcome = decision("SUCCESS", "ACQUIRED", outcome["result_code"], outcome.get("warnings"))
    elif outcome["reason_code"] == "ALREADY_OWNED":
        prior = json.loads(intent["decision_json"])
        outcome = decision("SUCCESS", "ACQUIRED", prior.get("result_code"), prior.get("warnings"))
    saved = append_log(spark_session, log_table, request, invoice, event_id, "OUTCOME", outcome, before, actor, run_id)
    write_receipt(spark_session, request_table, request, outcome, saved["decided_at"], run_id)
    return outcome


def is_delta_conflict(error):
    name = type(error).__name__
    error_class = error.getErrorClass() if callable(getattr(error, "getErrorClass", None)) else ""
    return name in {"ConcurrentAppendException", "ConcurrentWriteException", "ConcurrentDeleteReadException",
        "ConcurrentDeleteDeleteException"} or error_class in {"DELTA_CONCURRENT_APPEND", "DELTA_CONCURRENT_WRITE",
        "DELTA_CONCURRENT_DELETE_READ", "DELTA_CONCURRENT_DELETE_DELETE"}

# COMMAND ----------

# MAGIC %md
# MAGIC ## 7. 主流程：批量读写与异常恢复
# MAGIC - 固定启动时刻的请求表 Delta 版本读 PENDING，运行中新追加的请求留给下一轮（扫表攒批，见占用契约03页）；
# MAGIC - 按 submitted_at+确定性字段全序串行处理：同票竞争在单轮内自然裁决为先到先得；
# MAGIC - 同指纹重复行只处理一次（回执 UPDATE 按全列条件命中所有重复行）；
# MAGIC - 单行异常隔离：失败行保持 PENDING 等下轮，其余行照常完成；有失败行时最后报错让 run 标红，
# MAGIC   但成功行的占用/回执已生效不回滚（部分成功语义）；
# MAGIC - run_id优先取Databricks jobRunId，手工运行时用时间戳。

# COMMAND ----------


def invoice_lookup_key(request):
    number = text(request.get("invoice_no"))
    return number, None if len(number) == 20 else text(request.get("invoice_code"))


def plan_wave(requests, invoices, logs):
    plans, deferred, failures = [], [], []
    reserved_events, reserved_invoices = set(), set()
    for request in requests:
        event = request_identity(request)
        value = invoices.get(invoice_lookup_key(request)) if not validate_request(request) else None
        invoice_id = value.get("invoice_id") if isinstance(value, dict) else None
        if event in reserved_events or (invoice_id and invoice_id in reserved_invoices):
            deferred.append(request)
            continue
        reserved_events.add(event)
        if invoice_id:
            reserved_invoices.add(invoice_id)
        try:
            saved, intent = (logs.get((event, phase)) for phase in ("OUTCOME", "INTENT"))
            for entry in (saved, intent):
                if isinstance(entry, Exception):
                    raise entry
            plan = dict(request=request, event=event, invoice=value, intent=intent, saved=saved,
                acquire=False, new_intent=False, new_outcome=False)
            if any(entry and entry["request_hash"] != request_fingerprint(request) for entry in (saved, intent)):
                plan.update(outcome=decision("INVALID_REQUEST", "REQUEST_CONTENT_CHANGED"), saved=None)
            elif saved:
                plan["outcome"] = json.loads(saved["decision_json"])
            elif intent and isinstance(value, Exception):
                raise value
            elif intent and owns_event(request, value, event):
                prior = json.loads(intent["decision_json"])
                if prior["row_status"] != "ACQUIRE":
                    raise RuntimeError("核心占用与原INTENT不一致，需审计修复")
                plan.update(outcome=decision("SUCCESS", "ACQUIRED", prior.get("result_code"), prior.get("warnings")),
                    new_outcome=True)
            else:
                error = validate_request(request)
                if error:
                    outcome = decision("INVALID_REQUEST", error)
                    plan["invoice"] = None
                elif isinstance(value, ValueError):
                    outcome = decision("INVALID_REQUEST", "INVOICE_MATCH_AMBIGUOUS")
                    plan["invoice"] = None
                else:
                    outcome = decide_occupancy(request, value, TAX_POLICY, STATUS_POLICY, event)
                if outcome["reason_code"] == "ALREADY_OWNED" and intent is None:
                    raise RuntimeError("核心已占但缺原INTENT；保留PENDING，需审计修复")
                plan.update(outcome=outcome, acquire=outcome["row_status"] == "ACQUIRE",
                    new_intent=intent is None, new_outcome=True)
            plan["before"] = None
            if plan["new_intent"] or plan["new_outcome"]:
                plan["before"] = json.loads(intent["before_state_json"]) if intent else occupancy_state(plan["invoice"])
            plans.append(plan)
        except Exception as error:
            failures.append((request, error))
    return plans, deferred, failures


def finalize_acquisitions(plans, current):
    completed, failures = [], []
    for plan in plans:
        if plan["acquire"]:
            value = current.get(invoice_lookup_key(plan["request"]))
            if isinstance(value, Exception):
                failures.append((plan["request"], value))
                continue
            if owns_event(plan["request"], value, plan["event"]):
                prior = plan["outcome"]
                plan["outcome"] = decision("SUCCESS", "ACQUIRED", prior["result_code"], prior.get("warnings"))
            elif isinstance(value, dict) and value.get("occupancy_status") == "OCCUPIED":
                plan["outcome"] = decision("CONFLICT", "CONDITIONAL_WRITE_CONFLICT", 2)
            else:
                failures.append((plan["request"], RuntimeError("条件提交未确认，保留PENDING，下次重新复核")))
                continue
            plan["invoice"] = value
        completed.append(plan)
    return completed, failures


def make_log_row(plan, phase, actor, run_id, now):
    request, invoice = plan["request"], plan["invoice"] or {}
    outcome = plan["outcome"]
    return dict(request_batch_id=request.get("request_id"), inv_key=invoice.get("invoice_key"),
        is_occupied=invoice.get("occupancy_status") == "OCCUPIED" if invoice else None,
        occupy_source=invoice.get("occupy_source"), occupy_doc_id=invoice.get("occupy_doc_id"),
        source_status_time=invoice.get("occupied_at"), decided_at=now,
        evidence_status="pending" if phase == "INTENT" else "complete", conflict_detail=None,
        event_id=plan["event"], log_phase=phase, request_source=request.get("source_system"),
        request_doc_id=request.get("doc_id"), request_item_id=plan["event"], action_type="ACQUIRE",
        action_result="REQUESTED" if phase == "INTENT" else (
            "ACQUIRED" if outcome["row_status"] == "SUCCESS" else outcome["row_status"]),
        before_state_json=json.dumps(plan["before"], default=str, sort_keys=True),
        after_state_json=json.dumps(occupancy_state(plan["invoice"]), default=str, sort_keys=True)
            if phase == "OUTCOME" else None,
        actor_id=actor, run_id=run_id, reason_code=outcome["reason_code"], related_inv_key=None,
        request_hash=request_fingerprint(request), decision_json=json.dumps(outcome, sort_keys=True),
        data_version=invoice.get("data_version"))


INVOICE_COLUMNS = (
    "invoice_id", "invoice_key", "invoice_number", "invoice_code", "invoice_date", "buyer_tax_id", "total_amount",
    "data_version", "publication_status", "is_deleted", "verify_status", "is_blue_invoice",
    "official_invoice_status_code", "official_abnormal_status", "red_lock_flag", "official_status_checked_at",
    "tax_status_purchase", "tax_flag_purchase", "tax_status_te", "tax_flag_te", *OCCUPANCY_FIELDS,
)


def read_invoices(spark_session, summary_table, requests):
    keys = list(dict.fromkeys(invoice_lookup_key(request) for request in requests if not validate_request(request)))
    if not keys:
        return {}
    locators = spark_session.createDataFrame([(stable_hash(key), *key) for key in keys],
        "lookup_key STRING, number STRING, code STRING")
    condition = ((F.col("r.number") == F.col("s.invoice_number")) &
        ((F.length("r.number") == 20) | (F.col("r.code") == F.col("s.invoice_code"))))
    matches = (locators.alias("r").join(
        spark_session.table(summary_table).select(*INVOICE_COLUMNS).alias("s"), condition, "inner")
        .groupBy("lookup_key").agg(F.count("*").alias("hits"),
            F.first(F.struct(*[F.col(f"s.{name}").alias(name) for name in INVOICE_COLUMNS])).alias("invoice"))
        .collect())
    by_hash = {row["lookup_key"]: row.asDict(recursive=True) for row in matches}
    result = {}
    for key in keys:
        row = by_hash.get(stable_hash(key))
        result[key] = (None if row is None else ValueError("INVOICE_MATCH_AMBIGUOUS")
            if row["hits"] != 1 else row["invoice"])
    ids = [value["invoice_id"] for value in result.values() if isinstance(value, dict)]
    statuses = {}
    if ids:
        for row in (spark_session.table(f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}")
                .filter(F.col("invoice_id").isin(ids))
                .select("invoice_id", "official_invoice_status", "is_void", "is_reversed", "linked_red_invoice_count")
                .collect()):
            statuses.setdefault(row["invoice_id"], row.asDict())
    for value in result.values():
        if isinstance(value, dict):
            state = statuses.get(value["invoice_id"], {})
            value.update({name: state.get(name) for name in ("official_invoice_status", "is_void", "is_reversed")})
            value["linked_red_count"] = state.get("linked_red_invoice_count")
    return result


def read_logs(spark_session, log_table, requests):
    events = list(dict.fromkeys(request_identity(request) for request in requests))
    result = {}
    for row in (spark_session.table(log_table).filter(F.col("event_id").isin(events) &
            F.col("log_phase").isin("INTENT", "OUTCOME")).collect()):
        key = row["event_id"], row["log_phase"]
        result[key] = RuntimeError("占用日志逻辑键重复，停止本项") if key in result else row.asDict(recursive=True)
    return result


def retry_delta_write(operation):
    for attempt in range(3):
        try:
            return operation()
        except Exception as error:
            if attempt == 2 or not is_delta_conflict(error):
                raise


def write_logs(spark_session, log_table, schema, plans, phase, actor, run_id):
    selected = [plan for plan in plans if plan["new_intent" if phase == "INTENT" else "new_outcome"]]
    if not selected:
        return
    rows = [make_log_row(plan, phase, actor, run_id, datetime.now()) for plan in selected]
    source = spark_session.createDataFrame(rows, schema)
    retry_delta_write(lambda: DeltaTable.forName(spark_session, log_table).alias("target")
        .merge(source.alias("source"), "target.event_id = source.event_id AND target.log_phase = source.log_phase")
        .whenNotMatchedInsertAll().execute())
    saved = read_logs(spark_session, log_table, [plan["request"] for plan in selected])
    for plan in selected:
        entry = saved.get((plan["event"], phase))
        if not isinstance(entry, dict) or entry["request_hash"] != request_fingerprint(plan["request"]):
            raise RuntimeError("日志未确认提交，保留PENDING")
        plan["intent" if phase == "INTENT" else "saved"] = entry


def acquire_batch(spark_session, summary_table, schema, plans):
    selected = [plan for plan in plans if plan["acquire"]]
    if not selected:
        return
    assert_wfb_idle(spark_session)
    rows = []
    for plan in selected:
        invoice, request = plan["invoice"], plan["request"]
        rows.append(dict(invoice_id=invoice["invoice_id"], expected_data_version=invoice["data_version"],
            expected_occupancy_version=invoice["occupancy_version"], occupancy_status="OCCUPIED",
            occupy_source=request["source_system"], occupy_doc_id=request["doc_id"],
            occupy_request_id=request["request_id"], occupied_at=None,
            occupancy_version=invoice["occupancy_version"] + 1, occupancy_event_id=plan["event"]))
    fields = [schema["invoice_id"],
        T.StructField("expected_data_version", schema["data_version"].dataType),
        T.StructField("expected_occupancy_version", schema["occupancy_version"].dataType),
        *[schema[name] for name in OCCUPANCY_FIELDS]]
    source = spark_session.createDataFrame(rows, T.StructType(fields)).withColumn("occupied_at", F.current_timestamp())
    condition = ((F.col("target.occupancy_status") == "FREE") &
        (F.col("target.occupancy_version") == F.col("source.expected_occupancy_version")) &
        F.col("target.data_version").eqNullSafe(F.col("source.expected_data_version")))
    retry_delta_write(lambda: DeltaTable.forName(spark_session, summary_table).alias("target")
        .merge(source.alias("source"), "target.invoice_id = source.invoice_id")
        .whenMatchedUpdate(condition=condition, set={name: F.col(f"source.{name}") for name in OCCUPANCY_FIELDS})
        .execute())


def write_receipts(spark_session, request_table, schema, plans, run_id):
    if not plans:
        return
    rows = []
    for plan in plans:
        saved = plan["saved"]
        rows.append({**{name: plan["request"].get(name) for name in REQUEST_FIELDS},
            "row_status": plan["outcome"]["row_status"], "result_detail": json.dumps(plan["outcome"], sort_keys=True),
            "processed_at": saved["decided_at"] if saved else datetime.now(),
            "processed_by_run_id": saved["run_id"] if saved else run_id})
    columns = [*REQUEST_FIELDS, "row_status", "result_detail", "processed_at", "processed_by_run_id"]
    source = spark_session.createDataFrame(rows, T.StructType([schema[name] for name in columns]))
    condition = " AND ".join(f"target.{name} <=> source.{name}" for name in REQUEST_FIELDS)
    retry_delta_write(lambda: DeltaTable.forName(spark_session, request_table).alias("target")
        .merge(source.alias("source"), condition)
        .whenMatchedUpdate(condition=F.col("target.row_status") == "PENDING",
            set={name: F.col(f"source.{name}") for name in columns if name not in REQUEST_FIELDS}).execute())
    matched = (spark_session.table(request_table).alias("target").join(source.alias("source"),
        condition_for_receipt(), "inner").select("target.*").collect())
    actual = {}
    for row in matched:
        value = row.asDict(recursive=True)
        actual.setdefault(request_fingerprint(value), []).append(value)
    for expected in rows:
        values = actual.get(request_fingerprint(expected), [])
        if not values or any(value["row_status"] != expected["row_status"] or
                value["result_detail"] != expected["result_detail"] or value["processed_at"] is None for value in values):
            raise RuntimeError("请求回执未确认或请求内容已变更；占用不释放，需原请求恢复")


def condition_for_receipt():
    condition = F.lit(True)
    for name in REQUEST_FIELDS:
        condition = condition & F.col(f"target.{name}").eqNullSafe(F.col(f"source.{name}"))
    return condition


def run_occupancy(spark_session):
    spark_session.catalog.setCurrentCatalog(CDP_CAT)
    request_table = f"{DWS_DB}.{OCCUPY_REQUEST_TBL}"
    summary_table = f"{DWS_DB}.{INVOICE_SUMMARY_TBL}"
    log_table = f"{DWS_DB}.{OCCUPY_RESULT_TBL}"
    assert_wfb_idle(spark_session)
    actor = spark_session.sql("SELECT current_user() AS actor").first()["actor"]
    run_id = "WF-C-" + datetime.now().strftime("%Y%m%d%H%M%S%f")
    try:
        context = json.loads(dbutils.notebook.entry_point.getDbutils().notebook().getContext().toJson())
        run_id = str(context.get("tags", {}).get("jobRunId") or run_id)
    except Exception:
        pass
    schemas = {table: spark_session.table(table).schema for table in (request_table, summary_table, log_table)}
    version = int(DeltaTable.forName(spark_session, request_table).history(1).first()["version"])
    pending = (spark_session.read.option("versionAsOf", version).table(request_table)
        .filter(F.col("row_status") == "PENDING")
        .select(*REQUEST_FIELDS)
        .orderBy("submitted_at", "source_system", "request_id", "doc_id", "invoice_no", "invoice_code", "invoice_id"))
    # 先结束请求读取，避免批量写入期间Spark Connect迭代句柄闲置过期。
    iterator = iter(pending.collect())
    seen, counts, failures = set(), {}, 0
    while True:
        chunk = list(islice(iterator, BATCH_SIZE))
        if not chunk:
            break
        requests = []
        for row in chunk:
            request = row.asDict(recursive=True)
            fingerprint = request_fingerprint(request)
            if fingerprint not in seen:
                seen.add(fingerprint)
                requests.append(request)
        while requests:
            logs = read_logs(spark_session, log_table, requests)
            need_invoice = []
            for request in requests:
                event = request_identity(request)
                entries = [logs.get((event, phase)) for phase in ("OUTCOME", "INTENT")]
                if not entries[0] and not any(isinstance(entry, Exception) or
                        (entry and entry["request_hash"] != request_fingerprint(request)) for entry in entries):
                    need_invoice.append(request)
            invoices = read_invoices(spark_session, summary_table, need_invoice)
            plans, deferred, errors = plan_wave(requests, invoices, logs)
            try:
                write_logs(spark_session, log_table, schemas[log_table], plans, "INTENT", actor, run_id)
                acquire_batch(spark_session, summary_table, schemas[summary_table], plans)
                current = read_invoices(spark_session, summary_table, [plan["request"] for plan in plans if plan["acquire"]])
                completed, unconfirmed = finalize_acquisitions(plans, current)
                write_logs(spark_session, log_table, schemas[log_table], completed, "OUTCOME", actor, run_id)
                write_receipts(spark_session, request_table, schemas[request_table], completed, run_id)
                errors.extend(unconfirmed)
                for plan in completed:
                    status = plan["outcome"]["row_status"]
                    counts[status] = counts.get(status, 0) + 1
            except Exception as error:
                for plan in plans:
                    try:
                        outcome = retry_delta_write(lambda: process_request(spark_session, request_table,
                            summary_table, log_table, plan["request"], actor, run_id))
                        status = outcome["row_status"]
                        counts[status] = counts.get(status, 0) + 1
                    except Exception as item_error:
                        errors.append((plan["request"], item_error))
            for request, error in errors:
                failures += 1
                print(f"WF-C项待恢复：event={request_identity(request)} error={type(error).__name__}")
            print(f"WF-C批次进度：已确认={sum(counts.values())} counts={counts} pending_errors={failures}", flush=True)
            requests = deferred
    print(f"WF-C完成：snapshot={version} run={run_id} counts={counts} pending_errors={failures}")
    if failures:
        raise RuntimeError("部分请求待恢复；已提交占用不回滚，保留原请求重跑")

# COMMAND ----------

if __name__ == "__main__":
    run_occupancy(spark)