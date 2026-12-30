"""Match public agency camera rosters to the offline US Census road graph."""

import argparse
import collections
import datetime as dt
import functools
import gzip
import hashlib
import html
import json
import math
import re
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TODAY = dt.datetime.now(dt.timezone.utc).date()
DESIGNATORS = {
    "STREET": "ST",
    "AVENUE": "AVE",
    "BOULEVARD": "BLVD",
    "PARKWAY": "PKWY",
    "ROAD": "RD",
    "DRIVE": "DR",
    "HIGHWAY": "HWY",
    "LANE": "LN",
    "CIRCLE": "CIR",
    "PLACE": "PL",
    "SQUARE": "SQ",
    "TERRACE": "TER",
    "COURT": "CT",
    "EXPRESSWAY": "EXPY",
    "CENTER": "CTR",
    "JUNIOR": "JR",
    "MOUNT": "MT",
    "EXTENSION": "EXT",
    "NORTH": "N",
    "EAST": "E",
    "SOUTH": "S",
    "WEST": "W",
    "NORTHEAST": "NE",
    "NORTHWEST": "NW",
    "SOUTHEAST": "SE",
    "SOUTHWEST": "SW",
}
COMPASS = {"N": 0, "E": 90, "S": 180, "W": 270, "NE": 45, "SE": 135, "SW": 225, "NW": 315}
DIRECTION = r"(?:NORTH|SOUTH|EAST|WEST)(?:BOUND)|(?:N|S|E|W|NE|SE|NW|SW)B"
DIRECTION = "(?:" + DIRECTION + ")"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(obj):
    return hashlib.sha256(encode(obj)).hexdigest()


def get(url):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "GMO-Maps public camera ledger (+https://github.com/1tsbryann/gmo-school-zones)"
        },
    )
    with urllib.request.urlopen(req, timeout=24) as resp:
        check(resp.status == 200 and resp.url.startswith("https://"), "invalid response")
        check(
            urllib.parse.urlsplit(resp.url).hostname == urllib.parse.urlsplit(url).hostname,
            "publisher changed",
        )
        body = resp.read(3_000_001)
        check(
            100 < len(body) <= 3_000_000
            and int(resp.headers.get("content-length", len(body))) == len(body),
            "invalid size",
        )
        return body


@functools.lru_cache(maxsize=70000)
def norm(name):
    text = re.sub(
        r"(\d)\s+(ST|ND|RD|TH)\s+(?=STREET|AVENUE|ROAD|DRIVE|AVE|PL|ST\b|RD\b)", r"\1\2 ", name.upper()
    )
    text = re.sub(r"(\d)(?:ST|ND|RD|TH)\b", r"\1", text)
    text = re.sub(
        r"\b(FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH)\b",
        lambda m: str(
            "FIRST SECOND THIRD FOURTH FIFTH SIXTH SEVENTH EIGHTH NINTH TENTH".split().index(m[1]) + 1
        ),
        text,
    )
    return " ".join(DESIGNATORS.get(word, word) for word in re.findall("[A-Z0-9]+", text))


@functools.lru_cache(maxsize=40000)
def aliases(name):
    words = norm(name).split()
    options = {tuple(words)}
    # An omitted cardinal or suffix is usable only if the resulting pair
    # has one geographic solution. Do not swap conflicting explicit cardinals.
    if len(words) > 1 and words[0] in COMPASS:
        options.add(tuple(words[1:]))
    if len(words) > 1 and words[-1] in COMPASS:
        options.add(tuple(words[:-1]))
    for road in list(options):
        if (
            len(road) > 2
            and road[-1] in COMPASS
            and road[-2]
            in ("RD", "ST", "HWY", "PKWY", "BLVD", "DR", "AVE", "LN", "WAY", "CT", "PL", "CIR", "PIKE")
        ):
            options.add(road[:-2] + road[-1:])
        if len(road) > 1 and road[-1] in (
            "RD",
            "ST",
            "HWY",
            "PKWY",
            "BLVD",
            "DR",
            "AVE",
            "LN",
            "WAY",
            "CT",
            "PL",
            "CIR",
            "PIKE",
        ):
            options.add(road[:-1])
    forms = {" ".join(a) for a in options if a and not (len(a) == 1 and a[0] in COMPASS)}
    route = re.fullmatch(r"(?:US|STATE) (?:HWY|RTE|ROUTE) ([0-9]+[A-Z]?)", norm(name))
    if route:
        forms.add("ROUTE " + route[1])
        forms.add("HWY " + route[1])
        if norm(name).startswith("US "):
            forms.update(("US ROUTE " + route[1], "US " + route[1]))
        else:
            forms.add("SR " + route[1])
    return frozenset(forms)


