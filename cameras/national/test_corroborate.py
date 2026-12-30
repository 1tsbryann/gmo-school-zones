"""Secondary joins must never rescue a proposal, ambiguous heading or nearby crossing."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corroborate as c
import feed


class Rosters(unittest.TestCase):
    def test_vendor_scope_and_integrity(self):
        page = b"""Red-Light Camera Enforcement Program
    Verra Mobility                      Elovate
  Elm Street & Park Avenue      West 22nd Street & Oak Drive

 Data concerning individual intersections
 Appendix B
 Not Accepted Road & Proposed Street
"""
        with patch.object(c, "_run", return_value=page):
            rows = c.assignments(b"", 2)
            self.assertEqual(c.corroboration("22nd @ Oak", rows), ("W 22 ST", "OAK DR"))
            self.assertEqual(c.corroboration("Park Ave & Elm", rows), ("PARK AVE", "ELM ST"))
            self.assertIsNone(c.corroboration("East 22nd St @ Oak", rows))
            self.assertIsNone(c.corroboration("Not Accepted Road @ Proposed Street", rows))
            self.assertIsNone(c.corroboration("Elm / Oak @ Park", rows))
            rows.add(("E 22 ST", "OAK DR"))
            self.assertIsNone(c.corroboration("22nd @ Oak", rows))
            with self.assertRaises(ValueError):
                c.assignments(b"", 3)
        for broken in (
            page.split(b" Data")[0],
            page.replace(b"Elovate", b"Proposed"),
            page.replace(b"West 22nd Street & Oak Drive", b"Park Avenue & Elm Street"),
        ):
            with patch.object(c, "_run", return_value=broken), self.assertRaises(ValueError):
                c.assignments(b"", 2)

    def test_live_section_required_and_reviewed_report_pinned(self):
        raw = "Red Light Camera Locations" + "".join(f"<li>Oak @ {i} St</li>" for i in range(30))
        with self.assertRaises(ValueError):
            feed.phila_list(raw)
        src = dict(url="local", context="local", report="local", reportSha256="0" * 64)
        with (
            patch.object(
                feed, "get", side_effect=[(raw + "Interactive Map").encode(), b"", b"changed"]
            ),
            patch.object(feed, "nodes", return_value={}),
        ):
            with self.assertRaisesRegex(ValueError, "receipt changed"):
                list(feed.phila(src))

    def test_duplicate_and_contradictory_short_forms(self):
        index = road_index("W OAK RD", "PINE ST")
        index["OAK", "PINE"] = dict(index["W OAK RD", "PINE ST"])

        def recover(existing):
            with (
                patch.object(c, "alternative_names", return_value={}),
                patch.object(c, "junctions", return_value=index),
            ):
                return c.recover(["Oak @ Pine"], {("W OAK RD", "PINE ST")}, [], (), (), existing)

        self.assertIn("Oak @ Pine", recover({}))
        self.assertFalse(recover({"old": (-75.0, 40.0)}))
        index["OAK", "PINE"][12] = index["OAK", "PINE"][11]
        self.assertFalse(recover({}))

    def test_seed_receipts_and_coverage_separation(self):
        for spec in json.loads((feed.HERE / "sources.json").read_text()):
            if "alternateNames" not in spec:
                continue
            result = feed.run(spec, False)
            src = result["sources"][0]
            self.assertRegex(src["nameReceipt"], "^[0-9a-f]{64}$")
            checked = [r for r in result["records"] if r.get("check")]
            self.assertEqual(len(checked), src["recovered"])
            for r in checked:
                self.assertEqual((r["status"], r["precision"]), ("confirmed", "intersection"))
                self.assertLessEqual(r["spreadMeters"], 35)
                if r["check"] == "agency-roster-tiger":
                    self.assertIsNone(r["heading"])
                if "centerEdge" in r:
                    self.assertEqual(len(set(r["nodes"])), 4)


def road_index(first, second, node=11, edge=1):
    sides = ([(edge, 0)], [(21, 90)])
    return {(first, second): {node: ((-75.0, 40.0), {(first, second): sides})}}


class NumberedRoads(unittest.TestCase):
    def test_number_must_be_on_the_named_edge(self):
        terms = c.route_terms("Main Rd (Route 99) at Park Ave")
        index = road_index("MAIN RD", "PARK AVE")
        self.assertIsNone(c.route_match(index, terms, 0))
        index.update(road_index("US HWY 99", "PARK AVE", edge=7))
        self.assertIsNone(c.route_match(index, terms, 0))
        index.update(road_index("US HWY 99", "PARK AVE"))
        self.assertEqual(c.route_match(index, terms, 0)["routeNames"], ["US HWY 99"])
        self.assertIsNone(c.route_match(index, terms, 90))
        index.update(road_index("STATE HWY 99", "PARK AVE"))
        self.assertIsNone(c.route_match(index, terms, 0))

    def test_all_split_street_names_required(self):
        terms = c.route_terms("Main Rd (Route 99) at Park Ave/Hill St")
        index = road_index("MAIN RD", "PARK AVE") | road_index("US HWY 99", "PARK AVE")
        self.assertIsNone(c.route_match(index, terms, None))
        for node in (11, 12):
            for name in ("MAIN RD", "US HWY 99"):
                index.update(road_index(name, "HILL ST", node=node))
            self.assertEqual(bool(c.route_match(index, terms, None)), node == 11)
        for text in (
            "Oak St @ SB US 1",
            "Main Rd (Route 99) at Park Ave ramp",
            "Main Rd (Route 99)/Elm St at Park Ave",
            "Main Rd (Route 99) @ Hill St (turn only)",
        ):
            self.assertIsNone(c.route_terms(text))

    def test_bare_number_needs_reciprocal_confirmation(self):
        index = road_index("STATE HWY 3", "ELM ST") | road_index("ELM ST", "STATE HWY 3")
        first = ("Rte 3 @ Elm St", 0, "confirmed")

        def join(second):
            with (
                patch.object(c, "alternative_names", return_value={}),
                patch.object(c, "junctions", return_value=index),
            ):
                return c.routes([first, second], [], (), (), [])

        self.assertFalse(join(("Elm St @ Rte 3", 0, "planned")))
        self.assertEqual(len(join(("Elm St @ Rte 3", 0, "confirmed"))), 2)
        index.update(road_index("US HWY 3", "ELM ST"))
        self.assertFalse(join(("Elm St @ Rte 3", 0, "confirmed")))


class DividedRoads(unittest.TestCase):
    def chain(self, step=19):
        return {
            i: (
                (-75.0, 40.0 + i * step / 111195),
                {
                    ("PINE ST", "OAK RD"): (
                        [(100 + i, 0), (101 + i, 180)],
                        [(201 + 2 * i, 90), (202 + 2 * i, 270)],
                    )
                },
            )
            for i in range(4)
        }

    def test_compact_carriageways_only(self):
        nodes = self.chain()
        center = c.chain_center(nodes, 0)
        self.assertEqual(center["centerEdge"], 102)
        self.assertLess(center["spreadMeters"], 29)
        self.assertIsNone(c.chain_center(nodes, 1))
        self.assertIsNone(c.chain_center(self.chain(24), 0))
        for replacement in ((109, 0), (102, 58), (102, 180), (102, None)):
            nodes = self.chain()
            nodes[2][1]["PINE ST", "OAK RD"][0][0] = replacement
            self.assertIsNone(c.chain_center(nodes, 0))
        nodes = self.chain()
        nodes[2][1]["PINE ST", "OAK RD"][1][0] = (201, 90)
        self.assertIsNone(c.chain_center(nodes, 0))

    def test_no_interpolation_off_a_bent_segment(self):
        cases = {"one": c.chain_center(self.chain(), 0), "two": {"node": 15}}
        with (
            patch.object(c, "tiger", return_value=[(b"102", {"TLID": slice(None)}, None)]),
            patch.object(c, "geometry", return_value=([], bytes(48))),
        ):
            c.validate_centers((), cases)
        self.assertEqual(cases, {"two": {"node": 15}})
