"""Build a validated unsigned candidate from the last authenticated release."""

import argparse
import http.client
import os
from collections import Counter, defaultdict
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import accounting
import collect
import community
import county
import frontage
import normalize
import programs
import schools
import wire
from common import FIPS, REGIONS, ROOT, canonical, check, day, load, save, sha, uid


@lru_cache(1)
def areas():
    return county.census()


def due(status, interval, today):
    if not collect.allowed(status, today):
        return False
    if status.get("error"):
        return status.get("checked", 0) < today
    return status.get("success", 0) + interval <= today


def next_version(today, previous):
    last = previous.get("revision", 0)
    check(today >= previous.get("revision_day", 0), "clock regression")
    candidate = max(last + 1, today * 1000 + 1)
    check(candidate < (today + 1) * 1000, "daily edition limit")
    return candidate


def failed(prior, exc, today):
    # Never paste service responses, URL parameters or error tracebacks into public status.
    return collect.failure(prior, exc, today)


def agency_inputs(registry, previous, daily, today, force, online, fetch):
    approvals, markers = normalize.inputs(registry)
    feeds = load(ROOT / "config/feeds.json")
    check(set(markers) <= set(feeds), "unknown reference")
    check(all(s["region"] in REGIONS for s in registry.values()), "unknown region")
    old_feeds = previous.get("feeds", {})
    daily["feeds"] = {}
    by_source = defaultdict(list)
    for snap in previous.get("regions", {}).values():
        for road in snap["roads"]:
            by_source[road["src"]].append(road)

    rows = []
    for name, spec in sorted(feeds.items()):
        pins = markers[name]
        projection = sha(canonical([2, spec, sorted(pins)]))
        before = old_feeds.get(name, {})
        dynamic = [
            src
            for src, item in registry.items()
            if item.get("feed") == name and item["adapter"] == "lines"
        ]
        status = before
        generated = {}
        required = projection != before.get("projection")
        if (
            online
            and collect.allowed(before, today)
            and (force or required or due(before, spec["every"], today))
        ):
            print("Checking", name, flush=True)
            try:
                obs, info = collect.inspect_feed(spec, before, today, fetch)
                info["projection"] = projection
                if "sign_field" in spec:
                    info["sign_checks"] = programs.sign_checks(spec, obs)
                lineage = before if not required else {}
                info.update(accounting.snapshot(name, obs, lineage))
                info["bad"] = normalize.verdicts(obs, pins)
                info["referenced"] = len({i for i, _ in pins})
                info["unreviewed"] = len(obs.keys() - {i for i, _ in pins}) if pins else len(obs)
                for src in dynamic:
                    result, omitted = normalize.directly_supported(
                        src, registry[src], obs, today, areas()
                    )
                    generated[src] = result
                    info.update(skipped=omitted, unreviewed=0, generated=len(result))
                status = info
            except (
                http.client.HTTPException,
                ValueError,
                KeyError,
                TypeError,
                OSError,
                IndexError,
                OverflowError,
                UnicodeError,
                EOFError,
            ) as exc:
                status = failed(before, exc, today)
                print(name, status["error"], "retaining previously accepted evidence", flush=True)
                generated.clear()
        elif not before:
            status = {"checked": today, "error": "offline test", "projection": projection}

        if required and (online or before.get("projection")) and status.get("error") and pins:
            # Never validate a changed dependency list using an earlier successful check.
            status = {**status, "changed_projection": True}
        daily["feeds"][name] = status
        for src in dynamic:
            if src in generated:
                chosen = generated[src]
            elif src in previous.get("sources", {}):
                chosen = by_source[src]
            else:
                chosen = load(ROOT / "config/reviews" / (src + ".json.gz"))
            previous_tombstones = (
                previous.get("regions", {}).get(registry[src]["region"], {}).get("retired", [])
            )
            locked = set(previous_tombstones) | set(load(ROOT / "config/withdrawals.json"))
            for r in chosen:
                if uid(r) in locked and uid(r) not in daily["restore"]:
                    continue
                if r["until"] >= today:
                    rows.append(r)

    audit = Counter()
    for src in sorted(approvals):
        meta = registry[src]
        prior = {uid(r): r for r in by_source[src]}
        for base in approvals[src]:
            deps = base["evidence"] + base.get("speed_evidence", [])
            if any(daily["feeds"][feed].get("changed_projection") for feed, _, _ in deps):
                row = prior.get(uid(base))
                if row and row["until"] >= today:
                    rows.append(row)
                audit["pending recheck"] += 1
                continue
            row, outcome = normalize.recheck(
                base, daily["feeds"], daily["held"], today, meta["baseline"]
            )
            audit[outcome] += 1
            if row:
                old = prior.get(uid(row))
                if old and old["until"] < row["until"] and old["reviewed"] == row["reviewed"]:
                    row["until"] = old["until"]
                if row["until"] >= today:
                    rows.append(row)
    daily["audit"] = dict(audit)
    return rows, approvals


