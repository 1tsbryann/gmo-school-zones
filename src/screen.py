"""School-related conditional restrictions. No legal limits, schedules or inferred endpoints."""

import math
import re
from collections import defaultdict
from functools import lru_cache
from math import hypot

from common import ROOT, load, metres

LOW = re.compile(r"(?:10|15|20|25)\s*mph\s*@\s*(.*)", re.I)
CLOCK = re.compile(r"(?<!\d)([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)(?!\d)")

# OpenStreetMap opening_hours permits PH and SH on the same object, including separate "off"
# clauses. Require an explicit school-holiday exclusion. Public holidays alone are insufficient.
HOLIDAY_OFF = re.compile(
    r";\s*(?:sh|ph\s*,\s*sh|sh\s*,\s*ph|ph\s+off\s*[;,]\s*sh|sh\s+off\s*[;,]\s*ph)\s+off\s*$"
)


def signal(value):
    m = LOW.fullmatch(value.strip())
    if not m:
        return
    text = m[1].lower().strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    if text in ("flashing", "signal_flashing", "lights_flashing", "when flashing", "flashing_lights"):
        return "flashing"
    # Only a bounded morning AND afternoon reduction, with no unrelated conditions.
    periods = []
    for a, b, c, d in CLOCK.findall(text):
        start, end = int(a) * 60 + int(b), int(c) * 60 + int(d)
        if end <= start or end - start > 240:
            return
        periods.append((start, end))
    if not (
        2 <= len(periods) <= 8
        and any(300 <= a < 600 and b <= 660 for a, b in periods)
        and any(690 <= a <= 1020 and b <= 1140 for a, b in periods)
    ):
        return
    # Check the literal suffix before removing clock ranges. A holiday with its own hours
    # must never be mistaken for an all-day exclusion.
    holidays = HOLIDAY_OFF.search(text)
    rest = CLOCK.sub("", text[: holidays.start()] if holidays else text)
    if not re.fullmatch(r"(?:(?:mo|tu|we|th|fr)|[-,;\s])*", rest):
        return
    return "school-holidays" if holidays else "split"


def address(text):
    words = re.findall(r"[A-Z0-9]+", text.upper())
    alias = {
        "ROAD": "RD",
        "AVENUE": "AVE",
        "AV": "AVE",
        "STREET": "ST",
        "LANE": "LN",
        "DRIVE": "DR",
        "BOULEVARD": "BLVD",
        "PARKWAY": "PKWY",
        "HIGHWAY": "HWY",
        "EAST": "E",
        "WEST": "W",
        "NORTH": "N",
        "SOUTH": "S",
        "SOUTHEAST": "SE",
        "SOUTHWEST": "SW",
        "NORTHEAST": "NE",
        "NORTHWEST": "NW",
        "TERRACE": "TER",
        "COURT": "CT",
    }
    return tuple(alias.get(w, w) for w in words)


@lru_cache(1)
def grid():
    buckets = defaultdict(list)
    for st, items in load(ROOT / "config/campuses.json.gz").items():
        for ident, y, x, street, fips in items:
            buckets[(y // 100000, x // 100000)].append((ident, y, x, address(street), fips))
    return buckets


def near(line, limit):
    c = math.cos(math.radians(line[0][0] * 1e-7))
    ys, xs = zip(*line)
    pad = math.ceil(limit / 0.011119508)
    step = math.ceil(pad / c)
    result = {}
    for cy in range((min(ys) - pad) // 100000, (max(ys) + pad) // 100000 + 1):
        for cx in range((min(xs) - step) // 100000, (max(xs) + step) // 100000 + 1):
            for ident, y, x, street, fips in grid().get((cy, cx), ()):
                best = float("inf")
                for (a, b), (u, v) in zip(line, line[1:]):
                    dy, dx = u - a, (v - b) * c
                    sy, sx = y - a, (x - b) * c
                    t = max(0, min(1, (sy * dy + sx * dx) / (dx * dx + dy * dy or 1)))
                    best = min(best, 0.011119508 * hypot(sx - t * dx, sy - t * dy))
                if best <= limit:
                    result[ident] = (best, street, fips)
    return result


def corroborate(line, road, kind):
    if metres(line) > 1200:
        return
    name = address(road)
    choices = []
    for ident, (d, street, _) in near(line, 350).items():
        same = len(name) > 1 and street[-len(name) :] == name
        if (
            kind == "school-holidays"
            or (kind == "split" and (d <= 135 or same and d <= 280))
            or (kind == "flashing" and same and d <= 180)
        ):
            choices.append((round(d), ident, same))
    if choices:
        d, ident, same = min(choices)
        return dict(signal=kind, site=ident, metres=d, streetMatch=same)


def consolidate(rows):
    """Coalesce adjacent weak observations only. Never span a gap, turn or competing continuation."""
    starts, ends = defaultdict(list), defaultdict(list)
    for i, r in enumerate(rows):
        starts[tuple(r["line"][0])].append(i)
        ends[tuple(r["line"][-1])].append(i)
    links = {}
    for p in starts.keys() & ends.keys():
        if len(starts[p]) != 1 or len(ends[p]) != 1:
            continue
        i, j = ends[p][0], starts[p][0]
        a, b = rows[i], rows[j]
        if not all(r["evidence"].get("support") for r in (a, b)):
            continue
        if (
            not a["road"]
            or a["direction"] != "forward"
            or any(a[k] != b[k] for k in ("road", "direction", "fips", "activation"))
        ):
            continue
        if (
            a["evidence"]["tags"] != b["evidence"]["tags"]
            or a["evidence"]["roadClass"] != b["evidence"]["roadClass"]
        ):
            continue
        c = math.cos(math.radians(p[0] * 1e-7))
        prev, nxt = a["line"][-2], b["line"][1]
        u = (p[0] - prev[0], (p[1] - prev[1]) * c)
        v = (nxt[0] - p[0], (nxt[1] - p[1]) * c)
        if u[0] * v[0] + u[1] * v[1] > math.cos(math.radians(18)) * hypot(*u) * hypot(*v):
            links[i] = j
    from community import simple_line

    taken = set()
    for i in sorted(links.keys() - set(links.values())):
        root = rows[i]
        k = i
        while k in links:
            j = links[k]
            line = root["line"] + rows[j]["line"][1:]
            if (
                len(line) > 256
                or len(set(map(tuple, line))) != len(line)
                or not simple_line(line)
                or metres(line) > 1200
            ):
                break
            root["line"] = line
            root["evidence"].setdefault("parts", []).append(rows[j]["evidence"])
            taken.add(j)
            k = j
    return [r for i, r in enumerate(rows) if i not in taken]
