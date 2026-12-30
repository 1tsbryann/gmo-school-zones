"""Statistics with explicit units. No inferred zone counts from campuses or mileages."""

import re
from collections import Counter, defaultdict

import accounting
import frontage
from common import FIPS, ROOT, STATES, check, load, metres


class Counts:
    def __init__(self):
        self.counts = Counter()
        self.names = set()
        self.seen = set()
        self.approaches = set()
        self.verified = set()
        self.observations = set()

    def add(self, road, length):
        typ = road["class"]
        counts = self.counts
        counts["traces"] += 1
        counts[typ] += 1
        if typ == "community":
            self.observations.add(("osm", road["id"]))
            if isinstance(road.get("evidence"), dict) and "support" in road["evidence"]:
                counts["screenedCautions"] += 1
                self.observations.update(
                    ("osm", str(p["way"])) for p in road["evidence"].get("parts", [])
                )
        else:
            for feed, ident, _ in road["evidence"] + road.get("speed_evidence", []):
                self.observations.add((feed, ident))
        line = tuple(map(tuple, road["line"]))
        canon = min(line, line[::-1])
        if canon not in self.seen:
            counts["metres"] += length
            self.seen.add(canon)
        if typ == "designated" and road["road"]:
            self.names.add((road["state"], road.get("fips"), re.sub(r"\s+", " ", road["road"].upper())))
        travel = road.get("direction")
        if travel in ("both", "forward"):
            self.approaches.add(line)
            if road.get("mph"):
                self.verified.add(line)
        if travel in ("both", "reverse"):
            self.approaches.add(line[::-1])
            if road.get("mph"):
                self.verified.add(line[::-1])
        if road.get("mph"):
            counts["speed"] += 1
            counts["conditional"] += road.get("activation") != "permanent"
            counts["flashing"] += road.get("activation") == "flashing"
        else:
            counts["generic"] += 1
        if road.get("rule"):
            counts["permanent" if road["activation"] == "permanent" else "scheduled"] += 1
        if road.get("times"):
            counts["listed"] += 1

    def finalize(self):
        c = dict(self.counts)
        c.update(
            names=len(self.names),
            observations=len(self.observations),
            approaches=len(self.approaches),
            verifiedApproaches=len(self.verified),
            metres=round(c.get("metres", 0)),
        )
        return c


def totals(state, local=False):
    sets = defaultdict(Counts)
    groups = state["schools"]["groups"]
    for code, (name, count, mismatch) in groups.items():
        for scope in ("US", STATES[code[:2]], code) if local else ("US",):
            sets[scope].counts["schools"] += count
            sets[scope].counts["schoolExceptions"] += mismatch
    for snap in state["regions"].values():
        for road in snap["roads"]:
            fips = road.get("fips")
            length = metres(road["line"])
            for scope in ("US", road["state"], fips) if local else ("US",):
                if scope:
                    sets[scope].add(road, length)
    for code, meta in state.get("frontage", {}).items():
        if not meta["vintage"] <= state["revision_day"] <= meta["until"]:
            continue
        for scope in ("US", code) if local else ("US",):
            sets[scope].counts["frontage"] += meta["count"]
        if local:
            for county, value in meta["counties"].items():
                sets[county].counts["frontage"] += value
    return {label: counts.finalize() for label, counts in sets.items()}


def reach(coverage, names):
    # A county with even one record is represented. This is deliberately not
    # extrapolated to a fraction of actual school zones or drivers covered.
    result = {}
    for region in ["US", *FIPS]:
        counties = [c for c in names if region == "US" or c.startswith(FIPS[region])]
        result[region] = dict(
            total=len(counties),
            **{
                k: sum(coverage.get(c, {}).get(k, 0) > 0 for c in counties)
                for k in ("traces", "designated", "speed", "scheduled", "frontage")
            },
        )
    return result


def directory(state):
    """Compact agency-only drilldown. No positioning data or inferred legal activations."""
    areas = defaultdict(list)
    for pack in state["regions"].values():
        for road in pack["roads"]:
            if road["class"] == "community" or not road.get("fips"):
                continue
            reason = (
                "conflict"
                if road.get("conflict")
                else "inferred"
                if road["class"] == "inferred"
                else "generic"
                if not road.get("mph")
                else "flashing"
                if road["activation"] == "flashing"
                else "permanent"
                if road["activation"] == "permanent"
                else "scheduled"
                if road.get("rule")
                else "conditional"
            )
            areas[road["fips"]].append(
                [
                    road.get("road", ""),
                    road["src"],
                    road["id"],
                    reason,
                    road.get("mph", 0),
                    road.get("direction", "unknown"),
                    min(road["until"], road.get("speed_to", road["until"])),
                ]
            )
    for rows in areas.values():
        rows.sort(key=lambda item: (not item[4], item[0].upper(), item[1], item[2]))
    sources = {
        code: [meta["name"], meta["url"]]
        for code, meta in state["sources"].items()
        if meta["adapter"] in ("lines", "approved")
    }
    return dict(revision=state["revision"], sources=sources, areas=areas)


