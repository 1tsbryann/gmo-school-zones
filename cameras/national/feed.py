"""Independent government red-light feeds. Use --refresh to fetch one publisher."""

import argparse
import collections
import datetime as dt
import gzip
import hashlib
import html
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

if __package__:
    from . import corroborate
else:
    import corroborate

HERE = Path(__file__).resolve().parent
TODAY = dt.datetime.now(dt.timezone.utc).date()
DIRECTIONS = {d: i * 45 for i, d in enumerate(("N", "NE", "E", "SE", "S", "SW", "W", "NW"))}
CARDINAL = {"Northbound": 0, "Eastbound": 90, "Southbound": 180, "Westbound": 270}


def need(condition, msg):
    if not condition:
        raise ValueError(msg)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def key(*values):
    return digest(json.dumps(values, separators=(",", ":")).encode())[:24]


def get(url, cap=8_000_000):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "GMO Maps public camera data (+https://github.com/1tsbryann/gmo-school-zones)"
        },
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=70) as answer:
                need(answer.status == 200 and answer.url.startswith("https://"), "invalid transport")
                b = answer.read(cap + 1)
                need(
                    len(b) <= cap and len(b) == int(answer.headers.get("content-length", len(b))), "size"
                )
                return b
        except urllib.error.URLError as e:
            if (
                attempt
                or isinstance(e, urllib.error.HTTPError)
                or not isinstance(e.reason, ConnectionResetError)
            ):
                raise
            time.sleep(4)


def compact(label):
    return " ".join(label.split())


def heading(text):
    headings = {DIRECTIONS[d] for d in re.findall(r"\b(NE|NW|SE|SW|N|S|E|W)/?B\b", text.upper())}
    return headings.pop() if len(headings) == 1 else None


def record(source, site, label, lat=None, lon=None, direction=None, status="confirmed", **extra):
    if lat is not None and lon is not None:
        lat, lon = round(float(lat), 6), round(float(lon), 6)
        a, b, c, d = source["bounds"]
        need(a <= lat <= c and b <= lon <= d, "coordinate outside reviewed bounds")
    else:
        need(status != "confirmed", "missing location")
        lat = lon = None
    label = compact(label)
    need(0 < len(label) <= 155 and not any(c in label for c in "<>"), "unsafe label")
    if status == "confirmed" and source.get("reviewThrough"):
        cap = dt.date.fromisoformat(source["reviewThrough"])
        need(TODAY <= cap, "source needs renewed review")
        extra["expires"] = str(min(TODAY + dt.timedelta(days=90), cap))
    return dict(
        id=source["id"] + ":" + str(site),
        source=source["id"],
        label=label,
        lat=lat,
        lon=lon,
        heading=direction,
        status=status,
        **extra,
    )


def table(raw):
    """Return the text cells of the agency's published simple HTML table."""
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", raw, re.I | re.S):
        cells = re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.I | re.S)
        yield [compact(html.unescape(re.sub("<[^>]+>", " ", x))) for x in cells]


def orleans_sites(raw):
    expected = [
        "Safety Camera Location",
        "Speed Enforcement",
        "Red Light Enforcement",
        "School Zone Enforcement",
        "Currently Active",
    ]
    found = set()
    seen = False
    for cells in table(raw):
        if cells[:5] == expected:
            seen = True
        elif seen and len(cells) >= 5 and cells[2] == "Yes" and cells[4] == "Yes":
            need(cells[0] not in found, "duplicate location in enforcement list")
            found.add(cells[0])
    need(len(found) >= 5, "active list missing")
    return found


