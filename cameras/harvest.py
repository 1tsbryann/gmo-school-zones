"""Offline replay or source-isolated collection. No signing credentials in this job."""

import argparse
import collections
import datetime as dt
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import documents
import geography
import leadcheck
from discover import discover
from join import crosswalks
from redline import ROOT, day, digest, encode, inspect, require, validate


def cut(data, keys):
    return dict(
        sources=[s for s in data["sources"] if s["id"] in keys],
        records=[r for r in data["records"] if r["source"] in keys],
    )


def guard(previous, candidate, today):
    ids = set(validate(candidate, today))
    require(ids == {s["id"] for s in previous["sources"]}, "source replacement")
    for key in ids:
        a, b = (cut(x, {key}) for x in (previous, candidate))
        aa, bb = a["sources"][0], b["sources"][0]
        require(
            aa["state"] == bb["state"]
            and aa["jurisdiction"] == bb["jurisdiction"]
            and aa["url"] == bb["url"]
            and aa["license"] == bb["license"]
            and aa.get("reviewThrough") == bb.get("reviewThrough")
            and bb["date"] >= aa["date"]
            and bb.get("latestObservation", "") >= aa.get("latestObservation", "")
            and bb.get("rosterMonth", "") >= aa.get("rosterMonth", ""),
            "source drift",
        )

        def active(x):
            return {r["id"]: r for r in x["records"] if r["status"] == "confirmed"}

        old, new = active(a), active(b)
        require(len(new) <= max(20, len(old) * 1.60), "unexpected additions")
        relevant = {i for i, r in old.items() if not r.get("expires") or day(r["expires"]) >= today}
        missing = relevant - new.keys()
        explicit = {
            r["id"]
            for r in b["records"]
            if r["status"] in ("removed", "retired", "withdrawn", "inactive")
        }
        require(
            len(missing - explicit) <= max(1, len(old) * 0.2)
            and (new or not relevant or missing <= explicit),
            "unexpected disappearance",
        )
        for i in old.keys() & new.keys():
            p, q = old[i], new[i]
            require(
                abs(p["lat"] - q["lat"]) + abs(p["lon"] - q["lon"]) < 0.003, "moved source identity"
            )


def run(group, today, selected=None, refresh=False, prior=None):
    with tempfile.TemporaryDirectory() as f:
        target = Path(f) / "feed.json"
        cmd = [sys.executable, str(ROOT / group / "feed.py"), "--out", str(target)]
        if selected:
            cmd += ["--only", selected]
        if refresh:
            cmd += ["--refresh"]
            if prior and (group == "florida" or (group, selected) == ("national", "nat-nyc")):
                snapshot = Path(f) / "prior.json"
                snapshot.write_bytes(encode(prior))
                cmd += ["--prior", str(snapshot)]
        proc = subprocess.run(cmd, timeout=240, capture_output=True)
        if proc.returncode:
            # Give the maintainer a useful failure class without publishing raw responses or query strings.
            detail = proc.stderr.decode(errors="ignore").splitlines()
            message = detail[-1][:180] if detail else ""
            category = next(
                (
                    name
                    for key, name in (
                        ("HTTP Error", "HTTP"),
                        ("timed out", "timeout"),
                        ("SSL", "TLS"),
                        ("URL", "network"),
                        ("schema", "schema"),
                        ("changed", "changed inventory"),
                        ("receipt", "receipt mismatch"),
                        ("review", "review needed"),
                        ("census", "road geometry"),
                    )
                    if key.lower() in message.lower()
                ),
                "adapter rejected input",
            )
            print(group, selected, category)
            raise ValueError("source check failed")
        data = json.loads(target.read_bytes())
        validate(data, today)
        return data


def split(group, base):
    from florida.feed import group_for

    tokens = {}
    for src in base["sources"]:
        key = src["id"]
        selected = group_for(key) if group == "florida" else key
        tokens.setdefault(selected, set()).add(key)
    return [(group, token, cut(base, ids)) for token, ids in tokens.items()]


def unexpected(old, new, today):
    active = {
        (r["source"], r["id"])
        for r in old["records"]
        if r["status"] == "confirmed" and (not r.get("expires") or day(r["expires"]) >= today)
    }
    resolved = {
        (r["source"], r["id"])
        for r in new["records"]
        if r["status"]
        in (
            "confirmed",
            "inactive",
            "retired",
            "removed",
            "withdrawn",
            "conflicting",
            "held",
            "excluded",
        )
    }
    return sorted(active - resolved)


