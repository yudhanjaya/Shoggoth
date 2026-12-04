"""What Shoggoth can do with a file someone attaches in a chat: extension -> handler.

The handlers:
  text       read directly (text, code, CSV, JSON, Markdown, HTML and the like)
  image      passed to a vision model as image content
  pdf-text   read with `pdftotext -layout` when poppler is installed; a PDF with no text in it (a scan) has every page
             rendered with `pdftoppm` as well, for a model that can look at pictures
  pdf-scan   pages rendered to images with `pdftoppm`, for a vision model
  sheet      .xlsx, .ods and the old .xls, read here into CSV text, one block per sheet
  docx       .docx, .odt and the old .doc, read here into plain text, tables as rows of cells

.xlsx, .ods, .docx and .odt are zip files of XML, so the standard library reads them; no package or tool is needed. The old
binary .xls and .doc (Office 97 to 2003) are read with xlrd, which is kept in _vendor: xlrd reads .xls, and its compound file
reader opens a .doc, whose text Shoggoth then picks out itself.

An attachment is written as it came and never run. read_for_chat() writes what Shoggoth read out of it (a .txt beside it, or page
images in a folder beside it), and the chat is pointed at those. Nothing in the file is executed: poppler only reads it, and the
XML is parsed by expat, which resolves no external entities and refuses entity expansion bombs.
"""
import csv
import io
import os
import re
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
import sys
import zipfile

import store

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "_vendor"))

MAX_BYTES = 50 * 1024 * 1024        # one attachment
MAX_NAME = 120                      # bytes in a file name

TEXT = {
    "txt", "text", "md", "markdown", "rst", "org", "csv", "tsv", "json", "jsonl", "ndjson", "yaml", "yml", "toml",
    "ini", "cfg", "conf", "log", "html", "htm", "xml", "css", "scss", "less", "js", "mjs", "cjs", "jsx", "ts", "tsx",
    "vue", "svelte", "py", "rb", "go", "rs", "java", "kt", "kts", "c", "h", "cc", "cpp", "hpp", "cs", "php", "sh",
    "bash", "zsh", "fish", "sql", "r", "lua", "pl", "swift", "scala", "tex", "diff", "patch", "env",
}
IMAGE = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "tif", "tiff", "avif", "heic"}
PDF = {"pdf"}
SHEET = {"xlsx", "xlsm", "ods", "xls"}
DOCX = {"docx", "odt", "doc"}

HANDLERS = {
    "text": {"label": "Read as text"},
    "image": {"label": "Image"},
    "pdf-text": {"label": "PDF, read as text", "tool": "pdftotext", "missing": "PDF, needs pdftotext (poppler-utils)"},
    "pdf-scan": {"label": "PDF, pages as images", "tool": "pdftoppm", "missing": "PDF, needs pdftoppm (poppler-utils)"},
    "sheet": {"label": "Spreadsheet, read as CSV"},
    "docx": {"label": "Document, read as text"},
    "unsupported": {"label": "Shoggoth can't open this file type yet"},
}
CANT_READ = {"unsupported"}

# What reading may cost. A file inside a zip is refused past MAX_XML (a zip bomb unpacks to far more than it weighs); the text
# written for the chat stops at MAX_TEXT. A scanned PDF has every page rendered, PAGE_BATCH pages to each run of pdftoppm so
# a long one doesn't run out of time; past SEND_PAGES pages it is too long for a model to look at in one go, and the chat says so.
MAX_XML = 64 * 1024 * 1024
MAX_TEXT = 2 * 1024 * 1024
PAGE_BATCH = 20
SEND_PAGES = 20
MAX_ROWS = 20000                    # per sheet
MAX_REPEAT = 1000                   # an .ods cell or row "repeated" more times than this is the empty tail of the sheet
PDF_TIMEOUT = 90                    # seconds for pdftotext, or for one batch of pages from pdftoppm

BAD_CHARS = re.compile("[\u0000-\u001F\u007F-\u009F\u200E\u200F\u202A-\u202E\u2066-\u2069]")
SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


def installed(tool):
    """Whether a command-line tool is on PATH. It is the only thing that makes pdf-text or pdf-scan possible."""
    return bool(shutil.which(tool))