def agency(src):
    where = "RED_LIGHT_ENF_FLAG%3D%27Y%27" if src["id"] == "nat-de" else "1%3D1"
    meta = json.loads(get(src["url"] + "?f=json"))
    need(meta.get("type") == "Feature Layer" and meta["name"] == src["layerName"], "layer changed")
    edit = meta.get("editingInfo", {}).get("dataLastEditDate")
    if edit:
        src["publisherEdit"] = str(dt.datetime.fromtimestamp(edit / 1000, dt.timezone.utc).date())
    raw = get(src["url"] + "/query?where=" + where + "&outFields=*&outSR=4326&f=json")
    data = json.loads(raw)
    need(not data.get("exceededTransferLimit") and 0 < len(data["features"]) < 1000, "truncated GIS")
    src["receipt"] = digest(raw)
    source = src["id"]
    src["inventoryRows"] = len(data["features"])
    if source == "nat-orleans":
        notice = get(src["context"])
        scheduled = orleans_sites(notice.decode("utf-8"))
        src["activeListCount"] = len(scheduled)
        src["listReceipt"] = digest(notice)
    for f in data["features"]:
        a = f["attributes"]
        status = "confirmed"
        if source == "nat-dc":
            if a["ENFORCEMENT_TYPE"] != "Red Light":
                continue
            site = a["ENFORCEMENT_SPACE_CODE"].replace(" ", "")
            label = a["LOCATION_DESCRIPTION"]
            status = {
                "Live": "confirmed",
                "Configuration": "planned",
                "Warning": "planned",
                "Test": "candidate",
            }[a["CAMERA_STATUS"]]
            if a["ACTIVE_STATUS"] != "Active":
                status = "inactive" if a["ACTIVE_STATUS"] == "Inactive" else "candidate"
        elif source == "nat-de":
            site, label = a["PERMITNUM"], a["MAINROAD"] + " @ " + a["INTERSECTION"]
            need(
                a["RED_LIGHT_ENF_FLAG"] == "Y" and a["DEVICE_TYPE"] == "SIGNAL", "not a red-light signal"
            )
            if a["STATUS"] != "EXISTING" or a["SYSTEM_STATUS"] != "ONLINE":
                status = "candidate"
        elif source == "nat-medford":
            label = a["Location"]
            site = key(label)
        elif source == "nat-tacoma":
            if a["cameratype"] != "Red Light":
                continue
            site, label = a["location"], a["address"]
        elif source == "nat-seattle":
            if a["Camera_Type"] != "Red Light":
                continue
            site, label = a["Site_ID"], a["SPD_Camera_Name"]
            for n in (1, 2):
                field = "Deactivation_Period_" + str(n)
                begin, end = a[field + "_Begin"], a[field + "_End"]
                if begin or end:
                    # No automatic reactivation based on a predicted end date.
                    status = "candidate"
                    if (
                        begin
                        and dt.datetime.strptime(begin, "%m/%d/%Y").date() <= TODAY
                        and (not end or dt.datetime.strptime(end, "%m/%d/%Y").date() >= TODAY)
                    ):
                        status = "inactive"
                        break
        elif source == "nat-baltimore":
            need(a["City"] == "Baltimore" and a["CamType"] == "Red Light Camera", "camera type")
            site, label = a["GIS_ID"], a["Location"]
            if a["Status"] != "Final":
                status = "candidate"
        elif source == "nat-boulder":
            label = a["Location"]
            site = key(label)
            if a["CameraType"] not in (None, "Red Light Camera & Speed on Green", "Red Light Camera"):
                status = "candidate"
            elif not a["CITATIONDATE"]:
                status = "candidate"
            elif dt.datetime.fromtimestamp(a["CITATIONDATE"] / 1000, dt.timezone.utc).date() >= TODAY:
                status = "planned"
        elif source == "nat-orleans":
            if a["FUNCTION_"] != "Red Light Camera" or a["CAT"] == "SUM":
                continue
            site, label = a["CAMID"], compact(a["DIR"] + " " + a["CAMLOC"])
            if a["CAT"] == "IND" and a["RLCE"] == "x" and label in scheduled:
                scheduled.remove(label)
            else:
                status = "candidate"
        else:
            raise ValueError("unrecognized agency")
        g = f.get("geometry") or {}
        lat, lon = g.get("y"), g.get("x")
        if lat is None or lon is None:
            status = "candidate"
        elif source == "nat-dc" and (
            abs(a["CAMERA_LATITUDE"] - lat) > 0.0002 or abs(a["CAMERA_LONGITUDE"] - lon) > 0.0002
        ):
            status = "conflicting"
        direction = CARDINAL[a["direction_of_travel"]] if source == "nat-tacoma" else heading(label)
        if source in ("nat-de", "nat-medford"):
            # The intersecting road may name a directional ramp.
            direction = None
        yield record(src, site, label, lat, lon, direction, status)
    if source == "nat-orleans":
        for label in sorted(scheduled):
            yield record(
                src, key(label), label, status="candidate", reason="active roster without matching point"
            )


def run(spec, refresh, prior=None):
    name = spec["id"]
    if not refresh:
        result = json.loads(gzip.decompress((HERE / (name + ".json.gz")).read_bytes()))
        need(all(result["sources"][0].get(k) == v for k, v in spec.items()), "stale offline metadata")
    else:
        src = dict(spec, date=TODAY.isoformat())
        if name == "nat-nyc" and prior:
            need(
                len(prior["sources"]) == 1
                and all(prior["sources"][0].get(k) == v for k, v in spec.items()),
                "NY prior source changed",
            )
            entries = new_york(src, prior)
        else:
            entries = ADAPTERS.get(name, agency)(src)
        rows = sorted(entries, key=lambda r: r["id"])
        counts = collections.Counter(r["status"] for r in rows)
        src.update(reported=len(rows), statusCounts=dict(counts))
        if "inventoryRows" in src:
            src["otherOrSummaryRows"] = src["inventoryRows"] - len(rows)
        result = {"sources": [src], "records": rows}
    rows = result["records"]
    need(rows and len({r["id"] for r in rows}) == len(rows), "empty or duplicate IDs")
    for r in rows:
        need(re.fullmatch(r"[A-Za-z0-9._:-]+", r["id"]) and r["source"] == name, "identity mismatch")
    return result


