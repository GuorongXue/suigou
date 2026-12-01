# Databricks notebook source
# MAGIC %md
# MAGIC # WF-C · 隔离联调（8张虚拟发票，不占业务票）
# MAGIC 已完成建表即可，无需重跑 setup/create_tables。下面只写本次唯一后缀的iih_wfc_test_*表，保留测试证据，不自动删除。
# MAGIC 覆盖真实Delta提交、同请求重放、同票竞争、检查未完成、T&E警示、日志/回执失败恢复和字段保护。
# MAGIC 仅加载正式服务定义，不执行业务请求；需使用包含.py源文件的Git目录。

# COMMAND ----------

# MAGIC %run ../include/Utils

# COMMAND ----------

import runpy
from pathlib import Path

wfc_source = Path.cwd().parent / "de/dws/wf_c_invoice_occupy.py"
wfc_definitions = runpy.run_path(str(wfc_source), run_name="wfc_definitions", init_globals=globals())
for name, value in wfc_definitions.items():
    if not name.startswith("__"):
        globals()[name] = value

# COMMAND ----------

# MAGIC %md
# MAGIC ## 1. 隔离环境：克隆四表结构 + 8张虚拟票
# MAGIC 每次运行生成唯一后缀，测试表与生产表同结构不同名；票设计：1=干净可占、2=税检未完成、3=采购BLOCK/T&E WARN、4/5=故障注入用。
# MAGIC 6/7=来源仍正常但DWD已关联红票（全额/部分），8=红字票自身。复制函数的执行命名空间，DWD补读也指向隔离表，不修改原函数配置。

# COMMAND ----------

import uuid
from datetime import date
from decimal import Decimal
from types import FunctionType

TEST_SUFFIX = uuid.uuid4().hex[:12]
TEST_SUMMARY = f"{DWS_DB}.iih_wfc_test_summary_{TEST_SUFFIX}"
TEST_REQUEST = f"{DWS_DB}.iih_wfc_test_request_{TEST_SUFFIX}"
TEST_LOG = f"{DWS_DB}.iih_wfc_test_log_{TEST_SUFFIX}"
TEST_HEADER_NAME = f"iih_wfc_test_header_{TEST_SUFFIX}"
TEST_HEADER = f"{DWS_DB}.{TEST_HEADER_NAME}"

for test_table, source_table in (
        (TEST_SUMMARY, f"{DWS_DB}.{INVOICE_SUMMARY_TBL}"),
        (TEST_REQUEST, f"{DWS_DB}.{OCCUPY_REQUEST_TBL}"),
        (TEST_LOG, f"{DWS_DB}.{OCCUPY_RESULT_TBL}"),
        (TEST_HEADER, f"{DWD_DB}.{DWD_INVOICE_HEADER_TBL}")):
    (DeltaTable.create(spark).tableName(test_table)
        .addColumns(spark.table(source_table).schema).execute())

test_invoices = []
for index in range(1, 9):
    test_invoices.append(dict(invoice_id=f"wfc-test-{index}", invoice_key=f"wfc-test-key-{index}",
        invoice_number=f"9000000000000000000{index}", invoice_code=None,
        invoice_date=date(2026, 11, 13), buyer_tax_id="WFC_TEST_ONLY", company_code="WFC_TEST",
        total_amount=Decimal("-100.00") if index == 8 else Decimal("100.00"),
        currency_code="CNY", is_blue_invoice=index != 8,
        publication_status="READY", is_deleted=False, data_version=f"test-v1-{index}", record_hash=f"test-hash-{index}",
        created_at=datetime(2026, 11, 13), updated_at=datetime(2026, 11, 13), occupancy_status="FREE", occupancy_version=0,
        official_invoice_status_code="0", official_abnormal_status="01", red_lock_flag="N",
        official_status_checked_at=datetime(2026, 11, 13), verify_status="VERIFIED",
        tax_status_purchase="INCOMPLETE" if index == 2 else "COMPLETED",
        tax_flag_purchase="BLOCK" if index == 3 else "ALLOW",
        tax_status_te="COMPLETED", tax_flag_te="WARN" if index == 3 else "ALLOW"))
spark.createDataFrame(test_invoices, spark.table(TEST_SUMMARY).schema).write.format("delta").mode("append").saveAsTable(TEST_SUMMARY)
test_headers = [dict(invoice_id=f"wfc-test-{index}", official_invoice_status="正常",
    is_void=False, is_reversed=False, linked_red_invoice_count=1 if index in (6, 7) else 0,
    linked_red_total_amount=Decimal("100.00") if index == 6 else Decimal("40.00") if index == 7 else None,
    reversal_derived_type="FULL" if index == 6 else "PARTIAL" if index == 7 else None)
    for index in range(1, 9)]
