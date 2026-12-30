"""Generate a public, non-operational review queue separate from phone data."""

import collections
import csv

import documents

from discover import normal, rank
from redline import date, day, reconcile


def table(path, fields, rows):
    with path.open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(fields)
        for values in rows:
            out.writerow(
                [
                    "'" + s if isinstance(s, str) and s.lstrip().startswith(("+", "-", "=", "@")) else s
                    for s in values
                ]
            )


def catalog_rows(data):
    discovery = data.get("discovery", {})
    for name in ("arcgis", "socrata"):
        now = discovery.get(name, {})
        changed = set(now.get("newOrChanged", []))
        for k, metadata in now.get("catalog", {}).items():
            if not isinstance(metadata, list) or metadata[1] == "other":
                continue
            if name == "arcgis":
                link = "https://www.arcgis.com/home/item.html?id=" + k
            else:
                domain, code = k.split("/")
                link = f"https://{domain}/d/{code}"
            yield (
                name,
                metadata[1],
                metadata[2],
                "",
                "",
                link,
                date(now["success"]),
                "new or modified" if k in changed else "unchanged",
            )
    civic = discovery.get("civic", {})
    for host, (state, name) in civic.get("owners", {}).items():
        obj = civic["checks"][host]
        for link, last in obj.get("links", {}).items():
            # Apply the latest lead filter even while this origin is on backoff.
            category = obj.get("categories", {}).get(link, rank(link))
            if category == "other":
                continue
            kind = obj.get("formats", {}).get(link, "PDF" if link.lower().endswith(".pdf") else "link")
            yield (
                "government",
                category,
                kind,
                state,
                name,
                link,
                date(last),
                "recheck" if last != obj["checked"] else "found",
            )


def renewals(folder, data, report):
    checks = {
        src: (group, check)
        for group, check in data["checks"].items()
        for src in check.get("sources", [])
    }
    evaluated = {(r["source"], r["id"]): r["status"] for r in data["links"]}
    cutoff = day(data["issued"]) + 14
    sources = {s["id"]: s for s in data["sources"]}
    windows = collections.defaultdict(list)
    for r in data["records"]:
        key = r["source"]
        if evaluated[key, r["id"]] == "confirmed":
            windows[key].append(
                day(r["expires"]) if r.get("expires") else day(sources[key]["date"]) + 90
            )
    lines = []
    expiring = 0
    for s in report["sources"]:
        k = s["id"]
        token, check = checks.get(k, ("", {}))
        policy = (
            "dated snapshot"
            if check.get("manual") or s.get("manual")
            else "document monitor"
            if check.get("group") == "junctions" or token in ("fl-state", "fl-lake")
            else "inventory parser"
        )
        s["monitoring"] = policy
        earliest = min(windows[k]) if windows[k] else None
        due = sum(x <= cutoff for x in windows[k])
        if earliest:
            s["nextExpiry"] = date(earliest)
        if due:
            expiring += 1
        lines.append(
            (
                s["state"],
                s["jurisdiction"],
                k,
                policy,
                s["date"],
                date(check["success"]) if check.get("success") else "",
                date(check["retry"]) if check.get("retry") else "",
                check.get("error", ""),
                date(earliest) if earliest else "",
                due,
                len(windows[k]),
                s["url"],
                sources[k].get("latestObservation", ""),
                (sources[k].get("releaseDates") or [""])[0],
            )
        )
    table(
        folder / "maintenance.csv",
        [
            "state",
            "agency",
            "source",
            "collection",
            "evidence_date",
            "last_check_ok",
            "next_due",
            "failure",
            "first_expiry",
            "records_expiring_within_14_days",
            "active_records",
            "source_url",
            "latest_observation",
            "publisher_update",
        ],
        sorted(lines),
    )
    return expiring


def gov_summary(folder, civic):
    checks = civic.get("checks", {})
    scanned = set(civic.get("scanned", []))
    recovered = set(civic.get("recovered", []))
    previous = civic.get("previousErrors", {})
    counts = collections.Counter()
    methods = collections.Counter()
    recovered_by = collections.Counter()
    rows = []
    for host, check in sorted(checks.items()):
        code = check.get("error", "")
        if code:
            counts[{"gaierror": "DNS", "TimeoutError": "Timeout"}.get(code, code)] += 1
        else:
            kind = check.get("method", "unspecified")
            methods[kind] += 1
            if host in recovered:
                recovered_by[kind] += 1
        rows.append(
            (
                host,
                check.get("method", "") if not code else "",
                code or "ok",
                date(check["checked"]),
                date(check["success"]) if check.get("success") else "",
                date(check["next"]) if check.get("next") else "",
                len(check.get("links", {})),
                "yes" if host in scanned else "no",
                previous.get(host, ""),
                "yes" if host in recovered else "no",
                " ".join(check.get("issues", [])),
                check.get("failedAt", "") if code else "",
            )
        )
    table(
        folder / "government.csv",
        [
            "domain",
            "method",
            "outcome",
            "checked",
            "last_read",
            "next_due",
            "retained_links",
            "checked_this_run",
            "previous_problem",
            "recovered_this_run",
            "limitations",
            "failure_stage",
        ],
        rows,
    )
    return dict(
        governmentOutcomes=dict(counts),
        governmentMethods=dict(methods),
        governmentRecovered=len(recovered),
        governmentRecoveryMethods=dict(recovered_by),
        governmentRetried=len(scanned & previous.keys()),
    )


