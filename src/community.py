"""Isolated OpenStreetMap derivative. No speed or schedule authority.

© OpenStreetMap contributors, ODbL 1.0. State extracts supplied by Geofabrik.
A daily pass reads one extract twice, retaining only relevant way/node IDs in memory.
"""

import datetime as dt
import hashlib
import http.client
import time
import urllib.error
import re
import tempfile
import urllib.request
from pathlib import Path

import screen
from collect import HTTPS, get
from common import MIB, PROJECT, ROOT, STATES, check, clean, day, e7, load, metres, uid

LEVELS = {
    "trunk",
    "primary",
    "secondary",
    "tertiary",
    "unclassified",
    "residential",
    "living_street",
    "service",
}
TRAVEL = {"yes", "1", "true", "no", "0", "false", "-1", ""}
DIRECT = {
    "school_zone",
    "school:zone",
    "zone:school",
    "maxspeed:school",
    "maxspeed:school:forward",
    "maxspeed:school:backward",
}
TAGS = (
    DIRECT
    | {
        "traffic_sign",
        "traffic_sign:forward",
        "traffic_sign:backward",
        "zone:traffic",
        "hazard",
        "hazard:forward",
        "hazard:backward",
        "zone:maxspeed",
        "maxspeed:type",
    }
    | {
        ":".join(["maxspeed", *parts])
        for extra in ("variable", "conditional")
        for parts in [
            (extra,),
            (extra, "forward"),
            (extra, "backward"),
            ("forward", extra),
            ("backward", extra),
        ]
    }
)
BAD = {
    "construction",
    "proposed",
    "abandoned",
    "disused",
    "removed",
    "razed",
    "closed",
    "demolished",
    "inactive",
    "former",
    "no",
    "false",
    "0",
}
EXPLICIT = re.compile(r"(?<![a-z])schools?(?:[ _-]?(?:zones?|days?|hours?|times?))?(?![a-z])")
YES = {"yes", "true", "1"}
BLOCKED = {
    "construction",
    "proposed",
    "abandoned",
    "disused",
    "removed",
    "demolished",
    "closed",
    "temporary",
    "razed",
    "tunnel",
    "bridge",
    "covered",
    "area",
    "ford",
    "expressway",
    "motorroad",
    "indoor",
}


def classify(tags, *, screen_timed=False):
    """Accept explicit school evidence on current, drivable surface streets only."""
    if tags.get("highway") not in LEVELS or tags.get("layer", "0") != "0":
        return
    if any(k in tags and tags[k] not in ("no", "0", "false") for k in BLOCKED):
        return
    if any(
        tags[k] not in ("yes", "public", "designated", "permissive")
        for k in ("access", "vehicle", "motor_vehicle", "motorcar")
        if k in tags
    ):
        return
    if any(
        k.partition(":")[0] in BLOCKED and k.partition(":")[2] in TAGS | {"highway"}
        for k in tags
        if ":" in k
    ):
        return
    if tags.get("service") in {"parking_aisle", "driveway", "drive-through", "emergency_access"}:
        return
    if any(
        k.endswith(":conditional")
        and k.split(":")[0] in ("oneway", "vehicle", "motor_vehicle", "motorcar", "access")
        for k in tags
    ):
        return
    flow = tags.get("oneway", "").lower()
    if flow not in TRAVEL or tags.get("junction") in ("roundabout", "circular"):
        return
    if any(tags.get(k, "").lower().strip() in BAD for k in DIRECT):
        return
    evidence, ways, potential = {}, set(), {}
    for name in sorted(TAGS.intersection(tags)):
        raw = tags[name].strip()
        text = raw.lower()
        if not text or text in BAD or re.search(r"\b(?:former|no|removed|closed) school", text):
            continue
        if name in DIRECT:
            ok = (
                text in YES
                or EXPLICIT.search(text)
                or (name.startswith("maxspeed:school") and re.fullmatch(r"[1-5]?\d\s*mph", text))
            )
        elif name.startswith("traffic_sign"):
            ok = re.fullmatch(r"us:s5-1(?:\(\d{1,2}\))?", text)
        elif name.startswith("hazard"):
            ok = re.search(r"(?<![a-z])school[ _-]?zone(?![a-z])", text)
        else:
            ok = EXPLICIT.search(text)
        if not ok:
            if (
                screen_timed
                and name.startswith("maxspeed:")
                and "conditional" in name
                and (kind := screen.signal(text))
            ):
                potential[name] = (raw, kind)
            continue
        evidence[name] = clean(raw, 320)
        if "forward" in name:
            ways.add("forward")
        if "backward" in name:
            ways.add("reverse")
    weak = None
    if not evidence:
        if (
            len(potential) != 1
            or not tags.get("name")
            or tags.get("highway") in ("service", "trunk", "living_street")
        ):
            return
        key, (raw, weak) = next(iter(potential.items()))
        if any("conditional" in k and k.startswith("maxspeed") and k != key for k in tags):
            return
        if any(k in tags for k in DIRECT):
            return
        evidence[key] = clean(raw, 320)
        if "forward" in key:
            ways.add("forward")
        if "backward" in key:
            ways.add("reverse")
    direction = "forward" if flow in YES else "reverse" if flow == "-1" else "both"
    if len(ways) == 1:
        support = next(iter(ways))
        if direction not in ("both", support):
            return
        direction = support
    elif direction != "both" and ways:
        return
    # Neither text clocks nor mapped values can be used as legal or advisory speeds.
    relevant = " ".join(tags.get(k, "") for k in TAGS).lower()
    activation = (
        "flashing"
        if "flashing" in relevant
        else (
            "conditional"
            if any(("conditional" in k or "variable" in k) and tags[k] for k in TAGS.intersection(tags))
            else "unknown"
        )
    )
    road = clean((tags.get("name") or tags.get("ref") or "").strip(), 320, True)
    if screen_timed:
        return road, direction, activation, evidence, weak, tags["highway"]
    return road, direction, activation, evidence