spark.createDataFrame(test_headers, spark.table(TEST_HEADER).schema).write.format("delta").mode("append").saveAsTable(TEST_HEADER)
non_occupancy_columns = [name for name in spark.table(TEST_SUMMARY).columns if name not in OCCUPANCY_FIELDS]
initial_version = int(DeltaTable.forName(spark, TEST_SUMMARY).history(1).first()["version"])

TEST_TAX_POLICY = dict(skip_tax_check=False, track="purchase")
WFC_SOURCE_GLOBALS = process_request.__globals__
WFC_GLOBALS = dict(WFC_SOURCE_GLOBALS)
for function_name, function in WFC_SOURCE_GLOBALS.copy().items():
    if isinstance(function, FunctionType) and function.__globals__ is WFC_SOURCE_GLOBALS:
        WFC_GLOBALS[function_name] = FunctionType(function.__code__, WFC_GLOBALS,
            function.__name__, function.__defaults__, function.__closure__)
WFC_GLOBALS["TAX_POLICY"] = TEST_TAX_POLICY
WFC_GLOBALS["DWD_DB"] = DWS_DB
WFC_GLOBALS["DWD_INVOICE_HEADER_TBL"] = TEST_HEADER_NAME


def test_request(number, request_id, doc_id, source="wfc_test_purchase"):
    request = dict(request_id=request_id, source_system=source, business_type="TEST", doc_id=doc_id,
        voucher_no=None, invoice_no=f"9000000000000000000{number}", invoice_code=None, invoice_id=None,
        submitted_at=datetime(2026, 11, 13, 12), row_status="PENDING", result_detail=None,
        processed_at=None, processed_by_run_id=None)
    spark.createDataFrame([request], spark.table(TEST_REQUEST).schema).write.format("delta").mode("append").saveAsTable(TEST_REQUEST)
    return request


def test_process(request, track="purchase"):
    WFC_GLOBALS["TAX_POLICY"] = dict(skip_tax_check=False, track=track)
    return WFC_GLOBALS["process_request"](spark, TEST_REQUEST, TEST_SUMMARY, TEST_LOG, request, "isolated-test", TEST_SUFFIX)


def test_core(number):
    return spark.table(TEST_SUMMARY).filter(F.col("invoice_id") == f"wfc-test-{number}").first().asDict()

# COMMAND ----------

# MAGIC %md
# MAGIC ## 2. 基础路径：首占、重放、冲突、检查未完成、WARN占用
# MAGIC 验收点：同请求重发不改 occupied_at/processed_at（幂等）；同票新单据 CONFLICT 且归属不变；
# MAGIC 税检未完成的票占用域完全不动；T&E WARN 轨道成功且结果码4。

# COMMAND ----------

first_request = test_request(1, "TEST-R1", "TEST-D1")
assert test_process(first_request)["row_status"] == "SUCCESS"
original_occupied_at = test_core(1)["occupied_at"]
original_processed_at = spark.table(TEST_REQUEST).filter(F.col("request_id") == "TEST-R1").first()["processed_at"]
assert test_process(first_request)["row_status"] == "SUCCESS"
assert test_core(1)["occupied_at"] == original_occupied_at and test_core(1)["occupancy_version"] == 1
assert spark.table(TEST_REQUEST).filter(F.col("request_id") == "TEST-R1").first()["processed_at"] == original_processed_at

assert test_process(test_request(1, "TEST-R2", "TEST-D2"))["row_status"] == "CONFLICT"
assert test_core(1)["occupy_doc_id"] == "TEST-D1"
assert test_process(test_request(2, "TEST-R3", "TEST-D3"))["row_status"] == "CHECK_INCOMPLETE"
assert test_core(2)["occupancy_status"] == "FREE" and test_core(2)["occupancy_version"] == 0
warning = test_process(test_request(3, "TEST-R4", "TEST-D4", source="wfc_test_te"), track="te")
assert warning["row_status"] == "SUCCESS" and warning["result_code"] == 4

# COMMAND ----------

# MAGIC %md
# MAGIC ## 3. 故障注入：核心已提交后 OUTCOME/回执失败的恢复
# MAGIC 验收点：注入失败时核心已 OCCUPIED 但日志/回执缺失；重跑后补齐且 occupancy_version 仍为1（不二次占用）。

