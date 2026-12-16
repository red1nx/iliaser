import contextlib
import io
import os
import tempfile
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from iliaser import sync
from iliaser.client import Ilias
from iliaser.config import Config
from iliaser.crawl import CourseResult, PlannedFile
from iliaser.download import (DownloadError, State, StateError, add_extension, fetch_to,
                              filename_from_headers, publish, version_name)
from iliaser.parser import CourseEntry, Item
from iliaser.safety import UnsafeRequest
from iliaser.session import Session, SessionError, same_site


def setUpModule():
    patcher = mock.patch("iliaser.download.RETRY_WAITS", (0, 0))     # Tests warten nicht
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


class Handler(BaseHTTPRequestHandler):
    content = b"Version 1"
    flaky = 0
    cookies_seen: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        Handler.cookies_seen.append(self.headers.get("Cookie"))
        p = self.path
        if "flaky" in p and Handler.flaky:
            Handler.flaky -= 1
            self.close_connection = True      # Verbindung ohne Antwort schließen
        elif "short" in p:                    # bricht mitten in der Datei ab
            self._head({"Content-Disposition": 'attachment; filename="x.pdf"', "Content-Length": "100"})
            self.wfile.write(b"nur ein Teil")
        elif "nolength" in p:
            self._head({"Content-Disposition": 'attachment; filename="v.mp4"'})
            self.wfile.write(b"x" * 1000)
        elif "expired" in p:
            self._head({"Location": "/ilias/login.php?cmd=force_login"}, 302)
        elif "foreign" in p:
            self._head({"Location": "http://fremd.example.com/x"}, 302)
        elif "page" in p:
            self._head({"Content-Type": "text/html"})
            self.wfile.write(b"<html>Keine Berechtigung</html>")
        elif "denied" in p:
            self._head({}, 403)
        else:
            self._head({"Content-Disposition": 'attachment; filename="orig.pdf"',
                        "Content-Length": str(len(Handler.content))})
            self.wfile.write(Handler.content)

    def _head(self, headers, status=200):
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()


class FakeContext:
    def cookies(self, url):
        return [{"name": "PHPSESSID", "value": "test"}]


