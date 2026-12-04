"""S8: file types and attachments, server side (master plan 6.2).
Run: python3 -W ignore -m unittest discover tests"""
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(HERE, "fixtures", "files")
sys.path.insert(0, os.path.join(HERE, "..", "shoggoth"))

import agent  # noqa: E402
import filetypes  # noqa: E402
import server  # noqa: E402
import store  # noqa: E402
import uiauth  # noqa: E402


class Handlers(unittest.TestCase):
    """The extension decides the handler, and a handler that needs a tool says whether the tool is there."""

    def setUp(self):
        self._installed = filetypes.installed
        filetypes.installed = lambda tool: False

    def tearDown(self):
        filetypes.installed = self._installed

    def test_text_and_code_are_read_directly(self):
        for name in ("notes.txt", "README", ".env", "README.md", "rows.csv", "data.json", "page.html", "app.py",
                     "code.js", "config.yaml"):
            self.assertEqual(filetypes.handler_for(name), "text", name)
            self.assertEqual(filetypes.describe(name)["label"], "Read as text")










def _zip(path, files):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        for name, body in files.items():
            z.writestr(name, body)
    return path


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


class Reading(unittest.TestCase):
    """What Shoggoth reads out of an attachment lands in a .txt beside it."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def read(self, r):
        with open(r["text"], encoding="utf8") as f:
            return f.read()

    def test_a_docx_is_read_with_its_table(self):
        p = _zip(os.path.join(self.tmp, "a.docx"), {"word/document.xml":
            '<w:document %s><w:body><w:p><w:r><w:t>Hello</w:t></w:r><w:r><w:tab/><w:t>world</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>A</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>B</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
            '</w:body></w:document>' % W})
        r = filetypes.read_for_chat(p, "docx")
        self.assertEqual(r["text"], p + ".txt")
        self.assertEqual(self.read(r), "Hello\tworld\nA | B\n")

    def test_an_xlsx_is_read_as_csv_per_sheet(self):
        p = _zip(os.path.join(self.tmp, "b.xlsx"), {
            "xl/workbook.xml": '<workbook %s><sheets><sheet name="Money" sheetId="1" r:id="rId1"/></sheets></workbook>' % S,
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                          '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/sharedStrings.xml": '<sst %s><si><t>Name</t></si><si><r><t>Comma, </t></r><r><t>Inc</t></r></si></sst>' % S,
            "xl/worksheets/sheet1.xml": '<worksheet %s><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1"><v>2</v></c></row>'
                                        '<row r="3"><c r="A3" t="s"><v>1</v></c><c r="B3" t="b"><v>1</v></c></row></sheetData></worksheet>' % S})
        r = filetypes.read_for_chat(p, "sheet")
        self.assertEqual(self.read(r), '## Sheet: Money\nName,,2\n\n"Comma, Inc",TRUE\n')
        self.assertIn("1 sheet", r["label"])

    def test_an_ods_does_not_expand_its_repeated_empty_tail(self):
        T = 'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
        p = _zip(os.path.join(self.tmp, "c.ods"), {"content.xml":
            '<doc %s><table:table table:name="S1"><table:table-row><table:table-cell><text:p>x</text:p></table:table-cell>'
            '<table:table-cell table:number-columns-repeated="16000"/></table:table-row>'
            '<table:table-row table:number-rows-repeated="1048000"><table:table-cell table:number-columns-repeated="16000"/></table:table-row>'
            '</table:table></doc>' % T})
        r = filetypes.read_for_chat(p, "sheet")
        self.assertEqual(self.read(r), "## Sheet: S1\nx\n")

    def test_a_damaged_file_says_so_and_writes_nothing(self):
        p = os.path.join(self.tmp, "d.docx")
        with open(p, "wb") as f:
            f.write(b"not a zip")
        r = filetypes.read_for_chat(p, "docx")
        self.assertIn("damaged", r["note"])
        self.assertFalse(os.path.exists(p + ".txt"))

    def test_a_part_that_unpacks_too_big_is_refused(self):
        p = _zip(os.path.join(self.tmp, "e.docx"), {"word/document.xml": "<a>" + "x" * 2000 + "</a>"})
        with mock.patch.object(filetypes, "MAX_XML", 1000):
            r = filetypes.read_for_chat(p, "docx")
        self.assertIn("MB", r["note"])

    def test_old_office_files_are_read_like_the_new_ones(self):
        for name, handler in (("old.doc", "docx"), ("OLD.DOC", "docx"), ("old.xls", "sheet")):
            d = filetypes.describe(name)
            self.assertEqual(d["handler"], handler, name)
            self.assertTrue(d["available"], name)

    def fixture(self, name):
        p = os.path.join(self.tmp, name)
        shutil.copy(os.path.join(FILES, name), p)
        return p

    def test_an_old_doc_is_read_with_its_table(self):
        # old-word.doc is old-word.html saved by LibreOffice as "MS Word 97": a heading, a table with an empty cell and a
        # cell of two paragraphs, then text after the table, some of it outside Windows-1252
        p = self.fixture("old-word.doc")
        r = filetypes.read_for_chat(p, "docx")
        self.assertEqual(r["label"], "Document, read as text")
        self.assertEqual(self.read(r), "Quarterly notes\nThe first paragraph, with a café and a long dash — here.\n"
                                       "Name | Count | Note\nApples | 12 | \nPears | 7 | two lines in one cell\n\n"
                                       "After the table.\nÜnïcode: 東京\n")

    def test_an_old_xls_is_read_as_csv_per_sheet(self):
        # old-excel.xls is old-excel.fods saved by LibreOffice as "MS Excel 97": a formula, a date and a true/false cell
        p = self.fixture("old-excel.xls")
        r = filetypes.read_for_chat(p, "sheet")
        self.assertEqual(self.read(r), '## Sheet: Fruit\nName,Count,Price\nApples,12,0.5\n"Pears, ripe",7\nTotal,19\n\n'
                                       '## Sheet: Dates\n2024-03-01,TRUE\n')
        self.assertIn("2 sheets", r["label"])

    def test_a_damaged_old_office_file_says_so(self):
        for name, handler, data in (("bad.doc", "docx", b"not a word file" * 100), ("bad.xls", "sheet", b"\0" * 4096)):
            p = os.path.join(self.tmp, name)
            with open(p, "wb") as f:
                f.write(data)
            r = filetypes.read_for_chat(p, handler)
            self.assertIn("damaged", r["note"], name)
            self.assertFalse(os.path.exists(p + ".txt"))

    def test_a_cut_short_old_office_file_says_so(self):
        for name, handler in (("old-word.doc", "docx"), ("old-excel.xls", "sheet")):
            p = self.fixture(name)
            with open(p, "r+b") as f:
                f.truncate(2048)
            r = filetypes.read_for_chat(p, handler)
            self.assertTrue(r.get("note"), name)

    def test_rtf_or_html_with_an_old_name_says_what_it_is(self):
        p = os.path.join(self.tmp, "letter.doc")
        with open(p, "wb") as f:
            f.write(b"{\\rtf1\\ansi Hello}")
        self.assertIn("RTF", filetypes.read_for_chat(p, "docx")["note"])
        p = os.path.join(self.tmp, "report.xls")
        with open(p, "wb") as f:
            f.write(b"<html><table><tr><td>1</td></tr></table></html>")
        self.assertIn("web page", filetypes.read_for_chat(p, "sheet")["note"])

    def test_the_text_beside_does_not_overwrite_a_file(self):
        p = _zip(os.path.join(self.tmp, "f.docx"), {"word/document.xml": '<w:document %s><w:body><w:p><w:r><w:t>hi</w:t></w:r></w:p></w:body></w:document>' % W})
        with open(p + ".txt", "w") as f:
            f.write("mine")
        r = filetypes.read_for_chat(p, "docx")
        self.assertEqual(r["text"], p + "-1.txt")
        with open(p + ".txt") as f:
            self.assertEqual(f.read(), "mine")

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm"), "needs poppler")
    def test_a_pdf_with_no_text_is_rendered_to_pages(self):
        p = os.path.join(self.tmp, "blank.pdf")
        with open(p, "wb") as f:
            f.write(_BLANK_PDF)
        r = filetypes.read_for_chat(p, "pdf-text")
        self.assertEqual(len(r["pages"]), 1)
        self.assertTrue(r["pages"][0].endswith(".png") and os.path.isfile(r["pages"][0]))
        self.assertIn("no text", r["label"])

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdftoppm") and shutil.which("pdfinfo"), "needs poppler")
    def test_every_page_of_a_long_scan_is_rendered(self):
        # scan-14-pages.pdf: 14 pages, each one picture and no text. Shoggoth once stopped after 12.
        p = self.fixture("scan-14-pages.pdf")
        with mock.patch.object(filetypes, "PAGE_BATCH", 5):          # several runs of pdftoppm, the last one short
            r = filetypes.read_for_chat(p, "pdf-text")
        self.assertEqual(len(r["pages"]), 14)
        self.assertEqual([os.path.basename(x) for x in r["pages"]], ["page-%02d.png" % i for i in range(1, 15)])
        self.assertTrue(all(os.path.isfile(x) for x in r["pages"]))
        self.assertEqual(r["folder"], p + ".pages")
        self.assertIn("14 pages as pictures", r["label"])
        self.assertNotIn("(of", r["label"])
        self.assertFalse(r.get("too_many"))

    @unittest.skipUnless(shutil.which("pdftoppm") and shutil.which("pdfinfo"), "needs poppler")
    def test_a_scan_too_long_to_send_at_once_says_so(self):
        p = self.fixture("scan-14-pages.pdf")
        with mock.patch.object(filetypes, "SEND_PAGES", 10):
            r = filetypes.read_for_chat(p, "pdf-scan")
        self.assertEqual(len(r["pages"]), 14)
        self.assertTrue(r["too_many"])
        self.assertIn("too many to send at once", r["label"])

    @unittest.skipUnless(shutil.which("pdftoppm"), "needs poppler")
    def test_a_scan_is_rendered_whole_when_its_pages_cant_be_counted(self):
        p = self.fixture("scan-14-pages.pdf")
        with mock.patch.object(filetypes, "_pdf_count", lambda path: 0):
            r = filetypes.read_for_chat(p, "pdf-scan")
        self.assertEqual(len(r["pages"]), 14)


def _blank_pdf():
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)


_BLANK_PDF = _blank_pdf()


class Names(unittest.TestCase):

    def test_a_path_is_refused(self):
        for name in ("../escape.txt", "../../etc/passwd", "sub/file.txt", "sub\\file.txt", "/etc/passwd",
                     "C:\\Windows\\x.txt", ".", ".."):
            with self.assertRaises(ValueError, msg=repr(name)):
                filetypes.clean_name(name)

    def test_controls_and_bidi_are_refused(self):
        for name in ("a\x00b.txt", "bell\x07.txt", "\u202eevil.txt", " new\nline.txt", "", None, "x" * 200, "   "):
            with self.assertRaises(ValueError, msg=repr(name)):
                filetypes.clean_name(name)







class Routes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._env = {k: os.environ.get(k) for k in ("SHOGGOTH_DATA_DIR", "SHOGGOTH_CONFIG_DIR", "SHOGGOTH_AUTH", "SHOGGOTH_TOKEN")}
        os.environ["SHOGGOTH_DATA_DIR"] = os.path.join(self.tmp, "data")
        os.environ["SHOGGOTH_CONFIG_DIR"] = os.path.join(self.tmp, "config")
        os.environ.pop("SHOGGOTH_AUTH", None)
        os.environ.pop("SHOGGOTH_TOKEN", None)
        self.project = os.path.join(self.tmp, "project")
        os.makedirs(self.project)
        self.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.auth = {"Authorization": "Bearer " + uiauth.token(), "Host": "127.0.0.1:%d" % self.port}

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        for k, v in self._env.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, path, body=b""):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", path, body=body, headers=dict(self.auth, **{"Content-Type": "application/octet-stream"}))
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")

    def attach(self, chat, name, data):
        return self.call("/ui/attach?chat=%s&name=%s" % (chat, urllib.parse.quote(name)), data)



    def test_a_docx_comes_back_with_its_text_beside_it(self):
        t = agent.create(self.project)
        body = '<w:document %s><w:body><w:p><w:r><w:t>Route</w:t></w:r></w:p></w:body></w:document>' % W
        p = _zip(os.path.join(self.tmp, "src.docx"), {"word/document.xml": body})
        with open(p, "rb") as f:
            st, d = self.attach(t["id"], "letter.docx", f.read())
        self.assertEqual(st, 200)
        self.assertEqual((d["handler"], d["available"]), ("docx", True))
        self.assertEqual(d["text"], os.path.join(self.project, "attachments", "letter.docx.txt"))
        with open(d["text"]) as f:
            self.assertEqual(f.read(), "Route\n")

    def test_an_old_doc_and_xls_come_back_with_their_text_beside_them(self):
        t = agent.create(self.project)
        for name, handler, want in (("old-word.doc", "docx", "Apples | 12"), ("old-excel.xls", "sheet", "## Sheet: Fruit")):
            with open(os.path.join(FILES, name), "rb") as f:
                st, d = self.attach(t["id"], name, f.read())
            self.assertEqual(st, 200, name)
            self.assertEqual((d["handler"], d["available"]), (handler, True))
            with open(d["text"], encoding="utf8") as f:
                self.assertIn(want, f.read())

    def test_traversal_is_refused_and_nothing_is_written(self):
        t = agent.create(self.project)
        st, d = self.attach(t["id"], "../escape.txt", b"x")
        self.assertEqual(st, 400)
        self.assertTrue(d.get("error"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escape.txt")))

    def test_a_file_over_the_limit_answers_413(self):
        t = agent.create(self.project)
        with mock.patch.object(filetypes, "MAX_BYTES", 4):
            st, d = self.attach(t["id"], "notes.txt", b"12345")
        self.assertEqual(st, 413)
        self.assertFalse(os.path.exists(os.path.join(self.project, "attachments", "notes.txt")))




if __name__ == "__main__":
    unittest.main()
