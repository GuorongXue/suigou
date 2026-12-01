# -*- coding: utf-8 -*-
"""提取 drawio 架构图全部文本节点到报告文件。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
import re, html

raw = open(r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-整体架构与分层表字段详细设计-V1.0.drawio",
           encoding="utf-8").read()
vals = re.findall(r'value="([^"]+)"', raw)
seen = []
for v in vals:
    t = html.unescape(v)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if t and t not in seen:
        seen.append(t)
with open(r"docs\大数据\艺康发票池\04-脚本\_drawio_texts.txt", "w", encoding="utf-8") as f:
    f.write(f"bytes={len(raw)} texts={len(seen)}\n")
    for t in seen:
        f.write("- " + t + "\n")
print("written", len(seen))
