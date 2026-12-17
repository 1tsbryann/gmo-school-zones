"""County classification for aggregate reporting, never for road matching."""

import io
import struct
from collections import defaultdict
from zipfile import ZipFile

from collect import get
from common import MIB, STATES, check, sha

CENSUS = "https://www2.census.gov/geo/tiger/GENZ2025/shp/cb_2025_us_county_500k.zip"
CHECKSUM = "aa976c00b181939755d0da757f4c7c2dc0103c3b3b4530fb2a91c2bb62fc777c"


def census():
    return Counties(get(CENSUS, limit=16 * MIB))


def attributes(data):
    count, header, size = struct.unpack_from("<IHH", data, 4)
    check(3000 < count < 4000 and size * count + header <= len(data), "county attributes")
    fields = {}
    offset = 1
    for i in range(32, header - 1, 32):
        name = data[i : i + 11].split(b"\0", 1)[0].decode("ascii")
        fields[name] = slice(offset, offset + data[i + 16])
        offset += data[i + 16]
    for i in range(count):
        row = data[header + i * size : header + (i + 1) * size]
        check(row[0] == 32, "deleted county")
        yield tuple(row[fields[k]].decode("utf-8").strip() for k in ("GEOID", "NAMELSAD"))


def inside(x, y, ring):
    hit = False
    a, b = ring[-1]
    for c, d in ring:
        if (b > y) != (d > y) and x < a + (c - a) * (y - b) / (d - b):
            hit = not hit
        a, b = c, d
    return hit


class Counties:
    def __init__(self, blob):
        check(sha(blob) == CHECKSUM, "unrecognized Census edition")
        with ZipFile(io.BytesIO(blob)) as archive:
            dbf, shp = (archive.read("cb_2025_us_county_500k." + ext) for ext in ("dbf", "shp"))
        self.names = {}
        self.cells = defaultdict(list)
        pos = 100
        for fips, label in attributes(dbf):
            size = 2 * struct.unpack_from(">i", shp, pos + 4)[0]
            start = pos + 8
            pos = start + size
            if fips[:2] not in STATES:
                continue
            self.names[fips] = label
            (kind,) = struct.unpack_from("<I", shp, start)
            check(kind == 5, "polygon layer required")
            n, p = struct.unpack_from("<II", shp, start + 36)
            parts = struct.unpack_from("<" + "I" * n, shp, start + 44) + (p,)
            xy = list(struct.iter_unpack("<dd", shp[start + 44 + 4 * n : pos]))
            for begin, end in zip(parts, parts[1:]):
                ring = xy[begin:end]
                xs, ys = zip(*ring)
                west, east, south, north = min(xs), max(xs), min(ys), max(ys)
                for x in range(int(west), int(east) + 1):
                    for y in range(int(south), int(north) + 1):
                        self.cells[x, y].append((west, east, south, north, fips, ring))

    def lookup(self, lat, lon):
        x, y = lon * 1.0e-7, lat * 1.0e-7
        matches = set()
        for a, b, c, d, code, ring in self.cells.get((int(x), int(y)), ()):
            if a <= x <= b and c <= y <= d and inside(x, y, ring):
                matches.symmetric_difference_update([code])
        return next(iter(matches)) if len(matches) == 1 else None

    def locate(self, line):
        return self.lookup(*middle(line))


def middle(line):
    """Length-weighted midpoint used only to place a trace in one reporting county."""
    from math import cos, hypot, radians

    c = cos(radians(line[0][0] * 1e-7))
    pieces = [(a, b, hypot(b[0] - a[0], (b[1] - a[1]) * c)) for a, b in zip(line, line[1:])]
    dist = sum(h for _, _, h in pieces) / 2
    for a, b, length in pieces:
        if length and dist <= length:
            return [int(round(s + (t - s) * (dist / length))) for s, t in zip(a, b)]
        dist -= length
    return line[0]
