"""Terminal-Login gegen nachgebaute Anmeldeseiten (lokaler Server, echter Chromium)."""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from iliaser.session import SessionError
from iliaser.terminal_login import clean, secure_host, terminal_login

LOCAL_FORM = ('<form method="post" action="ilias.php?baseClass=ilstartupgui&cmd=post">'
              '<input type="text" name="login_form/input_3/input_4"><input type="password" name="login_form/input_3/input_5">'
              '<button type="submit">Anmelden</button></form>')
SSO_FORM = ('<form method="post" action="./shib_login.php"><input type="hidden" name="sendLogin" value="1">'
            '<input type="button" id="loginButton" style="width:80px;height:30px" onclick="this.form.submit()"></form>')
HELP = '<form><input type="text" id="il_help_search_term"></form>'


class Handler(BaseHTTPRequestHandler):
    """/ilias/… spielt ILIAS, /idp/… den SSO-Anbieter (anderer Port)."""
    sso_port = 0
    ilias_port = 0
    login_body = ""
    second = "number"       # number | code | terms | captcha
    posts: list = []
    polls = 0

    def log_message(self, *a):
        pass

    def page(self, body, cookie=None):
        data = f"<!doctype html><meta charset=utf-8><title>T</title><body>{body}</body>".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def go(self, where, cookie=None):
        self.send_response(302)
        self.send_header("Location", where)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self.handle_request({})

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        form = {k: v[0] for k, v in parse_qs(raw).items()}
        type(self).posts.append((urlsplit(self.path).path, form))
        self.handle_request(form)

    def handle_request(self, form):
        u = urlsplit(self.path)
        cls = type(self)
        idp = f"http://127.0.0.1:{cls.sso_port}/idp"
        ilias = f"http://localhost:{cls.ilias_port}/ilias"
        back = f'<script>setTimeout(()=>location="{ilias}/sso_return.php", 50)</script>'
        if u.path == "/ilias/login.php":
            return self.page(HELP + cls.login_body)
        if u.path == "/ilias/shib_login.php":
            return self.go(idp + "/user")
        if u.path == "/ilias/sso_return.php":
            return self.go("/ilias/ilias.php?baseClass=ilDashboardGUI", "PHPSESSID=ok; Path=/ilias")
        if u.path.startswith("/ilias/"):
            if "ilstartupgui" in u.query:
                if form.get("login_form/input_3/input_5") == "geheim":
                    return self.go("/ilias/ilias.php?baseClass=ilDashboardGUI", "PHPSESSID=ok; Path=/ilias")
                return self.page('<div class="alert-danger">Falsche Daten</div>' + cls.login_body)
            if "PHPSESSID=ok" in (self.headers.get("Cookie") or ""):
                return self.page("Dashboard")
            return self.page('<a href="login.php?cmd=force_login">Anmelden</a>')
        # --- SSO-Anbieter, Aufbau wie bei Microsoft: erst Name, dann Passwort auf derselben Seite
        if u.path == "/idp/user":
            return self.page(
                '<form method="post" action="/idp/login"><input type="email" name="loginfmt" id="i0116">'
                '<input type="password" name="passwd" id="i0118" aria-hidden="true" style="position:absolute;left:-999px">'
                '<input type="submit" id="idSIButton9" value="Next"></form><script>'
                'let f=document.forms[0],p=f.passwd; f.onsubmit=e=>{ if(p.hasAttribute("aria-hidden")){ e.preventDefault();'
                'setTimeout(()=>{p.removeAttribute("aria-hidden");p.style="";f.loginfmt.type="hidden"},600)} }</script>',
                "ESTSAUTH=anbieter; Path=/")
        if u.path == "/idp/login":
            if form.get("passwd") != "geheim":
                return self.page('<div id="passwordError">Passwort falsch</div><form method="post" action="/idp/login">'
                                 '<input type="password" name="passwd" id="i0118"><input type="submit"></form>')
            if cls.second == "number":
                return self.page('<div id="idDiv_SAOTCAS_Title">Approve</div><div id="idRichContext_DisplaySign">47</div>'
                                 '<script>setTimeout(()=>location="/idp/stay",1500)</script>')
            if cls.second == "code":
                return self.page('<form method="post" action="/idp/code"><input type="tel" name="otc" id="idTxtBx_SAOTCC_OTC">'
                                 '<input type="submit"></form>')
            if cls.second == "captcha":
                return self.page('<div class="g-captcha">Bist du ein Mensch?</div>')
            return self.page("<h1>Neue Nutzungsbedingungen</h1><form method=post action=/idp/accept>"
                             "<button>Akzeptieren</button></form>")
        if u.path == "/idp/code":
            return self.go("/idp/stay") if form.get("otc") == "123456" else self.page("falsch")
        if u.path == "/idp/stay":
            return self.page('Stay signed in?<form method="post" action="/idp/yes"><input type="button" id="idBtn_Back" value="No" '
                             'onclick="location=\'/idp/no\'"><input type="submit" id="idSIButton9" value="Yes"></form>')
        if u.path == "/idp/no":
            return self.page(back)
        return self.page("nicht vorgesehen: " + u.path)


