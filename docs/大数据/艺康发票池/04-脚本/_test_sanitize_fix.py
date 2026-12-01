# -*- coding: utf-8 -*-
"""本地验证 sanitize（2026-11-03 口径）：账号/电话打星、身份证置空、税号不误杀。"""
import sys
import ast
import json
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")

src = open(r"docs\大数据\艺康发票池\invoice_pool\include\Utils.py", encoding="utf-8").read()
# 抽出敏感过滤段（import re 到 sanitize 结束），跳过 pyspark/requests 依赖
seg = src.split("# MAGIC ## 敏感过滤")[1].split("# MAGIC ## 时间")[0]
g = {"re": __import__("re")}
exec(compile(seg, "sanitize", "exec"), g)
sanitize = g["sanitize"]

cases = [
    # (说明, 输入, 期望flagged, 期望值)
    ("艺康税号18位纯数字(曾误杀)", {"gmfnsrsbh": "913100006958274416"}, False, "913100006958274416"),
    ("zjhm键明文身份证→置NULL不标REVIEW", {"zjhm": "120225200005200813"}, False, None),
    ("sfzjhm键明文→置NULL不标", {"sfzjhm": "430681200503020116"}, False, None),
    ("zjhm键带*脱敏→保留", {"zjhm": "120225********0813"}, False, "120225********0813"),
    ("未知键明文身份证→置NULL+REVIEW", {"note": "120225200005200813"}, True, None),
    ("未知键15位→保留（老证绝迹，防账号误伤）", {"note": "110105900101123"}, False, "110105900101123"),
    ("zjhm键15位明文→置NULL", {"zjhm": "110105900101123"}, False, None),
    ("kpr开票人→客户确认保留", {"kpr": "桂志红"}, False, "桂志红"),
    ("cxr出行人→保留", {"cxr": "欧楚豪"}, False, "欧楚豪"),
    ("xsfzh银行账号→11-03口径打星", {"xsfzh": "110930770810101"}, False, "***************"),
    ("xsfzh18位账号撞身份证形态→打星非置空", {"xsfzh": "622848198703154217"}, False, "******************"),
    ("gmfzh购方账号→打星", {"gmfzh": "622848198703154217"}, False, "******************"),
    ("hzsfzjhm医疗患者证件号(zjhm后缀,737实测)→置NULL不标", {"hzsfzjhm": "120225200005200813"}, False, None),
    ("xsfdh手机号→11-03口径打星", {"xsfdh": "18618300427"}, False, "***********"),
    ("xsfdh带区号座机→打星", {"xsfdh": "021-62111234"}, False, "************"),
    ("xsfdh部分脱敏→整值打码", {"xsfdh": "186****0427"}, False, "***********"),
    ("xsfdh星号分隔座机与手机→整值打码", {"xsfdh": "62111234*13812345678"}, False, "*" * 20),
    ("gmfdh已脱敏片段与明文手机并存→整值打码", {"gmfdh": "186****0427/13812345678"}, False, "*" * 23),
    ("xsfzh星号分隔两个账号→整值打码", {"xsfzh": "12345678*87654321"}, False, "*" * 17),
    ("gmfzh部分脱敏与明文账号并存→整值打码", {"gmfzh": "1234****5678/1234567890123"}, False, "*" * 26),
    ("xsfdh全星号重复处理→不变", {"xsfdh": "***********"}, False, "***********"),
    ("xsfdh空值→保留", {"xsfdh": ""}, False, ""),
    ("gmfdzdh已有星号仍处理明文电话", {"gmfdzdh": "路19号 ****/88221234"}, False, "路19号 ****/********"),
    ("xsfyhzh已有星号仍处理明文账号", {"xsfyhzh": "银行 ****/1234567890123"}, False, "银行 ****/*************"),
    ("未知键整值手机号→打星（无论哪个字段兜底）", {"lxfs": "13812345678"}, False, "***********"),
    ("未知键整值座机→打星", {"lxfs": "0571-88221234"}, False, "*************"),
    ("xsfdzdh地址电话合一→留地址打电话", {"xsfdzdh": "上海市长宁区通协路269号 021-62111234"}, False, "上海市长宁区通协路269号 ************"),
    ("xsfyhzh开户行账号合一→留行名打账号", {"xsfyhzh": "中国工商银行上海分行 331520010012345678"}, False, "中国工商银行上海分行 ******************"),
    ("gmfdzdh裸8位座机(实测形态)→打码门牌保留", {"gmfdzdh": "杭州市滨江区江淘路19号 88221234"}, False, "杭州市滨江区江淘路19号 ********"),
    ("税号含身份证(自然人代开)→池内掩码", {"xsfnsrsbh": "330102199001015678"}, False, "330102********5678"),
    ("个体户税号(身份证+后缀)→掩码保留后缀", {"xsfnsrsbh": "370902198105113216J0"}, False, "370902********3216J0"),
    ("企业信用代码不误掩", {"gmfnsrsbh": "91310120200901234X"}, False, "91310120200901234X"),
    ("15位旧企业税号不误掩", {"gmfnsrsbh": "310115695827441"}, False, "310115695827441"),
    ("电子客票号25位→保留", {"dzkph": "1601073086102796736822026"}, False, "1601073086102796736822026"),
    # 自由文本打码（客户第二轮确认：备注中完整号码处理，带*不处理）
    ("备注内嵌身份证→打码保留PO", {"bz": "PO#5504635376 身份证120225200005200813"}, False, "PO#5504635376 身份证******************"),
    ("备注内嵌手机号→打码", {"bz": "联系13812345678张先生"}, False, "联系***********张先生"),
    ("备注16位订单号不过Luhn→保留", {"bz": "订单号:3663494010392336"}, False, "订单号:3663494010392336"),
    ("备注Luhn合法卡号→打码", {"bz": "卡号4111111111111111还款"}, False, "卡号****************还款"),
    ("备注带*已脱敏→保留", {"bz": "身份证120225********0813"}, False, "身份证120225********0813"),
    ("备注纯PO号→不动", {"bz": "PO#5504635376"}, False, "PO#5504635376"),
    ("Excel remark银行语境22位企业账号→打码保留订单日期",
     {"remark": "5/21日-6/20日\n订单号5503565764\n太仓市农村商业银行沙溪支行：1234567890123456789012"},
     False, "5/21日-6/20日\n订单号5503565764\n太仓市农村商业银行沙溪支行：**********************"),
    ("Excel remark内嵌手机→打码", {"remark": "联系13812345678"}, False, "联系***********"),
    ("备注明确账号不要求Luhn", {"bz": "账号：3663494010392336"}, False, "账号：****************"),
    ("备注银行分组账号→保留分隔符", {"remarks": "中国银行：1234 5678-9012 3456 7890 12"},
     False, "中国银行：**** ****-**** **** **** **"),
    ("备注部分脱敏账号→处理剩余数字", {"remark": "开户账号：1234****56789012345678"},
     False, "开户账号：**********************"),
    ("备注长订单不因银行字样误伤", {"remark": "银行订单号：1234567890123456789012"},
     False, "银行订单号：1234567890123456789012"),
    ("备注银行税号保留", {"remark": "银行税号：913100006958274416"},
     False, "银行税号：913100006958274416"),
    ("备注账号标签不跨行吞订单", {"remark": "银行：\n订单号5503565764"},
     False, "银行：\n订单号5503565764"),
    ("税号例外不受账号文本规则影响", {"seller_tax_id": "330102199001015678"},
     False, "330102********5678"),
    ("备注带区号座机→打码", {"bz": "座机021-62111234转801"}, False, "座机************转801"),
    ("备注裸数字10位PO非手机形态→保留", {"bz": "PO4512345678报销"}, False, "PO4512345678报销"),
    ("TE旅客明文身份证→置空不标REVIEW", {"traveler_id_no": "120225200005200813"}, False, None),
    ("TE旅客15位身份证→置空", {"traveler_id_no": "110105900101123"}, False, None),
    ("TE旅客已脱敏身份证→保留", {"traveler_id_no": "120225********0813"}, False, "120225********0813"),
    ("TE买方税号身份证形态→掩码", {"buyer_tax_id": "330102199001015678"}, False, "330102********5678"),
    ("TE卖方税号身份证形态→掩码", {"seller_tax_id": "330102199001015678"}, False, "330102********5678"),
    ("TE开户行账号含局部打码→继续处理", {"buyer_bank_account": "银行 ****/1234567890123"}, False, "银行 ****/*************"),
    ("TE销方账号→打码", {"seller_bank_account": "银行 622848198703154217"}, False, "银行 ******************"),
    ("TE买方地址电话→保留门牌", {"buyer_address_phone": "路19号 88221234"}, False, "路19号 ********"),
    ("TE卖方地址电话→打码", {"seller_address_phone": "路19号 021-62111234"}, False, "路19号 ************"),
    ("TE备注内嵌手机→打码", {"remarks": "联系13812345678"}, False, "联系***********"),
    ("TE业务目的内嵌身份证→打码", {"business_purpose": "身份证120225200005200813"}, False, "身份证******************"),
    ("TE费用备注内嵌银行卡→打码", {"comment": "卡号4111111111111111"}, False, "卡号****************"),
    ("TE保险费为合法0→保留", {"insurance_fee": 0}, False, 0),
    ("TE嵌套集合也处理", {"links": [{"comment": "联系13812345678", "traveler_id_no": "120225200005200813"}]}, False,
     [{"comment": "联系***********", "traveler_id_no": None}]),
]
ok = True
for name, node, want_flag, want_val in cases:
    clean, flagged = sanitize(node)
    key = list(node)[0]
    passed = flagged == want_flag and clean.get(key) == want_val
    ok &= passed
    print(("PASS" if passed else "FAIL"), name, "->", clean, "flagged=", flagged)
    repeated, repeated_flag = sanitize(clean)
    assert repeated == clean and repeated_flag is False, name + " 重复脱敏不稳定"
