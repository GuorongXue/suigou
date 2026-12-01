import argparse
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def build(output):
    workbook = Workbook()
    workbook.remove(workbook.active)

    def add_sheet(title, rows, widths, height=28):
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for index, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        for row in sheet.iter_rows():
            sheet.row_dimensions[row[0].row].height = height
            for cell in row:
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                if cell.row == 1:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="245850")
                elif cell.row % 2 == 0:
                    cell.fill = PatternFill("solid", fgColor="EDF5F3")
        return sheet

    add_sheet("结论与下一步", [
        ("事项", "已确认", "结论边界或建议"),
        ("候选范围", "历史 CSTG 三个号码列都有值：85 类 2,572 条、86 类 613 条，合计 3,185 条。", "这是历史来源记录分布，不是已查验数量，也不是已确认缺明细数量。"),
        ("小批查验", "4 张票、8 次请求。数电号码路径 4/4 返回票面及明细；代码＋传统号码路径 2/4 返回，均为 85 类。", "4 张样例按票种选取，不作全量命中率估算。样例原历史商品行均非空。"),
        ("推荐路径", "85 类试用 81；86 类试用 82。传 20 位数电号码、对应已开通购方、开票日及价税合计，不传传统代码。", "这是查验请求票种的选择，不把发票池中的 85/86 改成 81/82。"),
        ("是否查全量", "第 1 项已证明两类都可以通过数电号码取回商品明细，但未证明 3,185 条都能查询。", "建议先交付本轮证据；若目的是补数据，先圈定其中确实无明细或缺编码的票，再按日期和购方扩大抽样。暂不发起全量。"),
    ], [21, 64, 69], 56)

    add_sheet("样例逐票对照", [
        ("来源票种", "数电发票号码", "发票代码", "传统发票号码", "开票日", "不含税金额", "价税合计", "历史商品行数",
         "数电路径", "传统路径", "返回税收分类编码"),
        ("85", "24312000000383717408", "3100224130", "09754713", "2024-12-06", 31449.79, 35538.25, 26,
         "81 / 00 / 26行", "85 / 00 / 26行", "1060201990000000000"),
        ("85", "24312000000229899121", "3100231130", "23440065", "2024-07-31", 15551.80, 17573.53, 1,
         "81 / 00 / 1行", "85 / 00 / 1行", "1070222020000000000"),
        ("86", "25122000000026217048", "012002100104", "15233403", "2025-04-23", 80.00, 80.00, 1,
         "82 / 00 / 1行", "86 / 01 / 无票面", "3070202000000000000"),
        ("86", "24322000000171539702", "032002200704", "25751165", "2024-05-24", 76.24, 77.00, 1,
         "82 / 00 / 1行", "86 / 01 / 无票面", "3070401000000000000"),
    ], [12, 24, 17, 15, 15, 15, 15, 13, 23, 24, 24], 33)

    add_sheet("新增发现与注意事项", [
        ("发现", "实测证据", "建议"),
        ("86 传统路径未返回票面", "两次用 86＋代码＋8 位号码，均未传校验码，返回 01；同两张用 82＋20 位号均取得票面。", "优先走 82 数电路径。未做补校验码对照，不能断定 01 的唯一原因，也不能认定传统路径一定不支持。"),
        ("同票可有两套号码", "两张 85 在 81、85 两条路径均返回相同的数电号码、传统代码及号码，商品行数分别同为 26、1。", "有已核实的 20 位数电号时按数电号关联，不把两次返回当作两张票。"),
        ("源与接口商品顺序不同", "26 行样例：规格对应的 1111164F 在历史第 1 行、乐企第 5 行；两边均为 26 行。", "不能按行号直接覆盖或比较。核对品名、规格、金额、税额等；需要回补时先校验票身份和整组明细。"),
        ("税率字段表达不同", "86 样例：体检费历史为“免税”，接口返回 slv=0，另有待遇码 03；餐饮历史税率原文为“1%”，历史数值字段为 100.0000，接口 slv=0.01。", "保留税率原文和税收待遇，餐饮样例的历史数值字段另核量纲；不把免税等同于普通 0% 税率。"),
    ], [25, 70, 67], 64)
    for row in workbook["样例逐票对照"].iter_rows(min_row=2, min_col=6, max_col=7):
        for cell in row:
            cell.number_format = "#,##0.00"
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("xb") as stream:
        workbook.save(stream)