class FakeUI:
    def __init__(self, *answers):
        self.answers, self.log = list(answers), []

    def say(self, text):
        self.log.append(text)

    def ask(self, prompt):
        self.log.append(prompt)
        return self.answers.pop(0)

    secret = ask


class TestTerminalLogin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers = [ThreadingHTTPServer(("127.0.0.1", 0), Handler) for _ in range(2)]
        Handler.ilias_port, Handler.sso_port = (s.server_address[1] for s in cls.servers)
        for s in cls.servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()
        cls.base = f"http://localhost:{Handler.ilias_port}/ilias"

    @classmethod
    def tearDownClass(cls):
        for s in cls.servers:
            s.shutdown()
            s.server_close()

    def setUp(self):
        Handler.login_body, Handler.second, Handler.posts = SSO_FORM + LOCAL_FORM, "number", []

    def login(self, ui):
        return terminal_login(self.base, ui, timeout_s=40, settle_s=2)

    def check_session(self, sess, ui):
        self.assertEqual([c["name"] for c in sess.storage_state["cookies"]], ["PHPSESSID"])   # nichts vom SSO-Anbieter
        self.assertNotIn("geheim", "\n".join(ui.log))

    def test_sso_with_number(self):
        ui = FakeUI("1", "a@b.de", "falsch", "geheim")
        self.check_session(self.login(ui), ui)
        log = "\n".join(ui.log)
        self.assertIn("Passwort falsch", log)
        self.assertEqual(log.count("the number 47"), 1)
        self.assertIn("[127.0.0.1] Password", log)
        self.assertNotIn("/idp/yes", [p for p, _ in Handler.posts])        # „Angemeldet bleiben“ abgelehnt
        self.assertEqual(ui.answers, [])

    def test_sso_only_with_code(self):
        Handler.login_body, Handler.second = SSO_FORM, "code"
        ui = FakeUI("a@b.de", "geheim", "123456")                          # keine Auswahl nötig
        self.check_session(self.login(ui), ui)

    def test_local_account(self):
        ui = FakeUI("9", "2", "max", "falsch", "max", "geheim")
        self.check_session(self.login(ui), ui)
        self.assertIn("Falsche Daten", "\n".join(ui.log))
        self.assertEqual("\n".join(ui.log).count("Login method"), 1)

    def test_stops_after_three_wrong_passwords(self):
        Handler.login_body = LOCAL_FORM
        with self.assertRaisesRegex(SessionError, "3 attempts"):
            self.login(FakeUI(*["max", "falsch"] * 5))
        self.assertEqual(len(Handler.posts), 3)

    def test_never_accepts_terms_or_captcha(self):
        for second, message in (("terms", "not supported"), ("captcha", "captcha")):
            Handler.second, Handler.posts = second, []
            ui = FakeUI("1", "a@b.de", "geheim")
            with self.assertRaisesRegex(SessionError, message):
                self.login(ui)
            self.assertNotIn("/idp/accept", [p for p, _ in Handler.posts])
        self.assertTrue(any("Bist du ein Mensch" in line for line in ui.log))

    def test_helpers(self):
        self.assertEqual(secure_host("https://idp.example.org/x"), "idp.example.org")
        with self.assertRaises(SessionError):
            secure_host("http://idp.example.org/x")
        self.assertNotIn("\x1b", clean("a\x1b[2Jb\n\n  c"))


if __name__ == "__main__":
    unittest.main()
