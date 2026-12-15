"""Local, single-crop PaddleOCR-VL recognition. No network discovery or redirects."""

import base64
import json
import re
from http.client import HTTPConnection
from pathlib import Path

from pdf_convert_run import ConversionError, require_module

MODELS = Path.home() / ".paddlex/official_models"
LIMIT = 4096


def check_url(url):
    # Accept a fixed authority only. Never construct a request from a URL
    # containing credentials, paths or a hostname requiring DNS.
    if (
        not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}/?", url)
        or not 0 < int(url.rstrip("/").split(":")[-1]) < 65536
    ):
        raise ConversionError("MLX requires http://127.0.0.1:PORT/.")


def prompt(table):
    return "Table Recognition:" if table else "OCR:"


def mlx_recognize(url, model, png, table):
    check_url(url)
    image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    content = [
        {"type": "image_url", "image_url": {"url": image}},
        {"type": "text", "text": prompt(table)},
    ]
    payload = dict(
        model=model,
        messages=[dict(role="user", content=content)],
        temperature=0,
        max_tokens=LIMIT,
        skip_special_tokens=not table,
        stream=False,
    )
    # HTTPConnection uses the literal loopback address without proxy or redirects.
    conn = HTTPConnection("127.0.0.1", int(url.rstrip("/").split(":")[-1]), timeout=300)
    try:
        conn.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(payload),
            {"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ConversionError(f"Local MLX returned HTTP {response.status}")
        choice = json.loads(response.read())["choices"][0]
        # A plausible last line does not prove the model reached EOS.
        if choice.get("finish_reason") != "stop":
            raise ConversionError("MLX generation truncated or incomplete")
        return choice["message"]["content"]
    finally:
        conn.close()


class LocalModels:
    def __init__(self, threads=4, url=None, root=MODELS):
        self.threads, self.url, self.root = threads, url, root
        self.layout = self.vl = self.tokenizer = None
        self.weights = root / "PaddleOCR-VL-1.6"
        if url:
            check_url(url)

    def load(self, name, model):
        path = self.root / name
        if not path.is_dir():
            raise ConversionError(f"Missing cached model: {path}")
        paddle = require_module("paddleocr", "paddleocr[doc-parser]")
        cls = paddle.LayoutDetection if name == model else paddle.DocVLM
        return cls(model_name=model, model_dir=str(path), device="cpu", cpu_threads=self.threads)

    def pixels(self, pix):
        # Paddle expects contiguous BGR input.
        np = require_module("numpy", "numpy")
        return (
            np.frombuffer(pix.samples, dtype=np.uint8)
            .reshape(pix.height, pix.width, 3)[:, :, ::-1]
            .copy()
        )

    def detect(self, pix):
        if self.layout is None:
            self.layout = self.load("PP-DocLayoutV3", "PP-DocLayoutV3")
        result = next(iter(self.layout.predict(self.pixels(pix))))
        return [(b["label"], tuple(map(float, b["coordinate"]))) for b in result["boxes"]]

    def _cpu(self, pix, table):
        # Publish both model handles together so a failed load is retryable.
        if self.vl is None:
            tokens = require_module("tokenizers", "tokenizers")
            tokenizer = tokens.Tokenizer.from_file(str(self.weights / "tokenizer.json"))
            vl = self.load(self.weights.name, "PaddleOCR-VL-1.6-0.9B")
            self.vl, self.tokenizer = vl, tokenizer
        data = {"image": self.pixels(pix), "query": prompt(table)}
        results = list(
            self.vl.predict(
                [data], max_new_tokens=LIMIT, skip_special_tokens=not table, use_cache=True
            )
        )
        raw = results[0]["result"]
        if self.tokenizer is None:
            raise ConversionError("Missing tokenizer")
        # The CPU predictor returns no finish reason. Reserve room for special
        # tokens and reject output close to the generation budget.
        if len(self.tokenizer.encode(raw).ids) >= LIMIT - 4:
            raise ConversionError("CPU generation possibly truncated")
        return raw

    def recognize(self, pix, table):
        if self.url:
            raw = mlx_recognize(self.url, str(self.weights), pix.tobytes("png"), table)
        else:
            raw = self._cpu(pix, table)
        raw = raw.strip().removesuffix("</s>").strip()
        # Reject obvious decoding loops before persisting any result.
        if not raw or re.search(r"(.{12,80})\1{4,}", raw[-800:]):
            raise ConversionError("Empty or repetitive recognition result")
        return _table(raw) if table else raw


def _table(raw):
    # Refuse incomplete OTSL rows before conversion can pad them silently.
    if (
        not raw.endswith("<nl>")
        or len({len(re.findall(r"<[felux]cel>", r)) for r in raw.split("<nl>") if r.strip()}) != 1
    ):
        raise ConversionError("Irregular or truncated OCR table")
    utils = require_module("paddlex.inference.pipelines.paddleocr_vl.utils", "paddlex")
    raw = utils.convert_otsl_to_html(raw)
    if not raw or "</td>" not in raw:
        raise ConversionError("Empty OCR table")
    return raw
