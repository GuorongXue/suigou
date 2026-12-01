import ast
import hashlib
import json
import re
import unicodedata
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent / "invoice_pool"
SUMMARY_PATH = ROOT / "de/dws/wf_b_invoice_summary.py"
SUMMARY_TREE = ast.parse(SUMMARY_PATH.read_text(encoding="utf-8-sig"))
NAMESPACE = dict(re=re, json=json, Decimal=Decimal, unicodedata=unicodedata, hashlib=hashlib, datetime=datetime, timedelta=timedelta)
CONSTANTS = {"DICTIONARY_VERSION", "OFFICIAL_SOURCES", "DIGITAL_PAPER_FPLX", "RULE_DEFINITIONS", "RULE_FUNCTIONS", "HAN_RE", "INVALID_UNITS",
    "UNIT_EXEMPT_ELEMENTS", "FREIGHT_TAX_CODES", "TAX_CODE_RE", "RATE_DELIMS_RE", "PERCENT_RE", "BARE_NUMBER_RE", "KEYWORDS_RULE_13", "PENDING_REASONS", "EMPTY_TEXTS", "MAX_FRACTION_RATE", "RATE_TOLERANCE", "REDUCED_LEVY_RATE", "DATA_GAP_REASONS", "RATE_POLICY_DECISIONS", "TREATMENT_KINDS"}
for statement in SUMMARY_TREE.body:
    if isinstance(statement, ast.FunctionDef) or (isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in CONSTANTS for target in statement.targets)):
        exec(compile(ast.Module(body=[statement], type_ignores=[]), str(SUMMARY_PATH), "exec"), NAMESPACE)

parse_rate_tokens = NAMESPACE["parse_rate_tokens"]
parse_single_rate = NAMESPACE["parse_single_rate"]
strip_category_prefix = NAMESPACE["strip_category_prefix"]
invoice_tax_scope = NAMESPACE["invoice_tax_scope"]
evaluate_tax_results = NAMESPACE["evaluate_tax_results"]
aggregate_track = NAMESPACE["aggregate_track"]
build_tax_result = NAMESPACE["build_tax_result"]
RULE_FUNCTIONS = NAMESPACE["RULE_FUNCTIONS"]
RULE_DEFINITIONS = NAMESPACE["RULE_DEFINITIONS"]


def header(**updates):
    value = dict(invoice_number="26117000001697260000", invoice_query_type_code="81", source_system_code="leqi", buyer_tax_id="91310000555933381E",
        buyer_name="纳尔科（中国）环保技术服务有限公司", company_mapping_status="MAPPED",
        company_org_name="纳尔科（中国）环保技术服务有限公司", company_org_tax_id="91310000555933381E", remarks=None)
    value.update(updates)
    return value


def item(**updates):
    value = dict(item_name="*日用百货*笔记本", unit_of_measure="个", tax_classification_code="1070401010000000000",
        tax_rate_expression="13%", amount_excluding_tax=Decimal("100"), tax_amount=Decimal("13"))
    value.update(updates)
    return value


def traditional_header(**updates):
    return header(**{"invoice_number": "00112233", "invoice_code": "131002260112", **updates})


def element(**updates):
    value = dict(element_type=None)
    value.update(updates)
    return value


ALL_ENABLED = {rule_no: True for rule_no in range(1, 15)}
PRODUCTION_ENABLED = {**ALL_ENABLED, 1: False, 11: False}  # 规则1/11停用配置样例，用于验证停用规则不冒充完整通过


class RateParsingTests(unittest.TestCase):
    def test_single_percent(self):
        self.assertEqual(parse_rate_tokens("13%"), [Decimal("0.13")])

    def test_multi_percent(self):
        self.assertEqual(parse_rate_tokens("9%,6%"), [Decimal("0.09"), Decimal("0.06")])

    def test_special_text(self):
        for text in ("免税", "不征税", "零税率"):
            self.assertEqual(parse_rate_tokens(text), [text])

    def test_bare_number_unparseable(self):
        self.assertEqual(parse_rate_tokens("13"), [])

    def test_empty_and_none(self):
        self.assertEqual(parse_rate_tokens(""), [])
        self.assertEqual(parse_rate_tokens(None), [])

    def test_single_rate_requires_exactly_one_token(self):
        self.assertEqual(parse_single_rate("13%"), Decimal("0.13"))
        self.assertIsNone(parse_single_rate("9%,6%"))
        self.assertIsNone(parse_single_rate("13"))


class CategoryPrefixTests(unittest.TestCase):
    def test_strip_prefix(self):
        self.assertEqual(strip_category_prefix("*日用百货*笔记本"), "笔记本")

    def test_no_prefix_unchanged(self):
        self.assertEqual(strip_category_prefix("笔记本"), "笔记本")

    def test_none_safe(self):
        self.assertEqual(strip_category_prefix(None), "")


class ScopeTests(unittest.TestCase):
    def test_leqi_in_scope(self):
        self.assertEqual(invoice_tax_scope(header(source_system_code="leqi")), "in_scope")

    def test_excel_in_scope(self):
        self.assertEqual(invoice_tax_scope(header(source_system_code="excel")), "in_scope")

    def test_te_out_of_scope(self):
        self.assertEqual(invoice_tax_scope(header(source_system_code="te")), "out_of_scope")

    def test_unknown(self):
        self.assertEqual(invoice_tax_scope(header(source_system_code=None)), "unknown")

    def test_digital_paper_invoice_uses_official_source_scope(self):
        for code in ("85", "86"):
            for source in ("excel", "leqi"):
                self.assertEqual(invoice_tax_scope(header(source_system_code=source, invoice_query_type_code=code)),
                    "in_scope")
            self.assertEqual(invoice_tax_scope(header(source_system_code="te", invoice_query_type_code=code)),
                "out_of_scope")
            self.assertEqual(invoice_tax_scope(header(source_system_code="te", invoice_query_type_code=code,
                verify_status="VERIFIED", verify_evidence_source="leqi_check")), "in_scope")
        self.assertEqual(invoice_tax_scope(header(source_system_code="excel", invoice_query_type_code="81")), "in_scope")
        invoice = header(source_system_code="excel", invoice_query_type_code="86")
        results, scope = evaluate_tax_results(invoice, [item()], [], {}, ALL_ENABLED)
        self.assertEqual(scope, "in_scope")
        self.assertTrue(any(result["rule_no"] == 1 for result in results))
        self.assertEqual(NAMESPACE["aggregate_track"]([], "purchase", "not_applicable"), ("NOT_APPLICABLE", "UNKNOWN"))
        self.assertEqual(NAMESPACE["aggregate_track"]([], "te", "out_of_scope"), ("NOT_CHECKED", "UNKNOWN"))

    def test_unrecognized_source_not_silently_excluded(self):
        self.assertEqual(invoice_tax_scope(header(source_system_code="other")), "unknown")

    def test_digital_paper_with_paper_number_does_not_run_traditional_only_rules(self):
        for code in ("85", "86"):
            for number in ("12345678", "26317000000000000001"):
                invoice = header(invoice_query_type_code=code, invoice_number=number,
                    invoice_code="012345678901", checked_tax_rate_flag="2", remarks="")
                self.assertFalse(NAMESPACE["traditional_invoice"](invoice))
                for rule_no in (7, 8, 9, 10, 11):
                    self.assertEqual(RULE_FUNCTIONS[rule_no](invoice, [item()], [], {})[0],
                        "not_applicable", (code, number, rule_no))

    def test_te_with_verified_official_evidence_is_in_scope(self):
        for source in ("leqi", "excel", "leqi_check"):
            self.assertEqual(invoice_tax_scope(header(source_system_code="te", verify_status="VERIFIED",
                verify_evidence_source=source)), "in_scope")

    def test_unverified_evidence_does_not_expand_scope(self):
        self.assertEqual(invoice_tax_scope(header(source_system_code="te", verify_status="PENDING",
            verify_evidence_source="leqi_check")), "out_of_scope")


