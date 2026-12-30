"""Collector invariants. These tests have no network dependency."""

import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import feed


class GovernmentFeeds(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(feed, "TODAY", dt.date(2026, 12, 30))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.specs = {r["id"]: r for r in json.loads((feed.HERE / "sources.json").read_text())}

    def test_offline_snapshot(self):
        with patch.object(feed, "get", side_effect=AssertionError("network")):
            for name, spec in self.specs.items():
                result = feed.run(spec, False)
                rows = result["records"]
                s = result["sources"][0]
                self.assertEqual(s["reported"], len(rows))
                self.assertLessEqual(len(s["license"]), 500)
                self.assertTrue(s["terms"].startswith("https://"))
                for r in rows:
                    self.assertEqual(name, r["source"])
                    if r["status"] == "confirmed":
                        self.assertIsNotNone(r["lat"])
                        if "reviewThrough" in s:
                            self.assertLessEqual(r["expires"], s["reviewThrough"])
                        if name == "nat-nyc":
                            self.assertEqual(
                                dt.date.fromisoformat(r["expires"])
                                - dt.date.fromisoformat(r["observed"]),
                                dt.timedelta(days=90),
                            )
                            self.assertGreaterEqual(r["observationDays"], 3)

    def features(self, src, attributes, limit=False):
        s = self.specs[src]
        layer = dict(type="Feature Layer", name=s["layerName"])
        a, b, c, d = s["bounds"]
        records = [
            dict(attributes=attrs, geometry={"x": (b + d) / 2, "y": (a + c) / 2}) for attrs in attributes
        ]
        data = dict(exceededTransferLimit=limit, features=records)
        with patch.object(feed, "get", side_effect=[json.dumps(v).encode() for v in (layer, data)]):
            return list(feed.agency(s.copy()))

    def test_dc_active_is_insufficient(self):
        items = [
            {"ENFORCEMENT_TYPE": word}
            for word in ("Clear Lane", "Speed", "School Bus", "Stop Sign", "Truck Restriction", "ALPR")
        ]
        for number, mode in enumerate(("Live", "Configuration", "Warning", "Test", "Live")):
            items.append(
                dict(
                    ENFORCEMENT_TYPE="Red Light",
                    ENFORCEMENT_SPACE_CODE="ATE " + str(number),
                    LOCATION_DESCRIPTION="First St N/B @ West St",
                    CAMERA_STATUS=mode,
                    ACTIVE_STATUS="Inactive" if number == 4 else "Active",
                    CAMERA_LATITUDE=38.88,
                    CAMERA_LONGITUDE=-77.01,
                )
            )
        records = self.features("nat-dc", items)
        self.assertEqual(
            [r["status"] for r in records], ["confirmed", "planned", "planned", "candidate", "inactive"]
        )
        self.assertEqual(records[0]["heading"], 0)
        items[-1]["CAMERA_LATITUDE"] = 38.84
        self.assertEqual(self.features("nat-dc", items)[-1]["status"], "conflicting")
        with self.assertRaises(ValueError):
            self.features("nat-dc", items, True)

    def test_seattle_suspension_and_no_automatic_reactivation(self):
        a = dict(
            Camera_Type="Red Light",
            Site_ID="a",
            SPD_Camera_Name="WB First @ Main",
            Deactivation_Period_1_Begin="12/25/2026",
            Deactivation_Period_1_End=None,
            Deactivation_Period_2_Begin=None,
            Deactivation_Period_2_End=None,
        )
        self.assertEqual(self.features("nat-seattle", [a])[0]["status"], "inactive")
        a["Deactivation_Period_1_End"] = "12/29/2026"
        self.assertEqual(self.features("nat-seattle", [a])[0]["status"], "candidate")
        self.assertFalse(self.features("nat-seattle", [{"Camera_Type": "Block-the-Box"}]))

    def test_speed_only_and_not_yet_active(self):
        data = [
            dict(CameraType="Speed", Location="one", CITATIONDATE=1600000000000),
            dict(CameraType="Red Light Camera", Location="two", CITATIONDATE=2100000000000),
        ]
        self.assertEqual(
            [r["status"] for r in self.features("nat-boulder", data)], ["candidate", "planned"]
        )

    def test_no_freshness_from_repeated_old_checks(self):
        with patch.object(feed, "TODAY", dt.date(2027, 3, 31)):
            with self.assertRaises(ValueError):
                feed.record(self.specs["nat-baltimore"], "a", "test", 39.25, -76.60)

    def test_borough_direction_ambiguity_and_age(self):
        s = self.specs["nat-nyc"]
        item = dict(
            street_name="NB 3RD AVE @ E 5",
            intersecting_street="TH ST",
            violation_county="MN",
            days="4",
            obs="31",
            last="2026-10-08",
        )
        vertex = (-73.97, 40.76, 13)
        ix = {("1", "3 AVE", "E 5 ST"): {vertex: [0]}}
        confirmed = feed.ny_match(s, item, ix)
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertEqual(confirmed["expires"], "2027-01-06")
        for change in [dict(days="1"), dict(violation_county="QN")]:
            self.assertEqual(feed.ny_match(s, item | change, ix)["status"], "candidate")
        for points in [
            {vertex: [180]},
            {vertex: [0], (-73.97, 40.7601, 12): [0]},
            {vertex: [0], (-73.97, 40.761, 13): [180]},
            {vertex: [0], (-73.97, 40.7604, 13): [0]},
        ]:
            self.assertEqual(feed.ny_match(s, item, {next(iter(ix)): points})["status"], "candidate")
        with self.assertRaises(ValueError):
            feed.ny_match(s, item | dict(last="2026-09-01"), ix)

    def test_untagged_and_grade_mismatch(self):
        def segment(name, pts, grade):
            return dict(
                status="2",
                rw_type="1",
                boroughcode="1",
                full_street_name=name,
                trafdir="TW",
                from_level_code=grade,
                to_level_code=grade,
                the_geom=dict(type="MultiLineString", coordinates=[pts]),
            )

        a = segment("Main", [(-74, 40.74), (-74, 40.75)], "13")
        for grade in ["99", "12", None]:
            b = segment("West", [(-74, 40.75), (-74.01, 40.75)], grade)
            self.assertFalse(feed.ny_sites([a, b], {("1", "MAIN"), ("1", "WEST")}))

    def test_deny_no_retry(self):
        for status in [401, 403, 429]:
            with patch("urllib.request.urlopen", side_effect=HTTPError("u", status, "", {}, None)) as get:
                with self.assertRaises(HTTPError):
                    feed.get("https://example.org/")
                self.assertEqual(get.call_count, 1)
        with (
            patch("urllib.request.urlopen", side_effect=URLError(ConnectionResetError())) as get,
            patch("time.sleep"),
        ):
            with self.assertRaises(URLError):
                feed.get("https://example.org/")
            self.assertEqual(get.call_count, 2)

    def test_turn_controls_never_default_to_general(self):
        rows = feed.run(self.specs["nat-sf"], False)["records"]
        lane = [r for r in rows if "turn" in r["label"]]
        self.assertTrue(lane)
        self.assertTrue(all(r["status"] == "candidate" for r in lane))

    def test_de_ramp_label_is_not_a_travel_direction(self):
        rows = self.features(
            "nat-de",
            [
                dict(
                    PERMITNUM="known",
                    MAINROAD="Rte 5",
                    INTERSECTION="Rte 1 (SB ramp)",
                    RED_LIGHT_ENF_FLAG="Y",
                    DEVICE_TYPE="SIGNAL",
                    STATUS="EXISTING",
                    SYSTEM_STATUS="ONLINE",
                )
            ],
        )
        self.assertIsNone(rows[0]["heading"])
        self.assertEqual(rows[0]["status"], "confirmed")

    def test_census_only_cannot_renew_a_manual_review(self):
        src = self.specs["nat-davenport"].copy()
        with (
            patch.object(feed, "TODAY", dt.date(2027, 2, 23)),
            patch.object(feed, "get", return_value=b"x"),
            patch.object(feed, "nodes", return_value={}),
            patch.object(feed, "lookup", return_value={}),
            patch.object(feed, "one_junction", return_value=(-90.57, 41.55)),
        ):
            rows = list(feed.streets(src))
            self.assertEqual("2026-12-30", src["date"])
            self.assertTrue(
                all(r.get("expires") == "2027-02-28" for r in rows if r["status"] == "confirmed")
            )
            self.assertTrue(all(r["status"] == "candidate" for r in rows if "US 61" in r["label"]))

    def test_pg_historical_or_changed_point_does_not_suffice(self):
        src = self.specs["nat-pg"].copy()
        row = {
            "code": "901",
            "description": "Not the original road",
            "location_1": {"latitude": "38.7", "longitude": "-76.8"},
        }
        with (
            patch.object(feed, "get", side_effect=[json.dumps([row]).encode(), b"tiger"]),
            patch.object(feed, "nodes", return_value={}),
        ):
            result = list(feed.pg(src))
        self.assertEqual(result[0]["status"], "candidate")
        self.assertIsNone(result[0]["lat"])

    def test_orleans_missing_or_conflicting_list_held(self):
        with self.assertRaises(ValueError):
            feed.orleans_sites("<table><tr><td>Location</td></tr></table>")
        src = self.specs["nat-orleans"].copy()
        f = dict(
            attributes={
                "FUNCTION_": "Red Light Camera",
                "CAT": "IND",
                "RLCE": "x",
                "CAMID": "NO01",
                "DIR": "SB",
                "CAMLOC": "First @ Second",
            },
            geometry={"x": -90.1, "y": 29.98},
        )
        with (
            patch.object(
                feed,
                "get",
                side_effect=[
                    json.dumps(dict(type="Feature Layer", name=src["layerName"])).encode(),
                    json.dumps(dict(features=[f])).encode(),
                    b"roster",
                ],
            ),
            patch.object(feed, "orleans_sites", return_value={"NB First @ Second"}),
        ):
            rows = list(feed.agency(src))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(r["status"] == "candidate" for r in rows))


if __name__ == "__main__":
    unittest.main()
