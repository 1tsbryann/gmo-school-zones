"""Exercise the inventory transition without downloading live GIS data."""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_collector import block

import accounting


class FeedLedger(unittest.TestCase):
    def setUp(self):
        self.records = {
            str(n): {"fields": {"CNSTRSTAT": stage}, "paths": [[[258000000, -800000000]]]}
            for n, stage in enumerate([3, 1, 4, 6, 5, 3], 1)
        }
        self.inventory = accounting.snapshot("miami", self.records, {})
        self.before = {"count": 6, **self.inventory}
        self.row = {**block(mph=None), "src": "agency", "evidence": [["miami", "1", "1" * 64]]}
        self.row.pop("speed_evidence")
        self.dup = {**self.row, "id": "duplicate", "evidence": [["miami", "6", "6" * 64]]}
        self.state = dict(
            feeds={"miami": self.before},
            held={},
            conflicts=[],
            duplicates={"agency/duplicate": "agency/a"},
            regions={"open-fl": {"roads": [self.row, self.row]}},
        )
        accounting.account(self.state, [self.row, self.dup], {"agency": [self.row, self.dup]})

    def test_mixed_lifecycle_and_duplicate(self):
        self.assertEqual(
            accounting.summary(self.state["intake"]["miami"]),
            dict(used=1, duplicate=1, held=2, withdrawn=2),
        )
        self.assertNotIn("paths", str(self.state["intake"]))

    def test_disappearance_is_a_change_event(self):
        del self.records["6"]
        self.records["7"] = self.records["1"]
        change = accounting.snapshot("miami", self.records, self.before)
        self.assertEqual(change["disappeared"], [accounting.label("miami", "6")])
        self.assertEqual(change["added"], 1)
        self.assertEqual(accounting.snapshot("miami", self.records, change)["disappeared"], [])

    def test_duplicate_coverage_cannot_hide_omissions(self):
        obj = copy.deepcopy(self.state)
        claims = obj["intake"]["miami"]
        claims["used"] = claims["duplicate"].copy()
        with self.assertRaises(ValueError):
            accounting.validate(obj)

    def test_mismatched_pin_cannot_count_as_used(self):
        self.before["bad"] = {"1" * 64: "changed"}
        with self.assertRaises(ValueError):
            accounting.account(self.state, [self.row], {})

    def test_changed_speed_observation_does_not_remove_presence(self):
        r = block()
        state = dict(
            feeds={}, regions={"open-fl": {"roads": [self.row]}}, held={}, conflicts=[], duplicates={}
        )
        r["evidence"] = self.row["evidence"]
        r["speed_evidence"] = [["miami", "3", "3" * 64]]
        state["feeds"]["miami"] = {**self.before, "bad": {"3" * 64: "changed"}}
        state["held"]["city/a"] = {"kind": "speed"}
        accounting.account(state, [], {"city": [r]})
        self.assertEqual(accounting.summary(state["intake"]["miami"])["used"], 1)
        self.assertNotIn(accounting.label("miami", "3"), state["intake"]["miami"]["used"])

    def test_sanitized_published_snapshot(self):
        for feed in ("miami", "bcfaces", "beacons", "fl-duval", "ak", "any"):
            sample = {"secret-valued-input": {"fields": {"comment": "personal marker"}, "paths": []}}
            out = accounting.snapshot(feed, sample, {})
            self.assertNotIn("secret-valued-input", str(out))
            self.assertNotIn("personal marker", str(out))

    def test_missing_mass_is_held_for_review(self):
        old = accounting.snapshot("city", {str(i): self.records["1"] for i in range(50)}, {})
        with self.assertRaises(ValueError):
            accounting.snapshot("city", {str(i + 12): self.records["1"] for i in range(50)}, old)