class DownloadCase(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.il = Ilias(Session(f"http://127.0.0.1:{self.srv.server_port}/ilias", {}), delay_s=0)
        self.il._ctx = FakeContext()
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        Handler.content = b"Version 1"
        Handler.cookies_seen = []

    def names(self):
        return sorted(p.name for p in self.dir.rglob("*") if p.is_file())


class TestFetch(DownloadCase):
    def test_ok_leaves_no_part(self):
        path, size = fetch_to(self.il, "datei", self.dir, "a.pdf", 1)
        self.assertEqual((path.read_bytes(), size, self.names()), (b"Version 1", 9, ["a.pdf"]))
        self.assertEqual(Handler.cookies_seen, ["PHPSESSID=test"])

    def test_existing_file_untouched(self):
        (self.dir / "a.pdf").write_text("meine Notizen")
        path, _ = fetch_to(self.il, "datei", self.dir, "a.pdf", 1)
        self.assertEqual(path.name, "a (2).pdf")
        self.assertEqual((self.dir / "a.pdf").read_text(), "meine Notizen")

    def test_publish_without_hardlinks(self):
        (self.dir / "a.pdf").write_text("alt")
        part = self.dir / "x.part"
        part.write_text("neu")
        with mock.patch("os.link", side_effect=PermissionError):
            final = publish(part, self.dir, "a.pdf")
        self.assertEqual((final.name, final.read_text()), ("a (2).pdf", "neu"))
        self.assertEqual((self.dir / "a.pdf").read_text(), "alt")
        self.assertFalse(part.exists())

    def test_interrupted_is_never_published_and_restarts(self):
        with self.assertRaises(DownloadError):
            fetch_to(self.il, "short", self.dir, "a.pdf", 1)
        self.assertEqual(self.names(), [".iliaser-1.part"])
        fetch_to(self.il, "datei", self.dir, "a.pdf", 1)
        self.assertEqual(self.names(), ["a.pdf"])

    def test_retries_only_after_network_errors(self):
        Handler.flaky = 2
        path, _ = fetch_to(self.il, "flaky", self.dir, "a.pdf", 1)   # erst der 3. Versuch klappt
        self.assertEqual(path.read_bytes(), b"Version 1")
        Handler.cookies_seen = []
        with self.assertRaises(OSError):
            fetch_to(self.il, "denied", self.dir, "b.pdf", 2)
        self.assertEqual(len(Handler.cookies_seen), 1)               # 403: kein neuer Versuch

    def test_missing_length_is_checked_against_shown_size(self):
        with self.assertRaises(DownloadError):
            fetch_to(self.il, "nolength", self.dir, "v.mp4", 1, shown_size=5000)
        self.assertNotIn("v.mp4", self.names())
        fetch_to(self.il, "nolength", self.dir, "v.mp4", 1, shown_size=1000)
        self.assertIn("v.mp4", self.names())

    def test_bad_answers(self):
        for href, exc in (("expired", SessionError), ("foreign", UnsafeRequest),
                          ("page", DownloadError), ("denied", OSError),
                          ("ilias.php?cmd=delete", UnsafeRequest)):
            with self.subTest(href), self.assertRaises(exc):
                fetch_to(self.il, href, self.dir, "a.pdf", 1)
        self.assertEqual(self.names(), [])


class TestSync(DownloadCase):
    """Kompletter sync-Lauf; nur Kursliste und Durchlauf sind ersetzt."""

    def run_sync(self, href="datei", day="2026-10-07", dry=False, target="ziel", cfg=None,
                 name="Skript.pdf", ext="pdf"):
        entry = CourseEntry("Kurs", "crs", 1, "x", group="Kategorie")
        item = Item(5, "file", "Skript", href, ext=ext, size="1 KB", date=f"{day}T10:00")
        res = CourseResult(entry, "Kurs",
                           files=[PlannedFile(item, ["Ordner"], name, href)])
        out = io.StringIO()
        with mock.patch.object(sync, "STATE_FILE", self.dir / "state.json"), \
                mock.patch.object(sync, "select_courses", return_value=([entry], [])), \
                mock.patch.object(sync, "crawl_course", return_value=res), \
                contextlib.redirect_stdout(out):
            code = sync.run(self.il, cfg or Config(), self.dir / target, dry, None)
        return code, out.getvalue()

    def test_update_cycle(self):
        folder = self.dir / "ziel" / "Kategorie" / "Kurs" / "Ordner"
        self.assertEqual(self.run_sync(dry=True)[0], 0)
        self.assertEqual(self.names(), [])                       # Dry-Run schreibt nichts
        self.run_sync()
        self.assertEqual((folder / "Skript.pdf").read_bytes(), b"Version 1")
        n = len(Handler.cookies_seen)
        self.assertIn("unverändert 1", self.run_sync()[1])
        self.assertEqual(len(Handler.cookies_seen), n)           # kein zweiter Download
        Handler.content = b"Version 2"
        self.run_sync(day="2026-11-01")
        self.assertEqual((folder / "Skript.pdf").read_bytes(), b"Version 1")
        self.assertEqual((folder / "Skript (2026-11-01).pdf").read_bytes(), b"Version 2")
        self.assertIn("unverändert 1", self.run_sync(day="2026-11-01")[1])

    def test_only_pdf_by_default(self):
        for name, ext in (("Film.mp4", "mp4"), ("Film.mp4", ""), ("Folien.pptx", "pptx")):
            out = self.run_sync(name=name, ext=ext)[1]
            self.assertIn("übersprungen: 1 Dateien", out)
        self.assertEqual(Handler.cookies_seen, [])               # gar nicht erst angefragt
        self.run_sync(name="Film.mp4", ext="mp4", cfg=Config(file_types=frozenset({"video"})))
        self.assertIn("Film.mp4", self.names())

    def test_cloud_file_without_extension_is_no_pdf(self):
        item = Item(5, "file", "Dockerfile", "x", key="cloud:1:/Dockerfile")
        self.assertEqual(sync.file_type(PlannedFile(item, [], "Dockerfile", "x")), "ohne Endung")
        self.assertFalse(Config().allows_type("ohne Endung"))

    def test_unknown_type_is_decided_by_answer(self):
        self.assertIn("übersprungen (Typ: mp4)", self.run_sync(href="nolength", name="Extra", ext="")[1])
        self.assertNotIn("Extra", " ".join(self.names()))
        self.run_sync(name="Extra", ext="")                      # Server liefert orig.pdf
        self.assertIn("Extra.pdf", self.names())

    def test_failure_is_retried(self):
        code, out = self.run_sync(href="short")
        self.assertEqual(code, 1)
        self.assertIn("1 Fehler", out)
        self.assertEqual(self.run_sync()[0], 0)
        self.assertIn("Skript.pdf", self.names())

    def test_targets_are_independent(self):
        self.run_sync(target="a")
        self.assertIn("neu 1", self.run_sync(target="b")[1])
        self.assertIn("unverändert 1", self.run_sync(target="a")[1])


class TestHelpers(unittest.TestCase):
    def test_header_names(self):
        f = filename_from_headers
        self.assertEqual(f({"Content-Disposition": "attachment; filename*=UTF-8''%C3%9Cbung.pdf"}), "Übung.pdf")
        self.assertEqual(f({"Content-Disposition": 'attachment; filename="a b.pdf"'}), "a b.pdf")
        raw = "Übung.pdf".encode("utf-8").decode("latin-1")
        self.assertEqual(f({"Content-Disposition": f'attachment; filename="{raw}"'}), "Übung.pdf")
        self.assertIsNone(f({}))

    def test_names(self):
        self.assertEqual(add_extension("Extra", "orig.pdf"), "Extra.pdf")
        self.assertEqual(add_extension("a.pdf", "b.PDF"), "a.pdf")
        self.assertEqual(add_extension("Extra", "../../x"), "Extra")
        self.assertEqual(version_name("a.pdf", "", date(2026, 12, 16)), "a (2026-12-16).pdf")

    def test_broken_state_is_not_replaced(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            p = Path(d) / "state.json"
            p.write_text("{kaputt")
            with self.assertRaises(StateError):
                State(p, Path(d))
            self.assertEqual(p.read_text(), "{kaputt")

    def test_same_site_is_strict(self):
        base = "https://ilias.example.org/ilias"
        self.assertFalse(same_site("http://ilias.example.org/ilias/x", base))
        self.assertFalse(same_site("https://ilias.example.org/ilias-fremd/x", base))
