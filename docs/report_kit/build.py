"""Build a PDF report from a report folder.

    python build.py <report_dir>             build the PDF
    python build.py <report_dir> --pages     also render every page and a contact sheet to check layout
    python build.py <report_dir> --figures   render each figure alone, to work on one figure

A report folder holds report.json, content.html and figures.py; start from template/. The PDF goes
where report.json's "output" says. Working files go to <report_dir>/build/, which is not committed.
See SKILL.md for the writing, style and diagram guide.

Needs Python with Pillow, and Google Chrome or Microsoft Edge. PyMuPDF (`pip install pymupdf`) adds
bookmarks, metadata and the page previews; without it the PDF is still built, without those.
"""
import argparse
import html
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile

KIT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, KIT)

FONT_ZIP = "https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip"
FONT_FILES = ["Inter-Regular", "Inter-Italic", "Inter-Medium", "Inter-MediumItalic", "Inter-SemiBold",
              "Inter-SemiBoldItalic", "Inter-Bold", "Inter-BoldItalic", "Inter-ExtraBold"]
BROWSERS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser",
]


# ----------------------------------------------------------------------------- setup
def ensure_fonts():
    """Fetch Inter once. The figures are measured with it and the PDF embeds it."""
    folder = os.path.join(KIT, "fonts")
    if all(os.path.exists(os.path.join(folder, f + ".ttf")) for f in FONT_FILES):
        return
    os.makedirs(folder, exist_ok=True)
    print("downloading the Inter font", FONT_ZIP)
    data = urllib.request.urlopen(FONT_ZIP).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for f in FONT_FILES:
            with z.open(f"extras/ttf/{f}.ttf") as src, open(os.path.join(folder, f + ".ttf"), "wb") as out:
                out.write(src.read())


def find_browser():
    env = os.environ.get("REPORT_BROWSER")
    if env:
        return env
    for path in BROWSERS:
        if os.path.exists(path):
            return path
    for name in ("google-chrome", "chromium", "chrome", "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    raise SystemExit("No Chrome or Edge found. Set REPORT_BROWSER to the browser's executable.")


def load_meta(report_dir):
    with open(os.path.join(report_dir, "report.json"), encoding="utf-8") as f:
        meta = json.load(f)
    meta.setdefault("footer", meta["title"])
    meta.setdefault("output", "build/report.pdf")
    meta.setdefault("cover", True)
    for key in ("author", "subject", "keywords"):
        meta.setdefault(key, "")
    return meta


def load_figures(report_dir):
    path = os.path.join(report_dir, "figures.py")
    if not os.path.exists(path):
        return {}
    spec = importlib.util.spec_from_file_location("report_figures", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {name: fn() for name, fn in module.FIGURES.items()}


def file_url(path):
    return "file:///" + os.path.abspath(path).replace("\\", "/")


def css_string(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def print_pdf(browser, html_path, pdf_path):
    subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--allow-file-access-from-files", "--run-all-compositor-stages-before-draw",
                    "--generate-pdf-document-outline",  # a fallback; finish_pdf replaces it
                    f"--print-to-pdf={pdf_path}", file_url(html_path)],
                   check=True, capture_output=True)


# ----------------------------------------------------------------------------- build
def build_html(report_dir, meta, figs):
    with open(os.path.join(report_dir, "content.html"), encoding="utf-8") as f:
        body = f.read()

    def sub(m):
        if m.group(1) not in figs:
            raise SystemExit(f"content.html asks for figure '{m.group(1)}', which figures.py does not define")
        return figs[m.group(1)]

    body = re.sub(r"<!--FIG:(\w+)-->", sub, body)
    unused = sorted(set(figs) - set(re.findall(r"<!--FIG:(\w+)-->", open(os.path.join(report_dir, "content.html"),
                                                                       encoding="utf-8").read())))
    if unused:
        print("note: figures defined but not placed:", ", ".join(unused))
    footer = f"@page {{ @bottom-left {{ content: {css_string(meta['footer'])}; }} }}"
    if meta["cover"]:
        # restated after the footer: in Chrome the later rule wins over the :first page selector
        footer += " @page :first { @bottom-left { content: none; } @bottom-right { content: none; } }"
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<title>{html.escape(meta['title'])}</title>"
            f"<link rel='stylesheet' href='{file_url(os.path.join(KIT, 'style.css'))}'>"
            f"<style>{footer}</style></head><body>{body}</body></html>")


def headings(report_dir):
    """(level, label, title) for every h2 and h3, in order. Used for the PDF bookmarks."""
    with open(os.path.join(report_dir, "content.html"), encoding="utf-8") as f:
        text = f.read()
    out = []
    for m in re.finditer(r"<(h2|h3)[^>]*>(.*?)</\1>", text, flags=re.S):
        inner = m.group(2)
        num = re.search(r'<span class="n">([^<]*)</span>', inner)
        title = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r'<span class="n">[^<]*</span>', "", inner))).strip()
        label = f"{num.group(1)} {title}" if num and num.group(1) else title
        out.append((1 if m.group(1) == "h2" else 2, label, title))
    return out


