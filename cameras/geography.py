"""Assign county and place for new points from pinned federal public boundary files."""

import collections
import io
import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from discover import request
from redline import FIPS, ROOT, digest, require

BASE = "https://www2.census.gov/geo/tiger/GENZ2025/kml/"


def key(row):
    return f"{round(row['lat'] * 1e7)}:{round(row['lon'] * 1e7)}"


def inside(pt, ring):
    x, y = pt
    left, top = ring[-1]
    hit = False
    for right, bottom in ring:
        if (top > y) != (bottom > y) and x < left + (right - left) * (y - top) / (bottom - top):
            hit = not hit
        left, top = right, bottom
    return hit


def matches(points, blob):
    grid = collections.defaultdict(list)
    for token, (x, y) in points.items():
        grid[int(x), int(y)].append(token)
    result = collections.defaultdict(set)
    with ZipFile(io.BytesIO(blob)) as z:
        kml = [name for name in z.namelist() if name.endswith(".kml")]
        require(len(kml) == 1 and z.getinfo(kml[0]).file_size < 180_000_000, "boundary size")
        with z.open(kml[0]) as f:
            for _, e in ET.iterparse(f):
                if not e.tag.endswith("}Placemark"):
                    continue
                props = {x.attrib["name"]: x.text for x in e.findall(".//{*}SimpleData")}
                geo = props["GEOID"]
                for poly in e.findall(".//{*}Polygon"):
                    rings = [
                        [(float(s[0]), float(s[1])) for s in (p.split(",") for p in r.text.split())]
                        for r in poly.findall(".//{*}coordinates")
                    ]
                    if not rings or len(rings[0]) < 3:
                        continue
                    xs, ys = zip(*rings[0])
                    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
                    for gx in range(int(xmin), int(xmax) + 1):
                        for gy in range(int(ymin), int(ymax) + 1):
                            for token in grid.get((gx, gy), ()):
                                x, y = points[token]
                                if (
                                    xmin <= x <= xmax
                                    and ymin <= y <= ymax
                                    and inside((x, y), rings[0])
                                    and not any(inside((x, y), hole) for hole in rings[1:] if hole)
                                ):
                                    result[token].add(geo)
                e.clear()
    return {k: next(iter(v)) for k, v in result.items() if len(v) == 1}


def collect(data, prior, online, fetch=None):
    pinned = json.loads((ROOT / "boundaries.json").read_text())
    seeds = json.loads((ROOT / "junction-geography.json").read_text())
    agencies = {s["id"]: s["state"] for s in data["sources"]}
    points = collections.defaultdict(dict)
    active = set()
    for r in data["records"]:
        if r["status"] != "confirmed":
            continue
        k = key(r)
        if k in seeds:
            continue
        active.add(k)
        if k in prior.get("points", {}):
            continue
        points[agencies[r["source"]]][k] = (r["lon"], r["lat"])
    known = {k: v for k, v in prior.get("points", {}).items() if k in active}
    missed = []
    if online and points:

        def get(name):
            content = fetch(name) if fetch else request(BASE + name, 13_000_000, 35)
            require(digest(content) == pinned[name], "changed boundary release")
            return content

        try:
            counties = matches(
                {k: v for group in points.values() for k, v in group.items()},
                get("cb_2025_us_county_500k.zip"),
            )
        except Exception:
            return dict(points=known, error="CountyBoundaryUnavailable")
        for state, markers in sorted(points.items()):
            try:
                places = (
                    matches(markers, get(f"cb_2025_{FIPS[state]}_place_500k.zip"))
                    if state in FIPS
                    else {}
                )
            except Exception:
                missed.append(state)
                continue
            for k in markers:
                known[k] = [counties.get(k), places.get(k)]
    return dict(
        points=known, **({"error": "PlaceBoundaryUnavailable", "missed": missed} if missed else {})
    )
