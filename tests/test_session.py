import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from iliaser.discover import find_base
from iliaser.session import Session, SessionError, is_logged_in, is_login_url, normalize_base_url, same_site
from iliaser import safety

# Anonymisierter Ausschnitt der Metaleiste im öffentlichen Bereich (Gast).
GUEST_METABAR = '''<li role="none"><a class="il-link link-bulky"
 href="https://ilias.example.org/ilias/login.php?client_id=demo&amp;cmd=force_login&amp;lang=de">
 <span class="glyph" role="img"></span><span class="bulky-label">Anmelden</span></a></li>'''


class TestUrls(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_base_url("https://ilias.example.org/ilias"), "https://ilias.example.org/ilias")
        self.assertEqual(normalize_base_url("https://ilias.example.org/ilias/"), "https://ilias.example.org/ilias")
        self.assertEqual(normalize_base_url("ilias.example.org/ilias/login.php?x=1"), "https://ilias.example.org/ilias")
        self.assertEqual(normalize_base_url("https://ilias.example.org/goto.php/crs/12"), "https://ilias.example.org")
        with self.assertRaises(ValueError):
            normalize_base_url("ftp://ilias.example.org")

    def test_login_urls(self):
        b = "https://ilias.example.org/ilias/"
        self.assertTrue(is_login_url(b + "login.php?cmd=force_login"))
        self.assertTrue(is_login_url(b + "shib_login.php"))
        self.assertTrue(is_login_url(b + "ilias.php?baseClass=ilStartUpGUI&cmd=post"))
        self.assertFalse(is_login_url(b + "ilias.php?baseClass=ilDashboardGUI"))

    def test_logged_in(self):
        b = "https://ilias.example.org/ilias/"
        self.assertFalse(is_logged_in(b + "login.php?cmd=force_login", "<html></html>"))
        self.assertFalse(is_logged_in(b + "ilias.php?baseClass=ilrepositorygui", GUEST_METABAR))
        self.assertTrue(is_logged_in(b + "ilias.php?baseClass=ilDashboardGUI", "<html>ok</html>"))

    def test_same_site(self):
        base = "https://ilias.example.org/ilias"
        self.assertTrue(same_site(base + "/ilias.php", base))
        self.assertFalse(same_site("https://evil.example.com/ilias/ilias.php", base))


class TestFindBase(unittest.TestCase):
    """Server mit ILIAS unter /ilias bzw. /lms (Startseite leitet weiter)."""

    def serve(self, redirect, real):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/" and redirect:
                    self.send_response(301)
                    self.send_header("Location", redirect)
                    self.end_headers()
                elif path.startswith(real + "/"):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"powered by ILIAS")
                else:
                    self.send_error(404)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_find(self):
        for redirect, real in (("/lms/login.php", "/lms"), ("/lms/go/root/1", "/lms"), ("", "/ilias")):
            host = self.serve(redirect, real)
            self.assertEqual(find_base(host), host + real)
            self.assertEqual(find_base(host + real), host + real)

    def test_not_found(self):
        with self.assertRaisesRegex(SessionError, "No ILIAS installation found"):
            find_base(self.serve("", "/anders"))


class TestSafety(unittest.TestCase):
    base = "https://ilias.example.org/ilias"

    def test_allowed(self):
        safety.check_url(self.base + "/ilias.php?baseClass=ilDashboardGUI&cmd=jumpToSelectedItems", self.base)
        safety.check_url(self.base + "/goto.php?target=crs_1", self.base)

    def test_blocked(self):
        for cmd in ("join", "leave", "post", "delete", "confirmedDelete"):
            with self.assertRaises(safety.UnsafeRequest):
                safety.check_url(self.base + f"/ilias.php?ref_id=1&cmd={cmd}", self.base)
        with self.assertRaises(safety.UnsafeRequest):
            safety.check_url("https://other.example.org/x", self.base)


class TestSessionFile(unittest.TestCase):
    def test_permissions(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            p = Path(d) / "session.json"
            Session("https://ilias.example.org/ilias", {"cookies": [], "origins": []}).save(p)
            if os.name == "posix":
                self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            self.assertEqual(Session.load(p).base_url, "https://ilias.example.org/ilias")


class TestCookieInput(unittest.TestCase):
    def test_clean(self):
        from iliaser.session import clean_cookie_input
        v = "a1b2c3d4e5f6g7h8i9j0k1l2m3"
        self.assertEqual(clean_cookie_input(v), v)
        self.assertEqual(clean_cookie_input(f'  "{v}"\n'), v)
        self.assertEqual(clean_cookie_input(f"ilClientId=demo; PHPSESSID={v}; x=1"), v)
        for bad in ("", "kurz", "a b c d e f g h i j k l m n", "<script>alert(1)</script>xx"):
            with self.assertRaises(ValueError):
                clean_cookie_input(bad)

    def test_session_from_cookie(self):
        from iliaser.client import session_from_cookie
        info = {"domain": "ilias.example.org", "path": "/ilias/", "session_name": "PHPSESSID", "client_id": "demo"}
        s = session_from_cookie("https://ilias.example.org/ilias", info, "a1b2c3d4e5f6g7h8i9j0")
        names = sorted(c["name"] for c in s.storage_state["cookies"])
        self.assertEqual(names, ["PHPSESSID", "ilClientId"])
        self.assertTrue(all(c["secure"] and c["path"] == "/ilias/" for c in s.storage_state["cookies"]))
