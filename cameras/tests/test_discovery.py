import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discover as d
import geography as g
import harvest
import join
import redline as r
import review
import test_channel


class SearchTests(unittest.TestCase):
    def test_pagination(self):
        def get(url):
            i = int(parse_qs(urlsplit(url).query)["start"][0])
            return r.encode(
                dict(
                    start=i,
                    total=101,
                    nextStart=101 if i == 1 else -1,
                    results=[
                        dict(
                            id="%032x" % n,
                            modified=n,
                            title="Intersection safety cameras",
                            type="Feature Service",
                        )
                        for n in range(i, 101 if i == 1 else 102)
                    ],
                )
            )

        self.assertEqual(len(d.arcgis(get)), 101)

        def loop(url):
            return r.encode(dict(json.loads(get(url)), nextStart=1))

        old = {"catalog": {"key": [1, "mixed", "Map"]}}
        held = d.catalog(d.arcgis, old, 20817, loop)
        self.assertEqual(held["catalog"], old["catalog"])
        self.assertIn("error", held)
        self.assertEqual(d.catalog(d.arcgis, held, 20818, None), held)

    def test_socrata_metadata(self):
        def get(url):
            return r.encode(
                dict(
                    resultSetSize=1,
                    results=[
                        dict(
                            resource=dict(id="abcd-9999", type="dataset", name="Red light cameras"),
                            metadata=dict(domain="demo.gov"),
                        )
                    ],
                )
            )

        items = d.socrata(get)
        self.assertEqual(list(items), ["demo.gov/abcd-9999"])
        self.assertEqual(items["demo.gov/abcd-9999"][1], "inventory")
        self.assertNotEqual(d.rank("Future red light cameras"), "inventory")
        self.assertNotEqual(d.rank("ALPR red light camera research"), "inventory")
        self.assertEqual(d.rank("Red light violations"), "report")

    def test_skip_unrelated_public_records_and_recheck_retained_leads(self):
        urls = [
            "https://demo.gov/" + suffix
            for suffix in (
                "news/Body-Camera-Footage",
                "dashcam-safety-camera",
                "photo-enforced-parking-citations",
                "photo-enforced-speeding-citations",
                "bus-lane-enforcement",
                "body-worn-camera-archive",
            )
        ]
        for url in urls:
            self.assertEqual(d.rank(url), "other")
        self.assertEqual(d.rank("red-light citations and speeding tickets"), "report")
        keep = "https://demo.gov/red-light-camera-locations"
        links = dict.fromkeys(urls + [keep], 20817)
        civic = {
            "owners": {"demo.gov": ["FL", "Example"]},
            "checks": {"demo.gov": {"checked": 20817, "links": links}},
        }
        self.assertEqual([r[5] for r in review.catalog_rows({"discovery": {"civic": civic}})], [keep])

    def test_no_offsite_requests_or_private_registry_fields(self):
        sample = b"Domain name,Domain type,Organization name,City,State,Security contact email\nexample.gov,City,City of Atlantis,Atlantis,FL,test@invalid\nwrong.gov.evil,City,City of Atlantis,Atlantis,FL,x\n"
        self.assertEqual(d.agencies(sample), {"example.gov": ["FL", "City of Atlantis"]})
        for url in (
            "http://www.example.gov/x",
            "https://www.example.gov.evil/a",
            "https://example.gov@evil.gov/x",
            "https://example.gov/a?token=b",
            "https://example.gov/../z",
            "https://127.0.0.1/m",
            "https://www.example.gov:53/m",
        ):
            with self.assertRaises(ValueError):
                d.safe_url(url, "example.gov")
        with self.assertRaises(ValueError):
            d.sitemap(b"<!DOCTYPE html><urlset/>")

    def test_sitemap_rotation_robots_and_html(self):
        base = "https://www.example.gov"
        calls = []

        def get(u):
            calls.append(u)
            if u.endswith("robots.txt"):
                return b"User-agent: *\nDisallow: /private/", u
            if u.endswith("sitemap.xml"):
                return (
                    "<sitemapindex>"
                    + "".join(
                        "<sitemap><loc>" + base + "/part%d.xml</loc></sitemap>" % i for i in range(4)
                    )
                    + "</sitemapindex>"
                ).encode(), u
            if "part" in u:
                return (
                    "<urlset>"
                    + "".join(
                        "<url><loc>" + q + "</loc></url>"
                        for q in (
                            base + "/red-light-camera-" + u[-5],
                            base + "/private/red-light-cameras",
                            "https://other.gov/red-light-cameras",
                        )
                    )
                    + "</urlset>"
                ).encode(), u
            return b'<table></table><a href="/red-light-camera-map.pdf">Red light camera map</a>', u

        a = d.survey("example.gov", {}, 20817, get)
        b = d.survey("example.gov", a, 20831, get)
        self.assertEqual(len(a["links"]), 3)
        self.assertEqual(len(b["links"]), 5)
        self.assertTrue(all(u.startswith(base + "/") and "/private/" not in u for u in calls))
        self.assertIn("table", b["formats"].values())

        def denied(url):
            raise HTTPError(url, 403, "", {}, None)

        z = d.survey("example.gov", b, 20846, denied)
        self.assertEqual(z["links"], b["links"])
        self.assertEqual(z["error"], "403")

    def test_relative_sitemap_opaque_documents_and_offsite_declaration(self):
        base = "https://www.example.gov"
        requests = []

        def fetch(url):
            requests.append(url)
            if url.endswith("/robots.txt"):
                return (
                    b"User-agent: *\nDisallow: /private/\nSitemap: /sitemap.xml\nSitemap: //outside.gov/sitemap.xml",
                    url,
                )
            if url.endswith("/sitemap.xml"):
                return (
                    b"<sitemapindex><sitemap><loc>content/pages.xml</loc></sitemap></sitemapindex>",
                    url,
                )
            if url.endswith("/content/pages.xml"):
                return (
                    b"<urlset><url><loc>/red-light-cameras</loc></url><url><loc>//outside.gov/red-light-enforcement</loc></url></urlset>",
                    url,
                )
            if url.endswith("/red-light-cameras"):
                return (
                    b'<a href="/DocumentCenter/View/7472">Red Light Camera Locations</a><a href="/private/x">Red light cameras</a><a href="/ALPR/">Red light cameras</a><a href="https://outside.gov/r">Red light cameras</a>',
                    url,
                )
            raise AssertionError(url)

        result = d.survey("example.gov", {}, 20817, fetch)
        key = base + "/DocumentCenter/View/7472"
        self.assertEqual(set(result["links"]), {key, base + "/red-light-cameras"})
        self.assertEqual(result["categories"][key], "inventory")
        self.assertNotIn("Red Light Camera Locations", json.dumps(result))
        self.assertEqual(
            requests,
            [
                base + p
                for p in ("/robots.txt", "/sitemap.xml", "/content/pages.xml", "/red-light-cameras")
            ],
        )
        queue = {
            "discovery": {
                "civic": {
                    "checks": {"example.gov": result},
                    "owners": {"example.gov": ["FL", "Example"]},
                }
            }
        }
        self.assertTrue(any(r[1] == "inventory" and r[5] == key for r in review.catalog_rows(queue)))

    def test_parser_fix_retries_one_parse_failure_but_no_denials(self):
        checks = {
            h + ".gov": dict(next=20900, error=err)
            for h, err in (
                ("alpha", "ValueError"),
                ("bravo", "403"),
                ("charlie", "CrawlDelay"),
                ("delta", "ValueError"),
                ("echo", "URLError"),
            )
        }
        checks["delta.gov"]["parser"] = d.CIVIC_PARSER
        checks["echo.gov"]["parser"] = d.CIVIC_PARSER
        self.assertEqual(
            d.priority({h: ["FL", "City of Atlantis"] for h in checks}, checks, [], 20817, 144),
            ["alpha.gov"],
        )

    def test_gap_rotation(self):
        domains = {
            "a.gov": ["FL", "City of Miami Beach"],
            "b.gov": ["AK", "City of Juneau"],
            "c.gov": ["FL", "City of Tampa"],
        }
        self.assertEqual(d.priority(domains, {}, [], 20817, 2), ["a.gov", "b.gov"])
        self.assertNotIn("a.gov", d.priority(domains, {"a.gov": {"next": 20819}}, [], 20817, 2))

    def test_boundary(self):
        boundary = [(-80.0, 26.0), (-81.0, 26.0), (-81.0, 25.0), (-80.0, 25.0)]
        self.assertTrue(g.inside((-80.5, 25.2), boundary))
        self.assertFalse(g.inside((-80.5, 26.2), boundary))

    def test_crosswalk_rejects_ambiguous_addresses(self):
        spec = dict(endpoint="https://example.gov", publisher="test", minimum=1)

        def records(_):
            return r.encode(
                [
                    dict(address=address, intersection=name, last="2026-12-15")
                    for address, name in [
                        ("14 River", "A AND B"),
                        ("16 River", "C AND D"),
                        ("16 River", "D AND E"),
                    ]
                ]
            )

        self.assertEqual(list(join.aggregate(spec, 20817, records)["matches"]), ["14 RIVER"])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        fixture = test_channel.Camera()
        fixture.setUp()
        self.a, self.r, self.v = fixture.a, fixture.r, fixture.v

    def test_address_join_scoped_by_publisher_and_distance(self):
        first = dict(self.r, label="12 E First St")
        second = dict(self.r, id="second", label="14 W First St", lat=25.7607, heading=270)
        unrelated = dict(second, id="distant", lat=25.763)
        data = dict(self.v, records=[first, second, unrelated])
        keys = {"a": {"matches": {"12 E FIRST ST": "k", "14 W FIRST ST": "k"}}}
        self.assertEqual(len(r.reconcile(data, 20817)[1]), 3)
        active, sites, links = r.reconcile(data, 20817, keys)
        self.assertEqual((len(active), len(sites), len(links)), (3, 2, 3))
        self.assertIn({90, 270}, [site["directions"] for site in sites])
        self.assertEqual(
            len(r.reconcile(dict(data, records=[first, dict(second, source="b")]), 20817, keys)[1]), 2
        )

    def test_unconfirmed_disappearance(self):
        old = dict(self.v, records=[self.r, dict(self.r, id="kept")], sources=[self.a])
        new = dict(old, records=old["records"][1:])
        with (
            patch.object(
                harvest,
                "split",
                side_effect=lambda group, base: [(group, "a", base)] if group == "national" else [],
            ),
            patch.object(harvest, "run", side_effect=lambda *args: old if len(args) == 2 else new),
            patch.object(harvest, "discover", return_value={}),
            patch.object(harvest.documents, "collect", return_value={}),
            patch.object(harvest, "crosswalks", return_value={}),
            patch.object(g, "collect", return_value={}),
        ):
            held = harvest.gather(old, 20817, True)
            self.assertEqual(len(held["records"]), 2)
            self.assertEqual(held["checks"]["a"]["error"], "ConfirmAbsence")
            self.assertEqual(len(harvest.gather(held, 20817, True, True)["records"]), 2)
            self.assertEqual(len(harvest.gather(held, 20819, True)["records"]), 1)
        removed = dict(old, records=new["records"] + [dict(self.r, status="retired")])
        self.assertFalse(harvest.unexpected(old, removed, 20817))

    def test_csv_formula(self):
        with tempfile.TemporaryDirectory() as parent:
            p = Path(parent) / "ledger.csv"
            review.table(p, ["title"], [["=formula"]])
            self.assertIn("'=formula", p.read_text())