def dashboard(state, publication, checked, run_id):
    inputs = load(ROOT / "config/feeds.json")
    per_origin = Counter(r["src"] for p in state["regions"].values() for r in p["roads"])
    per_feed = Counter()
    for name, meta in state["sources"].items():
        if meta.get("feed"):
            per_feed[meta["feed"]] += per_origin[name]
    freshness = []
    for name, spec in sorted(inputs.items()):
        info = state["feeds"].get(name, {})
        freshness.append(
            {
                "label": spec["label"],
                "url": spec["endpoint"],
                "checked": info.get("checked"),
                "success": info.get("success"),
                "interval": spec["every"],
                "seen": info.get("count"),
                "rows": per_feed[name],
                "intake": accounting.summary(state["intake"][name])
                if name in state.get("intake", {})
                else None,
                "detail": {
                    why: len(keys) for why, keys in state.get("intake", {}).get(name, {}).items()
                },
                "disappeared": len(info.get("disappeared", [])),
                "added": info.get("added"),
                "holds": len(info.get("bad", [])),
                "error": info.get("error"),
                "drift": info.get("extra_schema"),
            }
        )
    for name, info in state["states"].items():
        freshness.append(
            {
                "label": "OpenStreetMap · " + name,
                "url": "https://download.geofabrik.de/north-america/us.html",
                "checked": info["checked"],
                "success": info.get("success"),
                "interval": 7 if name == "FL" else 59,
                "seen": info.get("count"),
                "rows": None,
                "error": info.get("error") or state.get("frontage_issues", {}).get(name),
            }
        )
    for name, label, url, interval in [
        (
            "schools",
            "NCES public locations 2024–25",
            "https://nces.ed.gov/programs/edge/geographic/schoolLocations",
            30,
        ),
        ("discovery", "ArcGIS catalog discovery", "https://www.arcgis.com/", 7),
    ]:
        info = state[name]
        freshness.append(
            {
                "label": label,
                "url": url,
                "interval": interval,
                "checked": info.get("checked"),
                "success": info.get("success"),
                "seen": len(info.get("items", info.get("groups", {}))),
                "rows": None,
                "error": info.get("error"),
            }
        )
    for name, info in state.get("programs", {}).items():
        freshness.append(
            dict(
                label="Program mentions · " + name,
                url=info["url"],
                checked=info["checked"],
                success=info.get("success"),
                interval=7,
                seen=len(info.get("sites", [])),
                retryDay=info.get("retry_day"),
                backup=info.get("backup"),
                rows=None,
                error=info.get("error"),
            )
        )
    coverage = totals(state, True)
    check(coverage["US"] == state["summary"], "summary mismatch")
    names = load(ROOT / "config/counties.json.gz")
    return dict(
        revision=state["revision"],
        previous=state["prior"],
        commit=state["commit"],
        published=publication,
        checked=checked,
        run=str(run_id),
        prior=state.get("previous_summary"),
        valid=state["until"],
        coverage=coverage,
        states=sorted(FIPS),
        codes=FIPS,
        names=names,
        reach=reach(coverage, names),
        frontage={
            code: {
                **frontage.descriptor(item),
                "retired": len(item["retired"]),
                "sites": item["sites"],
                "ways": item["ways"],
                "metres": item["metres"],
                "issue": state.get("frontage_issues", {}).get(code),
            }
            for code, item in state.get("frontage", {}).items()
        },
        discovery={k: state["discovery"].get(k, []) for k in ("new", "changed")},
        sources=freshness,
        errors=sum(bool(r.get("error")) for r in freshness),
        held=len(state["held"]),
        collisions=len(state["conflicts"]),
        duplicates=len(state["duplicates"]),
        audit=state["audit"],
        assets={
            k: dict(
                sequence=v["sequence"],
                count=len(v["roads"]),
                retired=len(v["retired"]),
                issued=v["issued"],
                until=v["until"],
            )
            for k, v in state["regions"].items()
        },
    )
