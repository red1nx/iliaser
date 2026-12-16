"""Dateien laden: erst als .part, dann umbenennen. Nie löschen, nie überschreiben."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import date, datetime
from email.message import Message
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote

from .paths import sanitize_component, with_suffix_tag

CHUNK = 256 * 1024
RETRY_WAITS = (5, 20)      # Sekunden Pause vor dem 2. und 3. Versuch


class DownloadError(Exception):
    """Eine einzelne Datei konnte nicht geladen werden; der Lauf geht weiter."""


class TypeNotAllowed(Exception):
    """Erst die Antwort verriet den Dateityp, und der ist nicht freigegeben."""


class IncompleteDownload(DownloadError):
    """Verbindung brach mitten in der Datei ab."""


# --- Antwort-Header ----------------------------------------------------------
def filename_from_headers(headers) -> str | None:
    """Originaldateiname aus Content-Disposition (RFC 6266), falls vorhanden."""
    raw = headers.get("Content-Disposition")
    if not raw:
        return None
    m = re.search(r"filename\*\s*=\s*([\w-]+)'[^']*'([^;]+)", raw, re.I)
    if m:
        try:
            return unquote(m.group(2).strip().strip('"'), encoding=m.group(1)) or None
        except LookupError:
            pass
    msg = Message()
    msg["Content-Disposition"] = raw
    name = msg.get_filename()
    if not name:
        return None
    try:  # http.client liefert Header als latin-1; viele Server senden UTF-8
        name = name.encode("latin-1").decode("utf-8")
    except UnicodeError:
        pass
    return unquote(name) if re.search(r"%[0-9A-Fa-f]{2}", name) else name


def is_attachment(headers) -> bool:
    return bool(re.match(r"\s*(attachment|inline)\b", headers.get("Content-Disposition") or "", re.I))


def extension(name: str | None) -> str:
    """'Skript.PDF' -> 'pdf'; '' wenn der Name keine erkennbare Endung hat."""
    m = re.search(r"[^.]\.([A-Za-z0-9]{1,10})$", name or "")
    return m.group(1).lower() if m else ""


# --- Zielnamen ----------------------------------------------------------------
def _free_name(directory: Path, name: str, taken: set[str] = frozenset()) -> str:
    """Erster freier Name: 'x.pdf', 'x (2).pdf', 'x (3).pdf' …"""
    cand, n = name, 2
    while os.path.lexists(directory / cand) or cand.casefold() in taken:
        cand = with_suffix_tag(name, str(n))
        n += 1
    return cand


def version_name(name: str, item_date: str, today: date) -> str:
    """Name für eine neue Version: Änderungsdatum aus ILIAS, sonst heutiges Datum."""
    return with_suffix_tag(name, item_date[:10] or today.isoformat())


def add_extension(name: str, header_name: str | None) -> str:
    """Ergänzt die Endung aus dem Originalnamen, wenn der geplante Name keine hat."""
    ext = os.path.splitext(header_name or "")[1]
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", ext) or name.lower().endswith(ext.lower()):
        return name
    if re.fullmatch(r"\.[A-Za-z0-9]{1,5}", os.path.splitext(name)[1]):
        return name
    return sanitize_component(name + ext)


# --- Schreiben ------------------------------------------------------------------
def publish(part: Path, directory: Path, name: str) -> Path:
    """Gibt der fertigen .part-Datei ihren Namen, ohne je etwas zu überschreiben."""
    while True:
        final = directory / _free_name(directory, name)
        try:
            os.link(part, final)        # atomar, schlägt fehl, wenn das Ziel existiert
        except FileExistsError:
            continue
        except OSError:                 # Dateisystem ohne Hardlinks (z. B. exFAT)
            try:
                # Namen exklusiv reservieren, dann die eigene leere Datei ersetzen
                os.close(os.open(final, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            except FileExistsError:
                continue
            os.replace(part, final)
            return final
        os.unlink(part)
        return final


def is_transient(e: BaseException) -> bool:
    """Netzaussetzer und Serverfehler lohnen einen neuen Versuch, 403/404 nicht."""
    if isinstance(e, HTTPError):
        return e.code in (429, 500, 502, 503, 504)
    return isinstance(e, (IncompleteDownload, URLError, TimeoutError, ConnectionError, HTTPException))


def with_retries(action, waits=RETRY_WAITS, transient=is_transient):
    """Führt action() aus und wiederholt sie nach Netzfehlern mit wachsender Pause."""
    for wait in waits:
        try:
            return action()
        except Exception as e:
            if not transient(e):
                raise
            time.sleep(wait)
    return action()


def fetch_to(il, href: str, directory: Path, name: str, ref_id: int, shown_size: float = 0,
             allows_type=None) -> tuple[Path, int]:
    """Wie _fetch_once, aber mit neuen Versuchen nach Netzfehlern."""
    return with_retries(lambda: _fetch_once(il, href, directory, name, ref_id, shown_size, allows_type),
                        RETRY_WAITS)


def _fetch_once(il, href: str, directory: Path, name: str, ref_id: int, shown_size: float,
                allows_type) -> tuple[Path, int]:
    """Lädt href nach directory/name. Gibt (endgültiger Pfad, Bytes) zurück."""
    # Eigener Name pro Objekt: ein Rest eines abgebrochenen Laufs wird neu begonnen.
    part = directory / f".iliaser-{ref_id}.part"
    with il.open_download(href) as resp:
        if not is_attachment(resp.headers):
            raise DownloadError("ILIAS hat keine Datei geliefert (evtl. fehlt die Berechtigung)")
        original = filename_from_headers(resp.headers)
        if allows_type and not allows_type(extension(original)):
            raise TypeNotAllowed(extension(original) or "ohne Endung")
        directory.mkdir(parents=True, exist_ok=True)
        name = add_extension(name, original)
        expected = resp.headers.get("Content-Length")
        size = 0
        if part.is_symlink():
            raise DownloadError(f"{part.name} ist ein Symlink")
        with open(part, "wb") as f:
            while chunk := resp.read(CHUNK):
                f.write(chunk)
                size += len(chunk)
            f.flush()
            os.fsync(f.fileno())
    if expected and expected.isdigit() and int(expected) != size:
        raise IncompleteDownload(f"unvollständig ({size} von {expected} Bytes)")
    if not expected and size < shown_size * 0.98:
        # Cloud-Dateien kommen ohne Content-Length: mit der angezeigten Größe vergleichen.
        # (Die ist gerundet und rechnet mit 1000 statt 1024, also eine Untergrenze.)
        raise IncompleteDownload(f"unvollständig ({size} Bytes, angezeigt sind ca. {shown_size:.0f})")
    return publish(part, directory, name), size


# --- state.json -------------------------------------------------------------------
class StateError(Exception):
    pass


class State:
    """Merkt sich je Zielordner, welche Datei in welcher Fassung geladen wurde."""

    def __init__(self, path: Path, target: Path):
        self.path = path
        self.data = {"format": 2, "targets": {}}
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["format"] != 2 or not isinstance(data["targets"], dict):
                    raise ValueError
            except (ValueError, KeyError, TypeError) as e:
                raise StateError(f"{path} ist beschädigt oder hat ein unbekanntes Format. "
                                 "Bitte umbenennen und neu starten.") from e
            self.data = data
        self.files: dict = self.data["targets"].setdefault(str(target), {})

    def get(self, key: str) -> dict | None:
        return self.files.get(key)

    def record(self, key: str, rel_path: str, fingerprint: str, size: int) -> None:
        self.files[key] = {"path": rel_path, "fp": fingerprint, "bytes": size,
                           "loaded_at": datetime.now().isoformat(timespec="seconds")}
        self.save()

    def save(self) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)
