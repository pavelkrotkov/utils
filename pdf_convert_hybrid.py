#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.13"
# dependencies = ["paddlepaddle==3.3.1", "paddleocr[doc-parser]==3.8.0", "pymupdf==2.2", "pypdf", "numpy", "psutil", "tokenizers"]
# ///
"""Local layout + native PDF text with region-level PaddleOCR-VL fallback.

uv run pdf_convert_hybrid.py input.pdf -o stage/result.md --page-range 1,3-N
"""

import json
import os
import signal
import sys
from pathlib import Path

import pdf_paddleocr_supervisor as supervisor
from pdf_convert_paddleocr_vl import apply_thread_limit
from pdf_convert_run import AlreadyWritten, Backend, ConversionError, execute
from pdf_hybrid.ocr import MODELS, LocalModels, check_url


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

    def _runtime(self, args):
        engine = (args.mlx_vlm_url or "cpu", str(args.model_dir.resolve()), args.threads)
        if self.engine is not None and self.engine != engine:
            raise ConversionError("Use a new backend when changing runtime options")
        if self.models is None:
            self.models = LocalModels(args.threads, args.mlx_vlm_url, args.model_dir.resolve())
        self.engine = engine
        return engine

    def convert(self, request):
        args = request.args
        engine = self._runtime(args)
        output = request.output_path
        cache = args.cache_dir or request.workspace
        reports = []
        parts = []
        import pymupdf as pdf

        from pdf_hybrid.cache import atomic, stage_page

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
        except ConversionError:
            raise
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
