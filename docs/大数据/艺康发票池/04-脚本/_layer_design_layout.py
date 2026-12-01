"""Readable Excel dictionaries and matching editable diagrams."""
from __future__ import annotations

import html
import math
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from openpyxl.comments import Comment
from openpyxl.drawing.image import Image as ExcelImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break
from PIL import Image, ImageDraw, ImageFont


BODY_FONT = "Microsoft YaHei"
CODE_FONT = "Consolas"
INK = "243443"
MUTED = "566574"
BLUE = "176A9B"
LAYERS = {
    "STG": ("147D78", "EAF5F3"),
    "CSTG": ("246A9F", "ECF3FA"),
    "DWD": ("62659C", "F1F0F8"),
    "DWS": ("AD711B", "FCF4E5"),
    "服务": ("3D7B50", "EDF5EE"),
    "REF": ("697780", "EFF3F5"),
    "OPS": ("9B5C54", "FAF0ED"),
}
FONT_DIR = Path("C:/Windows/Fonts")
FIELD_WIDTHS = [13, 33, 22, 18, 27, 43, 31]
FIELD_HEADERS = ["字段组", "字段名 / 子字段路径", "数据类型", "空值 / 必需条件", "字段含义", "取值与处理说明", "示例（构造）"]


@dataclass
class Field:
    name: str
    sql_type: str
    meaning: str
    rule: str = ""
    example: str = "NULL"
    need: str = "可空"
    group: str = "基本字段"
    source: str = ""


@dataclass
class Table:
    name: str
    sheet: str
    title: str
    layer: str
    state: str
    grain: str
    keys: str
    purpose: str
    writer: str
    consumer: str
    basis: str
    note: str
    fields: list[Field]
    nested: list[Field] = field(default_factory=list)
    candidates: list[Field] = field(default_factory=list)
    reference_rows: list[tuple] = field(default_factory=list)
    reference_headers: list[str] = field(default_factory=list)
    reference_title: str = ""


def font(size=14, code=False, bold=False):
    path = FONT_DIR / ("consola.ttf" if code else "msyhbd.ttc" if bold else "msyh.ttc")
    return ImageFont.truetype(str(path), size)


def wrap_text(text, pixels, text_font):
    result = []
    for paragraph in str(text).split("\n"):
        current = ""
        for char in paragraph:
            if current and text_font.getlength(current + char) > pixels:
                result.append(current)
                current = char
            else:
                current += char
        result.append(current)
    return result or [""]


def row_height(values, widths, size=10, code_columns=()):
    line_count = 1
    for index, (value, width) in enumerate(zip(values, widths)):
        text_font = font(math.ceil(size * 96 / 72), code=index in code_columns)
        available = max(18, width * 7 + 5 - 16)
        count = len(wrap_text(value if value is not None else "", available, text_font))
        line_count = max(line_count, count)
    return max(27, line_count * size * 1.65 + 10)


def setup_sheet(workbook, title, widths, accent=BLUE):
    worksheet = workbook.create_sheet(title)
    worksheet.sheet_view.showGridLines = False
    worksheet.sheet_view.zoomScale = 90
    worksheet.sheet_properties.tabColor = accent
    for index, width in enumerate(widths, 1):
        worksheet.column_dimensions[get_column_letter(index)].width = width
    worksheet.page_setup.orientation = "landscape"
    worksheet.page_setup.paperSize = worksheet.PAPERSIZE_A3
    worksheet.page_setup.fitToWidth = 1
    worksheet.page_setup.fitToHeight = 0
    worksheet.sheet_properties.pageSetUpPr.fitToPage = True
    worksheet.page_margins.left = 0.28
    worksheet.page_margins.right = 0.28
    worksheet.page_margins.top = 0.35
    worksheet.page_margins.bottom = 0.35
    worksheet.oddFooter.left.text = "发票池 | 分层表设计 | 评审稿"
    worksheet.oddFooter.right.text = "&A  ·  &P / &N"
    worksheet.oddFooter.left.size = 9
    worksheet.oddFooter.right.size = 9
    return worksheet


