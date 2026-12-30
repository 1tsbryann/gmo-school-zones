"""Join government intersection facts to U.S. Census Bureau TIGER/Line edge endpoint IDs.

Single road proximity, polylines that cross without a common node, ramps and
decked roads do not qualify. No heading or turn movement is fabricated.
"""

import io
import math
import re
import struct
import unicodedata
import zipfile
from collections import defaultdict
from functools import lru_cache

if __package__:
    from .inventory import require
else:
    from inventory import require

SUFFIX = {
    "STREET": "ST",
    "AVENUE": "AVE",
    "AV": "AVE",
    "BOULEVARD": "BLVD",
    "BOULEVARDS": "BLVD",
    "ROAD": "RD",
    "DRIVE": "DR",
    "PARKWAY": "PKWY",
    "PKY": "PKWY",
    "HIGHWAY": "HWY",
    "LANE": "LN",
    "TURNPIKE": "TPKE",
    "TERRACE": "TER",
    "PLACE": "PL",
    "TRAIL": "TRL",
    "COURT": "CT",
    "CIRCLE": "CIR",
    "PLAZA": "PLZ",
    "WAY": "WAY",
    "PIKE": "PIKE",
    "SAINT": "ST",
    "LOOP": "LOOP",
    "SQUARE": "SQ",
    "SOUTH": "S",
    "NORTH": "N",
    "EAST": "E",
    "WEST": "W",
}
CARDINAL = {"N", "S", "E", "W", "NW", "NE", "SW", "SE"}
TYPES = set(SUFFIX.values()) - CARDINAL
ORDINAL = {
    n: str(i)
    for i, n in enumerate(
        ("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH", "EIGHTH", "NINTH", "TENTH"),
        1,
    )
}


@lru_cache(maxsize=96000)
def street(label):
    label = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().upper()
    label = re.sub(r"(?<=\d)(?:ST|ND|RD|TH)\b", "", label)
    words = re.sub("[.,']", "", re.sub(r"\bMC +(?=[A-Z])", "MC", label)).replace("-", " ").split()
    return " ".join(SUFFIX.get(w, ORDINAL.get(w, w)) for w in words)


def aliases(name):
    # The agency may omit a prefix or suffix. Explicit ones must agree.
    parts = name.split()
    if not parts:
        return set()
    a = 1 if len(parts) > 1 and parts[0] in CARDINAL else 0
    b = len(parts) - int(len(parts) > 1 and parts[-1] in CARDINAL)
    names = {name}
    if b > a:
        for words in (parts[a:b], parts[:b]):
            names.add(" ".join(words))
            if len(words) > 1 and words[-1] in TYPES:
                names.add(" ".join(words[:-1]))
    return names - CARDINAL - TYPES


def name_key(name):
    # Some publishers join words that Census splits. Preserve explicit road
    # types and compass tags at both ends independently of word spacing.
    words = name.split()
    prefix = words.pop(0) if len(words) > 1 and words[0] in CARDINAL else ""
    post = words.pop() if len(words) > 1 and words[-1] in CARDINAL else ""
    suffix = words.pop() if len(words) > 1 and words[-1] in TYPES else ""
    return prefix, "".join(words), suffix, post


def matcher(wanted):
    lookup = defaultdict(set)
    for word in wanted:
        lookup[name_key(word)].add(word)

    @lru_cache(maxsize=16000)
    def matches(raw):
        return {word for alias in aliases(raw) for word in lookup.get(name_key(alias), ())}

    return matches


def dbf(base, raw, shapes):
    # The 2026 archive consists of aligned dBase and SHP record streams.
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        require(
            len(z.filelist) < 20 and sum(f.file_size for f in z.filelist) < 260_000_000,
            "Census archive size",
        )
        require(len(z.namelist()) == len(set(z.namelist())), "duplicate Census member")
        attrs = z.read(base + ".dbf")
        geom = z.read(base + ".shp") if shapes else b""
    n, first, width = struct.unpack_from("<IHH", attrs, 4)
    require(
        0 < n <= 850000
        and first % 32 == 1
        and first + n * width <= len(attrs) <= first + n * width + 1,
        "dBase size",
    )
    if shapes:
        require(struct.unpack_from(">I", geom, 24)[0] * 2 == len(geom), "shape size")
    field = {}
    pos = 1
    for j in range(32, first - 1, 32):
        name = attrs[j : j + 11].rstrip(b"\0").decode("ascii")
        size = attrs[j + 16]
        require(size and name not in field, "unexpected field")
        field[name] = slice(pos, pos + size)
        pos += size
    require(pos == width, "missing fields")
    return field, n, first, width, attrs, geom


