# -*- coding: utf-8 -*-
"""敏感过滤（WF-A 增量 / WF-F 定向共用）。

安全口径＝字段设计 06 页签：个人信息不采集；商业信息未获批前暂不落地。
"""
import re

DENY_KEYS = {"kpr", "fhrxm", "skrxm", "sfzjhm", "lkxm", "hzxm", "czrxm",
             "xsfdh", "xsfkhh", "xsfzh", "gmfdh", "gmfkhh", "gmfzh"}
ID_VALUE = re.compile(r"^\d{17}[\dXx]$|^\d{15}$")


def sanitize(node):
    """递归过滤：删除拒绝键；身份证形态的值置空并返回 flagged=True。"""
    if isinstance(node, dict):
        clean, flagged = {}, False
        for key, value in node.items():
            if key in DENY_KEYS:
                continue
            clean[key], hit = sanitize(value)
            flagged = flagged or hit
        return clean, flagged
    if isinstance(node, list):
        pairs = [sanitize(item) for item in node]
        return [value for value, _ in pairs], any(hit for _, hit in pairs)
    if isinstance(node, str) and ID_VALUE.fullmatch(node.strip()):
        return None, True
    return node, False