def next_state(states, today, bootstrap=False):
    # At most one extract per UTC day. Reserve one in seven turns for Florida.
    # A failed attempt counts as a turn so an outage cannot starve other states.
    if collect.allowed(states.get("FL", {}), today) and (
        bootstrap or today >= states.get("FL", {}).get("checked", 0) + 7
    ):
        return "FL"
    # Up to one early transport recovery per week. Allow each affected
    # state a single extra turn before returning it to normal rotation.
    last = max((s.get("recovery", 0) for s in states.values()), default=0)
    if today - last >= 7:
        eligible = [
            code for code, s in states.items()
            if s.get("error") in collect.TRANSPORT_ERRORS
            and s.get("checked", 0) > s.get("recovery", 0)
            and today - s["checked"] >= 2 and collect.allowed(s, today)
        ]
        if eligible:
            return min(eligible, key=lambda code: (code != "FL", states[code]["checked"], code))
    priority = ["TX", "CT", "GA", "CA", "OR", "WA"]
    order = priority + sorted(FIPS.keys() - set(priority) - {"FL"})
    return min(
        [k for k in order if collect.allowed(states.get(k, {}), today)],
        default=None,
        key=lambda code: states.get(code, {}).get("checked", 0),
    )


def community_input(registry, previous, daily, today, online):
    latest = previous.get("regions", {}).get("community-us")
    rows = list(latest["roads"] if latest else load(ROOT / "config/reviews/osm.json.gz"))
    rows = [r for r in rows if "program" not in r["evidence"]]
    states = deepcopy(previous.get("states", {}))
    if "screened" not in previous:
        migration = load(ROOT / "config/timed.json.gz")
        excluded = set(latest["retired"] if latest else []) | {uid(r) for r in rows}
        rows.extend(
            r
            for r in migration["added"]
            if uid(r) not in excluded
            and r["reviewed"] <= today <= r["until"]
            and r["evidence"]["vintage"] >= states.get(r["state"], {}).get("vintage", 0)
        )
        daily["screened"] = migration["gaps"]
    else:
        daily["screened"] = previous["screened"]
    sites = frontage.prepare(previous, daily["revision"])
    warnings = deepcopy(previous.get("frontage_issues", {}))
    key = next_state(states, today, "frontage" not in previous)
    if online and key and today > previous.get("last_rotation", 0):
        last_attempt = states.get(key, {})
        recovering = last_attempt.get("error") in collect.TRANSPORT_ERRORS
        print("Checking community extract", key, flush=True)
        try:
            sample = {}

            def compare(path, vintage):
                sample["blocks"] = programs.monitor_blocks(key, path)
                sample["aliases"] = programs.mapped_aliases(key, path)
                if os.environ.get("GMO_PROPOSE_ACCESS") == "1":
                    # Review candidates stay outside both signed and public site artifacts.
                    try:
                        import access

                        candidates = list(access.propose(path, key, frontage.seed(key)[1]["rows"]))
                        save(
                            "build/access-review/" + key + ".json.gz",
                            dict(
                                state=key,
                                vintage=vintage,
                                rows=candidates,
                                context=access.context(path, candidates),
                            ),
                        )
                        print(key, len(candidates), "address matches for review")
                    except Exception as err:
                        print("::warning::Access screening unavailable", type(err).__name__)
                try:
                    if (
                        key in previous.get("frontage", {})
                        and sites[key]["sequence"] == daily["revision"]
                    ):
                        sample["data"] = sites[key]  # approved migration has a separate vintage
                    else:
                        sample["data"] = frontage.refresh(
                            key, path, sites[key], daily["revision"], vintage
                        )
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    KeyError,
                    RuntimeError,
                    IndexError,
                    EOFError,
                    OverflowError,
                ) as exc:
                    sample["error"] = collect.problem(exc)

            held = []
            lines, info = community.download(key, areas(), today, compare, held)
            check(
                info["vintage"] >= states.get(key, {}).get("vintage", frontage.BASELINE),
                "extract date rollback",
            )
            rows = community.rotate(rows, key, lines)
            daily["screened"] = sorted(
                [x for x in daily["screened"] if not x[0].startswith(FIPS[key])] + held
            )
            info["block_watch"] = sample.get("blocks", {})
            info["road_aliases"] = sample.get("aliases", [])
            states[key] = info
            if "data" in sample:
                sites[key] = sample["data"]
                warnings.pop(key, None)
            else:
                warnings[key] = sample.get("error", "no frontage report")
                print(key, "frontage check held", flush=True)
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            KeyError,
            RuntimeError,
            ImportError,
            IndexError,
            EOFError,
            OverflowError,
        ) as exc:
            states[key] = failed(states.get(key, {}), exc, today)
            print(key, states[key]["error"], "retaining prior extract", flush=True)
        if recovering:
            states[key]["recovery"] = today
        daily["last_rotation"] = today
    else:
        daily["last_rotation"] = previous.get("last_rotation", 0)
    daily["states"] = states
    daily["frontage"] = sites
    daily["frontage_issues"] = warnings
    return [r for r in rows if r["until"] >= today]


