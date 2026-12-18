"""The optional campus layer cannot act as a speed zone or silently lose withdrawals."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import build
import common
import frontage

V = frontage.BASELINE
R = V * 1000 + 1


def sample():
    return [
        31,
        1,
        "West Street",
        "12086",
        "both",
        {"w21": 2, "r456": 1},
        [[255000000, -802200000], [255004000, -802200000]],
    ]


def seed():
    row = sample()
    return dict(
        state="FL",
        vintage=V,
        rows=[row],
        watched={k: common.sha(k.encode()) for k in frontage.watch([row])},
    )


class CampusReview(unittest.TestCase):
    def test_no_zone_or_speed_in_proximity_data(self):
        row = sample()
        self.assertEqual(frontage.inspect_rows("FL", [row])["sites"], 2)
        for i, wrong in [
            (0, True),
            (1, -1),
            (2, ""),
            (3, "13001"),
            (4, "unknown"),
            (5, {}),
            (5, {"s99": 1}),
            (6, [[255000000, -802200000]] * 2),
        ]:
            invalid = sample()
            invalid[i] = wrong
            with self.assertRaises(ValueError):
                frontage.inspect_rows("FL", [invalid])
        with self.assertRaises(ValueError):
            frontage.inspect_rows("FL", [row, row])
        with self.assertRaises(ValueError):
            frontage.inspect_rows("FL", [[*row, 15]])

    def test_source_changes_and_sticky_removal(self):
        data = seed()
        with patch.object(frontage, "seed", return_value=("a" * 64, data)):
            before = frontage.initial("FL", R)

            def unchanged(*args):
                return data["watched"]

            self.assertIs(frontage.refresh("FL", None, before, R, V, unchanged), before)
            for i in data["watched"]:
                # Same way version, different observed coordinates or member.
                def changed(*args):
                    return {**data["watched"], i: "f" * 64}

                with self.assertRaises(ValueError):
                    frontage.refresh("FL", None, before, R, V, changed)
                after = frontage.refresh("FL", None, before, R + 1000, V + 1, changed)
                self.assertEqual(after["count"], 0)
                self.assertEqual(after["retired"], [frontage.label(sample())])
                restored = frontage.refresh("FL", None, after, R + 2000, V + 2, unchanged)
                self.assertEqual(restored["count"], 0)
                self.assertEqual(
                    frontage.decode(frontage.package("FL", after))["retired"], after["retired"]
                )
                with self.assertRaises(ValueError):
                    frontage.refresh("FL", None, after, R + 2000, V, unchanged)
            with self.assertRaises(TimeoutError):
                frontage.refresh(
                    "FL", None, before, R + 1000, V + 1, lambda *args: self.fail_transport()
                )
            self.assertEqual(before["count"], 1)

    def fail_transport(self):
        raise TimeoutError()

    def test_excessive_removal_is_a_failure(self):
        data = seed()
        for n in range(10):
            r = sample()
            r[0] += n + 1
            data["rows"].append(r)
        with patch.object(frontage, "seed", return_value=("a" * 64, data)):
            prior = frontage.initial("FL", R)
            with self.assertRaisesRegex(ValueError, "turnover"):
                frontage.refresh("FL", None, prior, R + 1000, V + 1, lambda *a: {})

    def test_explicit_seed_review_and_exact_difference(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(frontage, "SEEDS", Path(folder)),
            patch.object(frontage, "FIPS", {"FL": "12"}),
        ):
            data = seed()
            path = Path(folder) / "FL.json.gz"
            common.save(path, data)
            before = frontage.prepare({}, R)
            self.assertEqual(frontage.prepare({"frontage": before}, R + 1000), before)
            changed = copy.deepcopy(data)
            changed["vintage"] += 1
            changed["rows"][0][6][0][0] += 50
            common.save(path, changed)
            review = dict(
                prior=before["FL"]["basis"], next=common.sha(path.read_bytes()), withdrawn=[], added=[]
            )
            check = Path(folder) / "reviews" / "FL.json.gz"
            for action in ("missing", "withdrawn", "added"):
                if action == "missing":
                    with self.assertRaises(OSError):
                        frontage.prepare({"frontage": before}, R + 1000)
                    continue
                common.save(check, review)
                with self.assertRaisesRegex(ValueError, "unaccounted"):
                    frontage.prepare({"frontage": before}, R + 1000)
                source = data if action == "withdrawn" else changed
                review[action] = [frontage.label(source["rows"][0])]
            common.save(check, review)
            after = frontage.prepare({"frontage": before}, R + 1000)
            self.assertEqual(after["FL"]["count"], 1)
            self.assertEqual(after["FL"]["retired"], review["withdrawn"])
            frontage.successor(before, after, R + 1000)
            altered = copy.deepcopy(after)
            altered["FL"]["retired"] = []
            with self.assertRaises(ValueError):
                frontage.successor(before, altered, R + 1000)

    def test_florida_priority_without_starving_other_states(self):
        seen = {}
        states = {}
        for date in range(V, V + 366):
            code = build.next_state(states, date)
            seen.setdefault(code, []).append(date)
            states[code] = {"checked": date, "error": "provider offline"}
        self.assertEqual(set(seen), common.FIPS.keys())
        for code, dates in seen.items():
            self.assertGreaterEqual(len(dates), 6)
            bound = 7 if code == "FL" else 59
            self.assertLessEqual(max(b - a for a, b in zip(dates, dates[1:])), bound)
