# -*- coding: utf-8 -*-
"""本地验证审计扫描正则的命中/排除行为。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
import regex as re  # Java 有界变宽 lookbehind 的本地等价（标准 re 不支持）

J_ID18 = (r'(?<!\d)(?<!"xsfzh": ")(?<!"gmfzh": ")(?<!"[\w]{0,30}sbh": ")'
          r'\d{6}(19|20)\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)')
J_ZJHM15 = r'"\w*zjhm": "\d{15}"'
J_PHONE = r'(?<!\d)1[3-9]\d{9}(?!\d)'

cases = [
    ("税号18位纯数字不命中", J_ID18, '"gmfnsrsbh": "913100006958274416"', False),
    ("20位票号不命中", J_ID18, '"fphm": "26312000006753771586"', False),
    ("25位客票号不命中", J_ID18, '"dzkph": "1601073086102796736822026"', False),
    ("明文身份证整值命中", J_ID18, '"note": "120225200005200813"', True),
    ("备注内嵌身份证命中", J_ID18, '"bz": "PO#123 身份证120225200005200813"', True),
    ("带*脱敏不命中", J_ID18, '"zjhm": "120225********0813"', False),
    ("xsfzh豁免账号18位不命中(客户口径保留)", J_ID18, '"xsfzh": "622848198703154217"', False),
    ("gmfzh豁免同理", J_ID18, '"gmfzh": "622848198703154217"', False),
    ("非豁免键18位仍命中", J_ID18, '"note": "622848198703154217"', True),
    ("xsfnsrsbh自然人代开税号不命中(20261029实测)", J_ID18, '"xsfnsrsbh": "210505198811052222"', False),
    ("xsfnsrsbh个体户税号(身份证+后缀)不命中", J_ID18, '"xsfnsrsbh": "370902198105113216J0"', False),
    ("gmfnsrsbh同豁免", J_ID18, '"gmfnsrsbh": "210505198811052222"', False),
    ("dkXsfsbh代开销方识别号(20261102实测)不命中", J_ID18, '"dkXsfsbh": "372301198703154217"', False),
    ("zjhm15位明文命中", J_ZJHM15, '"zjhm": "110105900101123"', True),
    ("hzsfzjhm后缀键15位命中", J_ZJHM15, '"hzsfzjhm": "110105900101123"', True),
    ("zjhm置NULL不命中", J_ZJHM15, '"zjhm": null', False),
    ("备注手机号命中", J_PHONE, '"bz": "联系13812345678"', True),
    ("企业400电话不命中", J_PHONE, '"xsfdh": "4009107107"', False),
    ("座机不命中", J_PHONE, '"gmfdh": "021-61832500"', False),
]
ok = True
for name, pat, text, want in cases:
    got = bool(re.search(pat, text))
    ok &= got == want
    print("PASS" if got == want else "FAIL", name)
assert ok
print("ALL PASS")
