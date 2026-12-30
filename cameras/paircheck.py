"""Check previously unmatched public document references. No path to the alert writer."""

import collections
import csv
import gzip
import json
import re
import time
from functools import lru_cache

import discover
import geography
from municipal import roads
from municipal.feed import census, get
from redline import ROOT, day, date, digest, distance, encode, require

EDITION = 2026
MAX_COUNTIES = 36
MAX_PAIRS = 1200
SCOPE_VERSION = 2


def labels(street):
    """Normalize official highway forms without guessing the system of a bare route number."""
    word = roads.street(street)
    for full, short in (
        ("NORTHWEST", "NW"),
        ("NORTHEAST", "NE"),
        ("SOUTHWEST", "SW"),
        ("SOUTHEAST", "SE"),
    ):
        word = re.sub(r"\b" + full + r"\b", short, word)
    match = re.fullmatch(
        r"(US|U S|STATE|SR|STATE HWY|STATE RTE|STATE RD|US RTE|US HWY) *(\d+[A-Z]?)", word
    )
    if match:
        number = match[2]
        if match[1].startswith("U"):
            return {word, "US HWY " + number, "US RTE " + number, "US " + number}
        return {word, "STATE HWY " + number, "STATE RTE " + number, "STATE RD " + number}
    return {word}


def region_index(data):
    by_name = collections.defaultdict(set)
    with gzip.open(ROOT / "jurisdictions.csv.gz", "rt") as f:
        for row in csv.DictReader(f):
            if row["scope"] in {"place", "county"}:
                by_name[row["state"], discover.normal(row["name"])].add(row["geoid"])
                by_name[
                    row["state"],
                    discover.normal(re.sub(r" (?:city|village|town|CDP)$", "", row["name"])),
                ].add(row["geoid"])
    points = json.loads((ROOT / "junction-geography.json").read_text())
    points.update(data.get("discovery", {}).get("geography", {}).get("points", {}))
    known = collections.defaultdict(set)
    sources = {s["id"]: s for s in data["sources"]}
    for r in data["records"]:
        if r["status"] != "confirmed" or not r.get("lat"):
            continue
        source = sources[r["source"]]
        name = source["state"], discover.normal(source["jurisdiction"])
        county, place = points.get(geography.key(r), (None, None))
        if county:
            known[name].add((county, place))
    return by_name, known


def area_for(state, agency, registry, infer, place_named=None):
    """A reference point selects a county file only. Always clip a place to its polygon."""
    name = state, discover.normal(agency)
    by_name, known = registry
    places = {a for a in by_name[name] if len(a) == 7}
    counties = {a for a in by_name[name] if len(a) == 5}
    if len(places) > 1 or len(counties) > 1:
        return None
    if not places and counties:
        return next(iter(counties)), ""
    if not places:
        # Incorporated-place ledger omits CDPs. Require both a matching county name
        # and one unambiguous previously mapped same-agency place in that county.
        if len(known[name]) == 1:
            county, place = next(iter(known[name]))
            if place and county in by_name[state, name[1] + "county"]:
                return county, place
        if not place_named or state not in geography.FIPS:
            return None
        # A statistical place is a search boundary, not a legal jurisdiction.
        # Do not infer by substring, edit distance or nearest town.
        places = place_named(geography.FIPS[state], name[1])
        if len(places) != 1:
            return None
    place = next(iter(places))
    candidates = {county for county, area in known[name] if area == place}
    if len(candidates) > 1:
        return None
    county = next(iter(candidates), None) or infer(place)
    if not county or county[:2] != place[:2] or counties and county not in counties:
        return None
    return county, place


