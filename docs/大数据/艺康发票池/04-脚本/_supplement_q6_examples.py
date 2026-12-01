import argparse
from copy import copy
from pathlib import Path
import re

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill


def explain_example(code, number, issues):
    code = str(code or "").strip()
    number = str(number or "").strip()
    issues = str(issues or "")
    shape = "号码为空；附件没有展示原始输入，不能区分源空值与标准化置空。"
    if number:
        shape = f"号码长度{len(number)}位；" + ("全部为数字。" if number.isascii() and number.isdigit() else "含非数字字符。")
    candidate = "不可推导"
    if re.fullmatch(r"[0-9]{20}", number):
        candidate = number
    elif re.fullmatch(r"[0-9]{8}", number) and re.fullmatch(r"[0-9]{10}|[0-9]{12}", code):
        candidate = f"{code}-{number}"
    if "TYPE_CATEGORY_CONFLICT" in issues:
        cause = "直接阻断原因是票种与类别冲突，不是号码长度；当前程序暂停生成键。"
        comparison = "与20位正常样例的差别在票种/类别是否互相矛盾；号码同为20位不能证明分类一致。"
        required = "附件未展示原始invoice_category、映射后类别及fplx，不能仅凭本表确认具体冲突值。"
        action = "按source_record_id核对source_invoice.invoice_type、invoice_category与标准化fplx、invoice_category_std，再确认票据性质；不要直接改号码。"
        candidate = "仅看号码可形成候选，但分类冲突阻断；不是已生成的invoice_key。"
    elif "INVOICE_NUMBER_INVALID" in issues:
        cause = "标准化识别为号码空值、占位文本或全零，无法建立发票身份键。"
        comparison = "正常样例有可用于匹配的完整号码；本样例附件号码列为空。"
        required = "附件展示值不等于原始录入值，须核对source_invoice.invoice_number。"
        action = "核对原票与T&E原始号码；确认后补录正确号码，不自动猜号。"
    elif "INVOICE_NUMBER_FORMAT" in issues:
        cause = "VAT号码未满足8位或20位数字条件，当前程序将标准化号码置空，因此不能生成键。"
        comparison = "正常样例为20位数字，或8位数字且具备10/12位数字代码；本样例不满足对应号码格式。"
        required = "需回查原始号码与原票；不能凭长度推定应该删除或补齐哪一位。"
        action = "按原票更正录入；含连接号、19位或21位的号码均不自动修复。"
    else:
        cause = "本样例仅在号码/键维度作为正常对照，不表示整票业务检查通过。"
        comparison = "20位号按数电键条件直接作键；传统票使用代码-8位号码，不是所有票都拼接代码。"
        required = "下列为按附件显示值推导的候选键，不是本次数据库查询结果；实际值见CSTG invoice_key。"
        action = "可作号码格式对照；TYPE_UNKNOWN仍需核票种，REPEATED_INVOICE_REFERENCE仍需核报销引用。"
    other = []
    for token, description in (
        ("TYPE_UNKNOWN", "票种未映射，与号码格式是独立问题"),
        ("INVOICE_DATE_INVALID", "日期不满足条件，与号码问题分别处理"),
        ("PARTIAL_EXPENSE_MATCH", "费用匹配不完整，不是号码格式判断依据"),
        ("REPEATED_INVOICE_REFERENCE", "同键多来源引用，不等于已经重复报销"),
    ):
        if token in issues:
            other.append(description)
    return [shape, candidate, cause, comparison, "；".join(other) or "附件未显示其他上述问题", required, action]


