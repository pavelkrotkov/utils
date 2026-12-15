import json
from unittest.mock import MagicMock, patch

import pytest

from pdf_convert_run import ConversionError
from pdf_hybrid.ocr import mlx_recognize


def test_loopback_only_and_length_limit():
    with patch("pdf_hybrid.ocr.HTTPConnection") as client:
        with pytest.raises(ConversionError):
            mlx_recognize("http://127.0.0.1@example.org", "model", b"x", False)
        client.assert_not_called()
        response = client.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(
            {"choices": [{"finish_reason": "length", "message": {"content": "cut"}}]}
        )
        with pytest.raises(ConversionError, match="truncated"):
            mlx_recognize("http://127.0.0.1:8111/", "model", b"x", False)


def test_mlx_success_and_corrupt_text_fallback(tmp_path):
    import pymupdf as pdf

    from pdf_hybrid.ocr import LocalModels
    from pdf_hybrid.page import convert_page

    doc = pdf.open()
    page = doc.new_page(width=300, height=240)
    page.insert_text((20, 50), "(cid:33)")
    models = LocalModels(url="http://127.0.0.1:8111/")
    with (
        patch.object(models, "detect", return_value=[("text", (20, 50, 200, 110))]),
        patch("pdf_hybrid.ocr.HTTPConnection") as conn,
    ):
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(
            {"choices": [{"finish_reason": "stop", "message": {"content": "Repaired"}}]}
        )
        body, report = convert_page(page, models, tmp_path, "asset")
        assert body == "Repaired" and report["fallbacks"] == 1
        assert conn.return_value.request.call_args.args[1] == "/v1/chat/completions"


def test_cpu_retries_after_tokenizer_load_failure():
    from pdf_hybrid.ocr import LocalModels

    models = LocalModels()
    tokenizer = MagicMock()
    tokenizer.encode.return_value.ids = [1]
    tokens = MagicMock()
    tokens.Tokenizer.from_file.side_effect = [OSError("unavailable"), tokenizer]
    with (
        patch("pdf_hybrid.ocr.require_module", return_value=tokens),
        patch.object(models, "load") as load,
        patch.object(models, "pixels", return_value=b"pixels"),
    ):
        load.return_value.predict.return_value = [{"result": "recovered"}]
        with pytest.raises(OSError):
            models.recognize(None, False)
        assert models.recognize(None, False) == "recovered"
        load.assert_called_once()
