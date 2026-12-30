"""Apply conservative incremental changes to previously vetted public rosters."""

import datetime as dt
import re

if __package__:
    from . import tables_fl as tables
    from . import topology as geo
else:
    import tables_fl as tables
    import topology as geo

COUNTIES = {
    "12057": "b3c14d43243f7b7e58949134193d63a80f87b8c1efc887b43484d77250ed728c",
    "12086": "3e61cab34e5a921a7f0f902a78ef4db97eda3bbdbce391802b5660db31afd8c7",
    "12095": "ec350b5aec84087d7cfcce64e77e22345593768830c6e0088b6f9f27359e7f52",
    "12097": "f87703c6be22a0b1ae6ff04174072013cabe0f9374ab068c586b95943efa688e",
}
PLACES = "38a86feeb17300f9991d5c89b5fb1d61c42823cc4bacb1f7f0738605a22ed8ec"
SCOPE = {
    "av": ("12086", "1202681"),
    "mb": ("12086", "1245025"),
    "pcpd": ("12086", "1256625"),
    "sib": ("12086", "1269555"),
    "tampa": ("12057", "1271000"),
    "hcso": ("12057", None),
    "oc": ("12095", None),
    "osc": ("12097", None),
}
ROOT = "https://www2.census.gov/geo/tiger/TIGER2026"


def aliases(desc):
    return [
        s.strip()
        for s in desc.split("/")
        if not re.match(r"^(?:U\.?S\.?|S[HR]|CR|Co Rd|FL)\s*\d+", s.strip(), re.I)
    ]


def geometry(key, new, archive=geo.archive):
    county, place = SCOPE[key]
    body = archive(f"{ROOT}/EDGES/tl_2026_{county}_edges.zip", COUNTIES[county])
    roads = geo.Roads.read(body, county, {s for e in new for s in aliases(e.street) + aliases(e.cross)})
    shape = None
    if place:
        shape = geo.boundary(archive(f"{ROOT}/PLACE/tl_2026_12_place.zip", PLACES), place)
    return roads, shape


def locate(key, e, roads, bounds):
    if e.restricted or e.end or key not in SCOPE:
        return None
    if SCOPE[key][1] and not bounds:
        return None
    if key == "oc" and not e.pin:
        return None
    left, right = aliases(e.street), aliases(e.cross)
    if len(left) != 1 or len(right) != 1:
        return None
    a, b = left[0], right[0]
    # Sheriff rosters list intersection and compass approaches without specifying
    # which street is inbound. Require exactly one viable road, never guess.
    choices = [(a, b), (b, a)] if key == "hcso" else [(a, b)]
    accepted = []
    for u, v in choices:
        path = roads.locate(u, v, e.angle, bounds, e.pin)
        method = "unique-road-pair"
        if not path:
            path = roads.divided_crossing(u, v, e.angle, bounds, e.pin)
            method = "first-divided-crossing"
        if path:
            accepted.append(dict(path, label=u + " & " + v, method=method))
    if len(accepted) == 1:
        return accepted[0]
    return None


def delta(key, s, rows, observations, now, loader=geometry):
    """Match the complete roster to stable observation fingerprints before admitting additions.

    Explicit turn-off dates override previous active observations. Changed facts
    or unexplained disappearance require review, even on a successful download.
    """
    today = now.isoformat()
    previous = {r["receipt"]: r for r in rows}
    current = {o.fingerprint(): o for o in observations}
    tables.require(
        len(previous) == len(rows) == s["reviewRows"] and len(observations) == len(current),
        "duplicate receipt",
    )
    tables.require(previous.keys() <= current.keys(), "missing or changed roster facts")
    additions = [o for k, o in current.items() if k not in previous]
    tables.require(len(additions) <= min(12, max(3, len(rows) // 4)), "abnormal expansion")
    active = {(r["node"], r["heading"]) for r in rows if r["status"] == "confirmed"}
    changed = False
    for receipt, r in previous.items():
        e = current[receipt]
        if r.get("ended"):
            tables.require(e.end and e.end == r["ended"], "retirement changed")
        elif e.end:
            tables.require(e.end <= today and e.end >= e.start, "bad withdrawal date")
            for field in ("approach", "edges", "heading", "declared"):
                r.pop(field, None)
            r.update(status="retired", ended=e.end, reason="Publisher supplied an explicit end of service.")
            changed = True

    if additions:
        to_match = [
            e for e in additions if not e.end and not e.restricted and (not e.start or e.start <= today)
        ]
        net, bounds = loader(key, to_match) if to_match else (None, None)
        for e in additions:
            facts = e.fingerprint()
            r = dict(
                source=s["id"],
                id="row-" + facts[:24],
                receipt=facts,
                checked=today,
                status="held",
                reason="Crosswalk, turn, operation or geometry requires corroboration.",
                label=e.street + " & " + e.cross,
                declared=e.angle,
            )
            point = locate(key, e, net, bounds) if e in to_match else None
            if e.end:
                tables.require(e.end <= today, "withdrawal in future")
                r.update(status="retired", ended=e.end, reason="Explicit end of service.")
            elif point is not None and (not e.start or e.start <= today):
                direction = point["node"], point["heading"]
                if direction in active:
                    r.update(status="excluded", reason="Duplicate movement within the same inventory.")
                else:
                    active.add(direction)
                    r.update(
                        status="confirmed",
                        reason="New official roster movement and unique Census road path.",
                        expires=(now + dt.timedelta(days=90)).isoformat(),
                        **point,
                    )
            rows.append(r)
        changed = True
    if changed:
        # A new row cannot make a pre-existing installation younger.
        old_limit = (dt.date.fromisoformat(s["date"]) + dt.timedelta(days=90)).isoformat()
        for r in previous.values():
            if r["status"] == "confirmed":
                r.setdefault("expires", old_limit)
        s.update(date=today, reported=len(rows), reviewRows=len(rows))
    return changed
