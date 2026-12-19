# Optional offline equipment catalog

This channel is independent of the school database. The [signed catalog](https://raw.githubusercontent.com/1tsbryann/gmo-school-zones/equipment-v1/rules.gmo) contains public rule data only. The first 384 bytes are an RSA-3072 SHA-256 signature over the remaining ASCII TSV. Only the public DER key is in this repository. The app has an offline copy. No observations, encounter histories, private app code or user locations are published.

## Maintenance

The weekly Equipment rules run compares the [Bluetooth SIG registry](https://www.bluetooth.com/specifications/assigned-numbers/) and the RF Sentinel documentation revision with review baselines. Check the workflow summary and warnings. Changes are leads for review only. A vendor registration is insufficient evidence of a specific product. No upstream code, content or observations are imported by the watcher. After checking changes, refresh the baseline prefixes in the workflow.

Update rules.tsv after independent verification and redistribution review. Increase the integer edition, including when restoring a previous selection. Run `python3 -m unittest discover -s tests -p test_equipment.py`. Only changes accepted on main can publish. The publication environment uses a dedicated key. The equipment-v1 branch carries one signed file. Existing clients keep their last verified edition during outages. The weekly job cannot sign data.

Each row contains a unique ID, category, role, selector, value, score, normal/context flag, label and source. For reviewed built-in definitions, use the ID as selector and a dash as value. The app supplies existing labels and citations for known IDs. Templates list the stable base identifiers, categories and roles. Literal selectors allow additions and corrections without an app release. New IDs require an explicit label and provenance. Remove a row to withdraw it. Vendor prefixes and company identifiers are context only. Scores are relative rule weights. They do not measure probabilities. Registry references include Bluetooth SIG Assigned Numbers and IEEE Registration Authority vendor allocations. No downloadable expressions or code are accepted.
