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
        and not p.path.startswith("//")
        and ".." not in up.unquote(p.path)
        and not re.search("%(?:0|1|25|2f|5c|7f)", p.path, re.I),
        "outside civic origin",
    )
    return url


class LocalOnly(req.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class CivicIssue(ValueError):
    """Only constant reason codes from the collector are exposed to the public."""


def issue(exc):
    import ssl

    if isinstance(exc, HTTPError):
        return str(exc.code)
    if isinstance(exc, CivicIssue):
        return str(exc)
    reason = getattr(exc, "reason", exc)
    if isinstance(reason, socket.gaierror):
        return "DNS"
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "Certificate"
    if isinstance(reason, ssl.SSLError):
        return "TLS"
    if isinstance(reason, TimeoutError):
        return "Timeout"
    if isinstance(reason, ConnectionRefusedError):
        return "ConnectionRefused"
    if isinstance(reason, OSError):
        return "Connection"
    if isinstance(exc, (ElementTree.ParseError, ValueError)):
        return "InvalidMarkup"
    return "RequestFailed"


# Some municipal CMSs serve /robots.txt through a directory default
# document. Restrict this exception to the policy path itself.
POLICY_PATHS = {"/robots.txt", "/robots.txt/", "/robots.txt/Default.aspx"}
MAX_POLICY = 2 * 1024**2


def _read_response(response, cap, pdf_maximum):
    """Bound both the size and elapsed time of a continuously streaming response."""
    deadline = time.monotonic() + (150 if pdf_maximum else 30)
    size = response.headers.get("Content-Length")
    if size and (not size.isascii() or not size.isdigit() or len(size) > 20):
        raise CivicIssue("IncompleteResponse")
    if size and int(size) > max(cap, pdf_maximum or 0):
        raise CivicIssue("ResponseTooLarge")
    with io.BytesIO() as stream:
        if pdf_maximum:
            # The URL suffix and server's claimed MIME type are insufficient.
            limit = min(1024, cap)
            while stream.tell() < limit:
                if time.monotonic() > deadline:
                    raise CivicIssue("Timeout")
                chunk = response.read1(limit - stream.tell())
                if not chunk:
                    break
                stream.write(chunk)
            if stream.getvalue().lstrip().startswith(b"%PDF-"):
                cap = pdf_maximum
            elif size and int(size) > cap:
                raise CivicIssue("ResponseTooLarge")
        while stream.tell() <= cap:
            if time.monotonic() > deadline:
                raise CivicIssue("Timeout")
            chunk = response.read1(min(256 * 1024, cap + 1 - stream.tell()))
            if not chunk:
                break
            stream.write(chunk)
        if stream.tell() > cap:
            raise CivicIssue("ResponseTooLarge")
        if size and int(size) != stream.tell():
            raise CivicIssue("IncompleteResponse")
        return stream.getvalue()


def civic_fetch(domain, *, check_url=safe_url, maximum=3_000_000, pdf_maximum=None):
    opener = req.build_opener(LocalOnly())
    last = 0

    def fetch(url):
        nonlocal last
        robots = up.urlsplit(url).path == "/robots.txt"
        for _ in range(4):
            check_url(url, domain)
            host = up.urlsplit(url).hostname
            addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            if not addresses or not all(
                ip.is_global and not ip.is_multicast
                for ip in (ipaddress.ip_address(a[4][0]) for a in addresses)
            ):
                raise CivicIssue("NonPublicAddress")
            time.sleep(max(0, fetch.delay + last - time.monotonic()))
            last = time.monotonic()
            try:
                # Empty robots responses can be legitimate. Never parse a truncated policy.
                cap = MAX_POLICY if robots else maximum
                request = req.Request(url, headers={"User-Agent": AGENT, "Accept-Encoding": "identity"})
                with opener.open(request, timeout=8) as response:
                    if response.status not in ((200, 204) if robots else (200,)):
                        raise CivicIssue("IncompleteResponse")
                    body = _read_response(response, cap, None if robots else pdf_maximum)
                    if re.search(
                        rb"<title[^>]*>\s*(?:Access Denied|Just a moment|Attention Required|Forbidden|Sign In|Verify you are human)",
                        body[:65536],
                        re.I,
                    ):
                        raise CivicIssue("AccessChallenge")
                    return body, url
            except HTTPError as e:
                # A failed canonical policy is not proof that the original
                # origin has no robots policy.
                if robots and e.code == 404 and up.urlsplit(url).path != "/robots.txt":
                    raise CivicIssue("InvalidRobots") from None
                if e.code not in (301, 302, 303, 307, 308) or not e.headers.get("Location"):
                    raise
                dest = up.urljoin(url, e.headers["Location"])
                target = up.urlsplit(dest)
                if (
                    robots
                    and target.scheme == "http"
                    and target.netloc == host
                    and target.path in POLICY_PATHS
                ):
                    # Upgrade a legacy policy Location before any request.
                    # Never perform HTTP or change the requested authority.
                    dest = target._replace(scheme="https").geturl()
                try:
                    check_url(dest, domain)
                except ValueError:
                    if up.urlsplit(dest).netloc in (domain, "www." + domain):
                        raise CivicIssue("UnsupportedRedirect") from None
                    raise CivicIssue("OffsiteRedirect") from None
                if robots:
                    if up.urlsplit(dest).path not in POLICY_PATHS:
                        raise CivicIssue("RobotsRedirect")
                elif not fetch.allowed(dest):
                    if up.urlsplit(dest).netloc != host:
                        raise CivicIssue("AliasRedirect")
                    raise CivicIssue("RobotsDenied")
                url = dest
        raise CivicIssue("RedirectLoop")

    fetch.allowed = lambda url: False
    fetch.delay = 1.1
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


def permitted_by(robot, url):
    from fnmatch import fnmatchcase

    path = up.unquote(up.urlsplit(url).path)
    return robot.can_fetch(AGENT, url) and not any(
        fnmatchcase(path, pattern) for pattern in robot.block_patterns
    )


def crawl_rules(origin, domain, fetch, check_url=safe_url):
    """Share robots policy, wildcard exclusions and pacing across all civic readers."""
    robots = RobotFileParser()
    try:
        txt, actual = fetch(origin + "/robots.txt")
        check_url(actual, domain)
        if (
            up.urlsplit(actual).path not in POLICY_PATHS
            or len(txt) > MAX_POLICY
            or txt.count(b"\n") > 50_000
            or b"\0" in txt
            or re.search(rb"<(?:!doctype|html|head|body)\b", txt, re.I)
        ):
            raise CivicIssue("InvalidRobots")
        origin = "https://" + up.urlsplit(actual).netloc
        robots.parse(txt.decode("utf-8-sig", errors="replace").splitlines())
    except HTTPError as exc:
        if exc.code != 404:
            raise
        # A canonical host can return a 404 after a robots redirect.
        if exc.url:
            actual = check_url(exc.url, domain)
            origin = "https://" + up.urlsplit(actual).netloc
        robots.parse([])
    # Python 3.12 interprets "*" and "$" literally in robots paths.
    # Add a conservative veto for applicable wildcard exclusions.
    entry = next((e for e in robots.entries if e.applies_to(AGENT)), robots.default_entry)
    patterns = []
    for rule in entry.rulelines if entry else ():
        path = up.unquote(rule.path)
        if not rule.allowance and ("*" in path or path.endswith("$")):
            patterns.append((path[:-1] if path.endswith("$") else path + "*").replace("?", "[?]"))
    robots.block_patterns = patterns
    pace = robots.request_rate(AGENT)
    if pace and not pace.requests:
        raise CivicIssue("CrawlDelay")
    delay = max(1.1, robots.crawl_delay(AGENT) or 0, pace.seconds / pace.requests if pace else 0)
    if delay > 20:
        raise CivicIssue("CrawlDelay")
    if hasattr(fetch, "delay"):
        fetch.delay = max(fetch.delay, delay + 0.1 if delay > 1.1 else 1.1)
    return origin, robots, delay


def registered_reader(urls):
    """Allow registered origins, exact static URLs and robots only, with per-host pacing."""
    policies = {}

    def pinned(url, host):
        origin = "https://" + host
        require(
            up.urlsplit(url).scheme == "https"
            and up.urlsplit(url).netloc == host
            and up.urlsplit(url).hostname == host
            and (url == origin + "/robots.txt" or url in urls),
            "outside registered origins",
        )
        return url

    def download(url):
        require(url in urls, "unregistered roster")
        host = up.urlsplit(url).netloc
        if host not in policies:
            fetcher = civic_fetch(host, check_url=pinned, maximum=12_000_000)
            _, policy, _ = crawl_rules("https://" + host, host, fetcher, check_url=pinned)
            fetcher.allowed = lambda target: permitted_by(policy, target)
            policies[host] = fetcher
        get = policies[host]
        require(get.allowed(url), "publisher access rules")
        content, final = get(url)
        require(final == url and content, "unexpected publisher response")
        return content

    return download


def survey(domain, previous, today, fetch=None):
    from leadcheck import page_signals

    fetch = fetch or civic_fetch(domain)
    origin = "https://www." + domain
    alias = "https://" + domain
    issues = set()
    stage = "robots"

    def policy(origin):
        return crawl_rules(origin, domain, fetch)

    try:
        try:
            origin, robot, delay = policy(origin)
        except OSError as exc:
            # Only use the registered apex if the www connection could not
            # be established. Never follow a denial or relax TLS verification.
            if isinstance(exc, HTTPError) or issue(exc) not in (
                "DNS",
                "Certificate",
                "TLS",
                "ConnectionRefused",
                "Timeout",
            ):
                raise
            issues.add("WWW" + issue(exc))
            origin, robot, delay = policy(alias)

        def permitted(url):
            return permitted_by(robot, url)

        def allowed(url):
            try:
                safe_url(url, domain)
                return up.urlsplit(url).netloc == up.urlsplit(origin).netloc and permitted(url)
            except ValueError:
                return False

        if hasattr(fetch, "allowed"):
            fetch.allowed = allowed

        # Resolve local and legacy HTTP references only as HTTPS, never fetch
        # an insecure or third-party URL.
        def normalize(item, base):
            normalized = up.urljoin(base, item)
            if normalized.startswith("http://"):
                normalized = "https://" + normalized[7:]
            return safe_url(normalized, domain)

        def local_links(items, base):
            for item in items:
                try:
                    normalized = normalize(item, base)
                    if allowed(normalized):
                        yield normalized
                except ValueError:
                    continue

        def declared_maps():
            declared = robot.site_maps() or [origin + "/sitemap.xml"]
            return [
                u
                for u in local_links(declared, origin + "/")
                if re.search(r"/[^/]*sitemap[^/]*(?:\.xml(?:\.gz)?|/)$", u, re.I)
            ][:16]

        # A sitemap explicitly hosted on the other registered alias requires
        # that host's own policy as well. Never switch after a denial.
        todo = declared_maps()
        if not todo and robot.site_maps() and allowed(origin + "/"):
            for entry in robot.site_maps()[:16]:
                try:
                    target = normalize(entry, origin + "/")
                except ValueError:
                    continue
                alternative = "https://" + up.urlsplit(target).netloc
                if (
                    alternative != origin
                    and permitted(target)
                    and re.search(r"/[^/]*sitemap[^/]*\.xml(?:\.gz)?$", target, re.I)
                ):
                    origin, robot, delay = policy(alternative)
                    todo = [target] if allowed(target) else declared_maps()
                    break

        hints = dict(previous.get("categories", {}))
        index = previous.get("cursor", 0)
        links = set()
        scanned = 0
        partial = False
        checked_sitemap = False
        stage = "sitemap"
        # A slow host gets at most the index and one page at its requested pace.
        page_budget = 2 if delay > 10 else 3
        while todo and scanned < page_budget:
            url = todo.pop(0)
            try:
                content, actual = fetch(url)
                if not allowed(actual):
                    raise CivicIssue("AliasRedirect")
                kind, urls = sitemap(content)
            except (HTTPError, ValueError, ElementTree.ParseError, gzip.BadGzipFile, EOFError) as exc:
                if isinstance(exc, HTTPError) and exc.code != 404:
                    raise
                issues.add(issue(exc))
                partial = True
                if isinstance(exc, CivicIssue) and str(exc) in ("RobotsDenied", "AccessChallenge"):
                    raise
                if (
                    isinstance(exc, CivicIssue)
                    and str(exc) == "AliasRedirect"
                    and scanned == 0
                    and allowed(origin + "/")
                ):
                    alternative = alias if origin != alias else "https://www." + domain
                    stage = "robots"
                    canonical, rules, wait = policy(alternative)
                    if canonical == alternative:
                        origin, robot, delay = canonical, rules, wait
                        page_budget = 2 if delay > 10 else 3
                        todo = declared_maps()
                        stage = "sitemap"
                        scanned += 1
                        continue
                scanned += 1
                continue
            scanned += 1
            urls = list(local_links(urls, actual))
            if kind == "sitemapindex":
                pages = sorted(
                    {u for u in urls if re.search(r"\.xml(\.gz)?$", u, re.I)},
                    key=lambda u: (not re.search("page|police|transport|safety", u, re.I), u),
                )
                if not pages:
                    issues.add("NoLocalPartitions")
                    break
                index %= len(pages)
                todo = pages[index:] + pages[:index]
                partial = partial or len(pages) > page_budget - scanned
                index = (index + page_budget - scanned) % len(pages)
            else:
                if not urls:
                    issues.add("NoLocalLinks")
                    continue
                checked_sitemap = True
                for u in urls:
                    if (RED.search(up.unquote(u).replace("-", " ")) or BROADER.search(u)) and rank(
                        u
                    ) != "other":
                        links.add(u)

        if not checked_sitemap:
            # A missing or unusable sitemap does not preclude checking a
            # permitted public home page. Count this as a limited check.
            if not allowed(origin + "/"):
                raise CivicIssue("RobotsDenied")
            if not scanned:
                issues.add("NoLocalSitemap")
            stage = "homepage"
            try:
                body, base = fetch(origin + "/")
            except CivicIssue as exc:
                if str(exc) != "AliasRedirect" or "AliasRedirect" in issues:
                    raise
                alternate = alias if origin != alias else "https://www." + domain
                stage = "robots"
                origin, robot, delay = policy(alternate)
                if origin != alternate or not allowed(origin + "/"):
                    raise CivicIssue("RobotsDenied")
                stage = "homepage"
                body, base = fetch(origin + "/")
            if not allowed(base):
                raise CivicIssue("AliasRedirect")
            if not re.search(rb"<a\s", body, re.I) or re.search(
                rb"<title[^>]*>\s*(?:Access Denied|Just a moment|Attention Required|Forbidden|Error|Not Found|404|Please Wait|Sign In)",
                body,
                re.I,
            ):
                raise CivicIssue("NoUsableHomepage")
            _, found = references(body, base, allowed, hints)
            links.update(found)
            partial = True
        # Check one promising page, storing only its structural signals.
        structured = dict(previous.get("formats", {}))
        signals = dict(previous.get("signals", {}))
        # A sitemap index rotates through partitions. A retained URL can be
        # checked independently even if this partition omits it. Respect the
        # current policy and never renew a URL merely because it is cached.
        prior_links = {u for u, t in previous.get("links", {}).items() if t >= today - 180}
        visits = previous.get("inspected", {})
        likely = sorted(
            (
                u
                for u in links | prior_links
                if hints.get(u, rank(u)) == "inventory"
                and not u.lower().endswith(".pdf")
                and allowed(u)
            ),
            key=lambda u: (visits.get(u, 0), u),
        )
        inspected = dict(visits)
        if likely and delay <= 10:
            target = likely[0]
            inspected[target] = today
            try:
                body, base = fetch(target)
                if not allowed(base):
                    raise CivicIssue("AliasRedirect")
                has_table, extra = references(body, base, allowed, hints)
                signals[target] = page_signals(body)
                if signals[target]["red"]:
                    links.add(target)
                structured[target] = "table" if has_table else "page"
                links.update(extra)
            except Exception as exc:
                issues.add("Page" + issue(exc))
                structured[target] = "unread"
                signals.pop(target, None)
        # Index partitions rotate. Absence in one partition never means a closure.
        found = {u: t for u, t in previous.get("links", {}).items() if t >= today - 180}
        found.update({u: today for u in links})
        found = dict(sorted(found.items(), key=lambda x: (-x[1], x[0]))[:32])
        return dict(
            checked=today,
            success=today,
            next=today
            + (
                90
                if issues & {"Page401", "Page403", "Page429", "Page451", "PageAccessChallenge"}
                else 14
                if partial or found
                else 90
            ),
            links=found,
            cursor=index,
            method="sitemap" if checked_sitemap else "homepage",
            issues=sorted(issues),
            categories={u: category for u, category in hints.items() if u in found},
            formats={u: kind for u, kind in structured.items() if u in found},
            signals={u: value for u, value in signals.items() if u in found},
            inspected={u: value for u, value in inspected.items() if u in found},
        )
    except Exception as exc:
        error = issue(exc)
        wait = 28
        if error in (
            "401",
            "403",
            "404",
            "410",
            "451",
            "RobotsDenied",
            "AccessChallenge",
            "CrawlDelay",
            "NonPublicAddress",
        ):
            wait = 90
        elif error in ("Connection", "Timeout", "ConnectionRefused", "500", "502", "503", "504"):
            wait = 7
        return dict(
            previous,
            checked=today,
            next=today + wait,
            error=error,
            failedAt=stage,
            issues=sorted(issues),
        )


CIVIC_PARSER = 3


def migration(check):
    """One parser upgrade pass. Do not retry denials, delays or missing DNS."""
    if check.get("parser", 1) >= CIVIC_PARSER:
        # One follow-up for links skipped during partition rotation in v3.
        # An unread page, a challenge, or a blocked site keeps its retry time.
        return (
            "inspected" not in check
            and not check.get("error")
            and not check.get("issues")
            and not check.get("signals")
            and any(t in ("page", "table") for t in check.get("formats", {}).values())
        )
    if "error" in check:
        return check["error"] in ("ValueError", "URLError")
    return bool(check.get("formats")) and not check.get("signals")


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

    # Finish a bounded migration before rotating to new domains, so that the
    # pre/post diagnostic counts describe the same government website cohort.
    upgrade = [h for h in checks if h in directory and migration(checks[h])]
    if upgrade:
        return sorted(upgrade, key=score)[:budget]

    due = sorted((h for h in directory if checks.get(h, {}).get("next", 0) <= today), key=score)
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
        previous_errors = {host: v["error"] for host, v in checks.items() if v.get("error")}
        deadline = time.monotonic() + 300

        def check(host):
            if time.monotonic() < deadline:
                return dict(survey(host, checks.get(host, {}), today), parser=CIVIC_PARSER)

        scanned = set()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            for k, v in zip(selected, pool.map(check, selected)):
                if v:
                    checks[k] = v
                    scanned.add(k)
        out["civic"] = dict(
            checked=today,
            success=today,
            total=len(domains),
            checks=checks,
            owners={h: domains[h] for h, v in checks.items() if v.get("links")},
            attempted=len(scanned),
            scanned=sorted(scanned),
            previousErrors=previous_errors,
            recovered=sorted(h for h in scanned & previous_errors.keys() if "error" not in checks[h]),
        )
    except Exception as exc:
        out["civic"] = dict(
            prior,
            error=type(exc).__name__,
            checked=today,
            attempted=0,
            scanned=[],
            recovered=[],
            previousErrors={},
        )
        print("::warning::Retained civic search", type(exc).__name__)
    return out
