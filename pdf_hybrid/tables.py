"""Assign spans to regular, merged or right-aligned table cells."""

from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise

import pymupdf as pdf

from pdf_hybrid.alignment import aligned
from pdf_hybrid.forms import form_panel
from pdf_hybrid.text import cell, wrap


def _rules(rules, rect):
    # Stroke coordinates can extend a few points beyond detector edges.
    outer = rect + pdf.Rect(-3, -4, 3, 4)
    # A zero-width line has no area, so Rect.intersects would drop rules.
    # Group fragments on the same axis to measure their combined length.
    vertical = defaultdict(list)
    horizontal = defaultdict(list)
    for r in rules:
        if r.x1 < outer.x0 or r.x0 > outer.x1 or r.y1 < outer.y0 or r.y0 > outer.y1:
            continue
        if r.width < 2:
            vertical[round(r.x0)].append(r)
        else:
            horizontal[round(r.y0)].append(r)
    return vertical, horizontal


def _header(horizontal, rect, start):
    # A shared title above two panels belongs to the first panel only.
    for y in sorted(horizontal):
        if y > rect.y0 + 5 and any(q.x0 <= start + 1 and q.x1 > start + 5 for q in horizontal[y]):
            return y
    return rect.y0


def _panels(spans, narrow, horizontal, rect):
    # The left edge of each narrow column starts a numbered panel.
    # The right edge separates the code from the field label.
    starts = [a for a, b in narrow]
    first_rule = _header(horizontal, rect, starts[0])
    panels = defaultdict(list)
    for s in spans:
        panel = bisect_right(starts, s.x)
        if panel and s.cy < first_rule:
            panel = 1
        panels[panel].append(s)
    return "\n\n".join(
        form_panel(panels[k], narrow[k - 1][1] if k else None) for k in sorted(panels)
    ), ["review irregular form"]


def _crosses(strokes, mid):
    return any(r.y0 - 1 <= mid <= r.y1 + 1 for r in strokes)


def _cuts(vertical, xs, mid, rect):
    # A missing separator on this row means the adjacent cells are merged.
    cuts = [x for x in xs if _crosses(vertical[x], mid)]
    if cuts:
        return cuts
    other = sorted(
        x for x in vertical if rect.x0 + 6 < x < rect.x1 - 6 and _crosses(vertical[x], mid)
    )
    # An incompatible header cannot be split into equal integer colspans.
    return other if (len(xs) + 1) % (len(other) + 1) == 0 else []


def _grid_row(items, xs, cuts, warnings):
    # Keep placeholders for empty cells. A span straddling a separator
    # gets one assignment and a warning, never two copies of the amount.
    bins = [[] for _ in range(len(cuts) + 1)]
    for s in items:
        if any(s.box.x0 + 2 < x < s.box.x1 - 2 for x in cuts):
            warnings.add("span crosses ruling")
        bins[bisect_right(cuts, s.x)].append(s)
    widths = _widths(xs, cuts)
    return (
        "<tr>"
        + "".join(_td(width, group) for width, group in zip(widths, bins, strict=True))
        + "</tr>"
    )


def _widths(xs, cuts):
    widths = [1] * (len(cuts) + 1)
    # Some headers have their own evenly subdivided grid.
    if cuts and cuts[0] not in xs:
        return [(len(xs) + 1) // len(widths)] * len(widths)
    else:
        for x in set(xs) - set(cuts):
            widths[bisect_right(cuts, x)] += 1
    return widths


def _td(width, items):
    attr = f' colspan="{width}"' if width > 1 else ""
    return f"<td{attr}>{cell(items)}</td>"


def _grid(spans, rect, vertical, xs, ys):
    centers = [s.cy for s in spans]
    top, bottom = min(centers), max(centers)
    bounds = [y for y in ys if top < y < bottom]
    # Assign wrapped lines by vertical center, preserving blank cells.
    bands = defaultdict(list)
    for s in spans:
        bands[bisect_right(bounds, s.cy)].append(s)
    rows = []
    warnings = set()
    # Use the midpoint of each band because vertical strokes can start
    # or stop at a merged header boundary.
    limits = [min(rect.y0, ys[0]), *bounds, max(rect.y1, ys[-1])]
    for k, (a, b) in enumerate(pairwise(limits)):
        cuts = _cuts(vertical, xs, (a + b) / 2, rect)
        rows.append(_grid_row(bands[k], xs, cuts, warnings))
    return wrap(rows), sorted(warnings)


# Use long internal rulings for the overall grid. Short header-only
# segments are consulted separately when computing each row.
def _columns(vertical, rect):
    return sorted(
        x
        for x, v in vertical.items()
        if rect.x0 + 6 < x < rect.x1 - 6 and sum(r.height for r in v) > rect.height * 0.42
    )


def _row_edges(horizontal, rect):
    # Partial rules are common below merged headers and shaded cells.
    return sorted(y for y, h in horizontal.items() if sum(r.width for r in h) > rect.width * 0.25)


def table_html(spans, rules, rect):
    if not spans:
        return "", ["empty native table"]
    vertical, horizontal = _rules(rules, rect)
    xs = _columns(vertical, rect)
    if not xs:
        return aligned(spans)
    # Repeated narrow code columns suggest independently numbered panels.
    narrow = [(a, b) for a, b in pairwise([rect.x0, *xs, rect.x1]) if b - a < rect.width * 0.06]
    # A lone narrow column can simply be a row index. Require two before
    # switching to independent panels.
    if len(narrow) >= 2:
        return _panels(spans, narrow, horizontal, rect)
    ys = _row_edges(horizontal, rect)
    # A box identifies a table but cannot establish the row boundaries.
    # Use repeated numeric alignment when only vertical strokes survive.
    if len(ys) < 2:
        return aligned(spans)
    return _grid(spans, rect, vertical, xs, ys)
