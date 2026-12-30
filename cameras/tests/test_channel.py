import subprocess
from pathlib import Path
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import redline as rl
import channel
from harvest import guard


class Camera(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.key = cls.root / "testkey"
        cls.pub = cls.root / "testpub"
        subprocess.run(
            [
                "openssl",
                "genpkey",
                "-algorithm",
                "RSA",
                "-pkeyopt",
                "rsa_keygen_bits:3072",
                "-out",
                cls.key,
            ],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["openssl", "pkey", "-in", cls.key, "-pubout", "-outform", "DER", "-out", cls.pub],
            check=True,
        )

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.a = dict(
            id="a",
            url="https://example.org/inventory",
            jurisdiction="Test",
            state="FL",
            reported=3,
            license="open",
            unit="approach",
            date=rl.date(20816),
        )
        self.r = dict(
            id="r", source="a", lat=25.76, lon=-80.238, heading=90, label="Junction", status="confirmed"
        )
        self.v = dict(
            sources=[self.a, dict(self.a, id="b")],
            records=[
                self.r,
                dict(self.r, source="b"),
                dict(self.r, id="opposite", heading=270),
                dict(self.r, id="other", lat=25.762),
            ],
            checks={},
            discovery={},
        )

    def test_cross_source_and_directions(self):
        rows, sites, links = rl.reconcile(self.v, 20817)
        self.assertEqual((4, 2, 3), (len(rows), len(sites), sum(len(x["directions"]) for x in sites)))
        self.assertEqual(4, len(links))

    def test_not_production(self):
        for state in ["planned", "removed", "community", "conflicting", "expired", "candidate"]:
            r = (
                dict(self.r, status=state)
                if state != "expired"
                else dict(self.r, expires=rl.date(20816))
            )
            self.assertFalse(rl.reconcile(dict(self.v, records=[r]), 20817)[0])

    def test_drift(self):
        for r in [
            dict(self.r, lon=5),
            dict(self.r, status="traffic"),
            dict(self.r, heading=360),
            dict(self.r, approach=[[26, -80], [26, -80.03]]),
            dict(self.r, label="fake\tfield"),
        ]:
            with self.assertRaises(ValueError):
                rl.validate(dict(self.v, records=[r]), 20817)
        with self.assertRaises(ValueError):
            guard(self.v, dict(self.v, records=[]), 20817)

    def test_recovery_signature_and_scoped_absence(self):
        p, q = self.root / "a", self.root / "b"
        rl.publish(self.v, p, None, self.key, 1, 20817, self.pub)
        with self.assertRaises(ValueError):
            rl.publish(self.v, q, p, self.key, 1, 20817, self.pub)
        updated = dict(self.v, records=self.v["records"][1:])
        data, sites = rl.publish(updated, q, p, self.key, 2, 20818, self.pub)
        self.assertEqual(1, len(data["withdrawals"]))
        self.assertEqual(data["withdrawals"][0]["statusAtLoss"], "absent")
        self.assertEqual(data["withdrawals"][0]["previousExpiry"], rl.date(20906))
        self.assertEqual(2, len(sites))
        self.assertEqual(3, channel.summary(data, sites)["status"]["confirmed"])
        for f in [next(q.glob("fl-*.gmrc")), q / "index.gmri", q / "evidence.json.gz"]:
            original = f.read_bytes()
            f.write_bytes(original[:-1])
            with self.assertRaises(ValueError):
                rl.inspect(q, self.pub)
            self.assertEqual(1, rl.inspect(p, self.pub)[0])
            f.write_bytes(original)

    def test_scoped_retirement_and_restoration(self):
        p, q, r = (self.root / d for d in ("start", "retired", "restored"))
        rl.publish(self.v, p, None, self.key, 1, 20817, self.pub)
        updated = dict(self.v, records=[dict(self.r, status="retired")] + self.v["records"][1:])
        data, sites = rl.publish(updated, q, p, self.key, 2, 20818, self.pub)
        self.assertEqual(data["withdrawals"][0]["statusAtLoss"], "retired")
        self.assertEqual(2, len(sites))
        self.assertEqual(3, channel.summary(data, sites)["status"]["confirmed"])
        reinstated, sites = rl.publish(self.v, r, q, self.key, 3, 20819, self.pub)
        self.assertEqual(reinstated["withdrawals"], [])
        self.assertEqual(4, channel.summary(reinstated, sites)["status"]["confirmed"])


class GeometryTests(unittest.TestCase):
    def test_compass_arms_and_adjacent_blocks(self):
        self.assertEqual(
            rl.streets("NY AVE W/B @ BLADENSBURG RD NE"), rl.streets("BLADENSBURG RD N/B @ NY AVE NE")
        )
        self.assertNotEqual(rl.streets("43 ST @ MAIN ST"), rl.streets("44 ST @ MAIN ST"))

    def test_signed_table_source_and_records(self):
        import harvest

        data = harvest.run("junctions", 20817)
        rows, sites, links = rl.reconcile(data, 20817)
        self.assertEqual(len(rows), 45)
        self.assertTrue(all(r[0] != "RI" for r in rows))
        self.assertEqual(len(links), 89)
        self.assertFalse(rl.reconcile(data, 20908)[0])
