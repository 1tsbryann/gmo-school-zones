"""Regional signed downloads with no service and no production key."""

import copy
import dataclasses
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from test_collector import DAY, block

import common
import reader
import update
import wire

FL = "open-fl"
EAST = "open-east"
FIRST = DAY * 1000 + 1


def sample(name):
    state, origin = {
        FL: ("FL", "city"),
        EAST: ("GA", "east"),
        "open-west": ("CA", "west"),
        "community-us": ("CA", "osm"),
    }[name]
    r = block()
    r.update(state=state, src=origin)
    r.pop("fips")
    if origin == "osm":
        r["class"] = "community"
        for k in ("verified", "speed_evidence", "mph", "activation"):
            del r[k]
    return dict(
        format=6,
        region=name,
        issued=DAY,
        until=DAY + 90,
        sequence=FIRST,
        roads=[r],
        origins={
            origin: dict(
                name="Agency",
                url="https://example.invalid",
                license="Example",
                credit="Example",
                retrieved=DAY,
                vintage=DAY - 2,
            )
        },
        retired=[],
    )


class Regional(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        parent = Path(cls.tmp.name)
        cls.key, cls.auth = parent / "test.key", parent / "test.der"
        wire.openssl(
            "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072", "-out", str(cls.key)
        )
        wire.openssl("pkey", "-in", str(cls.key), "-pubout", "-outform", "DER", "-out", str(cls.auth))
        cls.sample = {name: sample(name) for name in common.REGIONS}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=self.tmp.name)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.requests = []
        self.db = {}
        self.snap = copy.deepcopy(self.sample)
        self.publish(FIRST)

    def publish(self, version):
        state = dict(regions=self.snap, revision=version, revision_day=DAY, until=DAY + 7)
        blobs = {name: wire.pack(snap, self.key) for name, snap in self.snap.items()}
        self.packet = wire.seal(b"SGI1", wire.catalog_body(state, blobs), self.key)
        self.index = reader.index(self.packet, self.auth)
        for name, asset in self.index.assets.items():
            self.db[f"db-{version}/" + asset.file] = blobs[name]

    def get(self, url, limit):
        self.requests.append(url)
        result = self.packet if "latest" in url else self.db[url.split("/download/")[1]]
        self.assertLessEqual(len(result), limit)
        return result

    def run_cache(self, names=None, today=DAY, offline=False, fetch=None):
        return update.sync(
            self.root, names, offline, today=today, fetch=fetch or self.get, authority=self.auth
        )

    def test_region_then_expand_and_no_change(self):
        a = self.run_cache([FL])
        self.assertEqual(a["downloads"], [self.index.assets[FL].file])
        b = self.run_cache([EAST])
        self.assertEqual(set(b["regions"]), {EAST, FL})
        self.assertEqual(b["downloads"], [self.index.assets[EAST].file])
        c = self.run_cache()
        self.assertEqual(len(c["downloads"]), 2)
        self.assertEqual(self.run_cache()["bytes"], 585)
        self.assertTrue(
            all("/latest/download/index." in url or "/download/db-" in url for url in self.requests)
        )

    def test_offline_expiry_uses_each_record(self):
        with self.assertRaises(ValueError):
            self.run_cache(offline=True)
        self.run_cache([FL])
        with self.assertRaises(ValueError):
            self.run_cache([EAST], offline=True)
        self.requests.clear()
        info = self.run_cache(today=DAY + 8, offline=True)
        self.assertFalse(info["index_current"])
        self.assertEqual(info["regions"][FL]["valid"], 1)
        for when in (DAY - 1, DAY + 81, DAY + 91):
            self.assertFalse(self.run_cache(today=when, offline=True)["regions"][FL]["valid"])
        self.assertEqual(self.requests, [])
        for when in (DAY - 1, DAY + 8):
            with self.assertRaises(ValueError):
                self.run_cache(today=when)

    def test_one_change_explicit_withdrawal_skip_and_replay(self):
        self.run_cache()
        original = self.packet
        self.snap[FL].update(sequence=FIRST + 4, roads=[], retired=["city/a"])
        self.publish(FIRST + 4)
        new = self.run_cache([EAST])
        self.assertEqual(new["downloads"], [self.index.assets[FL].file])
        self.assertEqual(new["regions"][FL]["valid"], 0)
        self.assertEqual(new["regions"][FL]["retired"], 1)
        self.packet = original
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.run_cache()
        self.assertEqual(self.run_cache(offline=True)["revision"], FIRST + 4)

    def test_interrupted_download_and_commit_can_resume(self):
        self.run_cache()
        for k in [FL, EAST]:
            self.snap[k]["sequence"] = FIRST + 1
        self.publish(FIRST + 1)

        def failed(url, limit):
            blob = self.get(url, limit)
            return blob[:-1] if FL in url else blob

        with self.assertRaises(ValueError):
            self.run_cache(fetch=failed)
        self.assertEqual(self.run_cache(offline=True)["revision"], FIRST)
        with patch.object(update, "put_receipt", side_effect=OSError("interruption")):
            with self.assertRaises(OSError):
                self.run_cache()
        self.assertEqual(self.run_cache(offline=True)["revision"], FIRST)
        self.assertEqual(self.run_cache()["downloads"], [])
        self.assertEqual(self.run_cache(offline=True)["revision"], FIRST + 1)
        marker = self.root / "other.file"
        marker.touch()
        self.snap[FL]["sequence"] = FIRST + 2
        self.publish(FIRST + 2)
        self.run_cache()
        self.assertTrue(marker.exists())
        self.assertEqual(len(update.editions(self.root)), 2)
        self.assertEqual(len(list(self.root.glob("*.sgz"))), 5)

    def test_cache_damage_no_implicit_rollback(self):
        self.run_cache()
        self.snap[FL]["sequence"] = FIRST + 1
        self.publish(FIRST + 1)
        self.run_cache()
        (self.root / (self.index.assets[FL].digest + ".sgz")).write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "damaged"):
            self.run_cache(offline=True)
        self.assertEqual(self.run_cache()["downloads"], [self.index.assets[FL].file])
        self.assertEqual(self.run_cache(offline=True)["revision"], FIRST + 1)
        update.editions(self.root)[-1][1].write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "receipt"):
            self.run_cache()

    def test_reused_sequence_and_signed_regression(self):
        self.run_cache()
        self.snap[FL]["roads"][0]["until"] += 1
        self.publish(FIRST)
        with self.assertRaisesRegex(ValueError, "reused"):
            self.run_cache()
        self.publish(FIRST + 1)
        with self.assertRaisesRegex(ValueError, "reuse"):
            self.run_cache()
        self.snap[FL]["sequence"] = FIRST + 1
        self.publish(FIRST + 1)
        with self.assertRaisesRegex(ValueError, "extension"):
            self.run_cache()
        self.snap[FL].update(roads=[], retired=["city/b"])
        self.publish(FIRST + 1)
        with self.assertRaisesRegex(ValueError, "retirement"):
            self.run_cache()
        self.assertEqual(self.run_cache(offline=True)["revision"], FIRST)

    def test_bad_index_and_signed_but_invalid_body(self):
        packet = wire.unseal(b"SGI1", self.packet, self.auth)
        for wrong in (packet[:-1], packet + b"X", packet[:16] + b"\x03" + packet[17:]):
            with self.assertRaises(ValueError):
                reader.index(wire.seal(b"SGI1", wrong, self.key), self.auth)
        asset = self.index.assets[FL]
        raw = wire.data_body(self.snap[FL])
        valid = common.zipbytes(raw)
        for body in (
            valid + b"x",
            valid[:-1],
            common.zipbytes(raw + b"x"),
            common.zipbytes(raw[:-1]),
            common.zipbytes(raw[:4] + b"\x07" + raw[5:]),
        ):
            data = wire.seal(b"SGZ1", body, self.key)
            descriptor = dataclasses.replace(asset, size=len(data), digest=common.sha(data))
            with self.assertRaises(ValueError):
                reader.package(data, descriptor, DAY, self.auth)
