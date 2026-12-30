"""Regression tests for evidence dates, stale notices and layout drift."""

import datetime as dt
import json
import sys
import unittest
from urllib.parse import urlsplit
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dated import feed

DAY = dt.date(2026, 12, 30)
HEADER = "No.   Municipality   Intersection Name   StateDOT Approval Date   Installation Date   Warning Period   Enforcement"
FIRST = "1   Example   First St & Park Ave   6/25/2026   7/1/2026   30 Days   8/1/2026"
SECOND = "2   Example   Rose Rd & Oak Ln   12/1/2026"
POLICY = dict(agencyHeader="StateDOT", agency="Example", minimum=2)
NOTICE = "Red light traffic enforcement camera units will go live on July 9, 2026, at Cedar Avenue (northbound) at Lake Road and Pine Boulevard (eastbound) at Hillside Drive. A 30-day warning period applies."


def table(*rows, day=DAY):
    body = ("\n".join(rows) + "\nLast updated - December 2026\f").encode()
    with patch.object(feed, "_run", return_value=body):
        return feed.pdf_table(b"%PDF-1.5 %%EOF", POLICY, day)[0]


class Dated(unittest.TestCase):
    def test_dated_table_needs_enforcement(self):
        rows = table(HEADER, FIRST, SECOND)
        self.assertEqual([r[0][-1] for r in rows], ["confirmed", "planned"])
        self.assertIsNone(rows[1][1]["enforcement"])
        self.assertIsNone(rows[0][0][2])
        self.assertEqual(
            table(HEADER, FIRST + " ", SECOND + "   12/20/2026   30 Days   12/25/2026")[1][0][-1],
            "planned",
        )

    def test_stale_future_date_cannot_activate(self):
        rows = table(
            HEADER, FIRST, SECOND + "   12/19/2026   30 Days   1/20/2027", day=dt.date(2027, 2, 10)
        )
        self.assertEqual(rows[1][0][-1], "planned")

    def test_page_boundaries_and_bad_schema(self):
        rows = table(HEADER, FIRST, "\f" + HEADER, SECOND)
        self.assertEqual(rows[1][1]["page"], 2)
        for text, first, second in [
            (HEADER.replace("Enforcement", "Status"), FIRST, SECOND),
            (HEADER, FIRST, SECOND.replace("2   Example", "3   Example")),
            (HEADER, FIRST, SECOND + "   12/7/2026"),
            (HEADER, FIRST.replace("7/1/2026", "7/1/2025"), SECOND),
            (HEADER, FIRST.replace("Park Ave", "Park Ave (turn only)"), SECOND),
            (HEADER, FIRST, SECOND.replace("Example", "Other")),
        ]:
            with self.assertRaises(ValueError):
                table(text, first, second)
        with self.assertRaises(ValueError):
            table(HEADER, FIRST, SECOND, day=dt.date(2028, 1, 5))

    def test_two_pairs_not_three(self):
        rows, _ = feed.notice(NOTICE.encode(), {}, DAY)
        self.assertEqual(
            [r[0] for r in rows],
            [
                ("Cedar Avenue", "Lake Road", 0, "confirmed"),
                ("Pine Boulevard", "Hillside Drive", 90, "confirmed"),
            ],
        )
        with self.assertRaises(ValueError):
            feed.notice(NOTICE.encode(), {}, dt.date(2026, 7, 30))
        for n in (
            NOTICE + " The program ended.",
            NOTICE + " Cameras were withdrawn.",
            NOTICE + " Cameras were removed.",
            NOTICE + " No longer operating.",
            "<del>" + NOTICE + "</del>",
            "<p hidden>" + NOTICE + "</p>",
            "<section hidden>" + NOTICE + "</section>",
            NOTICE.replace("northbound", "right turn only"),
            NOTICE.replace("30-day", "90-day"),
            NOTICE + NOTICE,
        ):
            with self.assertRaises(ValueError):
                feed.notice(n.encode(), {}, DAY)

    def test_notice_needs_receipt_and_review(self):
        spec = dict(
            url="https://example.gov/agency",
            parse=dict(kind="launch-notice", receipt="outdated"),
            reviewThrough="2027-01-01",
        )
        with self.assertRaisesRegex(ValueError, "activation facts changed"):
            feed.collect(spec, DAY, lambda _: NOTICE.encode())
        with self.assertRaisesRegex(ValueError, "agency review expired"):
            feed.collect(spec, dt.date(2027, 1, 2), lambda _: NOTICE.encode())

    def test_registered_non_government_suffix_and_direct_fetch_policy(self):
        from discover import registered_reader

        for spec in json.loads((feed.HERE / "sources.json").read_text()):
            if spec["parse"]["kind"] != "launch-notice":
                continue
            self.assertEqual(spec["parse"]["transport"], "pinned")
            with (
                patch.object(feed, "registered_reader", side_effect=registered_reader),
                patch("discover.civic_fetch") as factory,
            ):
                host = urlsplit(spec["url"]).hostname

                def compliant(url):
                    return (b"User-agent: *\nDisallow: /police-department/", url)

                factory.return_value = compliant
                with self.assertRaisesRegex(ValueError, "publisher access rules"):
                    feed.collect(spec, DAY)
                guard = factory.call_args.kwargs["check_url"]
                self.assertEqual(guard(spec["url"], host), spec["url"])
                for other in [
                    "https://unregistered.org/page",
                    "https://" + host + "/another",
                    spec["url"] + "?private=1",
                ]:
                    with self.assertRaises(ValueError):
                        guard(other, host)

    def test_real_inventory_seed_integrity(self):
        for spec in json.loads((feed.HERE / "sources.json").read_text()):
            src = json.loads((feed.HERE / (spec["id"] + ".json")).read_text())
            feed.municipal.check(spec, src)
            for r in src["records"]:
                if r["status"] == "confirmed":
                    self.assertLess(r.get("enforcement") or r["start"], src["sources"][0]["date"])
                    self.assertEqual(len(r["edges"]), 2)
                else:
                    self.assertNotIn("lat", r)
