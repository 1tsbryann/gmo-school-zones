"""Refresh dated enforcement documents only within reviewed agency and geographic scopes."""

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from municipal import feed as municipal
from municipal.inventory import AgencyPage, fingerprint, HEADING, require, sha
from municipal.roads import alternative_names, boundary, junctions, street
from document_text import _run
from discover import registered_reader


def pdf_table(raw, policy, today):
    """Read complete dated columns. Approval by itself does not activate anything."""
    require(raw.startswith(b"%PDF-") and b"%%EOF" in raw[-512:], "incomplete agency PDF")
    text = _run("pdftotext", ["-q", "-layout", "-enc", "UTF-8", "-l", "50", "-", "-"], raw).decode()
    require(text.endswith("\f") and 1 <= text.count("\f") < 50, "missing or excessive pages")
    expected = (
        "No. Municipality Intersection Name "
        + policy["agencyHeader"]
        + " Approval Date Installation Date Warning Period Enforcement"
    )
    number = 0
    rows = []
    stamp = re.findall(r"(?m)^Last updated - [A-Za-z]+ 20[0-9]{2} *$", text[:-1])
    require(len(stamp) == 1, "missing or ambiguous edition")
    as_of = dt.datetime.strptime(stamp[0].strip(), "Last updated - %B %Y").date()
    edition = None
    for pg, page in enumerate(text[:-1].split("\f"), 1):
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        require(lines and " ".join(lines[0].split()) == expected, "enforcement schema changed")
        for line in lines[1:]:
            require(not edition, "rows after update stamp")
            if line.startswith("Last updated - "):
                edition = dt.datetime.strptime(line, "Last updated - %B %Y").date()
                require(0 <= (today - edition).days <= 395, "inventory needs renewal")
                continue
            cols = re.split(r"\s{2,}", line)
            number += 1
            require(len(cols) in (4, 7) and int(cols[0]) == number, "lost or partial PDF row")

            def when(s):
                return dt.datetime.strptime(s, "%m/%d/%Y").date()

            approved = when(cols[3])
            opening = None
            if len(cols) == 7:
                install = when(cols[4])
                opening = when(cols[-1])
                require(
                    approved <= install <= opening and re.fullmatch(r"[0-9]{1,3} Days", cols[5]),
                    "invalid dates",
                )
            if cols[1] != policy["agency"]:
                continue
            pair = re.split(r" & | and ", cols[2])
            require(
                len(pair) == 2 and all(re.fullmatch("[A-Za-z0-9 .'-]{2,68}", part) for part in pair),
                "unclear street pair",
            )
            require(
                not re.search(
                    r"\b(?:ramp|only|turn|closed|removed|expired|planned|speed|bound|[nsew]b)\b",
                    cols[2],
                    re.I,
                ),
                "movement qualifier",
            )
            # An installation must have reached both the declared enforcement
            # date and end of its warning period before it can be reviewed.
            ready = (
                opening and max(opening, install + dt.timedelta(days=int(cols[5].split()[0]))) < as_of
            )
            rows.append(
                (
                    (*pair, None, "confirmed" if ready else "planned"),
                    dict(
                        page=pg,
                        row=number,
                        approval=approved.isoformat(),
                        enforcement=opening.isoformat() if opening else None,
                    ),
                )
            )
    require(edition and len(rows) >= policy["minimum"], "missing date or agency")
    return rows, dict(rosterMonth=edition.isoformat(), publisherRows=number)


