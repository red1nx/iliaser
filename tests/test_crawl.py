import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlencode

from iliaser import safety
from iliaser.crawl import crawl_course
from iliaser.parser import CourseEntry, PageError, parse_container
from iliaser.paths import PathEscapeError, file_name, safe_join, sanitize_component, with_suffix_tag

FIX = Path(__file__).parent / "fixtures"
BASE = "https://ilias.example.org/ilias"
TODAY = date(2026, 12, 13)


def page(items_html: str) -> str:
    """Minimale Containerseite im echten Aufbau (für den Durchlauf-Test)."""
    return f'<div id="il_center_col">{items_html}</div>'


def row(ref, typ, title, href=None, props=()):
    href = href or f"{BASE}/go/{typ}/{ref}"
    p = "".join(f'<span class="il_ItemProperty">{x}&nbsp;</span>' for x in props)
    return (f'<div id="item_row_{typ}-{ref}" class="ilCLI ilObjListRow"><div class="il_ContainerListItem">'
            f'<h3 class="il_ContainerItemTitle"><a class="il_ContainerItemTitle" href="{href}">{title}</a></h3>'
            f'<div class="il_ItemProperties">{p}</div></div></div>')


def frow(ref, title):
    return row(ref, "file", title,
               f"{BASE}/ilias.php?baseClass=ilrepositorygui&cmdNode=a&cmdClass=ilObjFileGUI&cmd=sendfile&ref_id={ref}",
               ("pdf", "1 KB", "1. Okt 2026, 10:00"))


class FakeIlias:
    base = BASE

    def __init__(self, pages):
        self.pages = pages
        self.requested = []

    def get_html(self, href):
        self.requested.append(href)
        key = href.replace(BASE + "/", "")
        if key not in self.pages:
            raise PageError("HTTP 403")
        return href, self.pages[key]


class TestParseContainer(unittest.TestCase):
    def setUp(self):
        self.pg = parse_container((FIX / "container_list.html").read_text("utf-8"), BASE, today=TODAY)

    def test_items(self):
        got = [(i.ref_id, i.obj_type) for i in self.pg.items]
        self.assertEqual(got, [(601, "file"), (602, "file"), (603, "fold"), (604, "tst"), (605, "blog")])

    def test_file_meta(self):
        f = self.pg.items[0]
        self.assertEqual((f.title, f.ext, f.size, f.version, f.date), ("Skript", "pdf", "178.28 KB", "3", "2023-03-15T15:39"))
        self.assertIn("cmd=sendfile", f.href)
        self.assertEqual(self.pg.items[1].date, "2026-12-13T09:40")     # "Heute" -> absolut

    def test_page_links_and_sidebar_ignored(self):
        self.assertEqual([(t, r) for t, r, _ in self.pg.page_links], [("file", 601), ("file", 699), ("tst", 650)])
        self.assertFalse(self.pg.unknown_layout)
        self.assertNotIn(1, [i.ref_id for i in self.pg.items])

    def test_never_returns_action_links(self):
        for i in self.pg.items:
            self.assertNotIn("unsubscribe", i.href)