# NYC DOF publishes code 07 for photographed red-light violations.
# Only grouped road, direction and date counts leave the city's API.
NY = "https://data.cityofnewyork.us/"
BORO = {"NY": "1", "MN": "1", "BX": "2", "K": "3", "BK": "3", "Q": "4", "QN": "4", "R": "5", "ST": "5"}
WORDS = dict(
    AVENUE="AVE",
    AV="AVE",
    STREET="ST",
    ROAD="RD",
    BOULEVARD="BLVD",
    PARKWAY="PKWY",
    DRIVE="DR",
    PLACE="PL",
    COURT="CT",
    LANE="LN",
    SQUARE="SQ",
    TERRACE="TER",
    EXPRESSWAY="EXPY",
    EXPWY="EXPY",
    HIGHWAY="HWY",
    TURNPIKE="TPKE",
    SERVICE="SVC",
    NORTH="N",
    SOUTH="S",
    EAST="E",
    WEST="W",
)


def street(text):
    text = re.sub(r"(?<=\d)(ST|ND|RD|TH)\b", "", text.upper())
    words = re.sub(r"[.,]", "", text).split()
    return " ".join(WORDS.get(t, t) for t in words)


def ny_names(entry):
    answers = set()
    first = entry.get("street_name", "").strip()
    rest = entry.get("intersecting_street", "").strip()
    for text in (first + rest, first + " " + rest):
        if text.count("@") != 1:
            continue
        main, cross = text.upper().split("@")
        direction = heading(main)
        if direction is None:
            continue
        main = street(re.sub(r"\(?\b(?:[NS][EW]?|[EW])/?B\b\)?", "", main))
        cross = street(cross)
        if main and cross and main != cross:
            answers.add((main, cross, direction))
    return sorted(answers)


def ny_fetch(table, **fields):
    url = (
        NY
        + "resource/"
        + table
        + ".json?"
        + urllib.parse.urlencode({"$" + k: v for k, v in fields.items()})
    )
    return json.loads(get(url, 32_000_000))


def ny_version(table):
    data = json.loads(get(NY + "api/views/" + table + ".json"))
    need(data["assetType"] == "dataset" and data["id"] == table, "wrong dataset")
    return (data["name"], data["rowsUpdatedAt"])


def ny_sites(lines, requested):
    ends = collections.defaultdict(lambda: collections.defaultdict(list))
    for seg in lines:
        # NYC CSCL in-service street segments only, excluding ramps and non-roads.
        if seg.get("status") != "2" or seg.get("rw_type") not in ("1", "2"):
            continue
        borough, name = seg.get("boroughcode"), street(seg.get("full_street_name", ""))
        if (borough, name) not in requested:
            continue
        g = seg.get("the_geom", {})
        if g.get("type") != "MultiLineString" or len(g.get("coordinates", [])) != 1:
            continue
        pts = g["coordinates"][0]
        for point, other, grade, legal in [
            (pts[0], pts[1], "from_level_code", "TF"),
            (pts[-1], pts[-2], "to_level_code", "FT"),
        ]:
            level = seg.get(grade)
            if not level or not level.isdigit() or not 1 <= int(level) <= 26:
                continue
            x, y = point
            vertex = (borough, round(x, 6), round(y, 6), int(level))
            vectors = ends[vertex][name]
            dx, dy = (x - other[0]) * math.cos(math.radians(y)), y - other[1]
            if seg.get("trafdir") in ("TW", legal) and math.hypot(dx, dy) > 0.000002:
                vectors.append(math.degrees(math.atan2(dx, dy)) % 360)
    found = collections.defaultdict(dict)
    for vertex, streets in ends.items():
        for primary, angles in streets.items():
            for cross in streets:
                if primary != cross:
                    found[(vertex[0], primary, cross)][vertex[1:]] = angles
    return found


def ny_match(src, item, ix, as_of=None):
    date = dt.date.fromisoformat(item["last"][:10])
    need(
        0 <= ((as_of or TODAY) - date).days <= 90 and int(item["obs"]) >= int(item["days"]) > 0,
        "bad observation",
    )
    borough = BORO.get(item.get("violation_county"))
    uid = key(item.get("violation_county"), item.get("street_name"), item.get("intersecting_street"))
    raw = item.get("street_name", "") + " " + item.get("intersecting_street", "")

    def hold(reason):
        return record(
            src,
            uid,
            raw.strip() or "Unresolved location",
            status="candidate",
            observed=str(date),
            reason=reason,
        )

    if not borough or int(item["days"]) < 3:
        return hold("borough unknown or fewer than three observation dates")
    options = [
        (main, cross, d, ix[(borough, main, cross)])
        for main, cross, d in ny_names(item)
        if (borough, main, cross) in ix
    ]
    if len(options) != 1:
        return hold("no unique pair of named streets")
    main, cross, d, points = options[0]

    def diameter(coords):
        return max(
            math.hypot((x[0] - y[0]) * 85000, (x[1] - y[1]) * 111320) for x in coords for y in coords
        )

    # Divided roads have multiple junctions. The full crossing must be
    # compact and all possible incoming vertices must agree within 30 m.
    extent = diameter(points)
    if len({p[2] for p in points}) != 1 or extent > 70:
        return hold("separated intersections or multiple levels")
    limit = 45 if extent > 30 else 55
    candidates = [
        p
        for p, angles in points.items()
        if any(abs((angle - d + 180) % 360 - 180) <= limit for angle in angles)
    ]
    if not candidates:
        return hold("no consistent incoming direction")
    if diameter(candidates) > 30:
        return hold("multiple separated incoming junctions")
    x, y, _ = min(candidates)
    return record(
        src,
        uid,
        main + " @ " + cross,
        y,
        x,
        d,
        observed=str(date),
        expires=str(date + dt.timedelta(days=90)),
        precision="intersection",
        borough=borough,
        observationDays=int(item["days"]),
    )


