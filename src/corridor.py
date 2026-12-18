"""Offline review of published road associations. Never generate a zone or infer a legal speed."""

from math import cos, hypot, radians
from common import check, metres
from community import simple_line


def distance(point, line):
    y, x = point
    east = 0.011119508 * cos(radians(y * 1e-7))
    best = float("inf")
    for (a, b), (u, v) in zip(line, line[1:]):
        dy, dx = (u - a) * 0.011119508, (v - b) * east
        sy, sx = (y - a) * 0.011119508, (x - b) * east
        f = max(0, min(1, (sy * dy + sx * dx) / (dy * dy + dx * dx or 1)))
        best = min(best, hypot(sy - f * dy, sx - f * dx))
    return best


def paired_alias(points, candidates, alias, source):
    """Require separated observations and a clear winner against parallel streets on both fixes.
    candidates are (way id, version, OSM name, E7 line) from a reviewed local inventory.
    """
    check(len(points) == 2 and metres(points) >= 50 and len(candidates) >= 2, "insufficient separation")
    observations = []
    for point in points:
        ranked = sorted((distance(point, c[3]), i) for i, c in enumerate(candidates))
        d, i = ranked[0]
        check(d <= 10 and ranked[1][0] - d >= 12, "ambiguous carriageway")
        observations.append(i)
    check(len(set(observations)) == 1, "different roads")
    way, version, name, _ = candidates[observations[0]]
    return dict(way=way, version=version, road=name, alias=alias, source=source)


def join_block(ways, start, end, travel):
    """Cut a reviewed chain at two shared junctions. Never bridge disconnected carriageways."""
    points = []
    check(travel in ("both", "east", "west", "north", "south"), "direction")
    for tags, line in ways:
        check(
            tags.get("highway") in ("primary", "secondary", "tertiary", "residential", "unclassified")
            and not set(tags)
            & {
                "access",
                "bridge",
                "tunnel",
                "layer",
                "junction",
                "construction",
                "motor_vehicle",
                "vehicle",
            },
            "unsupported roadway",
        )
        check(tags.get("oneway", "no") == ("no" if travel == "both" else "yes"), "oneway")
        check(not points or points[-1] == line[0], "road break")
        points.extend(line[1:] if points else line)
    check(
        points.count(start) == points.count(end) == 1 and points.index(start) < points.index(end),
        "block bounds",
    )
    points = points[points.index(start) : points.index(end) + 1]
    check(40 <= metres(points) <= 750 and simple_line(points), "block shape")
    return points
