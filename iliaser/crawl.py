"""Rekursiver Durchlauf eines Kurses – nur Containerseiten werden geöffnet."""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlencode

from .parser import (CourseEntry, Item, PageError, parse_cloud_block, parse_cloud_start,
                     parse_container)
from .paths import file_name, sanitize_component

# Diese Typen werden betreten (Containerseiten, nur ansehen).
CONTAINER_TYPES = {"fold", "grp", "sess"}
MAX_DEPTH = 25

TYPE_NAMES = {
    "file": "Datei", "fold": "Ordner", "grp": "Gruppe", "crs": "Kurs", "sess": "Sitzung",
    "webr": "Weblink", "frm": "Forum", "blog": "Blog", "exc": "Übung", "tst": "Test",
    "svy": "Umfrage", "wiki": "Wiki", "lm": "Lernmodul", "htlm": "HTML-Lernmodul",
    "sahs": "SCORM-Lernmodul", "glo": "Glossar", "mcst": "Mediacast", "mep": "Medienpool",
    "book": "Buchungspool", "dcl": "Datensammlung", "poll": "Umfrage (Poll)", "chtr": "Chat",
    "lti": "LTI", "cmix": "xAPI/cmi5", "copa": "Inhaltsseite", "itgr": "Objektblock",
    "iass": "Individuelle Leistungsbewertung", "prg": "Studienprogramm", "crsr": "Kursverweis",
    "grpr": "Gruppenverweis", "catr": "Kategorieverweis", "lso": "Lernsequenz",
    "bibl": "Literaturliste", "prtt": "Portfoliovorlage", "feed": "Externer Feed",
    "xvmp": "ViMP-Video (Plugin)", "lres": "Plugin „lres“", "xcls": "Cloud-Ordner",
}


def type_name(t: str) -> str:
    return TYPE_NAMES.get(t, t)


@dataclass
class PlannedFile:
    item: Item
    rel_dirs: list[str]          # Ordner relativ zum Kursordner (bereinigt)
    name: str                    # Dateiname (bereinigt, kollisionsfrei)
    download_href: str


@dataclass
class Unsupported:
    obj_type: str
    title: str
    where: str                   # Pfad im Kurs


@dataclass
class CourseResult:
    entry: CourseEntry
    folder: str
    files: list[PlannedFile] = field(default_factory=list)
    unsupported: list[Unsupported] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)      # Ordner unvollständig
    pages_visited: int = 0


class _Names:
    """Vergibt pro Ordner eindeutige Namen (ohne Rücksicht auf Groß/Klein)."""

    def __init__(self):
        self.used: dict[tuple, set[str]] = {}

    def take(self, dirs: list[str], name: str, ref_id: int, is_file: bool) -> str:
        used = self.used.setdefault(tuple(d.casefold() for d in dirs), set())
        cand = name
        if cand.casefold() in used:
            if is_file and "." in name:
                root, ext = name.rsplit(".", 1)
                cand = sanitize_component(f"{root} ({ref_id}).{ext}")
            else:
                cand = sanitize_component(f"{name} ({ref_id})")
        used.add(cand.casefold())
        return cand


def download_href(item: Item) -> str:
    """Bevorzugt den Link aus der Seite (cmd=sendfile), sonst den goto-Download."""
    if "cmd=sendfile" in item.href or "cmd=getFile" in item.href:
        return item.href
    return f"goto.php?target=file_{item.ref_id}_download"


def crawl_cloud(il, ref_id: int, dirs: list[str], res: CourseResult, names: _Names, progress=None) -> None:
    """Cloud-Ordner (z. B. Sciebo) vollständig auflisten. Nur Lesebefehle."""
    root_where = "/".join([res.folder] + dirs)
    try:
        _, html = il.get_html(f"goto.php?target=xcls_{ref_id}")
        res.pages_visited += 1
        root = parse_cloud_start(html)
    except PageError as e:
        res.errors.append(f"Ordner nicht lesbar: „{root_where}“ ({e})")
        return
    visited = {root.path}
    stack = [(root, dirs)]
    while stack:
        folder, here = stack.pop()
        where = "/".join([res.folder] + here)
        if progress:
            progress(where)
        sep = "&" if "?" in folder.list_url else "?"
        try:
            _, text = il.get_html(folder.list_url + sep + urlencode({"id": folder.id, "path": folder.path}))
            subs, files, locked = parse_cloud_block(text, folder, ref_id, il.base)
        except PageError as e:
            res.errors.append(f"Ordner nicht lesbar: „{where}“ ({e})")
            continue
        res.pages_visited += 1
        res.warnings += [f"In ILIAS gesperrt: „{where}/{t}“" for t in locked]
        for it in files:
            name = names.take(here, file_name(it.title, ""), it.ref_id, True)
            res.files.append(PlannedFile(it, list(here), name, download_href(it)))
        sub = []
        for f in subs:
            # Nur echte Unterordner: so kann keine Schleife nach oben entstehen.
            if f.path in visited or not f.path.startswith(folder.path.rstrip("/") + "/"):
                continue
            visited.add(f.path)
            d = names.take(here, sanitize_component(f.title), f.id, False)
            sub.append((f, here + [d]))
        stack.extend(reversed(sub))


