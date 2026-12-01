import ast
import hashlib
import json
import re
import sqlite3
import unittest
from datetime import datetime
from itertools import islice
from pathlib import Path
from types import FunctionType, SimpleNamespace

PATH = Path(__file__).resolve().parent.parent / "invoice_pool/de/dws/wf_c_invoice_occupy.py"
TREE = ast.parse(PATH.read_text(encoding="utf-8-sig"))
NS = dict(hashlib=hashlib, json=json, re=re, datetime=datetime, islice=islice)
CONSTANTS_PATH = PATH.parents[2] / "include/Constants.py"
for statement in ast.parse(CONSTANTS_PATH.read_text(encoding="utf-8-sig")).body:
    if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id in
            {"WFC_STATUS_POLICY"} for target in statement.targets):
        exec(compile(ast.Module(body=[statement], type_ignores=[]), str(CONSTANTS_PATH), "exec"), NS)
for statement in TREE.body:
    if isinstance(statement, ast.FunctionDef) or (isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in {"REQUEST_FIELDS", "OCCUPANCY_FIELDS", "TAX_POLICY", "STATUS_POLICY", "BATCH_SIZE", "INVOICE_COLUMNS",
                "DENIED_SOURCE_STATUS_PREFIXES", "NORMAL_SOURCE_STATUS"}
            for target in statement.targets)):
        exec(compile(ast.Module(body=[statement], type_ignores=[]), str(PATH), "exec"), NS)

CALLER = dict(track="purchase", skip_tax_check=False)
POLICY = dict(normal=["NORMAL"], denied=["VOID"], abnormal_clear=["CLEAR"], red_lock_clear=["UNLOCKED"])
RELAXED = {**POLICY, "require_confirmed": False}
STRICT = {**POLICY, "require_confirmed": True}


def request(**updates):
    result = dict(request_id="REQ1", source_system="procurement", business_type="purchase", doc_id="DOC1",
        voucher_no=None, invoice_no="12345678901234567890", invoice_code=None, invoice_id=None,
        submitted_at=datetime(2026, 11, 13, 10))
    result.update(updates)
    return result


def invoice(**updates):
    result = dict(invoice_id="pool-id", invoice_key="digital-key", company_code="CN01",
        data_version="v1",
        invoice_date="2026-11-01", buyer_tax_id="test-company", total_amount=100, currency_code="CNY",
        occupancy_status="FREE", occupancy_version=0, publication_status="READY", is_deleted=False,
        official_invoice_status_code="NORMAL", official_abnormal_status="CLEAR", red_lock_flag="UNLOCKED",
        official_status_checked_at=datetime(2026, 11, 13), is_blue_invoice=True, verify_status="VERIFIED",
        tax_status_purchase="COMPLETED", tax_flag_purchase="ALLOW", tax_status_te="COMPLETED", tax_flag_te="ALLOW")
    result.update(updates)
    return result


def decide(value, caller=CALLER, policy=POLICY, req=None):
    req = req or request()
    return NS["decide_occupancy"](req, value, caller, policy, NS["request_identity"](req))


