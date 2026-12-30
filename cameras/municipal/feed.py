"""Municipal red-light inventories -> independent TIGER/Line junction evidence."""

import argparse
import datetime as dt
import json
import re
import sys
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __package__:
    from .inventory import fingerprint, read_roster, require, sha
    from .roads import alternative_names, boundary, junctions, resolve, street
else:
    sys.path.insert(0, str(HERE))
    sys.path.insert(1, str(HERE.parent))
    from inventory import fingerprint, read_roster, require, sha
    from roads import alternative_names, boundary, junctions, resolve, street

AGENT = "GMO Maps public camera ledger (+https://github.com/1tsbryann/gmo-school-zones)"
TODAY = dt.datetime.now(dt.timezone.utc).date()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("agency redirected, check source")


def get(url, limit=3_000_000):
    """Only reviewed origins are requested. The HTML itself never supplies another URL."""
    parts = urllib.parse.urlsplit(url)
    require(
        parts.scheme == "https"
        and parts.hostname
        and (
            parts.hostname.endswith(".gov")
            or parts.hostname
            in {
                "www.denvergov.org",
                "saferoutesforall.org",
                "www.sioux-city.org",
                "www.willowbrookil.org",
            }
        )
        and not parts.username
        and not parts.port,
        "unexpected source origin",
    )
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=48) as f:
        require(f.status == 200 and f.url == url, "unexpected response")
        data = f.read(limit + 1)
        require(
            0 < len(data) <= limit and len(data) == int(f.headers.get("Content-Length", len(data))),
            "response length",
        )
        return data


def census(year, area, product):
    base = f"tl_{year}_{area}_{product.lower()}"
    return base, f"https://www2.census.gov/geo/tiger/TIGER{year}/{product}/{base}.zip"


def census_label(source, label):
    # Only reviewed roster conventions may abbreviate a state route.
    match = re.fullmatch(r"(Hwy|Route|SR) ([0-9]+)", label)
    if match and match[1] in source.get("stateRouteNames", []):
        return "State Rte " + match[2]
    return label


def coordinates(source, rows, fetch):
    county = source["county"]
    edition = source["roadEdition"]
    checks = {}

    def load(product, area, limit):
        base, url = census(edition, area, product)
        raw = fetch(url, limit)
        checks[product] = {"url": url, "sha256": sha(raw)}
        return base, raw

    rings = []
    if source.get("place"):
        require(source["place"].startswith(county[:2]), "inconsistent municipality")
        rings = boundary(*load("PLACE", county[:2], 32_000_000), source["place"])
    names = {street(census_label(source, term)) for row in rows for term in row[:2]}
    extra = alternative_names(*load("FEATNAMES", county, 24_000_000), names)
    network = junctions(
        *load("EDGES", county, 65_000_000),
        names,
        source["bounds"],
        rings,
        extra,
        source.get("placeBoundary", False),
    )
    source["geometrySources"] = checks
    return network


def record(source, row, network, until):
    a, b, heading, status = row
    roads = [street(a), street(b)]
    require(roads[0] and roads[1] and roads[0] != roads[1], "empty or identical roads")
    key = fingerprint([roads if heading is not None else sorted(roads), heading])[:24]
    result = dict(
        source=source["id"],
        id=source["id"] + ":" + key,
        heading=heading,
        label=a + " & " + b,
        status=status,
    )
    if status == "confirmed":
        geometry, why = resolve(network, census_label(source, a), census_label(source, b), heading)
        if not geometry:
            result.update(status="candidate", reason=why)
        else:
            result.update(geometry, expires=until.isoformat())
    elif status == "held":
        result["reason"] = "movement, restriction or name needs review"
    return result


def collapse_repeats(records):
    """A second name for exactly the same node and movement is evidence, not a second alert."""
    canonical = {}
    for r in records:
        if r["status"] != "confirmed":
            continue
        first = canonical.setdefault((r["node"], r["heading"]), r["id"])
        if r["id"] != first:
            for key in ("lat", "lon", "expires"):
                del r[key]
            r.update(
                status="held", sameAs=first, reason="same reported movement at identical road node"
            )