assert ok, "存在失败用例"
audit_path = Path("docs/大数据/艺康发票池/invoice_pool/explore/sensitive_audit.py")
audit_tree = ast.parse(audit_path.read_text(encoding="utf-8"))
audit_pattern = next(ast.literal_eval(statement.value) for statement in audit_tree.body
                     if isinstance(statement, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "J_PLAIN_KEYS"
                             for target in statement.targets))
for name, node, _, _ in cases:
    if g["re"].search(audit_pattern, json.dumps(node, ensure_ascii=False)):
        clean, _ = sanitize(node)
        assert not g["re"].search(audit_pattern, json.dumps(clean, ensure_ascii=False)), name
assert g["re"].search(audit_pattern, json.dumps({"xsfdh": "62111234*13812345678"}))
print("PASS 审计第五项本地正则对照：修复前命中，修复后无残留")
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import unicodedata

te_path = Path("docs/大数据/艺康发票池/invoice_pool/de/cstg/wf_b_te_standardize.py")
te_tree = ast.parse(te_path.read_text(encoding="utf-8"))
# 票种官方名称由 Notebook 运行时读 iih_ref_fplx；本地用建表脚本的同源种子还原
REFERENCE_DERIVED = {"TE_TYPE_NAMES", "TE_TYPE_MAP"}
pure_nodes = []
for statement in te_tree.body:
    if isinstance(statement, ast.FunctionDef) or (isinstance(statement, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id.startswith("TE_") and target.id not in REFERENCE_DERIVED
                    for target in statement.targets)):
        pure_nodes.append(statement)
    elif (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)
          and isinstance(statement.value.func, ast.Attribute)
          and isinstance(statement.value.func.value, ast.Name)
          and statement.value.func.value.id.startswith("TE_")
          and statement.value.func.value.id not in REFERENCE_DERIVED):
        pure_nodes.append(statement)
