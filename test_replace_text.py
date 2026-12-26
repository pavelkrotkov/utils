import subprocess
import xml.etree.ElementTree as etree
from pathlib import Path
from zipfile import ZipFile

import pymupdf as fitz


def run(*args):
    return subprocess.run(
        ["uv", "run", Path(__file__).with_name("replace_text.py"), *args], check=False
    ).returncode


def test_batch(tmp_path):
    pdf = tmp_path / "OLd.sample.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "Old. OLD. oldX")
        doc.save(pdf)
    epub = tmp_path / "book.epub"
    with ZipFile(epub, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr(
            "ch.xhtml",
            "<html><body><p>o<b>LD.</b>Old.</p><script>Old.</script><p>old<!-- note -->X<b>.</b><?note x?>Old.</p></body></html>",
        )
    files = [str(pdf), str(epub)]
    assert run(*files, "old.", "NeW") == 0
    assert not pdf.exists()
    pdf = tmp_path / "NeWsample.pdf"
    unchanged = pdf.read_bytes()
    collision = tmp_path / "takensample.pdf"
    collision.write_bytes(b"keep")
    assert run(pdf, "new", "taken") == 2
    assert collision.read_bytes() == b"keep" and pdf.read_bytes() == unchanged
    assert run(pdf, "sample", "Book") == 0
    pdf = tmp_path / "NeWBook.pdf"
    assert pdf.read_bytes() == unchanged
    files = [str(pdf), str(epub)]
    with fitz.open(pdf) as doc:
        text = doc[0].get_text()
        assert text.count("NeW") == 2 and "oldX" in text and "old." not in text.lower()
    with ZipFile(epub) as book:
        root = etree.fromstring(book.read("ch.xhtml"))
        assert "".join(root[0][0].itertext()) == "NeWNeW"
        assert "".join(root[0][2].itertext()) == "oldX.NeW"
        assert root.findtext(".//script") == "Old."
    unchanged = pdf.read_bytes()
    assert run(*files, "missing", "") == 1
    assert pdf.read_bytes() == unchanged
    assert run(epub, "BOOK", "Book") == 0
    epub = tmp_path / "Book.epub"
    assert epub in tmp_path.iterdir()
    assert run(epub, "book", "") == 2
    assert epub.exists()
    epub.write_bytes(b"broken")
    assert run(str(epub), str(pdf), "new", "") == 2
    assert epub.read_bytes() == b"broken"
    with fitz.open(tmp_path / "Book.pdf") as doc:
        assert doc[0].get_text().strip() == "oldX"

    for kind in ("linked", "invisible"):
        protected_path = tmp_path / f"{kind}.pdf"
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_text((72, 72), "Old", render_mode=3 if kind == "invisible" else 0)
            if kind == "linked":
                page.insert_link(
                    {
                        "kind": fitz.LINK_URI,
                        "from": page.search_for("Old")[0],
                        "uri": "https://example.org",
                    }
                )
            doc.save(protected_path)
        original = protected_path.read_bytes()
        assert run(protected_path, "old", "New") == 2
        assert protected_path.read_bytes() == original
        marked_path = protected_path.rename(tmp_path / f"{kind} (Old).pdf")
        assert run(marked_path, "old", "") == 2
        assert not marked_path.exists()
        assert protected_path.read_bytes() == original


def test_watermarks(tmp_path):
    terms = tmp_path / "marks.txt"
    terms.write_text("\ufeffmark\n\nMark.org\nReader's Copy\n", encoding="utf-8")
    pdf = tmp_path / "Title ( ‘m A'rK.org’ ).pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((72, 72), "M a'r k.org ReaderS Copy")
        doc.save(pdf)
    epub = tmp_path / "Novel (1999) ( R ead’er s Copy ).epub"
    with ZipFile(epub, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr("ch.xhtml", "<html><body>m <b>A’ r</b>K.org markXorg</body></html>")
    assert run("--list", terms, "--loose", pdf, epub, "") == 0
    with fitz.open(tmp_path / "Title.pdf") as doc:
        assert not doc[0].get_text().strip()
    with ZipFile(tmp_path / "Novel (1999).epub") as book:
        assert "".join(etree.fromstring(book.read("ch.xhtml")).itertext()).strip() == "Xorg"

    terms.write_text("mark\n(mark) Press\nCopy \nWORKSHOP\n", encoding="utf-8")
    source = tmp_path / "Second (mark) Press.pdf"
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), "Copyright Copy WORKSHOP, 2024", fontsize=12)
        for xref in page.get_contents():
            data = doc.xref_stream(xref)
            assert b"502c" in data.lower()
            doc.update_stream(
                xref, data.replace(b"502c", b"50>180<2c").replace(b"502C", b"50>180<2C")
            )
        doc.save(source)
    assert run("--list", terms, source, "") == 0
    with fitz.open(tmp_path / "Second.pdf") as doc:
        assert "".join(doc[0].get_text().split()) == "Copyright,2024"
