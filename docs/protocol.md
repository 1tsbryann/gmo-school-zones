# Signed snapshots

The [codec](../src/wire.py), [download verifier](../src/release.py) and [regional ownership table](../src/common.py) define the format. The project uses whole regional snapshots so an offline client can skip any number of releases without applying a chain of patches.

## Choosing a region

| ID | File stem | Authority |
| --- | --- | --- |
| 6 | open-fl | Florida agency and inferred roads |
| 7 | open-east | Eastern states and DC as listed in the ownership table |
| 8 | open-west | Remaining states outside Florida and the eastern region |
| 9 | community-us | Separate OpenStreetMap derivative for all states and DC. No numeric authority |

A single release tag is `db-<revision>`. Its revision is UTC epoch day × 1,000 plus an increasing counter from 1 to 999. An unchanged regional sequence and signed package must stay byte-identical. One source has one region. A durable road key consists of a source and a local identifier. Deleted keys survive in subsequent complete snapshots for clients that skipped a release.

## Discovery and trust

Each signed envelope contains four magic bytes, 384 signature bytes, then a payload. The signature is RSA-3072 PKCS#1 v1.5 with SHA-256 over the exact domain separator from the codec and the payload. Verify the expected magic, pinned key and signature before interpreting the payload. Never replace the trust root from a downloaded manifest. No release URLs are taken from user-supplied text or signatures.

