import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import build
import collect
import common
import community
import county
import normalize
import schools

DAY = common.day("2026-12-30")  # newest committed evidence review


def block(ident="a", direction="both", mph=15):
    return {
        "id": ident,
        "src": "city",
        "state": "FL",
        "county": "Example County",
        "fips": "12086",
        "road": "Test St",
        "line": [[258000000, -803000000], [258010000, -803000000]],
        "direction": direction,
        "activation": "flashing",
        "verified": [[125000, 875000]],
        "class": "designated",
        "mph": mph,
        "reviewed": DAY,
        "until": DAY + 80,
        "evidence": [["city", "a", "1" * 64]],
        "speed_evidence": [["signs", "b", "2" * 64]],
    }


class Service:
    def __init__(self):
        self.meta = {
            "fields": [
                {"name": "OID", "type": "esriFieldTypeOID"},
                {"name": "GLOBAL", "type": "esriFieldTypeGlobalID"},
                {
                    "name": "active",
                    "type": "esriFieldTypeInteger",
                    "domain": {"codedValues": [{"code": 1, "name": "installed"}]},
                },
            ],
            "geometryType": "esriGeometryPoint",
            "maxRecordCount": 2,
        }
        self.spec = {
            "endpoint": "https://example.invalid",
            "include": ["active"],
            "key": "GLOBAL",
            "oid": "OID",
            "minimum": 1,
            "maximum": 10,
            "signature": collect.signature(self.meta, ["OID", "GLOBAL", "active"]),
            "layout": "unused",
        }
        self.rows = [
            {
                "attributes": {"OID": i, "GLOBAL": "{TEST-" + str(i) + "}", "active": 1},
                "geometry": {"x": -80.19, "y": 25.7},
            }
            for i in range(4)
        ]
        self.total = 4

    def __call__(self, url, **params):
        if not url.endswith("/query"):
            return self.meta
        if params.get("returnCountOnly"):
            return {"count": self.total}
        start = params["resultOffset"]
        return {
            "features": self.rows[start : start + params["resultRecordCount"]],
            "spatialReference": {"wkid": 4326},
            "exceededTransferLimit": start + 2 < self.total,
        }


