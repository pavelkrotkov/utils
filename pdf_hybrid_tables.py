"""Assign native lines to ruled cells or aligned statement columns."""

import re
from bisect import bisect
from collections import Counter, defaultdict
from html import escape

import pymupdf as fitz

from pdf_hybrid_layout import rows_by_baseline


def _vertical(area, rules):
    lengths = Counter()
    for r in rules:
        if r.width < 2 and area.x0 + 3 < r.x0 < area.x1 - 3:
            lengths[round(r.x0)] += max(0, min(area.y1, r.y1) - max(area.y0, r.y0))
    # Ignore short strokes inside labels, checkboxes and header decorations.
    return sorted(x for x, length in lengths.items() if length > area.height / 4)


def _aligned(area, lines):
    # Borderless amounts align on the right even when signs and digits vary.
    ends = Counter(round(item.rect.x1 / 5) * 5 for item in lines if re.search(r"\d", item.text))
    anchors = sorted(x for x, n in ends.items() if n >= 2 and x > area.x0 + 55)
    if not anchors:
        return []
    return [anchors[0] - 55] + [x + 7 for x in anchors[:-1]]


def _horizontal(area, rules):
    lengths = Counter()
    for r in rules:
        if r.height < 2 and area.y0 < r.y0 < area.y1:
            lengths[round(r.y0)] += max(0, min(area.x1, r.x1) - max(area.x0, r.x0))
    # A full-width separator keeps a wrapped description with its amounts.
    # Forms with independent side-by-side panels rarely share row boundaries.
    return sorted(y for y, length in lengths.items() if length > area.width * 0.62)


def _rows(area, lines, rules):
    cuts = _horizontal(area, rules)
    baselines = list(rows_by_baseline(lines))
    if len(cuts) < max(3, len(baselines) / 3):
        return baselines
    bands = defaultdict(list)
    for line in lines:
        bands[bisect(cuts, line.y)].append(line)
    return [bands[i] for i in sorted(bands)]


def _cells(row, cuts):
    cells = [[] for _ in range(len(cuts) + 1)]
    for fragment in rows_by_baseline(row):
        for line in fragment:
            center = (line.rect.x0 + line.rect.x1) / 2
            cells[bisect(cuts, center)].append(escape(line.text))
    return "".join(f"<td>{' '.join(cell)}</td>" for cell in cells)


def render_table(lines, rules):
    area = fitz.Rect()
    for line in lines:
        area.include_rect(line.rect)
    cuts = _vertical(area, rules) or _aligned(area, lines)
    rows = ["<tr>" + _cells(row, cuts) + "</tr>" for row in _rows(area, lines, rules)]
    return "<table>\n" + "\n".join(rows) + "\n</table>"
