"""Scheduled document discovery. Only reviewed feed adapters can authorize a warning."""

import collections
import concurrent.futures
import csv
import itertools
import re
import time
import urllib.parse as up
from html.parser import HTMLParser

import discover as civic
from document_text import MAX_PDF, extract
from redline import ROOT, STATES, day as civic_day, date, digest, encode, require

# Anchors on a government program page often say only "view locations".
# Match document links by the visible label as well as the final path.
ROSTER = re.compile(
    r"\b(?:camera|intersection|enforcement|monitored|program) (?:sites?|lists?|maps?|locations?|intersections?)\b|"
    r"\b(?:view|download|list of|current|active) (?:the )?(?:locations?|intersections?)\b",
    re.I,
)
SKIP_LINK = re.compile(
    r"\b(?:payment|pay|court|appeal|form|appeals|careers|privacy|login|contact|hearing|contest)\b", re.I
)
WAIT = {"401", "403", "429", "451", "AccessChallenge", "RobotsDenied", "CrawlDelay", "NonPublicAddress"}
LIMIT = 72
TOTAL = 2400
SCHEMA = 1


def allowed_path(url, host):
    p = up.urlsplit(url)
    require(
        p.scheme == "https"
        and p.netloc == host
        and re.fullmatch(r"[a-z0-9.-]+", host)
        and "." in host
        and not p.query
        and not p.fragment
        and len(url) <= 400
        and re.fullmatch(r"/[a-zA-Z0-9._~%/-]*", p.path)
        and not p.path.startswith("//")
        and ".." not in up.unquote(p.path)
        and not re.search(r"%(?:0|1|25|2f|5c|7f)", p.path, re.I),
        "outside document origin",
    )
    return url


class Children(HTMLParser):
    """Never follow arbitrary external targets, forms, scripts or embedded resources."""

    def __init__(self):
        super().__init__()
        self.href = None
        self.found = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, value):
        if self.href and len(self.label) < 16:
            self.label.append(value[:120])

    def handle_endtag(self, tag):
        if tag != "a" or not self.href:
            return
        caption = " ".join(self.label)
        link = self.href
        self.href = None
        if len(link) > 400 or len(self.found) >= 100:
            return
        text = " ".join((caption + " " + up.unquote(link)).replace("-", " ").replace("_", " ").split())
        if SKIP_LINK.search(text) or civic.SKIP.search(text) or civic.UNRELATED.search(text):
            return
        if civic.RED.search(text) or ROSTER.search(text):
            self.found.append(link)


def children(raw, base):
    parser = Children()
    parser.feed(raw.decode("utf8", "replace"))
    parser.close()
    found = set()
    for link in parser.found:
        try:
            dest = up.urljoin(base, link).split("#")[0]
            if dest != base and not re.search(r"\.(?:jpg|png|zip|csv|gif|svg|mp4|xlsx?)$", dest, re.I):
                found.add(allowed_path(dest, up.urlsplit(base).hostname))
        except ValueError:
            continue
    return sorted(found, key=lambda x: (not x.lower().endswith(".pdf"), x))[:4]


def registry(discovery, sources, today):
    """Seed from approved sources, reviewed public URLs and the rotating .gov directory."""
    todo = {}
    government = discovery.get("civic", {})
    blocked = set()
    for domain, obj in government.get("checks", {}).items():
        if obj.get("next", 0) > today and (
            obj.get("error") in WAIT
            or any(k.startswith("Page") and k[4:] in WAIT for k in obj.get("issues", []))
        ):
            blocked.add(domain)

    def add(url, state, name, origin, key=None):
        url = url.split("#")[0]
        if url.endswith("?bidId="):
            url = url[:-7]
        try:
            p = up.urlsplit(url)
            host = p.hostname
            if not host or state not in STATES or host.removeprefix("www.") in blocked:
                return
            allowed_path(url, host)
        except ValueError:
            return
        if re.search(
            r"/(?:rest/services/|d/[a-z0-9]{4}-[a-z0-9]{4}$)|/(?:Feature|Map)Server/|\.arcgis\.com/",
            url,
            re.I,
        ):
            return
        if url not in todo:
            todo[url] = dict(state=state, agency=name, origin=origin, ids=[])
        if key:
            todo[url]["ids"].append(key)
            if len(todo[url]["ids"]) > 1 and name != todo[url]["agency"]:
                todo[url]["agency"] = "Multiple agencies"

    for s in sources:
        add(s["url"], s["state"], s["jurisdiction"], "registered", s["id"])
    with (ROOT / "document-sources.csv").open() as f:
        for r in csv.DictReader(f):
            add(r["link"], r["state"], r["agency"], "review")
    for domain, (st, name) in government.get("owners", {}).items():
        hit = government["checks"][domain]
        if hit.get("error"):
            continue
        for url, seen in hit.get("links", {}).items():
            if seen < today - 180 or hit.get("categories", {}).get(url, civic.rank(url)) == "other":
                continue
            try:
                civic.safe_url(url, domain)
            except ValueError:
                continue
            add(url, st, name, "discovered")
    return todo