g.update(json=json, unicodedata=unicodedata, date=date, datetime=datetime,
         Decimal=Decimal, InvalidOperation=InvalidOperation, get_beijing_time=lambda: "20261106")
exec(compile(ast.Module(body=pure_nodes, type_ignores=[]), str(te_path), "exec"), g)
setup_tree = ast.parse(Path("docs/大数据/艺康发票池/invoice_pool/setup/create_tables.py").read_text(encoding="utf-8"))
seed = {}
for statement in setup_tree.body:
    if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "fplxs"
            for target in statement.targets):
        exec(compile(ast.Module(body=[statement], type_ignores=[]), "create_tables", "exec"), seed)
g["TE_TYPE_NAMES"] = dict(seed["fplxs"])
assert not g["te_unknown_rule_codes"](g["TE_TYPE_NAMES"])
g["TE_TYPE_MAP"] = g["te_type_map"](g["TE_TYPE_NAMES"])
normalize = g["normalize_te_invoice"]
base = dict(invoice_id="i1", report_header_id="h1", invoice_type="电子发票(普通发票)",
    invoice_category="增值税电子发票", invoice_number="26317000003839150807", invoice_code=None,
    invoice_date=date(2026, 10, 31), is_electronic=True, tax_rate="9%")
assert normalize(base)["invoice_key"] == base["invoice_number"]
nonvat = normalize(dict(base, invoice_type="定额发票", invoice_category="非增值税票据",
    invoice_number="00580926", invoice_unique_key="00580926", is_electronic=False))
