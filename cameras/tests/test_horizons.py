"""A refresh horizon counts evidence, independent sites and independent headings separately."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import channel
import redline as rl


class Horizons(unittest.TestCase):
    def setUp(self):
        first = dict(id="a", url="https://example.org/data", jurisdiction="Test", state="FL",
                     license="open", date=rl.date(20816), unit="approach", reported=5)
        observation = dict(id="a1", source="a", lat=25.76, lon=-80.238, heading=90,
                           label="Junction", status="confirmed")
        self.value = dict(
            revision=1, issued=rl.date(20817), checks={}, discovery={},
            sources=[first, dict(first, id="b", reported=1)],
            records=[
                dict(observation, id="right", source="b", expires=rl.date(20855)),
                dict(observation, id="a2", heading=270, expires=rl.date(20820)),
                dict(observation, id="a3", expires=rl.date(20816)),
                dict(observation, id="a4", status="planned"),
                dict(observation, id="a5", lat=25.763, heading=None),
                dict(observation, expires=rl.date(20817)),
            ])
        _, self.sites, self.value["links"] = rl.reconcile(self.value, 20817)

    def test_independent_last_valid_day(self):
        doc = channel.summary(self.value, self.sites)
        self.assertEqual(4, doc["status"]["confirmed"])
        self.assertEqual(1, doc["status"]["expired"])
        self.assertEqual(2, doc["sites"])
        self.assertEqual(2, doc["directions"])
        self.assertEqual([dict(through=rl.date(d), observations=1, sites=s, directions=h)
                          for d, s, h in [(20817, 0, 0), (20820, 0, 1), (20855, 1, 1), (20906, 1, 0)]],
                         doc["expirations"])
        self.assertEqual(rl.date(20817), doc["sources"][0]["nextExpiry"])
        self.assertEqual(3, sum(doc["sources"][0]["expiryCounts"].values()))

    def test_misaligned_or_missing_evidence_blocks_summary(self):
        self.value["links"].reverse()
        with self.assertRaises(ValueError):
            channel.summary(self.value, self.sites)
        self.value["links"] = []
        with self.assertRaises(ValueError):
            channel.summary(self.value, self.sites)
