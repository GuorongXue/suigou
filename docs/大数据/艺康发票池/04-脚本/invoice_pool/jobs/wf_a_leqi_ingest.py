# -*- coding: utf-8 -*-
"""WF-A 乐企增量采集（Databricks Job 评审草稿）。

链路：getIncreInvDownApply 按包取数 → 内存解码+敏感过滤 → MERGE 安全 STG → 包级台账。
前提：常量池登记的表已按获批 DDL 建表，Secret Scope 已配置，项目以 Git folder 挂载（repo 根在 sys.path）。
纪律：原始报文与敏感值不落盘、不入日志、不进异常信息；重跑按 归集日+税号+票类+包号 幂等。
边界：>2000 张多包与生产联调未实测；returncode 既非 00 也非 04 视为该组合失败待补偿。
"""
import base64
import gzip
import hashlib
import json
import uuid
from datetime import date, datetime, timedelta, timezone

import requests
from pyspark.sql import SparkSession, types as T
from pyspark.dbutils import DBUtils

from common.sanitize import sanitize
from common.tables import TablePool

spark = SparkSession.getActiveSession()
dbutils = DBUtils(spark)

dbutils.widgets.text("env", "dev")
dbutils.widgets.text("gjrq", (date.today() - timedelta(days=1)).strftime("%Y%m%d"))
TBL = TablePool(dbutils.widgets.get("env"))

API_URL = dbutils.secrets.get("invoice-pool", "leqi-url")
SYDWPTBH = dbutils.secrets.get("invoice-pool", "leqi-sydwptbh")
TIMEOUT_SECONDS = 90  # 冷启动实测 32.6s，预热后 p95≈1s
PAYLOAD_SCHEMA = "leqi-v2.017/incre-sjl"

STG_SCHEMA = T.StructType([
    T.StructField("source_record_id", T.StringType(), False),
    T.StructField("fetch_mode", T.StringType(), False),
    T.StructField("nsrsbh", T.StringType(), False),
    T.StructField("fplx", T.StringType(), False),
    T.StructField("gjrq", T.StringType(), True),
    T.StructField("packageno", T.IntegerType(), True),
    T.StructField("packagecount", T.IntegerType(), True),
    T.StructField("query_request_id", T.StringType(), True),
    T.StructField("source_index", T.IntegerType(), False),
    T.StructField("payload_schema", T.StringType(), False),
    T.StructField("safe_payload", T.StringType(), False),
    T.StructField("payload_hash", T.StringType(), False),
    T.StructField("ingest_batch_id", T.StringType(), False),
    T.StructField("received_at", T.TimestampType(), False),
    T.StructField("record_status", T.StringType(), False),
    T.StructField("safe_error_code", T.StringType(), True),
])

session = requests.Session()


def call_api(to, **params):
    reply = session.post(API_URL, json={"to": to, "sydwptbh": SYDWPTBH, **params},
                         timeout=TIMEOUT_SECONDS)
    reply.raise_for_status()
    envelope = reply.json()
    if envelope.get("error"):
        raise RuntimeError(f"接口失败 errorCode={envelope.get('errorCode')}")  # 不回显 message
    return envelope["result"]


def fetch_combo(nsrsbh, fplx, gjrq):
    """按首包返回的 packagecount 控制循环（接口文档 4.3）。"""
    packageno, packagecount = 1, 1
    while packageno <= packagecount:
        result = call_api("/customize/getIncreInvDownApply", nsrsbh=nsrsbh, gjrq=gjrq,
                          sjlx="1", fplx=fplx, packageno=str(packageno))
        returncode = result.get("returncode")
        if returncode not in ("00", "04"):
            raise RuntimeError(f"returncode={returncode}")
        if returncode == "00" and not result.get("sjl"):
            raise RuntimeError("returncode=00 但 sjl 为空")
        packagecount = int(result.get("packagecount") or packageno)
        invoices = []
        if returncode == "00":
            invoices = json.loads(gzip.decompress(base64.b64decode(result["sjl"])).decode("utf-8"))
        yield packageno, packagecount, returncode, invoices
        packageno += 1