def collect(spec, today=TODAY, fetch=get):
    source = {k: v for k, v in spec.items() if k != "parse"}
    policy = spec["parse"]
    until = today + dt.timedelta(days=90)
    if "reviewThrough" in spec:
        until = min(until, dt.date.fromisoformat(spec["reviewThrough"]))
    if "staticUntil" in policy:
        until = min(until, dt.date.fromisoformat(policy["staticUntil"]))
    require(today <= until, "manual review overdue")
    if policy.get("pdf"):
        require(policy.get("pinned") and policy.get("staticUntil"), "fixed report missing review")
        raw = fetch(spec["url"], 12_000_000)
        context = fetch(spec["context"])
        if policy.get("pdf") == "series":
            exhibit = spec["exhibit"]
            require(
                urllib.parse.urlsplit(exhibit).path.encode() in context
                and sha(fetch(exhibit)) == policy["exhibitDigest"],
                "current municipal location exhibit changed",
            )
        rows, info = read_roster(raw, policy, today, context)
    else:
        rows, info = read_roster(fetch(spec["url"]), policy, today)
    if "inventoryDate" in info:
        until = min(until, dt.date.fromisoformat(info["inventoryDate"]) + dt.timedelta(days=120))
    source.update(info, date=today.isoformat(), reported=len(rows), policyDigest=fingerprint(spec))
    network = coordinates(source, rows, fetch)
    records = sorted((record(source, row, network, until) for row in rows), key=lambda r: r["id"])
    collapse_repeats(records)
    source["statusCounts"] = dict(Counter(r["status"] for r in records))
    data = dict(sources=[source], records=records)
    check(spec, data)
    return data


def check(spec, data):
    (src,) = data["sources"]
    require(
        src["policyDigest"] == fingerprint(spec)
        and all(src.get(k) == v for k, v in spec.items() if k != "parse"),
        "stale publisher metadata",
    )
    rows = data["records"]
    if spec["parse"].get("pinned"):
        require(src["receipt"] == spec["parse"]["pinned"], "pinned receipt drift")
    require(
        len(rows) == src["reported"] == len({r["id"] for r in rows}) and rows, "row count or duplicate"
    )
    require(Counter(r["status"] for r in rows) == src["statusCounts"], "status count")
    seen = dt.date.fromisoformat(src["date"])
    until = seen + dt.timedelta(days=90)
    for cap in (spec.get("reviewThrough"), spec["parse"].get("staticUntil")):
        if cap:
            until = min(until, dt.date.fromisoformat(cap))
    if "inventoryDate" in src:
        until = min(until, dt.date.fromisoformat(src["inventoryDate"]) + dt.timedelta(days=120))
    require(seen <= until, "impossible review window")
    active = {(r["node"], r["heading"]): r["id"] for r in rows if r["status"] == "confirmed"}
    require(len(active) == src["statusCounts"].get("confirmed", 0), "duplicate road movement")
    for row in rows:
        if "sameAs" in row:
            require(
                row["status"] == "held" and active.get((row["node"], row["heading"])) == row["sameAs"],
                "invalid alternate movement",
            )
        require(
            row["status"]
            in {"candidate", "held", "confirmed", "inactive", "planned", "removed", "pending"},
            "unknown status",
        )
        require(row.get("heading") in {None, 0, 90, 180, 270}, "unexpected bearing")
        require(
            row["source"] == src["id"] and row["id"].startswith(src["id"] + ":"), "publisher mismatch"
        )
        labels = row["label"].split(" & ")
        require(len(labels) == 2, "bad label pair")
        canonical = record(src, (*labels, row["heading"], "candidate"), {}, until)
        require(row["id"] == canonical["id"], "unstable record identity")
        if row["status"] == "confirmed":
            require(0 <= row["spreadMeters"] <= 35 and len(row["roads"]) == 2, "unsupported crossing")
            require(
                not set(row["edges"][0]) & set(row["edges"][1]), "shared edge mistaken for intersection"
            )
            a, b, c, d = src["bounds"]
            require(
                a <= row["lat"] <= c
                and b <= row["lon"] <= d
                and row["node"]
                and len(row["edges"]) == 2
                and all(row["edges"]),
                "missing supported location",
            )
            require(seen <= dt.date.fromisoformat(row["expires"]) <= until, "out of review window")
        else:
            require("lat" not in row and "lon" not in row, "held item contains a point")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--only")
    cli.add_argument("--refresh", action="store_true")
    cli.add_argument("--out", required=True, type=Path)
    args = cli.parse_args()
    out = dict(sources=[], records=[])
    for spec in json.loads((HERE / "sources.json").read_text()):
        require(re.fullmatch(r"city-[a-z0-9-]+", spec["id"]), "invalid key")
        if args.only and args.only != spec["id"]:
            continue
        if args.refresh:
            data = collect(spec)
        else:
            data = json.loads((HERE / (spec["id"] + ".json")).read_text())
            check(spec, data)
        for k in out:
            out[k].extend(data[k])
    require(out["sources"], "unknown source")
    args.out.write_text(
        json.dumps(out, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    )


if __name__ == "__main__":
    main()
