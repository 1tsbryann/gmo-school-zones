"""Small, independent equipment catalog. No observations, client source or school signing keys."""
import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "equipment"
AUTHORITY = ROOT / "authority.der"
LIMIT = 65536
SIG_LEN = 384
BASE = {row[0]: row[1:] for row in (x.split("\t") for x in (ROOT / "templates.tsv").read_text().splitlines())}
LITERAL = {
    "OUI": r"[0-9A-F]{2}(?::[0-9A-F]{2}){2}(?:,[0-9A-F]{2}(?::[0-9A-F]{2}){2}){0,15}",
    "COMPANY_ID": r"0x[0-9a-fA-F]{4}",
    "UUID16": r"0x[0-9a-fA-F]{4}",
    "UUID128": r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}",
    "SSID_PREFIX": r"[a-zA-Z0-9_. -]{5,32}",
    "BLE_NAME_PREFIX": r"[a-zA-Z0-9_. -]{5,32}",
}


def require(ok, message="invalid equipment catalog"):
    if not ok:
        raise ValueError(message)


def validate(body):
    require(0 < len(body) <= LIMIT - SIG_LEN and body.endswith(b"\n"))
    require(all(b in (9, 10) or 32 <= b < 127 for b in body))
    header, *lines = body.decode("ascii").splitlines()
    require(re.fullmatch(r"GMO-EQUIPMENT-1\t[1-9][0-9]{0,8}", header) and 1 <= len(lines) <= 256)
    seen = set()
    for line in lines:
        key, category, role, kind, value, score, mode, label, source = line.split("\t")
        require(re.fullmatch(r"[a-z0-9-]{1,48}", key) and key not in seen)
        seen.add(key)
        require(any([category, role] == definition[:2] for definition in BASE.values()))
        require(re.fullmatch(r"[1-9][0-9]?", score) and int(score) <= 90 and mode in {"normal", "context"})
        if key in BASE:
            require(BASE[key][:2] == [category, role] and label == source == "-")
        else:
            require(3 <= len(label.strip()) <= 72 and 3 <= len(source.strip()) <= 160)
        if kind == key:
            require(key in BASE and len(BASE[key]) == 2 and value == "-")
        else:
            require(kind in LITERAL and re.fullmatch(LITERAL[kind], value) and value == value.strip())
        if mode == "context" or kind in {"OUI", "COMPANY_ID"}:
            require(int(score) < 50 and mode == "context")
    return int(header.split("\t")[1])


def verify(packet, authority=AUTHORITY):
    require(SIG_LEN < len(packet) <= LIMIT)
    with tempfile.TemporaryDirectory() as folder:
        sig = Path(folder) / "sig"
        sig.write_bytes(packet[:SIG_LEN])
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-keyform", "DER", "-verify", authority, "-signature", sig],
            input=packet[SIG_LEN:], capture_output=True, check=False,
        )
        require(proc.returncode == 0, "invalid equipment signature")
    return validate(packet[SIG_LEN:])


def sign(body, key, authority=AUTHORITY):
    validate(body)
    with tempfile.TemporaryDirectory() as folder:
        private = Path(folder) / "key"
        private.write_bytes(key)
        result = subprocess.run(["openssl", "dgst", "-sha256", "-sign", private], input=body,
                                stdout=subprocess.PIPE, check=True)
    packet = result.stdout + body
    verify(packet, authority)
    return packet


def advance(old, new, authority=AUTHORITY):
    version = verify(new, authority)
    if old is not None and old != new:
        require(version > verify(old, authority), "advance the edition for every change")
    return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["sign", "verify"])
    parser.add_argument("packet", type=Path)
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    if args.action == "sign":
        signer = os.environ.pop("GMO_EQUIPMENT_SIGNER").encode()
        blob = sign((ROOT / "rules.tsv").read_bytes(), signer)
        print("Edition", advance(args.prior.read_bytes() if args.prior else None, blob))
        args.packet.write_bytes(blob)
    else:
        print("Verified edition", verify(args.packet.read_bytes()))
