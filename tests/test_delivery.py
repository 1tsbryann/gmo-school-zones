"""Exercise the actual package codec and publication path using an ephemeral test authority."""

import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_collector import DAY, block

import build
import common
import frontage
import metrics
import nearby
import normalize
import platform_release
import release
import wire

HASH = "c" * 40


class FakeHub:
    def __init__(self, damage=""):
        self.damage = damage
        self.public = {}
        self.drafts = {}
        self.tree = None

    def list(self):
        return self.public, self.drafts

    def latest(self):
        return release.tag(max(self.public))

    def draft(self, state, existing):
        n = state["revision"]
        self.drafts[n] = {"draft": True}

    def upload(self, name, folder):
        self.tree = folder
        if self.damage == "upload":
            raise OSError("upload interrupted")

    def download(self, name, dest):
        shutil.copytree(self.tree, dest)
        if self.damage == "content":
            (dest / "NOTICE.md").write_bytes(b"bad")
        if self.damage == "partial":
            (dest / "index.gmozones").unlink()

    def promote(self, name):
        if self.damage == "promote":
            raise OSError("promotion interrupted")
        version = int(name[3:])
        self.public[version] = self.drafts.pop(version)


class Publication(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.tmp.name)
        cls.private, cls.auth = cls.directory / "test.key", cls.directory / "test.der"
        wire.openssl(
            "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", str(cls.private)
        )
        wire.openssl(
            "pkey", "-in", str(cls.private), "-pubout", "-outform", "DER", "-out", str(cls.auth)
        )
        cls.snap = build.run({}, DAY, False)
        cls.bundle = cls.directory / "db"
        cls.db = release.make_bundle(cls.snap, cls.bundle, cls.private, HASH, authority=cls.auth)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def verify(self, folder):
        return release.verify_bundle(folder, self.auth)

    def test_authentic_full_data_attribution_and_scope(self):
        restored = self.verify(self.bundle)
        self.assertEqual(restored, self.db)
        stats = metrics.totals(restored, True)
        self.assertEqual(stats["US"], restored["summary"])
        self.assertGreater(stats["US"]["schools"], 95000)
        self.assertGreater(stats["US"]["traces"], 8000)
        self.assertEqual(stats["US"]["speed"] + stats["US"]["generic"], stats["US"]["traces"])
        self.assertGreaterEqual(stats["12086"]["inferred"], 290)
        self.assertGreaterEqual(stats["12011"]["speed"], 50)
        self.assertGreaterEqual(len([s for s in common.FIPS if stats.get(s, {}).get("traces")]), 43)
        for r in restored["regions"]["community-us"]["roads"]:
            self.assertFalse(r.get("mph") or r.get("rule"))
        for r in restored["regions"]["open-west"]["roads"]:
            if r["src"] == "tx-austin":
                self.assertNotEqual(r["line"][0], r["line"][-1])
        self.assertTrue((self.bundle / "NOTICE.md").is_file())

    def test_cannot_substitute_test_key_or_wrong_family(self):
        with self.assertRaises(ValueError):
            release.verify_bundle(self.bundle)
        with self.assertRaises(ValueError):
            wire.unseal(b"SGI1", (self.bundle / "manifest.gmosig").read_bytes(), self.auth)
        for filename, magic in [
            ("index.gmozones", b"SGI1"),
            ("manifest.gmosig", b"GMR1"),
            (next(self.bundle.glob("open-fl-*.gmozones")).name, b"SGZ1"),
        ]:
            blob = (self.bundle / filename).read_bytes()
            for i in (0, 6, len(blob) - 1):
                test = bytearray(blob)
                test[i] ^= 4
                with self.assertRaises(ValueError):
                    wire.unseal(magic, bytes(test), self.auth)
            for bad in (blob[:384], blob[:-1], blob + b"X"):
                with self.assertRaises(ValueError):
                    wire.unseal(magic, bad, self.auth)

    def test_anonymous_client_uses_fixed_version_after_discovery(self):
        urls = []

        def download(url, **kwargs):
            urls.append(url)
            return (self.bundle / url.split("/")[-1]).read_bytes()

        target = self.directory / "client"
        restored = release.pull(target, fetch=download, authority=self.auth)
        self.assertEqual(restored, self.db)
        self.assertIn("/latest/download/", urls[0])
        self.assertTrue(all("/download/db-" + str(self.db["revision"]) + "/" in u for u in urls[1:]))
        self.assertEqual(len(urls), len(list(self.bundle.iterdir())))

    def test_interrupted_download_leaves_prior_untouched(self):
        original = (self.bundle / "index.gmozones").read_bytes()
        for mode in ("cut", "socket", "mutated"):
            dest = self.directory / mode

            def fetch(url, **kwargs):
                data = (self.bundle / url.split("/")[-1]).read_bytes()
                if "open-east" in url:
                    if mode == "socket":
                        raise OSError("lost connection")
                    return data[:-1] if mode == "cut" else data[:-1] + bytes([data[-1] ^ 1])
                return data

            with self.assertRaises((ValueError, OSError)):
                release.pull(dest, fetch=fetch, authority=self.auth)
            self.assertFalse(dest.exists())
            self.assertEqual(original, (self.bundle / "index.gmozones").read_bytes())

    def test_interruption_then_resume_and_idempotent_retry(self):
        # Cache the full verification of the immutable local fixture only.
        def verify(folder):
            if folder == self.bundle:
                return self.db
            return self.verify(folder)

        for mode in ("upload", "content", "partial", "promote"):
            with self.subTest(mode=mode):
                hub = FakeHub(mode)
                with self.assertRaises((ValueError, OSError)):
                    platform_release.publish(self.bundle, HASH, hub, verify)
                self.assertFalse(hub.public)
                self.assertTrue(hub.drafts)
                hub.damage = ""
                result = platform_release.publish(self.bundle, HASH, hub, verify)
                self.assertEqual(result, "published")
                self.assertEqual(len(hub.public), 1)
                self.assertFalse(hub.drafts)
                self.assertEqual(
                    platform_release.publish(self.bundle, HASH, hub, verify), "already published"
                )

    def test_publication_race_and_wrong_source(self):
        hub = FakeHub()
        hub.public[self.db["revision"] + 1] = {}
        with self.assertRaises(ValueError):
            platform_release.publish(self.bundle, HASH, hub, lambda f: self.db)
        with self.assertRaises(ValueError):
            platform_release.publish(self.bundle, "a" * 40, FakeHub(), lambda f: self.db)
        with self.assertRaises(ValueError):
            platform_release.release_inventory(
                [{"tag_name": "db-1", "draft": False, "immutable": False, "prerelease": False}]
            )

    def test_optional_region_expiry_and_update_recovery(self):
        archives = {self.db["revision"]: self.bundle}
        head = max(archives)
        queries = []

        def download(url, **options):
            queries.append(url)
            folder = archives[head] if "/latest/" in url else archives[int(url.split("/")[-2][3:])]
            data = (folder / url.rsplit("/", 1)[-1]).read_bytes()
            self.assertLessEqual(len(data), options["limit"])
            return data

        dest = self.directory / "local-sites"

        def inspect(states=(), today=DAY, offline=False, fetch=download):
            return nearby.sync(dest, states, offline, today=today, fetch=fetch, authority=self.auth)

        with self.assertRaises(ValueError):
            inspect(["XX"])
        first = inspect(["DE"])
        self.assertEqual(len(first["downloads"]), 1)
        self.assertGreater(first["states"]["DE"]["available"], 0)
        repeat = inspect()
        self.assertEqual(repeat["bytes"], (self.bundle / release.MANIFEST).stat().st_size)
        self.assertEqual(repeat["downloads"], [])
        self.assertEqual(inspect(offline=True)["bytes"], 0)
        self.assertEqual(inspect(today=DAY + 190, offline=True)["states"]["DE"]["available"], 0)
        self.assertTrue(all("/latest/" not in q or q.endswith(release.MANIFEST) for q in queries))
        with self.assertRaises(ValueError):
            inspect(["DE"], DAY + 190)
        with self.assertRaises(ValueError):
            inspect(["TX"], offline=True)
        next_day = build.run(self.db, DAY + 1, False)
        old = next_day["frontage"]["DE"]
        digest, source = frontage.seed("DE")
        retired = {frontage.label(source["rows"][0])}
        head = next_day["revision"]
        next_day["frontage"]["DE"] = frontage.entry(
            "DE", head, DAY + 1, digest, source["rows"], retired
        )
        out = self.directory / "frontage-update"
        release.make_bundle(next_day, out, self.private, HASH, self.bundle, self.auth)
        self.assertEqual(len(list(out.glob("*.gmosites"))), 1)
        archives[head] = out

        def interrupted(url, **kw):
            blob = download(url, **kw)
            return blob[:-3] if url.endswith(".gmosites") else blob

        with self.assertRaises(ValueError):
            inspect(today=DAY + 1, fetch=interrupted)
        self.assertEqual(inspect(offline=True)["revision"], first["revision"])
        refreshed = inspect(today=DAY + 1)
        self.assertEqual(refreshed["states"]["DE"]["retired"], 1)
        self.assertEqual(refreshed["states"]["DE"]["available"], old["count"] - 1)
        # A new client installs FL from its original immutable tag via a newer manifest.
        extra = inspect(["FL"], DAY + 1)
        self.assertEqual(extra["downloads"], [frontage.file("FL", first["revision"])])
        broken = dest / "frontage" / (self.db["frontage"]["FL"]["sha256"] + ".gmosites")
        broken.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            inspect(offline=True)
        self.assertEqual(inspect(today=DAY + 1)["downloads"], extra["downloads"])
        head = first["revision"]
        with self.assertRaisesRegex(ValueError, "rollback"):
            inspect(today=DAY + 1)
        self.assertEqual(inspect(offline=True)["revision"], refreshed["revision"])

    def test_delay_after_create_and_during_upload(self):
        hub = platform_release.GitHub()
        item = {"assets": [{"name": "a", "size": 36, "state": "uploaded"}]}
        partial = {"assets": [{"name": "a", "size": 0, "state": "starter"}]}
        with patch.object(platform_release.time, "sleep") as pause:
            with patch.object(hub, "list", side_effect=[({}, {}), ({}, {415: item})]):
                self.assertEqual(hub.visible("db-415"), item)
            pause.assert_called_once_with(2)
            with patch.object(hub, "list", side_effect=[({}, {415: partial}), ({}, {415: item})]):
                self.assertEqual(hub.visible("db-415", {"a": 36}), item)
            with patch.object(hub, "list", return_value=({}, {})):
                with self.assertRaisesRegex(ValueError, "timeout"):
                    hub.visible("db-415")
            with patch.object(hub, "list", return_value=({416: {}}, {415: item})):
                with self.assertRaisesRegex(ValueError, "advanced"):
                    hub.visible("db-415")

    def test_staging_only_for_workflow_owned_temporary_files(self):
        bot = {"login": "github-actions[bot]"}
        item = dict(
            draft=True,
            name="US school roads · db-21005",
            tag_name="db-21005",
            author=bot,
            assets=[dict(name=n, uploader=bot) for n in ("open-fl-21001.gmozones", "NOTICE.md")],
        )
        scan = platform_release.superseded_uploads
        self.assertEqual(scan(item, "db-21005", {"NOTICE.md"}), ["open-fl-21001.gmozones"])
        for invalid in [
            dict(item, draft=False),
            dict(item, author={"login": "example"}),
            dict(item, name="draft"),
            dict(item, assets=[dict(name="notes.txt", uploader=bot)]),
            dict(item, assets=[dict(name="near-DE-21006.gmosites", uploader=bot)]),
        ]:
            with self.assertRaises(ValueError):
                scan(invalid, "db-21005", {"NOTICE.md"})

    def test_report_is_recomputed_from_released_data(self):
        report = metrics.dashboard(self.db, "2026-12-17", "2026-12-17", 1)
        names = report["names"]
        rows = metrics.directory(self.db)
        self.assertEqual(rows["revision"], report["revision"])
        self.assertEqual(report["reach"]["US"]["total"], len(names))
        self.assertGreater(report["reach"]["US"]["frontage"], 2900)
        self.assertEqual(report["reach"]["FL"]["total"], 67)
        self.assertGreaterEqual(report["coverage"]["12086"]["speed"], 11)
        self.assertEqual(
            sum(v["count"] for v in report["frontage"].values()), report["coverage"]["US"]["frontage"]
        )
        for scope, items in rows["areas"].items():
            self.assertIn(scope, names)
            coverage = report["coverage"][scope]
            self.assertEqual(len(items), coverage.get("traces", 0) - coverage.get("community", 0))
            self.assertEqual(sum(bool(row[4]) for row in items), coverage.get("speed", 0))
            for item in items:
                self.assertIn(item[1], rows["sources"])
                self.assertIn(item[5], wire.DIRECTIONS)

    def test_unchanged_regions_preserve_signatures(self):
        state = build.run(self.db, DAY + 1, False)
        self.assertFalse(build.different(self.db, state))
        name = "open-fl"
        original = state["regions"][name]
        roads = original["roads"][1:]
        new = normalize.make_edition(
            name, original["origins"], roads, original, state["revision"], DAY + 1
        )
        state["regions"][name] = new
        self.assertIn(common.uid(original["roads"][0]), new["retired"])
        output = self.directory / "next"
        signed = release.make_bundle(state, output, self.private, HASH, self.bundle, self.auth)
        self.assertEqual(signed["previous_summary"], self.db["summary"])
        for key in common.REGIONS.keys() - {name}:
            before = next(self.bundle.glob(key + "-*.gmozones"))
            self.assertEqual(before.read_bytes(), (output / before.name).read_bytes())
        self.assertEqual(self.verify(output), signed)
        with self.assertRaises(ValueError):
            release.successor(signed, self.db)
        corrupted = copy.deepcopy(state)
        corrupted["regions"][name]["retired"] = []
        with self.assertRaises(ValueError):
            release.successor(self.db, corrupted)

    def test_failed_all_sources_no_new_validity(self):
        def offline(*args, **kwargs):
            raise OSError("fixture failure")

        with patch("build.areas", side_effect=OSError("no network")):
            attempted = build.run(self.db, DAY + 1, True, True, offline)
        self.assertEqual(self.db["regions"], attempted["regions"])
        self.assertTrue(all(s.get("error") for s in attempted["feeds"].values()))
        self.assertEqual(len(attempted["held"]), 0)
        self.assertEqual(attempted["states"]["FL"]["checked"], DAY + 1)
        self.assertFalse(any(s.get("success") == DAY + 1 for s in attempted["feeds"].values()))

    def test_source_dates_and_sequence_rollback(self):
        snapshot = self.db["regions"]["open-fl"]
        test = copy.deepcopy(snapshot["origins"])
        next(iter(test.values()))["retrieved"] -= 1
        with self.assertRaises(ValueError):
            normalize.make_edition("open-fl", test, snapshot["roads"], snapshot, DAY * 1000 + 2, DAY)
        with self.assertRaises(ValueError):
            build.next_version(DAY - 1, self.db)
        with self.assertRaises(ValueError):
            normalize.make_edition(
                "open-fl",
                snapshot["origins"],
                snapshot["roads"][1:],
                snapshot,
                snapshot["sequence"],
                DAY,
            )

    def test_expiry_after_long_outage_is_not_renewal(self):
        late = build.run(self.db, DAY + 380, False)
        for key, snap in late["regions"].items():
            self.assertFalse(snap["roads"])
            self.assertEqual(wire.schema(snap), wire.EMPTY)
            self.assertTrue(
                set(common.uid(r) for r in self.db["regions"][key]["roads"]) <= set(snap["retired"])
            )
        release.successor(self.db, late)