def simple_line(points):
    """Reject long unsampled edges, folds and self crossings."""
    from math import cos, hypot, radians

    c = cos(radians(points[0][0] * 1e-7))
    segments = []

    def side(p, q, r):
        return (q[1] - p[1]) * (r[0] - p[0]) - (q[0] - p[0]) * (r[1] - p[1])

    for a, b in zip(points, points[1:]):
        if 0.011119508 * hypot(a[0] - b[0], (a[1] - b[1]) * c) > 750:
            return False
        low, high = sorted((a[0], b[0]))
        left, right = sorted((a[1], b[1]))
        for x, y, w, e, p, q in segments[:-1]:
            if x > high or y < low or w > right or e < left:
                continue
            if side(p, q, a) * side(p, q, b) <= 0 and side(a, b, p) * side(a, b, q) <= 0:
                return False
        segments.append((low, high, left, right, a, b))
    return True


def extract(path, counties, today, state=None, held=None):
    import osmium as osm

    with osm.io.Reader(str(path), osm.osm.NOTHING) as reader:
        stamp = reader.header().get("osmosis_replication_timestamp")
        vintage = day(dt.datetime.fromisoformat(stamp).date())
        check(today - 10 <= vintage <= today, "outdated community extract")
    ways, wanted = {}, set()
    for way in osm.FileProcessor(str(path), osm.osm.WAY).with_filter(
        osm.filter.KeyFilter(*sorted(TAGS))
    ):
        try:
            result = classify(dict(way.tags), screen_timed=True)
        except (ValueError, UnicodeError):
            continue
        if not result or not 2 <= len(way.nodes) <= 4096 or way.is_closed():
            continue
        nodes = [n.ref for n in way.nodes]
        if len(nodes) != len(set(nodes)):
            continue
        ways[way.id] = (nodes, result, way.version)
        wanted.update(nodes)
        check(len(ways) <= 60000 and len(wanted) <= 1600000, "community input growth")
    positions = {}
    if wanted:
        for node in osm.FileProcessor(str(path), osm.osm.NODE).with_filter(
            osm.filter.IdFilter(list(wanted))
        ):
            if node.id in wanted and node.location.valid():
                positions[node.id] = e7(node.location.lon, node.location.lat)
        check(len(positions) == len(wanted), "missing node")
    return assemble(ways, positions, counties, today, vintage, state, held)