class Collection(unittest.TestCase):
    def test_paging_minimal_projection_and_coordinate_order(self):
        api = Service()
        rows, report = collect.inspect_feed(api.spec, {}, DAY, api)
        self.assertEqual(report["count"], 4)
        self.assertEqual(
            rows["test-3"], {"fields": {"active": 1}, "paths": [[[257000000, -801900000]]]}
        )
        self.assertTrue(report["extra_schema"])
        self.assertEqual(collect.inspect_feed(api.spec, {}, DAY, api)[1], report)

    def test_drift_reordered_code(self):
        api = Service()
        api.meta["fields"][2]["domain"]["codedValues"][0]["name"] = "removed"
        with self.assertRaises(collect.Changed):
            collect.query(api.spec, api)

    def test_missing_and_wrong_geometry(self):
        for change in ("missing", "shape"):
            api = Service()
            if change == "missing":
                api.meta["fields"].pop()
            else:
                api.meta["geometryType"] = "esriGeometryPolyline"
            with self.assertRaises(collect.Changed):
                collect.query(api.spec, api)

    def test_zero_partial_duplicate_order_and_malformed(self):
        for mode in [
            "empty",
            "partial",
            "repeat",
            "duplicate",
            "swap",
            "nan",
            "anomaly",
            "extra",
            "unstable",
        ]:
            with self.subTest(mode=mode):
                api = Service()
                prior = {}
                if mode == "empty":
                    api.total = 0
                if mode == "partial":
                    api.rows.pop()
                if mode == "repeat":
                    api.rows[-1] = api.rows[0]
                if mode == "duplicate":
                    api.rows[2]["attributes"]["GLOBAL"] = "Test-1"
                if mode == "swap":
                    api.rows[0]["geometry"]["x"], api.rows[0]["geometry"]["y"] = 25.7, -80.1
                if mode == "nan":
                    api.rows[2]["geometry"]["x"] = math.nan
                if mode == "anomaly":
                    prior["count"] = 8

                def fetch(url, **params):
                    item = api(url, **params)
                    if mode == "extra" and "features" in item:
                        item["exceededTransferLimit"] = True
                    if mode == "unstable" and "features" in item:
                        api.total = 5
                    return item

                with self.assertRaises(ValueError):
                    collect.inspect_feed(api.spec, prior, DAY, fetch)

    def test_reference_pin_uses_selected_fields_and_shape(self):
        api = Service()
        rows = collect.query(api.spec, api)[0]
        ref = [("test-1", collect.fingerprint(rows["test-1"]))]
        self.assertFalse(normalize.verdicts(rows, ref))
        rows["test-1"]["paths"][0][0][0] += 1
        self.assertEqual(list(normalize.verdicts(rows, ref).values()), ["changed"])
        del rows["test-1"]
        self.assertEqual(list(normalize.verdicts(rows, ref).values()), ["removed"])

    def test_sign_movement_only_removes_its_claim(self):
        pins = {"city": {"success": DAY}, "signs": {"success": DAY, "bad": {"2" * 64: "changed"}}}
        held = {}
        road, status = normalize.recheck(block(), pins, held, DAY, DAY)
        self.assertEqual(status, "speed conflict")
        self.assertNotIn("mph", road)
        self.assertTrue(road["conflict"])
        pins["signs"]["bad"] = {}
        self.assertNotIn("mph", normalize.recheck(block(), pins, held, DAY + 1, DAY)[0])
        self.assertEqual(normalize.recheck(block(mph=20), pins, held, DAY + 1, DAY)[0]["mph"], 20)

    def test_verified_withdrawal_and_temp_failure(self):
        pins = {"city": {"success": DAY, "error": "connection failure"}, "signs": {"success": DAY + 4}}
        held = {}
        road, _ = normalize.recheck(block(), pins, held, DAY + 4, DAY)
        self.assertEqual((road["reviewed"], road["until"]), (DAY, DAY + 80))
        self.assertFalse(held)
        self.assertIsNone(normalize.recheck(block(), pins, held, DAY + 81, DAY)[0])
        pins["city"] = {"success": DAY + 4, "bad": {"1" * 64: "removed"}}
        self.assertIsNone(normalize.recheck(block(), pins, held, DAY + 4, DAY)[0])
        del pins["city"]["bad"]
        self.assertIsNone(normalize.recheck(block(), pins, held, DAY + 4, DAY)[0])

    def test_independent_expiry(self):
        evidence = block()
        evidence.update(rule={"to": DAY}, activation="school_days", speed_to=DAY + 8)
        pins = {"city": {"success": DAY + 1}, "signs": {"success": DAY + 1}}
        road, _ = normalize.recheck(evidence, pins, {}, DAY + 1, DAY)
        self.assertEqual((road["mph"], road["activation"]), (15, "conditional"))
        self.assertNotIn("rule", road)
        road, _ = normalize.recheck(evidence, pins, {}, DAY + 9, DAY)
        self.assertNotIn("mph", road)
        self.assertTrue(road["line"])

    def test_discovery_not_ingested(self):
        entries = collect.discover(
            lambda *a, **kw: {
                "results": [{"id": "a" * 32, "modified": 9}, {"id": "../invalid", "modified": 12}]
            }
        )
        self.assertEqual(entries, {"a" * 32: 9})
        self.assertNotIn("roads", entries)

    def test_discovery_checks_two_pages_and_deduplicates(self):
        calls = []

        def results(url, **params):
            n = params["start"]
            calls.append(n)
            return {"nextStart": n + 1, "results": [dict(id="a" * 32, modified=10 - n)]}

        self.assertEqual(collect.discover(results), {"a" * 32: 9})
        self.assertEqual(calls, [1, 2] * len(collect.CATALOG_QUERIES))
        with self.assertRaises(ValueError):
            collect.discover(
                lambda *a, **kw: {"nextStart": 1, "results": [dict(id="b" * 32, modified=10)]}
            )

    def test_school_groups_repeated_not_counted(self):
        def fake(url, **kw):
            if kw.get("returnCountOnly"):
                return {"count": 2}
            entry = {
                "attributes": {"CNTY": "01001", "STFIP": "01", "NMCNTY": "Demo", "STATE": "AL", "n": 1}
            }
            return {"features": [entry, entry]}

        with self.assertRaisesRegex(ValueError, "ambiguous county"):
            schools.census_schools(fake)

    def test_incremental_frequency(self):
        success = {"success": DAY}
        self.assertFalse(build.due(success, 7, DAY + 6))
        self.assertTrue(build.due(success, 7, DAY + 7))
        self.assertTrue(build.due(dict(success, checked=DAY, error="network"), 7, DAY + 1))

    def test_county_edges_and_report_midpoint(self):
        self.assertTrue(county.inside(2, 2, [(0, 0), (4, 0), (4, 4), (0, 4)]))
        self.assertFalse(county.inside(7, 1, [(0, 0), (4, 0), (4, 4), (0, 4)]))
        self.assertEqual(county.middle(block()["line"]), [258005000, -803000000])


