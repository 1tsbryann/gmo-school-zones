import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discover
import leadcheck
import redline as rl
import review

DAY = 20817
URL = "https://www.example.gov/red-light-cameras"


def public_site(content=None, **extra):
    check = dict(links={URL: DAY}, checked=DAY, next=DAY + 14, **extra)
    if content is not None:
        check["signals"] = {URL: leadcheck.page_signals(content)}
    return dict(civic=dict(owners={"example.gov": ["FL", "Example"]}, checks={"example.gov": check}))


class Screening(unittest.TestCase):
    def test_agency_page_vs_roster(self):
        fact = b"<p>Red light camera locations</p><ul><li>Northbound at 1st Street</li><li>Westbound at 2nd Street</li></ul>"
        pay = b"<p>Pay red-light tickets</p><script>list of camera locations and road data</script>"
        for d, want in [
            (public_site(fact), "roster"),
            (public_site(pay), "secondary"),
            (public_site(), "deferred"),
            (public_site(fact, error="403"), "unavailable"),
            (public_site(fact + b"No longer active"), "stale"),
        ]:
            result = leadcheck.government_checks(d, [])
            self.assertEqual(result[URL]["status"], want)
            self.assertNotIn("1st Street", str(d))
        self.assertEqual(
            leadcheck.government_checks(public_site(fact), [{"url": URL}])[URL]["status"], "known"
        )

    def test_catalog_failure_preserves_results_and_cannot_publish(self):
        active = [dict(url="https://example.gov/reviewed")]
        previous = {"checks": {"https://unverified.example": dict(status="review")}}
        d = public_site()

        def fail(data, sources, older, now):
            older.clear()
            sources.clear()
            data.clear()
            raise RuntimeError("no metadata")

        with patch("builtins.print"):
            report = leadcheck.collect(d, active, previous, DAY, checker=fail)
        self.assertEqual(report["error"], "RuntimeError")
        self.assertEqual(report["checks"]["https://unverified.example"]["status"], "review")
        self.assertEqual(len(active), 1)
        self.assertNotIn("records", report)
        self.assertIn("civic", d)

    def test_single_bounded_upgrade_and_return_to_rotation(self):
        prior = {
            h + ".gov": dict(checked=DAY, next=DAY + 14, error=v, parser=2)
            for h, v in (
                ("missing", "gaierror"),
                ("denied", "403"),
                ("parsing", "ValueError"),
                ("transport", "URLError"),
                ("delay", "CrawlDelay"),
                ("wait", "429"),
            )
        }
        prior["example.gov"] = dict(checked=DAY, next=DAY + 14, formats={URL: "page"}, parser=2)
        hosts = {h: ["FL", "Example"] for h in list(prior) + ["new.gov"]}
        batch = discover.priority(hosts, prior, [], DAY, 144)
        self.assertEqual(set(batch), {"parsing.gov", "transport.gov", "example.gov"})
        for h in batch:
            prior[h]["parser"] = discover.CIVIC_PARSER
            prior[h]["inspected"] = {}
        self.assertEqual(discover.priority(hosts, prior, [], DAY, 144), ["new.gov"])

    def test_public_tables_include_unavailable_and_unscanned(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)
            c = public_site()["civic"]
            c["checks"]["example.gov"].update(method="homepage", issues=["NoLocalSitemap"])
            c["checks"]["wait.gov"] = dict(checked=DAY, next=DAY + 90, error="403", failedAt="robots")
            c.update(
                previousErrors={"example.gov": "ValueError", "wait.gov": "403"},
                scanned=["example.gov"],
                recovered=["example.gov"],
            )
            totals = review.gov_summary(path, c)
            self.assertEqual(totals["governmentMethods"], {"homepage": 1})
            self.assertEqual(totals["governmentRecoveryMethods"], {"homepage": 1})
            self.assertEqual(totals["governmentRetried"], 1)
            self.assertEqual(totals["governmentOutcomes"], {"403": 1})
            rows = list(review.catalog_rows({"discovery": {"civic": c}}))
            results = review.screening_summary(path, {}, rows)
            self.assertEqual(results["inventoryProcessed"], 0)
            self.assertEqual(results["inventoryAssessments"], {"deferred": 1})
            with open(path / "government.csv") as f:
                csvrows = list(csv.DictReader(f))
            self.assertEqual(csvrows[1]["failure_stage"], "robots")
            self.assertEqual(csvrows[1]["next_due"], rl.date(DAY + 90))

    def test_skipped_partition_lead_needs_successful_read(self):
        original = public_site(formats={URL: "page"}, parser=3)["civic"]["checks"]["example.gov"]
        self.assertTrue(discover.migration(original))
        self.assertFalse(discover.migration(dict(original, issues=["Page403"])))
        self.assertFalse(discover.migration(dict(original, error="403")))

        def get(url):
            if url.endswith("robots.txt"):
                return b"User-agent: *\nDisallow: /private", url
            if url.endswith("sitemap.xml"):
                return (
                    b"<urlset><url><loc>https://www.example.gov/different-page</loc></url></urlset>",
                    url,
                )
            self.assertEqual(url, URL)
            return b"<p>Pay your red-light camera ticket</p>", url

        updated = discover.survey("example.gov", original, DAY + 14, get)
        self.assertEqual(updated["links"][URL], DAY + 14)
        self.assertTrue(updated["signals"][URL]["payment"])
        self.assertFalse(discover.migration(dict(updated, parser=discover.CIVIC_PARSER)))

        def denied(url):
            if url.endswith("robots.txt"):
                return b"User-agent: *\nDisallow: /red-light", url
            if url == URL:
                self.fail("requested a forbidden retained link")
            return get(url)

        restricted = discover.survey("example.gov", original, DAY + 14, denied)
        self.assertEqual(restricted["links"][URL], DAY)
        self.assertNotIn(URL, restricted["signals"])
