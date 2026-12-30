"""Find *research leads* in municipal documents. No authority to issue alerts.

Only return road pairs with red-light camera context. Do not copy arbitrary
document text, interpret headings as legal activation or infer directions.
"""

import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from html.parser import HTMLParser

MAX_PAGES = 256
MAX_ROWS = 600
MAX_LINES = 24000
MAX_LINE = 1800
LOOKAHEAD = 10
MAX_PDF = 144 * 1024**2
LARGE_PDF = 20 * 1024**2
MAX_OCR = 24
MAX_HTML = 4 * 1024**2

# Use a separate process to set resource limits. preexec_fn is unsafe when
# multiple agencies are checked concurrently. Do not pass runner credentials.
_LIMITS = """
import os, resource, sys
for r, n in ((resource.RLIMIT_AS, 768<<20), (resource.RLIMIT_FSIZE, 8<<20),
             (resource.RLIMIT_CPU, 8), (resource.RLIMIT_CORE, 0)):
    resource.setrlimit(r, (n, n))
os.execv(sys.argv[1], sys.argv[1:])
"""


def _run(tool, args, raw):
    binary = shutil.which(tool)
    if not binary:
        raise ValueError("missing " + tool)
    try:
        with tempfile.TemporaryDirectory() as cwd, tempfile.TemporaryFile() as f:
            subprocess.run(
                [sys.executable, "-I", "-S", "-c", _LIMITS, binary, *args],
                cwd=cwd,
                env={"LANG": "C.UTF-8", "HOME": cwd, "OMP_THREAD_LIMIT": "1"},
                check=True,
                timeout=10,
                input=raw,
                stdout=f,
                stderr=subprocess.DEVNULL,
            )
            f.seek(0)
            return f.read()
    except (OSError, subprocess.SubprocessError):
        raise ValueError(tool + " failed") from None


def _pdf(raw):
    if len(raw) > MAX_PDF:
        raise ValueError("oversize PDF")
    if len(raw) <= LARGE_PDF:
        return _read_pages("-", raw, 2)
    # Use a single seekable private temporary file. Replaying a large agenda
    # into Poppler's stdin for every page multiplies the I/O and memory cost.
    with tempfile.NamedTemporaryFile(suffix=".pdf") as src:
        src.write(raw)
        src.flush()
        return _read_pages(src.name, None, MAX_OCR)


def _read_pages(source, raw, ocr_limit):
    # A long municipal plan may list red-light approaches after many
    # pages on other programs. Keep the original short read as a fallback
    # under the same subprocess memory, output-size, CPU and time limits.
    for limit in (MAX_PAGES, 64):
        try:
            text = _run(
                "pdftotext", ["-q", "-layout", "-enc", "UTF-8", "-l", str(limit + 1), source, "-"], raw
            )
            if not text.endswith(b"\f"):
                raise ValueError("incomplete PDF text")
            pages = text[:-1].decode("utf8").split("\f")
            break
        except ValueError:
            if limit <= 64:
                raise
    truncated = len(pages) > limit or limit < MAX_PAGES
    scanned = set()
    deadline = time.monotonic() + 55
    for i, page in enumerate(pages[:limit]):
        if len(re.sub(r"\W+", "", page)) >= 25:
            continue
        # Rasterize a small number of nearly textless pages (including pages
        # with only a page number). Never treat OCR as verified evidence.
        if len(scanned) >= ocr_limit or time.monotonic() >= deadline:
            truncated = True
            continue
        scanned.add(i + 1)
        try:
            pg = str(i + 1)
            image = _run(
                "pdftoppm",
                ["-q", "-gray", "-scale-to", "1900", "-f", pg, "-l", pg, "-singlefile", source],
                raw,
            )
            # Mixed portrait/landscape scans often have sideways tables.
            # Let Tesseract detect page orientation in large packets.
            mode = "1" if ocr_limit > 2 else "6"
            hint = _run("tesseract", ["stdin", "stdout", "-l", "eng", "--psm", mode], image)
            pages[i] = _wrapped_ocr(hint.decode("utf8").strip()) or page
        except ValueError:
            truncated = True
    return pages[:limit], scanned, truncated


