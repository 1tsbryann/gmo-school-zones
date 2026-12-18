"""Propose short generic cautions on exact school address streets. No zone or speed."""

import datetime as dt
import math
import re
from collections import defaultdict
from pathlib import Path

import frontage
from common import ROOT, check, day, load, metres, save, sha
from community import simple_line
from screen import address


def street(st):
    parts = address(st)
    if len(parts) < 3 or not parts[0].isdigit():
        return ()
    return parts[1:]


def local(tags):
    if tags.get("highway") not in ("residential", "unclassified", "living_street", "tertiary"):
        return False
    if any(
        k.split(":")[0]
        in {
            "access",
            "motor_vehicle",
            "motorcar",
            "vehicle",
            "construction",
            "disused",
            "proposed",
            "area",
            "bridge",
            "tunnel",
            "layer",
            "junction",
            "expressway",
            "ref",
            "ford",
            "toll",
            "embedded_rails",
            "indoor",
            "covered",
            "service",
            "school",
            "hazard",
        }
        for k in tags
    ):
        return False
    if any(k.startswith(("maxspeed:", "oneway:")) for k in tags):
        return False
    if tags.get("oneway", "no") not in ("no", "0", "false"):
        return False
    if tags.get("lanes", "2") not in ("1", "2"):
        return False
    if "maxspeed" in tags and not re.fullmatch(r"(?:10|15|20|25|30|35) mph", tags["maxspeed"]):
        return False
    return True


def clip(line, y, x):
    scale = math.cos(math.radians(y / 1e7))

    def xy(a, b):
        return ((a - y) * 0.011119508, (b - x) * 0.011119508 * scale)

    # Intersect each segment with a 100 m disk. Reject multiple disconnected passes.
    out = []
    best = 1e10
    for p, q in zip(line, line[1:]):
        a, b = xy(*p)
        c, d = xy(*q)
        u, v = c - a, d - b
        size = u * u + v * v
        if not 0 < size <= 500**2:
            return
        t = -(a * u + b * v) / size
        dist = (a + t * u) ** 2 + (b + t * v) ** 2
        if dist >= 100**2:
            continue
        half = math.sqrt((100**2 - dist) / size)
        lo, hi = max(0, t - half), min(1, t + half)
        if lo >= hi:
            continue
        s = max(lo, min(hi, t))
        best = min(best, math.hypot(a + s * u, b + s * v))
        first, last = ([round(i + (j - i) * r) for i, j in zip(p, q)] for r in (lo, hi))
        if out and first != out[-1]:
            return
        if not out:
            out.append(first)
        if last != first:
            out.append(last)
    if best <= 80 and 2 <= len(out) <= 128 and 55 <= metres(out) <= 205 and simple_line(out):
        return best, out


def propose(path, state, base):
    import osmium as osm

    names = defaultdict(list)
    for key, y, x, st, county in load(ROOT / "config/campuses.json.gz")[state]:
        name = street(st)
        if name:
            names[name].append((key, y, x, county))
    seen = {r[0] for r in base}
    candidates = defaultdict(list)
    # Native tag filter avoids retaining a nationwide road graph.
    for w in (
        osm.FileProcessor(str(path))
        .with_locations("flex_mem")
        .with_filter(osm.filter.EntityFilter(osm.osm.WAY))
        .with_filter(
            osm.filter.TagFilter(
                *[("highway", t) for t in ("residential", "unclassified", "tertiary", "living_street")]
            )
        )
    ):
        if not 2 <= len(w.nodes) <= 512 or w.is_closed():
            continue
        road = w.tags.get("name", "")
        key = address(road)
        if key not in names or not local(dict(w.tags)) or len(road.encode()) > 300:
            continue
        try:
            line = [[n.location.y, n.location.x] for n in w.nodes if n.location.valid()]
        except RuntimeError:
            continue
        if len(line) != len(w.nodes):
            continue
        ys, xs = zip(*line)
        for ident, y, x, county in names[key]:
            if (
                not min(ys) - 10000 <= y <= max(ys) + 10000
                or not min(xs) - 40000 <= x <= max(xs) + 40000
            ):
                continue
            result = clip(line, y, x)
            if result:
                dist, points = result
                # The road itself is the watched OSM dependency. NCES IDs are recorded separately.
                candidates[ident].append(
                    (
                        dist,
                        [w.id, w.version, road, county, "both", {"w" + str(w.id): w.version}, points],
                    )
                )
    byway = defaultdict(list)
    for ident, hits in sorted(candidates.items()):
        if len(hits) != 1:
            continue
        distance, row = hits[0]
        if row[0] not in seen:
            byway[row[0]].append((ident, round(distance), row))
    yield from coalesce(byway)


