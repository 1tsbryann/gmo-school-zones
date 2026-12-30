import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog_screen as scan


class Overlap(unittest.TestCase):
    def test_public_filter_is_fixed(self):
        root = "https://services7.arcgis.com/abcdef1234567890/arcgis/rest/services/Test/FeatureServer/0"
        url = root + scan.POINT_QUERY
        self.assertTrue(scan.point_request(url))
        for bad in [
            url + "&outFields=*",
            url.replace("services7.", "services7.evil."),
            url.replace("Test/", "../"),
            url.replace("1%3D1", "custom"),
            url.replace("https", "http"),
            url.replace("/0/", "/"),
        ]:
            self.assertFalse(scan.point_request(bad))
            with self.assertRaises(ValueError):
                scan.fetch_public(bad)

    def test_nearby_rows_are_aggregates_only(self):
        body = {
            "geometryType": "esriGeometryPoint",
            "spatialReference": {"wkid": 4326},
            "features": [
                {"geometry": {"x": -80.02, "y": 26.0}, "attributes": {"irrelevant": "ignored"}},
                {"geometry": {"x": -80.01998, "y": 26.00001}},
                {"geometry": {"x": -80.02, "y": 26.001}},
            ],
        }
        ref = [dict(lon=-80.02003, lat=26.0)]
        self.assertEqual(scan.compare_points(body, ref), {"comparedRows": 3, "nearKnown": 2})
        for args in [
            dict(exceededTransferLimit=True),
            dict(spatialReference={"wkid": 3857}),
            dict(features=[]),
            dict(geometryType="esriGeometryPolygon"),
            dict(features=[{"geometry": {"x": float("inf"), "y": 1}}]),
        ]:
            with self.assertRaises(ValueError):
                scan.compare_points(dict(body, **args), ref)

    def test_no_request_when_restricted_mixed_or_unreviewable(self):
        def denied(_):
            self.fail("unexpected lookup")

        for status in (
            "mixed",
            "known",
            "duplicate",
            "restricted",
            "geography",
            "secondary",
            "nonpoint",
            "stale",
            "review",
        ):
            sample = dict(status=status)
            self.assertIs(
                scan.compare_service(sample, dict(licenseInfo="review original"), denied, {"IL": []}),
                sample,
            )
