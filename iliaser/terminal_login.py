"""Login ohne Fenster: unsichtbarer Browser, Eingaben im Terminal.

Das Passwort geht nur vom Terminal in das Feld der Anmeldeseite. Es wird weder
gespeichert noch ausgegeben. Unbekannte Seiten werden gezeigt, nicht erraten.
"""
from __future__ import annotations

import getpass
import sys
import time
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error as PWError
from playwright.sync_api import sync_playwright

from .session import Session, SessionError, is_logged_in, is_login_url, same_site

MAX_TRIES = 3           # je Eingabeart, damit kein Konto gesperrt wird
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Beschreibt die aktuelle Seite. Liest nur und markiert die gefundenen Felder.
# Die IDs (idRichContext_…, idDiv_SAOTC…) gehören zur Microsoft-Anmeldung.
_SNAPSHOT = r"""() => {
  const vis = e => {
    if (!e || e.closest('[aria-hidden="true"]')) return false;
    const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && r.right > 0 && r.bottom > 0 &&
           s.visibility !== 'hidden' && s.display !== 'none' && s.opacity !== '0';
  };
  const $ = s => [...document.querySelectorAll(s)].find(vis);
  const txt = e => e ? (e.innerText || e.value || '').trim() : '';
  const mark = (e, v) => e.setAttribute('data-iliaser', v);
  document.querySelectorAll('[data-iliaser]').forEach(e => e.removeAttribute('data-iliaser'));
  const out = {kind: 'unknown', url: location.href, title: document.title, submitted: !!window.__iliaserSubmitted,
               text: document.body ? document.body.innerText : '', error: '', target: location.href, options: []};
  out.error = [...document.querySelectorAll('[role=alert], .alert-danger, .form-error, .login-error, .output--error, ' +
      '#usernameError, #passwordError, #input-error, [id^=idSpan_SAOTCC_Error]')].filter(vis).map(txt).filter(Boolean)[0] || '';
  const inputs = [...document.querySelectorAll('input')].filter(e => vis(e) && !e.disabled &&
      ['text', 'email', 'tel', 'number', 'password'].includes(e.type) && e.id !== 'il_help_search_term');
  out.fields = inputs.map(e => e.type + ':' + (e.name || e.id));

  if ($('iframe[src*="captcha" i], [class*="captcha" i], img[src*="captcha" i]')) { out.kind = 'captcha'; return out; }

  // Microsoft: zweiter Faktor und "Angemeldet bleiben?"
  const number = $('#idRichContext_DisplaySign');
  if (number) { out.kind = 'push'; out.number = txt(number); return out; }
  if ($('#idDiv_SAOTCAS_Title, #idDiv_SAOTCAS_Description')) {
    out.kind = 'push'; out.number = ''; return out; }
  if ($('#idDiv_SAASDS_Title, #idDiv_SAASTO_Title, #idA_SAASDS_Resend, #idA_SAASTO_Resend')) {
    const again = $('#idA_SAASDS_Resend, #idA_SAASTO_Resend'), other = $('#signInAnotherWay');
    if (again) { mark(again, 'opt0'); out.options.push(['opt0', 'Anfrage erneut senden']); }
    if (other) { mark(other, 'opt1'); out.options.push(['opt1', 'Andere Methode wählen']); }
    out.kind = 'push_failed'; return out;
  }
  const proofs = [...document.querySelectorAll('#idDiv_SAOTCS_Proofs [data-value]')].filter(vis);
  if (proofs.length) {
    proofs.forEach((e, i) => { mark(e, 'opt' + i); out.options.push(['opt' + i, txt(e)]); });
    out.kind = 'methods'; return out;
  }
  const no = $('input#idBtn_Back[type=button], input#idBtn_Back[type=submit], button#idBtn_Back');
  if (no && !inputs.length && $('#idSIButton9')) { mark(no, 'no'); out.kind = 'stay'; return out; }

  // Wege auf der ILIAS-Anmeldeseite
  const seen = new Set();
  document.querySelectorAll('form[action], a[href]').forEach(e => {
    const url = e.tagName === 'FORM' ? e.getAttribute('action') : e.getAttribute('href');
    if (!/(shib_login|saml|openidconnect)\.php/i.test(url) || seen.has(url)) return;
    const b = e.tagName === 'A' ? e : [...e.querySelectorAll('button, input[type=button], input[type=submit], input[type=image]')].find(vis);
    if (!vis(b)) return;
    seen.add(url);
    const id = 'opt' + out.options.length;
    mark(b, id);
    out.options.push([id, txt(b)]);
  });

  // Formulare: Einmalcode, Name + Passwort, nur Name
  const hint = e => [e.name, e.id, e.autocomplete].join(' ');
  const target = e => { out.target = e.form && e.form.getAttribute('action') ?
                        new URL(e.form.getAttribute('action'), location.href).href : location.href; };
  const pass = inputs.filter(e => e.type === 'password');
  const isCode = e => /otp|otc|one.?time|verif|passcode|token|(^|[^a-z])code/i.test(hint(e));
  if (inputs.length === 1 && isCode(inputs[0])) {
    mark(inputs[0], 'code'); target(inputs[0]); out.kind = 'code'; return out; }
  if (pass.length === 1) {
    const rest = inputs.filter(e => e !== pass[0] && e.form === pass[0].form);
    if (rest.length > 1) return out;
    if (rest.length) mark(rest[0], 'user');
    mark(pass[0], 'pass'); target(pass[0]);
    out.hasUser = rest.length === 1; out.kind = 'password'; return out;
  }
  if (inputs.length === 1 && (inputs[0].type === 'email' || /user|login|mail|account|kennung/i.test(hint(inputs[0])))) {
    mark(inputs[0], 'user'); target(inputs[0]); out.kind = 'user'; return out; }
  if (out.options.length) { out.kind = 'sso_only'; return out; }

  // z. B. Passkey-Seite: ohne Fenster nur über eine andere Methode lösbar
  const other = $('#signInAnotherWay, #idA_PWD_SwitchToCredPicker');
  if (other) { mark(other, 'opt0'); out.kind = 'other_way'; }
  return out;
}"""


