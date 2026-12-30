import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import common
import community
import programs
import screen

SCHEDULE = "15 mph @ (Mo-Tu,Th-Fr 07:15-08:45, 13:45-15:30; We 07:15-08:45, 14:30-15:30; PH,SH off)"


class Cautions(unittest.TestCase):
    def test_nonuniform_school_days(self):
        self.assertEqual(screen.signal(SCHEDULE), "school-holidays")
        self.assertEqual(screen.signal("20 mph @ (07:05-08:50, 15:10-16:25)"), "split")
        self.assertEqual(screen.signal("15 mph @ signal_flashing"), "flashing")
        for s in [
            "15 mph @ (Sa-Su 06:00-08:30,13:00-16:10)",
            "30 mph @ flashing",
            "20 mph @ (06:30-09:00)",
            "15 mph @ wet",
            "15 mph @ (07:00-19:00,14:00-16:00)",
            "15 @ (Mo-Fr 07:10-08:00,14:00-16:00)",
        ]:
            self.assertIsNone(screen.signal(s))

    def test_separate_holiday_clauses_are_caution_evidence_only(self):
        prefix = "20 mph @ (Mo-Fr 07:15-08:30, 14:30-15:45; "
        for clause in ("PH,SH off", "SH, PH off", "PH off; SH off", "SH off;PH off",
                       "PH off, SH off", "SH off,PH off", "SH off"):
            with self.subTest(clause=clause):
                tag = prefix + clause + ")"
                self.assertEqual(screen.signal(tag), "school-holidays")
                tags = dict(name="A Road", highway="secondary")
                tags["maxspeed:backward:conditional"] = tag
                self.assertIsNone(community.classify(tags))
                result = community.classify(tags, screen_timed=True)
                self.assertEqual(result[1:3], ("reverse", "conditional"))
                self.assertEqual(result[4], "school-holidays")
                self.assertIsNone(community.classify({**tags, "bridge": "yes"}, screen_timed=True))
        for clause in ("PH off", "PH off; SH on", "PH off SH off", "SH off; SH off", "SH 10:00-11:00 off",
                       "PH 10:00-11:00 off; SH off", "SH off; PH off; wet", "PH off; SH off; Su"):
            with self.subTest(clause=clause):
                self.assertIsNone(screen.signal(prefix + clause + ")"))

    def test_school_holiday_exception_still_needs_campus_and_road_support(self):
        tags = {
            "name": "A Street",
            "highway": "secondary",
            "maxspeed:conditional": "15 mph @ (Mo-Fr 07:30-08:20,14:30-15:20; PH off; SH off)",
        }
        way = community.classify(tags, screen_timed=True)
        self.assertIsNotNone(way)
        areas = type("Area", (), {"names": {"12001": "Example"}, "locate": lambda _, line: "12001"})()
        held = []
        args = ({123: ([1, 2], way, 1)}, {1: [270000000, -800000000], 2: [270004000, -800000000]},
                areas, 20801, 20800, "FL")
        with patch("screen.near", return_value={}):
            self.assertEqual(community.assemble(*args, held)[0], [])
            self.assertEqual(held, [["12001", 123, "school-holidays"]])
        with patch("screen.near", return_value={"site": (75, ("1", "A", "ST"), "12001")}):
            rows, _ = community.assemble(*args)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["class"], "community")
        self.assertEqual(row["evidence"]["support"]["site"], "site")
        self.assertTrue(row["evidence"]["support"]["streetMatch"])
        self.assertFalse({"mph", "verified", "rule", "times", "ordinary"} & row.keys())

    def test_evidence_and_direction(self):
        base = {"name": "A Rd", "highway": "primary", "maxspeed:forward:conditional": SCHEDULE}
        self.assertIsNone(community.classify(base))
        self.assertEqual(community.classify(base, screen_timed=True)[1], "forward")
        for bad in (
            {"oneway": "-1"},
            {"bridge": "yes"},
            {"access": "private"},
            {"school_zone": "no"},
            {"tunnel": "yes"},
            {"maxspeed:conditional": "20 mph @ wet"},
            {"layer": "1"},
        ):
            self.assertIsNone(community.classify({**base, **bad}, screen_timed=True))

    def test_no_radius_only_or_flashing_cross_street(self):
        with patch("screen.near", return_value={"test": (120, ("123", "A", "RD"), "11111")}):
            line = [[270000000, -800000000], [270004000, -800000000]]
            self.assertFalse(screen.corroborate(line, "B Street", "flashing"))
            self.assertFalse(screen.corroborate(line, "A Road", "unknown"))
            self.assertTrue(screen.corroborate(line, "A Road", "flashing"))

    def test_initial_edition(self):
        items = common.load(common.ROOT / "config/timed.json.gz")["added"]
        self.assertGreater(len(items), 500)
        sites = common.load(common.ROOT / "config/campuses.json.gz")
        known = {i[0] for group in sites.values() for i in group}
        self.assertTrue(all(len(i[-1]) == 5 for group in sites.values() for i in group))
        for r in items:
            self.assertEqual(r["class"], "community")
            self.assertFalse({"mph", "verified", "rule", "times"} & r.keys())
            for p in [r["evidence"], *r["evidence"].get("parts", [])]:
                self.assertIn(p["support"]["site"], known)
                self.assertIn(p["support"]["signal"], [screen.signal(t) for t in p["tags"].values()])

    def test_program_monitor_preserves_last_success(self):
        old = {
            k: dict(sites=["example"], checked=10, success=10, url=url)
            for k, (_, url) in common.load(common.ROOT / "config/programs.json").items()
        }
        report = programs.monitor(old, 18, lambda *a, **kw: b"maintenance")
        self.assertTrue(
            all(
                v["sites"] == ["example"] and v["success"] == 10 and v["error"] for v in report.values()
            )
        )

    def test_geometric_continuity(self):
        def row(line):
            return dict(
                road="A Road",
                fips="12345",
                activation="conditional",
                direction="forward",
                line=line,
                evidence=dict(support=True, tags={"t": SCHEDULE}, roadClass="primary"),
            )

        a, b, c, d = (
            [270000000, -800000000],
            [270001000, -800000000],
            [270002000, -800000000],
            [270001000, -800001000],
        )
        self.assertEqual(len(screen.consolidate([row([a, b]), row([b, c])])), 1)
        for other in (
            [row([b, d])],
            [row([c, b])],
            [row([b, c]), row([b, d])],
            [dict(row([b, c]), road="B Road")],
        ):
            self.assertEqual(len(screen.consolidate([row([a, b]), *other])), len(other) + 1)


