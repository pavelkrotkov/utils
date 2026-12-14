#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["paddlepaddle==3.3.1", "paddleocr[doc-parser]==3.8.0", "pymupdf==2.2", "pypdf", "numpy", "psutil", "tokenizers"]
# ///
"""Local layout + native PDF text with region-level PaddleOCR-VL fallback.

uv run pdf_convert_hybrid.py input.pdf -o stage/result.md --page-range 1,3-N
"""

import hashlib
import html
import json
import os
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pdf_paddleocr_supervisor as supervisor
from pdf_convert_paddleocr_vl import apply_thread_limit
from pdf_convert_run import AlreadyWritten, Backend, ConversionError, execute
from pdf_hybrid_ocr import MODELS, LocalModels, check_url

SCALE = 2
FIGURES = {
    "image",
    "header_image",
    "footer_image",
    "chart",
    "seal",
    "figure",
    "signature",
    "gap_image",
}


@dataclass
class Region:
    label: str
    box: Any
    items: list = field(default_factory=list)


def overlap(a, b):
    return (a & b).get_area() / max(0.01, a.get_area())


def regions(boxes, spans, rules):
    import pymupdf as pdf

    from pdf_hybrid_geometry import lines

    layout = []
    for label, coords in boxes:
        r = pdf.Rect([x / SCALE for x in coords])
        if r.is_empty:
            continue
        if label == "table":
            cross = [
                q.y0
                for q in rules
                if q.width < 2 and r.x0 <= q.x0 <= r.x1 and r.y0 - 36 < q.y0 < r.y0 < q.y1
            ]
            if len(cross) >= 2:
                r.y0 = min(cross)
                joins = [
                    q.y0
                    for q in rules
                    if q.width < 2
                    and r.x0 <= q.x0 <= r.x1
                    and abs(q.y1 - r.y0) < 2
                    and 10 < q.height < 35
                ]
                if len(joins) == 2 and joins[0] == joins[1]:
                    r.y0 = min(joins)
        if any(overlap(r, b.box) > 0.88 and overlap(b.box, r) > 0.88 for b in layout):
            continue
        layout.append(Region(label, r))
    tables = [b for b in layout if b.label == "table"]
    layout = [
        b
        for b in layout
        if b.label == "table" or not any(overlap(b.box, t.box) > 0.85 for t in tables)
    ]
    missing = []
    for s in spans:
        candidates = [(overlap(s.box, b.box), b) for b in layout]
        score, b = max(candidates, default=(0, None), key=lambda x: x[0])
        if b is not None and score > 0.24:
            b.items.append(s)
        else:
            missing.append(s)
    extra = []
    for g in lines(missing):
        r = pdf.Rect(g[0].box)
        for s in g:
            r |= s.box
        if extra and -4 <= r.y0 - extra[-1].box.y1 < 4 and abs(r.x0 - extra[-1].box.x0) < 4:
            extra[-1].items.extend(g)
            extra[-1].box |= r
        else:
            extra.append(Region("reconciled", r, g))
    for b in extra:
        insert_in_order(layout, b)
    for region in layout:
        if region.items and region.label not in FIGURES and region.label != "table":
            cover = pdf.Rect(region.items[0].box)
            for item in region.items:
                cover |= item.box
            if cover.height < region.box.height * 0.5:
                region.box = cover
    return layout, sum(len(s.text.split()) for s in missing)


def insert_in_order(layout, b):
    index = next(
        (
            i
            for i, v in enumerate(layout)
            if v.box.y0 > b.box.y0 + 3 or (abs(v.box.y0 - b.box.y0) <= 3 and v.box.x0 > b.box.x0)
        ),
        len(layout),
    )
    layout.insert(index, b)


def gaps(pix, layout, rules):
    import numpy as np
    import pymupdf as pdf

    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    mask = rgb.mean(axis=2) < 175
    for r in [b.box for b in layout] + [s.box for b in layout for s in b.items] + rules:
        left, t, rgt, bot = map(round, r * SCALE)
        mask[max(0, t - 3) : bot + 3, max(0, left - 3) : rgt + 3] = False
    rows = np.flatnonzero(mask.sum(axis=1) > 3)
    bands = np.split(rows, np.flatnonzero(np.diff(rows) > 2) + 1)
    merged = []
    for band in bands:
        if len(band) < 3:
            continue
        if (
            merged
            and band[0] - merged[-1][-1] < 10
            and len(merged[-1]) < 40
            and mask[merged[-1]].sum(axis=1).max() < 24
        ):
            merged[-1] = np.concatenate([merged[-1], band])
        else:
            merged.append(band)
    for band in merged:
        if len(band) < 6:
            continue
        y, z = int(band[0]), int(band[-1]) + 1
        cols = np.flatnonzero(mask[y:z].any(axis=0))
        if not cols.size:
            continue
        left, r = int(cols[0]), int(cols[-1]) + 1
        if r - left < 8:
            continue
        box = pdf.Rect(left, y, r, z) / SCALE
        label = "gap_image" if box.height > 22 or mask[y:z, left:r].mean() > 0.65 else "gap_text"
        yield Region(label, box)


