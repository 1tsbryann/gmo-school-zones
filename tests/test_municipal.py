import sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import programs, common, frontage


class Municipal(unittest.TestCase):
    def test_other_side_of_same_campus(self):
        self.assertTrue(programs.shared_ground({"w1": 1}, {("w1", 1)}))
        for other in [set(), {("w1", 2)}, {("w2", 1)}, {("w1", 1), ("w2", 2)}]:
            self.assertFalse(programs.shared_ground({"w1": 1}, other))

    def test_direction_change(self):
        page = b"<tr><td>school</td><td>northbound</td></tr>"
        self.assertNotEqual(
            programs.table_hash(page), programs.table_hash(page.replace(b"north", b"south"))
        )

    def test_city_inventory(self):
        d = dict(revision_day=20805, programs={}, frontage={"FL": frontage.initial("FL", 20805001)})
        rows = programs.reconcile(d, [])
        by_street = {r["street"]: r["matched"] for r in d["approaches"]}
        for name in [
            "N ROYAL POINCIANA BLVD",
            "LENAPE DR",
            "S ROYAL POINCIANA BLVD",
            "ANSIN BLVD",
            "FOSTER RD",
        ]:
            self.assertTrue(by_street[name])
        self.assertFalse(by_street["W PEMBROKE RD"])
        self.assertFalse(by_street["S ESPLANADE DR"])
        self.assertTrue(all(r["activation"] == "unknown" and "mph" not in r for r in rows))
        d["programs"]["Hallandale Beach, FL"] = dict(
            success=20805, sites=["N120018000171"], table="changed"
        )
        programs.reconcile(d, [])
        self.assertFalse(next(r["matched"] for r in d["approaches"] if r["street"] == "FOSTER RD"))