def stg_rows(nsrsbh, fplx, gjrq, packageno, packagecount, invoices, batch_id):
    now = datetime.now(timezone.utc)
    rows = []
    for index, invoice in enumerate(invoices, 1):
        safe, flagged = sanitize(invoice)
        payload = json.dumps(safe, ensure_ascii=False, sort_keys=True)
        rows.append((f"INC:{gjrq}:{nsrsbh}:{fplx}:{packageno}:{index}", "INCREMENTAL",
                     nsrsbh, fplx, gjrq, packageno, packagecount, None, index,
                     PAYLOAD_SCHEMA, payload, hashlib.sha256(payload.encode()).hexdigest(),
                     batch_id, now, "REVIEW" if flagged else "READY",
                     "ID_VALUE_MASKED" if flagged else None))
    return rows


def merge_stg(rows):
    if not rows:
        return
    spark.createDataFrame(rows, STG_SCHEMA).createOrReplaceTempView("incoming_stg")
    spark.sql(f"""
        MERGE INTO {TBL.stg_leqi_record} t USING incoming_stg s
        ON t.source_record_id = s.source_record_id
        WHEN MATCHED THEN UPDATE SET *
        WHEN NOT MATCHED THEN INSERT *""")


def log_package(nsrsbh, fplx, gjrq, packageno, status, invoice_count, error_detail=None):
    spark.sql(f"""
        MERGE INTO {TBL.ops_ingest_batch} t
        USING (SELECT :nsrsbh AS nsrsbh, :fplx AS fplx, :gjrq AS gjrq, :packageno AS packageno,
                      :status AS status, :invoice_count AS invoice_count,
                      :error_detail AS error_detail, current_timestamp() AS ts) s
        ON t.nsrsbh = s.nsrsbh AND t.fplx = s.fplx AND t.gjrq = s.gjrq AND t.packageno = s.packageno
        WHEN MATCHED THEN UPDATE SET
             status = s.status, invoice_count = s.invoice_count,
             retry_count = t.retry_count + 1, last_attempt_at = s.ts, error_detail = s.error_detail
        WHEN NOT MATCHED THEN INSERT
             (nsrsbh, fplx, gjrq, packageno, status, invoice_count, retry_count, last_attempt_at, error_detail)
             VALUES (s.nsrsbh, s.fplx, s.gjrq, s.packageno, s.status, s.invoice_count, 0, s.ts, s.error_detail)""",
        args=dict(nsrsbh=nsrsbh, fplx=fplx, gjrq=gjrq, packageno=packageno,
                  status=status, invoice_count=invoice_count, error_detail=error_detail))


def run(gjrq):
    batch_id = f"WFA-{gjrq}-{uuid.uuid4().hex[:8]}"
    combos = [(row.nsrsbh, row.fplx) for row in spark.sql(
        f"SELECT o.nsrsbh, f.fplx FROM {TBL.ref_org} o CROSS JOIN {TBL.ref_fplx} f WHERE o.active_flag = 'Y'"
    ).collect()]
    failures = []
    for nsrsbh, fplx in combos:
        packageno = 0
        try:
            for packageno, packagecount, returncode, invoices in fetch_combo(nsrsbh, fplx, gjrq):
                rows = stg_rows(nsrsbh, fplx, gjrq, packageno, packagecount, invoices, batch_id)
                merge_stg(rows)  # 数据先落，台账后记
                log_package(nsrsbh, fplx, gjrq, packageno,
                            "empty" if returncode == "04" else "success", len(rows))
        except Exception as exc:  # 单组合失败不阻塞其余；详情只记异常类名
            log_package(nsrsbh, fplx, gjrq, max(packageno, 1), "failed", 0, type(exc).__name__)
            failures.append((nsrsbh, fplx, type(exc).__name__))
    print(f"batch={batch_id} combos={len(combos)} failed={len(failures)}")
    if failures:
        raise RuntimeError(f"{len(failures)} 组合失败，待窗口内补偿: {failures[:5]}")


if __name__ == "__main__":
    run(dbutils.widgets.get("gjrq"))
