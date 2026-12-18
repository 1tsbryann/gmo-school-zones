"""Distance is a diagnostic only. The point inventory must never create a road."""

from collections import Counter, defaultdict

import screen
from common import ROOT, STATES, load, uid


def audit(data):
    near = set()
    for package in data["regions"].values():
        for row in package["roads"]:
            near.update(screen.near(row["line"], 250))
    result = defaultdict(Counter)
    missing = defaultdict(list)
    for st, sites in load(ROOT / "config/campuses.json.gz").items():
        for key, y, x, address, county in sites:
            for scope in ("US", st, county):
                result[scope]["checked"] += 1
                if key not in near:
                    result[scope]["unmatched"] += 1
            if key not in near:
                missing[county].append(key)
    for county, ident, reason in data.get("screened", []):
        for scope in ("US", STATES[county[:2]], county):
            result[scope]["pending"] += 1
    active = {uid(row) for pack in data["regions"].values() for row in pack["roads"]}
    programs = {}
    for label, item in data.get("programs", {}).items():
        ids = set(item.get("sites", []))
        programs[label] = dict(item, unmatched=sorted(ids - near))
    return result, dict(
        revision=data["revision"],
        radiusMetres=250,
        unmatched=missing,
        programs=programs,
        reviewedApproaches=data.get("approaches", []),
        conditionalReview=data.get("screened", []),
        removedSincePrevious=sorted(set(data.get("lost", [])) - active),
    )
