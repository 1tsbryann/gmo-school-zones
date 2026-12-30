"""Public, synthetic geometry. No network access or PDF files needed."""

import copy
import datetime as dt
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from florida import feed
from florida import monitor_fl as monitor
from florida import tables_fl as tables
from florida import topology as geo

DAY = dt.date(2026, 12, 30)
BOX = [[[(-81, 26), (-79, 26), (-79, 28), (-81, 28), (-81, 26)]]]


def roads():
    n = geo.Roads()
    for a, b, end, name in [
        (2, 102, (-80.001, 27), "Bay Rd"),
        (3, 103, (-79.999, 27), "Bay Rd"),
        (4, 104, (-80, 27.001), "First Ave"),
        (5, 105, (-80, 26.999), "First Ave"),
    ]:
        n.add("S1400", 1, a, name, b, [(-80, 27), end])
    return n


def parse_pdf(key, text):
    with patch.object(tables, "pdf_text", return_value=text):
        return tables.parse(key, b"fixture")


class Tables(unittest.TestCase):
    def test_agency_formats(self):
        page = b"""City conducts Camera Photo and Video Red Light Enforcement
          Direction of Travel <table class="locations"><tr><td>Bay Rd &amp; First Ave</td><td>East</td></tr></table>
          Important Violation Information"""
        self.assertEqual(90, tables.parse("mb", page)[0].angle)
        for broken in [
            page.replace(b"East", b"Planned East"),
            page.replace(b"Bay Rd", b"School Speed"),
            page.replace(b"Direction of Travel", b"Heading"),
            page + page,
        ]:
            with self.assertRaises((ValueError, KeyError)):
                tables.parse("mb", broken)
        numbered = b"""The intersections with camera installations are listed below.
          Each intersection is marked clearly with signs. 1. Eastbound Bay Road at First Avenue
          2. Southbound First Avenue at Bay Road QUESTIONS:"""
        self.assertEqual(2, len(tables.parse("tampa", numbered)))
        with self.assertRaises(ValueError):
            tables.parse("tampa", numbered.replace(b" 2. ", b" 3. "))

    def test_corridor_scope_and_direction(self):
        part = """<p>Automated safety photo-enforcement systems have been installed at the following
        intersections along Main Parkway (US 10):</p><ul><li>8th Street</li><li>11th Avenue</li>
        <li>20th Court&amp;</li></ul><p>The safety cameras monitor westbound traffic.
        The cameras capture data on entry after the signal turns red. Police review each case.</p>"""
        aliases = {"Main Parkway (US 10)": "Bay Rd"}
        rows = list(tables.corridor(part, aliases))
        self.assertEqual(["Bay Rd"] * 3, [r.street for r in rows])
        self.assertEqual([270] * 3, [r.angle for r in rows])
        self.assertEqual([False, False, True], [r.restricted for r in rows])
        for altered in (
            part.replace("westbound", "both directions"),
            part.replace("US 10", "US 11"),
            part.replace("8th Street", "8th Street - planned"),
            part.replace("Police", "Program suspended. Police"),
            part.replace("installed", "proposed"),
            part.replace("</ul>", "</ul> Extra Road"),
        ):
            with self.assertRaises(ValueError):
                list(tables.corridor(altered, aliases))

    def test_corridor_seed_and_prior_source_separation(self):
        data = feed.build()
        roster = [r for r in data["records"] if r["source"] == "fl-pcpd"]
        annual = {r["id"]: r["node"] for r in data["records"] if r["source"] == "fl-state-pinecrest"}
        self.assertEqual(7, len(annual))
        self.assertEqual(1, sum(r["status"] == "held" for r in roster))
        paths = [r for r in roster if r["status"] == "confirmed"]
        self.assertEqual(5, len({r["node"] for r in paths}))
        for r in paths:
            self.assertEqual(annual[r["survey"]], r["node"])
            self.assertEqual(0, r["declared"])
            self.assertLess(geo.angle(0, r["heading"]), 28)
        self.assertEqual(["planned"], [r["status"] for r in data["records"] if r["source"] == "fl-pc"])

    def test_pdf_grammar_and_controls(self):
        text = """Orange County Red Light Camera & Intersection Information Table
GPS Coordinates
Turn off Date Direction Street Cross Street
OC10  5/10/2022  Present  NB   Hope Road (LHT)   Bay Street    28.5 -81.3
OC11  4/1/2015  6/1/2025  EB  Bay Street    Hope Road  28.5  -81.3"""
        rows = parse_pdf("oc", text)
        self.assertTrue(rows[0].restricted)
        self.assertEqual("2025-06-01", rows[1].end)
        for invalid in (
            text + "\nextra",
            text.replace("4/1/2015", "7/1/2025"),
            text.replace("-81.3", "-72.1"),
            text.replace("OC11", "OC10"),
            text.replace("Present", "Warning"),
        ):
            with self.assertRaises(ValueError):
                parse_pdf("oc", invalid)
        other = """Osceola County - Red Light Camera Intersections
 Camera # Direction Street Cross Street
 1   Northbound  8th Ave  Bay Road
 2   Westbound   Bay Road (LHT)    8th Ave
 05/2026"""
        self.assertEqual([False, True], [r.restricted for r in parse_pdf("osc", other)])
        with self.assertRaises(ValueError):
            tables.pdf_text(b"denied")

    def test_direction_and_community_limits(self):
        n = roads()
        self.assertEqual(90, n.locate("Bay Road", "First Avenue", 90, BOX)["heading"])
        self.assertEqual(270, n.locate("Bay Rd", "First Ave", 270, BOX)["heading"])
        self.assertIsNone(n.locate("First Ave", "Bay Road", 270, BOX))
        self.assertIsNone(n.locate("Bay Rd", "First Ave", 90, [], None))
        self.assertIsNone(n.locate("Bay Rd", "First Ave", 90, BOX, (-80.1, 27.3)))
        self.assertTrue(geo.conflict("S. Grove Ave", "North Grove Avenue"))
        n.add("S1630", 1, 9, "Ramp", 106, [(-80, 27), (-80, 27.1)])
        self.assertIsNone(n.locate("Bay Rd", "First Ave", 90, BOX))

    def test_numbered_street_qualifiers(self):
        n = roads()
        n.add("S1400", 1, 6, "NE 21st St", 106, [(-80, 27), (-80.001, 27.0001)])
        self.assertTrue(n.locate("Bay Rd", "21 Street", 90, BOX))
        self.assertIsNone(n.locate("Bay Rd", "NW 21st Street", 90, BOX))
        self.assertEqual(geo.road("N Southview Road"), geo.road("North South View Rd"))
        self.assertTrue(geo.conflict("W 21st St", "21st St"))
        n.add("S1400", 7, 8, "Bay Road", 110, [(-80.01, 27), (-80.011, 27)])
        n.add("S1400", 7, 9, "NW 21st St", 111, [(-80.01, 27), (-80.01, 27.001)])
        self.assertIsNone(n.locate("Bay Rd", "21 Street", 90, BOX))

    def test_parallel_splits_branches_stacked_and_bends(self):
        n = roads()
        n.add("S1200", 1, 6, "Bay Rd", 107, [(-80, 27), (-80.001, 27.0001)])
        self.assertIsNone(n.locate("Bay Rd", "First Ave", 90))
        n = roads()
        n.add("S1400", 7, 8, "Bay Road", 110, [(-80.01, 27), (-80.011, 27)])
        n.add("S1400", 7, 9, "First Ave", 111, [(-80.01, 27), (-80.01, 27.001)])
        self.assertIsNone(n.locate("Bay Rd", "First Ave", 90))
        n = geo.Roads()
        n.add("S1400", 1, 2, "Bay Road", 110, [(-80, 27), (-80.001, 27)])
        n.add("S1400", 3, 4, "First Ave", 111, [(-80, 27), (-80, 27.001)])
        self.assertIsNone(n.locate("Bay Rd", "First Ave", 90))
        n = geo.Roads()
        n.add("S1200", 1, 2, "Main Road", 103, [(-80, 27), (-80.001, 26.99947)])
        self.assertIsNotNone(n.path(1, "Main Rd", 90))
        self.assertIsNone(n.path(1, "Main Rd", 270))
        n = geo.Roads()
        n.add("S1200", 1, 2, "Main Road", 103, [(-80, 27), (-80.001, 26.9999), (-80.002, 26.99895)])
        self.assertIsNone(n.path(1, "Main Rd", 90))

    def test_midblock_requires_two_agreeing_points_and_one_straight_span(self):
        n = geo.Roads()
        line = [(-80.002, 27), (-79.998, 27)]
        n.add("S1200", 1, 2, "Bay Rd", 101, line)
        self.assertIsNone(geo.midpoint_control(n, "Bay Rd", (-80.001, 27), (-80, 27)))
        p = geo.midpoint_control(n, "Bay Rd", (-80, 27), (-80.00002, 27))
        self.assertEqual((-80, 27, 101), (p["lon"], p["lat"], p["midpointEdge"]))
        self.assertNotIn("heading", p)
        n.add("S1200", 3, 4, "Bay Rd", 102, line)
        self.assertIsNone(geo.midpoint_control(n, "Bay Rd", (-80, 27), (-80, 27)))

    def test_incremental_addition_followup_and_failure(self):
        s = dict(id="fl-mb", reviewRows=1, date="2026-12-20")
        x = tables.Observation("Old Rd", "Previous Ave", 0)
        y = tables.Observation("Bay Road", "First Avenue", 90)
        records = [dict(id="existing", receipt=x.fingerprint(), status="confirmed", node=11, heading=0)]

        def loader(k, add):
            return (roads(), BOX)

        self.assertTrue(monitor.delta("mb", s, records, [x, y], DAY, loader))
        self.assertEqual(["confirmed", "confirmed"], [r["status"] for r in records])
        self.assertEqual(["2027-03-20", "2027-03-30"], [r["expires"] for r in records])
        old = copy.deepcopy(records)
        self.assertFalse(monitor.delta("mb", s, records, [y, x], DAY + dt.timedelta(days=4), None))
        self.assertEqual(old, records)
        with self.assertRaises(ValueError):
            monitor.delta("mb", s, records, [y], DAY, None)
        with self.assertRaises(ValueError):
            monitor.delta("mb", s, records, [x, y, y], DAY, None)
        extra = tables.Observation("Bay Rd", "First Ave", 90)
        self.assertTrue(monitor.delta("mb", s, records, [x, y, extra], DAY, loader))
        self.assertEqual("excluded", records[-1]["status"])

    def test_withdrawal_without_refreshing_neighbors(self):
        s = dict(id="fl-oc", date="2026-12-01", reviewRows=1)
        e = tables.Observation(
            "Bay Rd", "First Ave", 90, "OC1", (-81.45, 28.72), "2026-12-14", "2025-01-03"
        )
        records = [
            dict(id="OC1", receipt=e.fingerprint(), status="confirmed", node=10, heading=90, approach=[])
        ]
        self.assertTrue(monitor.delta("oc", s, records, [e], DAY, None))
        self.assertEqual("retired", records[0]["status"])
        self.assertNotIn("approach", records[0])
        self.assertFalse(monitor.delta("oc", s, records, [e], DAY, None))

    def test_publisher_groups_and_relocation(self):
        data = feed.build()
        groups = {feed.group_for(s["id"]) for s in data["sources"]}
        self.assertEqual(feed.DYNAMIC | {"fl-state", "fl-manual"}, groups)
        self.assertEqual(sum(len(feed.build(only=k)["records"]) for k in groups), len(data["records"]))
        self.assertEqual(
            sum(r["source"] == "fl-mb" and r["status"] == "confirmed" for r in data["records"]), 9
        )
        moved = [
            r["status"]
            for r in data["records"]
            if r["source"] == "fl-nmb"
            and r["id"] == "NB08"
            or r["source"] == "fl-state-north-miami-beach"
            and "172nd" in r.get("label", "")
        ]
        self.assertEqual(["held", "pending"], sorted(moved))
        with self.assertRaises(ValueError):
            feed.build(only="unapproved")
        requested = []

        def fail(url):
            requested.append(url)
            raise ValueError("unavailable")

        with self.assertRaises(ValueError):
            feed.refresh(data, fail, only="fl-tampa")
        self.assertEqual(["https://www.tampa.gov/police/info/stop-on-red-tampa"], requested)