class TestCrawl(unittest.TestCase):
    def test_recursion_loops_names(self):
        pages = {
            "go/crs/1": page(frow(10, "Folie") + frow(11, "folie") + row(20, "fold", "Ordner")
                             + row(21, "fold", "Ordner") + row(30, "tst", "Test")
                             + '<a class="ilc_link_IntLink" href="goto.php?target=file_99">Extra</a>'),
            "goto.php?target=fold_20": page(frow(12, "Tief") + row(1, "crs", "Zurück zum Kurs")
                                            + row(20, "fold", "Ich selbst") + row(22, "fold", "Unter")),
            "goto.php?target=fold_21": page(frow(10, "Folie")),          # gleiche Datei nochmal
            "goto.php?target=fold_22": page(row(20, "fold", "Schleife zurück")),
        }
        il = FakeIlias(pages)
        entry = CourseEntry("Kurs", "crs", 1, f"{BASE}/go/crs/1")
        res = crawl_course(il, entry, "Kurs")
        self.assertEqual(len(il.requested), 4)                           # jede Seite genau einmal
        paths = sorted("/".join(f.rel_dirs + [f.name]) for f in res.files)
        self.assertEqual(paths, ["Folie.pdf", "Ordner/Tief.pdf", "Verlinkt/Extra", "folie (11).pdf"])
        self.assertEqual(sorted(u.obj_type for u in res.unsupported), ["crs", "tst"])
        dirs = {tuple(f.rel_dirs) for f in res.files}
        self.assertIn(("Ordner",), dirs)
        linked = [f for f in res.files if f.rel_dirs == ["Verlinkt"]][0]
        self.assertEqual(linked.download_href, "goto.php?target=file_99_download")

    def test_complete_or_reported(self):
        locked = ('<div id="item_row_fold-50" class="ilCLI ilObjListRow">'
                  '<h3 class="il_ContainerItemTitle">Noch gesperrt</h3></div>')
        pages = {
            "go/crs/1": page(row(20, "fold", "Verboten") + row(21, "fold", "Offen") + locked
                             + '<a class="ilc_link_IntLink" href="goto.php?target=fold_40">Extra</a>'
                             + '<a class="ilc_link_IntLink" href="goto.php?target=crs_41">Anderer Kurs</a>'),
            "goto.php?target=fold_21": page(frow(12, "A")),
            "goto.php?target=fold_40": page(frow(13, "B") + row(42, "fold", "Tiefer")),
            "goto.php?target=fold_42": page(frow(14, "C")),
        }
        il = FakeIlias(pages)
        res = crawl_course(il, CourseEntry("Kurs", "crs", 1, f"{BASE}/go/crs/1"), "Kurs")
        self.assertEqual(sorted("/".join(f.rel_dirs + [f.name]) for f in res.files),
                         ["Offen/A.pdf", "Verlinkt/Extra/B.pdf", "Verlinkt/Extra/Tiefer/C.pdf"])
        self.assertIn("Verboten", res.errors[0])
        self.assertIn("Noch gesperrt", res.warnings[0])
        self.assertNotIn("goto.php?target=crs_41", il.requested)


def cloud_row(kind, cid, title, href, info=""):
    return (f"<div id=xcld_{kind}_{cid} class=\"ilCLI ilObjListRow\"><div class=\"il_ContainerListItem\">"
            f"<h3 class=\"il_ContainerItemTitle\"><a href=\"{href}\" . title=\"{title}\" class=\"il_ContainerItemTitle\">{title}</a></h3>"
            f"<div class=\"ilListItemSection il_Description\">{info}</div></div></div>")


def cloud_folder(cid, title, path):
    return cloud_row("folder", cid, title, f"#/open_folder?id_parent=0&current_id={cid}&current_path={quote(path)}")


def cloud_file(cid, title):
    return cloud_row("file", cid, title, "ilias.php?baseClass=ilobjplugindispatchgui&cmdNode=a:b&"
                     f"cmdClass=ilObjCloudStorageGUI&cmd=getFile&ref_id=70&id={cid}",
                     "3.74 MB&nbsp;&nbsp;&nbsp;4. Aug 2026, 12:33")


def cloud_answer(*rows, success=True, message=None):
    return json.dumps({"success": success, "message": message, "content": "".join(rows)})


