"""Field-specific decisions, stale evidence, reconciliation and incremental snapshots."""

import math
import re
from collections import Counter, defaultdict

import statutes
from collect import fingerprint
from common import ROOT, STATES, canonical, check, clean, load, metres, sha, uid
from community import simple_line


def inputs(sources):
    approvals, markers = defaultdict(list), defaultdict(set)
    for src, spec in sorted(sources.items()):
        if spec["adapter"] != "approved":
            continue
        items = load(ROOT / "config/reviews" / (src + ".json.gz"))
        seen = set()
        for r in items:
            check(r["src"] == src and r["id"] not in seen and r["evidence"], "approval identity")
            seen.add(r["id"])
            for feed, ident, stamp in r["evidence"] + r.get("speed_evidence", []):
                check(re.fullmatch("[0-9a-f]{64}", stamp), "evidence pin")
                markers[feed].add((ident, stamp))
            approvals[src].append(r)
    return approvals, markers


def verdicts(records, markers):
    bad = {}
    for ident, stamp in sorted(markers):
        if ident not in records:
            bad[stamp] = "removed"
        elif fingerprint(records[ident]) != stamp and not (
            records[ident].get("law") and statutes.geography(records[ident]) == stamp
        ):
            bad[stamp] = "changed"
    return bad


def generic(r, conflict=False):
    out = {
        k: v
        for k, v in r.items()
        if k not in ("rule", "mph", "verified", "times", "speed_evidence", "speed_to", "refresh_static")
    }
    out["activation"] = "unknown" if conflict else "conditional"
    if out.pop("designation_on_speed", False):
        out["class"] = "inferred"
    if out.pop("direction_on_speed", False):
        out["direction"] = "unknown"
    if conflict:
        out["conflict"] = True
    return out


def recheck(base, feeds, held, today, bootstrap):
    """Renew geographic presence independently. Expired schedules never roll forward."""
    road = dict(base)
    name = uid(base)
    pins = base["evidence"]
    seal = sha(canonical(base))

    def decision(entries):
        days = []
        for feed, _, digest in entries:
            info = feeds[feed]
            if digest in info.get("bad", {}):
                return info["bad"][digest], 0
            days.append(info.get("success", bootstrap))
        return "", min(days)

    reason, last = decision(pins)
    hold = held.get(name)
    if hold and hold["basis"] != seal:
        del held[name]  # explicitly reviewed replacement
        hold = None
    if reason:
        held[name] = {"basis": seal, "kind": "road", "reason": reason}
    if held.get(name, {}).get("kind") == "road":
        return None, held[name]["reason"]
    status = "accepted"
    if "mph" in road:
        issue, speed_day = decision(base["speed_evidence"])
        if issue:
            held[name] = {"basis": seal, "kind": "speed", "reason": issue}
        speed_until = max(base["reviewed"], speed_day) + base["until"] - base["reviewed"]
        if name in held or today > min(speed_until, base.get("speed_to", speed_until)):
            status = "speed conflict" if name in held else "speed expired"
            road = generic(road, name in held)
        else:
            last = min(last, speed_day)
            if road.get("refresh_static"):
                # A permanent policy has no school calendar. Renew it only
                # through the oldest successful check of all its dependencies.
                rule = base["rule"]
                check(
                    rule["activation"] == road["activation"] == "permanent"
                    and rule["src"] == base["src"] == "arlington"
                    and rule["evidence"] == statutes.ARLINGTON_URL
                    and {ref[0] for ref in base["speed_evidence"]}
                    >= {"arlington-policy", "arlington-local", "arlington"},
                    "unverified permanent rule",
                )
                verified = max(base["reviewed"], last)
                road["rule"] = {
                    **rule,
                    "from": verified,
                    "to": verified + base["until"] - base["reviewed"],
                }
            if "rule" in road and road["rule"]["to"] < today:
                road.pop("rule")
                road.pop("times", None)
                road["activation"] = "conditional"
                status = "calendar expired"
    road["reviewed"] = max(base["reviewed"], last)
    road["until"] = road["reviewed"] + (base["until"] - base["reviewed"])
    if "speed_to" in road:
        # Once this date passes, the next release may still carry the geographic caution.
        road["until"] = min(road["until"], road["speed_to"])
    if today > road["until"]:
        return None, "expired"
    return road, status


def directly_supported(src, info, records, today, areas):
    """Only explicitly licensed school-line inventories support unsupervised new traces."""
    output, skipped = [], Counter()
    check(src == "ak-dot", "missing adapter")
    for ident, obs in sorted(records.items()):
        fields = obs["fields"]
        state, label, box = "AK", fields["ROUTENAME"], (51, 72, -180, -129)
        paths = obs["paths"]
        if len(paths) != 1:
            skipped["missing or multipart"] += 1
            continue
        try:
            label = clean(" ".join((label or "").split()), 320)
            line = []
            for pt in paths[0]:
                if not line or line[-1] != pt:
                    line.append(pt)
            low, high, west, east = box
            check(
                all(low <= y * 1e-7 <= high and west <= x * 1e-7 <= east for y, x in line),
                "out of range",
            )
            check(12 <= metres(line) <= 3500 and simple_line(line), "unsuitable trace")
            code = areas.locate(line)
            check(code and STATES[code[:2]] == state, "unresolved county")
        except ValueError:
            skipped["geometry or road"] += 1
            continue
        output.append(
            {
                "id": ident + "-0",
                "src": src,
                "road": label,
                "line": line,
                "county": areas.names[code],
                "fips": code,
                "state": state,
                "activation": "unknown",
                "direction": "unknown",
                "class": "designated",
                "reviewed": today,
                "until": today + info["ttl"],
                "evidence": [[info["feed"], ident, fingerprint(obs)]],
            }
        )
    check(0.75 * len(records) <= len(output) <= len(records), "suspicious acceptance count")
    return output, dict(skipped)


