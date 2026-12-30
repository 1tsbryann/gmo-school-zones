"""Describe explicit flags in mixed enforcement tables for discovery only.

No row here authorizes a warning, establishes travel direction, or withdraws
another source. Inactive means the publisher marked this listing inactive.
It says nothing about past camera type or operation.
"""

import re
from html.parser import HTMLParser

import document_text as text

HEADERS = {
    "location": {"camera location", "safety camera location", "location", "intersection"},
    "red": {"red light enforcement", "red light camera", "red light camera enforcement"},
    "active": {"currently active", "active", "camera active"},
    "speed": {"speed enforcement", "speed camera", "speed camera enforcement"},
    "school": {"school zone enforcement", "school zone camera", "school speed enforcement"},
}


def _classify(cells, cols):
    flags = {k: cells[i].casefold() for k, i in cols.items() if k != "location"}
    if set(flags.values()) - {"yes", "no", ""}:
        return None
    red, active = flags["red"], flags["active"]
    alternate = any(flags.get(k) == "yes" for k in ("school", "speed"))
    if red == "yes":
        if active == "yes":
            # An adjacent restriction, change notice or removal date can
            # contradict the positive checkbox. Keep it out of active leads.
            for i, note in enumerate(cells):
                if i not in cols.values() and note.casefold() not in ("yes", "no", ""):
                    if text._reason(note) or text._DATE.search(note):
                        return "conflicting"
        return {"yes": "active-listed", "no": "inactive-listed"}.get(active)
    if alternate or red == "no":
        return "other-camera"
    if active == "no":
        return "inactive-listed"
    return None


def _entries(rows):
    if len(rows) < 2:
        return
    head = [re.sub(r"[-\s]+", " ", c.casefold()).rstrip("?") for c in rows[0]]
    cols = {}
    for i, label in enumerate(head):
        for key, options in HEADERS.items():
            if label in options:
                if key in cols:
                    return
                cols[key] = i
    if not {"location", "red", "active"} <= cols.keys():
        return
    if any(len(row) != len(head) for row in rows):
        return
    for row in rows[1:]:
        location = text._clean(row[cols["location"]])
        if not location or len(location) > 240 or text._reason(location):
            continue
        pairs = list(text._pair(location, True))
        if len(pairs) != 1 or pairs[0][2]:
            continue
        first, second, _ = pairs[0]
        if first.casefold() != second.casefold():
            yield first, second, _classify(row, cols)


class _Tables(HTMLParser):
    """Only consume closed rectangular tables. Keep blank cells in their actual columns."""

    def __init__(self):
        super().__init__()
        self.skip = None
        self.depth = self.nested = 0
        self.entries = []
        self.rows = self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if self.skip:
            self.depth += tag == self.skip
            return
        props = dict(attrs)
        style = "".join((props.get("style") or "").lower().split())
        if (
            tag in text._Visible.ignore
            or "hidden" in props
            or props.get("aria-hidden") == "true"
            or any(x in style for x in ("display:none", "visibility:hidden", "line-through"))
        ):
            if tag not in text._Visible.void:
                self.skip, self.depth = tag, 1
            if self.nested:
                self.bad = True
            return
        if tag == "table":
            self.nested += 1
            if self.nested == 1:
                self.rows, self.row, self.cell = [], None, None
            self.bad = self.nested > 1
        if self.nested != 1 or self.bad:
            return
        if tag == "tr":
            self.bad = self.row is not None or len(self.rows) > text.MAX_ROWS
            self.row = []
        elif tag in ("td", "th"):
            if self.row is None or self.cell is not None or len(self.row) >= 40:
                self.bad = True
            elif any(props.get(k, "1") != "1" for k in ("colspan", "rowspan")):
                self.bad = True
            else:
                self.cell = []
                self.kind = tag
        elif self.cell is not None and tag in ("input", "img", "br"):
            self.bad = True

    def handle_endtag(self, tag):
        if self.skip:
            self.depth -= tag == self.skip
            if not self.depth:
                self.skip = None
            return
        if not self.nested:
            return
        if tag == "table":
            self.nested -= 1
            if not self.nested and not self.bad and self.row is None:
                self.entries.extend(_entries(self.rows))
        elif not self.bad and tag == "tr":
            if self.cell is not None or self.row is None:
                self.bad = True
            else:
                self.rows.append(self.row)
                self.row = None
        elif not self.bad and tag in ("th", "td"):
            if self.cell is None or tag != self.kind:
                self.bad = True
            else:
                self.row.append(" ".join("".join(self.cell).split()))
                self.cell = None

    def handle_data(self, data):
        if self.nested and not self.bad and self.cell is not None:
            self.cell.append(data)


def read(raw):
    """Return one classification per literal, unordered street pair in a document."""
    if not raw or len(raw) > text.MAX_HTML or raw.lstrip().startswith(b"%PDF-"):
        return []
    if b"<table" not in raw.lower() or raw.count(b"<") > 125000 or b"\x00" in raw:
        return []
    parser = _Tables()
    try:
        parser.feed(raw.decode("utf-8-sig"))
        parser.close()
    except (ValueError, AssertionError):
        return []
    by_pair = {}
    for first, second, flag in parser.entries:
        key = tuple(sorted((first.casefold(), second.casefold())))
        if key in by_pair and by_pair[key][2] != flag:
            flag = "conflicting"
        by_pair[key] = first, second, flag
    return [row for row in by_pair.values() if row[2]]
