"""Protected clean-runner publication. Stage every file before one fast-forward of redlight-v1."""

import argparse
import csv
import gzip
import io
import json
import os
import tempfile
import time
from collections import Counter
from pathlib import Path

import review
from redline import ROOT, STATES, encode, inspect, publish, require


def summary(data, sites):
    report = {k: data[k] for k in ("revision", "issued", "checks")}
    report["states"] = {code: dict(sites=0, directions=0, rows=0) for code in sorted(STATES)}
    report["sources"] = []
    report["status"] = dict(Counter(row["status"] for row in data["links"]))
    report["withdrawals"] = len(data.get("withdrawals", []))
    report["sites"] = len(sites)
    report["directions"] = sum(len(s["directions"]) for s in sites)
    report["geometry"] = sum(
        bool(r.get("approach")) and link["status"] == "confirmed"
        for r, link in zip(sorted(data["records"], key=lambda r: (r["source"], r["id"])), data["links"])
    )
    for site in sites:
        state = report["states"][site["state"]]
        state["sites"] += 1
        state["directions"] += len(site["directions"])
    for s in data["sources"]:
        subset = [r for r in data["links"] if r["source"] == s["id"]]
        matches = {r["site"] for r in subset if "site" in r}
        headings = {(r["site"], r["heading"]) for r in subset if r.get("heading") is not None}
        stats = dict(
            sites=len(matches),
            directions=len(headings),
            outcomes=dict(Counter(r["status"] for r in subset)),
        )
        report["sources"].append(dict(s, **stats))
        report["states"][s["state"]]["rows"] += stats["outcomes"].get("confirmed", 0)
    return report


def jurisdictions(folder, doc, sites):
    # Geographic presence is independent of which agency operates or owns a road.
    lookup = json.loads((ROOT / "junction-geography.json").read_text())
    lookup.update(doc.get("newMapping", {}))
    hits = Counter()
    missing = 0
    for site in sites:
        row = site["point"]
        key = f"{round(row['lat'] * 1e7)}:{round(row['lon'] * 1e7)}"
        loc = lookup.get(key)
        if not loc or not loc[0]:
            missing += 1
        if loc:
            for part in loc:
                if part:
                    hits[part] += 1
    doc["unassignedCounty"] = missing
    target = io.StringIO()
    writer = csv.writer(target, lineterminator="\n")
    writer.writerow(["scope", "state", "GEOID", "jurisdiction", "reference_sites", "next_check"])
    with gzip.open(ROOT / "jurisdictions.csv.gz", "rt") as f:
        for row in csv.DictReader(f):
            code = row["state"]
            n = doc["states"][code]["sites"] if row["scope"] == "state" else hits[row["geoid"]]
            writer.writerow(
                [
                    row["scope"],
                    code,
                    row["geoid"],
                    row["name"],
                    n,
                    "reconcile against agency inventory" if n else "unknown - investigate programs",
                ]
            )
    (folder / "jurisdictions.csv").write_text(target.getvalue())


def stage(candidate, folder, previous):
    now = int(time.time())
    today = now // 86400
    require(candidate.stat().st_size < 32_000_000, "oversized candidate")
    payload = json.loads(candidate.read_bytes())
    require(
        set(payload) == {"sources", "records", "discovery", "checks"}, "unexpected candidate fields"
    )
    old = None
    if previous:
        old = inspect(previous)[2]
        require(
            {s["id"] for s in old["sources"]} <= {s["id"] for s in payload["sources"]},
            "unreviewed source loss",
        )
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "key"
        key.write_text(os.environ.pop("GMO_REDLINE_SIGNER"))
        data, sites = publish(payload, folder, previous, key, now, today)
    doc = summary(data, sites)
    doc["newMapping"] = data["discovery"].get("geography", {}).get("points", {})
    jurisdictions(folder, doc, sites)
    del doc["newMapping"]
    doc["discovery"] = review.write(folder, data, doc)
    doc["comparison"] = review.change(data, old)
    (folder / "coverage.json").write_bytes(encode(doc))
    print(doc["revision"], doc["sites"], doc["directions"], doc["status"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("--candidate", type=Path)
    p.add_argument("--prior", type=Path)
    a = p.parse_args()
    if a.candidate:
        stage(a.candidate, a.folder, a.prior)
    else:
        print("Verified revision", inspect(a.folder)[0])
