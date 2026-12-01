import ast
import hashlib
import json
import re
import unicodedata
import unittest
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parent.parent / "invoice_pool"
MERGE_PATH = ROOT / "de/dwd/wf_b_invoice_merge.py"
SETUP_PATH = ROOT / "setup/create_tables.py"
MERGE_TREE = ast.parse(MERGE_PATH.read_text(encoding="utf-8-sig"))
MERGE_TREE_TE = ast.parse((ROOT / "de/cstg/wf_b_te_standardize.py").read_text(encoding="utf-8-sig"))
SETUP_TREE = ast.parse(SETUP_PATH.read_text(encoding="utf-8-sig"))
NAMESPACE = dict(hashlib=hashlib, json=json, re=re, unicodedata=unicodedata,
    Decimal=Decimal, InvalidOperation=InvalidOperation, datetime=datetime,
    LEQI_TRADITIONAL_FPLX={"01", "02", "03", "04", "08", "10", "11", "14", "15"})
CONSTANTS = {"DICTIONARY_VERSION", "SOURCE_PRIORITY", "LEGACY_TAX_ID", "HEADER_MAPPING", "ITEM_MAPPING", "ITEM_EXTRA_MAPPING",
    "ELEMENT_TYPE_MAPPING", "SUPPLEMENTARY_ELEMENT_TYPES", "TECHNICAL_REASONS", "NON_BLOCKING_REASONS", "NON_BLOCKING_PREFIXES", "TAX_ID_FIELDS", "TEXT_COMPARE_FIELDS", "ATTRIBUTE_MAPPING", "MONEY_FIELDS", "BUSINESS_HEADER_FIELDS", "IDENTITY_FIELDS",
    "IDENTITY_ISSUES", "OFFICIAL_SOURCES", "OFFICIAL_STATUS_JOIN_FIELDS", "REVERSAL_FIELDS",
    "EXCEL_ATTRIBUTE_MAPPING", "EXCEL_ATTRIBUTE_METADATA_FIELDS", "ITEM_REQUIRED_FIELDS", "ITEM_SOURCE_QUALITY_ISSUES",
    "OFFICIAL_CORRECTION_PREFIX", "TEXT_COMPARE_FIELDS", "REMARK_PRIORITY",
    "LOOKUP_PROBE_SIZE", "LOOKUP_PROBE_MIN_SAMPLES", "LOOKUP_RULES_CHANGED_AT",
    "LOOKUP_WORKERS", "LOOKUP_RETRY_WORKERS", "LOOKUP_ERROR_RETRY_HOURS", "LOOKUP_RETRY_CODES",
    "CHECK_ELEMENT_PATHS", "CHECK_ITEM_KEYS", "CHECK_OUTCOME_REASONS", "FPLX_RULES"}
for statement in MERGE_TREE.body:
    if isinstance(statement, ast.FunctionDef) or (isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in CONSTANTS for target in statement.targets)):
        exec(compile(ast.Module(body=[statement], type_ignores=[]), str(MERGE_PATH), "exec"), NAMESPACE)


class Primitive:
    def __init__(self, *values):
        self.values = values


class StructField:
    def __init__(self, name, dataType, **options):
        self.name, self.dataType = name, dataType
        self.metadata = options.get("metadata", {})


class StructType:
    def __init__(self, fields):
        self.fields = fields

    def __getitem__(self, name):
        return next(field for field in self.fields if field.name == name)


class ArrayType:
    def __init__(self, elementType):
        self.elementType = elementType


class MapType:
    def __init__(self, keyType, valueType):
        self.keyType, self.valueType = keyType, valueType


TYPES = SimpleNamespace(StructField=StructField, StructType=StructType, ArrayType=ArrayType, MapType=MapType,
    **{name: type(name, (Primitive,), {}) for name in (
        "StringType", "DateType", "TimestampType", "LongType", "IntegerType", "DecimalType", "BooleanType")})
SCHEMA = {"T": TYPES}
for statement in SETUP_TREE.body:
    if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id in {
            "DWD_REFERENCE_TYPE", "DWD_HEADER_COLUMNS", "DWD_ITEM_COLUMNS", "DWD_ELEMENT_COLUMNS", "fplxs"}
            for target in statement.targets):
        exec(compile(ast.Module(body=[statement], type_ignores=[]), str(SETUP_PATH), "exec"), SCHEMA)


FPLX_RULES = NAMESPACE["FPLX_RULES"]


def source_record(source="leqi", identity="L", **updates):
    record = {field: None for field in NAMESPACE["BUSINESS_HEADER_FIELDS"]}
    record.update(invoice_id="candidate", invoice_key="26990000000000000001", invoice_number="26990000000000000001",
        source_system_code=source, source_record_id=identity, buyer_tax_id="BUYER", seller_tax_id="SELLER",
        invoice_date=date(2026, 1, 1), invoice_query_type_code="81", amount_excluding_tax=Decimal("100"),
        tax_amount=Decimal("13"), total_amount=Decimal("113"), currency_code="CNY", standard_items=[],
        standard_elements=[], mapped_company_code="1000", company_mapping_count=1, organization_reference_version=7)
    record["source_reference"] = dict(source_system_code=source, source_record_id=identity,
        source_invoice_key=record["invoice_key"], source_delta_version=1, source_content_hash="safe-hash",
        source_loaded_at=datetime(2026, 1, 2), source_quality_issues=[], seller_tax_id_context=None,
        seller_tax_id_masked=None, report_header_id="H1" if source == "te" else None,
        report_number="R1" if source == "te" else None, expense_matches=[])
    record.update(updates)
    return record


def item(**updates):
    value = dict(item_name="service", amount_excluding_tax=Decimal("100"), tax_amount=Decimal("13"),
        tax_rate_expression="13%")
    value.update(updates)
    return value


def check_evidence(**updates):
    value = dict(source_record_id="CHK:26990000000000000001", buyer_tax_id="BUYER", seller_tax_id="SELLER",
        invoice_date=date(2026, 1, 1), amount_excluding_tax=Decimal("100"), tax_amount=Decimal("13"),
        total_amount=Decimal("113"), checked_at=datetime(2026, 1, 3))
    value.update(updates)
    return value


class Expression:
    def __init__(self, evaluate, name=None):
        self.evaluate, self.name = evaluate, name

    def alias(self, name):
        return Expression(self.evaluate, name)

    def __getitem__(self, name):
        return Expression(lambda row: self.evaluate(row).get(name))

    def cast(self, dtype):
        def evaluate(row):
            value = self.evaluate(row)
            if value is None:
                return None
            if isinstance(dtype, TYPES.DecimalType) or isinstance(dtype, str) and dtype.startswith("decimal"):
                return Decimal(str(value))
            return value
        return Expression(evaluate, self.name)

    def rlike(self, pattern):
        return Expression(lambda row: bool(re.search(pattern, self.evaluate(row) or "")))

    def between(self, minimum, maximum):
        return Expression(lambda row: self.evaluate(row) is not None and minimum <= self.evaluate(row) <= maximum)

    def __truediv__(self, other):
        return Expression(lambda row: None if self.evaluate(row) is None else self.evaluate(row) / other.evaluate(row))


class Conditional(Expression):
    def __init__(self, branches):
        self.branches = branches
        super().__init__(lambda row: next((value.evaluate(row) for condition, value in self.branches
            if condition.evaluate(row)), None))

    def when(self, condition, value):
        return Conditional(self.branches + [(condition, value)])

    def otherwise(self, value):
        return self.when(Expression(lambda row: True), value)


