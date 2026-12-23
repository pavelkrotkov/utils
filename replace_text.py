#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf==1.26.7", "lxml>=5"]
# ///
"""Edit PDF and EPUB contents and filenames in place without backups. Match literal text case-insensitively.
Insert the replacement exactly as typed. Use '' to delete."""

import argparse
import io
import re
import shutil
import sys
import tempfile
from bisect import bisect_right
from functools import cache
from itertools import accumulate
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pymupdf as fitz
from lxml import etree  # ty: ignore[missing-module-member]
from lxml.html.defs import block_tags


def edit_body(body, pattern, replacement):
    """Match across inline tags. Put new text in the first matched text node."""
    boundaries = block_tags | {
        "img",
        "br",
        "td",
        "th",
        "tr",
        "figure",
        "figcaption",
        "aside",
        "section",
        "article",
    }
    nodes = []
    count = 0
    events = etree.iterwalk(body, events=("start", "end"))
    for event, el in events:
        tag = etree.QName(el).localname.lower()
        skip = tag in {"script", "style", "svg", "math"}
        if skip and event == "start":
            events.skip_subtree()
        if nodes and (skip or tag in boundaries or el is body):
            count += replace_run(nodes, pattern, replacement)
            nodes.clear()
        key = "text" if event == "start" else "tail"
        if (not skip or key == "tail") and getattr(el, key):
            nodes.append((el, key))
    return count


def replace_run(nodes, pattern, new):
    """Map offsets back to XML text and tail fields before editing right to left."""
    parts = [getattr(node, key) for node, key in nodes]
    starts = list(accumulate(map(len, parts), initial=0))
    matches = list(pattern.finditer("".join(parts)))
    for match in reversed(matches):
        first = bisect_right(starts, match.start()) - 1
        last = bisect_right(starts, match.end() - 1) - 1
        prefix = parts[first][: match.start() - starts[first]]
        suffix = parts[last][match.end() - starts[last] :]
        if first == last:
            parts[first] = prefix + new + suffix
        else:
            parts[first] = prefix + new
            parts[first + 1 : last] = [""] * (last - first - 1)
            parts[last] = suffix
    for (node, key), part in zip(nodes, parts, strict=True):
        setattr(node, key, part)
    return len(matches)


def epub(src, dst, pattern, new):
    count = 0
    with ZipFile(src) as book, ZipFile(dst, "w") as out:
        out.writestr("mimetype", book.read("mimetype"), compress_type=ZIP_STORED)
        for item in book.infolist():
            if item.filename == "mimetype":
                continue
            data = book.read(item)
            if item.filename.lower().endswith((".xhtml", ".html", ".htm")):
                parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
                try:
                    tree = etree.parse(io.BytesIO(data), parser)
                except etree.XMLSyntaxError as exc:
                    raise ValueError(f"{item.filename}: {exc}") from exc
                hits = sum(
                    edit_body(body, pattern, new) for body in tree.xpath("//*[local-name()='body']")
                )
                if hits:
                    data = etree.tostring(tree, encoding="utf-8", xml_declaration=True)
                    count += hits
            out.writestr(item, data)
    return count


@cache
def replacement_font(flags, new):
    family = "cour" if flags & 8 else "tiro" if flags & 4 else "helv"
    style = {0: "", 2: "it", 16: "bo", 18: "bi"}[flags & 18]
    for name in (family[:2] + style if style else family, "china-s"):
        font = fitz.Font(name)
        if all(font.has_glyph(ord(c)) for c in new):
            return font
    raise ValueError("Unsupported character in replacement")


