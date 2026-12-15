import json
from unittest.mock import MagicMock

import pytest

from pdf_convert_run import ConversionError


def test_mixed_page_keeps_orphans_and_figures_once(tmp_path):
    import pymupdf as pdf

    from pdf_hybrid.page import convert_page

    doc = pdf.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((12, 28), "Top label")
    page.insert_text((12, 53), "Outside")
    page.draw_rect((14, 70, 70, 80), fill=(0, 0, 0))
    page.draw_rect((140, 90, 220, 155), fill=(0, 0, 0))
    models = MagicMock()
    models.detect.return_value = [
        ("text", (20, 30, 150, 60)),
        ("text", (22, 32, 151, 61)),
        ("text", (22, 130, 150, 170)),
        ("image", (275, 174, 446, 315)),
    ]
    models.recognize.return_value = "Recovered"
    body, report = convert_page(page, models, tmp_path, "asset")
    assert body.count("Top label") == body.count("Outside") == body.count("Recovered") == 1
    assert report["unmatched_words"] == 1 and report["fallbacks"] == 1
    assert body.index("Outside") < body.index("Recovered")
    assert len(list(tmp_path.rglob("*.png"))) == 1


def test_selections_duplicates_and_text_sensitive_cache(tmp_path):
    import pymupdf as pdf

    from pdf_convert_hybrid import Hybrid
    from pdf_convert_run import build_parser, run

    doc = pdf.open()
    # The pixels match on the first three pages. Only the first two share
    # the same hidden text and may reuse a cached result.
    for hidden in ("one", "one", "two", ""):
        page = doc.new_page()
        if hidden:
            page.insert_text((25, 30), "Visible")
            page.insert_text((25, 40), hidden, render_mode=3)
    src = tmp_path / "sample.pdf"
    doc.save(src)
    backend = Hybrid()
    backend.models = MagicMock()
    backend.models.detect.return_value = [("text", (42, 32, 145, 66))]
    args = build_parser(backend).parse_args(
        [str(src), "--cache-dir", str(tmp_path / "cache"), "--page-range", "3,1,2,1"]
    )
    output = run(backend, args)
    assert output.read_text().count("Visible") == 3
    assert backend.models.detect.call_count == 2
    audit = json.loads(output.with_suffix(".audit.json").read_text())
    assert [r["page"] for r in audit] == [1, 2, 3]
    assert [r["cache_hit"] for r in audit] == [False, True, False]
    run(backend, args)
    assert backend.models.detect.call_count == 2
    args.threads += 1
    with pytest.raises(ConversionError, match="new backend"):
        run(backend, args)


def test_visible_footer_cannot_mask_raster_body(tmp_path):
    import pymupdf as pdf

    from pdf_hybrid.page import convert_page

    # Simulate an image with one native footer inside an oversized detection.
    source = pdf.open()
    src = source.new_page(width=200, height=150)
    src.insert_text((30, 50), "Raster content")
    doc = pdf.open()
    page = doc.new_page(width=200, height=150)
    page.insert_image(page.rect, stream=src.get_pixmap().tobytes())
    page.insert_text((30, 142), "Footer")
    models = MagicMock()
    models.detect.return_value = [("text", (0, 0, 400, 300))]
    models.recognize.return_value = "Raster content"
    body, report = convert_page(page, models, tmp_path, "asset")
    assert report["fallbacks"] == 1
    assert body.count("Footer") == 1 and body.index("Raster content") < body.index("Footer")


def test_malformed_cached_metadata_fails_before_copy(tmp_path):
    from unittest.mock import patch

    from pdf_hybrid.cache import stage_page

    # A valid JSON object can still be an invalid cache record.
    entry = tmp_path / "key" / "result.json"
    entry.parent.mkdir()
    entry.write_text('{"text":"cached","audit":[],"images":{}}')
    with (
        patch("pdf_hybrid.cache.page_key", return_value="key"),
        pytest.raises(ConversionError, match="cache"),
    ):
        stage_page(MagicMock(), None, tmp_path, tmp_path / "result.md", "cpu")


def test_legal_table():
    import pymupdf as m

    from pdf_hybrid.alignment import aligned
    from pdf_hybrid.geometry import Span

    # The second line of the heading must precede the entire paragraph.
    # The extra vertical space below marks a new term, not a wrapped label.
    spans = [
        Span(t, m.Rect(x, y - 10, x + 60, y), y, flags, 10)
        for x, y, t, flags in [
            (10, 20, "Cost", 16),
            (100, 20, "First sentence", 0),
            (10, 32, "allocation", 16),
            (100, 32, "in full.", 0),
            (10, 55, "Taxes", 16),
            (100, 55, "Next topic", 0),
        ]
    ]
    text, issues = aligned(spans)
    assert issues == ["uncertain columns"]
    assert "**Cost allocation**\n\nFirst sentence in full." in text
    assert text.index("in full.") < text.index("Taxes") < text.index("Next topic")


def test_contents_preserves_each_entry():
    import pymupdf as pdf

    from pdf_hybrid.geometry import extract
    from pdf_hybrid.text import paragraph

    # Leader dots associate each topic with its own page number.
    doc = pdf.open()
    page = doc.new_page()
    page.insert_text((30, 30), "Terms .... 7")
    page.insert_text((30, 50), "Costs .... 8")
    assert paragraph(extract(page)[0], "content") == "Terms .... 7<br>Costs .... 8"