def fixture(rows):
    return {
        "region": "open-fl",
        "sequence": 1,
        "issued": DAY,
        "until": DAY + 120,
        "origins": {
            "city": {
                "name": "Road authority",
                "url": "https://example.invalid",
                "license": "Test data",
                "credit": "Synthetic",
                "retrieved": DAY,
                "vintage": 0,
            }
        },
        "roads": rows,
        "retired": [],
    }


class Limits(unittest.TestCase):
    def test_invalid_record_refused(self):
        for values in [
            {"mph": 0},
            {"direction": "unknown"},
            {"mph": 60},
            {"ordinary": 5},
            {"verified": [[0, 1000001]]},
            {"verified": [[250, 1000], [500, 900]]},
            {"reviewed": DAY + 1},
            {"until": DAY - 1},
            {"id": "trail "},
            {"id": "\u200fhidden"},
            {"road": "unsafe\u2028name"},
            {"line": [[1, 2], [1, 3]]},
            {"class": "inferred"},
            {"state": "GA"},
            {"src": "osm"},
            {"line": block()["line"][:1]},
            {"activation": "posted"},
            {"speed_evidence": []},
            {"evidence": []},
        ]:
            with self.subTest(values=values), self.assertRaises(ValueError):
                wire.data_body(fixture([{**block(), **values}]))
        with self.assertRaises(ValueError):
            wire.data_body(fixture([]))
        with self.assertRaises(ValueError):
            wire.data_body(fixture([block(), block()]))

    def test_raw_size_and_truncated_gzip(self):
        zipped = common.zipbytes(b"a" * 100000)
        with self.assertRaises(ValueError):
            common.unzip(zipped, 99999)
        with self.assertRaises((OSError, EOFError)):
            common.unzip(zipped[:-1], 100000)

    def test_scale_and_bounds(self):
        # One full-region fixture, then the exact record-count overflow.
        sample = normalize.generic(block())
        roads = [dict(sample, id=str(i)) for i in range(60000)]
        self.assertLess(len(wire.data_body(fixture(roads))), 24 * common.MIB)
        with self.assertRaises(ValueError):
            wire.data_body(fixture(roads + [dict(sample, id="extra")]))

    def test_version_is_not_changed_by_removing_a_tombstone(self):
        before = fixture([block("a")])
        before["retired"] = ["city/b"]
        new = normalize.make_edition("open-fl", before["origins"], [block("c")], before, 2, DAY)
        self.assertEqual(set(new["retired"]), {"city/b", "city/a"})
        with self.assertRaises(ValueError):
            normalize.make_edition(
                "open-fl", before["origins"], [dict(block(), until=DAY + 81)], before, 2, DAY
            )
