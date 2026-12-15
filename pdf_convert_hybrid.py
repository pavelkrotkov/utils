#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf>=1.26", "paddlepaddle>=3.2", "paddleocr[doc-parser]>=3.8", "pypdf", "psutil>=5.9", "numpy"]
# ///
"""Local layout-aware PDF conversion with selective OCR and review markers."""

import hashlib
import json
import os
import signal
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdf_paddleocr_supervisor as supervisor
from pdf_convert_paddleocr_vl import apply_thread_limit
from pdf_convert_run import Backend, ConversionError, MarkdownDirectory, execute, require_module
from pdf_hybrid_layout import extract, prose, regions, unreliable
from pdf_hybrid_paddle import Paddle
from pdf_hybrid_tables import render_table

fitz = require_module("pymupdf", "pymupdf")
np = require_module("numpy", "numpy")


def _key(page, pix, lines, rules):
    # Identical pixels can conceal distinct invisible OCR layers.
    digest = hashlib.sha256(pix.samples_mv)
    geometry = (page.cropbox, page.rotation, page.rect, lines, rules)
    digest.update(repr(geometry).encode())
    # Invalidate cached text after changes to extraction, table logic or either model adapter.
    for name in (
        "pdf_convert_hybrid",
        "pdf_hybrid_layout",
        "pdf_hybrid_paddle",
        "pdf_hybrid_tables",
    ):
        digest.update(Path(__file__).with_name(name + ".py").read_bytes())
    return digest.hexdigest()


def _crop(image, rect):
    # Pad by one point to retain punctuation at detector boundaries.
    x, y, r, b = (rect * fitz.Matrix(2, 2)).irect
    return image[max(0, y - 2) : b + 2, max(0, x - 2) : r + 2]


def _ocr(engine, image, rect, kind, flags):
    flags.append("ocr")
    text = engine.read(_crop(image, rect), kind == "table")
    # The pipeline exposes decoded text but no finish reason.
    if len(text) > 3800 or (kind == "table" and not text.endswith("</table>")):
        flags.append("possible-truncation")
    return {"doc_title": "# ", "paragraph_title": "## "}.get(kind, "") + text


def _part(engine, image, kind, rect, group, rules, flags):
    if kind in {"table", "unmatched"}:
        flags.append(kind)
    if unreliable(group):
        return _ocr(engine, image, rect, kind, flags)
    if kind == "table":
        return render_table(group, rules)
    return prose(kind, group)


def _render(engine, image, lines, rules):
    boxes = [
        (b["label"], fitz.Rect(*map(float, b["coordinate"])) / 2) for b in engine.detect(image)
    ]
    # An invisible OCR overlay can look plausible even on a garbled scan.
    visible = [item for item in lines if item.visible]
    flags = []
    parts = []
    for kind, rect, group in regions(visible, boxes):
        if kind.endswith("image") or kind in {"chart", "figure", "seal"}:
            flags.append("figure")
            if not group:
                continue
        parts.append(_part(engine, image, kind, rect, group, rules, flags))
    return "\n\n".join(parts), flags


def _source(pix, folder, key):
    # A whole-page view also preserves signatures missed by the detector.
    path = folder / f"hybrid-{key}.png"
    pix.save(str(path))
    return f"![Source page]({path.name})"


class Hybrid(Backend):
    name = "hybrid"
    description = __doc__ or "Hybrid PDF conversion"
    engine = None

    def add_arguments(self, parser):
        parser.add_argument("--cache", type=Path, help="private resumable page cache")
        parser.add_argument("--mlx-port", type=int, default=8111)
        parser.add_argument("--memory-interval", type=float, default=0)
        parser.add_argument("--memory-abort-percent", type=float)

    def validate(self, args):
        from pdf_convert_paddleocr_vl import _validate_memory_args

        _validate_memory_args(args)
        if not 1 <= args.mlx_port <= 65535:
            raise ConversionError("Invalid local MLX port")
        apply_thread_limit(4)

    def _page(self, page, cache, workspace, port):
        started = time.monotonic()
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
        lines, rules = extract(page)
        key = _key(page, pix, lines, rules)
        path = cache / f"{key}.json"
        hit = path.exists()
        if hit:
            text, flags = json.loads(path.read_text())
        else:
            if self.engine is None:
                self.engine = Paddle(port)
            # Paddle expects contiguous BGR, PyMuPDF supplies RGB.
            image = (
                np.frombuffer(pix.samples_mv, dtype=np.uint8)
                .reshape(pix.height, pix.width, 3)[:, :, ::-1]
                .copy()
            )
            text, flags = _render(self.engine, image, lines, rules)
            # An empty detector result alone is insufficient evidence of a blank page.
            # ponytail: dark pixels trigger whole-page OCR. Inspect faint scans manually.
            if not text and not flags and image.min() < 160:
                text = _ocr(self.engine, image, page.rect, "text", flags)
            # Commit complete pages only. A failed run can resume from this directory.
            with NamedTemporaryFile("w", dir=cache, delete=False) as temp:
                json.dump([text, flags], temp)
            Path(temp.name).replace(path)
        # Recreate assets on cache hits so output directories are independent.
        if flags:
            text += "\n\n" + _source(pix, workspace, key)
        # The occurrence number belongs to the input, never the cached result.
        # Keep the audit trail in Markdown comments so it travels with the page.
        note = f"page={page.number + 1} seconds={time.monotonic() - started:.2f} cached={hit} ocr={flags.count('ocr')} unmatched={flags.count('unmatched')} review={','.join(sorted(set(flags))) or 'none'}"
        print(note, flush=True)
        return f"<!-- {note} -->\n\n{text}\n\n"

    def convert(self, request):
        # Without --cache, reuse duplicates only for this conversion.
        cache = request.args.cache or request.workspace
        try:
            cache.mkdir(mode=0o700, parents=True, exist_ok=True)
            with (
                fitz.open(request.pdf_path) as doc,
                (request.workspace / "result.md").open("w") as output,
            ):
                if doc.needs_pass or not len(doc):
                    raise ConversionError("Locked or empty PDF")
                indices = (
                    request.selection.as_zero_based() if request.selection else range(len(doc))
                )
                for index in indices:
                    output.write(
                        self._page(doc[index], cache, request.workspace, request.args.mlx_port)
                    )
        except Exception as exc:
            raise ConversionError(f"Hybrid conversion failed: {exc}") from exc
        return MarkdownDirectory(request.workspace, "result")


if __name__ == "__main__":
    # Use the same exclusive worker lock as the full OCR backend.
    if os.environ.pop(supervisor.WORKER_ENV, None):
        supervisor.prepare_worker_signals()
        sys.exit(execute(Hybrid()))
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(supervisor.supervise(sys.argv[1:], Hybrid(), Path(__file__).resolve()))
