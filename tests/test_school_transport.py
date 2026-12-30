"""School source scheduling under interrupted transfers and server backoff."""

import http.client
import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import build
import collect


class Reply(io.BytesIO):
    status = 200
    headers = {"Content-Length": "4"}


class SchoolTransport(unittest.TestCase):
    def test_incomplete_metadata_restarts_inside_existing_budget(self):
        with (
            patch.object(collect.time, "sleep"),
            patch.object(collect.urllib.request, "build_opener") as opener,
        ):
            get = opener.return_value.open
            get.side_effect = [Reply(b"ab"), Reply(b"abcd")]
            self.assertEqual(collect.get("https://example.org/state.md5", limit=4), b"abcd")
            self.assertEqual(get.call_count, 2)
            get.reset_mock()
            get.side_effect = [Reply(b"abc"), Reply(b"ab"), Reply(b"")]
            with self.assertRaises(ConnectionError):
                collect.get("https://example.org/state.md5", limit=4)
            self.assertEqual(get.call_count, 3)
            get.reset_mock()
            get.side_effect = [Reply(b"abcde")]
            with self.assertRaises(ValueError):
                collect.get("https://example.org/state.md5", limit=4)
            self.assertEqual(get.call_count, 1)

    def test_short_extract_and_busy_provider_get_one_scheduled_turn(self):
        for err in (
            http.client.IncompleteRead(b"a", 1),
            *[HTTPError("url", code, "", {}, None) for code in (408, 500, 502, 503, 504)],
        ):
            with self.subTest(error=err):
                before = dict(success=97, count=321, vintage=96)
                saved = build.failed(before, err, 100)
                self.assertEqual(saved["success"], 97)
                self.assertEqual(saved["count"], 321)
                self.assertEqual(saved["vintage"], 96)
                states = {"FL": dict(checked=100), "AL": saved}
                self.assertNotEqual(build.next_state(states, 101), "AL")
                self.assertEqual(build.next_state(states, 102), "AL")
                saved.update(checked=102, recovery=102)
                self.assertNotEqual(build.next_state(states, 104), "AL")
                states["WA"] = dict(checked=102, error="HTTP 503")
                states["FL"]["checked"] = 106
                self.assertNotEqual(build.next_state(states, 108), "WA")
                self.assertEqual(build.next_state(states, 109), "WA")

    def test_recovery_respects_access_signals_and_format_failures(self):
        for code in (401, 403, 404, 429, 501):
            with self.subTest(code=code):
                saved = build.failed({}, HTTPError("url", code, "", {}, None), 100)
                states = {"FL": dict(checked=100), "AL": saved}
                self.assertNotEqual(build.next_state(states, 102), "AL")
        for err in (ValueError("bad checksum"), collect.Changed("unexpected schema")):
            saved = build.failed({}, err, 100)
            self.assertNotEqual(build.next_state({"FL": dict(checked=100), "AL": saved}, 102), "AL")
        with patch.object(collect.time, "time", return_value=100 * 86400):
            saved = build.failed({}, HTTPError("url", 503, "", {"Retry-After": "345600"}, None), 100)
        states = {"FL": dict(checked=100), "AL": saved}
        self.assertNotEqual(build.next_state(states, 103), "AL")
        self.assertEqual(build.next_state(states, 104), "AL")
