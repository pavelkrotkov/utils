"""Cache one complete page at a time. Materialize figures per occurrence."""

import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any

from pdf_convert_run import ConversionError
from pdf_hybrid.layout import SCALE
from pdf_hybrid.page import convert_page


def page_key(page, engine):
    import pymupdf as pdf

    pix = page.get_pixmap(matrix=pdf.Matrix(SCALE, SCALE))
    digest = hashlib.sha256(pix.samples)
    # Cache identity covers both the rendered view and hidden text. Include
    # every helper so changes to table or OCR logic invalidate stale results.
    root = Path(__file__).parent
    digest.update((root.parent / "pdf_convert_hybrid.py").read_bytes())
    for path in sorted(root.glob("*.py")):
        digest.update(path.read_bytes())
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


def _read(entry):
    # Validate the record before copying any files from a resumed run.
    # dict() also accepts a list of pairs, which is not an audit record.
    data = json.loads(entry.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), dict) for k in ("audit", "images")
    ):
        raise ConversionError("Invalid page cache metadata")
    return data


def stage_page(page, models, cache, output, engine):
    start = time.monotonic()
    key = page_key(page, engine)
    folder = cache / key
    entry = folder / "result.json"
    hit = entry.is_file()
    if hit:
        data: dict[str, Any] = _read(entry)
    else:
        body, report = convert_page(page, models, folder, "img")
        images = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in (folder / "img").glob("*.png")
        }
        data = dict(text=body, audit=report, images=images)
        atomic(entry, json.dumps(data).encode())
    # Cache keys are page-local. Figure URLs must also distinguish the
    # document and occurrence so separate outputs can share a directory.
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
