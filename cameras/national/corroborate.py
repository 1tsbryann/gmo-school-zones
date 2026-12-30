"""Resolve held agency intersections with corroborating rosters or numbered routes."""

import math
import re
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from document_text import _run
from municipal.inventory import require
from municipal.roads import (
    aliases,
    alternative_names,
    distance,
    geometry,
    junctions,
    resolve,
    street,
    tiger,
)
from municipal.roads import boundary as boundary

del sys.path[0]


def pair(label):
    terms = re.split(r"\s*(?:@|&| and )\s*", label)
    if len(terms) == 2 and all(re.fullmatch(r"[A-Za-z0-9 .'-]{2,68}", t) for t in terms):
        return tuple(map(street, terms))


def assignments(raw, expected):
    # The PPA report also lists proposed sites. Read only the two-column
    # assignments to operating vendors on printed page 6, never Appendix A.
    page = _run(
        "pdftotext", ["-q", "-layout", "-enc", "UTF-8", "-f", "7", "-l", "7", "-", "-"], raw
    ).decode()
    start = re.split(r"\n +Verra Mobility +Elovate *\n", page)
    require(len(start) == 2 and "Red-Light Camera Enforcement Program" in start[0], "vendor schema")
    table = re.split(r"\n\s*Data concerning individual intersections", start[1])
    require(len(table) == 2 and "Appendix B" in table[1], "partial vendor table")
    roster = set()
    for line in table[0].strip().splitlines():
        cells = re.split(r"\s{2,}", line.strip())
        require(len(cells) in (1, 2), "vendor columns")
        for value in cells:
            roads = pair(value)
            require(roads and roads[0] != roads[1], "ambiguous vendor entry")
            require(tuple(sorted(roads)) not in roster, "duplicate vendor entry")
            roster.add(tuple(sorted(roads)))
    require(len(roster) == expected, "incomplete vendor roster")
    return roster


def corroboration(label, roster):
    short = pair(label)
    if not short:
        return None
    # Never drop a qualifier supplied by the live roster, even if doing so
    # would turn its unmatched road into a unique result.
    options = {
        (a, b)
        for row in roster
        for a, b in (row, row[::-1])
        if short[0] in aliases(a) and short[1] in aliases(b)
    }
    if len(options) == 1:
        return options.pop()


def spread(a, b):
    """Unsigned separation of road axes."""
    return abs((a - b + 90) % 180 - 90)


def chain_center(nodes, cross):
    """One surface road linking four parallel carriageways, in order.

    Never bridge a gap with nearest-neighbor distance. Every consecutive
    crossing must share a federal edge ID on the same street and there must
    be no shared edge on the other street. The center is on the middle link.
    """
    if len(nodes) != 4:
        return
    ends = defaultdict(set)
    lanes = set()
    bearings = [[], []]
    for node, (_, variants) in nodes.items():
        evidence = {tuple(tuple(sorted(side)) for side in sides) for sides in variants.values()}
        if len(evidence) != 1:
            return
        sides = evidence.pop()
        if len(sides[cross]) != 2 or len(sides[1 - cross]) not in (1, 2):
            return
        for i, side in enumerate(sides):
            for edge, direction in side:
                if direction is None or not math.isfinite(direction):
                    return
                bearings[i].append(direction)
                if i == cross:
                    ends[edge].add(node)
                elif edge in lanes:
                    return
                else:
                    lanes.add(edge)
            # Two adjoining segments must continue through the crossing,
            # not fold back along the same axis.
            if len(side) == 2:
                difference = (side[0][1] - side[1][1]) % 360
                if not 165 <= difference <= 195:
                    return
    if lanes.intersection(ends) or any(len(s) > 2 for s in ends.values()):
        return
    if any(spread(a, b) > 15 for side in bearings for a in side for b in side):
        return
    if any(spread(a, b) < 50 for a in bearings[0] for b in bearings[1]):
        return
    links = {edge: sorted(s) for edge, s in ends.items() if len(s) == 2}
    if len(links) != 3:
        return
    neighbors = defaultdict(dict)
    for edge, (a, b) in links.items():
        if not 4 <= distance(nodes[a][0], nodes[b][0]) <= 25:
            return
        neighbors[a][b] = neighbors[b][a] = edge
    if sorted(len(s) for s in neighbors.values()) != [1, 1, 2, 2]:
        return
    first, second = sorted(n for n, s in neighbors.items() if len(s) == 2)
    edge = neighbors[first].get(second)
    if edge is None:
        return
    point = tuple(round((x + y) / 2, 6) for x, y in zip(nodes[first][0], nodes[second][0]))
    radius = max(distance(point, p) for p, _ in nodes.values())
    if radius <= 35:
        return dict(
            lon=point[0],
            lat=point[1],
            nodes=sorted(nodes),
            centerEdge=edge,
            spreadMeters=round(radius, 1),
            precision="intersection",
        )


def validate_centers(edges, centers):
    # Only interpolate a center on a straight, two-vertex segment.
    target = {entry["centerEdge"] for entry in centers.values() if "centerEdge" in entry}
    if not target:
        return
    simple = set()
    seen = set()
    for row, fields, shape in tiger(*edges):
        edge = int(row[fields["TLID"]])
        if edge in target:
            require(edge not in seen, "duplicate center edge")
            seen.add(edge)
            _, coords = geometry(shape, 3)
            if len(coords) == 32:
                simple.add(edge)
    for label, value in list(centers.items()):
        if "centerEdge" in value and value["centerEdge"] not in simple:
            del centers[label]


