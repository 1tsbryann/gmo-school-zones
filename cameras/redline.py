"""Reconcile reviewed public enforcements. No road or direction inferred from proximity."""

import datetime as dt
import gzip
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "src"))
from common import EAST, FIPS

STATES = set(FIPS) | {"PR", "VI", "GU", "AS", "MP"}
REGIONS = ("fl", "east", "west")
ID = re.compile(r"[a-zA-Z0-9._:-]{1,128}")
EPOCH = dt.date(1970, 1, 1)
AUTHORITY = ROOT / "authority.der"
LIMIT = 2_000_000
SIG = 384


def require(ok, message):
    if not ok:
        raise ValueError(message)


def day(value):
    return (dt.date.fromisoformat(value) - EPOCH).days


def date(number):
    return (EPOCH + dt.timedelta(days=number)).isoformat()


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def region(code):
    require(code in STATES, "invalid territory")
    return "fl" if code == "FL" else "east" if code in EAST else "west"


def field(s, limit):
    require(
        isinstance(s, str) and 0 < len(s.strip()) <= limit and all(c.isprintable() for c in s),
        "invalid text field",
    )
    return s.strip()


def identifier(s):
    require(isinstance(s, str) and ID.fullmatch(s), "unstable identity")
    return s


def validate(data, today):
    sources, seen = {}, set()
    for s in data["sources"]:
        key = identifier(s["id"])
        require(key not in sources, "duplicate source")
        sources[key] = s
        region(s["state"])
        field(s["jurisdiction"], 120)
        field(s["license"], 500)
        field(s["unit"], 120)
        url = urlsplit(field(s["url"], 400))
        require(url.scheme == "https" and url.hostname and not url.username, "invalid attribution")
        require(16000 <= day(s["date"]) <= today, "invalid review date")
        require(
            s.get("reported") is None or type(s["reported"]) is int and s["reported"] >= 0, "bad count"
        )
    require(sources and len(sources) <= 1024 and len(data["records"]) <= 100000, "size")
    for r in data["records"]:
        key = (r["source"], identifier(r["id"]))
        require(key[0] in sources and key not in seen, "unknown source or duplicate ID")
        seen.add(key)
        status = r["status"]
        require(
            status
            in {
                "candidate",
                "confirmed",
                "conflicting",
                "planned",
                "removed",
                "retired",
                "community",
                "inactive",
                "pending",
                "unknown",
                "unresolved",
                "withdrawn",
                "held",
                "excluded",
                "unconfirmed",
            },
            "unrecognized enforcement status " + str(status),
        )
        if status != "confirmed":
            continue
        s = sources[key[0]]
        field(r["label"], 300)
        lat, lon = r["lat"], r["lon"]
        require(all(type(n) in (float, int) and math.isfinite(n) for n in (lat, lon)), "coordinate")
        require(
            (17 < lat < 73 and -180 <= lon < -64)
            or (s["state"] in {"AS", "GU", "MP", "AK"} and -16 < lat < 72 and 140 < abs(lon) <= 180),
            "outside US",
        )
        require(s["state"] != "FL" or (24.2 < lat < 31.1 and -87.8 < lon < -79.8), "outside FL")
        h = r.get("heading")
        require(
            h is None or type(h) in (int, float) and math.isfinite(h) and 0 <= h < 360,
            "bad travel bearing",
        )
        if r.get("approach"):
            require(
                all(
                    type(c) in (int, float) and math.isfinite(c) and -180 <= c <= 180
                    for pt in r["approach"]
                    for c in pt
                ),
                "bad path coordinate",
            )
            pts = r["approach"]
            require(h is not None and 2 <= len(pts) <= 64, "approach")
            coords = [dict(lat=a, lon=b) for a, b in pts]
            length = sum(distance(a, b) for a, b in zip(coords, coords[1:]))
            require(25 <= length <= 2000 and distance(coords[-1], r) <= 41, "implausible approach")
        if r.get("expires"):
            require(day(r["expires"]) <= day(s["date"]) + 365, "invalid lifetime")
        if s.get("reviewThrough"):
            require(
                r.get("expires") and day(r["expires"]) <= day(s["reviewThrough"]),
                "record exceeds reviewed source lifetime",
            )
        if key[0] == "nat-nyc":
            require(
                r.get("observed") and r.get("expires") and s.get("latestObservation")
                and type(r.get("observationDays")) is int
                and 3 <= r["observationDays"] <= 90
                and day(s["date"]) > day(s["latestObservation"]) >= day(r["observed"])
                and day(s["date"]) - day(r["observed"]) <= 90
                and day(r["expires"]) == day(r["observed"]) + 90,
                "NY evidence outside observation window",
            )
    return sources


