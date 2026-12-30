"""Offline replay or source-isolated collection. No signing credentials in this job."""

import argparse
import collections
import datetime as dt
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from redline import ROOT, STATES, date, day, digest, encode, inspect, require, validate

AGENT = "GMO-Maps public camera ledger (+https://github.com/1tsbryann/gmo-school-zones)"


def discover(today, last):
    # Metadata only. The directory is a secondary denominator, not an inventory of cameras or a license.
    out = dict(last)
    for key, url in [
        (
            "arcgis",
            "https://www.arcgis.com/sharing/rest/search?"
            + urllib.parse.urlencode(
                dict(
                    q='type:"Feature Service" AND ("Red Light Camera" OR "Red Light Enforcement" OR "Redlight Cameras")',
                    sortField="modified",
                    sortOrder="desc",
                    f="json",
                    num=100,
                )
            ),
        ),
        (
            "directory",
            "https://www.iihs.org/research-areas/red-light-running/red-light-camera-communities",
        ),
    ]:
        if today - last.get(key, {}).get("checked", 0) < 7:
            continue
        try:
            with urllib.request.urlopen(
                urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=25
            ) as f:
                data = f.read(4000001)
                require(0 < len(data) <= 4000000, "size")
            if key == "arcgis":
                payload = json.loads(data)
                refs = {
                    identifier["id"]: identifier["modified"]
                    for identifier in payload["results"]
                    if re.fullmatch("[a-f0-9]{32}", identifier["id"])
                    and identifier.get("type") == "Feature Service"
                    and re.search(r"red[ -]?light", identifier["title"], re.I)
                }
                require(refs, "no discovery results")
                item = dict(
                    catalog=refs,
                    newOrChanged=[
                        k for k, v in refs.items() if v != last.get(key, {}).get("catalog", {}).get(k)
                    ],
                    total=payload["total"],
                )
            else:
                count = int(
                    re.search(rb"Number of individual communities with programs:\s*(\d+)", data)[1]
                )
                item = dict(
                    count=count,
                    hash=digest(
                        b"\n".join(
                            re.findall(
                                rb'<li style="margin:2px 0; list-style-type:none;">(.*?)</li>', data
                            )
                        )
                    ),
                )
            out[key] = dict(item, checked=today, success=today, url=url)
        except Exception as exc:
            print(f"::warning::Discovery {key} held ({type(exc).__name__})")
            out[key] = {**out.get(key, {}), "checked": today, "error": type(exc).__name__}
    return out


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
            and bb["date"] >= aa["date"],
            "source drift",
        )
        active = lambda x: {r["id"]: r for r in x["records"] if r["status"] == "confirmed"}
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


def run(group, today, selected=None, refresh=False):
    with tempfile.TemporaryDirectory() as f:
        target = Path(f) / "feed.json"
        cmd = [sys.executable, str(ROOT / group / "feed.py"), "--out", str(target)]
        if selected:
            cmd += ["--only", selected]
        if refresh:
            cmd += ["--refresh"]
        proc = subprocess.run(cmd, timeout=420, capture_output=True)
        if proc.returncode:
            print(proc.stderr.decode(errors="replace")[-700:])
            raise ValueError("source check failed")
        data = json.loads(target.read_bytes())
        validate(data, today)
        return data


def gather(previous, today, online, force=False):
    result = dict(sources=[], records=[], checks={})
    groups = []
    for group in ("florida", "national", "junctions"):
        base = run(group, today)
        if group == "florida":
            groups.append((group, None, base))
        else:
            groups.extend((group, s["id"], cut(base, {s["id"]})) for s in base["sources"])
    for group, selected, base in groups:
        keys = {s["id"] for s in base["sources"]}
        old = cut(previous, keys)
        token = selected or group
        current = base
        status = previous.get("checks", {}).get(token, {})
        interval = max(1, min(int(base["sources"][0].get("interval", 7)), 90))
        if (
            old["sources"]
            and {s["id"] for s in old["sources"]} == keys
            and status.get("baseline") == digest(encode(base))
        ):
            current = old
        else:
            status = {}
        if online and (force or today >= status.get("retry", 0)):
            try:
                data = run(group, today, selected, True)
                guard(current, data, today)
                current = data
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
                print(f"::warning::Kept prior {token} after {type(exc).__name__}")
        status["baseline"] = digest(encode(base))
        result["checks"][token] = status
        for k in ("sources", "records"):
            result[k].extend(current[k])
    result["discovery"] = discover(today, previous.get("discovery", {})) if online else {}
    validate(result, today)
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