class TerminalUI:
    """Ein- und Ausgabe; in Tests ersetzbar."""

    def say(self, text: str) -> None:
        print(text, flush=True)

    def ask(self, prompt: str) -> str:
        return input(prompt).strip()

    def secret(self, prompt: str) -> str:
        return getpass.getpass(prompt)


def clean(text: str, limit: int = 700) -> str:
    """Seitentext fürs Terminal: ohne Steuerzeichen und Leerzeilen, gekürzt."""
    lines = ("".join(c if c.isprintable() else " " for c in line) for line in text.splitlines())
    return "\n".join(" ".join(line.split()) for line in lines if line.strip())[:limit]


def secure_host(url: str) -> str:
    """Server, an den die Eingabe geht. Ohne HTTPS wird nichts abgefragt."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" and host not in LOCAL_HOSTS:
        raise SessionError(f"Die Anmeldeseite von „{clean(host)}“ ist nicht verschlüsselt (kein HTTPS). Abgebrochen.")
    return clean(host)


class _Login:
    def __init__(self, page, base_url: str, ui, settle_s: float):
        self.page, self.base, self.ui, self.settle_s = page, base_url, ui, settle_s
        self.tries: dict[str, int] = {}
        self.way = ""                    # "", "sso" oder "local"
        self.last_number: str | None = None
        self.other_way_used = False

    # --- Hilfen ---
    def snapshot(self) -> dict | None:
        try:
            return self.page.evaluate(_SNAPSHOT)
        except PWError:                  # Seite lädt gerade
            return None

    def el(self, mark: str):
        return self.page.locator(f'[data-iliaser="{mark}"]')

    def count(self, kind: str) -> None:
        self.tries[kind] = self.tries.get(kind, 0) + 1
        if self.tries[kind] > MAX_TRIES:
            raise SessionError(f"Nach {MAX_TRIES} Versuchen abgebrochen, damit dein Konto nicht gesperrt wird.")

    def choose(self, title: str, labels: list[str]) -> int:
        self.ui.say(title)
        for i, label in enumerate(labels, 1):
            self.ui.say(f"  {i}) {clean(label, 120)}")
        while True:
            answer = self.ui.ask("Nummer: ")
            if answer.isascii() and answer.isdigit() and 1 <= int(answer) <= len(labels):
                return int(answer) - 1
            self.ui.say(f"  Bitte eine Zahl von 1 bis {len(labels)} eingeben.")

    def nonempty(self, read, prompt: str) -> str:
        while True:
            value = read(prompt)
            if value:
                return value

    def act(self, before: dict, action) -> None:
        """Führt eine Eingabe aus und wartet, bis die Seite darauf reagiert hat."""
        try:
            self.page.evaluate("() => { window.__iliaserSubmitted = true; }")
            action()
        except PWError:
            return                       # Seite hat sich geändert: neu ansehen
        end = time.time() + 20
        while time.time() < end:
            self.page.wait_for_timeout(300)
            now = self.snapshot()
            if now and (not now["submitted"] or now["kind"] != before["kind"]
                        or (now["error"] and now["error"] != before["error"])):
                return

    def submit(self, before: dict, values: dict[str, str], last: str) -> None:
        def action():
            for mark, value in values.items():
                self.el(mark).fill(value, timeout=5000)
            self.el(last).press("Enter", timeout=5000)
        self.act(before, action)

    def click(self, before: dict, mark: str) -> None:
        self.act(before, lambda: self.el(mark).click(timeout=5000))

    # --- Schritte ---
    def handle(self, s: dict) -> bool:
        """Bearbeitet die Seite. False = damit ist (noch) nichts anzufangen."""
        kind = s["kind"]
        on_ilias = same_site(s["url"], self.base)
        if on_ilias and s["options"] and kind in ("password", "sso_only"):
            if self.way == "sso":
                return False             # SSO hat zurückgeschickt, nicht im Kreis laufen
            if not self.way:
                labels = [label or "SSO (zentrale Anmeldung der Hochschule)" for _, label in s["options"]]
                if kind == "password":
                    labels.append("ILIAS-Konto (Anmeldename und Passwort)")
                i = self.choose("Anmeldeweg:", labels) if len(labels) > 1 else 0
                if i < len(s["options"]):
                    self.way = "sso"
                    self.click(s, s["options"][i][0])
                    return True
                self.way = "local"
        if kind in ("user", "password", "code"):
            return self.fill(s)
        if kind == "push":
            if self.last_number != s["number"]:
                self.last_number = s["number"]
                if s["number"]:
                    self.ui.say(f"Bestätige in deiner Authenticator-App die Zahl {clean(s['number'], 10)} …")
                else:
                    self.ui.say("Bestätige die Anmeldung in deiner Authenticator-App …")
            return True
        if kind in ("push_failed", "methods") and s["options"]:
            self.count(kind)
            self.last_number = None
            title = "Die Bestätigung hat nicht geklappt:" if kind == "push_failed" else "Zweiter Faktor:"
            i = self.choose(title, [label for _, label in s["options"]])
            self.click(s, s["options"][i][0])
            return True
        if kind == "stay":
            self.click(s, "no")
            return True
        if kind == "other_way" and not self.other_way_used:
            self.other_way_used = True
            self.click(s, "opt0")
            return True
        return False

    def fill(self, s: dict) -> bool:
        kind = s["kind"]
        secure_host(s["url"])
        host = secure_host(s["target"])
        self.count(kind)
        if s["error"]:
            self.ui.say(f"  Meldung der Seite: {clean(s['error'], 300)}")
        if kind == "code":
            code = self.nonempty(self.ui.secret, f"[{host}] Einmalcode (bleibt unsichtbar): ")
            self.submit(s, {"code": code.strip()}, "code")
            return True
        values = {}
        if kind == "user" or s.get("hasUser"):
            values["user"] = self.nonempty(self.ui.ask, f"[{host}] Anmeldename oder E-Mail: ")
        if kind == "password":
            values["pass"] = self.nonempty(self.ui.secret, f"[{host}] Passwort (bleibt unsichtbar): ")
        self.submit(s, values, "pass" if kind == "password" else "user")
        return True

    def give_up(self, s: dict | None) -> SessionError:
        if not s:
            return SessionError("Die Anmeldeseite antwortet nicht.")
        if s["kind"] == "captcha":
            reason = "Die Seite verlangt ein Captcha. Das geht nur in einem Browserfenster."
        else:
            reason = "Diese Seite kann ich im Terminal nicht bedienen."
        self.ui.say(f"\n--- {clean(urlsplit(s['url']).hostname or '')}: {clean(s['title'], 120)}")
        self.ui.say(clean(s["text"]))
        if s.get("fields"):
            self.ui.say(f"(Felder: {clean(', '.join(s['fields']), 200)})")
        self.ui.say("---")
        return SessionError(reason + " Alternativen: login ohne --terminal auf einem Rechner mit Desktop "
                                     "oder login … --cookie")

    def run(self, logged_in, timeout_s: float) -> None:
        end = time.time() + timeout_s
        stuck_since, stuck_sig = time.time(), None
        while time.time() < end:
            url = self.page.url
            if same_site(url, self.base) and not is_login_url(url) and logged_in():
                return
            s = self.snapshot()
            if s and self.handle(s):
                stuck_since, stuck_sig = time.time(), None
            else:
                # Weiterleitungen Zeit lassen; erst eine stehende Seite ist ein Problem.
                sig = (s["url"], s["text"]) if s else None
                if sig != stuck_sig:
                    stuck_since, stuck_sig = time.time(), sig
                if time.time() - stuck_since > (self.settle_s if s else 60):
                    raise self.give_up(s)
            self.page.wait_for_timeout(500)
        raise SessionError("Zeitüberschreitung – kein Login erkannt.")


def terminal_login(base_url: str, ui=None, timeout_s: float = 900, settle_s: float = 12) -> Session:
    from .client import BROWSER_ARGS, DASHBOARD, goto_login, ilias_state

    if ui is None:
        if not sys.stdin.isatty():
            raise SessionError("Der Terminal-Login braucht ein echtes Terminal für die Eingabe.")
        ui = TerminalUI()
    secure_host(base_url)
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=BROWSER_ARGS)
            try:
                ctx = browser.new_context(locale="de-DE")
                page = ctx.new_page()
                client_id = goto_login(ctx, page, base_url)

                def logged_in() -> bool:
                    resp = ctx.request.get(urljoin(base_url + "/", DASHBOARD))
                    return is_logged_in(resp.url, resp.text())

                _Login(page, base_url, ui, settle_s).run(logged_in, timeout_s)
                ua = page.evaluate("navigator.userAgent")
                state = ilias_state(ctx, base_url)
            finally:
                browser.close()
    except EOFError:
        raise SessionError("Eingabe beendet – Login abgebrochen.") from None
    except PWError as e:
        # Nur die erste Zeile: die weiteren können Einzelheiten der Aktion enthalten.
        raise SessionError(f"Browserfehler beim Login: {clean(str(e).splitlines()[0], 200)}") from None
    return Session(base_url=base_url, storage_state=state, user_agent=ua, client_id=client_id)