class Network:
    def __init__(self, fetch):
        self.fetch = fetch
        self.hashes = {}
        self.places = {}
        self.place_labels = {}
        self.failed = set()
        self.read_state = lru_cache(maxsize=3)(lambda state: self.load("PLACE", state, 32_000_000))
        self.counties = None

    def load(self, kind, area, limit):
        base, url = census(EDITION, area, kind)
        raw = self.fetch(url, limit)
        self.hashes[base] = digest(raw)
        return base, raw

    def state(self, state):
        if state in self.failed:
            raise ValueError("state archive unavailable")
        try:
            return self.read_state(state)
        except Exception:
            self.failed.add(state)
            raise

    def place_named(self, state, normalized):
        if state not in self.place_labels:
            labels = collections.defaultdict(set)
            fields, n, first, width, attrs, _ = roads.dbf(*self.state(state), False)
            for offset in range(first, first + n * width, width):
                row = attrs[offset : offset + width]
                if row[:1] != b" ":
                    continue
                label = discover.normal(row[fields["NAME"]].decode().strip())
                geoid = row[fields["GEOID"]].decode()
                require(
                    len(geoid) == 7 and geoid.startswith(state) and geoid.isdigit(), "place identifier"
                )
                if label:
                    labels[label].add(geoid)
            self.place_labels[state] = labels
        return self.place_labels[state].get(normalized, set())

    def infer(self, place):
        if self.counties is None:
            self.counties = b""
            filename = "cb_2025_us_county_500k.zip"
            raw = self.fetch(geography.BASE + filename, 13_000_000)
            require(
                digest(raw) == json.loads((ROOT / "boundaries.json").read_text())[filename],
                "county edition",
            )
            self.counties = raw
        require(self.counties, "county layer unavailable")
        state = place[:2]
        if state not in self.places:
            fields, n, first, width, attrs, _ = roads.dbf(*self.state(state), False)
            points = {}
            for offset in range(first, first + n * width, width):
                row = attrs[offset : offset + width]
                if row[:1] == b" ":
                    points[row[fields["GEOID"]].decode()] = (
                        float(row[fields["INTPTLON"]]),
                        float(row[fields["INTPTLAT"]]),
                    )
            self.places[state] = geography.matches(points, self.counties)
        return self.places[state].get(place)

    def index(self, county, names):
        try:
            extra = roads.alternative_names(*self.load("FEATNAMES", county, 24_000_000), names)
        except Exception:
            self.hashes.pop(census(EDITION, county, "FEATNAMES")[0], None)
            extra = {}

        return roads.junctions(
            *self.load("EDGES", county, 65_000_000), names, [-90, -180, 90, 180], [], extra
        )


def crossing(index, road, cross, allowed):
    merged = {}
    for a in sorted(labels(road)):
        for b in sorted(labels(cross)):
            for node, (pt, names) in index.get((a, b), {}).items():
                if allowed(pt):
                    merged.setdefault(node, (pt, {}))[1].update(names)
    canonical = (roads.street(road), roads.street(cross))
    return roads.resolve({canonical: merged}, *canonical, None)


def marker(record):
    return digest(encode([record["source"], record["id"], record["lat"], record["lon"]]))[:24]


