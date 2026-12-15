import pymupdf as fitz

from pdf_hybrid_layout import extract
from pdf_hybrid_tables import render_table


def test_sparse_table_rotated_crop():
    doc = fitz.open()
    page = doc.new_page(width=300, height=300)
    page.set_cropbox(fitz.Rect(10, 10, 290, 290))
    for x in (80, 160):
        page.draw_line((x, 10), (x, 150))
    for y, row in enumerate([["Year", "A", "B"], ["Total", "", "(12)"]]):
        for x, value in enumerate(row):
            page.insert_text((10 + 80 * x, 30 + y * 20), value)
    # The PDF rotation changes display coordinates without moving source text.
    page.set_rotation(90)
    lines, rules = extract(page)
    assert lines[0].rect.x0 > 230
    page.set_rotation(0)
    lines, rules = extract(page)
    assert "<td>Total</td><td></td><td>(12)</td>" in render_table(lines, rules)


def test_overlap_and_unmatched():
    from pdf_hybrid_layout import regions

    doc = fitz.open()
    p = doc.new_page()
    p.insert_text((20, 30), "Once")
    p.insert_text((20, 100), "Unmatched")
    # The second detection is a duplicate, the second line has no detection.
    boxes = [("text", fitz.Rect(10, 10, 100, 40)), ("text", fitz.Rect(15, 10, 105, 40))]
    groups = regions(extract(p)[0], boxes)
    assert [line.text for _, _, lines in groups for line in lines] == ["Once", "Unmatched"]
    assert [kind for kind, _, _ in groups] == ["text", "unmatched"]


def test_hybrid_selection_cache_and_ocr(tmp_path):
    from pdf_convert_hybrid import Hybrid
    from pdf_convert_run import build_parser, run

    class Fake:
        calls = 0

        def detect(self, image):
            return [{"label": "text", "coordinate": [0, 0, 300, 100]}]

        def read(self, image, table):
            self.calls += 1
            return "Recovered"

    doc = fitz.open()
    # All pages render identically. Only two have identical text layers.
    for text in ("Skipped", "Broken", "Broken", "Different"):
        page = doc.new_page(width=200, height=100)
        page.insert_text((10, 20), text, render_mode=3)
        page.draw_rect((10, 5, 90, 40), color=(0, 0, 0))
    source = tmp_path / "test.pdf"
    doc.save(source)
    backend = Hybrid()
    backend.engine = Fake()
    args = build_parser(backend).parse_args(
        [str(source), "--page-range", "2-4", "--cache", str(tmp_path / "cache")]
    )
    output = run(backend, args).read_text()
    # A cache hit saves recognition work but must still emit the page.
    assert backend.engine.calls == 2
    assert output.count("Recovered") == 3
    assert "page=1 " not in output
    assert output.index("page=2 ") < output.index("page=3 ") < output.index("page=4 ")


def test_partial_rules_separate_wrapped_rows():
    doc = fitz.open()
    page = doc.new_page()
    page.draw_line((100, 5), (100, 160))
    for y in (45, 80, 115, 150):
        page.draw_line((10, y), (115 if y == 80 else 150, y))
        page.insert_text((10, y - 20), "Wrapped")
        page.insert_text((10, y - 7), "label")
        page.insert_text((135, y - 7), str(y))
    assert render_table(*extract(page)).count("<td>Wrapped label</td>") == 4
