"""Findet die ILIAS-Adresse, wenn der Pfad fehlt (host statt host/ilias)."""
from __future__ import annotations

import http.cookiejar
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .session import SessionError, normalize_base_url


def _open(url: str) -> tuple[str, bool]:
    """Anonymer Abruf -> (Adresse nach Weiterleitungen, sieht nach ILIAS aus)."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    with opener.open(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (iliaser)"}), timeout=30) as r:
        html = r.read(500_000).decode("utf-8", "replace")
        return r.geturl(), any(c.name == "ilClientId" for c in jar) or "ilias" in html.lower()


def find_base(base: str) -> str:
    """Prüft base, dann das Ziel der Startseite, dann base/ilias."""
    candidates = [base]
    try:
        final, _ = _open(base + "/")
        # /ilias/go/root/1 (kurze Links) -> /ilias
        target = normalize_base_url(final.split("/go/", 1)[0])
        if urlsplit(target).scheme == "https" or urlsplit(base).scheme == "http":
            candidates.append(target)
    except (OSError, ValueError):
        pass
    candidates.append(base + "/ilias")
    reason = ""
    for c in dict.fromkeys(candidates):
        try:
            if _open(c + "/login.php?cmd=force_login")[1]:
                return c
        except urllib.error.HTTPError as e:
            if c == base and e.code != 404:
                return base          # Server mag nur diese Abfrage nicht: Browser versuchen lassen
        except OSError as e:
            reason = reason or f" ({getattr(e, 'reason', e)})"
    raise SessionError(f"Unter {base} habe ich kein ILIAS gefunden{reason}. Bitte die Adresse aus der "
                       "Browserzeile nehmen, z. B. https://www.ilias.fh-dortmund.de/ilias")
