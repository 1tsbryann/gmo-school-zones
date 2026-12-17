"""Read the compact signed regional format without downloading any JSON.

This verifier is a data distribution reference. It never emits a legal speed decision.
"""

import struct
import zlib
from dataclasses import dataclass

import wire
from common import MIB, REGIONS, check, clean, key, metres, region, sha, whole

REGION_BY_ID = {v: k for k, v in REGIONS.items()}


class Reader:
    def __init__(self, raw):
        self.raw = raw
        self.at = 0

    def take(self, fmt):
        size = struct.calcsize(">" + fmt)
        check(self.at + size <= len(self.raw), "truncated field")
        fields = struct.unpack_from(">" + fmt, self.raw, self.at)
        self.at += size
        return fields

    def one(self, fmt, lo, hi):
        return whole(self.take(fmt)[0], lo, hi)

    def text(self, limit=120, empty=False):
        n = self.one("H", 0 if empty else 1, limit)
        return clean(self.take(str(n) + "s")[0].decode("utf-8"), limit, empty)

    def choice(self, values):
        return values[self.one("H", 0, len(values) - 1)]

    def ranges(self, ceiling=1440, limit=12):
        result = []
        prior = 0
        for _ in range(self.one("B", 0, limit)):
            x, y = self.take("ii")
            check(prior <= x < y <= ceiling, "invalid span")
            prior = y
            result.append([x, y])
        return result

    def end(self):
        check(self.at == len(self.raw), "unread bytes")


@dataclass(frozen=True)
class Asset:
    region: str
    schema: int
    sequence: int
    size: int
    digest: str

    @property
    def file(self):
        return self.region + "-" + str(self.sequence) + ".gmozones"


@dataclass(frozen=True)
class Index:
    revision: int
    issued: int
    until: int
    assets: dict


@dataclass(frozen=True)
class Snapshot:
    issued: int
    until: int
    sources: dict
    dates: dict
    retired: set
    numeric: set

    def availability(self, today):
        ready = {
            key
            for key, (review, expires) in self.dates.items()
            if self.issued <= today <= self.until and review <= today <= expires
        }
        return dict(
            issued=self.issued,
            until=self.until,
            roads=len(self.dates),
            valid=len(ready),
            speeds=len(ready & self.numeric),
            retired=len(self.retired),
        )


def index(packet, authority=wire.AUTHORITY):
    check(len(packet) <= 4096, "oversized index")
    r = Reader(wire.unseal(b"SGI1", packet, authority))
    schema, revision, issued, last, n = r.take("iiiiB")
    wire.validity(issued, last)
    check(
        schema == 1 and n == len(REGIONS) and issued * 1000 < revision < (issued + 1) * 1000,
        "unexpected index",
    )
    assets = {}
    for expected in sorted(REGIONS):
        ident, version, number, length, digest = r.take("Biii32s")
        check(REGION_BY_ID.get(ident) == expected, "incomplete or reordered index")
        check(version in (wire.LEGACY, wire.EMPTY, wire.SCHEMA), "unsupported region schema")
        whole(length, wire.SIGNATURE + 5, wire.LIMIT)
        whole(number, 1, revision)
        assets[expected] = Asset(expected, version, number, length, digest.hex())
    r.end()
    return Index(revision, issued, last, assets)


def progress(previous, proposed):
    check(
        previous.revision <= proposed.revision and previous.issued <= proposed.issued, "index rollback"
    )
    if previous.revision == proposed.revision:
        check(proposed == previous, "reused revision")
    for name, old in previous.assets.items():
        new = proposed.assets[name]
        check(new == old or old.sequence < new.sequence, "package rollback or reuse")
        if old.schema == wire.SCHEMA:
            check(new.schema != wire.LEGACY, "lost evidence flags")


def successor(old, new):
    check(new.issued >= old.issued, "package date rollback")
    check(
        (old.dates.keys() | old.retired) <= (new.dates.keys() | new.retired), "lost retirement history"
    )
    for label, (date, vintage) in old.sources.items():
        check(
            label in new.sources and new.sources[label][0] >= date and new.sources[label][1] >= vintage,
            "source regression",
        )
    for name in new.dates.keys() & old.dates.keys():
        day, until = new.dates[name]
        earlier, expiry = old.dates[name]
        check(day > earlier or (day == earlier and until <= expiry), "unverified extension")


