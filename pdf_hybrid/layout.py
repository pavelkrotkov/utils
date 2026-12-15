"""Map detector pixels to native spans, then check for ink outside both."""

from dataclasses import dataclass, field
from typing import Any

import pymupdf as pdf

from pdf_hybrid.geometry import lines

SCALE = 2
FIGURES = {
    "image",
    "header_image",
    "footer_image",
    "chart",
    "seal",
    "figure",
    "signature",
    "gap_image",
}


@dataclass
class Region:
    label: str
    box: Any
    items: list = field(default_factory=list)


def overlap(a, b):
    # Directional coverage measures how much of a span is claimed.
    # Intersection over union would penalize small spans in large tables.
    return (a & b).get_area() / max(0.01, a.get_area())


def _crossing(r, q):
    return q.width < 2 and r.x0 <= q.x0 <= r.x1 and r.y0 - 36 < q.y0 < r.y0 < q.y1


def _joins(r, q):
    return q.width < 2 and r.x0 <= q.x0 <= r.x1 and abs(q.y1 - r.y0) < 2 and 10 < q.height < 35


def _extend(r, rules):
    # Some detectors start inside a header. Follow its short vertical strokes
    # back to the enclosing row, without absorbing arbitrary text above.
    cross = [q.y0 for q in rules if _crossing(r, q)]
    if len(cross) >= 2:
        r.y0 = min(cross)
        _extend_header(r, rules)


def _extend_header(r, rules):
    # A fill edge and its stroke may occupy the same x coordinate.
    # Count distinct boundaries and tolerate a half-point stroke offset.
    edges = [q for q in rules if _joins(r, q)]
    tops = [q.y0 for q in edges]
    if len({round(q.x0) for q in edges}) >= 2 and max(tops) - min(tops) < 1:
        r.y0 = min(tops)


def _distinct(boxes, rules):
    # Preserve detector order across columns. A global sort on y interleaves
    # paragraphs belonging to separate columns.
    layout = []
    for label, coords in boxes:
        r = pdf.Rect(coords) / SCALE
        if r.is_empty:
            continue
        if label == "table":
            _extend(r, rules)
        # Check both directions so a subtitle inside a large box survives.
        # A duplicate empty box would otherwise trigger a second transcription.
        if any(overlap(r, b.box) > 0.88 and overlap(b.box, r) > 0.88 for b in layout):
            continue
        layout.append(Region(label, r))
    # Tables own the text within them, even if a cell has a second detection.
    return _without_cells(layout)


def _without_cells(layout):
    tables = [b for b in layout if b.label == "table"]
    return [
        b
        for b in layout
        if b.label == "table" or not any(overlap(b.box, t.box) > 0.85 for t in tables)
    ]


def _cover(items):
    rect = pdf.Rect(items[0].box)
    for item in items[1:]:
        rect |= item.box
    return rect


def _reconcile(missing):
    # Rejoin adjacent lines with matching indents before inserting them
    # back into reading order. Leave widely separated blocks independent.
    extra = []
    for g in lines(missing):
        r = _cover(g)
        if extra and -4 <= r.y0 - extra[-1].box.y1 < 4 and abs(r.x0 - extra[-1].box.x0) < 4:
            extra[-1].items.extend(g)
            extra[-1].box |= r
        else:
            extra.append(Region("reconciled", r, g))
    return extra


def _shrink(region):
    # A footer alone cannot account for the scanned body of a page.
    if region.items and region.label not in FIGURES and region.label != "table":
        cover = _cover(region.items)
        if cover.height < region.box.height * 0.5:
            region.box = cover


def regions(boxes, spans, rules):
    layout = _distinct(boxes, rules)
    # Assign each span exactly once, including those missed by the detector.
    missing = []
    for s in spans:
        candidates = [(overlap(s.box, b.box), b) for b in layout]
        score, b = max(candidates, default=(0, None), key=lambda x: x[0])
        if b is not None and score > 0.24:
            b.items.append(s)
        else:
            missing.append(s)
    for b in _reconcile(missing):
        insert_in_order(layout, b)
    for b in layout:
        _shrink(b)
    return layout, sum(len(s.text.split()) for s in missing)


def insert_in_order(layout, b):
    # Insert a missed left-hand label before the adjacent paragraph even
    # when their top edges differ by a few points.
    index = next(
        (
            i
            for i, v in enumerate(layout)
            if v.box.y0 > b.box.y0 + 3 or (abs(v.box.y0 - b.box.y0) <= 3 and v.box.x0 > b.box.x0)
        ),
        len(layout),
    )
    layout.insert(index, b)
