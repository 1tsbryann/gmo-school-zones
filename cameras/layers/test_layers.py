"""Offline replay and adversarial tests for agency camera rosters."""

import datetime as dt
import gzip
import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
LOAD = importlib.util.spec_from_file_location("agency_layers", ROOT / "feed.py")
feed = importlib.util.module_from_spec(LOAD)
LOAD.loader.exec_module(feed)
SOURCES = json.loads((ROOT / "sources.json").read_text())
SAMPLE = dict(
    id="gis-sample",
    reviewThrough="2027-06-28",
    url="https://example.gov/cameras",
    place="Example",
    state="IL",
    start="Active Red Lights",
    end="Other cameras",
    format="pairs",
    minimum=1,
)


def section(*rows):
    return (
        "<p>School speed</p><p>Active Red Lights</p><li>"
        + "</li><li>".join(rows)
        + "</li><p>Other cameras</p><li>ALPR</li>"
    ).encode()


class Layers(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(feed, "TODAY", dt.date(2026, 12, 30))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_sources_and_geography(self):
        ids = {s["id"] for s in SOURCES}
        self.assertEqual(len(ids), len(SOURCES))
        self.assertEqual(ids, {p.stem for p in ROOT.glob("gis-*.json")})
        for spec in SOURCES:
            with self.subTest(agency=spec["id"]):
                data = feed.reviewed(spec)
                (source,) = data["sources"]
                records = data["records"]
                self.assertGreaterEqual(len(records), spec["minimum"])
                self.assertEqual(len(records), len({r["id"] for r in records}))
                self.assertTrue(spec["url"].startswith("https://"))
                graph = json.loads(gzip.decompress((ROOT / (spec["county"] + ".json.gz")).read_bytes()))
                for f in graph["sources"]:
                    self.assertTrue(f["url"].startswith("https://www2.census.gov/geo/tiger/"))
                    self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$")
                confirmed = [r for r in records if r["status"] == "confirmed"]
                pairs = [(r["label"].split(" & "), r["heading"]) for r in confirmed]
                roads, receipt = feed.network(spec, pairs)
                self.assertEqual(receipt, source["geography"])
                for r, (pair, h) in zip(confirmed, pairs):
                    self.assertEqual(len(pair), 2)
                    node = feed.junction(roads, pair)
                    self.assertTrue(node)
                    self.assertEqual(node[:3], (r["node"], r["lon"], r["lat"]))
                    self.assertTrue(h is None or h in range(0, 360, 45))
                    self.assertLessEqual(
                        dt.date.fromisoformat(r["expires"]) - dt.date.fromisoformat(source["date"]),
                        dt.timedelta(days=90),
                    )
                for r in records:
                    if r["status"] != "confirmed":
                        self.assertTrue(set(r).isdisjoint({"lat", "lon", "heading", "node"}))

    def test_manual_reviews_cannot_self_renew(self):
        with (
            patch.object(feed, "TODAY", dt.date(2029, 11, 8)),
            patch.object(feed, "get", side_effect=AssertionError),
        ):
            for spec in SOURCES:
                if "manual" in spec:
                    snapshot = feed.refresh(spec)
                    self.assertEqual(snapshot, feed.reviewed(spec))
                    self.assertEqual(snapshot["sources"][0]["date"], spec["manual"])
                    for r in snapshot["records"]:
                        if r["status"] == "confirmed":
                            self.assertLess(dt.date.fromisoformat(r["expires"]), feed.TODAY)

    def test_bad_source_and_fetcher(self):
        spec = next(s for s in SOURCES if "manual" not in s)
        with self.assertRaises(ValueError):
            feed.reviewed(dict(spec, url="https://example.gov/other"))
        original = feed.reviewed(spec)
        with patch.object(feed, "get", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                feed.refresh(spec)
        self.assertEqual(original, feed.reviewed(spec))

    def test_shared_nodes_or_nothing(self):
        a = (3, -77.1, 38.3, "ONE", "TWO")
        b = (2, -77.10024, 38.3, "ONE", "TWO")
        c = (1, -77.1033, 38.3, "ONE", "TWO")
        key = ("ONE", "TWO")
        self.assertIsNone(feed.junction({}, key))
        self.assertEqual(feed.junction({key: [a, b]}, key), b)
        self.assertIsNone(feed.junction({key: [a, b, c]}, key))

    def test_directions_and_ordinals(self):
        entries = list(
            feed.parse(
                SAMPLE,
                section(
                    "Southwest Main &amp; S 7 th Avenue (northbound and southbound)",
                    "Route 8 / North Rd (2 approaches)",
                ),
            )
        )
        self.assertEqual([d for _, d in entries], [0, 180, None])
        self.assertEqual(feed.norm(entries[0][0][1]), "S 7 AVE")
        self.assertNotIn("N MAIN ST", feed.aliases("S Main Street"))
        self.assertIn("SW MAIN", feed.aliases("Southwest Main Road"))
        self.assertIn("ROUTE 89", feed.aliases("State Highway 89"))

    def test_schema_and_growth(self):
        spec = dict(SAMPLE, startPattern=r"Monitoring \d+ red light intersections", minimum=2)
        body = section("A at B", "B at C", "C at D").replace(
            b"Active Red Lights", b"Monitoring 3 red light intersections"
        )
        self.assertEqual(len(list(feed.parse(spec, body))), 3)
        for invalid in [
            body + body,
            body.replace(b"Other cameras", b"unknown"),
            body.replace(b"red light", b"school speed"),
            section("missing street pair"),
        ]:
            with self.assertRaises(ValueError):
                list(feed.parse(spec, invalid))

    def test_uncertain_evidence_and_duplicate(self):
        with patch.object(feed, "network", return_value=({}, "reference")):
            for row in [
                "test A and B",
                "speed A and B",
                "ALPR A at B",
                "closed A at B",
                "monitoring A at B",
            ]:
                with self.assertRaises(ValueError):
                    feed.generate(SAMPLE, section(row))
            with self.assertRaises(ValueError):
                feed.generate(SAMPLE, section("NB Oak and Pine", "NB OAK and Pine"))
            for row in ["NB Oak and Pine (turn)", "SB Oak and Pine", "Oak and ramp"]:
                result = feed.generate(SAMPLE, section(row))["records"][0]
                self.assertEqual(result["status"], "candidate")
                self.assertNotIn("lat", result)

    def test_status_transition_keeps_identity(self):
        with patch.object(
            feed,
            "network",
            return_value=({("OAK", "PINE"): [(3, -77, 38, "OAK", "PINE")]}, "reference"),
        ):
            old = feed.generate(SAMPLE, section("EB Oak and Pine"))["records"][0]
            self.assertEqual(old["status"], "confirmed")
            for flag in ["retired", "inactive", "removed", "withdrawn", "pending", "planned"]:
                changed = feed.generate(SAMPLE, section("EB Oak and Pine (" + flag + ")"))["records"][0]
                self.assertEqual(changed["status"], flag)
                self.assertEqual(changed["id"], old["id"])
                self.assertNotIn("lat", changed)

    def test_annual_report_age_and_issued_count(self):
        spec = dict(SAMPLE, format="annual")

        def data(year="2025", count="42"):
            return list(
                feed.parse(
                    spec,
                    section(
                        year,
                        "Camera Location",
                        "Direction",
                        "Collisions",
                        "First at Second",
                        "West",
                        "2",
                        count,
                    ),
                )
            )

        self.assertEqual(data()[0][1], 270)
        for y, c in [("2024", "42"), ("2027", "42"), ("2025", "0")]:
            with self.assertRaises(ValueError):
                data(y, c)

    def test_secondary_layer_cannot_promote_unlisted_asset(self):
        spec = dict(SAMPLE, validation="https://example.gov/layer")
        attributes = dict(
            Street="Main Road", IntersectingStreet="Oak", Direction="NB", Retired=None, Active="Y"
        )

        def refs(**kwargs):
            return feed.references(
                spec, feed.encode(dict(features=[dict(attributes=attributes)], **kwargs))
            )

        self.assertTrue(feed.match(refs(), ["Main Rd", "Oak"], 0))
        self.assertFalse(feed.match(refs(), ["Main Rd", "Oak"], 180))
        self.assertFalse(feed.match(refs(), ["Side Rd", "Oak"], 0))
        with self.assertRaises(ValueError):
            refs(exceededTransferLimit=True)
        attributes["Retired"] = "2026-10-01"
        with self.assertRaises(ValueError):
            refs()


if __name__ == "__main__":
    unittest.main()