def network(spec, entries):
    relevant = {
        t
        for pair, d in entries
        for street in pair
        for name in street.split("/")
        for t in requested(name)
    }
    blob = (ROOT / (spec["county"] + ".json.gz")).read_bytes()
    graph = json.loads(gzip.decompress(blob))
    w, s, e, n = graph["bounds"][spec["place"]]
    lookup = collections.defaultdict(list)
    for node, x, y, names in graph["nodes"]:
        if not (w - 0.0006 <= x <= e + 0.0006 and s - 0.0006 <= y <= n + 0.0006):
            continue
        for a, aa in names:
            for b, bb in names:
                if a == b:
                    continue
                for one in aliases(a).union(*(aliases(q) for q in aa)):
                    if one not in relevant:
                        continue
                    for two in aliases(b).union(*(aliases(q) for q in bb)):
                        if one != two:
                            lookup[one, two].append((node, x, y, norm(a), norm(b)))
    return lookup, digest(graph)


def distance(a, b):
    return math.hypot((a[1] - b[1]) * 111300 * math.cos(math.radians(a[2])), (a[2] - b[2]) * 111300)


def requested(name):
    words = norm(name).split()
    yield " ".join(words)
    # A publisher may include an honorific absent in TIGER.
    # The match still requires an exact cross street and compact topology.
    if "JR" in words:
        yield " ".join(x for x in words if x != "JR")


def junction(lookup, streets):
    found = set()
    for a in streets[0].split("/"):
        for b in streets[1].split("/"):
            for x in requested(a):
                for y in requested(b):
                    found.update(lookup.get((x, y), ()))
    if not found or len(found) > 16:
        return None
    # Choose an actual graph node only if the entire crossing is compact.
    if max(distance(i, j) for i in found for j in found) > 65:
        return None
    return min(found, key=lambda i: (max(distance(i, j) for j in found), i))


def plain(raw):
    a = re.sub(r"<(script|style)\b[^>]*>.*?</\1\s*>", " ", raw, flags=re.I | re.S)
    b = re.sub(
        r"<(?:br|hr|/?(?:p|h\d|div|tr|li|ul|section|summary|details))\b[^>]*>", "\n", a, flags=re.I
    )
    c = html.unescape(re.sub(r"<[^>]+>", " ", b)).replace("\u200b", "")
    return [" ".join(x.split()) for x in c.splitlines() if x.strip()]


def section(spec, raw):
    lines = plain(raw.decode("utf8"))
    pattern = spec.get("startPattern") or re.escape(spec["start"])
    starts = [i for i, t in enumerate(lines) if re.search(pattern, t)]
    check(len(starts) == 1, "unrecognized or repeated agency section")
    pos = starts[0] + 1
    end = next((i for i in range(pos, len(lines)) if lines[i].startswith(spec["end"])), None)
    check(end is not None, "missing section end")
    rows = lines[pos:end]
    check(
        spec["minimum"] <= len(rows) <= 180 and all(0 < len(s) <= 165 for s in rows),
        "incomplete roster",
    )
    return rows


def bearing(d):
    if d is None:
        return None
    word = d.upper().removesuffix("OUND").removesuffix("B")
    return COMPASS[DESIGNATORS.get(word, word)]


def split_pair(line):
    line = re.sub(r"\s*\((?:Maryland )?Route [\d/]+\)", "", line)
    line = re.sub(r"\s*\(\d+ approach(?:es)?\)$", "", line)
    line = line.strip(" •")
    # Do not interpret a road suffix or a direction contained in a route
    # number as the heading of the controlled lane.
    direction = None
    tail = re.search(r",?\s*\((" + DIRECTION + r"(?: and " + DIRECTION + r")?)\)$", line, re.I)
    if tail:
        line = line[: tail.start()]
        direction = tail[1]
    pair = re.split(r"\s+(?:at|and|&|@)\s+", line, maxsplit=1, flags=re.I)
    if len(pair) == 1:
        pair = line.split(" / ", 1)
    check(len(pair) == 2, "street pair not recognized")
    for side in (0, 1):
        pair[side] = pair[side].strip(" ,.-")
        head = re.match(r"^(" + DIRECTION + r")\s+", pair[side], re.I)
        if head:
            if side == 0:
                direction = head[1]
            pair[side] = pair[side][head.end() :]
        tail = re.search(r"\s+(" + DIRECTION + r")$", pair[side], re.I)
        if tail:
            if side == 0:
                direction = tail[1]
            pair[side] = pair[side][: tail.start()]
        check(bool(norm(pair[side])) and len(pair[side]) <= 72, "bad street name")
    for d in re.split(" and ", direction, flags=re.I) if direction else [None]:
        yield pair, bearing(d)


