"""Metadata-only discovery. A search hit never supplies data, a license or an alert."""

import json
import re
import time
import urllib.parse
import urllib.request

from collect import HTTPS, allowed, failure, ServiceError
from common import ROOT, check, day, load, save

SEARCH = "https://www.arcgis.com/sharing/rest/search"
TERMS = '("school zone" OR "school speed" OR "school crossing" OR "crossing guard" OR "traffic sign" OR "traffic control" OR "speed camera" OR "school flasher" OR "school beacon" OR "traffic asset" OR "school safety" OR "school walk" OR "school entrance")'


def fetch(url, params):
    req = urllib.request.Request(
        url + "?" + urllib.parse.urlencode(params),
        headers={"User-Agent": "GMO-school-roads/1 (+https://github.com/1tsbryann/gmo-school-zones)"},
    )
    with urllib.request.build_opener(HTTPS()).open(req, timeout=8) as r:
        raw = r.read(2000001)
        check(len(raw) <= 2000000, "metadata size")
        data = json.loads(raw)
        if "error" in data:
            raise ServiceError(data["error"].get("code"))
        return data


def search(place):
    result = fetch(SEARCH, dict(f="json", q='"' + place + '" AND ' + TERMS, num=50))
    items = []
    for r in result["results"]:
        if re.fullmatch("[0-9a-f]{32}", r["id"]) and r.get("access") == "public":
            items.append(r["id"])
    return dict(date=day(), items=sorted(set(items)), total=result["total"])


def inventory(spec):
    base = spec["service"]
    check(base.startswith("https://") and base.endswith(("/MapServer", "/FeatureServer")), "service")
    result = {}
    for layer in fetch(base, dict(f="json"))["layers"]:
        if re.search("school|speed|sign|flash|beacon|crossing|camera", layer["name"], re.I):
            result[str(int(layer["id"]))] = layer["name"][:100]
    return result


def run(prior, queue, cooldown=None):
    if cooldown is None:
        cooldown = {}
    if not allowed(cooldown, day()):
        return prior
    result = dict(prior)
    errors = 0
    for code, name in queue:
        try:
            result[code] = search(name)
            cooldown.clear()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            errors += 1
            result[code] = dict(prior.get(code, {}), failed=day())
            status = failure(cooldown, exc, day())
            if "retry_day" in status:
                cooldown.update(status)
                break
            if errors >= 4:
                break
        time.sleep(0.85)
    return result


def rotate(target):
    counties = load(ROOT / "config/counties.json.gz")
    prior = load(ROOT / "config/scouts.json")
    cooldown = {}
    monitors = {}
    try:
        last = fetch("https://1tsbryann.github.io/gmo-school-zones/scout.json", {})
        cooldown = last.get("cooldown", {})
        monitors = last.get("monitors", {})
        for k, r in last["queries"].items():
            if (
                k in counties
                and isinstance(r, dict)
                and day() >= r.get("date", 0) > prior.get(k, {}).get("date", 0)
                and len(r.get("items", [])) <= 50
                and all(re.fullmatch("[0-9a-f]{32}", x) for x in r["items"])
            ):
                prior[k] = r
    except Exception:
        pass
    # Rotate oldest first, while periodically revisiting Florida.
    order = sorted(
        counties,
        key=lambda k: (prior.get(k, {}).get("date", 0) or prior.get(k, {}).get("failed", 0), k),
    )
    keys = [k for k in order if k.startswith("12")][:3] + [k for k in order if not k.startswith("12")][
        :48
    ]
    result = run(prior, [(k, counties[k]) for k in keys], cooldown)
    watch = {}
    for k, s in load(ROOT / "config/watch.json").items():
        old = monitors.get(k, {})
        if not allowed(old, day()):
            watch[k] = old
            continue
        try:
            layers = inventory(s)
            count = fetch(
                s["service"] + "/" + s["layer"] + "/query",
                dict(f="json", where="1=1", returnCountOnly="true"),
            )["count"]
            watch[k] = dict(
                layers=layers,
                segments=count,
                changed=count != s["baseline"] or layers.get(s["layer"]) != s["name"],
            )
        except Exception as exc:
            watch[k] = dict(failure(old, exc, day()), failed=True)
    save(target / "scout.json", dict(queries=result, cooldown=cooldown, monitors=watch, day=day()))


if __name__ == "__main__":
    counties = load(ROOT / "config/counties.json.gz")
    q = [(k, name) for k, name in counties.items() if k.startswith("12")]
    check(len(q) == 67, "Florida geography")
    save(ROOT / "config/scouts.json", run({}, q))
