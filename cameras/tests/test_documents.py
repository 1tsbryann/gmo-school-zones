import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import documents as d
import review
from redline import date

HOST = "demo.gov"
ROOT = "https://" + HOST
URL = ROOT + "/red-light-camera-program"
TODAY = 20817
ROBOTS = ROOT + "/robots.txt"
CHILD = ROOT + "/docs/7"
HTML = b"""<html><h1>Red light camera intersections</h1><p>Larch Road and River Avenue</p>
<a href="/docs/7">Camera Locations</a><a href="https://untrusted.org/red-light.pdf">red light cameras</a>
<a href="/hidden?uid=private">Red light cameras</a><a href="/offer">Pay red light fines</a></html>"""
META = dict(state="FL", agency="Example", origin="discovered", ids=[])


class Reader:
    def __init__(self):
        self.history = []
        self.rows = {
            ROBOTS: b"User-agent: *\nAllow: /",
            URL: HTML,
            CHILD: b"<html><h1>Red light camera intersections</h1><p>River Ave & Larch Rd</p></html>",
        }

    def __call__(self, u):
        self.history.append(u)
        v = self.rows[u]
        if isinstance(v, Exception):
            raise v
        return v, u


def collect(reader, old=None, offset=0):
    def visitor(host, targets, day, deadline, skip):
        return d.visit(host, targets, day, deadline, reader, skip)

    return d.scan({}, old or {}, [], TODAY + offset, visitor=visitor, items={URL: META})