class OccupancyTests(unittest.TestCase):
    def test_formal_runner_keeps_wfb_idle_check(self):
        def stop_if_busy(session):
            raise RuntimeError("WF-B busy")

        environment = {**NS, "CDP_CAT": "cdp_dev", "DWS_DB": "dws", "OCCUPY_REQUEST_TBL": "requests",
            "INVOICE_SUMMARY_TBL": "summary", "OCCUPY_RESULT_TBL": "logs", "assert_wfb_idle": stop_if_busy}
        run = FunctionType(NS["run_occupancy"].__code__, environment)
        session = SimpleNamespace(catalog=SimpleNamespace(setCurrentCatalog=lambda catalog: None))
        with self.assertRaisesRegex(RuntimeError, "WF-B busy"):
            run(session)

    def test_service_import_does_not_run_business_requests(self):
        entry = TREE.body[-1]
        self.assertIsInstance(entry, ast.If)
        self.assertEqual(ast.unparse(entry.test), "__name__ == '__main__'")
        calls = [
            node.func.id for node in ast.walk(next(node for node in TREE.body
                if isinstance(node, ast.FunctionDef) and node.name == "run_occupancy"))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        self.assertIn("process_request", calls)
        self.assertNotIn("decide_occupancy", calls)
        environment = {"__name__": "wfc_definitions"}
        exec(compile(ast.Module(body=[entry], type_ignores=[]), str(PATH), "exec"), environment)
        import runpy
        from unittest.mock import patch

        fake_sql = SimpleNamespace(functions=SimpleNamespace(), types=SimpleNamespace())
        with patch.dict("sys.modules", {"delta": SimpleNamespace(),
                "delta.tables": SimpleNamespace(DeltaTable=SimpleNamespace()),
                "pyspark": SimpleNamespace(), "pyspark.sql": fake_sql}):
            definitions = runpy.run_path(str(PATH), run_name="wfc_definitions", init_globals=NS)
        self.assertTrue(callable(definitions["process_request"]))
        self.assertTrue(callable(definitions["run_occupancy"]))

    def test_formal_runner_writes_retries_and_continues_after_one_failure(self):
        import io
        from contextlib import redirect_stdout

        requests = [request(request_id=value) for value in ("first", "first", "bad", "last")]
        pending = SimpleNamespace()
        pending.filter = lambda condition: pending
        pending.select = lambda *columns: pending
        pending.orderBy = lambda *columns: pending
        pending.collect = lambda: [SimpleNamespace(asDict=lambda recursive, value=value: dict(value))
            for value in requests]
        session = SimpleNamespace(catalog=SimpleNamespace(setCurrentCatalog=lambda catalog: None),
            sql=lambda query: SimpleNamespace(first=lambda: {"actor": "test"}),
            table=lambda name: SimpleNamespace(schema=None),
            read=SimpleNamespace(option=lambda *args: SimpleNamespace(table=lambda table: pending)))
        delta = SimpleNamespace(forName=lambda *args: SimpleNamespace(
            history=lambda count: SimpleNamespace(first=lambda: {"version": 1})))
        calls = []

        def process(*args):
            request_id = args[4]["request_id"]
            calls.append(request_id)
            if request_id == "first" and calls.count("first") == 1:
                raise RuntimeError("delta conflict")
            if request_id == "bad":
                raise ValueError("bad item")
            return {"row_status": "SUCCESS"}

        def batch_failure(*args):
            raise RuntimeError("batch failure")

        environment = {**NS, "CDP_CAT": "cdp_dev", "DWS_DB": "dws", "OCCUPY_REQUEST_TBL": "requests",
            "INVOICE_SUMMARY_TBL": "summary", "OCCUPY_RESULT_TBL": "logs", "DeltaTable": delta,
            "F": SimpleNamespace(col=lambda name: None), "assert_wfb_idle": lambda session: None,
            "process_request": process, "is_delta_conflict": lambda error: str(error) == "delta conflict",
            "read_logs": lambda *args: {}, "read_invoices": lambda *args: {}, "write_logs": batch_failure}
        environment["retry_delta_write"] = FunctionType(NS["retry_delta_write"].__code__, environment)
        run = FunctionType(NS["run_occupancy"].__code__, environment)
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(RuntimeError):
            run(session)
        self.assertEqual(calls, ["first", "first", "bad", "last"])
        self.assertIn("'SUCCESS': 2", output.getvalue())
        self.assertIn("pending_errors=1", output.getvalue())

    def test_valid_request(self):
        self.assertIsNone(NS["validate_request"](request()))

    def test_any_source_and_business_type_are_accepted(self):
        self.assertIsNone(NS["validate_request"](request(source_system="new-source", business_type="new-business")))

    def test_traditional_missing_code(self):
        self.assertEqual(NS["validate_request"](request(invoice_no="00001234")),
            "INVOICE_IDENTITY_INVALID")

    def test_identity_preserves_zeros(self):
        self.assertNotEqual(NS["request_identity"](request(invoice_code="0012345678")),
            NS["request_identity"](request(invoice_code="12345678")))

    def test_payload_changes_detected(self):
        self.assertEqual(NS["request_identity"](request()), NS["request_identity"](request(voucher_no="V1")))
        self.assertNotEqual(NS["request_fingerprint"](request()), NS["request_fingerprint"](request(voucher_no="V1")))

    def test_allow_and_warn(self):
        self.assertEqual(decide(invoice())["row_status"], "ACQUIRE")
        self.assertEqual(decide(invoice(tax_flag_purchase="WARN"))["result_code"], 4)

    def test_partial_batch(self):
        self.assertEqual([decide(value)["row_status"] for value in
            (invoice(), invoice(occupancy_status="OCCUPIED"), None)], ["ACQUIRE", "CONFLICT", "NOT_FOUND"])

    def test_same_request_recovery_before_new_check(self):
        value = invoice(occupancy_status="OCCUPIED", occupy_source="procurement", occupy_doc_id="DOC1",
            occupy_request_id="REQ1", occupancy_event_id=NS["request_identity"](request()),
            tax_flag_purchase="BLOCK")
        self.assertEqual(decide(value)["reason_code"], "ALREADY_OWNED")

    def test_same_document_new_request_conflicts(self):
        value = invoice(occupancy_status="OCCUPIED", occupy_source="procurement", occupy_doc_id="DOC1",
            occupy_request_id="REQ0", occupancy_event_id="old")
        self.assertEqual(decide(value)["row_status"], "CONFLICT")

    def test_incomplete_states_never_acquire(self):
        for status in ("INCOMPLETE", "DATA_INSUFFICIENT", "ERROR", "NOT_CHECKED"):
            self.assertEqual(decide(invoice(tax_status_purchase=status))["row_status"], "CHECK_INCOMPLETE")

    def test_tax_not_applicable_is_acquired_with_warning(self):
        for track in ("purchase", "te"):
            caller = {**CALLER, "track": track}
            result = decide(invoice(**{f"tax_status_{track}": "NOT_APPLICABLE", f"tax_flag_{track}": "UNKNOWN"}), caller=caller)
            self.assertEqual((result["row_status"], result["reason_code"], result["result_code"]),
                ("ACQUIRE", "ELIGIBLE_TAX_NOT_APPLICABLE", 4))
            self.assertIn("TAX_CHECK_NOT_APPLICABLE", result["warnings"])

    def test_block_not_hidden_by_missing_data(self):
        self.assertEqual(decide(invoice(tax_flag_purchase="BLOCK", tax_status_purchase="DATA_INSUFFICIENT"))["result_code"], 3)

    def test_skip_tax_check_covers_all_tax_states_and_tracks(self):
        for track in ("purchase", "te"):
            caller = {**CALLER, "track": track, "skip_tax_check": True}
            for status in ("COMPLETED", "INCOMPLETE", "DATA_INSUFFICIENT", "ERROR", "NOT_CHECKED", None):
                for flag in ("ALLOW", "WARN", "BLOCK", "UNKNOWN", None):
                    with self.subTest(track=track, status=status, flag=flag):
                        result = decide(invoice(**{f"tax_status_{track}": status, f"tax_flag_{track}": flag}), caller=caller)
                        self.assertEqual((result["row_status"], result["reason_code"], result["result_code"]),
                            ("ACQUIRE", "ELIGIBLE_TAX_CHECK_BYPASSED", 4))
                        self.assertEqual(result["warnings"], ["TAX_CHECK_BYPASSED"])

    def test_skip_tax_check_false_preserves_tax_gate(self):
        caller = {**CALLER, "skip_tax_check": False}
        self.assertEqual(decide(invoice(tax_flag_purchase="BLOCK"), caller=caller)["reason_code"], "TAX_BLOCK")
        self.assertEqual(decide(invoice(tax_status_purchase="INCOMPLETE"), caller=caller)["reason_code"], "TAX_CHECK_INCOMPLETE")

    def test_skip_tax_check_does_not_change_tax_results(self):
        value = invoice(tax_flag_purchase="BLOCK", tax_status_purchase="DATA_INSUFFICIENT")
        original = dict(value)
        decide(value, caller={**CALLER, "skip_tax_check": True})
        self.assertEqual(value, original)

    def test_skip_tax_check_is_per_caller(self):
        value = invoice(tax_flag_purchase="BLOCK")
        self.assertEqual(decide(value, caller={**CALLER, "skip_tax_check": True})["row_status"], "ACQUIRE")
        self.assertEqual(decide(value)["reason_code"], "TAX_BLOCK")

    def test_skip_tax_check_keeps_non_tax_guards(self):
        caller = {**CALLER, "skip_tax_check": True}
        for updates, reason in (
            ({"occupancy_status": "OCCUPIED"}, "OCCUPIED_BY_OTHER_REQUEST"),
            ({"occupy_doc_id": "OLD"}, "OCCUPANCY_STATE_INCONSISTENT"),
            ({"publication_status": "INCOMPLETE"}, "INVOICE_NOT_PUBLISHED"),
            ({"invoice_key": None}, "IDENTITY_INCOMPLETE"),
            ({"data_version": None}, "INVOICE_VERSION_UNKNOWN"),
            ({"official_invoice_status_code": "VOID"}, "OFFICIAL_STATUS_DENIED"),
            ({"is_blue_invoice": False}, "OFFICIAL_STATUS_DENIED"),
            ({"linked_red_count": 1}, "REVERSED_BY_RED_INVOICE"),
            ({"verify_status": "NEGATIVE"}, "VERIFICATION_NEGATIVE"),
            ({"verify_status": "PENDING"}, "VERIFICATION_INCOMPLETE"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(decide(invoice(**updates), caller=caller)["reason_code"], reason)
        self.assertEqual(decide(None, caller=caller)["row_status"], "NOT_FOUND")

    def test_skip_tax_check_preserves_status_policy_and_warnings(self):
        caller = {**CALLER, "skip_tax_check": True}
        value = invoice(official_status_checked_at=None)
        self.assertEqual(decide(value, caller=caller, policy=STRICT)["reason_code"], "OFFICIAL_STATUS_UNCONFIRMED")
        self.assertEqual(decide(value, caller=caller, policy=RELAXED)["warnings"],
            ["OFFICIAL_STATUS_NOT_CHECKED", "TAX_CHECK_BYPASSED"])

    def test_skip_tax_check_requires_boolean_config(self):
        for flag in ("true", "false", 1, None):
            self.assertEqual(NS["validate_tax_policy"]({**CALLER, "skip_tax_check": flag}), "TAX_POLICY_INVALID")
        for flag in (True, False):
            self.assertIsNone(NS["validate_tax_policy"]({**CALLER, "skip_tax_check": flag}))

    def test_skip_tax_check_needs_no_track_or_caller(self):
        self.assertEqual(decide(invoice(tax_flag_purchase="BLOCK", tax_flag_te="BLOCK"),
            caller=dict(skip_tax_check=True))["reason_code"], "ELIGIBLE_TAX_CHECK_BYPASSED")
        self.assertEqual(NS["validate_tax_policy"](dict(skip_tax_check=False)), "TAX_TRACK_NOT_CONFIGURED")

    def test_te_source_uses_te_tax_results_not_purchase(self):
        policy = NS["TAX_POLICY"]
        self.assertFalse(policy["skip_tax_check"])
        result = decide(invoice(tax_flag_purchase="BLOCK", tax_flag_te="WARN"),
            caller=policy, req=request(source_system="TE"))
        self.assertEqual((result["row_status"], result["result_code"]), ("ACQUIRE", 4))
        for status in ("INCOMPLETE", "DATA_INSUFFICIENT", "ERROR", "NOT_CHECKED"):
            result = decide(invoice(tax_status_te=status), caller=policy, req=request(source_system="TE"))
            self.assertEqual(result["row_status"], "CHECK_INCOMPLETE", status)
        self.assertEqual(decide(invoice(tax_flag_te="BLOCK"), caller=policy,
            req=request(source_system="TE"))["reason_code"], "TAX_BLOCK")

    def test_source_tax_route_is_explicit_and_unknown_source_is_not_purchase(self):
        self.assertEqual(decide(invoice(), caller=NS["TAX_POLICY"],
            req=request(source_system="OTHER"))["reason_code"], "TAX_TRACK_NOT_CONFIGURED")
        policy = dict(skip_tax_check=False, track_by_source={"TE": "te", "test_purchase": "purchase"})
        self.assertEqual(decide(invoice(tax_flag_purchase="BLOCK", tax_flag_te="ALLOW"), caller=policy,
            req=request(source_system="test_purchase"))["reason_code"], "TAX_BLOCK")
        for tracks in (None, [], {"TE": "unknown"}, {"": "te"}):
            self.assertEqual(NS["validate_tax_policy"](dict(skip_tax_check=False, track_by_source=tracks)),
                "TAX_POLICY_INVALID")

    def test_track_is_not_source(self):
        self.assertEqual(decide(invoice(tax_flag_purchase="BLOCK"), caller={**CALLER, "track": "te"})["row_status"], "ACQUIRE")

    def test_unknown_status_mapping_is_allowed_with_warning(self):
        result = decide(invoice(), policy={})
        self.assertEqual(result["row_status"], "ACQUIRE")
        self.assertEqual(result["warnings"], ["OFFICIAL_STATUS_NOT_CHECKED"])

    def test_default_policy_is_not_strict(self):
        self.assertFalse(NS["STATUS_POLICY"]["require_confirmed"])

    def test_unknown_status_blocks_only_in_strict_mode(self):
        result = decide(invoice(official_status_checked_at=None), policy=STRICT)
        self.assertEqual((result["row_status"], result["reason_code"]), ("CHECK_INCOMPLETE", "OFFICIAL_STATUS_UNCONFIRMED"))
        self.assertEqual(decide(invoice(), policy=STRICT)["row_status"], "ACQUIRE")

    def test_chain_status_normal_without_abnormal_fields_is_confirmed(self):
        value = invoice(official_invoice_status_code="0", official_abnormal_status=None, red_lock_flag=None)
        result = decide(value, policy=NS["STATUS_POLICY"])
        self.assertEqual(result["row_status"], "ACQUIRE")
        self.assertNotIn("warnings", result)

    def test_chain_status_requires_check_time(self):
        value = invoice(official_invoice_status_code="0", official_abnormal_status=None, red_lock_flag=None,
            official_status_checked_at=None)
        self.assertEqual(decide(value, policy={**NS["STATUS_POLICY"], "require_confirmed": True})["reason_code"],
            "OFFICIAL_STATUS_UNCONFIRMED")

    def test_company_is_not_an_authorization_boundary(self):
        for company in ("OTHER", None):
            self.assertEqual(decide(invoice(company_code=company))["row_status"], "ACQUIRE")

    def test_known_abnormal_or_locked_never_acquire(self):
        policy = NS["STATUS_POLICY"]
        for updates in ({"official_abnormal_status": "03"}, {"red_lock_flag": "Y"}, {"is_blue_invoice": False}):
            value = invoice(official_invoice_status_code="0", official_abnormal_status="01", red_lock_flag="N")
            self.assertEqual(decide({**value, **updates}, policy=policy)["reason_code"], "OFFICIAL_STATUS_DENIED")

    def test_no_status_data_is_not_blocked_only_when_relaxed(self):
        for updates in ({"official_status_checked_at": None}, {"is_blue_invoice": None},
                {"official_invoice_status_code": None, "official_abnormal_status": None, "red_lock_flag": None}):
            self.assertEqual(decide(invoice(**updates), policy=STRICT)["reason_code"], "OFFICIAL_STATUS_UNCONFIRMED")
            result = decide(invoice(**updates), policy=RELAXED)
            self.assertEqual(result["row_status"], "ACQUIRE")
            self.assertIn("OFFICIAL_STATUS_NOT_CHECKED", result["warnings"])

    def test_confirmed_status_has_no_warning(self):
        self.assertNotIn("warnings", decide(invoice()))

    def test_excel_source_flags_block_known_bad(self):
        base = invoice(official_invoice_status_code=None, official_abnormal_status=None, red_lock_flag=None,
            official_status_checked_at=None, official_invoice_status="正常", is_void=False, is_reversed=False)
        self.assertNotIn("warnings", decide(base, policy=NS["STATUS_POLICY"]))
        for updates in ({"is_void": True, "official_invoice_status": "已作废"}, {"is_reversed": True},
                {"official_invoice_status": "已红冲-部分", "is_reversed": True},
                {"official_invoice_status": "已红冲-全额"}, {"official_invoice_status": "已作废"}):
            self.assertEqual(decide({**base, **updates}, policy=NS["STATUS_POLICY"])["reason_code"], "OFFICIAL_STATUS_DENIED")

    def test_excel_status_unknown_or_text_other_is_warned(self):
        value = invoice(official_invoice_status_code=None, official_abnormal_status=None, red_lock_flag=None,
            official_status_checked_at=None, official_invoice_status=None, is_void=None, is_reversed=None)
        self.assertIn("OFFICIAL_STATUS_NOT_CHECKED", decide(value, policy={**NS["STATUS_POLICY"], "require_confirmed": False})["warnings"])

    def test_linked_red_invoice_blocks_even_when_status_normal(self):
        result = decide(invoice(linked_red_count=1))
        self.assertEqual((result["row_status"], result["reason_code"], result["result_code"]),
            ("NOT_ELIGIBLE", "REVERSED_BY_RED_INVOICE", 1))

    def test_no_or_unchecked_red_link_does_not_block(self):
        for count in (0, None):
            self.assertEqual(decide(invoice(linked_red_count=count))["row_status"], "ACQUIRE")

    def test_known_bad_status_reported_before_red_link(self):
        value = invoice(linked_red_count=2, official_invoice_status_code="7")
        self.assertEqual(decide(value, policy=NS["STATUS_POLICY"])["reason_code"], "OFFICIAL_STATUS_DENIED")

    def test_void_and_negative(self):
        self.assertEqual(decide(invoice(official_invoice_status_code="VOID"))["result_code"], 1)
        self.assertEqual(decide(invoice(verify_status="NEGATIVE"))["result_code"], 1)

    def test_actual_official_code_mapping(self):
        value = invoice(official_invoice_status_code="0", official_abnormal_status="01", red_lock_flag="N")
        self.assertEqual(decide(value, policy=NS["STATUS_POLICY"])["row_status"], "ACQUIRE")
        for updates in ({"official_invoice_status_code": "7"}, {"official_abnormal_status": "03"}, {"red_lock_flag": "Y"}):
            self.assertEqual(decide({**value, **updates}, policy=NS["STATUS_POLICY"])["row_status"], "NOT_ELIGIBLE")

    def test_whitespace_source_rejected(self):
        self.assertEqual(NS["validate_request"](request(source_system=" procurement ")),
            "REQUEST_TEXT_INVALID")

    def test_eleven_digit_code_rejected(self):
        self.assertEqual(NS["validate_request"](request(invoice_no="00001234", invoice_code="01234567890")),
            "INVOICE_IDENTITY_INVALID")

    def test_free_with_owner_residue_never_overwritten(self):
        self.assertEqual(decide(invoice(occupy_doc_id="OLD"))["reason_code"], "OCCUPANCY_STATE_INCONSISTENT")

    def test_missing_data_version_never_acquired(self):
        self.assertEqual(decide(invoice(data_version=None))["reason_code"], "INVOICE_VERSION_UNKNOWN")

    def test_blank_currency_does_not_block(self):
        self.assertEqual(decide(invoice(currency_code=None))["row_status"], "ACQUIRE")

    def test_missing_invoice_key_blocks(self):
        for field in ("invoice_key", "invoice_date", "buyer_tax_id", "total_amount"):
            self.assertEqual(decide(invoice(**{field: None}))["reason_code"], "IDENTITY_INCOMPLETE")


class Expression:
    def __init__(self, evaluate):
        self.evaluate = evaluate

    def __eq__(self, other):
        operand = other if isinstance(other, Expression) else Expression(lambda row: other)
        return Expression(lambda row: self.evaluate(row) == operand.evaluate(row))

    def __and__(self, other):
        return Expression(lambda row: self.evaluate(row) and other.evaluate(row))

    def __add__(self, other):
        return Expression(lambda row: self.evaluate(row) + other.evaluate(row))

    def eqNullSafe(self, other):
        return self == other


class FakeFunctions:
    @staticmethod
    def col(name):
        return Expression(lambda row: row.get(name))

    @staticmethod
    def lit(value):
        return Expression(lambda row: value)

    @staticmethod
    def current_timestamp():
        return FakeFunctions.lit(datetime(2026, 11, 13, 12))


class ConditionalWriteTests(unittest.TestCase):
    def setUp(self):
        self.originals = dict(NS)
        self.current = invoice()
        self.race = {}
        self.written_columns = set()
        fixture = self

        class Target:
            def update(self, condition, set):
                fixture.current.update(fixture.race)
                if condition.evaluate(fixture.current):
                    values = {name: value.evaluate(fixture.current) for name, value in set.items()}
                    fixture.written_columns = values.keys()
                    fixture.current.update(values)

        class Factory:
            @staticmethod
            def forName(spark_session, table):
                return Target()

        NS.update(F=FakeFunctions, DeltaTable=Factory, assert_wfb_idle=lambda session: None,
            get_invoice=lambda session, table, req: dict(self.current))

    def tearDown(self):
        NS.clear()
        NS.update(self.originals)

    def acquire(self):
        return NS["acquire_invoice"](None, "summary", request(), invoice(), NS["request_identity"](request()))

    def test_actual_condition_and_seven_column_update(self):
        original = dict(self.current)
        self.assertIsNotNone(self.acquire())
        self.assertEqual(self.current["occupancy_version"], 1)
        self.assertEqual(set(self.written_columns), set(NS["OCCUPANCY_FIELDS"]))
        self.assertEqual({key: value for key, value in self.current.items() if key not in NS["OCCUPANCY_FIELDS"]},
            {key: value for key, value in original.items() if key not in NS["OCCUPANCY_FIELDS"]})

    def test_changed_invoice_version_rejects_stale_decision(self):
        self.race = {"data_version": "v2", "tax_flag_purchase": "BLOCK"}
        self.assertIsNone(self.acquire())
        self.assertEqual(self.current["occupancy_status"], "FREE")

    def test_changed_occupancy_version_rejects_stale_decision(self):
        self.race = {"occupancy_version": 1}
        self.assertIsNone(self.acquire())
        self.assertEqual(self.current["occupancy_status"], "FREE")

    def test_other_owner_never_overwritten(self):
        self.race = {"occupancy_status": "OCCUPIED", "occupy_doc_id": "WINNER", "occupancy_event_id": "other"}
        self.assertIsNone(self.acquire())
        self.assertEqual(self.current["occupy_doc_id"], "WINNER")


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.originals = dict(NS)
        self.logs = {}
        self.receipts = []
        self.current = invoice()
        self.acquisitions = 0
        self.fail_outcome = False
        self.fail_receipt = False
        NS.update(TAX_POLICY=CALLER, STATUS_POLICY=POLICY,
            get_log=self.get_log, append_log=self.append_log, get_invoice=self.get_invoice,
            acquire_invoice=self.acquire, write_receipt=self.receipt)

    def tearDown(self):
        NS.clear()
        NS.update(self.originals)

    def get_log(self, spark_session, table, event, phase):
        return self.logs.get((event, phase))

    def get_invoice(self, spark_session, table, req):
        return dict(self.current) if self.current else None

    def append_log(self, spark_session, table, req, value, event, phase, result, before, actor, run_id):
        if phase == "OUTCOME" and self.fail_outcome:
            raise RuntimeError("injected audit failure")
        key = (event, phase)
        if key not in self.logs:
            self.logs[key] = dict(request_hash=NS["request_fingerprint"](req),
                before_state_json=json.dumps(before, default=str), decision_json=json.dumps(result),
                decided_at=datetime(2026, 11, 13, 11), run_id=run_id)
        return self.logs[key]

    def acquire(self, spark_session, table, req, value, event):
        self.acquisitions += 1
        self.current.update(occupancy_status="OCCUPIED", occupy_source=req["source_system"],
            occupy_doc_id=req["doc_id"], occupy_request_id=req["request_id"], occupancy_event_id=event,
            occupancy_version=self.current["occupancy_version"] + 1)
        return dict(self.current)

    def receipt(self, spark_session, table, req, result, processed_at, run_id):
        if self.fail_receipt:
            raise RuntimeError("injected receipt failure")
        self.receipts.append((dict(result), processed_at, run_id))

    def process(self, req=None):
        return NS["process_request"](None, "requests", "summary", "logs", req or request(), "trusted-actor", "RUN1")

    def test_commit_then_audit_failure_restores_once(self):
        self.fail_outcome = True
        with self.assertRaises(RuntimeError):
            self.process()
        self.assertEqual(self.current["occupancy_status"], "OCCUPIED")
        self.assertEqual(self.receipts, [])
        self.fail_outcome = False
        self.current["tax_flag_purchase"] = "BLOCK"
        self.assertEqual(self.process()["row_status"], "SUCCESS")
        self.assertEqual(self.acquisitions, 1)
        self.assertEqual(len(self.logs), 2)
        self.assertEqual(self.receipts[-1][0]["result_code"], 0)

    def test_committed_result_restored_after_config_or_company_changes(self):
        self.fail_outcome = True
        with self.assertRaises(RuntimeError):
            self.process()
        self.fail_outcome = False
        NS["TAX_POLICY"] = {}
        self.current["company_code"] = "REMAPPED"
        self.assertEqual(self.process()["row_status"], "SUCCESS")
        self.assertEqual(self.acquisitions, 1)

    def test_status_warning_survives_recovery(self):
        NS["STATUS_POLICY"] = RELAXED
        self.current.update(official_invoice_status_code=None, official_abnormal_status=None,
            red_lock_flag=None, official_status_checked_at=None)
        self.fail_outcome = True
        with self.assertRaises(RuntimeError):
            self.process()
        self.fail_outcome = False
        self.assertEqual(self.process()["warnings"], ["OFFICIAL_STATUS_NOT_CHECKED"])
        self.assertEqual(self.acquisitions, 1)

    def test_tax_bypass_audit_failure_restores_warning_after_policy_changes(self):
        NS["TAX_POLICY"] = {**CALLER, "skip_tax_check": True}
        self.current.update(tax_flag_purchase="BLOCK", tax_status_purchase="DATA_INSUFFICIENT")
        self.fail_outcome = True
        with self.assertRaises(RuntimeError):
            self.process()
        self.fail_outcome = False
        NS["TAX_POLICY"] = CALLER
        result = self.process()
        self.assertEqual((result["row_status"], result["result_code"], result["warnings"]),
            ("SUCCESS", 4, ["TAX_CHECK_BYPASSED"]))
        self.assertEqual(self.receipts[-1][0], result)
        self.assertEqual(self.acquisitions, 1)

    def test_tax_bypass_receipt_failure_replays_original_warning(self):
        NS["TAX_POLICY"] = {**CALLER, "skip_tax_check": True}
        self.current["tax_flag_purchase"] = "BLOCK"
        self.fail_receipt = True
        with self.assertRaises(RuntimeError):
            self.process()
        saved = self.logs[(NS["request_identity"](request()), "OUTCOME")]
        self.fail_receipt = False
        NS["TAX_POLICY"] = {}
        result = self.process()
        self.assertEqual(result, json.loads(saved["decision_json"]))
        self.assertEqual(result["warnings"], ["TAX_CHECK_BYPASSED"])
        self.assertEqual(self.receipts[-1][1], saved["decided_at"])
        self.assertEqual(self.acquisitions, 1)

    def test_uncommitted_tax_bypass_is_rechecked_when_disabled(self):
        NS["TAX_POLICY"] = {**CALLER, "skip_tax_check": True}
        self.current["tax_flag_purchase"] = "BLOCK"
        original_acquire = NS["acquire_invoice"]
        NS["acquire_invoice"] = lambda *args: None
        with self.assertRaises(RuntimeError):
            self.process()
        NS["acquire_invoice"] = original_acquire
        NS["TAX_POLICY"] = CALLER
        self.assertEqual(self.process()["reason_code"], "TAX_BLOCK")
        self.assertEqual(self.acquisitions, 0)
        self.assertEqual(self.current["occupancy_status"], "FREE")

    def test_receipt_failure_replays_original_result_and_time(self):
        self.fail_receipt = True
        with self.assertRaises(RuntimeError):
            self.process()
        saved = self.logs[(NS["request_identity"](request()), "OUTCOME")]
        self.fail_receipt = False
        self.current["official_invoice_status_code"] = "VOID"
        self.assertEqual(self.process()["row_status"], "SUCCESS")
        self.assertEqual(self.receipts[-1][1], saved["decided_at"])
        self.assertEqual(self.acquisitions, 1)

    def test_mutated_same_item_rejected(self):
        self.process()
        self.assertEqual(self.process(request(voucher_no="changed"))["reason_code"], "REQUEST_CONTENT_CHANGED")
        self.assertEqual(self.acquisitions, 1)

    def test_same_invoice_two_documents_partial_success(self):
        self.assertEqual(self.process()["row_status"], "SUCCESS")
        self.assertEqual(self.process(request(doc_id="DOC2"))["row_status"], "CONFLICT")
        self.assertEqual(self.current["occupy_doc_id"], "DOC1")
        self.assertEqual(self.acquisitions, 1)

    def test_uncommitted_intent_rechecks_on_retry(self):
        original_acquire = NS["acquire_invoice"]
        NS["acquire_invoice"] = lambda *args: None
        with self.assertRaises(RuntimeError):
            self.process()
        self.assertEqual(len(self.logs), 1)
        NS["acquire_invoice"] = original_acquire
        self.current["tax_flag_purchase"] = "BLOCK"
        self.assertEqual(self.process()["row_status"], "NOT_ELIGIBLE")
        self.assertEqual(self.acquisitions, 0)

    def test_missing_pool_invoice_is_not_fake(self):
        self.current = None
        result = self.process()
        self.assertEqual(result["row_status"], "NOT_FOUND")
        self.assertIsNone(result["result_code"])
        self.assertEqual(self.acquisitions, 0)

    def test_linked_red_denial_replays_without_acquiring(self):
        self.current["linked_red_count"] = 1
        result = self.process()
        self.assertEqual((result["row_status"], result["reason_code"], result["result_code"]),
            ("NOT_ELIGIBLE", "REVERSED_BY_RED_INVOICE", 1))
        self.current["linked_red_count"] = 0
        self.assertEqual(self.process(), result)
        self.assertEqual(self.acquisitions, 0)
        self.assertEqual(self.current["occupancy_status"], "FREE")


class AcceptanceIsolationTests(unittest.TestCase):
    def test_test_tables_use_delta_create_without_writer_modes(self):
        acceptance_path = PATH.parents[2] / "explore/wfc_occupancy_acceptance.py"
        acceptance_tree = ast.parse(acceptance_path.read_text(encoding="utf-8-sig"))
        creation = next(node for node in acceptance_tree.body if isinstance(node, ast.For)
            and isinstance(node.target, ast.Tuple)
            and [target.id for target in node.target.elts] == ["test_table", "source_table"])
        methods = {node.func.attr for node in ast.walk(creation)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertTrue({"create", "tableName", "addColumns", "execute"}.issubset(methods))
        self.assertTrue({"mode", "saveAsTable", "createOrReplace", "createIfNotExists"}.isdisjoint(methods))

    def test_acceptance_functions_have_private_configuration_and_injection(self):
        acceptance_path = PATH.parents[2] / "explore/wfc_occupancy_acceptance.py"
        acceptance_tree = ast.parse(acceptance_path.read_text(encoding="utf-8-sig"))
        start = next(index for index, node in enumerate(acceptance_tree.body)
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == "WFC_SOURCE_GLOBALS")
        end = next(index for index, node in enumerate(acceptance_tree.body)
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript)
            and isinstance(node.targets[0].slice, ast.Constant)
            and node.targets[0].slice.value == "DWD_INVOICE_HEADER_TBL")
        original_policy = NS["TAX_POLICY"]
        original_reader = NS["get_invoice"]
        scope = dict(process_request=NS["process_request"], FunctionType=FunctionType,
            TEST_TAX_POLICY=CALLER, DWS_DB="sandbox", TEST_HEADER_NAME="test_header")
        exec(compile(ast.Module(body=acceptance_tree.body[start:end + 1], type_ignores=[]),
            str(acceptance_path), "exec"), scope)
        isolated = scope["WFC_GLOBALS"]
        self.assertIs(isolated["process_request"].__globals__, isolated)
        self.assertIs(isolated["get_invoice"].__globals__, isolated)
        self.assertEqual((isolated["DWD_DB"], isolated["DWD_INVOICE_HEADER_TBL"]),
            ("sandbox", "test_header"))
        self.assertIs(NS["TAX_POLICY"], original_policy)
        self.assertIs(isolated["TAX_POLICY"], CALLER)
        isolated["get_invoice"] = lambda *args: None
        self.assertIs(NS["get_invoice"], original_reader)


class WriteContractTests(unittest.TestCase):
    def test_no_release_and_only_occupancy_columns_updated(self):
        acquire = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "acquire_invoice")
        assignment = next(node for node in ast.walk(acquire) if isinstance(node, ast.Assign) and
            any(isinstance(target, ast.Name) and target.id == "changes" for target in node.targets))
        self.assertEqual({keyword.arg for keyword in assignment.value.keywords}, set(NS["OCCUPANCY_FIELDS"]))
        self.assertIn('F.col("data_version").eqNullSafe', ast.get_source_segment(PATH.read_text(encoding="utf-8-sig"), acquire))
        self.assertFalse(any(isinstance(node, ast.FunctionDef) and "release" in node.name for node in TREE.body))

    def test_receipt_never_updates_request_inputs(self):
        receipt = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "write_receipt")
        update = next(node for node in ast.walk(receipt) if isinstance(node, ast.Call) and
            isinstance(node.func, ast.Attribute) and node.func.attr == "update")
        changes = next(keyword.value for keyword in update.keywords if keyword.arg == "set")
        self.assertEqual({keyword.arg for keyword in changes.keywords},
            {"row_status", "result_detail", "processed_at", "processed_by_run_id"})

    def test_logs_insert_only(self):
        logger = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "append_log")
        methods = {node.func.attr for node in ast.walk(logger) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)}
        self.assertIn("whenNotMatchedInsertAll", methods)
        self.assertNotIn("whenMatchedUpdate", methods)

    def test_delta_conflict_classification(self):
        conflict = type("ConcurrentAppendException", (Exception,), {})
        self.assertTrue(NS["is_delta_conflict"](conflict()))
        self.assertFalse(NS["is_delta_conflict"](ValueError()))


class ReadViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = PATH.parents[2] / "setup/create_tables.py"
        cls.tree = ast.parse(cls.path.read_text(encoding="utf-8-sig"))
        cls.namespace = dict(DWS_DB="dws", DWD_DB="dwd", INVOICE_SUMMARY_TBL="summary",
            DWD_INVOICE_HEADER_TBL="header", OCCUPY_REQUEST_TBL="requests")
        for statement in cls.tree.body:
            if isinstance(statement, ast.FunctionDef) and statement.name == "build_wfc_read_view_sql":
                exec(compile(ast.Module(body=[statement], type_ignores=[]), str(cls.path), "exec"), cls.namespace)
        cls.columns = {}
        for statement in cls.tree.body:
            if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.List):
                for target in statement.targets:
                    if isinstance(target, ast.Name) and target.id in {
                            "DWS_SUMMARY_COLUMNS", "DWD_HEADER_COLUMNS", "WFC_REQUEST_COLUMNS"}:
                        cls.columns[target.id] = [item.elts[0].value for item in statement.value.elts]

    def test_view_section_reloads_constants_and_selects_catalog(self):
        source = self.path.read_text(encoding="utf-8-sig")
        section = source.split("# MAGIC ### \u4e1a\u52a1\u9884\u67e5 / \u5360\u7528\u56de\u6267\u53ea\u8bfb\u89c6\u56fe", 1)[1]
        self.assertIn("# MAGIC %run ../include/Constants\n\n# COMMAND ----------", section)
        self.assertLess(section.index("# MAGIC %run ../include/Constants"),
            section.index("spark.catalog.setCurrentCatalog(CDP_CAT)"))
        operations = []
        spark = SimpleNamespace(catalog=SimpleNamespace(setCurrentCatalog=lambda catalog: operations.append(("catalog", catalog))),
            sql=lambda sql: operations.append(("sql", sql)))
        scope = dict(self.namespace, WFC_STATUS_POLICY=NS["WFC_STATUS_POLICY"], CDP_CAT="cdp_test", spark=spark)
        exec(compile(section, str(self.path), "exec"), scope)
        self.assertEqual(operations[0], ("catalog", "cdp_test"))
        self.assertEqual([operation for operation, value in operations], ["catalog", "sql", "sql"])

    def make_sql(self, policy=POLICY):
        return self.namespace["build_wfc_read_view_sql"](policy)

    def query(self, sql, value=None, header=None, requests=(), principal="caller@example.test"):
        with sqlite3.connect(":memory:") as connection:
            connection.row_factory = sqlite3.Row
            connection.create_function("current_user", 0, lambda: principal)
            connection.create_function("concat_ws", -1,
                lambda separator, *values: separator.join(str(value) for value in values if value is not None))
            connection.create_function("unhex", 1, bytes.fromhex)
            connection.create_function("decode", 2, lambda value, encoding: value.decode(encoding))
            connection.execute("ATTACH DATABASE ':memory:' AS dws")
            connection.execute("ATTACH DATABASE ':memory:' AS dwd")
            for table, schema, rows in (("dws.summary", "DWS_SUMMARY_COLUMNS", [value] if value else []),
                    ("dwd.header", "DWD_HEADER_COLUMNS", [header] if header else []),
                    ("dws.requests", "WFC_REQUEST_COLUMNS", requests)):
                columns = self.columns[schema]
                connection.execute(f"CREATE TABLE {table} ({', '.join(columns)})")
                for row in rows:
                    values = [str(row[name]) if isinstance(row.get(name), datetime) else row.get(name) for name in columns]
                    connection.execute(f"INSERT INTO {table} VALUES ({', '.join('?' for name in columns)})", values)
            query = sql.split(" AS\n", 1)[1]
            return [dict(row) for row in connection.execute(query)]

    def test_views_have_no_identity_or_company_filter(self):
        views = self.make_sql()
        for sql in views.values():
            self.assertNotIn("current_user()", sql)
            self.assertNotIn("access_scope", sql)
        sql = views["v_invoice_precheck"]
        for principal in ("reader@example.test", "other@example.test"):
            for company in ("CN01", "CN02", None):
                self.assertEqual(len(self.query(sql, invoice(company_code=company), principal=principal)), 1)

    def test_precheck_matches_decision_matrix(self):
        cases = [dict(), dict(tax_flag_purchase="WARN"), dict(tax_flag_purchase="BLOCK"),
            dict(tax_status_purchase="INCOMPLETE"), dict(tax_flag_purchase=None),
            dict(verify_status="NEGATIVE"), dict(verify_status=None), dict(is_blue_invoice=False),
            dict(official_invoice_status_code="VOID"), dict(official_invoice_status_code=None,
                official_status_checked_at=None), dict(occupancy_status="OCCUPIED"),
            dict(occupancy_status=None), dict(occupancy_version=None), dict(occupy_doc_id="residual"),
            dict(data_version=None), dict(is_deleted=None), dict(publication_status=None),
            dict(invoice_key=None), dict(buyer_tax_id=None), dict(invoice_date=None), dict(total_amount=None)]
        for changes in cases:
            with self.subTest(changes=changes):
                value = invoice(**changes)
                row = self.query(self.make_sql()["v_invoice_precheck"], value)[0]
                outcome = decide(value, dict(skip_tax_check=True))
                self.assertEqual(row["usable"], "Y" if outcome["row_status"] == "ACQUIRE" else "N")
                if outcome["row_status"] != "ACQUIRE":
                    self.assertIn(outcome["reason_code"], row["unusable_reasons"])
                for track in ("purchase", "te"):
                    outcome = decide(value, dict(skip_tax_check=False, track=track))
                    self.assertEqual(row[f"usable_{track}"], "Y" if outcome["row_status"] == "ACQUIRE" else "N")
                    if outcome["row_status"] != "ACQUIRE":
                        self.assertIn(outcome["reason_code"], row[f"unusable_reasons_{track}"])
                self.assertNotIn("TAX_CHECK_BYPASSED", row["warnings"])

    def test_red_link_excel_status_and_strict_unknown(self):
        sql = self.make_sql()["v_invoice_precheck"]
        for changes, reason in ((dict(linked_red_invoice_count=1), "REVERSED_BY_RED_INVOICE"),
                (dict(is_void=True), "OFFICIAL_STATUS_DENIED"),
                (dict(official_invoice_status="\u5df2\u7ea2\u51b2-\u90e8\u5206"), "OFFICIAL_STATUS_DENIED")):
            row = self.query(sql, invoice(), dict(invoice_id="pool-id", **changes))[0]
            self.assertEqual(row["usable"], "N")
            self.assertIn(reason, row["unusable_reasons"])
        row = self.query(self.make_sql(policy=STRICT)["v_invoice_precheck"],
            invoice(official_invoice_status_code=None, official_status_checked_at=None))[0]
        self.assertIn("OFFICIAL_STATUS_UNCONFIRMED", row["unusable_reasons"])

    def test_track_and_occupancy_details(self):
        sql = self.make_sql()["v_invoice_precheck"]
        row = self.query(sql, invoice(tax_flag_purchase="BLOCK", tax_flag_te="ALLOW"))[0]
        self.assertEqual(row["usable"], "Y")
        self.assertEqual(row["usable_purchase"], "N")
        self.assertEqual(row["usable_te"], "Y")
        row = self.query(sql, invoice(occupancy_status="OCCUPIED", occupy_source="procurement",
            occupy_doc_id="private-document"))[0]
        self.assertEqual(row["occupied_by"], "procurement:private-document")
        self.assertEqual(row["occupy_doc_id"], "private-document")
        self.assertEqual(row["tax_flag_purchase"], "ALLOW")
        self.assertEqual(row["tax_flag_te"], "ALLOW")

    def test_receipt_keeps_pending_and_not_found_without_pool_join(self):
        requests = [request(row_status="PENDING"), request(request_id="REQ2", row_status="NOT_FOUND"),
            request(request_id="REQ3", source_system="other-source", row_status="SUCCESS")]
        sql = self.make_sql()["v_invoice_occupy_receipt"]
        rows = self.query(sql, requests=requests)
        self.assertEqual([row["row_status"] for row in rows], ["PENDING", "NOT_FOUND", "SUCCESS"])
        self.assertEqual(set(rows[0]), set(self.columns["WFC_REQUEST_COLUMNS"]))
        self.assertEqual(self.query(sql, requests=requests, principal="other@example.test"), rows)

    def test_no_scope_join_duplicates_rows(self):
        sql = self.make_sql()["v_invoice_occupy_receipt"]
        self.assertEqual(len(self.query(sql, requests=[request()])), 1)
        sql = self.make_sql()["v_invoice_precheck"]
        row, = self.query(sql, invoice(tax_flag_purchase="BLOCK", tax_flag_te="BLOCK"))
        self.assertEqual((row["usable"], row["usable_purchase"], row["usable_te"]), ("Y", "N", "N"))
        self.assertEqual(row["warnings"], "")

    def test_status_escaping_and_invalid_status_policy(self):
        status = "VOID'\\VALUE"
        sql = self.make_sql(policy={**POLICY, "denied": [status]})["v_invoice_precheck"]
        self.assertEqual(self.query(sql, invoice(official_invoice_status_code=status))[0]["usable"], "N")
        with self.assertRaises(ValueError):
            self.make_sql(policy={**POLICY, "require_confirmed": "false"})

    def test_tax_switch_is_local_to_wfc_and_never_used_by_views(self):
        self.assertNotIn("WFC_TAX_POLICY", CONSTANTS_PATH.read_text(encoding="utf-8-sig"))
        self.assertEqual(NS["TAX_POLICY"], dict(skip_tax_check=False, track_by_source={"TE": "te"}))
        for sql in self.make_sql().values():
            for name in ("skip_tax_check", "tax_check_applied", "selected_tax_status", "TAX_CHECK_BYPASSED"):
                self.assertNotIn(name, sql)
        for track in ("purchase", "te"):
            for changes in (dict(), {f"tax_flag_{track}": "BLOCK"},
                    {f"tax_status_{track}": None}, {f"tax_flag_{track}": None}):
                with self.subTest(track=track, changes=changes):
                    value = invoice(**changes)
                    row, = self.query(self.make_sql()["v_invoice_precheck"], value)
                    outcome = decide(value, dict(skip_tax_check=False, track=track))
                    self.assertEqual(row[f"usable_{track}"], "Y" if outcome["row_status"] == "ACQUIRE" else "N")