def key_line(row):
    coords = tuple(map(tuple, row["line"]))
    back = coords[::-1]
    direction = row.get("direction", "unknown")
    if back < coords:
        direction = {"forward": "reverse", "reverse": "forward"}.get(direction, direction)
    return min(coords, back), direction


def probes(row):
    """Samples of the corroborated interior only, with bearings in both applicable directions."""
    total = metres(row["line"])
    c = math.cos(math.radians(row["line"][0][0] * 1e-7))
    reversed_only = row.get("direction") == "reverse"
    for start, end in row["verified"]:
        lo, hi = start * total / 1e6, end * total / 1e6
        n = max(1, math.ceil((hi - lo) / 4))
        hop = (hi - lo) / n
        target, dist = lo + 0.5 * hop, 0
        for a, b in zip(row["line"], row["line"][1:]):
            dy, dx = b[0] - a[0], b[1] - a[1]
            length = 0.011119508 * math.hypot(dy, dx * c)
            while target < hi and target < dist + length:
                t = (target - dist) / length
                unit = (-1 if reversed_only else 1) * 0.011119508 / length
                yield a[0] + dy * t, a[1] + dx * t, dy * unit, dx * c * unit, c
                if row["direction"] == "both":
                    yield a[0] + dy * t, a[1] + dx * t, -dy * unit, -dx * c * unit, c
                target += hop
            dist += length
            if target >= hi:
                break


def conflict_ids(rows):
    """Conflicting close, parallel, same-travel speeds or calendar claims lose numeric status."""
    buckets, bad = defaultdict(list), set()
    for r in rows:
        if not r.get("mph"):
            continue
        ident = uid(r)
        rule = r.get("rule", {})
        terms = (
            r["mph"],
            r["activation"],
            sha(canonical({k: v for k, v in rule.items() if k not in ("id", "src", "evidence")})),
        )
        for y, x, vy, vx, c in probes(r):
            a, b = int(y // 1200), int(x // 3000)
            for i in (a - 1, a, a + 1):
                for j in (b - 1, b, b + 1):
                    for yy, xx, uy, ux, prior, other in buckets.get((i, j), ()):
                        if prior == terms or other == ident or vy * uy + vx * ux < 0.93:
                            continue
                        if 0.011119508 * math.hypot(yy - y, (xx - x) * c) < 8:
                            bad.update((ident, other))
            buckets[a, b].append((y, x, vy, vx, terms, ident))
    return bad


def reconcile(rows):
    """Deduplicate within one license family. Do not conflate opposing directed approaches."""
    by_id, dropped = set(), {}
    ranked = sorted(
        rows,
        key=lambda r: (-bool(r.get("mph")), -bool(r.get("rule")), r["class"] != "designated", uid(r)),
    )
    conflicts = conflict_ids(ranked)
    seen, output = {}, []
    for row in ranked:
        ident = uid(row)
        check(ident not in by_id, "duplicate source identifier")
        by_id.add(ident)
        k = key_line(row)
        if k in seen:
            dropped[ident] = seen[k]
            continue
        seen[k] = ident
        output.append(generic(row, True) if ident in conflicts else row)
    return sorted(output, key=uid), dropped, sorted(conflicts)


def make_edition(name, origins, roads, previous, rev, today, withdrawals=()):
    """All historic tombstones survive skipped editions and offline clients."""
    prior_rows = {uid(r): r for r in previous.get("roads", [])}
    current = {uid(r): r for r in roads}
    check(len(current) == len(roads), "duplicate road")
    retired = set(previous.get("retired", ())) | (prior_rows.keys() - current.keys()) | set(withdrawals)
    for k, row in current.items():
        retired.discard(k)
        if k in prior_rows:
            old = prior_rows[k]
            check(
                row["reviewed"] >= old["reviewed"]
                and (row["until"] <= old["until"] or row["reviewed"] > old["reviewed"]),
                "record rollback",
            )
    for key, meta in previous.get("origins", {}).items():
        check(
            key in origins
            and origins[key]["vintage"] >= meta["vintage"]
            and origins[key]["retrieved"] >= meta["retrieved"],
            "source rollback",
        )
    core = {
        "format": 6 if roads else 5,
        "region": name,
        "origins": origins,
        "roads": sorted(roads, key=uid),
        "retired": sorted(retired),
    }
    if (
        previous
        and previous["until"] > today + 21
        and all(previous.get(key) == value for key, value in core.items())
    ):
        return previous
    check(
        not previous or (previous["issued"] <= today and previous["sequence"] < rev), "edition rollback"
    )
    return dict(core, sequence=rev, issued=today, until=today + 182)
