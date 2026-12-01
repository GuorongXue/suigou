# 一次性提取脚本：docx 文本 + xlsx 概要，输出到 _extracted/ 目录
import sys, os, re, zipfile, json
sys.stdout.reconfigure(encoding='utf-8')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, '01-客户材料')
OUT = os.path.join(ROOT, '03-提取文本')
os.makedirs(OUT, exist_ok=True)

def docx_text(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read('word/document.xml').decode('utf-8')
    # 段落分隔
    xml = re.sub(r'</w:p>', '\n', xml)
    xml = re.sub(r'<w:tab[^>]*/>', '\t', xml)
    xml = re.sub(r'<w:br[^>]*/>', '\n', xml)
    # 表格单元格分隔
    xml = re.sub(r'</w:tc>', ' | ', xml)
    xml = re.sub(r'</w:tr>', '\n', xml)
    text = re.sub(r'<[^>]+>', '', xml)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text

for fn in os.listdir(BASE):
    if fn.endswith('.docx') and not fn.startswith('~'):
        p = os.path.join(BASE, fn)
        try:
            t = docx_text(p)
            outp = os.path.join(OUT, fn.replace('.docx', '.txt'))
            with open(outp, 'w', encoding='utf-8') as f:
                f.write(t)
            print(f'{fn}: {len(t)} chars -> {os.path.basename(outp)}')
        except Exception as e:
            print(f'{fn}: ERROR {e}')

# xlsx 概要
from openpyxl import load_workbook
for fn in os.listdir(BASE):
    if fn.endswith('.xlsx') and not fn.startswith('~'):
        p = os.path.join(BASE, fn)
        wb = load_workbook(p, read_only=True, data_only=True)
        lines = []
        for ws in wb.worksheets:
            lines.append(f'=== Sheet: {ws.title} dims={ws.calculate_dimension()} max_row={ws.max_row} max_col={ws.max_column}')
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 30: 
                    lines.append('... (truncated)')
                    break
                vals = ['' if v is None else str(v) for v in row]
                lines.append(' | '.join(vals))
        outp = os.path.join(OUT, fn.replace('.xlsx', '.txt'))
        with open(outp, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines))
        print(f'{fn}: sheets={[w.title for w in wb.worksheets]} -> {os.path.basename(outp)}')

# pdf 文本
from pypdf import PdfReader
for fn in os.listdir(BASE):
    if fn.endswith('.pdf'):
        p = os.path.join(BASE, fn)
        r = PdfReader(p)
        txt = []
        for i, pg in enumerate(r.pages):
            txt.append(f'===== Page {i+1} =====')
            txt.append(pg.extract_text() or '')
        # 输出名与历史提取保持一致（去掉文件名里的 " (1)"）
        outp = os.path.join(OUT, fn.replace(' (1)', '').replace('.pdf', '.txt'))
        with open(outp, 'w', encoding='utf-8') as f:
            f.write('\n'.join(txt))
        print(f'{fn}: {len(r.pages)} pages -> {os.path.basename(outp)}')
print('DONE')