def new_york(src, prior=None):
    table = src["url"].split("/")[-1]
    streets = src["context"].split("/")[-1]
    before = ny_version(table), ny_version(streets)
    need(
        before[0][0] == "Parking Violations Issued - Fiscal Year 2027" and before[1][0] == "Centerline",
        "review next fiscal source",
    )
    epochs = [stamp for _, stamp in before]
    need(all(type(t) is int and t > 0 for t in epochs), "NY publisher timestamps missing")
    releases = [str(dt.datetime.fromtimestamp(t, dt.timezone.utc).date()) for t in epochs]
    need(max(releases) <= str(TODAY), "NY publisher timestamp in the future")
    as_of = TODAY
    latest = None
    if prior:
        old = prior["sources"][0]
        prior_epochs = old.get("releaseEpochs")
        need(
            len(old["releaseDates"]) == 2
            and all(a <= b for a, b in zip(old["releaseDates"], releases))
            and (
                prior_epochs is None
                or (len(prior_epochs) == 2 and all(a <= b for a, b in zip(prior_epochs, epochs)))
            ),
            "NY publisher rollback",
        )
        # A shrinking time slice of an unchanged publisher release can turn a
        # three-day confirmation into one day and eventually into an empty feed.
        # Keep its original eligibility check and absolute per-row expirations.
        # The original query excludes its last day, so recheck any release
        # containing data that could have been too recent for that query.
        if epochs == prior_epochs and releases[0] < old["date"]:
            src.update(old)
            yield from prior["records"]
            return
        peak = ny_fetch(
            table,
            select="max(issue_date) as last",
            where=f"violation_code=7 AND issue_date < '{TODAY}T00:00:00'",
        )
        latest = dt.date.fromisoformat(peak[0]["last"][:10])
        previous = dt.date.fromisoformat(old["latestObservation"])
        need(previous <= latest < TODAY, "NY observations went backwards")
        if latest == previous:
            as_of = dt.date.fromisoformat(old["date"])
            need(latest < as_of <= TODAY, "NY observation window changed")
    fields = "violation_county,street_name,intersecting_street"
    query = (
        f"violation_code=7 AND issue_date >= '{as_of - dt.timedelta(days=90)}T00:00:00' "
        f"AND issue_date < '{as_of}T00:00:00'"
    )
    sites = ny_fetch(
        table,
        select=fields + ",max(issue_date) as last,count(distinct issue_date) as days,count(*) as obs",
        where=query,
        group=fields,
        order=fields,
        limit=15000,
    )
    need(0 < len(sites) < 15000, "missing or truncated aggregate")
    newest = max(x["last"][:10] for x in sites)
    need(newest < str(as_of) and (not latest or newest == str(latest)), "NY peak changed")
    requested = {
        (BORO.get(item.get("violation_county")), name)
        for item in sites
        for a, b, _ in ny_names(item)
        for name in [a, b]
    }
    count = int(ny_fetch(streets, select="count(*) as rows")[0]["rows"])
    need(100000 <= count <= 175000, "unexpected city street network size")

    def pages():
        ids = set()
        for offset in range(0, count, 50000):
            rows = ny_fetch(
                streets,
                select="objectid,boroughcode,from_level_code,to_level_code,"
                "the_geom,full_street_name,status,rw_type,trafdir",
                order="objectid",
                limit=50000,
                offset=offset,
            )
            need(len(rows) == min(50000, count - offset), "partial street page")
            for row in rows:
                need(row["objectid"] not in ids, "duplicate segment")
                ids.add(row["objectid"])
                yield row

    ix = ny_sites(pages(), requested)
    need(before == (ny_version(table), ny_version(streets)), "NY source changed during read")
    src.update(date=str(as_of), releaseDates=releases, releaseEpochs=epochs, latestObservation=newest)
    src["receipt"] = digest(json.dumps(sites, sort_keys=True).encode())
    seen = set()
    for item in sites:
        row = ny_match(src, item, ix, as_of)
        if row["status"] == "confirmed":
            site = (row["borough"], row["label"], row["heading"])
            if site in seen:
                row.update(status="candidate", reason="repeated description")
            seen.add(site)
        yield row


# U.S. Census TIGER/Line edges. Use a shared topological node, never a
# nearest-road buffer, a street midpoint, or a crossing without connectivity.
import io
import struct
import zipfile


