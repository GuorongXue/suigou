# -*- coding: utf-8 -*-
"""生成《艺康发票池-乐企T&E字段对照-V1.0.xlsx》：乐企票面字段 × T&E r_invoice 的 gap 分析。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-乐企T&E字段对照-V1.1.xlsx"

HDR_FILL = PatternFill("solid", fgColor="1F4E79")
HDR_FONT = Font(bold=True, color="FFFFFF")
WRAP = Alignment(vertical="top", wrap_text=True)


def sheet(wb, title, headers, rows, widths):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HDR_FILL, HDR_FONT
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = WRAP
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


wb = Workbook()
wb.remove(wb.active)

# ── 01 说明 ──
sheet(wb, "01-说明", ["项", "内容"], [
    ("目的", "按客户要求核对：乐企接口票面字段在 T&E（r_invoice v4.4）中的对应情况，缺失项供客户评估 T&E 能否补充。"),
    ("对照基准", "乐企侧=归集文档 V2.017 官方字段字典 + 2026-10-29 字段普查实测（2511 张）；T&E 侧=《DBR_T&E表结构字典_job_v4.4》r_invoice（实际表名带 te_ 前缀：cdp_{env}.stg.te_r_invoice）+ 2026-10-30 dev/prod 双环境数据探查（prod 11849 张/dev 8808 张）。"),
    ("匹配分级", "✓直接对应｜△近似对应（合一字段/名称与代码/精度差异，可转换）｜✗缺失。"),
    ("缺失处置分级", "A=建议 T&E 补充（OCR 可识别且发票池无替代来源）；B=发票池可由乐企侧同票数据合并补齐（14 主体抬头的增值税票乐企都会采到，T&E 无需补）；C=结构性限制，需方案层面处理。"),
    ("核心结论 1", "多数票头字段两边对应良好（号码/代码/日期/买卖方/金额/备注/开票人等）；身份证号 T&E 绝大多数已脱敏（实测 prod 1194/1195 带*），但存在少量明文漏网（prod 1 条/dev 7 条，已反馈），发票池入库按敏感规则兑底置空。"),
    ("核心结论 2", "最关键缺失=税收分类编码 sphfwssflhbbm（14 项合规检查核心输入）：建议优先确认 T&E 的 OCR 能否识别补充（A 级）；无法补充时增值税票可由乐企侧合并补齐（B），但乐企覆盖不到的票（非 14 主体抬头/出租车/定额票等非增值税票，prod 实测占 17.6%）将无税收分类编码。"),
    ("核心结论 3（实测更新）", "生产实测商品明细级字段仅 43/11849（0.4%）有值（dev 39%）——T&E 实际提供票头级数据，“单组存首行还是汇总”问题在生产上近乎无意义；明细完整性以乐企侧为准（实测 81 类 112 票 846 明细行），已向 T&E 确认是否计划补全。"),
    ("版本", "V1.1 · 2026-10-30 · 按 dev/prod 双环境探查实测更新（表名前缀/脱敏漏网/明细实测/票种归一依据）"),
], [16, 120])

# ── 02 对照明细 ──
# (乐企字段, 中文, T&E 对应, 匹配, 说明, 处置)
ROWS = [
    # 票头
    ("fphm", "发票号码", "invoice_number", "✓", "8 位传统 / 20 位数电，两边一致", "-"),
    ("fpdm / zzfpDm", "发票代码", "invoice_code", "✓", "传统票 11/12 位；数电票两边均为空", "-"),
    ("fppzDm", "发票票种代码", "invoice_type / invoice_category", "△", "乐企为代码， T&E 为 OCR 原文；prod 实测 invoice_type 28.6% 为空且同义写法多（括号半全角/空格变体），invoice_category 空值率仅 0.08%", "B：发票池自建名称↔代码归一映射，按 invoice_category 兑底分流"),
    ("tdyslxDm", "特定要素类型代码", "invoice_type 近似", "△", "乐企为代码（21=铁路），T&E 以票种名称隐含", "B：同上映射"),
    ("kprq", "开票日期", "invoice_date", "△", "乐企含时分秒，T&E 仅 DATE", "B：精度以乐企为准；T&E 可不补"),
    ("sflzfp / sflzfpbz", "是否蓝字发票", "无", "✗", "红蓝票标志缺失，红冲票据无法从 T&E 判别；乐企两归集日实测已出现 17 张红字关联票，红冲场景真实存在", "A：建议补充（OCR 可识别红字发票字样）；增值税票可由乐企补齐（B）"),
    ("kjhzfpdydlzfphm", "红字对应蓝票号码", "无", "✗", "红冲关联键缺失", "同上"),
    ("xsfnsrsbh", "销方税号", "seller_tax_id", "✓", "", "-"),
    ("xsfmc", "销方名称", "seller_name", "✓", "", "-"),
    ("gmfnsrsbh", "购方税号", "buyer_tax_id", "✓", "乐企实测可为 null，两边都需名称兜底", "-"),
    ("gmfmc", "购方名称", "buyer_name", "✓", "", "-"),
    ("hjje", "合计金额", "subtotal_amount", "✓", "", "-"),
    ("hjse", "合计税额", "subtotal_tax_amount", "✓", "", "-"),
    ("jshj", "价税合计", "total_amount", "✓", "T&E 与费用行匹配核心字段", "-"),
    ("jshjdx", "价税合计大写", "total_amount_cn", "✓", "", "-"),
    ("bz", "备注", "remarks", "✓", "", "-"),
    ("kpr", "开票人", "drawer", "✓", "", "-"),
    ("fhrxm", "复核", "reviewer", "✓", "", "-"),
    ("skrxm", "收款人", "payee", "✓", "", "-"),
    ("xsfdh / xsfkhh / xsfzh / xhfdz", "销方电话/开户行/账号/地址", "seller_address_phone + seller_bank_account", "△", "T&E 为合一字段（地址;电话 / 开户行;账号）", "B：发票池解析拆分或保留原文"),
    ("gmfdh / gmfkhh / gmfzh / gmfdz", "购方电话/开户行/账号/地址", "buyer_address_phone + buyer_bank_account", "△", "同上合一", "同上"),
    ("kce", "扣除额（差额征税）", "无", "✗", "差额征税票的扣除额", "A：建议补充；增值税票可由乐企补齐（B）"),
    ("jsfsDm", "结算方式", "无", "✗", "", "B：乐企补齐；非增值税票无此概念"),
    ("xfnsrlxdm", "销方纳税人类型", "无", "✗", "", "B：乐企补齐"),
    ("xmmxhs", "项目明细行数", "无", "✗", "", "B：可由明细行数推导"),
    ("fjysxx", "附加要素信息", "无", "✗", "", "B：乐企补齐"),
    ("fpbqMap", "发票标签", "无", "✗", "接口包装层标签", "B：乐企补齐"),
    ("jym", "校验码（传统电票）", "check_code", "✓", "", "-"),
    # 明细
    ("hwxx［］（数组）", "商品明细多行", "item_name/spec/unit/qty/price/amount/tax_rate/tax（单组）", "✗", "结构性差异；prod 实测明细字段仅 0.4% 有值（dev 39%），T&E 实际提供票头级数据", "C：明细完整性以乐企侧为准；已向 T&E 确认是否计划补全"),
    ("hwxx[].sphfwssflhbbm", "税收分类编码（19 位）", "无", "✗", "14 项合规检查的核心输入字段", "A（最优先）：确认 OCR 能否识别补充；增值税票可由乐企补齐（B）；乐企覆盖不到的票将缺失"),
    ("hwxx[].xmmc", "项目名称", "item_name", "✓", "单行对应", "-"),
    ("hwxx[].ggxh", "规格型号", "specification_model", "✓", "", "-"),
    ("hwxx[].dw", "单位", "unit", "✓", "", "-"),
    ("hwxx[].fpjysl", "数量", "quantity", "✓", "", "-"),
    ("hwxx[].fpjydj", "单价", "unit_price", "✓", "", "-"),
    ("hwxx[].slv / sl1", "税率", "tax_rate", "△", "乐企为小数（0.09），T&E 为原始文本（9%/免税）", "B：发票池归一"),
    ("hwxx[].je / se", "行金额/税额", "amount_excluding_tax / tax_amount", "✓", "单行对应", "-"),
    ("hwxx[].kce", "行级扣除额", "无", "✗", "", "B：乐企补齐"),
    # 铁路特定要素
    ("tdys.xm", "乘客姓名", "traveler_name", "✓", "", "-"),
    ("tdys.zjhm", "身份证号", "traveler_id_no", "✓", "T&E 绝大多数已脱敏（实测 prod 1194/1195 带*），但存在明文漏网（prod 1/dev 7，已反馈 T&E 核实）；乐企侧明文已置空", "发票池入库按敏感规则兑底置空（traveler_id_no 纳入 ID 键处理）"),
    ("tdys.rq", "乘车日期", "travel_date", "✓", "", "-"),
    ("tdys.cfz / ddz", "出发/到达站", "departure / arrival", "✓", "", "-"),
    ("tdys.cccc", "车次", "transport_number", "✓", "航班号共用", "-"),
    ("tdys.cfsj1", "出发时间", "departure_time", "✓", "T&E 为原始文本（09:05开）", "-"),
    ("tdys.xb1", "席别", "seat_class", "✓", "", "-"),
    ("tdys.dzkph", "电子客票号", "e_ticket_number", "✓", "", "-"),
    ("tdys.zfje", "支付金额", "fare_amount", "✓", "", "-"),
    ("tdys.ytje", "已退金额", "无", "✗", "退票场景金额", "A：建议补充（退票对账需要）"),
    ("tdys.yppj", "原票票价", "无", "✗", "", "B：乐企补齐"),
    ("tdys.cx / xw", "车厢/席位号", "无", "✗", "seat_class 仅等级无车厢座位", "B：乐企补齐；报销核验一般不需要"),
    # 其他特定要素组
    ("lkysfwtdysList[]", "旅客运输要素（多行）", "traveler_* 单组", "△", "多出行人票 T&E 仅一组", "C：同明细行结构差异"),
    ("txftdysList[].cphm", "通行费车牌", "vehicle_number 近似", "△", "T&E vehicle_number 为出租车车号", "B：可共用"),
    ("cpyfpmxbList[]", "成品油交易明细", "无", "✗", "加油站交易流水要素", "B：乐企补齐；出租车加油票 T&E 场景少见"),
    ("bdcjyzltdysList[]", "不动产租赁要素", "无", "✗", "租赁地址/产权证号等", "B：乐企补齐；T&E 场景基本不出现"),
]
sheet(wb, "02-乐企到TE对照明细",
      ["乐企字段", "中文", "T&E 对应（r_invoice）", "匹配", "说明", "缺失处置建议"],
      ROWS, [26, 20, 34, 6, 52, 50])

# ── 03 缺失清单（给客户的 action 清单）──
sheet(wb, "03-缺失清单-请T&E评估",
      ["优先级", "字段", "中文", "为什么需要", "若 T&E 无法补充的替代方案"], [
    ("A1（最优先）", "sphfwssflhbbm", "税收分类编码（19 位，商品明细级）", "14 项合规检查的核心输入；增值税专票抵扣分类判定", "增值税票由乐企侧同票合并补齐；乐企覆盖不到的票（非 14 主体抬头、出租车/定额票等）将无法做分类相关检查"),
    ("A2", "sflzfp + kjhzfpdydlzfphm", "红蓝票标志 + 红字对应蓝票号", "红冲票据识别与关联，防止已红冲发票被报销/占用", "增值税票由乐企补齐；非增值税票保持无标志（风险项记录）"),
    ("A3", "kce", "扣除额（差额征税）", "差额征税票的税检口径", "乐企补齐"),
    ("A4", "ytje", "已退金额（铁路票）", "退票后实际金额对账", "乐企补齐（51 类票面有）"),
    ("B 级（无需 T&E 动）", "jsfsDm/xfnsrlxdm/fjysxx/fpbqMap/xmmxhs/yppj/cx/xw 等", "结算方式/销方类型/附加要素/标签/明细行数/原票票价/车厢席位", "完整票面信息", "发票池在同票合并时由乐企侧补齐，T&E 不需要补"),
    ("C 级（结构性）", "hwxx[] 多行明细", "商品明细多行结构", "多明细行票（实测 112 票 846 行）的完整明细", "T&E 保持单组字段；明细完整性以乐企侧为准，发票池合并方案处理；建议 T&E 至少确认单组字段存的是首行还是汇总"),
], [16, 30, 30, 50, 60])

# ── 04 T&E 特有字段（反向参考）──
sheet(wb, "04-TE特有字段",
      ["类别", "字段", "说明", "发票池处置"], [
    ("报销关联", "invoice_id / report_header_id / 费用行匹配表", "报销单↔发票关联链", "T&E 核心价值，CSTG TE 保留；占用判断的业务单据来源"),
    ("OCR 质量", "ocr_status / ocr_confidence", "解析状态与置信度", "保留；低置信度票可作人工复核信号"),
    ("票面凭证", "invoice_seal / supervision_seal / qr_code / receipt_stamp / password_area / machine_number", "各类章/二维码/密码区（OCR 文本）", "保留入 ext；乐企无对应（官方数据无需验章）"),
    ("非增值税票专属", "出租车组（vehicle_number/boarding_time/mileage 等）/ 定额手撕票（face_amount）/ 航空组（燃油附加/民航基金/保险费/承运人等）", "乐企覆盖不到的票种要素", "保留；这些票种只有 T&E 一个来源"),
    ("文件定位", "source_page / file_ref", "PDF 页码与存储路径", "保留，审计回溯用"),
    ("身份证脱敏", "traveler_id_no 绝大多数带*（prod 1194/1195）", "存在少量明文漏网（prod 1/dev 7），已反馈 T&E 核实", "入库按敏感规则兜底置空（traveler_id_no 纳入 ID 键处理）"),
], [14, 56, 50, 44])

import os
os.makedirs(os.path.dirname(OUT), exist_ok=True)
wb.save(OUT)
print("saved:", OUT)

from openpyxl import load_workbook
rb = load_workbook(OUT)
for name in rb.sheetnames:
    print(f"  {name}: {rb[name].max_row-1} 行")
print("VERIFY OK")
