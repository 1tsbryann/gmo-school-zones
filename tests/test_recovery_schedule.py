import sys, unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import build, collect, programs, scout


def denied(headers=None):
    return HTTPError("https://example.org", 403, "", headers or {}, None)


class Recovery(unittest.TestCase):
    def test_denials(self):
        state = {"success": 9}
        for d, delay in enumerate([1, 2, 4, 7, 7]):
            now = 10 + d * 10
            state = build.failed(state, denied() if d % 2 else collect.ServiceError(403), now)
            self.assertEqual(state["success"], 9)
            self.assertFalse(build.due(state, 1, now + delay - 1))
            self.assertTrue(build.due(state, 1, now + delay))

    def test_deadline(self):
        with patch.object(collect.time, "time", return_value=86401):
            for value in ["259200", "Mon, 05 Jan 1970 00:00:01 GMT"]:
                self.assertEqual(5, build.failed({}, denied({"Retry-After": value}), 1)["retry_day"])

    def test_program_recovers(self):
        fetch = Mock(side_effect=[denied(), b"good"])
        with (
            patch.object(programs, "load", return_value={"region": ["county", "url"]}),
            patch.object(programs, "scan", return_value=["new"]),
        ):
            old = {"region": dict(url="url", checked=10, error="HTTP 403", sites=["old"])}
            first = programs.monitor(old, 11, fetch)
            self.assertEqual(first, programs.monitor(first, 11, fetch))
            recovered = programs.monitor(first, 12, fetch)["region"]
            self.assertEqual(["old"], recovered["missing"])
            self.assertNotIn("error", recovered)
            self.assertEqual(fetch.call_count, 2)

    def test_search_stops(self):
        with patch.object(scout, "search", side_effect=denied()) as search:
            state = {}
            for _ in range(2):
                scout.run({}, [("a", "A"), ("b", "B")], state)
            search.assert_called_once()

    def test_sign_quadrants(self):
        with (
            patch.object(
                programs, "load", return_value={"area": {"approaches": [["site", "SW 10 AV"]]}}
            ),
            patch("screen.near", return_value={"site": (300, "", 0)}),
        ):
            rows = {
                d: dict(fields=dict(status=3, label=d + " 10th Avenue @ Block"), paths=[[[1, 2]]])
                for d in ["SW", "NW"]
            }
            rows["removed"] = dict(fields=dict(status=6, label="SW 10 AV"))
            hits = programs.sign_checks({"sign_field": "label", "sign_require": {"status": 3}}, rows)
            self.assertEqual(["SW"], [h["observation"] for h in hits])
