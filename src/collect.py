"""Read-only, paged collection. Only the reviewed public field projection is fetched."""

import http.client
import json
import math
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict

import citydata
import statutes
from common import MIB, PROJECT, canonical, check, e7, sha, whole

HOSTS = {}
TRANSIENT_HTTP = (408, 500, 502, 503, 504)
TRANSPORT_ERRORS = frozenset({"connection failure", *(f"HTTP {code}" for code in TRANSIENT_HTTP)})


class Changed(ValueError):
    pass


class ServiceError(ValueError):
    def __init__(self, code):
        # Keep responses, request parameters and arbitrary provider text out of diagnostics.
        self.code = code if type(code) is int and 100 <= code < 1000 else 0
        super().__init__("service error")


class HTTPS(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        old = urllib.parse.urlsplit(req.full_url)
        allowed = {old.hostname}
        if old.hostname == "github.com":
            allowed.update({"release-assets.githubusercontent.com", "objects.githubusercontent.com"})
        check(
            u.scheme == "https" and u.hostname in allowed and not u.username and u.port in (None, 443),
            "unexpected origin",
        )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, params=None, limit=20 * MIB, delay=0.65):
    u = urllib.parse.urlsplit(url)
    check(
        u.scheme == "https" and u.hostname and not u.username and u.port in (None, 443),
        "expected HTTPS",
    )
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"GMO-school-roads/1 (+https://github.com/{PROJECT})",
            "Accept-Encoding": "identity",
        },
    )
    opener = urllib.request.build_opener(HTTPS())
    for attempt in range(3):
        time.sleep(max(0, HOSTS.get(u.hostname, 0) + delay - time.monotonic()))
        try:
            with opener.open(req, timeout=35) as response:
                check(response.status == 200, "partial HTTP response")
                raw = response.read(limit + 1)
                size = response.headers.get("Content-Length")
                # A bounded read may return early without raising IncompleteRead. Only an
                # advertised, in-budget short body is a transport failure. Do not retry oversized
                # data, malformed lengths or a completed payload that fails content validation.
                expected = int(size) if size else len(raw)
                if len(raw) < expected <= limit:
                    raise ConnectionError("truncated stream")
                check(0 < len(raw) <= limit and expected == len(raw), "download length mismatch")
                return raw
        except urllib.error.HTTPError as err:
            # Respect a server's stop or Retry-After signal. Try again on the next scheduled pass.
            if (
                err.code not in TRANSIENT_HTTP
                or (err.headers or {}).get("Retry-After")
                or attempt == 2
            ):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException):
            if attempt == 2:
                raise
        finally:
            HOSTS[u.hostname] = time.monotonic()
        time.sleep(2 ** (attempt + 1))


def request(url, *, document_limit=None, **params):
    if document_limit is not None:
        check(not params, "unexpected document parameters")
        return get(url, limit=document_limit, delay=2.0)
    for attempt in range(3):
        # Leave space between ArcGIS service requests, including requests for adjacent pages.
        data = json.loads(get(url, {**params, "f": "json"}, delay=2.0))
        check(isinstance(data, dict), "invalid service response")
        if "error" not in data:
            return data
        msg = data["error"] if isinstance(data["error"], dict) else {}
        code = msg.get("code")
        # Some public layers report a transient Invalid URL while the item is republished.
        # Wait before another read. Stop on access or rate restrictions.
        transient = code in (408, 500, 502, 503, 504) or (
            code == 400 and msg.get("message") == "Invalid URL"
        )
        if attempt == 2 or not transient or "retryAfter" in msg:
            err = ServiceError(code)
            err.retry_after = msg.get("retryAfter")
            raise err
        time.sleep((15, 45)[attempt])
    raise ServiceError(0)


def signature(metadata, names):
    """Domain changes can reverse coded meaning even when names/types stay identical."""
    indexed = {f["name"]: f for f in metadata["fields"]}
    if not set(names).issubset(indexed):
        raise Changed("field removed")
    result = {}
    for name in sorted(names):
        f = indexed[name]
        result[name] = [f["type"], sha(canonical(f.get("domain"))) if f.get("domain") else ""]
    return {
        "geometry": metadata["geometryType"],
        "fields": result,
        "subtypes": sha(canonical(metadata.get("types") or [])),
    }


def identity(value):
    if type(value) is float and value.is_integer():
        value = int(value)
    check(type(value) in (int, str), "invalid observation key")
    ident = str(value).strip().lower().strip("{}")
    check(ident and len(ident) <= 128, "empty observation key")
    return ident


