# -*- coding: utf-8 -*-
"""生成《艺康发票池-整体架构简介-V1.0.docx》：客户版简要架构说明，配合 drawio 架构图阅读。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from docx import Document
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH

OUT = r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-整体架构简介-V1.0.docx"

doc = Document()
style = doc.styles["Normal"]
style.font.name = "等线"
style.font.size = Pt(10.5)
style.element.rPr.rFonts.set(
    __import__("docx.oxml.ns", fromlist=["qn"]).qn("w:eastAsia"), "等线")


def h(text, level):
    doc.add_heading(text, level=level)


def p(text):
    doc.add_paragraph(text)


def table(headers, rows, widths=None):
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = "Light Grid Accent 1"
    for i, x in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.text = x
        for r in cell.paragraphs[0].runs:
            r.bold = True
    for ri, row in enumerate(rows, 1):
        for ci, x in enumerate(row):
            t.rows[ri].cells[ci].text = str(x)
    doc.add_paragraph()


title = doc.add_heading("发票池平台 整体架构简介", level=0)
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
sub = doc.add_paragraph("V1.0 · 配合《整体架构与分层表字段详细设计-V1.0》架构图阅读")
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER

# ── 1 目标 ──
h("一、建设目标", 1)
p("发票池在 Azure Databricks / Unity Catalog 平台上集中管理进项发票：统一采集乐企增量发票、"
  "历史 Excel 存量发票与 T&E 票据，完成验真与合规检查后，形成一票一行的业务核心表，"
  "供采购与差旅两条业务线预查、占用与查重，避免同一张发票被重复使用。")
p("设计原则：对外一个完整核心（业务只读一张表），内部按职责分层（来源分开、事实统一）。")

# ── 2 数据来源 ──
h("二、数据来源", 1)
table(["来源", "接入方式", "说明"], [
    ("乐企增量接口", "每日 T+1 自动采集", "按归集日、票种、分包循环拉取 14 家主体的进项发票"),
    ("历史 Excel", "文件导入", "按 Entity/期间整理的存量发票文件，登记、解析、对账入池"),
    ("乐企单张查验", "按需定向查询", "业务端查无此票时按票种要素定向调用，不自动占用"),
    ("T&E 票据", "平台内源表交接", "差旅系统票据数据就绪后进入统一加工"),
    ("直采/间采", "预留", "未来沿用同一接入与加工合同，不提前建空表"),
])

# ── 3 分层 ──
h("三、数据分层", 1)
p("平台内按以下层次组织数据，各层职责单一、可独立重跑：")
table(["层", "职责", "代表对象"], [
    ("STG 安全暂存", "过滤后的原始记录，重跑起点；不保存未过滤原始报文", "乐企安全记录、Excel 安全行"),
    ("CSTG 来源整票", "各来源分别整理成标准票头+实际集合，保留来源定位", "乐企/历史 Excel/T&E 三张标准发票表"),
    ("DWD 统一事实", "同票归并后的三种粒度：票头、商品服务明细、业务要素；金额不重复计", "统一票头、明细、要素"),
    ("DWS 业务核心", "一票一行的唯一当前记录：票面、验真、分轨税检分项与原因、完成依据、当前占用", "发票核心表 iih_invoice_summary"),
])
p("同票身份处理：按票种、代码号码、购方核对同一张票，关键矛盾保留待核，不以最后到达的数据覆盖。")

# ── 4 工作流 ──
h("四、核心工作流", 1)
table(["工作流", "职责"], [
    ("WF-A 乐企增量采集", "每日拉取、解析、敏感过滤、安全写入暂存层，带包级台账与重跑补偿"),
    ("WF-D 历史文件接入", "文件登记、解析、过滤、与来源对账"),
    ("WF-B 统一加工（核心）", "限定本批范围 → 来源标准化 → 同票整合 → 验真与适用税检 → 发布业务核心；唯一创建核心记录的入口"),
    ("WF-C 占用判断与提交", "B 完成后执行；复核当前轨道与占用状态，条件更新核心，逐票返回结果，动作留痕"),
    ("WF-E 对账补偿", "固定缺口范围的受控补跑，只走原受控入口"),
    ("WF-F 定向查询", "业务端查无后按要素调用乐企查验，结果经同一主链加工，不自动占用"),
])
p("调度采用统一错峰编排：各来源只传安全定位与范围，经统一入口排队进入 B；"
  "B 实际完成并核验通过后才进入 C 的执行窗口，失败或未完成的范围按原范围回到受控入口补跑，不绕过主链。")

# ── 5 业务使用 ──
h("五、业务使用方式", 1)
table(["场景", "流程"], [
    ("预查", "业务端直接读取发票核心表筛选候选；预查结果是候选，不是锁定"),
    ("占用", "提交候选清单（含真实调用方与业务单据）→ WF-C 复核后条件占用，逐票返回成功/冲突"),
    ("查无", "按票种提供日期、代码号码等要素发起定向查询 → WF-F 入池加工后重新预查"),
])
p("验真或税检未完成的发票不进入占用；占用冲突不覆盖已有归属；占用动作全程留痕，当前状态与历史动作明确关联。")

# ── 6 安全 ──
h("六、数据安全口径", 1)
p("接口返回在进入平台前完成敏感过滤：开票人、乘客姓名、证件号码等个人信息按清单剔除，"
  "未过滤的原始报文不落盘、不入日志。敏感字段的保留范围以双方确认的《敏感字段确认单》为准，"
  "确认结果更新过滤清单后生效。")

# ── 7 现状 ──
h("七、当前进展与下一步", 1)
table(["事项", "状态"], [
    ("乐企增量接口联通与取数验证", "已完成（多主体多票种实测）"),
    ("全票种字段普查", "已完成（4 个票种有数、216 条字段路径）"),
    ("敏感字段确认", "清单已提交，待确认"),
    ("正式建表与每日采集上线", "待敏感字段确认后执行"),
    ("历史 Excel 导入、统一加工（B）、占用（C）", "按排期依次开发"),
])

doc.save(OUT)
print("saved:", OUT)

# 回读验证
from docx import Document as D2
rb = D2(OUT)
heads = [q.text for q in rb.paragraphs if q.style.name.startswith("Heading")]
print("headings:", heads)
print("tables:", len(rb.tables), "paras:", len(rb.paragraphs))
