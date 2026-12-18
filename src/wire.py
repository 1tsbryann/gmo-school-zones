"""Bounded, big-endian SGZ1 regional snapshots and SGI1 package lists.

Recipients should authenticate envelopes before parsing or decompressing them.
Authority is restricted to the regional identifiers in common.REGIONS.
"""

import os
import struct
import subprocess
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

from common import (
    FIPS,
    MIB,
    REGIONS,
    ROOT,
    check,
    clean,
    key,
    metres,
    region,
    sha,
    uid,
    whole,
    zipbytes,
)

AUTHORITY = ROOT / "config/authority.der"
LIMIT = 6 * MIB
SIGNATURE = 384
DOMAIN = {
    b"SGZ1": b"GMO-SCHOOL-ASSIST-1\n",
    b"SGI1": b"GMO-SCHOOL-INDEX-1\n",
    b"GMR1": b"GMO-ZONES-RELEASE-1\n",
    b"SGF1": b"GMO-CAMPUS-FRONTAGE-1\n",
}
DIRECTIONS = ("unknown", "both", "forward", "reverse")
CONDITIONS = ("unknown", "conditional", "flashing", "permanent", "posted", "school_days")
CLASS = ("designated", "inferred", "community")
LEGACY = 4
SCHEMA = 6  # Adds a provenance and conflict byte after each row’s rule reference.
EMPTY = 5  # explicit terminal withdrawal of all prior records, never an empty fetch


def openssl(*args, data=None):
    result = subprocess.run(
        ["openssl", *args],
        input=data,
        capture_output=True,
        env={"PATH": os.environ["PATH"]},
        timeout=20,
        check=False,
    )
    check(result.returncode == 0, "signature operation failed")
    return result.stdout


def seal(magic, body, private):
    signature = openssl("dgst", "-sha256", "-sign", str(private), data=DOMAIN[magic] + body)
    check(len(signature) == SIGNATURE, "unexpected signer")
    return magic + signature + body


def unseal(magic, blob, public=AUTHORITY):
    check(
        4 + SIGNATURE < len(blob) <= (LIMIT if magic in (b"SGZ1", b"SGF1") else 65536)
        and blob[:4] == magic,
        "bad envelope",
    )
    body = blob[4 + SIGNATURE :]
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / "signature"
        sig.write_bytes(blob[4 : 4 + SIGNATURE])
        openssl(
            "dgst",
            "-sha256",
            "-keyform",
            "DER",
            "-verify",
            str(public),
            "-signature",
            str(sig),
            data=DOMAIN[magic] + body,
        )
    return body


class Writer(bytearray):
    def put(self, fmt, *values):
        self.extend(struct.pack(">" + fmt, *values))

    def string(self, value, n=120, empty=False):
        data = clean(value, n, empty).encode()
        self.put("H", len(data))
        self.extend(data)

    def intervals(self, pairs, ceiling=1440, maximum=12):
        self.put("B", whole(len(pairs), 0, maximum))
        last = 0
        for a, b in pairs:
            self.put("ii", whole(a, last, ceiling - 1), whole(b, a + 1, ceiling))
            last = b


def validity(issued, until):
    whole(issued, 20000, 46999)
    whole(until, issued + 1, issued + 366)


def rule(out, spec, keys, snapshot):
    out.string(key(spec["id"]))
    out.put("H", keys.index(spec["src"]))
    out.string(spec["evidence"], 1024)
    zone = spec["tz"]
    check(zone.startswith(("America/", "Pacific/")), "timezone")
    ZoneInfo(zone)
    out.string(zone, 80)
    start = whole(spec["from"], 16001, snapshot["until"])
    end = whole(spec["to"], max(snapshot["issued"], start), min(start + 730, snapshot["issued"] + 400))
    mode = CONDITIONS[3:].index(spec["activation"])
    mask = whole(spec.get("mask", 0), 0, 127)
    dates = spec.get("dates", {})
    windows, doubt = spec.get("windows", []), spec.get("doubt", [])
    check(
        (mode == 0 and not (mask or windows or dates))
        or (mode == 1 and mask and windows)
        or (mode == 2 and dates),
        "rule completeness",
    )
    check(
        (not doubt or mode == 2)
        and all(
            b <= x or a >= y for x, y in doubt for slots in [windows, *dates.values()] for a, b in slots
        ),
        "uncertain minutes",
    )
    out.put("BiiB", mode, start, end, mask)
    out.intervals(windows)
    out.intervals(doubt)
    out.put("H", whole(len(dates), 0, 400))
    for d, spans in sorted(dates.items()):
        check(str(int(d)) == d, "canonical day")
        out.put("i", whole(int(d), start, end))
        out.intervals(spans)


def schema(snap):
    if not snap["roads"]:
        return EMPTY
    version = snap.get("format", LEGACY)
    check(type(version) is int and version in (LEGACY, SCHEMA), "wire schema")
    return version


