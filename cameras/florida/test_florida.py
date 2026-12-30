"""Run with python3.12 -m unittest discover -s cameras/florida -v."""

import copy
import csv
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import redline
from florida import feed


class Florida(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = feed.build()
        cls.today = redline.day("2026-12-30")

    def test_count_units_and_jurisdictions(self):
        active, sites, _ = redline.reconcile(self.data, self.today)
        with (feed.ROOT / "jurisdictions.csv").open() as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(478, len({(r["type"], r["geoid"]) for r in rows}))
        self.assertEqual(
            34, sum(r["countyReferencePoint"] == "Miami-Dade" and r["type"] == "city" for r in rows)
        )
        self.assertEqual(67, sum(r["type"] == "county" for r in rows))
        self.assertEqual(40, sum(r["fy2025"] == "reported" for r in rows))
        self.assertEqual(2, sum(r["fy2025"] == "ended" for r in rows))
        self.assertEqual(436, sum(r["fy2025"] == "unknown" for r in rows))
        sites_count = sum(int(r["importedSites"]) for r in rows)
        headings_count = sum(int(r["approaches"]) for r in rows)
        self.assertEqual(len(sites), sites_count)
        self.assertEqual(sum(len(site["directions"]) for site in sites), headings_count)
        self.assertEqual(sum("approach" in r for _, _, r, *_ in active), headings_count)
        self.assertEqual((384, 275, 194), (len(active), sites_count, headings_count))
        self.assertEqual(
            (496, 302, 285),
            tuple(
                sum(int(r[c] or 0) for r in rows)
                for c in ("reportedCameras", "reportedIntersections", "appendixRows")
            ),
        )

    def test_epoch_expiry_removes_all(self):
        self.assertTrue(redline.reconcile(self.data, self.today + 90)[0])
        self.assertFalse(redline.reconcile(self.data, self.today + 91)[0])

    def test_annual_and_travel_checks(self):
        for mutate in ["move", "opposite", "reopen", "lose", "count"]:
            a = copy.deepcopy(self.data)
            point = next(r for r in a["records"] if r.get("approach"))
            if mutate == "move":
                point["lat"] += 0.003
            if mutate == "opposite":
                point["heading"] = (point["heading"] + 180) % 360
            if mutate == "reopen":
                next(r for r in a["records"] if r["source"] == "fl-state-west-park")["status"] = "confirmed"
            if mutate == "lose":
                a["records"].pop()
            if mutate == "count":
                a["sources"][0]["reported"] += 1
            with self.assertRaises(ValueError):
                feed.verify(a)

    def test_coincident_jurisdictions_and_distinct_directions(self):
        active, _, _ = redline.reconcile(self.data, self.today)
        ms = [r for _, s, r, *_ in active if s["jurisdiction"] == "Miami Springs"]
        self.assertEqual((7, 5), (len(ms), len({r["node"] for r in ms})))
        self.assertEqual(4, sum(r["declared"] == 270 for r in ms))
        self.assertEqual(1, sum(r["declared"] == 90 for r in ms))
        self.assertEqual(2, sum(r["declared"] == 180 for r in ms))
        self.assertEqual(1, sum(r["id"] == "OC37" for _, _, r, *_ in active))
        self.assertFalse(any(r["id"] == "25269026" for _, _, r, *_ in active))
        self.assertFalse(any(s["jurisdiction"] in {"Maitland", "West Park"} for _, s, r, *_ in active))
        self.assertFalse(any(r["id"] in {"omni", "67-avenue", "sheridan-sb"} for _, s, r, *_ in active))
        self.assertEqual(15, sum(s["jurisdiction"] == "Boynton Beach" for _, s, r, *_ in active))

    def test_blocks_drift_and_forbidden(self):
        for fail in [b"HTTP challenge", b"%PDF-1.4\nchanged\n%%EOF"]:
            with self.assertRaises(ValueError):
                feed.refresh(self.data, lambda _: fail)
        with self.assertRaises(ValueError):
            feed.digest("mb", b"<html>No table</html>")

        def deny(url):
            raise HTTPError(url, 403, "denied", {}, None)

        with self.assertRaises(HTTPError):
            feed.refresh(self.data, deny)

    def test_new_report_held(self):
        with patch.object(feed, "digest", side_effect=lambda k, b: feed.RECEIPTS[k]):
            with self.assertRaisesRegex(ValueError, "new annual"):
                feed.refresh(self.data, lambda _: b"data")


if __name__ == "__main__":
    unittest.main()