def screening_summary(folder, discovery, leads):
    screen = discovery.get("screening", {})
    checks = screen.get("checks", {})
    counts = collections.Counter()
    rows = []

    def flag(data, key):
        return ("yes" if data[key] else "no") if isinstance(data.get(key), bool) else ""

    for kind, category, fmt, st, agency, url, *_ in leads:
        if category != "inventory":
            continue
        check = checks.get(url, {})
        status = check.get("status", "deferred")
        counts[status] += 1
        rows.append(
            (
                status,
                check.get("reason", "Not yet screened"),
                st or check.get("state", ""),
                agency,
                kind,
                fmt,
                url,
                check.get("publisher", ""),
                check.get("rights", ""),
                check.get("shape", ""),
                flag(check, "directionField"),
                flag(check, "statusField"),
                check.get("county", ""),
                check.get("modified", ""),
                check.get("comparedRows", ""),
                check.get("nearKnown", ""),
                date(check["checked"]) if check.get("checked") else "",
                date(check["next"]) if check.get("next") else "",
            )
        )
    table(
        folder / "screening.csv",
        [
            "assessment",
            "reason",
            "state_hint",
            "agency",
            "catalog",
            "format",
            "link",
            "publisher_hint",
            "terms_hint",
            "geometry_hint",
            "direction_field",
            "status_field",
            "county_hint",
            "metadata_modified",
            "point_rows_checked",
            "within_40m_of_existing",
            "checked",
            "next_due",
        ],
        sorted(
            rows,
            key=lambda r: (r[0] not in ("review", "roster", "mixed"), r[2] != "FL", r[0], r[2], r[6]),
        ),
    )
    return dict(
        inventoryAssessments=dict(counts),
        inventoryProcessed=sum(counts.values()) - counts["deferred"] - counts["unavailable"],
    )


def write(folder, data, report):
    expiring = renewals(folder, data, report)
    d = data.get("discovery", {})
    arc = d.get("arcgis", {})
    soc = d.get("socrata", {})
    civic = d.get("civic", {})
    checks = civic.get("checks", {})
    errors = [k for k, v in d.items() if v.get("error")]
    errors.extend(k + " grouping" for k, v in d.get("crosswalks", {}).items() if v.get("error"))
    urls = {s["url"].rstrip("/").lower() for s in report["sources"]}
    leads = list(catalog_rows(data))
    programs = collections.defaultdict(lambda: [[], set(), set(), set()])
    for s in report["sources"]:
        state = s["state"]
        name = s["jurisdiction"]
        p = programs[state, normal(name)]
        p[0].append(name)
        p[1].add(s["id"])
    agencies = {s["id"]: (s["state"], normal(s["jurisdiction"])) for s in report["sources"]}
    for r in data["links"]:
        if "site" in r:
            programs[agencies[r["source"]]][2].add(r["site"])
    for row in leads:
        _, _, _, state, name, url, *_ = row
        if state:
            p = programs[state, normal(name)]
            if not p[0]:
                p[0].append(name)
            p[3].add(url)
    inventory = []
    for (state, k), (names, ids, sites, candidates) in sorted(programs.items()):
        count = len(sites)
        stage = "mapped" if count else "source held" if ids else "unverified web lead"
        inventory.append([state, names[0], stage, count, len(candidates), " ".join(sorted(ids))])
    table(
        folder / "programs.csv",
        ["state", "agency", "evidence", "estimated_sites", "public_web_leads", "source_ids"],
        inventory,
    )
    rows = sorted(
        [
            (
                *r,
                "known URL"
                if r[5].rstrip("/").lower() in urls
                else "check authority, type, operating status, rights and geometry",
            )
            for r in leads
        ],
        key=lambda r: (r[3] != "FL", r[1] != "inventory", r[0], r[3], r[4], r[5]),
    )
    table(
        folder / "discovery.csv",
        [
            "catalog",
            "possible_use",
            "format",
            "state",
            "agency",
            "link",
            "last_seen",
            "change",
            "review",
        ],
        rows,
    )
    return dict(
        documents=documents.write(folder, data, table),
        **gov_summary(folder, civic),
        **screening_summary(folder, d, leads),
        expiring=expiring,
        arcgis=arc.get("total", 0),
        socrata=soc.get("total", 0),
        governmentPool=civic.get("total", 0),
        governmentAttempts=civic.get("attempted", 0),
        governmentExamined=len(checks),
        governmentFailed=sum("error" in v for v in checks.values()),
        agencyLinks=sum(row[0] == "government" for row in rows),
        reviewLinks=len(rows),
        possibleInventories=sum(row[1] == "inventory" for row in rows),
        changed=sum(len(s.get("newOrChanged", [])) for s in (arc, soc)),
        mappedAgencies=sum(r[2] == "mapped" for r in inventory),
        unverifiedAgencies=sum(r[2] == "unverified web lead" for r in inventory),
        errors=sorted(errors),
    )


def metrics(data, joins):
    rows, sites, _ = reconcile(data, day(data["issued"]), joins)
    counts = collections.Counter(s["state"] for s in sites)
    return dict(
        locations=len(sites),
        states=dict(counts),
        records=len(rows),
        directions=sum(len(s["directions"]) for s in sites),
    ), {k for _, _, _, k, *_ in rows}


def change(data, previous):
    joins = data.get("discovery", {}).get("crosswalks", {})
    now, active = metrics(data, joins)
    unc, _ = metrics(data, {})
    info = dict(current=now, withoutAddressJoin=unc["locations"])
    if previous:
        old, before = metrics(previous, joins)
        uncorrected, _ = metrics(previous, {})
        prior, _ = metrics(previous, previous.get("discovery", {}).get("crosswalks", {}))
        info.update(
            previous=old,
            previousRevision=previous["revision"],
            previousPublished=prior["locations"],
            previousWithoutAddressJoin=uncorrected["locations"],
            added=len(active - before),
            dropped=len(before - active),
        )
    return info
