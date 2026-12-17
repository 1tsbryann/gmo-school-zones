"""Synthetic numbered rule changes, document checks and matched highway sections."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_collector import DAY, block

import collect
import common
import normalize
import statutes


def document(limit=20, road=1, condition="during recess"):
    return f"""<html><head><title>Title</title></head><body>
        <p>{statutes.SD_TITLE} Example limits {condition}:</p>
        <p>(1)&nbsp;State Trunk Highway {road} beginning at Maple Street, then north 0.2 mile, {limit} miles per hour;</p>
        <p>(2) U.S. Highway 2 beginning at First, then west 0.1 mile, 15 miles per hour.</p>
        <p>Source: test. General Authority: test. Law Implemented: test.</p>
        </body></html>""".encode("utf-16le")


class Rules(unittest.TestCase):
    def test_publication_requires_direction_and_street_evidence(self):
        sd = common.load(common.ROOT / "config/reviews/sd-arsd.json.gz")
        self.assertGreaterEqual(len(sd), 18)
        for row in sd:
            self.assertTrue(row["edges"])
            self.assertTrue(row["direction_on_speed"])
            self.assertEqual({k for k, *_ in row["speed_evidence"]}, {"sd-rule", "hpms-sd"})
            self.assertEqual(row["activation"], "conditional")
            self.assertNotIn("rule", row)
            self.assertGreater(row["measure"]["inset_m"], 15)
        ne = common.load(common.ROOT / "config/reviews/ne-norfolk.json.gz")
        self.assertGreaterEqual(len(ne), 5)
        for row in ne:
            self.assertEqual(len(row["evidence"]), 2)
            self.assertEqual(row["direction"], "unknown")
            self.assertNotIn("mph", row)

    def test_extent_and_rule_independent(self):
        original = statutes.sd_sections(document())["1"]
        extent = statutes.geography(original)
        speed = collect.fingerprint(original)
        pins = {("1", extent), ("1", speed)}
        for raw in [document(25), document(condition="at arrival")]:
            self.assertEqual(normalize.verdicts(statutes.sd_sections(raw), pins), {speed: "changed"})
        self.assertEqual(
            normalize.verdicts(statutes.sd_sections(document(road=3)), pins),
            {speed: "changed", extent: "changed"},
        )
        self.assertEqual(normalize.verdicts({}, pins), {speed: "removed", extent: "removed"})
        self.assertFalse(normalize.verdicts(statutes.sd_sections(document()), pins))

    def test_malformed_document_and_endpoint(self):
        raw = document().decode("utf-16le")
        spec = dict(adapter="sd-school-rule", endpoint=statutes.SD_URL, minimum=2, maximum=12)
        for wrong in (
            raw[:-18],
            raw.replace("(2)", "(1)"),
            raw.replace("then", "until"),
            raw.replace("Source:", "Missing"),
            raw.replace("70:01", "99:99"),
            "",
        ):
            with self.assertRaises(ValueError):
                statutes.query(spec, lambda *a, **kw: wrong.encode("utf-16le"))
        with self.assertRaises(ValueError):
            statutes.query({**spec, "endpoint": "https://example.invalid"}, lambda *a, **kw: document())
        rows, layout = statutes.query(spec, lambda *a, **kw: document())
        self.assertEqual(layout, statutes.SD_LAYOUT)
        self.assertEqual(len(rows), 2)

    def test_provisions_use_injected_transport(self):
        seen = []

        def local(url, document_limit):
            seen.append((url, document_limit))
            return document()

        spec = dict(adapter="sd-school-rule", endpoint=statutes.SD_URL, minimum=2, maximum=12)
        self.assertEqual(len(collect.query(spec, local)[0]), 2)
        self.assertEqual(seen, [(statutes.SD_URL, common.MIB)])

    def test_unavailable_speed_after_expiry_keeps_recent_extent(self):
        row = dict(block(), direction_on_speed=True)
        feeds = {
            "city": {"success": DAY + 70},
            "signs": {"success": DAY, "error": "connection failure"},
        }
        caution, status = normalize.recheck(row, feeds, {}, DAY + 81, DAY)
        self.assertEqual(status, "speed expired")
        self.assertEqual(caution["direction"], "unknown")
        self.assertNotIn("mph", caution)
        self.assertEqual(caution["until"], DAY + 150)
        feeds["signs"] = {"success": DAY + 82}
        restored, status = normalize.recheck(row, feeds, {}, DAY + 82, DAY)
        self.assertEqual(restored["direction"], "both")
        self.assertEqual(restored["mph"], 15)
