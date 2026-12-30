"""Read-only catalog checks. No rows from this module are installations or source approvals."""

import datetime as dt
import json
import re
import time
import urllib.parse as up
import urllib.request as req
from urllib.error import HTTPError

import discover
import geography
from redline import FIPS, ROOT, day, digest, encode, require

COUNTIES = "cb_2025_us_county_500k.zip"
FIPS_STATE = {v: k for k, v in FIPS.items()} | {
    "60": "AS",
    "66": "GU",
    "69": "MP",
    "72": "PR",
    "78": "VI",
}
ARC_LINK = "https://www.arcgis.com/home/item.html?id="
ITEM = "https://www.arcgis.com/sharing/rest/content/items/"
SERVICE = re.compile(
    r"(https://services[0-9]{0,2}\.arcgis\.com/[a-zA-Z0-9]{16}/arcgis/rest/services/"
    r"[a-zA-Z0-9_().-]{1,200}/FeatureServer)(?:/([0-9]{1,6}))?/?",
    re.I,
)
SOC = re.compile(r"([a-z0-9-]+(?:\.[a-z0-9-]+)+)/([a-z0-9]{4}-[a-z0-9]{4})")
SECONDARY = re.compile(
    r"\b(pilot|propos\w*|recommend\w*|assess\w*|test|project|school|overlap|walk\w*|"
    r"analysis|summar\w*|charges|routes|research|correlation|relationship|potential|planned)\b",
    re.I,
)
RESTRICTED = re.compile(
    r"all rights reserved|non[- ]?commercial|not for (?:commercial|redistribution|distribution)|"
    r"may not (?:be )?(?:redistribut|distribut|copied|reproduc)|prior written (?:approval|permission)",
    re.I,
)


