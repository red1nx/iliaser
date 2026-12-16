"""Kommandozeile."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .session import SESSION_FILE, Session, SessionError, normalize_base_url


COOKIE_HELP = """\
How to copy the value of "{name}" (only AFTER logging in, because ILIAS issues a
new ID at login):

  Safari   Once: Safari > Settings > Advanced > enable "Show features for web
           developers".
           Then, on the ILIAS page: Option-Command-I (Web Inspector) > Storage >
           Cookies > "{name}" > double-click the value and copy it.
  Chrome / Edge / Brave   Option-Command-I or F12 > Application > Cookies > {host}
  Firefox                 Option-Command-I or F12 > Storage > Cookies > {host}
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
        print("Opening the login page in your default browser ...")
    if not has_desktop() or not webbrowser.open(login_url):
        print(f"Open this address in any browser, on this or another device:\n  {login_url}")
    print("\n1. Log in there as usual.")
    print("2. Then copy the session cookie.\n")
    print(COOKIE_HELP.format(name=info["session_name"], host=urlsplit(base).hostname))
    for attempt in range(3):
        raw = getpass.getpass(f"Paste the value of {info['session_name']} (input is hidden) and press Enter: ")
        try:
            value = clean_cookie_input(raw, info["session_name"])
        except ValueError as e:
            print(f"  {e} Please try again.")
            continue
        sess = session_from_cookie(base, info, value)
        print("Checking the session ...")
        with Ilias(sess, delay_s=0) as il:
            if il.check():
                return sess
        print("  This value does not belong to a logged-in session. Did you copy it after "
              "logging in?")
    raise SessionError("Login failed.")


def cmd_login(args) -> int:
    from .discover import find_base

    if args.url:
        base = normalize_base_url(args.url)
    else:
        try:
            base = Session.load().base_url
        except SessionError:
            raise SessionError("The ILIAS address is required for the first login: "
                               "./run.sh login <ilias-url>") from None
    base = find_base(base)
    print(f"ILIAS: {base}")
    if args.cookie:
        sess = login_standard_browser(base)
    elif args.terminal or not has_desktop():
        from .terminal_login import terminal_login

        if not args.terminal:
            print("No graphical desktop found, using terminal login.")
        sess = terminal_login(base)
    else:
        from .client import interactive_login

        sess = interactive_login(base)
    sess.save(SESSION_FILE)
    print(f"Login successful. Session saved to {SESSION_FILE}.")
    return 0


def cmd_check(args) -> int:
    from .client import Ilias

    sess = Session.load()
    with Ilias(sess) as il:
        ok = il.check()
    if ok:
        print(f"The session for {sess.base_url} is valid.")
        return 0
    print(f"Session expired. Please log in again: ./run.sh login {sess.base_url}")
    return 2


def cmd_courses(args) -> int:
    from .client import Ilias
    from .config import ensure_config, load_config
    from .courses import by_group, fetch_dashboard, fetch_memberships
    from .crawl import type_name

    if ensure_config():
        print("Created config.toml with default settings. You can edit it freely.\n")
    cfg = load_config()
    with Ilias(Session.load(), delay_s=cfg.delay_s) as il:
        entries = fetch_dashboard(il)
        shown = {e.ref_id for e in entries}
        others = [e for e in fetch_memberships(il) if e.ref_id not in shown]

    def show(e):
        flag = "  [excluded]" if cfg.is_excluded(e.ref_id, e.title) else ""
        name = cfg.course_names.get(e.ref_id)
        alias = f"  → folder \"{name}\"" if name else ""
        print(f"  {e.ref_id:>8}  {type_name(e.obj_type):<6}  {e.title}{alias}{flag}")

    for group, items in by_group(entries).items():
        print(f"\n{group or 'No category'}")
        for e in items:
            show(e)
    print(f"\nDashboard entries: {len(entries)}. These are what sync downloads.")
    if others:
        print("\nMemberships not on the dashboard (not downloaded):")
        for e in others:
            show(e)
    return 0


def cmd_sync(args) -> int:
    from .client import Ilias
    from .config import ensure_config, load_config
    from . import sync

    if ensure_config():
        print("Created config.toml with default settings.")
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
    print(f"{final}\n-> {target} ({len(html)} characters)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="iliaser", description="Mirror files from ILIAS courses to a local folder.")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("login", help="log in (browser window or terminal)")
    s.add_argument("url", nargs="?", help="ILIAS address, e.g. www.ilias.fh-dortmund.de "
                   "(only required the first time)")
    way = s.add_mutually_exclusive_group()
    way.add_argument("--terminal", action="store_true",
                     help="no window: enter credentials and second factor in the terminal")
    way.add_argument("--cookie", action="store_true",
                     help="fallback: log in with another browser and paste the session cookie")
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("check", help="check whether the saved session is still valid")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("courses", help="list the dashboard entries with their ref_id")
    s.set_defaults(func=cmd_courses)

    s = sub.add_parser("sync", help="download new and changed files")
    s.add_argument("--dry-run", action="store_true", help="show what would be downloaded without downloading it")
    s.add_argument("--target", help="download directory (default: target in config.toml)")
    s.add_argument("--course", type=int, action="append", metavar="REF_ID",
                   help="process only this dashboard entry (repeatable)")
    s.add_argument("--details", action="store_true", help="list every unsupported object individually")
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
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # ConfigError, UnsafeRequest, Netzwerk
        from .client import NetworkError
        from .config import ConfigError
        from .download import StateError
        from .safety import UnsafeRequest

        if isinstance(e, (ConfigError, NetworkError, StateError, UnsafeRequest)):
            print(f"Error: {e}", file=sys.stderr)
            return 1
        raise
    except KeyboardInterrupt:
        print("\nAborted.", file=sys.stderr)
        return 130
