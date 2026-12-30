"""Deterministic document discovery, with no external data or online requests."""

import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import document_text as d


def page(items):
    return d.extract(("<h2>Red-light camera locations</h2>" + items).encode())


def pdf(contents):
    # A minimal synthetic, uncompressed PDF using the built-in Courier font.
    # Each page is supplied as plain drawing instructions. Byte offsets make
    # the test exercise a real PDF reader, without a runtime PDF writer.
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
    ]
    pages = []
    for data in contents:
        i = len(objs) + 1
        pages.append(b"%d 0 R" % i)
        objs.extend(
            [
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 640 220] /Contents %d 0 R /Resources << /Font << /F 3 0 R >> >> >>"
                % (i + 1),
                b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream",
            ]
        )
    objs[1] = b"<< /Type /Pages /Kids [" + b" ".join(pages) + b"] /Count %d >>" % len(pages)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out.extend(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    pos = len(out)
    out.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1))
    for offset in offsets:
        out.extend(b"%010d 00000 n \n" % offset)
    out.extend(b"trailer\n<< /Root 1 0 R /Size %d >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, pos))
    return bytes(out)


class Documents(unittest.TestCase):
    def test_roads_directions_aliases(self):
        data = page("""<form>
            <ul>
              <li>1. <b>Northbound</b> N.E. 12th St. &amp; U.S. 1</li>
              <li>South-bound Pine Avenue @ SW 2nd Way</li>
              <li>WB Pine Avenue at SW 2nd Way</li>
              <li>WB Pine Avenue at SW 2nd Way</li>
              <li>NW 18th Avenue and S Main Road</li>
            </ul>
            </form>""")
        self.assertEqual(data["kind"], "html")
        self.assertEqual(data["pages"], 1)
        self.assertFalse(data["truncated"])
        self.assertEqual(
            [(r["road"], r["cross"], r["direction"]) for r in data["rows"]],
            [
                ("N.E. 12th St", "U.S. 1", "NB"),
                ("Pine Avenue", "SW 2nd Way", "SB"),
                ("Pine Avenue", "SW 2nd Way", "WB"),
                ("NW 18th Avenue", "S Main Road", ""),
            ],
        )
        self.assertTrue(all(r["status"] == "candidate" for r in data["rows"]))

    def test_table_and_dates(self):
        data = page("""<table>
            <tr><th>ID</th><th>Direction</th><th>Road</th><th>Cross Street</th><th>Status</th></tr>
            <tr><td>AA05</td><td>N/B</td><td>Pine Rd/SR 50</td><td>Ward Dr</td><td>Current</td></tr>
            <tr><td>AB007</td><td>E/B</td><td>1st Ave</td><td>Main St</td><td>Removed</td></tr>
            <tr><td>13</td><td>S/B</td><td>Oak Pkwy</td><td>6th St</td><td>1/1/2010 - 2/5/2020</td></tr>
            </table>""")
        self.assertEqual([r["status"] for r in data["rows"]], ["candidate", "historical", "unclear"])
        self.assertEqual((data["rows"][0]["road"], data["rows"][0]["cross"]), ("Pine Rd", "Ward Dr"))

    def test_hidden_personal_and_other_cameras(self):
        hidden = """<script>Red light camera at Private Rd and Other Rd</script>
          <!-- Hidden St & Main St --><nav>Menu Ave &amp; Link St</nav>
          <aside>Advertisement Dr and Sponsor Ave</aside>
          <style>.private{content: "Private St & Public St"}</style>
          <del>Old St and Main St</del><span hidden>Bad St at South Dr</span>
          <div style="display: none">Test Rd @ Main St</div>
          <p>info@example.org or 555-555-0123</p>
          <p>Pay at 1234 Hidden Street</p>
          <footer>Footer St &amp; Main St</footer>"""
        for fragment in (
            hidden,
            "<h2>Speed cameras</h2><li>School St and Campus Blvd</li>",
            "<h2>ALPR cameras</h2><li>Front St and Gate Road</li>",
        ):
            self.assertEqual(page(fragment)["rows"], [])
        self.assertEqual(d.extract(b"<h3>Speed Cameras</h3><p>High St and First Ave</p>")["rows"], [])

    def test_prose_and_ambiguity(self):
        data = page("""<p>Our camera is located at the intersection of Queen St. and Elm Avenue.</p>
          <p>Additional cameras are proposed at Eastside Pkwy &amp; Third Street.</p>
          <p>WB and EB on County Road 18 at 50th Street</p>
          <p>NEB Redwood Blvd and Pine St (right turn only)</p>""")
        self.assertEqual(
            [(r["road"], r["direction"], r["status"]) for r in data["rows"]],
            [
                ("Queen St", "", "candidate"),
                ("Eastside Pkwy", "", "proposed"),
                ("County Road 18", "", "unclear"),
                ("Redwood Blvd", "NEB", "unclear"),
            ],
        )

    def test_disjoint_pairs(self):
        data = page(
            "<p>Current intersections include Spring St at Ocean Blvd and Bay St at Sunrise Road.</p>"
        )
        self.assertEqual(
            [(r["road"], r["cross"]) for r in data["rows"]],
            [("Spring St", "Ocean Blvd"), ("Bay St", "Sunrise Road")],
        )

    def test_mixed_enforcement(self):
        data = d.extract(b"<h1>Speed and red light cameras</h1><li>East Ave at Broad Street</li>")
        self.assertEqual(data["rows"][0]["status"], "mixed")

    def test_malformed_and_limits(self):
        for invalid in [
            b"",
            b"plain text",
            b"\0<div>",
            b"%PDF-1.4\nbroken",
            b"%PDF-" + b"a" * d.MAX_PDF,
        ]:
            with self.assertRaises(ValueError):
                d.extract(invalid)
        with patch.object(d, "MAX_ROWS", 1):
            data = page("<p>1st Avenue at Broad St</p><p>2nd Avenue at Main Street</p>")
            self.assertTrue(data["truncated"])
            self.assertEqual(len(data["rows"]), 1)
        self.assertTrue(page("<p>" + "x" * (d.MAX_LINE + 1) + "</p>")["truncated"])
        self.assertNotIn("secret", json.dumps(page("<p>secret@example.org</p>")))

    @unittest.skipUnless(shutil.which("pdftotext"), "Poppler required")
    def test_live_pdf_tool(self):
        data = pdf(
            [
                b"BT /F 14 Tf 15 190 Td (Speed camera locations only) Tj 0 -30 Td (School Road and Elm Rd) Tj ET",
                b"BT /F 14 Tf 15 190 Td (Red Light Camera Locations) Tj 0 -30 Td (Direction      Street           Cross Street) Tj 0 -20 Td (Westbound      US 19            South Main St) Tj ET",
            ]
        )
        result = d.extract(data)
        self.assertEqual(
            result,
            dict(
                kind="pdf",
                pages=2,
                truncated=False,
                rows=[
                    dict(
                        road="US 19", cross="South Main St", direction="WB", page=2, status="candidate"
                    )
                ],
            ),
        )

    def test_ocr_and_resource_limits(self):
        with patch.object(
            d,
            "_run",
            side_effect=[
                b"\f\f\f",
                b"image",
                b"Red Light Cameras\nBay Rd at Pine St",
                b"image",
                ValueError("OCR unavailable"),
            ],
        ) as run:
            data = d.extract(b"%PDF-1.4")
        self.assertEqual(run.call_count, 5)
        self.assertTrue(data["truncated"])
        self.assertEqual(data["rows"][0]["status"], "ocr")
        self.assertEqual(data["rows"][0]["page"], 1)

    def test_corridor_is_one_list_only(self):
        data = page("""<p>These cameras monitor intersections along North Shore Parkway (US 91):</p>
              <ul><li><p>21st Court&amp;</p></li><li><p>22nd Street</p></li></ul>
              <ul><li>Unrelated Avenue</li></ul>""")
        self.assertEqual(
            [(r["road"], r["cross"], r["status"]) for r in data["rows"]],
            [
                ("North Shore Parkway", "21st Court", "unclear"),
                ("North Shore Parkway", "22nd Street", "candidate"),
            ],
        )

    def test_dual_direction_numeric_and_explicit_column(self):
        data = page("""<li>105 Street &amp; First Ave (north and southbound lanes)</li>
                <li>106 St &amp; First Ave (southbound lanes only)</li>
                <table><tr><th>Intersection</th><th>Direction of Travel</th></tr>
                <tr><td>4th St and Lake Way</td><td>West</td></tr></table>""")
        self.assertEqual(
            [(r["road"], r["direction"]) for r in data["rows"]],
            [("105 Street", ""), ("106 St", "SB"), ("4th St", "WB")],
        )

    def test_incomplete_and_multiple_crossings(self):
        data = page("""<p>Cameras will go live at Pine Avenue (WB) at Maple Road and Lake Ave (NB) at 4th Street.</p>
            <p>Our sites include Elm St &amp; Lake Road, Spring Avenue &amp; River Drive, Main Street &amp; North Blvd.</p>
            <p>Oak &amp; Forest Avenues and Market Street &amp; Hall Road</p>""")
        self.assertEqual(
            [(r["road"], r["cross"]) for r in data["rows"]],
            [
                ("Pine Avenue", "Maple Road"),
                ("Lake Ave", "4th Street"),
                ("Elm St", "Lake Road"),
                ("Spring Avenue", "River Drive"),
                ("Main Street", "North Blvd"),
                ("Market Street", "Hall Road"),
            ],
        )
        self.assertEqual([r["status"] for r in data["rows"][:2]], ["proposed", "proposed"])

    def test_continuation_requires_matching_header_and_no_competing_topic(self):
        header = b"Direction    Street    Cross Street\n"
        text = (
            b"Red light cameras\n"
            + header
            + b"EB    Elm Road    Main Street\f"
            + header
            + b"NB    41st Street    Farm Road\fSpeed camera locations\n"
            + header
            + b"SB    Noted Road    High Avenue\f"
        )
        with patch.object(d, "_run", return_value=text):
            rows = d.extract(b"%PDF-1.4")["rows"]
        self.assertEqual([(r["page"], r["status"]) for r in rows], [(1, "candidate"), (2, "unclear")])

    def test_wrong_alias_and_hidden_rows(self):
        data = page("""<p>SR 5/High Street @ SR 50/Market Cross Road</p>
           <table><tr hidden><td>North Street</td><td>Silver Street</td></tr></table>
           <p>Contact police at Bay Road and Park Ave</p>""")
        self.assertEqual(
            [(r["road"], r["cross"]) for r in data["rows"]], [("High Street", "Market Cross Road")]
        )
