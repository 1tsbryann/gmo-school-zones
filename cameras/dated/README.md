# Dated red-light camera evidence

This reader adds two document formats to the shared municipal road matcher. It runs only on reviewed HTTPS sources in [sources.json](sources.json). Adding another jurisdiction does not require hardcoded intersections or coordinates. Set the agency, policy, scope, road edition, public URL, independent evidence link, review deadline and licensing basis. Retain a dated offline snapshot and review the omissions.

## Enforcement dates in PDF tables

[PennDOT](https://docs.penndot.pa.gov/Public/Bureaus/BOO/TSPortal/AutomatedEnforcement.html) publishes an [ARLE table](https://docs.penndot.pa.gov/Public/Bureaus/BOO/ARLE/arleprograms.pdf). The March 2026 edition contains 51 rows across two pages. Of these, 42 cover Philadelphia, which has its own [PPA reader](../national/README.md). Four Philadelphia rows lack installation and enforcement dates. This reader validates the full table structure and operates on the nine rows from four additional jurisdictions.

| Agency | Listed | Matched | Other evidence and holds |
| --- | ---: | ---: | --- |
| Abington Township | 3 | 3 | [Township brochure](https://www.abingtonpa.gov/DocumentCenter/View/1163/Red-Light-Photo-Enforcement-Brochure-PDF). One road junction is exactly on a township polygon vertex. |
| Bensalem Township | 2 | 1 | [Police notice](https://crimewatch.net/us/pa/bucks/bensalem-pd/15488/post/video-bensalem-township-launches%C2%A0automated-red-light-enforcement). One ambiguous highway reference. |
| Montgomery Township | 2 | 1 | [Township bulletin](https://content.govdelivery.com/accounts/PAMONTTWP/bulletins/406a0fa). One unmatched reference. |
| Warrington Township | 2 | 2 | [Police roster](https://crimewatch.net/us/pa/bucks/warrington-twp-pd/34642/content/automated-red-light-photo-enforcement-arle). |

Preserve page, row number, approval and enforcement dates. Require continuous row numbers and repeated column headings. The enforcement date and warning period must both have passed before the publisher's update month. Time passing alone cannot activate a planned entry. Only fully matched cases receive coordinates. No approach is inferred from these rows.

## Dated HTML notices

[Anne Arundel County's program](https://www.aacounty.org/police-department/automated-traffic-enforcement-red-light-camera-program) distinguishes active, planned and former locations. The [launch release](https://www.aacounty.org/police-department/about-us/news/anne-arundel-county-launches-automated-red-light-traffic) announces two movements starting May 7, 2025. The [expansion release](https://www.aacounty.org/police-department/about-us/news/anne-arundel-county-police-department-announces-activation-new) announces a third starting July 16, 2026. The published 30-day warning periods elapsed before review. Each announcement has a pinned receipt. A changed activation, hidden passage or withdrawal language requires review. Street names and bearings come from these police releases. No restricted GIS locations are imported.

## Renewal

All ten matched observations expire by March 29, 2027, or earlier under the ordinary 90-day limit. A successful check of an old document cannot extend the review cap. Confirm continued operation and scope before changing it. The next collector runs independently for each agency with a 14-day check interval, subject to backoff. A failed check cannot fabricate a withdrawal.

Only discrete agency-reported facts and independently reconstructed junctions are distributed. Geometry comes from public-domain [U.S. Census Bureau TIGER/Line 2026](https://www2.census.gov/geo/tiger/TIGER2026/) streets, alternate names and county subdivision boundaries. Sources, receipts, supporting edges, node and geometry input hashes accompany each snapshot. No newspaper copy, photographs, maps, document text or raw GIS files are included.

Run the isolated checks with `python3.12 -m unittest discover -s cameras/dated -v`. For an online replay use `python3.12 cameras/dated/feed.py --only dated-abington --refresh --out /tmp/abington.json`.
