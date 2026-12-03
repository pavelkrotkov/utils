"""Portable tests for text fidelity, input rejection and listening exports."""

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import audio_tts
from tts_eval.common import f5_duration_frames, split_text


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


def test_f5_tiny_utterance_has_samples_after_reference_trim():
    samples = 24000 * 5 + 255
    frames = f5_duration_frames(samples, "Referencia larga " * 1000, "Sí", 100)
    assert frames * 256 > samples


@pytest.mark.parametrize("model", ["qwen", "qwen-8bit", "ming"])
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


@pytest.mark.parametrize("transcript", ["", " \n\t"])
def test_empty_clone_transcript_is_rejected_before_worker_launch(transcript, monkeypatch, tmp_path):
    monkeypatch.setattr(audio_tts.sys, "platform", "darwin")
    monkeypatch.setattr(audio_tts.os, "uname", lambda: SimpleNamespace(machine="arm64"))
    monkeypatch.setattr(audio_tts.shutil, "which", lambda name: "/fake/ffmpeg")
    text = tmp_path / "text.txt"
    text.write_text("Una frase para el ensayo.", encoding="utf-8")
    reference_text = tmp_path / "reference.txt"
    reference_text.write_text(transcript, encoding="utf-8")
    args = audio_tts.parser().parse_args(
        [
            "generate",
            "--model",
            "f5",
            "--text-file",
            str(text),
            "--reference-audio",
            str(tmp_path / "reference.wav"),
            "--reference-text",
            str(reference_text),
            "-o",
            str(tmp_path / "sample.mp3"),
        ]
    )
    with pytest.raises(ValueError, match="Reference transcript is empty"):
        args.action(args)
    assert not (tmp_path / "sample.run").exists()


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
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(first),
            "-c:a",
            "copy",
            "-metadata",
            "artist=Secret model",
            str(second),
        ],
        check=True,
    )
    assert original.read_bytes() == before
    args = audio_tts.parser().parse_args(
        ["blind", str(first), str(second), "-o", str(tmp_path / "blind")]
    )
    args.action(args)
    key = json.loads((tmp_path / "blind-key.json").read_text())
    assert set(key.values()) == {str(first), str(second)}
    assert sorted(key) == ["sample-01.mp3", "sample-02.mp3"]

    def audio_hash(path):
        return subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:a:0",
                "-c:a",
                "copy",
                "-f",
                "hash",
                "-hash",
                "sha256",
                "-",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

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

        assert audio_hash(tmp_path / "blind" / name) == audio_hash(key[name])
    ratings = (tmp_path / "blind" / "ratings.csv").read_text().splitlines()
    assert len(ratings) == 3
    assert not (tmp_path / "blind" / "blind-key.json").exists()


def test_empty_blind_set_does_not_create_directory(tmp_path):
    args = audio_tts.parser().parse_args(["blind", "missing.mp3", "-o", str(tmp_path / "blind")])
    with pytest.raises(ValueError):
        args.action(args)
    assert not (tmp_path / "blind").exists()


def test_memory_budget_stops_worker_and_preserves_log(monkeypatch, tmp_path):
    import psutil

    worker = SimpleNamespace(pid=42, poll=lambda: None)
    process = SimpleNamespace(
        children=lambda **kwargs: [], memory_info=lambda: SimpleNamespace(rss=2**30)
    )
    stopped = []
    monkeypatch.setattr(audio_tts, "macos_memory", lambda: None)
    monkeypatch.setattr(audio_tts.subprocess, "Popen", lambda *args, **kwargs: worker)
    monkeypatch.setattr(psutil, "Process", lambda pid: process)
    monkeypatch.setattr(
        audio_tts,
        "stop_worker",
        lambda worker, **kwargs: stopped.append((worker.pid, kwargs["grace"])),
    )
    log = tmp_path / "worker.log"
    with pytest.raises(RuntimeError, match="worker budget exceeded"):
        audio_tts.supervise(["fake"], log, 0.5, {})
    assert stopped == [(42, 0.1)]
    assert log.exists()


def test_ordinary_cancellation_allows_worker_cleanup(monkeypatch, tmp_path):
    import psutil

    def cancelled():
        raise KeyboardInterrupt

    worker = SimpleNamespace(pid=42, poll=cancelled)
    stopped = []
    monkeypatch.setattr(audio_tts, "macos_memory", lambda: None)
    monkeypatch.setattr(audio_tts.subprocess, "Popen", lambda *args, **kwargs: worker)
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace())
    monkeypatch.setattr(
        audio_tts,
        "stop_worker",
        lambda worker, **kwargs: stopped.append((worker.pid, kwargs["grace"])),
    )
    with pytest.raises(KeyboardInterrupt):
        audio_tts.supervise(["fake"], tmp_path / "worker.log", 8, {})
    assert stopped == [(42, 2.0)]


def test_critical_pressure_checked_even_if_process_disappears(monkeypatch, tmp_path):
    import psutil

    worker = SimpleNamespace(pid=42, poll=lambda: None)

    def children(**kwargs):
        raise psutil.NoSuchProcess(42)

    pressure = iter([1, 1, 4])
    stopped = []
    monkeypatch.setattr(
        audio_tts, "macos_memory", lambda: SimpleNamespace(pressure=lambda: next(pressure))
    )
    monkeypatch.setattr(audio_tts.subprocess, "Popen", lambda *args, **kwargs: worker)
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(children=children))
    monkeypatch.setattr(
        audio_tts, "stop_worker", lambda worker, **kwargs: stopped.append(worker.pid)
    )
    with pytest.raises(RuntimeError, match="critical macOS pressure"):
        audio_tts.supervise(["fake"], tmp_path / "worker.log", 8, {})
    assert stopped == [42]
