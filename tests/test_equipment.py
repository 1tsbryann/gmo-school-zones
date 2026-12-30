import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import equipment as feed
import equipment_audit as audit


class EquipmentTest(unittest.TestCase):
    def setUp(self):
        self.body = (feed.ROOT / "rules.tsv").read_bytes()

    def test_current(self):
        self.assertGreater(feed.validate(self.body), 0)

    def test_verified_assignments(self):
        expected = audit.owners()
        edition, keys = audit.check_rules(self.body, expected)
        self.assertGreaterEqual(edition, 2)
        self.assertGreaterEqual(len(keys), len(expected))
        with self.assertRaises(ValueError):
            audit.check_rules(self.body, {})
        private = b"sample\tALPR\tPLATE_READER\tOUI\t00:11:22\t35\tcontext\tSample\tTest\n"
        header = b"GMO-EQUIPMENT-1\t1\n"
        with self.assertRaises(ValueError):
            audit.check_rules(header + private, {"sample": "Private"})
        with self.assertRaises(ValueError):
            audit.check_rules(header + private + private.replace(b"sample", b"other"),
                              {"sample": "One", "other": "Two"})

    def test_registry_drift_and_truncation(self):
        rules = (b"GMO-EQUIPMENT-1\t2\n"
                 b"example\tALPR\tPLATE_READER\tOUI\t00:11:22\t15\tcontext\tTest\tTest\n"
                 b"demo\tALPR\tPLATE_READER\tCOMPANY_ID\t0xffff\t15\tcontext\tTest\tTest\n")
        owners = {"example": "Example", "demo": "Demo"}
        ieee = b"Registry,Assignment,Organization Name\nMA-L,001122,Example\n"
        sig = b"company_identifiers:\n  - value: 0xFFFF\n    name: 'Demo'\n"
        self.assertIn("2 assignments", audit.compare(rules, owners, ieee, sig))
        for a, b in [(ieee, b""), (ieee.replace(b"Example", b"Changed"), sig),
                     (ieee, sig + sig), (b"", sig), (ieee, sig.replace(b"Demo", b"Other"))]:
            with self.assertRaises(ValueError):
                audit.compare(rules, owners, a, b)

    def test_reject_unsafe_and_duplicate(self):
        header = b"GMO-EQUIPMENT-1\t1\n"
        row = b"sample\tALPR\tPLATE_READER\tSSID_PREFIX\tUnit-Example\t35\tcontext\tExample module\tTest fixture\n"
        self.assertEqual(feed.validate(header + row), 1)
        vendor = b"taser-cid\tBODY_CAM\tBODY_CAMERA\ttaser-cid\t-\t70\tnormal\t-\t-\n"
        for bad in (b"", vendor, row + row, row.replace(b"35", b"99"), row.replace(b"35", b"60"),
                    row.replace(b"SSID_PREFIX", b"SSID_REGEX"), row.replace(b"Unit-Example", b"abc"),
                    row.replace(b"ALPR", b"UNKNOWN"), row[:-1], row + b"\x00", b"x" * feed.LIMIT):
            with self.assertRaises(ValueError):
                feed.validate(header + bad)

    def test_signature_recovery_and_revision(self):
        with TemporaryDirectory() as folder:
            pub = Path(folder) / "pub"
            key = subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt",
                                  "rsa_keygen_bits:3072"], capture_output=True, check=True).stdout
            subprocess.run(["openssl", "pkey", "-pubout", "-outform", "DER", "-out", pub], input=key, check=True)
            rows = self.body.split(b"\n", 1)[1]
            a = feed.sign(b"GMO-EQUIPMENT-1\t1\n" + rows, key, pub)
            b = feed.sign(b"GMO-EQUIPMENT-1\t2\n" + rows, key, pub)
            self.assertIn("edition 2", audit.published(b, b[384:], pub))
            with self.assertRaises(ValueError):
                audit.published(a, b[384:], pub)
            self.assertEqual(feed.advance(None, a, pub), 1)
            self.assertEqual(feed.advance(a, a, pub), 1)
            self.assertEqual(feed.advance(a, b, pub), 2)
            with self.assertRaises(ValueError):
                feed.advance(b, a, pub)
            with self.assertRaises(ValueError):
                feed.verify(a)
            for invalid in (b"", a[:-1], a[:384] + b[384:], bytes([a[0] ^ 1]) + a[1:]):
                with self.assertRaises(ValueError):
                    feed.verify(invalid, pub)
