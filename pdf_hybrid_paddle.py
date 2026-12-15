"""Local layout detector and lazy crop recognition on the loopback MLX server."""

import os
from functools import cached_property
from pathlib import Path

import numpy as np

from pdf_convert_run import ConversionError, require_module

MODELS = Path.home() / ".paddlex/official_models"


class Paddle:
    def __init__(self, port):
        self.port = port
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
        self.api = require_module("paddleocr", "paddleocr[doc-parser]")
        self.layout = self.api.LayoutDetection(
            model_name="PP-DocLayoutV3",
            model_dir=str(MODELS / "PP-DocLayoutV3"),
            device="cpu",
            cpu_threads=4,
        )

    @cached_property
    def vl(self):
        return self.api.PaddleOCRVL(
            pipeline_version="v1.6",
            device="cpu",
            cpu_threads=4,
            use_queues=False,
            use_layout_detection=False,
            vl_rec_backend="mlx-vlm-server",
            vl_rec_server_url=f"http://127.0.0.1:{self.port}/",
            vl_rec_api_model_name=str(MODELS / "PaddleOCR-VL-1.6"),
        )

    def detect(self, image):
        return next(iter(self.layout.predict(image)))["boxes"]

    def read(self, image, table):
        result = next(
            self.vl.predict_iter(
                input=np.ascontiguousarray(image),
                prompt_label="table" if table else "ocr",
                max_new_tokens=4096,
            )
        )
        text = "\n".join(b.content for b in result["parsing_res_list"]).strip()
        if not text:
            raise ConversionError("Empty OCR crop. Inspect the selected page.")
        return text
