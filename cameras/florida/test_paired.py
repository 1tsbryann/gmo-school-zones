"""Synthetic police lists, direction columns, ambiguous geography and review boundaries."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from florida import feed
from florida import paired_fl as pair
from florida import tables_fl as tables
from florida import topology as geo

PAGE = b"""<h3>CURRENT LOCATIONS</h3>
<p>The City Commission has approved the placement of additional Red Light Cameras at the following intersections.</p>
<ul><li>NB/SB Ocean Avenue at E. Bay Road</li></ul>"""
DOCUMENT = """RED LIGHT INFRACTIONS
           Intersection Location          Direction

           Ocean Ave.   at     E.        Northbound
           Bay Rd.

CODING: Words underlined are additions
\f           Ocean Ave.   at     E.        Southbound
           Bay Rd.

The above specified list of Intersection Locations may be amended.
"""
FAQ = b"""An automatic camera monitoring a traffic signal after the light is red.
<button>Where are the cameras located?</button>
<ul><li>North and Southbound Ocean Avenue at East Bay Road</li>
<li>Westbound and Southbound Ocean Avenue at East Bay Road Extension</li></ul>
<span>Police Department - Intersection Safety Camera Program</span>"""
BOX = [[[(-81, 26), (-79, 26), (-79, 28), (-81, 28), (-81, 26)]]]


def network():
    n = geo.Roads()
    # One through road with two adjacent T-intersections on the same side.
    for a, b, name, coords in (
        (1, 2, "Ocean Avenue", [(-80, 27), (-80, 27.00015)]),
        (1, 3, "Ocean Avenue", [(-80, 27), (-80, 26.998)]),
        (2, 4, "Ocean Avenue", [(-80, 27.00015), (-80, 27.002)]),
        (1, 5, "E Bay Road", [(-80, 27), (-79.999, 27)]),
        (2, 6, "E Bay Road", [(-80, 27.00015), (-79.999, 27.00015)]),
    ):
        n.add("S1400", a, b, name, 100 + b, coords)
    return n


class Paired(unittest.TestCase):
    def test_wrapped_legs_and_explicit_deletion(self):
        with patch.object(tables, "pdf_text", side_effect=lambda arg: arg):
            receipt, rows = pair.paired(PAGE, DOCUMENT, DOCUMENT)
            self.assertEqual([0, 180], [r.angle for r in rows])
            self.assertEqual(receipt["web"], receipt["ordinance"])
            for bad in (
                DOCUMENT.replace("E.", "W."),
                DOCUMENT.replace("Northbound", "Southbound"),
                DOCUMENT.replace("Northbound", "Northeast"),
                DOCUMENT.replace("Bay Rd.", "Closed Bay Road"),
                DOCUMENT.replace("RED LIGHT INFRACTIONS", "SPEED ENFORCEMENT"),
                DOCUMENT + DOCUMENT,
            ):
                with self.assertRaises(ValueError):
                    pair.paired(PAGE, DOCUMENT, bad)

    def test_changes_outside_the_cohort_require_review(self):
        extra = PAGE.replace(b"</ul>", b"<li>WB First Street at Maple Lane</li></ul>")
        with patch.object(tables, "pdf_text", side_effect=lambda arg: arg):
            receipt, rows = pair.paired(PAGE, DOCUMENT, DOCUMENT)
            links = {"web": PAGE, "previous": DOCUMENT, "current": DOCUMENT}
            source = dict(url="web", priorList="previous", laterList="current", pairedReceipt=receipt)
            records = [{"paired": r.fingerprint()} for r in rows]
            self.assertEqual(rows, pair.check(source, records, links.get))
            links["web"] = extra
            with self.assertRaisesRegex(ValueError, "review"):
                pair.check(source, records, links.get)

    def test_exact_two_cut_through_points(self):
        net = network()
        for az, node in ((0, 1), (180, 2)):
            e = tables.Observation("Ocean Avenue", "East Bay Road", az)
            self.assertIsNone(net.locate(e.street, e.cross, az, BOX))
            point = pair.first_crossing(net, BOX, e)
            self.assertEqual((node, az), (point["node"], point["heading"]))
            self.assertNotIn(102, point["edges"])
        self.assertIsNone(pair.first_crossing(net, None, e))
        net.unsafe.add(1)
        self.assertIsNone(pair.first_crossing(net, BOX, e))
        net = network()
        net.add("S1400", 1, 7, "Ocean Ave", 107, [(-80, 27), (-80.001, 26.998)])
        self.assertIsNone(pair.first_crossing(net, BOX, e))

    def test_faq_does_not_guess_grouped_and_angular_movements(self):
        rows = tables.parse("av", FAQ)
        self.assertEqual([0, 180, 270, 180], [r.angle for r in rows])
        self.assertEqual([False, False, True, True], [r.restricted for r in rows])
        for other in (
            FAQ.replace(b"North", b"South"),
            FAQ.replace(b"Ocean", b"Proposed"),
            FAQ.replace(b"Ocean", b"Former Ocean"),
            FAQ.replace(b"light is red", b"speed exceeded"),
            FAQ.replace(b"</ul>", b"<p>Retired last month</p></ul>"),
            FAQ + FAQ,
        ):
            with self.assertRaises(ValueError):
                tables.parse("av", other)

    def test_robots_denial_and_unregistered_locations(self):
        url = "https://police.example.gov/agency"
        with (
            patch("discover.civic_fetch") as factory,
            patch("discover.crawl_rules") as rules,
            patch("discover.permitted_by", return_value=False),
        ):
            read = feed.vetted_reader({url})
            with self.assertRaises(ValueError):
                read(url + "?test=1")
            rules.return_value = ("https://police.example.gov", object(), 5)
            with self.assertRaisesRegex(ValueError, "access rules"):
                read(url)
            factory.return_value.assert_not_called()

    def test_no_expansion_of_directionless_evidence(self):
        data = feed.build()
        rows = [r for r in data["records"] if "paired" in r]
        self.assertEqual(4, len(rows))
        self.assertEqual(4, len({r["paired"] for r in rows}))
        self.assertEqual({0, 180}, {r["declared"] for r in rows})
        unheaded = next(r for r in data["records"] if r["id"] == "25289595")
        self.assertEqual("confirmed", unheaded["status"])
        self.assertFalse({"heading", "approach", "declared"} & unheaded.keys())


if __name__ == "__main__":
    unittest.main()