def bad_text(items):
    s = " ".join(v.text for v in items)
    return (
        not s
        or any(c == "�" or 0xE000 <= ord(c) <= 0xF8FF or ord(c) < 32 for c in s)
        or bool(re.search(r"\(cid:\d+\)|(?:Ã.|Â.){2,}", s))
    )


def paragraph(items, label):
    from pdf_hybrid_geometry import inline, lines

    groups = lines(items)
    prefix = {"doc_title": "# ", "paragraph_title": "## ", "title": "# "}.get(label, "")
    left = []
    body = []
    for g in groups:
        split = next(
            (
                i
                for i, s in enumerate(g)
                if i
                and s.box.x0 - g[i - 1].box.x1 > 10
                and g[i - 1].flags & 16
                and not s.flags & 16
            ),
            0,
        )
        if split:
            left.append(inline(g[:split]))
        body.append(inline(g[split:], not prefix))
    text = re.sub(r"(?<=-)\n(?=[A-Za-z])", "", "\n".join(body)).replace("\n", " ")
    if left:
        text = "**" + " ".join(left).replace("- ", "-") + "**\n\n" + text
    return prefix + text


def convert_page(page, models, target, asset):
    import pymupdf as pdf

    from pdf_hybrid_geometry import extract, table_html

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
    if not layout and page.get_image_info() and any(c < 175 for c in pix.samples):
        layout.append(Region("undetected_page", page.rect))
        warnings.append("review whole page OCR")
    for gap in gaps(pix, layout, rules):
        insert_in_order(layout, gap)
        warnings.append("review uncovered ink")
    if sum(len(b.items) for b in layout) != len(spans):
        raise ConversionError("Native span assignment mismatch")
    chunks = []
    for index, b in enumerate(layout):
        t = time.monotonic()
        rect = (b.box + pdf.Rect(-1, -1, 1, 1)) & page.rect
        if rect.is_empty:
            raise ConversionError("Layout outside page")
        mode = "native"
        text = ""
        if b.label in FIGURES and not b.items:
            mode = "image"
            path = Path(asset) / f"region-{index}.png"
            (target / path).parent.mkdir(parents=True, exist_ok=True)
            page.get_pixmap(matrix=matrix, clip=rect).save(target / path)
            text = f"![Figure]({path.as_posix()})"
        elif bad_text(b.items):
            if not b.items and any(
                other is not b and overlap(b.box, other.box) > 0.55 and other.items
                for other in layout
            ):
                warnings.append("overlapping detection")
                continue
            mode = "ocr"
            crop = page.get_pixmap(matrix=matrix, clip=rect)
            text = models.recognize(crop, b.label == "table")
            if b.label != "table":
                text = html.escape(text, quote=False)
                text = re.sub(r"\\\(\^\{([0-9]+)\}\\\)", r"<sup>\1</sup>", text)
                if re.match(r"^\([ivxlcdm]+\) +", text, re.I):
                    text = "- " + text
                text = {"doc_title": "# ", "paragraph_title": "## "}.get(b.label, "") + text
            else:
                warnings.append("review OCR cells")
            report["fallbacks"] += 1
        elif b.label == "table":
            text, issues = table_html(b.items, rules, b.box)
            warnings.extend(issues)
        else:
            text = paragraph(b.items, b.label)
        if mode == "ocr" and text in chunks:
            warnings.append("possible duplicate OCR")
        if mode == "native":
            from collections import Counter

            source = "".join(s.text for s in b.items)
            extracted = html.unescape(re.sub("<[^>]+>", "", text))
            if Counter(c for c in source if c.isalnum()) != Counter(
                c for c in extracted if c.isalnum()
            ):
                raise ConversionError("Unexplained native character mismatch")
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


def page_key(page, engine):
    import pymupdf as pdf

    pix = page.get_pixmap(matrix=pdf.Matrix(SCALE, SCALE))
    digest = hashlib.sha256(pix.samples)
    for name in ("pdf_convert_hybrid.py", "pdf_hybrid_geometry.py", "pdf_hybrid_ocr.py"):
        digest.update(Path(__file__).with_name(name).read_bytes())
    details = [
        pdf.__version__,
        engine,
        pix.width,
        pix.height,
        page.rotation,
        list(page.cropbox),
        page.get_text("rawdict", flags=pdf.TEXT_MEDIABOX_CLIP),
        page.get_drawings(),
    ]
    digest.update(json.dumps(details, default=str, sort_keys=True).encode())
    return digest.hexdigest()


