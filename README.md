# GMO school zones

[Data health](https://1tsbryann.github.io/gmo-school-zones/status.html) · [Explore coverage](https://1tsbryann.github.io/gmo-school-zones/) · [Signed editions](https://github.com/1tsbryann/gmo-school-zones/releases) · [Source checks](https://github.com/1tsbryann/gmo-school-zones/actions/workflows/database.yml) · [Source rights](notices/NOTICE.md)
[Red-light camera coverage](https://1tsbryann.github.io/gmo-school-zones/cameras.html) · [Camera pipeline and source ledger](cameras/README.md)


This project maintains offline school-road observations in the 50 US states and Washington, DC. Coverage varies substantially. Choose a state and county on the dashboard to see what is actually present. The [machine-readable report](https://1tsbryann.github.io/gmo-school-zones/report.json) includes numbers, collection dates and failures. The public project contains only the data pipeline, reporting site and redistributable data.

**Follow current roadside signs, police directions and lights.** School locations alone give no authority to publish a school zone. Even a verified posted speed can be inactive. The data cannot see a flashing light or determine a driver's legal obligations.


## Independent data channels

| Dataset | Current distribution | Check cadence in UTC |
|---|---|---|
| School roads and optional school frontage | [Versioned release assets](https://github.com/1tsbryann/gmo-school-zones/releases) with per-package verification | Daily at 09:37, per-source intervals |
| [Camera supplement](cameras/) | [Regional index and coverage](https://github.com/1tsbryann/gmo-school-zones/tree/redlight-v1) | Daily at 07:17 |
| [Equipment rules](equipment/) | [Signed rule package](https://github.com/1tsbryann/gmo-school-zones/tree/equipment-v1) | Tuesday at 11:22 and approved edits |
| [Aircraft reference](aviation/) | [Signed reference and source dates](https://github.com/1tsbryann/gmo-school-zones/tree/aviation-v1) | Thursday at 15:47 |

Schedules use standard GitHub-hosted runners. Queued runs can be late. Each reference channel has its own key, version and publication history. School frontage uses the existing school release and separate signed regional packages. Only the static display assets are shared across dashboards. The health page reads public reports and checks the two small reference packages in the browser. Anonymous workflow metadata may be unavailable or rate limited. A green job cannot extend the dates of retained evidence.

## What the measurements mean

| Measure | Unit and limitations |
| --- | --- |
| Public schools | Separate NCES location counts. No road is generated from this count. |
| Agency designations | Published school roadway inventory or official school restriction matched to a road. This measures mapped traces, not unique legal zones. |
| Inferred cautions | Corroborated road associations such as pairs of school-control assets. Endpoints can be approximate. |
| Optional campus frontage | Street sections alongside mapped school grounds. Available independently by state. They contribute zero school zones, legal speeds or rules. |
| Community cautions | Explicit school evidence or a screened conditional restriction on a drivable street in a separate OpenStreetMap derivative. |
| Observations used | Distinct identifiers supporting the published traces. A trace can depend on multiple signs or blocks. |
| Speeds and schedules | Speed requires documented direction and a supported inner interval. Timed activation requires a separate rule. Listed times and generic policy values do not confer a schedule. |
| Directed approaches | Distinct encoded paths with known travel direction. A bidirectional trace can have two. |
| Length | Centerline length deduplicating identical and reversed point sequences. Different traces and partially overlapping sections can overlap. |

## Verify a download

Use Python 3.12 and OpenSSL. Obtain this repository from a trusted revision and compare the authority fingerprint through an independent channel before trusting it. The full download requires a new destination directory.

```sh
sha256sum config/authority.der
python3.12 src/release.py pull build/download --save build/current.json.gz
python3.12 src/release.py verify build/download
```

The public data authority has DER SHA-256 `607d25b3d5f00c3ca3727f35356023eead611dedf39ce458da983c7e67ea04b1`. The download command authenticates the manifest, retrieves a specific immutable release, verifies every asset and recomputes the coverage from the regional records. It requires no account. Supply `--version 20804001` for the first edition. Historical data may have expired.

For efficient updates on a Linux workstation, use a dedicated cache directory. This example fetches Florida and the separate community layer, verifies them without a network connection and checks again. Omit both regional options to get the full set.

```sh
python3.12 src/update.py build/regional --region open-fl --region community-us
python3.12 src/update.py build/regional --offline
python3.12 src/update.py build/regional --region open-fl --region community-us
```

Each check refreshes all previously installed regions. When the database is current, the only response body is the 585-byte signed index. The program exits after one pass. It reports records within their evidence dates and the subset with speed evidence. These counts say nothing about which restrictions are active now.

To inspect the separate OpenStreetMap campus layer for Florida, run the following commands. They use a different receipt from the core downloads.

~~~sh
python3.12 src/nearby.py build/regional --state FL
python3.12 src/nearby.py build/regional --offline
~~~

Open [Miami-Dade](https://1tsbryann.github.io/gmo-school-zones/?area=12086), [Broward](https://1tsbryann.github.io/gmo-school-zones/?area=12011) or [Florida](https://1tsbryann.github.io/gmo-school-zones/?area=FL) to inspect agency traces and the local gaps. The [road directory](https://1tsbryann.github.io/gmo-school-zones/roads.json) is a summary for browsing only. Use the signed regional data for road associations, supported spans and dates.

* [Operations and recovery](docs/operations.md) describes the hosted jobs, costs, limits and failure behavior.
* [Adding a jurisdiction](docs/sources.md) describes evidence, change review, expiry and attribution.
* [Package protocol](docs/protocol.md) describes regional incremental updates and integrity checks.

For a local offline test, run `python3.12 -m unittest discover -s tests -v` and `python3.12 src/build.py --offline --out build/local.json.gz`. The offline candidate uses dated baseline evidence. It does not refresh any approvals. Only the trusted hosted pipeline publishes production signatures.

## Contributing

Include a public source link, evidence dates, clear reuse terms, road identifiers and a reproducible reason for the change. Exclude personal journeys, faces, images, credentials, application builds, private notes and unlicensed map exports. Read the [source terms](notices/NOTICE.md) before using or redistributing data. The OpenStreetMap derivative has its own license and downloadable source data.

### Finding missing roads

Each regional rotation screens both explicit tags and low-speed restrictions with separate morning and afternoon windows. School holiday exclusions, weekday variations, direction, school address agreement and distance to a public or private school are checked independently. A flashing condition by itself never qualifies. The procedure preserves the mapped road, groups continuous compatible one-way fragments and assigns no speed or operating hours. Only the isolated community package gets these cautions.

[Download the review queue](https://1tsbryann.github.io/gmo-school-zones/gaps.json). It lists NCES records farther than 250 m from every core trace, potentially relevant segments that need stronger support, removed road IDs, and school name mentions on monitored government pages. N prefixes public NCES IDs and P prefixes private PPINs. A point can be distant from the road or share a campus with other schools. The check is for triage and cannot count legal zones. Program mentions may include proposed or former sites. They never establish camera placement or an active restriction.

The initial migration in config/timed.json.gz applies once, respects retirements and yields to every subsequent state rotation. Run python3.12 src/campuses.py to reproduce the pinned federal references. Review new editions, ZIP hashes, county codes and location counts before changing those pins. Add government program pages to config/programs.json by county and regenerate the reference names. Reports keep prior associations after a failed check and surface failures and disappeared matches. Weekly catalog discovery includes photo enforcement and signal inventories. Independent validation and authorization for reuse are required before promoting a new source.

A separate list of reviewed approach facts in config/approaches.json lets the build check named streets against the school ID and current road data, even when a school has multiple entrances. The comparison retains street quadrants, rejects missing geometry, checks retirement and expires independently of the public page monitor. If the only corroboration is an exact street match on mapped school frontage, a time-limited generic caution is eligible. Its range follows the frontage clip only. Newly reported evidence requires fresh verification. A 401 pauses that program URL for review. HTTP and service 403 or 429 responses defer subsequent scheduled attempts by 1, 2, 4 and then 7 UTC days. Longer Retry-After deadlines take precedence. Recovery resets the delay. Configured sign inventories also produce exact-street review leads within 1 km of a listed campus in gaps.json. These do not qualify roads for alerts or change the 250 m frontage check.

### School ledger and address review

The dashboard includes the entire federal roster for the two cited vintages, including virtual/online names shown as excluded. Count each federal ID once. A match is a diagnostic association with a trace, never a statement of legal status. Select a county and expand the audit for search, categories and evidence references. County JSON rows contain prefixed NCES ID, school, category, selected road key, separation in metres and a nearby-trace flag. “Unresolved” includes possible other approaches and records with insufficient street detail. No evidence is automatically marked as proof of absence. For a verified negative review, record source, checked extent and expiration before changing that policy.

Each publication tests ideal sampling on street matches for one random eligible school per Florida county plus 512 across the remaining US roster, seeded by edition. In samples.json each trace lists its key and the number of ten starting offsets seeing at least two fixes at 26 mph (2 Hz and 1 Hz) and 45 mph (0.5 Hz). This is an exposure estimate, not a phone, audio, alert latency or false-positive result.

The source monitor revisits county-name searches in rotating batches and checks registered agency layer inventories. Search hits can belong to another jurisdiction. IDs and layer changes are leads only. Add services in config/watch.json and separately review permissions and field schema before accepting facts. For Manatee, 2026 TIGER edges were matched by street identity, same grade and unique alignment within 9 m, length agreement within 10%, with inset ends. Unmatched assets and speed/activation claims are held. Recheck dependencies through the ordinary collector. A changed fingerprint withdraws the association pending review.

The routine regional extract also produces a separate access-review artifact when a state is surveyed. It checks low-class named ways against exact normalized school address streets. Nearby mapped driveways, entrances, crossings, drop-offs and schools help prioritize review but do not prove which entrance or street serves a campus. The candidate generator rejects ambiguous matches, tagged grade separation, one-way travel, access restrictions and major roads. Candidate geometry is clipped within 100 m of a location within 80 m of the street. It carries no speed, time or activation rule. This will miss larger campuses, incomplete mapping and other streets. Candidate additions require review. Existing accepted dependencies continue to be checked automatically for changes.

To prepare a reviewed successor from a newer checksum-verified regional extract and authenticated previous state, run `python src/access.py extract.osm.pbf FL previous.json.gz staging` with requirements-geo.txt installed. Inspect changed street geometry and supporting references, compare county totals, and copy the reviewed state, addresses and exact-difference receipt into config/frontage before running the offline and successor tests. Preserve retired IDs. Update the pinned NCES files in src/campuses.py and rebuild both the point index and ledger.roster([public_zip, private_zip]) together when editions change. Reevaluate address clips before accepting a new edition.

Municipal camera inventories can supplement a county feed. Register the city page and county in config/programs.json and review each school and approach in config/approaches.json. Use source for a separate official document, review_only for unresolved travel restrictions and table for a reviewed table fingerprint. A changed table on a successful read holds affected associations for review. A second listed street can match up to 500 m from a school point only if it borders the identical, unambiguous campus polygon and version as another listed street within 250 m. All resulting community cautions retain unknown activation and speed. Public page checks cannot renew an expired review.

### Road blocks and alternate names

A city can supply road associations beyond a school boundary. Use a reviewed municipal table or independent bulletin, NCES identity, and OSM road and junction references in config/approaches.json. For a new block, use corridor.join_block on an ordered chain between shared intersection nodes. Include the bounding streets in the frontage.survey dependency hashes. A direction-specific block uses only travel along a verified one-way trace. A two-way block requires two-way geometry. Keep narrower coverage where the published block and mapped names diverge. Regional rechecks compare the reference hashes, and a changed or missing dependency suspends the block. Local review and finite expiry still apply.

State rotations also read alternate names for the exact version of each eligible frontage way. A campus address on another side of the same unique mapped school polygon can anchor a corroborated approach. Do not strip compass prefixes. For manually reviewed aliases, corridor.paired_alias compares two separated published observations against competing parallel roads. Retain only the versioned road association and source. A program bulletin supplements the primary page and does not renew its review date.

[Optional equipment rules](equipment/README.md) use a separate signed channel and leave school releases unchanged.
