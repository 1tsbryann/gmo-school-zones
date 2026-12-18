"""Reproducible NCES school-to-street review ledger. Never feeds the road generator."""

import collections
import hashlib
import random
from pathlib import Path

import campuses
import frontage
import screen
from common import ROOT, STATES, check, load, metres, save, uid


def roster(files):
    result = {}
    for (_, field, digest), file in zip(campuses.DATA, files, strict=True):
        raw = Path(file).read_bytes()
        check(hashlib.sha256(raw).hexdigest() == digest, "edition mismatch")
        for row in campuses.read(raw):
            if row["STFIP"] not in STATES:
                continue
            ident = field[0] + row[field]
            key = row["CNTY"]
            if len(key) == 3:
                key = row["STFIP"] + key
            check(ident not in result and key.startswith(row["STFIP"]), "roster")
            result[ident] = [key, row["NAME"]]
    save(ROOT / "config/roster.json.gz", result)


def classify(entries):
    if not entries:
        return "unresolved"
    kinds = {x[0] for x in entries}
    if "conflict" in kinds:
        return "conflict"
    # Multiple speeds on different approaches do not imply one campus-wide speed.
    for k in ["speed", "designation", "caution", "frontage"]:
        if k in kinds:
            return k
    raise ValueError("unknown evidence")


def test_path(line):
    # A coarse ideal sampling model for review, not a phone or legal activation test.
    span = metres(line)
    return [
        sum(int((span + (offset / 10) * step) // step) >= 2 for offset in range(10))
        for step in (26 * 0.44704 * 0.5, 26 * 0.44704, 45 * 0.44704 * 2)
    ]


def build(state, target):
    roster = load(ROOT / "config/roster.json.gz")
    counties = load(ROOT / "config/counties.json.gz")
    refs = {k for group in load(ROOT / "config/campuses.json.gz").values() for k, *_ in group}
    check(refs <= roster.keys(), "unknown campus")
    seen = collections.defaultdict(list)
    nearby = set()
    today = state["revision_day"]

    def visit(kind, name, line, key, county):
        normalized = screen.address(name)
        for ident, (distance, words, c) in screen.near(line, 150).items():
            if c != county:
                continue
            nearby.add(ident)
            if (
                distance <= 100
                and normalized
                and words
                and words[0].isdigit()
                and normalized == words[1:]
            ):
                seen[ident].append((kind, round(distance), key, line))

    for package in state["regions"].values():
        for r in package["roads"]:
            if not r["reviewed"] <= today <= r["until"]:
                continue
            kind = (
                "conflict"
                if r.get("conflict")
                else "speed"
                if r.get("mph") and r.get("speed_to", today) >= today
                else "designation"
                if r["class"] == "designated"
                else "caution"
            )
            visit(kind, r["road"], r["line"], uid(r), r.get("fips"))
    unavailable = []
    for st, meta in state.get("frontage", {}).items():
        basis, data = frontage.seed(st)
        if basis != meta["basis"] or not meta["vintage"] <= today <= meta["until"]:
            unavailable.append(st)
            continue
        retired = set(meta["retired"])
        for row in data["rows"]:
            key = frontage.label(row)
            if key not in retired:
                visit("frontage", row[2], row[6], key, row[3])
    stats = collections.defaultdict(collections.Counter)
    rows = collections.defaultdict(list)
    pool = collections.defaultdict(list)
    for county in counties:
        stats[county]["total"] = 0
    for ident, (county, name) in sorted(roster.items()):
        hits = seen.get(ident, [])
        kind = classify(hits) if ident in refs else "excluded"
        pick = min((x for x in hits if x[0] == kind), key=lambda x: x[1:3], default=None)
        rows[county].append(
            [ident, name, kind, pick[2] if pick else "", pick[1] if pick else None, ident in nearby]
        )
        if ident in refs:
            pool[county].append(ident)
        for scope in ("US", STATES[county[:2]], county):
            stats[scope]["total"] += 1
            stats[scope][kind] += 1
            if kind == "unresolved" and ident in nearby:
                stats[scope]["nearOnly"] += 1
    for key, value in rows.items():
        save(target / "schools" / (key + ".json"), value)
    rng = random.Random(state["revision"])
    selected = {rng.choice(v) for k, v in sorted(pool.items()) if k.startswith("12")}
    allids = sorted(refs - selected)
    selected.update(rng.sample(allids, min(512, len(allids))))
    sample = []
    for ident in sorted(selected):
        hits = seen.get(ident, [])
        sample.append(
            [ident, roster[ident][0], classify(hits), [[h[2], *test_path(h[3])] for h in hits]]
        )
    save(target / "samples.json", dict(revision=state["revision"], schools=sample))
    return dict(
        stats=stats,
        missingStates=unavailable,
        sample=len(sample),
        withoutMatch=sum(not r[3] for r in sample),
        short=sum(any(p[2] < 10 for p in r[3]) for r in sample),
    )