class Overlap(unittest.TestCase):
    def test_same_physical_travel_conflicts(self):
        a, b = block("a", "forward"), block("b", "reverse", 25)
        b["line"].reverse()
        rows, dupes, bad = normalize.reconcile([b, a])
        self.assertEqual((len(rows), len(dupes), len(bad)), (1, 1, 2))
        self.assertNotIn("mph", rows[0])

    def test_approaches_and_crossings(self):
        a, b = block("a", "forward"), block("b", "reverse", 25)
        self.assertFalse(normalize.conflict_ids([a, b]))
        b["line"] = [[258005000, -803010000], [258005000, -802990000]]
        self.assertFalse(normalize.conflict_ids([a, b]))
        b["line"] = [[258000000, -803001600], [258010000, -803001600]]
        b["direction"] = "forward"
        self.assertFalse(normalize.conflict_ids([a, b]))
        b["line"] = [[258000000, -803000250], [258010000, -803000250]]
        self.assertEqual(len(normalize.conflict_ids([a, b])), 2)

    def test_duplicate_stable_and_geometry_not_activation(self):
        duplicate = block("b")
        repeat = [duplicate, block("a")]
        self.assertEqual(normalize.reconcile(repeat), normalize.reconcile(repeat[::-1]))
        self.assertEqual(normalize.reconcile(repeat)[1], {"city/b": "city/a"})
        with self.assertRaises(ValueError):
            normalize.reconcile([duplicate, duplicate])

    def test_time_disagreement(self):
        a, b = block(), block("b")
        b["activation"] = "conditional"
        self.assertEqual(len(normalize.conflict_ids([a, b])), 2)


class Community(unittest.TestCase):
    def test_rejects_school_locations_and_wrong_roads(self):
        typical = {"highway": "residential", "hazard": "school_zone", "name": "Campus St"}
        self.assertEqual(community.classify(typical)[1], "both")
        self.assertIsNone(community.classify({"amenity": "school", "highway": "primary"}))
        self.assertIsNone(community.classify({"highway": "residential", "hazard": "children"}))
        for other in [
            {"highway": "motorway"},
            {"bridge": "yes"},
            {"oneway:conditional": "yes @ 10:00"},
            {"access": "private"},
            {"layer": "-1"},
            {"disused:highway": "road"},
            {"expressway": "yes"},
            {"service": "driveway"},
            {"area": "yes"},
            {"construction": "yes"},
            {"tunnel": "yes"},
            {"school_zone": "no"},
        ]:
            self.assertIsNone(community.classify({**typical, **other}), other)

    def test_direction_and_non_numeric(self):
        data = {"highway": "primary", "hazard:backward": "school_zone", "name": "A St"}
        self.assertEqual(community.classify(data)[1], "reverse")
        self.assertIsNone(community.classify({**data, "oneway": "yes"}))
        self.assertFalse(community.simple_line([(0, 0), (10, 10), (10, 0), (0, 10)]))
        self.assertTrue(community.simple_line(block()["line"]))

    def test_cross_state_and_vintage(self):
        sample = {"src": "osm", "id": "4", "state": "FL", "evidence": {"version": 1, "vintage": DAY}}
        with self.assertRaises(ValueError):
            community.rotate([sample], "FL", [])
        with self.assertRaises(ValueError):
            community.rotate([sample], "FL", [dict(sample, state="CA")])
        with self.assertRaises(ValueError):
            community.rotate(
                [sample], "FL", [dict(sample, evidence={"version": 1, "vintage": DAY - 1})]
            )
        self.assertEqual(community.rotate([sample], "CA", [dict(sample, state="CA")]), [sample])
