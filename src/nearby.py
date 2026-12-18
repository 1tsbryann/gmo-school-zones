"""Install or inspect optional state campus frontage on a POSIX host.

There are no traffic restrictions in this layer. The cache is independent of
the road index. An edition receipt commits the complete selected state set.
"""

import argparse
import base64
import fcntl
import json
import re
from pathlib import Path

import frontage
import release
import update
import wire
from collect import get
from common import FIPS, canonical, check, day, sha

BLOB = re.compile("[a-f0-9]{64}[.]gmosites")
LIMIT = 65536


def checked(packet, authority, revision=None):
    doc = release.parse_header(packet, authority, revision)
    check("frontage" in doc, "edition has no campus layer")
    return doc


def receipt(ref, authority):
    number, path = ref
    body = json.loads(update.read(path, 2 * LIMIT))
    check(
        body.keys() == {"signed", "states", "checksum"}
        and body.pop("checksum") == sha(canonical(body)),
        "damaged frontage receipt",
    )
    doc = checked(base64.b64decode(body["signed"], validate=True), authority, number)
    keys = body["states"]
    check(keys and sorted(set(keys)) == keys and set(keys) <= FIPS.keys(), "incorrect state list")
    return doc, set(keys)


def prune(root, authority):
    saved = update.editions(root)
    keep = set()
    for item in saved[-2:]:
        doc, selected = receipt(item, authority)
        keep.update(doc["frontage"][k]["sha256"] for k in selected)
    for _, path in saved[:-2]:
        path.unlink()
    for path in root.iterdir():
        if BLOB.fullmatch(path.name) and path.stem not in keep:
            path.unlink()


def obtain(root, name, meta, fetch, authority, stats):
    dest = root / (meta["sha256"] + ".gmosites")
    if dest.is_file() and not dest.is_symlink() and dest.stat().st_size == meta["bytes"]:
        data = update.read(dest, frontage.CAP)
        if sha(data) == meta["sha256"]:
            return frontage.verify(name, meta, data, authority)
    check(fetch is not None, "missing or damaged campus data. Refresh online to repair")
    number = meta["sequence"]
    filename = frontage.file(name, number)
    data = fetch(f"{release.BASE}/download/{release.tag(number)}/{filename}", limit=meta["bytes"])
    report = frontage.verify(name, meta, data, authority)
    update.durable(dest, data)
    stats["bytes"] += len(data)
    stats["downloads"].append(filename)
    return report


def progress(prior, new):
    check(new["revision"] >= prior["revision"], "rollback")
    if new["revision"] == prior["revision"]:
        check(new == prior, "conflicting signed edition")
        return
    check(new["previous"] >= prior["revision"], "unrelated release")
    for k, old in prior["frontage"].items():
        current = new["frontage"][k]
        if current != old:
            check(
                current["sequence"] > prior["revision"] and current["vintage"] > old["vintage"],
                "stale state package",
            )


def sync(directory, states=(), offline=False, *, today=None, fetch=get, authority=wire.AUTHORITY):
    today = day() if today is None else today
    requested = set(states)
    check(requested <= FIPS.keys(), "unknown state")
    root = Path(directory) / "frontage"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    stats = {
        "bytes": 0,
        "downloads": [],
        "states": {},
        "advisory": "School proximity only. No restrictions.",
    }
    with (root / ".sync.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = update.editions(root)
        prior, existing = receipt(saved[-1], authority) if saved else (None, set())
        if offline:
            check(prior and requested <= existing, "state has not been installed")
            fetch = None
            current, needed = prior, requested or existing
        else:
            needed = requested | existing
            check(needed, "choose one or more states on first install")
            packet = fetch(f"{release.BASE}/latest/download/{release.MANIFEST}", limit=LIMIT)
            current = checked(packet, authority)
            stats["bytes"] = len(packet)
            check(
                day(current["as_of_utc"]) <= today <= day(current["expires_utc"]),
                "expired or future release",
            )
            if prior:
                progress(prior, current)
        for key in sorted(needed):
            meta = current["frontage"][key]
            report = obtain(root, key, meta, fetch, authority, stats)
            if not offline and key in existing and prior["frontage"][key] != meta:
                old = obtain(root, key, prior["frontage"][key], fetch, authority, stats)
                check(set(old["retired"]) <= set(report["retired"]), "lost withdrawal history")
            active = report["vintage"] <= today <= report["until"]
            stats["states"][key] = dict(
                sequence=meta["sequence"],
                vintage=meta["vintage"],
                until=meta["until"],
                current=active,
                available=report["count"] if active else 0,
                retired=len(report["retired"]),
            )
        stats.update(
            revision=current["revision"],
            index_current=day(current["as_of_utc"]) <= today <= day(current["expires_utc"]),
        )
        if not offline:
            if current != prior or needed != existing:
                body = {"signed": base64.b64encode(packet).decode("ascii"), "states": sorted(needed)}
                body["checksum"] = sha(canonical(body))
                update.durable(root / f"edition-{current['revision']}.json", canonical(body))
            prune(root, authority)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="dedicated cache directory")
    parser.add_argument(
        "--state",
        action="append",
        choices=sorted(FIPS),
        default=[],
        help="add this state and refresh installed states",
    )
    parser.add_argument("--offline", action="store_true", help="inspect local states only")
    args = parser.parse_args()
    print(json.dumps(sync(args.directory, args.state, args.offline), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