def extension(name):
    """The lower-case extension without its dot, or "" when the name has none (README, Makefile, .env)."""
    base = os.path.basename(str(name or "").replace("\\", "/"))
    i = base.rfind(".")
    return base[i + 1:].lower() if i > 0 else ""


def handler_for(name):
    """The handler Shoggoth will use for a file with this name."""
    ext = extension(name)
    if ext in IMAGE:
        return "image"
    if ext in PDF:
        if installed("pdftotext"):
            return "pdf-text"
        return "pdf-scan" if installed("pdftoppm") else "pdf-text"
    if ext in SHEET:
        return "sheet"
    if ext in DOCX:
        return "docx"
    if not ext or ext in TEXT:
        return "text"
    return "unsupported"


def describe(name):
    """{handler, label, available, needs, ext}: the handler, the words the composer shows, and whether it can be used now."""
    h = handler_for(name)
    info = HANDLERS[h]
    tool = info.get("tool")
    available = h not in CANT_READ and (not tool or installed(tool))
    label = info["label"]
    if not available and info.get("missing"):
        label = info["missing"]
    return {"handler": h, "label": label, "available": available, "needs": tool, "ext": extension(name)}


def clean_name(name):
    """A file name Shoggoth will write, or ValueError. Folder parts are refused rather than trimmed, so nothing lands outside the
    attachments folder; control and direction-changing characters are refused because they make a name read as another."""
    if not isinstance(name, str):
        raise ValueError("Give the file a name.")
    name = name.strip()
    if not name:
        raise ValueError("Give the file a name.")
    if "/" in name or "\\" in name:
        raise ValueError("A file's name can't include a folder.")
    if name in (".", ".."):
        raise ValueError("That isn't a file name.")
    if BAD_CHARS.search(name):
        raise ValueError("That file's name has characters Shoggoth won't write.")
    if len(name.encode("utf8")) > MAX_NAME:
        raise ValueError("That file's name is longer than %d bytes." % MAX_NAME)
    return name


