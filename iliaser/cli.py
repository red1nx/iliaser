"""Kommandozeile."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .session import SESSION_FILE, Session, SessionError, normalize_base_url


COOKIE_HELP = """\
So kopierst du den Wert von „{name}“ (erst NACH dem Login – ILIAS vergibt beim
Login eine neue Kennung):

  Safari   Einmalig: Safari › Einstellungen › Erweitert › „Funktionen für
           Webentwickler anzeigen“ einschalten.
           Dann auf der ILIAS-Seite: ⌥⌘I (Web-Inspektor) › Tab „Speicher“ ›
           Cookies › Zeile „{name}“ › Wert doppelklicken und kopieren.
  Chrome / Edge / Brave   ⌥⌘I bzw. F12 › „Anwendung“ › Cookies › {host}
  Firefox                 ⌥⌘I bzw. F12 › „Web-Speicher“ › Cookies › {host}
"""


def has_desktop() -> bool:
    """False auf Linux ohne grafische Oberfläche (z. B. Server über SSH)."""
    if not sys.platform.startswith("linux"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def login_standard_browser(base: str) -> Session:
    import getpass
    import webbrowser
    from urllib.parse import urlsplit

    from .client import Ilias, probe_site, session_from_cookie
    from .session import clean_cookie_input

    info = probe_site(base)
    login_url = base + "/login.php?cmd=force_login&lang=de"
    if info.get("client_id"):
        login_url += f"&client_id={info['client_id']}"
    if has_desktop():
        print("Öffne die Login-Seite im Standard-Browser …")
    if not has_desktop() or not webbrowser.open(login_url):
        print(f"Bitte diese Adresse in einem Browser öffnen, auch auf einem anderen Gerät:\n  {login_url}")
    print("\n1. Logge dich dort wie gewohnt ein.")
    print("2. Kopiere danach den Sitzungs-Cookie.\n")
    print(COOKIE_HELP.format(name=info["session_name"], host=urlsplit(base).hostname))
    for attempt in range(3):
        raw = getpass.getpass(f"Wert von {info['session_name']} einfügen (bleibt unsichtbar), dann Enter: ")
        try:
            value = clean_cookie_input(raw, info["session_name"])
        except ValueError as e:
            print(f"  {e} Bitte nochmal.")
            continue
        sess = session_from_cookie(base, info, value)
        print("Prüfe die Sitzung …")
        with Ilias(sess, delay_s=0) as il:
            if il.check():
                return sess
        print("  Mit diesem Wert ist man nicht eingeloggt. Bist du schon angemeldet und hast "
              "den Wert nach dem Login kopiert?")
    raise SessionError("Login nicht gelungen.")


def cmd_login(args) -> int:
    from .discover import find_base

    if args.url:
        base = normalize_base_url(args.url)
    else:
        try:
            base = Session.load().base_url
        except SessionError:
            raise SessionError("Beim ersten Login bitte die ILIAS-Adresse angeben: "
                               "./run.sh login <ilias-url>") from None
    base = find_base(base)
    print(f"ILIAS: {base}")
    if args.cookie:
        sess = login_standard_browser(base)
    elif args.terminal or not has_desktop():
        from .terminal_login import terminal_login

        if not args.terminal:
            print("Kein Desktop gefunden, Anmeldung im Terminal.")
        sess = terminal_login(base)
    else:
        from .client import interactive_login

        sess = interactive_login(base)
    sess.save(SESSION_FILE)
    print(f"Login erkannt. Sitzung gespeichert in {SESSION_FILE} (nur für dich lesbar).")
    return 0


def cmd_check(args) -> int:
    from .client import Ilias

    sess = Session.load()
    with Ilias(sess) as il:
        ok = il.check()
    if ok:
        print(f"Sitzung für {sess.base_url} ist gültig.")
        return 0
    print(f"Sitzung abgelaufen. Bitte neu einloggen: ./run.sh login {sess.base_url}")
    return 2


def cmd_courses(args) -> int:
    from .client import Ilias
    from .config import ensure_config, load_config
    from .courses import by_group, fetch_dashboard, fetch_memberships
    from .crawl import type_name

    if ensure_config():
        print("config.toml angelegt (Vorlage). Du kannst sie frei bearbeiten.\n")
    cfg = load_config()
    with Ilias(Session.load(), delay_s=cfg.delay_s) as il:
        entries = fetch_dashboard(il)
        shown = {e.ref_id for e in entries}
        others = [e for e in fetch_memberships(il) if e.ref_id not in shown]

    def show(e):
        flag = "  [ausgeschlossen]" if cfg.is_excluded(e.ref_id, e.title) else ""
        name = cfg.course_names.get(e.ref_id)
        alias = f"  → Ordner „{name}“" if name else ""
        print(f"  {e.ref_id:>8}  {type_name(e.obj_type):<6}  {e.title}{alias}{flag}")

    for group, items in by_group(entries).items():
        print(f"\n{group or 'Ohne Kategorie'}")
        for e in items:
            show(e)
    print(f"\n{len(entries)} Einträge auf dem Dashboard. Genau diese lädt sync.")
    if others:
        print("\nMitglied, aber nicht auf dem Dashboard (wird nicht geladen):")
        for e in others:
            show(e)
    return 0


def cmd_sync(args) -> int:
    from .client import Ilias
    from .config import ensure_config, load_config
    from . import sync

    if ensure_config():
        print("config.toml angelegt (Vorlage).")
    cfg = load_config()
    target = Path(args.target or cfg.target).expanduser()
    sess = Session.load()
    with Ilias(sess, delay_s=cfg.delay_s) as il:
        return sync.run(il, cfg, target.resolve(), args.dry_run, args.course, args.details)


def cmd_debug_fetch(args) -> int:
    """Entwicklerhilfe: speichert eine Seite nach debug/ (nur GET, nur freigegebene Befehle)."""
    from .client import Ilias

    sess = Session.load()
    out = Path("debug")
    out.mkdir(exist_ok=True)
    with Ilias(sess) as il:
        final, html = il.get_html(args.href)
    target = out / (args.name + ".html")
    target.write_text(html, encoding="utf-8")
    print(f"{final}\n-> {target} ({len(html)} Zeichen)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="iliaser", description="Dateien aus ILIAS-Kursen laden.")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("login", help="einloggen (Browserfenster oder Terminal)")
    s.add_argument("url", nargs="?", help="ILIAS-Adresse, z. B. www.ilias.fh-dortmund.de "
                   "(nur beim ersten Mal nötig)")
    way = s.add_mutually_exclusive_group()
    way.add_argument("--terminal", action="store_true",
                     help="ohne Fenster: Anmeldedaten und zweiten Faktor im Terminal eingeben")
    way.add_argument("--cookie", action="store_true",
                     help="Notlösung: in einem anderen Browser einloggen und den Sitzungs-Cookie "
                          "von Hand einfügen")
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("check", help="prüfen, ob die Sitzung noch gültig ist")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("courses", help="Kurse und Gruppen vom Dashboard auflisten")
    s.set_defaults(func=cmd_courses)

    s = sub.add_parser("sync", help="Dateien laden (nur neue/geänderte)")
    s.add_argument("--dry-run", action="store_true", help="nur anzeigen, nichts laden")
    s.add_argument("--target", help="Zielordner (Standard: downloads bzw. config.toml)")
    s.add_argument("--course", type=int, action="append", metavar="REF_ID",
                   help="nur diesen Kurs (mehrfach möglich)")
    s.add_argument("--details", action="store_true", help="nicht unterstützte Objekte einzeln auflisten")
    s.set_defaults(func=cmd_sync)

    s = sub.add_parser("debug-fetch", help=argparse.SUPPRESS)
    s.add_argument("href")
    s.add_argument("name")
    s.set_defaults(func=cmd_debug_fetch)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except SessionError as e:
        print(f"Fehler: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # ConfigError, UnsafeRequest, Netzwerk
        from .client import NetworkError
        from .config import ConfigError
        from .download import StateError
        from .safety import UnsafeRequest

        if isinstance(e, (ConfigError, NetworkError, StateError, UnsafeRequest)):
            print(f"Fehler: {e}", file=sys.stderr)
            return 1
        raise
    except KeyboardInterrupt:
        print("\nAbgebrochen.", file=sys.stderr)
        return 130
