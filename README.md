# GMO school zones

[Explore coverage](https://1tsbryann.github.io/gmo-school-zones/) · [Signed editions](https://github.com/1tsbryann/gmo-school-zones/releases) · [Source checks](https://github.com/1tsbryann/gmo-school-zones/actions/workflows/database.yml) · [Source rights](notices/NOTICE.md)

This project maintains offline school-road observations in the 50 US states and Washington, DC. Coverage varies substantially. Choose a state and county on the dashboard to see what is actually present. The [machine-readable report](https://1tsbryann.github.io/gmo-school-zones/report.json) includes numbers, collection dates and failures. The public project contains only the data pipeline, reporting site and redistributable data.

**Follow current roadside signs, police directions and lights.** School locations alone give no authority to publish a school zone. Even a verified posted speed can be inactive. The data cannot see a flashing light or determine a driver's legal obligations.

## What the measurements mean

| Measure | Unit and limitations |
| --- | --- |
| Public schools | Separate NCES location counts. No road is generated from this count. |
| Agency designations | Published school roadway inventory or official school restriction matched to a road. This measures mapped traces, not unique legal zones. |
| Inferred cautions | Corroborated road associations such as pairs of school-control assets. Endpoints can be approximate. |
| Optional campus frontage | Street sections alongside mapped school grounds. Available independently by state. They contribute zero school zones, legal speeds or rules. |
| Community cautions | Explicit school evidence on a drivable street in a separate OpenStreetMap derivative. |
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
