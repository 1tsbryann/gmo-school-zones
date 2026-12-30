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
import reports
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

    def test_same_compass_on_identical_edges_only(self):
        for label, edge_id, expected in (
            ("N OAK DR", 1, True),
            ("N OAK DR", 2, False),
            ("S OAK DR", 1, False),
        ):
            variants = {
                ("OAK DR N", "WATER ST"): ([(1, 90)], [(3, 0)]),
                (label, "WATER ST"): ([(edge_id, 90)], [(3, 0)]),
            }
            location, _ = roads.resolve(
                {("OAK", "WATER"): {123: ((-84, 33), variants)}},
                "Oak",
                "Water",
                None,
            )
            self.assertEqual(bool(location), expected)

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
        self.assertEqual(len(allrows), 119)
        confirmed = [r for r in allrows if r["status"] == "confirmed"]
        self.assertEqual(len(confirmed), 95)
        self.assertEqual(len({r["node"] for r in confirmed}), 93)
        self.assertEqual(sum(r["heading"] is not None for r in confirmed), 22)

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


class Documents(unittest.TestCase):
    def test_declared_activation_and_warning_delay(self):
        page = PAGE.replace(
            b"Central Ave", b"Central Ave (Cameras Activated November 30, 2026)"
        ).replace(b"Second Ave", b"Second Ave (Cameras Activated December 2, 2026)")
        plan = dict(RULES, activationDelay=30)
        rows, _ = inventory.read_roster(page, plan, DATE)
        self.assertEqual([r[3] for r in rows], ["confirmed", "pending"])
        with self.assertRaises(ValueError):
            inventory.read_roster(PAGE, plan, DATE)

    def test_separate_notice_and_parenthesized_headings(self):
        notice = "Speed enforcement is no longer active."
        page = notice.encode() + PAGE.replace(b"Central Ave", b"Central Ave (East Bound)").replace(
            b"Second Ave", b"Second Ave (South Bound)"
        )
        plan = dict(RULES, parenHeading=True, speedNotice=notice)
        rows, _ = inventory.read_roster(page, plan, DATE)
        self.assertEqual([r[2] for r in rows], [90, 180])
        for candidate in (
            b"Red light cameras suspended. " + page,
            page.replace(b"East Bound", b"Turn only"),
        ):
            with self.assertRaises(ValueError):
                inventory.read_roster(candidate, plan, DATE)

    def test_prose_incomplete_or_unreviewed(self):
        policy = dict(pinned=True, effective="2026-01-01", separator=" and ")
        text = "South Plaza (Route 1) and North Hill and A and B Streets"
        labels = [r[0] for r in inventory.extract_pairs(text, policy)]
        self.assertEqual(labels, ["South Plaza and North Hill", "A and B Street"])
        for value, plan in ((text + " and C", policy), (text, dict(policy, pinned=False))):
            with self.assertRaises(ValueError):
                list(inventory.extract_pairs(value, plan))

    def test_wrapped_rows_missing_direction_and_zero_count(self):
        rows = list(
            reports.approaches(
                "AG10 Northbound First Rd @ Pine 2,100 0 Road AG11 EB Lake St @ Oak Ave 0 3", {}
            )
        )
        self.assertEqual(
            rows,
            [("First Rd @ Pine Road", "Northbound", "confirmed"), ("Lake St @ Oak Ave", "EB", "held")],
        )
        for value in (
            "AG10 EB High @ Main 3 4 AG10 WB Mill @ Elm 2 0",
            "AG10 Pine @ Main 2 1",
            "AG10 NB Pine @ Main",
            "AG10 NB Pine @ Main 2 3 4 5",
        ):
            with self.assertRaises(ValueError):
                list(reports.approaches(value, {}))

    def test_route_names_must_be_declared_and_consistent(self):
        policy = dict(separator=" at ")
        raw = "• SR 123 (Grand St) at Oak St • SR 123 at Hill Ave"
        rows = list(reports.bullets(raw, policy))
        self.assertEqual(rows[1][0], "Grand St at Hill Ave")
        with self.assertRaises(ValueError):
            list(reports.bullets(raw + " • SR 123 (Other St) at Elm", policy))
        self.assertEqual(feed.census_label({}, "Hwy 1"), "Hwy 1")
        self.assertEqual(feed.census_label({"stateRouteNames": ["Hwy"]}, "Hwy 1"), "State Rte 1")

    def test_series_requires_exhibit_and_all_years(self):
        report = "A & B 2024 2025 2026 70 100 77 X/Y 2025 2026"
        policy = dict(firstYear=2024, lastYear=2026)
        with self.assertRaises(ValueError):
            list(reports.series(report, policy))
        rows = list(reports.series(report, dict(policy, exhibitDigest="checked")))
        self.assertEqual(rows, [("A & B", None, "confirmed")])

    def test_pinned_report_and_current_agency_page(self):
        raw = b"%PDF-" + b"x" * 600 + b"%%EOF"
        page = b"Agency current program End"
        policy = dict(
            documentDigest=inventory.sha(raw),
            contextStart="Agency",
            contextStop="End",
            contextDigest=inventory.fingerprint(" current program "),
            page=2,
        )
        with patch.object(reports, "_run", return_value=b"X" * 101) as tool:
            for document, html in (
                (raw[:-5], page),
                (raw.replace(b"x", b"y"), page),
                (raw, b"Agency suspended End"),
                (raw, page + page),
            ):
                with self.assertRaises(ValueError):
                    reports.page_text(document, policy, html)
            tool.assert_not_called()
            self.assertEqual(reports.page_text(raw, policy, page), "X" * 101)
            self.assertEqual(tool.call_args.args[1][4:7], ["2", "-l", "2"])

    def test_document_review_expires_before_download(self):
        spec = next(s for s in SPECS if "pdf" in s["parse"])
        with self.assertRaises(ValueError):
            feed.collect(spec, dt.date(2027, 3, 1), lambda *args: self.fail("overdue source requested"))

    def test_same_movement_consolidated_but_opposing_heading_retained(self):
        rows = [
            dict(
                id=str(i), node=1, status="confirmed", lat=40, lon=-80, heading=h, expires="2027-01-01"
            )
            for i, h in enumerate((90, 270, 90, None, None))
        ]
        feed.collapse_repeats(rows)
        self.assertEqual([r.get("sameAs") for r in rows], [None, None, "0", None, "3"])
        self.assertNotIn("lat", rows[2])

    def test_exact_place_vertex_only(self):
        def edge(name, eid, x):
            row = dict(
                ROADFLG=b"Y",
                FULLNAME=name,
                MTFCC=b"S1400",
                DECKEDROAD=b"N",
                TLID=eid,
                TNIDF=100 + eid,
                TNIDT=3,
            )
            geom = struct.pack("<I4dIII4d", 3, 0, 0, 0, 0, 1, 2, 0, -75.001, 40.0, x, 40.0)
            return row, {f: f for f in row}, geom

        rings = [[(-76.0, 39.0), (-75.0, 39.0), (-75.0, 40.0), (-76.0, 40.0), (-76.0, 39.0)]]
        for x, policy, expected in (
            (-75.0, True, True),
            (-75.0, False, False),
            (-74.999999, True, False),
        ):
            with patch.object(roads, "tiger", return_value=[edge(b"Elm", 1, x), edge(b"Maple", 2, x)]):
                data = roads.junctions(
                    "", b"", {"ELM", "MAPLE"}, [39, -76, 41, -74], rings, place_boundary=policy
                )
                self.assertEqual(bool(data), expected)


if __name__ == "__main__":
    unittest.main()