def nodes(raw, county):
    z = zipfile.ZipFile(io.BytesIO(raw))
    need(sum(i.file_size for i in z.infolist()) < 140_000_000, "oversized road extract")
    base = "tl_2026_" + county + "_edges"
    attrs = z.read(base + ".dbf")
    shapes = z.read(base + ".shp")
    n, first, width = struct.unpack_from("<IHH", attrs, 4)
    need(0 < n <= 370000 and first % 32 == 1 and first + n * width <= len(attrs), "table length")
    fields = {}
    start = 1
    for j in range(32, first - 1, 32):
        length = attrs[j + 16]
        fields[attrs[j : j + 11].rstrip(b"\0").decode()] = slice(start, start + length)
        start += length
    need(start == width, "field mismatch")
    point = 100
    junctions = {}
    for num in range(n):
        row = attrs[first + num * width : first + (num + 1) * width]
        seq, words = struct.unpack_from(">II", shapes, point)
        rec = shapes[point + 8 : point + 8 + words * 2]
        point += 8 + words * 2
        need(seq == num + 1 and len(rec) == words * 2, "missing shape")
        if (
            row[:1] != b" "
            or row[fields["ROADFLG"]] != b"Y"
            or row[fields["MTFCC"]] not in [b"S1200", b"S1400"]
            or row[fields["DECKEDROAD"]] == b"Y"
        ):
            continue
        name = street(row[fields["FULLNAME"]].decode().strip())
        if not name:
            continue
        parts, count = struct.unpack_from("<II", rec, 36)
        need(struct.unpack_from("<I", rec)[0] == 3 and parts == 1 and count >= 2, "unexpected line")
        for idx, tag in [(0, "TNIDF"), (count - 1, "TNIDT")]:
            node = int(row[fields[tag]])
            xy = tuple(round(t, 6) for t in struct.unpack_from("<dd", rec, 48 + idx * 16))
            existing, roads = junctions.setdefault(node, (xy, set()))
            need(existing == xy, "contradictory network node")
            roads.add(name)
    need(point == len(shapes), "incomplete road network")
    return junctions


def pair_names(road):
    # Match agency abbreviations against a street name at an exact node.
    road = street(road)
    aliases = {road}
    if road[:2] in ("N ", "S ", "E ", "W "):
        aliases.add(road[2:])
    return aliases


def phila_list(raw):
    start, stop = "Red Light Camera Locations", "Interactive Map"
    need(
        raw.count(start) == raw.count(stop) == 1 and raw.index(start) < raw.index(stop),
        "PPA section schema",
    )
    section = raw.split(start)[1].split(stop)[0]
    return [
        compact(html.unescape(re.sub("<[^>]*>", "", s)))
        for s in re.findall(r"<li>(.*?)</li>", section, re.S)
    ]


def lookup(junctions):
    pairs = collections.defaultdict(set)
    for xy, roads in junctions.values():
        for one in roads:
            for two in roads - {one}:
                for a in pair_names(one):
                    for b in pair_names(two):
                        if a != b:
                            pairs[a, b].add(xy)
    return pairs


def resolve(pairs, label):
    names = re.split(r"\s*(?:@|&| and )\s*", label)
    if len(names) != 2:
        return []
    a, b = [street(n) for n in names]
    # Crosswalks below rely on the PPA 2026 report, pp. 1–2.
    if a == "S 58 ST" or a == "58 ST":
        b = {"BALTIMORE": "BALTIMORE AVE"}.get(b, b)
    if a == "70 ST" or a == "70":
        b = {"LINDBERGH": "LINDBERGH BLVD"}.get(b, b)
    if a == "N 20 ST" and b == "JFK BLVD":
        b = "JOHN F KENNEDY BLVD"
    if a.isnumeric():
        a += " ST"
    if b.isnumeric():
        b += " ST"
    return sorted(pairs.get((a, b), ()))


def phila(src):
    roster = get(src["url"]).decode("utf-8")
    labels = phila_list(roster)
    need(30 <= len(labels) <= 120 and len(set(labels)) == len(labels), "location roster")
    roads = get(src["context"], 14_000_000)
    src["receipt"] = key(labels)
    src["streetReceipt"] = digest(roads)
    pairs = lookup(nodes(roads, "42101"))
    established = {label: point for label in labels if (point := one_junction(pairs, label))}
    held = [label for label in labels if label not in established]

    # Keep the first pass intact. Only recheck misses against the authority's
    # separately published assignments and federal alternate street names.
    report = get(src["report"])
    need(digest(report) == src["reportSha256"], "operating report receipt changed")
    assignments = corroborate.assignments(report, src["reportSites"])
    names = get(src["alternateNames"], 5_000_000)
    src["nameReceipt"] = digest(names)
    recovered = corroborate.recover(
        held,
        assignments,
        src["bounds"],
        (Path(src["context"]).stem, roads),
        (Path(src["alternateNames"]).stem, names),
        established,
    )
    src["recovered"] = len(recovered)
    for label in labels:
        if label in established:
            x, y = established[label]
            yield record(src, key(label), label, y, x, precision="intersection")
        elif label in recovered:
            yield record(src, key(label), label, check="agency-roster-tiger", **recovered[label])
        else:
            yield record(
                src, key(label), label, status="candidate", reason="no unique shared street node"
            )


def one_junction(pairs, label):
    matches = resolve(pairs, label)

    def span(pt):
        return max(math.hypot((pt[0] - x) * 85500, (pt[1] - y) * 111320) for x, y in matches)

    if matches and min(map(span, matches)) <= 35:
        return min(matches, key=span)
    return None


