import argparse
from contextlib import ExitStack
from itertools import zip_longest
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


EXPORTS = (
    '01_三号码样例', '02_Q6逐条对照', '03_历史无商品明细全量',
    '04_缺编码发票详细数据', '05_参考编码清单',
)


def build(output, evidence, q6, export_dir):
    exports = {}
    if export_dir is not None:
        if not export_dir.is_dir():
            raise ValueError(f'导出目录不存在：{export_dir}')
        for number, prefix in enumerate(EXPORTS, 1):
            files = sorted(export_dir.glob(f'{prefix}_*.xlsx'))
            if len(files) > 1:
                raise ValueError(f'{prefix} 有多个批次，请只保留本次要合并的一个文件')
            if files:
                exports[number] = files[0]
        if not exports:
            raise ValueError(f'目录中未找到五项取数本的导出文件：{export_dir}')

    workbook = Workbook(write_only=True)

    def add_sheet(title, rows, widths, summary=False):
        sheet = workbook.create_sheet(title)
        sheet.freeze_panes = 'B2' if summary else 'A2'
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        for row_number, row in enumerate(rows, 1):
            if summary:
                sheet.row_dimensions[row_number].height = 28 if row_number == 1 else 68
            styled = []
            for value in row:
                cell = WriteOnlyCell(sheet, value=value)
                if isinstance(value, str):
                    cell.data_type = 's'
                if summary or row_number == 1:
                    cell.alignment = Alignment(vertical='center', wrap_text=True)
                    cell.font = Font(bold=row_number == 1, color='FFFFFF' if row_number == 1 else '173D38')
                    cell.fill = PatternFill('solid', fgColor='245850' if row_number == 1 else 'EDF5F3' if row_number % 2 == 0 else 'FFFFFF')
                styled.append(cell)
            sheet.append(styled)

    entries = [
        ('01', '三号码同时有值，如何取回票面？', '历史候选 3,185 条（85 类 2,572；86 类 613）。实测 4 张：数电路径 4/4，29 行均有编码；传统路径 85 类 2/2，86 类 0/2。', '01 逐票对照、01 新增发现', '优先数电号码查验。样例原本不缺码，不代表能补全量；86 返回 01 的原因未确认。'),
        ('02', 'Q6：正常与异常样例、发票键规则', '已有 13 条 Q6 样例。20 位号码能否作键还要结合票种与类别；传统键用代码＋8 位号码。', '02 Q6样例、02 键规则', '“号码正常”只表示键形式通过；不代表其他质量问题已解决。'),
        ('03', '历史票无商品明细，取全量', '以历史 CSTG 来源商品为空为准，保留原始表头及指定的 12 个业务字段。', '03 历史来源全字段', '这是历史源记录口径，不用后来是否补回明细反推历史状态。'),
        ('04', '缺税收分类编码，明细到发票和商品', '区分整票全缺和部分商品缺码；保留发票、商品和关联来源全字段。原 222 筛选口径单独标记。', '04 DWD票头及商品、DWS、CSTG', '222 是前次子集，不等于全部缺码，也不包含无商品明细票。'),
        ('05', '参考表查不到编码、税率与征收率均空', '分两份按编码列全。前次统计分别为 36 个和 14 个，本批数量以实际导出为准。', '05 参考表缺编码、05 税率征收率均空', '两个清单不混算；数值 0 不按空处理。'),
    ]
    overview = [('编号', '问题', '范围与已有结论', '数据状态', '明细页', '后续或口径')]
    for number, question, result, detail, note in entries:
        index = int(number)
        if index in exports:
            status = '已附取数导出' if index != 1 else '已附样例导出'
        elif index <= 2:
            status = '已有样例'
        else:
            status = '待取数，未附明细'
            detail = '待导入：' + detail
        overview.append((number, question, result, status, detail, note))
    add_sheet('五项问题汇总', overview, [9, 29, 61, 23, 36, 52], summary=True)

    with ExitStack() as stack:
        def open_source(path):
            source = load_workbook(path, read_only=True, data_only=True)
            stack.callback(source.close)
            return source

        first = open_source(evidence)
        for title, target, widths in (
            ('样例逐票对照', '01 逐票对照', [12, 24, 17, 15, 15, 15, 15, 13, 23, 24, 24]),
            ('新增发现与注意事项', '01 新增发现', [25, 70, 67]),
        ):
            add_sheet(target, first[title].values, widths, summary=target == '01 新增发现')
        second = open_source(q6)
        add_sheet('02 Q6样例', second['Q6 T&E号码'].values, [20] * 14)
        add_sheet('02 键规则', second['Q6详细说明'].values, [27, 46, 52, 48], summary=True)

        for number, path in exports.items():
            source = open_source(path)
            for sheet in source.worksheets:
                target = f'{number:02d} {sheet.title}'
                if len(target) > 31 or target in workbook.sheetnames:
                    raise ValueError(f'明细页名不合法或重复：{target}')
                add_sheet(target, sheet.values, [22] * (sheet.max_column or 24))

    with output.open('xb') as stream:
        workbook.save(stream)


