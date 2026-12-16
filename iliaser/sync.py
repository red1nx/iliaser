"""sync: Kurse durchlaufen, Dateien planen und laden."""
from __future__ import annotations

import re
import sys
from collections import Counter
from datetime import date
from http.client import HTTPException
from pathlib import Path

from .config import Config
from .courses import fetch_dashboard
from .crawl import CONTAINER_TYPES, CourseResult, PlannedFile, Unsupported, crawl_course, type_name
from .download import DownloadError, State, TypeNotAllowed, extension, fetch_to, version_name
from .paths import PathEscapeError, safe_join, sanitize_component
from .safety import UnsafeRequest

STATE_FILE = Path("state.json")
NO_FINGERPRINT = "||"      # Datei ohne Metadaten (nur im Seitentext verlinkt)

NEW, CHANGED, SAME, MISSING = "new", "changed", "unchanged", "missing locally"


def course_parts(res: CourseResult) -> list[str]:
    group = [sanitize_component(res.entry.group)] if res.entry.group else []
    return group + [sanitize_component(res.folder)]


def local_path(target: Path, res: CourseResult, pf: PlannedFile) -> Path:
    return safe_join(target, *course_parts(res), *pf.rel_dirs, pf.name)


def status(pf: PlannedFile, state: State, target: Path) -> str:
    rec = state.get(pf.item.state_key)
    if rec is None:
        return NEW
    fp = pf.item.fingerprint()
    if fp != NO_FINGERPRINT and rec["fp"] != fp:
        return CHANGED
    if not safe_join(target, *rec["path"].split("/")).exists():
        return MISSING
    return SAME


def file_type(pf: PlannedFile) -> str:
    """Endung laut ILIAS, sonst aus dem Namen; '' wenn erst der Download sie verrät."""
    # Cloud-Dateien (mit eigenem Schlüssel) tragen immer ihren echten Dateinamen.
    return pf.item.ext or extension(pf.name) or ("no extension" if pf.item.key else "")


def load_file(il, state: State, target: Path, res: CourseResult, pf: PlannedFile, st: str,
              cfg: Config) -> tuple[str, int]:
    """Lädt eine Datei und trägt sie erst nach Erfolg in state.json ein."""
    wanted = local_path(target, res, pf)
    name = wanted.name
    if st == CHANGED:
        name = version_name(name, pf.item.date, date.today())
    final, size = fetch_to(il, pf.download_href, wanted.parent, name, pf.item.ref_id,
                           approx_bytes(pf.item.size), None if file_type(pf) else cfg.allows_type)
    rel = final.relative_to(target.resolve()).as_posix()
    state.record(pf.item.state_key, rel, pf.item.fingerprint(), size)
    return rel, size


_SIZE_RE = re.compile(r"([\d.,]+)\s*([KMG]?i?B|Bytes?)", re.I)
_UNITS = {"b": 1, "byte": 1, "bytes": 1, "kb": 1e3, "kib": 1024, "mb": 1e6, "mib": 1024**2,
          "gb": 1e9, "gib": 1024**3}


def approx_bytes(size: str) -> float:
    m = _SIZE_RE.search(size or "")
    if not m:
        return 0.0
    num = m.group(1)
    num = num.replace(".", "").replace(",", ".") if "," in num else num
    try:
        return float(num) * _UNITS.get(m.group(2).lower(), 1)
    except ValueError:
        return 0.0


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"


def select_courses(il, cfg: Config, only: list[int] | None):
    entries = fetch_dashboard(il)
    chosen, skipped = [], []
    for e in entries:
        if only and e.ref_id not in only:
            continue
        if cfg.is_excluded(e.ref_id, e.title) and not only:
            skipped.append(e)
            continue
        chosen.append(e)
    if only:
        missing = set(only) - {e.ref_id for e in entries}
        for m in sorted(missing):
            print(f"Note: ref_id {m} is not on your dashboard.")
    return chosen, skipped