def merged_text(worksheet, row, start, end, text, size=10, color=INK, fill=None, bold=False):
    worksheet.merge_cells(start_row=row, start_column=start, end_row=row, end_column=end)
    cell = worksheet.cell(row, start, text)
    cell.font = Font(name=BODY_FONT, size=size, color=color, bold=bold)
    cell.alignment = Alignment(vertical="center", wrap_text=True)
    if fill:
        for column in range(start, end + 1):
            worksheet.cell(row, column).fill = PatternFill("solid", fgColor=fill)
    return cell


def link(cell, sheet, anchor="A1", label=None):
    cell.hyperlink = "#'" + sheet.replace("'", "''") + "'!" + anchor
    if label is not None:
        cell.value = label
    cell.font = Font(name=BODY_FONT, size=10, color=BLUE, underline="single")


def page_title(worksheet, title, subtitle, width_count):
    merged_text(worksheet, 1, 1, width_count, title, size=18, bold=True)
    worksheet.row_dimensions[1].height = 36
    merged_text(worksheet, 2, 1, width_count, subtitle, color=MUTED)
    worksheet.row_dimensions[2].height = 27
    link(worksheet.cell(3, 1), "01-总览与目录", label="返回首页")
    link(worksheet.cell(3, 3), "02-分层关系图", label="查看关系图")
    worksheet.row_dimensions[3].height = 24
    worksheet.row_dimensions[4].height = 10


def grid(worksheet, start_row, headers, rows, widths, code_columns=(), filter_enabled=True):
    for column, header in enumerate(headers, 1):
        cell = worksheet.cell(start_row, column, header)
        cell.font = Font(name=BODY_FONT, size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=INK)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    worksheet.row_dimensions[start_row].height = 30
    for offset, values in enumerate(rows, 1):
        row_number = start_row + offset
        for index, value in enumerate(values):
            cell = worksheet.cell(row_number, index + 1, value)
            cell.font = Font(name=CODE_FONT if index in code_columns else BODY_FONT,
                             size=10, color=INK)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.border = Border(bottom=Side(style="hair", color="DAE2E8"))
            if offset % 2:
                cell.fill = PatternFill("solid", fgColor="F5F8FA")
            if isinstance(value, str):
                cell.number_format = "@"
                cell.data_type = "s"
        worksheet.row_dimensions[row_number].height = row_height(values, widths, code_columns=code_columns)
    end_row = start_row + len(rows)
    if filter_enabled:
        worksheet.auto_filter.ref = f"A{start_row}:{get_column_letter(len(headers))}{end_row}"
    worksheet.print_area = f"A1:{get_column_letter(len(headers))}{end_row}"
    return end_row


def field_values(definition):
    display_type = definition.sql_type
    if display_type.startswith("ARRAY<STRUCT<"):
        display_type = "ARRAY<STRUCT>"
    elif display_type.startswith("STRUCT<"):
        display_type = "STRUCT"
    return (definition.group, definition.name, display_type, definition.need,
            definition.meaning, definition.rule, definition.example)


def field_grid(worksheet, row, fields, filter_enabled=True):
    end_row = grid(worksheet, row, FIELD_HEADERS, [field_values(item) for item in fields],
                   FIELD_WIDTHS, code_columns=(1, 2, 6), filter_enabled=filter_enabled)
    for offset, definition in enumerate(fields, row + 1):
        worksheet.cell(offset, 3).comment = Comment(definition.sql_type, "字段类型")
        if definition.source:
            worksheet.cell(offset, 5).comment = Comment(definition.source, "设计依据")
    return end_row