class NoRedirect(req.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


# A single fixed public geometry request. No arbitrary queries, attribute requests,
# page traversal or foreign hosts. Results are discarded after aggregate comparison.
POINT_QUERY = "/query?where=1%3D1&outSR=4326&returnGeometry=true&resultRecordCount=2000&f=json"


def point_request(url):
    if not url.endswith(POINT_QUERY):
        return False
    match = SERVICE.fullmatch(url.removesuffix(POINT_QUERY))
    return bool(match and match[2] and "/../" not in url and "/./" not in url)


def compare_points(data, reference):
    import math

    from redline import distance

    require(
        data.get("geometryType") == "esriGeometryPoint"
        and data.get("spatialReference", {}).get("wkid") == 4326
        and not data.get("exceededTransferLimit")
        and 0 < len(data["features"]) < 2000,
        "incomplete geometry",
    )
    cells = {}
    for ref in reference:
        cells.setdefault((int(ref["lat"] * 100), int(ref["lon"] * 100)), []).append(ref)
    near = 0
    for f in data["features"]:
        g = f["geometry"]
        x, y = g["x"], g["y"]
        require(
            all(type(v) in (float, int) and math.isfinite(v) for v in (x, y))
            and -180 <= x <= 180
            and -90 <= y <= 90,
            "invalid point",
        )
        focus = {"lon": x, "lat": y}
        i, j = int(y * 100), int(x * 100)
        near += any(
            distance(focus, ref) < 40
            for a in (i - 1, i, i + 1)
            for b in (j - 1, j, j + 1)
            for ref in cells.get((a, b), ())
        )
    return dict(comparedRows=len(data["features"]), nearKnown=near)


def compare_service(result, raw, get, reference):
    # Only anonymous public inventories with an unambiguous location schema.
    # Counts cannot establish equivalence, enforcement or redistribution rights.
    if result["status"] != "review" or not reference or raw.get("licenseInfo"):
        return result
    match = SERVICE.fullmatch(raw.get("url", ""))
    if not match:
        return result
    root, number = match.groups()
    body = json.loads(get(root + "/layers?f=json"))
    layers = [r for r in body["layers"] if number is None or str(r["id"]) == number]
    if len(layers) != 1:
        return result
    layer = layers[0]
    fields = {f["name"].lower() for f in layer["fields"]}
    name = layer.get("name", "").replace("_", " ")
    if (
        not discover.RED.search(name)
        or not re.search(r"camera", name, re.I)
        or not fields.intersection({"intersection", "street", "first_approach", "crossstreet"})
        or not fields.intersection({"first_approach", "direction", "bearing", "approach"})
        or re.search(
            r"plate|victim|incident|offender|citation|driver|license|speed|crash|ticket|person|violation|collision",
            " ".join([name, *fields]),
            re.I,
        )
        or layer.get("copyrightText")
        or "Query" not in layer.get("capabilities", "").split(",")
    ):
        return result
    url = root + "/" + str(layer["id"]) + POINT_QUERY
    require(point_request(url), "unsupported layer")
    payload = json.loads(get(url))
    if hold := restricted(result, payload):
        return hold
    return dict(result, **compare_points(payload, reference.get(result["state"], [])))


def fetch_public(url):
    # Only the catalog, pinned boundaries, hosted metadata and the fixed point check.
    allowed = (
        point_request(url)
        or url.startswith(discover.ARC + "?")
        or url.startswith(discover.SO + "?")
        or url == geography.BASE + COUNTIES
        or re.fullmatch(re.escape(ITEM) + r"[a-f0-9]{32}/data\?f=json", url)
        or url.endswith("/layers?f=json")
        and SERVICE.fullmatch(url.removesuffix("/layers?f=json"))
    )
    require(allowed, "outside catalog")
    return discover.request(
        url, 13_000_000 if url.endswith(".zip") else 3_000_000, 14, req.build_opener(NoRedirect()).open
    )


def targets(discovery):
    for name in ("arcgis", "socrata"):
        for key, desc in discovery.get(name, {}).get("catalog", {}).items():
            if not isinstance(desc, list) or len(desc) != 3 or desc[1] != "inventory":
                continue
            if name == "arcgis" and re.fullmatch("[0-9a-f]{32}", key):
                yield ARC_LINK + key, (name, key, desc)
            elif name == "socrata" and (found := SOC.fullmatch(key)):
                yield f"https://{found[1]}/d/{found[2]}", (name, key, desc)


def batches(tasks, get):
    # Ask both catalogs by ID in small batches. Do not publish titles, publisher
    # accounts, page text or contact details. Recheck IDs against the requested set.
    for origin in ("arcgis", "socrata"):
        keys = [key for name, key, _ in tasks.values() if name == origin]
        for i in range(0, len(keys), 25):
            wanted = keys[i : i + 25]
            if origin == "arcgis":
                query = up.urlencode(dict(q=" OR ".join("id:" + k for k in wanted), f="json", num=100))
                url = discover.ARC + "?" + query
            else:
                query = up.urlencode(dict(ids=",".join(k.split("/")[1] for k in wanted), limit=100))
                url = discover.SO + "?" + query
            try:
                data = json.loads(get(url))
                for raw in data["results"]:
                    if origin == "arcgis":
                        key = raw["id"]
                    else:
                        key = raw["metadata"]["domain"] + "/" + raw["resource"]["id"]
                    if key in wanted:
                        yield key, raw
            except Exception:
                continue  # Missing receipts stay unavailable, never treated as withdrawals.


def center(extent):
    try:
        (a, b), (c, d) = extent
        if -180 <= a <= c <= 180 and -90 <= b <= d <= 90 and c - a <= 8 and d - b <= 8:
            return ((a + c) / 2, (b + d) / 2)
    except (TypeError, ValueError):
        pass
    return None


def counties(items, get):
    points = {k: v for k, r in items.items() if (v := center(r.get("extent")))}
    if not points:
        return {}
    try:
        raw = get(geography.BASE + COUNTIES)
        require(
            digest(raw) == json.loads((ROOT / "boundaries.json").read_text())[COUNTIES], "boundary drift"
        )
        return geography.matches(points, raw)
    except Exception:
        return None


def canonical(url):
    # Comparing a URL is independent from authority to fetch it. ArcGIS organization
    # pages can present the same portal item as the public catalog.
    if not isinstance(url, str) or not url.startswith("https://"):
        return ""
    try:
        ref = up.urlsplit(url)
    except ValueError:
        return ""
    if re.fullmatch(r"(?:[a-z0-9-]+\.)*arcgis\.com", ref.netloc, re.I):
        ids = []
        if ref.path.lower().rstrip("/") in ("/home/item.html", "/apps/mapviewer/index.html"):
            values = up.parse_qs(ref.query)
            ids = values.get("id", []) + values.get("webmap", [])
        elif matched := re.fullmatch(r"/sharing/rest/content/items/([a-fA-F0-9]{32})/?", ref.path):
            ids = [matched[1]]
        if len(ids) == 1 and re.fullmatch(r"[a-fA-F0-9]{32}", ids[0]):
            return "item:" + ids[0].lower()
    return "" if ref.query or ref.fragment else url.rstrip("/").casefold()


def restricted(doc, data):
    if data.get("error", {}).get("code") in (401, 403, 498, 499):
        return decision(
            doc,
            "restricted",
            "Access requires permission or credentials. No authenticated request made.",
            90,
        )


def flags(doc, fields):
    if not fields:
        return
    names = " ".join(re.sub("[^a-z0-9]", "", str(k).lower()) for k in fields)
    doc["directionField"] = bool(re.search(r"direction|approach|heading|bearing|\bdir\b", names))
    doc["statusField"] = bool(re.search(r"active|status|retire|decommiss|activation|inservice", names))


def stamp(value):
    if isinstance(value, int):
        return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc).date().isoformat()
    return dt.date.fromisoformat(value[:10]).isoformat()


