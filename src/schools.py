"""Independent public-school context. Only aggregate NCES counts enter the dashboard."""

from collect import request
from common import STATES, check, whole

NCES = (
    "https://nces.ed.gov/opengis/rest/services/K12_School_Locations/"
    "EDGE_GEOCODE_PUBLICSCH_2425/MapServer/0"
)
STATS = '[{"statisticType":"count","onStatisticField":"NCESSCH","outStatisticFieldName":"n"}]'


def census_schools(fetch=request):
    # Some MapServer versions repeat page one for grouped statistics with resultOffset.
    # Use disjoint filters instead. Check every response against independent counts.
    counties, seen = {}, set()
    for start, stop in (("01", "18"), ("18", "33"), ("33", "47"), ("47", "57")):
        where = f"STFIP >= '{start}' AND STFIP < '{stop}'"
        total = fetch(NCES + "/query", where=where, returnCountOnly="true")["count"]
        page = fetch(
            NCES + "/query",
            where=where,
            returnGeometry="false",
            groupByFieldsForStatistics="STFIP,CNTY,NMCNTY,STATE",
            outStatistics=STATS,
            orderByFields="STFIP,CNTY",
            resultRecordCount=2000,
        )
        check(not page.get("exceededTransferLimit"), "incomplete school groups")
        n = 0
        for feature in page["features"]:
            r = feature["attributes"]
            fips = r["CNTY"]
            state = r["STFIP"]
            check(state in STATES and start <= state < stop, "unexpected school geography")
            check(
                fips.startswith(state)
                and len(fips) == 5
                and fips.isdigit()
                and (fips, r["STATE"]) not in seen,
                "ambiguous county group",
            )
            seen.add((fips, r["STATE"]))
            n += whole(r["n"], 1, 5000)
            area = counties.setdefault(fips, [r["NMCNTY"], 0, 0])
            check(area[0] == r["NMCNTY"], "ambiguous county name")
            if STATES[state] == r["STATE"]:
                area[1] += r["n"]
            else:
                area[2] += r["n"]
        check(n == total, "partial school survey")
    check(
        3000 < len(counties) < 3400 and {k[:2] for k in counties} == set(STATES),
        "incomplete US coverage",
    )
    return counties