assert nonvat["invoice_key"] is None
assert not {"INVOICE_KEY_MISSING", "SOURCE_KEY_DIFFERENCE"}.intersection(nonvat["quality_issues"])
bad_number = normalize(dict(base, invoice_number="BAD-NUMBER"))
assert bad_number["invoice_no"] is None and bad_number["invoice_key"] is None
assert {"INVOICE_NUMBER_FORMAT", "INVOICE_KEY_MISSING"}.issubset(bad_number["quality_issues"])
assert json.loads(bad_number["source_invoice"])["invoice_number"] == "BAD-NUMBER"
assert "INVOICE_KEY_MISSING" in normalize(dict(base, invoice_number=""))["quality_issues"]
assert "TYPE_CATEGORY_CONFLICT" in normalize(dict(base, invoice_category="非增值税票据"))["quality_issues"]
assert "SOURCE_KEY_DIFFERENCE" not in normalize(dict(base, invoice_unique_key=" 26317000003839150807 "))["quality_issues"]
assert "SOURCE_KEY_DIFFERENCE" in normalize(dict(base, invoice_unique_key="26317000003839150808"))["quality_issues"]
for value in (None, "", " \t"):
    assert g["te_rate"](value) is None
    assert "TAX_RATE_UNKNOWN" not in normalize(dict(base, tax_rate=value))["quality_issues"]
for value in (0, Decimal("0"), "0", "0%"):
    assert g["te_rate"](value) == "0"
assert g["te_rate"]("9") == "UNKNOWN" and g["te_rate"]("9%") == "0.09"
for value in ("电子发票", "增值税电子发票", "Sales Invoice", "浙江通用机打发票", ""):
    assert normalize(dict(base, invoice_type=value))["invoice_type_std"] == "UNKNOWN"
assert normalize(dict(base, invoice_type="江苏省车辆通行费通用(电子)发票", invoice_number="12345678",
    invoice_code="3200000000"))["fplx"] == "14"
