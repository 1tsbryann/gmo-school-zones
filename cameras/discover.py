"""Public metadata discovery. No external document can authorize itself for warnings."""

import concurrent.futures
import csv
import gzip
import io
import ipaddress
import json
import re
import socket
import time
import unicodedata
import urllib.parse as up
import urllib.request as req
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

from redline import ROOT, STATES, digest, require

AGENT = "GMOMapsCameraIndex/1.0 (+https://github.com/1tsbryann/gmo-school-zones)"
DOMAINS = "https://raw.githubusercontent.com/cisagov/dotgov-data/main/current-full.csv"
ARC = "https://www.arcgis.com/sharing/rest/search"
SO = "https://api.us.socrata.com/api/catalog/v1"
ARCTERMS = [
    "Red Light Camera",
    "Red Light Enforcement",
    "Redlight Cameras",
    "Red Light Cameras",
    "Photo Red Light",
    "Intersection Safety Camera",
    "Photo Enforcement",
    "Automated Traffic Enforcement",
    "Red-Light Cameras",
    "Traffic Safety Cameras",
    "Red Light Running",
    "Intersection Cameras",
    "Photo Enforced",
    "Photo Traffic",
    "Photo Safety Program",
]
QUERY = (
    '(type:"Feature Service" OR type:"Map Service" OR type:"Web Map" OR type:CSV OR type:"Feature Collection") AND ('
    + " OR ".join(f'"{x}"' for x in ARCTERMS)
    + ")"
)
TERMS = (
    "red light camera",
    "photo enforcement",
    "automated traffic enforcement",
    "intersection safety camera",
)
SOUTH = {"Broward", "Miami-Dade", "Palm Beach"}
HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,60}[a-z0-9])?\.gov")
RED = re.compile(r"red[ -]?light|red[ -]?signal|photo[ -]?red\b|\brlc\b", re.I)
BROADER = re.compile(
    r"(?:automated|camera|photo|intersection).{0,19}(?:safety|enforce|camera)|safety.camera", re.I
)
SKIP = re.compile(
    r"licen[sc]e.plate|webcam|surveillance|\balpr\b|traffic.monitor|school.zone|speed.camera|body.worn|speed.only",
    re.I,
)
UNRELATED = re.compile(
    r"\b(?:dash(?:board)?|body(?: worn)?|helmet)(?: ?cam(?:era)?s?)\b|\bcamera footage\b|"
    r"\b(?:speeding|parking|bus lane|school bus)(?: camera| violation| enforcement| citation| ticket)s?\b",
    re.I,
)
STUDY = re.compile(
    r"citation|crash|accident|violations?|infraction|ticket|revenue|collision|fatalit|proposal|procurement|request.for|bid.notice|study|[/-]rfp|future|potential|archiv|deactivat|remove|planned|minutes",
    re.I,
)


def normal(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"^(?:city|village|town|township|borough|municipality) of ", "", s)
    s = re.sub(r"^county of (.+)$", r"\1 county", s)
    return re.sub(
        "[^a-z0-9]", "", re.sub(r" (?:city|village|town|township|borough|municipality)$", "", s)
    )


def rank(title):
    title = re.sub(r"[_/%+-]", " ", up.unquote(title))
    if not RED.search(title) and (UNRELATED.search(title) or SKIP.search(title)):
        return "other"
    if STUDY.search(title):
        return "report"
    if RED.search(title) and not SKIP.search(title):
        return "inventory"
    if not SKIP.search(title) and BROADER.search(title):
        return "mixed"
    return "other"


def request(url, limit=4_000_000, timeout=22, opener=req.urlopen):
    with opener(
        req.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"}), timeout=timeout
    ) as f:
        buf = f.read(limit + 1)
        require(0 < len(buf) <= limit, "response size")
        return buf


def arcgis(fetch):
    out = {}
    start = 1
    seen = set()
    total = None
    while True:
        require(start not in seen and 1 <= start <= 10000, "pagination loop or cap")
        seen.add(start)
        url = (
            ARC
            + "?"
            + up.urlencode(
                dict(q=QUERY, sortField="modified", sortOrder="desc", start=start, num=100, f="json")
            )
        )
        page = json.loads(fetch(url))
        if total is None:
            total = page["total"]
        require(
            page["total"] == total
            and page["start"] == start
            and 0 < total <= 10000
            and 0 < len(page["results"]) <= 100,
            "page drift",
        )
        for r in page["results"]:
            k = r["id"]
            require(re.fullmatch("[a-f0-9]{32}", k) and k not in out, "unsafe or repeated catalog id")
            out[k] = [int(r["modified"]), rank(r["title"]), r["type"][:32]]
        start = page["nextStart"]
        if start == -1:
            break
    require(len(out) == total, "incomplete ArcGIS catalog")
    return out


