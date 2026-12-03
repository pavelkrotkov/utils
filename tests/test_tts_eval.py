"""Portable tests for text fidelity, input rejection and listening exports."""

import json
import shutil
import subprocess

import pytest

import audio_tts
from tts_eval.common import split_text


@pytest.mark.parametrize(
    "text",
    [
        "¿Dónde está él? Aquí. Un final sin puntuación",
        "Él está. " * 100 + "Última palabra",
        "Una frase larguísima " * 40,
        'Ella dijo: «Sí». Después: "No". Y volvió… Fin',
    ],
)
def test_segmentation_preserves_every_word_and_unterminated_tail(text):
    chunks = split_text(text, 60)
    assert " ".join(chunks) == " ".join(text.split())
    assert all(0 < len(chunk) <= 60 for chunk in chunks)


def test_overlong_word_is_rejected_instead_of_lost():
    with pytest.raises(ValueError, match="word exceeds"):
        split_text("a" * 61, 60)


@pytest.mark.parametrize("model", ["qwen", "ming"])
def test_unsupported_speed_rejected_before_loading(model, monkeypatch, tmp_path):
    monkeypatch.setattr(audio_tts.sys, "platform", "darwin")
    monkeypatch.setattr(audio_tts.os, "uname", lambda: type("U", (), {"machine": "arm64"})())
    monkeypatch.setattr(audio_tts.shutil, "which", lambda name: "/fake/ffmpeg")
    args = audio_tts.parser().parse_args(
        [
            "generate",
            "--model",
            model,
            "--text-file",
            "unused",
            "--speed",
            "1.2",
            "-o",
            str(tmp_path / "sample.mp3"),
        ]
    )
    with pytest.raises(ValueError, match="ignores numeric speed"):
        args.action(args)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_normalize_and_blind_export_strip_identifying_metadata(tmp_path):
    original = tmp_path / "original.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=4",
            "-metadata",
            "artist=Secret model",
            str(original),
        ],
        check=True,
    )
    before = original.read_bytes()
    first, second = tmp_path / "first.mp3", tmp_path / "second.mp3"
    audio_tts.normalize(original, first)
    shutil.copyfile(first, second)
    assert original.read_bytes() == before
    args = audio_tts.parser().parse_args(
        ["blind", str(first), str(second), "-o", str(tmp_path / "blind")]
    )
    args.action(args)
    key = json.loads((tmp_path / "blind-key.json").read_text())
    assert set(key.values()) == {str(first), str(second)}
    assert sorted(key) == ["sample-01.mp3", "sample-02.mp3"]
    for name in key:
        metadata = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-show_format",
                "-of",
                "json",
                str(tmp_path / "blind" / name),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "Secret model" not in metadata
    ratings = (tmp_path / "blind" / "ratings.csv").read_text().splitlines()
    assert len(ratings) == 3
    assert not (tmp_path / "blind" / "blind-key.json").exists()


def test_empty_blind_set_does_not_create_directory(tmp_path):
    args = audio_tts.parser().parse_args(["blind", "missing.mp3", "-o", str(tmp_path / "blind")])
    with pytest.raises(ValueError):
        args.action(args)
    assert not (tmp_path / "blind").exists()
