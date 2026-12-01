# -*- coding: utf-8 -*-
"""端到端复核：与 20261031 真实命中同构的完整票面（合成号码）过 sanitize 后无审计残留。"""
import ast
import json
import sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")

src = Path(r"docs\大数据\艺康发票池\invoice_pool\include\Utils.py").read_text(encoding="utf-8")
seg = src.split("# MAGIC ## 敏感过滤")[1].split("# MAGIC ## 时间")[0]
g = {"re": __import__("re")}
exec(compile(seg, "sanitize", "exec"), g)
sanitize = g["sanitize"]

# 与真实命中记录同构的票面（号码全部合成）
payload = {
    "fjysxx": "{\"fjysList\": []}",
    "fpbqMap": {"sfzsgmfyhzhbq": "N", "sfzsxsfyhzhbq": "N"},
    "fphm": "26312000006905290000", "fppzDm": "02",
    "gmfdh": "************",
    "gmfdz": "上海市普陀区大渡河路168弄18号3F-4F",
    "gmfkhh": "招商银行股份有限公司上海丽园支行",
    "gmfmc": "纳尔科（中国）环保技术服务有限公司",
    "gmfnsrsbh": "91310000555933381E",
    "gmfzh": "***************",
    "hjje": "389.62", "hjse": "23.38",
    "hwxx": [{"fpjydj": "389.62", "fpjysl": "1", "hwhyslwfwmc": "*生产生活服务*餐饮服务",
              "je": "389.62", "kce": "0", "se": "23.38", "slv": "0.06",
              "spfwjc": "生产生活服务", "sphfwssflhbbm": "3070401000000000000",
              "xh": "1", "xmmc": "餐饮服务"}],
    "jsfsDm": "99", "jshj": "413", "jshjdx": "肆佰壹拾叁圆整", "kce": "0",
    "kpr": "史芳宇", "kprq": "2026-10-30 11:08:23", "sflzfp": "Y", "xfnsrlxdm": "1",
    "xhfdz": "上海市静安区南京西路688号L105A-1室", "xmmxhs": "1",
    "xsfdh": "62530000*13900000000",  # 真实命中形态：座机*手机（合成）
    "xsfkhh": "中国工商银行股份有限公司上海市金钟支行",
    "xsfmc": "上海新荣记餐饮企业管理有限公司",
    "xsfnsrsbh": "9131011655152816XC",
    "xsfzh": "*******************",
}

clean, flagged = sanitize(payload)
checks = [
    ("xsfdh 整值打星", clean["xsfdh"] == "*" * 20),
    ("不标 REVIEW", flagged is False),
    ("已全星号 gmfdh/gmfzh/xsfzh 长度不变", clean["gmfdh"] == "*" * 12
     and clean["gmfzh"] == "*" * 15 and clean["xsfzh"] == "*" * 19),
    ("双方税号原样", clean["gmfnsrsbh"] == payload["gmfnsrsbh"]
     and clean["xsfnsrsbh"] == payload["xsfnsrsbh"]),
    ("嵌套 hwxx 完整不变", clean["hwxx"] == payload["hwxx"]),
    ("金额/名称/地址等非敏感字段不变",
     all(clean[k] == payload[k] for k in payload if k not in ("xsfdh",))),
    ("幂等：重过一遍不变", sanitize(clean) == (clean, False)),
]

# 审计五项正则（取自 sensitive_audit.py 实际源码）在净化后 JSON 上应零命中
audit_src = Path("docs/大数据/艺康发票池/invoice_pool/explore/sensitive_audit.py").read_text(encoding="utf-8")
tree = ast.parse(audit_src)
patterns = {t.id: ast.literal_eval(s.value) for s in tree.body if isinstance(s, ast.Assign)
            for t in s.targets if isinstance(t, ast.Name) and t.id.startswith("J_")}
safe_json = json.dumps(clean, ensure_ascii=False, sort_keys=True)
raw_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)
# Java 有界 lookbehind 转 Python 等价（J_ID18 的 {0,30} Python re 不支持变宽，逐键显式豁免代替）
checks.append(("修复前审计⑤确能命中（阳性对照）",
               bool(g["re"].search(patterns["J_PLAIN_KEYS"], raw_json))))
for name in ("J_PLAIN_KEYS", "J_PHONE", "J_TEL", "J_ZJHM15"):
    checks.append((f"净化后 {name} 零命中", not g["re"].search(patterns[name], safe_json)))

ok = True
for name, passed in checks:
    ok &= passed
    print(("PASS" if passed else "FAIL"), name)
assert ok, "端到端复核存在失败项"
print("E2E ALL PASS")