def normalized(feature, spec):
    attrs = feature["attributes"]
    info = {k: attrs[k] for k in sorted(spec["include"])}
    geom = feature.get("geometry")
    points = []
    if geom:
        if spec["signature"]["geometry"] == "esriGeometryPoint":
            points = [[e7(geom["x"], geom["y"])]]
        elif spec["signature"]["geometry"] == "esriGeometryMultipoint":
            points = [[e7(pt[0], pt[1]) for pt in geom["points"]]]
        else:
            check("paths" in geom, "unexpected shape")
            for path in geom["paths"]:
                points.append([e7(pt[0], pt[1]) for pt in path])
    check(sum(map(len, points)) < 100000, "observation size")
    return identity(attrs[spec["key"]]), {"fields": info, "paths": points}


def guard(records, spec):
    """Bind each cited sign to all other signs on that block, including future additions."""
    if spec.get("key_by_content"):
        # Some GIS services replace object IDs on every synchronization.
        stable = {fingerprint(record): record for record in records.values()}
        check(len(stable) == len(records), "ambiguous content key")
        records = stable
    field = spec.get("guard_field")
    if field:
        groups = {}
        check(field in spec["include"], "missing group field")
        for ident, record in records.items():
            value = record["fields"][field]
            if value:
                groups.setdefault(value, []).append((ident, fingerprint(record)))
        hashes = {k: sha(canonical(sorted(items))) for k, items in groups.items()}
        for record in records.values():
            value = record["fields"][field]
            if value:
                record["context"] = hashes[value]
    if "neighborhood_metres" in spec:
        # A new competing asset close to either endpoint merits review as well.
        radius = whole(spec["neighborhood_metres"], 10, 250)
        check(spec["signature"]["geometry"] == "esriGeometryPoint", "expected point inventory")
        grid = defaultdict(list)
        points = {}
        step = math.ceil(radius / 0.011)
        for ident, record in records.items():
            [[(y, x)]] = record["paths"]
            check(abs(y) <= 720000000, "latitude outside context bounds")
            a, b = y // step, x // (step * 4)
            points[ident] = (a, b, y, x)
            grid[a, b].append((y, x, ident, fingerprint(record)))
        for ident, (a, b, y, x) in points.items():
            c = math.cos(math.radians(y / 1e7))
            peers = []
            for i in (a - 1, a, a + 1):
                for j in (b - 1, b, b + 1):
                    for yy, xx, other, digest in grid.get((i, j), ()):
                        if other != ident and 0.011119508 * math.hypot(yy - y, (xx - x) * c) <= radius:
                            peers.append((other, digest))
            records[ident]["nearby"] = sha(canonical(sorted(peers)))
    return records


def query(spec, fetch=request):
    """A failing count, duplicate ID, changed schema or truncated page invalidates the feed."""
    if spec.get("adapter") == "nyc-open-data":
        return citydata.query(spec, lambda url, limit: fetch(url, document_limit=limit))
    if "adapter" in spec:
        return statutes.query(spec, lambda url, limit: fetch(url, document_limit=limit))
    url = spec["endpoint"]
    meta = fetch(url)
    fields = sorted(set(spec["include"] + [spec["oid"], spec["key"]]))
    if signature(meta, fields) != spec["signature"]:
        raise Changed("schema changed")
    url += "/query"
    where = spec.get("where", "1=1")
    size = min(1000, int(meta["maxRecordCount"]))
    check(size > 0, "unavailable service")

    def count():
        return whole(
            fetch(url, where=where, returnCountOnly="true")["count"], spec["minimum"], spec["maximum"]
        )

    total = count()
    result, last_oid, offset = {}, -1, 0
    while offset < total:
        n = min(size, total - offset)
        ordered = meta.get("advancedQueryCapabilities", {}).get("supportsOrderBy", True)
        check(ordered or size >= total, "cannot safely page unordered feed")
        paging = (
            dict(orderByFields=spec["oid"] + " ASC", resultOffset=offset, resultRecordCount=n)
            if ordered
            else {}
        )
        page = fetch(
            url, where=where, returnGeometry="true", outSR=4326, outFields=",".join(fields), **paging
        )
        if not ordered:
            page["features"].sort(key=lambda item: item["attributes"][spec["oid"]])
        if page.get("spatialReference", {}).get("wkid") != 4326:
            raise Changed("coordinate system changed")
        check(len(page["features"]) == n, "incomplete page")
        for feature in page["features"]:
            oid = feature["attributes"][spec["oid"]]
            check(type(oid) is int and oid > last_oid, "page order")
            last_oid = oid
            ident, obj = normalized(feature, spec)
            check(ident not in result, "duplicate observation")
            result[ident] = obj
        offset += n
        check(not page.get("exceededTransferLimit") or offset < total, "unread final page")
    check(count() == total == len(result), "unstable count")
    return guard(result, spec), sha(canonical(sorted([f["name"], f["type"]] for f in meta["fields"])))


