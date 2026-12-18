"""Synthetic numbered rule changes, document checks and matched highway sections."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_collector import DAY, block

import collect
import common
import normalize
import statutes


def document(limit=20, road=1, condition="during recess"):
    return f"""<html><head><title>Title</title></head><body>
        <p>{statutes.SD_TITLE} Example limits {condition}:</p>
        <p>(1)&nbsp;State Trunk Highway {road} beginning at Maple Street, then north 0.2 mile, {limit} miles per hour;</p>
        <p>(2) U.S. Highway 2 beginning at First, then west 0.1 mile, 15 miles per hour.</p>
        <p>Source: test. General Authority: test. Law Implemented: test.</p>
        </body></html>""".encode("utf-16le")


class Rules(unittest.TestCase):
    def test_publication_requires_direction_and_street_evidence(self):
        sd = common.load(common.ROOT / "config/reviews/sd-arsd.json.gz")
        self.assertGreaterEqual(len(sd), 18)
        for row in sd:
            self.assertTrue(row["edges"])
            self.assertTrue(row["direction_on_speed"])
            self.assertEqual({k for k, *_ in row["speed_evidence"]}, {"sd-rule", "hpms-sd"})
            self.assertEqual(row["activation"], "conditional")
            self.assertNotIn("rule", row)
            self.assertGreater(row["measure"]["inset_m"], 15)
        ne = common.load(common.ROOT / "config/reviews/ne-norfolk.json.gz")
        self.assertGreaterEqual(len(ne), 5)
        for row in ne:
            self.assertEqual(len(row["evidence"]), 2)
            self.assertEqual(row["direction"], "unknown")
            self.assertNotIn("mph", row)

    def test_extent_and_rule_independent(self):
        original = statutes.sd_sections(document())["1"]
        extent = statutes.geography(original)
        speed = collect.fingerprint(original)
        pins = {("1", extent), ("1", speed)}
        for raw in [document(25), document(condition="at arrival")]:
            self.assertEqual(normalize.verdicts(statutes.sd_sections(raw), pins), {speed: "changed"})
        self.assertEqual(
            normalize.verdicts(statutes.sd_sections(document(road=3)), pins),
            {speed: "changed", extent: "changed"},
        )
        self.assertEqual(normalize.verdicts({}, pins), {speed: "removed", extent: "removed"})
        self.assertFalse(normalize.verdicts(statutes.sd_sections(document()), pins))

    def test_malformed_document_and_endpoint(self):
        raw = document().decode("utf-16le")
        spec = dict(adapter="sd-school-rule", endpoint=statutes.SD_URL, minimum=2, maximum=12)
        for wrong in (
            raw[:-18],
            raw.replace("(2)", "(1)"),
            raw.replace("then", "until"),
            raw.replace("Source:", "Missing"),
            raw.replace("70:01", "99:99"),
            "",
        ):
            with self.assertRaises(ValueError):
                statutes.query(spec, lambda *a, **kw: wrong.encode("utf-16le"))
        with self.assertRaises(ValueError):
            statutes.query({**spec, "endpoint": "https://example.invalid"}, lambda *a, **kw: document())
        rows, layout = statutes.query(spec, lambda *a, **kw: document())
        self.assertEqual(layout, statutes.SD_LAYOUT)
        self.assertEqual(len(rows), 2)

    def test_provisions_use_injected_transport(self):
        seen = []

        def local(url, document_limit):
            seen.append((url, document_limit))
            return document()

        spec = dict(adapter="sd-school-rule", endpoint=statutes.SD_URL, minimum=2, maximum=12)
        self.assertEqual(len(collect.query(spec, local)[0]), 2)
        self.assertEqual(seen, [(statutes.SD_URL, common.MIB)])

    def test_unavailable_speed_after_expiry_keeps_recent_extent(self):
        row = dict(block(), direction_on_speed=True)
        feeds = {
            "city": {"success": DAY + 70},
            "signs": {"success": DAY, "error": "connection failure"},
        }
        caution, status = normalize.recheck(row, feeds, {}, DAY + 81, DAY)
        self.assertEqual(status, "speed expired")
        self.assertEqual(caution["direction"], "unknown")
        self.assertNotIn("mph", caution)
        self.assertEqual(caution["until"], DAY + 150)
        feeds["signs"] = {"success": DAY + 82}
        restored, status = normalize.recheck(row, feeds, {}, DAY + 82, DAY)
        self.assertEqual(restored["direction"], "both")
        self.assertEqual(restored["mph"], 15)


def table(block=6000, speed=15, am="07:15", camera=35):
    return f"""<h2>{statutes.PINE_HEADING}</h2>
    <table><tr><td><p>Primary</p><p>Location &amp; Times</p>
    <p>5800th BLK to {block}th BLK SW 88th St. East and Westbound traffic.</p>
    <p>School days except holidays</p><p>AM {speed}mph {am}-08:15</p>
    <p>Photo Enforcement time is 07:00 to 17:00. Enforcement above {camera}mph</p>
    </td><td><p>&nbsp;</p></td><td><p>Secondary</p><p>Locations &amp; Times</p>
    <p>1000th BLK to 1200th SW 23rd Ave. North and Southbound traffic</p>
    <p>School days</p><p>Breakfast 06:30</p><p>PM 20 mph 14:15-15:00</p>
    </td></tr></table>""".encode()


class MunicipalSchoolBlocks(unittest.TestCase):
    def test_enforcement_is_not_the_limit(self):
        entries = list(statutes.pinecrest(table()).values())
        self.assertEqual(len(entries), 2)
        first, second = (x["fields"] for x in entries)
        self.assertEqual((first["mph"], first["axis"], first["blocks"]), ([15], "EW", [5800, 6000]))
        self.assertEqual((second["mph"], second["axis"], second["road"]), ([20], "NS", "SW 23 AVE"))
        self.assertNotIn("rule", first)
        self.assertNotIn("07:00", str(entries))

    def test_changed_hours_or_speed_do_not_move_boundaries(self):
        key, info = next(iter(statutes.pinecrest(table()).items()))
        extent = statutes.geography(info)
        full = collect.fingerprint(info)
        pins = {(key, extent), (key, full)}
        for raw in (table(am="07:00"), table(speed=25), table(camera=40)):
            self.assertEqual(normalize.verdicts(statutes.pinecrest(raw), pins), {full: "changed"})
        moved = normalize.verdicts(statutes.pinecrest(table(block=5900)), pins)
        self.assertEqual(moved, {extent: "removed", full: "removed"})

    def test_incomplete_or_ambiguous_source_fails_closed(self):
        src = table()
        for broken in (
            src[:-8],
            src + src,
            src.replace(b"East and West", b"West"),
            src.replace(b"1000th", b"NE"),
            src.replace(b"</p>", b""),
            src.replace(b"<p>School days", b"other<p>School days"),
        ):
            with self.assertRaises(ValueError):
                statutes.pinecrest(broken)
        spec = dict(adapter="pinecrest-terms", endpoint=statutes.PINE_URL, minimum=2, maximum=9)
        rows, layout = collect.query(spec, lambda url, document_limit: src)
        self.assertEqual(layout, statutes.PINE_LAYOUT)
        self.assertEqual(len(rows), 2)
        with self.assertRaises(ValueError):
            collect.query(dict(spec, endpoint=statutes.SD_URL), lambda url, document_limit: src)


class StaticPolicy(unittest.TestCase):
    def policy(self, text="continues"):
        return (
            "<html><body><h1>Slow Zones</h1><p>Purpose Cover examples only.</p>"
            "<p>Description The synthetic example describes a local school street where "
            f"the posted limit of 20 mph {text}.</p><h2>Safety Benefits</h2><p>Example.</p>"
            "<p>Street Types and Context</p></body></html>"
        ).encode()

    def test_terms_changed_without_new_number(self):
        spec = dict(adapter="arlington-policy", endpoint=statutes.ARLINGTON_URL, minimum=1, maximum=1)
        records, signature = collect.query(spec, lambda url, document_limit: self.policy())
        self.assertEqual(signature, statutes.ARLINGTON_LAYOUT)
        stamp = collect.fingerprint(records["static"])
        edit = statutes.arlington(self.policy("ends in July"))
        self.assertEqual(normalize.verdicts(edit, [("static", stamp)]), {stamp: "changed"})
        with self.assertRaises(ValueError):
            collect.query(
                dict(spec, endpoint=statutes.PINE_URL), lambda url, document_limit: self.policy()
            )
        for broken in (
            self.policy()[:-19],
            self.policy("Description again"),
            self.policy().replace(b"Safety Benefits", b"Missing"),
        ):
            with self.assertRaises(ValueError):
                statutes.arlington(broken)

    def test_permanent_requires_all_sources(self):
        import metrics

        ids = ("arlington", "arlington-policy", "arlington-local")
        pins = [[name, "row", str(i) * 64] for i, name in enumerate(ids)]
        rule = {
            "src": ids[0],
            "activation": "permanent",
            "evidence": statutes.ARLINGTON_URL,
            "from": DAY,
            "to": DAY + 80,
        }
        sample = dict(
            block(mph=20),
            src=ids[0],
            activation="permanent",
            rule=rule,
            refresh_static=True,
            evidence=pins[:1],
            speed_evidence=pins,
            direction_on_speed=True,
        )
        feeds = {name: dict(success=DAY + 100) for name in ids}
        feeds[ids[1]] = {"success": DAY + 71, "error": "offline"}
        valid, status = normalize.recheck(sample, feeds, {}, DAY + 100, DAY)
        self.assertEqual(status, "accepted")
        self.assertEqual(
            (valid["rule"]["from"], valid["rule"]["to"], valid["until"]),
            (DAY + 71, DAY + 151, DAY + 151),
        )
        self.assertEqual(sample["rule"]["to"], DAY + 80)
        totals = metrics.Counts()
        totals.add(valid, 100)
        self.assertEqual(totals.finalize()["permanent"], 1)
        self.assertEqual(totals.finalize().get("scheduled", 0), 0)
        caution, status = normalize.recheck(sample, feeds, {}, DAY + 152, DAY)
        self.assertEqual(status, "speed expired")
        self.assertNotIn("mph", caution)
        self.assertNotIn("refresh_static", caution)
        with self.assertRaises(ValueError):
            normalize.recheck(dict(sample, speed_evidence=pins[:2]), feeds, {}, DAY + 101, DAY)
        feeds[ids[1]] = {"success": DAY + 100, "bad": {pins[1][2]: "changed"}}
        held = {}
        caution, status = normalize.recheck(sample, feeds, held, DAY + 100, DAY)
        self.assertEqual(status, "speed conflict")
        self.assertNotIn("rule", caution)
        self.assertEqual(caution["direction"], "unknown")
        feeds[ids[1]] = {"success": DAY + 101}
        self.assertNotIn("mph", normalize.recheck(sample, feeds, held, DAY + 101, DAY)[0])
