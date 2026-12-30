"""Synthetic catalogs. No third-party services are required to run these tests."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog_screen as s
import discover

KEY = "a" * 32
BASE = "https://services2.arcgis.com/" + "B" * 16 + "/arcgis/rest/services/Example/FeatureServer"
TODAY = 20817
LINK = s.ARC_LINK + KEY
LAYER = {
    "id": 2,
    "geometryType": "esriGeometryPoint",
    "fields": [{"name": "TravelDirection"}, {"name": "IsActive"}],
}
SOURCE = {"state": "FL", "url": BASE + "/2"}


class TestCatalog(unittest.TestCase):
    def run_case(
        self, *, source=None, prior=None, layer=None, feature=None, shape="12086", web=None, **attrs
    ):
        raw = dict(
            id=KEY,
            title="red light camera locations",
            access="public",
            modified=1798656921000,
            type="Feature Service",
            url=BASE,
            extent=[[-80.3, 25.5], [-80.2, 25.7]],
        )
        raw.update(attrs)
        if web is not None:
            raw["type"] = "Web Map"
            raw["url"] = None
        self.calls = []

        def get(url):
            self.calls.append(url)
            if url.startswith(discover.ARC + "?"):
                return json.dumps({"results": [raw]}).encode()
            if url == BASE + "/layers?f=json":
                if isinstance(feature, Exception):
                    raise feature
                return json.dumps(feature or {"layers": [layer or LAYER]}).encode()
            if web is not None and url == s.ITEM + KEY + "/data?f=json":
                return json.dumps(dict(operationalLayers=web)).encode()
            raise AssertionError(url)

        d = {"arcgis": {"catalog": {KEY: [raw["modified"], "inventory", raw["type"]]}}}
        with patch.object(s, "counties", return_value={KEY: shape} if shape else {}):
            return s.collect(d, [source] if source else [], prior or {}, TODAY, fetch=get)["checks"][
                LINK
            ]

    def test_checks_only_public_metadata(self):
        result = self.run_case(
            owner="private@agency.gov", description="secret", licenseInfo="original contents"
        )
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["state"], "FL")
        self.assertEqual(result["rights"], "terms supplied")
        self.assertTrue(result["statusField"] and result["directionField"])
        self.assertEqual(self.calls[1:], [BASE + "/layers?f=json"])
        for prohibited in ("private", "secret", "original contents", "TravelDirection", "confirmed"):
            self.assertNotIn(prohibited, json.dumps(result))
        self.assertEqual(self.run_case(prior={"checks": {LINK: result}}), result)
        self.assertFalse(self.calls)

    def test_duplicate_layer_does_not_match_another_number(self):
        self.assertEqual(self.run_case(source=SOURCE)["status"], "known")
        self.assertEqual(self.run_case(source=dict(SOURCE, url=BASE + "/1"))["status"], "review")
        self.assertEqual(self.run_case(source=SOURCE, url=BASE + "/2")["status"], "known")
        self.assertEqual(len(self.calls), 1)

    def test_restriction_and_backoff(self):
        self.assertEqual(self.run_case(licenseInfo="Prior written permission")["status"], "restricted")
        self.assertEqual(len(self.calls), 1)
        for problem in ({"error": {"code": 499}}, HTTPError(BASE, 403, "DENIED", {}, None)):
            result = self.run_case(feature=problem)
            self.assertEqual(result["status"], "restricted")
            self.assertNotIn("statusField", result)
            self.assertEqual(self.run_case(source=SOURCE, prior={"checks": {LINK: result}}), result)
            self.assertFalse(self.calls)
        self.assertEqual(self.run_case(feature=TimeoutError())["status"], "unavailable")

    def test_geometry_date_and_geography(self):
        self.assertEqual(
            self.run_case(layer=dict(LAYER, geometryType="esriGeometryPolygon"))["status"], "nonpoint"
        )
        self.assertEqual(
            self.run_case(feature={"layers": [], "tables": [{"id": 0}]})["status"], "nonpoint"
        )
        self.assertEqual(
            self.run_case(layer=dict(LAYER, editingInfo={"dataLastEditDate": 1500000000000}))["status"],
            "stale",
        )
        self.assertEqual(self.run_case(shape=None)["status"], "geography")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.run_case(title="proposed red light cameras")["status"], "secondary")

    def test_mixed_map_without_following_links(self):
        url = "https://city.example.gov/GIS/MapServer/18"
        layers = [
            {"title": "Speed Cameras", "url": "https://else.invalid/secret"},
            {"title": "Red Light Running Cameras", "url": url},
        ]
        self.assertEqual(self.run_case(web=layers)["status"], "mixed")
        self.assertEqual(self.calls[1:], [s.ITEM + KEY + "/data?f=json"])
        self.assertEqual(self.run_case(source=dict(SOURCE, url=url), web=layers)["status"], "known")
        self.assertEqual(
            self.run_case(web=[{"itemId": KEY, "url": "https://other.invalid/"}])["status"], "secondary"
        )
        portal = "https://agency.maps.arcgis.com/home/item.html?id=" + KEY.upper()
        self.assertEqual(self.run_case(source=dict(SOURCE, mapOrigin=portal))["status"], "known")
        self.assertEqual(len(self.calls), 1)

    def test_no_arbitrary_destinations(self):
        for url in (
            "https://127.0.0.1/f",
            "https://www.arcgis.com.evil.invalid/",
            "http://services.arcgis.com",
            BASE + "/0/query?token=secret",
            BASE.replace("arcgis.com", "arcgis.com@other.invalid"),
        ):
            self.assertEqual(self.run_case(url=url)["status"], "secondary")
            self.assertEqual(len(self.calls), 1)
            with self.assertRaises(ValueError):
                s.fetch_public(url + "/layers?f=json")

    def test_socrata_alias(self):
        key = "demo.gov/abcd-9999"
        d = {"socrata": {"catalog": {key: ["x", "inventory", "map"]}}}
        raw = dict(
            metadata={"domain": "demo.gov"},
            resource=dict(
                id="abcd-9999",
                updatedAt="2026-12-30T12:00:00Z",
                type="map",
                name="Red light camera locations",
                parent_fxf=["abcd-0000"],
            ),
        )

        def get(url):
            self.assertTrue(url.startswith(discover.SO + "?"))
            return json.dumps(dict(results=[raw]))

        feed = {"state": "FL", "url": "https://demo.gov/d/abcd-0000"}
        result = s.collect(d, [feed], {}, TODAY, fetch=get)["checks"]["https://demo.gov/d/abcd-9999"]
        self.assertEqual(result["status"], "duplicate")
        self.assertNotIn("directionField", result)

    def test_budget_and_receipts(self):
        d = {
            "arcgis": {
                "catalog": {KEY: [1, "inventory", "Web Map"], "z" * 32: [2, "inventory", "Web Map"]}
            }
        }
        hold = s.collect(d, [], {}, TODAY, fetch=None, budget=0)
        self.assertEqual(set(hold["checks"]), {LINK})
        self.assertEqual(hold["checks"][LINK]["status"], "deferred")
        result = s.collect(d, [], {}, TODAY, fetch=lambda url: b'{"results":[]}')
        self.assertEqual(result["checks"][LINK]["status"], "unavailable")
