"""Extract specifically reviewed enforcement sections from municipal HTML and police reports."""

import datetime as dt
import hashlib
import json
import re
from html.parser import HTMLParser


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def fingerprint(value):
    return sha(json.dumps(value, sort_keys=True, separators=(",", ":")).encode())


def clean(text):
    return " ".join(text.replace("\u200b", "").replace("\ufeff", "").split())


class AgencyPage(HTMLParser):
    """Retain separators for tables and lists. Ignore JavaScript, navigation and commented-out records."""

    GROUP = {"ul", "ol", "li", "tr", "td", "th", "table"}
    IGNORE = {"script", "style", "nav", "noscript", "template", "svg", "footer", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.contents = []
        self.ignored = []

    def handle_starttag(self, tag, attrs):
        if tag in self.IGNORE:
            self.ignored.append(tag)
        elif not self.ignored:
            attributes = dict(attrs)
            style = re.sub(r"\s+", "", attributes.get("style") or "").lower()
            if (
                tag in {"s", "strike", "del"}
                or (tag in self.GROUP | {"p", "span", "a"} and "hidden" in attributes)
                or (
                    tag in self.GROUP | {"p", "span", "a"}
                    and any(
                        rule in style for rule in ("line-through", "display:none", "visibility:hidden")
                    )
                )
            ):
                self.contents.append(" <suppressed> ")
            if tag in self.GROUP:
                self.contents.append(" <" + tag + "> ")
            elif tag in {
                "br",
                "p",
                "div",
                "section",
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
                "caption",
                "strong",
            }:
                self.contents.append(" ")

    def handle_endtag(self, tag):
        if self.ignored:
            if self.ignored[-1] == tag:
                self.ignored.pop()
        elif tag in self.GROUP:
            self.contents.append(" </" + tag + "> ")
        elif tag in {"p", "div", "section", "h1", "h2", "h3", "h4", "h5", "h6", "caption", "strong"}:
            self.contents.append(" ")

    def handle_data(self, text):
        if not self.ignored:
            self.contents.append(text.replace("<", "‹").replace(">", "›"))

    @classmethod
    def parse(cls, raw):
        page = cls()
        page.feed(raw.decode("utf-8-sig"))
        page.close()
        require(not page.ignored, "incomplete HTML")
        return clean("".join(page.contents))


HEADING = {"N": 0, "E": 90, "S": 180, "W": 270}
COMPASS = r"(?:[NSEW]/?B|(?:North|South|East|West)bound)"
BLOCKED = re.compile(
    r"\b(?:test|removed|warning|planned|pending|offline|inactive|retired|deactivated|construction|suspended|proposed|scheduled|future|speed|no turn|turn only|right turn|left turn|offramp|ramp|overpass|underpass|bridge)\b",
    re.I,
)
COUNTS = dict(
    zip("zero one two three four five six seven eight nine ten eleven twelve".split(), range(13))
)


def extract_table(section, policy):
    require(section.count("<table>") == section.count("</table>") == 1, "table set changed")
    body = section.split("<table>")[1].split("</table>")[0]
    rows = re.findall(r"<tr> (.*?) </tr>", body)
    require(len(rows) == body.count("<tr>") == body.count("</tr>") and rows, "row structure changed")
    for i, row in enumerate(rows):
        cells = re.findall(r"<(td|th)> ([^<>]*) </\1>", row)
        require(
            len(cells) == len(policy["headers"]) == row.count("<td>") + row.count("<th>"),
            "wrong column count",
        )
        values = [s.strip() for _, s in cells]
        if not i:
            require(values == policy["headers"], "column headings changed")
            continue
        name, course, *state = values
        if state:
            require(state[0] in policy["statuses"], "unknown camera status")
        yield name, course, policy["statuses"][state[0]] if state else "confirmed"


def extract_list(section, policy, today):
    require(
        section.count("<ul>") == section.count("</ul>") == policy.get("lists", 1), "list count changed"
    )
    entries = re.findall(r"<li> ([^<>]+?) </li>", section)
    require(len(entries) == section.count("<li>") == section.count("</li>"), "incomplete list")
    for item in entries:
        heading = None
        status = "confirmed"
        if policy.get("activationDelay"):
            m = re.fullmatch(r"(.+) \(Cameras Activated ([A-Za-z]+ [0-9]{1,2}, [0-9]{4})\)", item)
            require(m, "activation date required")
            item, date = m.groups()
            start = dt.datetime.strptime(date, "%B %d, %Y").date()
            if (today - start).days < policy["activationDelay"]:
                status = "pending"
        if policy.get("parenHeading"):
            m = re.fullmatch(r"(.+) \(((?:North|South|East|West) Bound)\)", item, re.I)
            require(m, "signed approach required")
            item, heading = m.groups()
            heading = heading.replace(" ", "")
        if policy.get("tail"):
            m = re.fullmatch(r"(.+) (" + COMPASS + ")", item, re.I)
            require(m, "missing approach")
            item, heading = m.groups()
        if policy.get("prefix"):
            m = re.fullmatch("(" + COMPASS + r") (.+)", item, re.I)
            if m:
                heading, item = m.groups()
        yield item, heading, status


def extract_pairs(section, policy):
    """Agency prose with an explicit, even sequence of consecutive road pairs."""
    require(policy.get("pinned") and policy.get("effective"), "review required for narrative")
    roads = section.strip().split(policy["separator"])
    require(len(roads) % 2 == 0 and all(roads), "incomplete intersection")
    cleaned = []
    for name in roads:
        name = re.sub(r" \(Route [0-9]+\)$", "", name)
        name = re.sub(r"\b(Streets|Avenues|Roads|Boulevards)$", lambda m: m[0][:-1], name)
        cleaned.append(name)
    for left, right in zip(cleaned[::2], cleaned[1::2]):
        yield left + policy["separator"] + right, None, "confirmed"


def read_roster(raw, policy, today, context_raw=None):
    if policy.get("pdf"):
        if __package__:
            from .reports import READERS, page_text
        else:
            from reports import READERS, page_text

        require(context_raw, "current agency page required")
        page = page_text(raw, policy, context_raw) + " <end-of-report-page>"
    else:
        page = AgencyPage.parse(raw)
    require(policy["required"].casefold() in page.casefold(), "missing red light authority")
    start, end = policy["start"], policy["stop"]
    matches = [m.end() for m in re.finditer(re.escape(start), page)]
    # The same words can also be a later FAQ title. Only one section may satisfy both boundaries.
    matches = [i for i in matches if end in page[i:]]
    require(len(matches) == 1, "missing or ambiguous section")
    section = page[matches[0] :].split(end, 1)[0]
    require(50 < len(section) < 85000, "invalid enforcement section length")
    require("<suppressed>" not in section, "hidden or deleted item requires review")
    context = page[max(0, matches[0] - 320) : matches[0]] + re.sub(
        r"<(?:table|li)> .*? </(?:table|li)>", "", section
    )
    if policy.get("speedNotice"):
        notice = policy["speedNotice"]
        require(context.count(notice) == 1, "review speed-only notice")
        context = context.replace(notice, "")
    require(
        not re.search(
            r"\b(?:deactivated|retired|no longer|removed|suspended|stopped|inactive|terminated|paused|discontinued|disabled|pending|planned|proposed)\b",
            context,
            re.I,
        ),
        "agency status requires review",
    )
    info = {}
    if "updated" in policy:
        dates = re.findall(policy["updated"], page)
        require(len(dates) == 1, "missing or ambiguous publication date")
        date = dt.datetime.strptime(dates[0], "%B %d, %Y").date()
        require(0 <= (today - date).days <= 120, "source publication stale or in future")
        info["inventoryDate"] = date.isoformat()
    if "publishedAsOf" in policy:
        require(
            "updated as of " + policy["publishedAsOf"] in page,
            "manual recheck of dated source required",
        )
        info["asOf"] = policy["publishedAsOf"]
    if "effective" in policy:
        require(
            policy["effective"] <= today.isoformat() <= policy["staticUntil"],
            "dated source requires review",
        )
    if policy.get("pdf"):
        entries = READERS[policy["pdf"]](section, policy)
    elif policy.get("roadPairs"):
        entries = extract_pairs(section, policy)
    elif "headers" in policy:
        entries = extract_table(section, policy)
    else:
        entries = extract_list(section, policy, today)
    rows = []
    for label, code, status in entries:
        require(
            3 <= len(label) <= 135 and label.isprintable() and not re.search("[<>‹›]", label),
            "invalid location text",
        )
        if code is not None:
            require(re.fullmatch(COMPASS, code, re.I), "unknown direction")
        left_right = re.split(policy["separator"], label, flags=re.I)
        require(len(left_right) == 2 and all(x.strip() for x in left_right), "unclear road pair")
        a, b = [x.strip() for x in left_right]
        if status == "confirmed" and (
            BLOCKED.search(label)
            or re.search(
                r"[()/;@&?:]|\b(?:and|at|to|near|between|from|only|except|northbound|southbound|eastbound|westbound|[NSEW]B)\b",
                a + " " + b,
                re.I,
            )
        ):
            status = "held"
        rows.append((a, b, HEADING[code[0].upper()] if code else None, status))
    require(policy["minimum"] <= len(rows) <= 250, "truncated or oversized roster")
    if "count" in policy:
        sizes = re.findall(policy["count"], page, re.I)
        require(len(sizes) == 1, "missing or ambiguous published count")
        n = sizes[0].lower()
        require((int(n) if n.isdigit() else COUNTS.get(n)) == len(rows), "published count mismatch")
    info["receipt"] = fingerprint(sorted(rows, key=repr))
    if policy.get("pinned"):
        require(policy["pinned"] == info["receipt"], "dated roster changed")
    return rows, info