def _wrapped_ocr(text):
    # An OCR row sometimes ends with a bare compass prefix and the
    # numbered street on the very next line. Require the complete suffix,
    # adjacency, an explicit @, and an identifiable left-hand street.
    # Never borrow a street from a different column, page or prose block.
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "@" not in line or len(line) > MAX_LINE:
            continue
        # OCR may fuse a travel code to a grid direction in a numbered
        # street, or leave a footnote marker on a table's inventory ID.
        line = re.sub(r"^([A-Z]{1,4}\d{1,5})[*]\s+(?=[NSEW]B(?:[NS][EW])?\s+)", r"\1  ", line)
        line = re.sub(
            r"\b([NSEW]B)([NS][EW])(?= \d{1,3}(?:ST|ND|RD|TH) [A-Z]{2,10}\b)",
            r"\1 \2",
            line,
        )
        lines[i] = line
        if i + 1 >= len(lines) or len(lines[i + 1]) > 50:
            continue
        start = re.fullmatch(r"(.+?@)\s*([NS][EW]?|[EW])(?:\s+[~* -]*[A-Z]{3,12})?\s*", line)
        tail = re.fullmatch(r"(\d{1,3}(?:ST|ND|RD|TH)?)\s+([A-Z]{2,10})", lines[i + 1].strip())
        if not start or not tail or tail[2] not in _TYPES:
            continue
        joined = f"{start[1]} {start[2]} {tail[1]} {tail[2]}"
        if list(_pair(joined, False)):
            lines[i], lines[i + 1] = joined, ""
    return "\n".join(lines)


class _Visible(HTMLParser):
    """Keep table rows together and preserve list/paragraph boundaries."""

    ignore = set(
        "script style nav noscript svg footer aside template textarea select iframe s strike del address".split()
    )
    void = set("area base br col embed hr img input link meta param source track wbr".split())
    block = set("title li tr p br div section article h1 h2 h3 h4 h5 h6 caption dt dd hr".split())

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = None
        self.depth = 0
        self.table_row = False
        self.list_pending = False

    def _tag(self, tag):
        if tag in ("td", "th"):
            self.parts.append("\t")
        elif tag in self.block:
            self.parts.append(" " if self.table_row and tag != "tr" else "\n")

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag == self.skip:
                self.depth += 1
            return
        d = dict(attrs)
        style = "".join((d.get("style") or "").lower().split())
        if (
            tag in self.ignore
            or "hidden" in d
            or d.get("aria-hidden") == "true"
            or any(x in style for x in ("display:none", "visibility:hidden", "line-through"))
        ):
            if tag not in self.void:
                self.skip = tag
                self.depth = 1
                self.parts.append("\n")
            return
        if tag == "img":
            # Some officials provide the intersections only as accessible
            # map labels. Never load an image or parse src/the filename.
            label = " ".join((d.get("alt") or "").split())
            if (
                len(label) <= 180
                and re.search(r"\bmap$", label, re.I)
                and _SEPARATOR.search(label)
                and not re.search(r"[\x00-\x1f]", label)
            ):
                self.parts.append("\n\x03" + label + "\n")
            return
        if tag == "tr":
            self.table_row = True
        self._tag(tag)
        if tag == "li" and not self.table_row:
            self.list_pending = True

    def handle_endtag(self, tag):
        if self.skip:
            if self.skip == tag:
                self.depth -= 1
                if not self.depth:
                    self.skip = None
            return
        if tag == "li":
            self.list_pending = False
        if tag in ("ul", "ol"):
            self.parts.append("\n\x02\n")
        if tag in ("tr", "table"):
            self.table_row = False
        if tag not in ("td", "th"):
            self._tag(tag)

    def handle_data(self, data):
        if not self.skip:
            if self.list_pending and data.strip():
                self.parts.append("\x01")
                self.list_pending = False
            self.parts.append(re.sub(r"[\s\x01-\x03]+", " ", data))


def _html(raw):
    if (
        len(raw) > MAX_HTML
        or raw.count(b"<") > 125_000
        or b"\0" in raw
        or not re.search(
            rb"(?i)<(?:html|!doctype|body|head|title|div|main|article|section|p|h[1-6]|ul|table|ol|li|td|tr)\b",
            raw,
        )
    ):
        raise ValueError("expected HTML")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    page = _Visible()
    try:
        page.feed(text)
        page.close()
    except (ValueError, AssertionError, RecursionError):
        raise ValueError("invalid page") from None
    return ["".join(page.parts)], set(), bool(page.skip)