def pdf(src, dst, pattern, new):
    count = 0
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
    with fitz.open(src) as doc:
        if doc.needs_pass or doc.get_sigflags() > 0 or doc.metadata["encryption"]:
            raise ValueError("Password-protected or signed PDF")
        for page in doc:
            if any(page.annots(types=[fitz.PDF_ANNOT_REDACT])):
                raise ValueError("PDF contains pending redactions")
            edits = []
            for block in page.get_text("rawdict", flags=flags)["blocks"]:
                for line in block.get("lines", []):
                    chars = [(c, s) for s in line["spans"] for c in s["chars"]]
                    for m in pattern.finditer("".join(c["c"] for c, _ in chars)):
                        if tuple(line["dir"]) != (1, 0):
                            raise ValueError(f"Rotated match on page {page.number + 1}")
                        first, span = chars[m.start()]
                        box = fitz.Rect(first["bbox"])
                        for char, _ in chars[m.start() : m.end()]:
                            box |= fitz.Rect(char["bbox"])
                        # Only touch the middle of the glyphs to spare adjacent lines.
                        dx, dy = box.width * 0.04, box.height * 0.4
                        box += (dx, dy, -dx, -dy)
                        page.add_redact_annot(box, fill=False, cross_out=False)
                        edits.append((first["origin"], span, box.width))
            if not edits:
                continue
            page.apply_redactions(images=0, graphics=0)
            count += len(edits)
            if not new:
                continue
            for origin, span, width in edits:
                font = replacement_font(span["flags"], new)
                size = min(span["size"], width / max(font.text_length(new, fontsize=1), 0.001))
                writer = fitz.TextWriter(page.rect * page.derotation_matrix)
                writer.append(origin, new, font=font, fontsize=size)
                writer.write_text(page, color=fitz.sRGB_to_pdf(span["color"]))
        if count:
            doc.save(dst, garbage=4, deflate=True)
    return count


def edit_file(target, pattern, new):
    edit = {".pdf": pdf, ".epub": epub}.get(target.suffix.lower())
    if not edit or not target.is_file():
        raise ValueError("Expected an existing PDF or EPUB")
    stem = pattern.sub(lambda _: new, target.stem)
    if not stem:
        raise ValueError("Replacement would leave an empty filename")
    dest = target.with_name(stem + target.suffix)
    rename = stem != target.stem
    # On case-insensitive volumes a case-only rename refers to the same entry.
    same_entry = (
        rename
        and dest.exists()
        and not dest.is_symlink()
        and dest.samefile(target)
        and target.stat().st_nlink == 1
    )
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        scratch = Path(tmp) / target.name
        count = edit(target, scratch, pattern, new)
        if count:
            verify_output(target, scratch)
            shutil.copymode(target, scratch)
        if rename and not same_entry:
            # Exclusive creation protects existing destinations, including broken symlinks.
            dest.hardlink_to(scratch if count else target)
            target.unlink()
        else:
            if same_entry:
                target.rename(dest)
            if count:
                scratch.replace(dest)
    return count, dest


def verify_output(target, scratch):
    if target.suffix.lower() == ".pdf":
        with fitz.open(target) as original, fitz.open(scratch) as result:
            if result.is_repaired or result.page_count != original.page_count:
                raise ValueError("PDF failed verification")
            for page in result:
                page.get_text()
    else:
        with ZipFile(scratch) as book:
            if book.testzip() is not None:
                raise ValueError("EPUB failed verification")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE")
    parser.add_argument("old", metavar="OLD")
    parser.add_argument("new", metavar="NEW")
    args = parser.parse_args(argv)
    if not args.old or any(c in args.new for c in "\r\n"):
        parser.error("Supply nonempty search text and a single-line replacement")
    pattern = re.compile(re.escape(args.old), re.IGNORECASE)
    seen = set()
    failed = False
    total = 0
    for src in args.files:
        try:
            path = src.resolve()
            if src.is_symlink() and pattern.sub(lambda _: args.new, path.stem) != path.stem:
                raise ValueError("Pass the target directly to rename a symlinked file")
            if path in seen:
                continue
            seen.add(path)
            count, dest = edit_file(path, pattern, args.new)
            seen.add(dest)
            total += count + (dest != path)
            print(
                f"{src}: {count} text replacement(s)" + (f" → {dest.name}" if dest != path else "")
            )
        except Exception as exc:
            failed = True
            print(f"{src}: {exc}", file=sys.stderr)
    return 2 if failed else 0 if total else 1


if __name__ == "__main__":
    sys.exit(main())
