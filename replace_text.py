#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf==1.26.7", "lxml>=5", "regex"]
# ///
"""Edit PDF and EPUB contents and filenames in place without backups. Match literal text case-insensitively.
Insert the replacement exactly as typed. Use '' to delete.
Example: uv run replace_text.py --loose --list marks.txt book.pdf book.epub ''"""

import argparse
import io
import shutil
import sys
import tempfile
from bisect import bisect_right
from functools import cache
from itertools import accumulate
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pymupdf as fitz
import regex as re  # ty: ignore[import-not-found]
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
    events = etree.iterwalk(body, events=("start", "end", "comment", "pi"))
    for event, el in events:
        tag = etree.QName(el).localname.lower() if isinstance(el.tag, str) else ""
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


def epub(src_path, dst_path, pattern, new):
    count = 0
    with ZipFile(src_path) as book, ZipFile(dst_path, "w") as out:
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


class ProtectedMatch(ValueError):
    """The original PDF can be renamed but its contents must stay intact."""


def pdf(src_path, dst_path, pattern, new):
    count = 0
    flags = fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES
    with fitz.open(src_path) as doc:
        if doc.needs_pass or doc.get_sigflags() > 0 or doc.metadata["encryption"]:
            raise ValueError("Password-protected or signed PDF")
        for page in doc:
            if any(page.annots(types=[fitz.PDF_ANNOT_REDACT])):
                raise ValueError("PDF contains pending redactions")
            links = [link["from"] for link in page.get_links()]
            edits = []
            for block in page.get_text("rawdict", flags=flags)["blocks"]:
                for line in block.get("lines", []):
                    chars = [(c, s) for s in line["spans"] for c in s["chars"]]
                    for m in pattern.finditer("".join(c["c"] for c, _ in chars)):
                        if tuple(line["dir"]) != (1, 0):
                            raise ProtectedMatch(f"Rotated match on page {page.number + 1}")
                        first, span = chars[m.start()]
                        box = fitz.Rect(first["bbox"])
                        for char, style in chars[m.start() : m.end()]:
                            if not style["alpha"] or not (style["char_flags"] & 0x18):
                                raise ProtectedMatch(
                                    f"Invisible text match on page {page.number + 1}"
                                )
                            box |= fitz.Rect(char["bbox"])
                        if any(box.intersects(link) for link in links):
                            raise ProtectedMatch(f"Linked text match on page {page.number + 1}")
                        # Only touch the middle of the glyphs to spare adjacent lines.
                        left = fitz.Rect(first["bbox"]).width * 0.4
                        right = fitz.Rect(chars[m.end() - 1][0]["bbox"]).width * 0.4
                        dy = box.height * 0.4
                        width = box.width
                        box += (left, dy, -right, -dy)
                        page.add_redact_annot(box, fill=False, cross_out=False)
                        edits.append((first["origin"], span, width))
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
            doc.save(dst_path, garbage=4, deflate=True)
    return count


def patterns(terms, loose):
    separator = r"[\s'‘’ʼ]"
    if loose:
        terms = [re.sub(separator, "", term) for term in terms]
    if not terms or not all(terms):
        raise ValueError("Each search term must contain searchable characters")
    alternatives = [
        (separator + "*").join(map(re.escape, term)) if loose else re.escape(term)
        for term in dict.fromkeys(terms)
    ]
    body = "(?:" + "|".join(alternatives) + ")"
    padding = separator + "*" if loose else r"\s*"
    return re.compile(body, re.I | re.POSIX), re.compile(
        rf"\({padding}{body}{padding}\)|{body}", re.I | re.POSIX
    )