def table_page(workbook, table):
    accent, tint = LAYERS[table.layer]
    worksheet = setup_sheet(workbook, table.sheet, FIELD_WIDTHS, accent)
    page_title(worksheet, table.title, table.name, 7)
    metadata = [
        ("定位", table.purpose),
        ("粒度 / 键", f"{table.grain}；{table.keys}"),
        ("读写职责", f"写入：{table.writer}。使用：{table.consumer}。"),
        ("状态 / 依据", f"{table.state}；{table.basis}"),
        ("边界", table.note),
        ("字段统计", f"{len(table.fields)} 个顶层字段；{len(table.nested)} 个集合子字段；"
                     f"{len(table.candidates)} 个补充候选。示例均为构造值，不对应真实业务记录。"),
    ]
    for row_number, (label, value) in enumerate(metadata, 5):
        cell = worksheet.cell(row_number, 1, label)
        cell.font = Font(name=BODY_FONT, size=10, color=accent, bold=True)
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        merged_text(worksheet, row_number, 2, 7, value, fill=tint if row_number == 5 else None)
        worksheet.row_dimensions[row_number].height = row_height(
            [label, value], [FIELD_WIDTHS[0], sum(FIELD_WIDTHS[1:])])
    worksheet.row_dimensions[11].height = 9
    header_row = 12
    end_row = field_grid(worksheet, header_row, table.fields)
    worksheet.freeze_panes = f"C{header_row + 1}"
    worksheet.print_title_rows = f"{header_row}:{header_row}"
    for title, fields in [("集合子字段（属于本表，不是新增物理表）", table.nested),
                          ("补充候选 / 原定义对照（不自动改变原表）", table.candidates)]:
        if not fields:
            continue
        section_row = end_row + 3
        merged_text(worksheet, section_row, 1, 7, title, size=12, color=accent, fill=tint, bold=True)
        worksheet.row_dimensions[section_row].height = 29
        end_row = field_grid(worksheet, section_row + 1, fields, filter_enabled=False)
    if table.reference_rows:
        section_row = end_row + 3
        merged_text(worksheet, section_row, 1, 7, table.reference_title, size=12, color=accent, fill=tint, bold=True)
        worksheet.row_dimensions[section_row].height = 29
        padded_headers = table.reference_headers + [""] * (7 - len(table.reference_headers))
        padded_rows = [tuple(values) + ("",) * (7 - len(values)) for values in table.reference_rows]
        end_row = grid(worksheet, section_row + 1, padded_headers, padded_rows, FIELD_WIDTHS,
                       filter_enabled=False)
    worksheet.print_area = f"A1:G{end_row}"
    return worksheet


def overview_page(workbook, tables):
    widths = [11, 39, 20, 25, 54, 18, 15, 9]
    worksheet = setup_sheet(workbook, "01-总览与目录", widths)
    page_title(worksheet, "发票池 · 分层表设计", "V2.0 阅读修订版  |  2026-11-02  |  技术评审稿", 8)
    link(worksheet["A3"], "02-分层关系图", label="分层关系图")
    link(worksheet["C3"], "25-来源与待确认", label="来源与待确认")
    implemented = sum(table.state == "已实现" for table in tables)
    summaries = [
        f"本册 {len(tables)} 个表 / 视图；{implemented} 个已实现，其余为设计稿或候选。已实现结构按本地建表代码核对，不代表已部署生产。",
        "STG 留存安全来源数据；CSTG 按来源标准化；DWD 按业务粒度整合；DWS 以一票一行承载当前完整业务结果。",
        "商品明细、业务要素、税检分项收进集合列；消费端按需派生视图。请求与占用审计保留独立职责，不承载另一份当前票面。",
        "T&E 新商品明细表由对方建设，我方只读并聚合；其实际表名、关联键、增量方式待交接。Excel 安全核对尚未完成。",
    ]
    for row_number, value in enumerate(summaries, 5):
        merged_text(worksheet, row_number, 1, 8, value, fill="F0F5F8" if row_number % 2 else None)
        worksheet.row_dimensions[row_number].height = row_height([value], [sum(widths)])
    headers = ["分层", "表 / 视图名称", "业务名称", "数据粒度", "主要用途", "写入方", "状态", "顶层字段"]
    values = [(table.layer, table.name, table.title, table.grain, table.purpose,
               table.writer, table.state, len(table.fields)) for table in tables]
    end_row = grid(worksheet, 10, headers, values, widths, code_columns=(1,))
    for row_number, table in enumerate(tables, 11):
        link(worksheet.cell(row_number, 2), table.sheet)
        accent, tint = LAYERS[table.layer]
        worksheet.cell(row_number, 1).fill = PatternFill("solid", fgColor=tint)
        worksheet.cell(row_number, 1).font = Font(name=BODY_FONT, size=10, bold=True, color=accent)
        worksheet.cell(row_number, 7).font = Font(name=BODY_FONT, size=10,
                                                color="277145" if table.state == "已实现" else "936511")
    worksheet.freeze_panes = "C11"
    worksheet.print_title_rows = "10:10"
    worksheet.print_area = f"A1:H{end_row}"
    return worksheet


