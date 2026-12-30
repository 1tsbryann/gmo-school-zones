"""Florida red-light evidence. Rebuild offline or validate source receipts online.

A refreshed copy of a historical report cannot extend a camera's service life.
An unknown report or missing delivery fails closed for a separate source review.
"""

import argparse
import collections
import datetime as dt
import html
import json
import math
import re
import urllib.error
import urllib.request
from hashlib import sha256
from pathlib import Path


def digest(key, body):
    if key in ("state", "oc", "osc"):
        if not body.startswith(b"%PDF-") or b"%%EOF" not in body[-300:]:
            raise ValueError("Not a PDF")
        return sha256(body).hexdigest()
    if key == "lake":
        part = body.decode().split("CURRENT LOCATIONS", 1)[1].split("</ul>", 1)[0]
        if len(part) > 9000:
            raise ValueError("changed locations")
        text = re.sub("<[^>]*>", " ", part)
    else:
        text = body.decode()
        text = html.unescape(re.sub("<[^>]*>", " ", re.sub(r"(?is)<(script|style).*?</\1>", "", text)))
        text = " ".join(text.split())
        head, tail = {
            "mb": ("Direction of Travel", "Important Violation Information"),
            "sib": ("Where are the red-light cameras located?", "How do red-light cameras work?"),
        }[key]
        if text.count(head) != 1 or text.count(tail) != 1:
            raise ValueError("changed source headings")
        text = text.split(head, 1)[1].split(tail, 1)[0]
    if len(text) < 90:
        raise ValueError("short source extract")
    return sha256(" ".join(text.split()).encode()).hexdigest()


ROOT = Path(__file__).resolve().parent
RECEIPTS = {
    "state": "ea7db387a4c0ce146cce0abd74b0d7d08669457a3847368fc97ac2478e81d0ae",
    "oc": "a4329b24882b26e629a8247acbebdd9d15ea8f4365366bedf46270bfed4c5276",
    "osc": "554882b2d173b486a5edecf0012d59d96ce43f03ad7bba9144c9a0e2a3d8c840",
    "mb": "1ee77688fb21be0cd5f320680626dba6825460cf8667e361b2b2d04fe6b54d87",
    "sib": "a905a43d48b7cabda607d87d96b2997f9c2025224a52d24aa8bedb6db9e5ebe5",
    "lake": "a7d7bbfd09573d83ea56c98ac31c638a03d4dadd139065d6f7602ca445bc8e1a",
}
AGENT = "GMO-Maps public camera ledger (+https://github.com/1tsbryann/gmo-school-zones)"


def require(value, message):
    if not value:
        raise ValueError(message)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=30) as f:
        require(f.status == 200 and f.url.startswith("https://"), "bad source response")
        raw = f.read(12_000_001)
    require(0 < len(raw) <= 12_000_000, "source size")
    return raw


def verify(data):
    sources = {s["id"]: s for s in data["sources"]}
    state = {k: s for k, s in sources.items() if k.startswith("fl-state-")}
    require(len(state) == 42 and len(sources) == len(data["sources"]), "jurisdiction drift")
    require(sum(s["reported"] for s in state.values()) == 302, "intersection totals")
    require(sum(s["reportedCameras"] for s in state.values()) == 496, "camera totals")
    counts = collections.Counter()
    seen, active, ids = set(), set(), []
    for r in data["records"]:
        k = r["source"]
        ident = (k, r["id"])
        require(k in sources and ident not in seen, "source record identity")
        seen.add(ident)
        counts[k] += 1
        if k in state:
            ids.append(r["id"])
            require(
                dt.date.fromisoformat(r["turnOn"]) <= dt.date.fromisoformat(state[k]["asOf"]),
                "turn-on date after report",
            )
            if state[k]["program"] == "ended":
                require(r["status"] == "retired", "ended program")
        if r["status"] != "confirmed":
            continue
        point = (r["node"], r.get("heading"))
        require(point not in active, "duplicate ingress")
        active.add(point)
        require("&" in r["label"] and 24 < r["lat"] < 31.1 and -88 < r["lon"] < -79, "location")
        require((k in state) == ("approach" not in r), "source does not authorize approach")
        if k not in state:
            p = r["approach"]
            require(p[-1] == [r["lat"], r["lon"]] and 2 <= len(p) <= 64 and r["edges"], "course")
            lat, lon = p[0]
            x = (r["lon"] - lon) * math.cos(math.radians(lat))
            y = r["lat"] - lat
            angle = math.degrees(math.atan2(x, y))
            require(25 < math.hypot(x, y) * 111195 < 360, "course length")
            require(
                abs((angle - r["heading"] + 180) % 360 - 180) < 1.5
                and abs((angle - r["declared"] + 180) % 360 - 180) <= 28,
                "travel direction",
            )
    require(all(counts[k] == s["reviewRows"] for k, s in sources.items()), "unaccounted source rows")
    require(
        len(ids) == 285 and ids.count("TBD") == 1 and len(set(ids)) == 284 and ids.count("25269026") == 2,
        "annual table coverage",
    )


def refresh(data, download=fetch):
    urls = {s["id"].removeprefix("fl-"): s["url"] for s in data["sources"]}
    urls["state"] = urls["state-aventura"]
    for key, approved in RECEIPTS.items():
        require(
            digest(key, download(urls[key])) == approved, f"{key} red-light source changed, review required"
        )
    # Annual report filenames follow the end of the fiscal year.
    for year in range(2026, dt.datetime.now(dt.timezone.utc).year + 1):
        url = urls["state"].replace("2025.pdf", str(year) + ".pdf")
        try:
            new_report = download(url)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        digest("state", new_report)
        raise ValueError(f"new annual Florida report to reconcile {url}")


def build(online=False):
    def read(file):
        return [json.loads(line) for line in (ROOT / file).read_text().splitlines()]

    data = dict(sources=read("sources.jsonl"), records=read("locations.jsonl"))
    verify(data)
    if online:
        refresh(data)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.write_text(json.dumps(build(args.refresh), separators=(",", ":"), sort_keys=True))