def edit_file(target_path, pattern, name_pattern, new):
    edit = {".pdf": pdf, ".epub": epub}.get(target_path.suffix.lower())
    if not edit or not target_path.is_file():
        raise ValueError("Expected an existing PDF or EPUB")
    stem = name_pattern.sub(lambda _: new, target_path.stem)
    if not new and stem != target_path.stem:
        stem = stem.strip()
    if not stem:
        raise ValueError("Replacement would leave an empty filename")
    dest_path = target_path.with_name(stem + target_path.suffix)
    rename = stem != target_path.stem
    # On case-insensitive volumes a case-only rename refers to the same entry.
    same_entry = (
        rename
        and dest_path.exists()
        and not dest_path.is_symlink()
        and dest_path.samefile(target_path)
        and target_path.stat().st_nlink == 1
    )
    with tempfile.TemporaryDirectory(dir=target_path.parent) as tmp:
        scratch_path = Path(tmp) / target_path.name
        skipped = None
        try:
            count = edit(target_path, scratch_path, pattern, new)
        except ProtectedMatch as exc:
            if not rename:
                raise
            skipped = str(exc)
            count = 0
        if count:
            verify_output(target_path, scratch_path)
            shutil.copymode(target_path, scratch_path)
        if rename and not same_entry:
            # Exclusive creation protects existing destinations, including broken symlinks.
            dest_path.hardlink_to(scratch_path if count else target_path)
            target_path.unlink()
        else:
            if same_entry:
                target_path.rename(dest_path)
            if count:
                scratch_path.replace(dest_path)
    return count, dest_path, skipped


def verify_output(target_path, scratch_path):
    if target_path.suffix.lower() == ".pdf":
        with fitz.open(target_path) as original, fitz.open(scratch_path) as result:
            if result.is_repaired or result.page_count != original.page_count:
                raise ValueError("PDF failed verification")
            for page in result:
                page.get_text()
    else:
        with ZipFile(scratch_path) as book:
            if book.testzip() is not None:
                raise ValueError("EPUB failed verification")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        usage="%(prog)s [--loose] FILE [FILE ...] OLD NEW\n       %(prog)s [--loose] --list TXT FILE [FILE ...] NEW",
    )
    parser.add_argument(
        "--list", type=Path, metavar="TXT", help="Read search terms from UTF-8 TXT instead of OLD"
    )
    parser.add_argument(
        "--loose", action="store_true", help="Ignore whitespace and apostrophes between characters"
    )
    parser.add_argument("files", nargs="+", metavar="FILE")
    parser.add_argument("new", metavar="NEW")
    args = parser.parse_args(argv)
    if any(c in args.new for c in "\r\n"):
        parser.error("Supply a single-line replacement")
    try:
        if args.list:
            lines = args.list.read_text(encoding="utf-8-sig").splitlines()
            terms = [line for line in lines if line.strip()]
        else:
            if len(args.files) < 2:
                parser.error("Expected FILE [FILE ...] OLD NEW or --list TXT FILE [FILE ...] NEW")
            terms = [args.files.pop()]
        pattern, name_pattern = patterns(terms, args.loose)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    seen = set()
    failed = False
    total = 0
    for src_path in map(Path, args.files):
        try:
            resolved_path = src_path.resolve()
            if (
                src_path.is_symlink()
                and name_pattern.sub(lambda _: args.new, resolved_path.stem) != resolved_path.stem
            ):
                raise ValueError("Pass the file directly to rename a symlinked file")
            if resolved_path in seen:
                continue
            seen.add(resolved_path)
            count, dest_path, skipped = edit_file(resolved_path, pattern, name_pattern, args.new)
            seen.add(dest_path)
            if skipped:
                failed = True
                print(
                    f"{src_path} → {dest_path.name}: contents unchanged ({skipped})",
                    file=sys.stderr,
                )
                continue
            total += count + (dest_path.name != resolved_path.name)
            print(
                f"{src_path}: {count} text replacement(s)"
                + (f" → {dest_path.name}" if dest_path.name != resolved_path.name else "")
            )
        except Exception as exc:
            failed = True
            print(f"{src_path}: {exc}", file=sys.stderr)
    return 2 if failed else 0 if total else 1


if __name__ == "__main__":
    sys.exit(main())