def tiger(base, raw):
    field, n, first, width, attrs, geom = dbf(base, raw, True)
    off = 100
    view = memoryview(geom)
    for number in range(1, n + 1):
        seq, size = struct.unpack_from(">II", geom, off)
        require(seq == number and size >= 2 and off + 8 + 2 * size <= len(geom), "dBase/shape mismatch")
        row = attrs[first : first + width]
        first += width
        if row[:1] == b" ":
            yield row, field, view[off + 8 : off + 8 + 2 * size]
        off += 8 + 2 * size
    require(off == len(geom), "unexpected records")


def geometry(shape, kind):
    require(struct.unpack_from("<I", shape)[0] == kind, "geometry type")
    count, n = struct.unpack_from("<II", shape, 36)
    start = 44 + 4 * count
    require(1 <= count <= n <= 2000000 and len(shape) == start + 16 * n, "shape length")
    parts = struct.unpack_from(f"<{count}I", shape, 44) + (n,)
    require(parts[0] == 0 and all(b - a >= 2 for a, b in zip(parts, parts[1:])), "invalid shape parts")
    return parts, shape[start:]


def boundary(base, raw, place):
    rings = []
    for row, fields, shape in tiger(base, raw):
        if row[fields["GEOID"]].decode() != place:
            continue
        require(not rings, "duplicate municipality")
        parts, coords = geometry(shape, 5)
        for i, j in zip(parts, parts[1:]):
            ring = list(struct.iter_unpack("<dd", coords[16 * i : 16 * j]))
            require(len(ring) >= 4 and ring[0] == ring[-1], "invalid boundary")
            rings.append(ring)
    require(rings, "missing municipality boundary")
    return rings


def inside(x, y, rings):
    # Even-odd rule covers multipart places and enclaves.
    result = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:]):
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                result = not result
    return result


def distance(p, q):
    return 111195 * math.hypot(p[1] - q[1], (p[0] - q[0]) * math.cos(math.radians(p[1])))


def endpoint(coords, reverse):
    line = struct.iter_unpack("<dd", coords)
    if reverse:
        line = reversed(list(line))
    p = next(line)
    for q in line:
        if distance(p, q) >= 12:
            break
    dx = (p[0] - q[0]) * math.cos(math.radians(p[1]))
    dy = p[1] - q[1]
    bearing = math.degrees(math.atan2(dx, dy)) % 360 if distance(p, q) >= 1 else None
    return p, bearing


def alternative_names(base, raw, wanted):
    fields, n, first, width, attrs, _ = dbf(base, raw, False)
    extra = defaultdict(set)
    matches = matcher(wanted)
    for offset in range(first, first + n * width, width):
        row = attrs[offset : offset + width]
        if (
            row[:1] != b" "
            or row[fields["MTFCC"]] not in {b"S1200", b"S1400"}
            or row[fields["PAFLAG"]] != b"A"
        ):
            continue
        name = street(row[fields["FULLNAME"]].decode().strip())
        if matches(name):
            extra[int(row[fields["TLID"]])].add(name)
    return extra