class Rule1Tests(unittest.TestCase):
    def test_no_items_is_error(self):
        status, code, _, _ = RULE_FUNCTIONS[1](header(), [], [], {})
        self.assertEqual((status, code), ("error", "NO_ITEM_DATA"))

    def test_matched_rate_not_triggered(self):
        reference = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.13")]}}
        status, *_ = RULE_FUNCTIONS[1](header(), [item()], [], reference)
        self.assertEqual(status, "not_triggered")

    def test_mismatched_rate_triggers(self):
        reference = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.09")]}}
        status, code, _, evidence = RULE_FUNCTIONS[1](header(), [item()], [], reference)
        self.assertEqual((status, code), ("triggered", "TAX_RATE_MISMATCH"))
        self.assertIn("1070401010000000000", json.loads(evidence)["codes"])

    def test_unresolved_reference_is_error(self):
        status, code, *_ = RULE_FUNCTIONS[1](header(), [item()], [], {})
        self.assertEqual((status, code), ("error", "TAX_REFERENCE_UNRESOLVED"))

    def test_item_missing_code_is_error(self):
        reference = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.13")]}}
        status, code, *_ = RULE_FUNCTIONS[1](header(), [item(tax_classification_code=None)], [], reference)
        self.assertEqual((status, code), ("error", "ITEM_MISSING_TAX_CODE"))

    def test_unparseable_item_rate_is_error(self):
        reference = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.13")]}}
        status, code, *_ = RULE_FUNCTIONS[1](header(), [item(tax_rate_expression="13")], [], reference)
        self.assertEqual((status, code), ("error", "ITEM_RATE_UNPARSEABLE"))

    def test_special_zero_rates_mismatch_nonzero_reference(self):
        reference = {item()["tax_classification_code"]: {"found": True, "allowed_rates": [Decimal("0.13"), Decimal("0.03")]}}
        for rate in ("不征税", "零税率"):
            status, reason, *_ = RULE_FUNCTIONS[1](header(), [item(tax_rate_expression=rate)], [], reference)
            self.assertEqual((status, reason), ("triggered", "TAX_RATE_MISMATCH"), rate)

    def test_levy_rate_and_excel_fraction_match_reference(self):
        reference = {item()["tax_classification_code"]: {"found": True, "allowed_rates": [Decimal("0.09"), Decimal("0.03")]}}
        for rate in ("9%", "3%", "0.09", "0.03"):
            self.assertEqual(RULE_FUNCTIONS[1](header(), [item(tax_rate_expression=rate)], [], reference)[0], "not_triggered", rate)

    def test_real_mismatch_outranks_policy_lines(self):
        reference = {item()["tax_classification_code"]: {"found": True, "allowed_rates": [Decimal("0.09"), Decimal("0.03")]}}
        rows = [item(tax_rate_expression="免税"), item(tax_rate_expression="13%")]
        self.assertEqual(RULE_FUNCTIONS[1](header(), rows, [], reference)[:2], ("triggered", "TAX_RATE_MISMATCH"))

    def test_exempt_lines_do_not_need_reference(self):
        for rate in ("1%", "0.01", "2%", "1.5%", "5%", "免税", "＊＊＊"):
            rows = [item(tax_rate_expression=rate, tax_classification_code=None)]
            self.assertEqual(RULE_FUNCTIONS[1](header(), rows, [], {})[0], "not_triggered", rate)
        rows = [item(tax_rate_expression=None, deduction_amount="12.30")]
        self.assertEqual(RULE_FUNCTIONS[1](header(), rows, [], {})[0], "not_triggered")
        for amount in ("0", "-12.30", "未知"):
            rows = [item(deduction_amount=amount)]
            self.assertEqual(RULE_FUNCTIONS[1](header(), rows, [], {})[1], "TAX_REFERENCE_UNRESOLVED", amount)

    def test_ambiguous_reference_is_error(self):
        reference = {item()["tax_classification_code"]: {"found": True, "ambiguous": True, "allowed_rates": []}}
        status, reason, *_ = RULE_FUNCTIONS[1](header(), [item()], [], reference)
        self.assertEqual((status, reason), ("error", "TAX_REFERENCE_AMBIGUOUS"))

    def test_reference_entry_building(self):
        build = NAMESPACE["build_reference_entry"]
        self.assertEqual(build(["13%、9%"], ["3%"])["allowed_rates"], [Decimal("0.13"), Decimal("0.09"), Decimal("0.03")])
        self.assertTrue(build(["13%", "9%"], [])["ambiguous"])
        self.assertEqual(build([], [])["allowed_rates"], [])
        self.assertEqual(build(["***"], [])["allowed_rates"], [])

    def test_valid_reference_matches_even_when_other_field_is_unparseable(self):
        reference = {item()["tax_classification_code"]: NAMESPACE["build_reference_entry"](["***"], ["3%"])}
        self.assertEqual(RULE_FUNCTIONS[1](header(), [item(tax_rate_expression="3%")], [], reference)[0], "not_triggered")
        self.assertEqual(RULE_FUNCTIONS[1](header(), [item()], [], reference)[:2], ("error", "TAX_REFERENCE_UNRESOLVED"))

    def test_excel_fraction_rates_parse_but_large_bare_numbers_do_not(self):
        self.assertEqual(parse_rate_tokens("0.09"), [Decimal("0.09")])
        self.assertEqual(parse_rate_tokens("0"), [Decimal("0")])
        self.assertEqual(parse_rate_tokens("0.5"), [])
        self.assertEqual(parse_rate_tokens("13"), [])


