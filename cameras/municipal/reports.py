"""Strict readers for reviewed police report layouts, with current agency context."""

import re

from document_text import _run
if __package__:
    from .inventory import COMPASS, AgencyPage, clean, fingerprint, require, sha
else:
    from inventory import COMPASS, AgencyPage, clean, fingerprint, require, sha


def page_text(raw, policy, context):
    """One reviewed page only. An updated file cannot silently change semantics."""
    require(
        500 <= len(raw) <= 12_000_000
        and raw.startswith(b"%PDF-")
        and b"%%EOF" in raw[-512:]
        and sha(raw) == policy["documentDigest"],
        "changed or incomplete agency report",
    )
    latest = AgencyPage.parse(context)
    a, b = policy["contextStart"], policy["contextStop"]
    require(latest.count(a) == 1, "missing agency context")
    tail = latest.partition(a)[-1]
    require(b in tail, "missing agency boundary")
    area = tail.partition(b)[0]
    require(
        "<suppressed>" not in area and fingerprint(area) == policy["contextDigest"],
        "updated agency context requires review",
    )
    page = str(policy["page"])
    text = _run("pdftotext", ["-enc", "UTF-8", "-layout", "-f", page, "-l", page, "-", "-"], raw)
    require(100 < len(text) < 120_000, "unexpected agency report size")
    return clean(text.decode())


def approaches(section, policy):
    # A location can wrap around the two numeric cells in a PDF's visual layout.
    # Preserve row IDs and require exactly one positive citation count per row.
    parts = re.split(r"\b([A-Z]{2}[0-9]{2,4})\b", section.strip())
    require(not parts[0] and len(parts) > 1, "unexpected text before camera records")
    require(len(set(parts[1::2])) == len(parts[1::2]), "duplicate agency code")
    for item in parts[2::2]:
        pair = list(re.finditer(r"(?<!\S)([0-9]+(?:,[0-9]{3})*) +([0-9]+)(?!\S)", item))
        require(len(pair) == 1, "ambiguous report statistics")
        counts = pair[0]
        count = counts.group(1)
        label = clean(item[: counts.start()] + " " + item[counts.end() :])
        match = re.fullmatch("(" + COMPASS + r") (.+)", label, re.I)
        require(match, "missing movement")
        code, roads = match.groups()
        yield roads, code, "confirmed" if int(count.replace(",", "")) else "held"


def bullets(section, policy):
    # Explicitly declared route names can be carried within this one roster.
    # Missing names and contradictory aliases cannot be filled from other sources.
    rows = section.strip().split("•")
    require(not rows[0] and len(rows) > 1, "invalid list format")
    aliases = {}
    pairs = []
    for item in rows[1:]:
        pair = []
        for road in item.strip().split(policy["separator"]):
            match = re.fullmatch(r"(SR [0-9]+) \(([^()]+)\)", road)
            if match:
                code, label = match.groups()
                require(aliases.setdefault(code, label) == label, "contradictory route names")
                road = code
            pair.append(road)
        require(len(pair) == 2, "unclear road pair")
        pairs.append(pair)
    for pair in pairs:
        yield policy["separator"].join(aliases.get(r, r) for r in pair), None, "confirmed"


def series(section, policy):
    """Intersection titles above historical rows must also match a current city exhibit."""
    require(policy.get("exhibitDigest"), "current exhibit required")
    years = " ".join(map(str, range(policy["firstYear"], policy["lastYear"] + 1)))
    require(3 <= len(years) <= 200, "invalid review years")
    for label in re.findall(
        r"(?:^| )([A-Za-z0-9.]+ *(?:&|/) *[A-Za-z0-9.]+) " + years + r"\b", section.strip()
    ):
        yield label, None, "confirmed"


READERS = {"approaches": approaches, "bullet": bullets, "series": series}
