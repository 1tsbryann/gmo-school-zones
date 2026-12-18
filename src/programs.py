"""Track school mentions on agency program pages. Never infer endpoints or enforcement."""

import http.client
import re
from html import unescape

import collect
from common import ROOT, canonical, check, load, sha


def phrase(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def table_hash(raw):
    """Detect changes to municipal road, block and direction tables independently of school mentions."""
    rows = []
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", raw.decode("utf-8", "replace"), re.I | re.S):
        cells = [
            " ".join(unescape(re.sub("<[^>]+>", " ", cell)).split()).casefold()
            for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)
        ]
        if len(cells) >= 2:
            rows.append(cells)
    return sha(canonical(sorted(rows))) if rows else None


def scan(raw, county):
    text = raw.decode("utf-8", "replace")
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.I | re.S)
    text = re.sub(r"\bmagnet\s+", "", phrase(unescape(re.sub("<[^>]+>", " ", text))))
    check("school" in text and ("speed" in text or "camera" in text), "unexpected program page")
    found = set()
    for ident, name in load(ROOT / "config/program-names.json.gz")[county]:
        stem = re.sub(r" (school|center|es|ms|hs)$", "", phrase(name))
        stem = re.sub(r"\bmagnet\s+", "", stem)
        if len(stem) >= 10 and len(stem.split()) >= 2 and (" " + stem + " ") in (" " + text + " "):
            found.add(ident)
    check(found, "program roster unavailable")
    return sorted(found)


def monitor(before, today, fetch=collect.get):
    result = {}
    for name, (county, url) in load(ROOT / "config/programs.json").items():
        old = before.get(name, {})
        if old.get("url") == url and (
            old.get("error") == "HTTP 401" or not collect.allowed(old, today)
        ):
            result[name] = old
            continue
        if today < old.get("checked", 0) + (1 if old.get("error") else 7) and old.get("url") == url:
            result[name] = old
            continue
        try:
            raw = fetch(url, limit=2 * 1024 * 1024)
            sites = scan(raw, county)
            result[name] = dict(
                url=url,
                checked=today,
                success=today,
                sites=sites,
                table=table_hash(raw),
                hash=sha(canonical(sites)),
                missing=sorted(set(old.get("sites", [])) - set(sites)),
            )
        except (ValueError, OSError, http.client.HTTPException, KeyError) as e:
            result[name] = dict(
                collect.failure(old if old.get("url") == url else {}, e, today), url=url
            )
    return result


def street(value):
    import screen

    return tuple(re.sub(r"^(\d+)(?:ST|ND|RD|TH)$", r"\1", part) for part in screen.address(value))


def shared_ground(target, anchors):
    # Require an unambiguous, version-identical polygon on a second independently listed street.
    return len(target) == 1 and len(anchors) == 1 and set(target.items()) == anchors


def reconcile(data, roads):
    """Cross-check reviewed approach facts independently of the school's street address.

    Only an existing, current mapped frontage on that exact street may support an
    extra caution. A mention or a school point cannot generate a centerline.
    """
    import frontage
    import screen
    from common import STATES, day, metres, uid

    now = data["revision_day"]
    feeds = load(ROOT / "config/programs.json")
    names = load(ROOT / "config/counties.json.gz")
    audit = []
    added = {}
    for name, record in load(ROOT / "config/approaches.json").items():
        area, url = feeds[name]
        url = record.get("source", url)
        code = STATES[area[:2]]
        status = data["programs"].get(name, {})
        checked = day(record["checked"])
        check(1 <= record["days"] <= 120, "unbounded review")
        meta = data["frontage"][code]
        end = min(checked + record["days"], meta["until"])
        stale = set(status.get("missing", []))
        basis, seed = frontage.seed(code)
        check(basis == meta["basis"], "frontage inventory drift")
        withdrawn = set(meta["retired"])
        active = [r for r in seed["rows"] if r[3] == area and frontage.label(r) not in withdrawn]
        current = [r for r in roads if r.get("fips") == area and r["until"] >= now]
        for site, street_list in record["approaches"]:
            alias = {street(k) for k in street_list.split("/")}
            entry = dict(
                site=site,
                street=street_list,
                url=url,
                checked=checked,
                until=end,
                matched=[],
                status="review",
            )
            audit.append(entry)
            if (
                not checked <= now <= end
                or site in stale
                or (status.get("success", 0) >= checked and site not in status.get("sites", []))
            ):
                entry["status"] = "recheck source"
                continue
            if (
                record.get("table")
                and status.get("success", 0) >= checked
                and status.get("table") != record["table"]
            ):
                entry["status"] = "recheck source"
                continue
            if [site, street_list] in record.get("review_only", []):
                entry["status"] = "review direction"
                continue
            for feed, info in data.get("feeds", {}).items():
                for hit in info.get("sign_checks", []):
                    if hit["site"] == site and hit["street"] == street_list:
                        entry.setdefault("signReview", []).append(
                            dict(hit, feed=feed, asOf=info["success"], held=bool(info.get("error")))
                        )
            hits = [
                uid(r)
                for r in current
                if street(r["road"]) in alias and site in screen.near(r["line"], 250)
            ]
            if hits:
                entry.update(status="existing street nearby", matched=sorted(hits))
                continue
            anchors = set()
            for other, road_name in record["approaches"]:
                if (
                    other != site
                    or road_name == street_list
                    or [other, road_name] in record.get("review_only", [])
                ):
                    continue
                other_names = {street(k) for k in road_name.split("/")}
                for c in active:
                    if (
                        street(c[2]) in other_names
                        and metres(c[6]) <= 750
                        and site in screen.near(c[6], 250)
                    ):
                        anchors.update(c[5].items())
            for clip in active:
                way, version, road, county, travel, places, line = clip
                if (
                    street(road) not in alias
                    or metres(line) > 750
                    or (
                        site not in screen.near(line, 250)
                        and not (shared_ground(places, anchors) and site in screen.near(line, 500))
                    )
                ):
                    continue
                ident = "approach-" + frontage.label(clip)
                row = dict(
                    id=ident,
                    src="osm",
                    state=code,
                    fips=area,
                    county=names[area],
                    road=road,
                    line=line,
                    direction=travel,
                    activation="unknown",
                    reviewed=max(checked, meta["vintage"]),
                    until=end,
                    evidence=dict(
                        way=way,
                        version=version,
                        vintage=meta["vintage"],
                        program=url,
                        sites=[],
                        grounds=places,
                    ),
                )
                row["class"] = "community"
                stored = added.setdefault(ident, row)
                stored["evidence"]["sites"].append(site)
                entry["matched"].append(uid(row))
                entry["status"] = "campus road caution"
    data["approaches"] = audit
    return list(added.values())


def sign_checks(spec, observations):
    """Review leads only. Never extend geometry or infer enforcement from signs."""
    import screen

    targets = {}
    for record in load(ROOT / "config/approaches.json").values():
        for site, label in record["approaches"]:
            for alias in label.split("/"):
                targets.setdefault(street(alias), set()).add((site, label))
    result = []
    for key, row in sorted(observations.items()):
        if any(row["fields"].get(k) != v for k, v in spec["sign_require"].items()):
            continue
        name = row["fields"][spec["sign_field"]]
        if not isinstance(name, str):
            continue
        candidates = targets.get(street(name.partition("@")[0]), ())
        if not candidates:
            continue
        point = row["paths"][0][0]
        nearby = screen.near([point, point], 1000)
        for site, label in sorted(candidates):
            if site in nearby:
                result.append(
                    dict(site=site, street=label, observation=key, metres=round(nearby[site][0]))
                )
    return result