def expand_desktop_sample(path):
    original = path.stat()
    workbook = load_workbook(path)
    try:
        summary = workbook['五项问题汇总']
        sample = workbook['01 逐票对照']
        title = '01 八次查验对照'
        if title in workbook.sheetnames:
            return
        rows = list(sample.iter_rows(min_row=2, max_col=11, values_only=True))
        if [(row[0], row[7]) for row in rows] != [('85', 26), ('85', 1), ('86', 1), ('86', 1)]:
            raise ValueError('逐票对照与本次实测样例不匹配，未改原件')
        detail = workbook.create_sheet(title, workbook.index(sample) + 1)
        detail.append(('样例序号', '来源票种', '查验路径', '请求票种', '请求发票号码', '请求发票代码',
                       '开票日', '金额口径', '请求金额', '传校验码', '返回码', '是否取得票面',
                       '返回商品行数', '返回商品税收分类编码'))
        for number, row in enumerate(rows, 1):
            source_type, electronic, code, traditional, date, net, gross, _, electronic_result, traditional_result, tax_code = row
            for path_name, result, number_value, code_value, amount_label, amount, column in (
                ('数电号码', electronic_result, electronic, None, '价税合计', gross, 9),
                ('代码＋传统号码', traditional_result, traditional, code, '不含税金额' if source_type == '85' else '未传金额',
                 net if source_type == '85' else None, 10),
            ):
                request_type, return_code, result_lines = result.split(' / ')
                success = return_code == '00'
                count = int(result_lines.removesuffix('行')) if success else None
                detail.append((number, source_type, path_name, request_type, number_value, code_value, date, amount_label,
                               amount, '否', return_code, '是' if success else '否', count, tax_code if success else None))
                sample.cell(number + 1, column).value = (
                    f'{request_type}｜{return_code}｜返回 {count} 行' if success else f'{request_type}｜{return_code}｜无票面')
            for column in (6, 7):
                sample.cell(number + 1, column).number_format = '#,##0.00'
        sample['I1'] = '数电号码查验结果'
        sample['J1'] = '代码＋传统号码查验结果'
        sample['K1'] = '返回商品税收分类编码'
        sample.auto_filter.ref = sample.dimensions
        for column, width in {'I': 25, 'J': 31, 'K': 27}.items():
            sample.column_dimensions[column].width = width
        summary['D2'] = '4 张票、8 次请求已附；未附商品原始明细'
        summary['E2'] = '01 逐票对照、01 八次查验对照、01 新增发现'
        summary.column_dimensions['D'].width = max(summary.column_dimensions['D'].width, 28)
        detail.freeze_panes = 'D2'
        detail.auto_filter.ref = detail.dimensions
        for column, width in enumerate((12, 12, 22, 12, 25, 18, 15, 16, 16, 12, 12, 16, 16, 28), 1):
            detail.column_dimensions[get_column_letter(column)].width = width
        detail.row_dimensions[1].height = 29
        for cell in detail[1]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='245850')
            cell.alignment = Alignment(vertical='center', wrap_text=True)
        for row in detail.iter_rows(min_row=2, min_col=9, max_col=9):
            row[0].number_format = '#,##0.00'

        with NamedTemporaryFile(dir=path.parent, suffix='.xlsx', delete=False) as stream:
            temporary = Path(stream.name)
        try:
            workbook.save(temporary)
            current = path.stat()
            if (current.st_mtime_ns, current.st_size) != (original.st_mtime_ns, original.st_size):
                raise RuntimeError('工作簿已被其他程序修改，本次未覆盖')
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    finally:
        workbook.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)