class Rule2Tests(unittest.TestCase):
    def test_width_only_comparison_for_both_fields(self):
        invoice = header(buyer_name="Ａ　公司（中国）", company_org_name="A 公司(中国)",
            buyer_tax_id="９１３１００００５５５９３３３８１Ｅ")
        self.assertEqual(RULE_FUNCTIONS[2](invoice, [], [], {})[0], "not_triggered")
        invoice["buyer_name"] = "Ⓐ 公司(中国)"
        self.assertEqual(RULE_FUNCTIONS[2](invoice, [], [], {})[:2], ("triggered", "BUYER_NAME_MISMATCH"))

    def test_mapped_matching_name_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[2](header(), [], [], {})
        self.assertEqual(status, "not_triggered")

    def test_mapped_mismatched_name_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[2](header(buyer_name="别的公司"), [], [], {})
        self.assertEqual((status, code), ("triggered", "BUYER_NAME_MISMATCH"))

    def test_parentheses_width_variants_not_triggered(self):
        for name in ("纳尔科(中国)环保技术服务有限公司", "纳尔科(中国）环保技术服务有限公司"):
            status, *_ = RULE_FUNCTIONS[2](header(buyer_name=name), [], [], {})
            self.assertEqual(status, "not_triggered", name)

    def test_real_name_error_still_triggers(self):
        for name in ("纳尔科中国环保技术服务有限公司", "纳尔科（中国）环保技术服务有效公司",
            "纳尔科 （中国） 环保技术服务有限公司", "名称：纳尔科（中国）环保技术服务有限公司"):
            status, *_ = RULE_FUNCTIONS[2](header(buyer_name=name), [], [], {})
            self.assertEqual(status, "triggered", name)

    def test_ambiguous_is_error(self):
        status, code, *_ = RULE_FUNCTIONS[2](header(company_mapping_status="AMBIGUOUS"), [], [], {})
        self.assertEqual((status, code), ("error", "COMPANY_AMBIGUOUS"))

    def test_unmapped_is_error(self):
        status, code, *_ = RULE_FUNCTIONS[2](header(company_mapping_status="UNMAPPED"), [], [], {})
        self.assertEqual((status, code), ("error", "COMPANY_UNMAPPED"))

    def test_missing_buyer_fields_is_error(self):
        status, code, *_ = RULE_FUNCTIONS[2](header(buyer_tax_id=None), [], [], {})
        self.assertEqual((status, code), ("error", "BUYER_FIELD_MISSING"))

    def test_missing_reference_name_cannot_pass(self):
        for name in (None, "", "  "):
            status, code, *_ = RULE_FUNCTIONS[2](header(company_org_name=name), [], [], {})
            self.assertEqual((status, code), ("error", "ORG_NAME_MISSING"))

    def test_legacy_mapping_does_not_bypass_tax_id_comparison(self):
        invoice = header(buyer_tax_id="123456789012345", company_mapping_status="MAPPED_BY_ORG_CODE")
        self.assertEqual(RULE_FUNCTIONS[2](invoice, [], [], {})[:2], ("triggered", "BUYER_TAX_ID_MISMATCH"))

    def test_missing_reference_tax_id_cannot_pass(self):
        self.assertEqual(RULE_FUNCTIONS[2](header(company_org_tax_id=None), [], [], {})[:2],
            ("error", "ORG_TAX_ID_MISSING"))