def update_existing(output, export_dir):
    original = output.stat()
    if not export_dir.is_dir():
        raise ValueError(f'导出目录不存在：{export_dir}')

    def row_values(row):
        values = list(row)
        while values and values[-1] is None:
            values.pop()
        return tuple(values)

    with ExitStack() as stack:
        workbook = load_workbook(output)
        stack.callback(workbook.close)
        overview = workbook['五项问题汇总']
        added = []
        found = False
        for number, prefix in enumerate(EXPORTS, 1):
            files = sorted(export_dir.glob(f'{prefix}_*.xlsx'))
            if not files:
                continue
            if len(files) != 1:
                raise ValueError(f'{prefix} 有多个批次，请指定只含一个批次的目录')
            found = True
            source = load_workbook(files[0], read_only=True, data_only=True)
            stack.callback(source.close)
            for sheet in source.worksheets:
                target = f'{number:02d} {sheet.title}'
                if len(target) > 31:
                    raise ValueError(f'明细页名超过 Excel 限制：{target}')
                if target in workbook.sheetnames:
                    if any(before is None or after is None or row_values(before) != row_values(after)
                           for before, after in zip_longest(workbook[target].values, sheet.values)):
                        raise ValueError(f'现有页“{target}”与新导出内容不同，原文件没有改动')
                    continue
                destination = workbook.create_sheet(target)
                destination.freeze_panes = 'A2'
                for row_index, values in enumerate(sheet.values, 1):
                    destination.append(values)
                    for column_index, value in enumerate(values, 1):
                        if isinstance(value, str):
                            destination.cell(row_index, column_index).data_type = 's'
                destination.auto_filter.ref = destination.dimensions
                for column in range(1, destination.max_column + 1):
                    destination.column_dimensions[get_column_letter(column)].width = 22
                added.append(target)
            if overview.cell(number + 1, 1).value != f'{number:02d}':
                raise ValueError('首页编号与导入项目不匹配，原文件没有改动')
            overview.cell(number + 1, 4).value = '已附样例导出' if number == 1 else '已附取数导出'
            detail = overview.cell(number + 1, 5)
            if isinstance(detail.value, str) and detail.value.startswith('待导入：'):
                detail.value = detail.value.removeprefix('待导入：')
        if not found:
            raise ValueError(f'目录中未找到五项取数本的导出文件：{export_dir}')
        if not added:
            return added

        with NamedTemporaryFile(dir=output.parent, suffix='.xlsx', delete=False) as stream:
            temporary = Path(stream.name)
        try:
            workbook.save(temporary)
            current = output.stat()
            if (current.st_mtime_ns, current.st_size) != (original.st_mtime_ns, original.st_size):
                raise RuntimeError('汇总表在导入期间被修改，本次未覆盖')
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
        return added


def add_q6_category_columns(workbook):
    sheet = workbook['02 Q6样例']
    headers = ('原始票种（invoice_type）', '原始类别（invoice_category）',
               '标准化类别（invoice_category_std）', '票种码（fplx）', '冲突说明（按规则推断）')
    if any(cell.value == headers[0] for cell in sheet[4]):
        return False
    if tuple(sheet.cell(4, column).value for column in (2, 3, 6)) != ('发票号码', '票种', '系统识别的问题'):
        raise ValueError('Q6 表头不匹配，未修改')
    conflict_rows = [row for row in range(5, sheet.max_row + 1)
                     if 'TYPE_CATEGORY_CONFLICT' in str(sheet.cell(row, 6).value)]
    if [sheet.cell(row, 3).value for row in conflict_rows] != ['财政票据', '财政票据', '电子发票（铁路电子客票）']:
        raise ValueError('Q6 冲突样例不匹配，未修改')
    start = sheet.max_column + 1
    for column, (header, width) in enumerate(zip(headers, (27, 30, 34, 24, 76)), start):
        cell = sheet.cell(4, column, header)
        cell._style = sheet.cell(4, start - 1)._style
        sheet.column_dimensions[get_column_letter(column)].width = width
    for row in conflict_rows:
        explanation = ('财政票据按规则属于非增值税；若该条的冲突由此触发，来源类别映射为增值税电子发票或增值税纸质发票。'
                       if sheet.cell(row, 3).value == '财政票据' else
                       '铁路电子客票按规则对应票种码 51；若该条的冲突由此触发，来源类别映射为非增值税票据。')
        for column, value in enumerate(('待回查', '待回查', '待回查', '待回查', explanation), start):
            sheet.cell(row, column, value).alignment = Alignment(vertical='center', wrap_text=True)
        sheet.row_dimensions[row].height = max(sheet.row_dimensions[row].height or 0, 48)
    return True


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--exports', type=Path, required=True)
    args = parser.parse_args()
    added = update_existing(args.output, args.exports)
    print('已追加明细页：' + '、'.join(added) if added else '明细已存在，原文件未改动')