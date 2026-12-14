import json
from unittest.mock import MagicMock, patch

import pytest

from pdf_convert_run import ConversionError
from pdf_hybrid_ocr import mlx_recognize


def test_loopback_only_and_length_limit():
    with patch("pdf_hybrid_ocr.HTTPConnection") as client:
        with pytest.raises(ConversionError):
            mlx_recognize("http://127.0.0.1@example.org", "model", b"x", False)
        client.assert_not_called()
        response = client.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(
            {"choices": [{"finish_reason": "length", "message": {"content": "cut"}}]}
        )
        with pytest.raises(ConversionError, match="truncated"):
            mlx_recognize("http://127.0.0.1:8111/", "model", b"x", False)


def test_rotated_grid_preserves_blanks_and_order():
    import pymupdf as pdf

    from pdf_hybrid_geometry import extract, table_html

    doc = pdf.open()
    page = doc.new_page(width=300, height=200)
    page.set_cropbox(pdf.Rect(10, 10, 290, 190))
    for x in (10, 90, 165, 250):
        page.draw_line((x, 20), (x, 110))
    for y in (20, 50, 80, 110):
        page.draw_line((10, y), (250, y))
    for x, y, s in [
        (15, 40, "Item"),
        (105, 40, "A"),
        (200, 40, "B"),
        (15, 70, "first"),
        (189, 70, "(9.01)"),
        (15, 100, "last"),
        (118, 100, "-2"),
    ]:
        page.insert_text((x, y), s)
    page.set_rotation(90)
    spans, rules, _ = extract(page)
    assert spans[0].box.x0 > 120
    page.set_rotation(0)
    spans, rules, _ = extract(page)
    html, warnings = table_html(spans, rules, pdf.Rect(8, 18, 252, 112))
    assert "<td>first</td><td></td><td>(9.01)</td>" in html
    assert "<td>last</td><td>-2</td><td></td>" in html
    assert not warnings


def test_mixed_page_keeps_orphans_and_figures_once(tmp_path):
    import pymupdf as pdf

    from pdf_convert_hybrid import convert_page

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


def test_form_preserves_empty_columns_and_checkbox_continuations():
    import pymupdf as pdf

    from pdf_hybrid_geometry import Span, form_panel

    def s(x, y, t):
        return Span(
            t,
            pdf.Rect(x, y - 7, x + len(t) * 4, y),
            y,
            16 if t in ("Beginning", "Ending") else 0,
            8,
        )

    fields = [
        s(10, 10, "A"),
        s(30, 10, "☐"),
        s(44, 10, "First"),
        s(144, 10, "X"),
        s(158, 10, "Second"),
        s(44, 19, "option"),
        s(158, 19, "choice"),
        s(66, 35, "Beginning"),
        s(153, 35, "Ending"),
        s(30, 50, "Assets"),
        s(66, 50, "$"),
        s(153, 50, "$"),
        s(190, 50, "(18)"),
    ]
    table = form_panel(fields, None)
    assert "<td>☐ First<br>option</td><td>X Second<br>choice</td>" in table
    assert "<td></td><td>Beginning</td><td>Ending</td>" in table
    assert "<td>Assets</td><td>$</td><td>$ (18)</td>" in table


def test_visible_footer_cannot_mask_raster_body(tmp_path):
    import pymupdf as pdf

    from pdf_convert_hybrid import convert_page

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


def test_right_aligned_amounts_and_faint_watermark(tmp_path):
    import pymupdf as pdf

    from pdf_convert_hybrid import convert_page

    doc = pdf.open()
    page = doc.new_page(width=300, height=240)
    for y, a, b, c in [(46, "Start", "(8)", "-4"), (66, "End", "12", "30"), (86, "Net", "", "(7)")]:
        for x, text in [(70, a), (172, b), (257, c)]:
            if text:
                page.insert_text((x - pdf.get_text_length(text), y), text)
    pivot = pdf.Point(80, 160)
    page.insert_text(pivot, "FAINT", fill_opacity=0.1, morph=(pivot, pdf.Matrix(45)))
    models = MagicMock()
    models.detect.return_value = [("table", (44, 50, 560, 186))]
    body, report = convert_page(page, models, tmp_path, "asset")
    assert "FAINT" not in body and report["ignored"]["watermark"] == 1
    assert "<td>Start</td><td>(8)</td><td>-4</td>" in body
    assert "<td>Net</td><td></td><td>(7)</td>" in body
    models.recognize.assert_not_called()


def test_mlx_success_and_corrupt_text_fallback(tmp_path):
    import pymupdf as pdf

    from pdf_convert_hybrid import convert_page
    from pdf_hybrid_ocr import LocalModels

    doc = pdf.open()
    page = doc.new_page(width=300, height=240)
    page.insert_text((20, 50), "(cid:33)")
    models = LocalModels(url="http://127.0.0.1:8111/")
    with (
        patch.object(models, "detect", return_value=[("text", (20, 50, 200, 110))]),
        patch("pdf_hybrid_ocr.HTTPConnection") as conn,
    ):
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(
            {"choices": [{"finish_reason": "stop", "message": {"content": "Repaired"}}]}
        )
        body, report = convert_page(page, models, tmp_path, "asset")
        assert body == "Repaired" and report["fallbacks"] == 1
        assert conn.return_value.request.call_args.args[1] == "/v1/chat/completions"


def test_cpu_retries_after_tokenizer_load_failure():
    from pdf_hybrid_ocr import LocalModels

    models = LocalModels()
    tokenizer = MagicMock()
    tokenizer.encode.return_value.ids = [1]
    tokens = MagicMock()
    tokens.Tokenizer.from_file.side_effect = [OSError("unavailable"), tokenizer]
    with (
        patch("pdf_hybrid_ocr.require_module", return_value=tokens),
        patch.object(models, "load") as load,
        patch.object(models, "pixels", return_value=b"pixels"),
    ):
        load.return_value.predict.return_value = [{"result": "recovered"}]
        with pytest.raises(OSError):
            models.recognize(None, False)
        assert models.recognize(None, False) == "recovered"
        load.assert_called_once()


def test_empty_native_table_needs_review():
    import pymupdf as pdf

    from pdf_hybrid_geometry import table_html

    assert table_html([], [], pdf.Rect(0, 0, 100, 90)) == ("", ["empty native table"])