def assemble(ways, positions, counties, today, vintage, state=None, held=None):
    output = []
    for ident, (nodes, fields, version) in sorted(ways.items()):
        line = [positions[i] for i in nodes]
        try:
            size = metres(line)
            if not 2 <= size <= 3200 or not simple_line(line):
                continue
        except ValueError:
            continue
        area = counties.locate(line)
        if not area or (state and STATES[area[:2]] != state):
            continue
        road, direction, mode, evidence, weak, road_class = fields
        detail = {}
        if weak:
            support = screen.corroborate(line, road, weak)
            if not support:
                if held is not None:
                    held.append([area, ident, weak])
                continue
            detail = dict(support=support, roadClass=road_class)
        output.append(
            {
                "src": "osm",
                "id": str(ident),
                "state": STATES[area[:2]],
                "county": counties.names[area],
                "fips": area,
                "road": road,
                "line": line,
                "direction": direction,
                "activation": mode,
                "reviewed": today,
                "until": vintage + 182,
                "class": "community",
                "evidence": {
                    "way": ident,
                    "version": version,
                    "vintage": vintage,
                    "tags": evidence,
                    **detail,
                },
            }
        )
    return screen.consolidate(output), vintage


def receive(request, path, checksum):
    """One restart for an early broken transfer. No retries on denials or bad content."""
    opener = urllib.request.build_opener(HTTPS())
    for attempt in range(2):
        # Provider MD5 detects truncation only. HTTPS authenticates transport.
        size, md, strong = 0, hashlib.md5(usedforsecurity=False), hashlib.sha256()
        try:
            with opener.open(request, timeout=120) as r, path.open("wb") as out:
                check(r.status == 200, "partial extract")
                while chunk := r.read(512 * 1024):
                    size += len(chunk)
                    check(size <= 2400 * MIB, "extract budget")
                    md.update(chunk)
                    strong.update(chunk)
                    out.write(chunk)
                expected = r.headers.get("Content-Length")
                if expected and int(expected) > size:
                    raise ConnectionError("truncated stream")
            check(md.hexdigest() == checksum, "incomplete extract")
            return size, strong.hexdigest()
        except urllib.error.HTTPError:
            raise
        except (TimeoutError, ConnectionError, http.client.HTTPException, urllib.error.URLError):
            if attempt or size > 64 * MIB:
                raise
            time.sleep(5)


def download(state, counties, today, inspect=None, held=None):
    url = load(ROOT / "config/regions.json")[state]
    check(
        url.startswith("https://download.geofabrik.de/north-america/us/")
        and url.endswith("-latest.osm.pbf"),
        "unexpected extract URL",
    )
    checksum = get(url + ".md5", limit=1024).split()[0].decode("ascii")
    check(re.fullmatch(r"[a-f0-9]{32}", checksum), "missing extract checksum")
    request = urllib.request.Request(
        url, headers={"User-Agent": f"GMO-school-roads/1 (+https://github.com/{PROJECT})"}
    )
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "state.osm.pbf"
        size, digest = receive(request, path, checksum)
        roads, vintage = extract(path, counties, today, state, held)
        if inspect:
            inspect(path, vintage)
        return roads, {
            "success": today,
            "checked": today,
            "count": len(roads),
            "sha256": digest,
            "vintage": vintage,
            "size": size,
        }


def rotate(old, region, fresh):
    """Guard against incomplete extracts and nonmonotonic edits at state borders."""
    prior = {uid(r): r for r in old if r["state"] == region}
    retained = [r for r in old if r["state"] != region]
    other = {uid(r) for r in retained}
    check(
        len(prior) < 5 or 0.75 * len(prior) <= len(fresh) <= 2 * len(prior) + 30, "large extract change"
    )
    check(not prior or fresh, "unconfirmed empty extract")
    check(all(r["state"] == region and r["src"] == "osm" for r in fresh), "ownership")
    for row in fresh:
        key = uid(row)
        if key in prior:
            check(
                row["evidence"]["version"] >= prior[key]["evidence"]["version"]
                and row["evidence"]["vintage"] >= prior[key]["evidence"]["vintage"],
                "stale way",
            )
        if key not in other:
            retained.append(row)
    return retained
