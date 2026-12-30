"""Public-agency discovery checks. These classifications cannot create camera records."""

import re
from html.parser import HTMLParser


class _Visible(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0
        self.entries = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript", "svg", "nav", "head", "footer"):
            self.skip += 1
        if not self.skip and tag in ("li", "tr"):
            self.entries += 1

    def handle_endtag(self, tag):
        if self.skip and tag in (
            "script",
            "style",
            "template",
            "noscript",
            "svg",
            "nav",
            "head",
            "footer",
        ):
            self.skip -= 1

    def handle_data(self, text):
        if not self.skip:
            self.parts.append(text)


def page_signals(body):
    """Retain structural and content flags only. Never return page text or any actual address."""
    parser = _Visible()
    parser.feed(body[:3_000_000].decode("utf-8", "replace"))
    text = " ".join(" ".join(parser.parts).lower().split())
    return dict(
        red=bool(re.search(r"\bred[ -]?light(?:s|ing)?\b", text)),
        payment=bool(re.search(r"\b(?:pay(?:ing|ments?)?|fine|appeal|contest)\b", text)),
        locations=bool(
            re.search(
                r"\b(?:intersections|camera locations|installed at|monitored approaches|enforcement locations|where are the cameras)\b",
                text,
            )
        ),
        road=bool(
            re.search(
                r"\b(?:avenue|street|boulevard|parkway|highway|drive|road|northbound|eastbound|southbound|westbound)\b",
                text,
            )
        ),
        table=parser.entries >= 2,
        inactive=bool(
            re.search(
                r"\b(?:no longer|decommissioned|retired|discontinued|program ended|suspended|deactivated)\b",
                text,
            )
        ),
    )


def government_checks(discovery, sources):
    from discover import rank

    approved = {s["url"].rstrip("/") for s in sources}
    checks = {}
    civic = discovery.get("civic", {})
    for host, (state, _) in civic.get("owners", {}).items():
        result = civic["checks"][host]
        for url, last in result.get("links", {}).items():
            if result.get("categories", {}).get(url, rank(url)) != "inventory":
                continue
            flags = result.get("signals", {}).get(url, {})
            if url.rstrip("/") in approved:
                status, reason = "known", "URL already registered. See the source status and expiry."
            elif result.get("error") or last != result.get("checked"):
                status, reason = "unavailable", "Previous page could not be reconfirmed on this check."
            elif not flags:
                status, reason = "deferred", "Page content has not been inspected successfully."
            elif flags.get("inactive"):
                status, reason = "stale", "Page mentions a change in operations. Verify effective dates."
            elif (
                flags.get("red") and flags.get("locations") and flags.get("road") and flags.get("table")
            ):
                status, reason = (
                    "roster",
                    "Government list with location and road indicators. Confirm status, rights and junctions.",
                )
            elif flags.get("payment") and not flags.get("locations"):
                status, reason = "secondary", "Payment or appeal page without a clear installation list."
            else:
                status, reason = "page", "Agency page needs review for a roster or linked documents."
            checks[url] = dict(
                state=state,
                status=status,
                reason=reason,
                checked=result.get("checked", last),
                next=result.get("next"),
                publisher="government domain",
                rights="not assessed",
            )
    return checks


def collect(discovery, sources, previous, today, checker=None, records=None):
    # Advisory evaluation is isolated from accepted source data and its failure
    # must not stop the regular signed publication.
    from copy import deepcopy

    try:
        if checker is None:
            from catalog_screen import collect as checker
        extra = {}
        if records:
            from redline import reconcile

            reference = {}
            for state, _, r, *_ in reconcile(dict(sources=sources, records=records), today)[0]:
                reference.setdefault(state, []).append(dict(lat=r["lat"], lon=r["lon"]))
            extra["reference"] = reference
        summary = checker(deepcopy(discovery), deepcopy(sources), deepcopy(previous), today, **extra)
        if not isinstance(summary.get("checks"), dict):
            raise ValueError("inventory result")
    except Exception as exc:
        print("::warning::Inventory screening retained", type(exc).__name__)
        summary = dict(previous, attempted=0, error=type(exc).__name__)
    # These page checks are derived from the latest permitted civic visits.
    checks = (
        {k: v for k, v in summary["checks"].items() if v.get("publisher") != "government domain"}
        if summary.get("checks")
        else {}
    )
    try:
        checks.update(government_checks(discovery, sources))
    except (KeyError, ValueError, TypeError):
        summary["error"] = "incomplete government results"
    return dict(summary, checks=checks)