def recover(labels, roster, bounds, edges, featnames, existing):
    """Only consider live labels that failed the primary join. No new names."""
    matches = {label: match for label in labels if (match := corroboration(label, roster))}
    if not matches:
        return {}
    wanted = {s for label, full in matches.items() for s in (*pair(label), *full)}
    extra = alternative_names(*featnames, wanted)
    index = junctions(*edges, wanted, bounds, [], extra)
    found = {}
    for label, full in matches.items():
        short = pair(label)
        nodes = index.get(short)
        if not nodes or nodes.keys() != index.get(full, {}).keys():
            continue
        # Both queries must pass the same expansion and uniqueness checks.
        live, why = resolve(index, *short, None)
        official, reason = resolve(index, *full, None)
        if live and official and live["node"] == official["node"]:
            found[label] = official
        elif why == reason == "separated crossing nodes":
            options = [s for side in (0, 1) if (s := chain_center(nodes, side))]
            if len(options) == 1:
                found[label] = options[0]
    validate_centers(edges, found)
    points = {k: (v["lon"], v["lat"]) for k, v in found.items()}
    points.update(existing)
    return {
        label: v
        for label, v in found.items()
        if all(distance(points[label], xy) > 65 for other, xy in points.items() if other != label)
    }


# Municipal activation rosters can pair a published highway number with a
# street name, or use the number alone. Do not assume a route system.
def route_terms(label):
    sides = re.split(r" @ | and | at ", label)
    if len(sides) != 2 or "/" in sides[0] or sides[1].count("/") > 1:
        return
    roads = [sides[0], *sides[1].split("/")]
    terms = []
    for road in roads:
        if re.search(
            r"\b(?:SB|NB|EB|WB|ramp|turn|only|at|and|bound|exit|closed|removed|planned)\b",
            road,
            re.I,
        ):
            return
        match = re.fullmatch(r"([A-Za-z0-9 .'-]+) \(Route (\d{1,4})\)", road)
        bare = re.fullmatch(r"(US )?Rte (\d{1,4})", road)
        if match or bare:
            kinds = ("US HWY", "US RTE", "US")
            if not (bare and bare[1]):
                kinds += ("STATE RTE", "STATE HWY", "STATE RD", "COUNTY RD", "COUNTY RTE")
            names = tuple(kind + " " + (match or bare)[2] for kind in kinds)
            terms.append((street(match[1]) if match else None, names))
        elif re.fullmatch(r"[A-Za-z0-9 .'-]+", road) and not re.search(
            r"\b(?:Rte|Route)\b", road, re.I
        ):
            terms.append((street(road), ()))
        else:
            return
    if any(numbers for _, numbers in terms):
        return terms


def route_match(index, terms, direction):
    names = []
    for i, (name, alternatives) in enumerate(terms):
        if name:
            names.append(name)
        else:
            # Bare route: require exactly one federal name at its signed
            # cross street. Count even ambiguous alternatives against it.
            if len(terms) != 2 or not terms[1 - i][0]:
                return
            found = [n for n in alternatives if index.get((n, terms[1 - i][0]))]
            if len(found) != 1:
                return
            names.append(found[0])

    junction = None
    agreed = None
    references = [(None, n) for n, (label, _) in zip(names, terms) if not label]
    for j in range(1, len(names)):
        pair = names[0], names[j]
        result, _ = resolve(index, *pair, direction)
        if not result:
            return
        candidates = index[pair]
        shared = set(candidates)
        for i, k in enumerate((0, j)):
            label, numbers = terms[k]
            if not label or not numbers:
                continue
            # Where a jurisdiction supplies both names, require a numbered
            # alias on the same TLIDs as the named surface road.
            other = pair[1 - i]
            for node, (_, choices) in candidates.items():
                matches = set()
                for alias in numbers:
                    tagged = index.get((alias, other), {}).get(node)
                    if tagged and all(
                        any(
                            {e for e, _ in sides[i]} <= {e for e, _ in route[0]}
                            for route in tagged[1].values()
                        )
                        for sides in choices.values()
                    ):
                        matches.add(alias)
                if len(matches) != 1:
                    return
                references.append((label, matches.pop()))
        agreed = shared if agreed is None else shared & agreed
        if junction is None:
            junction = result
    # A slash means a named continuation. Do not select the easier side.
    if junction["node"] not in agreed:
        return
    if any(len({number for road, number in references if road == name}) > 1 for name in names):
        return
    radius = max(
        distance((junction["lon"], junction["lat"]), point)
        for right in names[1:]
        for point, _ in index[names[0], right].values()
    )
    if radius > 35:
        return
    junction["spreadMeters"] = round(radius, 1)
    junction["routeNames"] = sorted(set(number for _, number in references))
    return junction


def routes(rows, bounds, edges, featnames, rings):
    parsed = {
        (label, h): terms
        for label, h, status in rows
        if status == "confirmed" and (terms := route_terms(label))
    }
    if not parsed:
        return {}
    wanted = {n for terms in parsed.values() for name, choices in terms for n in (name, *choices) if n}
    extra = alternative_names(*featnames, wanted)
    index = junctions(*edges, wanted, bounds, rings, extra)
    found = {
        key: match for key, terms in parsed.items() if (match := route_match(index, terms, key[1]))
    }
    # A number without a road name also needs
    # reciprocal evidence on the same roster and the same physical node.
    return {
        key: match
        for key, match in found.items()
        if all(name for name, _ in parsed[key])
        or any(
            other != key and parsed[other] == parsed[key][::-1] and same["node"] == match["node"]
            for other, same in found.items()
        )
    }
