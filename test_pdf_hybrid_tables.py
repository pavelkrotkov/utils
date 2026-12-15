from unittest.mock import MagicMock


def test_rotated_grid_preserves_blanks_and_order():
    import pymupdf as pdf

    from pdf_hybrid.geometry import extract
    from pdf_hybrid.tables import table_html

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
    # The crop origin and rotation are both nonzero. Check displayed
    # coordinates before examining the sparse grid in reading orientation.
    page.set_rotation(90)
    spans, rules, _ = extract(page)
    assert spans[0].box.x0 > 120
    page.set_rotation(0)
    spans, rules, _ = extract(page)
    html, warnings = table_html(spans, rules, pdf.Rect(8, 18, 252, 112))
    assert "<td>first</td><td></td><td>(9.01)</td>" in html
    assert "<td>last</td><td>-2</td><td></td>" in html
    assert not warnings


def test_form_preserves_empty_columns_and_checkbox_continuations():
    import pymupdf as pdf

    from pdf_hybrid.forms import form_panel
    from pdf_hybrid.geometry import Span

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


def test_right_aligned_amounts_and_faint_watermark(tmp_path):
    import pymupdf as pdf

    from pdf_hybrid.page import convert_page

    doc = pdf.open()
    page = doc.new_page(width=300, height=240)
    for y, a, b, c in [(46, "Start", "(8)", "-4"), (66, "End", "12", "30"), (86, "Net", "", "(7)")]:
        for x, text in [(70, a), (172, b), (257, c)]:
            if text:
                page.insert_text((x - pdf.get_text_length(text), y), text)
    # The diagonal overlay crosses real values and must never enter a cell.
    pivot = pdf.Point(80, 160)
    page.insert_text(pivot, "FAINT", fill_opacity=0.1, morph=(pivot, pdf.Matrix(45)))
    models = MagicMock()
    models.detect.return_value = [("table", (44, 50, 560, 186))]
    body, report = convert_page(page, models, tmp_path, "asset")
    assert "FAINT" not in body and report["ignored"]["watermark"] == 1
    assert "<td>Start</td><td>(8)</td><td>-4</td>" in body
    assert "<td>Net</td><td></td><td>(7)</td>" in body
    models.recognize.assert_not_called()


def test_empty_native_table_needs_review():
    import pymupdf as pdf

    from pdf_hybrid.tables import table_html

    assert table_html([], [], pdf.Rect(0, 0, 100, 90)) == ("", ["empty native table"])


def test_transposed_digits_in_native_table(tmp_path):
    from unittest.mock import patch

    import pymupdf as pdf
    import pytest

    from pdf_convert_run import ConversionError
    from pdf_hybrid.page import convert_page

    doc = pdf.open()
    page = doc.new_page(width=180, height=80)
    page.insert_text((10, 35), "(123)")
    models = MagicMock()
    models.detect.return_value = [("table", (0, 0, 350, 150))]
    # Both cells contain identical character counts, but the amount changed.
    with (
        patch("pdf_hybrid.page.table_html", return_value=("<td>(321)</td>", [])),
        pytest.raises(ConversionError, match="numeric"),
    ):
        convert_page(page, models, tmp_path, "assets")


def test_table_year_split_across_fonts(tmp_path):
    import pymupdf as pdf

    from pdf_hybrid.page import convert_page

    doc = pdf.open()
    page = doc.new_page(width=180, height=80)
    # An amount may be split at a font change. Joining adjacent digits here
    # must still allow the transposition guard to detect changed values.
    page.insert_text((10, 35), "20")
    page.insert_text((10 + pdf.get_text_length("20"), 35), "25", fontname="hebo")
    models = MagicMock()
    models.detect.return_value = [("table", (0, 0, 350, 150))]
    text, _ = convert_page(page, models, tmp_path, "assets")
    assert "<td>2025</td>" in text