# 20位数电号码且无发票代码时，传统票种名按参照表归一为数电票种（交叉证据：通行费发票→82）
assert normalize(dict(base, invoice_type="江苏省车辆通行费通用(电子)发票"))["fplx"] == "82"
assert normalize(dict(base, invoice_type="增值税电子普通发票"))["fplx"] == "82"
taxi = normalize(dict(base, invoice_type="河北通用机打发票(I) 出租车卷式", invoice_category="非增值税票据"))
assert taxi["invoice_type_std"] == "出租车票" and taxi["fplx"] is None
for invoice_type, expected_code in g["TE_TYPE_ALIASES"].items():
    mapped = normalize(dict(base, invoice_type=invoice_type, invoice_number="12345678", invoice_code="3200000000"))
    assert mapped["fplx"] == expected_code, invoice_type
    digital = normalize(dict(base, invoice_type=invoice_type))
    assert digital["fplx"] == g["TE_DIGITAL_EQUIVALENT"].get(expected_code, expected_code), invoice_type
for invoice_type, expected_type in g["TE_NON_VAT_MAP"].items():
    mapped = normalize(dict(base, invoice_type=invoice_type, invoice_category="非增值税票据"))
    assert mapped["invoice_type_std"] == expected_type and mapped["fplx"] is None, invoice_type
    assert "TYPE_UNKNOWN" not in mapped["quality_issues"], invoice_type
    assert "TYPE_CATEGORY_CONFLICT" in normalize(dict(base, invoice_type=invoice_type))["quality_issues"], invoice_type
for invoice_type in ("通行费电子发票", "通行费电子票据", "公路通行费电子票据汇总单", "Invoice"):
    assert normalize(dict(base, invoice_type=invoice_type))["invoice_type_std"] == "UNKNOWN", invoice_type
for invoice_type in ("铁路客票", "铁路电子客票", "电子发票(铁路电子客票)"):
    railway_source = dict(base, invoice_type=invoice_type, invoice_category="非增值税票据")
    railway = normalize(railway_source)
    assert railway["fplx"] == "51" and railway["invoice_category_std"] == "增值税电子发票"
    assert railway["invoice_key"] == base["invoice_number"]
    assert "TYPE_CATEGORY_CONFLICT" not in railway["quality_issues"]
    assert json.loads(railway["source_invoice"])["invoice_category"] == "非增值税票据"
    for number, invoice_code in (("Z402087262", None), ("12345678", None),
            ("0" * 20, None), (base["invoice_number"], "*")):
        old_railway = normalize(dict(railway_source, invoice_number=number, invoice_code=invoice_code))
        assert old_railway["invoice_category_std"] == "非增值税票据"
    paper_railway = normalize(dict(railway_source, invoice_category="增值税纸质发票"))
    assert paper_railway["invoice_category_std"] == "增值税纸质发票"
    false_electronic = normalize(dict(railway_source, is_electronic=False))
    assert "ELECTRONIC_FLAG_CONFLICT" in false_electronic["quality_issues"]
assert "TYPE_CATEGORY_CONFLICT" in normalize(dict(base, invoice_type="收费公路通行费电子票据"))["quality_issues"]
assert g["TE_CURRENCY_MAP"][g["te_token"]("China, Yuan Renminbi")] == "CNY"
legacy = normalize(dict(base, invoice_type="增值税普通发票", invoice_category="增值税纸质发票",
    invoice_code="012345678901", invoice_number="00580926", is_electronic=False))
assert legacy["invoice_key"] == "012345678901-00580926"
zero_payload = normalize(dict(base, insurance_fee=Decimal("0.00")))["source_invoice"]
assert json.loads(zero_payload)["insurance_fee"] == "0.00"
assert not g["te_sensitive_residual"](zero_payload)
for name, node, _, _ in cases:
    clean, _ = sanitize(node)
    assert not g["te_sensitive_residual"](json.dumps(clean, ensure_ascii=False)), name
