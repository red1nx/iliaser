"""Datei- und Ordnernamen bereinigen; Pfade dürfen den Zielordner nie verlassen."""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                 *(f"LPT{i}" for i in range(1, 10))}
MAX_COMPONENT_BYTES = 200   # sicher unter 255 Byte (ext4/APFS/NTFS), Platz für Zusätze


class PathEscapeError(Exception):
    pass


def _truncate_utf8(s: str, max_bytes: int) -> str:
    b = s.encode("utf-8")
    if len(b) <= max_bytes:
        return s
    return b[:max_bytes].decode("utf-8", errors="ignore").rstrip()


def sanitize_component(name: str, fallback: str = "_") -> str:
    """Ein einzelner Datei-/Ordnername, sicher auf macOS, Linux und Windows."""
    s = unicodedata.normalize("NFC", name or "")
    s = " ".join(s.split())                 # Zeilenumbrüche/Tabs/Mehrfach-Leerzeichen
    s = _FORBIDDEN.sub("_", s)
    s = s.strip(" .")                       # Windows: keine Punkte/Leerzeichen am Ende
    if s in ("", ".", ".."):
        s = fallback
    stem = s.split(".")[0].upper()
    if stem in _WIN_RESERVED:
        s = "_" + s
    if len(s.encode("utf-8")) > MAX_COMPONENT_BYTES:
        root, ext = os.path.splitext(s)
        if 0 < len(ext) <= 11:
            s = _truncate_utf8(root, MAX_COMPONENT_BYTES - len(ext.encode("utf-8"))) + ext
        else:
            s = _truncate_utf8(s, MAX_COMPONENT_BYTES)
    return s


def file_name(title: str, ext: str) -> str:
    """Titel + Endung (falls der Titel sie nicht schon trägt)."""
    t = (title or "").strip().strip(".") or "file"
    e = (ext or "").strip().lstrip(".")
    if e and not t.lower().endswith("." + e.lower()):
        t = f"{t}.{e}"
    return sanitize_component(t, fallback="datei" + (f".{e}" if e else ""))


def with_suffix_tag(name: str, tag: str) -> str:
    """'Skript.pdf' + '2026-10-07' -> 'Skript (2026-10-07).pdf'."""
    root, ext = os.path.splitext(name)
    if not (0 < len(ext) <= 11):
        root, ext = name, ""
    return sanitize_component(f"{root} ({tag}){ext}")


def safe_join(base: Path, *components: str) -> Path:
    """Verbindet bereinigte Komponenten und prüft, dass das Ergebnis in base liegt."""
    base_res = Path(base).resolve()
    p = base_res
    for c in components:
        p = p / sanitize_component(c)
    res = p.resolve()
    if os.path.commonpath([str(base_res), str(res)]) != str(base_res) or res == base_res:
        raise PathEscapeError(f"Path outside the download directory: {res}")
    return res
