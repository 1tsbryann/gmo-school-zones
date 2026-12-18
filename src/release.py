"""Prepare, authenticate and recover independent downloadable release sets."""

import argparse
import json
import os
import re
import tempfile
from pathlib import Path

import accounting
import frontage
import reader
import wire
from collect import get
from common import (
    MIB,
    PROJECT,
    REGIONS,
    ROOT,
    atomic,
    canonical,
    check,
    day,
    iso,
    load,
    save,
    sha,
    unzip,
    zipbytes,
)
from metrics import totals

BASE = f"https://github.com/{PROJECT}/releases"
MANIFEST = "manifest.gmosig"
LIMITS = {
    "manifest.json": 65536,
    "index.gmozones": 4096,
    "monitor.json.gz": 8 * MIB,
    "NOTICE.md": 64 * 1024,
}
MAX_SET = 96 * MIB


def tag(number):
    check(type(number) is int and 0 < number < 2**31, "release version")
    return "db-" + str(number)


def files_for(entries, nearby=None, revision=None):
    check(set(entries) == set(REGIONS), "unexpected coverage region")
    names = dict(LIMITS)
    if nearby is not None:
        names.update(frontage.references(nearby, revision))
    for key, info in entries.items():
        seq = info["sequence"]
        check(type(seq) is int and 0 < seq < 2**31, "version")
        names[key + "-" + str(seq) + ".gmozones"] = wire.LIMIT
        names[key + ".json.gz"] = 16 * MIB
    return names


def parse_header(blob, authority=wire.AUTHORITY, expected=None):
    payload = wire.unseal(b"GMR1", blob, authority)
    doc = json.loads(payload)
    check(canonical(doc) == payload and doc["protocol"] in (1, 2), "manifest format")
    check(
        (doc["protocol"] == 2) == ("frontage" in doc)
        and ("frontage" not in doc or type(doc["frontage"]) is dict),
        "optional data version",
    )
    check(doc["repository"] == PROJECT and doc["tag"] == tag(doc["revision"]), "wrong publisher")
    check(expected is None or doc["revision"] == expected, "wrong version")
    check(re.fullmatch(r"[a-f0-9]{40}", doc["commit"]), "missing source revision")
    names = files_for(doc["packages"], doc.get("frontage"), doc["revision"])
    check(names.keys() - {"manifest.json"} == doc["assets"].keys(), "asset inventory")
    budget = 0
    for name, item in doc["assets"].items():
        check(
            0 < item["bytes"] <= names[name] and re.fullmatch("[0-9a-f]{64}", item["sha256"]),
            "invalid size or checksum",
        )
        budget += item["bytes"]
    check(budget <= MAX_SET, "total size limit")
    issued = day(doc["as_of_utc"])
    check(
        issued == doc["revision"] // 1000 and issued < day(doc["expires_utc"]) <= issued + 60,
        "invalid edition validity",
    )
    for code, meta in doc.get("frontage", {}).items():
        if meta["sequence"] == doc["revision"]:
            expected_asset = doc["assets"][frontage.file(code, doc["revision"])]
            check(expected_asset == {k: meta[k] for k in ("bytes", "sha256")}, "state asset mismatch")
    return doc


def prove_asset(blob, spec):
    check(len(blob) == spec["bytes"] and sha(blob) == spec["sha256"], "checksum mismatch")


def inventory(state, bodies):
    return {
        "protocol": 2 if "frontage" in state else 1,
        **(
            {"frontage": {k: frontage.descriptor(v) for k, v in state["frontage"].items()}}
            if "frontage" in state
            else {}
        ),
        "repository": PROJECT,
        "revision": state["revision"],
        "previous": state["prior"],
        "tag": tag(state["revision"]),
        "commit": state["commit"],
        "as_of_utc": iso(state["revision_day"]),
        "expires_utc": iso(state["until"]),
        "coverage": state["summary"],
        "packages": {
            name: {
                "sequence": snap["sequence"],
                "id": REGIONS[name],
                "file": f"{name}-{snap['sequence']}.gmozones",
                "schema": wire.schema(snap),
                "roads": len(snap["roads"]),
                "issued": iso(snap["issued"]),
                "until": iso(snap["until"]),
            }
            for name, snap in state["regions"].items()
        },
        "assets": {n: {"bytes": len(b), "sha256": sha(b)} for n, b in bodies.items()},
    }


def verify_bundle(folder, authority=wire.AUTHORITY, expected=None):
    header = (folder / MANIFEST).read_bytes()
    doc = parse_header(header, authority, expected)
    check((folder / "manifest.json").read_bytes() == canonical(doc), "manifest substitution")
    expected_files = {MANIFEST, "manifest.json", *doc["assets"]}
    check({p.name for p in folder.iterdir()} == expected_files, "partial or unexpected assets")
    bodies = {}
    for name, info in doc["assets"].items():
        path = folder / name
        check(
            path.is_file() and not path.is_symlink() and path.stat().st_size == info["bytes"],
            "invalid asset",
        )
        bodies[name] = path.read_bytes()
        prove_asset(bodies[name], info)

    state = json.loads(unzip(bodies["monitor.json.gz"], 48 * MIB))
    state["regions"] = {}
    blobs = {}
    catalog = reader.index(bodies["index.gmozones"], authority)
    for key, info in doc["packages"].items():
        blob = bodies[f"{key}-{info['sequence']}.gmozones"]
        compact = reader.package(blob, catalog.assets[key], catalog.issued, authority)
        check(len(compact.dates) == info["roads"], "decoded row count")
        payload = wire.unseal(b"SGZ1", blob, authority)
        snap = json.loads(unzip(bodies[key + ".json.gz"], 96 * MIB))
        check(
            snap["sequence"] == info["sequence"] and snap["region"] == key, "regional edition mismatch"
        )
        check(unzip(payload, 24 * MIB) == wire.data_body(snap), "binary does not match evidence")
        state["regions"][key] = snap
        blobs[key] = blob
    check(
        wire.unseal(b"SGI1", bodies["index.gmozones"], authority) == wire.catalog_body(state, blobs),
        "index does not match downloads",
    )
    check(
        doc == inventory(state, bodies) and totals(state)["US"] == state["summary"],
        "incorrect manifest statistics",
    )
    frontage.verify_set(state.get("frontage", {}), bodies, state["revision"], authority)
    accounting.validate(state)
    return state