_RED = re.compile(r"\b(?:red[ -]?lights?|photo[ -]?red|RLCs?)\b", re.I)
_CAMERA = re.compile(r"\b(?:cameras?|photo(?:graphic|red)?|enforce(?:ment|d)|RLCs?)\b", re.I)
_OTHER = re.compile(
    r"\b(?:speed(?:ing)?|photospeed|school bus|school zone|stop[ -]sign|ALPR|LPR|license plate|CCTV|traffic monitoring|surveillance)\b",
    re.I,
)
# A combined public-safety report may switch programs under a heading
# without repeating the word "camera". Do not inherit the earlier roster.
_STOP_PROGRAM = re.compile(
    r"\b(?:stop[ -]sign|school[ -]bus|school[ -]zone|speed) "
    r"(?:monitoring|enforcement|detection|violation[s]?)\b",
    re.I,
)
_OLD = re.compile(
    r"\b(?:formerly|former|past|not currently|no currently|removed|offline|inactive|retired|paused|suspended|ended|expired|closed|decommissioned|deactivated|discontinued|relocated|disabled|terminated|no longer|turned off|out of service|historical)\b",
    re.I,
)
_FUTURE = re.compile(
    r"\b(?:propos\w*|approved for (?:red[ -]light )?(?:camera )?installation|planned|planning|awaiting|consider\w*|testing|scheduled|future|pending|potential|upcoming|will be|will go|to be installed|construction|not yet|recommended)\b",
    re.I,
)
_HOLD = re.compile(
    r"\b(?:except|only|turning|turn|LHT|RHT|warning|grace|study|crashes|crash|example|evaluation|bid|contract|annual report|not|may|no|ramp|overpass|bridge|underpass)\b",
    re.I,
)
_DATE = re.compile(r"\b(?:\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{4}-\d{2}-\d{2})\b")
_DIRECTION = re.compile(
    r"\b(?:([NS][EW]?|[EW])[./ -]?B\.?|((?:North|South)(?:[ -]?(?:East|West))?|East|West)[ -]?bound)\b",
    re.I,
)
_SEPARATOR = re.compile(r"\s*(?:[@&]|\b(?:and|at|intersects|with|crosses)\b)\s*", re.I)
_TYPES = set(
    """st street sts streets ave av avenue avenues blvd boulevard boulevards road rd pkwy parkway
lane ln trail trl tr highway hwy route rte dr drive wy way terr terrace ter ct court pl place cir circle
cswy causeway pike turnpike tpke expy expressway thruway fwy freeway plaza plz loop square sq row pass path
connector center centre crossing xing extension ext mall concourse alley aly bridge bypass byp park oval""".upper().split()
)
_COMPASS = set(
    "N S E W NW NE SE SW NORTH SOUTH EAST WEST NORTHWEST NORTHEAST SOUTHEAST SOUTHWEST".split()
)
_NUMBERED = re.compile(
    r"(?:(?!NO|ID)[A-Z]{2}[- ]|(?:US|SR|ST|SH|CR|FM|I|(?:STATE |COUNTY |US )?(?:HWY|HIGHWAY|RTE|RT|ROUTE|RD|ROAD))[- ]?)\d{1,4}[A-Z]?(?:-\d{1,3})?$"
)
_STOP = re.compile(
    r"\b(?:near|from|of|the|intersection|intersections|corner|approach|located|installed|along|traveling|at|and|with|to|on|camera|cameras|signal|facing|heading|approaching|between|street name|include|including|includes|included|locations?|go|through|into|monitoring|onward|present|active|in|off|by|is|are|was|were|has|have|will|currently|newly|before|after|for|that|this|northbound|eastbound|southbound|westbound|direction)\b|[,;:!()|/]|\s[-]\s",
    re.I,
)
_TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.'-]{0,28}$")