class Rule3To5Tests(unittest.TestCase):
    def test_rule3_generic_name_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[3](header(), [item(item_name="*办公用品*办公用品")], [], {})
        self.assertEqual((status, code), ("triggered", "GENERIC_ITEM_NAME"))

    def test_rule3_specific_name_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[3](header(), [item()], [], {})
        self.assertEqual(status, "not_triggered")

    def test_rule4_non_chinese_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[4](header(), [item(item_name="*办公用品*Paper")], [], {})
        self.assertEqual((status, code), ("triggered", "NON_CHINESE_ITEM_NAME"))

    def test_rule4_chinese_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[4](header(), [item()], [], {})
        self.assertEqual(status, "not_triggered")

    def test_rule4_empty_name_cannot_pass(self):
        for name in ("   ", None, "**"):
            status, reason, *_ = RULE_FUNCTIONS[4](header(), [item(item_name=name)], [], {})
            self.assertEqual((status, reason), ("error", "ITEM_NAME_MISSING"))

    def test_category_only_name_is_judged_by_category_name(self):
        expected = {(3, "*餐饮服务*"): ("not_triggered", None), (3, "*服务费*"): ("triggered", "GENERIC_ITEM_NAME"),
            (3, "*Paper*"): ("not_triggered", None), (4, "*餐饮服务*"): ("not_triggered", None),
            (4, "*服务费*"): ("not_triggered", None), (4, "*Paper*"): ("triggered", "NON_CHINESE_ITEM_NAME")}
        for (rule_no, name), outcome in expected.items():
            self.assertEqual(RULE_FUNCTIONS[rule_no](header(), [item(item_name=name)], [], {})[:2], outcome)

    def test_unclosed_category_name_is_still_missing(self):
        for rule_no in (3, 4):
            self.assertEqual(RULE_FUNCTIONS[rule_no](header(), [item(item_name="*办公用品")], [], {})[:2],
                ("error", "ITEM_NAME_MISSING"))
        self.assertEqual(RULE_FUNCTIONS[3](header(), [item(item_name="前缀*分类*服务费")], [], {})[0], "triggered")

    def test_rule4_missing_name_does_not_hide_known_block(self):
        for rows in ([item(item_name=None), item(item_name="Paper")], [item(item_name="Paper"), item(item_name=None)]):
            status, reason, *_ = RULE_FUNCTIONS[4](header(), rows, [], {})
            self.assertEqual((status, reason), ("triggered", "NON_CHINESE_ITEM_NAME"))

    def test_rule5_service_batch_only_exemption(self):
        for unit in ("", "批", "P", "Ｐ", "/", "\\", "NA", "n/a", "批次"):
            rows = [item(unit_of_measure=unit, tax_classification_code="3040201010000000000")]
            self.assertEqual(RULE_FUNCTIONS[5](header(), rows, [], {})[0],
                "not_triggered" if unit == "批次" else "triggered", unit)

    def test_rule5_goods_line_batch_unit_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[5](header(), [item(unit_of_measure="批")], [], {})
        self.assertEqual((status, code), ("triggered", "ITEM_UNIT_INVALID"))

    def test_rule5_missing_code_is_error(self):
        status, code, *_ = RULE_FUNCTIONS[5](header(), [item(unit_of_measure="批次", tax_classification_code=None)], [], {})
        self.assertEqual((status, code), ("error", "ITEM_MISSING_TAX_CODE"))

    def test_rule5_normal_unit_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[5](header(), [item()], [], {})
        self.assertEqual(status, "not_triggered")

    def test_rule5_invalid_code_cannot_be_exempted(self):
        for code in ("junk", "7" + "0" * 18, "304", "1broken"):
            status, reason, *_ = RULE_FUNCTIONS[5](header(), [item(unit_of_measure="批次", tax_classification_code=code)], [], {})
            self.assertEqual((status, reason), ("error", "ITEM_INVALID_TAX_CODE"))

    def test_rule5_discount_blank_only_and_no_guess_without_flag(self):
        for flag, unit, expected in ((True, "　", "not_triggered"), (True, "P", "triggered"), (None, "", "triggered")):
            self.assertEqual(RULE_FUNCTIONS[5](header(), [item(unit_of_measure=unit, is_discount_line=flag)], [], {})[0], expected)

    def test_rule5_exempts_only_supported_business_types(self):
        rows = [item(unit_of_measure=None)]
        for code in ("14", "51", "61"):
            self.assertEqual(RULE_FUNCTIONS[5](header(invoice_query_type_code=code), rows, [], {})[0], "not_applicable")
        for group in ("air_transport", "railway_transport", "construction_service", "passenger_transport", "medical_outpatient", "road_toll"):
            self.assertEqual(RULE_FUNCTIONS[5](header(), rows, [element(element_type=group)], {})[0], "not_applicable")
        for name in ("机动车销售统一发票", "二手车销售统一发票", "汇总代开发票"):
            self.assertEqual(RULE_FUNCTIONS[5](header(invoice_type_name=name), rows, [], {})[0], "triggered")

    def test_rule5_hits_both_tracks_with_different_actions(self):
        results, _ = evaluate_tax_results(header(), [item(unit_of_measure="批")], [], {}, ALL_ENABLED)
        self.assertEqual({row["track"]: row["action"] for row in results if row["rule_no"] == 5},
            {"purchase": "BLOCK", "te": "WARN"})


class Rule6Tests(unittest.TestCase):
    def test_unit_set_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[6](header(), [item(unit_of_measure="套")], [], {})
        self.assertEqual((status, code), ("triggered", "UNIT_SET_REQUIRES_SUPPORT"))

    def test_other_unit_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[6](header(), [item()], [], {})
        self.assertEqual(status, "not_triggered")


class ElementRuleTests(unittest.TestCase):
    def test_missing_element_group_is_not_applicable(self):
        for rule_no in (7, 8, 9, 10):
            status, reason, *_ = RULE_FUNCTIONS[rule_no](header(), [item()], [], {})
            self.assertEqual((status, reason), ("not_applicable", None))

    def test_rule7_incomplete_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[7](traditional_header(remarks="项目地址：上海市浦东新区"),
            [item(tax_classification_code="3050000000000000000")], [], {})
        self.assertEqual((status, code), ("triggered", "CONSTRUCTION_ELEMENT_INCOMPLETE"))

    def test_rule7_complete_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[7](traditional_header(remarks="建筑服务发生地：上海市浦东新区；项目名称：车间改造"),
            [item(tax_classification_code="6120000000000000000")], [], {})
        self.assertEqual(status, "not_triggered")

    def test_rule8_missing_code_list_does_not_guess_scope_from_elements(self):
        groups = [element(element_type="freight_transport")]
        self.assertEqual(RULE_FUNCTIONS[8](header(), [], groups, {})[0], "not_applicable")
        self.assertEqual(RULE_FUNCTIONS[8](traditional_header(), [item()], groups, {})[:2],
            ("error", "FREIGHT_CODE_REFERENCE_UNAVAILABLE"))

    def test_rule7_keywords_are_enough_without_label_values(self):
        self.assertEqual(RULE_FUNCTIONS[7](traditional_header(remarks="项目地址：；项目名称："),
            [item(tax_classification_code="3050000000000000000")], [], {})[0], "not_triggered")

    def test_property_sale_and_rent_match_only_their_codes(self):
        for rule_no, prefix in ((9, "501"), (10, "30405020201"), (10, "30405020204"), (10, "30405020299")):
            rows = [item(tax_classification_code=prefix.ljust(19, "0"))]
            invoice = traditional_header(remarks="地址：")
            self.assertEqual(RULE_FUNCTIONS[rule_no](invoice, rows, [], {})[:2], ("triggered", "PROPERTY_ELEMENT_INCOMPLETE"))
            self.assertEqual(RULE_FUNCTIONS[19 - rule_no](invoice, rows, [], {})[0], "not_applicable")
            invoice["remarks"] = "不动产地址：上海市某路1号"
            self.assertEqual(RULE_FUNCTIONS[rule_no](invoice, rows, [], {})[0], "not_triggered")

    def test_remark_rules_skip_digital_and_flag_unknown_invoice_number(self):
        for rule_no, prefix in ((7, "305"), (9, "501"), (10, "30405020201")):
            rows = [item(tax_classification_code=prefix.ljust(19, "0"))]
            self.assertEqual(RULE_FUNCTIONS[rule_no](header(), rows, [], {})[0], "not_applicable")
            for invoice in (header(invoice_number=None), traditional_header(invoice_code=None)):
                self.assertEqual(RULE_FUNCTIONS[rule_no](invoice, rows, [], {})[:2],
                    ("error", "INVOICE_NUMBER_UNRESOLVED"))

    def test_rule8_matching_code_then_nationwide_or_four_keywords(self):
        freight = "3999999999999999999"
        rows = [item(tax_classification_code=freight)]
        with patch.dict(NAMESPACE, FREIGHT_TAX_CODES=(freight,)):
            for remarks, expected in (("起运地 到达地 货物", ("triggered", "FREIGHT_ELEMENT_INCOMPLETE")),
                ("全国", ("triggered", "FREIGHT_NATIONWIDE_SUPPORT_REQUIRED")),
                ("起运地 到达地 运输 货物", ("not_triggered", None))):
                self.assertEqual(RULE_FUNCTIONS[8](traditional_header(remarks=remarks), rows, [], {})[:2], expected)
            self.assertEqual(RULE_FUNCTIONS[8](traditional_header(), [item()], [], {})[0], "not_applicable")