def parse(spec, raw):
    rows = section(spec, raw)
    kind = spec["format"]
    if kind == "annual":
        # The first annual table lists red light infractions, then a school
        # subtotal and prior annual tables. Stop before the first subtotal.
        start = rows.index("Camera Location")
        check(rows[start + 1 : start + 3] == ["Direction", "Collisions"], "unknown enforcement table")
        year = int(rows[start - 1])
        check(0 <= TODAY.year - year <= 1, "retrospective table too old")
        entries = rows[start + 3 :]
        check(len(entries) % 4 == 0, "incomplete annual report rows")
        for label, direction, collisions, issued in zip(*[iter(entries)] * 4):
            check(
                direction in ("North", "East", "West", "South")
                and collisions.isdigit()
                and int(issued.replace(",", "")) > 0,
                "annual report field change",
            )
            yield from split_pair(direction + "bound " + label)
        return
    if kind == "county":
        for row in rows:
            m = re.fullmatch(r"(.+) (" + DIRECTION + ")", row, re.I)
            check(m, "invalid county row")
            clean = re.sub(r"Route (\d+) \(([^()]+)\)", r"Route \1 / \2", m[1])
            clean = re.sub(r"Route (\d+)/(\d+)", r"Route \1 / Route \2", clean)
            yield from split_pair(m[2] + " " + clean)
        return
    if kind == "locations":
        check(rows.pop(0) in ("Location", "Locations"), "missing title")
    if kind == "directions":
        current = None
        for line in rows:
            if " & " in line:
                (current,) = split_pair(line)
                current = current[0]
            else:
                m = re.fullmatch("(" + DIRECTION + r") (.+)", line, re.I)
                check(current and m and m[2] in current, "unmatched approach")
                yield [m[2], current[1 - current.index(m[2])]], bearing(m[1])
        return
    if kind == "grouped":
        road = None
        for line in rows:
            if line.startswith("at "):
                m = re.fullmatch(r"at (.+?) (?:- )?(" + DIRECTION + ")", line, re.I)
                check(m and road, "grouped roster changed")
                yield [road, m[1]], bearing(m[2])
            else:
                m = re.fullmatch(r"(.+) \(Route [\d/]+\)", line)
                check(m, "missing road title")
                road = m[1]
        return
    if kind == "paired":
        for line in rows:
            if line.lower().count(" at ") == 2:
                for sub in line.split(" and "):
                    yield from split_pair(sub)
            elif re.match("^" + DIRECTION + " and " + DIRECTION + " ", line, re.I):
                first, rest = line.split(" and ", 1)
                yield from split_pair(first + " " + rest.split(" ", 1)[1])
                yield from split_pair(rest)
            else:
                yield from split_pair(line)
        return
    check(kind in ("pairs", "locations", "numbered"), "unknown parser")
    for line in rows:
        if kind == "numbered":
            line = re.sub(r"^\d+\.\s*", "", line)
        yield from split_pair(line)


def references(spec, raw):
    check(spec.get("validation"), "no GIS context")
    data = json.loads(raw)
    check(
        not data.get("exceededTransferLimit")
        and data.get("geometryType", "esriGeometryPoint") == "esriGeometryPoint",
        "GIS layer changed",
    )
    refs = []
    for row in data["features"]:
        a = row["attributes"]
        if a["Retired"] or a["Active"] not in ("", "Y", "Yes"):
            continue
        refs.append((norm(a["Street"]), norm(a["IntersectingStreet"]), bearing(a["Direction"])))
    check(len(refs) >= spec["minimum"], "partial GIS response")
    return refs


def match(refs, streets, d):
    def same(x, y):
        return norm(x) in aliases(y) or norm(y) in aliases(x)

    return any(d == h and same(streets[0], a) and same(streets[1], b) for a, b, h in refs)


