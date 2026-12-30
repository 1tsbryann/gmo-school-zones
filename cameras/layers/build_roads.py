"""Rebuild the offline named intersection indexes from Census TIGER/Line public files."""

import argparse
import collections
import gzip
import hashlib
import io
import json
import struct
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
YEAR = "2026"
CENSUS = "https://www2.census.gov/geo/tiger/TIGER" + YEAR + "/"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def tables(raw, name):
    z = zipfile.ZipFile(io.BytesIO(raw))
    require(sum(i.file_size for i in z.infolist()) < 350_000_000, "oversized network")
    db = z.read(name + ".dbf")
    shapes = z.read(name + ".shp")
    n, start, w = struct.unpack_from("<IHH", db, 4)
    require(0 < n < 800000 and start % 32 == 1 and start + n * w <= len(db), "bad DBF")
    fields = {}
    idx = 1
    for i in range(32, start - 1, 32):
        length = db[i + 16]
        fields[db[i : i + 11].rstrip(b"\x00").decode()] = slice(idx, idx + length)
        idx += length
    require(w == idx, "field lengths")
    pos = 100
    for k in range(n):
        num, words = struct.unpack_from(">II", shapes, pos)
        require(num == k + 1 and words > 0 and pos + 8 + 2 * words <= len(shapes), "record position")
        row = db[start + w * k : start + w * (k + 1)]
        if row[0] == 32:
            yield fields, row, memoryview(shapes)[pos + 8 : pos + 8 + 2 * words]
        pos += 8 + words * 2
    require(pos == len(shapes), "shape mismatch")


def extents(raw, state):
    result = {}
    for cols, row, shape in tables(raw, "tl_" + YEAR + "_" + state + "_place"):
        name = row[cols["NAME"]].decode("latin1").strip()
        x0, y0, x1, y1 = struct.unpack_from("<dddd", shape, 4)
        result.setdefault(name, []).append((x0, y0, x1, y1))
    return result


def alternates(raw, county):
    z = zipfile.ZipFile(io.BytesIO(raw))
    require(sum(i.file_size for i in z.infolist()) < 300_000_000, "oversized aliases")
    db = z.read("tl_" + YEAR + "_" + county + "_featnames.dbf")
    n, start, w = struct.unpack_from("<IHH", db, 4)
    require(
        start + n * w <= len(db)
        and w == 413
        and db[32:36] == b"TLID"
        and db[64:72] == b"FULLNAME"
        and db[start - 33 : start - 27] == b"PAFLAG",
        "unknown alternate-name schema",
    )
    names = collections.defaultdict(set)
    for offset in range(start, start + n * w, w):
        if db[offset] == 32 and db[offset + w - 1] == ord("A"):
            value = db[offset + 11 : offset + 111].decode("latin1").strip()
            if value:
                names[int(db[offset + 1 : offset + 11])].add(value)
    return names


def points(raw, county, windows, aliases):
    # Keep only shared, ground-level node identifiers. Neither a crossing in
    # projection nor consecutive segments on a road establish an intersection.
    group = {}
    for cols, row, line in tables(raw, "tl_" + YEAR + "_" + county + "_edges"):
        if (
            row[cols["ROADFLG"]] != b"Y"
            or row[cols["MTFCC"]] not in (b"S1200", b"S1400")
            or row[cols["DECKEDROAD"]] == b"Y"
        ):
            continue
        name = row[cols["FULLNAME"]].decode("latin1").strip()
        if not name:
            continue
        parts, n = struct.unpack_from("<II", line, 36)
        require(struct.unpack_from("<I", line)[0] == 3 and parts == 1 and n > 1, "unexpected line")
        for tag, idx in [("TNIDF", 0), ("TNIDT", n - 1)]:
            x, y = struct.unpack_from("<dd", line, 48 + idx * 16)
            # Road centers can straddle municipal limits. A bounding box is
            # a locality constraint, never the source of camera coordinates.
            if not any(
                w - 0.0006 <= x <= e + 0.0006 and s - 0.0006 <= y <= north + 0.0006
                for w, s, e, north in windows
            ):
                continue
            node = int(row[cols[tag]])
            pos = (round(x, 6), round(y, 6))
            loc, roads = group.setdefault(node, (pos, []))
            require(pos == loc, "disconnected node")
            roads.append((name, tuple(sorted(aliases.get(int(row[cols["TLID"]]), ())))))
    return [
        [i, x, y, sorted(set(names))]
        for i, ((x, y), names) in sorted(group.items())
        if len(names) >= 3 and len({name for name, _ in names}) >= 2
    ]


def download(label, id_, cache):
    suffix = label.lower()
    name = "tl_" + YEAR + "_" + id_ + "_" + suffix + ".zip"
    url = CENSUS + label + "/" + name
    p = cache / name
    if not p.exists():
        with urllib.request.urlopen(url, timeout=90) as resp:
            raw = resp.read(70_000_001)
            require(len(raw) <= 70_000_000, "oversized geography")
        p.write_bytes(raw)
    raw = p.read_bytes()
    return raw, {"url": url, "sha256": hashlib.sha256(raw).hexdigest()}


def build(cache):
    cache.mkdir(exist_ok=True, parents=True)
    counties = collections.defaultdict(set)
    countywide = set()
    use_aliases = set()
    for spec in json.loads((ROOT / "sources.json").read_text()):
        counties[spec["county"]].add(spec["place"])
        if spec.get("countywide"):
            countywide.add(spec["place"])
        if spec.get("roadAliases"):
            use_aliases.add(spec["county"])
    for fips, places in sorted(counties.items()):
        state = fips[:2]
        raw, source = download("PLACE", state, cache)
        boxes = extents(raw, state)
        for name in places & countywide:
            # Index includes the county's edges only.
            boxes[name] = [(-180.0, -90.0, 180.0, 90.0)]
        require(all(len(boxes[name]) == 1 for name in places), "unknown or ambiguous place")
        windows = {name: boxes[name][0] for name in sorted(places)}
        raw, edges = download("EDGES", fips, cache)
        sources = [source, edges]
        alts = {}
        if fips in use_aliases:
            records, meta = download("FEATNAMES", fips, cache)
            alts = alternates(records, fips)
            sources.append(meta)
        nodes = points(raw, fips, windows.values(), alts)
        require(len(nodes) > 10, "missing junctions")
        pack = dict(bounds=windows, nodes=nodes, sources=sources)
        blob = json.dumps(pack, sort_keys=True, separators=(",", ":")).encode()
        dest = ROOT / (fips + ".json.gz")
        dest.write_bytes(gzip.compress(blob, mtime=0))
        print(fips, len(nodes), dest.stat().st_size)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    build(p.parse_args().cache)
