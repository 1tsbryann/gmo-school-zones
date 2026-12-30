# Public agency rosters and Census road intersections

The adapter checks the approved red-light section of each public agency page. It can pick up added crossings without a change to the application, camera coordinates in code or a geocoding service. Each source has a parser, a locality, a minimum row count and a review deadline in [sources.json](sources.json).

## Reviewed baseline, 2026-12-30

The 18 agency rosters contain 247 entries after splitting published directions. Of the 175 accepted observations, 147 include an explicit travel direction. The other 28 identify an intersection only. The 72 candidates without coordinates include 40 unresolved road matches, 25 interchange or restricted-movement observations and 7 without agreement from a secondary register.

The 14 live collectors contributed 87 accepted observations from 115 entries. Four dated reviews contributed 88 from 132. The last column counts different Census node IDs within each source. These include nodes on opposite sides of divided streets. The combined layer has 123 estimated intersections under the release reconciler. Some overlap existing feeds, particularly the Prince George's County inventory. The release dashboard performs cross-source reconciliation. None of these counts measures physical camera hardware.

| Agency roster | Check | Entries | Accepted | Held | Road nodes |
| --- | --- | ---: | ---: | ---: | ---: |
| [Culver City, CA](https://www.culvercitypd.gov/Bureau-Information/Patrol-Bureau/Photo-Enforcement) | Live | 12 | 11 | 1 | 11 |
| [Council Bluffs, IA](https://www.councilbluffs-ia.gov/2209/Red-Light-Enforcement-Program) | Dated | 15 | 13 | 2 | 7 |
| [Burbank, IL](https://www.burbankil.gov/186/Red-Light-Public-Safety-Program) | Live | 5 | 5 | 0 | 3 |
| [Skokie, IL](https://skokie.gov/826/Red-Light-Photo-Enforcement-Program) | Live | 6 | 6 | 0 | 3 |
| [Frederick, MD](https://www.cityoffrederickmd.gov/527/Red-Light-Cameras) | Live | 9 | 7 | 2 | 7 |
| [Landover Hills, MD](https://www.landoverhillsmd.gov/departments/landover_hills_police_department/red_light_cameras) | Live | 3 | 1 | 2 | 1 |
| [Prince George's County, MD](https://www.princegeorgescountymd.gov/departments-offices/police/online-services/red-light-enforcement/red-light-camera-locations) | Dated | 49 | 40 | 9 | 29 |
| [Takoma Park, MD](https://takomaparkmd.gov/1999/Red-Light-Camera-Enforcement-Program) | Live | 7 | 7 | 0 | 6 |
| [White Plains, NY](https://cityofwhiteplains.com/1065/Photo-Enforced-Traffic-Laws) | Live | 15 | 13 | 2 | 11 |
| [Yonkers, NY](https://www.yonkersny.gov/489/Red-Light-Cameras---How-It-Works-Locatio) | Dated | 62 | 30 | 32 | 17 |
| [Arlington, VA](https://www.arlingtonva.us/Government/Departments/Police-Department/Automated-Enforcement) | Live | 19 | 6 | 13 | 4 |
| [Fairfax, VA](https://www.fairfaxva.gov/Services/Public-Safety/Police/Photo-Enforcement) | Live | 10 | 7 | 3 | 4 |
| [Bellevue, WA](https://bellevuewa.gov/city-government/departments/police/police-services/traffic-and-photo-enforcement) | Live | 6 | 4 | 2 | 3 |
| [Edmonds, WA](https://www.policecareers.edmondswa.gov/government/departments/police_department/e_p_d_camera_programs) | Live | 2 | 1 | 1 | 1 |
| [Everett, WA](https://www.everettwa.gov/3141/Project-description) | Dated | 6 | 5 | 1 | 5 |
| [Federal Way, WA](https://www.federalwaywa.gov/automated-photo-enforcement-program) | Live | 6 | 6 | 0 | 3 |
| [Fife, WA](https://www.fifewa.gov/314/Safety-Camera-Enforcement) | Live | 8 | 8 | 0 | 5 |
| [Renton, WA](https://www.rentonwa.gov/Government/Departments-and-Offices/Police/Our-Department/Patrol-Services/Photo-Enforcement) | Live | 7 | 5 | 2 | 5 |

## How a location qualifies

1. The parser must recognize one approved roster section with a known end marker, expected fields and a plausible number of complete rows. The roster must identify red-light enforcement. School speed, monitoring, ALPR and unsupported statuses are rejected. A missing travel direction stays unknown. A published total of two approaches supplies no headings on its own.
2. Match both roads to the same node of the U.S. Census Bureau's 2026 TIGER/Line road network. Use named S1200 and S1400 edges with at least three incident segments and two distinct road names. Exclude decked roads. Normalize ordinals, suffixes, route designators and published alternative road names. The search is limited to the county and, for municipalities, a Census place bounding rectangle with a small border allowance. The rectangle only limits the search and does not prove legal jurisdiction.
3. Require all matching nodes to fit within a 65 m diameter and select a real central node deterministically. Hold disjoint possibilities, turn-only records and ramp movements. No nearest-intersection fallback is used. A node represents the road crossing. It does not locate the equipment pole or guarantee live operation.
4. The Arlington police roster also needs a matching street pair and direction in the [PhotoRED asset register](https://arlgis.arlingtonva.us/arcgis/rest/services/Open_Data/od_DES_Signal_PhotoRED_Cameras_pnt/FeatureServer/0). The query omits geometry. A blank activation field is insufficient on its own. Retired or explicitly inactive assets cannot corroborate a location. No register-only location is published.
5. The Fife collector reads the newest red-light table only, requires a positive count of issued infractions and rejects reports older than the preceding calendar year. The 2025 table needs a 2026 successor for a successful 2027 refresh. This is evidence of recent enforcement, with no real-time activity guarantee. The [Everett 2025 report](https://www.everettwa.gov/DocumentCenter/View/43632/Everett-2025-Photo-Enforcement-Report-PDF) supports the agency installation list.

## Refreshes, review and recovery

Live collectors run through the shared harvest scheduler at 14-day intervals. Source failures, malformed sections, excessive changes and ambiguous output go through the shared last-good protections. Explicit suffixes such as `(removed)` preserve the observation ID while removing it from active output. Disappearances use the shared repeated-absence checks. Expiry is the earlier of 90 days from review and the registry's review deadline.

The four dated rosters above were read from publicly indexed agency pages. Direct scripted requests returned HTTP 403 during the review. Their snapshots record only normalized facts. A refresh replays them without a network request and leaves both review and expiration dates unchanged. The next evidence review is due by 2027-03-30, also the Fife review deadline. Other live agencies have a 2027-06-28 review deadline. If a dated source permits automatic access later, verify a complete, current roster against the snapshot before removing its `manual` field. An HTTP success alone cannot make old evidence current.

Sources that remain outside this feed include Anne Arundel's [restricted GIS dataset](https://gis.aacounty.org/pubsafeportal/sharing/rest/content/items/f3899e42c57446a182fed70db9dd48cd?f=json) and pending programs lacking current operating evidence. They need an independently usable public roster or new evidence before publication.

## Attribution and reproducibility

The geographic source is the **U.S. Census Bureau**, [2026 TIGER/Line](https://www2.census.gov/geo/tiger/TIGER2026/). TIGER/Line and Census TIGER are registered trademarks of the U.S. Census Bureau. The zipped source metadata states the reuse and acknowledgment terms. Each compressed county file includes the exact URLs and SHA-256 values of its PLACE, EDGES and optional FEATNAMES inputs. The snapshot records a digest of the canonical decompressed graph for reproducibility across gzip implementations.

Municipal sources supply only public factual street pairs, directions and enforcement status. See [U.S. Copyright Office guidance on facts](https://www.copyright.gov/help/faq/faq-protect.html). No municipal page, artwork, vendor map, private location history or third-party geometry is distributed. No agency endorsement or blanket republication license is implied.

From the repository root, Python 3.12 requires only its standard library.

```sh
python3.12 -m unittest discover -s cameras/layers -v
python3.12 cameras/layers/feed.py --out /tmp/agency-snapshot.json
python3.12 cameras/layers/feed.py --only gis-belle --refresh --out /tmp/agency-check.json
```

For a new jurisdiction, verify publication terms and actual enforcement, then register the approved URL, parser, markers, Census place and five-digit county FIPS. Rebuild the local geographic indexes with `python3.12 cameras/layers/build_roads.py --cache /tmp/census-input`. Review the new geometry hashes and affected sources before updating their snapshots. Use the single-source command above to collect a fresh live snapshot and inspect all additions, unresolved roads, disappearances and unusual changes. Keep raw publications outside the repository. Run both the layer tests and the release-wide checks before publication.

[Separate police notices](../dated/) now supply three Anne Arundel County movements. The GIS layer itself remains excluded.
