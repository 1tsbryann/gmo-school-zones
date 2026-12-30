"""Visit only reviewed public sources. Never fetch live positions, profiles or historical tracks."""
import argparse
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import date, timedelta
from pathlib import Path

from channel import APPROVED, Snapshot, check_authority, load, utc
from extract_types import ORDER, PAGE, SHA256, URL
from registry import BASE, MAX_ARCHIVE, REVIEWED, circuit, digest, fingerprint, require, scan

PRIMARY = "https://registry.faa.gov/database/ReleasableAircraft.zip"
MIRROR = "PlaneQuery/OpenAirframes"
CLIENT = "GMO-public-reference/1.0 (+https://github.com/1tsbryann/gmo-school-zones)"
HOSTS = {"api.github.com", "github.com", "www.faa.gov", "registry.faa.gov", "release-assets.githubusercontent.com"}


def host(url):
    target = urllib.parse.urlsplit(url)
    require(target.scheme == "https" and target.netloc in HOSTS, "unexpected origin")
    return target.netloc


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        start, end = host(req.full_url), host(newurl)
        require(start == end or (start, end) == ("github.com", "release-assets.githubusercontent.com"),
                "unapproved redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, limit):
    host(url)
    request = urllib.request.Request(url, headers={"User-Agent": CLIENT, "Accept-Encoding": "identity"})
    with urllib.request.build_opener(Redirect()).open(request, timeout=65) as response:
        expected = int(response.headers.get("Content-Length", "0"))
        require(response.status == 200 and 0 <= expected <= limit, "unexpected HTTP response")
        data = response.read(limit + 1)
        require(0 < len(data) <= limit and (not expected or len(data) == expected), "truncated or oversized source")
        return data


def order_check():
    current = fetch(PAGE, 1_000_000).decode("utf-8")
    require(re.search(r"<dd>\s*Active\s*</dd>", current) and f"<dd>{ORDER}</dd>" in current and
            f'href="{URL}"' in current and digest(fetch(URL, 18_000_000)) == SHA256, "order needs review")


def primary():
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(fetch("https://registry.faa.gov/robots.txt", 200_000).decode().splitlines())
    require(robots.can_fetch(CLIENT, PRIMARY), "publisher has restricted access")
    return "faa", fetch(PRIMARY, MAX_ARCHIVE)


def mirror(today):
    releases = json.loads(fetch(f"https://api.github.com/repos/{MIRROR}/releases?per_page=8", 1_500_000))
    for release in releases:
        tag = release["tag_name"]
        match = re.fullmatch("openairframes-([0-9]{4}-[0-9]{2}-[0-9]{2})-main", tag)
        if release["draft"] or release["prerelease"] or not match:
            continue
        stamp = match[1]
        if not today - timedelta(days=4) <= date.fromisoformat(stamp) <= today:
            continue
        filename = f"ReleasableAircraft_{stamp}.zip"
        url = f"https://github.com/{MIRROR}/releases/download/{tag}/{filename}"
        asset, = [item for item in release["assets"] if item["name"] == filename]
        require(asset["browser_download_url"] == url and asset["state"] == "uploaded"
                and 20_000_000 <= asset["size"] <= MAX_ARCHIVE
                and re.fullmatch("sha256:[a-f0-9]{64}", asset["digest"]), "invalid registry archive metadata")
        data = fetch(url, asset["size"])
        require(len(data) == asset["size"] and "sha256:" + digest(data) == asset["digest"], "registry digest mismatch")
        return "mirror-" + stamp, data
    raise ValueError("no current release")


def collect(previous, *, clock=time.time, check=order_check, direct=primary, backup=mirror, reader=scan):
    now = int(clock())
    today = utc(now)
    failures = []
    try:
        check()
        checked = today
    except Exception as problem:
        print("::warning::Holding the reviewed FAA order. " + type(problem).__name__)
        failures.append("type-order-retained")
        checked = previous.checked if previous else REVIEWED
    stops = set(previous.stops) if previous else set()
    old = {circuit(row) for row in previous.rows} if previous else set()
    for primary_source in (True, False):
        try:
            provider, raw = direct() if primary_source else backup(today)
            day, matches = reader(raw, today)
            require(not previous or day >= previous.registry, "registry regression")
            candidate = tuple(row for row in matches if fingerprint(row) in APPROVED and circuit(row) not in stops)
            keys = {circuit(row) for row in candidate}
            require(candidate and (len(old & keys) >= 0.9 * len(old) if previous
                                  else len(candidate) >= 0.9 * len(APPROVED)), "unexpected assignment decline")
            if provider.startswith("mirror-"):
                require(day <= date.fromisoformat(provider[7:]), "inconsistent mirror chronology")
            source, sha, registry, rows, pending = provider, digest(raw), day, candidate, len(matches) - len(candidate)
            stops |= old - keys
            break
        except Exception as problem:
            # Exceptions can contain signed asset links or raw personal data.
            print("::warning::Registry source unavailable or inconsistent. " + type(problem).__name__)
            failures.append("primary-unavailable" if primary_source else "registry-retained")
    else:
        require(previous is not None, "both sources unavailable at bootstrap")
        source, sha, registry = previous.source, previous.source_sha, previous.registry
        rows, pending = previous.rows, previous.pending
    result = Snapshot(now, checked, registry, REVIEWED, source, sha, tuple(sorted(failures)), pending,
                      rows, tuple(sorted(stops)))
    result.validate(previous, now)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--prior", type=Path)
    args = parser.parse_args()
    authority = BASE / "authority.der"
    check_authority(authority)
    snapshot = collect(load(args.prior, authority, False) if args.prior else None)
    args.candidate.write_bytes(snapshot.body())
    print(f"Collected {len(snapshot.rows)} assignments from {snapshot.source}, effective {snapshot.registry}.")
