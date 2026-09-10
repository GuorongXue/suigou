"""本地导出 drawio 各页 PNG；传入 Markdown 时导出同名 PDF。"""
import base64, html, json, pathlib, subprocess, sys, tempfile, urllib.parse, zlib
import xml.etree.ElementTree as ET

sys.stdout.reconfigure(encoding="utf-8")
HERE = pathlib.Path(__file__).parent
SRC = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "康明斯数据中台-物理软件拓扑图.drawio"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def export_document(source):
    import markdown

    body = markdown.markdown(source.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "sane_lists"])
    style = """
    @page { size: A4 landscape; margin: 14mm; }
    body { font-family: 'Microsoft YaHei', sans-serif; font-size: 9pt; line-height: 1.55; color: #243447; }
    h1 { font-size: 20pt; border-bottom: 2px solid #4c6c8a; padding-bottom: 14px; }
    h2 { font-size: 15pt; margin-top: 25px; color: #213c57; }
    h3 { font-size: 11pt; margin-top: 20px; }
    h1, h2, h3, h4 { break-after: avoid; }
    table { border-collapse: collapse; width: 100%; font-size: 8pt; margin: 10px 0 16px; }
    thead { display: table-header-group; }
    tr { break-inside: avoid; }
    th, td { border: 1px solid #bcc8d1; padding: 6px 8px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
    th { background: #eaf0f5; font-weight: 600; }
    blockquote { margin: 12px 0; padding: 4px 12px; border-left: 3px solid #8ba7bd; background: #f5f8fa; }
    code { font-family: Consolas, 'Microsoft YaHei', monospace; font-size: 8pt; overflow-wrap: anywhere; }
    pre { white-space: pre-wrap; }
    a { color: #235b86; text-decoration: none; overflow-wrap: anywhere; }
    hr { border: 0; border-top: 1px solid #d9e1e6; margin: 20px 0; }
    """
    with tempfile.TemporaryDirectory(prefix="ccec-document-") as directory:
        work = pathlib.Path(directory)
        page = work / "document.html"
        page.write_text(f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>{html.escape(source.stem)}</title><style>{style}</style></head><body>{body}</body></html>', encoding="utf-8")
        temporary_pdf = work / "document.pdf"
        subprocess.run([CHROME, "--headless=new", f"--user-data-dir={work / 'profile'}",
                        f"--print-to-pdf={temporary_pdf}", "--no-pdf-header-footer",
                        "--disable-gpu", "--virtual-time-budget=10000", page.as_uri()],
                       check=True, capture_output=True, timeout=120)
        data = temporary_pdf.read_bytes()
        assert data.startswith(b"%PDF-"), "Invalid PDF output"
        destination = source.with_suffix(".pdf")
        destination.write_bytes(data)
        print("PDF ->", destination.name, len(data), "bytes")


if SRC.suffix.lower() == ".md":
    export_document(SRC)
    raise SystemExit(0)

root = ET.parse(SRC).getroot()
diagrams = root.findall("diagram")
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