class RemarkRuleTests(unittest.TestCase):
    def test_rule11_with_phrase_not_triggered(self):
        status, *_ = RULE_FUNCTIONS[11](traditional_header(checked_tax_rate_flag="2", remarks="差额征税：20.7"), [], [], {})
        self.assertEqual(status, "not_triggered")

    def test_rule11_non_difference_and_digital_not_applicable(self):
        for invoice in (traditional_header(checked_tax_rate_flag="0"), traditional_header(checked_tax_rate_flag="1"),
                header(checked_tax_rate_flag="2")):
            status, *_ = RULE_FUNCTIONS[11](invoice, [item(deduction_amount="110")], [], {})
            self.assertEqual(status, "not_applicable")

    def test_rule11_verified_excel_traditional_invoice_checks_flag(self):
        invoice = traditional_header(source_system_code="excel", verify_status="VERIFIED", verify_evidence_source="leqi_check",
            checked_tax_rate_flag="2")
        results, _ = evaluate_tax_results(invoice, [item()], [], {}, ALL_ENABLED)
        self.assertEqual({row["track"]: row["action"] for row in results if row["rule_no"] == 11},
            {"purchase": "BLOCK", "te": "WARN"})

    def test_rule11_history_excel_without_flag_does_not_participate(self):
        invoice = traditional_header(source_system_code="excel", checked_tax_rate_flag=None, remarks="")
        self.assertEqual(RULE_FUNCTIONS[11](invoice, [item()], [], {})[0], "not_applicable")

    def test_rule11_flag_without_phrase_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[11](traditional_header(checked_tax_rate_flag="2"), [], [], {})
        self.assertEqual((status, code), ("triggered", "DIFFERENCE_TAX_REMARK_MISSING"))

    def test_rule11_missing_flag_never_inferred_from_remarks_or_deduction(self):
        for flag in (None, "9"):
            invoice = traditional_header(checked_tax_rate_flag=flag, remarks="差额征税")
            self.assertEqual(RULE_FUNCTIONS[11](invoice, [item(deduction_amount="110")], [], {})[:2],
                ("error", "DIFFERENCE_TAX_FLAG_UNAVAILABLE"))

    def test_rule12_prepaid_card_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[12](header(), [item(tax_classification_code="6010000000000000000")], [], {})
        self.assertEqual((status, code), ("triggered", "PREPAID_CARD_ITEM"))
        self.assertEqual(RULE_FUNCTIONS[12](header(), [item(item_name="预付卡充值")], [], {})[0], "not_triggered")
        self.assertEqual(RULE_FUNCTIONS[12](header(), [item(tax_classification_code=None)], [], {})[:2],
            ("error", "ITEM_MISSING_TAX_CODE"))

    def test_rule13_withholding_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[13](header(remarks="个人所得税代扣代缴"), [], [], {})
        self.assertEqual((status, code), ("triggered", "WITHHOLDING_TAX_REMARK"))

    def test_rule13_no_keyword_not_triggered(self):
        for remarks in ("正常业务", "代开", "代扣代缴", "个人所得税"):
            self.assertEqual(RULE_FUNCTIONS[13](header(remarks=remarks), [], [], {})[0], "not_triggered")

    def test_rule14_commission_triggers(self):
        status, code, *_ = RULE_FUNCTIONS[14](header(), [item(item_name="佣金")], [], {})
        self.assertEqual((status, code), ("triggered", "COMMISSION_ITEM"))


class EvaluateTaxResultsTests(unittest.TestCase):
    def test_te_source_scope_returns_empty(self):
        results, scope = evaluate_tax_results(header(source_system_code="te"), [item()], [], {}, ALL_ENABLED)
        self.assertEqual((results, scope), ([], "out_of_scope"))

    def test_unknown_scope_returns_empty(self):
        results, scope = evaluate_tax_results(header(source_system_code=None), [item()], [], {}, ALL_ENABLED)
        self.assertEqual((results, scope), ([], "unknown"))

    def test_official_source_scope_skips_te_for_disabled_rules(self):
        reference = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.13")]}}
        results, scope = evaluate_tax_results(header(), [item()], [], reference, ALL_ENABLED)
        self.assertEqual(scope, "in_scope")
        te_rule_numbers = {result["rule_no"] for result in results if result["track"] == "te"}
        self.assertNotIn(6, te_rule_numbers)
        self.assertNotIn(14, te_rule_numbers)
        purchase_rule_numbers = {result["rule_no"] for result in results if result["track"] == "purchase"}
        self.assertEqual(purchase_rule_numbers, set(range(1, 15)))

    def test_excel_source_also_in_scope(self):
        results, scope = evaluate_tax_results(header(source_system_code="excel"), [item()], [], {}, ALL_ENABLED)
        self.assertEqual(scope, "in_scope")
        self.assertTrue(results)

    def test_rule_action_severity_mapping(self):
        reference = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.09")]}}
        results, _ = evaluate_tax_results(header(), [item()], [], reference, ALL_ENABLED)
        rule1_purchase = next(r for r in results if r["rule_no"] == 1 and r["track"] == "purchase")
        self.assertEqual(rule1_purchase["action"], "BLOCK")
        rule7_purchase = next(r for r in results if r["rule_no"] == 7 and r["track"] == "purchase")
        self.assertEqual(rule7_purchase["execution_status"], "not_applicable")

    def test_disabled_rule_recorded_as_not_applicable_not_error(self):
        # 回归铁证：规则11每票remarks几乎不含"差额征税"，若不按enabled过滤会让几乎全部发票判ERROR
        results, _ = evaluate_tax_results(header(remarks="正常业务"), [item()], [], {}, PRODUCTION_ENABLED)
        rule1 = next(r for r in results if r["rule_no"] == 1 and r["track"] == "purchase")
        rule11 = next(r for r in results if r["rule_no"] == 11 and r["track"] == "purchase")
        self.assertEqual((rule1["execution_status"], rule1["reason_code"]),
            ("not_applicable", "RULE_DISABLED_PENDING_CONFIRMATION"))
        self.assertEqual((rule11["execution_status"], rule11["reason_code"]),
            ("not_applicable", "RULE_DISABLED_PENDING_CONFIRMATION"))

    def test_production_disabled_rules_prevent_complete_allow(self):
        results, scope = evaluate_tax_results(header(remarks="正常业务"), [item()], [], {}, PRODUCTION_ENABLED)
        status, flag = aggregate_track(results, "purchase", scope)
        self.assertEqual((status, flag), ("INCOMPLETE", "UNKNOWN"))

    def test_pending_rules_preserve_known_findings(self):
        for updates, expected in ((dict(buyer_name="别的公司"), "BLOCK"), (dict(remarks="代扣代缴个人所得税"), "WARN")):
            results, scope = evaluate_tax_results(header(**updates), [item()], [], {}, PRODUCTION_ENABLED)
            self.assertEqual(aggregate_track(results, "purchase", scope), ("INCOMPLETE", expected))

    def test_missing_enablement_defaults_to_pending(self):
        results, scope = evaluate_tax_results(header(), [item()], [], {}, {})
        self.assertEqual(aggregate_track(results, "purchase", scope), ("INCOMPLETE", "UNKNOWN"))

    def test_rule11_purchase_rejection_overrides_warning_type(self):
        original = RULE_FUNCTIONS[11]
        try:
            RULE_FUNCTIONS[11] = lambda *args: ("triggered", "MISSING_DIFFERENCE_REMARK", "缺备注", None)
            results, _ = evaluate_tax_results(header(), [item()], [], {}, ALL_ENABLED)
        finally:
            RULE_FUNCTIONS[11] = original
        actions = {result["track"]: result["action"] for result in results if result["rule_no"] == 11}
        self.assertEqual(actions, {"purchase": "BLOCK", "te": "WARN"})


