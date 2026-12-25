"""Edition identity and manual review signals for classical recordings."""

import json
import re
from difflib import get_close_matches

from tidal_pipeline.normalize import normalize


def valid_barcode(code):
    return isinstance(code, str) and bool(re.fullmatch("[0-9]{12,14}", code) and code.strip("0"))


def exact_editions(pool, barcode):
    if not valid_barcode(barcode):
        return {}
    # Leading zeros vary between the UPC, EAN and GTIN-14 representations.
    return {
        h["id"]: h
        for h in pool
        if isinstance(h, dict)
        and h.get("id")
        and valid_barcode(h.get("barcode"))
        and h["barcode"].zfill(14) == barcode.zfill(14)
    }


def distinct_titles(parts):
    return len({normalize(h["title"]) for h in parts}) > 1


def related_eps(row, hits):
    """Surface possible split releases without assuming the set is complete."""
    if not hits:
        return []
    first = hits[0]
    stem = normalize(row[0])
    if not first.get("artists") or len(stem.split()) < 3:
        return []

    def same_series(hit):
        return (
            hit.get("album_type") == "EP"
            and hit.get("artists") == first["artists"]
            and hit.get("copyright") == first.get("copyright")
            and normalize(hit.get("title", "")).startswith(stem + " ")
        )

    # Multiple reissues of the same EP do not establish a split release.
    parts = [hit for hit in hits if same_series(hit)]
    if first not in parts or not distinct_titles(parts):
        return []
    return parts


NUMBERED = re.compile(
    r"(?:\bop(?:us)?\.?\s*(\d+[a-z]?),?\s*)?"
    r"\bnos?\.?\s*(\d+(?:\s*(?:,|&|and|[-–—])\s*\d+)*)",
    re.I,
)


def expand_numbers(group):
    numbers = set(map(int, re.findall(r"\d+", group)))
    for start, end in re.findall(r"(\d+)\s*[-–—]\s*(\d+)", group):
        if 0 < int(end) - int(start) <= 150:
            numbers.update(range(int(start), int(end) + 1))
    return numbers


def work_numbers(text):
    """Keep opus parts separate from overall numbering, e.g. Op. 70 Nos. 1–2 vs Trios 5–6."""
    # Quoted nicknames can interrupt a numbered list (5 "Spring", 9 "Kreutzer").
    text = re.sub(r"""(?<=\d)\s*["'‘“][^"'\n’”]{1,60}["'’”](?=\s*[,;&])""", "", text)
    works, parts = set(), set()
    for opus, group in NUMBERED.findall(text.lower()):
        numbers = expand_numbers(group)
        if opus:
            parts.update((opus, n) for n in numbers)
        else:
            works.update(numbers)
    return works, parts


def number_conflict(title, candidate):
    """Flag absent work numbers, never comparing a volume with an opus."""
    requested, requested_parts = work_numbers(title)
    offered, parts = work_numbers(candidate)
    if offered and requested - offered:
        return True
    for pattern in (r"\bvol\.?\s*(\d+)\b", r"\bop(?:us)?\.?\s*(\d+)\b"):
        expected = set(re.findall(pattern, title, re.I))
        actual = set(re.findall(pattern, candidate, re.I))
        if expected and actual and expected.isdisjoint(actual):
            return True
    return bool(parts and requested_parts - parts)


def review_flags(row, hits):
    """Keep uncertain suggestions visible without presenting them as confirmed."""
    if not hits:
        return ["no_candidates"]
    candidate = hits[0].get("title") or ""
    if number_conflict(row[0], candidate):
        return ["check_number"]
    # A performer match alone can promote an unrelated anthology.
    return work_flags(row[0], candidate)


def work_flags(requested, candidate):
    title = set(normalize(requested).split())
    generic = {"no", "nos", "the", "of", "and", "for", "in", "piano", "concertos", "concerto"}
    anchors = {word for word in title - generic if len(word) > 2}
    actual = set(normalize(candidate).split())
    # Allow common transliterations such as Rachmaninov and Rachmaninoff.
    if anchors and not any(get_close_matches(w, actual, n=1, cutoff=0.84) for w in anchors):
        return ["check_work"]
    return []


def report(index, row, hits):
    result = dict(index=index, title=row[0], review=row[3], candidates=hits[:5])
    result["review_flags"] = review_flags(row, hits)
    parts = related_eps(row, hits)
    if parts:
        result["possible_split_release"] = parts
        result["review_flags"].append("check_completeness")
    return result


def load_barcodes(path):
    if not path:
        return {}
    codes = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(codes, dict) or not all(valid_barcode(v) for v in codes.values()):
        raise ValueError("Expected review URLs mapped to 12–14 digit barcode strings")
    return codes
