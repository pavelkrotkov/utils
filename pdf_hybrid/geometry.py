"""Display-space native spans, table rulings, and numeric column alignment."""

from collections import Counter
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import pymupdf as pdf


# Display points are shared by the layout model and native text.
# Use y for baseline grouping and cy for cell containment.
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


def word_break(a, b, size):
    # Some PDFs encode word boundaries as glyph advances instead of spaces.
    return b["origin"][0] - a["bbox"][2] > size * 0.095 and b["c"].isalpha() and a["c"] not in " -/"


def span_text(span, direction):
    chars = span["chars"]
    raw = "".join(c["c"] for c in chars)
    if direction[0] != 1:
        return raw
    breaks = {i for i, (a, b) in enumerate(pairwise(chars), 1) if word_break(a, b, span["size"])}
    # Frequent gaps suggest letter spacing across a whole heading.
    if len(breaks) > len(raw) * 0.15:
        return raw
    return "".join((" " if i in breaks else "") + c for i, c in enumerate(raw))


def _spans(page):
    # Avoid extracting embedded images into the native character buffer.
    for block in page.get_text("rawdict", flags=pdf.TEXT_MEDIABOX_CLIP)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                yield span, line["dir"]


def _hidden(span, direction):
    alpha = span.get("alpha", 255)
    # Invisible spans often come from stale OCR overlays. Count them for the
    # audit and let visible ink determine whether recognition is necessary.
    if not alpha:
        return "invisible"
    # Rotation alone is not a watermark. Retain dark oblique text.
    if abs(direction[0] * direction[1]) > 0.05 and alpha < 100:
        return "watermark"
    return None


def _white(pix, box):
    # White headers on dark fills are real text.
    r = box.irect & pix.irect
    # The pixmap already has the page rotation applied. Use a view of its
    # samples to avoid copying the page or crossing into Python per pixel.
    gray = np.frombuffer(pix.samples_mv, np.uint8).reshape(pix.height, pix.width)
    return bool((gray[r.y0 : r.y1, r.x0 : r.x1] > 245).all())


def _shape(item):
    # PDF exporters can encode the last cell of a row as a closed quad.
    if item[0] == "qu":
        # Some exporters list the corners down the left edge first.
        # Compare the actual corner set, independent of traversal direction.
        quad = item[1]
        if set(quad) == set(quad.rect.quad):
            return quad.rect
    if item[0] == "re":
        return item[1]
    if item[0] == "l":
        return pdf.Rect(item[1], item[2]).normalize()
    return None


def _rules(page):
    # Paths can contain many disconnected line segments. A path bounding box
    # would incorrectly join them and erase the internal table grid.
    for path in page.get_drawings():
        for item in path["items"]:
            r = _shape(item)
            if r is None:
                continue
            r = r * page.rotation_matrix
            if path["type"] == "f" and r.width > 12 and r.height >= 10:
                # Shaded tables may paint one background per cell and only
                # stroke horizontal edges. Retain repeated vertical boundaries.
                yield pdf.Rect(r.x0, r.y0, r.x0, r.y1), False
            else:
                yield r, item[0] != "l" and path["type"] in ("s", "fs")


def _geometry(page, spans):
    # A filled narrow rectangle is often a line. A stroked box contributes
    # four independent edges unless it is a small form control.
    rules = []
    for r, stroked in _rules(page):
        if min(r.width, r.height) < 2 and max(r.width, r.height) > 6:
            rules.append(r)
        elif stroked:
            if 6 <= r.width <= 11 and abs(r.width - r.height) < 1:
                _checkbox(spans, r)
            else:
                rules.extend([pdf.Rect(r.x0, r.y0, r.x0, r.y1), pdf.Rect(r.x1, r.y0, r.x1, r.y1)])
                rules.extend(pdf.Rect(r.x0, y, r.x1, y) for y in (r.y0, r.y1))
    return rules


def _checkbox(spans, r):
    # An overlaid X already gives this checkbox a native value.
    if not any(s.box.intersects(r) and s.text.lower() == "x" for s in spans):
        spans.append(Span("☐", r, r.y1, 0, r.height))


def extract(page):
    # Apply the same crop-relative rotation to the glyph box and its baseline.
    matrix = page.rotation_matrix
    spans = []
    ignored = Counter()
    seen = set()
    # Rasterize only pages with white text and share that render across spans.
    from functools import cache

    @cache
    def grayscale():
        return page.get_pixmap(colorspace=pdf.csGRAY)

    # Keep leading whitespace separately because PDF fonts can split a word
    # across runs with different styles.
    for s, direction in _spans(page):
        raw = span_text(s, direction)
        text = raw.strip()
        if not text:
            continue
        reason = _hidden(s, direction)
        box = pdf.Rect(s["bbox"]) * matrix
        if s["color"] == 0xFFFFFF and _white(grayscale(), box):
            reason = "white_on_white"
        if reason:
            ignored[reason] += len(text.split())
            continue
        # Only collapse exact overprints. Identical amounts in adjacent cells matter.
        key = text, tuple(round(u, 1) for u in box)
        if key in seen:
            ignored["overprint"] += 1
            continue
        seen.add(key)
        baseline = (pdf.Point(s["origin"]) * matrix).y
        spans.append(Span(text, box, baseline, s["flags"], s["size"], raw.startswith(" ")))
    # Detect empty checkboxes after collecting printed marks, including Xs
    # painted after their outlines.
    rules = _geometry(page, spans)
    return spans, rules, dict(ignored)


def lines(spans):
    # Compare to the first baseline to avoid drifting into the next row.
    groups = []
    for s in sorted(spans, key=lambda s: s.y):
        if not groups or s.y - groups[-1][0].y > max(1.8, s.size * 0.22):
            groups.append([])
        groups[-1].append(s)
    return [sorted(g, key=lambda s: s.box.x0) for g in groups]