def read(url, fetch):
    raw, base = fetch(url)
    if not fetch.allowed(base):
        raise civic.CivicIssue("RobotsDenied")
    pdf = raw.lstrip().startswith(b"%PDF-")
    if url.lower().endswith(".pdf") and not pdf:
        raise civic.CivicIssue("NotPDF")
    doc = extract(raw)
    links = children(raw, base) if doc["kind"] == "html" else []
    return dict(doc, sha=digest(raw), links=links)


def visit(host, targets, today, deadline, reader=None, skip=()):
    fetch = reader or civic.civic_fetch(host, check_url=allowed_path, maximum=MAX_PDF)
    origin = "https://" + host
    results = {}
    try:
        _, rules, _ = civic.crawl_rules(origin, host, fetch, allowed_path)

        def allowed(url):
            try:
                return bool(allowed_path(url, host)) and civic.permitted_by(rules, url)
            except ValueError:
                return False

        fetch.allowed = allowed
    except Exception as exc:
        return {url: dict(error=civic.issue(exc)) for url in targets}

    def one(url):
        if not allowed(url):
            return dict(error="RobotsDenied")
        try:
            return read(url, fetch)
        except Exception as exc:
            return dict(error=civic.issue(exc))

    queue = list(targets)
    while queue and len(results) < 6 and time.monotonic() < deadline:
        url = queue.pop(0)
        if url in results:
            continue
        result = one(url)
        results[url] = result
        if result.get("error") in WAIT - {"RobotsDenied"}:
            for other in queue:
                results[other] = dict(error=result["error"])
            break
        if url in targets:
            for link in result.get("links", []):
                if (
                    link not in targets
                    and link not in results
                    and link not in skip
                    and link not in queue
                ):
                    queue.append(link)
    return results


def normalize(value):
    """Text overlap only. Keep explicit direction and type qualifiers."""
    suffixes = {
        "AVENUE": "AVE",
        "AV": "AVE",
        "STREET": "ST",
        "ROAD": "RD",
        "HIGHWAY": "HWY",
        "PARKWAY": "PKWY",
        "BOULEVARD": "BLVD",
        "DRIVE": "DR",
        "NORTH": "N",
        "SOUTH": "S",
        "EAST": "E",
        "WEST": "W",
        "SOUTHWEST": "SW",
        "NORTHWEST": "NW",
        "NORTHEAST": "NE",
        "SOUTHEAST": "SE",
        "LANE": "LN",
        "TERRACE": "TER",
        "COURT": "CT",
        "PLACE": "PL",
        "CIRCLE": "CIR",
        "TURNPIKE": "TPKE",
        "TRAIL": "TRL",
    }
    value = re.sub(r"(?<=\d)(?:ST|ND|RD|TH)\b", "", value.upper())
    return " ".join(suffixes.get(w, w) for w in re.findall("[A-Z0-9]+", value))


def signature(state, agency, roads):
    return digest(encode([state, civic.normal(agency), sorted(normalize(r) for r in roads)]))[:32]


def known(data, today):
    agencies = {s["id"]: s for s in data["sources"]}
    pairs = {}
    for r in data["records"]:
        s = agencies[r["source"]]
        if (
            r["status"] != "confirmed"
            or (civic_day(r.get("expires")) if r.get("expires") else civic_day(s["date"]) + 90) < today
        ):
            continue
        parts = re.split(r"\s+(?:&|@|and|at)\s+", r["label"], flags=re.I)
        for a, b in itertools.combinations(parts[:6], 2):
            pairs[signature(s["state"], s["jurisdiction"], [a, b])] = [a, b]
    return pairs