def distance(a, b):
    return 111195 * math.hypot(
        a["lat"] - b["lat"], (a["lon"] - b["lon"]) * math.cos(math.radians(a["lat"]))
    )


def streets(text):
    pair = re.split(r"\s+(?:@|&|·|AND|AT)\s+", text.upper().split(";")[0])
    value = [re.sub(r"^(?:[NSEW]/?B) +| +(?:[NSEW]/?B|NE|NW|SE|SW)$", "", arm).strip() for arm in pair]
    return sorted(value) if len(value) == 2 and all(len(x) >= 3 for x in value) else None


def reconcile(data, today, joins=None):
    from join import lookup

    if joins is None:
        joins = data.get("discovery", {}).get("crosswalks", {})
    sources = validate(data, today)
    active, grid, sites, links = [], {}, [], []
    # Direct anchor matching avoids chaining several short blocks into a single gigantic junction.
    # These are estimates of distinct intersection locations, never physical camera counts.
    for row in sorted(data["records"], key=lambda r: (r["source"], r["id"])):
        s = sources[row["source"]]
        state = s["state"]
        result = {"id": row["id"], "source": s["id"], "status": row["status"]}
        links.append(result)
        if row["status"] != "confirmed":
            continue
        checked = day(s["date"])
        until = day(row["expires"]) if row.get("expires") else checked + 90
        if until < today:
            result["status"] = "expired"
            continue
        key = digest(encode([s["id"], row["id"]]))[:24]
        y, x = int(row["lat"] * 500), int(row["lon"] * 500)
        near = [
            (distance(row, sites[i]["point"]), i)
            for a in range(y - 1, y + 2)
            for b in range(x - 2, x + 3)
            for i in grid.get((state, a, b), [])
        ]
        group = lookup(row, joins)
        pair = streets(row["label"])
        near = sorted(
            (d, i)
            for d, i in near
            if (
                d < 40
                or (
                    d < 120
                    and (
                        (pair and pair == streets(sites[i]["point"]["label"]))
                        or (group and group in sites[i]["junctions"])
                    )
                )
            )
            and not (group and any(k == group[0] and v != group[1] for k, v in sites[i]["junctions"]))
        )
        if near:
            i = near[0][1]
        else:
            i = len(sites)
            sites.append(
                dict(point=row, id=key, state=state, directions=set(), sources=set(), junctions=set())
            )
            grid.setdefault((state, y, x), []).append(i)
        site = sites[i]
        site["sources"].add(s["id"])
        if group:
            site["junctions"].add(group)
        heading = row.get("heading")
        if heading is not None:
            site["directions"].add(round(heading) % 360)
        result.update(site=site["id"], heading=heading)
        # Keep independent observations in the package for source removal/expiry fallback.
        active.append((state, s, row, key, checked, until, site["id"]))
    return active, sites, links


def packet_lines(rows, name):
    result = ["GMO-REDLIGHT-1\t" + name]
    seen = set()
    for state, s, r, key, start, end, site in rows:
        if region(state) != name:
            continue
        if s["id"] not in seen:
            seen.add(s["id"])
            license_name = s.get("shortLicense") or s["license"]
            if len(license_name) > 90:
                license_name = "Public facts • see GMO red-light source ledger"
            result.append(
                "\t".join(
                    (
                        "S",
                        s["id"],
                        state,
                        field(s["jurisdiction"], 120),
                        s["url"],
                        field(license_name, 100),
                    )
                )
            )
        h = r.get("heading")
        result.append(
            "\t".join(
                (
                    "R",
                    key,
                    s["id"],
                    site,
                    str(round(r["lat"] * 1e7)),
                    str(round(r["lon"] * 1e7)),
                    str(start),
                    str(end),
                    "-" if h is None else str(round(h) % 360),
                    r["label"][:140],
                    ";".join(f"{round(a * 1e7)},{round(b * 1e7)}" for a, b in r.get("approach", []))
                    or "-",
                )
            )
        )
    require(all(len(line.encode("utf-16-le")) < 8192 for line in result), "Android record length")
    body = ("\n".join(result) + "\n").encode()
    require(len(body) <= 12_000_000, "uncompressed size")
    return gzip.compress(body, compresslevel=9, mtime=0)


