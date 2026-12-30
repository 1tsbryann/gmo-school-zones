"""One-time, reviewed extraction of US FAA type facts. See README before regenerating."""
import hashlib
import re
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ORDER = "JO 7360.1K"
PAGE = "https://www.faa.gov/regulations_policies/orders_notices/index.cfm/go/document.current/documentNumber/7360.1"
URL = "https://www.faa.gov/documentLibrary/media/Order/FAA_Order_JO_7360.1K_Aircraft_Type_Designators.pdf"
SHA256 = "64a709bf8863e177c3daffade253aa6362519186ba807943165f68490ee0c8fe"
CLASSES = {"Fixed-wing": "F", "Helicopter": "H", "Gyroplane": "G", "Powered-lift": "P",
           "@Fixed-wing": "A", "$Fixed-wing": "S"}
TYPE = re.compile(r"^\s{0,8}([A-Z0-9]{2,5})\*?\s+([@$]?Fixed-wing|Helicopter|Gyroplane|Powered-lift)\s+")
LABEL = re.compile(r"[A-Za-z0-9/ .&()+,'_-]{3,64}")


def extract(pdf):
    if hashlib.sha256(pdf).hexdigest() != SHA256:
        raise ValueError("new type order requires review")
    text = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf,
                          stdout=subprocess.PIPE, check=True, timeout=90).stdout.decode()
    pages = text.split("\f")
    designators = {}
    examples = defaultdict(set)
    frequency = Counter()
    pairs = set()
    for page in pages:
        if "Appendix A" not in page[:250]:
            continue
        for line in page.splitlines():
            if match := TYPE.match(line):
                code, category = match.groups()
                if code in designators:
                    raise ValueError("duplicate designator")
                designators[code] = category
            pairs.add(re.split(r"\s{2,}", line.strip())[-1])
    for page in pages:
        if "Appendix C" not in page[:250]:
            continue
        for line in page.splitlines():
            fields = re.split(r"\s{2,}", line.strip())
            if len(fields) < 4:
                continue
            model, make, code, category = fields[:4]
            code = code.rstrip("*")
            # C explicitly associates a model and manufacturer with a code. Require the
            # same pair in A and an agreeing category. Never infer on a wrapped row.
            if (designators.get(code) != category.split()[0] or make.upper() != make
                    or f"{make}, {model}" not in pairs):
                continue
            raw = unicodedata.normalize("NFKD", f"{make} {model}")
            label = "".join(ch for ch in raw if not unicodedata.combining(ch))
            if LABEL.fullmatch(label):
                examples[code].add(label)
                frequency[code, label.split()[0]] += 1
    if len(designators) < 2600 or len(examples) < 2300:
        raise ValueError("unexpected FAA extraction")
    for code, category in sorted(designators.items()):
        def rank(label):
            compact = re.sub(r"[^A-Z0-9]", "", label.upper())
            maker, model = label.split(maxsplit=1)
            short = maker[:1] + re.sub(r"[^A-Z0-9]", "", model.upper())
            return (not short.startswith(code), code not in compact, -frequency[code, maker], len(label), label)
        yield code, CLASSES[category], min(examples[code], key=rank, default="-")


if __name__ == "__main__":
    for row in extract(Path(sys.argv[1]).read_bytes()):
        print("\t".join(row))
