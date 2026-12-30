"""Re-check specific inventory sections against reviewed federal TIGER street junctions."""

import argparse
import hashlib
import html
import json
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parent
SECTIONS = {
    "tn": ("LOCATIONS OF RED LIGHT CAMERAS", "1650 Huron"),
    "hi": ("Intersection Status Approaches Enforced", " History"),
    "az": ("Intersection safety cameras are present at the following intersections:", " This program"),
}


def fingerprint(code, raw):
    if code == "ri":
        if not raw.startswith(b"%PDF"):
            raise ValueError("Expected procurement PDF")
    else:
        text = " ".join(html.unescape(re.sub("<[^>]*>", " ", raw.decode())).split())
        a, b = SECTIONS[code]
        if text.count(a) != 1 or b not in text.split(a)[1]:
            raise ValueError("Inventory replaced")
        raw = text.split(a)[1].split(b)[0].encode()
    if len(raw) < 130:
        raise ValueError("Truncated")
    return hashlib.sha256(raw).hexdigest()


def read(code, refresh):
    result = json.loads((ROOT / (code + ".json")).read_text())
    s = result["sources"][0]
    if len(result["records"]) != s["reported"]:
        raise ValueError("Reconcile inventory before adding rows")
    if refresh:
        req = urllib.request.Request(
            s["url"],
            headers={
                "User-Agent": "GMO-Maps public camera ledger (+https://github.com/1tsbryann/gmo-school-zones)"
            },
        )
        with urllib.request.urlopen(req, timeout=28) as f:
            raw = f.read(6_000_001)
        if fingerprint(code, raw) != s["inventorySHA256"]:
            raise ValueError("Manual inventory review required")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--only", choices=["us-" + code for code in (*SECTIONS, "ri")])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--refresh", action="store_true")
    a = p.parse_args()
    feeds = [
        read(code, a.refresh) for code in (*SECTIONS, "ri") if not a.only or a.only == "us-" + code
    ]
    a.out.write_text(json.dumps({k: [r for f in feeds for r in f[k]] for k in ("sources", "records")}))
