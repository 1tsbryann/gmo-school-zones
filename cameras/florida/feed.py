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

if __package__:
    from . import monitor_fl as monitor
    from . import paired_fl, topology
    from . import tables_fl as tables
else:
    import monitor_fl as monitor
    import paired_fl
    import tables_fl as tables
    import topology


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


DYNAMIC = {"fl-av", "fl-pcpd", "fl-tampa", "fl-hcso", "fl-sib", "fl-mb", "fl-oc", "fl-osc", "fl-lake"}


def group_for(source_id: str) -> str:
    if source_id.startswith("fl-state-"):
        return "fl-state"
    return source_id if source_id in DYNAMIC else "fl-manual"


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


def vetted_reader(urls):
    """Allow registered origins, exact static URLs and robots only, with per-host pacing."""
    import sys
    from urllib.parse import urlsplit

    if str(ROOT.parent) not in sys.path:
        sys.path.insert(0, str(ROOT.parent))
    from discover import civic_fetch, crawl_rules, permitted_by

    policies = {}

    def pinned(url, host):
        origin = "https://" + host
        require(
            urlsplit(url).scheme == "https"
            and urlsplit(url).netloc == host
            and (url == origin + "/robots.txt" or url in urls),
            "outside registered origins",
        )
        return url

    def download(url):
        require(url in urls, "unregistered roster")
        host = urlsplit(url).netloc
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
        if k.removeprefix("fl-") in monitor.SCOPE:
            require(re.fullmatch(r"[a-f0-9]{64}", r.get("receipt", "")), "missing roster receipt")
        if r["status"] != "confirmed":
            continue
        point = (r["node"], r.get("heading"))
        require(point not in active, "duplicate ingress")
        active.add(point)
        require("&" in r["label"] and 24 < r["lat"] < 31.1 and -88 < r["lon"] < -79, "location")
        require((k in state) == ("approach" not in r), "source does not authorize approach")
        if "midpointEdge" in r:
            require(
                k in state
                and r["node"] == -r["midpointEdge"]
                and r.get("corroboration", "").startswith("https://"),
                "unsubstantiated block signal",
            )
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
                and abs((angle - r["declared"] + 180) % 360 - 180) <= 35,
                "travel direction",
            )
            if topology.angle(angle, r["declared"]) > 28:
                require(
                    math.hypot(x, y) * 111195 >= 89
                    and all(
                        topology.angle(topology.bearing(a[::-1], b[::-1]), angle) <= 7.1
                        for a, b in zip(p, p[1:])
                    ),
                    "unproven diagonal travel",
                )

    require(all(counts[k] == s["reviewRows"] for k, s in sources.items()), "unaccounted source rows")
    require(
        len(ids) == 285
        and ids.count("TBD") == 1
        and len(set(ids)) == 284
        and ids.count("25269026") == 2,
        "annual table coverage",
    )


def refresh(data, download=fetch, only=None, prior=None):
    urls = {s["id"].removeprefix("fl-"): s["url"] for s in data["sources"]}
    urls["state"] = urls["state-aventura"]
    if only in (None, "fl-state"):
        require(
            digest("state", download(urls["state"])) == RECEIPTS["state"],
            "annual report changed, reconcile before replacing",
        )
        annual_check(urls["state"], download)
    if only in (None, "fl-lake"):
        source = next(s for s in data["sources"] if s["id"] == "fl-lake")
        rows = [r for r in data["records"] if r["source"] == source["id"]]
        roster_urls = {source["url"], source["priorList"], source["laterList"]}
        read = vetted_reader(roster_urls) if download is fetch else download
        page = read(source["url"])
        paired_fl.check(source, rows, lambda url: page if url == source["url"] else read(url))
        require(
            digest("lake", page) == RECEIPTS["lake"],
            "approval list changed, check activation separately",
        )
    today = dt.datetime.now(dt.timezone.utc).date()
    for key in sorted(monitor.SCOPE):
        source_id = "fl-" + key
        if only and only != source_id:
            continue
        source = next(s for s in data["sources"] if s["id"] == source_id)
        rows = [r for r in data["records"] if r["source"] == source_id]
        if prior is not None and only == source_id:
            require(
                len(prior["sources"]) == 1
                and prior["sources"][0]["id"] == source_id
                and all(r["source"] == source_id for r in prior["records"]),
                "group mismatch",
            )
            source.update({k: prior["sources"][0][k] for k in ("date", "reported", "reviewRows")})
            rows = prior["records"]
        read = vetted_reader({urls[key]}) if key == "av" and download is fetch else download
        incoming = tables.parse(key, read(urls[key]))
        monitor.delta(key, source, rows, incoming, today)
        data["records"] = [r for r in data["records"] if r["source"] != source_id] + rows
    verify(data)


def annual_check(current, download):
    # Annual report filenames follow the end of the fiscal year.
    for year in range(2026, dt.datetime.now(dt.timezone.utc).year + 1):
        url = current.replace("2025.pdf", str(year) + ".pdf")
        try:
            new_report = download(url)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        digest("state", new_report)
        raise ValueError(f"new annual Florida report to reconcile {url}")


def build(online=False, only=None, prior=None):
    def read(file):
        return [json.loads(line) for line in (ROOT / file).read_text().splitlines()]

    data = dict(sources=read("sources.jsonl"), records=read("locations.jsonl"))
    verify(data)
    if online:
        refresh(data, only=only, prior=prior)
    if only:
        data["sources"] = [s for s in data["sources"] if group_for(s["id"]) == only]
        data["records"] = [r for r in data["records"] if group_for(r["source"]) == only]
        require(data["sources"], "unknown Florida group")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--only")
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    args.out.write_text(
        json.dumps(
            build(args.refresh, args.only, json.loads(args.prior.read_text()) if args.prior else None),
            separators=(",", ":"),
            sort_keys=True,
        )
    )
