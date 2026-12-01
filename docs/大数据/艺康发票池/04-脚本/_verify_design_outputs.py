# -*- coding: utf-8 -*-
"""用 Office 原生渲染和结构检查验证发票池 Word / PPT 交付物。"""
import argparse
import json
from pathlib import Path
import sys
import tempfile
from zipfile import ZipFile

import fitz
from PIL import Image, ImageDraw, ImageFont
from docx import Document
from pptx import Presentation
import win32com.client

from _build_detail_design import OUT as WORD_PATH, FIG, validate_document
from _build_review_ppt import OUT as PPT_PATH, validate as validate_presentation


def contact_sheet(files, output, columns=3, tile=(480, 270)):
    margin, caption = 20, 32
    row_count = (len(files) + columns - 1) // columns
    sheet = Image.new('RGB', (columns * (tile[0] + margin) + margin, row_count * (tile[1] + caption + margin) + margin), '#E8EEEA')
    painter = ImageDraw.Draw(sheet)
    font = ImageFont.truetype('C:/Windows/Fonts/arial.ttf', 18)
    for index, filename in enumerate(files):
        image = Image.open(filename).convert('RGB')
        image.thumbnail(tile)
        left = margin + (index % columns) * (tile[0] + margin)
        top = margin + (index // columns) * (tile[1] + caption + margin)
        sheet.paste(image, (left + (tile[0] - image.width) // 2, top))
        painter.text((left + 5, top + tile[1] + 4), filename.stem, font=font, fill='#243630')
    sheet.save(output)


def render_word(directory):
    application = win32com.client.DispatchEx('Word.Application')
    application.Visible = False
    application.DisplayAlerts = 0
    document = None
    try:
        document = application.Documents.Open(str(WORD_PATH), ReadOnly=True, AddToRecentFiles=False)
        document.Repaginate()
        pdf_path = directory / 'word.pdf'
        document.ExportAsFixedFormat(str(pdf_path), 17)
    finally:
        if document is not None:
            document.Close(False)
        application.Quit(False)
    pdf = fitz.open(pdf_path)
    pages, images = [], []
    for index, page in enumerate(pdf):
        text = page.get_text()
        images.append(directory / ('word-' + str(index + 1).zfill(2) + '.png'))
        page.get_pixmap(matrix=fitz.Matrix(1.25, 1.25)).save(images[-1])
        pages.append({'page': index + 1, 'characters': len(text.strip()), 'first_lines': text.splitlines()[:5]})
        assert len(text.strip()) > 150, ('blank/near-blank Word page', index + 1)
    contact_sheet(images, directory / 'word-contact.png', columns=4, tile=(298, 422))
    pdf.close()
    return pages


def render_ppt(directory):
    application = win32com.client.Dispatch('PowerPoint.Application')
    presentation = application.Presentations.Open(str(PPT_PATH), True, False, False)
    images, overflows = [], []
    try:
        for index in range(1, presentation.Slides.Count + 1):
            slide = presentation.Slides.Item(index)
            for shape in slide.Shapes:
                if shape.Name.startswith('text:') and shape.HasTextFrame and shape.TextFrame2.HasText:
                    frame = shape.TextFrame2
                    available_width = shape.Width - frame.MarginLeft - frame.MarginRight
                    available_height = shape.Height - frame.MarginTop - frame.MarginBottom
                    bounds = frame.TextRange
                    if bounds.BoundWidth > available_width + 2 or bounds.BoundHeight > available_height + 2:
                        overflows.append({'slide': index, 'shape': shape.Name, 'width': bounds.BoundWidth, 'available_width': available_width, 'height': bounds.BoundHeight, 'available_height': available_height})
            image_path = directory / ('slide-' + str(index).zfill(2) + '.png')
            slide.Export(str(image_path), 'PNG', 1600, 900)
            images.append(image_path)
    finally:
        presentation.Close()
    contact_sheet(images, directory / 'ppt-contact.png')
    return overflows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--structure-only', action='store_true')
    parser.add_argument('--ppt-only', action='store_true')
    arguments = parser.parse_args()
    validate_document(Document(WORD_PATH))
    validate_presentation(Presentation(PPT_PATH))
    with ZipFile(WORD_PATH) as package:
        assert package.testzip() is None
        image_members = [name for name in package.namelist() if name.startswith('word/media/')]
        assert len(image_members) == 1
        assert package.read(image_members[0]) == FIG.read_bytes(), 'Word contains an outdated architecture image'
    with ZipFile(PPT_PATH) as package:
        assert package.testzip() is None
    print('PASS: DOCX/PPTX content and package integrity; embedded figure is current.')
    if arguments.structure_only:
        return
    directory = arguments.output_dir or Path(tempfile.mkdtemp(prefix='invoice-review-render-'))
    directory.mkdir(parents=True, exist_ok=True)
    print('RENDER_DIR:', directory, flush=True)
    report = {'word_pages': [] if arguments.ppt_only else render_word(directory)}
    print('WORD_PAGES:', len(report['word_pages']), flush=True)
    report['ppt_overflows'] = render_ppt(directory)
    (directory / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PPT_OVERFLOWS:', json.dumps(report['ppt_overflows'], ensure_ascii=False), flush=True)
    assert not report['ppt_overflows'], 'Native PowerPoint text bounds exceed their containers'
    print('PASS: native Office rendering and text bounds.')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()