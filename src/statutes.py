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
    check(item["law"] == "SD-70:01:02:68", "unsupported law")
    return sha(canonical([item["law"], item["fields"]["extent"]]))


def query(spec, download):
    check(spec["adapter"] == "sd-school-rule" and spec["endpoint"] == SD_URL, "unknown legal inventory")
    records = sd_sections(download(SD_URL, limit=MIB))
    whole(len(records), spec["minimum"], spec["maximum"])
    return records, SD_LAYOUT
