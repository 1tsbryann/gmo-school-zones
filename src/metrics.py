"""Statistics with explicit units. No inferred zone counts from campuses or mileages."""

import re
from collections import Counter, defaultdict

import accounting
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
            counts["scheduled"] += 1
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
    return {label: counts.finalize() for label, counts in sets.items()}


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
                "interval": 55,
                "seen": info.get("count"),
                "rows": None,
                "error": info.get("error"),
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
    coverage = totals(state, True)
    check(coverage["US"] == state["summary"], "summary mismatch")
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
        names=load(ROOT / "config/counties.json.gz"),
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
