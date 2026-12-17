"""One-shot regional cache for inspecting GitHub Releases on a POSIX host.

Only the tiny signed index and selected SGZ1 packages are used. Keep this cache
in its own private directory. Nothing here signs, serves or schedules anything.
"""

import argparse
import base64
import fcntl
import json
import os
import re
from pathlib import Path

import reader
import wire
from collect import get
from common import REGIONS, atomic, canonical, check, day, sha
from release import BASE, tag

HEAD = re.compile(r"edition-([1-9]\d{0,9})\.json", re.ASCII)
BLOB = re.compile(r"[a-f0-9]{64}\.sgz")


def durable(path, data):
    atomic(path, data)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def editions(root):
    return sorted((int(m[1]), path) for path in root.iterdir() if (m := HEAD.fullmatch(path.name)))


def read(path, cap):
    check(
        not path.is_symlink() and path.is_file() and path.stat().st_size <= cap, "invalid cache object"
    )
    return path.read_bytes()


def receipt(ref, authority):
    number, path = ref
    data = json.loads(read(path, 8192))
    check(
        data.keys() == {"signed", "regions", "checksum"}
        and data.pop("checksum") == sha(canonical(data)),
        "receipt damaged",
    )
    packet = base64.b64decode(data["signed"], validate=True)
    current = reader.index(packet, authority)
    selected = data["regions"]
    check(
        number == current.revision
        and selected
        and sorted(set(selected)) == selected
        and set(selected) <= REGIONS.keys(),
        "invalid receipt",
    )
    return current, set(selected)


def put_receipt(root, packet, current, selected):
    body = {"signed": base64.b64encode(packet).decode("ascii"), "regions": sorted(selected)}
    body["checksum"] = sha(canonical(body))
    durable(root / f"edition-{current.revision}.json", canonical(body))


def prune(root, authority):
    # Only matching objects inside the dedicated cache are managed. A second
    # receipt is for inspection/recovery, never an implicit rollback.
    saved = editions(root)
    keep = set()
    for item in saved[-2:]:
        catalog, selection = receipt(item, authority)
        keep.update(catalog.assets[name].digest for name in selection)
    for _, path in saved[:-2]:
        path.unlink()
    for path in root.iterdir():
        if BLOB.fullmatch(path.name) and path.stem not in keep:
            path.unlink()


def obtain(root, catalog, name, authority, fetch, stats):
    asset = catalog.assets[name]
    path = root / (asset.digest + ".sgz")
    if path.exists() and not path.is_symlink() and path.is_file() and path.stat().st_size == asset.size:
        packet = read(path, asset.size)
        if sha(packet) == asset.digest:
            return reader.package(packet, asset, catalog.issued, authority)
    check(fetch is not None, "missing or damaged package. Refresh online to repair")
    packet = fetch(f"{BASE}/download/{tag(catalog.revision)}/{asset.file}", limit=asset.size)
    snap = reader.package(packet, asset, catalog.issued, authority)
    durable(path, packet)
    stats["downloads"].append(asset.file)
    stats["bytes"] += len(packet)
    return snap


def sync(directory, regions=None, offline=False, *, today=None, fetch=get, authority=wire.AUTHORITY):
    today = day() if today is None else today
    requested = set(regions or ())
    check(requested <= REGIONS.keys(), "unknown regional selection")
    root = Path(directory)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    stats = {"downloads": [], "bytes": 0, "regions": {}}
    with (root / ".sync.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        saved = editions(root)
        prior, existing = receipt(saved[-1], authority) if saved else (None, set())
        if offline:
            check(prior and requested <= existing, "requested data unavailable offline")
            current, needed = prior, requested or existing
            fetch = None
        else:
            packet = fetch(f"{BASE}/latest/download/index.gmozones", limit=4096)
            current = reader.index(packet, authority)
            stats["bytes"] = len(packet)
            check(current.issued <= today <= current.until, "index expired or from future")
            if prior:
                reader.progress(prior, current)
            needed = existing | (requested or REGIONS.keys())
        for name in sorted(needed):
            snap = obtain(root, current, name, authority, fetch, stats)
            if not offline:
                check(snap.issued <= today <= snap.until, "invalid regional validity")
                if name in existing and prior.assets[name] != current.assets[name]:
                    earlier = obtain(root, prior, name, authority, fetch, stats)
                    reader.successor(earlier, snap)
            stats["regions"][name] = snap.availability(today)
        stats.update(revision=current.revision, index_current=current.issued <= today <= current.until)
        if not offline:
            if prior != current or existing != needed:
                put_receipt(root, packet, current, needed)
            prune(root, authority)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="dedicated local cache directory")
    parser.add_argument(
        "--region",
        action="append",
        choices=sorted(REGIONS),
        help="include this region and update installed regions (default all)",
    )
    parser.add_argument(
        "--offline", action="store_true", help="inspect installed data without network access"
    )
    args = parser.parse_args()
    print(json.dumps(sync(args.directory, args.region, args.offline), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