def _road(piece, left):
    # Keep the closest explicit street or numbered route. Trim prose,
    # footnotes, dates, civic numbers, hyperlinks and any trailing metadata.
    chunks = [v.strip(" .-") for v in _STOP.split(piece) if v.strip(" .-")]
    if not chunks:
        return
    part = chunks[-1 if left else 0]
    words = part.split()
    if (
        left
        and words
        and re.fullmatch(r"(?:\d+[.)]?|[A-Z]{1,4}\d{2,5})", words[0])
        and len(words) > 1
        and words[1].strip(".").upper() not in _TYPES
    ):
        words.pop(0)
    if not words:
        return
    words = words[:9] if not left else words[-9:]
    keys = [s.replace(".", "").upper() for s in words]
    # A postdirectional might be part of a street name, not an approach.
    for n in range(len(words), 0, -1):
        if n > 7 or not all(_TOKEN.fullmatch(s) for s in words[:n]):
            continue
        name = " ".join(words[:n]).rstrip(".")
        k = n - 1 if n > 1 and keys[n - 1] in _COMPASS else n
        if (
            len(name) > 80
            or re.search(r"\d{5,}|\.{2}|\d+\.\d+", name)
            or (keys[0].isdigit() and (k != 2 or len(keys[0]) > 3))
        ):
            continue
        if (k >= 2 and keys[k - 1] in _TYPES) or _NUMBERED.fullmatch(" ".join(keys[:k])):
            return name
        if left:
            break


_DUAL = re.compile(
    r"\b(?:north|south|east|west)\s*(?:and|&|/)\s*(?:north|south|east|west)[ -]?bound\b", re.I
)


def _direction(line, heading=""):
    if _DUAL.search(line):
        return ""
    headings = {heading} if heading else set()
    for m in _DIRECTION.finditer(line):
        code = m[1] or "".join(x[0] for x in re.findall(r"north|south|east|west", m[2], re.I))
        headings.add(code.upper() + "B")
    return headings.pop() if len(headings) == 1 else ""


# Older tables sometimes omit street types. Accept these as low-confidence
# leads only in a numbered inventory with a separate, explicit travel cue.
_BARE = re.compile(r"[A-Za-z][A-Za-z'.-]*(?: (?:[A-Za-z][A-Za-z'.-]*|[0-9]{1,3})){0,3}$")


def _cells(line):
    return [s.strip() for s in re.split(r"\t+| {2,}", line) if s.strip()]


def _side(value, left):
    # If route and common name appear on one side of an explicit pair,
    # prefer the common name. Do not join the route to its own alias.
    # A parenthesized route alias after a complete road name is
    # neither a separate crossing nor a substitute for that road.
    if left:
        route = re.search(
            r"\s+\((?:[A-Z][A-Za-z.]+ ){0,2}(?:Route|Rte|Highway|Hwy|US|SR)[ -]?\d{1,4}[A-Z]?\)\s*$",
            value,
            re.I,
        )
        if route:
            name = _road(value[: route.start()], True)
            if name:
                return name
    roads = [_road(part, left) for part in value.split("/")]
    for name in roads:
        if name and not _NUMBERED.fullmatch(name.upper().replace(".", "")):
            return name
    return next((name for name in roads if name), None)


def _pair(line, table):
    cells = _cells(line)
    values = [" ".join(_DIRECTION.sub(" ", cell).split()) for cell in cells]
    if table and len(cells) >= 2 and not any(_SEPARATOR.search(c) for c in cells):
        names = [_road(c, False) for c in values]
        roads = [v for v in names if v]
        if len(roads) == 2:
            yield roads[0], roads[1], False
            return
    for source, cell in zip(cells, values):
        markers = [m.group().strip().lower() for m in _SEPARATOR.finditer(cell)]
        parts = _SEPARATOR.split(cell)
        if len(parts) > 1:
            # Consume disjoint pairs. A at B and C at D is not evidence for B/C.
            used = -1
            for i, (a, b) in enumerate(zip(parts, parts[1:])):
                if i == used and not re.search(r"[,;]", a):
                    continue
                # In an incomplete roster "A & B and C & D", never fill
                # a missing road type by joining the middle two streets.
                if (
                    markers[i] == "and"
                    and i
                    and i + 1 < len(markers)
                    and markers[i - 1] in {"@", "&", "at"}
                    and markers[i + 1] in {"@", "&", "at"}
                ):
                    continue
                first = _side(a, True)
                second = _side(b, False)
                if first and second:
                    yield (
                        first,
                        second,
                        len(parts) > 2 and not (i == 1 and len(parts) == 3 and _STOP.search(parts[0])),
                    )
                    used = i + 1
                elif (
                    table
                    and re.fullmatch(r"\d{1,5}", cells[0])
                    and " @ " in source
                    and _direction(source)
                    and _BARE.fullmatch(a)
                    and _BARE.fullmatch(b)
                    and len(a) <= 60
                    and len(b) <= 60
                ):
                    yield a, b, True
                    used = i + 1
        elif not table and cell.count("/") == 1:
            # Slashes in roster columns frequently denote alternate names.
            a, b = cell.split("/")
            first = _road(a, True)
            second = _road(b, False)
            if first and second:
                yield first, second, True