def signed(raw, key):
    sig = subprocess.run(
        ["openssl", "dgst", "-sha256", "-sign", str(key)], input=raw, capture_output=True, check=True
    ).stdout
    require(len(sig) == SIG, "key width")
    return sig + raw


def verify(packet, authority=AUTHORITY):
    require(SIG < len(packet) <= LIMIT, "packet size")
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / "sig"
        sig.write_bytes(packet[:SIG])
        p = subprocess.run(
            ["openssl", "dgst", "-sha256", "-keyform", "DER", "-verify", authority, "-signature", sig],
            input=packet[SIG:],
            capture_output=True,
        )
    require(p.returncode == 0, "signature")
    return packet[SIG:]


def inspect(folder, authority=AUTHORITY):
    idx = (folder / "index.gmri").read_bytes()
    lines = verify(idx, authority).decode("ascii").splitlines()
    magic, rev, issued, expires, ref = lines[0].split("\t")
    require(
        magic == "GMO-REDLIGHT-INDEX-1" and len(lines) == 4 and int(expires) == int(issued) + 35,
        "index",
    )
    require(ref == digest((folder / "evidence.json.gz").read_bytes()), "ledger digest")
    for want, line in zip(REGIONS, lines[1:]):
        name, sha, size, count = line.split("\t")
        require(want == name and re.fullmatch("[0-9a-f]{64}", sha), "region key")
        packet = (folder / (name + "-" + sha + ".gmrc")).read_bytes()
        require(len(packet) == int(size) and digest(packet) == sha, "package digest")
        records = gzip.decompress(verify(packet, authority)).decode().splitlines()
        require(
            records[0] == "GMO-REDLIGHT-1\t" + name
            and sum(x.startswith("R\t") for x in records) == int(count),
            "regional count",
        )
    return (
        int(rev),
        int(issued),
        json.loads(gzip.decompress((folder / "evidence.json.gz").read_bytes())),
    )


def publish(data, folder, previous, key, rev, today, authority=AUTHORITY):
    old = None
    if previous is not None:
        prior, when, old = inspect(previous, authority)
        require(rev > prior and today >= when, "rollback")
    rows, sites, links = reconcile(data, today)
    require(rows, "no evidence")
    data = dict(data, links=links, revision=rev, issued=date(today))
    if old:
        # Source scoped history. A missing point never revokes independent evidence.
        states = {(r["source"], r["id"]): r["status"] for r in data["records"]}
        ids = {k for k, status in states.items() if status == "confirmed"}
        checked = {s["id"]: day(s["date"]) for s in old["sources"]}
        withdrawn = {(r["source"], r["id"]): r for r in old.get("withdrawals", [])}
        for r in old["records"]:
            identity = (r["source"], r["id"])
            if r["status"] == "confirmed" and identity not in ids:
                # Absence or a downgrade is not proof of decommissioning.
                withdrawn[identity] = dict(
                    source=r["source"],
                    id=r["id"],
                    absentSince=date(today),
                    previousExpiry=r.get("expires") or date(checked[r["source"]] + 90),
                    statusAtLoss=states.get(identity, "absent"),
                )
        data["withdrawals"] = [w for k, w in withdrawn.items() if k not in ids]
    folder.mkdir(exist_ok=True, parents=True)
    evidence = gzip.compress(encode(data), mtime=0)
    (folder / "evidence.json.gz").write_bytes(evidence)
    lines = ["\t".join(map(str, ("GMO-REDLIGHT-INDEX-1", rev, today, today + 35, digest(evidence))))]
    for name in REGIONS:
        blob = signed(packet_lines(rows, name), key)
        sha = digest(blob)
        (folder / (name + "-" + sha + ".gmrc")).write_bytes(blob)
        lines.append(
            "\t".join(map(str, (name, sha, len(blob), sum(region(r[0]) == name for r in rows))))
        )
    (folder / "index.gmri").write_bytes(signed(("\n".join(lines) + "\n").encode(), key))
    require(inspect(folder, authority)[0] == rev, "staging verification")
    return data, sites
