"""config.toml: wird einmal angelegt und danach nur noch gelesen – nie überschrieben."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILE = Path("config.toml")

TEMPLATE = """\
# iliaser configuration
#
# iliaser creates this file if it is missing and never overwrites it.
# Any setting you leave out falls back to the default shown here.

[general]

# Download directory: absolute, or relative to the project directory.
target = "downloads"

# Minimum delay between two requests to ILIAS, in seconds.
request_delay = 1.0

# File types to download.
#   "pdf", "docx", "zip", ...   individual file extensions
#   "all"                       every file type except video
#   "video"                     video files (never included unless listed)
# To download everything, use ["all", "video"].
file_types = ["pdf"]

# Courses and groups to skip, by ref_id or exact title.
# Run "./run.sh courses" to look up a ref_id.
exclude = [
  # 123456,
  # "Course title",
]

# Custom folder names: ref_id = "Folder name"
[course_names]
# 123456 = "Mathematics 1"
"""

# Frühere deutsche Namen. Sie gelten weiter, der englische Name hat Vorrang.
OLD_NAMES = {"target": "ziel", "request_delay": "pause_sekunden", "file_types": "dateitypen",
             "exclude": "ausschliessen"}


class ConfigError(Exception):
    pass


VIDEO_EXTS = {"mp4", "m4v", "mov", "mkv", "webm", "avi", "wmv", "flv", "mpg", "mpeg", "ogv", "3gp",
              "ts", "m2ts", "mts", "vob"}


def _file_types(value) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip(" .*") for v in value):
        raise ConfigError('file_types must be a list, e.g. file_types = ["pdf"]')
    types = {v.strip().lstrip("*.").lower() for v in value}
    return frozenset("all" if t == "alle" else t for t in types)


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
        return ("video" if ext in VIDEO_EXTS else "all") in self.file_types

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
            raise ConfigError(f"[{section}]: key '{k}' is not a ref_id (number).")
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
        raise ConfigError(f"config.toml is invalid: {e}") from e
    old, new = data.get("allgemein", {}), data.get("general", {})

    def get(name: str, default):
        return new.get(name, old.get(OLD_NAMES[name], default))

    names = _int_keys(data.get("kursnamen", {}), "kursnamen")
    names.update(_int_keys(data.get("course_names", {}), "course_names"))
    return Config(
        target=str(get("target", "downloads")),
        delay_s=float(get("request_delay", 1.0)),
        file_types=_file_types(get("file_types", ["pdf"])),
        exclude=list(get("exclude", [])),
        course_names=names,
    )