def stamp(row, meta):
    pair = [row["road"], row["cross"]]
    require(all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9. '\-]{0,79}", s) for s in pair), "bad street")
    require(
        row["status"] in {"candidate", "ocr", "historical", "proposed", "unclear", "mixed"}
        and row["direction"] in {"", "NB", "SB", "EB", "WB", "NEB", "NWB", "SEB", "SWB"}
        and type(row["page"]) == int
        and 1 <= row["page"] <= 64,
        "bad candidate",
    )
    # Never redistribute unknown document text. A reader can locate a lead
    # via publisher URL, page and ordinal, and reproduce its stable pair ID.
    return [
        signature(meta["state"], meta["agency"], pair),
        row["direction"],
        row["status"],
        row["page"],
    ]


def scan(discovery, previous, sources, today, *, visitor=visit, items=None, budget=LIMIT):
    before = previous.get("checks", {})
    roots = registry(discovery, sources, today) if items is None else items
    with (ROOT / "florida/jurisdictions.csv").open() as f:
        south = {
            civic.normal(r["jurisdiction"])
            for r in csv.DictReader(f)
            if r["countyReferencePoint"] in civic.SOUTH
        }

    def score(url):
        m = roots[url]
        tier = (
            0
            if m["state"] == "FL" and civic.normal(m["agency"]) in south
            else 1
            if m["state"] == "FL"
            else 2
        )
        return (tier, before.get(url, {}).get("checked", 0), not url.lower().endswith(".pdf"), url)

    by_host = {}
    for u, c in before.items():
        if c.get("error") in WAIT - {"RobotsDenied"} and c.get("next", 0) > today:
            by_host[up.urlsplit(u).hostname] = c["next"]
    upcoming = sorted(
        (
            u
            for u in roots
            if before.get(u, {}).get("next", 0) <= today and up.urlsplit(u).hostname not in by_host
        ),
        key=score,
    )
    # Ensure the rotating national queue progresses even when Florida is busy.
    subset = upcoming[: budget // 2]
    rest = upcoming[budget // 2 :]
    selected = (subset + [u for u in rest if score(u)[0] == 2] + [u for u in rest if score(u)[0] != 2])[
        :budget
    ]
    groups = collections.defaultdict(dict)
    skip = {u for u, c in before.items() if c.get("next", 0) > today} | roots.keys()
    for url in selected:
        host = up.urlsplit(url).hostname
        if host not in by_host:
            groups[host][url] = roots[url]
    deadline = time.monotonic() + 230

    def run(host):
        if time.monotonic() > deadline:
            return {}
        try:
            return visitor(host, groups[host], today, deadline, skip=skip)
        except Exception:
            return {u: dict(error="DocumentCheck") for u in groups[host]}

    checks = {
        u: c
        for u, c in before.items()
        if u in roots
        or (c.get("parent") in roots and c["checked"] >= today - 60)
        or (c.get("error") in WAIT and c["next"] > today)
    }
    attempted = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        for host, batch in zip(groups, pool.map(run, groups)):
            parents = {
                url: root for root, r in batch.items() if root in roots for url in r.get("links", [])
            }
            for url, doc in batch.items():
                parent = parents.get(url) if url not in roots else None
                if not parent and url not in roots:
                    continue
                meta = roots[parent or url]
                old = before.get(url, {})
                attempted += 1
                try:
                    if doc.get("error"):
                        raise civic.CivicIssue(doc["error"])
                    rows = [stamp(r, meta) for r in doc["rows"]]
                    checks[url] = dict(
                        state=meta["state"],
                        agency=meta["agency"],
                        origin="linked" if parent else meta["origin"],
                        parent=parent,
                        sha=doc["sha"],
                        kind=doc["kind"],
                        pages=doc["pages"],
                        truncated=doc["truncated"],
                        rows=rows,
                        checked=today,
                        success=today,
                        next=today + (7 if rows else 21),
                        changed=bool(old.get("sha") and old.get("sha") != doc["sha"]),
                    )
                except Exception as exc:
                    code = civic.issue(exc)
                    checks[url] = dict(
                        old,
                        checked=today,
                        error=code,
                        state=meta["state"],
                        agency=meta["agency"],
                        parent=parent,
                        origin="linked" if parent else meta["origin"],
                        next=today + (90 if code in WAIT else 7),
                    )
    # Cap the research ledger independently of the trusted regional packages.
    trimmed = {}
    room = 25000
    for url, c in sorted(checks.items(), key=lambda x: (-x[1]["checked"], x[0]))[:TOTAL]:
        c = dict(c)
        if len(c.get("rows", [])) > room:
            c.update(rows=c["rows"][:room], truncated=True)
        room -= len(c.get("rows", []))
        trimmed[url] = c
    return dict(
        schema=SCHEMA,
        checked=today,
        attempted=attempted,
        checks=trimmed,
        queued=len(roots),
        deferred=sum(u not in trimmed or trimmed[u]["next"] <= today for u in roots),
    )


def collect(discovery, prior, sources, today):
    try:
        return scan(discovery, prior, sources, today)
    except Exception as exc:
        print("::warning::Document research retained", type(exc).__name__)
        return dict(prior, error=type(exc).__name__, attempted=0)


def write(folder, data, table):
    """Report text leads separately. Never write an unapproved street or coordinates."""
    section = data.get("discovery", {}).get("documents", {})
    matches = known(data, civic_day(data["issued"]))
    docs = []
    leads = []
    counts = collections.Counter()
    unique = set()
    for u, c in sorted(section.get("checks", {}).items()):
        ok = "error" not in c
        fmt = c.get("kind", "")
        rows = c.get("rows", [])
        docs.append(
            [
                c["state"],
                c["agency"],
                u,
                c["origin"],
                c.get("parent") or "",
                fmt,
                c.get("error", "limited" if c.get("truncated") else "read"),
                date(c["checked"]),
                date(c["success"]) if c.get("success") else "",
                date(c["next"]),
                c.get("pages", ""),
                len(rows),
                c.get("sha", ""),
            ]
        )
        if not ok:
            counts["failed"] += 1
            continue
        counts[fmt] += 1
        counts["limited"] += bool(c.get("truncated"))
        counts["withRows"] += bool(rows)
        counts[fmt + "Rows"] += len(rows)
        for ordinal, (key, direction, status, page) in enumerate(rows, 1):
            unique.add(key)
            counts["ocr"] += status == "ocr"
            # Matching street text does not establish movement or legal status.
            names = matches.get(key, ["", ""])
            leads.append(
                [
                    c["state"],
                    c["agency"],
                    u,
                    fmt,
                    page,
                    ordinal,
                    key,
                    direction,
                    status,
                    "existing street pair" if key in matches else "requires review",
                    *names,
                ]
            )
    table(
        folder / "documents.csv",
        [
            "state",
            "agency",
            "url",
            "origin",
            "linked_from",
            "format",
            "outcome",
            "checked",
            "last_read",
            "next_due",
            "last_pages",
            "last_rows",
            "last_sha256",
        ],
        docs,
    )
    table(
        folder / "document-locations.csv",
        [
            "state",
            "agency",
            "url",
            "format",
            "page",
            "entry",
            "street_pair_id",
            "direction_hint",
            "context",
            "comparison",
            "existing_road",
            "existing_cross",
        ],
        leads,
    )
    return dict(
        counts,
        attempted=section.get("attempted", 0),
        deferred=section.get("deferred", 0),
        rows=len(leads),
        pairs=len(unique),
        match=len(unique & matches.keys()),
        tracked=len(docs),
    )


def replay(raw, meta):
    """Reproduce the named rows locally only if the source and extracted facts match."""
    require(digest(raw) == meta["sha"], "different edition of the document")
    result = extract(raw)
    require([stamp(row, meta) for row in result["rows"]] == meta["rows"], "different extraction result")
    return result


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path
    from redline import inspect

    cli = argparse.ArgumentParser(
        description="Locally inspect a document from a signed research ledger. No network requests."
    )
    cli.add_argument("channel", type=Path, help="Verified redlight-v1 directory")
    cli.add_argument("url", help="Exact URL listed in documents.csv")
    cli.add_argument("original", type=Path, help="Lawfully obtained local copy")
    args = cli.parse_args()
    meta = inspect(args.channel)[2]["discovery"]["documents"]["checks"][args.url]
    require("sha" in meta, "no successful collection")
    with args.original.open("rb") as handle:
        blob = handle.read(MAX_PDF + 1)
    result = replay(blob, meta)
    for i, row in enumerate(result["rows"], 1):
        print(json.dumps(dict(row, entry=i, street_pair_id=meta["rows"][i - 1][0]), ensure_ascii=True))