assert g["te_sensitive_residual"](json.dumps({"traveler_id_no": "120225200005200813"}))
assert g["te_sensitive_residual"](json.dumps({"links": [{"comment": "联系13812345678"}]}))
assert g["te_sensitive_residual"](json.dumps({"buyer_tax_id": "330102199001015678"}))
assert not g["te_sensitive_residual"](json.dumps({"buyer_tax_id": "330102********5678"}))
print("PASS TE集中归一回归：键范围、非法号码、空/零税率、源键比较、旧映射、合法金额及残留检查")
excel_path = Path("docs/大数据/艺康发票池/invoice_pool/de/cstg/wf_d_excel_standardize.py")
excel_tree = ast.parse(excel_path.read_text(encoding="utf-8"))
excel_nodes = [statement for statement in excel_tree.body if isinstance(statement, ast.Assign)
    and any(isinstance(target, ast.Name) and target.id.startswith("EXCEL_") for target in statement.targets)]
exec(compile(ast.Module(body=excel_nodes, type_ignores=[]), str(excel_path), "exec"), g)


class TextFrame:
    def __init__(self, values):
        self.values = values

    def withColumns(self, columns):
        return TextFrame(dict(self.values, **{name: expression(self.values)
            for name, expression in columns.items()}))

    def withColumn(self, name, expression):
        return self.withColumns({name: expression})


class TextFunctions:
    @staticmethod
    def col(name):
        return name

    @staticmethod
    def udf(function, return_type):
        assert return_type == "string"
        return lambda name: lambda row: function(row[name])


shared_values = dict(invoice_identity_id="1234567890123456789012",
    seller_tax_id="330102199001015678", buyer_tax_id="913100006958274416",
    amount_total=Decimal("12.34"), tax_amount_total=Decimal("0.74"), total_amount=Decimal("13.08"),
    source_file="invoice-1234567890123456789012.xlsx", attribute_id="a1")
source_values = {
    ".srv.vw_invoice_query": dict(shared_values,
        remark="5/21日-6/20日\n订单号5503565764\n太仓市农村商业银行沙溪支行：1234567890123456789012",
        buyer_name="公司", seller_name="银行：1234567890123456789012"),
    ".srv.vw_invoice_line_query": dict(shared_values, goods_name="联系13812345678",
        goods_name_normalized="账号：1234567890123456789012", spec_model="规格 A"),
    ".cstg.invoice_business_attribute": dict(shared_values,
        attribute_value="银行：1234567890123456789012"),
}


class TextSpark:
    @staticmethod
    def table(name):
        return TextFrame(source_values[name.removeprefix("cdp_dev")])


g.update(F=TextFunctions, spark=TextSpark, CDP_CAT="cdp_dev", contract_select=lambda frame, _: frame)
projection_end = next(statement.lineno for statement in excel_tree.body
    if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name)
        and target.id == "selected_ids" for target in statement.targets))
source_nodes = [statement for statement in excel_tree.body if isinstance(statement, ast.Assign)
    and statement.lineno < projection_end
    and any(isinstance(target, ast.Name) and target.id in {"safe_text", "mask_tax_id", "headers", "lines", "attributes"}
        for target in statement.targets)]
exec(compile(ast.Module(body=source_nodes, type_ignores=[]), str(excel_path), "exec"), g)
for variable in ("headers", "lines", "attributes"):
    result = g[variable].values
    expected_shared = dict(shared_values, seller_tax_id="330102********5678") if variable == "headers" else shared_values
    assert all(result[name] == value for name, value in expected_shared.items()), variable
    assert all(result[name] == sanitize(value, "remark")[0] for name, value in result.items()
        if name not in shared_values), variable
assert g["headers"].values["seller_name"] == "银行：**********************"
assert g["lines"].values["goods_name"] == "联系***********"
assert g["attributes"].values["attribute_value"] == "银行：**********************"
assert g["EXCEL_NORMALIZATION_VERSION"] == "srv-history-v5"
for path in (excel_path, Path("docs/大数据/艺康发票池/invoice_pool/explore/excel_cstg_once.py")):
    compile(path.read_text(encoding="utf-8"), str(path), "exec")
print("PASS Excel实际来源投影：文本脱敏，身份/税号/金额/来源定位不变，v5及语法通过")
print("ALL PASS")
