"""Resolve named crossings and travel paths using the 2026 US Census edge network.

The input is a cited agency statement, never a POI or a street-only guess. TIGER
node identity prevents two lines that merely cross in projection from matching.
Pyshp is loaded only when new records require a fresh geometry check.
"""

import collections
import hashlib
import io
import math
import re
import urllib.request
import zipfile

WORDS = dict(
    zip(
        "NORTH SOUTH EAST WEST STREET BOULEVARD AVENUE AV HIGHWAY DRIVE ROAD TRAIL PARKWAY LOOP PLACE COURT TERRACE".split(),
        "N S E W ST BLVD AVE AVE HWY DR RD TRL PKWY LP PL CT TER".split(),
    )
)
CARDINAL = {"N", "S", "E", "W", "NE", "NW", "SE", "SW"}
SURFACE = {"S1200", "S1400"}


def road(name):
    # A county grid prefix may be left out on local agency forms. Match the
    # base ordinal, then check actual prefixes, candidate multiplicity and city.
    parts = re.findall(r"[A-Z]+|[0-9]+(?:ST|TH|ND|RD)?", name.upper().replace(".", ""))
    tokens = [WORDS.get(x, x) for x in parts]
    if len(tokens) >= 3 and tokens[0] in CARDINAL:
        tokens = tokens[1:]
        if tokens[0] in CARDINAL:
            # A second compass word is part of the name.
            tokens[0] = parts[1]
    if len(tokens) == 2 and tokens[0].isdigit() and tokens[1] == "ST":
        n = int(tokens[0])
        tokens[0] += "TH" if 10 <= n % 100 < 20 else {1: "ST", 2: "ND", 3: "RD"}.get(n % 10, "TH")
    return "".join(tokens)


def conflict(a, b):
    def side(text):
        word = text.upper().replace(".", "").split()[0]
        word = WORDS.get(word, word)
        return word if word in CARDINAL else None

    p, q = side(a), side(b)
    if p and not q and re.search(r"\d", a):
        return True
    return bool(p and q and p != q)


def distance(a, b):
    return 111195 * math.hypot(a[1] - b[1], (a[0] - b[0]) * math.cos(math.radians(a[1])))


def bearing(a, b):
    return math.degrees(math.atan2((b[0] - a[0]) * math.cos(math.radians(a[1])), b[1] - a[1])) % 360


def angle(x, y):
    return abs((x - y + 180) % 360 - 180)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def archive(url, expected):
    with urllib.request.urlopen(url, timeout=45) as response:
        buf = response.read(32_000_001)
    if len(buf) > 32_000_000 or sha(buf) != expected:
        raise ValueError("Census geometry change requires review")
    return buf


def reader(body, stem):
    import shapefile

    with zipfile.ZipFile(io.BytesIO(body)) as src:
        if sum(f.file_size for f in src.infolist()) > 350_000_000:
            raise ValueError("unexpected TIGER archive size")
        return shapefile.Reader(
            **{ext: io.BytesIO(src.read(stem + "." + ext)) for ext in ("dbf", "shx", "shp")}
        )


def inside(point, polygons):
    x, y = point
    for rings in polygons:
        within = False
        for ring in rings:
            for (a, b), (c, d) in zip(ring, ring[1:]):
                if (b > y) != (d > y) and x < (c - a) * (y - b) / (d - b) + a:
                    within = not within
        if within:
            return True
    return False


def boundary(body, geoid):
    with reader(body, "tl_2026_12_place") as src:
        for row in src.iterRecords(fields=["GEOID"]):
            if row.GEOID == geoid:
                item = src.shape(row.oid).__geo_interface__
                return [item["coordinates"]] if item["type"] == "Polygon" else item["coordinates"]
    raise ValueError("missing place")


