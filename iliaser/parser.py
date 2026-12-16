"""Parser für ILIAS-Seiten (reine Funktionen, getestet mit anonymisierten Beispielen)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

from . import htmldom

class PageError(Exception):
    """Eine einzelne Seite ist nicht lesbar; der Lauf geht weiter."""


# --- Objekt-Links ----------------------------------------------------------
# ILIAS 8/9:  .../go/crs/123      .../goto.php?target=crs_123
# ILIAS 10:   .../goto.php/crs/123
_GO_PATH = re.compile(r"/(?:go|goto\.php)/([a-z]+)/(\d+)(?:/|$)")
_GO_TARGET = re.compile(r"^([a-z]+)_(\d+)(?:_|$)")


def object_ref(href: str) -> tuple[str, int] | None:
    """Liefert (Typ, ref_id) für einen Objekt-Link, sonst None."""
    parts = urlsplit(href.replace("&amp;", "&"))
    m = _GO_PATH.search(parts.path)
    if m:
        return m.group(1), int(m.group(2))
    q = parse_qs(parts.query)
    if parts.path.endswith("goto.php") and "target" in q:
        m = _GO_TARGET.match(q["target"][0])
        if m:
            return m.group(1), int(m.group(2))
    return None


@dataclass
class CourseEntry:
    title: str
    obj_type: str          # crs, grp, fold …
    ref_id: int
    url: str
    group: str = ""        # Überschrift der Gruppe in der Übersicht
    description: str = ""
    properties: dict[str, str] = field(default_factory=dict)


def _properties(item: htmldom.Node) -> dict[str, str]:
    props: dict[str, str] = {}
    names = item.find_all("span", "il-item-property-name")
    for name in names:
        # Wert ist das nächste Geschwister-Element mit il-item-property-value
        parent = name.parent
        siblings = [c for c in parent.children if isinstance(c, htmldom.Node)]
        idx = siblings.index(name)
        for sib in siblings[idx + 1:]:
            if sib.has_class("il-item-property-value"):
                key = name.text().rstrip(":").strip()
                val = sib.text()
                if key and val:
                    props[key] = val
                break
    return props


def parse_membership_overview(html: str, base_url: str) -> list[CourseEntry]:
    """'Meine Kurse und Gruppen' (baseClass=ilmembershipoverviewgui)."""
    return [e for e in _entries(htmldom.parse(html), base_url) if e.obj_type in ("crs", "grp")]


# Dashboard-Blöcke mit Kursen, sprachunabhängig an ihren Aktionen erkannt.
# Kalender, Neuigkeiten, Mail und To-Do haben andere Klassen und bleiben außen vor.
_DASHBOARD_BLOCKS = re.compile(r"cmdClass=(?:ilSelectedItemsBlockGUI|ilMembershipBlockGUI)\b", re.I)


def parse_dashboard(html: str, base_url: str) -> list[CourseEntry]:
    """Einträge des Dashboards samt Kategorie-Überschrift, in Anzeigereihenfolge."""
    out: dict[int, CourseEntry] = {}
    for panel in htmldom.parse(html).find_all("div", "panel"):
        if any(_DASHBOARD_BLOCKS.search(n.get(k, "")) for n in panel.iter() for k in ("data-action", "href")):
            for e in _entries(panel, base_url):
                out.setdefault(e.ref_id, e)
    return list(out.values())


def _entries(root: htmldom.Node, base_url: str) -> list[CourseEntry]:
    """Objektlisten lesen. Nur der Titel-Link zählt; Aktionsmenüs
    (Verlassen, Entfernen …) werden bewusst ignoriert."""
    out: list[CourseEntry] = []
    seen: set[int] = set()
    for item in root.find_all(cls="il-std-item"):
        title_el = item.find(cls="il-item-title")
        if title_el is None:
            continue
        a = title_el.find("a")
        if a is None or not a.get("href"):
            continue
        ref = object_ref(a.get("href"))
        if ref is None or ref[1] in seen:
            continue
        seen.add(ref[1])
        group = ""
        for anc in item.ancestors():
            if anc.has_class("il-item-group"):
                h = anc.find(pred=lambda n: n.tag in ("h2", "h3", "h4") and not n.has_class("il-item-title"))
                group = h.text() if h else ""
                break
        desc_el = item.find(cls="il-item-description")
        out.append(CourseEntry(
            title=a.text(),
            obj_type=ref[0],
            ref_id=ref[1],
            url=urljoin(base_url + "/", a.get("href")),
            group=group,
            description=desc_el.text() if desc_el else "",
            properties=_properties(item),
        ))
    return out


# --- Container (Kurs, Gruppe, Ordner, Sitzung) -------------------------------
CMDCLASS_TYPES = {
    "ilobjfilegui": "file", "ilobjfoldergui": "fold", "ilobjcoursegui": "crs",
    "ilobjgroupgui": "grp", "ilobjsessiongui": "sess", "ilobjitemgroupgui": "itgr",
}
_ROW_ID = re.compile(r"^item_row_([a-z]*)-(\d+)$")
_LIST_ID = re.compile(r"^lg_div_(\d+)_pref_\d+$")
_ICON = re.compile(r"icon_([a-z]+)\.svg")
_SIZE = re.compile(r"^[\d.,]+\s*(?:Bytes?|B|KB|kB|KiB|MB|MiB|GB|GiB)$", re.I)
_VERSION = re.compile(r"^Version:?\s*(\d+)$", re.I)
_EXT = re.compile(r"^[A-Za-z0-9]{1,10}$")


@dataclass
class Item:
    ref_id: int
    obj_type: str
    title: str
    href: str
    description: str = ""
    properties: list[str] = field(default_factory=list)
    # nur bei Dateien
    ext: str = ""
    size: str = ""
    date: str = ""         # normalisiert, z. B. 2026-10-07T09:40
    version: str = ""
    key: str = ""          # Schlüssel in state.json, falls nicht die ref_id

    @property
    def state_key(self) -> str:
        return self.key or str(self.ref_id)

    def fingerprint(self) -> str:
        return f"{self.size}|{self.date}|{self.version}"


@dataclass
class ContainerPage:
    items: list[Item]
    page_links: list[tuple[str, int, str]]   # (Typ, ref_id, Linktext) aus Seiteninhalt
    unknown_layout: bool = False
    locked: list[str] = field(default_factory=list)   # Einträge ohne Link (gesperrt)


def _type_from_href(href: str) -> str | None:
    ref = object_ref(href)
    if ref:
        return ref[0]
    q = parse_qs(urlsplit(href.replace("&amp;", "&")).query)
    cls = (q.get("cmdClass") or [""])[0].lower()
    return CMDCLASS_TYPES.get(cls)


def _apply_file_props(item: Item, today) -> None:
    from .dates import normalize_datetime

    for i, p in enumerate(item.properties):
        if not item.size and _SIZE.match(p):
            item.size = p
        elif not item.version and _VERSION.match(p):
            item.version = _VERSION.match(p).group(1)
        elif i == 0 and _EXT.match(p) and not p.isdigit():
            item.ext = p.lower()
        elif not item.date:
            d = normalize_datetime(p, today)
            if d:
                item.date = d


def parse_container(html: str, base_url: str, today=None) -> ContainerPage:
    """Liest die Objektliste einer Kurs-/Gruppen-/Ordnerseite (klassische Listenansicht)."""
    from datetime import date as _date

    today = today or _date.today()
    root = htmldom.parse(html)
    center = root.find(pred=lambda n: n.get("id") == "il_center_col") or root

    items: list[Item] = []
    locked: list[str] = []
    seen: set[int] = set()
    for row in center.find_all("div", "ilObjListRow"):
        m = _ROW_ID.match(row.get("id", ""))
        row_type, ref_id = (m.group(1), int(m.group(2))) if m else ("", None)
        if ref_id is None:
            outer = row.find(cls="ilContainerListItemOuter")
            lm = _LIST_ID.match(outer.get("data-list-item-id", "")) if outer else None
            if not lm:
                continue
            ref_id = int(lm.group(1))
        a = row.find("a", "il_ContainerItemTitle")
        if ref_id in seen:
            continue
        if a is None or not a.get("href"):
            seen.add(ref_id)
            title = row.find(cls="il_ContainerItemTitle")
            locked.append(title.text() if title else f"ref_id {ref_id}")
            continue
        seen.add(ref_id)
        href = urljoin(base_url + "/", a.get("href", ""))
        obj_type = row_type if row_type and not row_type.startswith("_") else None
        obj_type = obj_type or _type_from_href(href)
        if not obj_type:
            icon = row.find("img", "ilListItemIcon")
            im = _ICON.search(icon.get("src", "")) if icon else None
            obj_type = im.group(1) if im else "unknown"
        desc = row.find(cls="il_Description")
        props = [" ".join(p.text().replace("\xa0", " ").split())
                 for p in row.find_all("span", "il_ItemProperty")]
        item = Item(ref_id=ref_id, obj_type=obj_type, title=a.text(), href=href,
                    description=desc.text() if desc else "", properties=[p for p in props if p])
        if obj_type == "file":
            _apply_file_props(item, today)
        items.append(item)

    links: list[tuple[str, int, str]] = []
    for a in center.find_all("a", "ilc_link_IntLink"):
        ref = object_ref(urljoin(base_url + "/", a.get("href", "")))
        if ref:
            links.append((ref[0], ref[1], a.text()))

    unknown = not items and bool(center.find(cls="il-card") or center.find(cls="il-std-item"))
    return ContainerPage(items=items, page_links=links, unknown_layout=unknown, locked=locked)


# --- Cloud-Ordner (Plugin "CloudStorage", Typ xcls, z. B. Sciebo) ---------------
_JS_STR = r'"(?:[^"\\]|\\.)*"'
_CLOUD_INIT = re.compile(
    rf"new ilCloudFileList\(\s*({_JS_STR})\s*,\s*{_JS_STR}\s*,\s*{_JS_STR}\s*,\s*{_JS_STR}\s*,"
    rf"\s*(\d+)\s*,\s*({_JS_STR})")
_CLOUD_ID = re.compile(r"^xcld_(folder|file)_(\d+)$")


@dataclass
class CloudFolder:
    list_url: str            # Lesebefehl asyncGetBlock
    id: int
    path: str
    title: str = ""


def parse_cloud_start(html: str) -> CloudFolder:
    """Liest aus der Startseite, wie der Wurzelordner abgefragt wird."""
    m = _CLOUD_INIT.search(html)
    if not m:
        raise PageError("Cloud-Ordner hat einen unbekannten Aufbau")
    return CloudFolder(json.loads(m.group(1)).replace("&amp;", "&"), int(m.group(2)), json.loads(m.group(3)))


def parse_cloud_block(text: str, folder: CloudFolder, ref_id: int, base_url: str,
                      today=None) -> tuple[list[CloudFolder], list[Item], list[str]]:
    """Antwort von asyncGetBlock -> (Unterordner, Dateien, gesperrte Einträge)."""
    from datetime import date as _date

    from .dates import normalize_datetime

    try:
        data = json.loads(text)
    except ValueError:
        raise PageError("unerwartete Antwort des Cloud-Ordners") from None
    if not data.get("success"):
        msg = htmldom.parse(str(data.get("message") or "")).text()
        raise PageError(msg[:200] or "Cloud-Ordner nicht lesbar")
    folders, files, locked = [], [], []
    for row in htmldom.parse(data.get("content") or "").find_all("div", "ilObjListRow"):
        m = _CLOUD_ID.match(row.get("id", ""))
        if not m:
            continue
        kind, cid = m.group(1), int(m.group(2))
        a = row.find("a", "il_ContainerItemTitle")
        href = a.get("href", "") if a else ""
        if kind == "folder" and "current_path=" in href:
            path = unquote(href.split("current_path=", 1)[1])
            folders.append(CloudFolder(folder.list_url, cid, path, a.text()))
        elif kind == "file" and "cmd=getFile" in href:
            item = Item(cid, "file", a.text(), urljoin(base_url + "/", href),
                        # Die IDs vergibt das Plugin selbst; der Pfad ist dauerhaft.
                        key=f"cloud:{ref_id}:{folder.path.rstrip('/')}/{a.text()}")
            desc = row.find(cls="il_Description")
            info = " ".join(desc.text().replace("\xa0", " ").split()) if desc else ""
            sm = re.match(r"([\d.,]+\s*(?:Bytes?|[KMG]?i?B))\s+(.*)", info, re.I)
            if sm:
                item.size = sm.group(1)
                item.date = normalize_datetime(sm.group(2), today or _date.today()) or ""
            files.append(item)
        else:
            title = row.find(cls="il_ContainerItemTitle")
            locked.append(title.text() if title else str(cid))
    return folders, files, locked