def reference(previous, daily, today, online, fetch):
    old = previous.get("discovery", {})
    daily["discovery"] = old
    if (
        online
        and collect.allowed(old, today)
        and (old.get("version") != collect.DISCOVERY_VERSION or due(old, 7, today))
    ):
        try:
            hits = collect.discover(fetch)
            previous_hits = old.get("items", {})
            daily["discovery"] = {
                "checked": today,
                "success": today,
                "items": hits,
                "version": collect.DISCOVERY_VERSION,
                "new": sorted(hits.keys() - previous_hits.keys()),
                "changed": sorted(
                    k for k in hits.keys() & previous_hits.keys() if hits[k] > previous_hits[k]
                ),
            }
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, IndexError) as exc:
            daily["discovery"] = failed(old, exc, today)
    school = previous.get("schools", {})
    if not school:
        school = {
            "success": day("2026-12-17"),
            "edition": "2024–25",
            "groups": load(ROOT / "config/schools-2425.json.gz"),
        }
    daily["schools"] = school
    if online and due(school, 30, today):
        try:
            groups = schools.census_schools(fetch)
            daily["schools"] = dict(success=today, checked=today, edition="2024–25", groups=groups)
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
        ) as exc:
            daily["schools"] = failed(school, exc, today)


def origins_for(name, registry, state, roads, prior):
    origins = {}
    for src, metadata in registry.items():
        if metadata["region"] != name:
            continue
        item = {k: metadata[k] for k in ("name", "url", "license", "credit", "vintage")}
        retrieved = metadata["baseline"]
        if metadata["adapter"] == "community":
            retrieved = max(
                [retrieved] + [s["success"] for s in state["states"].values() if s.get("success")]
            )
            # Per-state extract dates are recorded in the report and in each community observation.
            item["vintage"] = max([day("2026-12-14")] + [r["evidence"]["vintage"] for r in roads])
            item["vintage"] = max(
                item["vintage"], prior.get("origins", {}).get(src, {}).get("vintage", 0)
            )
        elif "feed" in metadata:
            retrieved = max(retrieved, state["feeds"][metadata["feed"]].get("success", 0))
        origins[src] = {**item, "retrieved": retrieved}
    return origins


