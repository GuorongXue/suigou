# -*- coding: utf-8 -*-
"""生成《艺康发票池-乐企接口开发文档-V0.1.xlsx》：分层、表、字段明细、实测票面字段、敏感待确认。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = r"docs\大数据\艺康发票池\02-我方产出\艺康发票池-乐企采集开发文档-V1.0.xlsx"
DUMP = r"docs\大数据\艺康发票池\04-脚本\_gj_doc_dump.txt"
CENSUS = r"docs\大数据\艺康发票池\04-脚本\_field_census_20261029.csv"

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

# ── 01 开发说明 ──────────────────────────────────────────
sheet(wb, "01-开发说明", ["项", "内容"], [
    ("文档目的", "乐企采集链路开发交接：环境框架、分层与表、字段明细、敏感过滤口径、工作流规格、开发任务清单。"),
    ("运行环境", "Azure Databricks serverless（仅 Python/SQL，无集群环境变量，不可写自定义 spark.conf）；Unity Catalog：catalog=cdp_dev/cdp_prod，schema 暂全落 stg。"),
    ("代码框架", "invoice_pool/：include/Constants（常量池零拼接：CDP_CAT/STG_DB/*_TBL 独立常量）+ include/Utils（http_post_json/sanitize/get_beijing_time/merge_upsert）；逻辑本 %run 引入后先 spark.catalog.setCurrentCatalog(CDP_CAT)，读写表时自拼 f\"{STG_DB}.{XXX_TBL}\"。"),
    ("编码约定", "数据处理统一 PySpark/DeltaTable API，不写 SQL 语句；环境切换只改 Constants.ENV 一行；表名/库名只在 Constants 登记。"),
    ("目录结构", "include/（公共件）、setup/create_tables（建表+参照数据，幂等可重跑）、de/stg/wf_a_leqi_ingest（WF-A）、explore/（api_probe 接口探测、field_census 字段普查，只读不落表）。"),
    ("接口", "POST {LEQI_URL} · to=/customize/getIncreInvDownApply · 请求=sydwptbh/nsrsbh/gjrq/sjlx=1/fplx/packageno · sjl=gzip+base64 JSON · 超时 90s 覆盖冷启动实测 32.6s。"),
    ("关键口径", "fplx（查询票类）≠ fppzDm（票面票种代码）：实测 81→01、82→02、51→05；returncode 00=有数据/04=查无（正常空）/其他=失败待补偿；单日>2000 张分包，按首包 packagecount 循环；gmfnsrsbh 实测可为 null（主体归属需 gmfmc 兜底）。"),
    ("幂等键", "source_record_id = INC:{gjrq}:{nsrsbh}:{fplx}:{packageno}:{票内序号}，重跑 MERGE 覆盖；台账键 = nsrsbh+fplx+gjrq+packageno。"),
    ("实测依据", "普查 2026-10-29（14 主体×多日）：fplx 10=1张/51=99/81=73/82=1094，216 条字段路径；未见票类以 08 官方字典为准。"),
    ("运行步骤", "① 导入 invoice_pool/ 到 Workspace（.py 自动识别为 notebook）② 跑 setup/create_tables（建 4 表+14 主体+19 票类）③ 跑 de/stg/wf_a_leqi_ingest（widget gjrq 缺省 T-1）④ 验证：查台账 status 分布与 STG 记录数 ⑤ Workflows 建日调度。"),
    ("边界", ">2000 张多包未实测；%run 相对路径官方提示可能失败（备选绝对路径 /Workspace/...）；敏感字段保留范围待客户确认，确认后只改 Utils.DENY_KEYS。"),
    ("版本", "V1.0 · 2026-10-29 · 开发交接版"),
], [22, 110])

# ── 02 分层与表 ──────────────────────────────────────────
sheet(wb, "02-分层与表",
      ["层", "对象", "物理位置", "粒度", "业务键", "写入方", "状态"], [
    ("landing", "历史Excel等手工文件", "abfss://landing-zone@…/manual/invoice_intelligence_hub/initial_data", "文件", "-", "客户上传", "已有文件"),
    ("stg", "iih_stg_leqi_record", "cdp_{env}.stg", "一包一票一行（safe_payload 整包 JSON）", "source_record_id", "WF-A", "设计定稿，未建"),
    ("ops", "iih_ops_ingest_batch", "cdp_{env}.stg", "一包一行（success/empty/failed+重试计数）", "nsrsbh+fplx+gjrq+packageno", "WF-A", "设计定稿，未建"),
    ("ref", "iih_ref_org", "cdp_{env}.stg", "一主体一行（税号/CN码/平台编号/启用标记）", "nsrsbh", "setup 维护", "14 家数据就绪"),
    ("ref", "iih_ref_fplx", "cdp_{env}.stg", "一票类一行（19 类，名称待客户清单）", "fplx", "setup 维护", "代码就绪，名称待补"),
    ("cstg（后续）", "iih_cstg_leqi_invoice", "cdp_{env}.stg", "一票一行（safe_payload 解析拆列，19 类统一合并）", "fphm（候选）", "WF-B（待开发）", "依赖本次字段普查+客户确认"),
    ("dws（后续）", "iih_invoice_summary", "cdp_{env}.stg", "一票一行（D-13 唯一业务输出）", "invoice_key", "合并 Job（待开发）", "设计定稿"),
], [14, 28, 42, 44, 30, 16, 26])

# ── 03 STG 字段 ──────────────────────────────────────────
sheet(wb, "03-STG字段-iih_stg_leqi_record",
      ["#", "字段", "类型", "可空", "口径"], [
    (1, "source_record_id", "STRING", "N", "幂等键 INC:{gjrq}:{nsrsbh}:{fplx}:{packageno}:{票内序号}"),
    (2, "fetch_mode", "STRING", "N", "INCREMENTAL（增量）/ TARGETED（WF-F 定向，预留）"),
    (3, "nsrsbh", "STRING", "N", "查询主体税号（14 家之一）"),
    (4, "fplx", "STRING", "N", "查询票类（19 类）"),
    (5, "gjrq", "STRING", "Y", "归集日 yyyyMMdd"),
    (6, "packageno", "INT", "Y", "包号，从 1 起"),
    (7, "packagecount", "INT", "Y", "该组合总包数（首包返回）"),
    (8, "query_request_id", "STRING", "Y", "定向查询请求 ID（增量为 NULL）"),
    (9, "source_index", "INT", "N", "票在包内序号，从 1 起"),
    (10, "payload_schema", "STRING", "N", "报文版式标识 leqi-v2.017/incre-sjl"),
    (11, "safe_payload", "STRING", "N", "过滤后票面整包 JSON（字段全集见 06 页签；过滤口径待 07 页签客户确认）"),
    (12, "payload_hash", "STRING", "N", "safe_payload 的 SHA-256，变更检测"),
    (13, "ingest_batch_id", "STRING", "N", "批次号 WFA-{gjrq}-{8位随机}"),
    (14, "received_at", "TIMESTAMP", "N", "入库时间 UTC"),
    (15, "record_status", "STRING", "N", "READY / REVIEW（命中值形态过滤时标记）"),
    (16, "safe_error_code", "STRING", "Y", "REVIEW 原因码，如 ID_VALUE_MASKED"),
], [5, 22, 12, 7, 80])

# ── 04 台账字段 ──────────────────────────────────────────
sheet(wb, "04-台账字段-iih_ops_ingest_batch",
      ["#", "字段", "类型", "可空", "口径"], [
    (1, "nsrsbh", "STRING", "N", "业务键1：主体税号"),
    (2, "fplx", "STRING", "N", "业务键2：票类"),
    (3, "gjrq", "STRING", "N", "业务键3：归集日"),
    (4, "packageno", "INT", "N", "业务键4：包号（失败时记当前包，最小 1）"),
    (5, "status", "STRING", "N", "success / empty(returncode=04) / failed"),
    (6, "invoice_count", "INT", "N", "该包落 STG 票数"),
    (7, "retry_count", "INT", "N", "重跑次数，MERGE 命中时 +1"),
    (8, "last_attempt_at", "TIMESTAMP", "N", "最近一次尝试时间"),
    (9, "error_detail", "STRING", "Y", "仅异常类名，不含报文/敏感信息"),
], [5, 20, 12, 7, 70])

# ── 05 参照表字段 ────────────────────────────────────────
sheet(wb, "05-参照表字段",
      ["表", "#", "字段", "类型", "口径"], [
    ("iih_ref_org", 1, "nsrsbh", "STRING", "税号（主键），14 家，双源核对一致"),
    ("iih_ref_org", 2, "company_code", "STRING", "SAP Entity 码 CN10/CN12/…（客户《公司信息.xlsx》）"),
    ("iih_ref_org", 3, "org_name", "STRING", "主体名称"),
    ("iih_ref_org", 4, "sydwptbh", "STRING", "乐企使用单位平台编号（每税号一个）"),
    ("iih_ref_org", 5, "active_flag", "STRING", "Y=参与采集；首轮仅艺康中国 Y"),
    ("iih_ref_fplx", 1, "fplx", "STRING", "票类代码（主键），19 类"),
    ("iih_ref_fplx", 2, "fplx_name", "STRING", "官方名称（归集文档 V2.017 枚举，已回填 setup）"),
], [14, 5, 16, 10, 70])

# ── 06 票面字段实测 ──────────────────────────────────────
# (fplx, 路径, 中文名/判断, 示例形态, 敏感档, 处置建议)
# 敏感档：P=个人信息 B=商业信息 -=一般
TOP_8182 = [
    ("fphm", "发票号码", "26312000006753771586", "-", "保留"),
    ("kprq", "开票日期", "2026-10-26 09:17:11", "-", "保留"),
    ("fppzDm", "发票票种代码（≠fplx）", "01/02", "-", "保留"),
    ("sflzfp", "是否蓝字发票", "Y", "-", "保留"),
    ("xsfnsrsbh", "销售方纳税人识别号", "91310116MA1JAM3MXL", "-", "保留"),
    ("xsfmc", "销售方名称", "上海××生物科技有限公司", "-", "保留"),
    ("xhfdz", "销货方地址", "上海市松江区××路…", "B", "待客户确认"),
    ("xsfdh", "销售方电话", "（实测存在，当前未解析）", "B", "待客户确认"),
    ("xsfkhh", "销售方开户行", "（实测存在）", "B", "待客户确认"),
    ("xsfzh", "销售方账号", "（实测存在）", "B", "待客户确认"),
    ("gmfnsrsbh", "购买方税号（实测可为 null！主体归属需名称兜底）", "null", "-", "保留"),
    ("gmfmc", "购买方名称", "艺康（中国）投资有限公司", "-", "保留"),
    ("gmfkhh", "购买方开户行（仅81见）", "（实测存在）", "B", "待客户确认"),
    ("gmfzh", "购买方账号（仅81见）", "（实测存在）", "B", "待客户确认"),
    ("kpr", "开票人姓名", "姓名明文", "P", "建议不保留"),
    ("hjje", "合计金额", "4800", "-", "保留"),
    ("hjse", "合计税额", "432", "-", "保留"),
    ("jshj", "价税合计", "5232", "-", "保留"),
    ("jshjdx", "价税合计大写", "伍仟贰佰叁拾贰圆整", "-", "保留"),
    ("kce", "扣除额（官方 DECIMAL(18,2)，仅81见）", "0", "-", "保留"),
    ("jsfsDm", "结算方式（官方 T83#22，仅81见）", "99", "-", "保留"),
    ("bz", "备注（含PO号等，可能夹带自由文本）", "PO#5504635376", "-", "保留·关注"),
    ("xmmxhs", "项目明细行数", "1/2", "-", "保留"),
    ("xfnsrlxdm", "销方纳税人类型代码", "1", "-", "保留"),
    ("fjysxx", "附加要素信息", '{"fjysList": []}', "-", "保留·关注"),
    ("fpbqMap.sfzsgmfyhzhbq", "标签：是否展示购方银行账号（官方字典未列，接口包装层）", "Y/N", "-", "保留"),
    ("fpbqMap.sfzsxsfyhzhbq", "标签：是否展示销方银行账号（官方字典未列，接口包装层）", "Y/N", "-", "保留"),
]
HWXX = [
    ("hwxx[].xh", "明细序号", "1", "-", "保留"),
    ("hwxx[].xmmc", "项目名称", "18%天然除虫菊素热烟雾剂", "-", "保留"),
    ("hwxx[].spfwjc", "商品服务简称", "农药/供电", "-", "保留"),
    ("hwxx[].hwhyslwfwmc", "货物或应税劳务服务名称", "*农药*…", "-", "保留"),
    ("hwxx[].sphfwssflhbbm", "税收分类编码（19位）", "1070207020000000000", "-", "保留"),
    ("hwxx[].dw", "单位（81/82）", "升/千瓦时", "-", "保留"),
    ("hwxx[].fpjysl", "交易数量（81/82）", "12", "-", "保留"),
    ("hwxx[].fpjydj", "交易单价（81/82）", "400", "-", "保留"),
    ("hwxx[].slv", "税率（81/82 键名）", "0.09", "-", "保留"),
    ("hwxx[].sl1", "税率（51 键名，注意与 slv 不同）", "0.09", "-", "保留"),
    ("hwxx[].se", "税额", "432", "-", "保留"),
    ("hwxx[].je", "金额", "4800", "-", "保留"),
]
TOP_51_EXTRA = [
    ("sfwzzfp", "是否为纸质发票（官方 T102#2）", "N", "-", "保留"),
    ("tdyslxDm", "特定要素类型代码（21=铁路客票）", "21", "-", "保留"),
    ("sflzfpbz", "是否蓝字发票标志（51/61 键名，81/82 用 sflzfp）", "Y", "-", "保留"),
    ("spsl", "商品数量（官方 DECIMAL(18,4)）", "1", "-", "保留"),
]
TDYS = [
    ("tdys.fphm", "行程对应发票号码", "同 fphm", "-", "保留"),
    ("tdys.kprq", "开票日期", "2026-10-26 19:24:14", "-", "保留"),
    ("tdys.ywlxmc", "业务类型名称（官方 T102#3）", "0", "-", "保留"),
    ("tdys.cfz / tdys.cfzpy", "出发站/拼音", "天津南/Tianjinnan", "-", "保留"),
    ("tdys.ddz / tdys.ddzpy", "到达站/拼音", "上海/Shanghai", "-", "保留"),
    ("tdys.cccc", "车次", "G3", "-", "保留"),
    ("tdys.rq", "乘车日期", "2026-10-26", "-", "保留"),
    ("tdys.cfsj1", "出发时间", "07:25", "-", "保留"),
    ("tdys.xb1", "席别", "一等座", "-", "保留"),
    ("tdys.cx / tdys.xw", "车厢/席位号", "02车/05F号", "P?", "待客户确认（可定位个人行程）"),
    ("tdys.zfje", "支付金额", "982", "-", "保留"),
    ("tdys.ytje", "已退金额（官方 T102#17）", "0", "-", "保留"),
    ("tdys.yppj", "原票票价（官方 T102#18）", "0", "-", "保留"),
    ("tdys.dzkph", "电子客票号", "6680362086…", "P?", "待客户确认（个人出行凭证）"),
    ("tdys.zjhm", "乘客证件号码", "实测本次为 null，非 null 即身份证号", "P", "建议不保留"),
    ("tdys.xm", "乘客姓名", "姓名明文（实测漏出实例）", "P", "建议不保留"),
]
rows06 = []
for path, name, sample, lvl, act in TOP_8182:
    rows06.append(("81/82", path, name, sample, lvl, act, ""))
for path, name, sample, lvl, act in HWXX:
    rows06.append(("81/82/51", path, name, sample, lvl, act, ""))
for path, name, sample, lvl, act in TOP_51_EXTRA:
    rows06.append(("51", path, name, sample, lvl, act, ""))
for path, name, sample, lvl, act in TDYS:
    rows06.append(("51", path, name, sample, lvl, act, ""))
sheet(wb, "06-票面字段实测",
      ["票类", "字段路径", "中文名/判断（不确定处已标注）", "示例/形态", "敏感档", "处置建议", "客户确认结果"],
      rows06, [10, 26, 44, 30, 8, 22, 18])

# ── 07 敏感过滤口径（客户 2026-10-29 确认版）────────
sheet(wb, "07-敏感过滤口径",
      ["#", "规则", "范围", "处置", "说明"], [
    (1, "客户确认总口径", "全部", "-", "敏感字段=个人身份证号、个人经纬度定位地址、手机号、银行卡信息；乐企接口中除身份证号外均非敏感（姓名/电话/企业账户/地址/车牌等全部保留）"),
    (2, "已知身份证键（zjhm/sfzjhm）", "51 tdys / 82 旅客运输", "明文（18/15 位）置 NULL，不标 REVIEW（预期内过滤）", "ID_KEYS；增量采集逐票处理"),
    (3, "带 * 脱敏值", "全部", "保留不处理（客户明确）", "不命中纯数字正则，自然放行"),
    (4, "18 位明文身份证值形态兜底", "全部未知键", "置 NULL + record_status=REVIEW 待核", "含出生日期段合法性校验（防 18 位纯数字税号误杀，实证 913100006958274416）"),
    (5, "15 位形态仅限身份证键", "ID_KEYS 内", "置 NULL", "老证已绝迹而 15 位账号常见（实证 xsfzh=110930770810101 曾误伤），不全局拦"),
    (6, "税号类键跳过值检", "nsrsbh/sbh 结尾键", "不做值形态判断", "双保险"),
    (7, "自由文本内嵌号码打码（客户第二轮确认）", "备注 bz / Excel备注列", "内嵌完整身份证/手机号/银行卡号→子串打码（*），其余文本（PO 号等）保留；带 * 已脱敏不处理", "银行卡 13-19 位须过 Luhn 校验才打码（防订单号误伤，实测 16 位订单号保留）；手机号 1[3-9]+10 位边界匹配"),
    (8, "DENY_KEYS", "全部", "当前空集", "结构保留，将来口径收紧只改此处"),
    (9, "历史数据恢复", "20261027/28 两归集日", "旧口径曾删姓名/电话/账户等 → 同 gjrq 重跑 WF-A 用新口径覆盖恢复", "MERGE 幂等；CSTG 已跑过的也需重跑"),
], [5, 30, 22, 44, 60])

import os
os.makedirs(os.path.dirname(OUT), exist_ok=True)

# ── 08 官方字段字典（解析归集文档 dump 的 14 张表）──
TABLE_MAP = {  # 表号 -> (报文版式章节, 适用fplx)
    "T83": ("1.数字化电子发票增值税发票", "81/82/85/86"),
    "T90": ("2.增值税发票", "01/02/04/08/10"),
    "T92": ("3.增值税普通发票（卷式）", "11"),
    "T94": ("4.增值税普通发票（通行费）", "14"),
    "T96": ("5.机动车销售统一发票", "03"),
    "T98": ("6.二手车销售统一发票", "15"),
    "T100": ("7.航空运输客票电子行程单", "61"),
    "T102": ("8.铁路电子客票", "51"),
    "T104": ("9.增值税代扣代缴完税凭证", "非19票类"),
    "T106": ("10.消费税代扣代缴完税凭证", "非19票类"),
    "T108": ("11.增值税海关缴款书", "非19票类"),
    "T110": ("12.数电-机动车销售统一发票", "83/87（待核对）"),
    "T112": ("13.数电-二手车销售统一发票", "84/88（待核对）"),
    "T114": ("海关缴款书附表", "非19票类"),
}
rows08 = []
for line in open(DUMP, encoding="utf-8"):
    tid, _, body = line.partition(": ")
    if tid not in TABLE_MAP:
        continue
    cells = [c.strip() for c in body.split(" | ")]
    if not cells or cells[0] in ("序号", "") or not cells[0][0].isdigit():
        continue
    section, fplx = TABLE_MAP[tid]
    rows08.append((section, fplx, *(cells + [""] * 7)[:7]))
sheet(wb, "08-官方字段字典",
      ["报文版式", "适用fplx", "序号", "数据项名称", "标识符", "可空", "类型", "长度", "备注"],
      rows08, [26, 16, 6, 30, 22, 6, 10, 8, 60])
print(f"官方字段字典 {len(rows08)} 行")

# ── 09 字段普查实测（全量 CSV，2026-10-29 跑 14 主体）──
import csv
with open(CENSUS, encoding="utf-8-sig") as f:
    census_rows = [tuple(r) for r in csv.reader(f)][1:]
sheet(wb, "09-字段普查实测",
      ["fplx", "字段路径", "出现次数", "票样本数", "值类型", "样例（内部确认用，勿外发）", "敏感嫌疑（自动标记）"],
      census_rows, [8, 34, 10, 10, 10, 56, 22])
print(f"普查实测 {len(census_rows)} 行")

# ── 10 工作流规格 ────────────────────
sheet(wb, "10-工作流规格",
      ["工作流", "触发", "输入", "处理", "输出", "幂等/失败处置", "状态"], [
    ("WF-A 乐企增量采集", "每日调度，widget gjrq 缺省 T-1", "ref_org(active=Y)×ref_fplx 矩阵", "按包取数→内存解码→sanitize 过滤→MERGE STG", "iih_stg_leqi_record + 包级台账", "幂等键 INC:…；单组合失败不阻塞，结束汇总 raise；7 天窗口重跑补偿", "代码就绪，待正式落库"),
    ("WF-D 历史文件接入", "手工/一次性", "INITIAL_DATA_DIR 下 Excel 文件", "登记→逐 Sheet 逐行解析→过滤→对账", "iih_stg_excel_record + 文件台账", "文件/Sheet/行定位作幂等键；行数对账不符标异常", "待开发"),
    ("WF-B 统一加工", "各源就绪后统一错峰入口", "STG 安全定位/范围", "限定本批→来源标准化→同票整合→验真/适用税检→发布", "CSTG 三表 → DWD 三粒度 → 核心 iih_invoice_summary", "单运行排队；失败范围回受控入口；唯一创建核心的入口", "待开发"),
    ("WF-C 占用判断提交", "B 完成核验后的执行窗口", "业务端候选清单（含调用方/单据）", "当前轨道与占用复核→条件更新", "核心占用字段 + iih_occupy_result 留痕", "逐票返回成功/冲突；允许部分成功；不跨表原子事务", "待开发"),
    ("WF-E 对账补偿", "周期/手工", "台账 failed/缺口范围", "按原范围重跑原受控入口", "同各入口输出", "不绕过 B/C；不重复计数", "待开发"),
    ("WF-F 定向查询", "业务端查无后调用", "票种+必要要素（日期/代码号码等）", "调乐企查验→解析过滤→入 STG(fetch_mode=TARGETED)", "STG 记录→交 B 定向加工", "不自动占用、不插核心；完成后业务端重新预查", "待开发（要素契约见查验文档 V1.023）"),
], [16, 22, 26, 40, 34, 40, 20])

# ── 11 开发任务清单 ────────────────────
sheet(wb, "11-开发任务清单",
      ["#", "任务", "依赖", "交付物", "验收标准"], [
    (1, "setup 建表与参照数据", "无", "4 张表 + 14 主体 + 19 票类", "重跑幂等；ref_org 14 行含 company_code/sydwptbh"),
    (2, "WF-A 正式落库 + 日调度", "#1", "Workflows Job（gjrq 缺省 T-1）", "连跑 3 日：台账无 failed；STG 记录数与台账 invoice_count 一致；重跑不增重复"),
    (3, "WF-D 历史 Excel 导入", "#1", "导入 notebook + 文件台账", "行数与源文件对账一致；重跑幂等；敏感列同口径过滤"),
    (4, "WF-B 统一加工（核心）", "#2/#3；税检规则表待客户", "CSTG/DWD/核心表 + 加工 notebook", "同票归并不重复计金额；重跑同范围结果一致；核心一票一行"),
    (5, "验真处理", "#4；查验要素契约待确认", "验真状态写核心", "验真结果/时间/依据可追溯"),
    (6, "WF-C 占用、查重", "#4", "占用更新 + iih_occupy_result", "逐票结果返回；冲突不覆盖；动作留痕可关联"),
    (7, "14 项合规检查", "#4；税率对照表待客户", "分轨税检分项写核心", "分项结果+原因可追溯；规则通过≠承重认证"),
    (8, "对外查询视图 + 编排日志", "#4/#6", "授权视图 + 调度链", "业务端只读核心；B 完成后才进 C 窗口"),
], [5, 26, 26, 32, 60])

# ── 12 返回码表（官方附件二）────────────────────
sheet(wb, "12-返回码表",
      ["代码", "官方名称", "官方备注", "WF-A 处置"], [
    ("00", "成功", "", "解码落 STG，台账 success；00 但 sjl 空视为异常落 failed"),
    ("01", "参数校验异常", "如发票号码数据项为空、开票日期格式不正确等", "落 failed；排查请求拼装，不盲重试"),
    ("03", "拒绝处理", "如当前企业未授权、当前属期已锁定无法进行抵扣勾选等", "落 failed；授权类问题找客户确认主体开通状态"),
    ("04", "查无数据", "如当前传入的 pclsh 不存在", "正常空，台账 empty，不重试"),
    ("09", "系统处理异常", "如获取税款所属期失败", "落 failed，窗口重跑补偿"),
    ("10", "数据处理中", "建议间隔 3-5 分钟再来查询", "当前按 failed 入台账由窗口重跑覆盖；若高频出现再加延时重试，不提前过设计"),
    ("11", "当前企业无资格办理此业务", "", "落 failed；找客户确认主体乐企开通范围"),
    ("99", "系统级异常", "", "落 failed，窗口重跑补偿"),
], [8, 24, 50, 60])

# ── 13 接口→STG 字段映射 ────────────────────
sheet(wb, "13-接口到STG映射",
      ["#", "STG 字段", "来源", "取数/生成方式", "含义与操作"], [
    (1, "source_record_id", "程序生成", 'f"INC:{gjrq}:{nsrsbh}:{fplx}:{packageno}:{票内序号}"', "幂等键；重跑同包 MERGE 覆盖同键"),
    (2, "fetch_mode", "程序常量", "增量固定 INCREMENTAL；WF-F 定向写 TARGETED", "区分获取模式，A/F 共用本表"),
    (3, "nsrsbh", "请求参数回填", "矩阵循环当前税号（ref_org active=Y）", "查询主体税号，非票面购方税号"),
    (4, "fplx", "请求参数回填", "矩阵循环当前票类（ref_fplx 19 类）", "查询票类，≠票面 fppzDm"),
    (5, "gjrq", "请求参数回填", "widget 参数，缺省北京时间 T-1", "归集日 yyyyMMdd；接口支持当天~前 7 天"),
    (6, "packageno", "请求参数回填", "从 1 递增至 packagecount", "包号；循环控制见 fetch_combo"),
    (7, "packagecount", "响应 Data.packagecount", "int(result.packagecount or packageno)", "总包数，首包返回；单日>2000 张分包"),
    (8, "query_request_id", "程序生成", "增量固定 NULL；WF-F 填定向请求 ID", "定向查询关联键（预留）"),
    (9, "source_index", "程序生成", "解码后数组下标，从 1 起", "票在包内序号，幂等键组成部分"),
    (10, "payload_schema", "程序常量", "leqi-v2.017/incre-sjl", "报文版式标识，接口升版时区分新旧结构"),
    (11, "safe_payload", "响应 Data.sjl", "base64 解码 → gzip 解压 → JSON 数组 → 逐票 sanitize 过滤 → json.dumps(sort_keys)", "过滤后票面整包 JSON；原始 sjl 仅内存解码不落盘；字段全集见 09 页签"),
    (12, "payload_hash", "程序生成", "sha256(safe_payload)", "变更检测；同票重到内容是否变化"),
    (13, "ingest_batch_id", "程序生成", 'f"WFA-{gjrq}-{uuid8位}"', "批次号，一次运行一个"),
    (14, "received_at", "程序生成", "datetime.now(UTC)", "入库时间（UTC，serverless 会话时区缺省 UTC）"),
    (15, "record_status", "程序生成", "sanitize 命中值形态过滤→REVIEW，否则 READY", "REVIEW 票不进下游自动加工，人工复核后放行"),
    (16, "safe_error_code", "程序生成", "命中时 ID_VALUE_MASKED，否则 NULL", "REVIEW 原因码"),
], [5, 20, 22, 52, 60])

# ── 14 STG→CSTG 字段映射（跨票类归一）────────────────────
sheet(wb, "14-STG到CSTG映射",
      ["#", "CSTG 目标列", "类型", "含义", "来源（safe_payload JSON 路径，按票类）", "取数操作", "备注"], [
    (1, "invoice_no", "STRING", "发票号码", "全票类 $.fphm（数电 20 位 / 传统 8 位）", "get_json_object → trim", "必填；传统票需与 fpdm 联合唯一"),
    (2, "fpdm", "STRING", "发票代码（传统票）", "10/04/11 等传统票 $.fpdm；数电票无此键", "get_json_object，缺失→NULL", "数电票恒 NULL"),
    (3, "fppz_dm", "STRING", "发票票种代码", "数电 $.fppzDm；10 类无此键", "取值；缺失时按 fplx 映射表兑底", "fplx≠fppzDm，两列都留"),
    (4, "fplx", "STRING", "查询票类", "STG 列直取（非 payload）", "col", ""),
    (5, "tdyslx_dm", "STRING", "特定要素类型代码", "$.tdyslxDm（51=21 铁路；81/82 偶发 04/09 等）", "取值，缺失→NULL", "决定 ext 集合解析分支"),
    (6, "kprq", "TIMESTAMP", "开票日期", "$.kprq", "to_timestamp 'yyyy-MM-dd HH:mm:ss'", ""),
    (7, "is_blue", "STRING", "是否蓝字票 Y/N", "81/82 $.sflzfp；51/61 $.sflzfpbz", "coalesce 两键", "10 类无直接键（kjlx 含义待核），暂 NULL 待确认"),
    (8, "red_blue_ref", "STRING", "红字对应蓝票号码", "$.kjhzfpdydlzfphm", "取值，缺失→NULL", "红冲关联用"),
    (9, "seller_nsrsbh", "STRING", "销方税号", "数电 $.xsfnsrsbh；10 类 $.xsfsbh", "coalesce 两键 → trim", "键名跨票类不同，普查实证"),
    (10, "seller_name", "STRING", "销方名称", "全票类 $.xsfmc", "取值", ""),
    (11, "buyer_nsrsbh", "STRING", "购方税号", "数电 $.gmfnsrsbh；10 类 $.gmfsbh", "coalesce 两键", "实测可为 null！主体归属需 buyer_name 兑底"),
    (12, "buyer_name", "STRING", "购方名称", "全票类 $.gmfmc", "取值", "14 主体归属兼容全角/括号差异（实测艺康(中国)两种写法）"),
    (13, "amount", "DECIMAL(18,2)", "合计金额（不含税）", "数电 $.hjje；10 类 $.je", "coalesce → cast DECIMAL", "接口返回字符串，必须显式 cast"),
    (14, "tax", "DECIMAL(18,2)", "合计税额", "数电 $.hjse；10 类 $.se", "coalesce → cast", ""),
    (15, "total", "DECIMAL(18,2)", "价税合计", "全票类 $.jshj", "cast", "校验 amount+tax=total，不符标异常不阻断"),
    (16, "remark", "STRING", "备注（含 PO 号等自由文本）", "$.bz", "取值", "后续 PO 匹配的重要来源，保留原文"),
    (17, "items", "ARRAY<STRUCT>", "商品服务明细集合", "$.hwxx[]；键名归一：数电 xmmc/fpjydj/fpjysl/slv(或51 sl1)/sphfwssflhbbm ↔ 10 类 mc/dj/sl/slv/spbm", "from_json → transform 逐键 coalesce 封装统一 STRUCT(xh,name,spec,unit,qty,price,rate,amount,tax,tax_code,kce)", "金额字段 cast；不展开成多行（DWD 再拆）"),
    (18, "ext_json", "STRING(JSON)", "特定要素集合", "按存在性收集：$.tdys（铁路）/$.lkysfwtdysList（旅客运输）/$.cpyfpmxbList（成品油）/$.bdcjyzltdysList（不动产）/$.txftdysList（通行费）/$.hwysfwtdysList（货运）/$.fjysxx/$.fpbqMap", '封装 [{"type":"tdys","data":{…}},…] JSON 字符串', "已经 sanitize 过滤；不展开，DWD iih_invoice_ext 再按类型拆"),
    (19, "source_record_id", "STRING", "来源定位", "STG 列直取", "col", "回溯 STG 唯一键"),
    (20, "gjrq / fetch_mode / query_nsrsbh", "STRING", "归集日/获取模式/查询主体", "STG 列直取（nsrsbh 改名 query_nsrsbh 避免与票面购方混淆）", "col", ""),
    (21, "payload_hash / ingest_batch_id", "STRING", "内容指纹/批次", "STG 列直取", "col", "同票重到变更检测"),
    (22, "cstg_loaded_at", "TIMESTAMP", "加工时间", "程序生成", "current_timestamp()", ""),
], [5, 26, 14, 24, 60, 52, 44])

wb.save(OUT)
print("saved:", OUT)

# 回读验证
from openpyxl import load_workbook
rb = load_workbook(OUT)
print("sheets:", rb.sheetnames)
for name in rb.sheetnames:
    ws = rb[name]
    print(f"  {name}: {ws.max_row-1} 行")
assert rb["06-票面字段实测"].max_row - 1 == len(rows06)
print("VERIFY OK")
