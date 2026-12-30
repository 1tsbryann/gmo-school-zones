"""Replay small synthetic municipal pages and roadway networks without network access."""

import datetime as dt
import json
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import feed
import inventory
import roads

SPECS = json.loads((HERE / "sources.json").read_text())
DATE = dt.date(2026, 12, 30)
PAGE = b"""
<nav>Active roster</nav><script>Active roster</script>
Red light enforcement at two locations.
<h3>Active roster</h3>
<ul><li>First St &amp; Central Ave</li>
<li>River Rd &amp; Second Ave</li></ul>
<h3>Speed cameras</h3>
<ul><li>Third St &amp; Green Ave</li></ul>
"""
RULES = dict(
    required="Red light enforcement",
    start="Active roster",
    stop="Speed cameras",
    minimum=1,
    separator=" & ",
    count="enforcement at ([a-z]+) locations",
)


class Rosters(unittest.TestCase):
    def test_only_approved_section(self):
        rows, _ = inventory.read_roster(PAGE, RULES, DATE)
        self.assertEqual(
            rows,
            [
                ("First St", "Central Ave", None, "confirmed"),
                ("River Rd", "Second Ave", None, "confirmed"),
            ],
        )

    def test_changed_or_partial_source_fails(self):
        for part, change in [
            (b"locations.", b"locations. Program discontinued"),
            (b"Red light", b"Speed-only"),
            (b"Speed cameras", b""),
            (b"two", b"four"),
            (b"Central Ave", b"Central & Western Ave"),
            (b"</li>", b""),
            (b"<li>", b"<li hidden>"),
            (b"First St", b"<del>First St</del>"),
            (b"Active roster</h3>", b"Active roster Active roster</h3>"),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                inventory.read_roster(PAGE.replace(part, change), RULES, DATE)

    def test_ambiguous_or_restricted_rows_held(self):
        for suffix in (b" pending", b" left turn", b" (temporary)", b" planned", b" EB"):
            rows, _ = inventory.read_roster(
                PAGE.replace(b"First St", b"First St" + suffix), RULES, DATE
            )
            self.assertEqual(rows[0][-1], "held")

    def test_dated_roster_is_pinned_to_facts(self):
        _, meta = inventory.read_roster(PAGE, RULES, DATE)
        fixed = dict(RULES, effective="2026-10-16", staticUntil="2027-03-30", pinned=meta["receipt"])
        for raw, when in (
            (PAGE, dt.date(2026, 10, 15)),
            (PAGE, dt.date(2027, 3, 31)),
            (PAGE.replace(b"River Rd", b"Hill Rd"), DATE),
        ):
            with self.assertRaises(ValueError):
                inventory.read_roster(raw, fixed, when)

    def test_status_table(self):
        plan = dict(
            RULES,
            headers=["Pair", "Approach", "Status"],
            statuses={"Enforcing": "confirmed", "Offline": "inactive"},
            updated=r"Updated ([a-zA-Z]+ \d+, \d+)",
        )
        page = b"""Red light enforcement at two locations. Updated December 20, 2026
        Active roster <table>
        <tr><th>Pair</th><th>Approach</th><th>Status</th></tr>
        <tr><th>Alpha St &amp; Beta Rd</th><td>Westbound</td><td>Enforcing</td></tr>
        <tr><th>Alpha St &amp; Beta Rd</th><td>Eastbound</td><td>Offline</td></tr>
        </table>Speed cameras"""
        rows, _ = inventory.read_roster(page, plan, DATE)
        self.assertEqual([r[2:] for r in rows], [(270, "confirmed"), (90, "inactive")])
        for orig, change in (
            (b"2026", b"2025"),
            (b"2026", b"2027"),
            (b"Offline", b"Maybe"),
            (b"Eastbound", b"Both"),
            (b"Pair", b"Moved"),
        ):
            with self.assertRaises(ValueError):
                inventory.read_roster(page.replace(orig, change), plan, DATE)


class RoadControls(unittest.TestCase):
    def test_names(self):
        matches = roads.matcher(
            {"S RIVER BANK PKWY", "W RIVER BANK PKWY", "RIVERBANK", "S RIVERBANK RD"}
        )
        self.assertEqual(
            matches(roads.street("South Riverbank Parkway")), {"S RIVER BANK PKWY", "RIVERBANK"}
        )
        self.assertEqual(roads.street("Saint Mary's 1st Avenue"), roads.street("St. Marys First Ave."))
        self.assertEqual(roads.street("Eighth St."), "8 ST")

    def test_separate_nodes_same_coordinate_decked_and_ramps(self):
        # Artificial TIGER row dicts. Two edges end at the same x/y.
        def edge(name, edge_id, node, x, y, mtfcc=b"S1400", deck=b"N"):
            row = dict(
                ROADFLG=b"Y",
                FULLNAME=name,
                MTFCC=mtfcc,
                DECKEDROAD=deck,
                TLID=edge_id,
                TNIDF=100 + edge_id,
                TNIDT=node,
            )
            shape = struct.pack("<I4dIII4d", 3, 0, 0, 0, 0, 1, 2, 0, x, y, -75.0, 40.0)
            return row, {f: f for f in row}, shape

        for opts, valid in (
            ({}, True),
            ({"node": 4}, False),
            ({"deck": b"Y"}, False),
            ({"mtfcc": b"S1630"}, False),
        ):
            other = dict(node=3)
            other.update(opts)
            rows = [
                edge(b"Main St", 1, 3, -75.0, 40.001),
                edge(b"River Ave", 2, x=-75.001, y=40.0, **other),
            ]
            with patch.object(roads, "tiger", return_value=rows):
                index = roads.junctions("", b"", {"MAIN ST", "RIVER AVE"}, [39, -76, 41, -74], [])
            for heading, expected in ((None, valid), (90, False), (180, valid)):
                location, _ = roads.resolve(index, "Main St", "River Ave", heading)
                self.assertEqual(bool(location), expected)
        with patch.object(roads, "tiger", return_value=rows[:1]):
            same = roads.junctions(
                "", b"", {"MAIN ST", "RIVER AVE"}, [39, -76, 41, -74], [], {1: {"RIVER AVE"}}
            )
            self.assertFalse(same)

    def test_compact_junctions_only(self):
        def crossing(x, name="ALPHA ST"):
            return ((x, 32.0), {(name, "BETA RD"): ([(10, 90)], [(20, 0)])})

        for second, valid in (
            (crossing(-85.0002), True),
            (crossing(-85.00048), False),
            (crossing(-85.01), False),
            (crossing(-85, "ALPHA PL"), False),
        ):
            loc, _ = roads.resolve(
                {("ALPHA", "BETA"): {1: crossing(-85), 2: second}}, "Alpha", "Beta", None
            )
            self.assertEqual(bool(loc), valid)

    def test_place_excludes_enclaves(self):
        rings = [[(a, a), (a, b), (b, b), (b, a), (a, a)] for a, b in ((0, 10), (2, 3), (15, 18))]
        for x, valid in ((1, True), (2.5, False), (12, False), (17, True)):
            self.assertEqual(roads.inside(x, x, rings), valid)

    def test_invalid_shape_fails(self):
        with self.assertRaises(ValueError):
            roads.geometry(struct.pack("<I4dIII4d", 3, 0, 0, 0, 0, 1, 3, 0, 1.0, 1.0, 0.0, 0.0), 3)


class Feed(unittest.TestCase):
    def test_snapshots_account_for_all_rows(self):
        allrows = []
        for spec in SPECS:
            data = json.loads((HERE / (spec["id"] + ".json")).read_text())
            feed.check(spec, data)
            allrows.extend(data["records"])
        self.assertEqual(len(allrows), 76)
        confirmed = [r for r in allrows if r["status"] == "confirmed"]
        self.assertEqual(len(confirmed), 60)
        self.assertEqual(len({r["node"] for r in confirmed}), 59)

    def test_mutations_rejected(self):
        spec = SPECS[0]
        for field, value in (
            ("expires", "2099-02-01"),
            ("lat", 0),
            ("heading", 91),
            ("id", spec["id"] + ":fake"),
            ("status", "inactive"),
            ("edges", [[1], [1]]),
        ):
            data = json.loads((HERE / (spec["id"] + ".json")).read_text())
            row = next(r for r in data["records"] if r["status"] == "confirmed")
            row[field] = value
            with self.assertRaises(ValueError):
                feed.check(spec, data)

    def test_ids_stable_across_reordering_and_change_in_status(self):
        def key(a, b, h, status):
            return feed.record(SPECS[0], (a, b, h, status), {}, DATE)["id"]

        bare = key("First St", "North City Rd", None, "confirmed")
        self.assertEqual(bare, key("N City Road", "1st Street", None, "inactive"))
        self.assertNotEqual(bare, key("First St", "North City Rd", 90, "confirmed"))
        self.assertNotEqual(
            key("First St", "North City Rd", 90, "confirmed"),
            key("First St", "North City Rd", 270, "confirmed"),
        )

    def test_unreviewed_origin_fails_before_fetch(self):
        with self.assertRaises(ValueError):
            feed.get("https://example.gov.example.org/")


if __name__ == "__main__":
    unittest.main()