def locate(data, names, today, fetch=get, seconds=320):
    until = time.monotonic() + seconds
    registry = region_index(data)
    network = Network(fetch)
    output, groups = {}, collections.defaultdict(dict)
    with (ROOT / "florida/jurisdictions.csv").open() as f:
        south = {
            discover.normal(r["jurisdiction"])
            for r in csv.DictReader(f)
            if r["countyReferencePoint"] in discover.SOUTH
        }

    def priority(k):
        row = names[k][0]
        return (
            0
            if row["state"] == "FL" and discover.normal(row["agency"]) in south
            else 1
            if row["state"] == "FL"
            else 2,
            k,
        )

    # Leave national capacity when a state report contributes a large batch.
    ordered = sorted(names, key=priority)
    chosen = ordered[: MAX_PAIRS // 2]
    tail = ordered[MAX_PAIRS // 2 :]
    chosen.extend(sorted(tail, key=lambda k: priority(k)[0] != 2)[: MAX_PAIRS - len(chosen)])
    for k in chosen:
        row = names[k][0]
        hints = {discover.normal(item["area"]) for item in names[k] if item.get("area")}
        if time.monotonic() > until:
            break
        try:
            scope = (
                area_for(
                    row["state"],
                    next(iter(hints)) if len(hints) == 1 else row["agency"],
                    registry,
                    network.infer,
                    network.place_named,
                )
                if len(hints) < 2
                else None
            )
        except Exception:
            output[k] = {"result": "boundary unavailable"}
            continue
        if not scope:
            output[k] = {"result": "jurisdiction unresolved"}
            continue
        county, place = scope
        groups[county].setdefault(place, {})[k] = row
    sources = {s["id"]: s for s in data["sources"]}
    points = collections.defaultdict(list)
    for record in data["records"]:
        if record.get("lat") and record.get("lon"):
            points[sources[record["source"]]["state"]].append(record)
    queue = list(groups.items())
    front = queue[: MAX_COUNTIES // 2]
    back = sorted(queue[len(front) :], key=lambda item: item[0].startswith(geography.FIPS["FL"]))
    for county, places in (front + back)[:MAX_COUNTIES]:
        if time.monotonic() > until:
            break
        words = {
            v
            for group in places.values()
            for item in group.values()
            for attr in ("road", "cross")
            for v in labels(item[attr])
        }
        try:
            index = network.index(county, words)
        except Exception as exc:
            print("::warning::Street verification county", county, type(exc).__name__)
            for group in places.values():
                for k in group:
                    output[k] = {"result": "roads unavailable", "county": county}
            continue
        for place, group in places.items():
            try:
                rings = roads.boundary(*network.state(county[:2]), place) if place else []
                vertices = {pt for ring in rings for pt in ring}

                def allowed(pt):
                    return not rings or pt in vertices or roads.inside(*pt, rings)

                for k, row in group.items():
                    point, reason = crossing(index, row["road"], row["cross"], allowed)
                    proof = dict(county=county, place=place, result=reason or "shared node")
                    if census(EDITION, county, "FEATNAMES")[0] not in network.hashes:
                        proof["primaryOnly"] = True
                    if point:
                        proof["node"] = point["node"]
                        proof["near"] = sorted(
                            marker(r) for r in points[row["state"]] if distance(r, point) <= 35
                        )[:40]
                    output[k] = proof
            except Exception as exc:
                print("::warning::Street verification place", place, type(exc).__name__)
                for k in group:
                    output[k] = {"result": "boundary unavailable", "county": county}
    for v in output.values():
        v["checked"] = today
        v["scopeVersion"] = SCOPE_VERSION
    return output, network.hashes


def references(section):
    groups = collections.defaultdict(list)
    for url, c in section.get("checks", {}).items():
        if c.get("error"):
            continue
        for key, direction, status, page in c.get("rows", []):
            groups[key].append((c["state"], c["agency"], url, direction, status, page))
    return groups


def receipt_key(url, source, receipt, ended):
    return digest(encode([url, source, receipt, ended]))[:32]


def collect(section, prior, data, today, names, matches, fetch=get):
    # A fresh, exact approved street-name match exits this research queue.
    current = references(section)
    todo = set(current) - matches.keys()
    cache = prior.get("verification", {})
    old = cache.get("proofs", {}) if cache.get("edition") == EDITION else {}
    proofs = {k: v for k, v in old.items() if k in todo and v["checked"] >= today - 90}
    # A new or moved roster point should be considered on the next source read.
    sources = {s["id"]: s["state"] for s in data["sources"]}
    markers = collections.defaultdict(list)
    for r in data["records"]:
        if r.get("lat") and r.get("lon"):
            markers[sources[r["source"]]].append(marker(r))
    revisions = {st: digest(encode(sorted(v)))[:16] for st, v in markers.items()}
    due = {
        k: names[k]
        for k in todo & names.keys()
        if k not in proofs
        or proofs[k].get("positions") != revisions.get(current[k][0][0])
        or proofs[k].get("primaryOnly")
        or scope_retry(proofs[k])
        or proofs[k]["checked"] <= today - 45
        or proofs[k]["result"].endswith("unavailable")
        or proofs[k].get("scopeHash") != scope_hash(names[k])
    }
    hashes = cache.get("archives", {}) if old else {}
    if due:
        try:
            results, new_hashes = locate(data, due, today, fetch)
            # Bind previous receipts to the actual archive digests. Never apply a
            # revised polygon or road network to earlier results implicitly.
            changed = {key for key in new_hashes if key in hashes and hashes[key] != new_hashes[key]}
            proofs = {k: v for k, v in proofs.items() if not changed.intersection(archives(v))}
            for k, v in results.items():
                v["positions"] = revisions.get(current[k][0][0])
                v["scopeHash"] = scope_hash(names[k])
                proofs[k] = v
            hashes = {**hashes, **new_hashes}
        except Exception as exc:
            print("::warning::Street checks retained", type(exc).__name__)
    used = {name for v in proofs.values() for name in archives(v)}
    section["verification"] = dict(
        edition=EDITION, proofs=proofs, archives={k: v for k, v in hashes.items() if k in used}
    )


def scope_retry(proof):
    return (
        proof.get("result") == "jurisdiction unresolved"
        and proof.get("scopeVersion", 1) < SCOPE_VERSION
    )


def scope_hash(rows):
    return digest(encode(sorted({discover.normal(r.get("area", "")) for r in rows})))[:16]


def archives(proof):
    county = proof.get("county")
    if not county:
        return []
    names = [census(EDITION, county, "EDGES")[0]]
    if proof.get("place"):
        names.append(census(EDITION, county[:2], "PLACE")[0])
    if not proof.get("primaryOnly"):
        names.append(census(EDITION, county, "FEATNAMES")[0])
    return names


def possible_labels(parts):
    """Flag alternative spellings and split road names for human review only.

    Two adjacent roads can legitimately use each spelling, or a slash can
    describe two different branches. Keep these out of exact matches.
    """
    alternatives = {
        "HARBOR": "HARBOUR", "CENTER": "CENTRE", "THEATER": "THEATRE",
        "FORT": "FT", "MOUNT": "MT", "SAINT": "ST",
    }
    alternatives.update({v: k for k, v in alternatives.items()})
    for i, part in enumerate(parts):
        branches = re.split(r"\s+/\s+", part)
        if len(branches) == 2 and all(len(branch.split()) >= 2 for branch in branches):
            for branch in branches:
                yield (parts[1 - i], branch)
        words = part.upper().split()
        if len(words) >= 2 and words[0] in alternatives:
            yield (parts[1 - i], " ".join([alternatives[words[0]], *words[1:]]))


def outcomes(data, section, today, matches, signature):
    """Recalculate the evidence status at signing time, including expiry and withdrawals."""
    sources = {s["id"]: s for s in data["sources"]}
    direct = collections.defaultdict(set)
    possible = collections.defaultdict(set)
    nearby = {}
    receipts = collections.defaultdict(set)
    for r in data["records"]:
        s = sources[r["source"]]
        status = r["status"]
        if (
            status == "confirmed"
            and (day(r["expires"]) if r.get("expires") else day(s["date"]) + 90) < today
        ):
            status = "expired"
        if r.get("lat") and r.get("lon"):
            nearby[marker(r)] = status
        if r.get("receipt") and (not r.get("ended") or status == "retired"):
            receipts[receipt_key(s["url"], r["source"], r["receipt"], r.get("ended", ""))].add(status)
        parts = re.split(r"\s+(?:&|@|and|at)\s+", r.get("label", ""), flags=re.I)
        if len(parts) == 2:
            # Compare location text separately from a leading monitored direction.
            # Never remove a street's own compass prefix, e.g. W Main Street.
            parts = [re.sub(r"^(?:[NS](?:E|W)?|[EW])/?B\s+", "", v, flags=re.I) for v in parts]
            direct[signature(s["state"], s["jurisdiction"], parts)].add(status)
            for variant in possible_labels(parts):
                possible[signature(s["state"], s["jurisdiction"], variant)].add(status)
    verification = section.get("verification", {})
    proofs = verification.get("proofs", {}) if verification.get("edition") == EDITION else {}
    for key, refs in sorted(references(section).items()):
        if key in matches:
            continue
        urls = {r[2] for r in refs}
        context = {r[4] for r in refs}
        structured = set()
        for u in urls:
            for token in section["checks"][u].get("receipts", {}).get(key, []):
                structured.update(receipts.get(token, ()))
        statuses = direct[key] | structured
        flags = {section["checks"][url].get("inventory", {}).get(key) for url in urls} - {None}
        proof = proofs.get(key, {})
        if proof and (proof["checked"] < today - 90 or proof["checked"] > today):
            proof = {}
        near = {nearby[k] for k in proof.get("near", []) if k in nearby}
        geo = proof.get("result", "awaiting check")
        if (
            len(flags) > 1
            or "conflicting" in flags
            or ("confirmed" in statuses and flags & {"other-camera", "inactive-listed"})
        ):
            decision = "conflicting listings"
        elif flags == {"other-camera"}:
            decision = "other camera type"
        elif flags == {"inactive-listed"}:
            decision = "inactive listing"
        elif "conflicting" in statuses or len(statuses) > 1:
            decision = "mixed roster evidence"
        elif statuses == {"confirmed"}:
            decision = "current roster overlap"
        elif statuses:
            decision = "non-active roster evidence"
        elif flags == {"active-listed"}:
            decision = "reported active, needs corroboration"
        elif context - {"candidate"}:
            decision = "context needs review"
        elif "confirmed" in near:
            decision = "near current record"
        elif possible[key]:
            decision = "possible roster variant"
        elif geo == "shared node":
            decision = "junction only"
        else:
            decision = "location unresolved"
        yield dict(
            street_pair_id=key,
            state=refs[0][0],
            agency=refs[0][1],
            references=len(refs),
            documents=len(urls),
            context="|".join(sorted(context)),
            roster="|".join(sorted(statuses)),
            receipt=bool(structured),
            listing="|".join(sorted(flags)),
            geometry=geo,
            county=proof.get("county", ""),
            place=proof.get("place", ""),
            primary_only=proof.get("primaryOnly", False),
            near_35m="|".join(sorted(near)),
            checked=date(proof["checked"]) if proof else "",
            assessment=decision,
            possible_variant="|".join(sorted(possible[key])),
        )


def report(folder, data, section, today, matches, signature, table):
    rows = list(outcomes(data, section, today, matches, signature))
    fields = "street_pair_id state agency references documents context roster receipt listing geometry county place primary_only near_35m checked assessment".split()
    fields.append("possible_variant")
    table(folder / "pair-checks.csv", fields, [[row[f] for f in fields] for row in rows])
    return dict(
        unmatched=len(rows),
        assessed=sum(bool(r["checked"]) for r in rows),
        junctions=sum(r["geometry"] == "shared node" for r in rows),
        primaryOnly=sum(r["primary_only"] for r in rows),
        decisions=dict(collections.Counter(r["assessment"] for r in rows)),
        geography=dict(collections.Counter(r["geometry"] for r in rows)),
    )
