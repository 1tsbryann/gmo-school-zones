"""Street verification is a diagnostic and never an independent warning source."""

import collections
import copy
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import documents as d
import paircheck as p
from redline import date

DAY = 20817
URL = "https://agency.gov/roster"
INFO = dict(state="FL", agency="Town of Example", origin="registered")
LEAD = dict(road="S Cedar Street", cross="Oak Avenue", direction="NB", status="candidate", page=1)
ROW = d.stamp(LEAD, INFO)
K = ROW[0]
SOURCE = dict(id="roster", state="FL", jurisdiction="Example", url=URL, date=date(DAY))
RECORD = dict(
    source="roster",
    id="a",
    status="confirmed",
    label="SR 10 & Oak Ave",
    receipt="abc",
    lat=28.0,
    lon=-82.0,
)


def entry(**kw):
    base = dict(INFO, rows=[ROW], checked=DAY, success=DAY, next=DAY + 7, kind="html", sha="abc")
    base.update(kw)
    return base


def geometry():
    return dict(result="shared node", checked=DAY, county="12001", node=44, near=[p.marker(RECORD)])


class TestPairs(unittest.TestCase):
    def setUp(self):
        self.data = dict(sources=[dict(SOURCE)], records=[dict(RECORD)])
        self.doc = entry()
        self.section = dict(
            checks={URL: self.doc}, verification=dict(edition=p.EDITION, proofs={K: geometry()})
        )

    def results(self, today=DAY):
        return list(p.outcomes(self.data, self.section, today, {}, d.signature))

    def test_variant_is_a_hint_even_when_confirmed_elsewhere(self):
        for source, text in (
            ("Harbor Rd", "Harbour Road"),
            ("Fort Knox St", "Ft Knox Street"),
            ("Canal Lane / Wharf Road", "Wharf Rd"),
        ):
            self.data["records"][0]["label"] = source + " & Oak Ave"
            self.doc["rows"] = [d.stamp(dict(LEAD, road=text), INFO)]
            result = self.results()[0]
            self.assertFalse(result["roster"])
            self.assertEqual(result["possible_variant"], "confirmed")
            self.assertEqual(result["assessment"], "possible roster variant")
            self.assertEqual(self.results(DAY + 91)[0]["possible_variant"], "expired")
        self.data["sources"][0]["jurisdiction"] = "Adjacent Town"
        self.assertEqual(self.results()[0]["possible_variant"], "")
        self.data["sources"][0]["jurisdiction"] = "Example"
        self.doc["rows"] = [d.stamp(dict(LEAD, road="N Wharf Road"), INFO)]
        self.assertEqual(self.results()[0]["possible_variant"], "")

    def test_current_receipt_direction_end_and_withdrawal(self):
        def read(direction="NB", end=""):
            doc = dict(reviewed=[("roster", "Oak Ave", "S Cedar St", direction, "abc", end)])
            self.doc["receipts"] = d.receipts(URL, INFO, doc, [ROW])
            return self.results()[0]

        self.assertEqual(read()["assessment"], "current roster overlap")
        self.assertFalse(read("SB")["receipt"])
        self.assertFalse(read(end="2024")["receipt"])
        record = self.data["records"][0]
        record.update(status="retired", ended="2024")
        self.assertEqual(read(end="2024")["roster"], "retired")
        self.assertFalse(read()["receipt"])
        record.update(status="confirmed", ended="", expires=date(DAY - 1))
        self.assertEqual(read()["roster"], "expired")
        self.data["sources"][0]["url"] += "/moved"
        self.assertFalse(read()["receipt"])
        self.data["records"].clear()
        self.assertEqual(read()["assessment"], "junction only")
        self.assertEqual(self.data["records"], [])

    def test_status_mixes_cannot_suggest_operation(self):
        self.data["records"][0].update(label="NB S Cedar St @ Oak Avenue")
        self.assertEqual(self.results()[0]["roster"], "confirmed")
        self.doc["inventory"] = {K: "other-camera"}
        self.assertEqual(self.results()[0]["assessment"], "conflicting listings")
        self.doc["inventory"] = {}
        self.data["records"].append(
            dict(RECORD, label="Oak Ave @ S Cedar St", status="retired", id="b")
        )
        self.assertEqual(self.results()[0]["assessment"], "mixed roster evidence")
        self.data["records"].clear()
        for flag, assessment in (
            ("other-camera", "other camera type"),
            ("inactive-listed", "inactive listing"),
            ("active-listed", "reported active, needs corroboration"),
        ):
            self.doc["inventory"] = {K: flag}
            self.assertEqual(self.results()[0]["assessment"], assessment)

    def test_context_geo_expiry_stale_and_moved(self):
        before = copy.deepcopy(self.data)
        for ctx in ("ocr", "mixed", "historical", "unclear", "proposed"):
            self.doc["rows"] = [d.stamp(dict(LEAD, status=ctx), INFO)]
            self.assertEqual(self.results()[0]["assessment"], "context needs review")
        self.assertEqual(self.data, before)
        self.doc["rows"] = [ROW, ROW]
        self.assertEqual(len(self.results()), 1)
        self.assertEqual(self.results()[0]["assessment"], "near current record")
        self.assertEqual(self.results(DAY + 91)[0]["geometry"], "awaiting check")
        self.data["records"][0]["lat"] += 0.1
        self.assertEqual(self.results()[0]["assessment"], "junction only")
        self.doc["error"] = "403"
        self.assertFalse(self.results())

    def test_cache_invalidation_and_private_names(self):
        names = {K: [dict(LEAD, **INFO)]}
        proof = geometry()
        with patch.object(p, "locate", return_value=({K: proof}, {})) as request:
            p.collect(self.section, {}, self.data, DAY, names, {})
            old = copy.deepcopy(self.section)
            self.assertNotIn(LEAD["road"], json.dumps(old))
            p.collect(self.section, old, self.data, DAY + 7, names, {})
            self.assertEqual(request.call_count, 1)
            p.collect(self.section, old, self.data, DAY + 46, names, {})
            self.assertEqual(request.call_count, 2)
            self.data["records"][0]["lon"] += 1
            p.collect(self.section, old, self.data, DAY + 7, names, {})
            self.assertEqual(request.call_count, 3)
            p.collect(self.section, old, self.data, DAY + 7, names, {K: True})
            self.assertFalse(self.section["verification"]["proofs"])

    def test_no_merge_across_jurisdiction_or_separated_nodes(self):
        def node(x):
            return ((x, 27.0), {("S CEDAR ST", "OAK AVE"): ([(1, 0.0)], [(2, 90.0)])})

        index = {("S CEDAR ST", "OAK AVE"): {1: node(-81), 2: node(-80.99)}}

        def read(allow):
            return p.crossing(index, LEAD["road"], LEAD["cross"], allow)

        self.assertIsNone(read(lambda pt: True)[0])
        self.assertEqual(read(lambda pt: pt[0] == -81)[0]["node"], 1)
        self.assertIsNone(read(lambda pt: False)[0])
        self.assertIsNone(p.crossing(index, "N Cedar St", "Oak Ave", lambda pt: True)[0])
        self.assertFalse(p.labels("US 19") & p.labels("State Road 19"))
        self.assertFalse(p.labels("Route 19") & p.labels("State Road 19"))
        self.assertTrue(p.labels("SR19") & p.labels("State Rte 19"))

    def test_scope_and_ambiguous_county(self):
        names = collections.defaultdict(set)
        known = collections.defaultdict(set)
        key = ("WA", "example")

        def resolve():
            return p.area_for("WA", "Example", (names, known), lambda place: "53001")

        self.assertIsNone(resolve())
        names[key].add("5301111")
        self.assertEqual(resolve(), ("53001", "5301111"))
        known[key].update({("53001", "5301111"), ("53003", "5301111")})
        self.assertIsNone(resolve())
        names[key] = {"53005"}
        self.assertEqual(resolve(), ("53005", ""))

    def test_early_repair_and_cooldown(self):
        old = dict(checks={URL: entry(error="ResponseTooLarge")})

        def visitor(host, targets, today, deadline, skip):
            return {URL: dict(sha="abc", kind="html", pages=1, rows=[LEAD], truncated=False)}

        def run(previous, **kw):
            return d.scan({}, previous, [], DAY, items={URL: INFO}, visitor=visitor, **kw)

        recovered = run(old)
        self.assertNotIn("error", recovered["checks"][URL])
        self.assertEqual(run(recovered, unmatched={K})["attempted"], 0)
        self.assertEqual(run(self.section, unmatched={K})["attempted"], 1)
        for issue in d.WAIT:
            old["checks"][URL]["error"] = issue
            held = run(old, unmatched={K})
            self.assertEqual(held["attempted"], 0)
            self.assertEqual(held["checks"][URL]["error"], issue)

    def test_late_pages_and_excluded_personal_link(self):
        self.assertEqual(d.stamp(dict(LEAD, page=202), INFO)[3], 202)
        with self.assertRaises(ValueError):
            d.stamp(dict(LEAD, page=257), INFO)
        portal = URL + "/view-photos"
        skipped = d.scan({}, {}, [], DAY, items={portal: dict(INFO, origin="discovered")})
        self.assertEqual(skipped["excluded"], [portal])
        self.assertEqual(skipped["attempted"], 0)

    def test_failing_map_server_isolated_from_sources(self):
        data = copy.deepcopy(self.data)
        with (
            patch.object(p, "locate", side_effect=ValueError("private text")),
            patch("builtins.print") as log,
        ):
            p.collect(self.section, {}, self.data, DAY, {K: [dict(LEAD, **INFO)]}, {})
        self.assertEqual(data, self.data)
        self.assertNotIn("private text", str(log.call_args))
        self.assertEqual(self.results()[0]["geometry"], "awaiting check")

    def test_denied_source_retry_scoped_to_url(self):
        prior = {"checks": {URL: entry(error="403", next=DAY + 90)}}
        self.assertEqual(d.retry_floor(prior, [SOURCE], DAY), DAY + 90)
        self.assertEqual(d.retry_floor(prior, [dict(SOURCE, url=URL + "/list")], DAY), 0)
        self.assertEqual(d.retry_floor(prior, [SOURCE], DAY + 91), 0)
        prior["checks"][URL]["error"] = "Timeout"
        self.assertEqual(d.retry_floor(prior, [SOURCE], DAY), 0)

    def test_disappeared_child_does_not_reopen_parent_every_run(self):
        child = URL + "/linked"
        old = dict(checks={URL: entry(reader=d.SCHEMA, rows=[]), child: entry(next=DAY, parent=URL)})
        result = d.scan({}, old, [], DAY + 1, items={URL: INFO}, visitor=lambda *a, **kw: self.fail())
        self.assertEqual(result["attempted"], 0)
        self.assertIn(child, result["checks"])

    def test_statistical_place_requires_a_unique_full_name(self):
        registry = (collections.defaultdict(set), collections.defaultdict(set))
        lookup = lambda state, label: {"5302345"} if (state, label) == ("53", "example") else set()
        for agency, expected in (
            ("Example", ("53011", "5302345")),
            ("Near Example", None),
            ("Exampel", None),
        ):
            self.assertEqual(p.area_for("WA", agency, registry, lambda _: "53011", lookup), expected)
        self.assertIsNone(
            p.area_for("WA", "Example", registry, lambda _: "53011", lambda *_: {"5302345", "5302222"})
        )
        self.assertIsNone(p.area_for("WA", "Example", registry, lambda _: "41011", lookup))

    def test_only_eligible_unresolved_scopes_retry_once(self):
        old = dict(
            checks={URL: entry(reader=d.SCHEMA)},
            verification={"proofs": {K: {"result": "jurisdiction unresolved"}}},
        )

        def visit(host, targets, today, deadline, skip):
            return {URL: dict(sha="abc", kind="html", pages=1, rows=[LEAD], truncated=False)}

        def run(prior):
            return d.scan({}, prior, [], DAY, visitor=visit, items={URL: INFO})

        retry = run(old)
        self.assertEqual(retry["attempted"], 1)
        retry["verification"] = old["verification"]
        self.assertEqual(run(retry)["attempted"], 0)
        old["checks"][URL]["error"] = "403"
        self.assertEqual(run(old)["attempted"], 0)
        old["checks"][URL].pop("error")
        old["verification"]["proofs"][K]["result"] = "shared node"
        self.assertEqual(run(old)["attempted"], 0)
