import io
import itertools
import json
import os
from collections import defaultdict
from copy import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from openpyxl import load_workbook

home = Path.home()
desktop = home / 'Desktop'
target = desktop / '税检差异_客户版_2026-11-20更新_仅加列.xlsx'
transcript, = home.glob('AppData/Roaming/Code/User/workspaceStorage/*/GitHub.copilot-chat/transcripts/9ca1d482-dcef-4411-b00a-93bae4af442f.jsonl')
with transcript.open(encoding='utf-8') as stream:
    message = json.loads(next(itertools.islice(stream, 8791, None)))
assert message['type'] == 'user.message'
lines = [line.split('\t') for line in message['data']['content'].splitlines()]
headers, = [line for line in lines if line[:3] == ['编号', '取证场景', '批次']]
groups = defaultdict(list)
coverage = {}
for line in lines:
    if line[0].startswith('Q0'):
        assert len(line) in (4, len(headers)), line[:2]
        if len(line) == 4:
            coverage[tuple(line[:2])] = tuple(map(int, line[2:]))
        else:
            groups[tuple(line[:2])].append(dict(zip(headers, line)))
assert set(groups) == set(coverage) and len(groups) == 16 and sum(map(len, groups.values())) == 46

original = target.read_bytes()
workbook = load_workbook(io.BytesIO(original))
sheet = workbook['真实票据证据']
columns = [cell.value for cell in sheet[3]]
assert sheet.max_row == 19 and set(headers) <= set(columns)
expected = []
matched_groups = set()
status = dict(zip(('COMPLETED', 'DATA_INSUFFICIENT', 'INCOMPLETE', 'NOT_CHECKED', 'ERROR'),
    ('完成', '数据不足', '未完成', '未检查', '错误')))
action = dict(zip(('ALLOW', 'BLOCK', 'WARN', 'UNKNOWN'), ('允许', '拦截', '提示', '未知')))


def nullable(value):
    return None if value in ('', 'null') else value


for sheet_row in sheet.iter_rows(min_row=4):
    old = dict(zip(columns, (cell.value for cell in sheet_row)))
    group_key, = [key for key, samples in groups.items() if key[0] == old['编号'] and any(
        sample['池内发票ID'] == old['池内发票ID'] and sample['发票 Key'] == old['发票 Key']
        for sample in samples)]
    assert group_key not in matched_groups and coverage[group_key] == (old['记录数'], old['发票数'])
    matched_groups.add(group_key)
    styles = [copy(cell._style) for cell in sheet_row]
    expected.append((old, styles))
    for raw in groups[group_key]:
        if raw['池内发票ID'] == old['池内发票ID'] and nullable(raw['选用明细序号']) == (
            str(old['选用明细序号']) if old['选用明细序号'] is not None else None):
            continue
        row = {field: nullable(value) for field, value in raw.items()}
        if row['选用明细序号'] is not None:
            row['选用明细序号'] = int(row['选用明细序号'])
        row.update({field: old[field] for field in ('取证场景', '记录数', '发票数')})
        row['采购状态／处置'] = status[row['采购完成状态']] + '／' + action[row['采购处置']]
        row['T&E状态／处置'] = status[row['TE完成状态']] + '／' + action[row['TE处置']]
        row['证据说明'] = {'Q03': '同组合候选，非附件原票', 'Q06': '税检结果，不是占用回执'}.get(row['编号'])
        expected.append((row, styles))

assert matched_groups == set(groups) and len(expected) == 46
assert len({(row['编号'], row['取证场景'], row['池内发票ID'], row['选用明细序号']) for row, _ in expected}) == 46
sheet['A2'] = '共 46 条真实样本记录，按场景列示。记录数和发票数为场景统计，同一场景只计一次，不可逐样本累加；不同场景票数可能重叠。明细序号为 DWS 选用序号。'
for index, (row, styles) in enumerate(expected, 4):
    for column, (field, style) in enumerate(zip(columns, styles), 1):
        cell = sheet.cell(index, column)
        cell.value = row[field]
        cell._style = copy(style)
        if isinstance(cell.value, str):
            cell.data_type = 's'
        if field in ('发票 Key', '发票号码', '发票代码', '商品编码'):
            cell.number_format = '@'
sheet.auto_filter.ref = f'A3:AE{3 + len(expected)}'

with TemporaryDirectory(dir=desktop) as directory:
    staged = Path(directory) / target.name
    workbook.save(staged)
    with ZipFile(staged) as archive:
        assert archive.testzip() is None
    with ZipFile(io.BytesIO(original)) as before, ZipFile(staged) as after:
        for index in range(1, 4):
            entry = f'xl/worksheets/sheet{index}.xml'
            assert before.read(entry) == after.read(entry), entry
    checked = load_workbook(staged)[sheet.title]
    assert checked.max_row == 49 and checked.auto_filter.ref == 'A3:AE49'
    checked_rows = list(checked.iter_rows(min_row=4))
    assert [[cell.value for cell in row] for row in checked_rows] == [[row[field] for field in columns] for row, _ in expected]
    for row in checked_rows:
        for field in ('发票 Key', '发票号码', '发票代码', '商品编码'):
            cell = row[columns.index(field)]
            assert cell.number_format == '@' and (cell.value is None or cell.data_type == 's')
    assert target.read_bytes() == original, 'Workbook changed during verification'
    try:
        os.replace(staged, target)
        output = target
    except PermissionError:
        output = desktop / f'{target.stem}_46条样本.xlsx'
        os.rename(staged, output)
    print(output)
    print('Verified: 46 sample rows, 16 scenarios, 31 columns, 3 unchanged sheets')