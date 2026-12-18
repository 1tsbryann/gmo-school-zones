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

    def test_alternate_name_is_local_to_one_way_version(self):
        aliases = [dict(way=1, version=3, road="NW 9th Avenue", alias="Shore Drive")]
        names = {programs.street("SHORE DR")}
        self.assertTrue(programs.matches([1, 3, "NW 9th Avenue"], names, aliases))
        for clip in [[2, 3, "NW 9th Avenue"], [1, 4, "NW 9th Avenue"], [1, 3, "SE 9th Avenue"]]:
            self.assertFalse(programs.matches(clip, names, aliases))

    def test_reviewed_blocks_and_retractions(self):
        records = common.load(common.ROOT / "config/approaches.json")
        watch = {}
        d = dict(
            revision_day=20805,
            programs={},
            frontage={"FL": frontage.initial("FL", 20805001)},
            states={"FL": {"block_watch": watch}},
        )
        for name, r in records.items():
            ids = sorted({k for k, _ in r["approaches"]})
            for b in r.get("blocks", {}).get("rows", []):
                watch.update(b["watch"])
            d["programs"][name] = dict(sites=ids, success=20805, table=r.get("table"))
            if r.get("bulletin"):
                d["programs"][r["bulletin"]] = dict(success=20805, sites=ids)
        rows = programs.reconcile(d, [])
        blocks = [r for r in rows if r["id"].startswith("block-")]
        self.assertEqual(len(blocks), 5)
        self.assertFalse(any({"mph", "rule", "speed_evidence"} & r.keys() for r in blocks))
        self.assertEqual(
            ["forward"], [r["direction"] for r in blocks if r["road"] == "West Pembroke Road"]
        )
        self.assertEqual(
            2, sum(bool(e["matched"]) for e in d["approaches"] if e["street"] == "LUDLAM DR")
        )
        self.assertTrue(next(e["matched"] for e in d["approaches"] if e["street"] == "S ESPLANADE DR"))
        watch.clear()
        self.assertFalse(any(r["id"].startswith("block-") for r in programs.reconcile(d, [])))

    def test_pair_rejects_parallel_ties_and_opposite_sides(self):
        from corridor import paired_alias, join_block

        points = [[250000000, -800000000], [250010000, -800000000]]
        near = [(1, 1, "Park Drive", points), (2, 1, "Park Drive", [[y, x + 2400] for y, x in points])]
        self.assertEqual(1, paired_alias(points, near, "S Park Drive", "test")["way"])
        for dx in [(1100, 1100), (0, 2400)]:
            with self.assertRaises(ValueError):
                paired_alias(
                    [[y, x + d] for (y, x), d in zip(points, dx)], near, "S Park Drive", "test"
                )
        for tags in [dict(highway="primary", oneway="yes"), dict(highway="primary", bridge="yes")]:
            with self.assertRaises(ValueError):
                join_block([(tags, points)], *points, "both")