def run(previous, today, online=True, force=False, fetch=collect.request):
    sources = load(ROOT / "config/sources.json")
    revision = next_version(today, previous)
    baseline = {k: v["baseline"] for k, v in sources.items()}
    check(min(baseline.values()) > 16000 and max(baseline.values()) <= today, "future baseline")
    daily = {
        "version": 1,
        "revision": revision,
        "revision_day": today,
        "until": today + 35,
        "regions": {},
        "sources": sources,
        "held": deepcopy(previous.get("held", {})),
        "restore": load(ROOT / "config/restore.json"),
        "prior": previous.get("revision"),
    }
    agency, approvals = agency_inputs(sources, previous, daily, today, force, online, fetch)
    community_rows = community_input(sources, previous, daily, today, online)
    reference(previous, daily, today, online, fetch)
    daily["programs"] = previous.get("programs", {})
    if online and fetch is collect.request:
        daily["programs"] = programs.monitor(daily["programs"], today)
        programs.attach_backups(daily["programs"], daily["feeds"], today)
    rows, duplicates, conflicts = normalize.reconcile(agency)
    community_rows.extend(programs.reconcile(daily, rows + community_rows))
    public, collisions, _ = normalize.reconcile(community_rows)
    daily["duplicates"] = {**duplicates, **collisions}
    daily["conflicts"] = conflicts
    superseded = set(load(ROOT / "config/withdrawals.json")) | set(daily["duplicates"])
    superseded.difference_update(daily["restore"])
    for name in sorted(REGIONS):
        prior = previous.get("regions", {}).get(name, {})
        filtered = [
            r for r in rows + public if sources[r["src"]]["region"] == name and uid(r) not in superseded
        ]
        removed = {k for k in superseded if sources[k.split("/")[0]]["region"] == name}
        origins = origins_for(name, sources, daily, filtered, prior)
        snap = normalize.make_edition(name, origins, filtered, prior, revision, today, removed)
        wire.data_body(snap)
        daily["regions"][name] = snap
    old = {uid(r) for s in previous.get("regions", {}).values() for r in s["roads"]}
    active = {uid(r) for s in daily["regions"].values() for r in s["roads"]}
    daily["lost"] = sorted(old - active)
    accounting.account(daily, agency, approvals)
    return daily


def different(prior, candidate):
    if not prior or prior["until"] <= candidate["revision_day"] + 10:
        return True
    # Do not produce a second immutable release for a retry with identical facts.
    skip = {
        "prior",
        "revision",
        "revision_day",
        "until",
        "lost",
        "summary",
        "previous_summary",
        "commit",
        "published",
    }
    return {k: v for k, v in prior.items() if k not in skip} != {
        k: v for k, v in candidate.items() if k not in skip
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    before = load(args.previous) if args.previous else {}
    candidate = run(before, day(), not args.offline, args.force)
    changed = different(before, candidate)
    if not args.offline:
        check(any(x.get("success") for x in candidate["feeds"].values()), "no verified feed history")
    save(args.out, candidate if changed else before)
    print("Changed", changed, "revision", candidate["revision"] if changed else before["revision"])
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("changed=" + str(changed).lower(), file=output)


if __name__ == "__main__":
    main()