class Diagram:
    def __init__(self, title, width=1720, height=940):
        self.title = title
        self.width, self.height = width, height
        self.nodes = []
        self.edges = []
        self.bands = []

    def band(self, name, bounds, color, fill):
        self.bands.append((name, bounds, color, fill))

    def node(self, identifier, title, detail, bounds, layer="REF", state="设计", sheet=""):
        self.nodes.append(dict(id=identifier, title=title, detail=detail, bounds=bounds,
                               layer=layer, state=state, sheet=sheet))
        return identifier

    def edge(self, source, target, label="", points=None, color="#596E7D", dashed=False):
        self.edges.append(dict(source=source, target=target, label=label,
                               points=points or [], color=color, dashed=dashed))

    def validate(self):
        indexed = {node["id"]: node for node in self.nodes}
        assert len(indexed) == len(self.nodes), "Duplicate diagram node"
        for node in self.nodes:
            left, top, width, height = node["bounds"]
            assert left >= 0 and top >= 0 and left + width <= self.width and top + height <= self.height
            title_lines = wrap_text(node["title"], width - 24, font(17, bold=True))
            detail_lines = wrap_text(node["detail"], width - 24, font(15))
            assert 18 + len(title_lines) * 23 + 7 + len(detail_lines) * 21 <= height, node["id"]
        for edge in self.edges:
            assert edge["source"] in indexed and edge["target"] in indexed
            assert len(edge["points"]) >= 2
        return indexed

    def export_png(self, path, scale=2):
        self.validate()
        image = Image.new("RGB", (self.width * scale, self.height * scale), "white")
        draw = ImageDraw.Draw(image)

        def rect(bounds, fill, outline=None, line_width=1):
            left, top, width, height = bounds
            draw.rectangle((left * scale, top * scale, (left + width) * scale,
                            (top + height) * scale), fill=fill, outline=outline, width=line_width * scale)

        def text(position, value, size, color, bold=False):
            draw.text((position[0] * scale, position[1] * scale), value,
                      font=font(size * scale, bold=bold), fill=color)

        text((22, 15), self.title, 25, "#" + INK, True)
        text((22, 54), "实线：数据加工；虚线：配置关联、对账或回查触发；橙线：受控占用。设计对象不代表已上线。", 15, "#" + MUTED)
        for name, bounds, color, fill in self.bands:
            rect(bounds, fill)
            text((bounds[0] + 12, bounds[1] + 10), name, 18, color, True)
        for edge in self.edges:
            points = [(horizontal * scale, vertical * scale) for horizontal, vertical in edge["points"]]
            if edge["dashed"]:
                for start, end in zip(points, points[1:]):
                    length = math.dist(start, end)
                    for distance in range(0, int(length), 12 * scale):
                        ratio_start = distance / max(1, length)
                        ratio_end = min(1, (distance + 6 * scale) / max(1, length))
                        draw.line([(start[0] + (end[0] - start[0]) * ratio_start,
                                    start[1] + (end[1] - start[1]) * ratio_start),
                                   (start[0] + (end[0] - start[0]) * ratio_end,
                                    start[1] + (end[1] - start[1]) * ratio_end)], fill=edge["color"], width=2 * scale)
            else:
                draw.line(points, fill=edge["color"], width=2 * scale)
            previous, end = points[-2:]
            angle = math.atan2(end[1] - previous[1], end[0] - previous[0])
            triangle = [end, (end[0] - 11 * scale * math.cos(angle - .45), end[1] - 11 * scale * math.sin(angle - .45)),
                        (end[0] - 11 * scale * math.cos(angle + .45), end[1] - 11 * scale * math.sin(angle + .45))]
            draw.polygon(triangle, fill=edge["color"])
            if edge["label"]:
                start_label, end_label = max(zip(edge["points"], edge["points"][1:]),
                                             key=lambda segment: math.dist(*segment))
                label_width = font(14).getlength(edge["label"])
                center_x = (start_label[0] + end_label[0]) / 2
                center_y = (start_label[1] + end_label[1]) / 2
                rect((center_x - label_width / 2 - 5, center_y - 13, label_width + 10, 24), "white")
                text((center_x - label_width / 2, center_y - 11), edge["label"], 14, edge["color"])
        for node in self.nodes:
            left, top, width, height = node["bounds"]
            accent, tint = LAYERS[node["layer"]]
            rect(node["bounds"], "#" + tint, "#" + accent, 1)
            rect((left, top, 4, height), "#" + accent)
            cursor = top + 11
            for line in wrap_text(node["title"], width - 24, font(17, bold=True)):
                text((left + 12, cursor), line, 17, "#" + INK, True)
                cursor += 23
            cursor += 7
            for line in wrap_text(node["detail"], width - 24, font(15)):
                text((left + 12, cursor), line, 15, "#" + MUTED)
                cursor += 21
        image.save(path)

    def xml(self, parent, identifier):
        self.validate()
        diagram = ET.SubElement(parent, "diagram", id=identifier, name=self.title)
        model = ET.SubElement(diagram, "mxGraphModel", dx=str(self.width), dy=str(self.height), grid="1",
                              gridSize="10", page="1", pageWidth=str(self.width), pageHeight=str(self.height))
        root = ET.SubElement(model, "root")
        ET.SubElement(root, "mxCell", id="0")
        ET.SubElement(root, "mxCell", id="1", parent="0")
        for index, (name, bounds, color, fill) in enumerate(self.bands):
            cell = ET.SubElement(root, "mxCell", id=f"band-{index}", value=name, vertex="1", parent="1",
                                 style=f"rounded=0;whiteSpace=wrap;html=0;fillColor={fill};strokeColor=none;fontColor={color};fontSize=18;fontStyle=1;verticalAlign=top;align=left;spacing=12;")
            ET.SubElement(cell, "mxGeometry", x=str(bounds[0]), y=str(bounds[1]), width=str(bounds[2]), height=str(bounds[3]), **{"as": "geometry"})
        title = ET.SubElement(root, "mxCell", id="page-title", value=self.title, vertex="1", parent="1",
                              style="text;html=0;align=left;verticalAlign=middle;fontSize=26;fontStyle=1;strokeColor=none;fillColor=none;")
        ET.SubElement(title, "mxGeometry", x="22", y="10", width="1400", height="50", **{"as": "geometry"})
        legend = ET.SubElement(root, "mxCell", id="page-legend", value="实线：数据加工；虚线：配置关联、对账或回查触发；橙线：受控占用。设计对象不代表已上线。",
                       vertex="1", parent="1", style="text;html=0;align=left;fontSize=15;strokeColor=none;fillColor=none;")
        ET.SubElement(legend, "mxGeometry", x="22", y="54", width="1650", height="30", **{"as": "geometry"})
        indexed = {node["id"]: node for node in self.nodes}
        for node in self.nodes:
            accent, tint = LAYERS[node["layer"]]
            value = f"<b>{html.escape(node['title']).replace(chr(10), '<br>')}</b><br><br>{html.escape(node['detail']).replace(chr(10), '<br>')}"
            cell = ET.SubElement(root, "mxCell", id=node["id"], value=value, vertex="1", parent="1",
                                 style=f"rounded=0;whiteSpace=wrap;html=1;fillColor=#{tint};strokeColor=#{accent};fontColor=#{INK};fontFamily=Microsoft YaHei;fontSize=15;align=left;verticalAlign=top;spacing=12;")
            left, top, width, height = node["bounds"]
            ET.SubElement(cell, "mxGeometry", x=str(left), y=str(top), width=str(width), height=str(height), **{"as": "geometry"})
        for index, edge in enumerate(self.edges):
            source_box = indexed[edge["source"]]["bounds"]
            target_box = indexed[edge["target"]]["bounds"]
            first, last = edge["points"][0], edge["points"][-1]
            exit_x = (first[0] - source_box[0]) / source_box[2]
            exit_y = (first[1] - source_box[1]) / source_box[3]
            entry_x = (last[0] - target_box[0]) / target_box[2]
            entry_y = (last[1] - target_box[1]) / target_box[3]
            style = (f"edgeStyle=segmentEdgeStyle;rounded=0;html=1;endArrow=block;strokeWidth=2;strokeColor={edge['color']};"
                     f"dashed={int(edge['dashed'])};exitX={exit_x};exitY={exit_y};entryX={entry_x};entryY={entry_y};fontSize=13;labelBackgroundColor=#ffffff;")
            cell = ET.SubElement(root, "mxCell", id=f"edge-{index}", value=edge["label"], edge="1", parent="1",
                                 source=edge["source"], target=edge["target"], style=style)
            geometry = ET.SubElement(cell, "mxGeometry", relative="1", **{"as": "geometry"})
            points = ET.SubElement(geometry, "Array", **{"as": "points"})
            for horizontal, vertical in edge["points"][1:-1]:
                ET.SubElement(points, "mxPoint", x=str(horizontal), y=str(vertical))


