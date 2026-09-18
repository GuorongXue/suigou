"""本地导出 drawio 各页 PNG；传入 Markdown 时导出同名 PDF。"""
import argparse
import base64, html, io, json, pathlib, re, subprocess, sys, tempfile, urllib.parse, zlib
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding="utf-8")
HERE = pathlib.Path(__file__).parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("source", nargs="?", type=pathlib.Path, default=HERE / "康明斯数据中台-物理软件拓扑图.drawio")
parser.add_argument("--page-id", action="append", default=[])
args = parser.parse_args()
SRC = args.source
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def export_document(source):
    import markdown
    from pypdf import PdfReader, PdfWriter

    text = source.read_text(encoding="utf-8")
    title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), source.stem)
    body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
    # Keep chapter links on the heading page rather than the preceding page.
    body = re.sub(
        r'(?:<p>)?<a id="([a-z][a-z0-9-]*)"></a>(?:</p>)?\s*<h2>(.*?)</h2>',
        lambda m: f'<h2 id="{m.group(1)}" class="chapter">{m.group(2)}</h2>',
        body,
        flags=re.S,
    )
    body = body.replace("<h2>目录</h2>", '<h2 class="contents-title">目录</h2>')
    # Companion files are delivered separately; do not embed temporary local paths.
    body = re.sub(r'<a href="(?!https?://|#)[^"]+">(.*?)</a>', r'\1', body, flags=re.S)
    style = """
    @page {
        size: A4 portrait; margin: 20mm 16mm 18mm;
        @top-left { content: __DOCUMENT_TITLE__; font: 8pt 'Microsoft YaHei', sans-serif; color: #68737d; }
        @bottom-right { content: '第 ' counter(page) ' 页'; font: 8pt 'Microsoft YaHei', sans-serif; color: #68737d; }
    }
    @page :first { @top-left { content: none; } }
    * { box-sizing: border-box; }
    body { font-family: 'Microsoft YaHei', sans-serif; font-size: 10pt; line-height: 1.6; color: #25313c; margin: 0; }
    h1 { font-size: 22pt; line-height: 1.4; margin: 4mm 0 8mm; padding-bottom: 5mm; border-bottom: 2px solid #314c65; }
    h2 { font-size: 15pt; line-height: 1.4; margin: 6mm 0 4mm; color: #233c53; }
    h2.chapter { margin-top: 7mm; padding-bottom: 3mm; border-bottom: 1px solid #c6cfd6; }
    #scope, #handover, #appendix-a, #appendix-b, #appendix-c { break-before: page; margin-top: 0; }
    h3 { font-size: 12pt; margin: 6mm 0 3mm; color: #263b4d; }
    h4 { font-size: 10.5pt; margin: 5mm 0 2mm; }
    h1, h2, h3, h4 { break-after: avoid; page-break-after: avoid; }
    p { margin: 3mm 0; orphans: 3; widows: 3; }
    ol, ul { padding-left: 6mm; margin: 3mm 0 4mm; }
    li { margin: 1.5mm 0; orphans: 2; widows: 2; }
    .contents-title { margin-top: 7mm; }
    .contents-title + ol { columns: 2; column-gap: 12mm; line-height: 1.9; }
    .contents-title + ol li { break-inside: avoid; }
    table { border-collapse: collapse; width: 100%; font-size: 8.7pt; line-height: 1.5; margin: 3mm 0 5mm; }
    thead { display: table-header-group; }
    tr { break-inside: avoid; }
    th, td { border: 1px solid #c2cbd2; padding: 2mm 2.2mm; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
    th:first-child, td:first-child { min-width: 16mm; overflow-wrap: normal; }
    th { background: #edf1f4; font-weight: 600; }
    tbody tr:nth-child(even) { background: #fafbfc; }
    blockquote { margin: 4mm 0; padding: 1mm 4mm; border-left: 3px solid #879cad; background: #f5f7f9; }
    code { font-family: Consolas, 'Microsoft YaHei', monospace; font-size: 0.95em; overflow-wrap: anywhere; }
    pre { white-space: pre-wrap; break-inside: avoid; }
    a { color: #2d587b; text-decoration: none; overflow-wrap: anywhere; }
    hr { border: 0; border-top: 1px solid #d9e1e6; margin: 6mm 0; }
    """.replace("__DOCUMENT_TITLE__", json.dumps(title, ensure_ascii=False))
    with tempfile.TemporaryDirectory(prefix="ccec-document-") as directory:
        work = pathlib.Path(directory)
        page = work / "document.html"
        page.write_text(f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(title)}</title><style>{style}</style></head><body>{body}</body></html>', encoding="utf-8")
        temporary_pdf = work / "document.pdf"
        subprocess.run([CHROME, "--headless=new", f"--user-data-dir={work / 'profile'}",
                        f"--print-to-pdf={temporary_pdf}", "--no-pdf-header-footer",
                        "--disable-gpu", "--virtual-time-budget=10000", page.as_uri()],
                       check=True, capture_output=True, timeout=120)
        data = temporary_pdf.read_bytes()
        assert data.startswith(b"%PDF-"), "Invalid PDF output"
        reader = PdfReader(io.BytesIO(data), strict=True)
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        destinations = reader.named_destinations
        for anchor, heading in re.findall(r'<h2 id="([^"]+)" class="chapter">(.*?)</h2>', body, re.S):
            destination = destinations.get(anchor, destinations.get(f"/{anchor}"))
            assert destination is not None, f"Missing PDF chapter destination: {anchor}"
            page_number = reader.get_destination_page_number(destination)
            writer.add_outline_item(html.unescape(re.sub(r"<[^>]+>", "", heading)), page_number)
        if destinations:
            writer.page_mode = "/UseOutlines"
        output = io.BytesIO()
        writer.write(output)
        data = output.getvalue()
        destination = source.with_suffix(".pdf")
        destination.write_bytes(data)
        print("PDF ->", destination.name, len(data), "bytes")


