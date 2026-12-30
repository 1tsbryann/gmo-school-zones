# Public red-light enforcement data

[Coverage](https://1tsbryann.github.io/gmo-school-zones/cameras.html) · [Signed channel](https://github.com/1tsbryann/gmo-school-zones/tree/redlight-v1) · [Publication history](https://github.com/1tsbryann/gmo-school-zones/commits/redlight-v1/) · [Checks](https://github.com/1tsbryann/gmo-school-zones/actions/workflows/redline.yml)

The camera channel is a supplement to other offline observations. Keep each source separate through collection, reconciliation, expiry and withdrawal. A published location describes a reported enforcement installation. It cannot identify live operation, an applicable lane, or whether a violation occurred.

## Interpreting coverage

* [Florida](florida/) includes the state survey and independent city records. [Jurisdiction review](florida/jurisdictions.csv) covers all counties and incorporated places. A police department can serve several places. Reference-point county assignments are approximate. State totals, municipal sites, and historical observations have different definitions.
* [National sources and notices](national/NOTICE.md) include agency GIS, automated enforcement inventories and recent red-light citation aggregates. Individual drivers, plates, images and reports are excluded.
* [Additional inventories](junctions/) join listed road pairs to federal junctions. Honolulu, Mesa and Knoxville use independent enforcement sections. Providence procurement evidence stays outside the published alerts.
* The [US ledger](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/jurisdictions.csv) includes US states, DC, five inhabited territories, available county equivalents and Census places except CDPs. It does not enumerate every local enforcing authority. Geographic presence does not establish the program operator. Zero means no matched published reference, never proof of no enforcement. Boundaries and names derive from [Census 2025 cartographic boundary files](https://www2.census.gov/geo/tiger/GENZ2025/kml/), generalised to 1:500,000. Source locations are joined by point in polygon and a reviewed coordinate-to-GEOID lookup. New or moved points remain in state totals and are counted separately when no county mapping exists. New coordinates are assigned automatically by [geography.py](geography.py) using public files pinned in [boundaries.json](boundaries.json). If the boundary service fails, the next collection retries. County and city boundaries can split intersections. Agency totals and city polygon totals can therefore differ.
* [Municipal tables](municipal/) and [public roster layers](layers/) cover agency lists, active and offline status, current public GIS and independently reconstructed junctions. Every registered source identifies its publisher and redistribution basis.
* [Discovery](#finding-and-approving-sources) uses public catalogs and a rotating government website check. A new link cannot create a warning.
* The evidence ledger preserves every reviewed input and its decision. Only confirmed observations with a current evidence window enter signed regional packets. Approach counts use distinct reported bearings at an estimated site. Counted directions are not necessarily directional warning paths. A name, compass heading, enforcement report or address alone cannot produce a path. No ramps, turn-only restrictions, traffic webcams, license-plate readers, standalone speed cameras, proposed sites or already retired equipment qualify on that basis.
* The collector groups coordinates within 40 m of a fixed reference in the same state. Matching normalized road pairs or unique agency address crosswalks within 120 m can corroborate the same complex junction. This is a reproducible estimate with potential errors at close urban blocks or large interchanges. Counts never imply that every approach is covered. A user device can suppress additional duplicates against its existing data.

## Finding and approving sources

* [ArcGIS](https://developers.arcgis.com/rest/users-groups-and-items/search/) and [Socrata](https://api.us.socrata.com/api/catalog/v1) are searched weekly. The collector follows pages, compares revisions, tracks source additions and retains the previous scan on malformed or partial responses. Query results can include other countries, reports, community maps, unrelated cameras and inactive systems. Titles and public IDs provide leads only. No private datasets, user names or individual citations are copied.
* The [CISA registry](https://get.gov/about/data/) supplies local government origins. Drop contact fields and unrelated authorities. Scan up to 144 due domains per run with time and size limits. Give priority to Miami-Dade, Broward and Palm Beach, then the rest of Florida and established agencies. Reserve a share for nationwide discovery and start with the least recently checked domains. Consult robots.txt and site maps, resolve local sitemap paths, rotate index partitions and check selected government pages for tables or supporting documents. Use the label on a link to classify an otherwise opaque document ID without saving the label. Back off after denials. No login, origin switching to bypass denials or arbitrary off-site requests. A web link alone does not establish a program. There are also local governments without .gov domains.
* [Review links](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/discovery.csv) separate likely inventories from research documents and mixed feeds. [Agency register](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/programs.csv) distinguishes mapped agencies, held sources and unverified civic leads. Neither is a complete list of US enforcement agencies. A previous directory count came from [IIHS](https://www.iihs.org/research-areas/red-light-running/red-light-camera-communities). Use independent agency data for automated research and respect the [directory reuse limits](https://www.iihs.org/copyright-information-and-privacy-policy).
* For a new publisher, confirm who operates the program, redistribution rights, effective dates, location precision and the meaning of each status and heading. Select an existing reader, register the HTTPS source and expected format, pin its geographic inputs, add a dated offline snapshot and test both positive and excluded cases. Newly appearing rows on approved live rosters can clear these checks automatically. Unrecognized schemas, contradictory evidence, uncertain turn restrictions, standalone speed enforcement, surveillance and proposed systems stay out. Fixed records remain subject to review dates.
* [Address matching](address-sources.json) joins unique normalized camera addresses to reported street pairs. The [Chicago red-light location aggregates](https://data.cityofchicago.org/d/spqx-js37) are used only to group nearby approach addresses for existing cameras. The query asks for public addresses, intersection names and latest dates only. This match cannot add a camera, create a direction, change a coordinate or prolong service. The dashboard reprocesses the previous generation using the same crosswalk, and records both the old published and comparable totals.
* [Source maintenance](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/maintenance.csv) lists method, evidence date, last successful check, next due date, first expiry and the number of accepted records expiring within 14 days. Review program changes, source terms and expirations. A runner finishing successfully does not certify that every publisher was reachable.

### Automatic inventory checks

Use [screening.csv](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/screening.csv) to triage likely inventories. The [raw queue](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/discovery.csv) also contains other reports. A lead can be a view of another feed, a study, a foreign map or a stale export. Every current inventory lead gets a disposition, including unavailable and deferred. The dashboard counts completed classifications separately from pending checks.

* [Catalog checks](catalog_screen.py) compare public item IDs and layer references with registered sources, look for shared endpoints, and inspect the geometry type, fields, edit dates, publisher badges and terms where available. An [ArcGIS item](https://developers.arcgis.com/rest/users-groups-and-items/item/) can be a presentation built on several datasets. Analyze the underlying layers separately, particularly when red-light and speed enforcement coexist. Refuse authentication challenges. Daily runs revisit changed or due items within a time and item budget. Holds have their own retry dates.
* State and county hints for small extents come from testing the center of an item's bounding box against Census polygons. A failed match needs review. A center offshore or across a boundary cannot determine where individual cameras lie. A field name does not establish that the field has usable values. A recent map edit does not prove operation. A badge does not grant permission to republish.
* For eligible public single-layer point inventories, the collector may make a [bounded geometry query](https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/). It requires a supported hosted service URL, a clear road and direction schema and query capability. It skips declared terms pending review, rejects partial results and requests no attributes. Only aggregate counts survive. Compare points with eligible records from the same state within 40 m. Nearby rows can be separate approaches. A distant point could be an offset pole, an error or an installation missing from the feed. No comparison can authorize a warning or erase a record.
* [Municipal page checks](leadcheck.py) separate payment pages, possible rosters, closure language, registered sources and unresolved pages. Only signal flags are stored. The agency website scan reads a limited number of documents per visit. A missing page, denied request or failed catalog check cannot withdraw an approved installation.
* A new publisher still needs independent confirmation of authority, actual operation, scope, reuse rights, dates, direction and location. The [San José pilot](national/#san-josé-pilot) illustrates this process. A mixed service with 37 entries supplied only four eligible observations. Once registered, the routine collector checks for changes without promoting unreviewed rows. A pilot without renewed evidence expires even if its GIS layer remains online.

### Document extraction

[Document checks](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/documents.csv) track formats, access failures, limited reads, fingerprints and retry dates. [Document locations](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/document-locations.csv) index street-pair leads by publisher, page, row and context. Counts describe document references. Several directions, documents or reports can describe one intersection. Matching existing street names does not verify enforcement or direction. A difference can be an alias, OCR error or incomplete name.

The daily job processes [registered sources](#interpreting-coverage), [agency links](document-sources.csv), and eligible links discovered on government websites. It checks up to 72 due starting URLs, prioritizes South Florida and reserves national capacity. It can follow one level of same-host inventory links, including document IDs without a PDF extension. The document reader enforces public HTTPS, local paths, sizes, time budgets, crawl rules and backoff. It reviews up to six documents per host. Links blocked by access policy are left alone. A failed or incomplete document cannot remove independently supported coverage.

The reader handles ordinary text, lists, tables, headings, directions and bounded PDF layout extraction with Poppler. Near-empty PDF pages can be rasterized for local English OCR with Tesseract. OCR always requires verification. Limits are 20 MiB per PDF, 4 MiB per HTML document, 64 pages, up to two scanned pages and 600 rows per document. Image maps, rotated tables, large agendas, scripts and inconsistent formats can still hide locations. A read with zero rows does not establish absence. Reads with results are normally due in seven days. Other successful reads are due in 21 days. Research is capped separately from phone data.

Only previously verified street names are displayed alongside text matches. For unknown material the public ledger retains an agency-scoped pair ID and document reference. To inspect named pairs from a permitted local copy, run the following from a checkout with the corresponding extractor. The command verifies the signed edition, file hash and extracted rows. Keep unreviewed material private.

```sh
python3.12 cameras/documents.py path/to/redlight-v1 'https://agency.gov/roster.pdf' path/to/roster.pdf
```

Approved [Florida](florida/), [municipal](municipal/), and [dated document](dated/) adapters check defined enforcement sections, dates, jurisdiction and road evidence before publication. A changed format or an unapproved source cannot automatically add alerts. New data in supported live formats can be delivered through the signed channel without an app change. A dated activation notice or a frozen report needs renewed evidence when changed or expired.

### Government website diagnostics

[government.csv](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/government.csv) has one line per attempted domain retained in the current registry. The count describes discovery coverage across a broad government directory. An agency may have multiple names or domains, no working website or no enforcement program. A site check that succeeds only on a homepage is labeled separately. The last successful date survives later failures.

Government lookups require public HTTPS, verified certificates and robots permission. The collector can resolve relative sitemap paths and validate a declared canonical host with its own rules. A failed connection to a www host can be followed by a check of its registered bare domain with fresh policy checks. An explicit refusal stops the request. Off-site redirects, unsupported paths, inaccessible policies and unsupported delays remain on hold. A redirect to an unrelated domain cannot authorize a new origin. Network and parser failures carry reason codes, a stage and a retry date. The parser upgrade revisits earlier ambiguous validation or connection errors once and refreshes eligible pages for classification. Existing denial, DNS and crawl-delay holds keep their schedules. Ordinary rotation resumes after this bounded pass.

## First nationwide expansion

On December 30, 2026, [the expanded edition](https://github.com/1tsbryann/gmo-school-zones/tree/8387641ff8c16af67cc3335c91df07de2b9ac654) added 304 confirmed source records and held one previous observation pending relocation. [The preceding edition](https://github.com/1tsbryann/gmo-school-zones/tree/a25bb0b1a1c50f19f5dd84a619d1aa4c3040305b) displayed 1,389 sites. Grouping nearby approach addresses at the same Chicago intersections reduces that estimate by 131 without removing any underlying observation. The table compares the same grouping method in both editions. The [comparison data](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/8387641ff8c16af67cc3335c91df07de2b9ac654/coverage.json) includes the parallel count of 1,563 using the earlier method. Subsequent daily comparisons may show zero if only discovery, source checks or dates changed.

| Measure | Previous | Expanded | Change |
| --- | ---: | ---: | ---: |
| Confirmed US source records | 1,759 | 2,062 | +303 |
| Estimated US junctions | 1,258 | 1,432 | +174 |
| Mapped agencies after name normalization | 62 | 86 | +24 |
| Represented states plus DC | 17 + DC | 18 + DC | +1 |
| Florida junctions | 269 | 275 | +6 |
| Florida paths | 122 | 189 | +67 |
| Miami-Dade junctions | 67 | 70 | +3 |
| Miami-Dade paths | 22 | 34 | +12 |
| Broward junctions and paths | 17 and 13 | 17 and 13 | 0 |
| Palm Beach junctions and paths | 8 and 15 | 8 and 15 | 0 |

Additional Miami-Dade paths came from Aventura, North Miami Beach and Miami Beach. [Florida evidence and unresolved cases](florida/#south-florida-findings) explain the review. None of these figures measure real-time operation, legal enforcement or nationwide completeness.

### Following a discovery through to an update

The government scan returned [Pinecrest's US 1 roster](https://www.pinecrest-fl.gov/Government/Police/Red-Light-Camera-Safety-Program). A separate review confirmed that the agency explicitly identifies northbound traffic. A corridor list reader now checks that source. Cross-checking the roster against the state and federal road network added five approach paths at already counted junctions. The remaining entry has an incomplete road description and stays held. This brings Florida to 194 paths, including 39 in Miami-Dade. It leaves the 1,432 national site estimate unchanged. The [second publication](https://github.com/1tsbryann/gmo-school-zones/tree/7d6eed724765aaa987911bc3b3df1fb026d43393) preserves the results of the earlier scan for comparison.

## Operations and recovery

A standard GitHub-hosted runner is scheduled daily at 07:17 UTC. The collector checks each publisher only when due. It uses Python 3.12, Poppler for PDF tables, and a hash-pinned pyshp wheel for geographic checks. Signing uses the standard library and OpenSSL in a separate clean job. The phone has its own optional weekly check on unmetered networks. No paid service or owner-hosted compute is required. Delayed or disabled schedules can age out evidence. Check the last workflow date, re-enable after inactivity and use Run workflow when necessary. Static report reviews have fixed deadlines. Confirm replacements with the agency and regenerate geometry before renewing those. Collector failures retain the previous evidence dates. A source withdrawal removes only that source's observations in the next complete revision. Small unexplained disappearances require a second consistent scan on a later day. Explicit retirements can take effect immediately. Missing items and confirmed physical retirements remain distinct. Large unexplained losses, unexpected insertions, material relocations or changed receipts require manual review. Errors appear in coverage and workflow warnings.

Test with Python 3.12 from the repository root.

```sh
python3.12 -m unittest discover -s cameras/tests -v
python3.12 -m unittest discover -s cameras/florida -v
python3.12 -m unittest discover -s cameras/national -v
python3.12 -m unittest discover -s cameras/municipal -v
python3.12 -m unittest discover -s cameras/layers -v
python3.12 cameras/harvest.py --offline --out /tmp/redlight-replay.json
git clone --depth=1 --branch redlight-v1 https://github.com/1tsbryann/gmo-school-zones.git /tmp/camera-feed
python3.12 cameras/channel.py /tmp/camera-feed
```

The publication job independently restores and verifies the last generation in a clean environment. Only that job can use the camera-specific managed secret. The sign step has no GitHub write token. A single fast-forward publishes the entire staged result. The previous packet filenames remain during cache convergence. On failure, repair the collector or restore reviewed source inputs and issue a higher edition. Never reset the serving branch, reuse an edition, change the school release marker or alter the equipment branch.

## Wire format

Fetch [index.gmri](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/refs/heads/redlight-v1/index.gmri). All four files have a 384-byte RSA-3072 SHA-256 signature over the remaining bytes, verified with the pinned public key in this directory. The ASCII index contains the protocol, increasing UTC edition, issue day, last install day, and SHA-256 of the public evidence archive. Days are counted from 1970-01-01 UTC. Three rows list Florida, East and West identifiers, SHA-256, exact packet length, and observation count. Fetch only changed region files by name and digest from the same branch. Verify size, hash, signature, bounded gzip contents, region and record counts before an atomic commit. An index older than 35 days cannot install. Individual evidence expires independently even while offline.

The UTF-8 regional table uses source rows and observation rows. Fields are tab-separated. Coordinates are signed integer ten-millionths of degrees. A dash denotes absent geometry or bearing. The full evidence file and research dashboard are separate from device downloads. See [redline.py](redline.py) and [channel.py](channel.py). Read the [publisher-specific notices](national/NOTICE.md) before reuse.