def decision(doc, status, reason, interval=21):
    return dict(doc, status=status, reason=reason, next=doc["checked"] + interval)


def finish(doc):
    if doc["rights"] == "restriction signal":
        return decision(doc, "restricted", "Possible reuse restriction. Review original terms.", 90)
    if doc["shape"] == "nonpoint":
        return decision(doc, "nonpoint", "No point geometry in this service schema.")
    if doc["checked"] - day(doc.get("edited", doc["modified"])) > 730:
        return decision(
            doc, "stale", "Last available edit is over two years old. Seek current status.", 60
        )
    if doc["shape"] != "point":
        return decision(doc, "secondary", "No verified structured point layer.")
    if not doc["state"]:
        return decision(doc, "geography", "Point schema found. US location requires review.")
    return decision(
        doc, "review", "Point schema found. Check authority, active scope, rights and locations.", 14
    )


def socrata(doc, raw, known):
    r, m = raw["resource"], raw["metadata"]
    domain = m["domain"]
    doc["modified"] = stamp(r["updatedAt"])
    doc["rights"] = "terms supplied" if m.get("license") else "not supplied"
    if domain.endswith(".gov"):
        doc["publisher"] = "official domain"
    fields = r.get("columns_field_name", [])
    flags(doc, fields)
    if set(r.get("columns_datatype", [])) & {"Point", "Location"}:
        doc["shape"] = "point"
    own = canonical(f"https://{domain}/d/" + r["id"])
    if own in known:
        doc["state"] = known[own]
        return decision(doc, "known", "Dataset URL already in the reviewed source register.")
    for k in r.get("parent_fxf", []):
        parent = canonical(f"https://{domain}/d/" + k)
        if parent in known:
            doc["state"] = known[parent]
            return decision(doc, "duplicate", "View of an already registered dataset.")
    if r["type"] != "dataset" or discover.rank(r["name"]) != "inventory":
        return decision(doc, "secondary", "Map, derived view or changed scope.")
    return finish(doc)


