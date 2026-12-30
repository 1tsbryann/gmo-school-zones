# Municipal red-light rosters

The collector pairs a municipal list or table of red-light installations with independently derived junctions from federal street data. [Publisher notices and coverage](NOTICE.md) include dates, exclusions, and renewal criteria. A confirmed record means that an agency reported red-light enforcement and the named roads passed the junction checks. It cannot confirm today's operating state, camera pole, lane, or citation decision.

Run from the repository root with Python 3.12. No extra dependencies, geocoding account, API key, or city GIS map is needed.

```sh
python3.12 -m unittest discover -s cameras/municipal -v
python3.12 cameras/municipal/feed.py --out /tmp/municipal.json
python3.12 cameras/municipal/feed.py --only city-portland --refresh --out /tmp/portland.json
```

The default run checks and returns the offline snapshots with their original dates. The parent collector runs each source separately on a seven-day interval. An error blocks that refresh. The parent handles retention, drop checks, expiry, regional packaging, and signing.

## Evidence controls

1. Read one bounded HTTPS document from the reviewed registry. Use exact enforcement-section boundaries and require the agency's red-light context. Validate row structure, headings, counts where published, status values, travel directions and dated notices. Restrictive or uncertain movements stay out. Do not import links, speed-only tables, or navigation text.
2. Load the specified Census county or equivalent. Check the place polygon as well for cities that occupy only part of their county. Match normalized street names and Census alternative names. Preserve explicit compass and street-type evidence. Require two distinct road edges sharing an actual Census node. Reject ramps, decked roads, grade-separated crossings without shared nodes, and ambiguous names. A word-spacing variant can match, a fuzzy nearby street cannot.
3. Withhold road pairs having more than eight nodes or any pair farther apart than 50 m. The representative node must be within 35 m of every qualifying node. Check any agency-supplied approach against the first road's axis within 42 degrees. Retain only agency-reported directions. A road axis alone cannot establish legal travel direction or enforcement direction.
4. Generate IDs from the publisher, normalized pair, and reported heading. Unknown approaches retain no heading. Unlocated or inactive observations have no coordinates. Preserve the node, supporting edges, federal input digests and source fact receipt. The receipt hashes normalized facts in canonical order, so page-layout changes alone do not alter it.

## Adding and renewing sources

Review the authority, redistribution basis, coverage period, camera type and actual start of enforcement. Add the jurisdiction and parser policy in [sources.json](sources.json). Never add per-camera coordinates or street overrides. Keep a source to one county edition and reviewed geographic scope. Add fixture tests if the publisher needs a new parser. Inspect every excluded row and any movement, overlap, or retirement before updating an offline snapshot. Recompute the jurisdiction lookup and run the parent offline harvest and channel regressions before publication.

An undated current-looking page alone cannot extend the review deadline. For capped sources, obtain current agency confirmation or new dated operation or citation evidence for the relevant roster. Reconcile changes, verify the end of any warning period, and update the review date and pinned receipt when warranted. If evidence cannot be renewed, leave the cap in place. Do not promote a proposal or procurement entry to fill a gap.