def save(folder, name, data):
    """Write one attachment into folder (made if needed). A name already in use gets -1, -2 and so on. Returns the full path.

    The bytes are written as they came. Nothing in them is read, parsed or run."""
    name = clean_name(name)
    data = bytes(data or b"")
    if len(data) > MAX_BYTES:
        raise ValueError("That file is %d MB. Attach one up to %d MB." % (_mb(len(data)), _mb(MAX_BYTES)))
    os.makedirs(folder, exist_ok=True)
    base, ext = os.path.splitext(name)
    for i in range(1000):
        path = os.path.join(folder, name if i == 0 else "%s-%d%s" % (base, i, ext))
        try:
            with open(path, "xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            continue
    raise ValueError("There are too many files called %s in this chat." % name)


def save_for_chat(task, name, data):
    """Save one attachment for a chat: under attachments/ in the chat's own folder, or in Shoggoth's per-chat scratch folder when
    the chat has no folder of its own. Returns {path, handler, label} for the composer."""
    if not task or not task.get("id"):
        raise ValueError("Choose a chat first.")
    if task.get("kind") == "job":
        raise ValueError("Attachments go in a chat, not a background job.")
    sid = str(task.get("id"))
    if not SAFE_ID.fullmatch(sid):
        raise ValueError("That chat id isn't one Shoggoth made.")
    d = describe(name)
    folder = os.path.join(store.data_dir(), "cowork", "scratch", sid, "attachments") if task.get("home") \
        else os.path.join(task["cwd"], "attachments")
    path = save(folder, name, data)
    out = {"path": path, "handler": d["handler"], "label": d["label"], "available": d["available"]}
    if d["available"]:
        out.update(read_for_chat(path, d["handler"]))
    return out


# ---------------------------------------------------------------- reading what was attached
def read_for_chat(path, handler):
    """Read an attachment into something the chat can use. Returns some of {text, pages, label, note}:
    text    the path of a .txt beside the file with what was read out of it
    pages   paths of page images (a scanned PDF), for a model that can look at pictures
    folder  the folder the page images are in
    label   the chip's words once it has been read ("PDF, 12 pages read as text")
    too_many  set when there are more pages than SEND_PAGES: the chat can't take them all at once
    note    why it couldn't be read; the chat then gets the file's path alone.
    Text, code and images need nothing: the chat reads those as they are."""
    try:
        if handler == "pdf-text":
            return _pdf_text(path)
        if handler == "pdf-scan":
            return _pdf_pages(path)
        if handler == "sheet":
            text, n = {"ods": _ods, "xls": _xls}.get(extension(path), _xlsx)(path)
            return dict(_write_text(path, text), label="Spreadsheet, %d sheet%s read as CSV" % (n, "" if n == 1 else "s"))
        if handler == "docx":
            text = {"odt": _odt, "doc": _doc}.get(extension(path), _docx)(path)
            return dict(_write_text(path, text), label="Document, read as text")
    except (ValueError, OSError, zipfile.BadZipFile, ET.ParseError, KeyError, subprocess.SubprocessError) as e:
        return {"note": _why(e), "label": "Couldn't read this file, so the chat gets it as it is"}
    return {}


def _why(e):
    if isinstance(e, zipfile.BadZipFile):
        return "It isn't a file of that type, or it is damaged."
    if isinstance(e, ET.ParseError):
        return "Part of it is damaged, so it couldn't be read."
    if isinstance(e, subprocess.TimeoutExpired):
        return "Reading it took too long."
    return str(e) or "It couldn't be read."


def _beside(path, suffix):
    """A path beside the attachment that isn't taken: report.pdf -> report.pdf.txt, report.pdf-1.txt..."""
    for i in range(1000):
        p = path + ("" if i == 0 else "-%d" % i) + suffix
        if not os.path.lexists(p):
            return p
    raise ValueError("There are too many files called %s in this chat." % os.path.basename(path))


def _write_text(path, text):
    text = (text or "").strip()
    if not text:
        raise ValueError("There is no text in it.")
    cut = len(text.encode("utf8")) > MAX_TEXT
    if cut:
        text = text.encode("utf8")[:MAX_TEXT].decode("utf8", "ignore") + "\n\n[Shoggoth stopped here: the rest is longer than %d MB.]\n" % (MAX_TEXT // (1024 * 1024))
    out = _beside(path, ".txt")
    with open(out, "x", encoding="utf8") as f:
        f.write(text + "\n")
    return {"text": out} if not cut else {"text": out, "note": "Only the first %d MB of its text was kept." % (MAX_TEXT // (1024 * 1024))}


def _run(cmd):
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=PDF_TIMEOUT)
    if r.returncode != 0:
        msg = r.stderr.decode("utf8", "replace").strip().splitlines()
        raise ValueError("Poppler couldn't read it" + (": " + msg[-1][:200] if msg else "."))
    return r.stdout


def _pdf_count(path):
    """How many pages the PDF says it has, or 0 when pdfinfo isn't there or can't tell."""
    if not installed("pdfinfo"):
        return 0
    try:
        m = re.search(rb"^Pages:\s+(\d+)", _run(["pdfinfo", "--", path]), re.M)
    except (ValueError, OSError, subprocess.SubprocessError):
        return 0
    return int(m.group(1)) if m else 0


def _pdf_text(path):
    """pdftotext -layout. A PDF with next to no text is a scan: its first pages are rendered as well, when pdftoppm is there."""
    text = _run(["pdftotext", "-layout", "-enc", "UTF-8", "--", path, "-"]).decode("utf8", "replace")
    pages = _pdf_count(path)
    if len(re.sub(r"\s+", "", text)) < 20 * max(1, min(pages, 5)):
        if installed("pdftoppm"):
            out = _pdf_pages(path)
            out["label"] = "PDF with no text in it, " + out["label"][len("PDF, "):]
            return out
        raise ValueError("There is no text in it; it may be a scan. Install poppler-utils' pdftoppm to send its pages as pictures.")
    out = _write_text(path, text)
    out["label"] = "PDF, %d page%s read as text" % (pages, "" if pages == 1 else "s") if pages else "PDF, read as text"
    return out


def _pdf_pages(path):
    """Every page as a PNG in a folder beside the PDF (report.pdf.pages/page-01.png...). pdftoppm is run on PAGE_BATCH pages at
    a time, each run with its own PDF_TIMEOUT, so a long scan is rendered to its last page instead of timing out part way."""
    folder = _beside(path, ".pages")
    os.makedirs(folder)
    out = os.path.join(folder, "page")
    total = _pdf_count(path)
    if total:
        for first in range(1, total + 1, PAGE_BATCH):
            _run(["pdftoppm", "-png", "-r", "110", "-f", str(first), "-l", str(min(total, first + PAGE_BATCH - 1)), "--", path, out])
    else:                               # pdfinfo couldn't count them: one run for the whole file
        _run(["pdftoppm", "-png", "-r", "110", "--", path, out])
    pages = sorted((n for n in os.listdir(folder) if re.fullmatch(r"page-\d+\.png", n)), key=lambda n: int(n[5:-4]))
    pages = [os.path.join(folder, n) for n in pages]
    if not pages:
        raise ValueError("It has no pages Shoggoth could render.")
    n = len(pages)
    label = "PDF, %d page%s as pictures" % (n, "" if n == 1 else "s")
    if total > n:
        label += " (of %d)" % total
    result = {"pages": pages, "folder": folder, "label": label}
    if n > SEND_PAGES:
        result["too_many"] = True
        result["label"] += ", too many to send at once, so the chat looks at them a few at a time"
    return result


def _zip_xml(z, member):
    """Parse one XML file in a zip, refusing one that unpacks past MAX_XML."""
    info = z.getinfo(member)
    if info.file_size > MAX_XML:
        raise ValueError("Part of it unpacks to more than %d MB, so Shoggoth didn't read it." % (MAX_XML // (1024 * 1024)))
    with z.open(info) as f:
        data = f.read(MAX_XML + 1)
    if len(data) > MAX_XML:
        raise ValueError("Part of it unpacks to more than %d MB, so Shoggoth didn't read it." % (MAX_XML // (1024 * 1024)))
    return ET.fromstring(data)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    for r in rows:
        while r and r[-1] == "":
            r = r[:-1]
        w.writerow(r)
    return buf.getvalue().rstrip("\n")


def _col(ref):
    """A1 -> 0, B7 -> 1, AA3 -> 26."""
    n = 0
    for ch in re.match(r"[A-Z]*", ref or "").group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xlsx(path):
    """Every sheet of an .xlsx as CSV under its name. Formulas give their last saved value, as Excel shows it."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in _zip_xml(z, "xl/sharedStrings.xml"):
                shared.append(_shared_text(si))
        wb = _zip_xml(z, "xl/workbook.xml")
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for r in _zip_xml(z, "xl/_rels/workbook.xml.rels"):
                rels[r.get("Id")] = r.get("Target", "")
        sheets = []
        for el in wb.iter():
            if _local(el.tag) == "sheet":
                rid = next((v for k, v in el.attrib.items() if _local(k) == "id"), None)
                target = rels.get(rid, "")
                target = target.lstrip("/") if target.startswith("/") else "xl/" + target
                sheets.append((el.get("name") or "Sheet", os.path.normpath(target).replace(os.sep, "/")))
        blocks = []
        for name, member in sheets:
            if member not in names:
                continue
            rows = []
            for row in _zip_xml(z, member).iter():
                if _local(row.tag) != "row":
                    continue
                if len(rows) >= MAX_ROWS:
                    rows.append(["[Shoggoth stopped at %d rows]" % MAX_ROWS])
                    break
                try:
                    at = int(row.get("r") or 0) - 1      # Excel leaves empty rows out; keep the gap, up to MAX_REPEAT of it
                except ValueError:
                    at = -1
                rows.extend([] for _ in range(min(max(0, at - len(rows)), MAX_REPEAT)))
                cells = {}
                for i, c in enumerate(x for x in row if _local(x.tag) == "c"):
                    col = _col(c.get("r")) if c.get("r") else i
                    if col < 0 or col > 16383:
                        continue
                    kind, v = c.get("t"), None
                    for x in c:
                        if _local(x.tag) == "v":
                            v = x.text or ""
                        elif _local(x.tag) == "is":
                            v = "".join(t.text or "" for t in x.iter() if _local(t.tag) == "t")
                    if v is None:
                        continue
                    if kind == "s":
                        try:
                            v = shared[int(v)]
                        except (ValueError, IndexError):
                            v = ""
                    elif kind == "b":
                        v = "TRUE" if v == "1" else "FALSE"
                    cells[col] = v
                if cells:
                    width = max(cells) + 1
                    rows.append([cells.get(i, "") for i in range(width)])
                else:
                    rows.append([])
            blocks.append("## Sheet: %s\n%s" % (name, _csv(rows)))
    if not blocks:
        raise ValueError("It has no sheets Shoggoth could read.")
    return "\n\n".join(blocks), len(blocks)


def _shared_text(si):
    """One shared string: a plain <t>, or rich-text runs <r><t>. The phonetic guide (<rPh>) Japanese files carry is left out."""
    out = []
    for x in si:
        if _local(x.tag) == "t":
            out.append(x.text or "")
        elif _local(x.tag) == "r":
            out.extend(t.text or "" for t in x if _local(t.tag) == "t")
    return "".join(out)


def _ods(path):
    """Every table of an .ods as CSV under its name."""
    with zipfile.ZipFile(path) as z:
        root = _zip_xml(z, "content.xml")
    blocks = []
    for table in root.iter():
        if _local(table.tag) != "table":
            continue
        name = next((v for k, v in table.attrib.items() if _local(k) == "name"), "Sheet")
        rows = []
        for row in table.iter():
            if _local(row.tag) != "table-row":
                continue
            cells = []
            for c in row:
                if _local(c.tag) not in ("table-cell", "covered-table-cell"):
                    continue
                v = "\n".join(_odf_text(p) for p in c if _local(p.tag) == "p")
                rep = _repeat(c, "number-columns-repeated")
                cells.extend([v] * (rep if v else min(rep, MAX_REPEAT)))
            while cells and cells[-1] == "":
                cells.pop()
            for _ in range(min(_repeat(row, "number-rows-repeated"), 1 if not cells else MAX_REPEAT)):
                rows.append(cells)
                if len(rows) > MAX_ROWS:
                    break
            if len(rows) > MAX_ROWS:
                rows = rows[:MAX_ROWS] + [["[Shoggoth stopped at %d rows]" % MAX_ROWS]]
                break
        while rows and not rows[-1]:
            rows.pop()
        blocks.append("## Sheet: %s\n%s" % (name, _csv(rows)))
    if not blocks:
        raise ValueError("It has no sheets Shoggoth could read.")
    return "\n\n".join(blocks), len(blocks)


def _repeat(el, attr):
    for k, v in el.attrib.items():
        if _local(k) == attr:
            try:
                return max(1, int(v))
            except ValueError:
                return 1
    return 1


def _odf_text(el):
    """The text of an ODF paragraph: spans, tabs, line breaks and runs of spaces (<text:s text:c="3"/>)."""
    out = [el.text or ""]
    for x in el:
        t = _local(x.tag)
        if t == "tab":
            out.append("\t")
        elif t == "line-break":
            out.append("\n")
        elif t == "s":
            out.append(" " * min(_repeat(x, "c"), 100))
        elif t not in ("annotation", "note"):
            out.append(_odf_text(x))
        out.append(x.tail or "")
    return "".join(out)


def _odt(path):
    with zipfile.ZipFile(path) as z:
        root = _zip_xml(z, "content.xml")
    body = next((x for x in root.iter() if _local(x.tag) == "text"), root)
    lines = []

    def walk(el):
        for x in el:
            t = _local(x.tag)
            if t in ("p", "h"):
                lines.append(_odf_text(x))
            elif t == "table":
                for row in x.iter():
                    if _local(row.tag) == "table-row":
                        lines.append(" | ".join(" ".join(_odf_text(p) for p in c.iter() if _local(p.tag) in ("p", "h"))
                                                for c in row if _local(c.tag) == "table-cell"))
                lines.append("")
            elif t not in ("tracked-changes", "sequence-decls"):
                walk(x)
    walk(body)
    return "\n".join(lines)


def _docx(path):
    """The body of a .docx as plain text: one line per paragraph, a table as rows of cells split by |."""
    with zipfile.ZipFile(path) as z:
        root = _zip_xml(z, "word/document.xml")
    body = next((x for x in root if _local(x.tag) == "body"), root)
    lines = []

    def para(p):
        out = []
        for x in p.iter():
            t = _local(x.tag)
            if t == "t":
                out.append(x.text or "")
            elif t == "tab":
                out.append("\t")
            elif t in ("br", "cr"):
                out.append("\n")
        return "".join(out)

    for el in body:
        t = _local(el.tag)
        if t == "p":
            lines.append(para(el))
        elif t == "tbl":
            for tr in el.iter():
                if _local(tr.tag) == "tr":
                    lines.append(" | ".join(" ".join(para(p) for p in tc.iter() if _local(p.tag) == "p")
                                            for tc in tr if _local(tc.tag) == "tc"))
            lines.append("")
        elif t == "sdt":
            lines.extend(para(p) for p in el.iter() if _local(p.tag) == "p")
    return "\n".join(lines)


# ---------------------------------------------------------------- Office 97 to 2003: .xls and .doc
def _xls(path):
    """Every sheet of an old binary .xls as CSV under its name, read with the vendored xlrd. Like _xlsx, a formula gives its
    last saved value; a date is written as 2024-03-01 (with the time when it has one)."""
    import xlrd
    with open(path, "rb") as f:
        data = f.read()
    _not_rtf_or_html(data, "xlsx")
    try:
        book = xlrd.open_workbook(file_contents=data, logfile=io.StringIO(), on_demand=True)
    except xlrd.XLRDError as e:
        raise ValueError(_old_office_why(e)) from None
    except Exception:                   # xlrd fails in many ways on a damaged file; any of them means the same thing here
        raise ValueError("It isn't a file of that type, or it is damaged.") from None
    blocks = []
    try:
        for i in range(book.nsheets):
            sh = book.sheet_by_index(i)
            rows = []
            for r in range(sh.nrows):
                if r >= MAX_ROWS:
                    rows.append(["[Shoggoth stopped at %d rows]" % MAX_ROWS])
                    break
                rows.append([_xls_cell(c, book.datemode) for c in sh.row(r)])
            blocks.append("## Sheet: %s\n%s" % (sh.name or "Sheet", _csv(rows)))
            book.unload_sheet(i)
    except Exception:
        raise ValueError("Part of it is damaged, so it couldn't be read.") from None
    finally:
        book.release_resources()
    if not blocks:
        raise ValueError("It has no sheets Shoggoth could read.")
    return "\n\n".join(blocks), len(blocks)


def _xls_cell(c, datemode):
    import xlrd
    if c.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if c.ctype == xlrd.XL_CELL_NUMBER:
        v = c.value
        return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)
    if c.ctype == xlrd.XL_CELL_DATE:
        try:
            d = xlrd.xldate.xldate_as_datetime(c.value, datemode)
        except (xlrd.xldate.XLDateError, ValueError, OverflowError):
            return repr(c.value)
        return d.date().isoformat() if d.time() == d.min.time() else d.isoformat(" ")
    if c.ctype == xlrd.XL_CELL_BOOLEAN:
        return "TRUE" if c.value else "FALSE"
    if c.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(c.value, "#ERROR")
    return str(c.value)


# The characters Word keeps in a .doc's text that aren't text: field codes run from 0x13 to 0x14 (what the field shows follows,
# up to 0x15), 0x07 ends a table cell or a table row, and the rest mark pictures, notes and breaks.
_DOC_KEEP = {"\r": "\n", "\x0b": "\n", "\x0c": "\n", "\x0e": "\n", "\t": "\t", "\x1e": "-", "\xa0": " "}


def _doc(path):
    """The body of an old binary .doc (Word 97 to 2003) as plain text: one line per paragraph, a table as rows of cells split
    by |, as _docx writes them. xlrd's compound file reader opens the file. Word keeps a piece table in it that says where
    each run of the text is and whether it is stored as one byte a letter or two, and a list of paragraph properties that
    says which paragraphs end a table row."""
    import xlrd.compdoc
    with open(path, "rb") as f:
        data = f.read()
    _not_rtf_or_html(data, "docx")
    damaged = "Part of it is damaged, so it couldn't be read."
    try:
        try:
            cd = xlrd.compdoc.CompDoc(data, logfile=io.StringIO())
            word = cd.get_named_stream("WordDocument")
        except Exception:               # as in _xls: a damaged file can fail inside xlrd in many ways
            raise ValueError("It isn't a Word file, or it is damaged.") from None
        if not word or len(word) < 0x1AA:
            raise ValueError("It isn't a Word file, or it is damaged.")
        ident, nfib, flags = struct.unpack_from("<HH6xH", word, 0)
        if ident != 0xA5EC:
            raise ValueError("It isn't a Word file, or it is damaged.")
        if flags & 0x0100:
            raise ValueError("It is locked with a password, so Shoggoth can't read it.")
        if nfib < 101:
            raise ValueError("It was saved by Word 95 or older, which Shoggoth can't read. Save it as .docx and attach it again.")
        try:
            table = cd.get_named_stream("1Table" if flags & 0x0200 else "0Table")
        except Exception:
            raise ValueError("Part of it is damaged, so it couldn't be read.") from None
        (ccp_text,) = struct.unpack_from("<i", word, 76)
        fc_papx, lcb_papx = struct.unpack_from("<II", word, 154 + 13 * 8)
        fc_clx, lcb_clx = struct.unpack_from("<II", word, 154 + 33 * 8)
    except (xlrd.compdoc.CompDocError, struct.error, IndexError, AssertionError):
        raise ValueError("It isn't a Word file, or it is damaged.") from None
    if not table or not lcb_clx or fc_clx + lcb_clx > len(table):
        raise ValueError(damaged)
    try:
        pieces = _doc_pieces(word, table[fc_clx:fc_clx + lcb_clx], max(0, ccp_text))
    except (struct.error, IndexError):
        raise ValueError(damaged) from None
    try:
        marks = _doc_table_marks(word, table[fc_papx:fc_papx + lcb_papx])
    except (struct.error, IndexError):
        marks = None                                         # tables are then read by a guess; the words are all there
    return _doc_lines(pieces, marks)


def _doc_pieces(word, clx, ccp_text):
    """The runs of the main text the piece table names, up to ccp_text characters in: [(text, where it starts in the
    WordDocument stream, 1 or 2 bytes a letter)]."""
    i = 0
    while i < len(clx) and clx[i] == 0x01:                  # formatting the pieces carry; skipped
        (n,) = struct.unpack_from("<h", clx, i + 1)
        i += 3 + max(0, n)
    if i >= len(clx) or clx[i] != 0x02:
        raise ValueError("Part of it is damaged, so it couldn't be read.")
    (lcb,) = struct.unpack_from("<I", clx, i + 1)
    plc = clx[i + 5:i + 5 + lcb]
    n = (len(plc) - 4) // 12                                 # n + 1 character positions, then n 8-byte piece entries
    cps = struct.unpack_from("<%dI" % (n + 1), plc, 0)
    out, got = [], 0
    for k in range(n):
        start, end = cps[k], min(cps[k + 1], ccp_text)
        if end <= start:
            continue
        (fc,) = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)
        count = end - start
        if fc & 0x40000000:                                  # one byte a letter, in Windows-1252
            at = (fc & 0x3FFFFFFF) // 2
            out.append((word[at:at + count].decode("cp1252", "replace"), at, 1))
        else:
            out.append((word[fc:fc + 2 * count].decode("utf-16-le", "replace"), fc, 2))
        got += count
        if got * 2 > MAX_XML or end >= ccp_text:
            break
    return out


def _doc_table_marks(word, plc):
    """({where each paragraph in a table ends}, {where each paragraph that ends a table row ends}), as places in the
    WordDocument stream. Paragraph properties are kept in 512-byte pages (FKPs): a paragraph in a table has sprmPFInTable
    (0x2416), and a row's end has sprmPFTtp (0x2417), or sprmPFInnerTtp (0x244C) in a table inside a table."""
    in_table, ends = set(), set()
    n = (len(plc) - 4) // 8
    for k in range(n):
        (pn,) = struct.unpack_from("<I", plc, 4 * (n + 1) + 4 * k)
        fkp = word[(pn & 0x3FFFFF) * 512:(pn & 0x3FFFFF) * 512 + 512]
        if len(fkp) < 512:
            continue
        crun = fkp[511]
        fcs = struct.unpack_from("<%dI" % (crun + 1), fkp, 0)
        for r in range(crun):
            b = fkp[4 * (crun + 1) + 13 * r]
            if not b:
                continue
            cb = fkp[2 * b]
            at, size = (2 * b + 2, 2 * fkp[2 * b + 1]) if cb == 0 else (2 * b + 1, 2 * cb - 1)
            inside, row_end = _doc_marks(fkp[at + 2:at + size])   # the first two bytes are the paragraph's style
            if inside or row_end:
                in_table.add(fcs[r + 1])
            if row_end:
                ends.add(fcs[r + 1])
    return in_table, ends


def _doc_marks(sprms):
    """(in a table, ends a table row) for one paragraph's properties."""
    inside = row_end = False
    i = 0
    while i + 2 <= len(sprms):
        (op,) = struct.unpack_from("<H", sprms, i)
        i += 2
        size = {0: 1, 1: 1, 2: 2, 3: 4, 4: 2, 5: 2, 7: 3}.get(op >> 13)
        if size is None:                                     # an operand that gives its own length
            if op == 0xD608:
                size = struct.unpack_from("<H", sprms, i)[0] + 1
            elif op == 0xC615 and i < len(sprms) and sprms[i] == 255:
                break                                        # tab stops written the long way; nothing after it is needed
            else:
                size = (sprms[i] + 1) if i < len(sprms) else 0
        on = i < len(sprms) and sprms[i] != 0
        if op in (0x2416, 0x244B):
            inside = inside or on
        elif op in (0x2417, 0x244C):
            row_end = row_end or on
        i += size
    return inside, row_end


def _doc_lines(pieces, marks):
    """Turn the text Word keeps into lines: fields show what they show, cells are split by |, and a table ends with a blank
    line. marks are the ones _doc_table_marks found; without them, two cell marks in a row are taken as the end of a row."""
    in_table, row_ends = marks if marks is not None else (None, None)
    lines, line, cells, hide, last = [], [], None, [], ""
    for text, at, width in pieces:
        for j, ch in enumerate(text):
            end = at + (j + 1) * width
            if ch == "\x13":                                 # a field: hide its code, keep what it shows
                hide.append(True)
            elif ch == "\x14":
                if hide:
                    hide[-1] = False
            elif ch == "\x15":
                if hide:
                    hide.pop()
            elif any(hide):
                pass
            elif ch == "\x07":                               # the end of a cell, or of a row
                if cells is None:
                    cells = []
                if (end in row_ends) if row_ends is not None else last == "\x07":
                    lines.append(" | ".join(cells))
                    cells = []
                else:
                    cells.append("".join(line).strip())
                line = []
            else:
                ch = _DOC_KEEP.get(ch, ch)
                if ch == "\n" and ((end in in_table) if in_table is not None else (cells is not None and bool(line or cells))):
                    if cells is None:
                        cells = []
                    line.append(" ")                         # a paragraph break inside a table cell
                elif ch == "\n":
                    if cells is not None:                    # the first paragraph after a table
                        if cells:
                            lines.append(" | ".join(cells))
                        lines.append("")
                        cells = None
                    lines.append("".join(line))
                    line = []
                elif ch >= " " and ch != "\x7f" or ch == "\t":
                    line.append(ch)
            last = ch
    if cells:
        lines.append(" | ".join(cells))
    if line:
        lines.append("".join(line))
    return "\n".join(lines)


def _not_rtf_or_html(data, newer):
    """Word and Excel will save RTF, HTML or XML under an old .doc or .xls name. Say so rather than calling the file damaged."""
    head = data[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(b"{\\rtf"):
        raise ValueError("It is an RTF file with a .doc name. Save it as .%s, or as .rtf, and attach it again." % newer)
    if head.startswith((b"<html", b"<!doctype", b"<?xml", b"<table")):
        raise ValueError("It is a web page or XML file with an Office name. Save it as .%s and attach it again." % newer)


def _old_office_why(e):
    msg = str(e).lower()
    if "encrypt" in msg:
        return "It is locked with a password, so Shoggoth can't read it."
    if "xlsx" in msg or "zip" in msg:
        return "It is a newer .xlsx file with an .xls name. Rename it to .xlsx and attach it again."
    if "biff" in msg and ("version" in msg or "unsupported" in msg):
        return "It was saved by Excel 95 or older, which Shoggoth can't read. Save it as .xlsx and attach it again."
    return "It isn't a file of that type, or it is damaged."


def _mb(n):
    return max(1, (n + 1024 * 1024 - 1) // (1024 * 1024))
