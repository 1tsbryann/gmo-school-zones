"""Reviewed numbered limits from official law, separate from route verification."""

import re
from html.parser import HTMLParser

from common import MIB, canonical, check, sha, whole

SD_URL = "https://sdlegislature.gov/api/Rules/Rule/70%3A01%3A02%3A68.html"
SD_TITLE = "70:01:02:68. Speed limits in school zones."
SD_LAYOUT = sha(b"SD 70:01:02:68 heading / numbered highway description, mph / source and authority v1")


class Body(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inside = False
        self.opened = False
        self.chunks = []

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            check(not self.opened, "multiple bodies")
            self.opened = self.inside = True
        elif self.inside and tag in ("p", "br", "div", "li"):
            self.chunks.append(" ")

    def handle_endtag(self, tag):
        if tag == "body":
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.chunks.append(data)

    def finish(self):
        self.close()
        check(self.opened and not self.inside, "incomplete text")
        return " ".join("".join(self.chunks).split())


def sd_sections(raw):
    parser = Body()
    parser.feed(raw.decode("utf-16le"))
    text = parser.finish()
    content, _, footer = text.partition(" Source: ")
    check(
        content.startswith(SD_TITLE + " ")
        and "General Authority:" in footer
        and "Law Implemented:" in footer,
        "unexpected rule heading or source",
    )
    heading, *subsections = re.split(r" \(([1-9]\d{0,2})\) ", content)
    check(heading.endswith(":") and len(subsections) >= 2, "missing conditions or numbered limits")
    sections = {}
    for number, clause in zip(subsections[::2], subsections[1::2], strict=True):
        check(number not in sections, "repeated section")
        m = re.fullmatch(
            r"((?:U\.?S\.? Highway|State Trunk Highway|Interstate Highway) .{5,410}?), ([1-9]\d?) miles per hour[.;]",
            clause,
        )
        check(m and " beginning " in m[1] and " then " in m[1], "unexpected highway provision")
        extent = sha(canonical([SD_TITLE, number, m[1]]))
        sections[number] = dict(
            fields={
                "extent": extent,
                "mph": whole(int(m[2]), 5, 85),
                "conditions": sha(heading.encode()),
            },
            paths=[],
            law="SD-70:01:02:68",
        )
    return sections


def geography(item):
    """Pin a provision's existence and exact extent without inheriting its speed or hours."""
    check(item["law"] in ("SD-70:01:02:68", "Pinecrest-FL"), "unsupported law")
    return sha(canonical([item["law"], item["fields"]["extent"]]))


ARLINGTON_URL = (
    "https://www.arlingtonva.us/Government/Programs/Transportation/"
    "Vision-Zero/Action/Tools-and-Guidelines/Tools/Slow-Zones"
)
ARLINGTON_LAYOUT = sha(b"Arlington slow zone description and safety benefits v1")


def arlington(raw):
    # Bind the entire description. A wording change invalidates the reviewed
    # claim even if a number still appears somewhere in the new paragraph.
    parser = Body()
    parser.feed(raw.decode("utf-8-sig"))
    text = parser.finish()
    labels = ("Purpose ", "Description ", "Safety Benefits", "Street Types and Context")
    check(all(text.count(word) == 1 for word in labels), "ambiguous policy sections")
    positions = [text.index(word) for word in labels]
    check("Slow Zones" in text[: positions[0]] and positions == sorted(positions), "unexpected policy")
    description = text[positions[1] : positions[2]].strip()
    check(60 < len(description) < 5000, "empty or truncated description")
    return {"static": dict(paths=[], fields=dict(terms=sha(canonical(description))))}


# Pin adopted public documents as a whole. A replacement must invalidate
# dependent claims even if its title or numeric limit is unchanged.
PDF_LAYOUT = sha(b"approved agency document / exact reviewed digest v1")


def document(raw):
    check(raw.startswith(b"%PDF-") and b"%%EOF" in raw[-1024:], "incomplete public document")
    return {"document": dict(paths=[], fields=dict(digest=sha(raw)))}


def query(spec, download):
    if spec["adapter"] == "reviewed-document":
        observed = document(download(spec["endpoint"], limit=16 * MIB))
        digest = observed["document"]["fields"]["digest"]
        # Return changed evidence to the withdrawal path. An ordinary network
        # outage instead preserves the last known receipt without renewing it.
        return observed, PDF_LAYOUT if digest == spec["approved_digest"] else digest
    if spec["adapter"] == "arlington-policy":
        check(spec["endpoint"] == ARLINGTON_URL, "unexpected publisher")
        records = arlington(download(ARLINGTON_URL, limit=2 * MIB))
        whole(len(records), spec["minimum"], spec["maximum"])
        return records, ARLINGTON_LAYOUT
    if spec["adapter"] == "pinecrest-terms":
        check(spec["endpoint"] == PINE_URL, "unexpected publisher")
        records = pinecrest(download(PINE_URL, limit=2 * MIB))
        whole(len(records), spec["minimum"], spec["maximum"])
        return records, PINE_LAYOUT
    check(spec["adapter"] == "sd-school-rule" and spec["endpoint"] == SD_URL, "unknown legal inventory")
    records = sd_sections(download(SD_URL, limit=MIB))
    whole(len(records), spec["minimum"], spec["maximum"])
    return records, SD_LAYOUT


PINE_URL = "https://www.pinecrest-fl.gov/Government/Police/School-Zone-Camera-Safety-Program"
PINE_LAYOUT = sha(b"Pinecrest police FAQ / marked block table / travel and separate school windows v1")
PINE_HEADING = "Which School Zones are camera enforced in The Village of Pinecrest?"


class Cells(HTMLParser):
    """Read complete, visible paragraphs in the published location table only."""

    def __init__(self):
        super().__init__()
        self.records = []
        self.cell = None
        self.buffer = None
        self.table = 0
        self.complete = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table += 1
        if tag == "td":
            check(self.cell is None and self.table == 1, "unexpected location cell")
            self.cell = []
        if tag == "p" and self.cell is not None:
            check(self.buffer is None, "nested location paragraph")
            self.buffer = []
        if tag == "br" and self.buffer is not None:
            self.buffer.append(" ")

    def handle_endtag(self, tag):
        if tag == "p" and self.buffer is not None:
            text = " ".join("".join(self.buffer).split())
            if text:
                self.cell.append(text)
            self.buffer = None
        if tag == "td":
            check(self.buffer is None and self.cell is not None, "truncated location cell")
            if self.cell:
                self.records.append(self.cell)
            self.cell = None
        if tag == "table":
            check(self.table == 1 and self.cell is None, "truncated location table")
            self.table = 0
            self.complete = True

    def handle_data(self, data):
        if self.buffer is not None:
            self.buffer.append(data)
        elif self.cell is not None:
            check(not data.strip(), "unparsed location content")


def pinecrest(raw):
    page = raw.decode("utf-8")
    check(page.count(PINE_HEADING) == 1, "unrecognized speed zone report")
    _, _, section = page.partition(PINE_HEADING)
    table, end, _ = section.partition("</table>")
    check(end and len(table) < 80000, "missing or oversized location table")
    parser = Cells()
    parser.feed(table + end)
    parser.close()
    check(parser.complete, "missing table")
    result = {}
    for parts in parser.records:
        check(
            len(parts) >= 5 and parts[1] in ("Location & Times", "Locations & Times"),
            "unexpected school group",
        )
        school = sha(parts[0].encode())
        # The number before mph is the only speed. A camera service window
        # must never be used to derive the period of a speed restriction.
        hours = [
            s
            for s in parts[2:]
            if "bound traffic" not in s and not s.lower().startswith("photo enforcement")
        ]
        limit = sorted({int(v) for s in hours for v in re.findall(r"\b(\d{1,2})\s*mph\b", s, re.I)})
        group = sha(canonical(parts))
        locations = [s for s in parts[2:] if "bound traffic" in s]
        check(locations, "missing street")
        for text in locations:
            m = re.fullmatch(
                r"(\d{3,5})th BLK to (\d{3,5})th (?:BLK )?SW (\d+)(?:st|nd|rd|th) (St|Ave)\.? (East and West|North and South)bound traffic\.?",
                text,
                re.I,
            )
            check(m, "unexpected block or travel description")
            extent = sha(canonical([school, text]))
            identifier = extent[:24]
            check(identifier not in result, "duplicate listing")
            result[identifier] = dict(
                paths=[],
                law="Pinecrest-FL",
                fields=dict(
                    extent=extent,
                    terms=group,
                    mph=limit,
                    blocks=sorted((int(m[1]), int(m[2]))),
                    road=f"SW {int(m[3])} {m[4].upper()}",
                    axis="EW" if m[5].lower().startswith("east") else "NS",
                ),
            )
    return result
