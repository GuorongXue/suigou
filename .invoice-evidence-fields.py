import csv
import io
import itertools
import json
import os
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


home = Path.home()
desktop = home / 'Desktop'
target = desktop / '税检差异_客户版_2026-11-20更新_仅加列.xlsx'
transcript = (home / 'AppData/Roaming/Code/User/workspaceStorage/2814070fb2581897eace3472199fc220'
    / 'GitHub.copilot-chat/transcripts/9ca1d482-dcef-4411-b00a-93bae4af442f.jsonl')
with transcript.open(encoding='utf-8') as stream:
    message = json.loads(next(itertools.islice(stream, 8791, None)))
assert message['type'] == 'user.message'
content = message['data']['content']
header_prefix = '编号\t取证场景\t批次\t池内发票ID\t发票 Key\t发票号码\t发票代码\t'
header, *body = content[content.index(header_prefix):].splitlines()
raw_headers = header.split('\t')
assert len(raw_headers) == 26
rows = list(csv.DictReader(io.StringIO('\n'.join([header, *(line for line in body if line.startswith('Q0'))])),
    delimiter='\t', quoting=csv.QUOTE_NONE))
assert all(None not in row and None not in row.values() for row in rows)
key_fields = ('编号', '取证场景', '发票 Key')
source = {tuple(row[field] for field in key_fields): row for row in rows}
assert len(source) == len(rows)

original = target.read_bytes()
workbook = load_workbook(io.BytesIO(original))
sheet = workbook['真实票据证据']
first_row = 3
last_row = sheet.max_row
old_headers = [cell.value for cell in sheet[first_row]]
assert len(old_headers) == 17 and last_row == 19
invoice_fields = ['发票号码', '发票代码']
missing = [field for field in raw_headers if field not in old_headers + invoice_fields]
new_headers = old_headers[:5] + invoice_fields + old_headers[5:] + missing
assert set(raw_headers) <= set(new_headers) and len(set(new_headers)) == len(new_headers)
old_cells = {field: [(sheet.cell(row, column).value, sheet.cell(row, column)._style,
    sheet.cell(row, column).data_type) for row in range(first_row, last_row + 1)]
    for column, field in enumerate(old_headers, 1)}
old_widths = {field: sheet.column_dimensions[get_column_letter(column)].width
    for column, field in enumerate(old_headers, 1)}


def source_sample(question, scenario, key):
    exact = source.get((question, scenario, key))
    if exact is not None:
        return exact
    candidates = [row for row in rows if row['编号'] == question and row['发票 Key'] == key]
    assert len(candidates) == 1, (question, scenario, key)
    return candidates[0]


samples = [source_sample(*(old_cells[field][index][0] for field in key_fields))
    for index in range(1, last_row - first_row + 1)]

widths = {'发票号码': 24, '发票代码': 18, '批次': 36, '池内发票ID': 70, '主来源': 16,
    '票级来源系统:记录号:版本': 78, '实际税检异常分项': 70, '规则1原因': 36,
    '采购完成状态': 23, 'TE完成状态': 23}
for column, field in enumerate(new_headers, 1):
    sheet.column_dimensions[get_column_letter(column)].width = old_widths.get(field, widths.get(field, 18))
    for index, (value, style, data_type) in enumerate(old_cells.get(field, old_cells['发票 Key'])):
        cell = sheet.cell(first_row + index, column)
        cell._style = copy(style)
        if field in old_cells:
            cell.value = value
            cell.data_type = data_type
        elif index == 0:
            cell.value = field
        else:
            raw = samples[index - 1][field]
            cell.value = None if raw in ('', 'null') else raw
            if cell.value is not None:
                cell.data_type = 's'
            cell.number_format = '@'

right = get_column_letter(len(new_headers))
for merged in list(sheet.merged_cells.ranges):
    assert merged.max_row < first_row
    sheet.unmerge_cells(str(merged))
    sheet.merge_cells(start_row=merged.min_row, start_column=merged.min_col,
        end_row=merged.max_row, end_column=len(new_headers))
sheet.auto_filter.ref = f'A{first_row}:{right}{last_row}'


def cell_values(ws):
    return [[(cell.value, cell.style_id) for cell in row] for row in ws.iter_rows()]


with TemporaryDirectory(dir=desktop) as directory:
    staged = Path(directory) / target.name
    workbook.save(staged)
    with ZipFile(staged) as archive:
        assert archive.testzip() is None
    reread = load_workbook(staged)
    baseline = load_workbook(io.BytesIO(original))
    assert reread.sheetnames == baseline.sheetnames
    for name in baseline.sheetnames[:-1]:
        assert cell_values(reread[name]) == cell_values(baseline[name]), name
    verified = reread[sheet.title]
    assert [cell.value for cell in verified[first_row]] == new_headers
    for index, sample in enumerate(samples, 1):
        for column, field in enumerate(new_headers, 1):
            cell = verified.cell(first_row + index, column)
            if field in old_cells:
                assert cell.value == old_cells[field][index][0], (index, field)
            else:
                raw = sample[field]
                assert cell.value == (None if raw in ('', 'null') else raw), (index, field)
                assert cell.number_format == '@' and (cell.value is None or cell.data_type == 's'), (index, field)
    assert any(sample['发票代码'].startswith('0') for sample in samples)
    assert any(len(sample['发票号码']) == 20 for sample in samples)
    assert target.read_bytes() == original, 'Workbook changed during verification'
    try:
        os.replace(staged, target)
        output = target
    except PermissionError:
        output = desktop / f'{target.stem}_完整字段.xlsx'
        os.rename(staged, output)
    print(f'{output} | {len(samples)} samples, {len(raw_headers)} source fields, {len(new_headers)} columns verified')