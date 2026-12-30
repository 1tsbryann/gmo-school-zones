# Municipal red-light rosters

The collector pairs a reviewed red-light roster from an agency webpage or PDF with independently derived junctions from federal street data. [Publisher notices and coverage](NOTICE.md) include dates, exclusions, and renewal criteria. A confirmed record means that an agency reported red-light enforcement and the named roads passed the junction checks. It cannot confirm today's operating state, camera pole, lane, or citation decision.

Run from the repository root with Python 3.12. Live police PDF refreshes use Poppler’s pdftotext through the same bounded process runner as document discovery. Offline replay and the tests below do not need Poppler, paid geocoding, or an API key.

```sh
python3.12 -m unittest discover -s cameras/municipal -v
python3.12 cameras/municipal/feed.py --out /tmp/municipal.json
python3.12 cameras/municipal/feed.py --only city-portland --refresh --out /tmp/portland.json
python3.12 cameras/municipal/feed.py --only city-desmoines --refresh --out /tmp/approaches.json
```

The default run checks and returns the offline snapshots with their original dates. The parent collector runs each source separately on a seven-day interval. An error blocks that refresh. The parent handles retention, drop checks, expiry, regional packaging, and signing.

## Evidence controls

1. Read bounded HTTPS documents from the reviewed registry. Use exact enforcement-section boundaries and require the agency's red-light context. Validate row structure, headings, counts where published, status values, travel directions and dated notices. Restrictive or uncertain movements stay out. Do not import links, speed-only tables, or navigation text.
2. Load the specified Census county or equivalent. Check the place polygon as well for cities that occupy only part of their county. Match normalized street names and Census alternative names. Preserve explicit compass and street-type evidence. Require two distinct road edges sharing an actual Census node. Reject ramps, decked roads, grade-separated crossings without shared nodes, and ambiguous names. Names may differ in word spacing. A compass prefix and equivalent suffix match only on identical edge IDs. For a reviewed shared-boundary program, the road node can lie exactly on a Census place vertex. There is no distance allowance outside that boundary.
3. Withhold road pairs having more than eight nodes or any pair farther apart than 50 m. The representative node must be within 35 m of every qualifying node. Check any agency-supplied approach against the first road's axis within 42 degrees. Retain only agency-reported directions. A road axis alone cannot establish legal travel direction or enforcement direction.
4. Generate IDs from the publisher, normalized pair, and reported heading. For identical federal nodes and headings in one roster, keep a single eligible observation and link the other names to its ID. Distinct reported directions remain separate. Unknown approaches retain no heading. Unlocated or inactive observations have no coordinates. Preserve the node, supporting edges, federal input digests and source fact receipt. The receipt hashes normalized facts in canonical order, so page-layout changes alone do not alter it.

## Automatic collection and review

For a live HTML registry entry, read only the designated table or list. New rows can pass automatically when they match the reviewed format, authority, status and geographic checks. A dated transition notice must identify the new locations separately from the old sites. Require a pinned fact receipt and wait until the warning period ends. Activation lists declaring a warning period on each new row are evaluated by date. A future row remains pending.

For reports, [the readers](reports.py) extract only the reviewed page and enforcement section. Supported layouts include wrapped table rows with movement and citation columns, bullet lists with route aliases stated in that report, and a set of annual statistics tables with one heading per intersection. A numeric movement code alone supplies no bearing. Reject turn-only movements and hold missing or ambiguous evidence.

The registry pins the reviewed document digest and the relevant section of a separate current agency page. A historical statistics table also requires a reviewed current exhibit linked from that page and matching the approved digest. An annual report alone cannot establish current operation. Changes require renewed review. No scanned page, OCR result, generic discovery hit, or unrecognized report format can directly add a warning. [The source notes](NOTICE.md) explain each scope and deadline.

## Adding and renewing sources

Review the authority, redistribution basis, coverage period, camera type and actual start of enforcement. Add the jurisdiction and parser policy in [sources.json](sources.json). Never add per-camera coordinates or street overrides. Keep a source to one county edition and reviewed geographic scope. Add fixture tests if the publisher needs a new parser. Inspect every excluded row and any movement, overlap, or retirement before updating an offline snapshot. Recompute the jurisdiction lookup and run the parent offline harvest and channel regressions before publication.

An undated current-looking page alone cannot extend the review deadline. For capped sources, obtain current agency confirmation or new dated operation or citation evidence for the relevant roster. Reconcile changes, verify the end of any warning period, and update the review date and pinned receipt when warranted. If evidence cannot be renewed, leave the cap in place. Do not promote a proposal or procurement entry to fill a gap.