def crawl_course(il, entry: CourseEntry, folder: str, progress=None) -> CourseResult:
    """Durchsucht einen Dashboard-Eintrag vollständig, einschließlich aller Unterordner."""
    res = CourseResult(entry=entry, folder=folder)
    names = _Names()
    visited: set[int] = {entry.ref_id}
    seen_files: set[int] = set()
    page_links: list[tuple[str, int, str]] = []
    # Stapel: (href, Ordnerpfad, Tiefe)
    stack: list[tuple[str, list[str], int]] = [(entry.url, [], 0)]

    def add_file(it: Item, dirs: list[str]) -> None:
        seen_files.add(it.ref_id)
        name = names.take(dirs, file_name(it.title, it.ext), it.ref_id, True)
        res.files.append(PlannedFile(it, list(dirs), name, download_href(it)))

    def add_folder(typ: str, ref_id: int, title: str, dirs: list[str], depth: int) -> tuple:
        visited.add(ref_id)
        d = names.take(dirs, sanitize_component(title), ref_id, False)
        return f"goto.php?target={typ}_{ref_id}", dirs + [d], depth

    while stack:
        href, dirs, depth = stack.pop()
        where = "/".join([folder] + dirs)
        if progress:
            progress(where)
        try:
            _, html = il.get_html(href)
        except PageError as e:
            res.errors.append(f"Ordner nicht lesbar: „{where}“ ({e})")
            html = ""
        res.pages_visited += 1
        page = parse_container(html, il.base)
        if page.unknown_layout:
            res.errors.append(f"Unbekannte Darstellung (z. B. Kacheln), Inhalt nicht gelesen: „{where}“")
        res.warnings += [f"In ILIAS gesperrt: „{where}/{t}“" for t in page.locked]
        page_links.extend(page.page_links)
        sub: list[tuple[str, list[str], int]] = []
        for it in page.items:
            if it.obj_type == "file":
                if it.ref_id not in seen_files:
                    add_file(it, dirs)
            elif it.obj_type in CONTAINER_TYPES:
                if it.ref_id in visited:
                    continue
                if depth + 1 > MAX_DEPTH:
                    res.errors.append(f"Maximale Tiefe erreicht: „{where}/{it.title}“")
                    continue
                sub.append(add_folder(it.obj_type, it.ref_id, it.title, dirs, depth + 1))
            elif it.obj_type == "xcls":
                if it.ref_id not in visited:
                    visited.add(it.ref_id)
                    d = names.take(dirs, sanitize_component(it.title), it.ref_id, False)
                    crawl_cloud(il, it.ref_id, dirs + [d], res, names, progress)
            else:
                res.unsupported.append(Unsupported(it.obj_type, it.title, where))
        stack.extend(reversed(sub))     # Reihenfolge der Seite beibehalten

        if stack:
            continue
        # Baum fertig: was nur im Seitentext verlinkt ist, kommt nach "Verlinkt".
        # Nur Dateien und Ordner; fremde Kurse und Gruppen werden nicht geöffnet.
        links, page_links = page_links, []
        for typ, ref_id, text in links:
            if typ == "file" and ref_id not in seen_files:
                add_file(Item(ref_id=ref_id, obj_type="file", title=text or f"Datei {ref_id}",
                              href=f"goto.php?target=file_{ref_id}"), ["Verlinkt"])
            elif typ == "fold" and ref_id not in visited and depth < MAX_DEPTH:
                stack.append(add_folder(typ, ref_id, text or f"Ordner {ref_id}", ["Verlinkt"], depth + 1))
    return res
