"""Native PDF lines and table geometry in displayed page points."""

import re
from html import escape
from typing import NamedTuple

import pymupdf as fitz


class Line(NamedTuple):
    rect: fitz.Rect
    text: str
    bold: bool
    visible: bool

    @property
    def y(self):
        return (self.rect.y0 + self.rect.y1) / 2


def _watermark(direction, alpha):
    # Faint diagonal overlays span many cells. Keep ordinary rotated labels.
    return min(map(abs, direction)) > 0.2 and 0 < alpha < 80


def _lines(page):
    # Both spans and drawing paths use unrotated, crop-relative coordinates.
    # Apply rotation once here so all later comparisons use displayed points.
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block["lines"]:
            spans = line["spans"]
            text = "".join(s["text"] for s in spans).strip()
            alpha = max(s.get("alpha", 255) for s in spans)
            if not text or _watermark(line["dir"], alpha):
                continue
            rect = fitz.Rect(line["bbox"]) * page.rotation_matrix
            yield Line(rect, text, all(s["flags"] & 16 for s in spans), bool(alpha))


def extract(page):
    rules = []
    for path in page.get_drawings():
        rect = path["rect"] * page.rotation_matrix
        if min(rect.width, rect.height) < 2 and max(rect.width, rect.height) > 8:
            rules.append(rect)
    return list(_lines(page)), rules


def rows_by_baseline(lines):
    row = []
    for line in sorted(lines, key=lambda item: item.y):
        if row and line.y - row[0].y > max(3, row[0].rect.height * 0.4):
            yield sorted(row, key=lambda item: item.rect.x0)
            row = []
        row.append(line)
    if row:
        yield sorted(row, key=lambda item: item.rect.x0)


def overlap(a, b):
    return (a & b).get_area() / max(0.01, a.get_area())


def _distinct(boxes):
    # A near-identical second box would otherwise trigger OCR after the first
    # has already claimed the native lines.
    kept = []
    for kind, rect in boxes:
        if any(overlap(rect, other) > 0.85 and overlap(other, rect) > 0.85 for _, other in kept):
            continue
        kept.append((kind, rect))
    return kept


def _precedes(line, box):
    # Left-hand labels may start slightly below the adjacent paragraph.
    return box.y0 > line.y or (abs(box.y0 - line.rect.y0) < 5 and box.x0 > line.rect.x0)


def regions(lines, boxes):
    # A native line is indivisible: a narrow overlap at a column boundary
    # must never copy the same amount into both columns.
    groups = [(kind, rect, []) for kind, rect in _distinct(boxes)]
    missing = []
    for line in lines:
        best = max(groups, key=lambda g: overlap(line.rect, g[1]), default=None)
        if best and overlap(line.rect, best[1]) > 0.25:
            best[2].append(line)
        else:
            missing.append(line)
    # Keep detector column order. Insert uncovered lines by their vertical position.
    for line in sorted(missing, key=lambda item: (item.y, item.rect.x0)):
        index = next(
            (i for i, (_, box, _) in enumerate(groups) if _precedes(line, box)),
            len(groups),
        )
        groups.insert(index, ("unmatched", line.rect, [line]))
    return groups


def unreliable(lines):
    # Some fonts emit private-use code points or literal CID placeholders
    # when the mapping back to Unicode is missing.
    text = "".join(item.text for item in lines)
    if not text or not any(item.visible for item in lines):
        return True
    return bool(re.search("[\ufffd\x00-\x08\ue000-\uf8ff]|\\(cid:\\d+\\)", text))


def prose(kind, lines):
    # Keep list markers already present in native text.
    prefix = {"doc_title": "# ", "paragraph_title": "## "}.get(kind, "")
    rows = []
    for row in rows_by_baseline(lines):
        rows.append(
            " ".join(
                f"**{escape(item.text)}**" if item.bold and not prefix else escape(item.text)
                for item in row
            )
        )
    return prefix + " ".join(rows)
