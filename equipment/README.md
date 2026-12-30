# Optional offline equipment catalog

This channel is independent of the school database. The [signed catalog](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/equipment-v1/rules.gmo) contains public rule data only. The first 384 bytes are an RSA-3072 SHA-256 signature over the remaining ASCII TSV. Only the public DER key is in this repository. The app has an offline copy. No observations, encounter histories, private app code or user locations are published.

## Maintenance

The weekly Equipment rules run compares the [Bluetooth SIG registry](https://www.bluetooth.com/specifications/assigned-numbers/) and the RF Sentinel documentation revision with review baselines. Check the workflow summary and warnings. Changes are leads for review only. A vendor registration is insufficient evidence of a specific product. No upstream code, content or observations are imported by the watcher. After checking changes, refresh the baseline prefixes in the workflow.

Update rules.tsv after independent verification and redistribution review. Increase the integer edition, including when restoring a previous selection. Run `python3 -m unittest discover -s tests -p test_equipment.py`. Only changes accepted on main can publish. The publication environment uses a dedicated key. The equipment-v1 branch carries one signed file. Existing clients keep their last verified edition during outages. The weekly job cannot sign data.

Each row contains a unique ID, category, role, selector, value, score, normal/context flag, label and source. For reviewed built-in definitions, use the ID as selector and a dash as value. The app supplies existing labels and citations for known IDs. Templates list the stable base identifiers, categories and roles. Literal selectors allow additions and corrections without an app release. New IDs require an explicit label and provenance. Remove a row to withdraw it. Standalone vendor prefixes and company identifiers are context only. Templates marked literal require an explicit selector and value. Scores are relative rule weights. They do not measure probabilities. Registry references include Bluetooth SIG Assigned Numbers and IEEE Registration Authority vendor allocations. No downloadable expressions or code are accepted.

## Edition 2 • December 30, 2026

The [December 24 change](https://github.com/CIS-C0/RFSentinel/commit/487b184e36cb5a66f6148134b04fbdcfb5b68425) concerns drone classification. The [December 30 documentation change](https://github.com/CIS-C0/RFSentinel/commit/376e2b043994a399860cb66a67a172f89b0f6f94) concerns drones and consumer wearables. Neither establishes a new match in this catalog. Both have been reviewed. No upstream rules were imported.

The publisher checks all 28 literal vendor assignments in the 36-rule edition against the [IEEE MA-L list](https://standards-oui.ieee.org/oui/oui.csv) and [Bluetooth SIG company list](https://bitbucket.org/bluetooth-SIG/public/src/main/assigned_numbers/company_identifiers/company_identifiers.yaml). One registrant is private. Its field attribution stays available at low confidence, below the standard standalone chime threshold. No stronger match was changed. Field reports alone cannot establish an owner.

Weekly checks validate the signed download against main, then check the registry entries. Missing, duplicated or changed assignments require review. Update assignments.tsv alongside reviewed vendor rows, using exact registrant names. Registration is organizational evidence only. Keep third-party lists out of the repository. A registry outage blocks new publication while installed copies remain usable.
