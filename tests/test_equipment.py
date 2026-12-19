import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import equipment as feed


class EquipmentTest(unittest.TestCase):
    def setUp(self):
        self.body = (feed.ROOT / "rules.tsv").read_bytes()

    def test_current(self):
        self.assertGreater(feed.validate(self.body), 0)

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
