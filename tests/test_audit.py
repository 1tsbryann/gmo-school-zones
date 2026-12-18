import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import access
import ledger
import scout
from common import ROOT, load, metres


class Audit(unittest.TestCase):
    def test_coverage_and_identity(self):
        names = load(ROOT / "config/roster.json.gz")
        observed = {k for k, _ in names.values() if k.startswith("12")}
        self.assertEqual(67, len(observed))
        self.assertTrue(observed <= load(ROOT / "config/scouts.json").keys())
        self.assertTrue(
            all(
                k in names for rows in load(ROOT / "config/campuses.json.gz").values() for k, *_ in rows
            )
        )

    def test_local_only(self):
        base = {"name": "Main Street", "highway": "residential"}
        self.assertTrue(access.local(base))
        for k, v in [
            ("access", "private"),
            ("bridge", "yes"),
            ("highway", "trunk"),
            ("oneway", "yes"),
            ("tunnel", "yes"),
            ("lanes", "4"),
            ("maxspeed", "45 mph"),
            ("junction", "roundabout"),
            ("layer", "1"),
            ("motor_vehicle", "no"),
            ("highway", "motorway_link"),
        ]:
            self.assertFalse(access.local({**base, k: v}))
        self.assertEqual(access.street("12 East 1st Ave"), ("E", "1ST", "AVE"))
        self.assertNotEqual(access.street("12 East 1st Ave"), access.street("12 West 1st Ave"))

    def test_disk(self):
        a, b = 270000000, -820000000
        pts = [[a, b - 15000], [a, b], [a, b + 15000]]
        d, clip = access.clip(pts, a + 5000, b)
        self.assertTrue(55 < d < 56 and 160 < metres(clip) < 170)
        self.assertIsNone(access.clip(pts, a + 8000, b))
        self.assertIsNone(access.clip(pts + pts[-2::-1], a, b))
        self.assertIsNone(access.clip(pts[:1], a, b))

    def test_triage(self):
        self.assertEqual("unresolved", ledger.classify([]))
        self.assertEqual("conflict", ledger.classify([("speed",), ("conflict",)]))
        self.assertEqual("designation", ledger.classify([("frontage",), ("designation",)]))
        self.assertEqual(
            [9, 0, 0], ledger.test_path([[270000000, -820000000], [270001040, -820000000]])
        )

    def test_outage(self):
        with (
            patch.object(scout, "fetch", side_effect=TimeoutError()),
            patch.object(scout.time, "sleep"),
        ):
            old = {"12345": dict(date=12, items=["a" * 32])}
            new = scout.run(old, [("12345", "county")])
            self.assertEqual(old["12345"]["items"], new["12345"]["items"])
            self.assertIn("failed", new["12345"])

    def test_shared_address_keeps_one_caution_only_for_identical_lines(self):
        a = ("N1", 55, [1, "line A"])
        b = ("P2", 55, [1, "line A"])
        c = ("N3", 32, [1, "line B"])
        self.assertEqual([(["N1", "P2"], 55, a[2])], list(access.coalesce({1: [a, b]})))
        self.assertFalse(list(access.coalesce({1: [a, c]})))

    def test_address_provenance_and_scope(self):
        import frontage
        import screen

        points = load(ROOT / "config/campuses.json.gz")
        for f in (ROOT / "config/frontage/addresses").glob("*.json.gz"):
            st = f.name[:2]
            ids = {k: (y, x, street, county) for k, y, x, street, county in points[st]}
            rows = {frontage.label(r): r for r in frontage.seed(st)[1]["rows"]}
            for key, (schools, dist) in load(f).items():
                way, version, name, county, flow, refs, line = rows[key]
                self.assertEqual(refs, {"w" + str(way): version})
                self.assertTrue(0 <= dist <= 80 and flow == "both" and schools)
                self.assertTrue(55 <= metres(line) <= 205)
                for k in schools:
                    y, x, address, c = ids[k]
                    self.assertEqual(c, county)
                    self.assertEqual(access.street(address), screen.address(name))
                    self.assertLessEqual(screen.near(line, 81)[k][0], 80.1)