def va_beach(raw):
    reports = {}
    approved = set()

    def normalized(text):
        return tuple(sorted(street(n).replace("N HAMPTON", "NORTHAMPTON") for n in text))

    for encoded in re.findall(r'<faq-module :block="(.*?)"', raw):
        faq = json.loads(html.unescape(encoded))
        for s in faq["sections"]:
            for q in s["questions"]:
                title = q["question"]
                if faq["heading"] == "PHOTOSafe Inspection Reports":
                    if "/" not in title:
                        continue
                    dates = re.findall(r">([A-Za-z]+ 20\d\d)</a>", q["answer"])
                    ym = [dt.datetime.strptime(label, "%B %Y").date() for label in dates]
                    reports[normalized(title.split("/"))] = (title.replace("/", " @ "), max(ym))
                if title == "Camera Locations":
                    for s in re.findall(r"<li[^>]*>(.*?)</li>", q["answer"], re.S):
                        line = compact(re.sub("<[^>]*>", "", s).replace("\u200b", ""))
                        if "Cameras activated" in line:
                            approved.add(normalized(line.split(" -")[0].split(" at ")))
    need(len(approved) >= 8 and len(reports) >= 8, "missing camera approval or inspection list")
    for names in sorted(reports.keys() | approved):
        label, date = reports.get(names, (" @ ".join(names), None))
        ok = names in approved and date and 0 <= (TODAY - date).days <= 100
        yield label, None, ("confirmed" if ok else "candidate")


def chesapeake(raw):
    valid = False
    for row in table(raw):
        if row == ["Intersection", "Warning Period", "Activation Date"]:
            valid = True
        elif valid and row:
            need(len(row) == 3, "activation roster layout")
            date = dt.datetime.strptime(row[2], "%B %d, %Y").date()
            yield row[0], None, ("confirmed" if date < TODAY else "planned")


def san_francisco(raw):
    section = raw.split("Red light cameras added in 2026")[-1].split("Red Light Camera Citations")[0]
    need("Red light cameras added in 2026" in raw and "Red Light Camera Citations" in raw, "SFMTA list")
    for item in re.findall(r"<li[^>]*>(.*?)</li>", section, re.S):
        text = compact(html.unescape(re.sub("<[^>]+>", "", item)))
        name, directions = text.split(" (")
        for entry in directions.rstrip(")").split(", "):
            label = name.replace(" at ", " @ ")
            if " " in entry:
                yield label + " (" + entry + ")", CARDINAL[entry.split()[0].title()], "candidate"
            else:
                yield label, CARDINAL[entry.title()], "confirmed"


def laurel(raw):
    section = raw.split("Current Locations")[-1].split("</ul>")[0]
    need("Current Locations" in raw, "Laurel roster missing")
    for item in re.findall(r"<li[^>]*>(.*?)</li>", section, re.S):
        text = compact(html.unescape(re.sub("<[^>]+>", "", item)))
        code, label = text.split(" ", 1)
        need(code in ("SB", "NB", "WB", "EB") and " at " in label, "unrecognized direction")
        label = re.sub(r" \(MD ?\d+\)", "", label).replace("Fourth (4th)", "4th")
        yield label.replace(" at ", " @ "), heading(code), "confirmed"


def rockville(raw):
    need("Red-Light Camera Locations" in raw, "Rockville roster missing")
    section = raw.split('id="red-light-camera-locations"')[-1].split("</ul>")[0]
    for item in re.findall(r"<li[^>]*>(.*?)</li>", section, re.S):
        text = compact(html.unescape(re.sub("<[^>]+>", "", item)))
        label, travel = text.rstrip(")").split(" (")
        need(" at " in label, "missing intersection")
        yield label.replace(" at ", " @ "), CARDINAL[travel], "confirmed"


def phenix(raw):
    section = raw.split("<h3>Locations</h3>")[-1].split("</ul>")[0]
    need("Red Light Enforcement cameras" in raw, "Phenix roster changed")
    for item in re.findall(r"<li>(.*?)</li>", section, re.S):
        label = compact(html.unescape(item.split("|")[0])).replace(" & ", " @ ")
        need(" @ " in label, "Phenix label")
        yield label, None, "confirmed"


def pg(src):
    # The legacy inventory alone is insufficient. Police cross-checks are
    # dated and must be repeated manually. Validate both roads at each site.
    src["date"] = src["manual"]
    manual = json.loads((HERE / "manual.json").read_text())[src["id"]]
    need(manual["reviewed"] == src["manual"] and manual["source"] == src["police"], "review required")
    raw = get("https://data.princegeorgescountymd.gov/resource/3a3p-zwvz.json?$limit=1000")
    entries = json.loads(raw)
    need(0 < len(entries) < 1000, "PG inventory truncated")
    src["receipt"] = digest(raw)
    network = get(src["context"], 18_000_000)
    src["streetReceipt"] = digest(network)
    pairs = lookup(nodes(network, src["county"]))
    for r in entries:
        code, label = r["code"], r["description"]
        h = heading(label)
        pin = manual["verified"].get(code)
        if pin and h is not None and pin[0] == key(label, r["location_1"]):
            loc = r["location_1"]
            x, y = float(loc["longitude"]), float(loc["latitude"])
            near = [
                (u, v)
                for u, v in pairs.get(tuple(pin[1]), ())
                if math.hypot((x - u) * 87000, (y - v) * 111320) <= 30
            ]
            if near:
                yield record(src, code, label, y, x, h, precision="intersection")
                continue
        yield record(
            src,
            code,
            label,
            status="candidate",
            reason="unverified, duplicate or mismatched historical row",
        )


