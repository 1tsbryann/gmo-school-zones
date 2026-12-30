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


def attach_backups(results, feeds, today):
    """A secondary roster can confirm a mention or flag it for review, never renew a road."""
    for name, ref in load(ROOT / "config/program-backups.json").items():
        main = results[name]
        if not main.get("error"):
            continue
        if "feed" in ref:
            observation = feeds[ref["feed"]]
            available = observation.get("digest") == ref["digest"]
            sites = ref["sites"]
        else:
            observation = results[ref["bulletin"]]
            available = True
            sites = observation.get("sites", [])
        success = observation.get("success")
        valid = bool(available and success and 0 <= today - success <= ref["maxAge"]
                     and not observation.get("error") and not observation.get("changed_projection"))
        # Do not mutate a carried-forward prior release in place.
        results[name] = dict(main, backup=dict(
            label=ref["label"], url=ref["url"], success=success, usable=valid,
            sites=sites if valid else [],
        ))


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
        bulletin = data["programs"].get(record.get("bulletin"), {})
        aliases = record.get("aliases", []) + data.get("states", {}).get(code, {}).get(
            "road_aliases", []
        )
        if bulletin.get("success"):
            aliases = aliases + record.get("paired", [])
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
        address_grounds = {}
        for c in active:
            for ident, (_, addr, _) in screen.near(c[6], 100).items():
                if addr and addr[0].isdigit() and tuple(addr[1:]) == screen.address(c[2]):
                    address_grounds.setdefault(ident, set()).update(c[5].items())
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
            backup = status.get("backup", {})
            if backup.get("usable"):
                entry["backupMatch"] = site in backup["sites"]
                # Withdrawals on a successful primary always take precedence.
                # An authorization list cannot prove enforcement or absence.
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
            if bulletin.get("success") and site not in bulletin.get("sites", []):
                entry["status"] = "recheck source"
                continue
            if (status.get("table") and status["table"] == record.get("table")) or (
                not record.get("table") and site in bulletin.get("sites", [])
            ):
                for row in block_rows(
                    record,
                    site,
                    alias,
                    area,
                    code,
                    names[area],
                    url,
                    checked,
                    end,
                    now,
                    data.get("states", {}).get(code, {}).get("block_watch"),
                ):
                    added[row["id"]] = row
                    entry["matched"].append(uid(row))
                if entry["matched"]:
                    entry["status"] = "reviewed block caution"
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
                        matches(c, other_names, aliases)
                        and metres(c[6]) <= 750
                        and site in screen.near(c[6], 250)
                    ):
                        anchors.update(c[5].items())
            if not anchors:
                anchors = address_grounds.get(site, set())
            for clip in active:
                way, version, road, county, travel, places, line = clip
                if (
                    not matches(clip, alias, aliases)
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


def monitor_blocks(code, path):
    """Treat renamed cross streets and moved nodes as changes even if the target road is unchanged."""
    from common import STATES
    from frontage import survey

    feeds = load(ROOT / "config/programs.json")
    refs = {}
    for name, r in load(ROOT / "config/approaches.json").items():
        if STATES[feeds[name][0][:2]] == code:
            for segment in r.get("blocks", {}).get("rows", []):
                refs.update(segment["refs"])
    return survey(path, refs) if refs else {}


def matches(clip, names, aliases):
    way, version, road = clip[:3]
    return street(road) in names or any(
        (way, version, road) == (a["way"], a["version"], a["road"]) and street(a["alias"]) in names
        for a in aliases
    )


def block_rows(record, site, names, area, code, county, url, checked, end, now, observed):
    from community import simple_line
    from common import metres
    from screen import near

    blocks = record.get("blocks", {})
    for b in blocks.get("rows", []):
        if b["site"] != site or street(b.get("street", b["road"])) not in names:
            continue
        line = b["line"]
        if "street" in b:
            point = near(line, 75).get(site)
            if (
                not point
                or not point[1]
                or not point[1][0].isdigit()
                or street(" ".join(point[1][1:])) not in names
            ):
                continue
            check(
                any(
                    b["refs"].get("w" + str(a["way"])) == a["version"]
                    and a["road"] == b["road"]
                    and street(a["alias"]) in names
                    for a in record.get("aliases", [])
                ),
                "unverified block alias",
            )
        check(
            2 <= len(line) <= 128
            and simple_line(line)
            and 40 <= metres(line) <= 750
            and site in near(line, 750),
            "unsupported road block",
        )
        check(b["refs"] and b["refs"].keys() == b["watch"].keys(), "unmonitored block")
        if observed is not None and any(observed.get(k) != h for k, h in b["watch"].items()):
            continue
        d = b["direction"]
        y, x = line[0]
        v, u = line[-1]
        check(
            d == "both" or {"east": u - x, "west": x - u, "north": v - y, "south": y - v}.get(d, 0) > 0,
            "wrong approach",
        )
        until = min(end, blocks["vintage"] + 90)
        if not blocks["vintage"] <= now <= until:
            continue
        yield dict(
            id="block-" + sha(canonical([code, area, b["road"], line, d]))[:24],
            src="osm",
            state=code,
            fips=area,
            county=county,
            road=b["road"],
            line=line,
            direction="both" if d == "both" else "forward",
            activation="unknown",
            reviewed=max(checked, blocks["vintage"]),
            until=until,
            evidence=dict(
                program=url,
                sites=[site],
                vintage=blocks["vintage"],
                bounds=b["bounds"],
                ways=b["refs"],
                addressSource=b.get("address_source"),
                direction=d,
            ),
            **{"class": "community"},
        )


def mapped_aliases(code, path):
    """Only consider exact alternate names on the same reviewed, versioned frontage way."""
    from common import STATES
    import frontage

    feeds = load(ROOT / "config/programs.json")
    wanted = {}
    for name, r in load(ROOT / "config/approaches.json").items():
        county = feeds[name][0]
        if STATES[county[:2]] == code:
            wanted.setdefault(county, set()).update(
                street(x) for _, names in r["approaches"] for x in names.split("/")
            )
    if not wanted:
        return []
    import osmium as osm

    ids = {c[0]: (c[1], c[2], c[3]) for c in frontage.seed(code)[1]["rows"] if c[3] in wanted}
    result = []
    for feature in frontage.parts(path, osm.osm.WAY, ids):
        version, road, area = ids[feature.id]
        if feature.version != version or feature.tags.get("name") != road:
            continue
        for field in ("alt_name", "name_1", "official_name", "loc_name"):
            for value in feature.tags.get(field, "").split(";"):
                if (
                    0 < len(value) < 120
                    and street(value) in wanted[area]
                    and street(value) != street(road)
                ):
                    row = dict(way=feature.id, version=version, road=road, alias=value)
                    if row not in result:
                        result.append(row)
    return result