def junctions(base, raw, wanted, bounds, rings, extra=None, place_boundary=False):
    """Index only streets in the inventory. One pass over the county."""
    extra = extra or {}
    # A jurisdiction boundary often runs down the road centerline. Accept only
    # exact federal polygon vertices, never an arbitrary buffer outside town.
    shared = {point for ring in rings for point in ring} if place_boundary else set()
    a, b, c, d = bounds
    graph = {}
    memo = {}
    matches = matcher(wanted)
    for row, fields, shape in tiger(base, raw):
        if (
            row[fields["ROADFLG"]] != b"Y"
            or row[fields["MTFCC"]] not in {b"S1200", b"S1400"}
            or row[fields["DECKEDROAD"]] == b"Y"
        ):
            continue
        raw_name = row[fields["FULLNAME"]].strip()
        if raw_name not in memo:
            name = street(raw_name.decode("utf-8"))
            memo[raw_name] = name if matches(name) else None
        edge = int(row[fields["TLID"]])
        names = set(extra.get(edge, ()))
        if memo[raw_name]:
            names.add(memo[raw_name])
        if not names:
            continue
        parts, coords = geometry(shape, 3)
        require(len(parts) == 2, "non-contiguous named edge")
        for reverse, tag in enumerate(("TNIDF", "TNIDT")):
            point, direction = endpoint(coords, reverse)
            x, y = point
            if not a <= y <= c or not b <= x <= d:
                continue
            node = int(row[fields[tag]])
            old, edges = graph.setdefault(node, (point, defaultdict(list)))
            require(old == point, "shared node disagrees")
            for name in names:
                edges[name].append((edge, direction))
    index = defaultdict(dict)
    for node, (point, roads) in graph.items():
        if len(roads) < 2:
            continue
        for first in sorted(roads):
            for second in sorted(roads.keys() - {first}):
                if {edge for edge, _ in roads[first]} & {edge for edge, _ in roads[second]}:
                    continue
                for left in matches(first):
                    for right in matches(second):
                        if left == right:
                            continue
                        if rings and point not in shared and not inside(*point, rings):
                            continue
                        pair = index[left, right]
                        _, names = pair.setdefault(node, (point, {}))
                        names[first, second] = roads[first], roads[second]
    return index


def resolve(index, label1, label2, heading):
    locations = index.get((street(label1), street(label2)), {})
    if not locations:
        return None, "no shared eligible road node in jurisdiction"

    # E and W prefixes often change at exactly this crossing. Do not conflate
    # distinct suffixes or true alternatives, even if they meet at one node.
    def core(name):
        words = name.split()
        return tuple(words[1:] if words[0] in CARDINAL else words)

    def equivalent(name, side, labels, variants):
        # TIGER can attach both forms of the same compass qualifier to
        # precisely the same edges. Do not equate different carriageways.
        words = name.split()
        if len(words) >= 3 and words[-1] in CARDINAL and words[0] not in CARDINAL:
            rotated = " ".join([words[-1], *words[:-1]])
            current_edges = {e for e, _ in labels[side]}
            if any(
                other[side] == rotated and current_edges == {e for e, _ in edges[side]}
                for other, edges in variants.items()
            ):
                return core(rotated)
        return core(name)

    pairs = set()
    for _, variants in locations.values():
        for (a, b), sides in variants.items():
            pairs.add((equivalent(a, 0, sides, variants), equivalent(b, 1, sides, variants)))
    if len(pairs) != 1 or any(a == b for a, b in pairs):
        return None, "ambiguous street expansion"
    # Do not bridge two separate intersections on distant blocks.
    if len(locations) > 8 or any(
        distance(a, b) > 50 for a, _ in locations.values() for b, _ in locations.values()
    ):
        return None, "separated crossing nodes"
    choices = []
    for node, (point, names) in sorted(locations.items()):
        left, right = min(names)
        edges, other = names[left, right]
        # Check a reported bearing against the road axis. TIGER is not a legal
        # one-way or turn inventory and supplies no monitored direction.
        if heading is not None and not any(
            bearing is not None and abs((bearing - heading + 90) % 180 - 90) <= 42
            for _, bearing in edges
        ):
            continue
        span = max(distance(point, p) for p, _ in locations.values())
        if span <= 35:
            choices.append((span, node, point, left, right, edges, other))
    if not choices:
        return None, "no directionally consistent compact junction"
    span, node, (x, y), left, right, edges, other = min(choices)
    return dict(
        lon=round(x, 6),
        lat=round(y, 6),
        node=node,
        roads=[left, right],
        edges=[sorted(e[0] for e in side) for side in (edges, other)],
        precision="intersection",
        spreadMeters=round(span, 1),
    ), None