class ContextChanges(unittest.TestCase):
    def test_block_context(self):
        import collect

        spec = {"guard_field": "block", "include": ["block"]}
        rec = {"fields": {"block": "one"}}
        orig = collect.guard({"a": copy.deepcopy(rec)}, spec)
        other = collect.guard({"a": copy.deepcopy(rec), "b": {"fields": {"block": "two"}}}, spec)
        changed = collect.guard({"a": copy.deepcopy(rec), "b": copy.deepcopy(rec)}, spec)
        self.assertEqual(orig["a"], other["a"])
        self.assertNotEqual(orig["a"], changed["a"])
        self.assertNotIn("b", orig)

    def test_new_nearby_asset_invalidates_pair(self):
        import collect

        spec = {"neighborhood_metres": 50, "signature": {"geometry": "esriGeometryPoint"}}

        def observation(x):
            return {"paths": [[[259000000, -802000000 + x]]], "fields": {"active": True}}

        a = collect.guard({"a": observation(0)}, spec)
        far = collect.guard({"a": observation(0), "b": observation(10000)}, spec)
        near = collect.guard({"b": observation(-4900), "a": observation(0)}, spec)
        self.assertEqual(a["a"], far["a"])
        self.assertNotEqual(a["a"], near["a"])
        self.assertEqual(near, collect.guard({"a": observation(0), "b": observation(-4900)}, spec))

    def test_renumbered_neighbors_still_detect_new_assets(self):
        import collect

        spec = {
            "key_by_content": True,
            "include": ["street"],
            "guard_field": "street",
            "neighborhood_metres": 45,
            "signature": {"geometry": "esriGeometryPoint"},
        }

        def sign(offset, block="Main"):
            return {"fields": {"street": block}, "paths": [[[300000000, -842000000 + offset]]]}

        before = collect.guard({"old": sign(0), "second": sign(1800)}, spec)
        after = collect.guard({"24": sign(1800), "57": sign(0)}, spec)
        self.assertEqual(before, after)
        more = collect.guard({"a": sign(0), "b": sign(1800), "c": sign(2600, "First")}, spec)
        self.assertTrue(set(before) < set(more))
        self.assertTrue(all(before[k] != more[k] for k in before))
        changed = collect.guard({"a": sign(0), "b": sign(1800), "c": sign(72000)}, spec)
        self.assertTrue(all(before[k] != changed[k] for k in before))

    def test_rotating_object_ids(self):
        import collect

        spec = {"key_by_content": True}
        record = {"fields": {"block": 42}, "paths": []}
        self.assertEqual(collect.guard({"1": record}, spec), collect.guard({"99": record}, spec))
        with self.assertRaises(ValueError):
            collect.guard({"1": record, "2": record}, spec)

    def test_provenance_flags_and_legacy_readback(self):
        from test_delivery import fixture

        import normalize
        import wire

        old = fixture([block()])
        new = {**old, "format": 6}
        self.assertEqual(wire.schema(old), 4)
        self.assertEqual(wire.schema(new), 6)
        self.assertEqual(len(wire.data_body(new)), len(wire.data_body(old)) + 1)
        with self.assertRaises(ValueError):
            wire.data_body({**new, "roads": [{**block(), "conflict": True}]})
        conflict = normalize.generic(block(), True)
        self.assertNotEqual(
            wire.data_body({**new, "roads": [conflict]}),
            wire.data_body({**new, "roads": [{**conflict, "conflict": False}]}),
        )
        with self.assertRaises(ValueError):
            wire.data_body({**new, "format": 7})


class PublishedServices(unittest.TestCase):
    def test_transient_public_error_recovers(self):
        from unittest.mock import patch

        import collect

        failure = b'{"error":{"code":400,"message":"Invalid URL"}}'
        with (
            patch.object(collect, "get", side_effect=[failure, failure, b'{"count":1}']) as get,
            patch.object(collect.time, "sleep") as sleep,
        ):
            self.assertEqual(collect.request("https://example.invalid", where="1=1")["count"], 1)
            self.assertEqual(get.call_count, 3)
            self.assertEqual([x.args[0] for x in sleep.mock_calls], [15, 45])

    def test_never_retry_access_controls_or_leak_responses(self):
        from unittest.mock import patch

        import collect
        import common

        for code in (400, 401, 403, 429, 498, 499):
            data = common.canonical({"error": {"code": code, "message": "private field"}})
            with (
                patch.object(collect, "get", return_value=data) as get,
                patch.object(collect.time, "sleep") as sleep,
            ):
                with self.assertRaises(collect.ServiceError) as err:
                    collect.request("https://example.invalid")
                self.assertEqual(collect.problem(err.exception), "service error " + str(code))
                self.assertNotIn("private", str(err.exception))
                self.assertEqual(get.call_count, 1)
                self.assertFalse(sleep.called)

    def test_two_county_beacon_interiors(self):
        import common

        rows = common.load(common.ROOT / "config/reviews/bc-zones.json.gz")
        for prefix, length in [("fl-bc-433a8ea3-", 161.6), ("fl-bc-d5bf0386-", 149.5)]:
            (road,) = (row for row in rows if row["id"].startswith(prefix))
            self.assertEqual(
                (road["mph"], road["activation"], road["direction"]), (15, "flashing", "both")
            )
            self.assertNotIn("rule", road)
            evidence = road["speed_evidence"]
            self.assertEqual(len({k for f, k, d in evidence if f == "beacons"}), 2)
            self.assertGreaterEqual(len({k for f, k, d in evidence if f == "bc-crosscheck"}), 2)
            metres = common.metres(road["line"])
            inner = sum((y - x) / 1000000 for x, y in road["verified"])
            self.assertAlmostEqual(inner * metres, length, delta=1.5)
            for x, y in road["verified"]:
                self.assertGreater(x * metres / 1e6, 21)
                self.assertGreater((1 - y / 1e6) * metres, 21)
