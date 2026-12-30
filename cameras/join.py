"""Independent address-to-junction crosswalks for aggregate counts only."""

import collections
import datetime as dt
import json
import re
import urllib.parse as up

from discover import request
from redline import ROOT, day, digest, encode, require


def address(s):
    return " ".join(re.findall("[A-Z0-9]+", s.upper()))


def aggregate(spec, today, get=request):
    since = dt.date(1970, 1, 1) + dt.timedelta(days=today - 90)
    url = (
        spec["endpoint"]
        + "?"
        + up.urlencode(
            {
                "$select": "intersection,address,max(violation_date) as last",
                "$where": f"violation_date >= '{since}'",
                "$group": "intersection,address",
                "$limit": 5000,
            }
        )
    )
    raw = get(url)
    data = json.loads(raw)
    require(spec["minimum"] <= len(data) < 5000, "crosswalk drift")
    groups = collections.defaultdict(set)
    for r in data:
        if not (r.get("address") and r.get("intersection")):
            continue
        addr = address(r["address"])
        junction = address(r["intersection"])
        if not re.match(r"^[0-9]+ ", addr) or " AND " not in junction:
            continue
        if today - 90 <= day(r["last"][:10]) <= today:
            groups[addr].add(junction)
    matched = {
        k: digest(encode([spec["publisher"], *sorted(next(iter(v)).split(" AND "))]))[:20]
        for k, v in groups.items()
        if len(v) == 1
    }
    require(len(matched) >= spec["minimum"], "few unique matches")
    return dict(checked=today, success=today, receipt=digest(raw), matches=matched)


def crosswalks(prior, today, online):
    result = {}
    registry = json.loads((ROOT / "address-sources.json").read_text())
    for spec in registry:
        key = spec["publisher"]
        saved = prior.get(key, spec.get("initial", {}))
        if online and today >= saved.get("next", 0):
            try:
                saved = dict(aggregate(spec, today), next=today + 7)
            except Exception as exc:
                saved = dict(saved, checked=today, next=today + 2, error=type(exc).__name__)
                print("::warning::Address grouping retained", key)
        result[key] = saved
    return result


def lookup(record, joins):
    if record["source"] not in joins:
        return None
    item = joins[record["source"]].get("matches", {}).get(address(record["label"]))
    return (record["source"], item) if item else None