def webmap(doc, key, get, known, inventory):
    # Read only the references from a public map configuration. Never follow its URLs.
    data = json.loads(get(ITEM + key + "/data?f=json"))
    if hold := restricted(doc, data):
        return hold
    layers = data["operationalLayers"]
    require(isinstance(layers, list) and len(layers) <= 500, "map scope")

    def key_of(layer):
        return (
            canonical(layer.get("url")) in known
            or ("item:" + str(layer.get("itemId", "")).lower()) in known
        )

    reds = [
        layer for layer in layers if discover.RED.search(str(layer.get("title", "")).replace("_", " "))
    ]
    mixed = bool(reds and any(re.search("speed", str(layer.get("title", "")), re.I) for layer in layers))
    doc["mixed"] = mixed
    if reds and all(key_of(layer) for layer in reds):
        return decision(
            doc, "known", "Named red-light layer already registered. Other map layers excluded."
        )
    if mixed:
        return decision(
            doc,
            "mixed",
            "Red-light and speed layers coexist. Review the red-light layer separately.",
            14,
        )
    if layers and all(key_of(layer) or layer.get("itemId") in inventory for layer in layers):
        return decision(
            doc, "duplicate", "Map refers only to registered endpoints or separate catalog leads."
        )
    return decision(doc, "secondary", "Map presentation. Locate and verify the original dataset.")


def inspect_layers(doc, url, get, known):
    match = SERVICE.fullmatch(url)
    if not match or "/../" in url or "/./" in url:
        return decision(doc, "secondary", "External or unsupported service. No external URL fetched.")
    root, number = match.groups()
    response = json.loads(get(root + "/layers?f=json"))
    if hold := restricted(doc, response):
        return hold
    if not response["layers"] and response.get("tables"):
        doc["shape"] = "nonpoint"
        return decision(doc, "nonpoint", "Table-only service. No point layer to verify.")
    layers = [v for v in response["layers"] if number is None or str(v["id"]) == number]
    require(0 < len(layers) <= 200, "unknown service schema")
    layer_urls = [canonical(root + "/" + str(v["id"])) for v in layers]
    if all(k in known for k in layer_urls):
        doc["state"] = known[layer_urls[0]]
        return decision(doc, "known", "All service layers already registered.")
    point = [v for v in layers if v.get("geometryType") == "esriGeometryPoint"]
    doc["pointLayers"] = len(point)
    if not point:
        if all(v.get("geometryType") for v in layers):
            doc["shape"] = "nonpoint"
        return finish(doc)
    doc["shape"] = "point"
    flags(doc, [f["name"] for v in point for f in v["fields"]])
    edits = [v.get("editingInfo", {}).get("dataLastEditDate") for v in point]
    if all(isinstance(t, int) and t > 0 for t in edits):
        doc["edited"] = stamp(max(edits))
    names = " ".join(str(layer.get("name", "")).replace("_", " ") for layer in layers)
    if discover.RED.search(names) and re.search("speed", names, re.I):
        doc["mixed"] = True
        return decision(
            doc,
            "mixed",
            "Layer names include speed and red-light data. Isolate the enforcement scope.",
            14,
        )
    if len(layers) > 1:
        return decision(
            doc, "secondary", "Multiple layers. Isolate the enforcement layer and verify its scope."
        )
    return finish(doc)


def arcgis(doc, key, raw, get, known, inventory, geo):
    require(raw["access"] == "public", "unavailable item")
    doc["modified"] = stamp(raw["modified"])
    if raw.get("contentStatus") == "public_authoritative":
        doc["publisher"] = "authority badge"
    terms = raw.get("licenseInfo") or ""
    if terms:
        doc["rights"] = "restriction signal" if RESTRICTED.search(terms) else "terms supplied"
    if geo and key in geo:
        doc["county"] = geo[key]
        doc["state"] = FIPS_STATE.get(geo[key][:2], "")
    url = raw.get("url") or ""
    normalized = canonical(url)
    if "item:" + key in known:
        doc["state"] = known["item:" + key]
        return decision(doc, "known", "Portal item already in the reviewed source register.")
    if normalized in known:
        doc["state"] = known[normalized]
        return decision(doc, "known", "Service URL already in the reviewed source register.")
    if geo is not None and center(raw.get("extent")) and key not in geo:
        return decision(doc, "geography", "Extent center outside matched US counties. Check scope.", 60)
    title = raw["title"].replace("_", " ")
    if raw["type"] in {"CSV", "Feature Collection"}:
        return decision(
            doc, "secondary", "Static file or embedded collection. Verify the original source."
        )
    if (
        discover.rank(title) != "inventory"
        or SECONDARY.search(title)
        or not re.search("camera|enforcement|photo red", title, re.I)
    ):
        return decision(doc, "secondary", "Analytical, mixed or uncertain enforcement scope.")
    if raw["type"] == "Web Map":
        return webmap(doc, key, get, known, inventory)
    if doc["rights"] == "restriction signal":
        return finish(doc)
    require(raw["type"] == "Feature Service", "changed catalog type")
    return inspect_layers(doc, url, get, known)


