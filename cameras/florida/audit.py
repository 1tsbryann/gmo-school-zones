"""Repeat review against the state's annual report or independently check federal geometry.

Run with --annual report.pdf (pdftotext) or --edges TIGER_ZIP_DIR (pyshp).
Review any new evidence before updating the offline snapshot.
"""

import argparse
import collections
import datetime as dt
import math
import re
import subprocess
import zipfile
from pathlib import Path

from feed import RECEIPTS, build, digest, require


def canonical(city):
    return city.strip().split(" - ")[0].removesuffix(" B O C C")


def annual(path, data):
    require(digest("state", path.read_bytes()) == RECEIPTS["state"], "unreviewed report")
    text = subprocess.check_output(["pdftotext", "-layout", str(path.resolve()), "-"]).decode()
    sources = {s["id"]: s for s in data["sources"] if s["id"].startswith("fl-state-")}
    cities = {s["jurisdiction"] for s in sources.values()}
    for number, field in [(11, "reportedCameras"), (13, "reported")]:
        section = text.split(f"\fQuestion {number}:", 1)[1].split("\f", 1)[0]
        actual = {}
        for match in re.finditer(r"^([^\n]+?) {2,}(\d+)[ \t]*$", section, re.M):
            city = canonical(match[1])
            if city in cities:
                require(city not in actual, "duplicate jurisdiction")
                actual[city] = int(match[2])
        require(actual == {s["jurisdiction"]: s[field] for s in sources.values()}, f"changed Q{number}")
    section = text.split("\fAppendix A: Total Crashes By Jurisdiction", 1)[0]
    section = section[section.index("\fAppendix A: Total Crashes By Intersection") :]
    city, actual = None, collections.Counter()
    for line in section.split("\n"):
        if canonical(line) in cities:
            city = canonical(line)
        elif line.startswith("Intersection ID"):
            row = re.match(r"Intersection ID +(\w+) +Turn-On Date +(\S+)", line)
            require(city and row, "unexpected annual row")
            turn_on = dt.datetime.strptime(row[2], "%m/%d/%y").date().isoformat()
            actual[(city, row[1], turn_on)] += 1
    reviewed = collections.Counter(
        (sources[r["source"]]["jurisdiction"], r["id"], r["turnOn"])
        for r in data["records"]
        if r["source"] in sources
    )
    require(actual == reviewed, "unmatched or misattributed annual intersection")
    print("State survey Q11/Q13 and Appendix A reconciled", sum(reviewed.values()))


def edge_audit(folder, data):
    import csv

    import feed
    import shapefile

    with (feed.ROOT / "jurisdictions.csv").open() as file:
        fips = {
            row["countyReferencePoint"]: row["geoid"]
            for row in csv.DictReader(file)
            if row["type"] == "county"
        }
    source_fips = {s["id"]: fips[s["county"]] for s in data["sources"]}
    by_county = collections.defaultdict(list)
    for r in data["records"]:
        if r["status"] == "confirmed":
            by_county[source_fips[r["source"]]].append(r)
    for county, rows in sorted(by_county.items()):
        file = folder / f"tl_2026_{county}_edges.zip"
        nodes = {r["node"] for r in rows}
        points, lines = {}, {}
        needed = {t for r in rows for t in r.get("edges", [])}
        with zipfile.ZipFile(file) as files:
            with shapefile.Reader(
                shp=files.open(file.stem + ".shp"),
                shx=files.open(file.stem + ".shx"),
                dbf=files.open(file.stem + ".dbf"),
            ) as reader:
                for rec in reader.iterRecords(fields=["TLID", "TNIDF", "TNIDT", "MTFCC"]):
                    if rec.TNIDF not in nodes and rec.TNIDT not in nodes and rec.TLID not in needed:
                        continue
                    if not rec.MTFCC.startswith("S"):
                        continue
                    line = reader.shape(rec.oid).points
                    for k, point in [(rec.TNIDF, line[0]), (rec.TNIDT, line[-1])]:
                        if k in nodes:
                            require(k not in points or points[k] == point, "inconsistent TIGER node")
                            points[k] = point
                    if rec.TLID in needed:
                        require(rec.MTFCC in {"S1200", "S1400"}, "unsupported edge type")
                        lines[rec.TLID] = line
        for row in rows:
            p = points[row["node"]]
            require(p[0] == row["lon"] and p[1] == row["lat"], "unmatched node")
            if "approach" not in row:
                continue
            chain = [p]
            for edge in row["edges"]:
                line = lines[edge]
                if chain[-1] == line[-1]:
                    line = line[::-1]
                require(line[0] == chain[-1], "disconnected edge")
                chain.extend(line[1:])
            path = [(lon, lat) for lat, lon in reversed(row["approach"])]
            # The starting sample may be a partial distance along the outermost edge.
            require(len(chain) >= len(path) and chain[: len(path) - 1] == path[:-1], "off-road path")
            u, v = chain[len(path) - 2 : len(path)]
            interval = math.dist(u, v)
            require(interval > 0, "degenerate edge")
            ratio = math.dist(path[-1], u) / interval
            nearest = tuple(a + min(1, ratio) * (b - a) for a, b in zip(u, v))
            require(math.dist(path[-1], nearest) < 2e-7, "start off federal road")
        print("TIGER geometry verified", county, len(rows))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--annual", type=Path)
    parser.add_argument("--edges", type=Path)
    args = parser.parse_args()
    if not (args.annual or args.edges):
        parser.error("supply --annual or --edges")
    data = build()
    if args.annual:
        annual(args.annual, data)
    if args.edges:
        edge_audit(args.edges, data)
