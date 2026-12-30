"""Run with python3.12 -m unittest discover -s aviation -v. No network or production key."""
import dataclasses
import io
import subprocess
import tempfile
import time
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import channel
import harvest
import registry


def offline(*args):
    raise OSError("must not be logged")


def success():
    pass


def main_source():
    return "faa", b"fixture"


class TestReference(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.now = int(time.time()) - 60
        self.today = channel.utc(self.now)
        self.rows = tuple((f"{0xa00010 + i:06x}", f"N{100 + i}", "FL-DADE", "1145005",
                           (self.today - timedelta(days=90)).isoformat(),
                           (self.today + timedelta(days=360)).isoformat()) for i in range(20))
        enrolled = {registry.fingerprint(row) for row in self.rows}
        self.enterContext(patch.object(channel, "APPROVED", enrolled))
        self.enterContext(patch.object(harvest, "APPROVED", enrolled))
        self.previous = self.collect()

    def collect(self, previous=None, rows=None, *, now=None, direct=main_source, backup=offline, check=success):
        return harvest.collect(previous, clock=lambda: now or self.now + bool(previous),
                               direct=direct, backup=backup, check=check,
                               reader=lambda raw, today: (today, self.rows if rows is None else rows))

    def test_known_types_and_agencies(self):
        self.assertEqual(("F", "AIRBUS A-320"), registry.TYPES["A320"])
        self.assertEqual("H", registry.TYPES["AS50"][0])
        self.assertEqual("A", registry.TYPES["A5"][0])
        self.assertIn(("FL", "MIAMIDADESHERIFFSOFFICE"), registry.ALIASES)
        self.assertEqual("P", registry.AGENCIES["TX-TX"][1])
        channel.check_authority(registry.BASE / "authority.der")

    def test_reject_private_expired_noncurrent_malformed_uncrewed_and_wrong_state(self):
        address, tail, _, model, issued, expires = self.rows[0]
        record = [tail[1:], "5", "MIAMI-DADE SHERIFF'S OFFICE", "FL", "US", model, "6", "V",
                  f"{int(address, 16):08o}", address.upper(), issued.replace("-", ""), expires.replace("-", "")]
        self.assertEqual(self.rows[0], registry.identify(record, {model}, self.today))
        for index, value in ((1, "1"), (2, "MIAMI-DADE SHERIFFS OFFICE ASSOCIATION"), (3, "TX"), (4, "CA"),
                             (5, "06102IJ"), (6, "4"), (7, "25"), (8, "00000000"), (9, "000000"),
                             (10, "20991231"), (11, self.today.isoformat()), (0, "10IO")):
            bad = record[:]
            bad[index] = value
            self.assertIsNone(registry.identify(bad, {model}, self.today), (index, value))
        self.assertIsNone(registry.identify(record, set(), self.today))

    def test_duplicate_or_reassigned_id_excluded(self):
        first, second = self.rows[:2]
        self.assertFalse(registry.unique([first, first]))
        self.assertFalse(registry.unique([first, (first[0], *second[1:])]))
        self.assertFalse(registry.unique([first, (second[0], *first[1:])]))
        change = (first[0], first[1], "FL-FHP", *first[3:])
        after = self.collect(self.previous, (change, *self.rows[1:]))
        self.assertEqual(1, after.pending)
        self.assertEqual((registry.circuit(first),), after.stops)
        restored = self.collect(after, now=self.now + 2)
        self.assertNotIn(first, restored.rows)
        self.assertEqual(after.stops, restored.stops)
        with self.assertRaises(ValueError):
            dataclasses.replace(after, stops=()).validate(self.previous)

    def test_empty_partial_or_unavailable_keeps_evidence_without_new_dates(self):
        for partial in ((), self.rows[:15]):
            result = self.collect(self.previous, rows=partial, check=offline, now=self.now + 40 * 86400)
            self.assertEqual(self.previous.checked, result.checked)
            self.assertEqual(self.previous.registry, result.registry)
            self.assertEqual(self.previous.rows, result.rows)
            self.assertIn("registry-retained", result.failures)
            self.assertEqual(0, result.status(b"")["activeAtIssue"])
            with self.assertRaises(ValueError):
                dataclasses.replace(result, registry=channel.utc(result.edition)).validate(self.previous, result.edition)
        with self.assertRaises(ValueError):
            self.collect(None, direct=offline)

    def test_mirror_preserves_source_and_type_degradation_is_independent(self):
        after = self.collect(self.previous, direct=offline, check=offline,
                             backup=lambda day: ("mirror-" + day.isoformat(), b"archive"))
        self.assertEqual(("primary-unavailable", "type-order-retained"), after.failures)
        self.assertEqual(self.previous.checked, after.checked)
        self.assertEqual("mirror", after.status(b"")["registrySource"])
        recovered = self.collect(after, now=self.now + 2)
        self.assertFalse(recovered.failures)
        self.assertEqual("faa", recovered.source)

    def test_noncanonical_unapproved_and_rollback_fail_closed(self):
        body = self.previous.body()
        self.assertEqual(self.previous, channel.parse(body))
        for malformed in (body + b"\n", body[:-1], body.replace(b"AIRBUS", b"EXTRA"),
                          body.replace(b"\tFL-DADE\t1145005", b"\tFL-FHP\t1145005"),
                          body.replace(b"\tFL-DADE\t1145005", b"\tFL-FHP\t1145005", 1), b"x" * channel.LIMIT):
            with self.assertRaises(ValueError):
                channel.parse(malformed).validate()
        with self.assertRaises(ValueError):
            self.previous.validate(self.previous)
        with self.assertRaises(ValueError):
            dataclasses.replace(self.previous, rows=self.rows + self.rows[:1]).validate()

    def test_signature_roundtrip_wrong_key_truncated_corrupt_and_bad_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072"],
                                 check=True, capture_output=True).stdout
            authority = root / "test.der"
            subprocess.run(["openssl", "pkey", "-pubout", "-outform", "DER", "-out", str(authority)],
                           input=key, check=True, capture_output=True)
            channel.publish(root / "out", self.previous.body(), None, authority, key.decode())
            self.assertEqual(self.previous, channel.load(root / "out", authority))
            file = root / "out" / "aircraft.gma"
            data = file.read_bytes()
            with self.assertRaises(ValueError):
                channel.verify(data, registry.BASE / "authority.der")
            for bad in (data[:-1], b"!", data[1:], data + b"x", data[:20] + b"bad" + data[23:]):
                with self.assertRaises(ValueError):
                    channel.verify(bad, authority)
            (root / "out" / "status.json").write_text("{}")
            with self.assertRaises(ValueError):
                channel.load(root / "out", authority)

    def test_untrusted_host_and_schema_change(self):
        for url in ("http://github.com/", "https://github.com.evil.example/", "https://user@github.com/"):
            with self.assertRaises(ValueError):
                harvest.host(url)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("MASTER.txt", "N-NUMBER,STATUS CODE\n123,V\n")
        with zipfile.ZipFile(data) as archive, self.assertRaises(ValueError):
            list(registry.records(archive, "MASTER.txt", registry.MASTER, 4096))

    def test_stale_or_malformed_mirror_rejected(self):
        with patch.object(harvest, "fetch", return_value=b'[]'), self.assertRaises(ValueError):
            harvest.mirror(self.today)
        with patch.object(harvest, "fetch", return_value=b"<dd>Inactive</dd>"), self.assertRaises(ValueError):
            harvest.order_check()