class Roads:
    def __init__(self):
        self.by_name = collections.defaultdict(set)
        self.graph = collections.defaultdict(list)
        self.points = {}
        self.unsafe = set()

    def add(self, kind, node, end, name, tlid, line):
        if kind in ("S1100", "S1630"):
            self.unsafe.update((node, end))
        if kind not in SURFACE or not name:
            return
        source_name = name
        name = road(name)
        for a, b, pts in ((node, end, line), (end, node, line[::-1])):
            if a in self.points and self.points[a] != pts[0]:
                raise ValueError("inconsistent junction")
            self.points[a] = pts[0]
            self.graph[a].append((name, b, tlid, pts, source_name))
            self.by_name[name].add(a)

    @classmethod
    def read(cls, body, county, names):
        net = cls()
        wanted = {road(s) for s in names}
        with reader(body, f"tl_2026_{county}_edges") as src:
            for r in src.iterRecords(fields=["MTFCC", "TLID", "FULLNAME", "TNIDF", "TNIDT"]):
                if r.MTFCC in ("S1100", "S1630"):
                    net.unsafe.update((r.TNIDF, r.TNIDT))
                elif r.MTFCC in SURFACE and r.FULLNAME and road(r.FULLNAME) in wanted:
                    geom = src.shape(r.oid)
                    if len(geom.parts) == 1 and len(geom.points) > 1:
                        net.add(r.MTFCC, r.TNIDF, r.TNIDT, r.FULLNAME, r.TLID, geom.points)
        return net

    def path(self, node, name, az):
        """Trace upstream on one named surface road. Reject ambiguous branches."""
        label = road(name)
        points = [self.points[node]]
        length = 0
        chain = []
        angles = []
        while length < 280 and len(points) < 64:
            edges = []
            for nm, other, tlid, line, spelling in self.graph[node]:
                if nm != label or tlid in chain:
                    continue
                if conflict(name, spelling):
                    continue
                if angle(bearing(line[1], line[0]), az) < 60:
                    edges.append((other, tlid, line))
            if len(edges) != 1:
                break
            node, tlid, line = edges[0]
            chain.append(tlid)
            for a, b in zip(line, line[1:]):
                d = distance(a, b)
                if d <= 0:
                    return None
                angles.append(bearing(b, a))
                if d + length > 320:
                    b = tuple(p + (q - p) * (320 - length) / d for p, q in zip(a, b))
                points.append(b)
                length = min(length + d, 320)
                if length >= 320 or len(points) >= 64:
                    break
            if node in self.unsafe:
                break
        if distance(points[0], points[-1]) < 30:
            return None
        measured = bearing(points[-1], points[0])
        if angle(measured, az) > 35 or any(angle(h, az) > 55 for h in angles):
            return None
        if angle(measured, az) > 28 and (length < 90 or any(angle(h, measured) > 7 for h in angles)):
            return None
        return dict(
            heading=round(measured) % 360,
            edges=chain,
            approach=[[round(y, 7), round(x, 7)] for x, y in reversed(points)],
            declared=az,
        )

    def divided_crossing(self, street, cross, az, bounds=None, anchor=None):
        """Trace a single through road across two close, parallel cross-street halves.

        Two equally credible incoming carriageways remain ambiguous. The two
        candidates can be resolved only if the upstream route to the second
        starts with one short connector followed by the first route.
        """
        left, right = road(street), road(cross)
        if not left or not right or left == right:
            return None
        nodes = self.by_name[left] & self.by_name[right]
        if len(nodes) != 2 or nodes & self.unsafe:
            return None
        paths = {}
        spellings = {left: set(), right: set()}
        axes = {}
        for n in nodes:
            p = self.points[n]
            if bounds is not None and not inside(p, bounds):
                return None
            if anchor is not None and distance(p, anchor) > 38:
                return None
            through = [edge for edge in self.graph[n] if edge[0] == left]
            lateral = [edge for edge in self.graph[n] if edge[0] == right]
            if len(through) != 2 or len(lateral) != 2:
                return None
            if any(conflict(street, e[-1]) for e in through) or any(
                conflict(cross, e[-1]) for e in lateral
            ):
                return None
            # Both arms of each road must continue straight through each node.
            for name, edges, target in ((left, through, az), (right, lateral, az + 90)):
                spellings[name].update(e[-1] for e in edges)
                if any(conflict(a, b) for a in spellings[name] for b in spellings[name]):
                    return None
                bearings = [bearing(p, e[3][1]) for e in edges]
                if abs(angle(*bearings) - 180) > 10:
                    return None
                axis = min(bearings, key=lambda b: angle(b, target))
                if angle(axis, target) > 15 or angle(axes.setdefault(name, axis), axis) > 10:
                    return None
            links = [edge for edge in through if edge[1] in nodes]
            if len(links) != 1 or any(edge[1] in nodes for edge in lateral):
                return None
            _, other, link, line, _ = links[0]
            if other == n or not 5 <= sum(distance(u, v) for u, v in zip(line, line[1:])) <= 25:
                return None
            path = self.path(n, street, az)
            if not path or angle(path["heading"], az) > 15:
                return None
            paths[n] = link, path
        for n, (connector, first) in paths.items():
            (other,) = nodes - {n}
            second_link, second = paths[other]
            if connector != second_link or connector in first["edges"]:
                continue
            if second["edges"][:2] != [connector, first["edges"][0]]:
                continue
            if angle(first["heading"], second["heading"]) <= 5:
                x, y = self.points[n]
                return dict(node=n, lat=y, lon=x, **first)
        return None

    def locate(self, street, cross, az, bounds=None, anchor=None):
        left, right = road(street), road(cross)
        if not left or not right or left == right:
            return None
        candidates = self.by_name[left] & self.by_name[right]
        if bounds is not None:
            candidates = {node for node in candidates if inside(self.points[node], bounds)}
        if anchor is not None:
            candidates = {node for node in candidates if distance(anchor, self.points[node]) <= 38}
        candidates = {
            n
            for n in candidates
            if any(x[0] == right and not conflict(cross, x[4]) for x in self.graph[n])
        }
        if not candidates or candidates & self.unsafe:
            return None
        if any(distance(self.points[n], self.points[m]) >= 39 for n in candidates for m in candidates):
            return None
        # A split crossing can have multiple compatible locations. Do not guess a carriageway.
        paths = [(node, p) for node in sorted(candidates) if (p := self.path(node, street, az))]
        if len(paths) != 1:
            return None
        node, path = paths[0]
        x, y = self.points[node]
        return dict(node=node, lat=y, lon=x, **path)


def midpoint_control(net, street, survey, signal):
    """Only accept one isolated straight TIGER span with TWO agreeing independent pins.

    A mid-block location has no street junction or travel heading. Its coordinate
    comes only from the Census feature, without publishing the matching inputs.
    """
    if distance(survey, signal) > 6:
        return None
    matches = {}
    for node in net.by_name[road(street)]:
        for nm, n, tlid, line, _ in net.graph[node]:
            if nm != road(street) or len(line) != 2 or not 100 < distance(*line) < 750:
                continue
            a, b = line
            centre = tuple(round((m + k) * 0.5, 7) for m, k in zip(a, b))
            if max(distance(centre, p) for p in [survey, signal]) <= 5:
                matches[tlid] = dict(node=-tlid, midpointEdge=tlid, lon=centre[0], lat=centre[1])
    return next(iter(matches.values())) if len(matches) == 1 else None
