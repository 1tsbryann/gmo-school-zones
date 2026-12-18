"""Optional street frontage near mapped schools, entirely separate from restrictions.

© OpenStreetMap contributors. Database licensed under ODbL 1.0.
A road along a mapped campus is neither an entrance nor evidence of a school zone.
"""

import hashlib
import json
import re
import struct
from collections import Counter
from functools import lru_cache

from common import (
    FIPS,
    MIB,
    ROOT,
    canonical,
    check,
    clean,
    day,
    metres,
    sha,
    unzip,
    whole,
    zipbytes,
)
from community import simple_line

SEEDS = ROOT / "config" / "frontage"
BASELINE = day("2026-12-14")
CAP = 6 * MIB
NAME = "school-frontage"
TERM = 182
CREDIT = "© OpenStreetMap contributors · https://www.openstreetmap.org/copyright"
LICENSE = "https://opendatacommons.org/licenses/odbl/1-0/"
ID = re.compile(r"[wr][1-9][0-9]{0,13}")
HEX = re.compile(r"[a-f0-9]{64}")


def label(row):
    return sha(canonical([row[0], sorted(row[5]), row[6]]))[:24]


def watch(rows):
    refs = {}
    for road, version, _, _, _, grounds, _ in rows:
        for name, rev in {**grounds, "w" + str(road): version}.items():
            check(refs.setdefault(name, rev) == rev, "inconsistent reference version")
    return refs


def parts(path, mode, identifiers):
    import osmium as osm

    if identifiers:
        for obj in osm.FileProcessor(str(path), mode).with_filter(
            osm.filter.IdFilter(list(identifiers))
        ):
            if obj.id in identifiers:
                yield obj


def survey(path, refs):
    """Hash only dependencies of the reviewed clips. A node may move without a way edit."""
    import osmium as osm

    ways = {int(k[1:]) for k in refs if k[0] == "w"}
    areas = {int(k[1:]) for k in refs if k[0] == "r"}
    groups = {}
    for rel in parts(path, osm.osm.RELATION, areas):
        key = "r" + str(rel.id)
        if rel.version != refs[key] or rel.tags.get("amenity") != "school":
            continue
        members = [(item.ref, item.role) for item in rel.members if item.type == "w"]
        if not 0 < len(members) <= 5000:
            continue
        groups[key] = members
        ways.update(k for k, _ in members)
    check(len(ways) <= 400000, "too many referenced ways")
    links = {}
    nodes = set()
    for feature in parts(path, osm.osm.WAY, ways):
        if not 2 <= len(feature.nodes) <= 5000:
            continue
        positions = [n.ref for n in feature.nodes]
        links[feature.id] = (feature.version, positions)
        nodes.update(positions)
        check(len(nodes) <= 8000000, "too many referenced nodes")
    coords = {}
    for n in parts(path, osm.osm.NODE, nodes):
        if n.location.valid():
            coords[n.id] = (n.location.y, n.location.x)
    features = {}
    for i, (rev, ids) in links.items():
        if not all(k in coords for k in ids):
            continue
        h = hashlib.sha256(struct.pack(">QI", i, rev))
        for node in ids:
            h.update(struct.pack(">Qii", node, *coords[node]))
        features[i] = h.hexdigest()
    out = {}
    for name, version in refs.items():
        num = int(name[1:])
        if name[0] == "w":
            if num in features and links[num][0] == version:
                out[name] = features[num]
        elif name in groups and all(i in features for i, _ in groups[name]):
            out[name] = sha(
                canonical([name, version, [(features[i], role) for i, role in groups[name]]])
            )
    return out


def affected(rows, expected, observed):
    bad = {k for k, v in expected.items() if observed.get(k) != v}
    return {label(row) for row in rows if "w" + str(row[0]) in bad or bad.intersection(row[5])}


def inspect_rows(state, rows):
    # This schema has no speed, schedule, official designation or direction-of-restriction field.
    counts = Counter()
    seen = set()
    grounds = set()
    ways = set()
    length = 0.0
    whole(len(rows), 0, 60000)
    for row in rows:
        road, version, street, county, travel, places, line = row
        whole(road, 1, 10**14)
        whole(version, 1, 2**31 - 1)
        clean(street, 320)
        check(
            type(county) is str and re.fullmatch("[0-9]{5}", county) and county[:2] == FIPS[state],
            "frontage county",
        )
        check(travel in ("both", "forward", "reverse"), "uncertain road flow")
        check(type(places) is dict and 1 <= len(places) <= 64, "no campus basis")
        for name, revision in places.items():
            check(ID.fullmatch(name), "campus reference")
            whole(revision, 1, 2**31 - 1)
        span = metres(line)
        check(10 <= span <= 1600 and len(line) <= 1024 and simple_line(line), "frontage geometry")
        code = label(row)
        check(code not in seen, "duplicate frontage")
        seen.add(code)
        length += span
        ways.add(road)
        grounds.update(places)
        counts[county] += 1
    return dict(
        count=len(rows),
        ways=len(ways),
        sites=len(grounds),
        metres=round(length),
        counties=dict(counts),
        active=sha(canonical(sorted(seen))),
    )


