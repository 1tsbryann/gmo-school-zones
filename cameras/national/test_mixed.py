"""Offline checks for a time-limited city program in a mixed enforcement layer."""

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class MixedLayer(unittest.TestCase):
    def setUp(self):
        self.source = dict(id="test-signal", bounds=[35, -123, 39, -121], reviewThrough="2027-01-08")
        self.fact = dict(
            rows=[["Main Road", "Third Street", "EB"]], roads={"THIRD ST": "3 ST"}, reviewed="2026-12-30"
        )
        self.attrs = dict(
            INTID=8,
            CAMERATYPE="Red Light",
            LOCATION="Third St & Main Rd",
            TRAVELDIRECTION="EB",
            STATUS=None,
            WORKINGORDER=0,
            INSTALLDATE=None,
        )
        self.pairs = {("MAIN RD", "3 ST"): {(-122.000002, 37.000001)}}
        self.feature = dict(attributes=self.attrs, geometry=dict(x=-122.0, y=37.0))

    def read(self, today="2026-12-30", extra=None):
        data = [self.feature] + (extra or [])
        with patch.object(feed, "TODAY", dt.date.fromisoformat(today)):
            return list(
                feed.mixed_rows(
                    self.source, self.fact, data, self.pairs, dt.date(2026, 1, 9), dt.date(2027, 1, 8)
                )
            )

    def test_only_explicit_type_and_reviewed_direction(self):
        others = [
            {"attributes": {"CAMERATYPE": s}}
            for s in ("Speed", "School Speed", "ALPR", "Signal", "Red Light Monitoring", None)
        ]
        rows = self.read(extra=others)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["heading"], 90)
        self.assertEqual(rows[0]["expires"], "2027-01-08")
        self.assertEqual(rows[0]["lon"], -122.000002)
        self.attrs["TRAVELDIRECTION"] = "WB"
        self.assertEqual(self.read()[0]["status"], "held")
        self.attrs["TRAVELDIRECTION"] = "EB/WB"
        with self.assertRaises(ValueError):
            self.read()

    def test_no_unreviewed_extension_or_pre_activation(self):
        self.assertEqual(self.read("2026-01-08")[0]["status"], "planned")
        self.assertEqual(self.read("2027-01-08")[0]["status"], "confirmed")
        self.assertEqual(self.read("2027-01-09")[0]["status"], "held")
        self.attrs["INSTALLDATE"] = int(
            dt.datetime(2027, 1, 3, tzinfo=dt.timezone.utc).timestamp() * 1000
        )
        self.assertEqual(self.read()[0]["status"], "planned")
        self.attrs["STATUS"] = "Removed"
        self.assertEqual(self.read()[0]["status"], "inactive")
        self.attrs["STATUS"] = "Unknown"
        self.assertEqual(self.read()[0]["status"], "held")

    def test_unregistered_sites_and_mismatched_census_geometry(self):
        with self.assertRaises(ValueError):
            self.read(extra=[self.feature])
        self.feature["geometry"]["x"] = -121.94
        self.assertEqual(self.read()[0]["status"], "candidate")
        self.feature["geometry"]["x"] = -122.0
        self.pairs[("MAIN RD", "3 ST")] = {(-122.00026, 37.0), (-121.99974, 37.0)}
        self.assertEqual(self.read()[0]["status"], "candidate")
        self.attrs["LOCATION"] = "Third St & Other Road"
        self.assertEqual(self.read()[0]["status"], "held")

    def test_mixed_snapshot_audited_and_type_filtered(self):
        spec = next(
            r for r in json.loads((feed.HERE / "sources.json").read_text()) if r["id"] == "nat-sj"
        )
        snapshot = feed.run(spec, False)
        self.assertEqual(snapshot["sources"][0]["inventoryRows"], 37)
        self.assertEqual(snapshot["sources"][0]["otherOrSummaryRows"], 33)
        self.assertEqual(len(snapshot["records"]), 4)
        self.assertTrue(
            all(
                r["status"] == "confirmed" and r["expires"] == spec["reviewThrough"]
                for r in snapshot["records"]
            )
        )
        with (
            patch.object(
                feed, "get", return_value=b'{"type":"Feature Layer","name":"Traffic monitors"}'
            ),
            self.assertRaises(ValueError),
        ):
            list(feed.reviewed_mixed(spec.copy()))