def streets(src):
    if src.get("manual"):
        src["date"] = src["manual"]
        evidence = json.loads((HERE / "manual.json").read_text())[src["id"]]
        need(
            evidence["reviewed"] == src["manual"] and evidence["source"] == src["url"],
            "unreviewed manual entry",
        )
        rows = [
            (name, DIRECTIONS[direction], status)
            for name, entries, status in evidence["rows"]
            for direction in entries.split()
        ]
    else:
        agency = get(src["url"]).decode("utf-8")
        parser = {
            "nat-vb": va_beach,
            "nat-chesapeake": chesapeake,
            "nat-sf": san_francisco,
            "nat-phenix": phenix,
            "nat-laurel": laurel,
            "nat-rockville": rockville,
        }[src["id"]]
        rows = list(parser(agency))
    need((4 if src["id"] == "nat-phenix" else 6) <= len(rows) <= 150, "missing or truncated roster")
    src["receipt"] = key(rows)
    network = get(src["context"], 18_000_000)
    src["streetReceipt"] = digest(network)
    pairs = lookup(nodes(network, src["county"]))
    recovered = {}
    if src.get("alternateNames"):
        names = get(src["alternateNames"], 8_000_000)
        src["nameReceipt"] = digest(names)
        rings = []
        if src.get("place"):
            boundary = get(src["boundary"], 18_000_000)
            src["boundaryReceipt"] = digest(boundary)
            rings = corroborate.boundary(Path(src["boundary"]).stem, boundary, src["place"])
        recovered = corroborate.routes(
            rows,
            src["bounds"],
            (Path(src["context"]).stem, network),
            (Path(src["alternateNames"]).stem, names),
            rings,
        )
        src["recovered"] = 0
    for label, direction, status in rows:
        text = re.sub(r" \(Route \d+\)", "", label).replace(" at ", " @ ").replace(" and ", " @ ")
        if "@" not in text:
            text = text.replace("/", " @ ")
        left, right = text.split(" @ ")
        points = {
            one_junction(pairs, a + " @ " + b) for a in left.split("/") for b in right.split("/")
        }
        points.discard(None)
        if len(points) == 1 and status == "confirmed":
            x, y = points.pop()
            yield record(
                src, key(label, direction), label, y, x, direction, precision="intersection"
            )
        elif (
            status == "confirmed"
            and (match := recovered.get((label, direction)))
            and all(corroborate.distance((match["lon"], match["lat"]), p) <= 35 for p in points)
        ):
            src["recovered"] += 1
            yield record(
                src,
                key(label, direction),
                label,
                direction=direction,
                check="agency-route-tiger",
                **match,
            )
        else:
            reason = (
                "check lane, activation or current inspection"
                if status != "confirmed"
                else "no unique shared street node"
            )
            yield record(
                src, key(label, direction), label, status="candidate", direction=direction, reason=reason
            )


def chicago(src):
    origin = "https://data.cityofchicago.org/"
    table = src["url"].rsplit("/", 1)[1]
    meta = json.loads(get(origin + "api/views/" + table + ".json"))
    need(meta["id"] == table and meta["name"] == "Red Light Camera Locations", "Chicago schema")
    stamp = dt.datetime.fromtimestamp(meta["rowsUpdatedAt"], dt.timezone.utc).date()
    need(0 <= (TODAY - stamp).days <= 120, "Chicago needs current inventory")
    raw = get(origin + "resource/" + table + ".json?$limit=5000")
    rows = json.loads(raw)
    need(200 <= len(rows) < 5000, "missing or truncated Chicago inventory")
    src["inventoryDate"] = str(stamp)
    src["receipt"] = digest(raw)
    for item in rows:
        code = item["first_approach"]
        label = item["intersection"]
        need(
            re.fullmatch(r"(NE|SE|SW|NW|N|S|E|W)B", code) and not item.get("second_approach"),
            "Chicago approach changed",
        )
        start = dt.date.fromisoformat(item["go_live_date"][:10])
        yield record(
            src,
            key(label, code),
            label,
            item["latitude"],
            item["longitude"],
            heading(code),
            "confirmed" if start <= TODAY else "planned",
            activation=str(start),
            expires=str(min(stamp + dt.timedelta(days=120), TODAY + dt.timedelta(days=90))),
        )