if SRC.suffix.lower() == ".md":
    if args.page_id:
        parser.error("--page-id applies only to drawio exports")
    export_document(SRC)
    raise SystemExit(0)

root = ET.parse(SRC).getroot()
diagrams = root.findall("diagram")
unknown_pages = set(args.page_id) - {d.get("id") for d in diagrams}
if unknown_pages:
    parser.error("unknown page ids: " + ", ".join(sorted(unknown_pages)))
full_xml = ET.tostring(root, encoding="unicode")


def page_model(d):
    """返回该页的 mxGraphModel Element（兼容 deflate+base64 压缩内容）。"""
    if len(d) > 0:
        return d.find(".//mxGraphModel")
    raw = zlib.decompress(base64.b64decode(d.text), -15).decode()
    return ET.fromstring(urllib.parse.unquote(raw))


def bounds(model):
    x1 = y1 = 1e9
    x2 = y2 = -1e9
    cells = {c.get("id"): c for c in model.iter("mxCell")}
    for c in model.iter("mxCell"):
        if c.get("vertex") != "1":
            continue
        g = c.find("mxGeometry")
        if g is None:
            continue
        x, y = float(g.get("x", 0)), float(g.get("y", 0))
        p = cells.get(c.get("parent"))
        while p is not None and p.get("id") not in ("0", "1"):
            pg = p.find("mxGeometry")
            if pg is not None:
                x += float(pg.get("x", 0)); y += float(pg.get("y", 0))
            p = cells.get(p.get("parent"))
        x2 = max(x2, x + float(g.get("width", 0))); y2 = max(y2, y + float(g.get("height", 0)))
        x1 = min(x1, x); y1 = min(y1, y)
    return x1, y1, x2, y2


for i, d in enumerate(diagrams):
    if args.page_id and d.get("id") not in args.page_id:
        continue
    name = d.get("name")
    x1, y1, x2, y2 = bounds(page_model(d))
    w, h = int(x2 - min(x1, 0) + 60), int(y2 - min(y1, 0) + 60)
    cfg = {"xml": full_xml, "page": i, "border": 20, "nav": False,
           "toolbar": None, "resize": False, "zoom": 1}
    page_html = (f'<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
                 f'<body style="margin:0;background:#ffffff">'
                 f'<div class="mxgraph" data-mxgraph="{html.escape(json.dumps(cfg))}"></div>'
                 f'<script src="viewer-static.min.js"></script></body></html>')
    hp = HERE / f"_page{i}.html"
    hp.write_text(page_html, encoding="utf-8")
    out = SRC.parent / f"{SRC.stem}-{name}.png"
    try:
        with tempfile.TemporaryDirectory(prefix="ccec-diagram-") as profile:
            subprocess.run([CHROME, "--headless=new", f"--user-data-dir={profile}", f"--screenshot={out}",
                            f"--window-size={w},{h}", "--force-device-scale-factor=2",
                            "--virtual-time-budget=20000", "--hide-scrollbars",
                            "--disable-gpu", hp.as_uri()], check=True, capture_output=True, timeout=120)
        assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"), "Invalid PNG output"
    finally:
        hp.unlink(missing_ok=True)
    print(name, f"{w}x{h}@2x ->", out.name, out.stat().st_size, "bytes")