class BatchEquivalenceTests(unittest.TestCase):
    NOW = datetime(2026, 11, 30, 17)

    def setUp(self):
        import copy

        self.copy = copy.deepcopy
        batch_path = PATH
        batch_tree = ast.parse(batch_path.read_text(encoding="utf-8-sig"))
        self.batch = {**NS, "TAX_POLICY": dict(skip_tax_check=False, track_by_source={"TE": "te"}),
            "STATUS_POLICY": POLICY}
        exec(compile(ast.Module(body=[node for node in batch_tree.body if isinstance(node, ast.FunctionDef)],
            type_ignores=[]), str(batch_path), "exec"), self.batch)
        append = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == "append_log")
        self.log_expression = compile(ast.Expression(body=next(node.value for node in append.body
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "row"
                for target in node.targets))), str(PATH), "eval")

    def world(self, values, logs=None):
        return dict(values=self.copy(values), logs=self.copy(logs or {}), receipts={}, acquisitions=0)

    def run_world(self, world, requests, batch, fail_phase=None):
        clock = SimpleNamespace(now=lambda: self.NOW)

        def get_invoice_value(session, table, req):
            value = world["values"].get(self.batch["invoice_lookup_key"](req))
            if isinstance(value, Exception):
                raise value
            return self.copy(value)

        def get_log_value(session, table, event, phase):
            return self.copy(world["logs"].get((event, phase)))

        def append(session, table, req, value, event, phase, result, before, actor, run_id):
            if phase == world.get("fail_phase"):
                world["fail_phase"] = None
                raise RuntimeError("injected log failure")
            key = event, phase
            if key not in world["logs"]:
                row = eval(self.log_expression, {**NS, "datetime": clock, "request": req, "invoice": value,
                    "event_id": event, "phase": phase, "outcome": result, "before": before,
                    "actor": actor, "run_id": run_id, "fingerprint": NS["request_fingerprint"](req)})
                world["logs"][key] = row
            return self.copy(world["logs"][key])

        def acquire(session, table, req, value, event):
            current = world["values"][self.batch["invoice_lookup_key"](req)]
            if current["occupancy_status"] != "FREE" or current["data_version"] != value["data_version"]:
                return None
            current.update(occupancy_status="OCCUPIED", occupy_source=req["source_system"],
                occupy_doc_id=req["doc_id"], occupy_request_id=req["request_id"], occupied_at=self.NOW,
                occupancy_version=current["occupancy_version"] + 1, occupancy_event_id=event)
            world["acquisitions"] += 1
            return self.copy(current)

        def receipt(session, table, req, result, timestamp, run_id):
            world["receipts"][NS["request_fingerprint"](req)] = (self.copy(result), timestamp, run_id)

        environment = {**NS, "get_invoice": get_invoice_value, "get_log": get_log_value, "append_log": append,
            "acquire_invoice": acquire, "write_receipt": receipt, "TAX_POLICY": self.batch["TAX_POLICY"],
            "STATUS_POLICY": POLICY, "datetime": clock}
        process = FunctionType(NS["process_request"].__code__, environment)
        world["fail_phase"] = fail_phase
        unique = {NS["request_fingerprint"](req): req for req in requests}
        errors = []
        if not batch:
            for req in unique.values():
                try:
                    process(None, "requests", "summary", "logs", req, "actor", "RUN")
                except Exception:
                    errors.append(req)
            return errors
        remaining = list(unique.values())
        while remaining:
            plans, deferred, failures = self.batch["plan_wave"](remaining,
                self.copy(world["values"]), self.copy(world["logs"]))
            errors.extend(req for req, error in failures)
            try:
                for plan in plans:
                    if plan["new_intent"]:
                        plan["intent"] = append(None, "logs", plan["request"], plan["invoice"], plan["event"],
                            "INTENT", plan["outcome"], plan["before"], "actor", "RUN")
                for plan in plans:
                    if plan["acquire"]:
                        acquire(None, "summary", plan["request"], plan["invoice"], plan["event"])
                completed, failures = self.batch["finalize_acquisitions"](plans, self.copy(world["values"]))
                errors.extend(req for req, error in failures)
                for plan in completed:
                    if plan["new_outcome"]:
                        plan["saved"] = append(None, "logs", plan["request"], plan["invoice"], plan["event"],
                            "OUTCOME", plan["outcome"], plan["before"], "actor", "RUN")
                for plan in completed:
                    saved = plan["saved"]
                    receipt(None, "requests", plan["request"], plan["outcome"],
                        saved["decided_at"] if saved else self.NOW, saved["run_id"] if saved else "RUN")
            except Exception:
                for plan in plans:
                    try:
                        process(None, "requests", "summary", "logs", plan["request"], "actor", "RUN")
                    except Exception:
                        errors.append(plan["request"])
            remaining = deferred
        return errors

    def test_batch_matches_original_for_mixed_requests_and_same_invoice_competition(self):
        first = request(source_system="TE")
        other = request(source_system="TE", request_id="REQ2", doc_id="DOC2")
        missing = request(source_system="TE", invoice_no="22222222222222222222")
        unknown = request(source_system="OTHER", invoice_no="33333333333333333333")
        incomplete = request(source_system="TE", invoice_no="44444444444444444444")
        invalid = request(source_system="TE", invoice_no="bad")
        ambiguous = request(source_system="TE", invoice_no="55555555555555555555")
        changed = dict(first, voucher_no="changed")
        values = {self.batch["invoice_lookup_key"](first): invoice(tax_flag_purchase="BLOCK", tax_flag_te="WARN"),
            self.batch["invoice_lookup_key"](unknown): invoice(invoice_id="other"),
            self.batch["invoice_lookup_key"](incomplete): invoice(invoice_id="incomplete", tax_status_te="INCOMPLETE"),
            self.batch["invoice_lookup_key"](ambiguous): ValueError("INVOICE_MATCH_AMBIGUOUS")}
        requests = [first, first, other, missing, unknown, incomplete, invalid, ambiguous, changed]
        old, new = self.world(values), self.world(values)
        self.assertEqual(self.run_world(old, requests, False), [])
        self.assertEqual(self.run_world(new, requests, True), [])
        self.assertEqual(old["receipts"], new["receipts"])
        self.assertEqual(old["acquisitions"], new["acquisitions"])
        self.assertEqual(old["logs"], new["logs"])
        for key in values:
            if isinstance(values[key], dict):
                self.assertEqual(old["values"][key], new["values"][key])

    def test_batch_recovers_commit_before_outcome_and_replays_original_decision(self):
        req = request(source_system="TE")
        key = self.batch["invoice_lookup_key"](req)
        old = self.world({key: invoice(tax_flag_te="WARN")})
        new = self.world({key: invoice(tax_flag_te="WARN")})
        self.run_world(old, [req], False, fail_phase="OUTCOME")
        self.run_world(new, [req], True, fail_phase="OUTCOME")
        old["values"][key]["tax_flag_te"] = "BLOCK"
        new["values"][key]["tax_flag_te"] = "BLOCK"
        self.run_world(old, [req], False)
        self.run_world(new, [req], True)
        self.assertEqual(old["receipts"], new["receipts"])
        self.assertEqual(old["logs"], new["logs"])
        self.assertEqual((old["acquisitions"], new["acquisitions"]), (1, 1))
        self.assertEqual(next(iter(new["receipts"].values()))[0]["result_code"], 4)

    def test_unconfirmed_version_change_cannot_be_reported_as_success(self):
        req = request(source_system="TE")
        key = self.batch["invoice_lookup_key"](req)
        plans, _, _ = self.batch["plan_wave"]([req], {key: invoice()}, {})
        completed, failures = self.batch["finalize_acquisitions"](plans, {key: invoice(data_version="changed")})
        self.assertEqual(completed, [])
        self.assertEqual(len(failures), 1)

    def test_batch_log_payload_matches_original_log_builder(self):
        req = request(source_system="TE")
        key = self.batch["invoice_lookup_key"](req)
        plans, _, _ = self.batch["plan_wave"]([req], {key: invoice()}, {})
        plan = plans[0]
        original = eval(self.log_expression, {**NS, "datetime": SimpleNamespace(now=lambda: self.NOW),
            "request": req, "invoice": plan["invoice"], "event_id": plan["event"], "phase": "INTENT",
            "outcome": plan["outcome"], "before": plan["before"], "actor": "actor", "run_id": "RUN",
            "fingerprint": NS["request_fingerprint"](req)})
        self.assertEqual(self.batch["make_log_row"](plan, "INTENT", "actor", "RUN", self.NOW), original)

    def test_batch_source_can_load_without_running_either_service(self):
        import runpy
        from unittest.mock import patch

        fake_sql = SimpleNamespace(functions=SimpleNamespace(), types=SimpleNamespace())
        with patch.dict("sys.modules", {"delta": SimpleNamespace(),
                "delta.tables": SimpleNamespace(DeltaTable=SimpleNamespace()),
                "pyspark": SimpleNamespace(), "pyspark.sql": fake_sql}):
            definitions = runpy.run_path(str(PATH),
                run_name="batch_definitions", init_globals=NS)
        self.assertTrue(callable(definitions["run_occupancy"]))
        self.assertEqual(definitions["TAX_POLICY"], NS["TAX_POLICY"])

    def test_batch_cas_updates_only_seven_columns_and_rejects_stale_versions(self):
        req = request(source_system="TE")
        fixture = self

        class Source:
            def __init__(self, rows):
                self.rows = rows

            def withColumn(self, name, expression):
                self.rows = [{**row, name: expression.evaluate(row)} for row in self.rows]
                return self

            def alias(self, name):
                return self

        class Target:
            def alias(self, name):
                return self

            def merge(self, source, condition):
                fixture.assertEqual(condition, "target.invoice_id = source.invoice_id")
                self.source = source
                return self

            def whenMatchedUpdate(self, condition, set):
                self.condition, self.changes = condition, set
                fixture.assertEqual(builtins_set(set), builtins_set(NS["OCCUPANCY_FIELDS"]))
                return self

            def execute(self):
                for source in self.source.rows:
                    values = {**{f"target.{key}": value for key, value in fixture.current.items()},
                        **{f"source.{key}": value for key, value in source.items()}}
                    if self.condition.evaluate(values):
                        fixture.current.update({name: expression.evaluate(values)
                            for name, expression in self.changes.items()})

        builtins_set = set
        schema = {name: SimpleNamespace(name=name, dataType=None) for name in
            ("invoice_id", "data_version", *NS["OCCUPANCY_FIELDS"])}
        self.batch.update(F=FakeFunctions, T=SimpleNamespace(StructType=lambda fields: fields,
            StructField=lambda name, data_type: SimpleNamespace(name=name, dataType=data_type)),
            DeltaTable=SimpleNamespace(forName=lambda *args: Target()), assert_wfb_idle=lambda session: None)
        session = SimpleNamespace(createDataFrame=lambda rows, fields: Source(rows))
        for changes, expected in (({}, "OCCUPIED"), ({"data_version": "changed"}, "FREE"),
                ({"occupancy_version": 9}, "FREE"), ({"occupancy_status": "OCCUPIED", "occupy_doc_id": "OTHER"}, "OCCUPIED")):
            self.current = invoice(**changes)
            original = self.copy(self.current)
            plans, _, _ = self.batch["plan_wave"]([req], {self.batch["invoice_lookup_key"](req): invoice()}, {})
            self.batch["acquire_batch"](session, "summary", schema, plans)
            self.assertEqual(self.current["occupancy_status"], expected)
            if changes:
                self.assertEqual(self.current, original)
            else:
                self.assertEqual(self.current["occupancy_version"], 1)
                self.batch["acquire_batch"](session, "summary", schema, plans)
                self.assertEqual(self.current["occupancy_version"], 1)
                self.assertEqual({name: value for name, value in self.current.items() if name not in NS["OCCUPANCY_FIELDS"]},
                    {name: value for name, value in original.items() if name not in NS["OCCUPANCY_FIELDS"]})


if __name__ == "__main__":
    unittest.main()