def collect(
    discovery, sources, prior, today, *, fetch=fetch_public, budget=150, seconds=130, reference=None
):
    """Recheck changed items, retaining a bounded retry schedule independent of activation."""
    due = dict(targets(discovery))
    previous = prior.get("checks", {})
    checks = {}
    deadline = time.monotonic() + seconds
    paused = set()
    registry = {
        canonical(s.get(k)): s["state"]
        for s in sources
        for k in ("url", "corroboration", "context", "map", "mapOrigin")
        if canonical(s.get(k))
    }
    registry_key = digest(encode(registry))
    versions = {url: digest(encode([v, registry_key])) for url, v in due.items()}
    todo = []
    for url, (_, k, _) in due.items():
        old = previous.get(url, {})
        if old.get("next", 0) > today and (
            old.get("version") == versions[url] or old.get("status") in {"restricted", "unavailable"}
        ):
            checks[url] = old
        else:
            todo.append(url)
    todo.sort(key=lambda link: (previous.get(link, {}).get("checked", 0), link))
    selected = {url: due[url] for url in todo[:budget]}
    cache = {}
    last = 0

    def get(url):
        nonlocal last
        if url in cache:
            return cache[url]
        host = up.urlsplit(url).hostname
        if time.monotonic() >= deadline:
            raise TimeoutError
        if host in paused:
            raise OSError
        if fetch is fetch_public:
            time.sleep(max(0, last + 0.35 - time.monotonic()))
        last = time.monotonic()
        try:
            data = fetch(url)
        except HTTPError as exc:
            if exc.code in (429, 503):
                paused.add(host)
            raise
        if "/layers?f=json" in url:
            cache[url] = data
        return data

    items = dict(batches(selected, get))
    geo = counties(items, get)
    inventory = {key for _, key, desc in due.values() if desc[2] == "Feature Service"}
    attempted = 0
    endpoints = {}
    for url in todo:
        origin, key, _ = due[url]
        doc = dict(
            checked=today,
            version=versions[url],
            state="",
            county="",
            shape="unknown",
            rights="not supplied",
            publisher="unverified",
            modified="",
        )
        if url not in selected or time.monotonic() >= deadline:
            checks[url] = decision(doc, "deferred", "Run budget reached.", 1)
            continue
        attempted += 1
        try:
            raw = items[key]
            endpoint = canonical(raw.get("url")) if raw.get("type") == "Feature Service" else ""
            if endpoint and endpoint in endpoints:
                doc["modified"] = stamp(raw["modified"])
                doc["state"] = endpoints[endpoint]["state"]
                checks[url] = decision(
                    doc, "duplicate", "Same service endpoint as another catalog lead."
                )
                continue
            checks[url] = (
                socrata(doc, raw, registry)
                if origin == "socrata"
                else arcgis(doc, key, raw, get, registry, inventory, geo)
            )
            if origin == "arcgis" and checks[url]["status"] == "review" and reference:
                checks[url] = compare_service(checks[url], raw, get, reference)
            if endpoint and checks[url]["status"] in {"known", "review", "nonpoint", "stale"}:
                endpoints[endpoint] = checks[url]
        except HTTPError as exc:
            if exc.code in (401, 403):
                checks[url] = decision(doc, "restricted", "Access denied. No alternate requests.", 90)
            else:
                checks[url] = decision(doc, "unavailable", "Publisher unavailable. Retrying.", 3)
        except Exception:
            checks[url] = decision(
                doc, "unavailable", "Metadata unavailable or schema changed. Retrying.", 3
            )
    return dict(checks=checks, attempted=attempted)
