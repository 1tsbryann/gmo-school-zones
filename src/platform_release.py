"""GitHub release transactions. A draft is unpublished until its bytes round-trip."""

import argparse
import datetime as dt
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from common import PROJECT, ROOT, canonical, check, save
from metrics import dashboard
from release import pull, tag, verify_bundle


def gh(*args, data=None):
    result = subprocess.run(["gh", *args], input=data, capture_output=True, check=False, timeout=300)
    if result.returncode:
        raise RuntimeError("GitHub request failed in " + args[0] + " operation")
    return result.stdout


def api(route):
    return json.loads(gh("api", "repos/" + PROJECT + "/" + route))


def release_inventory(rows):
    public, drafts = {}, {}
    for item in rows:
        name = item["tag_name"]
        match = re.fullmatch("db-([1-9][0-9]{1,9})", name)
        check(match and not item["prerelease"], "unexpected tag in data repository")
        number = int(match[1])
        check(
            name == tag(number) and number not in public and number not in drafts, "duplicate release"
        )
        if item["draft"]:
            drafts[number] = item
        else:
            check(item.get("immutable") is True, "release immutability is required")
            public[number] = item
    return public, drafts


class GitHub:
    def list(self):
        page = api("releases?per_page=100")
        return release_inventory(page)

    def latest(self):
        return api("releases/latest")["tag_name"]

    def draft(self, state, exists):
        name = tag(state["revision"])
        title = "US school roads · " + name
        notes = (
            "Offline school road data with signed regional downloads and coverage statistics. "
            "Read NOTICE.md before reuse. Presence does not imply a currently active limit.\n\n"
            "Coverage and source health at https://1tsbryann.github.io/gmo-school-zones/"
        )
        if exists:
            check(
                exists["draft"] and exists["name"] == title,
                "unrecognized draft, inspect before resuming",
            )
            gh(
                "release",
                "edit",
                name,
                "--draft=true",
                "--target",
                state["commit"],
                "--title",
                title,
                "--notes",
                notes,
            )
        else:
            gh(
                "release",
                "create",
                name,
                "--draft",
                "--target",
                state["commit"],
                "--title",
                title,
                "--notes",
                notes,
            )

    def upload(self, name, folder):
        gh("release", "upload", name, *map(str, sorted(folder.iterdir())), "--clobber")

    def download(self, name, dest):
        gh("release", "download", name, "--dir", str(dest))

    def promote(self, name):
        gh("release", "edit", name, "--draft=false", "--latest")


def current(hub):
    public, drafts = hub.list()
    number = max(public, default=None)
    if number is not None:
        check(hub.latest() == tag(number), "latest pointer disagrees with history")
    return number, public, drafts


def publish(bundle, commit, hub, verify=verify_bundle):
    state = verify(bundle)
    check(commit == state["commit"], "wrong source revision")
    version = state["revision"]
    latest, public, drafts = current(hub)
    if version in public:
        check(version == latest, "rollback attempt")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "published"
            hub.download(tag(version), folder)
            check(verify(folder) == state, "published revision differs")
        return "already published"
    check(state["prior"] == latest and version > (latest or 0), "publication raced a newer edition")
    name = tag(version)
    # A draft left by an interrupted job is safe to resume. A public tag is never overwritten.
    hub.draft(state, drafts.get(version))
    hub.upload(name, bundle)
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "receipt"
        hub.download(name, dest)
        check(verify(dest) == state, "draft read-back failed")
    head, _, pending = current(hub)
    check(head == latest and version in pending, "draft no longer current")
    hub.promote(name)
    return "published"


def download_current(dest, optional=False):
    version, releases, _ = current(GitHub())
    if version is None:
        check(optional, "no published database")
        # Fail closed on total history loss even if an API unexpectedly returns an empty list.
        check(not api("tags?per_page=1"), "missing release history")
        return None, None
    # Newly public assets can take a little while to reach download hosts.
    for step in range(4):
        try:
            value = pull(dest, version)
            check(releases[version]["target_commitish"] == value["commit"], "release target mismatch")
            return value, releases[version]["published_at"]
        except (OSError, http.client.HTTPException):
            if step == 3:
                raise RuntimeError("public release downloads unavailable") from None
            time.sleep(5 * 2**step)


def publish_status(doc):
    """A meaningful audit entry, independent from the immutable release signed state."""
    entry = {
        "utc": doc["checked"],
        "revision": doc["revision"],
        "run": doc["run"],
        "commit": doc["commit"],
        "failed": doc["errors"],
        "coverage": doc["coverage"]["US"],
        "feeds": doc["sources"],
    }
    route = "repos/" + PROJECT + "/contents/status.json"
    import base64

    info = api("contents/status.json?ref=health")
    payload = {
        "branch": "health",
        "sha": info["sha"],
        "message": "Record collection and recovery checks for " + doc["checked"],
        "content": base64.b64encode(canonical(entry) + b"\n").decode("ascii"),
    }
    gh("api", "--method", "PUT", route, "--input", "-", data=canonical(payload))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["restore", "publish", "pages"])
    a = p.parse_args()
    check(
        os.environ["GITHUB_REPOSITORY"] == PROJECT and os.environ["GITHUB_REF"] == "refs/heads/main",
        "wrong publication context",
    )
    if a.action == "restore":
        state, _ = download_current(Path("build/prior"), True)
        if state:
            save("build/previous.json.gz", state)
        print("Prior", state and state["revision"])
    elif a.action == "publish":
        check(api("commits/main")["sha"] == os.environ["GITHUB_SHA"], "main advanced")
        print(publish(Path("dist"), os.environ["GITHUB_SHA"], GitHub()))
    else:
        value, instant = download_current(Path("build/actual"))
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        doc = dashboard(value, instant, stamp, os.environ["GITHUB_RUN_ID"])
        target = Path("build/dashboard")
        shutil.copytree(ROOT / "public", target)
        save(target / "report.json", doc)
        print("Verified public edition", doc["revision"], "failed checks", doc["errors"])
        publish_status(doc)


if __name__ == "__main__":
    main()