def observation_watch(sources, today):
    # A fresh website check is not fresh camera evidence. When the newest
    # observation enters the last fortnight of its 90-day life, check for
    # a new release on each daily run, even after the last record expires.
    return any(
        s.get("latestObservation") and day(s["latestObservation"]) + 90 <= today + 14
        for s in sources
    )


def gather(previous, today, online, force=False):
    result = dict(sources=[], records=[], checks={})
    groups = []
    for group in ("florida", "municipal", "dated", "layers", "national", "junctions"):
        groups.extend(split(group, run(group, today)))
    # Keep enough time to finish discovery and stage a release even if multiple upstreams stall.
    deadline = time.monotonic() + 1200
    for group, selected, base in groups:
        keys = {s["id"] for s in base["sources"]}
        old = cut(previous, keys)
        require(selected not in result["checks"], "duplicate refresh owner")
        status = previous.get("checks", {}).get(selected, {})
        interval = max(1, min(min(int(s.get("interval", 7)) for s in base["sources"]), 90))
        baseline = digest(encode(base))
        previous_ok = {s["id"] for s in old["sources"]} == keys and status.get("baseline") == baseline
        current = old if previous_ok else base
        if not previous_ok:
            status = {}
            # On a registry edit do not roll previously fresher online coverage back to a seed.
            if old["sources"]:
                freshness = {s["id"]: s["date"] for s in old["sources"]}
                keep = {s["id"] for s in base["sources"] if freshness.get(s["id"], "") > s["date"]}
                if keep:
                    current = {
                        k: cut(base, keys - keep)[k] + cut(old, keep)[k] for k in ("sources", "records")
                    }
        manual = selected == "fl-manual" or (
            group == "layers" and all(s.get("manual") for s in base["sources"])
        )
        if online and not status.get("error") and observation_watch(current["sources"], today):
            status = {**status, "retry": min(status.get("retry", 0), status.get("checked", 0) + 1)}
        if online and status.get("error"):
            hold = documents.retry_floor(
                previous.get("discovery", {}).get("documents", {}), current["sources"], today
            )
            if hold:
                status = {**status, "retry": max(hold, status.get("retry", 0))}
        else:
            hold = 0
        if manual:
            status = {"manual": True}
        elif online and not hold and (force or today >= status.get("retry", 0)):
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError("deferred to next run")
                data = run(group, today, selected, True, current)
                guard(current, data, today)
                missing = unexpected(current, data, today)
                if missing and (
                    status.get("absence") != digest(encode(missing))
                    or today <= status.get("checked", today)
                ):
                    # Do not let a truncated response silently withdraw the last valid record.
                    status = dict(
                        status,
                        checked=today,
                        retry=today + 2,
                        error="ConfirmAbsence",
                        absence=digest(encode(missing)),
                    )
                else:
                    current = data
                    if observation_watch(current["sources"], today):
                        interval = 1
                    status = dict(success=today, checked=today, retry=today + interval)
            except Exception as exc:
                attempts = min(status.get("failures", 0) + 1, 4)
                status = dict(
                    status,
                    checked=today,
                    error=type(exc).__name__,
                    failures=attempts,
                    retry=today + min(7, 2 ** (attempts - 1)),
                )
                print(f"::warning::Kept prior {selected} after {type(exc).__name__}")
        status["baseline"] = baseline
        status["sources"] = sorted(keys)
        status["group"] = group
        result["checks"][selected] = status
        for k in ("sources", "records"):
            result[k].extend(current[k])
    last = previous.get("discovery", {})
    result["discovery"] = discover(today, last, result["sources"]) if online else last
    if online:
        result["discovery"]["screening"] = leadcheck.collect(
            result["discovery"],
            result["sources"],
            last.get("screening", {}),
            today,
            records=result["records"],
        )
        result["discovery"]["documents"] = documents.collect(
            result["discovery"], last.get("documents", {}), result["sources"], today, data=result
        )
    result["discovery"] = dict(
        result["discovery"], crosswalks=crosswalks(last.get("crosswalks", {}), today, online)
    )
    validate(result, today)
    result["discovery"]["geography"] = geography.collect(result, last.get("geography", {}), online)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--prior", type=Path)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    now = day(dt.datetime.now(dt.timezone.utc).date().isoformat())
    old = inspect(args.prior)[2] if args.prior else dict(sources=[], records=[])
    data = gather(old, now, not args.offline, args.force)
    args.out.write_bytes(encode(data))
    print(len(data["sources"]), collections.Counter(r["status"] for r in data["records"]))