def seed(state):
    check(state in FIPS, "unknown state")
    blob = (SEEDS / (state + ".json.gz")).read_bytes()
    data = json.loads(unzip(blob, 64 * MIB))
    rows = data["rows"]
    check(
        data.keys() == {"rows", "watched", "state", "vintage"} and data["state"] == state,
        "wrong frontage source",
    )
    whole(data["vintage"], BASELINE, 2**31 - 1)
    refs = watch(rows)
    check(
        refs.keys() == data["watched"].keys()
        and all(HEX.fullmatch(h) for h in data["watched"].values()),
        "invalid geometry controls",
    )
    return sha(blob), data


def entry(state, revision, vintage, basis, rows, retired):
    remaining = [r for r in rows if label(r) not in retired]
    return dict(
        sequence=revision,
        vintage=vintage,
        until=vintage + TERM,
        basis=basis,
        retired=sorted(retired),
        **inspect_rows(state, remaining),
    )


def initial(state, revision):
    basis, data = seed(state)
    return entry(state, revision, data["vintage"], basis, data["rows"], set())


def refresh(state, path, prior, revision, vintage, scan=survey):
    basis, data = seed(state)
    check(prior["basis"] == basis, "review file changed")
    check(prior["vintage"] <= vintage <= revision // 1000, "frontage vintage regression")
    rows = data["rows"]
    removed = set(prior["retired"])
    observed = scan(path, watch(rows))
    lost = affected(rows, data["watched"], observed)
    check(len(lost - removed) <= max(3, prior["count"] // 5), "unusual frontage turnover")
    if vintage == prior["vintage"]:
        check(lost <= removed, "conflicting same-day frontage")
        return prior
    # Unchanged presence on a later survey cannot restore an earlier withdrawn identity.
    return entry(state, revision, vintage, basis, rows, removed | lost)


def prepare(previous, revision):
    entries = previous.get("frontage")
    if entries is None:
        return {k: initial(k, revision) for k in sorted(FIPS)}
    check(entries.keys() == FIPS.keys(), "incomplete frontage catalog")
    result = dict(entries)
    for key, old in entries.items():
        # The active set may only grow from a reviewed replacement, bound to
        # the exact seed it supersedes. A change is never a fresh observation.
        basis = sha((SEEDS / (key + ".json.gz")).read_bytes())
        if basis == old["basis"]:
            continue
        change = SEEDS / "reviews" / (key + ".json.gz")
        decision = json.loads(unzip(change.read_bytes(), 4 * MIB))
        _, data = seed(key)
        check(
            decision.keys() == {"prior", "next", "withdrawn", "added"}
            and decision["prior"] == old["basis"]
            and decision["next"] == basis,
            "unreviewed frontage replacement",
        )
        check(old["vintage"] < data["vintage"] <= revision // 1000, "stale reviewed frontage")
        live = {label(row) for row in data["rows"]} - set(old["retired"])
        added, withdrawn = set(decision["added"]), set(decision["withdrawn"])
        check(added <= live and not withdrawn.intersection(live), "inconsistent reviewed changes")
        remaining = (live - added) | withdrawn
        check(
            sha(canonical(sorted(remaining))) == old["active"], "unaccounted frontage loss or addition"
        )
        removed = set(old["retired"]) | withdrawn
        check(all(re.fullmatch(r"[0-9a-f]{24}", k) for k in removed), "invalid review retirement")
        result[key] = entry(key, revision, data["vintage"], basis, data["rows"], removed)
    return result


def file(state, number):
    check(state in FIPS, "unknown state")
    whole(number, 1, 2**31 - 1)
    return f"near-{state}-{number}.gmosites"


def descriptor(item):
    return {k: item[k] for k in ("sequence", "bytes", "sha256", "vintage", "until", "count")}


def references(items, version):
    check(items.keys() == FIPS.keys(), "state inventory")
    result = {}
    for name, item in items.items():
        check(item == descriptor(item), "state metadata")
        n = whole(item["sequence"], 1, version)
        whole(item["bytes"], 389, CAP)
        whole(item["count"], 0, 60000)
        whole(item["vintage"], BASELINE, n // 1000)
        check(
            HEX.fullmatch(item["sha256"]) and item["until"] == item["vintage"] + TERM,
            "invalid frontage advertisement",
        )
        if n == version:
            result[file(name, n)] = CAP
    return result


def successor(before, after, revision):
    if not before and not after:
        return
    check(after.keys() == FIPS.keys(), "lost frontage coverage")
    for name, current in after.items():
        old = before.get(name)
        if old == current:
            continue
        check(current["sequence"] == revision, "unbound frontage sequence")
        if old:
            check(
                current["vintage"] > old["vintage"] and set(old["retired"]) <= set(current["retired"]),
                "lost frontage history",
            )
            if current["basis"] != old["basis"]:
                expected = prepare({"frontage": before}, revision)[name]
                check(
                    {k: v for k, v in current.items() if k not in ("bytes", "sha256")} == expected,
                    "unreviewed baseline migration",
                )


def package(state, meta):
    basis, data = seed(state)
    check(meta["basis"] == basis, "unreviewed geography source")
    removed = set(meta["retired"])
    rows = [r for r in data["rows"] if label(r) not in removed]
    check(len(removed) <= 60000, "withdrawal budget")
    raw = canonical(
        dict(
            schema=1,
            kind=NAME,
            state=state,
            attribution=CREDIT,
            license=LICENSE,
            sequence=meta["sequence"],
            vintage=meta["vintage"],
            until=meta["until"],
            retired=meta["retired"],
            rows=rows,
        )
    )
    check(len(raw) <= 32 * MIB, "oversized state")
    return zipbytes(raw)


def publish(data, bodies, revision, private):
    import wire

    result = {}
    for state, entry_info in data.items():
        if entry_info["sequence"] != revision:
            result[state] = entry_info
            continue
        blob = wire.seal(b"SGF1", package(state, entry_info), private)
        bodies[file(state, revision)] = blob
        result[state] = dict(entry_info, bytes=len(blob), sha256=sha(blob))
    return result


def decode(payload):
    raw = unzip(payload, 32 * MIB)
    obj = json.loads(raw)
    check(
        canonical(obj) == raw
        and obj.keys()
        == {
            "schema",
            "kind",
            "state",
            "sequence",
            "attribution",
            "license",
            "vintage",
            "until",
            "rows",
            "retired",
        },
        "frontage schema",
    )
    check(
        obj["schema"] == 1
        and obj["state"] in FIPS
        and obj["kind"] == NAME
        and obj["license"] == LICENSE
        and obj["attribution"] == CREDIT,
        "not campus frontage data",
    )
    n = whole(obj["sequence"], 1, 2**31 - 1)
    v = whole(obj["vintage"], BASELINE, n // 1000)
    check(type(obj["until"]) is int and obj["until"] == v + TERM, "frontage source dates")
    retired = obj["retired"]
    check(
        len(retired) <= 60000
        and retired == sorted(set(retired))
        and all(re.fullmatch("[0-9a-f]{24}", r) for r in retired),
        "invalid retired clip list",
    )
    check(set(retired).isdisjoint(label(r) for r in obj["rows"]), "live and retired")
    summary = inspect_rows(obj["state"], obj["rows"])
    check(summary["count"] or retired, "unexplained empty frontage")
    return dict(state=obj["state"], sequence=n, vintage=v, until=v + TERM, retired=retired, **summary)


def verify(state, meta, blob, authority):
    import wire

    check(len(blob) == meta["bytes"] and sha(blob) == meta["sha256"], "damaged frontage")
    report = json.loads(readback(wire.unseal(b"SGF1", blob, authority)))
    check(
        report.pop("state") == state
        and all(report.get(k) == v for k, v in meta.items() if k not in ("basis", "bytes", "sha256")),
        "incorrect state report",
    )
    return report


@lru_cache(maxsize=64)
def readback(payload):
    # Cache immutable facts only within a verification process. Signature checks always run.
    return canonical(decode(payload))


def verify_set(entries, bodies, revision, authority):
    for code, meta in entries.items():
        check(
            meta.keys()
            == {
                "sequence",
                "vintage",
                "until",
                "basis",
                "retired",
                "count",
                "ways",
                "sites",
                "metres",
                "counties",
                "active",
                "bytes",
                "sha256",
            }
            and HEX.fullmatch(meta["basis"])
            and HEX.fullmatch(meta["active"]),
            "state report",
        )
        check(sum(meta["counties"].values()) == meta["count"], "county total mismatch")
        if meta["sequence"] == revision:
            verify(code, meta, bodies[file(code, revision)], authority)