class Documents(unittest.TestCase):
    def test_child_hold_survives_a_missing_parent_and_rotation(self):
        rr = Reader()
        rr.rows[CHILD] = HTTPError(CHILD, 403, "", None, None)
        old = collect(rr)
        held = d.scan({}, old, [], TODAY + 63, items={})
        self.assertEqual(held["checks"][CHILD]["next"], TODAY + 90)
        other = "https://other.gov/cameras"

        def check(h, targets, *a, **k):
            return {u: dict(error="Timeout") for u in targets}

        rotated = d.scan(
            {}, held, [], TODAY + 70, items={URL: META, other: META}, budget=1, visitor=check
        )
        self.assertIn(other, rotated["checks"])
        self.assertNotIn(URL, rotated["checks"])

    def test_rollback_of_published_month(self):
        import harvest

        src = dict(
            id="source",
            state="FL",
            jurisdiction="Test",
            license="public",
            unit="sites",
            url=URL,
            date=date(TODAY),
            rosterMonth="2026-03-01",
        )
        with self.assertRaisesRegex(ValueError, "source drift"):
            harvest.guard(
                dict(sources=[src], records=[]),
                dict(sources=[dict(src, rosterMonth="2026-01-01")], records=[]),
                TODAY,
            )

    def test_one_hop_policy_and_text_minimization(self):
        reader = Reader()
        first = collect(reader)
        self.assertEqual(reader.history, [ROBOTS, URL, CHILD])
        self.assertEqual(first["checks"][CHILD]["parent"], URL)
        self.assertEqual(first["checks"][URL]["rows"], first["checks"][CHILD]["rows"])
        self.assertEqual(len(first["checks"][URL]["rows"]), 1)
        self.assertNotIn("Larch", str(first))
        self.assertNotIn("private", str(first))
        self.assertEqual(collect(reader, first, 1)["attempted"], 0)
        self.assertEqual(len(reader.history), 3)

    def test_only_latest_advertised_annual_pdf_in_each_series(self):
        html = b"""
        <a href="/files/2024RLRPES_ANNUALREPORT.pdf">2024</a>
        <a href="/files/2022RLRPES_AnnualReport.pdf">2022</a>
        <a href="/files/2023RLRPES_AnnualReport.pdf">2023</a>
        <a href="/files/2025RLRPES_AnnualReport.pdf?tracking=yes">2025</a>
        <a href="/files/2026budget_AnnualReport.pdf">2026</a>
        <a href="https://external.example/files/2027RLRPES_ANNUALREPORT.pdf">2027</a>
        <a href="/files/Red-Light-Annual-Report-2024.pdf">2024</a>
        <a href="/files/Red-Light-Annual-Report-2025.pdf">2025</a>
        """
        self.assertEqual(
            d.children(html, URL),
            [ROOT + "/files/2024RLRPES_ANNUALREPORT.pdf", ROOT + "/files/Red-Light-Annual-Report-2025.pdf"],
        )

    def test_explicit_denials_and_recovery(self):
        rr = Reader()
        first = collect(rr)
        rr.rows[URL] = HTTPError(URL, 403, "", None, None)
        held = collect(rr, first, 7)
        self.assertEqual(held["checks"][URL]["error"], "403")
        self.assertEqual(held["checks"][URL]["success"], TODAY)
        self.assertEqual(held["checks"][URL]["rows"], first["checks"][URL]["rows"])
        self.assertEqual(collect(rr, held, 25)["attempted"], 0)
        rr.rows[URL] = HTML.replace(b"Larch", b"Main")
        new = collect(rr, held, 100)
        self.assertNotIn("error", new["checks"][URL])
        self.assertTrue(new["checks"][URL]["changed"])
        self.assertNotEqual(new["checks"][URL]["rows"], first["checks"][URL]["rows"])

    def test_robots_delay_redirect_and_denied_children(self):
        rr = Reader()
        rr.rows[ROBOTS] = b"User-agent: *\nDisallow: /docs/*"
        self.assertEqual(collect(rr)["checks"][CHILD]["error"], "RobotsDenied")
        self.assertNotIn(CHILD, rr.history)
        rr.rows[ROBOTS] = b"User-agent: *\nCrawl-delay: 98"
        self.assertEqual(collect(rr)["checks"][URL]["error"], "CrawlDelay")
        for u in (
            ROOT + "/%2e%2E/hidden",
            ROOT + "/private?q=ok",
            "http://demo.gov/a",
            "https://demo.gov.attacker.test/a",
            ROOT + "//login",
            ROOT + "/%252f",
        ):
            with self.assertRaises(ValueError):
                d.allowed_path(u, HOST)

    def test_prioritization_and_rotation(self):
        items = {
            f"https://s{i}.gov/red-light": dict(META, state=state, agency=agency)
            for i, (state, agency) in enumerate(
                [("MD", "County"), ("GA", "One"), ("FL", "Doral"), ("FL", "Pinecrest"), ("FL", "Tampa")]
            )
        }

        def check(h, targets, *a, **k):
            return {u: dict(error="Timeout") for u in targets}

        one = d.scan({}, {}, [], TODAY, items=items, budget=2, visitor=check)
        self.assertEqual({c["state"] for c in one["checks"].values()}, {"FL", "MD"})
        self.assertEqual(one["deferred"], 3)
        two = d.scan({}, one, [], TODAY + 1, items=items, budget=4, visitor=check)
        self.assertEqual(two["attempted"], 3)
        self.assertEqual(two["deferred"], 0)

    def test_pdf_link_without_extension_and_bad_content(self):
        rr = Reader()
        rr.rows[CHILD] = b"%PDF-1.5\nnot a real PDF"
        r = collect(rr)
        self.assertIn("error", r["checks"][CHILD])
        self.assertNotIn("error", r["checks"][URL])
        rr.rows[URL] = b'<html><a href="/red-light.pdf">Locations</a></html>'
        rr.rows[ROOT + "/red-light.pdf"] = HTML
        self.assertEqual(collect(rr)["checks"][ROOT + "/red-light.pdf"]["error"], "NotPDF")

    def test_duplicate_pair_not_a_new_location(self):
        result = collect(Reader())
        data = dict(
            issued=date(TODAY),
            sources=[dict(id="s", state="FL", jurisdiction="City of Example", date=date(TODAY))],
            records=[dict(label="River Ave & Larch Road", status="confirmed", source="s")],
            discovery=dict(documents=result),
        )
        with tempfile.TemporaryDirectory() as folder:

            def report():
                return d.write(Path(folder), data, review.table)

            summary = report()
            self.assertEqual([summary[k] for k in ("rows", "pairs", "match")], [2, 1, 1])
            data["records"][0]["expires"] = date(TODAY - 1)
            self.assertEqual(report()["match"], 0)
            self.assertNotIn("Larch", (Path(folder) / "document-locations.csv").read_text())
            self.assertEqual(len(data["records"]), 1)

    def test_exact_replay(self):
        meta = collect(Reader())["checks"][URL]
        self.assertEqual(d.replay(HTML, meta)["rows"][0]["road"], "Larch Road")
        with self.assertRaises(ValueError):
            d.replay(HTML + b" ", meta)
        with self.assertRaises(ValueError):
            d.replay(HTML, dict(meta, rows=[]))

    def test_research_failure_isolated(self):
        prior = {"checks": {"seed": {}}}
        with patch.object(d, "scan", side_effect=ValueError("remote payload")):
            with patch("builtins.print"):
                result = d.collect({}, prior, [], TODAY)
        self.assertEqual(result["checks"], prior["checks"])
        self.assertNotIn("payload", str(result))