def coalesce(byway):
    # Colocated school programs often share a federal address and driveway.
    # Only identical clips may share a caution. Keep all supporting IDs.
    for hits in byway.values():
        if all(hit[2] == hits[0][2] for hit in hits):
            yield [h[0] for h in hits], max(h[1] for h in hits), hits[0][2]


def stage(path, state, prior, out):
    import osmium as osm

    with osm.io.Reader(str(path), osm.osm.NOTHING) as src:
        vintage = day(
            dt.datetime.fromisoformat(src.header().get("osmosis_replication_timestamp")).date()
        )
    basis, data = frontage.seed(state)
    old = prior["frontage"][state]
    check(basis == old["basis"] and old["vintage"] < vintage <= day(), "need newer matching extract")
    additions = list(propose(path, state, data["rows"]))
    rows = data["rows"] + [r for _, _, r in additions]
    observed = frontage.survey(path, frontage.watch(rows))
    removed = frontage.affected(data["rows"], data["watched"], observed) - set(old["retired"])
    check(len(removed) <= max(3, old["count"] // 5), "turnover")
    rows = [r for r in rows if frontage.label(r) not in removed | set(old["retired"])]
    ids = {
        frontage.label(r): [ident, d]
        for ident, d, r in additions
        if frontage.label(r) not in old["retired"]
    }
    frontage.inspect_rows(state, rows)
    file = out / (state + ".json.gz")
    save(
        file,
        dict(
            state=state,
            rows=rows,
            watched={k: observed[k] for k in frontage.watch(rows)},
            vintage=vintage,
        ),
    )
    save(
        out / "reviews" / file.name,
        dict(prior=basis, next=sha(file.read_bytes()), withdrawn=sorted(removed), added=sorted(ids)),
    )
    existing = frontage.SEEDS / "addresses" / file.name
    if existing.exists():
        live = {frontage.label(r) for r in rows}
        ids.update({k: v for k, v in load(existing).items() if k in live})
    save(out / "addresses" / file.name, ids)
    print(state, len(rows), len(ids), len(removed))


if __name__ == "__main__":
    import sys

    stage(Path(sys.argv[1]), sys.argv[2], load(sys.argv[3]), Path(sys.argv[4]))


def context(path, candidates):
    """OSM features near a street clip for human review. Never evidence of a restriction."""
    from collections import Counter

    import osmium as osm

    from screen import near

    wanted = {ident for ids, _, _ in candidates for ident in ids}
    result = defaultdict(Counter)
    if not wanted:
        return {}
    # Include explicit entrance, crossing and drop-off features and mapped service drives.
    for item in (
        osm.FileProcessor(str(path))
        .with_locations("flex_mem")
        .with_filter(osm.filter.EntityFilter(osm.osm.NODE | osm.osm.WAY))
        .with_filter(
            osm.filter.KeyFilter(
                "entrance", "crossing", "drop_off", "school", "service", "amenity", "parking"
            )
        )
    ):
        tags = item.tags
        kind = None
        if tags.get("service") == "driveway":
            kind = "driveway"
        elif tags.get("entrance") in ("yes", "main", "public"):
            kind = "entrance"
        elif tags.get("crossing"):
            kind = "crossing"
        elif tags.get("drop_off") == "yes" or tags.get("parking") == "drop_off":
            kind = "drop-off"
        elif tags.get("amenity") in ("school", "kindergarten"):
            kind = "campus"
        if not kind:
            continue
        if item.is_node():
            if not item.location.valid():
                continue
            pt = [item.location.y, item.location.x]
            line = [pt, pt]
        else:
            if not 2 <= len(item.nodes) <= 200:
                continue
            line = [[p.location.y, p.location.x] for p in item.nodes if p.location.valid()]
            if len(line) != len(item.nodes):
                continue
            if any(max(axis) - min(axis) > 100000 for axis in zip(*line)):
                continue
        for ident in near(line, 100).keys() & wanted:
            result[ident][kind] += 1
    return result
