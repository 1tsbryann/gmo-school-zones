"""Track school mentions on agency program pages. Never infer endpoints or enforcement."""

import http.client
import re
from html import unescape

import collect
from common import ROOT, canonical, check, load, sha


def phrase(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def scan(raw, county):
    text = raw.decode("utf-8", "replace")
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.I | re.S)
    text = phrase(unescape(re.sub("<[^>]+>", " ", text)))
    check("school" in text and ("speed" in text or "camera" in text), "unexpected program page")
    found = set()
    for ident, name in load(ROOT / "config/program-names.json.gz")[county]:
        stem = re.sub(r" (school|center|es|ms|hs)$", "", phrase(name))
        if len(stem) >= 10 and len(stem.split()) >= 2 and (" " + stem + " ") in (" " + text + " "):
            found.add(ident)
    check(found, "program roster unavailable")
    return sorted(found)


def monitor(before, today, fetch=collect.get):
    result = {}
    for name, (county, url) in load(ROOT / "config/programs.json").items():
        old = before.get(name, {})
        if today < old.get("checked", 0) + (2 if old.get("error") else 7) and old.get("url") == url:
            result[name] = old
            continue
        try:
            sites = scan(fetch(url, limit=2 * 1024 * 1024), county)
            result[name] = dict(
                url=url,
                checked=today,
                success=today,
                sites=sites,
                hash=sha(canonical(sites)),
                missing=sorted(set(old.get("sites", [])) - set(sites)),
            )
        except (ValueError, OSError, http.client.HTTPException, KeyError) as e:
            result[name] = dict(old, url=url, checked=today, error=collect.problem(e))
    return result
