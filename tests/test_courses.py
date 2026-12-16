import unittest
from datetime import date
from pathlib import Path

from iliaser.config import Config
from iliaser.courses import by_group
from iliaser.dates import normalize_datetime
from iliaser.parser import object_ref, parse_dashboard, parse_membership_overview

FIX = Path(__file__).parent / "fixtures"
BASE = "https://ilias.example.org/ilias"


class TestObjectRef(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(object_ref(BASE + "/go/crs/123"), ("crs", 123))
        self.assertEqual(object_ref(BASE + "/goto.php/grp/45"), ("grp", 45))          # ILIAS 10
        self.assertEqual(object_ref(BASE + "/goto.php?target=fold_77&client_id=x"), ("fold", 77))
        self.assertEqual(object_ref(BASE + "/goto.php?target=file_88_download"), ("file", 88))
        self.assertIsNone(object_ref(BASE + "/ilias.php?baseClass=ilrepositorygui&cmd=leave&ref_id=1"))


class TestMembershipOverview(unittest.TestCase):
    def setUp(self):
        self.entries = parse_membership_overview((FIX / "membership_overview.html").read_text("utf-8"), BASE)

    def test_entries(self):
        self.assertEqual([(e.obj_type, e.ref_id) for e in self.entries],
                         [("crs", 1001), ("crs", 1002), ("crs", 1003), ("grp", 2001)])  # Duplikat entfernt
        e = self.entries[0]
        self.assertEqual(e.title, "Beispielkurs Eins")
        self.assertEqual(e.group, "Kategorie Alpha")
        self.assertEqual(e.description, "Eine erfundene Beschreibung")
        self.assertEqual(e.properties, {"Veranstaltungszeitraum": "20. Apr 2026 - 24. Jul 2026"})
        self.assertEqual(self.entries[2].title, "Dauerkurs & Co")
        self.assertEqual(self.entries[3].group, "Gruppen")

    def test_no_action_links(self):
        for e in self.entries:
            self.assertNotIn("cmd=", e.url)


class TestDashboard(unittest.TestCase):
    def test_only_favourites_with_groups(self):
        got = parse_dashboard((FIX / "dashboard.html").read_text("utf-8"), BASE)
        self.assertEqual({g: [(e.obj_type, e.ref_id) for e in es] for g, es in by_group(got).items()},
                         {"Kategorie Alpha": [("crs", 1001), ("fold", 3001)], "Gruppen": [("grp", 2001)]})
        self.assertTrue(all("cmd=" not in e.url for e in got))


class TestDates(unittest.TestCase):
    def test_normalize(self):
        today = date(2026, 12, 16)
        for text, want in {"7. Okt 2026, 09:40": "2026-10-07T09:40", "1. Mär 2027, 00:00": "2027-03-01T00:00",
                           "Oct 5, 2026": "2026-10-05", "01.10.2026 8:05": "2026-10-01T08:05",
                           "Heute, 09:40": "2026-12-16T09:40", "Gestern, 23:59": "2026-12-15T23:59",
                           "Anzahl Seiten: 25": None, "31. Feb 2026": None}.items():
            self.assertEqual(normalize_datetime(text, today), want, text)


class TestConfig(unittest.TestCase):
    def test_file_types(self):
        import os, tempfile
        from iliaser.config import ConfigError, load_config
        def cfg(line):
            with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
                p = Path(d) / "c.toml"
                p.write_text("[allgemein]\n" + line, "utf-8")
                return load_config(p)
        cases = {"": "pdf", 'dateitypen = ["PDF", ".zip"]': "pdf zip", 'dateitypen = ["alle"]': "pdf zip docx",
                 'dateitypen = ["pdf", "video"]': "pdf mp4 mkv", 'dateitypen = ["mp4"]': "mp4",
                 'dateitypen = ["alle", "video"]': "pdf zip docx mp4 mkv", "dateitypen = []": ""}
        for line, want in cases.items():
            c = cfg(line)
            self.assertEqual([e for e in ("pdf", "zip", "docx", "mp4", "mkv") if c.allows_type(e)], want.split(), line)
        with self.assertRaises(ConfigError):
            cfg('dateitypen = "pdf"')

    def test_exclude(self):
        c = Config(exclude=[1001, "Beispielgruppe", "1003"])
        self.assertTrue(c.is_excluded(1001, "x"))
        self.assertTrue(c.is_excluded(2001, "Beispielgruppe"))
        self.assertTrue(c.is_excluded(1003, "y"))
        self.assertFalse(c.is_excluded(1002, "z"))

    def test_template_parses_and_never_overwrites(self):
        import os, tempfile
        from iliaser.config import ensure_config, load_config
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as d:
            p = Path(d) / "config.toml"
            self.assertTrue(ensure_config(p))
            c = load_config(p)
            self.assertEqual((c.target, c.delay_s, c.exclude), ("downloads", 1.0, []))
            p.write_text('[allgemein]\nausschliessen = [5]\n', "utf-8")
            self.assertFalse(ensure_config(p))
            self.assertEqual(p.read_text("utf-8"), '[allgemein]\nausschliessen = [5]\n')
