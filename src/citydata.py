"""Small pinned SODA v2 projections. No account, bulk exports or API token."""

import json
import re
from collections import defaultdict
from urllib.parse import urlencode

from common import MIB, canonical, check, e7, sha, whole

HOST = "https://data.cityofnewyork.us/"
ORDERS = "qt6m-xctn"
STREETS = "inkn-q76z"
DESIGNS = (
    "SR-2288",
    "SR-2081",
    "SR-2289",
    "SR-2057",
    "SR-2181",
    "SR-1946",
    "SW-745",
    "SR-1708",
    "SR-2310",
    "SR-1278",
)
FIELDS = {
    ORDERS: "order_number record_type order_completed_on_date sign_design_voided_on_date sign_code sign_description borough on_street from_street to_street side_of_street sign_location distance_from_intersection facing_direction sign_x_coord sign_y_coord on_street_suffix from_street_suffix to_street_suffix arrow_direction order_type".split(),
    STREETS: "physicalid the_geom full_street_name street_name boroughcode from_level_code to_level_code trafdir status rw_type number_travel_lanes streetwidth segment_type posted_speed modified_date".split(),
}


def layout(meta, selected):
    fields = {field["fieldName"]: field["dataTypeName"] for field in meta["columns"]}
    check(
        len(fields) == len(meta["columns"]) and set(selected) <= fields.keys(), "unexpected city schema"
    )
    return sha(canonical(sorted((k, fields[k]) for k in selected))), sha(canonical(fields))


def sign_records(rows):
    """A completed work order may contain multiple signs or just a reference intersection."""
    records = {}
    corridors = defaultdict(list)
    for row in rows:
        check(
            row["record_type"] == "Current"
            and row["sign_code"] in DESIGNS
            and "SCHOOL SPEED LIMIT" in row["sign_description"]
            and row["order_number"]
            and row["order_completed_on_date"]
            and set(row).issubset(FIELDS[ORDERS]),
            "unexpected sign inventory",
        )
        # Offset and reference coordinates are part of the identity. The latter
        # are never treated as the location of the sign.
        key = sha(canonical(row))
        check(key not in records, "duplicate sign")
        records[key] = dict(fields=row, paths=[])
        corridor = tuple(" ".join(row[f].upper().split()) for f in ("borough", "on_street"))
        corridors[corridor].append(key)
    for keys in corridors.values():
        context = sha(canonical(sorted(keys)))
        for key in keys:
            records[key]["context"] = context
    return records


def segment(row):
    check(set(row).issubset(FIELDS[STREETS]), "unexpected street fields")
    fields = {k: v for k, v in row.items() if k != "the_geom"}
    shape = row.get("the_geom")
    paths = []
    if shape:
        check(shape["type"] == "MultiLineString", "unexpected geometry")
        for part in shape["coordinates"]:
            whole(len(part), 2, 4096)
            check(
                all(-74.4 < x < -73.6 and 40.4 < y < 41.1 for x, y in part),
                "unexpected municipal extent",
            )
            paths.append([e7(x, y) for x, y in part])
    return dict(fields=fields, paths=paths)


def query(spec, download):
    dataset = spec["dataset"]
    check(
        dataset in FIELDS and spec["endpoint"] == HOST + "resource/" + dataset + ".json",
        "unexpected city endpoint",
    )

    def metadata():
        meta = json.loads(download(HOST + "api/views/" + dataset + ".json", limit=2 * MIB))
        check(meta["id"] == dataset, "city dataset changed")
        selected, full = layout(meta, FIELDS[dataset])
        check(selected == spec["signature"], "changed city field types")
        return whole(meta["rowsUpdatedAt"], 1, 2**40), full

    def page(**params):
        url = spec["endpoint"] + "?" + urlencode({"$" + name: value for name, value in params.items()})
        check(len(url) < 2048, "city query length")
        rows = json.loads(download(url, limit=16 * MIB))
        check(type(rows) is list, "city service response")
        return rows

    previous = metadata()
    fields = ",".join(FIELDS[dataset])
    if dataset == ORDERS:
        where = (
            "record_type='Current' AND sign_code in (" + ",".join("'" + k + "'" for k in DESIGNS) + ")"
        )
        count = page(where=where, select="count(*) as n")
        check(len(count) == 1 and re.fullmatch("[0-9]+", count[0]["n"]), "city sign count")
        n = whole(int(count[0]["n"]), spec["minimum"], spec["maximum"])
        rows = page(
            select=fields,
            where=where,
            limit=25000,
            order="sign_code,order_number,sign_x_coord,sign_y_coord",
        )
        check(n == len(rows) < 25000, "partial sign response")
        result = sign_records(rows)
    else:
        # Only recheck street IDs used by the reviewed sign pairs. Reject a
        # duplicate, truncated or unrequested ID, including a split physical ID.
        ids = spec["segments"]
        check(
            ids and ids == sorted(set(ids)) and all(type(x) is int and 0 < x < 10**8 for x in ids),
            "city segment registry",
        )
        result = {}
        for first in range(0, len(ids), 125):
            batch = ids[first : first + 125]
            subset = "physicalid in (" + ",".join(map(str, batch)) + ")"
            rows = page(select=fields, where=subset, order="physicalid", limit=200)
            check(len(rows) < 200, "truncated street page")
            if len(rows) != len(batch):
                # A missing street may be a real withdrawal. Verify the count
                # independently before retiring any dependent approaches.
                count = page(where=subset, select="count(*) as n")
                check(count == [{"n": str(len(rows))}], "partial city street response")
            for row in rows:
                key = row["physicalid"]
                check(
                    key not in result and key == str(int(key)) and int(key) in batch,
                    "ambiguous physical ID",
                )
                result[key] = segment(row)
        whole(len(result), spec["minimum"], spec["maximum"])
    check(previous == metadata(), "city inventory changed during read")
    return result, previous[1]
