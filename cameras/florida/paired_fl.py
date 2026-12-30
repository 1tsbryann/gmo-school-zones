"""Match a reviewed cohort from an earlier table to both a current list and a later table.

A legislative table alone never demonstrates installation. The separate operation
review applies only to the recorded set of movements. Pin that set, verify all
three independent extracts and hold changes until reviewed.
"""

import re

if __package__:
    from . import tables_fl as tables
    from . import topology as geo
else:
    import tables_fl as tables
    import topology as geo


def ledger(observations):
    index = {}
    for row in observations:
        # Preserve grid quadrants and exact order of through road vs cross street.
        def spelling(street):
            parts = re.findall(r"[A-Z0-9]+|/", street.upper().replace(".", ""))
            return " ".join(geo.WORDS.get(word, word) for word in parts)

        key = spelling(row.street), spelling(row.cross), row.angle
        tables.require(not row.restricted and key not in index, "duplicate or restricted direction")
        index[key] = row
    tables.require(0 < len(index) <= 400, "incomplete or oversized list")
    return index


def current_list(page):
    body = tables.fragment(page, "<h3>CURRENT LOCATIONS</h3>", "</ul>")
    context = "The City Commission has approved the placement of additional Red Light Cameras at the following intersections."
    labels = [tables.tidy(s) for s in tables.elements("li", body)]
    tables.require(tables.tidy(body) == " ".join([context] + labels), "changed roster scope")
    for line in labels:
        m = re.fullmatch(r"([NSEW]B(?:/[NSEW]B)?) (.+?) at (.+)", line)
        tables.require(m and line.count(" at ") == 1, "unrecognized movement")
        for direction in m[1].split("/"):
            yield tables.Observation(m[2], m[3].rstrip("."), tables.DIRECTIONS[direction])


def wrapped_table(text):
    """Poppler -layout prints a bearing on the first line of a multi-line street cell."""
    tables.require("RED LIGHT INFRACTIONS" in text, "wrong ordinance")
    blocks = re.split(r"(?m)^ *Intersection Location +Direction *\r?$", text)
    end = "The above specified list of Intersection Locations"
    tables.require(len(blocks) == 2 and blocks[1].count(end) == 1, "changed table bounds")
    body = blocks[1].split(end, 1)[0].replace("\f", "\n")
    body = re.sub(r"(?m)^CODING: Words underlined are additions *$", "", body)
    for block in re.split(r"\n[ \t]*\n", body):
        row = " ".join(block.split())
        if not row:
            continue
        match = re.findall(r"\b(North|South|West|East)bound\b", row)
        tables.require(len(match) == 1 and row.count(" at ") == 1, "unknown bearing or merged cell")
        direction = match[0]
        street, cross = " ".join(row.replace(direction + "bound", "").split()).split(" at ")
        yield tables.Observation(street, cross, tables.DIRECTIONS[direction])


def paired(page, prior, latest):
    police = ledger(current_list(page))
    original = ledger(wrapped_table(tables.pdf_text(prior)))
    now = ledger(wrapped_table(tables.pdf_text(latest)))
    tables.require(original.keys() <= police.keys() & now.keys(), "missing or changed corroboration")
    receipts = {
        "web": tables.token(sorted(police)),
        "cohort": tables.token(sorted(original)),
        "ordinance": tables.token(sorted(now)),
    }
    return receipts, [police[k] for k in sorted(original)]


def check(source, rows, read):
    receipt, observations = paired(
        read(source["url"]), read(source["priorList"]), read(source["laterList"])
    )
    tables.require(receipt == source["pairedReceipt"], "changed installation evidence requires review")
    reviewed = [r["paired"] for r in rows if "paired" in r]
    tables.require(
        sorted(reviewed) == sorted(e.fingerprint() for e in observations), "paired roster drift"
    )
    return observations


def first_crossing(roads, bounds, movement):
    """For a single inbound street crossing two halves of one divided road,
    use the first conflict point only if both paths are the same line, connected
    by one short through edge. Never pick between parallel inbound roads.
    """
    if not bounds or movement.restricted or movement.end or movement.start:
        return None
    a, b, az = movement.street, movement.cross, movement.angle
    if "/" in a + b or geo.road(a) == geo.road(b):
        return None
    hit = roads.locate(a, b, az, bounds)
    if hit:
        return hit
    left, right = geo.road(a), geo.road(b)
    candidates = roads.by_name[left] & roads.by_name[right]
    if len(candidates) != 2 or candidates & roads.unsafe:
        return None
    found = []
    arms = []
    for node in candidates:
        if not geo.inside(roads.points[node], bounds):
            return None
        through = [edge for edge in roads.graph[node] if edge[0] == left]
        lateral = [edge for edge in roads.graph[node] if edge[0] == right]
        if len(through) != 2 or len(lateral) != 1:
            return None
        if geo.conflict(b, lateral[0][-1]) or any(geo.conflict(a, e[-1]) for e in through):
            return None
        side = lateral[0][3]
        arms.append(geo.bearing(side[0], side[1]))
        if abs(geo.angle(arms[-1], az) - 90) > 35 or geo.angle(arms[0], arms[-1]) > 15:
            return None
        links = [edge for edge in through if edge[1] in candidates]
        if len(links) != 1:
            return None
        line = links[0][3]
        if sum(geo.distance(u, v) for u, v in zip(line, line[1:])) > 25:
            return None
        path = roads.path(node, a, az)
        if not path:
            return None
        found.append((node, path, links[0][2]))
    for (node, first, connector), (_, second, link) in (found, found[::-1]):
        if connector == link and first["edges"] and second["edges"][:2] == [link, first["edges"][0]]:
            if geo.angle(first["heading"], second["heading"]) <= 5 and connector not in first["edges"]:
                x, y = roads.points[node]
                return dict(node=node, lat=y, lon=x, **first)
    return None


def replay(source, records, observations, county, places):
    """Rebuild geometry from original extracts and digest-checked federal archives."""
    tables.require(geo.sha(county) == source["countyReceipt"], "county archive mismatch")
    tables.require(geo.sha(places) == source["placeReceipt"], "place archive mismatch")
    bounds = geo.boundary(places, source["placeFips"])
    names = {s for e in observations for s in (e.street, e.cross)}
    roads = geo.Roads.read(county, source["countyFips"], names)
    existing = {r["paired"]: r for r in records if "paired" in r}
    result = []
    for row in observations:
        facts = row.fingerprint()
        point = first_crossing(roads, bounds, row)
        tables.require(point, "could not reproduce reviewed approach")
        record = dict(
            source=source["id"],
            id="row-" + facts[:24],
            status="confirmed",
            paired=facts,
            label=row.street + " & " + row.cross,
            reason="Reviewed police list and two municipal tables agree. Independent installation review and Census path.",
            **point,
        )
        if existing:
            tables.require(existing.get(facts) == record, "different reviewed location")
        result.append(record)
    tables.require(not existing or len(existing) == len(result), "missing reviewed movement")
    return result
