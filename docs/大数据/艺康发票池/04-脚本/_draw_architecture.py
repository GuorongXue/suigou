# -*- coding: utf-8 -*-
"""绘制发票池架构图 PNG（v1.1 对齐客户数仓分层），供 _build_design_xlsx.py 嵌入台账，也可独立重跑。"""
import os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG = os.path.join(ROOT, '02-我方产出', '艺康发票池-架构图.png')

NAVY = (31, 78, 121)
GRAY = (90, 98, 110)
PANEL = (245, 247, 250)
PANEL_BD = (213, 219, 227)
LAKE = (238, 244, 251)
CAP_FONT = None

def _fonts():
    return (ImageFont.truetype(r'C:\Windows\Fonts\msyhbd.ttc', 20),
            ImageFont.truetype(r'C:\Windows\Fonts\msyh.ttc', 15),
            ImageFont.truetype(r'C:\Windows\Fonts\msyhbd.ttc', 17))

def draw_architecture(path=PNG):
    W, H = 1760, 700
    img = Image.new('RGB', (W, H), 'white')
    d = ImageDraw.Draw(img)
    f_title, f_sub, f_cap = _fonts()

    def panel(x1, y1, x2, y2, caption, fill=PANEL):
        d.rounded_rectangle([x1, y1, x2, y2], 10, fill=fill, outline=PANEL_BD, width=2)
        d.text((x1 + 14, y1 + 10), caption, font=f_cap, fill=GRAY)

    def box(x, y, w, h, title, subs, fill='white'):
        d.rounded_rectangle([x, y, x + w, y + h], 8, fill=fill, outline=NAVY, width=2)
        ty = y + 12
        tw = d.textlength(title, font=f_title)
        d.text((x + (w - tw) / 2, ty), title, font=f_title, fill=NAVY)
        ty += 30
        for s in subs:
            sw = d.textlength(s, font=f_sub)
            d.text((x + (w - sw) / 2, ty), s, font=f_sub, fill=(70, 70, 70))
            ty += 22
        return (x, y, w, h)

    def arrow(p1, p2, color=(120, 140, 165)):
        d.line([p1, p2], fill=color, width=2)
        import math
        ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
        L, sp = 10, 0.42
        x2, y2 = p2
        d.polygon([(x2, y2),
                   (x2 - L * math.cos(ang - sp), y2 - L * math.sin(ang - sp)),
                   (x2 - L * math.cos(ang + sp), y2 - L * math.sin(ang + sp))], fill=color)

    def right(b):  x, y, w, h = b; return (x + w, y + h / 2)
    def left(b):   x, y, w, h = b; return (x, y + h / 2)
    def top(b):    x, y, w, h = b; return (x + w / 2, y)
    def bottom(b): x, y, w, h = b; return (x + w / 2, y + h)

    def route(points):
        d.line(points[:-1], fill=(120, 140, 165), width=2)
        arrow(points[-2], points[-1])

    # 分区面板
    panel(30, 60, 270, 650, '数据来源')
    panel(300, 60, 540, 520, '采集层（解耦·可独立部署）')
    panel(570, 60, 1480, 650, 'Databricks Lakehouse（cdp catalog · FINANCE 域）', fill=LAKE)
    panel(1000, 95, 1465, 255, '池能力（批处理 ×2/天）', fill=(252, 250, 242))
    panel(1510, 60, 1730, 520, '上游消费（视图）')

    # 来源
    s1 = box(50, 100, 200, 100, '历史 Excel', ['3年存量·10 Entity', '多文件×多组 sheet'])
    s2 = box(50, 230, 200, 100, '乐企增量 API', ['邮链 redirect', '14税号×票种×日'])
    s3 = box(50, 360, 200, 100, '业务系统数据', ['T&E 票面五要素', '直采/间采/T&E 占用状态'])
    s4 = box(50, 490, 200, 100, '参考数据', ['机构/税率字典', '规则/码表'])
    # 采集
    a1 = box(320, 100, 200, 100, 'Excel 登记+校验', ['ops_file_registry', 'sha256 对账'])
    a2 = box(320, 230, 200, 100, '增量采集器', ['分包断点续跑', 'gzip+base64 解码'])
    a3 = box(320, 360, 200, 100, '业务源取数', ['票面 / 占用与释放', '状态及时间字段待映射'])
    # Lakehouse 链
    l1 = box(600, 330, 150, 130, 'landing-zone', ['Blob 文件区', '原始文件/JSON 包', '不建 Delta 表'])
    l2 = box(780, 330, 150, 130, 'stg 贴源', ['COPY INTO', 'append-only', '按来源系统'])
    l3 = box(960, 330, 150, 130, 'cstg 标准化', ['字段统一', '状态拉链', 'AttrHash'])
    l4 = box(1140, 330, 150, 130, 'dwd 域整合', ['统一发票模型', 'inv_key MERGE', 'Current Version'])
    l5 = box(1320, 330, 150, 130, 'dws 服务层', ['池视图·占用台账', '合规结果·验真结果'])
    # 能力
    c1 = box(1015, 135, 140, 95, '查重/验真', ['池内+单张补查'])
    c2 = box(1170, 135, 140, 95, '占用快照', ['任务时点查询', '源状态+更新时间'])
    c3 = box(1325, 135, 140, 95, '14项合规检查', ['规则表驱动'])
    # 消费
    u1 = box(1530, 145, 160, 80, '直采', [])
    u2 = box(1530, 285, 160, 80, '间采', [])
    u3 = box(1530, 425, 160, 80, 'T&E', [])

    # 连线
    arrow(right(s1), left(a1)); arrow(right(s2), left(a2)); arrow(right(s3), left(a3))
    arrow(right(a1), left(l1)); arrow(right(a2), left(l1))
    route([right(a3), (550, 410), (550, 485), (855, 485), bottom(l2)])
    route([right(s4), (280, 540), (280, 508), (920, 508), (920, 460)])
    arrow(right(l1), left(l2)); arrow(right(l2), left(l3))
    arrow(right(l3), left(l4)); arrow(right(l4), left(l5))
    for c in (c1, c2, c3):                           # dwd → 能力 → dws
        arrow(top(l4), bottom(c)); arrow(bottom(c), top(l5))
    arrow(right(l5), left(u1)); arrow(right(l5), left(u2)); arrow(right(l5), left(u3))

    d.text((600, 530), '占用方向已确认：任务执行时读取直采 / 间采 / T&E 的状态与最后更新时间。', font=f_sub, fill=GRAY)
    d.text((600, 558), '各来源 / 单据分组、跨源冲突及时间并列仍待细化；不是实时锁票服务。', font=f_sub, fill=GRAY)
    d.text((600, 598), '方案草案：信息到位 -> 详细设计 -> 各方确认 -> 开发（商务前提另行确认）。', font=f_sub, fill=GRAY)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    img.save(path)
    return path

if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    print('OK:', draw_architecture())
