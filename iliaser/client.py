"""Zugriff auf ILIAS: sichtbarer Login und unsichtbares Lesen mit der Sitzung."""
from __future__ import annotations

import time
import urllib.request
from urllib.parse import urljoin

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

from . import safety
from .download import DownloadError, with_retries
from .parser import PageError
from .session import Session, SessionError, is_logged_in, is_login_url, same_site

DASHBOARD = "ilias.php?baseClass=ilDashboardGUI&cmd=jumpToSelectedItems"
# Crash-Reporter aus: verhindert zusätzliche Schreibzugriffe soweit möglich.
BROWSER_ARGS = ["--disable-crash-reporter", "--disable-breakpad"]


SESSION_COOKIE_DEFAULT = "PHPSESSID"


def probe_site(base_url: str) -> dict:
    """Fragt die Login-Seite anonym ab: Name/Pfad des Sitzungscookies und Mandant."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=BROWSER_ARGS)
        ctx = browser.new_context()
        resp = ctx.request.get(base_url + "/login.php?cmd=force_login&lang=de", timeout=60_000)
        cookies = ctx.cookies()
        browser.close()
    client = next((c for c in cookies if c["name"] == "ilClientId"), None)
    sess = next((c for c in cookies if c["name"] == SESSION_COOKIE_DEFAULT), None)
    if sess is None:  # abweichend konfigurierter Sitzungsname
        sess = next((c for c in cookies if c["httpOnly"] and c["name"] != "ilClientId"), None)
    return {
        "login_url": resp.url,
        "domain": (sess or client or {}).get("domain"),
        "path": (sess or client or {}).get("path", "/"),
        "session_name": sess["name"] if sess else SESSION_COOKIE_DEFAULT,
        "client_id": client["value"] if client else None,
    }


def _cookie(name: str, value: str, domain: str, path: str) -> dict:
    return {"name": name, "value": value, "domain": domain, "path": path, "expires": -1,
            "httpOnly": True, "secure": True, "sameSite": "Lax"}


def session_from_cookie(base_url: str, info: dict, session_value: str) -> Session:
    """Baut eine Sitzung aus dem im Standard-Browser kopierten Sitzungscookie."""
    from urllib.parse import urlsplit

    domain = info.get("domain") or urlsplit(base_url).hostname
    path = info.get("path") or "/"
    cookies = [_cookie(info["session_name"], session_value, domain, path)]
    if info.get("client_id"):
        cookies.append(_cookie("ilClientId", info["client_id"], domain, path))
    return Session(base_url=base_url, storage_state={"cookies": cookies, "origins": []},
                   client_id=info.get("client_id"))


def _activate_browser_window() -> None:
    """macOS startet das Fenster sonst oft hinter dem Terminal.

    `open -b` holt die bereits laufende Instanz (unser Playwright-Chromium)
    nach vorne; es wird nichts installiert oder geändert.
    """
    import subprocess
    import sys

    if sys.platform == "darwin":
        try:
            subprocess.run(["open", "-b", "com.google.chrome.for.testing"],
                           check=False, timeout=10, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            pass


def goto_login(ctx, page, base_url: str) -> str | None:
    """Öffnet die Anmeldeseite und gibt den Mandanten (client_id) zurück."""
    page.goto(base_url + "/")
    client_id = next((c["value"] for c in ctx.cookies() if c["name"] == "ilClientId"), None)
    login_url = base_url + "/login.php?cmd=force_login&lang=de"
    if client_id:
        login_url += f"&client_id={client_id}"
    if not is_login_url(page.url):
        page.goto(login_url)
    return client_id


def ilias_state(ctx, base_url: str) -> dict:
    """Nur die Cookies, die ILIAS selbst bekommt, nicht die vom SSO-Anbieter."""
    return {"cookies": ctx.cookies(base_url + "/ilias.php"), "origins": []}


def interactive_login(base_url: str, timeout_s: int = 900) -> Session:
    """Öffnet einen sichtbaren Browser. Der Mensch loggt sich selbst ein."""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, args=BROWSER_ARGS + ["--window-size=1100,900"])
        ctx = browser.new_context(no_viewport=True)
        page = ctx.new_page()
        client_id = goto_login(ctx, page, base_url)
        page.bring_to_front()
        _activate_browser_window()

        print("Bitte im geöffneten Browserfenster einloggen (Wartezeit max. 15 Minuten) …")
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            pages = [pg for pg in ctx.pages if not pg.is_closed()]
            if not pages:
                browser.close()
                raise SessionError("Browserfenster wurde geschlossen – Login abgebrochen.")
            current = pages[-1].url
            # Erst prüfen, wenn der Browser wieder auf ILIAS und nicht auf einer Login-Seite ist.
            if same_site(current, base_url) and not is_login_url(current):
                resp = ctx.request.get(urljoin(base_url + "/", DASHBOARD))
                if is_logged_in(resp.url, resp.text()):
                    break
            try:
                pages[-1].wait_for_timeout(1500)
            except PWError:
                time.sleep(1.5)
        else:
            browser.close()
            raise SessionError("Zeitüberschreitung – kein Login erkannt.")

        ua = pages[-1].evaluate("navigator.userAgent")
        state = ilias_state(ctx, base_url)
        browser.close()
    return Session(base_url=base_url, storage_state=state, user_agent=ua, client_id=client_id)


class NetworkError(Exception):
    """ILIAS war auch nach mehreren Versuchen nicht erreichbar."""


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    """Prüft jede Weiterleitung, damit Cookies nie an fremde Server gehen."""

    def __init__(self, base: str):
        self.base = base

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if is_login_url(newurl):
            raise SessionError("Sitzung abgelaufen oder ungültig. Bitte neu einloggen: "
                               f"./run.sh login {self.base}")
        safety.check_url(newurl, self.base)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Ilias:
    """Unsichtbarer, nur lesender Zugriff mit gespeicherter Sitzung."""

    def __init__(self, session: Session, delay_s: float = 1.0):
        self.session = session
        self.base = session.base_url
        self.delay_s = delay_s
        self._last = 0.0
        self._pw = None
        self._browser = None
        self._ctx = None

    def __enter__(self) -> "Ilias":
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(headless=True, args=BROWSER_ARGS)
        kwargs = {"storage_state": self.session.storage_state}
        if self.session.user_agent:
            kwargs["user_agent"] = self.session.user_agent
        self._ctx = self._browser.new_context(**kwargs)
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._browser:
                self._browser.close()
        finally:
            if self._pw:
                self._pw.stop()

    def url(self, href: str) -> str:
        return urljoin(self.base + "/", href)

    def _throttle(self) -> None:
        wait = self._last + self.delay_s - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def get_html(self, href: str) -> tuple[str, str]:
        """Lädt eine Seite (nur GET). Gibt (finale URL, HTML) zurück."""
        url = self.url(href)
        safety.check_url(url, self.base)

        def load():
            self._throttle()
            r = self._ctx.request.get(url, timeout=60_000)
            return r, r.text()

        try:
            resp, html = with_retries(load, transient=lambda e: isinstance(e, PWError))
        except PWError as e:
            raise NetworkError(f"ILIAS ist nicht erreichbar ({str(e).splitlines()[0]})") from e
        if not is_logged_in(resp.url, html):
            raise SessionError(self._expired_msg())
        if resp.status >= 400:
            raise PageError(f"HTTP {resp.status}")
        return resp.url, html

    def open_download(self, href: str):
        """Öffnet einen Datei-Download als Stream (nur GET, Weiterleitungen geprüft).

        Bewusst urllib statt Playwright: Playwright hält die ganze Antwort im
        Speicher, bei großen Videos wäre das zu viel.
        """
        url = self.url(href)
        safety.check_url(url, self.base)
        self._throttle()
        jar = "; ".join(f"{c['name']}={c['value']}" for c in self._ctx.cookies(url))
        headers = {"Cookie": jar, "Accept-Encoding": "identity"}
        if self.session.user_agent:
            headers["User-Agent"] = self.session.user_agent
        opener = urllib.request.build_opener(_CheckedRedirects(self.base))
        resp = opener.open(urllib.request.Request(url, headers=headers), timeout=60)
        if "text/html" in (resp.headers.get("Content-Type") or "") \
                and not resp.headers.get("Content-Disposition"):
            html = resp.read(2_000_000).decode("utf-8", "replace")
            final = resp.geturl()
            resp.close()
            if not is_logged_in(final, html):
                raise SessionError(self._expired_msg())
            raise DownloadError("ILIAS zeigt eine Seite statt der Datei (evtl. fehlt die Berechtigung)")
        return resp

    def _expired_msg(self) -> str:
        return f"Sitzung abgelaufen oder ungültig. Bitte neu einloggen: ./run.sh login {self.base}"

    def check(self) -> bool:
        try:
            self.get_html(DASHBOARD)
            return True
        except SessionError:
            return False