def notice(raw, policy, today):
    """Parse a dated police release. Only previously reviewed activations may clear."""
    from document_text import _Visible

    page = _Visible()
    page.feed(raw.decode("utf-8-sig"))
    page.close()
    visible = " ".join(" ".join(page.parts).split())
    text = AgencyPage.parse(raw)
    require(
        re.search("red light traffic enforcement", text, re.I)
        and re.search(r"\b30-day warning period\b", text, re.I)
        and "<suppressed>" not in text
        and not re.search(
            r"\b(?:suspended|ended|delayed|postponed|deactivated|cancelled|canceled|relocated|"
            r"removed|withdrawn|no longer|retired|discontinued|inactive|terminated|paused|disabled|"
            r"halted|suspension|offline|shut down|ceased|camera program closed)\b",
            text,
            re.I,
        ),
        "activation evidence changed",
    )
    hits = re.findall(
        r"\bcamera units? will go live on ([A-Za-z]+ \d{1,2}, 20\d\d), at ([^.]+)\.", text, re.I
    )
    require(
        len(hits) == 1 and not page.skip and hits[0][1] in visible and hits[0][0] in visible,
        "ambiguous or hidden activation",
    )
    launch = dt.datetime.strptime(hits[0][0], "%B %d, %Y").date()
    require(launch + dt.timedelta(days=30) < today, "warning period")
    direction = r"\((northbound|southbound|eastbound|westbound)\)"
    street_name = r"([A-Za-z0-9 '-]{3,65})"
    parts = hits[0][1].split(" and ")
    rows = []

    def add(a, b, d):
        require(
            not re.search(r"\b(?:at|and|ramp|turn|near|only|except)\b", a + " " + b, re.I),
            "unclear movement",
        )
        rows.append(((a, b, HEADING[d[0].upper()], "confirmed"), dict(start=launch.isoformat())))

    full = re.fullmatch(
        r"(?:Route \d+ )?" + street_name + r" and " + street_name + " " + direction, hits[0][1], re.I
    )
    if full:
        add(*full.groups())
    else:
        for part in parts:
            m = re.fullmatch(street_name + " " + direction + " at " + street_name, part, re.I)
            require(m, "unrecognized movement")
            a, d, b = m.groups()
            add(a, b, d)
    return rows, dict(activation=launch.isoformat())


def collect(spec, today=municipal.TODAY, get=municipal.get):
    end = dt.date.fromisoformat(spec["reviewThrough"])
    require(today <= end, "agency review expired")
    policy = spec["parse"]
    # Pin only the reviewed document. Federal archive retrieval uses its own transport.
    fetch = (
        registered_reader({spec["url"]})
        if get is municipal.get and policy.get("transport") == "pinned"
        else get
    )
    raw = fetch(spec["url"])
    parse = {"launch-notice": notice, "enforcement-table": pdf_table}[policy["kind"]]
    rows, info = parse(raw, policy, today)
    receipt = fingerprint(rows)
    # Dated notices are static evidence. Require renewed review on edits.
    if policy["kind"] == "launch-notice":
        require(receipt == policy.get("receipt"), "activation facts changed")
    src = {k: v for k, v in spec.items() if k != "parse"}
    src.update(
        info,
        receipt=receipt,
        policyDigest=fingerprint(spec),
        date=today.isoformat(),
        reported=len(rows),
    )
    if policy["kind"] == "enforcement-table":
        src.update(documentSha256=sha(raw))
        end = min(end, dt.date.fromisoformat(src["rosterMonth"]) + dt.timedelta(days=395))
    if "subdivision" in src:
        county = src["county"]
        checks = {}

        def load(kind, area, limit):
            base, url = municipal.census(src["roadEdition"], area, kind)
            buf = get(url, limit)
            checks[kind] = dict(url=url, sha256=sha(buf))
            return base, buf

        require(src["subdivision"].startswith(county), "municipality outside county")
        rings = boundary(*load("COUSUB", county[:2], 32_000_000), src["subdivision"])
        names = {street(term) for r, _ in rows for term in r[:2]}
        aliases = alternative_names(*load("FEATNAMES", county, 24_000_000), names)
        graph = junctions(
            *load("EDGES", county, 65_000_000),
            names,
            src["bounds"],
            rings,
            aliases,
            place_boundary=True,
        )
        src["geometrySources"] = checks
    else:
        graph = municipal.coordinates(src, [r for r, _ in rows], get)
    records = []
    for row, detail in rows:
        item = municipal.record(src, row, graph, min(end, today + dt.timedelta(days=90)))
        records.append(dict(item, **detail))
    src["statusCounts"] = dict(Counter(r["status"] for r in records))
    result = dict(sources=[src], records=records)
    municipal.check(spec, result)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--only")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    out = dict(sources=[], records=[])
    for spec in json.loads((HERE / "sources.json").read_text()):
        key = spec["id"]
        require(re.fullmatch("dated-[a-z-]+", key), "invalid identifier")
        if args.only and key != args.only:
            continue
        if args.refresh:
            data = collect(spec)
        else:
            data = json.loads((HERE / (key + ".json")).read_text())
            municipal.check(spec, data)
        for k in out:
            out[k].extend(data[k])
    require(out["sources"], "unknown agency")
    args.out.write_text(json.dumps(out, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