def socrata(fetch):
    out = {}
    for q in TERMS:
        offset = 0
        total = None
        while True:
            url = SO + "?" + up.urlencode(dict(q=q, limit=100, offset=offset))
            page = json.loads(fetch(url))
            if total is None:
                total = int(page["resultSetSize"])
            rows = page["results"]
            require(
                page["resultSetSize"] == total
                and total <= 5000
                and len(rows) <= 100
                and (rows or total == 0),
                "partial catalog",
            )
            for r in rows:
                src = r["resource"]
                domain = r["metadata"]["domain"]
                sid = src["id"]
                if not re.fullmatch("[a-z0-9.-]+", domain) or not re.fullmatch(
                    "[a-z0-9]{4}-[a-z0-9]{4}", sid
                ):
                    continue
                out[domain + "/" + sid] = [
                    str(src.get("updatedAt", ""))[:30],
                    rank(src["name"]),
                    src["type"][:32],
                ]
            offset += len(rows)
            if offset >= total:
                break
    require(out, "empty catalog")
    return out


def catalog(fn, previous, today, fetch):
    if previous.get("next", 0) > today:
        return previous
    try:
        items = fn(fetch)
        old = previous.get("catalog", {})
        changes = [k for k in items if old.get(k) != items[k]]
        return dict(
            catalog=items,
            total=len(items),
            newOrChanged=sorted(changes),
            missing=sorted(set(old) - set(items)),
            checked=today,
            success=today,
            next=today + 7,
        )
    except Exception as exc:
        if fetch is request:
            print("::warning::Catalog retained", fn.__name__, type(exc).__name__)
        return dict(previous, checked=today, error=type(exc).__name__, next=today + 2)


def agencies(raw):
    # Registry staff names, mailboxes and registration contacts are never stored.
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    out = {}
    for row in reader:
        state = row["State"].strip()
        host = row["Domain name"].lower()
        category = row["Domain type"]
        org = " ".join(row["Organization name"].split())
        if state not in STATES or not HOST.fullmatch(host) or not org or not org[0].isalpha():
            continue
        if category not in {"City", "County", "Tribal"}:
            continue
        if not re.search(
            r"(^| )(city|county|town(ship)?|village|borough|government|sheriff|police|municipality|public safety|tribal)( |$)",
            org,
            re.I,
        ):
            continue
        if re.search(
            r"clerk|vot(er|ing)|elect(ion|or)|attorney|school|tax|auditor|library|fire |assessor|housing|park district|circuit court|treasurer|recorder|water |hospital|board of|register of|health|coroner|parks and",
            org,
            re.I,
        ):
            continue
        out[host] = [state, org[:120]]
    return out


def safe_url(url, domain):
    p = up.urlsplit(url)
    require(
        HOST.fullmatch(domain)
        and p.scheme == "https"
        and p.netloc in (domain, "www." + domain)
        and not p.query
        and not p.fragment
        and len(url) <= 360
        and re.fullmatch(r"/[a-zA-Z0-9._~%/-]*", p.path)
        and ".." not in up.unquote(p.path)
        and not re.search("%(?:0|2f|5c)", p.path, re.I),
        "outside civic origin",
    )
    return url


class LocalOnly(req.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def civic_fetch(domain):
    opener = req.build_opener(LocalOnly())
    last = 0

    def fetch(url):
        nonlocal last
        for _ in range(3):
            safe_url(url, domain)
            host = up.urlsplit(url).hostname
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            require(
                addresses and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses),
                "nonpublic address",
            )
            time.sleep(max(0, getattr(fetch, "delay", 1.1) + last - time.monotonic()))
            last = time.monotonic()
            try:
                return request(url, 3_000_000, 6, opener.open), url
            except HTTPError as e:
                if e.code not in (301, 302, 307, 308) or not e.headers.get("Location"):
                    raise
                dest = up.urljoin(url, e.headers["Location"])
                require(
                    up.urlsplit(url).path.rstrip("/") == up.urlsplit(dest).path.rstrip("/"),
                    "redirect path change",
                )
                url = dest
        raise ValueError("redirect loop")

    return fetch


