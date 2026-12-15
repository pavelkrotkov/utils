"""Three-column form panels with independent vertical alignment."""

import re

from pdf_hybrid.geometry import lines
from pdf_hybrid.text import cell, inline, row, wrap


def _value(group, divider):
    # A value may include a letter code before its amount.
    if len(group) > 1:
        return group[0].x < divider
    return re.fullmatch(r"[\d.,()+−-]+|[A-Z]{2,}", group[0].text)


def _coded_row(current, divider):
    first, *rest = current
    code = [s for s in first if s.x < divider]
    label = [s for s in first if s.x >= divider]
    values = []
    for group in rest:
        if _value(group, divider):
            values.append(inline(group))
        else:
            label.extend(group)
    return row([inline(code), cell(label), "<br>".join(values)])


def coded_panel(spans, divider):
    rows = []
    current = []

    # Collect wrapped lines until the next code or full-width heading.
    def flush():
        if current:
            rows.append(_coded_row(current, divider))
            current.clear()

    for g in lines(spans):
        if g[0].x < divider and re.fullmatch(r"\d+[a-z]?", g[0].text):
            flush()
        if any(s.box.x0 < divider - 2 and s.box.x1 > divider + 2 for s in g):
            flush()
            rows.append(f'<tr><td colspan="3">{inline(g)}</td></tr>')
        else:
            current.append(g)
    flush()
    return wrap(rows)


def _boxes(g, groups, boxes):
    i, j = boxes
    left, right = g[i:j], g[j:]
    # A checkbox label can wrap below the checkbox itself.
    if groups and groups[0][0].y - g[0].y <= 10 and groups[0][0].x > g[i].x:
        for s in groups.pop(0):
            (left if s.x < g[j].x else right).append(s)
    return row([inline(g[:i]), cell(left), cell(right)])


def _amounts(g):
    tokens = [s.text for s in g]
    dollars = [i for i, value in enumerate(tokens) if value == "$"]
    if len(dollars) == 2:
        return dollars
    # Percent signs are separate glyph runs in many fillable forms.
    nums = [i for i, s in enumerate(g) if re.fullmatch(r"[\d,.()−-]+", s.text)]
    if (len(nums), tokens.count("%")) == (2, 2):
        return nums
    return None


def _fields(g):
    # A currency marker with no digits preserves an empty amount.
    pair = _amounts(g)
    if pair:
        i, j = pair
        return row([inline(g[:i]), inline(g[i:j]), inline(g[j:])])
    if len(g) == 2 and (g[0].flags & g[1].flags & 16) and g[1].box.x0 - g[0].box.x1 > 40:
        return row(["", inline(g[:1]), inline(g[1:])])
    k = next((i for i, s in enumerate(g) if "$" in s.text), None)
    if k is not None:
        return f'<tr><td colspan="2">{inline(g[:k])}</td><td>{inline(g[k:])}</td></tr>'
    return f'<tr><td colspan="3">{inline(g)}</td></tr>'


def form_panel(spans, divider):
    # The divider separates short field codes from descriptive labels.
    if divider:
        return coded_panel(spans, divider)
    # Keep adjacent panels independent even when their values share a baseline.
    result = []
    groups = lines(spans)
    while groups:
        g = groups.pop(0)
        boxes = [i for i, s in enumerate(g) if s.text in ("☐", "X")]
        if len(boxes) == 2 and boxes[0] == 1 and len(g[0].text) <= 3:
            result.append(_boxes(g, groups, boxes))
        else:
            result.append(_fields(g))
    return wrap(result)
