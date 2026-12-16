"""Nur-Lesen-Schutz: jede Anfrage an ILIAS läuft hier durch.

ILIAS führt Aktionen teils schon per GET aus (z. B. cmd=join). Deshalb
gibt es eine Allowlist für "cmd"-Werte statt einer Sperrliste.
"""
from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from .session import same_site

# Befehle, die nachweislich nur anzeigen oder herunterladen.
ALLOWED_CMDS = {
    "",
    "view",
    "render",
    "jumptoselecteditems",
    "frameset",
    "showsummary",
    "sendfile",       # Datei-Download (ilObjFileGUI)
}

# Nur für das Plugin "CloudStorage" (Sciebo & Co.): Ordner auflisten, Datei laden.
CLOUD_CMDS = {"asyncgetblock", "getfile"}


class UnsafeRequest(Exception):
    pass


def check_url(url: str, base_url: str) -> None:
    if not same_site(url, base_url):
        raise UnsafeRequest(f"Fremde Adresse abgelehnt: {url}")
    q = parse_qs(urlsplit(url).query, keep_blank_values=True)
    allowed = ALLOWED_CMDS
    if [c.lower() for c in q.get("cmdClass", [])] == ["ilobjcloudstoragegui"]:
        allowed = ALLOWED_CMDS | CLOUD_CMDS
    for value in q.get("cmd", []) + q.get("fallbackCmd", []):
        if value.lower() not in allowed:
            raise UnsafeRequest(f"Befehl '{value}' ist nicht als nur-lesend freigegeben: {url}")