def sitemap(content):
    if content.startswith(b"\x1f\x8b"):
        with gzip.GzipFile(fileobj=io.BytesIO(content)) as f:
            content = f.read(6_000_001)
    require(
        len(content) <= 6_000_000
        and b"<!DOCTYPE" not in content.upper()
        and b"<!ENTITY" not in content.upper(),
        "unsafe sitemap",
    )
    root = ElementTree.fromstring(content)
    kind = root.tag.split("}")[-1]
    require(kind in ("sitemapindex", "urlset"), "not sitemap")
    return kind, [(node.text or "").strip() for node in root.findall("./*/{*}loc")]


class References(HTMLParser):
    """Collect only public document references. Never persist page text or any user inputs."""

    def __init__(self):
        super().__init__()
        self.links = []
        self.label = []
        self.url = None
        self.table = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table = True
        if tag == "a":
            self.label = []
            self.url = dict(attrs).get("href")

    def handle_data(self, text):
        if self.url and len(self.label) < 30:
            self.label.append(text[:150])

    def handle_endtag(self, tag):
        if tag == "a" and self.url:
            label = " ".join(self.label)
            if (
                RED.search(label)
                or BROADER.search(label)
                or RED.search(self.url.replace("-", " "))
                or BROADER.search(self.url)
            ):
                self.links.append((self.url, rank(label)))
            self.url = None


def references(content, base, allowed, hints):
    parser = References()
    parser.feed(content.decode("utf8", "ignore"))
    urls = set()
    for link, hint in parser.links[:80]:
        try:
            url = up.urljoin(base, link).split("#")[0]
            # Civic CMS document IDs often have no descriptive path. Keep the
            # category derived from the anchor, never the anchor text itself.
            if allowed(url) and url != base:
                category = rank(url)
                if category == "other" and not SKIP.search(up.unquote(url)):
                    category = hint
                if category != "other":
                    hints[url] = category
                    urls.add(url)
        except ValueError:
            continue
    return parser.table, urls


