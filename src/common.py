"""Primitives shared by the data build, publication checks and dashboard."""

import datetime as dt
import gzip
import hashlib
import io
import json
import math
import os
import re
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "1tsbryann/gmo-school-zones"
EPOCH = dt.date(1970, 1, 1)
STATES = dict(
    x.split(":")
    for x in (
        "01:AL 02:AK 04:AZ 05:AR 06:CA 08:CO 09:CT 10:DE 11:DC 12:FL 13:GA 15:HI "
        "16:ID 17:IL 18:IN 19:IA 20:KS 21:KY 22:LA 23:ME 24:MD 25:MA 26:MI 27:MN "
        "28:MS 29:MO 30:MT 31:NE 32:NV 33:NH 34:NJ 35:NM 36:NY 37:NC 38:ND 39:OH "
        "40:OK 41:OR 42:PA 44:RI 45:SC 46:SD 47:TN 48:TX 49:UT 50:VT 51:VA 53:WA "
        "54:WV 55:WI 56:WY"
    ).split()
)
FIPS = {v: k for k, v in STATES.items()}
# Ordinals are stable identifiers in the signed protocol.
REGIONS = {"open-fl": 6, "open-east": 7, "open-west": 8, "community-us": 9}
EAST = set("AL CT DC DE GA IL IN KY MA MD ME MI MS NC NH NJ NY OH PA RI SC TN VA VT WI WV".split())
MIB = 1024**2


def region(state, community=False):
    check(state in FIPS, "unknown state")
    if community:
        return "community-us"
    if state == "FL":
        return "open-fl"
    return "open-east" if state in EAST else "open-west"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def day(value=None):
    if value is None:
        value = dt.datetime.now(dt.timezone.utc).date()
    if isinstance(value, str):
        value = dt.date.fromisoformat(value)
    return (value - EPOCH).days


def iso(value):
    return (EPOCH + dt.timedelta(days=value)).isoformat()


def canonical(obj):
    return json.dumps(
        obj, separators=(",", ":"), sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def zipbytes(data):
    # A fixed header makes identical input reproducible across supported Python versions.
    with io.BytesIO() as out:
        with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=9, mtime=0) as g:
            g.write(data)
        return out.getvalue()


def unzip(data, limit):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
        result = g.read(limit + 1)
        check(len(result) <= limit, "expanded content too large")
        return result


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def save(path, doc):
    raw = canonical(doc)
    atomic(path, zipbytes(raw) if str(path).endswith(".gz") else raw)


def load(path, limit=128 * MIB):
    data = Path(path).read_bytes()
    return json.loads(unzip(data, limit) if str(path).endswith(".gz") else data)


def clean(text, n, empty=False):
    check(type(text) is str and (empty or text) and len(text.encode()) <= n, "text length")
    check(
        text == text.strip()
        and all(unicodedata.category(c) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in text),
        "unsafe text",
    )
    return text


def key(s, namespace=False):
    clean(s, 120)
    check(re.fullmatch(r"[A-Za-z0-9_.:~+/@ -]+", s) and (not namespace or "/" not in s), "identifier")
    return s


def whole(n, low, high):
    check(type(n) is int and low <= n <= high, "integer range")
    return n


def point(y, x):
    whole(y, 180000000, 720000000)
    whole(x, -1800000000, 1800000000)
    check(x <= -650000000 or x >= 1700000000, "outside US envelope")
    return [y, x]


def e7(lon, lat):
    check(all(type(v) in (int, float) and math.isfinite(v) for v in (lon, lat)), "coordinate")
    return point(round(lat * 1e7), round(lon * 1e7))


def metres(line):
    whole(len(line), 2, 4096)
    prev = point(*line[0])
    c = math.cos(math.radians(prev[0] * 1e-7))
    total = 0.0
    for lat, lon in line[1:]:
        point(lat, lon)
        span = 0.011119508 * math.hypot(lat - prev[0], (lon - prev[1]) * c)
        check(0.001 < span < 1499.99, "bad edge length")
        total += span
        prev = lat, lon
    check(1.001 <= total <= 14999.99, "bad line length")
    return total


def uid(row):
    return row["src"] + "/" + row["id"]