def calendar(r, labels, issued, until):
    start = r.at
    ident = key(r.text())
    owner = r.choice(labels)
    evidence = r.text(1024)
    zone = r.text(80)
    kind, begin, end, mask = r.take("BiiB")
    check(kind < 3, "unknown rule")
    slots = r.ranges()
    doubt = r.ranges()
    dates = {}
    for _ in range(r.one("H", 0, 400)):
        date = r.one("i", begin, end)
        check(str(date) not in dates, "duplicate calendar day")
        dates[str(date)] = r.ranges()
    spec = {
        "id": ident,
        "src": owner,
        "evidence": evidence,
        "tz": zone,
        "activation": wire.CONDITIONS[kind + 3],
        "from": begin,
        "to": end,
        "mask": mask,
        "windows": slots,
        "doubt": doubt,
        "dates": dates,
    }
    encoded = wire.Writer()
    wire.rule(encoded, spec, labels, {"issued": issued, "until": until})
    check(bytes(encoded) == r.raw[start : r.at], "rule encoding")
    return ident, kind + 3


def inflate(payload):
    stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        body = stream.decompress(payload, 24 * MIB + 1)
    except zlib.error as exc:
        raise ValueError("damaged package compression") from exc
    check(
        stream.eof and not stream.unused_data and len(body) <= 24 * MIB,
        "truncated or oversized package",
    )
    return body


def package(packet, asset, as_of, authority=wire.AUTHORITY):
    check(len(packet) == asset.size and sha(packet) == asset.digest, "package digest")
    r = Reader(inflate(wire.unseal(b"SGZ1", packet, authority)))
    schema, ident, seq, issued, until, n = r.take("iBiiiH")
    wire.validity(issued, until)
    check(
        (schema, ident, seq) == (asset.schema, REGIONS[asset.region], asset.sequence)
        and issued <= as_of < until,
        "index mismatch or invalid dates",
    )
    check(issued * 1000 < seq < (issued + 1) * 1000, "package sequence date")
    community = asset.region == "community-us"
    origins = {}
    for _ in range(whole(n, 1, 512)):
        src = key(r.text(), True)
        check(
            src not in origins and (src == "osm") == community and not src.endswith("-grounds"),
            "origin scope",
        )
        r.text(240)
        check(r.text(2048).startswith("https://"), "origin URL")
        r.text(500)
        r.text(1024)
        retrieved = r.one("i", 16001, issued)
        origins[src] = (retrieved, r.one("i", 0, retrieved))
    names = list(origins)
    check(names == sorted(names), "source order")
    rules = [calendar(r, names, issued, until) for _ in range(r.one("H", 0, 0 if community else 500))]
    check([name for name, _ in rules] == sorted({name for name, _ in rules}), "rule order")
    count = r.one("i", 0, 60000)
    check((count == 0) == (schema == wire.EMPTY), "unexpected empty package")
    dates = {}
    numeric = set()
    referenced = set()
    vertices = 0
    for _ in range(count):
        uid = r.choice(names) + "/" + key(r.text())
        road = r.text(320, True)
        check(region(r.text(2), community) == asset.region, "out of region")
        r.text(180)
        r.text(120, True)
        review, expiration, speed, normal, travel, mode, link = r.take("iiBBBBh")
        whole(review, 16001, issued)
        whole(expiration, issued, review + 366)
        check(uid not in dates and travel < 4 and mode < 6, "duplicate or invalid approach")
        dates[uid] = (review, expiration)
        check(not normal or max(5, speed) <= normal <= 85, "ordinary speed")
        if schema == wire.SCHEMA:
            flags = r.one("B", 0, 6)
            typ = flags & 3
            check(typ < 3 and (typ == 2) == community, "provenance")
            check(not (flags & 4) or not (speed or mode or community), "conflict claims")
            check(not speed or typ == 0, "inferred speed")
        spans = r.ranges(1000000, 128)
        check(bool(speed) == bool(spans), "speed extent")
        if speed:
            check(not community and 5 <= speed <= 55 and travel and road, "unsupported speed")
            numeric.add(uid)
        if link == -1:
            check(mode < 3 and (not speed or mode in (1, 2)), "unbound activation")
        else:
            check(speed and 0 <= link < len(rules) and mode == rules[link][1], "calendar link")
            referenced.add(link)
        n = r.one("H", 2, 4096)
        vertices = whole(vertices + n, 0, 1500000)
        metres([r.take("ii") for _ in range(n)])
    check(
        len(referenced) == len(rules) and list(dates) == sorted(dates),
        "unreferenced rule or road order",
    )
    retired = set()
    for _ in range(r.one("i", 0 if count else 1, 60000)):
        label = key(r.text(), True)
        uid = label + "/" + key(r.text())
        check(label in origins and uid not in retired and uid not in dates, "invalid retirement")
        retired.add(uid)
    r.end()
    return Snapshot(issued, until, origins, dates, retired, numeric)
