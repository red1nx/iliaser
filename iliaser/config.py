"""config.toml: wird einmal angelegt und danach nur noch gelesen – nie überschrieben."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILE = Path("config.toml")

TEMPLATE = """\
# iliaser – Einstellungen
# Diese Datei gehört dir: iliaser legt sie nur an, wenn sie fehlt, und
# überschreibt sie nie. Die ref_id eines Kurses zeigt ./run.sh courses.

[allgemein]
# Zielordner für sync (relativ zum Projektordner oder absolut)
ziel = "downloads"
# Pause zwischen zwei Anfragen an ILIAS in Sekunden
pause_sekunden = 1.0

# Welche Dateitypen geladen werden. Standard: nur PDF.
#   "pdf", "docx", "zip" …   einzelne Endungen
#   "alle"                   alles außer Videos
#   "video"                  Videos, nur wenn es hier ausdrücklich steht
# Beispiel für wirklich alles: dateitypen = ["alle", "video"]
dateitypen = ["pdf"]

# Kurse/Gruppen, die nie geladen werden: ref_id oder exakter Titel
ausschliessen = [
  # 123456,
  # "Titel eines Kurses",
]

# Eigene Ordnernamen für Kurse:  ref_id = "Ordnername"
[kursnamen]
# 123456 = "Mathe 1"
"""


class ConfigError(Exception):
    pass


VIDEO_EXTS = {"mp4", "m4v", "mov", "mkv", "webm", "avi", "wmv", "flv", "mpg", "mpeg", "ogv", "3gp",
              "ts", "m2ts", "mts", "vob"}


def _file_types(value) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip(" .*") for v in value):
        raise ConfigError('dateitypen muss eine Liste sein, z. B. dateitypen = ["pdf"]')
    return frozenset(v.strip().lstrip("*.").lower() for v in value)


@dataclass
class Config:
    target: str = "downloads"
    delay_s: float = 1.0
    file_types: frozenset[str] = frozenset({"pdf"})
    exclude: list = field(default_factory=list)
    course_names: dict[int, str] = field(default_factory=dict)

    def allows_type(self, ext: str) -> bool:
        """Ist die Endung freigegeben? Videos nur, wenn sie ausdrücklich genannt sind."""
        ext = ext.lower().lstrip(".")
        if ext in self.file_types:
            return True
        return ("video" if ext in VIDEO_EXTS else "alle") in self.file_types

    def is_excluded(self, ref_id: int, title: str) -> bool:
        for e in self.exclude:
            if isinstance(e, int) and e == ref_id:
                return True
            if isinstance(e, str) and (e.strip() == title.strip() or e.strip() == str(ref_id)):
                return True
        return False


def _int_keys(d: dict, section: str) -> dict[int, str]:
    out = {}
    for k, v in d.items():
        try:
            out[int(k)] = str(v)
        except ValueError:
            raise ConfigError(f"[{section}]: Schlüssel '{k}' ist keine ref_id (Zahl).")
    return out


def ensure_config(path: Path = CONFIG_FILE) -> bool:
    """Legt die Vorlage an, falls die Datei fehlt. Gibt True zurück, wenn neu angelegt."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(TEMPLATE)
    return True


def load_config(path: Path = CONFIG_FILE) -> Config:
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"config.toml ist fehlerhaft: {e}") from e
    g = data.get("allgemein", {})
    return Config(
        target=str(g.get("ziel", "downloads")),
        delay_s=float(g.get("pause_sekunden", 1.0)),
        file_types=_file_types(g.get("dateitypen", ["pdf"])),
        exclude=list(g.get("ausschliessen", [])),
        course_names=_int_keys(data.get("kursnamen", {}), "kursnamen"),
    )
