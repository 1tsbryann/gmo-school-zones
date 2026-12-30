"""A single signed, bounded snapshot. No executable content or remote URLs for clients to follow."""
import argparse
import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, UTC, timedelta
from pathlib import Path

from extract_types import LABEL, ORDER, SHA256, URL
from registry import (BASE, AGENCIES, MODELS, TYPES, REVIEWED, circuit, digest, fingerprint,
                      require, unique, validate)

LIMIT = 240_000
SIGNATURE = 384
TRUST = "de35ec5b16f9bedfc22f94fb793f69b28114e7a4cac86207244752fbd6563aca"
HEX = re.compile("[0-9a-f]{64}")
REASONS = {"primary-unavailable", "registry-retained", "type-order-retained"}
APPROVED = frozenset((BASE / "approved.sha256").read_text(encoding="ascii").splitlines())
require(200 <= len(APPROVED) <= 800 and all(HEX.fullmatch(key) for key in APPROVED), "invalid review file")
require(2000 <= len(TYPES) <= 3500 and all(re.fullmatch("[A-Z0-9]{2,5}", code) and
        cls in {"F", "H", "A", "S", "G", "P"} and (example == "-" or LABEL.fullmatch(example))
        for code, (cls, example) in TYPES.items()), "invalid type table")


def utc(seconds):
    return datetime.fromtimestamp(seconds, UTC).date()


def check_authority(path):
    require(digest(path.read_bytes()) == TRUST, "unexpected trust anchor")


def verify(data, authority):
    require(SIGNATURE < len(data) <= LIMIT, "invalid package length")
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / "sig"
        sig.write_bytes(data[:SIGNATURE])
        result = subprocess.run(["openssl", "dgst", "-sha256", "-keyform", "DER", "-verify",
                                 str(authority), "-signature", str(sig)], input=data[SIGNATURE:],
                                capture_output=True, timeout=10)
        require(result.returncode == 0, "reference signature failed")
    return data[SIGNATURE:]


def sign(body, key):
    require(bool(key) and SIGNATURE + len(body) <= LIMIT, "missing signer or oversized package")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "signer"
        with path.open("xb") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(key.encode("ascii"))
        signature = subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(path)],
                                   input=body, check=True, capture_output=True, timeout=10).stdout
    require(len(signature) == SIGNATURE, "unexpected signer")
    return signature + body


@dataclass(frozen=True)
class Snapshot:
    edition: int
    checked: date
    registry: date
    reviewed: date
    source: str
    source_sha: str
    failures: tuple
    pending: int
    rows: tuple
    stops: tuple

    def body(self):
        header = ("GMO-AIR-1", str(self.edition), self.checked.isoformat(), self.registry.isoformat(),
                  self.reviewed.isoformat(), self.source, self.source_sha, ",".join(self.failures) or "-",
                  str(self.pending), ORDER)
        items = [header]
        items.extend(("T", key, *fields) for key, fields in sorted(TYPES.items()))
        items.extend(("A", key, *fields[:4]) for key, fields in sorted(AGENCIES.items()))
        for address, tail, agency, model, issued, expires in self.rows:
            maker, suffix, _, _, code = MODELS[model]
            items.append(("R", address, tail, agency, model, issued, expires, code, maker + " " + suffix))
        items.extend(("W", key) for key in self.stops)
        return "".join("\t".join(fields) + "\n" for fields in items).encode("ascii")

    def validate(self, previous=None, now=None):
        now = now or int(time.time())
        day = utc(self.edition)
        require(0 < self.edition <= now + 300 and self.reviewed == REVIEWED
                and max(self.checked, self.registry, self.reviewed) <= day, "invalid edition or dates")
        require(self.source == "faa" or
                (self.source.startswith("mirror-") and self.registry <= date.fromisoformat(self.source[7:]) <= day),
                "unexpected registry source")
        require(HEX.fullmatch(self.source_sha) and 0 <= self.pending <= 10_000
                and set(self.failures) <= REASONS and tuple(sorted(set(self.failures))) == self.failures,
                "invalid source facts")
        require(0 < len(self.rows) <= 800 and list(self.rows) == unique(self.rows)
                and len(self.stops) <= 2000 and tuple(sorted(set(self.stops))) == self.stops
                and all(HEX.fullmatch(key) for key in self.stops), "duplicate, empty or oversize assignments")
        for row in self.rows:
            validate(row, self.registry)
            require(fingerprint(row) in APPROVED and circuit(row) not in self.stops, "unreviewed or retired")
        if "registry-retained" not in self.failures:
            require((day - self.registry).days <= 5, "stale registry claimed fresh")
        if "type-order-retained" not in self.failures:
            require(self.checked == day, "type check date mismatch")
        if previous is not None:
            require(0 <= now - self.edition <= 3600 and self.edition > previous.edition
                    and self.checked >= previous.checked and self.registry >= previous.registry
                    and self.reviewed >= previous.reviewed, "rollback or stale candidate")
            old = {circuit(row) for row in previous.rows}
            new = {circuit(row) for row in self.rows}
            require(set(self.stops) == set(previous.stops) | (old - new)
                    and len(old & new) >= 0.9 * len(old), "mass withdrawal or missing retirement")
            if "registry-retained" in self.failures:
                require((self.rows, self.registry, self.source_sha, self.source, self.pending) ==
                        (previous.rows, previous.registry, previous.source_sha, previous.source,
                         previous.pending), "retention changed prior evidence")
            if "type-order-retained" in self.failures:
                require(self.checked == previous.checked, "retention changed type freshness")
        require(SIGNATURE + len(self.body()) <= LIMIT, "feed too large")

    def status(self, package):
        by_region = Counter(AGENCIES[row[2]][0] for row in self.rows)
        day = utc(self.edition)
        agency_limit = self.reviewed + timedelta(days=180)
        registry_limit = self.registry + timedelta(days=30)
        type_limit = self.checked + timedelta(days=365)
        expirations = [min(agency_limit, registry_limit, date.fromisoformat(row[5])) for row in self.rows]
        active = sum(expiry > day for expiry in expirations)
        src = ("https://registry.faa.gov/database/ReleasableAircraft.zip" if self.source == "faa" else
               "https://github.com/PlaneQuery/OpenAirframes/releases/tag/openairframes-" + self.source[7:] + "-main")
        return dict(schema=1, edition=self.edition, issued=day.isoformat(), typeChecked=self.checked.isoformat(),
                    registryDate=self.registry.isoformat(), agencyReviewed=self.reviewed.isoformat(),
                    nextExpiry=min(expirations + [type_limit]).isoformat(), typeExpiry=type_limit.isoformat(),
                    agencyExpiry=agency_limit.isoformat(), registryExpiry=registry_limit.isoformat(),
                    typeCodes=len(TYPES), modelLabels=sum(row[1] != "-" for row in TYPES.values()),
                    agencies=len({row[2] for row in self.rows}), registrations=len(self.rows),
                    activeAtIssue=active, pendingReview=self.pending, retired=len(self.stops),
                    byRegion=dict(sorted(by_region.items())), states=len(set(by_region) - {"PR"}),
                    territories=int("PR" in by_region), failures=list(self.failures),
                    registrySource=self.source.split("-")[0], registryUrl=src, registrySha256=self.source_sha,
                    typeSource="FAA " + ORDER, typeUrl=URL, typeSha256=SHA256, sha256=digest(package),
                    bytes=len(package))