def generate(spec, body, asset=None):
    refs = references(spec, asset) if spec.get("validation") else None
    entries = list(parse(spec, body))
    check(len(entries) >= spec["minimum"], "missing street pairs")
    roads, hash_ = network(spec, entries)
    today = dt.date.fromisoformat(spec["manual"]) if "manual" in spec else TODAY
    cap = dt.date.fromisoformat(spec["reviewThrough"])
    check(today <= cap, "renewal required")
    expiry = str(min(today + dt.timedelta(days=90), cap))
    src = dict(
        id=spec["id"],
        jurisdiction=spec["place"],
        state=spec["state"],
        url=spec["url"],
        date=str(today),
        interval=14,
        reported=len(entries),
        unit="agency roster entries after separating published directions",
        receipt=digest(entries),
        geography=hash_,
        reviewThrough=str(cap),
        license="Agency roster facts only and public-domain U.S. Census Bureau 2026 TIGER/Line reference intersections. No map assets, vendor locations or third-party geometry.",
        shortLicense="Public roster facts + U.S. Census Bureau 2026 TIGER/Line geometry",
    )
    if refs:
        src["corroboration"] = spec["validation"]
        src["layerReceipt"] = digest(sorted(refs))
    if "manual" in spec:
        src["manual"] = spec["manual"]
    if "confirmation" in spec:
        src["confirmation"] = spec["confirmation"]
    records = []
    for pair, d in entries:
        # Only explicit, unambiguous status tags may retire an existing ID.
        tag = re.search(r"\s+\((retired|removed|inactive|withdrawn|pending|planned)\)$", pair[1], re.I)
        if tag:
            pair = [pair[0], pair[1][: tag.start()]]
        title = " & ".join(pair)
        check(
            title.isprintable() and len(title) <= 140 and not re.search(r"[<>|]", title),
            "invalid title",
        )
        key = digest([tuple(map(norm, pair)), d])[:24]
        row = dict(id=key, source=spec["id"], label=title, status="candidate")
        check(
            not re.search(
                r"\b(?:speed|school|pending|planned|future|proposed|closed|inactive|retired|deactivated|removed|withdrawn|offline|suspended|test|warning|monitoring|ALPR)\b",
                title,
                re.I,
            ),
            "ambiguous enforcement",
        )
        node = junction(roads, pair)
        if tag:
            row["status"] = tag[1].lower()
        elif re.search(r"\b(turn|ramp|offramp|onramp|exit|side)\b", title, re.I):
            row["reason"] = "restricted movement or interchange"
        elif refs and not match(refs, pair, d):
            row["reason"] = "incomplete agreement with asset register"
        elif not node:
            row["reason"] = "no unique shared road node within locality"
        else:
            row.update(
                status="confirmed", node=node[0], lat=node[2], lon=node[1], heading=d, expires=expiry
            )
        if row["status"] != "confirmed" and d is not None:
            row["reportedHeading"] = d
        records.append(row)
    check(len({a["id"] for a in records}) == len(records), "ambiguous or duplicated entries")
    return dict(sources=[src], records=sorted(records, key=lambda a: a["id"]))


def reviewed(spec):
    result = json.loads((ROOT / (spec["id"] + ".json")).read_bytes())
    (s,) = result["sources"]
    check(
        all(s[k] == spec[k] for k in ["id", "url", "state"]) and s["jurisdiction"] == spec["place"],
        "unreviewed publisher",
    )
    check(
        s.get("reviewThrough") == spec["reviewThrough"]
        and s.get("manual") == spec.get("manual")
        and ("manual" not in spec or s["date"] == spec["manual"]),
        "invalid review date",
    )
    check(
        s["reported"] == len(result["records"])
        and all(r["source"] == s["id"] for r in result["records"]),
        "incomplete snapshot",
    )
    check(
        s["geography"]
        == digest(json.loads(gzip.decompress((ROOT / (spec["county"] + ".json.gz")).read_bytes()))),
        "unreviewed road graph",
    )
    return result


def refresh(spec):
    # HTTP restrictions on the publisher side are respected. A replay
    # cannot extend a manual review date or an observation's expiry.
    if "manual" in spec:
        return reviewed(spec)

    body = get(spec["url"])
    asset = None
    if "validation" in spec:
        query = urllib.parse.urlencode(
            dict(
                where="1=1",
                outFields="Street,IntersectingStreet,Direction,Active,Retired",
                returnGeometry="false",
                f="json",
            )
        )
        asset = get(spec["validation"] + "/query?" + query)
    return generate(spec, body, asset)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    out = dict(sources=[], records=[])
    for spec in json.loads((ROOT / "sources.json").read_text()):
        if args.only and args.only != spec["id"]:
            continue
        result = refresh(spec) if args.refresh else reviewed(spec)
        for k in out:
            out[k].extend(result[k])
    check(out["sources"], "unknown source")
    args.out.write_bytes(encode(out) + b"\n")


if __name__ == "__main__":
    main()