def supplement(source, destination):
    if destination.exists():
        raise FileExistsError(str(destination))
    workbook = load_workbook(source)
    sheet = workbook["Q6 T&E号码"]
    if [sheet.cell(4, column).value for column in range(1, 8)] != [
        "发票代码", "发票号码", "票种", "开票日期", "销方名称", "系统识别的问题", "说明"]:
        raise ValueError("Q6模板字段与预期不一致，停止，避免错写")
    original = [[sheet.cell(row, column).value for column in range(1, 8)] for row in range(1, sheet.max_row + 1)]
    headings = ["号码检查明细", "按展示值推导的候选键（非数据库实测）", "直接原因", "与另一类样例的差异",
        "伴随问题（分别处理）", "现有样例的证据边界", "核对及处理建议"]
    sheet.cell(2, 1, "对照范围仅为号码与键：20位数电号满足票类条件时直接作键；传统票为10/12位代码-8位号码。票种/类别冲突独立阻断，不能统称号码错误。")
    count = 0
    for offset, title in enumerate(headings, 8):
        cell = sheet.cell(4, offset, title)
        cell._style = copy(sheet.cell(4, 7)._style)
        sheet.column_dimensions[cell.column_letter].width = 45 if offset != 9 else 32
    for row in range(5, sheet.max_row + 1):
        code, number, invoice_type, issue_date, seller, issues, old_note = original[row - 1]
        if issues is None:
            continue
        values = explain_example(code, number, issues)
        for column, value in enumerate(values, 8):
            cell = sheet.cell(row, column, value)
            cell._style = copy(sheet.cell(row, 7)._style)
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            cell.data_type = "s"
        sheet.row_dimensions[row].height = 110
        count += 1
    assert count == 13, f"预期13条Q6样例，实际{count}"
    for row in range(3, len(original) + 1):
        assert [sheet.cell(row, column).value for column in range(1, 8)] == original[row - 1]
    explanation = workbook.create_sheet("Q6详细说明")
    for row in [
        ["类别", "问题样例", "号码正常对照", "差异及处理"],
        ["号码为空/无效（3条）", "附件号码列为空，含INVOICE_NUMBER_INVALID", "有20位数电号码或8位传统号码及代码", "附件未提供原始输入，不能断言原始值就是空；回查原始号码。"],
        ["号码格式不合规（3条）", "263479067510000-16120；265120000045852503861；2012000001412520721", "20位纯数字，或10/12位代码+8位号码", "分别含连接号、21位、19位；不自动删位、补零或猜号。"],
        ["票种/类别冲突（3条）", "26127910310900955587；26937906921100020532；26519147675001233509", "号码同样可为20位，但票种与类别不能相互矛盾", "这3条号码都是20位。阻断原因是分类冲突，原附件缺少原始类别，具体冲突需CSTG对照。"],
        ["正常对照的范围（4条）", "问题组：未能生成键", "正常组：仅号码与键维度正常", "4条仍带TYPE_UNKNOWN，其中1条还有REPEATED_INVOICE_REFERENCE；不表示整票无问题。"],
        ["键规则：数电票", "数电号码20位，满足票类条件", "26937000000081965021", "键直接为20位号，不拼接空代码；号码形式不能单独认证票据类型。"],
        ["键规则：传统票", "代码10/12位+号码8位，满足VAT条件", "033002500311-04135708", "代码在前、号码在后，中间为连字符。两部分必须保留前导零。"],
        ["证据范围", "本附件基于原13条样例与当前代码规则补充解释", "没有新增远端查询或更改号码", "新增取数本提供source_record_id、原始类型/类别、标准化值及实际invoice_key，执行后可补确切冲突值。"],
    ]:
        explanation.append(row)
    for cell in explanation[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="28645F")
    for row in explanation:
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for column, width in (("A", 25), ("B", 65), ("C", 55), ("D", 85)):
        explanation.column_dimensions[column].width = width
    for row in range(2, explanation.max_row + 1):
        explanation.row_dimensions[row].height = 70
    explanation.freeze_panes = "A2"
    explanation.auto_filter.ref = explanation.dimensions
    sheet.freeze_panes = "H5"
    sheet.print_area = sheet.dimensions
    workbook.save(destination)
    workbook.close()
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    arguments = parser.parse_args()
    print(f"Q6补充样例数：{supplement(arguments.source, arguments.destination)}；输出：{arguments.destination}")