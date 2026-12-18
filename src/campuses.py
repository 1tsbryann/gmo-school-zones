"""Rebuild the federal school reference index. It never supplies road geometry or limits."""

import io
import struct
import zipfile
from collections import defaultdict

from collect import get
from common import MIB, ROOT, STATES, check, e7, save, sha

DATA = [
    ("PUBLICSCH_2425", "NCESSCH", "9dc51ecd5cdf6e38bdb679f7ac95e2bf73ee3fb48718b8612cf830800cffb288"),
    ("PRIVATESCH_2324", "PPIN", "94271f590036600c869e864467807b54eee75bf6fa98b1a850c289669116d073"),
]


def read(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if "Shapefile_SCH.zip" in archive.namelist():
            yield from read(archive.read("Shapefile_SCH.zip"))
            return
        (item,) = [k for k in archive.namelist() if k.lower().endswith(".dbf")]
        buf = archive.read(item)
    n, header, width = struct.unpack_from("<IHH", buf, 4)
    fields, off = {}, 1
    for p in range(32, header - 1, 32):
        key = buf[p : p + 11].split(b"\0")[0].decode()
        fields[key] = slice(off, off + buf[p + 16])
        off += buf[p + 16]
    check(off == width and 15000 < n < 130000 and header + n * width <= len(buf), "school schema")
    for i in range(n):
        row = buf[header + i * width : header + (i + 1) * width]
        check(row[0] == 32, "retired location")
        yield {k: row[s].decode("latin1").strip() for k, s in fields.items()}


def compile_points(fetch):
    states = defaultdict(list)
    from common import load

    names = {c: [] for c, url in load(ROOT / "config/programs.json").values()}
    for dataset, ident, digest in DATA:
        data = fetch(dataset)
        check(sha(data) == digest, "review NCES edition change")
        seen = set()
        for r in read(data):
            if r["STFIP"] not in STATES or "VIRTUAL" in r["NAME"] or "ONLINE SCHOOL" in r["NAME"]:
                continue
            key = r[ident]
            if len(r["CNTY"]) == 3:
                r["CNTY"] = r["STFIP"] + r["CNTY"]
            check(len(r["CNTY"]) == 5 and r["CNTY"].startswith(r["STFIP"]), "county format")
            if r["CNTY"] in names:
                names[r["CNTY"]].append([ident[0] + key, r["NAME"]])
            check(key and key not in seen, "duplicate NCES reference")
            seen.add(key)
            coords = e7(float(r["LON"]), float(r["LAT"]))
            states[STATES[r["STFIP"]]].append([ident[0] + key, *coords, r["STREET"], r["CNTY"]])
    check(set(states) == set(STATES.values()), "incomplete NCES inventory")
    save(ROOT / "config/program-names.json.gz", names)
    save(ROOT / "config/campuses.json.gz", {k: sorted(v) for k, v in states.items()})


if __name__ == "__main__":
    compile_points(
        lambda name: get(
            "https://nces.ed.gov/programs/edge/data/EDGE_GEOCODE_" + name + ".zip", limit=45 * MIB
        )
    )
