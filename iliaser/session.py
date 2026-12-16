"""Sitzung speichern/laden und Login-Zustand erkennen.

session.json wird nur geschrieben und geladen, nie ausgegeben.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

SESSION_FILE = Path("session.json")


class SessionError(Exception):
    """Keine oder abgelaufene Sitzung."""


def normalize_base_url(url: str) -> str:
    """Macht aus einer beliebigen ILIAS-URL die Basis-URL (Ordner mit ilias.php).

    https://host/ilias            -> https://host/ilias
    https://host/ilias/login.php  -> https://host/ilias
    https://host/goto.php/crs/12  -> https://host
    """
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http"):
        raise ValueError(f"Ungültige URL: {url}")
    segments = [s for s in parts.path.split("/") if s]
    kept = []
    for seg in segments:
        if seg.lower().endswith(".php"):
            break
        kept.append(seg)
    path = "/" + "/".join(kept) if kept else ""
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def is_login_url(url: str) -> bool:
    """True, wenn die URL eine Login-/Startup-Seite ist."""
    parts = urlsplit(url)
    path = parts.path.lower()
    if path.endswith(("/login.php", "/shib_login.php", "/saml.php", "/openidconnect.php")):
        return True
    q = {k.lower(): [v.lower() for v in vs] for k, vs in parse_qs(parts.query).items()}
    if "ilstartupgui" in q.get("baseclass", []):
        return True
    if "force_login" in q.get("cmd", []):
        return True
    return False


def is_logged_in(final_url: str, html: str) -> bool:
    """Bewertet eine geladene ILIAS-Seite.

    Gast/abgelaufen: Weiterleitung auf eine Login-Seite oder ein
    "force_login"-Link in der Metaleiste (öffentlicher Bereich).
    """
    if is_login_url(final_url):
        return False
    if "cmd=force_login" in html:
        return False
    return True


_COOKIE_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789,-")


def clean_cookie_input(raw: str, name: str = "PHPSESSID") -> str:
    """Bereinigt einen eingefügten Cookie-Wert ('abc', '"abc"', 'PHPSESSID=abc; …')."""
    v = raw.strip()
    for part in v.split(";"):
        part = part.strip()
        if part.lower().startswith(name.lower() + "="):
            v = part.split("=", 1)[1]
            break
    v = v.strip().strip('"').strip("'").strip()
    if not (16 <= len(v) <= 256) or not set(v) <= _COOKIE_CHARS:
        raise ValueError("Das sieht nicht wie ein gültiger Sitzungswert aus.")
    return v


def same_site(url: str, base_url: str) -> bool:
    a, b = urlsplit(url), urlsplit(base_url)
    base_path = b.path.rstrip("/")
    return (a.scheme == b.scheme and a.netloc.lower() == b.netloc.lower()
            and (a.path == base_path or a.path.startswith(base_path + "/")))


@dataclass
class Session:
    base_url: str
    storage_state: dict
    user_agent: str | None = None
    client_id: str | None = None
    saved_at: float = 0.0

    def save(self, path: Path = SESSION_FILE) -> None:
        data = {
            "format": 1,
            "base_url": self.base_url,
            "client_id": self.client_id,
            "user_agent": self.user_agent,
            "saved_at": self.saved_at or time.time(),
            "storage_state": self.storage_state,
        }
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        os.chmod(path, 0o600)

    @classmethod
    def load(cls, path: Path = SESSION_FILE) -> "Session":
        if not path.exists():
            raise SessionError("Keine Sitzung gefunden. Bitte zuerst: ./run.sh login <ilias-url>")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                base_url=data["base_url"],
                storage_state=data["storage_state"],
                user_agent=data.get("user_agent"),
                client_id=data.get("client_id"),
                saved_at=data.get("saved_at", 0.0),
            )
        except (ValueError, KeyError) as e:
            raise SessionError("session.json ist beschädigt. Bitte neu einloggen.") from e