class AggregateTrackTests(unittest.TestCase):
    def test_empty_entries_out_of_scope(self):
        status, flag = aggregate_track([], "purchase", "out_of_scope")
        self.assertEqual((status, flag), ("NOT_CHECKED", "UNKNOWN"))

    def test_empty_entries_unknown_scope(self):
        status, flag = aggregate_track([], "purchase", "unknown")
        self.assertEqual((status, flag), ("ERROR", "UNKNOWN"))

    def test_any_error_marks_track_error(self):
        entries = [build_tax_result(1, "purchase", "block", "error", "X", "x", None),
            build_tax_result(2, "purchase", "block", "not_triggered", None, None, None)]
        status, flag = aggregate_track(entries, "purchase", "in_scope")
        self.assertEqual((status, flag), ("ERROR", "UNKNOWN"))

    def test_error_does_not_hide_block(self):
        entries = [build_tax_result(5, "purchase", "block", "error", "X", "x", None),
            build_tax_result(3, "purchase", "block", "triggered", "Y", "y", None)]
        self.assertEqual(aggregate_track(entries, "purchase", "in_scope"), ("ERROR", "BLOCK"))

    def test_block_outranks_warn(self):
        entries = [build_tax_result(1, "purchase", "block", "triggered", "X", "x", None),
            build_tax_result(6, "purchase", "warn", "triggered", "Y", "y", None)]
        status, flag = aggregate_track(entries, "purchase", "in_scope")
        self.assertEqual((status, flag), ("COMPLETED", "BLOCK"))

    def test_all_allow(self):
        entries = [build_tax_result(rule_no, "purchase", "block", "not_triggered", None, None, None)
            for rule_no in (1, 2)]
        status, flag = aggregate_track(entries, "purchase", "in_scope")
        self.assertEqual((status, flag), ("COMPLETED", "ALLOW"))


class DataGapStatusTests(unittest.TestCase):
    def test_data_gap_reasons_are_not_program_errors(self):
        classify = NAMESPACE["classify_execution"]
        for reason in NAMESPACE["DATA_GAP_REASONS"]:
            self.assertEqual(classify("error", reason), "data_insufficient", reason)
        self.assertEqual(classify("error", "TAX_RATE_POLICY_PENDING"), "pending_confirmation")
        self.assertEqual(classify("error", "UNEXPECTED"), "error")
        self.assertEqual(classify("triggered", "NO_ITEM_DATA"), "triggered")

    def test_every_rule_error_reason_is_classified(self):
        reasons = {node.value for node in ast.walk(SUMMARY_TREE) if isinstance(node, ast.Constant) and isinstance(node.value, str)
            and re.fullmatch(r"[A-Z][A-Z_]+", node.value)}
        for function in (node for node in SUMMARY_TREE.body if isinstance(node, ast.FunctionDef) and node.name.startswith("rule_")):
            for node in ast.walk(function):
                if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple) and node.value.elts \
                        and isinstance(node.value.elts[0], ast.Constant) and node.value.elts[0].value == "error":
                    code = node.value.elts[1]
                    if isinstance(code, ast.Constant):
                        self.assertTrue(code.value in NAMESPACE["DATA_GAP_REASONS"] or code.value in NAMESPACE["PENDING_REASONS"], code.value)

    def test_no_items_is_data_insufficient_not_error(self):
        results, scope = evaluate_tax_results(header(), [], [], {}, ALL_ENABLED)
        self.assertEqual(aggregate_track(results, "purchase", scope), ("DATA_INSUFFICIENT", "UNKNOWN"))
        rule3 = next(r for r in results if r["rule_no"] == 3 and r["track"] == "purchase")
        self.assertEqual((rule3["execution_status"], rule3["action"]), ("data_insufficient", "UNKNOWN"))

    def test_known_block_survives_data_gap(self):
        results, scope = evaluate_tax_results(header(buyer_name="别的公司"), [], [], {}, ALL_ENABLED)
        self.assertEqual(aggregate_track(results, "purchase", scope), ("DATA_INSUFFICIENT", "BLOCK"))

    def test_data_gap_outranks_pending_and_error_outranks_gap(self):
        pending = build_tax_result(1, "purchase", "block", "pending_confirmation", "TAX_RATE_POLICY_PENDING", "x", None)
        gap = build_tax_result(3, "purchase", "block", "data_insufficient", "NO_ITEM_DATA", "x", None)
        broken = build_tax_result(4, "purchase", "block", "error", "X", "x", None)
        self.assertEqual(aggregate_track([pending], "purchase", "in_scope"), ("INCOMPLETE", "UNKNOWN"))
        self.assertEqual(aggregate_track([pending, gap], "purchase", "in_scope"), ("DATA_INSUFFICIENT", "UNKNOWN"))
        self.assertEqual(aggregate_track([pending, gap, broken], "purchase", "in_scope"), ("ERROR", "UNKNOWN"))