def diagram_page(workbook, diagrams, image_paths, tables, relationships, drawio_name):
    widths = [8, 46, 46, 55, 27]
    worksheet = setup_sheet(workbook, "02-分层关系图", widths)
    page_title(worksheet, "分层与表关系", "两张关系图：业务主链路 / 参照、台账与回查。图下为可跳转的关系索引。", 5)
    worksheet["D3"] = "打开可编辑 draw.io 图"
    worksheet["D3"].hyperlink = drawio_name
    worksheet["D3"].font = Font(name=BODY_FONT, size=10, color=BLUE, underline="single")
    available_width = int(sum(widths) * 7)
    cursor = 5
    for diagram, image_path in zip(diagrams, image_paths):
        image = ExcelImage(str(image_path))
        image.width = available_width
        image.height = round(diagram.height * available_width / diagram.width)
        worksheet.add_image(image, f"A{cursor}")
        needed_rows = math.ceil(image.height / 24) + 2
        for row_number in range(cursor, cursor + needed_rows):
            worksheet.row_dimensions[row_number].height = 18
        cursor += needed_rows
        worksheet.row_breaks.append(Break(id=cursor - 1))
    headers = ["关系", "上游 / 请求方", "下游 / 读取方", "关联或加工方式", "职责"]
    rows = [(index, *relation) for index, relation in enumerate(relationships, 1)]
    end_row = grid(worksheet, cursor, headers, rows, widths)
    table_index = {table.name: table for table in tables}
    for row_number, relation in enumerate(relationships, cursor + 1):
        for column, name in [(2, relation[0]), (3, relation[1])]:
            if name in table_index:
                link(worksheet.cell(row_number, column), table_index[name].sheet)
    worksheet.freeze_panes = "A5"
    worksheet.print_area = f"A1:E{end_row}"
    return worksheet