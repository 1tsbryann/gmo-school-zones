"""Document recovery must retain policy restrictions and research-only labels."""

import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discover as civic
import document_text as text
from documents import allowed_path

HOST = "example.gov"
ORIGIN = "https://" + HOST
POLICY = ORIGIN + "/robots.txt"


def redirect(url, target):
    return HTTPError(url, 301, "", {"Location": target}, None)


def body(raw, headers=None):
    response = io.BytesIO(raw)
    response.status = 200
    response.headers = headers or {}
    return response


class Recovery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("discover.time.sleep"))
        self.enterContext(
            patch("discover.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))])
        )
        self.open = self.enterContext(patch("discover.req.build_opener")).return_value.open
        self.fetch = civic.civic_fetch(HOST, check_url=allowed_path, maximum=12, pdf_maximum=24)

    def rules(self):
        return civic.crawl_rules(ORIGIN, HOST, self.fetch, allowed_path)

    def test_legacy_cms_policy_keeps_https_and_the_last_exclusion(self):
        txt = b"User-agent: *\n" + b"#" * 601000 + b"\nDisallow: /closed\nCrawl-delay: 4\n"
        self.open.side_effect = [
            redirect(POLICY, "http://" + HOST + "/robots.txt/"),
            redirect(POLICY + "/", "/robots.txt/Default.aspx"),
            body(txt),
        ]
        origin, policy, delay = self.rules()
        self.assertEqual(origin, ORIGIN)
        self.assertEqual(delay, 4)
        self.assertFalse(civic.permitted_by(policy, ORIGIN + "/closed"))
        self.assertTrue(civic.permitted_by(policy, ORIGIN + "/public"))
        self.assertEqual(
            [args[0][0].full_url for args in self.open.call_args_list],
            [POLICY, POLICY + "/", POLICY + "/Default.aspx"],
        )

    def test_policy_refuses_unrelated_paths_hosts_and_downgrades(self):
        for target in (
            "http://different.gov/robots.txt/",
            "https://different.gov/robots.txt/Default.aspx",
            "http://example.gov/home",
            "/robots.txt/elsewhere",
            "/robots.txt/?target=external",
            "/download.pdf",
        ):
            self.open.side_effect = [redirect(POLICY, target)]
            with self.assertRaises(civic.CivicIssue):
                self.rules()
        with self.assertRaisesRegex(civic.CivicIssue, "UnsupportedRedirect"):
            self.open.side_effect = [redirect(ORIGIN + "/camera", "http://example.gov/camera/")]
            self.fetch(ORIGIN + "/camera")

    def test_policy_never_treats_failed_redirect_as_permission(self):
        for denied in (
            HTTPError(POLICY + "/", 404, "", {}, None),
            HTTPError(POLICY + "/", 403, "", {}, None),
            body(b"<html>not found</html>"),
            body(b"x" * (civic.MAX_POLICY + 1)),
            body(b"partial", {"Content-Length": "10000"}),
        ):
            self.open.side_effect = [redirect(POLICY, "/robots.txt/"), denied]
            with self.assertRaises((HTTPError, civic.CivicIssue)):
                self.rules()

    def test_trickling_document_still_times_out(self):
        with patch.object(civic.time, "monotonic", side_effect=[500, 501, 651]):
            with self.assertRaisesRegex(civic.CivicIssue, "Timeout"):
                civic._read_response(body(b"%PDF-test" + b"x" * 40), 12, 60)
        with self.assertRaisesRegex(civic.CivicIssue, "IncompleteResponse"):
            civic._read_response(body(b"document", {"Content-Length": "-3"}), 12, 20)

    def test_larger_budget_is_pdf_only_and_bounded(self):
        source = ORIGIN + "/unnamed"
        self.open.side_effect = [
            body(b"%PDF-1.7" + b"x" * 16),
            body(b"%PDF-1.7" + b"x" * 17),
            body(b"z" * 13, {"Content-Type": "application/pdf"}),
            body(b"%PDF-1.7", {"Content-Length": "23"}),
        ]
        self.assertEqual(len(self.fetch(source)[0]), 24)
        for name in (source, source + ".pdf"):
            with self.assertRaisesRegex(civic.CivicIssue, "ResponseTooLarge"):
                self.fetch(name)
        with self.assertRaisesRegex(civic.CivicIssue, "IncompleteResponse"):
            self.fetch(source)


class Extraction(unittest.TestCase):
    def test_combined_program_report_does_not_mix_stop_sign_sites_with_red_light_sites(self):
        report = (
            "Stop sign monitoring and red-light automated enforcement programs\n"
            "Stop Sign Monitoring - our pilot program\n"
            "Selected locations for pole-mounted camera placement\n"
            "Main Road, eastbound at Pine Street\n"
            "Sites approved for red-light camera installation:\n"
            "North Drive and Lake Road"
        )
        with patch.object(text, "_pdf", return_value=([report], set(), False)):
            rows = text.extract(b"%PDF-")["rows"]
        self.assertEqual(
            [(r["road"], r["cross"], r["status"]) for r in rows],
            [("North Drive", "Lake Road", "proposed")],
        )

    def test_later_plan_sites_remain_proposals_and_withdrawals_remain_visible(self):
        title = "Automated Traffic Enforcement Safety Device\nMunicipal Plan"
        later = "Red light camera locations\nWillow Street at Pine Road"
        retired = "Removed red light cameras\nHarbor Drive and Pine Road"
        pages = [title] + ["Other"] * 89 + [later, retired]
        with patch.object(text, "_pdf", return_value=(pages, set(), False)):
            rows = text.extract(b"%PDF-")["rows"]
        self.assertEqual(
            [(r["page"], r["status"]) for r in rows], [(91, "proposed"), (92, "historical")]
        )

    def test_bounded_short_read_is_marked_partial_after_poppler_failure(self):
        with patch.object(
            text,
            "_run",
            side_effect=[ValueError("output limit"), b"Red Light Cameras\nOak St at Elm Road\f"],
        ) as run:
            result = text.extract(b"%PDF-test")
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual([args[0][1][-3] for args in run.call_args_list], ["257", "65"])

    def test_seekable_packet_scans_past_two_pages_and_cleans_up(self):
        sources = []

        def run(tool, args, raw):
            if tool == "pdftotext":
                sources.append(Path(args[-2]))
                return b"\f" * 4
            if tool == "pdftoppm":
                self.assertIsNone(raw)
                self.assertEqual(Path(args[-1]), sources[0])
                self.assertEqual(sources[0].read_bytes(), b"%PDF-test")
                return args[args.index("-f") + 1].encode()
            self.assertEqual(args[-1], "1")
            return b"Red Light Cameras\nBay Rd at Elm St" if raw == b"3" else b"Other"

        with (
            patch.object(text, "LARGE_PDF", 4),
            patch.object(text, "MAX_OCR", 3),
            patch.object(text, "_run", side_effect=run),
        ):
            out = text.extract(b"%PDF-test")
        self.assertFalse(sources[0].exists())
        self.assertTrue(out["truncated"])
        self.assertEqual([(r["page"], r["status"]) for r in out["rows"]], [(3, "ocr")])

    def test_wrapped_grid_rows_are_ocr_only(self):
        packet = (
            "Sites List - Red Light Enforcement\n"
            "AB04  WB NORTH BLVD @ SE SYSTEM\n12TH AVE\n"
            "AB09* EBNW 9TH ST @ NORTH BLVD\n"
            "AB11  NB MAIN ROAD @ E\n\n14TH AVE\n"
        )
        with patch.object(text, "_pdf", return_value=([text._wrapped_ocr(packet)], {1}, False)):
            rows = text.extract(b"%PDF-")["rows"]
        self.assertEqual(
            [(r["road"], r["cross"], r["status"]) for r in rows],
            [("NORTH BLVD", "SE 12TH AVE", "ocr"), ("NW 9TH ST", "NORTH BLVD", "ocr")],
        )

    def test_county_column_is_row_specific_and_never_inferred(self):
        page = (
            "Report   Intersections monitored by red light\n"
            "City / County    Status of permits\n"
            "   Received           Cameras\n"
            "Elm County     Main Street @ Lake Road\n"
            "Bay City     Main Street @ Lake Road\n"
            "       Maple Road @ Ash Avenue\n"
            "Site-99      Oak Street @ North Rd\n"
        )
        plain = "Red Light Cameras\nOther     Oak Street @ North Road"
        with patch.object(text, "_pdf", return_value=([page, plain, page], {3}, False)):
            rows = text.extract(b"%PDF-")["rows"]
        self.assertEqual([r.get("area") for r in rows[:4]], ["Elm County", "Bay City", None, None])
        self.assertTrue(all("area" not in r for r in rows if r["page"] != 1))

    def test_accessible_map_labels_remain_uncertain_and_aliases_stay_separate(self):
        html = b"""<h2>Photo Red Light Program</h2>
            <img alt="8th Avenue and Lake Road map" src="public.png">
            <img alt="9th Avenue and Lake Road map" hidden>
            <img alt="Logo" src="12th-Avenue-and-Main-Road.jpg">
            <li>Green Road (State Route 46) Eastbound at Oak Lane</li>"""
        self.assertEqual(
            [(r["road"], r["cross"], r["status"]) for r in text.extract(html)["rows"]],
            [("8th Avenue", "Lake Road", "unclear"), ("Green Road", "Oak Lane", "candidate")],
        )
        self.assertFalse(text.extract(html.replace(b"Photo Red Light", b"Speed Camera"))["rows"])


class PublicDocumentAliases(unittest.TestCase):
    def test_empty_parameter_only_on_named_public_document(self):
        url = ORIGIN + "/DocumentCenter/View/12345/report-PDF?bidId="
        self.assertEqual(allowed_path(url, HOST), url)
        for address in (
            url + "123",
            url + "&id=123",
            url + "#fragment",
            url.replace("/12345/", "/other/"),
            ORIGIN + "/account?bidId=",
            url.replace(HOST, "other.gov"),
        ):
            with self.assertRaises(ValueError):
                allowed_path(address, HOST)

    def test_media_redirect_excluded_without_fetching_asset(self):
        import documents
        import time

        url = ORIGIN + "/documentcenter/view/17"
        dest = ORIGIN + "/DocumentCenter/View/17/Program-Video-WMV?bidId="

        class Fetch:
            def __call__(self, where):
                if where == POLICY:
                    return b"User-agent: *\nAllow: /", where
                if self.allowed(dest):
                    raise AssertionError("video requested")

        reader = Fetch()

        def visit(host, targets, today, deadline, skip):
            return documents.visit(host, targets, today, time.monotonic() + 10, reader, skip)

        region = {url: dict(state="IL", agency="Example", origin="discovered")}
        before = dict(
            checks={url: dict(reader=2, error="UnsupportedRedirect", checked=20000, next=20007)}
        )
        result = documents.scan({}, before, [], 20001, items=region, visitor=visit)
        self.assertTrue(result["checks"][url]["media"])
        self.assertEqual(result["checks"][url]["next"], 20091)

    def test_empty_parameter_preserves_policy_and_redirect_bounds(self):
        import documents
        from time import monotonic

        url = ORIGIN + "/DocumentCenter/View/11"
        dest = url + "/Inventory-PDF?bidId="

        class Fetch:
            def __call__(self, where):
                if where == POLICY:
                    return b"User-agent: *\nDisallow: /DocumentCenter/View/11/Inventory", where
                if self.allowed(dest):
                    raise AssertionError("blocked target requested")
                raise civic.CivicIssue("RobotsDenied")

        out = documents.visit(HOST, [url], 20000, monotonic() + 10, Fetch())
        self.assertEqual(out[url]["error"], "RobotsDenied")