def reviewed_mixed(src):
    """A shared layer may contain several enforcement programs. No GIS row can approve itself."""
    fact = json.loads((HERE / "manual.json").read_text())[src["id"]]
    start, end = (dt.date.fromisoformat(src[k]) for k in ("pilotStart", "reviewThrough"))
    need(
        fact["operation"] == src["programEvidence"]
        and start <= dt.date.fromisoformat(fact["reviewed"]) <= end
        and fact["reviewThrough"] == end.isoformat(),
        "pilot evidence changed",
    )
    meta = json.loads(get(src["url"] + "?f=json"))
    need(
        meta.get("name") == src["layerName"]
        and meta.get("type") == "Feature Layer"
        and meta.get("geometryType") == "esriGeometryPoint",
        "unexpected mixed camera layer",
    )
    fields = [
        "INTID",
        "LOCATION",
        "TRAVELDIRECTION",
        "CAMERATYPE",
        "STATUS",
        "WORKINGORDER",
        "INSTALLDATE",
        "LASTUPDATE",
    ]
    need(set(fields) <= {r["name"] for r in meta["fields"]}, "mixed layer schema")
    query = urllib.parse.urlencode(
        dict(where="1=1", outFields=",".join(fields), outSR=4326, returnGeometry="true", f="json")
    )
    raw = get(src["url"] + "/query?" + query)
    data = json.loads(raw)
    need(
        not data.get("exceededTransferLimit")
        and 0 < len(data["features"]) < 1000
        and data["geometryType"] == "esriGeometryPoint"
        and data["spatialReference"]["wkid"] == 4326,
        "incomplete or reprojected layer",
    )
    src["receipt"] = digest(raw)
    src["inventoryRows"] = len(data["features"])
    roads = get(src["context"], 40_000_000)
    need(digest(roads) == src["streetSHA256"], "unreviewed road edition")
    pairs = lookup(nodes(roads, src["county"]))
    yield from mixed_rows(src, fact, data["features"], pairs, start, end)


def mixed_rows(src, fact, features, pairs, start, end):
    def arm(a, b, d):
        return (*sorted((street(a), street(b))), d)

    approved = {arm(*row): row for row in fact["rows"]}
    need(len(approved) == len(fact["rows"]), "ambiguous review")
    seen = set()
    for f in features:
        attrs = f["attributes"]
        if attrs["CAMERATYPE"] != "Red Light":
            continue
        site = attrs["INTID"]
        need(type(site) is int and site > 0, "invalid mixed camera identifier")
        label = compact(attrs["LOCATION"])
        bits = re.split(r"\s+(?:&|and)\s+", label)
        angle = attrs["TRAVELDIRECTION"]
        need(
            len(bits) == 2 and angle in ("NB", "SB", "EB", "WB"),
            "mixed direction or unknown street pair",
        )
        token = arm(*bits, angle)
        need(token not in seen, "duplicate mixed movement")
        seen.add(token)
        if attrs["STATUS"] in ("Inactive", "Removed", "Retired", "Disabled"):
            yield record(src, site, label, status="inactive")
            continue
        # This layer publishes null STATUS. WORKINGORDER is a display sequence,
        # never proof of operation. Require separate dated city confirmation.
        if (
            attrs["STATUS"] is not None
            or attrs["WORKINGORDER"] != 0
            or token not in approved
            or TODAY > end
        ):
            yield record(src, site, label, status="held", reason="needs renewed city corroboration")
            continue
        install = attrs["INSTALLDATE"]
        if TODAY < start or (
            install is not None
            and dt.datetime.fromtimestamp(install / 1000, dt.timezone.utc).date() > TODAY
        ):
            yield record(src, site, label, status="planned")
            continue
        primary, cross, direction = approved[token]
        names = tuple(fact["roads"].get(street(n), street(n)) for n in [primary, cross])
        point = f.get("geometry") or {}
        near = []
        if point.get("x") is not None and point.get("y") is not None:
            for x, y in pairs.get(names, ()):
                distance = math.hypot(
                    (point["x"] - x) * 111320 * math.cos(math.radians(y)), (point["y"] - y) * 111320
                )
                if distance <= 25:
                    near.append((distance, x, y))
        if not near or any(
            math.hypot((x - u) * 111320 * math.cos(math.radians(y)), (y - v) * 111320) > 35
            for _, x, y in near
            for _, u, v in near
        ):
            yield record(
                src, site, label, status="candidate", reason="no corroborating federal junction"
            )
            continue
        _, x, y = min(near)
        yield record(
            src,
            site,
            primary + " @ " + cross,
            y,
            x,
            heading(direction),
            precision="intersection",
            observed=fact["reviewed"],
            activation=str(start),
        )


ADAPTERS = {
    "nat-sj": reviewed_mixed,
    "nat-nyc": new_york,
    "nat-chicago": chicago,
    "nat-phila": phila,
    "nat-sf": streets,
    "nat-vb": streets,
    "nat-chesapeake": streets,
    "nat-laurel": streets,
    "nat-rockville": streets,
    "nat-davenport": streets,
    "nat-phenix": streets,
    "nat-pg": pg,
}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--only")
    p.add_argument("--prior", type=Path)
    args = p.parse_args()
    if args.prior:
        need(args.refresh and args.only == "nat-nyc", "prior requires NYC refresh")
    prior = json.loads(args.prior.read_bytes()) if args.prior else None
    out = dict(records=[], sources=[])
    for s in json.loads((HERE / "sources.json").read_text()):
        if args.only and s["id"] != args.only:
            continue
        result = run(s, args.refresh, prior)
        for k in out:
            out[k].extend(result[k])
    need(out["sources"], "unknown source")
    args.out.write_text(
        json.dumps(out, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"
    )


if __name__ == "__main__":
    main()