def atomic(path, data):
    from tempfile import NamedTemporaryFile

    path.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(data)
            f.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def stage_page(page, models, cache, output, engine):
    start = time.monotonic()
    key = page_key(page, engine)
    folder = cache / key
    entry = folder / "result.json"
    hit = entry.is_file()
    if hit:
        data: dict[str, Any] = json.loads(entry.read_text(encoding="utf-8"))
    else:
        body, report = convert_page(page, models, folder, "img")
        images = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (folder / "img").glob("*.png")
        }
        data = dict(text=body, audit=report, images=images)
        atomic(entry, json.dumps(data).encode())
    doc_id = hashlib.sha256(output.name.encode()).hexdigest()[:20]
    relative = Path("figures") / doc_id / f"p{page.number + 1}-{key[:16]}"
    body = data["text"]
    if not isinstance(body, str):
        raise ConversionError("Invalid cache record")
    for name, checksum in data["images"].items():
        if not re.fullmatch(r"region-[0-9]+\.png", name):
            raise ConversionError("Invalid cached asset")
        image = (folder / "img" / name).read_bytes()
        if hashlib.sha256(image).hexdigest() != checksum:
            raise ConversionError("Damaged cached image")
        dest = output.parent / relative / name
        atomic(dest, image)
        if dest.read_bytes() != image:
            raise ConversionError("Asset readback failed")
        body = body.replace(f"![Figure](img/{name})", f"![Figure]({relative.as_posix()}/{name})")
    audit = dict(
        data["audit"],
        page=page.number + 1,
        key=key,
        cache_hit=hit,
        elapsed=time.monotonic() - start,
    )
    return f"<!-- page {page.number + 1} -->\n\n{body}\n\n", audit


class Hybrid(Backend):
    name = "hybrid"
    description = "Local PP-DocLayoutV3, native text, and CPU or loopback MLX recognition."

    def __init__(self):
        self.models = None
        self.engine = None

    def add_arguments(self, parser):
        parser.add_argument(
            "--cache-dir", type=Path, help="Private resumable page cache, default temporary"
        )
        parser.add_argument(
            "--model-dir",
            type=Path,
            default=MODELS,
            help="Local parent of both cached model directories",
        )
        parser.add_argument(
            "--mlx-vlm-url", help="Use MLX at http://127.0.0.1:8111/ instead of CPU for recognition"
        )
        parser.add_argument("--threads", type=int, default=4, help="CPU thread limit")
        parser.add_argument(
            "--memory-interval", type=float, default=0, help="Memory sampling interval in seconds"
        )
        parser.add_argument(
            "--memory-abort-percent",
            type=float,
            help="Stop worker at this percentage of system RAM",
        )

    def validate(self, args):
        from pdf_convert_paddleocr_vl import _validate_memory_args

        _validate_memory_args(args)
        if args.threads < 1:
            raise ConversionError("Positive thread count required")
        if args.mlx_vlm_url:
            check_url(args.mlx_vlm_url)
        if args.output and args.output.suffix.lower() != ".md":
            raise ConversionError("Use a .md output")
        apply_thread_limit(args.threads)
        os.environ.update(
            PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
            HF_HUB_OFFLINE="1",
            TRANSFORMERS_OFFLINE="1",
        )

    def convert(self, request):
        import pymupdf as pdf

        args = request.args
        engine = (args.mlx_vlm_url or "cpu", str(args.model_dir.resolve()), args.threads)
        if self.engine is not None and self.engine != engine:
            raise ConversionError("Use a new backend when changing runtime options")
        if self.models is None:
            self.models = LocalModels(args.threads, args.mlx_vlm_url, args.model_dir.resolve())
        self.engine = engine
        output = request.output_path
        cache = args.cache_dir or request.workspace
        reports = []
        parts = []
        try:
            with pdf.open(request.pdf_path) as doc:
                pages = request.selection.as_zero_based() if request.selection else range(len(doc))
                for i in pages:
                    body, report = stage_page(doc[i], self.models, cache, output, engine)
                    reports.append(report)
                    parts.append(body)
                    print(
                        f"Page {i + 1}: {report['fallbacks']} OCR, {len(report['warnings'])} warnings, {report['elapsed']:.2f}s",
                        flush=True,
                    )
            if not parts:
                raise ConversionError("Empty document")
            result = "".join(parts).encode()
            atomic(output.with_suffix(".audit.json"), json.dumps(reports, indent=2).encode())
            atomic(output, result)
            if output.read_bytes() != result:
                raise ConversionError("Markdown readback failed")
        except Exception as exc:
            raise ConversionError(
                f"Hybrid conversion stopped after {len(parts)} pages: {exc}"
            ) from exc
        return AlreadyWritten()


def main():
    os.umask(0o077)
    if os.environ.pop(supervisor.WORKER_ENV, None):
        supervisor.prepare_worker_signals()
        return execute(Hybrid())
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.default_int_handler)
    return supervisor.supervise(sys.argv[1:], Hybrid(), Path(__file__).resolve())


if __name__ == "__main__":
    sys.exit(main())