class TestCloud(unittest.TestCase):
    LIST = "ilias.php?baseClass=ilobjplugindispatchgui&cmdClass=ilObjCloudStorageGUI&cmd=asyncGetBlock&ref_id=70&cmdMode=asynch"

    def key(self, cid, path):
        return self.LIST + "&" + urlencode({"id": cid, "path": path})

    def test_recursive(self):
        other = self.LIST.replace("asyncGetBlock", "asyncDeleteItem")
        start = (f'<script>il.CloudFileList = new ilCloudFileList("{self.LIST}","{other}","{other}","{other}",'
                 '0,"\\/Modul\\/public",0,"abc","Max");</script>')
        il = FakeIlias({
            "go/crs/1": page(row(70, "xcls", "Material")),
            "goto.php?target=xcls_70": start,
            self.key(0, "/Modul/public"): cloud_answer(
                cloud_file(5, "a.pdf"), cloud_folder(6, "Übungen", "/Modul/public/Übungen"),
                cloud_folder(7, "Kaputt", "/Modul/public/Kaputt"), cloud_folder(8, "Hoch", "/Modul")),
            self.key(6, "/Modul/public/Übungen"): cloud_answer(
                cloud_file(9, "b.pdf"), cloud_folder(6, "Schleife", "/Modul/public/Übungen")),
            self.key(7, "/Modul/public/Kaputt"): cloud_answer(success=False, message="<b>Keine Verbindung</b>"),
        })
        res = crawl_course(il, CourseEntry("Kurs", "crs", 1, f"{BASE}/go/crs/1"), "Kurs")
        self.assertEqual(["/".join(f.rel_dirs + [f.name]) for f in res.files],
                         ["Material/a.pdf", "Material/Übungen/b.pdf"])
        self.assertEqual((res.files[0].item.size, res.files[0].item.date), ("3.74 MB", "2026-08-04T12:33"))
        self.assertEqual(res.files[1].item.state_key, "cloud:70:/Modul/public/Übungen/b.pdf")
        self.assertEqual(len(res.errors), 1)
        self.assertIn("Keine Verbindung", res.errors[0])
        for href in il.requested + [f.download_href for f in res.files]:
            url = href if href.startswith("http") else f"{BASE}/{href}"
            safety.check_url(url, BASE)

    def test_write_commands_stay_blocked(self):
        for cmd in ("asyncDeleteItem", "asyncUploadFile", "asyncCreateFolder", "deleteItem"):
            with self.assertRaises(safety.UnsafeRequest):
                safety.check_url(f"{BASE}/ilias.php?cmdClass=ilObjCloudStorageGUI&cmd={cmd}", BASE)
        with self.assertRaises(safety.UnsafeRequest):       # nur für dieses Plugin freigegeben
            safety.check_url(f"{BASE}/ilias.php?cmdClass=ilObjCourseGUI&cmd=getFile", BASE)


class TestPaths(unittest.TestCase):
    def test_sanitize(self):
        self.assertEqual(sanitize_component("Unterordner: A/B"), "Unterordner_ A_B")
        self.assertEqual(sanitize_component("../.."), "_")      # keine Navigation möglich
        self.assertEqual(sanitize_component(".versteckt"), "versteckt")
        self.assertEqual(sanitize_component(".."), "_")
        self.assertEqual(sanitize_component("  name. "), "name")
        self.assertEqual(sanitize_component("CON"), "_CON")
        self.assertEqual(sanitize_component("nul.txt"), "_nul.txt")
        self.assertEqual(sanitize_component("a\tb\nc\x00d"), "a b c_d")
        long = sanitize_component("ä" * 300 + ".pdf")
        self.assertTrue(long.endswith(".pdf") and len(long.encode()) <= 200)

    def test_file_name(self):
        self.assertEqual(file_name("Skript", "pdf"), "Skript.pdf")
        self.assertEqual(file_name("skript.PDF", "pdf"), "skript.PDF")
        self.assertEqual(file_name("", "pdf"), "datei.pdf")
        self.assertEqual(with_suffix_tag("Skript.pdf", "2026-10-07"), "Skript (2026-10-07).pdf")

    def test_safe_join(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            base = Path(d)
            p = safe_join(base, "SoSe 2026", "Kurs", "..", "x.pdf")
            self.assertTrue(str(p).startswith(str(base.resolve())))
            self.assertEqual(p.parent.name, "_")
            os.symlink("/", base / "evil")
            with self.assertRaises(PathEscapeError):
                safe_join(base, "evil", "etc")