def survey(domain, previous, today, fetch=None):
    fetch = fetch or civic_fetch(domain)
    try:
        origin = "https://www." + domain
        robot = RobotFileParser()
        try:
            try:
                txt, actual = fetch(origin + "/robots.txt")
            except socket.gaierror:
                # Some CISA entries have an apex only. Never retry a denied request on an alias.
                origin = "https://" + domain
                txt, actual = fetch(origin + "/robots.txt")
            require(len(txt) < 512000 and b"<html" not in txt.lower(), "robots response")
            origin = "https://" + up.urlsplit(actual).netloc
            robot.parse(txt.decode(errors="replace").splitlines())
        except HTTPError as e:
            if e.code != 404:
                raise
            robot.parse([])
        pace = robot.request_rate(AGENT)
        delay = max(1.1, robot.crawl_delay(AGENT) or 0, pace.seconds / pace.requests if pace else 0)
        if delay > 10:
            return dict(previous, checked=today, next=today + 90, error="CrawlDelay")

        if delay > 1.1:
            fetch.delay = delay + 0.1

        def allowed(url):
            try:
                safe_url(url, domain)
                return up.urlsplit(url).netloc == up.urlsplit(origin).netloc and robot.can_fetch(
                    AGENT, url
                )
            except ValueError:
                return False

        declared = robot.site_maps() or [origin + "/sitemap.xml"]

        # Local-government CMS templates also publish root-relative sitemap paths.
        # Resolve first, then enforce the same origin, path and robots rules.
        def local_links(items, base):
            for item in items:
                try:
                    normalized = up.urljoin(base, item)
                    if allowed(normalized):
                        yield normalized
                except ValueError:
                    continue

        todo = [
            u
            for u in local_links(declared, origin + "/")
            if re.search(r"/[^/]*sitemap[^/]*(?:\.xml(?:\.gz)?|/)$", u, re.I)
        ]
        hints = dict(previous.get("categories", {}))
        if not todo:
            raise ValueError("no permitted sitemap")
        index = previous.get("cursor", 0)
        links = set()
        scanned = 0
        partial = False
        checked_sitemap = False
        while todo and scanned < 3:
            url = todo.pop(0)
            try:
                content, actual = fetch(url)
                require(allowed(actual), "origin change")
                kind, urls = sitemap(content)
                checked_sitemap = True
            except (HTTPError, ValueError, ElementTree.ParseError) as e:
                if isinstance(e, HTTPError) and e.code != 404:
                    raise
                # A missing sitemap is common. Check the agency's public home page once.
                if scanned or not allowed(origin + "/"):
                    raise
                body, base = fetch(origin + "/")
                require(allowed(base), "origin change")
                _, found = references(body, base, allowed, hints)
                links.update(found)
                break
            scanned += 1
            urls = list(local_links(urls, actual))
            if kind == "sitemapindex":
                pages = sorted(
                    {u for u in urls if re.search(r"\.xml(\.gz)?$", u, re.I)},
                    key=lambda u: (not re.search("page|police|transport|safety", u, re.I), u),
                )
                require(pages, "empty sitemap index")
                index %= len(pages)
                todo = pages[index:] + pages[:index]
                partial = len(pages) > 3 - scanned
                index = (index + 3 - scanned) % len(pages)
            else:
                for u in urls:
                    if (
                        allowed(u)
                        and (RED.search(up.unquote(u).replace("-", " ")) or BROADER.search(u))
                        and rank(u) != "other"
                    ):
                        links.add(u)
        # Look for supporting PDF or map links from one high-confidence public page.
        # Discovery never calls a third-party target or imports these into the warning set.
        structured = {
            u: kind for u, kind in previous.get("formats", {}).items() if u in previous.get("links", {})
        }
        likely = sorted(
            u for u in links if hints.get(u, rank(u)) == "inventory" and not u.lower().endswith(".pdf")
        )
        if likely:
            target = likely[(today // 14) % len(likely)]
            try:
                body, base = fetch(target)
                require(allowed(base), "origin change")
                has_table, extra = references(body, base, allowed, hints)
                structured[target] = "table" if has_table else "page"
                links.update(extra)
            except Exception:
                structured[target] = "unread"
        # Index partitions rotate. Absence in one partition never means a closure.
        found = {u: t for u, t in previous.get("links", {}).items() if t >= today - 180}
        found.update({u: today for u in links})
        found = dict(sorted(found.items(), key=lambda x: (-x[1], x[0]))[:32])
        return dict(
            checked=today,
            success=today,
            next=today + (14 if partial or found else 90),
            links=found,
            cursor=index,
            method="sitemap" if checked_sitemap else "homepage",
            categories={u: category for u, category in hints.items() if u in found},
            formats={u: kind for u, kind in structured.items() if u in found},
        )
    except Exception as exc:
        return dict(
            previous,
            checked=today,
            next=today + (90 if getattr(exc, "code", None) in (403, 404, 410) else 28),
            error=str(getattr(exc, "code", type(exc).__name__)),
        )


def priority(directory, checks, sources, today, budget):
    with open(ROOT / "florida/jurisdictions.csv") as f:
        south = {
            normal(r["jurisdiction"]) for r in csv.DictReader(f) if r["countyReferencePoint"] in SOUTH
        } | {normal(n + " County") for n in SOUTH}
    known = {(s["state"], normal(s["jurisdiction"])) for s in sources}

    def score(host):
        st, name = directory[host]
        key = normal(name)
        tier = 0 if st == "FL" and key in south else 1 if st == "FL" else 2 if (st, key) in known else 3
        return tier, checks.get(host, {}).get("checked", 0), digest((host + "gmo").encode())

    def needs_parse(host):
        # One migration for sites rejected by the earlier XML parser. Preserve
        # all denial, crawl delay and network backoff windows.
        record = checks.get(host, {})
        return record.get("error") == "ValueError" and record.get("parser", 1) < 2

    due = sorted(
        (h for h in directory if checks.get(h, {}).get("next", 0) <= today or needs_parse(h)),
        key=lambda h: (not needs_parse(h), score(h)),
    )
    local = [h for h in due if score(h)[0] < 3]
    rest = [h for h in due if score(h)[0] == 3]
    return (local[: budget // 2] + rest + local[budget // 2 :])[:budget]


def discover(today, last, sources, budget=144, fetch=request):
    out = {}
    for key, fn in (("arcgis", arcgis), ("socrata", socrata)):
        out[key] = catalog(fn, last.get(key, {}), today, fetch)
    prior = last.get("civic", {})
    try:
        domains = agencies(fetch(DOMAINS))
        require(1000 < len(domains) < 45000, "unexpected registry")
        checks = {k: v for k, v in prior.get("checks", {}).items() if k in domains}
        selected = priority(domains, checks, sources, today, budget)
        deadline = time.monotonic() + 300

        def check(host):
            if time.monotonic() < deadline:
                return dict(survey(host, checks.get(host, {}), today), parser=2)

        attempted = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for k, v in zip(selected, pool.map(check, selected)):
                if v:
                    checks[k] = v
                    attempted += 1
        out["civic"] = dict(
            checked=today,
            success=today,
            total=len(domains),
            checks=checks,
            owners={h: domains[h] for h, v in checks.items() if v.get("links")},
            attempted=attempted,
        )
    except Exception as exc:
        out["civic"] = dict(prior, error=type(exc).__name__, checked=today, attempted=0)
        print("::warning::Retained civic search", type(exc).__name__)
    return out
