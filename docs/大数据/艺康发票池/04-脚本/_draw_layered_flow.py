# -*- coding: utf-8 -*-
"""绘制与 V2.1 技术设计同源的四层数据流向图。"""
import argparse
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont
from _build_detail_design import FIG, LAYERS

WIDTH, HEIGHT = 2400, 1370
INK, MUTED, ACCENT = '#243630', '#5C6C65', '#206A57'
LINE, PALE, WHITE = '#D6E2DC', '#EDF5F0', '#FFFFFF'


def draw_architecture(output):
    image = Image.new('RGB', (WIDTH, HEIGHT), WHITE)
    painter = ImageDraw.Draw(image)
    font_root = Path('C:/Windows/Fonts')

    def font(size, bold=False):
        return ImageFont.truetype(str(font_root / ('msyhbd.ttc' if bold else 'msyh.ttc')), size)

    def text(bounds, value, size=40, bold=False, color=INK, center=False):
        left, top, right, bottom = bounds
        current_font = font(size, bold)
        lines = value.split('\n')
        line_height = size + 13
        assert line_height * len(lines) <= bottom - top, value
        for index, line in enumerate(lines):
            length = painter.textlength(line, font=current_font)
            assert length <= right - left, (value, length, right - left)
            start = left + ((right - left - length) / 2 if center else 0)
            painter.text((start, top + index * line_height), line, font=current_font, fill=color)

    def box(bounds, fill=WHITE, outline=LINE):
        painter.rounded_rectangle(bounds, radius=10, fill=fill, outline=outline, width=3)

    def arrow(start, end):
        painter.line([start, end], fill=ACCENT, width=4)
        end_x, end_y = end
        if end_x == start[0]:
            points = [(end_x - 9, end_y - 15), (end_x + 9, end_y - 15), end]
        else:
            points = [(end_x - 15, end_y - 9), (end_x - 15, end_y + 9), end]
        painter.polygon(points, fill=ACCENT)

    text((70, 25, 2330, 100), '数据接入与四层处理', 57, True)
    source_boxes = [(70, 135, 780, 245), (845, 135, 1555, 245), (1620, 135, 2330, 245)]
    for bounds, title in zip(source_boxes, ['乐企接口', '历史 Excel（合规文件）', 'T&E（白名单投影）']):
        box(bounds)
        text((bounds[0] + 18, 157, bounds[2] - 18, 223), title, 43, True, center=True)
        arrow(((bounds[0] + bounds[2]) / 2, 245), ((bounds[0] + bounds[2]) / 2, 300))

    box((70, 300, 2330, 455), PALE, ACCENT)
    text((110, 321, 2290, 385), '接入 Task：内存解析 → 字段白名单与递归过滤 → 安全校验', 44, True, ACCENT, True)
    text((110, 388, 2290, 440), '不保存接口原包；未过滤内容不进入临时文件、缓存或日志', 35, False, MUTED, True)
    arrow((330, 455), (330, 530))

    body_lines = [
        '过滤后的业务记录\n安全载荷与来源定位\n批次、策略版本',
        '字段与状态归一\n税率、票种、机构\n质量标记与状态历史',
        '发票头 / 明细 / 扩展\n统一业务键\n同版数据完整后发布',
        '发票与判定视图\n请求及结果状态\n模型与检查版本',
    ]
    for index, (name, title, _, _) in enumerate(LAYERS):
        left = 70 + 585 * index
        box((left, 530, left + 505, 935), '#F8FAF9')
        painter.rectangle((left, 530, left + 505, 538), fill=ACCENT)
        text((left + 30, 566, left + 475, 635), name, 52, True, ACCENT)
        text((left + 30, 646, left + 475, 710), title, 44, True)
        text((left + 30, 747, left + 475, 925), body_lines[index], 36, False, MUTED)
        if index < 3:
            arrow((left + 514, 734), (left + 576, 734))

    box((70, 1000, 2330, 1110), PALE)
    text((110, 1025, 2290, 1090), '对外服务：直采 / 间采 / T&E   ·   受控视图读取与异步批次结果', 42, True, ACCENT, True)
    arrow((2078, 935), (2078, 985))
    box((70, 1160, 2330, 1260), '#F4F6F5')
    text((110, 1180, 2290, 1245), '全层支撑：REF 机构与规则参考   /   OPS 批次、水位、请求及发布台账', 37, False, MUTED, True)
    text((70, 1290, 2330, 1355), '图示为逻辑职责；物理 schema、对象名称与访问权限待确认。', 34, False, MUTED, True)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    print('OUTPUT:', output)
    print('PASS: four layers; text bounds checked;', image.size)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=FIG)
    draw_architecture(parser.parse_args().output)