class DwdTests(unittest.TestCase):
    def evaluate(self, *records):
        return NAMESPACE["evaluate_invoice_sources"](list(records))

    def test_lookup_scope_te_or_excel_with_negative_check(self):
        candidate = next(statement for statement in ast.walk(MERGE_TREE)
            if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == "candidates_df" for target in statement.targets))
        predicate = next(call.args[0] for call in ast.walk(candidate.value)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and call.func.attr == "filter")

        def conjuncts(expression):
            if isinstance(expression, ast.BinOp) and isinstance(expression.op, ast.BitAnd):
                return conjuncts(expression.left) + conjuncts(expression.right)
            return [ast.dump(expression)]

        for expression in ('F.col("has_leqi") == 0', 'F.col("non_vat") == 0'):
            self.assertIn(ast.dump(ast.parse(expression, mode="eval").body), conjuncts(predicate))
        scope = next(item for item in conjuncts(predicate) if "had_negative_check" in item)
        self.assertIn("has_te", scope)
        self.assertIn("had_amount_parity", scope)
        self.assertIn("BitOr", scope)

    def test_lookup_error_kind_classifies_without_message(self):
        node = next(item for item in ast.walk(MERGE_TREE)
            if isinstance(item, ast.FunctionDef) and item.name == "lookup_error_kind")
        environment = {"re": re}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(MERGE_PATH), "exec"), environment)
        classify = environment["lookup_error_kind"]
        limited = RuntimeError("secret")
        limited.response = SimpleNamespace(status_code=429)
        self.assertEqual(classify(limited), "HTTP状态429")
        self.assertEqual(classify(RuntimeError("乐企网关失败 to=x errorCode=E123")), "网关errorCode=E123")
        self.assertEqual(classify(RuntimeError("[Utils] 重试 3 次仍失败 url=x")), "连接或超时重试耗尽")
        self.assertEqual(classify(RuntimeError("查验票面解码失败，不回显原始报文")), "票面解码失败")
        self.assertEqual(classify(RuntimeError("secret-token")), "RuntimeError")

    def test_exception_candidates_retry_once_with_fewer_workers(self):
        self.assertLess(NAMESPACE["LOOKUP_RETRY_WORKERS"], NAMESPACE["LOOKUP_WORKERS"])
        self.assertEqual(NAMESPACE["LOOKUP_ERROR_RETRY_HOURS"], 1)
        self.assertTrue({"EXC", "02", "03", "04", "09"} <= set(NAMESPACE["LOOKUP_RETRY_CODES"]))
        self.assertNotIn("00", NAMESPACE["LOOKUP_RETRY_CODES"])
        pools = [ast.unparse(call) for call in ast.walk(MERGE_TREE) if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name) and call.func.id == "ThreadPoolExecutor"]
        self.assertTrue(any("LOOKUP_RETRY_WORKERS" in item for item in pools))

    def test_lookup_probe_is_small_and_retry_ignores_pre_change_results(self):
        self.assertEqual(NAMESPACE["LOOKUP_PROBE_SIZE"], 10)
        self.assertLessEqual(NAMESPACE["LOOKUP_PROBE_MIN_SAMPLES"], NAMESPACE["LOOKUP_PROBE_SIZE"])
        assignment = next(statement for statement in ast.walk(MERGE_TREE)
            if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == "retry_cutoff" for target in statement.targets))
        self.assertIn("LOOKUP_RULES_CHANGED_AT", ast.unparse(assignment))
        self.assertIn("greatest", ast.unparse(assignment))
        self.assertIsInstance(NAMESPACE["LOOKUP_RULES_CHANGED_AT"], datetime)

    def test_lookup_counts_printed_before_interface_calls(self):
        calls = [node for node in ast.walk(MERGE_TREE) if isinstance(node, ast.Call)]
        for label, worker in (("乐企接口查验范围", "probe_candidate"), ("乐企正式查验即将开始", "query_candidate")):
            output = next(call for call in calls if isinstance(call.func, ast.Name)
                and call.func.id == "print" and label in ast.unparse(call))
            invocation = next(call for call in calls if isinstance(call.func, ast.Attribute)
                and call.func.attr == "map" and call.args and isinstance(call.args[0], ast.Name)
                and call.args[0].id == worker)
            self.assertLess(output.lineno, invocation.lineno)
            self.assertIn("len(lookup_targets)", ast.unparse(output))
            self.assertTrue(any(keyword.arg == "flush" and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True for keyword in output.keywords))

    def test_source_invoice_key_copies_primary_input_without_changes(self):
        secondary = source_record("te", "T")
        primary = source_record("excel", "E")
        for raw_key in ("  00001234  ", "", None):
            with self.subTest(raw_key=raw_key):
                primary["upstream_invoice_key"] = raw_key
                result = self.evaluate(secondary, primary)
                self.assertEqual(result["source_invoice_key"], raw_key)
                self.assertEqual(result["invoice_key"], primary["invoice_key"])

    def test_exact_header_contract(self):
        output = self.evaluate(source_record())
        expected = {name for name, _, _ in SCHEMA["DWD_HEADER_COLUMNS"]} - {"record_hash", "loaded_at"}
        expected -= set(NAMESPACE["OFFICIAL_STATUS_JOIN_FIELDS"])  # 状态快照列由评估后按票键连接填入
        expected -= set(NAMESPACE["REVERSAL_FIELDS"])  # 红蓝关联列由评估后按原蓝字号码连接填入
        expected.update({"selected_item_source", "selected_item_record", "selected_element_source", "selected_element_record"})
        self.assertEqual(set(output), expected)
        header_names = {name for name, _, _ in SCHEMA["DWD_HEADER_COLUMNS"]}
        self.assertTrue(set(NAMESPACE["OFFICIAL_STATUS_JOIN_FIELDS"]).issubset(header_names))
        for key in ("DWD_HEADER_COLUMNS", "DWD_ITEM_COLUMNS", "DWD_ELEMENT_COLUMNS"):
            names = [name for name, _, _ in SCHEMA[key]]
            self.assertEqual(len(names), len(set(names)))
            self.assertTrue(all(comment for _, _, comment in SCHEMA[key]))

    def test_item_and_element_contracts(self):
        self.assertEqual(len(SCHEMA["DWD_ITEM_COLUMNS"]), 26)
        self.assertEqual(len(SCHEMA["DWD_ELEMENT_COLUMNS"]), 23)
        item_types = {name: dtype for name, dtype, _ in SCHEMA["DWD_ITEM_COLUMNS"]}
        self.assertEqual(item_types["tax_amount"].values, (18, 6))
        self.assertEqual(item_types["tax_rate_decimal"].values, (16, 6))
        for field in ("seller_tax_id_context", "seller_tax_id_masked"):
            self.assertIsInstance(SCHEMA["DWD_REFERENCE_TYPE"][field].dataType, TYPES.StringType)

    def test_fill_tracks_actual_source(self):
        result = self.evaluate(source_record(), source_record("excel", "E", seller_name="Supplier"))
        self.assertEqual(result["seller_name"], "Supplier")
        evidence = next(field for field in result["field_sources"] if field["field_name"] == "seller_name")
        self.assertEqual(evidence["source_record_id"], "E")

    def test_nonempty_and_conflicting_donors_not_overwritten(self):
        result = self.evaluate(source_record(seller_name="Original"), source_record("excel", "E", seller_name="Other"))
        self.assertEqual(result["seller_name"], "Original")
        result = self.evaluate(source_record(), source_record("excel", "E", seller_name="First"), source_record("te", "T", seller_name="Second"))
        self.assertIsNone(result["seller_name"])

    def test_official_identity_corrects_other_source_and_blocks_its_fill(self):
        result = self.evaluate(source_record(), source_record("excel", "E", buyer_tax_id="OTHER", seller_name="Unsafe"))
        self.assertIsNone(result["seller_name"])
        self.assertEqual(result["buyer_tax_id"], "BUYER")
        self.assertEqual(result["identity_status"], "CANDIDATE")
        self.assertIn("OFFICIAL_CORRECTION:buyer_tax_id", result["review_reasons"])
        self.assertEqual(result["verify_status"], "VERIFIED")
        excel = next(entry for entry in result["verification_results"] if entry["source_system_code"] == "excel")
        self.assertEqual((excel["status"], excel["difference_fields"]), ("CONFLICT", ["buyer_tax_id"]))

    def test_identity_conflict_without_official_blocks_fill(self):
        result = self.evaluate(source_record("excel", "E"), source_record("te", "T", buyer_tax_id="OTHER", seller_name="Unsafe"))
        self.assertIsNone(result["seller_name"])
        self.assertEqual(result["identity_status"], "CONFLICT")
        self.assertEqual(result["verify_status"], "CONFLICT")

    def test_unknown_or_other_currency_blocks_money_fill(self):
        for currency in (None, "USD"):
            result = self.evaluate(source_record(tax_amount=None, currency_code=currency), source_record("excel", "E"))
            self.assertIsNone(result["tax_amount"])

    def test_same_currency_money_fill_preserves_zero(self):
        result = self.evaluate(source_record(tax_amount=None), source_record("excel", "E", tax_amount=Decimal(0)))
        self.assertEqual(result["tax_amount"], Decimal(0))
        self.assertIn("HEADER_AMOUNT_PARITY", result["review_reasons"])

    def test_money_fill_rejects_disagreeing_tuple(self):
        result = self.evaluate(source_record(tax_amount=None), source_record("excel", "E", total_amount=Decimal("999")))
        self.assertIsNone(result["tax_amount"])

    def test_item_completeness_beats_priority(self):
        result = self.evaluate(source_record("excel", "E", standard_items=[item(item_name=None)]),
            source_record("te", "T", standard_items=[item()]))
        self.assertEqual(result["selected_item_record"], "T")

    def test_item_consistency_beats_row_count(self):
        result = self.evaluate(source_record("excel", "E", standard_items=[item(), item()]),
            source_record("te", "T", standard_items=[item()]))
        self.assertEqual(result["selected_item_record"], "T")

    def test_official_items_win_and_record_correction(self):
        result = self.evaluate(source_record(standard_items=[item(), item()]), source_record("excel", "E", standard_items=[item()]))
        self.assertEqual(result["selected_item_record"], "L")
        self.assertEqual(result["item_selection_reason"], "OFFICIAL_SOURCE")
        self.assertIn("OFFICIAL_CORRECTION:items", result["review_reasons"])
        self.assertIn("SELECTED_ITEMS_SUM_DIFFERENCE:amount_excluding_tax", result["review_reasons"])

    def test_empty_items_not_complete(self):
        result = self.evaluate(source_record())
        self.assertEqual(result["completeness"], 0)
        self.assertIsNone(result["selected_item_record"])
        self.assertIn("ITEMS_MISSING", result["review_reasons"])

    def test_te_uncollected_fields_are_counted_not_quality_issues(self):
        tree = ast.parse((ROOT / "de/cstg/wf_b_te_standardize.py").read_text(encoding="utf-8-sig"))
        literals = {node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        for code in ("SOURCE_ITEM_MISSING", "LINE_AMOUNT_INCOMPLETE", "HEADER_AMOUNT_INCOMPLETE"):
            self.assertNotIn(code, literals)
        for code in ("LINE_HEADER_TOTAL_DIFFERENCE", "HEADER_AMOUNT_PARITY"):
            self.assertIn(code, literals)
        nullable_fields = next(ast.literal_eval(statement.value) for statement in tree.body
            if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == "nullable_fields" for target in statement.targets))
        self.assertTrue({"amount_excluding_tax", "tax_amount", "total_amount"}.issubset(nullable_fields))

    def test_te_uncollected_amounts_and_items_are_not_review_issues(self):
        result = self.evaluate(source_record("te", "T", amount_excluding_tax=None, tax_amount=None))
        self.assertEqual(result["review_reasons"], ["OFFICIAL_VERIFICATION_PENDING"])
        self.assertEqual(result["review_status"], "AUTO_PENDING")
        self.assertEqual(result["verify_status"], "PENDING")
        self.assertEqual(result["completeness"], 0)
        self.assertIsNone(result["amount_excluding_tax"])
        self.assertIsNone(result["tax_amount"])
        self.assertIsNone(result["selected_item_record"])

    def test_te_uncollected_item_fields_are_not_review_issues(self):
        result = self.evaluate(source_record("te", "T", standard_items=[item(
            item_name=None, amount_excluding_tax=None, tax_amount=None, tax_rate_expression=None)]))
        self.assertEqual(result["review_reasons"], ["OFFICIAL_VERIFICATION_PENDING"])
        self.assertEqual(result["selected_item_record"], "T")
        self.assertEqual(result["completeness"], 0)

    def test_te_present_amount_discrepancies_remain_review_issues(self):
        result = self.evaluate(source_record("te", "T", total_amount=Decimal("114"),
            standard_items=[item(amount_excluding_tax=Decimal("90"))]))
        self.assertIn("HEADER_AMOUNT_PARITY", result["review_reasons"])
        self.assertIn("SELECTED_ITEMS_SUM_DIFFERENCE:amount_excluding_tax", result["review_reasons"])

    def test_official_snapshot_is_not_live_status(self):
        result = self.evaluate(source_record())
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertEqual(result["verify_basis"], "OFFICIAL_SOURCE")
        self.assertIsNone(result["official_invoice_status"])

    def test_incomplete_official_source_does_not_trigger_reverification(self):
        record = source_record("excel", "E", tax_amount=None, currency_code=None)
        record["source_reference"]["source_quality_issues"] = ["HEADER_AMOUNT_INCOMPLETE"]
        result = self.evaluate(record)
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertEqual(result["verify_basis"], "OFFICIAL_SOURCE")
        self.assertEqual(result["completeness"], 0)
        self.assertTrue(result["review_reasons"])

    def test_official_overlap_unknown_currency_does_not_trigger_lookup(self):
        result = self.evaluate(source_record(currency_code=None), source_record("excel", "E", currency_code=None))
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertTrue(all(record["status"] == "VERIFIED" for record in result["verification_results"]))
        self.assertEqual(result["currency_code"], "CNY")

    def test_lookup_amount_basis_follows_check_document(self):
        basis = FPLX_RULES["amount_basis"]
        self.assertEqual({code for code, kind in basis.items() if kind == "total"},
            {"81", "82", "51", "61", "83", "15", "84", "88"})
        self.assertEqual({code for code, kind in basis.items() if kind == "amount"}, {"01", "02", "03", "08", "85", "87"})
        # 需校验码的票类不传金额，按校验码查验
        self.assertEqual(FPLX_RULES["jym"], {"04", "10", "11", "14", "86"})
        for code in FPLX_RULES["jym"]:
            self.assertNotIn(code, basis)
        self.assertEqual(FPLX_RULES["digital"], ["51", "61", "81", "82", "83", "84"])
        self.assertFalse(set(FPLX_RULES["digital"]) & FPLX_RULES["fpdm"])
        self.assertEqual(set(FPLX_RULES["digital"]) | FPLX_RULES["fpdm"], {code for code, _ in SCHEMA["fplxs"]})

    def test_te_without_official_evidence_is_pending(self):
        result = self.evaluate(source_record("te", "T"))
        self.assertEqual(result["verify_status"], "PENDING")
        self.assertEqual(result["verify_basis"], "NO_OFFICIAL_EVIDENCE")
        self.assertIn("OFFICIAL_VERIFICATION_PENDING", result["review_reasons"])

    def test_unknown_currency_or_missing_identity_not_verified(self):
        # 票级由官方来源（Excel/乐企）存在决定；T&E来源缺项只留在逐来源结果里为 PENDING
        for changes in ({"currency_code": None}, {"seller_tax_id": None}, {"invoice_date": None}):
            result = self.evaluate(source_record("excel", "E"), source_record("te", "T", **changes))
            self.assertEqual(result["verify_status"], "VERIFIED")
            self.assertEqual(result["verification_results"][1]["status"], "PENDING")
            official = self.evaluate(source_record(), source_record("te", "T", **changes))
            self.assertEqual(official["verify_status"], "VERIFIED")

    def test_amount_and_type_conflicts_surface_as_conflict(self):
        for changes in ({"total_amount": Decimal("114")}, {"invoice_query_type_code": "82"}):
            result = self.evaluate(source_record("excel", "E"), source_record("te", "T", **changes))
            self.assertEqual(result["verify_status"], "CONFLICT")
            official = self.evaluate(source_record(), source_record("te", "T", **changes))
            self.assertEqual(official["verify_status"], "VERIFIED")
            te = next(entry for entry in official["verification_results"] if entry["source_system_code"] == "te")
            self.assertEqual(te["status"], "CONFLICT" if "total_amount" in changes else "VERIFIED")
            name = next(iter(changes))
            self.assertIn("OFFICIAL_CORRECTION:" + name, official["review_reasons"])
            self.assertEqual(official[name], source_record()[name])

    def test_source_conflict_not_erased(self):
        source = source_record("excel", "E")
        source["source_reference"]["source_quality_issues"] = ["SOURCE_BUSINESS_KEY_CONFLICT"]
        result = self.evaluate(source_record(), source)
        self.assertEqual(result["verify_status"], "VERIFIED")
        excel = result["verification_results"][1]
        self.assertEqual((excel["status"], excel["conflict_reasons"]), ("CONFLICT", ["SOURCE_IDENTITY_ISSUE"]))
        self.assertIn("OFFICIAL_CORRECTION:source_identity_issue", result["review_reasons"])
        self.assertEqual(result["source_references"][1]["source_quality_issues"], ["SOURCE_BUSINESS_KEY_CONFLICT"])
        alone = self.evaluate(source)
        self.assertIn("SOURCE_IDENTITY_CONFLICT", alone["review_reasons"])

    def test_missing_fields_record_which_side(self):
        result = self.evaluate(source_record(), source_record("te", "T", seller_tax_id=None))
        te_result = next(item for item in result["verification_results"] if item["source_system_code"] == "te")
        self.assertEqual(te_result["missing_source_fields"], ["seller_tax_id"])
        self.assertEqual(te_result["missing_evidence_fields"], [])
        result = self.evaluate(source_record(invoice_date=None), source_record("te", "T"))
        te_result = next(item for item in result["verification_results"] if item["source_system_code"] == "te")
        self.assertEqual(te_result["missing_evidence_fields"], ["invoice_date"])
        self.assertEqual(te_result["missing_source_fields"], [])

    def test_conflict_reasons_name_the_cause(self):
        result = self.evaluate(source_record(), source_record("te", "T", total_amount=Decimal("114")))
        te_result = next(item for item in result["verification_results"] if item["source_system_code"] == "te")
        self.assertEqual(te_result["conflict_reasons"], ["FIELD_DIFFERENCE"])
        result = self.evaluate(source_record(), source_record("te", "T", buyer_tax_id="OTHER"))
        te_result = next(item for item in result["verification_results"] if item["source_system_code"] == "te")
        self.assertEqual((te_result["status"], te_result["conflict_reasons"]), ("CONFLICT", ["FIELD_DIFFERENCE"]))
        result = self.evaluate(source_record("excel", "E"), source_record("te", "T", buyer_tax_id="OTHER"))
        for entry in result["verification_results"]:
            self.assertIn("IDENTITY_CONFLICT", entry["conflict_reasons"])
            self.assertEqual(entry["status"], "CONFLICT")
        result = self.evaluate(source_record("excel", "E"), source_record("te", "T", invoice_query_type_code="82"))
        te_result = next(item for item in result["verification_results"] if item["source_system_code"] == "te")
        self.assertIn("QUERY_TYPE_VARIANTS", te_result["conflict_reasons"])
        verified = self.evaluate(source_record(), source_record("te", "T"))
        self.assertTrue(all(entry["conflict_reasons"] == [] for entry in verified["verification_results"]))

    def test_pure_verification_wait_routes_auto_pending(self):
        result = self.evaluate(source_record("te", "T", standard_items=[item()]))
        self.assertEqual(result["review_reasons"], ["OFFICIAL_VERIFICATION_PENDING"])
        self.assertEqual(result["review_status"], "AUTO_PENDING")

    def test_missing_header_amount_routes_pending_input(self):
        result = self.evaluate(source_record(tax_amount=None, standard_items=[item()]))
        self.assertIn("HEADER_FIELD_MISSING:tax_amount", result["review_reasons"])
        self.assertEqual(result["review_status"], "PENDING_INPUT")

    def test_item_issue_reasons_are_specific(self):
        missing = self.evaluate(source_record(standard_items=[item(tax_rate_expression=None)]))
        self.assertIn("SELECTED_ITEMS_INCOMPLETE_OR_INCONSISTENT", missing["review_reasons"])
        self.assertIn("SELECTED_ITEMS_FIELD_MISSING", missing["review_reasons"])
        self.assertEqual(missing["review_status"], "PENDING_INPUT")
        differs = self.evaluate(source_record(standard_items=[item(amount_excluding_tax=Decimal("50"))]))
        self.assertIn("SELECTED_ITEMS_SUM_DIFFERENCE:amount_excluding_tax", differs["review_reasons"])
        self.assertEqual(differs["review_status"], "MAPPING_PENDING")
        record = source_record(standard_items=[item()])
        record["source_reference"]["source_quality_issues"] = ["LINE_HEADER_TOTAL_DIFFERENCE"]
        quality = self.evaluate(record)
        self.assertIn("SELECTED_ITEMS_SOURCE_QUALITY_DIFFERENCE", quality["review_reasons"])
        clean = self.evaluate(source_record(standard_items=[item()]))
        self.assertTrue(all(not reason.startswith("SELECTED_ITEMS") for reason in clean["review_reasons"]))

    def test_type_category_conflict_distinct_from_identity(self):
        record = source_record("te", "T")
        record["source_reference"]["source_quality_issues"] = ["TYPE_CATEGORY_CONFLICT"]
        result = self.evaluate(record)
        self.assertIn("SOURCE_TYPE_CATEGORY_CONFLICT", result["review_reasons"])
        self.assertNotIn("SOURCE_IDENTITY_CONFLICT", result["review_reasons"])
        self.assertEqual(result["identity_status"], "CONFLICT")  # 仍阻断补全，只是原因单独暴露
        keyed = source_record("te", "T")
        keyed["source_reference"]["source_quality_issues"] = ["SOURCE_BUSINESS_KEY_CONFLICT", "TYPE_CATEGORY_CONFLICT"]
        both = self.evaluate(keyed)
        self.assertIn("SOURCE_IDENTITY_CONFLICT", both["review_reasons"])
        self.assertIn("SOURCE_TYPE_CATEGORY_CONFLICT", both["review_reasons"])

    def test_excel_type_name_mapping_is_whitelisted(self):
        reference_names = dict(SCHEMA["fplxs"])
        mapping = NAMESPACE["excel_type_mapping"](reference_names, FPLX_RULES["excel_aliases"])
        self.assertTrue(set(mapping.values()) <= set(reference_names))
        # 官方名称来自参照表，代码里只登记表里没有的写法
        self.assertFalse(set(FPLX_RULES["excel_aliases"]) & set(reference_names.values()))
        observed = ["数电发票（普通发票）", "增值税电子普通发票", "数电票（普通发票）", "数电发票（增值税专用发票）",
            "道路通行费电子普通发票", "数电发票（铁路电子客票）", "数电发票（通行费发票）", "数电票（增值税专用发票）",
            "数电发票（航空运输电子客票行程单）", "增值税专用发票", "增值税普通发票", "增值税普通发票（卷式）",
            "数电纸质发票（增值税专用发票）", "数电票（铁路电子客票）", "数电纸质发票（普通发票）",
            "数电票（航空运输电子客票行程单）", "增值税电子专用发票", "数电发票（二手车销售统一发票）",
            "机动车销售统一发票"]
        self.assertEqual(len(observed), 19)
        # 现有 Excel 19 个票种名称中只有“道路通行费电子普通发票”无证据、不映射，不得猜码
        self.assertEqual([name for name in observed if name not in mapping], ["道路通行费电子普通发票"])
        self.assertEqual(mapping["数电发票（通行费发票）"], "82")
        self.assertEqual(mapping["增值税电子普通发票"], "10")
        self.assertEqual(mapping["数电票（普通发票）"], mapping["数电发票（普通发票）"])
        with self.assertRaises(ValueError):
            NAMESPACE["excel_type_mapping"](reference_names, {"增值税专用发票": "04"})

    def test_rule_codes_must_exist_in_reference_table(self):
        reference_names = dict(SCHEMA["fplxs"])
        self.assertEqual(NAMESPACE["unknown_rule_codes"](FPLX_RULES, reference_names), [])
        trimmed = {code: name for code, name in reference_names.items() if code != "84"}
        self.assertEqual(NAMESPACE["unknown_rule_codes"](FPLX_RULES, trimmed), ["84"])

    def test_non_vat_not_implicitly_verified(self):
        result = self.evaluate(source_record("te", "T", invoice_key=None, known_non_vat=True))
        self.assertEqual(result["verify_status"], "NOT_CHECKED")

    def test_non_vat_does_not_require_company_mapping(self):
        record = source_record("te", "T", invoice_key=None, known_non_vat=True, buyer_tax_id=None,
            mapped_company_code=None, company_mapping_count=None)
        result = self.evaluate(record)
        self.assertEqual(result["company_mapping_status"], "UNMAPPED")
        self.assertIsNone(result["company_code"])
        self.assertNotIn("COMPANY_MAPPING_REQUIRED", result["review_reasons"])
        self.assertEqual(result["review_status"], "NOT_REQUIRED")
        vat = self.evaluate(source_record("te", "T", mapped_company_code=None, company_mapping_count=None))
        self.assertIn("COMPANY_MAPPING_REQUIRED", vat["review_reasons"])

    def test_non_vat_type_category_conflict_still_reported(self):
        record = source_record("te", "T", invoice_key=None, known_non_vat=True, buyer_tax_id=None,
            mapped_company_code=None, company_mapping_count=None)
        record["source_reference"]["source_quality_issues"] = ["TYPE_CATEGORY_CONFLICT"]
        result = self.evaluate(record)
        self.assertIn("SOURCE_TYPE_CATEGORY_CONFLICT", result["review_reasons"])
        self.assertEqual(result["review_status"], "MAPPING_PENDING")

    def test_targeted_check_evidence_verifies_te(self):
        record = source_record("te", "T", check_evidence=check_evidence())
        result = self.evaluate(record)
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertEqual(result["verify_basis"], "TARGETED_CHECK_RESULT")
        self.assertEqual(result["verify_evidence_source"], "leqi_check")
        self.assertEqual(result["verify_evidence_record_id"], "CHK:26990000000000000001")
        self.assertEqual(result["verify_evidence_loaded_at"], datetime(2026, 1, 3))

    def test_targeted_check_amount_difference_is_corrected(self):
        record = source_record("te", "T", check_evidence=check_evidence(total_amount=Decimal("114")))
        result = self.evaluate(record)
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertEqual(result["total_amount"], Decimal("114"))
        self.assertEqual(result["verification_results"][0]["status"], "CONFLICT")
        self.assertIn("total_amount", result["verification_results"][0]["difference_fields"])
        self.assertIn("HEADER_AMOUNT_PARITY", result["review_reasons"])

    def test_check_evidence_without_record_id_ignored(self):
        record = source_record("te", "T", check_evidence=check_evidence(source_record_id=None))
        result = self.evaluate(record)
        self.assertEqual(result["verify_status"], "PENDING")
        self.assertEqual(result["verify_basis"], "NO_OFFICIAL_EVIDENCE")

    def test_check_evidence_changes_verify_input_hash(self):
        plain = self.evaluate(source_record("te", "T"))
        checked = self.evaluate(source_record("te", "T", check_evidence=check_evidence()))
        self.assertNotEqual(plain["verify_input_hash"], checked["verify_input_hash"])

    def test_leqi_evidence_assumed_cny_per_interface_contract(self):
        # 乐企池内证据 currency_code 恒空；接口文档「单位：元」视为CNY，TE=CNY 应可验真
        result = self.evaluate(source_record(currency_code=None), source_record("te", "T", currency_code="CNY"))
        self.assertEqual(result["verify_status"], "VERIFIED")
        result = self.evaluate(source_record(currency_code=None), source_record("te", "T", currency_code="USD"))
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertEqual(result["verification_results"][1]["status"], "CONFLICT")
        self.assertIn("currency_code", result["verification_results"][1]["difference_fields"])
        self.assertIn("OFFICIAL_CORRECTION:currency_code", result["review_reasons"])
        result = self.evaluate(source_record(currency_code=None), source_record("te", "T", currency_code=None))
        self.assertEqual(result["verify_status"], "VERIFIED")

    def test_excel_evidence_keeps_own_currency_gate(self):
        result = self.evaluate(source_record("excel", "E", currency_code=None), source_record("te", "T", currency_code="CNY"))
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertEqual(result["verification_results"][1]["status"], "PENDING")

    def test_cross_source_overlap_not_duplicate(self):
        result = self.evaluate(source_record(), source_record("excel", "E"))
        self.assertEqual(result["duplicate_status"], "NOT_CHECKED")

    def test_duplicate_scope_and_cross_report_risk(self):
        first, second = source_record("te", "T1"), source_record("te", "T2")
        second["source_reference"]["report_number"] = "R2"
        result = self.evaluate(source_record(), first, second)
        self.assertEqual(result["duplicate_status"], "POTENTIAL_DUPLICATE")
        self.assertEqual(result["duplicate_report_numbers"], ["R1", "R2"])
        self.assertEqual(self.evaluate(source_record(), first)["duplicate_status"], "NO_DUPLICATE_IN_SCOPE")

    def test_repeated_same_report_reference_not_dropped(self):
        result = self.evaluate(source_record(), source_record("te", "T1"), source_record("te", "T2"))
        self.assertEqual(result["duplicate_status"], "POTENTIAL_DUPLICATE")
        self.assertEqual(len(result["source_references"]), 3)

    def test_report_version_snapshots_count_as_one_business_use(self):
        versions = [source_record("te", f"T{index}") for index in range(1, 4)]
        for index, record in enumerate(versions, 1):
            record["source_reference"]["report_header_id"] = f"H{index}"
        result = self.evaluate(source_record(), *versions)
        self.assertEqual(result["duplicate_status"], "NO_DUPLICATE_IN_SCOPE")
        self.assertEqual(result["duplicate_report_numbers"], ["R1"])
        self.assertEqual(len(result["source_references"]), 4)
        self.assertNotIn("REPEATED_BUSINESS_REFERENCE", result["review_reasons"])

    def test_repeat_inside_one_report_version_still_flagged(self):
        records = [source_record("te", "T1"), source_record("te", "T2"), source_record("te", "T3")]
        records[0]["source_reference"]["report_header_id"] = "H1"
        records[1]["source_reference"]["report_header_id"] = "H2"
        records[2]["source_reference"]["report_header_id"] = "H2"
        self.assertEqual(self.evaluate(*records)["duplicate_status"], "POTENTIAL_DUPLICATE")

    def test_version_snapshot_does_not_hide_cross_report_use(self):
        records = [source_record("te", f"T{index}") for index in range(1, 4)]
        records[0]["source_reference"]["report_header_id"] = "H1"
        records[1]["source_reference"]["report_header_id"] = "H2"
        records[2]["source_reference"].update(report_number="R2", report_header_id="H3")
        result = self.evaluate(*records)
        self.assertEqual(result["duplicate_status"], "POTENTIAL_DUPLICATE")
        self.assertEqual(result["duplicate_report_numbers"], ["R1", "R2"])

    def test_remarks_priority_excel_then_leqi_then_te(self):
        leqi = source_record(remarks="official note")
        excel = source_record("excel", "E", remarks="excel note")
        te = source_record("te", "T", remarks="te note")
        result = self.evaluate(leqi, excel, te)
        self.assertEqual(result["remarks"], "excel note")
        self.assertNotIn("FIELD_VARIANTS:remarks", result["review_reasons"])
        self.assertNotIn("OFFICIAL_CORRECTION:remarks", result["review_reasons"])
        source = next(item for item in result["field_sources"] if item["field_name"] == "remarks")
        self.assertEqual((source["source_system_code"], source["source_record_id"]), ("excel", "E"))
        without_excel = self.evaluate(source_record(remarks="official note"), te)
        self.assertEqual(without_excel["remarks"], "official note")
        te_only = self.evaluate(source_record(remarks=None), source_record("te", "T", remarks="te note"))
        self.assertEqual(te_only["remarks"], "te note")

    def test_remarks_priority_keeps_official_check_between_excel_and_te(self):
        check = check_evidence(remarks="check note")
        result = self.evaluate(source_record("te", "T", remarks="te note", check_evidence=check))
        self.assertEqual(result["remarks"], "check note")
        result = self.evaluate(source_record("excel", "E", remarks="excel note", check_evidence=check),
            source_record("te", "T", remarks="te note"))
        self.assertEqual(result["remarks"], "excel note")

    def test_excel_nan_remark_is_treated_as_empty(self):
        tree = ast.parse(MERGE_PATH.read_text(encoding="utf-8"))
        guards = [node for node in ast.walk(tree) if isinstance(node, ast.If)
            and ast.unparse(node.test) == "name == 'remarks'" and 'F.upper(column) != "NAN"' in ast.unparse(node).replace("'NAN'", '"NAN"')]
        self.assertEqual(len(guards), 1)

    def test_company_unmapped_or_ambiguous_never_guessed(self):
        for count in (None, 0, 2):
            result = self.evaluate(source_record(mapped_company_code=None, company_mapping_count=count))
            self.assertIsNone(result["company_code"])
        self.assertEqual(self.evaluate(source_record())["organization_reference_version"], 7)

    def test_legacy_tax_id_company_marked_by_org_code(self):
        legacy = self.evaluate(source_record(buyer_tax_id="310115695827441"))
        self.assertEqual(legacy["company_mapping_status"], "MAPPED_BY_ORG_CODE")
        self.assertEqual(self.evaluate(source_record())["company_mapping_status"], "MAPPED")
        self.assertTrue(NAMESPACE["LEGACY_TAX_ID"].match("44010056395772X"))
        self.assertFalse(NAMESPACE["LEGACY_TAX_ID"].match("913100006958274416"))

    def test_type_code_and_text_variants_do_not_drive_review_status(self):
        te = self.evaluate(source_record("te", "T", invoice_query_type_code=None, standard_items=[item()],
            check_outcome=None), source_record("excel", "E", invoice_query_type_code=None, seller_name="甲", standard_items=[item()]))
        self.assertIn("TYPE_MAPPING_REQUIRED", te["review_reasons"])
        self.assertNotEqual(te["review_status"], "MAPPING_PENDING")
        names = self.evaluate(source_record("excel", "E", seller_name="甲", standard_items=[item()]),
            source_record("te", "T", seller_name="乙", standard_items=[item()]))
        self.assertIn("FIELD_VARIANTS:seller_name", names["review_reasons"])
        self.assertNotEqual(names["review_status"], "MAPPING_PENDING")

    def test_masked_tax_ids_do_not_create_conflicts_or_corrections(self):
        excel = source_record("excel", "E", seller_tax_id="440122**********3401", standard_items=[item()])
        te = source_record("te", "T", seller_tax_id="440122********243401", standard_items=[item()])
        official = source_record("leqi", "L", seller_tax_id="********", standard_items=[item()])
        result = self.evaluate(official, excel, te)
        self.assertNotIn("IDENTITY_VARIANTS:seller_tax_id", result["review_reasons"])
        self.assertNotIn("OFFICIAL_CORRECTION:seller_tax_id", result["review_reasons"])
        self.assertNotEqual(result["identity_status"], "CONFLICT")
        different = self.evaluate(source_record("excel", "E", seller_tax_id="440122**********3401", standard_items=[item()]),
            source_record("te", "T", seller_tax_id="440199********243401", standard_items=[item()]))
        self.assertIn("IDENTITY_VARIANTS:seller_tax_id", different["review_reasons"])

    def test_te_type_category_conflict_does_not_block_official_invoice(self):
        te = source_record("te", "T", standard_items=[item()])
        te["source_reference"]["source_quality_issues"] = ["TYPE_CATEGORY_CONFLICT"]
        result = self.evaluate(source_record("excel", "E", standard_items=[item()]), te)
        self.assertEqual(result["identity_status"], "CANDIDATE")
        self.assertEqual(result["company_code"], "1000")
        self.assertNotIn("SOURCE_TYPE_CATEGORY_CONFLICT", result["review_reasons"])
        self.assertEqual(result["verify_status"], "VERIFIED")

    def test_official_source_with_partial_te_fields_stays_verified(self):
        excel = source_record("excel", "E", standard_items=[item()])
        te = source_record("te", "T", tax_amount=None, standard_items=[item()])
        result = self.evaluate(excel, te)
        self.assertEqual(result["verify_status"], "VERIFIED")
        self.assertNotIn("OFFICIAL_VERIFICATION_PENDING", result["review_reasons"])
        self.assertEqual(result["review_status"], "NOT_REQUIRED")

    def test_official_status_keeps_real_source(self):
        result = self.evaluate(source_record(), source_record("excel", "E", official_invoice_status="VOID", is_void=True))
        self.assertEqual(result["official_status_record_id"], "E")
        self.assertTrue(result["is_void"])

    def test_order_and_hash_are_deterministic(self):
        first, second = source_record(), source_record("excel", "E")
        self.assertEqual(self.evaluate(first, second), self.evaluate(second, first))
        changed = deepcopy(second)
        changed["total_amount"] = Decimal("114")
        self.assertNotEqual(self.evaluate(first, second)["verify_input_hash"], self.evaluate(first, changed)["verify_input_hash"])

    def test_element_duplicate_objects_keep_paths(self):
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "hwysfwtdysList", "data": [
            {"qyd": "A", "ddd": "B"}, {"qyd": "C", "ddd": "D"}, {"qyd": "C", "ddd": "D"}]}]))
        self.assertEqual(len(rows), 3)
        self.assertEqual([row[0] for row in rows], [0, 1, 2])
        self.assertEqual([row[3] for row in rows], ["/0", "/1", "/2"])
        self.assertTrue(all(len(row) == 17 for row in rows))

    def test_supplementary_elements_do_not_block_invoice_review(self):
        for element_type in ("invoice_labels", "additional_invoice_elements"):
            record = source_record(standard_items=[item()], standard_elements=[dict(
                element_type=element_type, unmapped_attribute_count=2)])
            result = self.evaluate(record)
            self.assertEqual(result["review_status"], "NOT_REQUIRED")
            self.assertEqual(record["standard_elements"][0]["unmapped_attribute_count"], 2)

    def test_supplementary_mapping_counts_and_rows_are_preserved(self):
        rows = NAMESPACE["flatten_elements"](json.dumps([
            {"type": "fpbqMap", "data": {"sfzsgmfyhzhbq": "Y", "sfzsxsfyhzhbq": "N"}},
            {"type": "fjysxx", "data": {"fjysList": [{"unknown_key": "value"}]}},
            {"type": "lkysfwtdysList", "data": []},
        ]))
        self.assertEqual(len(rows), 3)
        self.assertEqual([row[2] for row in rows], [0, 1, 2])
        self.assertEqual([row[3] for row in rows], ["", "/fjysList/0", ""])
        self.assertEqual([row[-1] for row in rows], [0, 0, 0])
        self.assertEqual([row[-2] for row in rows], [{"sfzsgmfyhzhbq": "Y", "sfzsxsfyhzhbq": "N"},
            {"unknown_key": "value"}, {}])

    def test_documented_element_fields_are_carried_without_debt(self):
        flatten = NAMESPACE["flatten_elements"]
        fields = list(NAMESPACE["ATTRIBUTE_MAPPING"].values())
        rail = {"fphm": "1", "ywlxmc": "x", "cfz": "A", "cccc": "G1", "zfje": 9.5, "ytje": None}
        rows = flatten(json.dumps([{"type": "tdys", "data": rail}]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][-1], 0)
        self.assertEqual(rows[0][-2], {key: None if value is None else str(value) for key, value in rail.items()})
        toll = [{"cphm": "P", "cllxDm": "1", "je": "1.00", "xh": 1}]
        rows = flatten(json.dumps([{"type": "txftdysList", "data": toll}]))
        self.assertEqual(rows[0][4 + fields.index("vehicle_plate_number")], "P")
        self.assertEqual(rows[0][-2], {"cllxDm": "1", "je": "1.00", "xh": "1"})
        self.assertEqual(rows[0][-1], 0)

    def test_every_documented_element_type_is_registered(self):
        self.assertTrue(set(NAMESPACE["CHECK_ELEMENT_PATHS"]) <= set(NAMESPACE["ELEMENT_TYPE_MAPPING"]))
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "ylfwmztdys", "data": {"mzh": "1"}}]))
        self.assertEqual(rows[0][1], "medical_outpatient")
        self.assertEqual(rows[0][-1], 0)

    def test_unregistered_element_type_keeps_values_but_stays_flagged(self):
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "unregistered", "data": {"abc": "1"}}]))
        self.assertEqual(rows[0][1], "unmapped_element")
        self.assertEqual(rows[0][-2], {"abc": "1"})
        self.assertGreater(rows[0][-1], 0)

    def test_group_with_only_other_attributes_counts_as_content(self):
        result = self.evaluate(
            source_record(standard_items=[item()], standard_elements=[dict(
                element_type="road_toll", unmapped_attribute_count=0)]),
            source_record("excel", "E", standard_elements=[dict(
                element_type="railway_transport", other_attributes={"cccc": "G1"}, unmapped_attribute_count=0)]))
        self.assertEqual(result["selected_element_record"], "E")
        self.assertNotIn("ELEMENT_MAPPING_REQUIRED", result["review_reasons"])

    def test_known_empty_elements_have_no_mapping_debt(self):
        for source_type in ("fpbqMap", "lkysfwtdysList", "cpyfpmxbList", "tdys"):
            for data in ({}, []):
                rows = NAMESPACE["flatten_elements"](json.dumps([{"type": source_type, "data": data}]))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0][-1], 0)

    def test_unknown_business_elements_still_require_mapping(self):
        result = self.evaluate(source_record(standard_items=[item()], standard_elements=[dict(
            element_type="road_toll", unmapped_attribute_count=1)]))
        self.assertIn("ELEMENT_MAPPING_REQUIRED", result["review_reasons"])

    def test_unselected_element_mapping_debt_does_not_block_invoice(self):
        primary = source_record(standard_items=[item()], standard_elements=[dict(
            element_type="road_toll", vehicle_plate_number="plate", unmapped_attribute_count=0)])
        alternative = source_record("excel", "E", standard_elements=[dict(
            element_type="road_toll", unmapped_attribute_count=1)])
        result = self.evaluate(primary, alternative)
        self.assertEqual(result["selected_element_record"], "L")
        self.assertNotIn("ELEMENT_MAPPING_REQUIRED", result["review_reasons"])

    def test_populated_business_elements_beat_empty_or_label_only_group(self):
        for primary_elements in ([dict(element_type="road_toll", unmapped_attribute_count=0)],
                [dict(element_type="invoice_labels", unmapped_attribute_count=2)]):
            result = self.evaluate(source_record(standard_items=[item()], standard_elements=primary_elements),
                source_record("excel", "E", standard_elements=[dict(element_type="road_toll",
                    vehicle_plate_number="plate", unmapped_attribute_count=3)]))
            self.assertEqual(result["selected_element_record"], "E")
            self.assertIn("ELEMENT_MAPPING_REQUIRED", result["review_reasons"])

    def test_element_mapping_debt_does_not_drive_review_status(self):
        unknown = [dict(element_type="road_toll", unmapped_attribute_count=1)]
        only = self.evaluate(source_record("excel", "E", standard_items=[item()], standard_elements=unknown))
        self.assertEqual(only["review_reasons"], ["ELEMENT_MAPPING_REQUIRED"])
        self.assertEqual(only["review_status"], "NOT_REQUIRED")
        waiting = self.evaluate(source_record("te", "T", standard_items=[item()], standard_elements=unknown))
        self.assertIn("ELEMENT_MAPPING_REQUIRED", waiting["review_reasons"])
        self.assertEqual(waiting["review_status"], "AUTO_PENDING")
        conflict = self.evaluate(source_record("excel", "E", standard_items=[item()], standard_elements=unknown),
            source_record("te", "T", seller_tax_id="OTHER", standard_items=[item()]))
        self.assertEqual(conflict["review_status"], "MAPPING_PENDING")
        missing = self.evaluate(source_record(tax_amount=None, standard_items=[item()], standard_elements=unknown))
        self.assertEqual(missing["review_status"], "PENDING_INPUT")

    def test_official_check_corrects_excel_and_te_differences(self):
        evidence = check_evidence()
        excel = source_record("excel", "E", total_amount=Decimal("114"), invoice_date=date(2026, 1, 2))
        te = source_record("te", "T", check_evidence=evidence)
        excel["check_evidence"] = evidence
        result = self.evaluate(excel, te)
        self.assertEqual(result["total_amount"], Decimal("113"))
        self.assertEqual(result["invoice_date"], date(2026, 1, 1))
        self.assertIn("OFFICIAL_CORRECTION:total_amount", result["review_reasons"])
        self.assertIn("OFFICIAL_CORRECTION:invoice_date", result["review_reasons"])
        self.assertNotIn("IDENTITY_VARIANTS:invoice_date", result["review_reasons"])
        self.assertEqual(result["identity_status"], "CANDIDATE")
        sources = {item["field_name"]: item for item in result["field_sources"]}
        self.assertEqual(sources["total_amount"]["source_system_code"], "leqi_check")
        statuses = {item["source_system_code"]: item["status"] for item in result["verification_results"]}
        self.assertEqual(statuses, {"excel": "CONFLICT", "te": "VERIFIED"})
        self.assertEqual(result["verify_basis"], "TARGETED_CHECK_RESULT")
        self.assertNotEqual(result["review_status"], "MAPPING_PENDING")

    def test_official_check_fills_missing_source_fields_without_blocking_verification(self):
        excel = source_record("excel", "E", tax_amount=None, currency_code=None, standard_items=[item()],
            check_evidence=check_evidence())
        result = self.evaluate(excel)
        self.assertEqual(result["tax_amount"], Decimal("13"))
        self.assertEqual(result["currency_code"], "CNY")
        self.assertEqual(result["verification_results"][0]["status"], "VERIFIED")
        self.assertEqual(result["verification_results"][0]["basis"], "TARGETED_CHECK_RESULT")
        self.assertFalse(any(reason.startswith("OFFICIAL_CORRECTION:") for reason in result["review_reasons"]))
        self.assertNotIn("HEADER_FIELD_MISSING:tax_amount", result["review_reasons"])

    def test_official_check_corrects_source_key_conflict_but_not_leqi(self):
        evidence = check_evidence(total_amount=Decimal("999"))
        result = self.evaluate(source_record(check_evidence=evidence), source_record("te", "T", check_evidence=evidence))
        self.assertEqual(result["total_amount"], Decimal("113"))
        self.assertFalse(any(reason.startswith("OFFICIAL_CORRECTION:") for reason in result["review_reasons"]))
        keyed = source_record("excel", "E", total_amount=Decimal("114"), check_evidence=check_evidence())
        keyed["source_reference"]["source_quality_issues"] = ["SOURCE_BUSINESS_KEY_CONFLICT"]
        corrected = self.evaluate(keyed)
        self.assertEqual(corrected["total_amount"], Decimal("113"))
        self.assertEqual(corrected["identity_status"], "CANDIDATE")
        self.assertIn("OFFICIAL_CORRECTION:source_identity_issue", corrected["review_reasons"])
        self.assertNotIn("SOURCE_IDENTITY_CONFLICT", corrected["review_reasons"])

    def test_official_check_items_and_elements_fill_te_paper_and_replace_excel(self):
        official_items = [item(item_name="official")]
        elements = [dict(element_type="road_toll", vehicle_plate_number="plate", unmapped_attribute_count=0)]
        evidence = check_evidence(standard_items=official_items, standard_elements=elements,
            mapped_company_code="1000", company_mapping_count=1)
        paper = self.evaluate(source_record("te", "T", buyer_tax_id="WRONG", mapped_company_code=None,
            company_mapping_count=None, check_evidence=evidence))
        self.assertEqual((paper["selected_item_source"], paper["selected_item_record"]),
            ("leqi_check", "CHK:26990000000000000001"))
        self.assertEqual(paper["selected_element_source"], "leqi_check")
        self.assertEqual(paper["item_selection_reason"], "OFFICIAL_SOURCE")
        self.assertEqual(paper["company_code"], "1000")
        self.assertEqual(paper["completeness"], 1)
        self.assertNotIn("OFFICIAL_CORRECTION:items", paper["review_reasons"])
        excel = self.evaluate(source_record("excel", "E", standard_items=[item(amount_excluding_tax=Decimal("90"))],
            check_evidence=evidence))
        self.assertEqual(excel["selected_item_source"], "leqi_check")
        self.assertIn("OFFICIAL_CORRECTION:items", excel["review_reasons"])
        self.assertEqual(excel["review_status"], "NOT_REQUIRED")
        empty = self.evaluate(source_record("excel", "E", standard_items=[item()], check_evidence=check_evidence()))
        self.assertEqual(empty["selected_item_source"], "excel")

    def test_text_variants_normalized_and_type_name_naming_not_variant(self):
        result = self.evaluate(source_record("excel", "E", seller_name="Supplier（China）", invoice_type_name="A"),
            source_record("te", "T", seller_name="Supplier (China) ", invoice_type_name="B"))
        self.assertNotIn("FIELD_VARIANTS:seller_name", result["review_reasons"])
        self.assertNotIn("FIELD_VARIANTS:invoice_type_name", result["review_reasons"])
        differs = self.evaluate(source_record("excel", "E", seller_name="A"), source_record("te", "T", seller_name="B"))
        self.assertIn("FIELD_VARIANTS:seller_name", differs["review_reasons"])

    def test_fingerprint_duplicate_covers_keyless_te(self):
        record = source_record("te", "T", invoice_key=None, duplicate_fingerprint="fp", fingerprint_count=2,
            fingerprint_reports=["R1", "R9"])
        result = self.evaluate(record)
        self.assertEqual(result["duplicate_status"], "POTENTIAL_DUPLICATE")
        self.assertEqual(result["duplicate_report_numbers"], ["R1", "R9"])
        single = self.evaluate(source_record("te", "T", invoice_key=None, duplicate_fingerprint="fp", fingerprint_count=1,
            fingerprint_reports=["R1"]))
        self.assertEqual(single["duplicate_status"], "NO_DUPLICATE_IN_SCOPE")
        missing = self.evaluate(source_record("te", "T", invoice_key=None))
        self.assertEqual(missing["duplicate_status"], "INSUFFICIENT_INPUT")

    def test_airline_lookup_also_tries_amount_plus_tax(self):
        airline = dict(invoice_code=None, invoice_number="26990000000000000001", buyers=["B"], types=["61"],
            dates=[date(2026, 1, 1)], totals=[Decimal("740")], amounts=[Decimal("728.90")], taxes=[Decimal("61.10")])
        attempts = NAMESPACE["lookup_attempts"](airline, FPLX_RULES)
        self.assertEqual([attempt[3] for attempt in attempts], [Decimal("790"), Decimal("740")])
        same = dict(airline, totals=[Decimal("790")])
        self.assertEqual(len(NAMESPACE["lookup_attempts"](same, FPLX_RULES)), 1)
        ordinary = dict(airline, types=["82"])
        self.assertEqual([attempt[3] for attempt in NAMESPACE["lookup_attempts"](ordinary, FPLX_RULES)], [Decimal("740")])
        self.assertEqual(NAMESPACE["unknown_rule_codes"](FPLX_RULES, {code: "name" for code in FPLX_RULES["amount_basis"]}
            | {code: "name" for code in FPLX_RULES["jym"] | FPLX_RULES["fpdm"] | set(FPLX_RULES["digital"])}), [])

    def test_lookup_tries_both_excel_date_readings(self):
        assignment = next(statement for statement in ast.walk(MERGE_TREE)
            if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == "group_stats" for target in statement.targets))
        text = ast.unparse(assignment)
        self.assertIn("F.array_union(F.collect_set('invoice_date'), F.collect_set('invoice_date_alt'))", text)

    def test_excel_invoice_date_uses_issue_datetime_date(self):
        tree = ast.parse(MERGE_PATH.read_text(encoding="utf-8"))
        guards = [node for node in ast.walk(tree) if isinstance(node, ast.If)
            and ast.unparse(node.test) == "name == 'invoice_date'"]
        self.assertEqual(len(guards), 1)
        text = ast.unparse(guards[0])
        self.assertIn("source == 'excel'", text)
        self.assertIn("invoice_datetime", text)
        self.assertIn("28800", text)
        self.assertIn("86400", text)
        self.assertIn("F.coalesce(", text)
        self.assertNotIn("F.to_date(F.to_timestamp", text)

    def test_lookup_attempts_cover_source_value_combinations(self):
        candidate = dict(invoice_code=None, invoice_number="26990000000000000001", buyers=["B1", "B2"],
            types=["81", "04", "82"], dates=[date(2026, 1, 1), date(2026, 1, 2)],
            totals=[Decimal("113"), Decimal("114")], amounts=[Decimal("100")])
        attempts = NAMESPACE["lookup_attempts"](candidate, FPLX_RULES)
        self.assertEqual(len(attempts), 2 * 2 * 2 * 2)  # 购方×(81/82)×日期×合计；04需校验码不外调
        self.assertEqual(attempts[0], ("B1", date(2026, 1, 2), "81", Decimal("114"), None))
        traditional = dict(invoice_code=None, invoice_number="12345678", buyers=["B"], types=["01"],
            dates=[date(2026, 1, 1)], totals=[], amounts=[Decimal("100")])
        self.assertEqual(NAMESPACE["lookup_attempts"](traditional, FPLX_RULES), [])
        traditional["invoice_code"] = "1100000000"
        self.assertEqual(len(NAMESPACE["lookup_attempts"](traditional, FPLX_RULES)), 1)
        jym = dict(invoice_code="1100000000", invoice_number="12345678", buyers=["B"], types=["10"],
            dates=[date(2026, 1, 1)], totals=[Decimal("113")], amounts=[Decimal("100")], check_codes=["123456", "bad", None])
        self.assertEqual(NAMESPACE["lookup_attempts"](jym, FPLX_RULES), [("B", date(2026, 1, 1), "10", None, "123456")])
        self.assertEqual(NAMESPACE["lookup_attempts"](dict(jym, check_codes=[]), FPLX_RULES), [])
        self.assertEqual(NAMESPACE["lookup_attempts"](dict(jym, invoice_code=None), FPLX_RULES), [])
        unknown = dict(candidate, types=[], buyers=["B1"], dates=[date(2026, 1, 1)], totals=[Decimal("113")])
        self.assertEqual([attempt[2] for attempt in NAMESPACE["lookup_attempts"](unknown, FPLX_RULES)],
            ["51", "61", "81", "82", "83", "84"])
        self.assertEqual(NAMESPACE["lookup_attempts"](dict(unknown, invoice_number="12345678"), FPLX_RULES), [])

    def test_check_row_fields_normalize_both_invoice_families(self):
        digital = NAMESPACE["check_row_fields"](dict(xsfnsrsbh="S", gmfnsrsbh="B", kprq="2026-01-01 10:00:00",
            hjje="100.00", hjse="13.00", jshj="113.00", fpztbz="01"))
        self.assertEqual((digital["seller_nsrsbh"], digital["buyer_nsrsbh"]), ("S", "B"))
        self.assertEqual((digital["kprq"], digital["amount"], digital["total"]), (date(2026, 1, 1), Decimal("100.00"), Decimal("113.00")))
        traditional = NAMESPACE["check_row_fields"](dict(xsfsbh="S", gmfsbh="B", kprq="20260101", je="100.00", se="13.00"))
        self.assertEqual((traditional["seller_nsrsbh"], traditional["tax"], traditional["total"]), ("S", Decimal("13.00"), None))
        self.assertIsNone(NAMESPACE["check_row_fields"](dict(hjje="100.001"))["amount"])

    def test_official_identity_keeps_official_element_selection(self):
        result = self.evaluate(source_record(standard_items=[item()], standard_elements=[dict(
            element_type="road_toll", unmapped_attribute_count=1)]),
            source_record("excel", "E", seller_tax_id="OTHER", standard_elements=[dict(
                element_type="road_toll", vehicle_plate_number="plate", unmapped_attribute_count=0)]))
        self.assertEqual(result["selected_element_record"], "L")
        self.assertEqual(result["identity_status"], "CANDIDATE")
        self.assertIn("ELEMENT_MAPPING_REQUIRED", result["review_reasons"])
        self.assertIn("OFFICIAL_CORRECTION:seller_tax_id", result["review_reasons"])

    def test_official_check_negative_outcome_becomes_explicit_problem(self):
        for code, reason in ("02", "OFFICIAL_CHECK_NOT_FOUND"), ("03", "OFFICIAL_CHECK_MISMATCH"), ("04", "OFFICIAL_CHECK_NOT_OWN_INVOICE"):
            outcome = dict(returncode=code, checked_at=datetime(2026, 1, 3))
            result = self.evaluate(source_record("te", "T", standard_items=[item()], check_outcome=outcome))
            self.assertEqual(result["review_reasons"], [reason])
            self.assertEqual(result["review_status"], "MAPPING_PENDING")
            self.assertEqual(result["verify_status"], "PENDING")
        retry = self.evaluate(source_record("te", "T", standard_items=[item()], check_outcome=dict(returncode="01")))
        self.assertEqual(retry["review_status"], "AUTO_PENDING")
        official = self.evaluate(source_record(), source_record("te", "T", check_outcome=dict(returncode="02")))
        self.assertNotIn("OFFICIAL_CHECK_NOT_FOUND", official["review_reasons"])

    def test_te_traditional_type_with_digital_number_normalizes_to_digital_type(self):
        names = {"te_token", "te_type_map", "te_unknown_rule_codes", "te_digital_equivalent"}
        constants = {"TE_TYPE_ALIASES", "TE_DIGITAL_FPLX", "TE_ELECTRONIC_FPLX", "TE_DIGITAL_EQUIVALENT"}
        environment = dict(re=re, unicodedata=unicodedata)
        for node in MERGE_TREE_TE.body:
            is_function = isinstance(node, ast.FunctionDef) and node.name in names
            is_constant = isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in constants for target in node.targets)
            if is_function or is_constant:
                exec(compile(ast.Module(body=[node], type_ignores=[]), "te", "exec"), environment)
        reference_names = dict(SCHEMA["fplxs"])  # 运行时读 iih_ref_fplx，这里用建表脉本的同源种子
        equivalent = environment["TE_DIGITAL_EQUIVALENT"]
        convert = lambda code, number, invoice_code: environment["te_digital_equivalent"](
            code, number, invoice_code, equivalent)
        digital = "26990000000000000001"
        self.assertEqual(convert("10", digital, None), "82")
        self.assertEqual(convert("01", digital, " "), "81")
        self.assertEqual(convert("14", digital, None), "82")
        self.assertEqual(convert("10", "12345678", "1100000000"), "10")
        self.assertEqual(convert("10", digital, "1100000000"), "10")
        self.assertEqual(convert("82", digital, None), "82")
        self.assertEqual(convert("02", digital, None), "02")  # 无证据的票种不归一
        self.assertIsNone(convert(None, digital, None))
        type_map = environment["te_type_map"](reference_names)
        token = environment["te_token"]
        self.assertEqual(type_map[token("电子发票(普通发票)")], "82")  # 官方名称来自参照表
        self.assertEqual(type_map[token("电子发票普通发票")], "82")  # 代码里的OCR别名
        self.assertEqual(type_map[token("铁路电子客票")], "51")
        self.assertEqual(environment["te_unknown_rule_codes"](reference_names), [])
        self.assertEqual(environment["te_unknown_rule_codes"]({code: name for code, name in reference_names.items()
            if code != "84"}), ["84"])
        # T&E 与 WF-B 各自保留一份数电票种规则，防止两边漂移
        self.assertEqual(environment["TE_DIGITAL_FPLX"], set(FPLX_RULES["digital"]))
        self.assertTrue(set(environment["TE_DIGITAL_EQUIVALENT"].values()) <= set(FPLX_RULES["digital"]))

    def test_identity_conflict_still_limits_element_selection_to_primary(self):
        result = self.evaluate(source_record("excel", "E", standard_items=[item()], standard_elements=[dict(
            element_type="road_toll", unmapped_attribute_count=1)]),
            source_record("te", "T", seller_tax_id="OTHER", standard_elements=[dict(
                element_type="road_toll", vehicle_plate_number="plate", unmapped_attribute_count=0)]))
        self.assertEqual(result["selected_element_record"], "E")
        self.assertEqual(result["identity_status"], "CONFLICT")
        self.assertIn("IDENTITY_VARIANTS:seller_tax_id", result["review_reasons"])

    def test_element_parent_and_child_not_combined(self):
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "tdys", "data": {
            "qyd": "parent", "a/b~c": [{"ddd": "child"}]}}]))
        fields = list(NAMESPACE["ATTRIBUTE_MAPPING"].values())
        departure = 4 + fields.index("departure_location")
        arrival = 4 + fields.index("arrival_location")
        self.assertEqual(len(rows), 2)
        self.assertFalse(any(row[departure] and row[arrival] for row in rows))
        self.assertIn("/a~1b~0c/0", [row[3] for row in rows])

    def test_unknown_excel_attributes_preserved_as_pending(self):
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "unregistered", "data": {
            "attribute_name": "unregistered-name", "attribute_value": None}}]))
        self.assertGreater(rows[0][-1], 0)
        self.assertEqual(len(rows), 1)

    def test_excel_attribute_envelope_maps_without_metadata_noise(self):
        payload = [{"type": "货物运输服务", "data": json.dumps({
            "attribute_group": "货物运输服务", "attribute_name": "origin", "attribute_value": "A",
            "attribute_id": "attribute-1", "attribute_seq": 1, "batch_id": "batch-1",
            "created_at": "2026-01-01", "entity_code": "company-1", "source_file": "file.xlsx",
            "source_row_no": 2, "source_sheet": "sheet", "source_sheet_family": "freight"})}]
        rows = NAMESPACE["flatten_elements"](json.dumps(payload))
        fields = list(NAMESPACE["ATTRIBUTE_MAPPING"].values())
        self.assertEqual(rows[0][1], "freight_transport")
        self.assertEqual(rows[0][4 + fields.index("departure_location")], "A")
        self.assertEqual(rows[0][-1], 0)
        record = source_record("excel", "E", standard_items=[item()], standard_elements=[dict(
            zip(["element_position", "element_type", "source_group_position", "source_record_path", *fields,
                "other_attributes", "unmapped_attribute_count"], rows[0]))])
        self.assertNotIn("ELEMENT_MAPPING_REQUIRED", self.evaluate(record)["review_reasons"])

    def test_excel_attributes_keep_independent_source_positions(self):
        payload = [{"type": "旅客运输服务", "data": {
            "attribute_name": name, "attribute_value": value, "attribute_seq": 1}}
            for name, value in (("origin", "A"), ("origin", "B"), ("destination", "C"))]
        rows = NAMESPACE["flatten_elements"](json.dumps(payload))
        fields = list(NAMESPACE["ATTRIBUTE_MAPPING"].values())
        self.assertEqual(len(rows), 3)
        self.assertEqual([row[2] for row in rows], [0, 1, 2])
        self.assertEqual([row[4 + fields.index("departure_location")] for row in rows], ["A", "B", None])
        self.assertTrue(all(not (row[4 + fields.index("departure_location")]
            and row[4 + fields.index("arrival_location")]) for row in rows))

    def test_excel_business_fields_without_fixed_column_are_carried(self):
        payload = [{"type": "铁路电子客票", "data": {
            "attribute_name": "travel_date", "attribute_value": "2026-01-01"}}]
        rows = NAMESPACE["flatten_elements"](json.dumps(payload))
        fields = list(NAMESPACE["ATTRIBUTE_MAPPING"].values())
        self.assertEqual(rows[0][-1], 0)
        self.assertEqual(rows[0][-2], {"travel_date": "2026-01-01"})
        self.assertTrue(all(value is None for value in rows[0][4:4 + len(fields)]))
        payload[0]["data"] = {"attribute_name": "origin", "attribute_value": "A", "unknown_business_field": "B"}
        self.assertEqual(NAMESPACE["flatten_elements"](json.dumps(payload))[0][-1], 1)

    def test_excel_attribute_mapping_is_group_scoped_and_schema_bounded(self):
        mapping = NAMESPACE["EXCEL_ATTRIBUTE_MAPPING"]
        self.assertTrue(set(mapping.values()) <= set(NAMESPACE["ATTRIBUTE_MAPPING"].values()))
        for data in ({"attribute_name": "origin", "attribute_value": "A", "attribute_group": "other"},
                {"attribute_name": "origin"}, {"attribute_name": "origin", "attribute_value": []},
                {"attribute_name": ["origin"], "attribute_value": "A"}):
            rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "旅客运输服务", "data": data}]))
            self.assertGreater(rows[0][-1], 0)
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "建筑服务", "data": {
            "attribute_name": "origin", "attribute_value": "A"}}]))
        self.assertEqual(rows[0][-1], 0)
        self.assertEqual(rows[0][-2], {"origin": "A"})
        rows = NAMESPACE["flatten_elements"](json.dumps([{"type": "旅客运输服务", "data": {
            "attribute_name": "origin", "attribute_value": None}}]))
        self.assertEqual(rows[0][-1], 0)

    def test_invalid_and_unknown_elements_not_silently_complete(self):
        flatten = NAMESPACE["flatten_elements"]
        self.assertEqual(flatten(None), [])
        for value in ("broken", json.dumps([None]), json.dumps([{"type": "unregistered", "data": {}}]),
                json.dumps([{"type": "tdys", "data": "broken"}])):
            self.assertGreater(flatten(value)[0][-1], 0)

    def test_actual_item_projection_for_all_sources(self):
        projection = next(node for node in ast.walk(MERGE_TREE) if isinstance(node, ast.FunctionDef)
            and node.name == "project_item")
        functions = SimpleNamespace(
            lit=lambda value: Expression(lambda row: value),
            trim=lambda value: Expression(lambda row: value.evaluate(row).strip() if value.evaluate(row) is not None else None),
            when=lambda condition, value: Conditional([(condition, value)]),
            regexp_replace=lambda value, pattern, replacement: Expression(lambda row: re.sub(pattern, replacement, value.evaluate(row))),
            rpad=lambda value, length, padding: Expression(lambda row: value.evaluate(row).ljust(length, padding)),
            struct=lambda *columns: [(column.name, column) for column in columns],
        )
        schema = StructType([StructField(name, dtype) for name, dtype, _ in SCHEMA["DWD_ITEM_COLUMNS"]])
        fields = list(NAMESPACE["ITEM_MAPPING"]) + ["tax_rate_decimal", "total_amount", "discount_amount", "line_type",
            "special_business_type", "tax_classification_name", "source_line_id", "is_discount_line"]
        for source in ("leqi", "excel", "te"):
            environment = dict(NAMESPACE, F=functions, item_schema=schema, item_fields=fields)
            exec(compile(ast.Module(body=[projection], type_ignores=[]), str(MERGE_PATH), "exec"), environment)
            for rate, expected in (("13%", Decimal("0.13")), ("0.13", None if source == "excel" else Decimal("0.13")),
                    ("13", None), ("UNKNOWN", None), (None, None), ("101%", None)):
                value = dict(xh="1", name="service", spec=None, unit=None, qty="2", price="50", rate=rate,
                    amount=Decimal("100"), tax=Decimal("13"), tax_code="00123", kce=None,
                    source_line=dict(total_amount=Decimal("113"), discount_amount=Decimal("0"), line_type="normal",
                        special_business_type="type", tax_category_name="category"),
                    invoice_line_id="LINE", is_discount_line=False)
                columns = environment["project_item"](Expression(lambda row: row), source)
                result = {name: column.evaluate(value) for name, column in columns}
                self.assertEqual(list(result), fields)
                self.assertEqual(result["tax_rate_decimal"], expected)
                self.assertEqual(result["total_amount"], Decimal("113") if source == "excel" else None)
                self.assertEqual(result["source_line_id"], "LINE" if source == "te" else None)
                self.assertEqual(result["tax_classification_code"], "00123")
            for code, expected in (("103030302", "1030303020000000000"), (" 601 ", "6010000000000000000"),
                    ("1030303020000000000", "1030303020000000000"), ("123x", "123x"), (None, None)):
                value["tax_code"] = code
                self.assertEqual(dict(columns)["tax_classification_code"].evaluate(value), expected)

    def test_reference_metadata_survives_other_primary(self):
        excel = source_record("excel", "E")
        excel["source_reference"].update(seller_tax_id_context="INDIVIDUAL", seller_tax_id_masked="123****789")
        result = self.evaluate(source_record(), excel)
        self.assertEqual(result["source_references"][1]["seller_tax_id_masked"], "123****789")
        self.assertEqual(result["seller_tax_id"], "SELLER")


