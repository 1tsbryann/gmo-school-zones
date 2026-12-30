"""Publication clocks must not move camera evidence or block recovery after a gap."""

import copy
import datetime as dt
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import harvest
import redline
from national import feed


def versions(a, b):
    return [("Parking Violations Issued - Fiscal Year 2027", a), ("Centerline", b)]


def epoch(iso):
    return int(dt.datetime.fromisoformat(iso).replace(tzinfo=dt.timezone.utc).timestamp())


class ObservationWindows(unittest.TestCase):
    def setUp(self):
        sources = json.loads((feed.HERE / "sources.json").read_text())
        self.spec = next(s for s in sources if s["id"] == "nat-nyc")
        self.stamps = [epoch("2026-12-15"), epoch("2026-12-28")]
        self.source = dict(
            self.spec,
            releaseDates=["2026-12-15", "2026-12-28"],
            releaseEpochs=list(self.stamps),
            date="2026-12-30",
            latestObservation="2026-10-08",
            reported=1,
            statusCounts={"confirmed": 1},
        )
        self.entry = dict(
            street_name="NB Main St @",
            intersecting_street="Fifth Ave",
            violation_county="MN",
            last="2026-10-08",
            obs="12",
            days="3",
        )
        self.index = {("1", "MAIN ST", "FIFTH AVE"): {(-73.97, 40.76, 13): [0]}}
        row = feed.ny_match(self.source, self.entry, self.index, dt.date(2026, 12, 30))
        self.old = dict(sources=[self.source], records=[row])
        self.today = dt.date(2027, 1, 7)
        self.day = redline.day(str(self.today))

    def test_unchanged_release_keeps_actual_last_day_then_expires(self):
        with (
            patch.object(feed, "TODAY", self.today),
            patch.object(feed, "ny_version", side_effect=versions(*self.stamps)),
            patch.object(feed, "ny_fetch", side_effect=AssertionError("redundant download")),
        ):
            new = feed.run(self.spec, True, self.old)
        self.assertEqual(new, self.old)
        self.assertTrue(redline.reconcile(new, self.day - 1)[0])
        self.assertFalse(redline.reconcile(new, self.day)[0])
        harvest.guard(self.old, new, self.day)
        self.assertEqual(harvest.unexpected(self.old, new, self.day - 1), [])
        self.assertTrue(harvest.observation_watch(new["sources"], self.day))
        self.assertFalse(harvest.observation_watch(new["sources"], self.day - 16))

    def refresh(self, observed, updated=None):
        stamps = updated or [epoch("2027-01-01"), self.stamps[1]]
        with (
            patch.object(feed, "TODAY", self.today),
            patch.object(feed, "ny_version", side_effect=versions(*stamps) * 2),
            patch.object(feed, "ny_sites", return_value=self.index),
            patch.object(
                feed,
                "ny_fetch",
                side_effect=[
                    [dict(last=observed)],
                    [dict(self.entry, last=observed)],
                    [dict(rows=120000)],
                ],
            ) as request,
        ):
            new = feed.run(self.spec, True, self.old)
        harvest.guard(self.old, new, self.day)
        return new, request.call_args_list[1].kwargs["where"]

    def test_legacy_and_centerline_only_refresh_use_original_window(self):
        for legacy in (False, True):
            if legacy:
                del self.source["releaseEpochs"]
            new, query = self.refresh("2026-10-08", [self.stamps[0], self.stamps[1] + 1])
            self.assertIn("2026-10-01T00:00:00", query)
            self.assertEqual(new["records"], self.old["records"])
            self.assertEqual(new["sources"][0]["date"], "2026-12-30")
            self.assertFalse(redline.reconcile(new, self.day)[0])

    def test_new_observations_can_restore_expired_evidence(self):
        new, query = self.refresh("2026-12-21")
        self.assertIn("2027-01-07T00:00:00", query)
        self.assertEqual(new["records"][0]["expires"], "2027-03-21")
        self.assertEqual(len(redline.reconcile(new, self.day)[0]), 1)
        self.assertFalse(harvest.observation_watch(new["sources"], self.day))

    def test_rollback_or_wrong_dataset_is_quarantined(self):
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.refresh("2026-10-08", [self.stamps[0], self.stamps[1] - 1])
        with self.assertRaisesRegex(ValueError, "backwards"):
            self.refresh("2026-10-07")
        self.source["context"] = "https://example.org/wrong"
        with self.assertRaisesRegex(ValueError, "source changed"):
            self.refresh("2026-10-08")

    def test_recheck_observation_rules_at_signing(self):
        for change in (
            dict(expires="2027-01-07"),
            dict(observationDays=2),
            dict(observed="2026-10-09"),
            dict(expires=None),
            dict(observed=None),
        ):
            candidate = copy.deepcopy(self.old)
            candidate["records"][0].update(change)
            with self.assertRaises(ValueError):
                redline.reconcile(candidate, self.day)

    def test_review_ceiling_is_not_overridden_by_collector(self):
        self.source["reviewThrough"] = "2027-01-06"
        redline.validate(self.old, self.day)
        changed = copy.deepcopy(self.old)
        changed["sources"][0]["reviewThrough"] = "2027-04-01"
        with self.assertRaisesRegex(ValueError, "drift"):
            harvest.guard(self.old, changed, self.day)
        self.source["reviewThrough"] = "2027-01-05"
        with self.assertRaisesRegex(ValueError, "reviewed"):
            redline.validate(self.old, self.day)

    def test_daily_poll_keeps_error_backoff_and_runs_once(self):
        checked = self.day - 1
        check = dict(
            checked=checked,
            success=checked,
            retry=checked + 3,
            baseline=redline.digest(redline.encode(self.old)),
        )
        prior = dict(self.old, checks={"nat-nyc": check})

        def source(group, day, selected=None, refresh=False, prior=None):
            if refresh:
                self.assertEqual((group, selected), ("national", "nat-nyc"))
                self.assertEqual(prior, self.old)
                requests.append(day)
            return self.old if group == "national" else dict(sources=[], records=[])

        requests = []
        with (
            patch.object(harvest, "run", side_effect=source),
            patch.object(harvest, "discover", return_value={}),
            patch.object(harvest.leadcheck, "collect", return_value={}),
            patch.object(harvest.documents, "collect", return_value={}),
            patch.object(harvest.geography, "collect", return_value={}),
            patch.object(harvest, "crosswalks", return_value={}),
        ):
            current = harvest.gather(prior, self.day, True)
            self.assertEqual(current["checks"]["nat-nyc"]["retry"], self.day + 1)
            harvest.gather(current, self.day, True)
            check["error"] = "ConfirmAbsence"
            held = harvest.gather(prior, self.day, True)
            self.assertEqual(held["checks"]["nat-nyc"]["retry"], checked + 3)
            self.assertEqual(requests, [self.day])
