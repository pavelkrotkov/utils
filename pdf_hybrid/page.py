"""Transcribe each region once and audit native character coverage."""

import html
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf as pdf

from pdf_convert_run import ConversionError
from pdf_hybrid.gaps import gaps
from pdf_hybrid.geometry import extract, lines
from pdf_hybrid.layout import FIGURES, SCALE, Region, insert_in_order, overlap, regions
from pdf_hybrid.tables import table_html
from pdf_hybrid.text import inline, paragraph


def bad_text(items):
    # A nonempty layer can still contain replacement glyphs, private font
    # codes or incorrectly decoded text. Replace the entire affected region.
    s = " ".join(v.text for v in items)
    return (
        not s
        or any(c == "�" or 0xE000 <= ord(c) <= 0xF8FF or ord(c) < 32 for c in s)
        or bool(re.search(r"\(cid:\d+\)|(?:Ã.|Â.){2,}", s))
    )


def _native(b, rules, warnings):
    if b.label == "table":
        text, issues = table_html(b.items, rules, b.box)
        warnings.extend(issues)
    else:
        text = paragraph(b.items, b.label)
    _validate_native(b, text)
    return text


def _validate_native(b, text):
    # Tables reorder spans and escape punctuation. Count alphanumeric
    # characters rather than assuming the content stream is reading order.
    # A year can be split across adjacent font runs. Rejoin touching digits
    # using the same glyph spacing as inline text before comparing numbers.
    source = html.unescape(" ".join(inline(group) for group in lines(b.items)))
    extracted = html.unescape(re.sub("<[^>]+>", " ", text))
    if Counter(filter(str.isalnum, source)) != Counter(filter(str.isalnum, extracted)):
        raise ConversionError("Unexplained native character mismatch")
    # Preserve each sequence of digits and accounting punctuation even
    # when the content stream lists a column before the row labels.
    if b.label == "table" and _numbers(source) != _numbers(extracted):
        raise ConversionError("Unexplained numeric mismatch")


def _numbers(text):
    return Counter(re.findall(r"\d+|[.,()%+$−-]", text))


def _ocr(b, models, crop, warnings):
    text = models.recognize(crop, b.label == "table")
    if b.label == "table":
        warnings.append("review OCR cells")
        return text
    # OCR text is untrusted. Escape markup before restoring footnote and
    # list conventions, keeping the model's original numbering.
    text = html.escape(text, quote=False)
    text = re.sub(r"\\\(\^\{([0-9]+)\}\\\)", r"<sup>\1</sup>", text)
    if re.match(r"^\([ivxlcdm]+\) +", text, re.I):
        text = "- " + text
    text = {"doc_title": "# ", "paragraph_title": "## "}.get(b.label, "") + text
    return text


def _covered(b, layout):
    return not b.items and any(
        other is not b and overlap(b.box, other.box) > 0.55 and other.items for other in layout
    )


def _transcribe(page, models, target, path, b, layout, rules, warnings):
    # Add one point for punctuation at the edge of the crop. Clip to the
    # displayed page so negative detector coordinates cannot escape it.
    rect = (b.box + pdf.Rect(-1, -1, 1, 1)) & page.rect
    if rect.is_empty:
        raise ConversionError("Layout outside page")
    if not bad_text(b.items):
        return "native", _native(b, rules, warnings)
    crop = page.get_pixmap(matrix=pdf.Matrix(SCALE, SCALE), clip=rect)
    if b.label in FIGURES and not b.items:
        (target / path).parent.mkdir(parents=True, exist_ok=True)
        crop.save(target / path)
        return "image", f"![Figure]({path.as_posix()})"
    # A second detection over native text has no assigned spans. Sending
    # it to OCR would transcribe the same words twice.
    if _covered(b, layout):
        warnings.append("overlapping detection")
        return "covered", ""
    return "ocr", _ocr(b, models, crop, warnings)


def _check_layout(page, pix, layout, rules, spans, warnings):
    # Blank and watermark-only pages still get a page marker. A dark scan
    # with no detections needs whole-page recognition instead.
    if not layout and page.get_image_info() and any(c < 175 for c in pix.samples):
        layout.append(Region("undetected_page", page.rect))
        warnings.append("review whole page OCR")
    # Unexplained ink can be an unlabelled signature or a raster paragraph.
    # Keep these decisions visible even when recognition succeeds.
    for gap in gaps(pix, layout, rules):
        insert_in_order(layout, gap)
        warnings.append("review uncovered ink")
    if sum(len(b.items) for b in layout) != len(spans):
        raise ConversionError("Native span assignment mismatch")


def convert_page(page, models, target, asset):
    start = time.monotonic()
    spans, rules, ignored = extract(page)
    matrix = pdf.Matrix(SCALE, SCALE)
    pix = page.get_pixmap(matrix=matrix)
    boxes = models.detect(pix)
    layout, unmatched = regions(boxes, spans, rules)
    report: dict[str, Any] = dict(
        ignored=ignored,
        unmatched_words=unmatched,
        words=sum(len(s.text.split()) for s in spans),
        fallbacks=0,
        decisions=[],
        warnings=[],
        layout_seconds=time.monotonic() - start,
    )
    warnings = report["warnings"]
    _check_layout(page, pix, layout, rules, spans, warnings)
    # One chunk per region keeps native and OCR alternatives exclusive.
    # Do not discard repeated text automatically. Identical totals are valid.
    chunks = []
    for index, b in enumerate(layout):
        t = time.monotonic()
        path = Path(asset) / f"region-{index}.png"
        mode, text = _transcribe(page, models, target, path, b, layout, rules, warnings)
        if mode == "covered":
            continue
        if mode == "ocr":
            report["fallbacks"] += 1
            if text in chunks:
                warnings.append("possible duplicate OCR")
        if not text.strip():
            raise ConversionError("Empty region")
        chunks.append(text)
        report["decisions"].append(
            dict(
                label=b.label,
                box=list(b.box),
                mode=mode,
                words=sum(len(s.text.split()) for s in b.items),
                seconds=time.monotonic() - t,
            )
        )
    report["seconds"] = time.monotonic() - start
    return "\n\n".join(chunks), report
