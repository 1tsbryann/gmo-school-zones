"""Structured Florida agency rosters. Catalog headings are never travel bearings."""

import datetime as dt
import functools
import hashlib
import html
import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


DIRECTIONS = {
    "North": 0,
    "East": 90,
    "South": 180,
    "West": 270,
    "NB": 0,
    "EB": 90,
    "SB": 180,
    "WB": 270,
}


def tidy(part):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", part)).split())


def fragment(raw, head, tail):
    text = raw.decode()
    require(text.count(head) == 1, "missing or repeated start")
    part = text.split(head)[1]
    require(tail in part, "missing end")
    part = part.split(tail, 1)[0]
    require(80 < len(part) < 150000, "section size")
    return part


def elements(tag, part):
    return re.findall(rf"<{tag}\b[^>]*>(.*?)</{tag}>", part, re.I | re.S)


def token(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class Observation:
    street: str
    cross: str
    angle: int
    key: str = ""
    pin: tuple = None
    end: str = ""
    start: str = ""
    restricted: bool = False

    def __post_init__(self):
        for text in (self.street, self.cross):
            require(
                2 < len(text) < 94 and re.fullmatch(r"[a-zA-Z0-9 .'/()-]+", text), "invalid road field"
            )
            require(
                not re.search(
                    r"\b(speed|school(?! (?:Rd|Road)\b)|planned|proposed|warning|pending|pilot|turns?|deactivated|LHT|retired|inactive|disabled|suspended|future|test|closed|removed)\b",
                    text,
                    re.I,
                ),
                "changed scope",
            )
        require(self.angle in DIRECTIONS.values(), "unknown direction")

    def fingerprint(self):
        facts = asdict(self)
        facts.pop("end")
        return token(facts)


def corridor(part, aliases):
    """One installed corridor, an explicit shared travel direction and a list of crossings."""
    text = tidy(part)
    scope = re.fullmatch(
        r"Automated safety photo-enforcement systems have been installed at the following "
        r"intersections along ([^:]+): (.+) The safety cameras monitor (north|east|south|west)bound "
        r"traffic\. The cameras capture data .+ after the signal turns red\. .+",
        text,
    )
    require(scope and scope[1] in aliases, "unreviewed corridor or operation")
    require(
        not re.search(
            r"\b(no longer|end(?:ed|ing)?|suspended|discontinued|proposed|planned|warning|closed|inactive|removed|retired|pending|only|except|limit(?:ed)?|speed|future)\b",
            text,
            re.I,
        ),
        "corridor scope changed",
    )
    labels = [tidy(item) for item in elements("li", part)]
    require(
        labels and len(elements("ul", part)) == 1 and " ".join(labels) == scope[2],
        "incomplete corridor list",
    )
    for label in labels:
        malformed = label.endswith("&")
        yield Observation(
            aliases[scope[1]],
            label.removesuffix("&").strip(),
            DIRECTIONS[scope[3].title()],
            restricted=malformed,
        )


def directional_faq(raw):
    """Compact civic FAQ lists can share one road pair across multiple bearings."""
    text = raw.decode()
    require("automatic camera monitoring a traffic signal" in text and "light is red" in text, "scope")
    headings = re.split(r"Where are the cameras located\?\s*</button>", text)
    require(len(headings) == 2, "missing or repeated camera FAQ")
    body, marker, _ = headings[1].partition("Police Department - Intersection Safety Camera Program")
    require(marker and len(body) < 30000 and len(elements("ul", body)) == 1, "changed camera section")
    lines = [tidy(raw_line) for raw_line in elements("li", body)]
    require(lines and " ".join(lines) == tidy(body), "incomplete FAQ")
    bearing = r"(?:North|South|West|East)(?:bound)?"
    for line in lines:
        match = re.fullmatch(
            rf"({bearing}(?:, {bearing})?(?: and {bearing})?) (?:on )?(.+?) (?:at|and) (.+)", line
        )
        require(match and match[1].endswith("bound"), "changed FAQ direction")
        directions = [DIRECTIONS[d.removesuffix("bound")] for d in re.split(r", | and ", match[1])]
        require(len(set(directions)) == len(directions), "repeated direction")
        # A grouped list can describe both roads. Keep the literal pair in the
        # receipt and never infer which road a side movement belongs to.
        require(
            not re.search(
                r"\b(?:previous|former|ended|off|not|only|except|restricted|closed|late|new|future|pending|coming|scheduled|temporary|delay|soon|removed)\b",
                line,
                re.I,
            ),
            "unreviewed direction qualifiers",
        )
        grouped = len(directions) > 1 and abs(directions[0] - directions[1]) != 180
        restricted = (
            grouped
            or len(directions) > 2
            or " at " not in line
            or any(
                "/" in part or "(" in part or " at " in part or " and " in part
                for part in match.group(2, 3)
            )
        )
        for az in directions:
            yield Observation(match[2], match[3], az, restricted=restricted)


CORRIDORS = {"pcpd": {"Pinecrest Parkway (US 1)": "S Dixie Hwy"}}


def markup(key, raw):
    if key == "av":
        yield from directional_faq(raw)
    elif key == "pcpd":
        part = fragment(raw, "Red Light Camera Safety Program</h1>", "Frequently Asked Questions</h2>")
        yield from corridor(part, CORRIDORS[key])
    elif key == "tampa":
        part = fragment(
            raw, "The intersections with camera installations are listed below.", "QUESTIONS:"
        )
        text = tidy(part)
        head = "Each intersection is marked clearly with signs."
        require(text.startswith(head), "scope")
        entries = re.split(r"(?:^| )([0-9]{1,3})\. ", text[len(head) :].strip())
        require(not entries[0], "bad table start")
        for i in range(1, len(entries), 2):
            require(int(entries[i]) == (i + 1) // 2, "missing row")
            m = re.fullmatch(r"(North|South|East|West)bound (.+?) at (.+)", entries[i + 1].rstrip("."))
            require(m, "unknown installation description")
            yield Observation(m[2], m[3], DIRECTIONS[m[1]])
    elif key == "mb":
        part = fragment(raw, "Direction of Travel", "Important Violation Information")
        require("conducts Camera Photo and Video Red Light Enforcement" in tidy(raw.decode()), "scope")
        for tr in elements("tr", part):
            pair, heading = map(tidy, elements("td", tr))
            street, cross = pair.split(" & ")
            yield Observation(street, cross, DIRECTIONS[heading])
    elif key == "hcso":
        part = fragment(
            re.sub(rb'aria-label="[^"]*"', b"", raw),
            "Where are the red-light cameras located?",
            "Why did I receive a Notice of Violation?",
        )
        for li in elements("li", part):
            m = re.fullmatch(r"(.+?) & (.+?) \(([NEWS]B(?:, [NEWS]B)*)\)", tidy(li))
            require(m, "new sheriff's format")
            for heading in m[3].split(", "):
                yield Observation(m[1], m[2], DIRECTIONS[heading])
    elif key == "sib":
        part = fragment(
            raw, "Where are the red-light cameras located?", "How do red-light cameras work?"
        )
        for li in elements("li", part):
            text = tidy(li)
            if re.fullmatch(r"Eastbound .+? at Signaled Pedestrian Crosswalk \(\d+ block\)", text):
                yield Observation(
                    text.split(" at ")[0], "Pedestrian crossing", 90, key=token(text), restricted=True
                )
                continue
            m = re.fullmatch(
                r"(.+?) (?:and|&) (.+?) \(((?:north and )?south|north)bound lanes(?: only)?\)", text
            )
            require(m, "changed lane description")
            for name in m[3].split(" and "):
                yield Observation(m[2], m[1], DIRECTIONS[name.title()])
    else:
        raise ValueError("unsupported publisher")


def pdf_text(raw):
    require(
        raw.startswith(b"%PDF-") and b"%%EOF" in raw[-300:] and len(raw) < 12_000_000, "invalid PDF"
    )
    text = subprocess.run(
        ["pdftotext", "-layout", "-", "-"],
        input=raw,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=25,
        check=True,
    ).stdout
    require(100 < len(text) < 4_000_000, "extracted report size")
    return text.decode()


def numeric_date(text):
    return dt.datetime.strptime(text, "%m/%d/%Y").date().isoformat()


def pdf_rows(key, text):
    if key == "oc":
        require(
            text.lstrip().startswith("Orange County Red Light Camera & Intersection Information Table"),
            "county heading",
        )
        require("Turn off Date" in text and "GPS Coordinates" in text, "county columns")
        for line in text.split("Turn off Date", 1)[1].splitlines()[1:]:
            if not line.strip():
                continue
            m = re.fullmatch(
                r"\s*(OC\d{2,4}) +(\S+) +(\S+) +([NESW]B) +(.+?) {2,}(.+?) +([.0-9]+) +(-[.0-9]+) *",
                line,
            )
            require(m, "unexpected camera row")
            begin = numeric_date(m[2])
            end = (
                ""
                if m[3] == "Present"
                else (m[3] if re.fullmatch(r"20[012]\d", m[3]) else numeric_date(m[3]))
            )
            require(not end or end >= begin, "end precedes service")
            x, y = float(m[8]), float(m[7])
            require(-82 < x < -80 and 28 < y < 29, "county outside region")

            def strip(v):
                return re.sub(r"\s*\((?:LHT|Left Turns?)\)", "", v, flags=re.I)

            street, cross = map(strip, (m[5], m[6]))
            yield Observation(
                street,
                cross,
                DIRECTIONS[m[4]],
                m[1],
                (x, y),
                end,
                begin,
                (street, cross) != (m[5], m[6]),
            )
    elif key == "osc":
        require(text.startswith("Osceola County - Red Light Camera Intersections"), "county heading")
        require("Camera #" in text and "Cross Street" in text, "county columns")
        for line in text.split("Cross Street", 1)[1].splitlines():
            if not line.strip() or re.fullmatch(r"\d{1,2}/\d{4}", line.strip()):
                continue
            m = re.fullmatch(r" *(\d+) +(North|South|East|West)bound +(.+?) {2,}(.+?) *", line)
            require(m, "unexpected camera row")
            yield Observation(
                m[3].removesuffix(" (LHT)"),
                m[4],
                DIRECTIONS[m[2]],
                m[1],
                restricted=m[3].endswith(" (LHT)"),
            )
    else:
        raise ValueError("unsupported document")


def parse(key, raw):
    return _checked(pdf_rows(key, pdf_text(raw)) if key in ("oc", "osc") else markup(key, raw))


def _checked(observations):
    records = list(observations)
    ids = [r.key or r.fingerprint() for r in records]
    require(
        0 < len(ids) <= 400 and len(set(ids)) == len(ids), "empty, oversized or duplicate inventory"
    )
    return records


@functools.lru_cache(maxsize=1)
def _review_urls():
    """Bind receipts to the registered original publisher, including the URL path."""
    index = {}
    for line in Path(__file__).with_name("sources.jsonl").read_text().splitlines():
        source = json.loads(line)
        key = source["id"].removeprefix("fl-")
        if key in {"av", "pcpd", "mb", "sib", "hcso", "tampa", "oc", "osc"}:
            require(source["url"] not in index, "ambiguous source URL")
            index[source["url"]] = key
    return index


def review_pairs(url, raw, *, include_ended=False):
    """Join document spellings back to structured roster receipts for comparison.

    The caller must check source ID, receipt, current status and expiry against the
    actual release. A receipt alone never authorizes an installation or direction.
    With include_ended, compare the final field to the ledger's exact ended
    value (an empty string when absent). End dates can change without changing
    the fingerprint. Omit ended rows when the caller cannot check the date.
    """
    key = _review_urls().get(url)
    if not key:
        return []
    try:
        if key in {"oc", "osc"}:
            # Match the discovery reader's process limits. Never use OCR for this join.
            from document_text import _run

            require(raw.startswith(b"%PDF-") and b"%%EOF" in raw[-300:], "wrong format")
            require(len(raw) < 12_000_000, "oversize table")
            text = _run("pdftotext", ["-q", "-layout", "-enc", "UTF-8", "-", "-"], raw)
            require(100 < len(text) < 4_000_000, "bad text")
            rows = _checked(pdf_rows(key, text.decode()))
        else:
            rows = parse(key, raw)
    except (ValueError, KeyError, IndexError, OSError, ImportError, subprocess.SubprocessError):
        return []
    result = []
    for row in rows:
        if row.end and not include_ended:
            continue
        first = row.street
        if key in CORRIDORS:
            # A shared heading names the entire corridor and its route number.
            names = [s for s, street in CORRIDORS[key].items() if street == first]
            if len(names) != 1:
                continue
            first = names[0].partition(" (")[0]
        # Compare the literal first street from each named column. Other route
        # designations can refer to only one arm of the intersection.
        a, b = (value.split("/", 1)[0].strip() for value in (first, row.cross))
        direction = ("NB", "EB", "SB", "WB")[row.angle // 90]
        link = ("fl-" + key, a, b, direction, row.fingerprint())
        result.append((*link, row.end) if include_ended else link)
    return result