class ReversalTests(unittest.TestCase):
    def test_full_and_partial_classification(self):
        classify = NAMESPACE["classify_reversal"]
        self.assertEqual(classify(Decimal("100.00"), Decimal("100.00")), "FULL")
        self.assertEqual(classify(Decimal("100.004"), Decimal("100.00")), "FULL")
        self.assertEqual(classify(Decimal("40.00"), Decimal("100.00")), "PARTIAL")
        self.assertEqual(classify(Decimal("150.00"), Decimal("100.00")), "FULL")

    def test_no_linked_red_or_unknown_blue_amount(self):
        classify = NAMESPACE["classify_reversal"]
        for red_total in (None, Decimal("0")):
            self.assertIsNone(classify(red_total, Decimal("100.00")))
        self.assertEqual(classify(Decimal("40.00"), None), "UNKNOWN")

    def test_columns_are_appended_after_loaded_at(self):
        names = [name for name, _, _ in SCHEMA["DWD_HEADER_COLUMNS"]]
        self.assertEqual(names[names.index("loaded_at") + 1:-1], list(NAMESPACE["REVERSAL_FIELDS"]))
        self.assertEqual(names[-1], "source_invoice_key")

    def test_merge_wiring_and_version(self):
        source = MERGE_PATH.read_text(encoding="utf-8-sig")
        for needle in ("*REVERSAL_FIELDS}", "linked_blue_ids", 'F.length("invoice_number") == 20',
                "reversal_type_udf", "classify_reversal"):
            self.assertIn(needle, source)
        self.assertGreaterEqual(int(NAMESPACE["DICTIONARY_VERSION"].rsplit("v", 1)[1]), 33)

    def test_header_missing_reversal_columns_stops_with_clear_message(self):
        source = MERGE_PATH.read_text(encoding="utf-8-sig")
        self.assertIn("先运行 setup/create_tables 补列", source)

    def test_source_invoice_key_only_taken_from_original_digital_number(self):
        source = MERGE_PATH.read_text(encoding="utf-8-sig")
        for needle in ('"excel": F.col("source_header.e_invoice_no")',
                '"leqi": F.when(F.col("invoice_key").rlike("^[0-9]{20}$"), F.col("invoice_no"))',
                'F.get_json_object("source_invoice", "$.invoice_number")'):
            self.assertIn(needle, source)


if __name__ == "__main__":
    unittest.main(verbosity=2)