def data_body(snap):
    """Validate semantic invariants while compiling a normalized edition to bytes."""
    name = snap["region"]
    issued, until = snap["issued"], snap["until"]
    validity(issued, until)
    keys = sorted(snap["origins"])
    community = name == "community-us"
    out = Writer()
    out.put(
        "iBiiiH",
        schema(snap),
        REGIONS[name],
        whole(snap["sequence"], 1, 2**31 - 1),
        issued,
        until,
        whole(len(keys), 1, 512),
    )
    for src in keys:
        item = snap["origins"][src]
        check((src == "osm") == community and not src.endswith("-grounds"), "origin scope")
        out.string(key(src, True))
        out.string(item["name"], 240)
        check(item["url"].startswith("https://"), "public attribution link")
        out.string(item["url"], 2048)
        out.string(item["license"], 500)
        out.string(item["credit"], 1024)
        retrieved = whole(item["retrieved"], 16001, issued)
        out.put("ii", retrieved, whole(item["vintage"], 0, retrieved))

    specs = {}
    for r in snap["roads"]:
        if "rule" in r:
            spec = r["rule"]
            check(specs.setdefault(spec["id"], spec) == spec, "inconsistent schedule")
    rule_ids = sorted(specs)
    out.put("H", whole(len(specs), 0, 0 if community else 500))
    for ident in rule_ids:
        rule(out, specs[ident], keys, snap)

    count = len(snap["roads"])
    out.put("i", whole(count, 0, 60000))
    check(count > 0 or snap["retired"], "empty snapshot")
    seen, vertices = set(), 0
    for r in sorted(snap["roads"], key=uid):
        check(uid(r) not in seen, "duplicate road ID")
        seen.add(uid(r))
        out.put("H", keys.index(r["src"]))
        out.string(key(r["id"]))
        out.string(r["road"], 320, True)
        check(region(r["state"], community) == name, "ownership mismatch")
        out.string(r["state"], 2)
        out.string(r["county"], 180)
        if r.get("fips"):
            fips = r["fips"]
            check(len(fips) == 5 and fips.isdigit() and fips[:2] == FIPS[r["state"]], "county")
        check(
            r["class"] in CLASS and (r["class"] == "community") == community and r["evidence"],
            "missing or inconsistent evidence",
        )
        out.string(r.get("times", ""), 120, True)
        review = whole(r["reviewed"], 16001, issued)
        expires = whole(r["until"], issued, review + 366)
        speed = whole(r.get("mph", 0), 0, 55)
        ordinary = whole(r.get("ordinary", 0), 0, 85)
        direction = DIRECTIONS.index(r.get("direction", "unknown"))
        mode = CONDITIONS.index(r.get("activation", "unknown"))
        spans = r.get("verified", [])
        check((not ordinary or ordinary >= max(speed, 5)) and (not speed or speed >= 5), "speed")
        check(bool(speed) == bool(spans), "speed extent")
        if speed:
            check(
                r["class"] == "designated" and r["road"] and direction and r.get("speed_evidence"),
                "speed without directional support",
            )
        link = -1
        if "rule" in r:
            spec = r["rule"]
            check(speed and mode >= 3 and spec["activation"] == CONDITIONS[mode], "unbound hours")
            link = rule_ids.index(spec["id"])
        else:
            check(mode < 3 and (not speed or mode in (1, 2)), "unsupported mode")
        out.put("iiBBBBh", review, expires, speed, ordinary, direction, mode, link)
        if schema(snap) == SCHEMA:
            conflict = r.get("conflict", False)
            check(
                type(conflict) is bool and (not conflict or not speed and not mode and not community),
                "conflicting speed or activation",
            )
            out.put("B", CLASS.index(r["class"]) | (4 if conflict else 0))
        out.intervals(spans, 1000000, 128)
        line = r["line"]
        metres(line)
        vertices += len(line)
        whole(vertices, 0, 1500000)
        out.put("H", len(line))
        for lat, lon in line:
            out.put("ii", lat, lon)

    retired = snap["retired"]
    out.put("i", whole(len(retired), 0, 60000))
    for ident in sorted(retired):
        check(ident not in seen, "duplicate or live withdrawal")
        seen.add(ident)
        src, local = ident.split("/", 1)
        check(src in keys, "foreign withdrawal")
        out.string(key(src, True))
        out.string(key(local))

    check(len(out) <= 24 * MIB, "oversized raw package")
    return bytes(out)


def catalog_body(state, payloads):
    validity(state["revision_day"], state["until"])
    names = sorted(state["regions"])
    check(set(names) == set(payloads), "missing regional package")
    out = Writer()
    out.put(
        "iiiiB",
        1,
        whole(state["revision"], 1, 2**31 - 1),
        state["revision_day"],
        state["until"],
        whole(len(names), 1, 64),
    )
    for name in names:
        snap = state["regions"][name]
        check(
            snap["region"] == name and snap["issued"] <= state["revision_day"] < snap["until"],
            "stale or mismatched package",
        )
        blob = payloads[name]
        out.put(
            "Biii32s",
            REGIONS[name],
            schema(snap),
            snap["sequence"],
            whole(len(blob), SIGNATURE + 5, LIMIT),
            bytes.fromhex(sha(blob)),
        )
    return bytes(out)


def pack(snap, signer):
    return seal(b"SGZ1", zipbytes(data_body(snap)), signer)
