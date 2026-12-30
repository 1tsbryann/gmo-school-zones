"""Minimal FAA government-association extraction. Raw records never leave memory."""
import csv
import hashlib
import io
import re
import sys
import zipfile
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
REVIEWED = date(2026, 12, 30)
NORMALIZE = re.compile("[^A-Z0-9]")
IDENTIFIER = re.compile("[a-f0-9]{6}")
N_NUMBER = re.compile("N[1-9][0-9]{0,4}[A-HJ-NP-Z]{0,2}")
MAX_ARCHIVE = 100_000_000
MASTER = ("N-NUMBER", "TYPE REGISTRANT", "NAME", "STATE", "COUNTRY", "MFR MDL CODE", "TYPE AIRCRAFT",
          "STATUS CODE", "MODE S CODE", "MODE S CODE HEX", "CERT ISSUE DATE", "EXPIRATION DATE")
REFERENCE = ("CODE", "MFR", "MODEL", "TYPE-ACFT", "NO-SEATS")


def require(test, message):
    if not test:
        raise ValueError(message)


def table(filename, width):
    rows = {}
    for line in (BASE / filename).read_text(encoding="ascii").splitlines():
        key, *fields = line.split("\t")
        require(key and key not in rows and len(fields) == width - 1, "duplicate key or invalid columns")
        rows[key] = tuple(fields)
    return rows


TYPES = table("types.tsv", 3)
AGENCIES = table("agencies.tsv", 6)
MODELS = table("models.tsv", 6)
ALIASES = {}
for key, (state, role, label, url, aliases) in AGENCIES.items():
    require(key.startswith(state + "-") and re.fullmatch("[A-Z]{2}-[A-Z]{1,20}", key)
            and role in ("L", "P") and 5 <= len(label) <= 90 and url.startswith("https://")
            and len(url) <= 300 and " " not in url, "invalid agency")
    for name in [label] + (aliases.split("|") if aliases != "-" else []):
        lookup = (state, NORMALIZE.sub("", name.upper()))
        require(lookup not in ALIASES, "ambiguous government entity")
        ALIASES[lookup] = key

for maker, model, category, seats, code in MODELS.values():
    require(category in ("4", "5", "6") and 2 <= int(seats) <= 100
            and TYPES[code][0] == ("H" if category == "6" else "F")
            and re.fullmatch(r"[A-Z0-9 .+/-]{3,64}", maker + " " + model), "invalid model")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(row):
    return digest(("\t".join(row)).encode("ascii"))


def circuit(row):
    # Permanent withdrawal of this identifier pair blocks fallback to older catalogs.
    return fingerprint(row[:2])


def validate(row, day):
    address, registration, agency, model, issued, expires = row
    require(IDENTIFIER.fullmatch(address) and 0xa00001 <= int(address, 16) <= 0xadf7c7
            and len(registration) <= 6 and N_NUMBER.fullmatch(registration)
            and agency in AGENCIES and model in MODELS
            and date.fromisoformat(issued) <= day < date.fromisoformat(expires), "invalid assignment")


def records(archive, name, expected, limit):
    entry = archive.getinfo(name)
    require(0 < entry.file_size <= limit and not entry.flag_bits & 1, "invalid ZIP member")
    with archive.open(entry) as binary:
        reader = csv.reader(io.TextIOWrapper(binary, encoding="utf-8-sig", errors="replace", newline=""))
        header = next(reader)
        require(all(header.count(field) == 1 for field in expected), "unexpected source schema")
        ix = [header.index(field) for field in expected]
        for row in reader:
            require(len(row) == len(header), "unexpected source row width")
            yield tuple(row[index].strip() for index in ix)


def identify(record, references, day):
    tail, owner, name, state, country, model, category, status, octal, address, issued, expires = record
    if owner != "5" or status != "V" or country != ("RQ" if state == "PR" else "US") or category not in ("4", "5", "6"):
        return None
    if not re.fullmatch(r"[A-Z0-9 '.-]+", name):
        return None
    agency = ALIASES.get((state, NORMALIZE.sub("", name)))
    if agency is None or model not in references or category != MODELS[model][2]:
        return None
    if not re.fullmatch("[0-7]{8}", octal) or f"{int(octal, 8):06x}" != address.lower():
        return None
    try:
        result = (address.lower(), "N" + tail, agency, model, date.fromisoformat(issued).isoformat(),
                  date.fromisoformat(expires).isoformat())
        validate(result, day)
        return result
    except ValueError:
        return None


def unique(candidates):
    address = Counter(row[0] for row in candidates)
    registration = Counter(row[1] for row in candidates)
    return sorted(row for row in candidates if address[row[0]] == 1 and registration[row[1]] == 1)


def scan(data, today):
    require(len(data) <= MAX_ARCHIVE, "oversized source")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = [name.lower() for name in archive.namelist()]
        require(len(names) == len(set(names)) and len(names) <= 50, "ambiguous archive")
        day = date(*archive.getinfo("MASTER.txt").date_time[:3])
        ref_day = date(*archive.getinfo("ACFTREF.txt").date_time[:3])
        require(today - timedelta(days=5) <= day <= today and abs((day - ref_day).days) <= 1,
                "stale registry or mismatched reference")
        refs = set()
        for number, (key, *fields) in enumerate(records(archive, "ACFTREF.txt", REFERENCE, 32_000_000), 1):
            if key in MODELS:
                require(key not in refs and tuple(fields) == MODELS[key][:4], "reference model changed")
                refs.add(key)
        require(number >= 60_000 and len(refs) >= len(MODELS) * 0.9, "incomplete model reference")
        rows = []
        # Count collisions across the complete registry. Only one-way hashes of agency
        # candidates are enrolled. No other registrants' records are saved or logged.
        addresses, registrations = Counter(), Counter()
        for number, record in enumerate(records(archive, "MASTER.txt", MASTER, 285_000_000), 1):
            addresses[record[9].lower()] += 1
            registrations["N" + record[0]] += 1
            if result := identify(record, refs, day):
                rows.append(result)
        require(number >= 250_000, "incomplete registry")
        return day, sorted(row for row in rows if addresses[row[0]] == registrations[row[1]] == 1)


if __name__ == "__main__":
    # Manual review only. The scheduled pipeline cannot enroll new identities.
    # Two independent observation dates must agree on every field including issue and expiry.
    first, second = (scan(Path(path).read_bytes(), date.fromisoformat(asof))
                     for path, asof in ((sys.argv[1], sys.argv[2]), (sys.argv[3], sys.argv[4])))
    require((second[0] - first[0]).days >= 14, "insufficient separation")
    for value in sorted(fingerprint(row) for row in set(first[1]).intersection(second[1])):
        print(value)