* [manifest.gmosig](https://github.com/1tsbryann/gmo-school-zones/releases/latest/download/manifest.gmosig) uses GMR1 and contains canonical UTF-8 JSON. It identifies the repository, revision, predecessor, source commit, dates, package sequences, sizes and SHA-256 values. Its payload exactly matches manifest.json. Retrieve the signed envelope to authenticate the plain manifest.
* [index.gmozones](https://github.com/1tsbryann/gmo-school-zones/releases/latest/download/index.gmozones) uses SGI1. Its bounded binary payload contains a schema integer of 1, revision, issue day, last valid day and a one-byte count. Each entry gives unsigned one-byte regional ID, schema, sequence, byte size and 32 digest bytes. Integers are signed 32-bit, big-endian, unless otherwise specified. The four-entry signed index is 585 bytes.
* Build a stable HTTPS path from the verified revision and the known region stem, `/releases/download/db-<revision>/<stem>-<sequence>.gmozones`. Compare size and SHA-256 with the index. SGZ1 authenticates gzip-compressed, bounded, big-endian regional records. Allow only the expected HTTPS GitHub release redirects. No account credential is needed.
* The regional JSON and monitor.json.gz permit release recovery and independent inspection. The binary does not include the entire review history. Verification rebuilds every regional binary body and computes national coverage from the JSON. The OpenStreetMap derivative is downloadable separately under its own terms.

## Data semantics and installation

Schema 4 carries origins, calendar rules, roads and withdrawal markers. Schema 6 adds one byte immediately after each signed 16-bit rule reference and before the verified spans. Low bits 0–1 encode agency designation (0), inferred caution (1) or community caution (2). Bit 2 marks a speed conflict. Other values are reserved. A conflict may carry no numeric speed or active claim. Schema 5 represents explicit complete withdrawal, with no live rows and a nonempty retirement set.

Dates are inclusive UTC epoch days for validity. Evaluate calendar windows against the specified local time zone, with the end minute exclusive. A school-day calendar uses explicit dates. No rule means no current activation determination. Coordinates are signed latitude, longitude pairs scaled by ten million. Supported intervals are millionths of distance along the encoded polyline, measured in the recorded orientation. Directions 0–3 encode unknown, both, forward and reverse. Speeds are mph. Zero denotes unknown. Listed times are display metadata only.

A client should check the index validity, authority and sequence against a durable high-water mark. Skip identical signed packages. Refuse a lower sequence, reused sequence with a new digest, unexpected region, unknown flags, malformed records, invalid geometry, missing withdrawal history or rollback of evidence dates. Download into temporary storage. Never install one partially read file or treat a transport error as a withdrawal. Keep a previous validated edition for recovery. Enforce snapshot, individual record and calendar expiry even without a network connection.

A compressed regional snapshot avoids rebuilding a whole nationwide database for a local change. The earlier signed format already supports per-record evidence dates, directed spans and offline lookup. A separate SQLite file would require another on-device database and migration. For this data size a bounded in-memory spatial grid is sufficient.

## Inspect regional downloads

The [one-shot cache](../src/update.py) and [binary reader](../src/reader.py) work with the compact files alone. The complete publication verifier separately compares the compact records and the recoverable JSON. Use the commands in the [README](../README.md) with Python 3.12, OpenSSL, system time zone data and a local POSIX filesystem supporting advisory locks, fsync and atomic rename.

A cache is a private, dedicated directory. Writers hold an exclusive lock. Each verified package is stored by SHA-256. The final commit is a durable receipt containing the signed index, the selected regions and an accidental-damage checksum. The highest committed revision is authoritative. Interrupted downloads can leave unreferenced files, which are checked again before reuse. Cleanup retains the two most recent receipts and their referenced data. Never delete the high-water receipt to get around a failed check.

* A failed update before commit leaves the previous receipt authoritative. Retry with the same arguments. Online verification also repairs missing or damaged package files using the corresponding immutable tag.
* Offline inspection verifies the installed packages and reports the index freshness separately. The last accepted record remains usable for inspection through its own expiry and the package expiry. A missing or damaged selected package stops verification. Older receipts are retained for diagnosis, never silently reactivated after withdrawals.
* A damaged receipt requires recovery from a trustworthy backup or independent confirmation of the highest accepted revision. The receipt checksum cannot protect a cache against a local party able to rewrite or remove its history.
* The command reports eligibility by date and speed evidence only. Local time windows, flashing lights, the presence of children, the specific road and direction all require separate interpretation. The command makes no active-speed determination.

## Optional campus downloads

Protocol 1 GMR1 manifests have no campus section. Protocol 2 adds a separate frontage table with exactly one descriptor for each state and D.C. Each carries sequence, SHA-256, bytes, source vintage, expiry and number of clips. The 585-byte road index and regional authority remain unchanged. Each new or changed state appears in the release where its sequence was issued. Later manifests reuse immutable state URLs. Build the path as `/releases/download/db-<sequence>/near-<ST>-<sequence>.gmosites`. Obtain the signed manifest on each online pass. Check its date and sequence, refuse conflicting checksums and older state editions, and authenticate every required data object before committing the new state selection.

SGF1 uses its own signature domain in [wire.py](../src/wire.py). The payload is a gzip member containing canonical JSON bounded to 32 MiB expanded. The full signed download is bounded to 6 MiB per state. Version 1 includes state, sequence, vintage, expiry, attribution, license, retired identifiers and rows. Each row has seven fields in this order.

1. OpenStreetMap street way ID
2. Street version
3. Street label
4. County FIPS
5. Street travel in encoded orientation, one of both, forward or reverse
6. Campus references with w or r prefix and observed versions
7. Clipped latitude and longitude pairs scaled by ten million

This layer cannot express a legal restriction, numeric limit, schedule or entrance. Clip IDs are the first 24 hex digits of SHA-256 over canonical JSON of way ID, sorted campus keys and coordinates as a three-element array. [The verifier](../src/frontage.py) checks evidence shape, ownership, geometry, dates, live and retired identity separation and report totals. [The regional cache](../src/nearby.py) stages immutable packets by digest, recovers broken local packets, retains two editions and atomically commits one signed receipt after all selected states validate. Offline inspection never activates expired data. Even a signed expired state may be installed for its retirement list, with zero available clips.

The dashboard counts active clips at the publication date. State campus and way counts are distinct within each state only. A place or road spanning a border must not be added across states as a count of unique schools or roads.
