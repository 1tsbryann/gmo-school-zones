import hashlib
import io
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import build
import collect
import common
import community
import normalize
import programs
import statutes


class ReferenceFailover(unittest.TestCase):
    def test_independent_clocks_and_denied_primary(self):
        denied = dict(error="HTTP 403", checked=100, retry_day=107, sites=["old"])
        sources = {
            "A": dict(feed="doc", digest="truth", sites=["a"], maxAge=7,
                      label="Eligibility", url="https://example.org/archive"),
            "B": dict(bulletin="notice", maxAge=5, label="Bulletin", url="https://example.org/news"),
        }
        with patch.object(programs, "load", return_value=sources):
            before = {"A": denied, "B": denied, "notice": dict(success=99, sites=["b"])}
            feeds = {"doc": dict(success=100, digest="truth")}
            programs.attach_backups(before, feeds, 101)
            for name in ("A", "B"):
                self.assertTrue(before[name]["backup"]["usable"])
                self.assertEqual(before[name]["sites"], ["old"])
                self.assertNotIn("success", before[name])
                self.assertFalse(collect.allowed(before[name], 106))
            self.assertNotIn("backup", denied)
            feeds["doc"]["digest"] = "changed"
            programs.attach_backups(before, feeds, 105)
            self.assertEqual(before["A"]["backup"]["sites"], [])
            self.assertFalse(before["B"]["backup"]["usable"])
            before["A"] = dict(success=107, sites=[])
            programs.attach_backups(before, feeds, 107)
            self.assertNotIn("backup", before["A"])

    def test_reviewed_doc_changed_and_malformed(self):
        bad = b"Sorry, service unavailable"
        with self.assertRaises(ValueError):
            statutes.document(bad)
        a = statutes.document(b"%PDF-1.4\nfirst\n%%EOF")
        b = statutes.document(b"%PDF-1.4\nsecond\n%%EOF")
        stamp = collect.fingerprint(a["document"])
        self.assertEqual(normalize.verdicts(b, [("document", stamp)]), {stamp: "changed"})

    def test_regional_recovery_budget(self):
        state = {"FL": dict(error="connection failure", checked=120),
                 "AL": dict(error="connection failure", checked=121)}
        self.assertEqual(build.next_state(state, 123), "FL")
        state["FL"].update(checked=123, recovery=123)
        self.assertNotIn(build.next_state(state, 124), ("AL", "FL"))
        state["FL"] = dict(checked=129)
        state["AL"]["retry_day"] = 132
        self.assertNotEqual(build.next_state(state, 131), "AL")
        self.assertEqual(build.next_state(state, 132), "AL")

    def test_fresh_transfer_and_forbidden(self):
        class Reply(io.BytesIO):
            status = 200
            headers = {"Content-Length": "4"}

        data = b"abcd"
        checksum = hashlib.md5(data, usedforsecurity=False).hexdigest()
        with TemporaryDirectory() as td, patch.object(community.time, "sleep"), patch.object(
            community.urllib.request, "build_opener"
        ) as opener:
            get = opener.return_value.open
            get.side_effect = [Reply(b"abc"), Reply(data)]
            path = Path(td) / "extract"
            self.assertEqual(community.receive("url", path, checksum), (4, common.sha(data)))
            self.assertEqual(path.read_bytes(), data)
            for code in (401, 403, 429):
                get.reset_mock()
                get.side_effect = HTTPError("url", code, "", {}, None)
                with self.assertRaises(HTTPError):
                    community.receive("url", path, checksum)
                self.assertEqual(get.call_count, 1)
            get.reset_mock()
            get.side_effect = [Reply(b"abcd")]
            with self.assertRaises(ValueError):
                community.receive("url", path, "0" * 32)
            self.assertEqual(get.call_count, 1)

    def test_signed_speed_evidence_downgrade(self):
        items = common.load(common.ROOT / "config/reviews/mdc-school-signs.json.gz")
        subset = [r for r in items if r.get("designation_on_speed")]
        self.assertTrue(subset)
        for r in subset:
            self.assertEqual((r["direction"], r["activation"], r["mph"]), ("both", "conditional", 15))
            self.assertNotIn("rule", r)
            self.assertGreaterEqual(sum(item[0] == "miami" for item in r["evidence"]), 2)
            deps = {f: stamp for f, _, stamp in r["speed_evidence"]}
            self.assertTrue({"md-roster", "md-ordinance"} <= deps.keys())
            self.assertTrue(any(f.startswith("md-surface-") for f in deps))
            for a, b in r["verified"]:
                self.assertGreaterEqual(min(a, 1000000-b) * common.metres(r["line"]) / 1e6, 32)
            now = r["reviewed"]
            healthy = {f: dict(success=now) for f, _, _ in r["evidence"] + r["speed_evidence"]}
            for feed in deps:
                states = dict(healthy, **{feed: dict(success=now, bad={deps[feed]: "removed"})})
                after, status = normalize.recheck(r, states, {}, now, now)
                self.assertEqual(status, "speed conflict")
                self.assertNotIn("mph", after)
                self.assertEqual(after["class"], "inferred")
                self.assertEqual(after["direction"], "unknown")
                self.assertEqual(after["line"], r["line"])

    def test_study_replacement_is_not_a_network_outage(self):
        original = b"%PDF-1.4\nreviewed\n%%EOF"
        spec = dict(adapter="reviewed-document", endpoint="https://example.org/report",
                    approved_digest=common.sha(original))
        before, layout = statutes.query(spec, lambda *a, **kw: original)
        changed, other = statutes.query(spec, lambda *a, **kw: original.replace(b"reviewed", b"new"))
        self.assertEqual(layout, statutes.PDF_LAYOUT)
        self.assertNotEqual(other, layout)
        self.assertNotEqual(before, changed)

    def test_palm_beach_support_is_separate_from_signal(self):
        rows = common.load(common.ROOT / "config/reviews/fl-pbc.json.gz")
        studies = [r for r in rows if r.get("designation_on_speed")]
        self.assertTrue(studies)
        for r in studies:
            self.assertEqual({p[0] for p in r["speed_evidence"]}, {"fl-pbc", "pbc-studies"})
            self.assertEqual(r["activation"], "conditional")
            self.assertNotIn("rule", r)
            self.assertNotIn("ordinary", r)
            self.assertEqual(normalize.generic(r)["class"], "inferred")
            self.assertNotIn("mph", normalize.generic(r))

    def test_new_rules_protect_interiors_and_time(self):
        for region in ["ct-osta", "fl-pbc", "bc-zones", "mdc-school-signs"]:
            rows = common.load(common.ROOT / ("config/reviews/" + region + ".json.gz"))
            additions = [r for r in rows if r["reviewed"] == 20817 and "mph" in r]
            self.assertTrue(additions)
            for row in additions:
                self.assertIn(row["activation"], ("conditional", "flashing"))
                self.assertNotIn("rule", row)
                length = common.metres(row["line"])
                for a, b in row["verified"]:
                    self.assertGreaterEqual((b-a)*length/1e6, 39)
                    self.assertGreater(min(a, 1000000-b)*length/1e6, 25)