class Approaches(unittest.TestCase):
    def test_alias_normalization_retains_side(self):
        self.assertEqual(programs.street("Southeast 21st Avenue"), programs.street("SE 21 AV"))
        self.assertNotEqual(programs.street("SW 21 AV"), programs.street("NW 21 AV"))

    def test_approach_requires_trace_and_current_source(self):
        import collections

        import frontage

        today = common.day("2026-12-18")
        d = {
            "programs": {},
            "revision_day": today,
            "frontage": {st: frontage.initial(st, today * 1000 + 1) for st in ["FL"]},
        }
        additions = programs.reconcile(d, [])
        self.assertTrue(additions)
        for r in additions:
            self.assertTrue(r["evidence"]["grounds"] and r["evidence"]["sites"])
            self.assertFalse({"rule", "verified", "times", "mph"} & r.keys())
            self.assertEqual("unknown", r["activation"])
        self.assertTrue(all(n == 1 for n in collections.Counter(r["id"] for r in additions).values()))
        d["programs"] = {
            k: dict(success=today, sites=[]) for k in common.load(common.ROOT / "config/programs.json")
        }
        self.assertFalse(programs.reconcile(d, []))
        d.update(programs={}, revision_day=today + 121)
        self.assertFalse(programs.reconcile(d, []))
