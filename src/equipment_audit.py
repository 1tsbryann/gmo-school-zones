"""Recheck only existing catalog attributions. Never propose or ingest new radio patterns."""
import csv
import io
import re
from pathlib import Path

import equipment as feed

ASSIGNMENTS = feed.ROOT / "assignments.tsv"


def owners(path=ASSIGNMENTS):
    records = {}
    for row in path.read_text(encoding="utf-8").splitlines():
        key, expected = row.split("\t")
        feed.require(key not in records and expected.strip())
        records[key] = expected
    return records


def check_rules(body, expected):
    edition = feed.validate(body)
    assignments = {}
    for line in body.decode("ascii").splitlines()[1:]:
        key, _, _, kind, value, score, mode, *_ = line.split("\t")
        if kind not in {"OUI", "COMPANY_ID"}:
            continue
        for ref in value.split(","):
            assignment = (kind, ref.replace(":", "").upper())
            feed.require(assignment not in assignments, "duplicate vendor assignment")
            assignments[assignment] = key
        # Field-only association, registrant is withheld. Do not prompt on it alone.
        if expected.get(key) == "Private":
            feed.require(mode == "context" and int(score) < 20, "unconfirmed ownership")
    feed.require(set(expected) == set(assignments.values()), "incomplete attribution review")
    return edition, assignments


def compare(body, expected, ieee, bluetooth):
    edition, assignments = check_rules(body, expected)
    orgs = {}
    parsed = csv.DictReader(io.StringIO(ieee.decode("utf-8-sig")))
    for row in parsed:
        if row["Registry"] == "MA-L":
            ref = ("OUI", row["Assignment"].upper())
            if ref in assignments:
                feed.require(ref not in orgs, "ambiguous IEEE record")
                orgs[ref] = row["Organization Name"].strip()
    # Only the two scalar fields from the published list. Never evaluate YAML.
    for code, name in re.findall(
        r"^\s*- value: (0x[\da-fA-F]{4})[ \t]*\r?\n[ \t]+name: ([^\r\n]+)",
        bluetooth.decode("utf-8-sig"), re.M,
    ):
        ref = ("COMPANY_ID", code.upper())
        if ref in assignments:
            feed.require(ref not in orgs, "ambiguous Bluetooth record")
            orgs[ref] = name.strip().strip("'").replace("''", "'")
    changed = sorted({key for ref, key in assignments.items() if orgs.get(ref) != expected[key]})
    feed.require(not changed, "Check missing or changed registrants for " + ", ".join(changed))
    return f"Edition {edition} • {len(assignments)} assignments cross-checked against IEEE and Bluetooth SIG"


def published(packet, body, authority=feed.AUTHORITY):
    edition = feed.verify(packet, authority)
    feed.require(packet[feed.SIG_LEN:] == body, "published equipment file differs from main")
    return f"Public edition {edition} matches the approved catalog and signature"


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--ieee", type=Path)
    parser.add_argument("--bluetooth", type=Path)
    parser.add_argument("--published", type=Path)
    args = parser.parse_args()
    catalog = (feed.ROOT / "rules.tsv").read_bytes()
    if args.published:
        print(published(args.published.read_bytes(), catalog))
    else:
        feed.require(args.ieee and args.bluetooth, "supply both registries")
        print(compare(catalog, owners(), args.ieee.read_bytes(), args.bluetooth.read_bytes()))
