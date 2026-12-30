# Public red-light enforcement data

[Coverage](https://1tsbryann.github.io/gmo-school-zones/cameras.html) · [Signed channel](https://github.com/1tsbryann/gmo-school-zones/tree/redlight-v1) · [Publication history](https://github.com/1tsbryann/gmo-school-zones/commits/redlight-v1/) · [Checks](https://github.com/1tsbryann/gmo-school-zones/actions/workflows/redline.yml)

The camera channel is a supplement to other offline observations. Keep each source separate through collection, reconciliation, expiry and withdrawal. A published location describes a reported enforcement installation. It cannot identify live operation, an applicable lane, or whether a violation occurred.

## Interpreting coverage

* [Florida](florida/) includes the state survey and independent city records. [Jurisdiction review](florida/jurisdictions.csv) covers all counties and incorporated places. A police department can serve several places. Reference-point county assignments are approximate. State totals, municipal sites, and historical observations have different definitions.
* [National sources and notices](national/NOTICE.md) include agency GIS, automated enforcement inventories and recent red-light citation aggregates. Individual drivers, plates, images and reports are excluded.
* [Additional inventories](junctions/) join listed road pairs to federal junctions. Honolulu, Mesa and Knoxville use independent enforcement sections. Providence procurement evidence stays outside the published alerts.
* The [US ledger](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/redlight-v1/jurisdictions.csv) includes US states, DC, five inhabited territories, available county equivalents and Census places except CDPs. It does not enumerate every local enforcing authority. Geographic presence does not establish the program operator. Zero means no matched published reference, never proof of no enforcement. Boundaries and names derive from [Census 2025 cartographic boundary files](https://www2.census.gov/geo/tiger/GENZ2025/kml/), generalised to 1:500,000. Source locations are joined by point in polygon and a reviewed coordinate-to-GEOID lookup. New or moved points remain in state totals and are counted separately when no county mapping exists. Refresh the lookup from county and place polygons when adding evidence.
* Discovery checks [IIHS](https://www.iihs.org/research-areas/red-light-running/red-light-camera-communities) for national count and list changes and the public ArcGIS search catalog for new or modified service IDs. These are research leads. The IIHS figure counts communities. There is no established total number of physical cameras. No community reports are included in these signed packets. Previously distributed data retain their own licenses.
* The evidence ledger preserves every reviewed input and its decision. Only confirmed observations with a current evidence window enter signed regional packets. Approach counts use distinct reported bearings at an estimated site. Counted directions are not necessarily directional warning paths. A name, compass heading, enforcement report or address alone cannot produce a path. No ramps, turn-only restrictions, traffic webcams, license-plate readers, standalone speed cameras, proposed sites or already retired equipment qualify on that basis.
* The collector groups coordinates within 40 m of a fixed reference in the same state. Matching normalized road pairs within 120 m can corroborate the same complex junction. This is a reproducible estimate with potential errors at close urban blocks or large interchanges. Counts never imply that every approach is covered. A user device can suppress additional duplicates against its existing data.

## Operations and recovery

The weekly standard public GitHub runner refreshes feeds that are due. It uses only Python 3.12 standard-library code and OpenSSL for routine work. No paid service or owner-hosted compute is required. Delayed or disabled schedules can age out evidence. Check the last workflow date, re-enable after inactivity and use Run workflow when necessary. Static report reviews have fixed deadlines. Confirm replacements with the agency and regenerate geometry before renewing those. Collector failures retain the previous evidence dates. A source withdrawal removes only that source's observations in the next complete revision. Missing items in a successful inventory are recorded separately from confirmed physical retirements. Large unexplained losses, unexpected insertions, material relocations or changed receipts require manual review. Errors appear in coverage and workflow warnings.

Test with Python 3.12 from the repository root.

```sh
python3.12 -m unittest discover -s cameras/tests -v
python3.12 -m unittest discover -s cameras/florida -v
python3.12 -m unittest discover -s cameras/national -v
python3.12 cameras/harvest.py --offline --out /tmp/redlight-replay.json
git clone --depth=1 --branch redlight-v1 https://github.com/1tsbryann/gmo-school-zones.git /tmp/camera-feed
python3.12 cameras/channel.py /tmp/camera-feed
```

The publication job independently restores and verifies the last generation in a clean environment. Only that job can use the camera-specific managed secret. The sign step has no GitHub write token. A single fast-forward publishes the entire staged result. The previous packet filenames remain during cache convergence. On failure, repair the collector or restore reviewed source inputs and issue a higher edition. Never reset the serving branch, reuse an edition, change the school release marker or alter the equipment branch.

## Wire format

Fetch [index.gmri](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/refs/heads/redlight-v1/index.gmri). All four files have a 384-byte RSA-3072 SHA-256 signature over the remaining bytes, verified with the pinned public key in this directory. The ASCII index contains the protocol, increasing UTC edition, issue day, last install day, and SHA-256 of the public evidence archive. Days are counted from 1970-01-01 UTC. Three rows list Florida, East and West identifiers, SHA-256, exact packet length, and observation count. Fetch only changed region files by name and digest from the same branch. Verify size, hash, signature, bounded gzip contents, region and record counts before an atomic commit. An index older than 35 days cannot install. Individual evidence expires independently even while offline.

The UTF-8 regional table uses source rows and observation rows. Fields are tab-separated. Coordinates are signed integer ten-millionths of degrees. A dash denotes absent geometry or bearing. The full evidence file and research dashboard are separate from device downloads. See [redline.py](redline.py) and [channel.py](channel.py). Read the [publisher-specific notices](national/NOTICE.md) before reuse.
