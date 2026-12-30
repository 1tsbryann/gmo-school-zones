"""A street match represents a reviewed record only together with its receipt and status."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from florida import feed, monitor_fl, tables_fl, topology


def divided(width=0.00016, split_branch=False):
    net = topology.Roads()
    west = (-80, 27)
    east = (-80 + width, 27)
    for a, b, road, line in (
        (1, 2, "Bay Road", [west, east]),
        (1, 3, "Bay Road", [west, (-80.002, 27)]),
        (2, 4, "Bay Road", [east, (-79.998, 27)]),
        (1, 5, "N Elm Ave", [west, (-80, 27.002)]),
        (1, 6, "N Elm Ave", [west, (-80, 26.998)]),
        (2, 7, "N Elm Ave", [east, (-80 + width, 27.002)]),
        (2, 8, "N Elm Ave", [east, (-80 + width, 26.998)]),
    ):
        net.add("S1200", a, b, road, 100 + b, line)
    if split_branch:
        net.add("S1200", 1, 9, "Bay Road", 109, [west, (-80.001, 27.0001)])
    return net


class Divided(unittest.TestCase):
    def test_first_crossing_only_and_no_parallel_inbound(self):
        net = divided()
        for az, node in ((90, 1), (270, 2)):
            movement = tables_fl.Observation("Elm Avenue", "Bay Road", az)
            self.assertIsNone(net.locate("Bay Road", "Elm Avenue", az))
            point = monitor_fl.locate("hcso", movement, net, None)
            self.assertEqual((node, az), (point["node"], point["heading"]))
            self.assertEqual("first-divided-crossing", point["method"])
            self.assertNotIn(102, point["edges"])
        for az in (0, 180):
            movement = tables_fl.Observation("Elm Avenue", "Bay Road", az)
            self.assertIsNone(monitor_fl.locate("hcso", movement, net, None))

    def test_unsafe_or_unproven_divided_crossing(self):
        args = "Bay Road", "Elm Avenue", 90
        for net in (divided(0.00001), divided(0.00028), divided(split_branch=True)):
            self.assertIsNone(net.divided_crossing(*args))
        net = divided()
        self.assertIsNone(net.divided_crossing(*args, bounds=[]))
        self.assertIsNone(net.divided_crossing(*args, anchor=(-80.1, 27)))
        self.assertIsNone(net.divided_crossing("Bay Road", "S Elm Ave", 90))
        net.unsafe.add(2)
        self.assertIsNone(net.divided_crossing(*args))
        net = divided()
        net.graph[1].pop()
        self.assertIsNone(net.divided_crossing(*args))
        net = divided()
        net.graph[2][0][3][1] = (-80, 27.00015)
        self.assertIsNone(net.divided_crossing(*args))

    def test_opposing_quadrants_and_withdrawals_stay_out(self):
        net = divided()
        for retired in (dict(end="2018"), dict(restricted=True)):
            e = tables_fl.Observation("Bay Road", "Elm Avenue", 90, **retired)
            self.assertIsNone(monitor_fl.locate("hcso", e, net, None))
        edge = net.graph[2][-1]
        net.graph[2][-1] = (*edge[:-1], "S Elm Ave")
        self.assertIsNone(net.divided_crossing("Bay Road", "Elm Avenue", 90))

    def test_release_identifies_two_paths_at_one_site(self):
        rows = [r for r in feed.build()["records"] if r.get("method") == "first-divided-crossing"]
        self.assertEqual(2, len(rows))
        self.assertEqual({90, 270}, {r["heading"] for r in rows})
        self.assertEqual(2, len({r["receipt"] for r in rows}))
        self.assertLess(topology.distance(*[(r["lon"], r["lat"]) for r in rows]), 25)


class Link(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.urls = {v: k for k, v in tables_fl._review_urls().items()}

    def test_exact_publisher_and_direction(self):
        url = self.urls["mb"]
        page = b"""City conducts Camera Photo and Video Red Light Enforcement
        Direction of Travel <table class="locations"><tr><td>Bay Rd &amp; Pine Ave</td><td>East</td></tr></table>
        Important Violation Information"""
        expected = tables_fl.Observation("Bay Rd", "Pine Ave", 90)
        links = tables_fl.review_pairs(url, page)
        self.assertEqual([("fl-mb", "Bay Rd", "Pine Ave", "EB", expected.fingerprint())], links)
        for invalid in (url + "/", url + "?x", url.replace("https:", "http:"), self.urls["pcpd"]):
            self.assertFalse(tables_fl.review_pairs(invalid, page))
        self.assertFalse(tables_fl.review_pairs(url, page.replace(b"East", b"Unknown")))
        self.assertNotEqual(links, tables_fl.review_pairs(url, page.replace(b"East", b"West")))

    def test_corridor_heading_and_receipt_alias(self):
        header = b"Red Light Camera Safety Program</h1>"
        page = (
            header
            + b"""<p>Automated safety photo-enforcement systems have been installed at the following
        intersections along Main Parkway (US 10):</p><ul><li>8th Street</li>
        <li>20th Court&amp;</li></ul><p>The safety cameras monitor westbound traffic.
        The cameras capture data on entry after the signal turns red. Police review each case.</p>
        Frequently Asked Questions</h2>"""
        )
        with patch.dict(tables_fl.CORRIDORS, {"pcpd": {"Main Parkway (US 10)": "Bay Rd"}}):
            links = tables_fl.review_pairs(self.urls["pcpd"], page)
            expected = tables_fl.Observation("Bay Rd", "8th Street", 270)
            self.assertEqual(
                ("fl-pcpd", "Main Parkway", "8th Street", "WB", expected.fingerprint()), links[0]
            )
            expected = tables_fl.Observation("Bay Rd", "20th Court", 270, restricted=True)
            self.assertEqual(expected.fingerprint(), links[1][-1])

    def test_date_included_when_retirement_receipt_matches(self):
        url = self.urls["oc"]
        header = b"Orange County Red Light Camera & Intersection Information Table\nGPS Coordinates Turn off Date\n"
        body = header + b"OC10   4/1/2014   Present   EB   Bay Rd/CR 94  Pine Ave  28.51  -81.3\n"
        data = b"%PDF-1.6\nfixture\n%%EOF"
        with patch("document_text._run", return_value=body) as poppler:
            current = tables_fl.review_pairs(url, data, include_ended=True)
            self.assertEqual(("fl-oc", "Bay Rd", "Pine Ave", "EB"), current[0][:4])
            self.assertEqual("", current[0][-1])
            for end in ("2018", "2020-03-14"):
                poppler.return_value = body.replace(
                    b"Present", b"2018" if end == "2018" else b"3/14/2020"
                )
                self.assertFalse(tables_fl.review_pairs(url, data))
                retired = tables_fl.review_pairs(url, data, include_ended=True)
                self.assertEqual(current[0][:-1], retired[0][:-1])
                self.assertEqual(end, retired[0][-1])
            poppler.return_value = b"malformed"
            self.assertFalse(tables_fl.review_pairs(url, data, include_ended=True))


if __name__ == "__main__":
    unittest.main()