def _reason(text):
    if _OLD.search(text):
        return "historical"
    if _FUTURE.search(text):
        return "proposed"
    if _OTHER.search(text):
        return "mixed"
    if _HOLD.search(text) or len(_DATE.findall(text)) > 1:
        return "unclear"
    return ""


_PUNCTUATION = str.maketrans(
    {"’": "'", "‘": "'", "−": "-", "–": "-", "—": "-", "‑": "-", "‐": "-", " ": " "}
)


def _clean(text):
    text = text.translate(_PUNCTUATION)
    return "".join(
        c if c.isascii() else " "
        for c in unicodedata.normalize("NFKD", text)
        if not unicodedata.combining(c)
    )


_HEADER = re.compile(
    r"\blocation code\b|\bcross[ -]?(?:street|road)|\bintersecting street|\bsecond street|\bstreet 2\b",
    re.I,
)
_CONTACT = re.compile(
    r"\b(?:tel|phone|e-?mail|contact|mailing address|fax)\b|\w@\w+[.]\w|\d{3}[-.]\d{3}[-.]\d{4}", re.I
)


def _travel_column(cells, column):
    # Require an explicit column heading for isolated compass words.
    # "Main Street East" alone is not a travel direction.
    for i, cell in enumerate(cells):
        if re.fullmatch(r"direction(?: of travel)?|travel direction", cell, re.I):
            return i, ""
    if column is not None and column < len(cells):
        comp = cells[column].upper()
        if comp in {"NORTH", "SOUTH", "EAST", "WEST", "N", "S", "E", "W"}:
            return column, comp[0] + "B"
    return column, ""


def _corridor(plain, item, pairs, corridor):
    # A corridor heading can govern a single list of cross streets.
    if not item:
        match = re.search(r"\bintersections (?:along|on|of) (.{2,80}):$", plain, re.I)
        return _road(match[1], False) if match else None
    if corridor and not pairs:
        name = plain.rstrip("&").strip().rstrip(".")
        if name == _road(name, True):
            pairs.append((corridor, name, plain.endswith("&")))
            return corridor


