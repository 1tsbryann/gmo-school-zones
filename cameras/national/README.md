# Government camera inventory outside Florida

## Review of December 30, 2026

This directory covers 20 sources in 13 states and Washington, DC. The reviewed seeds contain 1,712 reviewed records. Of these, 1,418 passed the individual source checks, including 1,295 with a single reported direction. There are 283 candidates and 11 pending records. These are counts **before** grouping nearby sites and reconciling other sources. A camera can cover more than one lane. An intersection can have multiple approaches, positions or cameras. None of these totals measures all US installations.

Each compressed file contains only normalized records and source metadata. [Sources](sources.json) lists the authoritative endpoints, additional evidence and refresh intervals. [Notices](NOTICE.md) records the rights basis, attribution and limitations. All website-derived street junctions come from US Census 2026 TIGER/Line edges, except NYC, where the government CSCL network supplies the coordinates. The feeders never download a third-party basemap or retain individual citations.

| Agency | Reviewed unit | Input | Passed | Held or pending | Evidence and gaps |
|---|---|---:|---:|---:|---|
| New York City DOF and OTI | aggregate location groups | 888 | 638 | 250 | Code 7 only. Observation, road and grade checks below. |
| Chicago DOT | listed approaches | 300 | 300 | 0 | City red-light inventory edited November 26. Check newly introduced direction fields before use. |
| Washington, DC DDOT | red-light records | 65 | 53 | 12 | Of 335 geocoded entries only 65 identify red-light enforcement. Nine configurations, two warning sites and one test excluded. The separate full [agency table](https://maps2.dcgis.dc.gov/arcgis/rest/services/DCGIS_DATA/Public_Safety_WebMercator/MapServer/47) also had 65 red-light entries. |
| Baltimore DOT | red-light entries | 180 | 180 | 0 | Final-status locations in the current agency layer. Two entries have no single direction. Underlying edit May 2025. See freshness caveat below. |
| Seattle | active red-light entries | 30 | 30 | 0 | Excluded 91 other uses, including box blocking and school speed. Check deactivations on refresh. |
| Tacoma | red-light entries | 9 | 9 | 0 | Explicit direction of travel. Four school zones and ten speed entries excluded. |
| Boulder | public red-light entries | 13 | 12 | 1 | One lacks a citation start date. Two accepted rows have no single direction. |
| New Orleans | individual red-light entries | 11 | 10 | 1 | Require both the enforcement marker and an exact active city roster match. Exclude summary points. The 2024 GIS service by itself cannot renew these rows. |
| Philadelphia Parking Authority | intersections | 38 | 31 | 7 | [FY 2026 report](https://philapark.org/wp-content/uploads/2026-Red-Light-Camera-Program-State-Report.pdf) lists 160 cameras at 38 intersections. Ambiguous junctions held. |
| DelDOT | flagged signal installations | 60 | 59 | 1 | Requires a red-light flag, existing signal and online status. Directional ramp names do not imply a monitored approach. Reconcile [agency expansion](https://news.delaware.gov/2026/03/27/electronic-red-light-safety-program-adds-15-locations/) and separately operated municipal equipment. |
| San José DOT | corroborated red-light movements | 4 | 4 | 0 | Separate 33 speed-only records. The one-year pilot has a fixed January 8, 2027 cutoff. |
| San Francisco MTA | listed movements | 25 | 22 | 3 | Do not apply a turn-only restriction to all traffic. The retained rows correspond to 16 junction points. |
| Medford | joint red light and speed intersections | 5 | 5 | 0 | Combined enforcement service. No direction inferred. Recheck any future change of function. |
| Virginia Beach | intersections | 11 | 11 | 0 | Both VDOT activation and recent city inspection must be present. |
| Chesapeake | activated intersections | 10 | 9 | 1 | One named continuation has separated crossing nodes. |
| Rockville | approaches | 10 | 8 | 2 | West Gude at Research needs unambiguous geometry. |
| Laurel | approaches | 8 | 6 | 2 | Two US 1 approaches remain ambiguous. |
| Prince George’s County | historical county inventory entries | 29 | 18 | 11 | Partial present-day police cross-check. Historical records alone do not establish current operation. |
| Davenport | reported movements | 12 | 9 | 3 | Eight red-light rows, with two-way entries split. Two US 61 descriptions remain unresolved. Disregard speed-only ATE rows. |
| Phenix City | police-listed intersections | 4 | 4 | 0 | Program page names four junctions. No travel headings published there. |

### Rechecking unresolved agency intersections

The December 30 replay preserved all 35 previously confirmed rows across the three sources below. An additional 11 records represent 10 distinct junctions within this group, before reconciliation with other sources. No names or coordinates are added from the document discovery queue. The [second pass](corroborate.py) requires an entry in a reviewed live roster.

* **Philadelphia** gained six intersections. Both the [PPA location list](https://philapark.org/red-light-cameras/) and the [FY 2026 vendor table on printed page 6](https://philapark.org/wp-content/uploads/2026-Red-Light-Camera-Program-State-Report.pdf#page=7) must resolve to the same Census nodes. Use the reviewed PDF digest, check both column headings and require all 38 distinct assigned sites. Ignore requests, construction and pending sites elsewhere in the PDF. A changed report requires a new review. [PennDOT’s March inventory](https://docs.penndot.pa.gov/Public/Bureaus/BOO/ARLE/arleprograms.pdf) showed enforcement dates for five of these additions. The sixth had only an approval there. The [authority’s later live-date table](https://philapark.org/wp-content/uploads/2026-Red-Light-Camera-Program-State-Report.pdf#page=9) confirms February 27, 2026.
* **Chesapeake** gained three intersections. The city must report a past activation. The route number must identify the same Census edges as the agency street name. If the cross street changes names, both sides must meet at the chosen node.
* **Laurel** gained two approaches at one intersection. A bare route number needs an unambiguous federal highway label, a matching reverse street pair on the live roster and the same intersection inside the Census place. Test each agency direction separately against the road axis. [Maryland’s highway reference](https://roads.maryland.gov/OPPEN/2025%20Prince%20George%27s.pdf#page=40) also identifies this crossing. Divided streets with separated nodes remain unresolved.

Ordinary matches use the [municipal shared-node checks](../municipal/roads.py). Three Philadelphia sites use the midpoint of one straight Census street segment crossing a divided road. This requires four shared surface nodes, three directly connected links of 4–25 m, a single unbranched chain, distinct parallel carriageways, road axes at least 50° apart and every node within 35 m of that midpoint. Observed maximum distances were 28.2–31.2 m. These are intersection references. They do not identify the position of camera equipment or imply a direction of enforcement. Conflicting names, disconnected road segments and wider crossings remain held. No street-specific fallback coordinates are used.

### San José pilot

The discovery catalog contained a [city web map](https://www.arcgis.com/home/item.html?id=ef31ac38ad414a2091922bb95993faa4) with both speed and red-light layers. The underlying [city DOT source](https://geo.sanjoseca.gov/server/rest/services/DOT/DOT_TrafficSignalsParkingOpsLayers/MapServer/26) has a speed-oriented title. On December 30 its 37 points included four designated red-light movements. Require exact red-light type, one direction, a complete layer and an independent match to the reviewed [municipal movement list](https://www.sanjoseca.gov/Home/Components/News/News/6938/4699). The null status and zero ordering field do not establish activation. Confirmed operation comes from the [city’s citation report](https://www.sanjoseca.gov/Home/Components/News/News/7195/5104) and the [one-year pilot](https://www.sanjoseca.gov/your-government/departments-offices/transportation/projects/red-light-running-camera-system). These pages were reviewed separately because scripted page retrieval returned 403. The city GIS API supplies live checks every three days.

[City Council file 26-214](https://cities-index.com/san_jose/2026-03-10-city-council/attachment-memorandum-38308.html) documents January 9, 2026 as the start of the one-year citation period. Stop admitting observations after January 8, 2027 until an updated official decision and a new review. This cutoff does not assert that a city device has been removed. Unfamiliar statuses, additional installations and changes to stated directions require separate review. The [reviewed movement facts](manual.json) are separate from the software.

Coordinates derive from a digest-pinned Census 2026 Santa Clara County road network. Require both road names at the same non-decked surface node within 25 meters of the city point, with at most 35 meters between alternate nodes. Direction refers to the first road in the reviewed public movement, independent of how the map orders the streets. Reviewed road aliases include the Third Street ordinal, Monterey Road versus Monterey Highway and the Branham Lane East segment. Two federal nodes at the divided Monterey crossing are about 27 meters apart. Use the closer one for the intersection reference only. No pole or lane position or directional path is asserted.

### New York City

The [city announced 600 intersections](https://www.nyc.gov/mayors-office/news/2026/10/mayor-mamdani-deploys-red-light-cameras-at-600-intersections-to-) in October. The reviewed feed contains 451 distinct borough and unordered street-name pairs. Multiple approaches and divided roadways make those numbers non-equivalent. A precise completeness claim would require a comparable official inventory.

[DOF code 07](https://www.nyc.gov/site/finance/vehicles/services-violation-codes.page) identifies photographed red-light violations. We request only location and date aggregates for the prior 90 days. Require at least three distinct observed days, a borough, exactly one named street pair, a shared ground-level code in the valid CSCL range and an incoming street direction consistent with the reported approach. A crossing can span up to 70 m only where all direction-compatible nodes agree within 30 m. No single position is asserted to be the camera pole. Never substitute a generic monitoring, bus-lane, speed or police citation count.

The initial query held 107 ambiguous names, 46 direction mismatches, 36 separated incoming nodes, 35 separated crossings or grade conflicts and 26 insufficient-date or unknown-borough entries. The DOF dataset release on December 15 had observations only through October 8. The street network edition is December 28. Individual claims expire **January 2–6, 2027** unless newer observations arrive. The weekly [open violations table](https://data.cityofnewyork.us/d/nc67-uf89) lacks street-location fields. It cannot safely extend a claim. Review the FY2028 source identity before the fiscal-year transition.

When the newest observation has 14 days or fewer left, the daily collector checks both publisher timestamps on each run. Existing error backoff still applies. Unchanged releases preserve the original corroboration window and each observation’s absolute 90-day expiry. A changed timestamp requires a fresh aggregate and street join. A street update or an older source correction alone cannot advance the date of an observation. Regressing releases and inconsistent peak dates are quarantined. The prior evidence can remain in the ledger after expiry while the corresponding records drop out of signed regional files. A new code 7 peak restores normal evaluation against the latest 90 days. No individual citation is fetched.

### Freshness and recovery

* The review date means the publisher was checked. A response does not establish that each installation is functioning. Where exposed, the GIS publisher's actual edit date is logged separately. For example, [Baltimore's 2026 citation aggregates](https://www.arcgis.com/home/item.html?id=3dd7fa2c4d714b888097c20b56a4cde4) require further reconciliation. The site audit found 180 address strings, of which 166 had an observation since early October. A missing recent citation cannot establish a removal. The agency roster remains the evidence source.
* The base update window is at most 90 days. NYC expires relative to observation, Chicago also expires against the data edit date, and the remaining sources have fixed review ceilings. Hold San José after January 8, 2027 pending pilot review. Recheck Prince George’s County and Davenport by February 28, 2027. Review Baltimore, Philadelphia, Medford, Chesapeake and Phenix City by March 30. Other reviewed sources have a June 28 ceiling. Do not extend a ceiling without rechecking operation, terms and upstream changes.
* The police site for Prince George’s County and the Davenport page returned 403 to scripted retrieval. The dated [manual review](manual.json) uses the public agency pages and separate government geometry. In Davenport, refresh rechecks Census geometry only. Prince George’s also rechecks the official 2015 publication against the reviewed approach hashes and two named TIGER roads within 30 m. The archival descriptions contain duplicates and erroneous coordinates. New or changed rows stay candidates. Refreshing a secondary source does not update either manual date.
* The public channel invokes each source independently. A connection reset before retrieval allows one retry. HTTP denials do not. Partial GIS transfers, identity collisions, invalid coordinates and missing named layers fail closed. Repeatedly downloading a stale source cannot override the ceilings. Exclusions and agency changes affect only their supporting records. A different independently supported observation can survive.
* One site may have several records. To inspect held entries, use the status, label and source ID in each seed, then compare with source URLs. A local refresh writes a separate candidate. Updating a seed requires review and conservative comparison against the last approved edition.

## Outstanding investigation

| Area | Evidence | Disposition |
|---|---|---|
| CT | [CTDOT approved plans](https://portal.ct.gov/dot/programs/automated-traffic-enforcement-safety-device/approved-plans), [West Hartford](https://www.westhartfordct.gov/town-departments/engineering/visionzero/red-light-running-camera-program) | Ten approved locations, eight planned for a pilot. Require operational confirmation and a red-light designation for each. |
| OH | [Ohio 4511.093](https://codes.ohio.gov/ohio-revised-code/section-4511.093), [Toledo annual information statement](https://cdn.toledo.oh.gov/uploads/documents/Finance/City-of-Toledo-Ohio-2023-AIS.pdf) | The historical financial record does not establish present unattended enforcement locations. Check city and agency records individually. |
| TX | [TxDOT](https://www.txdot.gov/content/txdotreimagine/us/en/home/safety/traffic-signs-signals/red-light-cameras.html), [Humble meeting packet](https://www.cityofhumbletx.gov/site/wp-content/uploads/2022/08/08-25-22-Agenda-Regular-CC-Mtg-Packet.pdf) | Do not revive historical installations from old contract records. Verify exceptions and actual operations separately. |
| GA | [Marietta](https://www.mariettaga.gov/369/Photo-Red-Light-Violations), [Savannah capital plan](https://www.savannahga.gov/DocumentCenter/View/30296) | A payment page or budget does not identify active intersections. Obtain current police rosters and lane assignments. |
| AL | [Montgomery](https://www.montgomeryal.gov/how-do-i/pay) | Payment support only. No defensible contemporary site inventory obtained. |
| MD | [Montgomery police map](https://www.arcgis.com/home/item.html?id=2d3d037dd1174102ab3a6d9a100f0c9b), [county violations](https://data.montgomerycountymd.gov/d/3cju-6hst) | 55 GIS points labeled as of August 2024. Latest actual quarterly observations were Q4 2024 despite the 2026 portal update. Held pending newer site evidence. |
| CA | [San Mateo](https://www.cityofsanmateo.org/684/Red-Light-Photo-Enforcement) | Program explicitly cancelled. No historical locations added. |
| WA | [Spokane](https://my.spokanecity.org/police/get-help/photo-red-and-photo-speed/) | Agency returned 403 to collection. Seek an accessible official location roster and separate speed records. |
| RI | [Providence procurement](https://www.providenceri.gov/wp-content/uploads/2025/08/PVD25-123-Public-Property-RFP-Municipal-Red-Light-Speed-Camera-System-Five-Year-Contract-with-Five-One-Year-Options-for-Renewal-MT50418.pdf) | Contract scope is not a current operating inventory. Confirm locations before importing. |

The list records this review's findings. Unlisted jurisdictions remain research gaps unless covered independently.

## Reproduce

Run from the data repository root with Python 3.12. These collectors need only the standard library.

```sh
python3.12 cameras/national/feed.py --out /tmp/national-seeds.json
python3.12 cameras/national/feed.py --refresh --only nat-dc --out /tmp/dc-review.json
python3.12 -m unittest discover -s cameras/national -p test_feed.py -v
```