class RatePolicyConfigTests(unittest.TestCase):
    REFERENCE = {"1070401010000000000": {"found": True, "allowed_rates": [Decimal("0.13"), Decimal("0.03")]}}

    def run_rule(self, rate):
        return RULE_FUNCTIONS[1](header(), [item(tax_rate_expression=rate)], [], self.REFERENCE)

    def with_decision(self, kind, decision):
        decisions = NAMESPACE["RATE_POLICY_DECISIONS"]
        original = decisions[kind]
        decisions[kind] = decision
        return decisions, original

    def test_non_taxable_is_checked_as_zero_not_pending(self):
        rows = [item(tax_rate_expression="1%"), item(tax_rate_expression="1%"), item(tax_rate_expression="免税"), item(tax_rate_expression="不征税")]
        status, reason, _, evidence = RULE_FUNCTIONS[1](header(), rows, [], self.REFERENCE)
        self.assertEqual((status, reason), ("triggered", "TAX_RATE_MISMATCH"))

    def test_zero_forms_match_zero_reference_and_preserve_missing_reference(self):
        code = "1070401010000000000"
        for rate in ("不征税", "零税率", "0%", "0", "0.00"):
            for reference_rate in (Decimal("0"), "不征税", "零税率"):
                reference = {code: {"found": True, "allowed_rates": [reference_rate]}}
                outcome = RULE_FUNCTIONS[1](header(), [item(tax_rate_expression=rate)], [], reference)
                self.assertEqual(outcome[0], "not_triggered", (rate, reference_rate))
            self.assertEqual(self.run_rule(rate)[1], "TAX_RATE_MISMATCH", rate)
            missing = RULE_FUNCTIONS[1](header(), [item(tax_rate_expression=rate)], [], {})
            self.assertEqual(missing[1], "TAX_REFERENCE_UNRESOLVED", rate)

    def test_zero_forms_do_not_hide_ambiguous_or_unparseable_reference(self):
        for reference in ({"found": True, "ambiguous": True, "allowed_rates": []},
                {"found": True, "allowed_rates": [Decimal("0.09")], "unparseable": True}):
            outcome = RULE_FUNCTIONS[1](header(), [item(tax_rate_expression="不征税")], [],
                {"1070401010000000000": reference})
            self.assertIn(outcome[1], {"TAX_REFERENCE_AMBIGUOUS", "TAX_REFERENCE_UNRESOLVED"})

    def test_rule_version_tracks_policy(self):
        version = NAMESPACE["make_rule_version"]
        before = version(ALL_ENABLED)
        decisions, original = self.with_decision("reduced_levy_1pct", "match")
        try:
            self.assertNotEqual(before, version(ALL_ENABLED))
        finally:
            decisions["reduced_levy_1pct"] = original
        self.assertEqual(before, version(ALL_ENABLED))


class DwdRunReadinessTests(unittest.TestCase):
    NOW = datetime(2026, 11, 12, 12, 0, 0)

    def ready(self, rows):
        return NAMESPACE["latest_ready_dwd_run"](rows, self.NOW)

    def row(self, run_id, status, hours_ago):
        return dict(run_id=run_id, status=status, started_at=self.NOW - timedelta(hours=hours_ago))

    def test_latest_success_returns_run_id(self):
        rows = [self.row("old", "FAILED", 30), self.row("new", "SUCCESS", 3)]
        self.assertEqual(self.ready(rows), "new")

    def test_empty_ledger_and_latest_failure_refuse(self):
        for rows in ([], [self.row("a", "SUCCESS", 30), self.row("b", "FAILED", 3)]):
            with self.assertRaises(RuntimeError):
                self.ready(rows)

    def test_active_running_refuses_even_after_success(self):
        rows = [self.row("a", "SUCCESS", 5), self.row("b", "RUNNING", 1)]
        with self.assertRaises(RuntimeError):
            self.ready(rows)

    def test_stale_running_is_ignored_when_later_success_exists(self):
        rows = [self.row("stale", "RUNNING", 20), self.row("ok", "SUCCESS", 2)]
        self.assertEqual(self.ready(rows), "ok")

    def test_stale_running_as_latest_still_refuses(self):
        rows = [self.row("ok", "SUCCESS", 30), self.row("stale", "RUNNING", 20)]
        with self.assertRaises(RuntimeError):
            self.ready(rows)

    def test_notebook_pins_versions_and_rechecks_before_write(self):
        source = SUMMARY_PATH.read_text(encoding="utf-8-sig")
        self.assertEqual(source.count("read_pinned(f\"{DWD_DB}"), 3)
        self.assertEqual(source.count("latest_ready_dwd_run(read_dwd_runs()"), 2)
        self.assertLess(source.index("dwd_run_id != ") if "dwd_run_id != " in source else source.index("!= dwd_run_id"),
            source.index(".merge(result.alias"))


class RuleDefinitionCoverageTests(unittest.TestCase):
    def test_all_14_rules_defined_and_implemented(self):
        self.assertEqual(set(RULE_DEFINITIONS), set(range(1, 15)))
        self.assertEqual(set(RULE_FUNCTIONS), set(range(1, 15)))

    def test_te_disabled_only_for_rule_6_and_14(self):
        disabled = {rule_no for rule_no, definition in RULE_DEFINITIONS.items() if definition["te_type"] is None}
        self.assertEqual(disabled, {6, 14})


class RuleConfigurationTests(unittest.TestCase):
    def test_valid_settings_preserved(self):
        rows = [dict(rule_no=number, enabled=value) for number, value in PRODUCTION_ENABLED.items()]
        self.assertEqual(NAMESPACE["read_rule_enablement"](rows), PRODUCTION_ENABLED)

    def test_invalid_settings_stop_processing(self):
        valid = [dict(rule_no=number, enabled=value) for number, value in PRODUCTION_ENABLED.items()]
        for rows in (valid[:-1], valid + [valid[0]], valid + [dict(rule_no=15, enabled=True)],
                [*valid[:-1], dict(rule_no=14, enabled=None)], [*valid[:-1], dict(rule_no=14, enabled="false")]):
            with self.assertRaises(ValueError):
                NAMESPACE["read_rule_enablement"](rows)

    def test_rule_version_is_order_independent_and_tracks_enablement(self):
        version = NAMESPACE["make_rule_version"]
        self.assertEqual(version(PRODUCTION_ENABLED), version(dict(reversed(list(PRODUCTION_ENABLED.items())))))
        self.assertNotEqual(version(PRODUCTION_ENABLED), version(ALL_ENABLED))


class SummaryWriteContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.setup_tree = ast.parse((ROOT / "setup/create_tables.py").read_text(encoding="utf-8-sig"))
        columns = next(statement.value for statement in cls.setup_tree.body if isinstance(statement, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "DWS_SUMMARY_COLUMNS" for target in statement.targets))
        cls.columns = [ast.literal_eval(column.elts[0]) for column in columns.elts]
        cls.schema = SimpleNamespace(fields=[SimpleNamespace(name=name) for name in cls.columns],
            fieldNames=lambda: cls.columns)

    def assignment(self, name):
        return next(statement.value for statement in SUMMARY_TREE.body if isinstance(statement, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == name for target in statement.targets))

    def evaluate_assignment(self, name):
        return eval(compile(ast.Expression(body=self.assignment(name)), str(SUMMARY_PATH), "eval"),
            dict(summary_schema=self.schema))

    def test_hash_excludes_occupancy_and_execution_metadata(self):
        included = set(self.evaluate_assignment("content_fields"))
        excluded = {"occupancy_status", "occupy_source", "occupy_doc_id", "occupy_request_id", "occupied_at",
            "occupancy_version", "occupancy_event_id", "etl_batch_id", "tax_checked_at", "published_at",
            "created_at", "updated_at", "record_hash", "data_version"}
        self.assertFalse(included & excluded)
        self.assertTrue({"buyer_name", "tax_results", "tax_input_hash", "rule_version", "source_invoice_key"} <= included)

    def test_merge_never_updates_occupancy_or_identity(self):
        included = set(self.evaluate_assignment("update_set"))
        protected = {"invoice_id", "created_at", "occupancy_status", "occupy_source", "occupy_doc_id",
            "occupy_request_id", "occupied_at", "occupancy_version", "occupancy_event_id"}
        self.assertFalse(included & protected)
        self.assertIn("source_invoice_key", included)
        self.assertEqual(included | protected, set(self.columns))

    def test_merge_requires_source_invoice_key_even_if_target_schema_omits_it(self):
        self.schema = SimpleNamespace(fieldNames=lambda: [name for name in self.columns if name != "source_invoice_key"])
        self.assertEqual(self.evaluate_assignment("update_set")["source_invoice_key"], "source.source_invoice_key")

    def test_collection_fields_match_table_contract(self):
        for fields, type_name in (("ITEM_FIELDS", "DWS_ITEM_TYPE"), ("ELEMENT_FIELDS", "DWS_ELEMENT_TYPE")):
            field_names = ast.literal_eval(self.assignment(fields))
            declaration = next(statement.value for statement in self.setup_tree.body if isinstance(statement, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == type_name for target in statement.targets))
            schema_fields = tuple(ast.literal_eval(field.args[0]) for field in declaration.args[0].elts)
            self.assertEqual(field_names, schema_fields)

    def test_collections_sorted_before_hashing(self):
        for name in ("items_grouped", "elements_grouped"):
            calls = [node for node in ast.walk(self.assignment(name)) if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute) and node.func.attr == "sort_array"]
            self.assertEqual(len(calls), 1)

    def test_tax_input_hash_uses_header_not_output_results(self):
        call = next(node for node in ast.walk(SUMMARY_TREE) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr == "withColumn" and node.args
            and isinstance(node.args[0], ast.Constant) and node.args[0].value == "tax_input_hash")
        inputs = [node.value for node in ast.walk(call.args[1]) if isinstance(node, ast.Constant)]
        self.assertNotIn("tax_results", inputs)
        self.assertNotIn("source_invoice_key", inputs)
        self.assertNotIn("source_invoice_key", ast.literal_eval(self.assignment("HEADER_PASSTHROUGH")))
        self.assertTrue(any(isinstance(node, ast.Name) and node.id == "HEADER_PASSTHROUGH"
            for node in ast.walk(call.args[1])))


class MissingCodeExportTests(unittest.TestCase):
    def test_full_export_filters_distinguish_partial_and_whole_invoice_gaps(self):
        import sqlite3

        sql = (ROOT / "explore/data_issue_evidence.sql").read_text(encoding="utf-8-sig")
        blocks = [block.strip() for block in sql.split("-- COMMAND ----------")]
        queries = [block for block in blocks if block.startswith("SELECT struct(h.*)")
            or block.startswith("WITH whole_missing AS")]
        self.assertEqual(len(queries), 2)
        with sqlite3.connect(":memory:") as database:
            database.execute("CREATE TABLE headers(invoice_id TEXT, source_system_code TEXT, seller_name TEXT)")
            database.execute("CREATE TABLE items(invoice_id TEXT, line_id TEXT, is_selected BOOLEAN, tax_classification_code TEXT)")
            database.executemany("INSERT INTO headers VALUES(?,?,?)", [
                ("all", "excel", "seller"), ("partial", "excel", "seller"), ("tax", "leqi", "税务局"),
                ("te", "te", "seller"), ("empty", "excel", "seller"), ("unselected", "excel", "seller"),
                ("placeholder", "leqi", "seller")])
            database.executemany("INSERT INTO items VALUES(?,?,?,?)", [
                ("all", "a1", True, None), ("all", "a2", False, "123"),
                ("partial", "p1", True, ""), ("partial", "p2", True, "123"),
                ("tax", "t1", True, None), ("te", "te1", True, None),
                ("unselected", "u1", False, None), ("placeholder", "n1", True, " nan "),
                ("placeholder", "n2", True, "NULL")])
            results = []
            for query in queries:
                self.assertNotIn("LIMIT", query.upper())
                query = query.replace("struct(h.*) AS invoice, struct(i.*) AS item", "h.invoice_id, i.line_id")
                query = query.replace("cdp_dev.dwd.iih_invoice_header", "headers")
                query = query.replace("cdp_dev.dwd.iih_invoice_item", "items")
                results.append(set(database.execute(query)))
            self.assertEqual(results[0], {("all", "a1"), ("partial", "p1"), ("tax", "t1"),
                ("te", "te1"), ("placeholder", "n1"), ("placeholder", "n2")})
            self.assertEqual(results[1], {("all", "a1"), ("all", "a2"),
                ("placeholder", "n1"), ("placeholder", "n2")})


if __name__ == "__main__":
    unittest.main()