def extract(raw: bytes):
    """Return page-indexed street-pair leads, including explicit uncertainty."""
    if not isinstance(raw, bytes) or len(raw) > MAX_PDF:
        raise ValueError("expected bounded bytes")
    pdf = raw.lstrip().startswith(b"%PDF-")
    pages, scanned, truncated = (_pdf if pdf else _html)(raw)
    # A plan approval does not establish which sites, if any, are live.
    # Keep that distinction on later pages that lack a proposal heading.
    plan = pdf and re.search(
        r"\b(?:automated traffic|red[ -]light(?: camera)?) enforcement "
        r"(?:safety )?(?:device )?(?:municipal )?plan\b",
        " ".join(pages[0][:700].split()),
        re.I,
    )
    rows = []
    seen = set()
    remaining = MAX_LINES
    last_header = None
    for number, text in enumerate(pages, 1):
        previous_header, last_header = last_header, None
        active = 0
        reason = ""
        nearby = []
        table = False
        area_column = False
        corridor = None
        column = None
        for lineno, raw_line in enumerate(text.splitlines()):
            line = _clean(raw_line[:MAX_LINE]).strip()
            if not line:
                continue
            if len(raw_line) > MAX_LINE:
                truncated = True
            remaining -= 1
            if remaining < 0:
                truncated = True
                break
            if line == "\x02":
                corridor = None
                continue
            item = not pdf and line.startswith("\x01")
            map_label = not pdf and line.startswith("\x03")
            line = line.removeprefix("\x01").removeprefix("\x03").strip()
            plain = " ".join(line.split())
            prior = " ".join(nearby)
            nearby = [*nearby[-1:], plain[:180]]
            red = _RED.search(plain)
            camera = _CAMERA.search(plain)
            flag = _reason(plain)
            if _CONTACT.search(plain):
                area_column = False
                corridor = None
                nearby = []
                continue
            cells = _cells(line)
            header = len(cells) > 1 and any(_HEADER.fullmatch(c) for c in cells)
            # Some statewide lists label the jurisdiction explicitly.
            # A hint must be printed on this very row. Do not carry a city
            # through blank cells, across pages, or from OCR fragments.
            if pdf and number not in scanned and len(cells) > 1:
                if header or (red and camera) or (_OTHER.search(plain) and camera):
                    area_column = False
                if re.fullmatch(r"city\s*/\s*county", cells[0], re.I):
                    area_column = True
            # Only continue a roster across a PDF page boundary if an
            # identical column header repeats before unrelated content.
            if header and previous_header == plain and lineno < 12 and not active:
                active = LOOKAHEAD
                reason = "unclear"
            if red and camera:
                active = LOOKAHEAD
                reason = flag
                table = False
                column = None
            elif (_OTHER.search(plain) and camera) or _STOP_PROGRAM.search(plain):
                active = 0
                area_column = False
                previous_header = last_header = None
                corridor = None
                nearby = []
            elif (red and _CAMERA.search(prior) or camera and _RED.search(prior)) and not item:
                active = LOOKAHEAD
                if not _SEPARATOR.search(plain):
                    reason = flag or _reason(prior)
            if not active:
                continue
            active -= 1
            column, heading = _travel_column(cells, column)
            if header:
                table = True
                if pdf:
                    last_header = plain
                continue
            pairs = list(_pair(line, table or "\t" in line))
            if not pdf:
                corridor = _corridor(plain, item, pairs, corridor)
            if not pairs:
                if (
                    flag
                    and len(plain) < 85
                    and not _SEPARATOR.search(plain)
                    and not _DIRECTION.search(plain)
                    and not table
                    and "\t" not in line
                ):
                    reason = flag
                elif (
                    not flag
                    and reason not in {"historical", "mixed"}
                    and re.search(
                        r"\b(?:camera installations|intersections with cameras)\b", plain, re.I
                    )
                ):
                    reason = ""
                continue
            direction = _direction(plain, heading) if len(pairs) == 1 else ""
            for road, cross, uncertain in pairs:
                if road.lower() == cross.lower():
                    continue
                status = (
                    flag or reason or ("unclear" if uncertain or _DUAL.search(plain) else "candidate")
                )
                if map_label and status == "candidate":
                    status = "unclear"
                if plan and status == "candidate":
                    status = "proposed"
                if number in scanned:
                    status = "ocr"
                area = ""
                if (
                    area_column
                    and len(cells) > 1
                    and re.fullmatch(r"[A-Za-z][A-Za-z.'-]*(?: [A-Za-z][A-Za-z.'-]*){0,5}", cells[0])
                    and len(cells[0]) <= 70
                    and not _road(cells[0], False)
                    and cells[0].lower() not in {"total", "totals", "county", "city", "unknown"}
                ):
                    area = cells[0]
                key = (road.upper(), cross.upper(), direction, status, number, area)
                if key in seen:
                    continue
                if len(rows) >= MAX_ROWS:
                    truncated = True
                    break
                seen.add(key)
                row = dict(road=road, cross=cross, direction=direction, page=number, status=status)
                if area:
                    row["area"] = area
                rows.append(row)
                active = LOOKAHEAD
            if truncated and len(rows) >= MAX_ROWS:
                break
        if remaining < 0 or truncated and len(rows) >= MAX_ROWS:
            break
    return dict(kind="pdf" if pdf else "html", pages=len(pages), rows=rows, truncated=truncated)