# COMMAND ----------

audit_failure_request = test_request(4, "TEST-R5", "TEST-D5")
original_append_log = WFC_GLOBALS["append_log"]


def injected_append_log(spark_session, log_table, request, invoice, event_id, phase, outcome, before, actor, run_id):
    if phase == "OUTCOME":
        raise RuntimeError("injected OUTCOME failure")
    return original_append_log(spark_session, log_table, request, invoice, event_id, phase, outcome, before, actor, run_id)


WFC_GLOBALS["append_log"] = injected_append_log
try:
    test_process(audit_failure_request)
    raise AssertionError("Expected injected audit failure")
except RuntimeError:
    assert test_core(4)["occupancy_status"] == "OCCUPIED"
    assert get_log(spark, TEST_LOG, request_identity(audit_failure_request), "OUTCOME") is None
finally:
    WFC_GLOBALS["append_log"] = original_append_log
assert test_process(audit_failure_request)["row_status"] == "SUCCESS"
assert test_core(4)["occupancy_version"] == 1

receipt_failure_request = test_request(5, "TEST-R6", "TEST-D6")
original_write_receipt = WFC_GLOBALS["write_receipt"]


def injected_write_receipt(*args):
    raise RuntimeError("injected receipt failure")


WFC_GLOBALS["write_receipt"] = injected_write_receipt
try:
    test_process(receipt_failure_request)
    raise AssertionError("Expected injected receipt failure")
except RuntimeError:
    assert test_core(5)["occupancy_status"] == "OCCUPIED"
    assert get_log(spark, TEST_LOG, request_identity(receipt_failure_request), "OUTCOME") is not None
finally:
    WFC_GLOBALS["write_receipt"] = original_write_receipt
assert test_process(receipt_failure_request)["row_status"] == "SUCCESS"
assert test_core(5)["occupancy_version"] == 1

# COMMAND ----------

# MAGIC %md
# MAGIC ## 4. 冲红拦截：来源正常的全额/部分冲红蓝票，以及红票自身
# MAGIC 前两张必须经实际 get_invoice 从隔离DWD读到关联数，返回 REVERSED_BY_RED_INVOICE；红字票返回 OFFICIAL_STATUS_DENIED。
# MAGIC 三张票都必须保持 FREE、版本0、所有占用归属为空，且结果码为1。重复请求仍返回原拒绝结果。

# COMMAND ----------

for number, reason in ((6, "REVERSED_BY_RED_INVOICE"), (7, "REVERSED_BY_RED_INVOICE"),
        (8, "OFFICIAL_STATUS_DENIED")):
    denied_request = test_request(number, f"TEST-R{number + 1}", f"TEST-D{number + 1}")
    denied = test_process(denied_request)
    assert (denied["row_status"], denied["reason_code"], denied["result_code"]) == ("NOT_ELIGIBLE", reason, 1)
    assert test_process(denied_request) == denied
    current = test_core(number)
    assert current["occupancy_status"] == "FREE" and current["occupancy_version"] == 0
    assert all(current[name] is None for name in OCCUPANCY_FIELDS
        if name not in {"occupancy_status", "occupancy_version"})

# COMMAND ----------

# MAGIC %md
# MAGIC ## 5. 终态断言：非占用列零变更、9条请求无残留 PENDING、日志键唯一、占用数=4

# COMMAND ----------

before = spark.read.option("versionAsOf", initial_version).table(TEST_SUMMARY).select(*non_occupancy_columns)
after = spark.table(TEST_SUMMARY).select(*non_occupancy_columns)
assert before.exceptAll(after).limit(1).count() == 0 and after.exceptAll(before).limit(1).count() == 0
assert spark.table(TEST_REQUEST).filter(F.col("row_status") == "PENDING").count() == 0
assert spark.table(TEST_REQUEST).count() == 9
assert spark.table(TEST_REQUEST).filter(F.col("row_status") == "NOT_ELIGIBLE").count() == 3
assert spark.table(TEST_LOG).groupBy("event_id", "log_phase").count().filter(F.col("count") > 1).count() == 0
assert spark.table(TEST_SUMMARY).filter(F.col("occupancy_status") == "OCCUPIED").count() == 4
print(f"WF-C隔离联调通过：{TEST_SUFFIX}；业务核心表未写入")
print(f"测试证据表：{TEST_SUMMARY} / {TEST_REQUEST} / {TEST_LOG} / {TEST_HEADER}")
display(spark.table(TEST_REQUEST).select("request_id", "row_status", "result_detail", "processed_by_run_id"))