def fingerprint(observation):
    return sha(canonical(observation))


def inspect_feed(spec, prior, today, fetch=request):
    records, layout = query(spec, fetch)
    n = len(records)
    if prior.get("count"):
        check(0.8 <= n / prior["count"] <= 1.3, "abrupt inventory change")
    hits = {k: fingerprint(v) for k, v in records.items()}
    return records, dict(
        success=today,
        checked=today,
        count=n,
        digest=sha(canonical(hits)),
        layout=layout,
        extra_schema=layout != spec["layout"],
    )


def problem(exc):
    if isinstance(exc, ServiceError):
        return "service error " + str(exc.code) if exc.code else "service error"
    if isinstance(exc, Changed):
        return "schema change"
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP " + str(exc.code)
    if isinstance(
        exc, (TimeoutError, ConnectionError, urllib.error.URLError, ssl.SSLError, http.client.IncompleteRead)
    ):
        return "connection failure"
    return "invalid response"


DISCOVERY_VERSION = 3
CATALOG_QUERIES = (
    '("school speed camera" OR "school zone camera" OR "school speed enforcement" OR "school safety camera")',
    '("school zone" OR "school safety") AND ("photo enforcement" OR "speed detection" OR "speed monitoring")',
    '("school zone" OR "school speed") AND (ordinance OR crosswalk OR signals OR "variable speed" OR approach)',
    '"school zones" AND (Florida OR Broward OR Miami OR Palm OR Jacksonville)',
    '("school speed" OR "school beacon" OR "school flasher" OR "school flashers")',
    '"school zones" AND (street OR transportation OR speed)',
    '("school crossing" OR "school zone") AND ("Miami-Dade" OR Broward OR Florida OR FDOT)',
    '("school speed zone" OR "school slow zone" OR "school sign" OR "school speed limit")',
    '("school zone" OR "school crossing" OR "speed limit") AND (Delaware OR Hawaii OR Maine OR Mississippi OR "West Virginia")',
    '("school_zone" OR "schoolzone" OR "schoolzones" OR "flashing beacons") AND (road OR traffic OR speed OR school)',
)


def discover(fetch=request):
    """Search a bounded number of pages. Leads never confer publication rights or enter the road set."""
    hits = {}
    for expr in CATALOG_QUERIES:
        start = 1
        for _ in range(2):
            doc = fetch(
                "https://www.arcgis.com/sharing/rest/search",
                q=f'({expr}) AND type:"Feature Service" AND access:public',
                num=100,
                start=start,
                sortField="modified",
                sortOrder="desc",
            )
            check(type(doc["results"]) is list and len(doc["results"]) <= 100, "catalog page")
            for row in doc["results"]:
                item = row["id"]
                if len(item) == 32 and all(c in "0123456789abcdef" for c in item):
                    # Store public catalog IDs and change dates, no publisher profiles.
                    stamp = whole(row["modified"], 1, 10**15)
                    hits[item] = max(hits.get(item, 0), stamp)
            following = doc.get("nextStart", -1)
            if following in (-1, 0):
                break
            check(
                following == start + len(doc["results"]) and following > start,
                "invalid catalog pagination",
            )
            start = following
    check(hits, "empty discovery")
    return hits


def allowed(status, today):
    return today >= status.get("retry_day", 0)


def failure(prior, exc, today):
    """One scheduled probe after a denial, never an immediate retry."""
    from email.utils import parsedate_to_datetime

    error = problem(exc)
    out = {k: v for k, v in prior.items() if k not in ("retry_day", "denials")}
    out.update(checked=today, error=error)
    if error in ("HTTP 403", "service error 403", "HTTP 429", "service error 429"):
        n = min(4, prior.get("denials", 0) + 1)
        out.update(denials=n, retry_day=today + (1, 2, 4, 7)[n - 1])
    value = getattr(exc, "retry_after", None)
    if isinstance(exc, urllib.error.HTTPError):
        value = (exc.headers or {}).get("Retry-After")
    if value is not None:
        try:
            if str(value).strip().isdigit():
                deadline = time.time() + int(value)
            else:
                date = parsedate_to_datetime(str(value))
                if date.tzinfo is None:
                    return out
                deadline = date.timestamp()
            out["retry_day"] = max(out.get("retry_day", today + 1), math.ceil(deadline / 86400))
        except (ValueError, TypeError, OverflowError, OSError):
            pass
    return out
