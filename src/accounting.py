"""Account once for each agency observation without publishing unused source records."""

from collections import Counter, defaultdict

from common import canonical, check, sha, uid


def label(feed, ident):
    # These are reproducible join keys for public records, not anonymized personal data.
    return sha(canonical([feed, ident]))[:24]


def default_reason(feed, obj):
    fields = obj["fields"]
    if feed == "miami":
        return {
            1: "held • future construction",
            2: "held • new construction",
            3: "held • no accepted signed road association",
            4: "held • reconstruction",
            5: "withdrawn • deconstruction",
            6: "withdrawn • removed asset",
        }.get(fields.get("CNSTRSTAT"), "held • installation unknown")
    if obj.get("law"):
        return "held • no reviewed linear reference"
    if feed == "nyc-orders":
        if fields.get("sign_design_voided_on_date"):
            return "held • retired design"
        return "held • no reviewed facing pair and direction"
    if feed in ("arlington-local", "nyc-lines") or feed.startswith("hpms-"):
        return "held • no approved directional match"
    if not obj.get("paths"):
        return "held • no geometry"
    if feed in ("md-public", "md-private", "md-charter"):
        return "held • no dependent road"
    if feed == "dc-streets":
        return "held • no approved block and sign match"
    if feed in ("dc-plates", "sea-signs", "sea-beacons"):
        return "held • no approved roadway association"
    if feed == "bcfaces":
        if fields.get("assembly_condition") == "proposed_":
            return "held • proposed sign"
        if fields.get("primary_sign") not in ("school_s4_3_", "end_school_zone_s5_2_"):
            return "held • no regulatory school panel"
        return "held • no accepted sign and direction match"
    if feed == "beacons":
        return "held • no accepted beacon and direction match"
    if feed == "fl-duval":
        if fields.get("STATUS") != "A":
            return "held • active status missing"
        if (
            fields.get("CLASS") != "A"
            or fields.get("ONEWAY") != "B"
            or fields.get("CLASSTYPE") not in ("Local", "Collector")
        ):
            return "held • road type or direction"
    if feed == "fdot4":
        return "held • state road overlap review"
    if feed == "fl-pbc":
        return "held • unconfirmed flasher association"
    if feed == "ak":
        return "held • road or geometry checks"
    return "held • no approved road match"


def snapshot(feed, records, previous):
    received = {label(feed, key): default_reason(feed, obj) for key, obj in records.items()}
    check(len(received) == len(records), "inventory collision")
    old = previous.get("inventory", {})
    if len(old) >= 20:
        check(len(old.keys() - received.keys()) <= max(4, len(old) // 5), "abrupt identifier turnover")
    # Record the transition only once. Past disappearances remain in the signed history.
    return {
        "inventory": received,
        "disappeared": sorted(old.keys() - received.keys()),
        "added": len(received.keys() - old.keys()) if old else None,
    }


def account(state, candidates, approvals):
    """Reconcile only after geometry and speed conflicts, expiry and duplicate suppression."""
    marks = defaultdict(dict)

    def mark(row, outcome, speed_only=False):
        pins = row.get("speed_evidence", [])
        if not speed_only:
            pins = row["evidence"] + pins
        for feed, ident, digest in pins:
            info = state["feeds"][feed]
            key = label(feed, ident)
            if "inventory" not in info:
                continue  # Editions predating inventory support or a bootstrap outage.
            if key not in info["inventory"] or digest in info.get("bad", {}):
                check(outcome != "used", "unverified active observation")
                continue
            marks[feed][key] = outcome

    for rows in approvals.values():
        for row in rows:
            mark(row, "held • inactive approval")
            if uid(row) in state["held"]:
                item = state["held"][uid(row)]
                mark(row, "held • evidence review", item["kind"] == "speed")
    for row in candidates:
        name = uid(row)
        if name in state["duplicates"]:
            mark(row, "duplicate")
        elif name in state["conflicts"]:
            mark(row, "held • conflicting restrictions", True)
    for region, snap in state["regions"].items():
        if region != "community-us":
            for row in snap["roads"]:
                mark(row, "used")
    report = {}
    for feed, info in state["feeds"].items():
        if "inventory" not in info:
            continue
        entries = defaultdict(list)
        for key, fallback in info["inventory"].items():
            entries[marks[feed].get(key, fallback)].append(key)
        report[feed] = {k: sorted(ids) for k, ids in entries.items()}
    state["intake"] = report
    validate(state)


def summary(groups):
    totals = Counter()
    for key, items in groups.items():
        totals[key.split(" • ")[0]] += len(items)
    return dict(totals)


def validate(state):
    if "intake" not in state:
        return  # Original signed editions.
    expected = {feed for feed, info in state["feeds"].items() if "inventory" in info}
    check(state["intake"].keys() == expected, "missing intake")
    for feed, groups in state["intake"].items():
        info = state["feeds"][feed]
        flat = [key for ids in groups.values() for key in ids]
        check(
            len(flat) == info["count"] == len(info["inventory"])
            and set(flat) == info["inventory"].keys(),
            "unaccounted observation",
        )
        check(not (set(flat) & set(info["disappeared"])), "present withdrawn observation")
        check(
            summary(groups).keys() <= {"used", "duplicate", "held", "withdrawn"}, "invalid disposition"
        )