def finish_pdf(raw, out, meta, report_dir):
    try:
        import pymupdf
    except ImportError:
        try:
            import fitz as pymupdf
        except ImportError:
            shutil.copyfile(raw, out)
            print("PyMuPDF not installed: PDF written without bookmarks or metadata")
            return None
    doc = pymupdf.open(raw)

    def norm(s):
        return re.sub(r"\s+", " ", s).strip().lower()

    pages = [norm(p.get_text()) for p in doc]
    toc, page = [], 1 if meta["cover"] else 0
    for level, label, title in headings(report_dir):
        found = None
        for key in (norm(label), norm(title)):
            found = next((i for i in range(page, len(pages)) if key in pages[i]), None)
            if found is not None:
                break
        if found is None:
            print("bookmark skipped, heading not found:", label)
            continue
        page = found
        toc.append([level, label, found + 1])
    doc.set_toc(toc)
    doc.set_metadata({"title": meta["title"], "author": meta["author"], "subject": meta["subject"],
                      "keywords": meta["keywords"], "creator": "", "producer": ""})
    doc.save(out, garbage=3, deflate=True)
    return doc


def render_pages(doc, folder, dpi=80):
    from PIL import Image, ImageDraw
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        os.remove(os.path.join(folder, f))
    paths = []
    for i, page in enumerate(doc):
        p = os.path.join(folder, f"p{i + 1:02d}.png")
        page.get_pixmap(dpi=dpi).save(p)
        paths.append(p)
    ims = [Image.open(p) for p in paths]
    w, h = ims[0].size
    tw, th, cols = int(w * 0.42), int(h * 0.42), 8
    rows = (len(ims) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (tw + 10) + 10, rows * (th + 24) + 10), "white")
    draw = ImageDraw.Draw(sheet)
    for i, im in enumerate(ims):
        r, c = divmod(i, cols)
        x, y = 10 + c * (tw + 10), 10 + r * (th + 24)
        sheet.paste(im.resize((tw, th)), (x, y + 14))
        draw.rectangle([x - 1, y + 13, x + tw, y + 14 + th], outline="#999999")
        draw.text((x, y), f"p{i + 1}", fill="black")
    sheet.save(os.path.join(folder, "contact.png"))


def build_figures_only(report_dir, figs, browser, work):
    parts = "".join(f'<div class="pg"><div class="nm">{n}</div><figure><div class="frame">{svg}</div></figure></div>'
                    for n, svg in figs.items())
    page = ("<!doctype html><html><head><meta charset='utf-8'>"
            f"<link rel='stylesheet' href='{file_url(os.path.join(KIT, 'style.css'))}'>"
            "<style>.pg{break-after:page}.nm{font:600 8pt Inter;color:#9aa5b1;margin-bottom:4pt}"
            "@page{@bottom-left{content:none}@bottom-right{content:none}}</style>"
            f"</head><body>{parts}</body></html>")
    html_path = os.path.join(work, "figures.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(page)
    pdf = os.path.join(work, "figures.pdf")
    print_pdf(browser, html_path, pdf)
    print("wrote", pdf)
    try:
        import pymupdf
        doc = pymupdf.open(pdf)
        folder = os.path.join(work, "figures")
        os.makedirs(folder, exist_ok=True)
        for (name, _), page_ in zip(figs.items(), doc):
            page_.get_pixmap(dpi=110).save(os.path.join(folder, f"{name}.png"))
        print("figure previews in", folder)
    except ImportError:
        pass


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("report_dir")
    ap.add_argument("--pages", action="store_true", help="render every page and a contact sheet")
    ap.add_argument("--figures", action="store_true", help="render each figure alone and stop")
    args = ap.parse_args()

    report_dir = os.path.abspath(args.report_dir)
    ensure_fonts()
    meta = load_meta(report_dir)
    figs = load_figures(report_dir)
    browser = find_browser()
    work = os.path.join(report_dir, "build")
    os.makedirs(work, exist_ok=True)

    if args.figures:
        build_figures_only(report_dir, figs, browser, work)
        return

    html_path = os.path.join(work, "report.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(build_html(report_dir, meta, figs))
    raw = os.path.join(work, "report_raw.pdf")
    print_pdf(browser, html_path, raw)
    out = os.path.normpath(os.path.join(report_dir, meta["output"]))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    doc = finish_pdf(raw, out, meta, report_dir)
    print("wrote", out, f"({doc.page_count} pages)" if doc else "")
    if doc is not None:
        fonts = sorted({f[3].split("+")[-1] for p in doc for f in p.get_fonts()})
        if not any(f.startswith("Inter") for f in fonts):
            print("warning: Inter is not embedded; fonts found:", fonts)
        if args.pages:
            render_pages(doc, os.path.join(work, "pages"))
            print("page previews and contact.png in", os.path.join(work, "pages"))


if __name__ == "__main__":
    main()
