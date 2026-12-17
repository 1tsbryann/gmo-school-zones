# Operations and recovery

## Normal cycle

[The scheduled workflow](../.github/workflows/database.yml) runs on the default branch at 09:37 UTC. The same workflow supports manual runs with an optional early recheck of all agency feeds. One production group serializes runs. No personal computer, paid model, external scheduler, domain or account on the receiving device is needed.

1. A standard hosted Linux runner runs offline tests, checks the latest immutable release against the recent release history and verifies its signed state. The first run is allowed only on an empty release and tag history.
2. The collector checks due sources and retries prior failures on a later UTC day. It searches the public ArcGIS catalog weekly. Entries are leads for review. It checks the school count reference every 30 days. One Geofabrik state extract is selected each day, with least recently attempted states first. A failure consumes the turn so other states continue to advance.
3. An unsigned candidate is transferred only on change or required renewal. A separate runner verifies the prior release and candidate lineage. A signing step reads the protected environment secret in memory and uses a temporary private file. The publication environment is restricted to main. No secret is exposed to the network collector or a pull request.
4. The publisher checks that main has not advanced, creates a draft, reads back and verifies every upload and rechecks the predecessor. It promotes only a complete set. Release immutability protects published assets. The latest link only discovers the edition.
5. A fresh runner downloads the public files without a download credential, verifies them, recomputes the statistics, updates the public [health history](https://github.com/1tsbryann/gmo-school-zones/commits/health/) and builds the static Pages dashboard. Its deployment is separate from release promotion. The dashboard links to its source run and the exact tag.

## Failure playbook

| Condition | Handling and recovery |
| --- | --- |
| Temporary HTTP failure, changed schema, invalid page, abrupt count change or damaged extract | Preserve accepted evidence and its old check date. The affected feed reports the issue. Check source metadata and rate guidance before a new manual pass. Never lower a bound merely to make a test pass. |
| Successful source check with removed evidence | Remove the dependent road or withdraw only the affected speed. Keep a tombstone or a held review marker. Review changes against their sources before restoration. An unavailable service cannot prove withdrawal. |
| Invalid predecessor, unexpected public release, signature error or rollback | Abort. Verify the last public tag and source revision independently. Investigate authority or repository state. Restore availability or correct the latest pointer to the highest verified tag before retrying. |
| Interruption before promotion | Existing clients remain on the previous edition. Retry the production run. An exact-name draft for that revision is refilled and read back. A stale draft from another day is never a download target. Inspect abandoned drafts before manual cleanup. |
| Interruption after promotion or during Pages | Verify the public tag. Rerun from current main. Unchanged data do not create a duplicate edition. The reporting step can rebuild the dashboard from the public release. |
| Valid signature but bad data | Compare the historical JSON to the live evidence, fix the registry or withdraw the affected record, test and publish a higher revision. Never rewrite a signed edition or serve an older revision as current. |
| Expired signing authority access | Stop publication, recover the same protected key using an authorized backup and verify the public fingerprint. A new key requires independent trust distribution. No public artifact contains the private key. |

The dashboard flags checks over 72 hours old and expired indexes using the viewer's clock. [Actions](https://github.com/1tsbryann/gmo-school-zones/actions) shows failed workflows even when Pages is unavailable. A failure of GitHub itself can affect monitoring and distribution simultaneously. Keep a last verified local edition for offline use and enforce record expiry.

## Cost and maintenance

The incremental hosted cost for the deployed public project is **$0 per month** under the checked free terms. This is a configuration and usage assessment. The project uses no paid tier, larger runner, persistent compute, paid API, paid alerting service or external storage. Standard hosted Actions jobs in public repositories are free under [Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions). Runner jobs perform only this repository's data build, checks, releases and documentation, subject to the [additional product terms](https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features). Temporary artifacts expire after one day. No paid fallback is configured.

* The [hosted job limit](https://docs.github.com/en/actions/reference/limits) is six hours. Individual job timeouts here are 75, 20, 15 and 12 minutes. Agency intervals and volume bounds live in [the feed registry](../config/feeds.json).
* [Schedules](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule) can run late or be dropped. GitHub can suspend schedules after 60 days of repository inactivity. The health branch records real observations on successful runs. Check the last verified date and GitHub notifications periodically. If scheduling is disabled, enable the workflow and run it manually from main. There is no separate always-on monitor.
* [GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases) currently allow up to 1,000 assets per release, each under 2 GiB. The protocol currently uses 13 assets and caps the authenticated inventory at 96 MiB. No application maps or unrelated files are hosted.
* [Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits) hosts only public, noncommercial project documentation and statistics. Keep the site under 1 GB and monitor the 100 GB monthly soft bandwidth limit. The dashboard does not proxy database traffic. If policies or demand change, reduce load or pause affected jobs before considering any paid service.
* Review source changes, licenses, new leads, exceptional calendars, annual school counts, time zones and dependency pins regularly. New road geometry inferred from multiple inventories and new numeric claims need evidence review. Fully automatic growth is limited to adapters with explicit controls. Check scheduled runs, health history, integrity alerts and unreviewed withdrawals. There is no promise of comprehensive national coverage or continuous uptime.
