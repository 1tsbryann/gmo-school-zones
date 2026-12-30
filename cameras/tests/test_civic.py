"""Public website discovery recovery and explicit backoff guarantees."""

import io
import socket
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discover as d

DOMAIN = "example.gov"
WWW = "https://www." + DOMAIN
APEX = "https://" + DOMAIN
TODAY = 20817
ROBOTS = b"User-agent: *\nDisallow: /private/\n"
MAP = b"<urlset><url><loc>/red-light-cameras</loc></url></urlset>"
HOME = b'<html><a href="/red-light-cameras">Camera locations</a></html>'
ROSTER = b"<h1>Red Light Camera Locations</h1><ul><li>Main Street</li><li>Second Avenue</li></ul>"


class Source:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.delay = 1.1

    def __call__(self, url):
        self.calls.append(url)
        value = self.rows[url]
        if isinstance(value, Exception):
            raise value
        return value, url


class Civic(unittest.TestCase):
    def test_validated_apex_after_failed_www_connection(self):
        for reason in (
            socket.gaierror(),
            URLError(ssl.SSLCertVerificationError()),
            URLError(ConnectionRefusedError()),
        ):
            with self.subTest(reason=reason):
                src = Source(
                    {
                        WWW + "/robots.txt": reason,
                        APEX + "/robots.txt": ROBOTS,
                        APEX + "/sitemap.xml": MAP,
                        APEX + "/red-light-cameras": ROSTER,
                    }
                )
                result = d.survey(DOMAIN, {}, TODAY, src)
                self.assertEqual(result["method"], "sitemap")
                key = APEX + "/red-light-cameras"
                self.assertEqual(set(result["signals"]), {key})
                self.assertTrue(result["signals"][key]["locations"])
                self.assertNotIn("Main Street", str(result))
                self.assertEqual(len(src.calls), 4)

    def test_never_fall_back_after_denial(self):
        for stage in ("robots", "sitemap"):
            for code in (401, 403, 429, 503):
                suffix = "/robots.txt" if stage == "robots" else "/sitemap.xml"
                url = WWW + suffix
                src = Source({WWW + "/robots.txt": ROBOTS, url: HTTPError(url, code, "", {}, None)})
                old = {WWW + "/red-light-cameras": TODAY - 1}
                result = d.survey(DOMAIN, dict(links=old), TODAY, src)
                self.assertEqual(result["error"], str(code))
                self.assertEqual(result["failedAt"], stage)
                self.assertGreater(result["next"], TODAY)
                self.assertEqual(result["links"], old)
                self.assertEqual(len(src.calls), 1 if stage == "robots" else 2)

    def test_same_alias_policy_required_and_legacy_scheme_upgraded(self):
        src = Source(
            {
                WWW + "/robots.txt": ROBOTS + b"Sitemap: http://example.gov/sitemap.xml\n",
                APEX + "/robots.txt": ROBOTS,
                APEX + "/sitemap.xml": MAP.replace(b"/red", b"http://example.gov/red"),
                APEX + "/red-light-cameras": ROSTER,
            }
        )
        result = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(src.calls, list(src.rows))
        self.assertEqual(list(result["links"]), [APEX + "/red-light-cameras"])
        src.rows[APEX + "/robots.txt"] = b"User-agent: *\nDisallow: /"
        src.calls = []
        self.assertEqual(d.survey(DOMAIN, {}, TODAY, src)["error"], "RobotsDenied")
        self.assertEqual(len(src.calls), 2)

    def test_limited_homepage_review_is_explicit(self):
        src = Source(
            {
                WWW + "/robots.txt": ROBOTS + b"Sitemap: https://other.gov/sitemap.xml\n",
                WWW + "/": HOME,
                WWW + "/red-light-cameras": ROSTER,
            }
        )
        data = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(src.calls, list(src.rows))
        self.assertEqual(data["method"], "homepage")
        self.assertIn("NoLocalSitemap", data["issues"])
        src.rows[WWW + "/"] = b"<title>Access Denied</title>" + HOME
        blocked = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(blocked["error"], "NoUsableHomepage")

    def test_robots_and_crawl_delay(self):
        for body, reason in (
            (b"<html>access denied</html>", "InvalidRobots"),
            (ROBOTS + b"Crawl-delay: 60", "CrawlDelay"),
            (b"User-agent: *\nDisallow: /", "RobotsDenied"),
            (b"User-agent: *\nDisallow: /*", "RobotsDenied"),
        ):
            src = Source({WWW + "/robots.txt": body})
            result = d.survey(DOMAIN, {}, TODAY, src)
            self.assertEqual(result["error"], reason)
            self.assertEqual(len(src.calls), 1)
        src = Source({WWW + "/robots.txt": ROBOTS + b"Crawl-delay: 15", WWW + "/sitemap.xml": MAP})
        data = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(len(src.calls), 2)
        self.assertGreaterEqual(src.delay, 15)
        self.assertIn(WWW + "/red-light-cameras", data["links"])

    def test_wildcard_block_and_new_alias_rules(self):
        src = Source(
            {
                WWW + "/robots.txt": ROBOTS + b"Disallow: /*light*\n",
                WWW + "/sitemap.xml": MAP.replace(
                    b"</urlset>", b"<url><loc>/permits</loc></url></urlset>"
                ),
            }
        )
        data = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(data["links"], {})
        self.assertEqual(len(src.calls), 2)
        src = Source(
            {
                WWW + "/robots.txt": ROBOTS,
                WWW + "/sitemap.xml": b"no index",
                WWW + "/": d.CivicIssue("AliasRedirect"),
                APEX + "/robots.txt": b"User-agent: *\nDisallow: /",
            }
        )
        data = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(data["error"], "RobotsDenied")
        self.assertNotIn(APEX + "/", src.calls)

    def test_classify_transport_failure_without_raw_response(self):
        for reason, key in (
            (socket.gaierror("test"), "DNS"),
            (TimeoutError("test"), "Timeout"),
            (ssl.SSLError("test"), "TLS"),
            (ssl.SSLCertVerificationError("test"), "Certificate"),
            (ConnectionResetError("test"), "Connection"),
        ):
            src = Source({u + "/robots.txt": URLError(reason) for u in (WWW, APEX)})
            result = d.survey(DOMAIN, {}, TODAY, src)
            self.assertEqual(result["error"], key)
            self.assertNotIn("test", str(result))

    @patch("discover.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))])
    @patch("discover.req.build_opener")
    @patch("discover.time.sleep")
    def test_redirects_respect_boundaries_and_policy(self, sleep, build, lookup):
        opener = build.return_value.open
        for dest, issue in (
            ("https://other.gov/sitemap.xml", "OffsiteRedirect"),
            ("/private/content", "RobotsDenied"),
            ("https://other.gov/red-light-cameras", "OffsiteRedirect"),
            ("http://www.example.gov/", "UnsupportedRedirect"),
        ):
            fetch = d.civic_fetch(DOMAIN)
            fetch.allowed = lambda u: "/private" not in u
            opener.side_effect = HTTPError(WWW + "/sitemap.xml", 302, "", {"Location": dest}, None)
            with self.assertRaisesRegex(d.CivicIssue, issue):
                fetch(WWW + "/sitemap.xml")
        self.assertEqual(opener.call_count, 4)
        opener.side_effect = HTTPError(WWW + "/robots.txt", 302, "", {"Location": "/"}, None)
        with self.assertRaisesRegex(d.CivicIssue, "RobotsRedirect"):
            fetch(WWW + "/robots.txt")
        # Empty and truncated replies are distinguished.
        response = io.BytesIO(b"")
        response.status = 204
        response.headers = {}
        opener.side_effect = [response]
        self.assertEqual(fetch(WWW + "/robots.txt"), (b"", WWW + "/robots.txt"))
        response = io.BytesIO(b"<title>Access Denied</title>")
        response.status = 200
        response.headers = {}
        opener.side_effect = [response]
        with self.assertRaisesRegex(d.CivicIssue, "AccessChallenge"):
            fetch(WWW + "/sitemap.xml")
        response = io.BytesIO(ROBOTS)
        response.status = 200
        response.headers = {"Content-Length": "1000"}
        opener.side_effect = [response]
        with self.assertRaisesRegex(d.CivicIssue, "IncompleteResponse"):
            fetch(WWW + "/robots.txt")

    @patch("discover.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))])
    @patch("discover.req.build_opener")
    def test_local_address_is_rejected_before_any_fetch(self, build, lookup):
        result = d.survey(DOMAIN, {}, TODAY)
        self.assertEqual(result["error"], "NonPublicAddress")
        build.return_value.open.assert_not_called()

    def test_challenge_at_sitemap_stops_without_retry(self):
        src = Source(
            {WWW + "/robots.txt": ROBOTS, WWW + "/sitemap.xml": d.CivicIssue("AccessChallenge")}
        )
        result = d.survey(DOMAIN, {}, TODAY, src)
        self.assertEqual(result["error"], "AccessChallenge")
        self.assertEqual(len(src.calls), 2)