def parse(body, exact=True):
    require(0 < len(body) <= LIMIT - SIGNATURE, "invalid payload size")
    lines = body.decode("ascii").splitlines()
    title, revision, check, registry, review, source, sha, failures, pending, _ = lines[0].split("\t")
    require(title == "GMO-AIR-1", "wrong channel")
    data = Snapshot(int(revision), date.fromisoformat(check), date.fromisoformat(registry),
                    date.fromisoformat(review), source, sha, () if failures == "-" else tuple(failures.split(",")),
                    int(pending), tuple(tuple(line.split("\t")[1:7]) for line in lines[1:] if line.startswith("R\t")),
                    tuple(line[2:] for line in lines[1:] if line.startswith("W\t")))
    if exact:
        require(data.body() == body, "payload not canonical or altered outside reviewed scope")
    return data


def load(directory, authority, exact=True):
    path = directory / "aircraft.gma"
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= LIMIT, "missing or invalid package")
    package = path.read_bytes()
    data = parse(verify(package, authority), exact)
    if exact:
        data.validate()
        require(json.loads((directory / "status.json").read_text(encoding="ascii")) == data.status(package),
                "status does not match signed package")
    return data


def publish(directory, body, previous, authority, key):
    candidate = parse(body)
    candidate.validate(previous)
    if previous is None:
        require("registry-retained" not in candidate.failures and len(candidate.rows) >= len(APPROVED) * 0.9
                and not candidate.stops and 0 <= time.time() - candidate.edition <= 3600, "incomplete first edition")
    signed = sign(body, key)
    verify(signed, authority)
    status = candidate.status(signed)
    directory.mkdir(exist_ok=False)
    (directory / "aircraft.gma").write_bytes(signed)
    (directory / "status.json").write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="ascii")
    load(directory, authority)
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--prior", type=Path)
    parser.add_argument("--restore", action="store_true")
    args = parser.parse_args()
    authority = BASE / "authority.der"
    check_authority(authority)
    if args.candidate:
        previous = load(args.prior, authority, False) if args.prior else None
        key = os.environ.pop("GMO_AVIATION_SIGNER", "")
        publish(args.directory, args.candidate.read_bytes(), previous, authority, key)
    result = load(args.directory, authority, not args.restore)
    print(f"Verified aircraft edition {result.edition}, {len(result.rows)} registry assignments.")
    if result.failures:
        print("::warning::Source limitations " + ", ".join(result.failures))
