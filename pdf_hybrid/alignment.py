"""Recover statement rows from repeated right edges when grid lines are absent."""

import re
from bisect import bisect_right
from itertools import pairwise

from pdf_hybrid.geometry import lines
from pdf_hybrid.text import inline, labelled_paragraphs, row, wrap


def _amount_ends(groups):
    # A gap separates numbers from digits in a label or date.
    for group in groups:
        for prev, s in pairwise(group):
            if re.fullmatch(r"[\d$€£()%.,+ −—-]+", s.text) and s.box.x0 - prev.box.x1 > 5:
                yield s.box.x1


def _stops(groups):
    # Ignore one-off right edges such as year labels and footnote numbers.
    anchors = []
    for x in sorted(_amount_ends(groups)):
        if not anchors or x - anchors[-1][-1] > 4:
            anchors.append([])
        anchors[-1].append(x)
    stops = [max(a) for a in anchors if len(a) >= 2]
    return stops


def _bucket(s, bounds, stops, warnings):
    k = bisect_right(bounds, s.x)
    if k == 0 and s.box.x0 > bounds[0] - 30 and s.box.x1 >= bounds[0] - 3:
        k = 1
    if k and s.box.x1 > stops[k - 1] + 10:
        warnings.add("uncertain alignment")
    return k


def _runs(groups):
    # A right-aligned header can change fonts midway through a cell.
    # Include adjoining runs when measuring its full width.
    for group in groups:
        left = group[0].box.x0
        yield left, group[0].box.x1
        for prev, s in pairwise(group):
            if s.box.x0 - prev.box.x1 > 5:
                left = s.box.x0
            yield left, s.box.x1


def _bounds(groups, stops):
    runs = list(_runs(groups))
    return [min(left for left, right in runs if abs(right - stop) < 5) - 3 for stop in stops]


def aligned(spans):
    groups = lines(spans)
    stops = _stops(groups)
    if not stops:
        text = labelled_paragraphs(groups) or wrap([row([inline(g)]) for g in groups])
        return text, ["uncertain columns"]
    bounds = _bounds(groups, stops)
    warnings = set()
    result = []
    for group in groups:
        buckets = [[] for _ in range(len(bounds) + 1)]
        for s in group:
            buckets[_bucket(s, bounds, stops, warnings)].append(s)
        result.append(row([inline(b) for b in buckets]))
    return wrap(result), sorted(warnings)