def run(il, cfg: Config, target: Path, dry_run: bool, only: list[int] | None,
        details: bool = False) -> int:
    tty = sys.stdout.isatty()
    state = State(STATE_FILE, target)
    chosen, skipped = select_courses(il, cfg, only)
    if not chosen:
        print("No dashboard entries found or selected.")
        return 0
    totals = Counter()
    total_bytes = 0.0
    all_unsupported = []
    all_warnings = []
    errors: list[str] = []
    loaded, loaded_bytes = 0, 0
    skipped_types: Counter = Counter()
    skipped_bytes = 0.0

    used_folders: set[tuple[str, str]] = set()
    for i, entry in enumerate(chosen, 1):
        folder = cfg.course_names.get(entry.ref_id, entry.title)
        key = (entry.group.casefold(), sanitize_component(folder).casefold())
        if key in used_folders:
            folder = f"{folder} ({entry.ref_id})"
        used_folders.add(key)
        print(f"\n[{i}/{len(chosen)}] {entry.group + ' / ' if entry.group else ''}{folder}")
        if entry.obj_type not in CONTAINER_TYPES | {"crs"}:
            print(f"   ({type_name(entry.obj_type)}: not supported)")
            all_unsupported.append((folder, Unsupported(entry.obj_type, entry.title, "Dashboard")))
            continue
        prog = (lambda p: print(f"\r\033[K   ... {p}"[:150], end="", flush=True)) if tty else None
        res = crawl_course(il, entry, folder, progress=prog)
        if tty:
            print("\r\033[K", end="")
        wanted = 0
        for pf in res.files:
            ext = file_type(pf)
            if ext and not cfg.allows_type(ext):
                skipped_types[ext] += 1
                skipped_bytes += approx_bytes(pf.item.size)
                continue
            wanted += 1
            st = status(pf, state, target)
            totals[st] += 1
            rel = "/".join(pf.rel_dirs + [pf.name])
            meta = ", ".join(x for x in (pf.item.size, pf.item.date.replace("T", " ")) if x)
            if st != SAME:
                total_bytes += approx_bytes(pf.item.size)
            mark = {NEW: "+", CHANGED: "~", MISSING: "!", SAME: "="}[st]
            if dry_run or st != SAME:
                print(f"   {mark} {rel}" + (f"  ({meta})" if meta else "") + f"  [{st}]", flush=True)
            if dry_run or st == SAME:
                continue
            try:
                saved, size = load_file(il, state, target, res, pf, st, cfg)
            except TypeNotAllowed as e:
                totals[st] -= 1
                skipped_types[str(e)] += 1
                print(f"       skipped (type: {e})")
                continue
            except (DownloadError, UnsafeRequest, PathEscapeError, OSError, HTTPException) as e:
                errors.append(f"{res.folder}/{rel}: {e}")
                print(f"       ERROR: {e}")
                continue
            loaded += 1
            loaded_bytes += size
            if not saved.endswith("/" + pf.name):
                print(f"       saved as {saved.rsplit('/', 1)[-1]}")
        if not res.files:
            print("   (no files found)")
        all_unsupported += [(res.folder, u) for u in res.unsupported]
        all_warnings += res.warnings
        errors += res.errors
        rest = len(res.files) - wanted
        print(f"   Files: {wanted}{f' ({rest} of other types skipped)' if rest else ''}, pages visited: {res.pages_visited}")

    print("\n" + "=" * 60)
    print(("Dry run, nothing was downloaded. " if dry_run else "")
          + f"Files: {sum(totals.values())} "
          f"(new: {totals[NEW]}, changed: {totals[CHANGED]}, missing locally: {totals[MISSING]}, "
          f"unchanged: {totals[SAME]})")
    if dry_run and total_bytes:
        print(f"To download: about {human(total_bytes)}")
    if not dry_run:
        print(f"Downloaded: {loaded} ({human(loaded_bytes)})")
    print(f"Target: {target}")
    print(f"File types: {', '.join(sorted(cfg.file_types))} (config.toml: file_types)")
    if skipped_types:
        print(f"Skipped by file type: {sum(skipped_types.values())} (about {human(skipped_bytes)}): "
              + ", ".join(f"{n}× {t}" for t, n in skipped_types.most_common()))
    if skipped:
        print(f"Excluded (config.toml): {', '.join(e.title for e in skipped)}")
    if all_warnings:
        print("\nWarnings:")
        for w in all_warnings:
            print(f"  - {w}")
    if all_unsupported:
        print("\nUnsupported objects (not downloaded):")
        counts = Counter(type_name(u.obj_type) for _, u in all_unsupported)
        print("  " + ", ".join(f"{n}× {t}" for t, n in counts.most_common()))
        if details:
            for course, u in all_unsupported:
                print(f"  - {type_name(u.obj_type):<14} {u.where}/{u.title}")
        else:
            print("  (use --details for the full list)")
    if errors:
        print(f"\nINCOMPLETE, errors: {len(errors)} (the next sync will try again):")
        for e in errors:
            print(f"  - {e}")
        return 1
    return 0
