"""Display-space native spans, table rulings, and numeric column alignment."""

import html
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import pairwise

import pymupdf as pdf


@dataclass
class Span:
    text: str
    box: pdf.Rect
    y: float
    flags: int
    size: float
    space: bool = False

    @property
    def x(self):
        return (self.box.x0 + self.box.x1) / 2

    @property
    def cy(self):
        return (self.box.y0 + self.box.y1) / 2


def span_text(span, direction):
    chars = span["chars"]
    raw = "".join(c["c"] for c in chars)
    if direction[0] != 1 or not raw:
        return raw
    breaks = {
        i
        for i, (a, b) in enumerate(pairwise(chars), 1)
        if b["origin"][0] - a["bbox"][2] > span["size"] * 0.095
        and b["c"].isalpha()
        and a["c"] not in " -/"
    }
    if len(breaks) > len(raw) * 0.15:
        return raw
    return "".join((" " if i in breaks else "") + c for i, c in enumerate(raw))


def extract(page):
    matrix = page.rotation_matrix
    spans = []
    ignored = Counter()
    seen = set()
    rendered = None
    for block in page.get_text("rawdict", flags=pdf.TEXT_MEDIABOX_CLIP)["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            for s in line["spans"]:
                raw = span_text(s, line["dir"])
                text = raw.strip()
                if not text:
                    continue
                if not s.get("alpha", 255):
                    ignored["invisible"] += len(text.split())
                    continue
                if abs(dx * dy) > 0.05 and s.get("alpha", 255) < 100:
                    ignored["watermark"] += len(text.split())
                    continue
                box = pdf.Rect(s["bbox"]) * matrix
                if s["color"] == 0xFFFFFF:
                    if rendered is None:
                        rendered = page.get_pixmap(colorspace=pdf.csGRAY)
                    if all(
                        rendered.pixel(x, y)[0] > 245
                        for x in range(max(0, int(box.x0)), min(rendered.width, int(box.x1)))
                        for y in range(max(0, int(box.y0)), min(rendered.height, int(box.y1)))
                    ):
                        ignored["white_on_white"] += len(text.split())
                        continue
                key = text, tuple(round(u, 1) for u in box)
                if key in seen:
                    ignored["overprint"] += 1
                    continue
                seen.add(key)
                baseline = (pdf.Point(s["origin"]) * matrix).y
                spans.append(Span(text, box, baseline, s["flags"], s["size"], raw.startswith(" ")))
    rules = []
    for path in page.get_drawings():
        for item in path["items"]:
            if item[0] not in ("l", "re"):
                continue
            r = (pdf.Rect(item[1], item[2]).normalize() if item[0] == "l" else item[1]) * matrix
            if min(r.width, r.height) < 2 and max(r.width, r.height) > 6:
                rules.append(r)
            elif item[0] == "re" and path["type"] in ("s", "fs"):
                if 6 <= r.width <= 11 and abs(r.width - r.height) < 1:
                    if not any(s.box.intersects(r) and s.text.lower() == "x" for s in spans):
                        spans.append(Span("☐", r, r.y1, 0, r.height))
                else:
                    rules.extend([pdf.Rect(x, r.y0, x, r.y1) for x in (r.x0, r.x1)])
                    rules.extend([pdf.Rect(r.x0, y, r.x1, y) for y in (r.y0, r.y1)])
    return spans, rules, dict(ignored)


def lines(spans):
    groups = []
    for s in sorted(spans, key=lambda s: s.y):
        if not groups or s.y - groups[-1][0].y > max(1.8, s.size * 0.22):
            groups.append([])
        groups[-1].append(s)
    return [sorted(g, key=lambda s: s.box.x0) for g in groups]


def inline(group, styled=False):
    parts = []
    for i, s in enumerate(group):
        t = html.escape(s.text, quote=False)
        if styled:
            if s.flags & 16:
                t = f"<strong>{t}</strong>"
            if s.flags & 2:
                t = f"<em>{t}</em>"
            if s.flags & 1:
                t = f"<sup>{t}</sup>"
        if i and (
            s.space
            or s.box.x0 - group[i - 1].box.x1 > 0.6
            or (s.text[0].isalnum() and not group[i - 1].text[-1].isdigit())
        ):
            parts.append(" ")
        parts.append(t)
    return "".join(parts)


def cell(items):
    return "<br>".join(inline(g) for g in lines(items))


def row(values):
    return "<tr>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"


def wrap(rows):
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def aligned(spans):
    groups = lines(spans)
    ends = []
    for g in groups:
        for i, s in enumerate(g):
            if i and re.fullmatch(r"[\d$€£()%.,+ −—-]+", s.text) and s.box.x0 - g[i - 1].box.x1 > 5:
                ends.append(s.box.x1)
    anchors = []
    for x in sorted(ends):
        if not anchors or x - anchors[-1][-1] > 4:
            anchors.append([])
        anchors[-1].append(x)
    stops = [max(a) for a in anchors if len(a) >= 2]
    if not stops:
        return wrap([row([inline(g)]) for g in groups]), ["uncertain columns"]
    bounds = []
    for stop in stops:
        starts = [s.box.x0 for g in groups for s in g if abs(s.box.x1 - stop) < 5]
        bounds.append(min(starts) - 3)
    warnings = []
    result = []
    for g in groups:
        buckets = [[] for _ in range(len(bounds) + 1)]
        for s in g:
            k = bisect_right(bounds, s.x)
            if k == 0 and s.box.x0 > bounds[0] - 30 and s.box.x1 >= bounds[0] - 3:
                k = 1
            if k and s.box.x1 > stops[k - 1] + 10:
                warnings.append("uncertain alignment")
            buckets[k].append(s)
        result.append(row([inline(b) for b in buckets]))
    return wrap(result), sorted(set(warnings))


def coded_panel(spans, divider):
    rows = []
    current = []

    def flush():
        if not current:
            return
        first, *rest = current
        code = [s for s in first if s.x < divider]
        label = [s for s in first if s.x >= divider]
        values = []
        for g in rest:
            if (len(g) > 1 and g[0].x < divider) or (
                len(g) == 1 and re.fullmatch(r"[\d.,()+−-]+|[A-Z]{2,}", g[0].text)
            ):
                values.append(inline(g))
            else:
                label.extend(g)
        rows.append(row([inline(code), cell(label), "<br>".join(values)]))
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


def form_panel(spans, divider):
    if divider:
        return coded_panel(spans, divider)
    result = []
    groups = lines(spans)
    while groups:
        g = groups.pop(0)
        boxes = [i for i, s in enumerate(g) if s.text in ("☐", "X")]
        dollars = [i for i, s in enumerate(g) if s.text == "$"]
        if len(boxes) == 2 and boxes[0] == 1 and len(g[0].text) <= 3:
            i, j = boxes
            left, right = g[i:j], g[j:]
            if groups and groups[0][0].y - g[0].y <= 10 and groups[0][0].x > g[i].x:
                for s in groups.pop(0):
                    (left if s.x < g[j].x else right).append(s)
            result.append(row([inline(g[:i]), cell(left), cell(right)]))
            continue
        if len(dollars) == 2:
            i, j = dollars
            result.append(row([inline(g[:i]), inline(g[i:j]), inline(g[j:])]))
            continue
        if len(g) == 2 and all(s.flags & 16 for s in g) and g[1].box.x0 - g[0].box.x1 > 40:
            result.append(row(["", inline(g[:1]), inline(g[1:])]))
            continue
        nums = [s for s in g if re.fullmatch(r"[\d,.()−-]+", s.text)]
        if len(nums) == 2 and sum(s.text == "%" for s in g) == 2:
            result.append(
                row(
                    [
                        inline(g[: g.index(nums[0])]),
                        inline(g[g.index(nums[0]) : g.index(nums[1])]),
                        inline(g[g.index(nums[1]) :]),
                    ]
                )
            )
        elif any("$" in s.text for s in g):
            k = next(i for i, s in enumerate(g) if "$" in s.text)
            result.append(f'<tr><td colspan="2">{inline(g[:k])}</td><td>{inline(g[k:])}</td></tr>')
        else:
            result.append(f'<tr><td colspan="3">{inline(g)}</td></tr>')
    return wrap(result)


def table_html(spans, rules, rect):
    if not spans:
        return "", ["empty native table"]
    vertical = defaultdict(list)
    horizontal = defaultdict(list)
    for r in rules:
        if r.x1 < rect.x0 - 3 or r.x0 > rect.x1 + 3 or r.y1 < rect.y0 - 4 or r.y0 > rect.y1 + 4:
            continue
        if r.width < 2:
            vertical[round(r.x0)].append(r)
        else:
            horizontal[round(r.y0)].append(r)
    xs = sorted(
        x
        for x, v in vertical.items()
        if rect.x0 + 6 < x < rect.x1 - 6 and sum(r.height for r in v) > rect.height * 0.42
    )
    if not xs:
        return aligned(spans)
    edges = [rect.x0, *xs, rect.x1]
    narrow = [(a, b) for a, b in pairwise(edges) if b - a < rect.width * 0.06]
    if len(narrow) >= 2:
        starts = [a for a, b in narrow]
        panels = defaultdict(list)
        first_rule = min(
            (
                y
                for y in horizontal
                if y > rect.y0 + 5
                and any(q.x0 <= starts[0] + 1 and q.x1 > starts[0] + 5 for q in horizontal[y])
            ),
            default=rect.y0,
        )
        for s in spans:
            panel = bisect_right(starts, s.x)
            if panel and s.cy < first_rule:
                panel = 1
            panels[panel].append(s)
        return "\n\n".join(
            form_panel(panels[k], narrow[k - 1][1] if k else None) for k in sorted(panels)
        ), ["review irregular form"]
    ys = sorted(y for y, h in horizontal.items() if sum(r.width for r in h) > rect.width * 0.25)
    if len(ys) < 2:
        return aligned(spans)
    centers = [s.cy for s in spans]
    top, bottom = min(centers), max(centers)
    bounds = [y for y in ys if top < y < bottom]
    bands = defaultdict(list)
    for s in spans:
        bands[bisect_right(bounds, s.cy)].append(s)
    rows = []
    warnings = set()
    for k, (a, b) in enumerate(pairwise([min(rect.y0, ys[0]), *bounds, max(rect.y1, ys[-1])])):
        mid = (a + b) / 2
        cuts = [x for x in xs if any(r.y0 - 1 <= mid <= r.y1 + 1 for r in vertical[x])]
        other = sorted(
            x
            for x in vertical
            if rect.x0 + 6 < x < rect.x1 - 6 and any(r.y0 <= mid <= r.y1 for r in vertical[x])
        )
        if (
            not cuts
            and other
            and len(other) + 1 <= len(edges) - 1
            and (len(edges) - 1) % (len(other) + 1) == 0
        ):
            cells = [[] for _ in range(len(other) + 1)]
            for s in bands[k]:
                cells[bisect_right(other, s.x)].append(s)
            count = (len(edges) - 1) // len(cells)
            rows.append(
                "<tr>" + "".join(f'<td colspan="{count}">{cell(c)}</td>' for c in cells) + "</tr>"
            )
            continue
        bins = [[] for _ in range(len(cuts) + 1)]
        for s in bands[k]:
            if any(s.box.x0 + 2 < x < s.box.x1 - 2 for x in cuts):
                warnings.add("span crosses ruling")
            bins[bisect_right(cuts, s.x)].append(s)
        tds = []
        for items, (left, r) in zip(bins, pairwise([rect.x0, *cuts, rect.x1]), strict=True):
            width = 1 + sum(left < x < r for x in xs)
            attr = f' colspan="{width}"' if width > 1 else ""
            tds.append(f"<td{attr}>{cell(items)}</td>")
        rows.append("<tr>" + "".join(tds) + "</tr>")
    return wrap(rows), sorted(warnings)
