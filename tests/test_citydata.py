"""No public work order, intersection or sign file is required by these tests."""

import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import citydata
import collect
import common
import normalize


def sign(identifier, street="TEST STREET"):
    return dict(
        order_number=identifier,
        on_street=street,
        borough="Queens",
        record_type="Current",
        sign_code="SR-2288",
        sign_description="SCHOOL SPEED LIMIT EXAMPLE",
        order_completed_on_date="2026-06-07",
    )


class Fixture:
    def __init__(self, dataset):
        self.spec = dict(
            dataset=dataset,
            endpoint=citydata.HOST + "resource/" + dataset + ".json",
            adapter="nyc-open-data",
            minimum=1,
            maximum=4,
        )
        self.meta = dict(
            rowsUpdatedAt=1796000200,
            id=dataset,
            columns=[{"fieldName": k, "dataTypeName": "test"} for k in citydata.FIELDS[dataset]],
        )
        self.spec["signature"], self.spec["layout"] = citydata.layout(
            self.meta, citydata.FIELDS[dataset]
        )
        if dataset == citydata.ORDERS:
            self.rows = [sign("a"), sign("b", "FIRST AVE")]
        else:
            self.spec["segments"] = [7, 9]
            self.rows = [
                dict(
                    physicalid=str(k),
                    the_geom=dict(
                        type="MultiLineString", coordinates=[[[-73.95, 40.75], [-73.95, 40.751]]]
                    ),
                )
                for k in [7, 9]
            ]
        self.count = len(self.rows)
        self.moving = False

    def fetch(self, url, document_limit):
        if "/api/views/" in url:
            if self.moving:
                self.meta["rowsUpdatedAt"] += 1
            return common.canonical(self.meta)
        params = parse_qs(urlsplit(url).query)
        assert params["$where"] and params["$select"] and 0 < document_limit <= 16 * common.MIB
        if params["$select"] == ["count(*) as n"]:
            return common.canonical([dict(n=str(self.count))])
        return common.canonical(self.rows)

    def check(self):
        return collect.query(self.spec, self.fetch)[0]


class PublicOrders(unittest.TestCase):
    def test_new_sign_invalidates_only_its_own_corridor(self):
        f = Fixture(citydata.ORDERS)
        original = f.check()
        pins = [(k, collect.fingerprint(r)) for k, r in original.items()]
        f.rows.append(sign("c"))
        f.count += 1
        current = f.check()
        changed = normalize.verdicts(current, pins)
        self.assertEqual(list(changed.values()), ["changed"])
        f.rows.pop(0)
        f.count -= 1
        self.assertEqual(list(normalize.verdicts(f.check(), pins).values()), ["removed"])

    def test_corrupt_or_partial_report_does_not_replace_last_verification(self):
        f = Fixture(citydata.ORDERS)
        f.count -= 1
        with self.assertRaises(ValueError):
            f.check()
        f.count += 1
        f.moving = True
        with self.assertRaises(ValueError):
            f.check()
        f.moving = False
        f.meta["columns"][0]["dataTypeName"] = "integer"
        with self.assertRaises(ValueError):
            f.check()
        f = Fixture(citydata.ORDERS)
        f.rows[0] = f.rows[1]
        with self.assertRaises(ValueError):
            f.check()
        f = Fixture(citydata.ORDERS)
        f.spec["endpoint"] = "https://example.invalid/"
        with self.assertRaises(ValueError):
            f.check()

    def test_direction_change_and_truncated_street_page(self):
        f = Fixture(citydata.STREETS)
        old = f.check()
        self.assertEqual(old["7"]["paths"][0][0], [407500000, -739500000])
        pin = collect.fingerprint(old["9"])
        f.rows[1]["trafdir"] = "FT"
        self.assertEqual(normalize.verdicts(f.check(), [("9", pin)]), {pin: "changed"})
        f.rows.pop()
        with self.assertRaises(ValueError):
            f.check()
        f.count = 1
        self.assertEqual(normalize.verdicts(f.check(), [("9", pin)]), {pin: "removed"})

    def test_duplicate_or_unexpected_streets(self):
        f = Fixture(citydata.STREETS)
        for value in ("7", "10", "009"):
            f.rows[1]["physicalid"] = value
            with self.assertRaises(ValueError):
                f.check()
        f = Fixture(citydata.STREETS)
        f.rows[0]["the_geom"]["coordinates"][0][0][0] = -74.6
        with self.assertRaises(ValueError):
            f.check()