def successor(before, after):
    check(
        after["prior"] == before.get("revision")
        and after["revision"] > before.get("revision", 0)
        and after["revision_day"] >= before.get("revision_day", 0),
        "wrong predecessor",
    )
    check(
        after["revision_day"] * 1000 < after["revision"] < (after["revision_day"] + 1) * 1000,
        "version allocation",
    )
    frontage.successor(before.get("frontage", {}), after.get("frontage", {}), after["revision"])
    for name, snapshot in after["regions"].items():
        prior = before.get("regions", {}).get(name)
        if not prior:
            check(snapshot["sequence"] == after["revision"], "unbound sequence")
            continue
        if snapshot["sequence"] == prior["sequence"]:
            check(snapshot == prior, "changed immutable edition")
            continue
        check(
            snapshot["sequence"] == after["revision"] and snapshot["issued"] == after["revision_day"],
            "non-incremental replacement",
        )
        from normalize import make_edition

        result = make_edition(
            name,
            snapshot["origins"],
            snapshot["roads"],
            prior,
            after["revision"],
            after["revision_day"],
            snapshot["retired"],
        )
        check(snapshot == result, "lost withdrawal or unnecessary resequence")


def make_bundle(state, output, private, commit, prior_folder=None, authority=wire.AUTHORITY):
    prior = verify_bundle(prior_folder, authority) if prior_folder else {}
    successor(prior, state)
    check(re.fullmatch("[a-f0-9]{40}", commit), "noncanonical source revision")
    state = {
        **state,
        "commit": commit,
        "summary": totals(state)["US"],
        "previous_summary": prior.get("summary"),
    }
    extra = {}
    if "frontage" in state:
        state["frontage"] = frontage.publish(state["frontage"], extra, state["revision"], private)
    other = {k: v for k, v in state.items() if k != "regions"}
    bodies = {
        **extra,
        "monitor.json.gz": zipbytes(canonical(other)),
        "NOTICE.md": (ROOT / "notices/NOTICE.md").read_bytes(),
    }
    blobs = {}
    for key, snap in state["regions"].items():
        filename = f"{key}-{snap['sequence']}.gmozones"
        ref = prior.get("regions", {}).get(key)
        if ref and ref["sequence"] == snap["sequence"]:
            # Preserve digest even across a change in system gzip implementation.
            raw = (prior_folder / filename).read_bytes()
        else:
            raw = wire.pack(snap, private)
        blobs[key] = bodies[filename] = raw
        bodies[key + ".json.gz"] = zipbytes(canonical(snap))
    bodies["index.gmozones"] = wire.seal(b"SGI1", wire.catalog_body(state, blobs), private)
    manifest = canonical(inventory(state, bodies))
    bodies["manifest.json"] = manifest
    bodies[MANIFEST] = wire.seal(b"GMR1", manifest, private)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        dest = Path(tmp) / "bundle"
        for name, data in bodies.items():
            atomic(dest / name, data)
        verified = verify_bundle(dest, authority, state["revision"])
        check(verified == state, "round trip failed")
        dest.rename(output)
    return state


def pull(folder, version=None, fetch=get, authority=wire.AUTHORITY):
    """Public client. No API token, mutable paths only for discovery."""
    start = "latest/download" if version is None else "download/" + tag(version)
    packet = fetch(f"{BASE}/{start}/{MANIFEST}", limit=65536)
    doc = parse_header(packet, authority, version)
    stable = BASE + "/download/" + doc["tag"] + "/"
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        dest = Path(tmp) / "bundle"
        atomic(dest / MANIFEST, packet)
        for name, limit in files_for(doc["packages"], doc.get("frontage"), doc["revision"]).items():
            data = fetch(stable + name, limit=limit, delay=0.06)
            if name == "manifest.json":
                check(data == canonical(doc), "plain manifest mismatch")
            else:
                prove_asset(data, doc["assets"][name])
            atomic(dest / name, data)
        state = verify_bundle(dest, authority, version)
        dest.rename(folder)
    return state


def sign_current(candidate, output, prior, commit):
    secret = os.environ.pop("GMO_ZONES_SIGNER")
    try:
        check(candidate["revision_day"] == day(), "candidate day changed, rebuild")
        check(
            any(x.get("success") for x in candidate["feeds"].values()),
            "offline-only test cannot publish",
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "key"
            atomic(path, secret.encode())
            make_bundle(candidate, output, path, commit, prior)
    finally:
        del secret


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["sign", "verify", "pull"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--prior", type=Path)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--version", type=int)
    args = parser.parse_args()
    if args.action == "pull":
        state = pull(args.folder, args.version)
    elif args.action == "verify":
        state = verify_bundle(args.folder)
    else:
        sign_current(load(args.candidate), args.folder, args.prior, os.environ["GITHUB_SHA"])
        state = verify_bundle(args.folder)
    print(tag(state["revision"]), state["summary"])
    if args.save:
        save(args.save, state)


if __name__ == "__main__":
    main()
