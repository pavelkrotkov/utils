"""Portable tests for text fidelity, input rejection and listening exports."""

import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

import audio_tts
from tts_eval.common import f5_duration_frames, split_text
from tts_eval.worker import load_f5, validate_ming_voice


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
    cover = tmp_path / "cover.ppm"
    cover.write_bytes(b"P6\n1 1\n255\n\xff\x00\x00")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(first),
            "-i",
            str(cover),
            "-map",
            "0:a:0",
            "-map",
            "1:v:0",
            "-c:a",
            "copy",
            "-c:v",
            "png",
            "-disposition:v",
            "attached_pic",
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
                "-show_streams",
                "-of",
                "json",
                str(tmp_path / "blind" / name),
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        assert "Secret model" not in metadata
        assert [stream["codec_type"] for stream in json.loads(metadata)["streams"]] == ["audio"]

        assert audio_hash(tmp_path / "blind" / name) == audio_hash(key[name])
    ratings = (tmp_path / "blind" / "ratings.csv").read_text().splitlines()
    assert len(ratings) == 3
    assert not (tmp_path / "blind" / "blind-key.json").exists()


def test_empty_blind_set_does_not_create_directory(tmp_path):
    args = audio_tts.parser().parse_args(["blind", "missing.mp3", "-o", str(tmp_path / "blind")])
    with pytest.raises(ValueError):
        args.action(args)
    assert not (tmp_path / "blind").exists()


def test_existing_blind_key_is_preserved_before_any_export(tmp_path):
    sources = [tmp_path / "one.mp3", tmp_path / "two.mp3"]
    for source in sources:
        source.touch()
    key = tmp_path / "blind-key.json"
    key.write_text("earlier mapping", encoding="utf-8")
    args = audio_tts.parser().parse_args(
        ["blind", *map(str, sources), "-o", str(tmp_path / "blind")]
    )
    with pytest.raises(ValueError, match="key already exists"):
        args.action(args)
    assert key.read_text() == "earlier mapping"
    assert not (tmp_path / "blind").exists()


def test_busy_model_lock_does_not_reserve_output(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_tts.sys, "platform", "darwin")
    monkeypatch.setattr(audio_tts.os, "uname", lambda: SimpleNamespace(machine="arm64"))
    monkeypatch.setattr(audio_tts.shutil, "which", lambda name: "/fake/ffmpeg")
    monkeypatch.setattr(audio_tts.tempfile, "gettempdir", lambda: str(tmp_path))
    text = tmp_path / "text.txt"
    text.write_text("Una frase para el ensayo.", encoding="utf-8")
    (tmp_path / "ming.json").write_text(json.dumps({"snapshot_path": "/unused", "revision": "sha"}))
    args = audio_tts.parser().parse_args(
        [
            "generate",
            "--model",
            "ming",
            "--text-file",
            str(text),
            "--models-dir",
            str(tmp_path),
            "-o",
            str(tmp_path / "sample.mp3"),
        ]
    )
    lock_path = tmp_path / f"utils-audio-{audio_tts.os.getuid()}.lock"
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(RuntimeError, match="already running"):
            args.action(args)
    assert not (tmp_path / "sample.run").exists()
    assert not (tmp_path / "sample.mp3").exists()


@pytest.mark.parametrize("model", ["qwen", "qwen-8bit", "qwen-native", "ming", "reverb", "f5"])
def test_prepare_forwards_recorded_model_and_vocoder_revisions(model, monkeypatch, tmp_path):
    monkeypatch.setattr(audio_tts.sys, "platform", "darwin")
    monkeypatch.setattr(audio_tts.os, "uname", lambda: SimpleNamespace(machine="arm64"))
    monkeypatch.setattr(audio_tts.tempfile, "gettempdir", lambda: str(tmp_path))

    def prepare(command, log_path, budget, env, **kwargs):
        config = json.loads(Path(command[-1]).read_text())
        assert config["revision"] == "model-commit"
        assert config["vocoder_revision"] == ("codec-commit" if model == "f5" else None)
        worker = {"snapshot_path": str(tmp_path / "snapshots/model-commit")}
        if model == "f5":
            worker.update(
                vocoder_model_id="lucasnewman/vocos-mel-24khz",
                vocoder_snapshot_path=str(tmp_path / "snapshots/codec-commit"),
                vocoder_revision="codec-commit",
            )
        audio_tts.write_json(Path(config["directory"]) / "worker.json", worker)
        return {}

    monkeypatch.setattr(audio_tts, "supervise", prepare)
    command = [
        "prepare",
        "--model",
        model,
        "--models-dir",
        str(tmp_path / "models"),
        "--revision",
        "model-commit",
    ]
    if model == "f5":
        command += ["--vocoder-revision", "codec-commit"]
    args = audio_tts.parser().parse_args(command)
    args.action(args)
    record = json.loads((tmp_path / "models" / f"{model}.json").read_text())
    assert record["revision"] == "model-commit"
    if model == "f5":
        assert record["vocoder_revision"] == "codec-commit"


@pytest.mark.parametrize("fail", [False, True])
def test_f5_load_pins_both_snapshots_and_restores_factory(monkeypatch, tmp_path, fail):
    acoustic, vocoder = tmp_path / "acoustic-sha", tmp_path / "vocoder-sha"

    def original_resolver(repo):
        return "/mutable/main"

    original_vocos = SimpleNamespace(from_pretrained=lambda path: ("vocoder", path))
    cfm = SimpleNamespace(fetch_from_hub=original_resolver, Vocos=original_vocos)

    def factory(repo, convert_weights):
        assert cfm.fetch_from_hub(repo) == acoustic
        assert cfm.Vocos.from_pretrained("mutable-repo-id") == ("vocoder", str(vocoder))
        assert convert_weights is True
        if fail:
            raise RuntimeError("load failed")
        return "loaded model"

    cfm.F5TTS = SimpleNamespace(from_pretrained=factory)
    package = ModuleType("f5_tts_mlx")
    package.__dict__["cfm"] = cfm
    monkeypatch.setitem(audio_tts.sys.modules, "f5_tts_mlx", package)
    if fail:
        with pytest.raises(RuntimeError, match="load failed"):
            load_f5(acoustic, vocoder)
    else:
        assert load_f5(acoustic, vocoder) == "loaded model"
    assert cfm.fetch_from_hub is original_resolver
    assert cfm.Vocos is original_vocos


def test_ming_rejects_voice_that_adapter_would_ignore(monkeypatch):
    module = ModuleType("mlx_audio.tts.models.bailingmm.bailingmm")
    # The adapter exposes this exact pattern in the pinned 0.6.9 release.
    module.__dict__["_MING3_VOICE_RE"] = re.compile(
        r"^(?:(?:US|UK)_[A-Z][a-z]+|[\u4e00-\u9fff][\u4e00-\u9fff_]*)$"
    )
    monkeypatch.setitem(audio_tts.sys.modules, module.__name__, module)
    with pytest.raises(ValueError, match="cannot apply voice"):
        validate_ming_voice("Ryan")
    validate_ming_voice("US_James")
    validate_ming_voice(None)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_sub_window_speech_keeps_duration_and_silence_is_rejected(tmp_path):
    tone, silence = tmp_path / "tone.wav", tmp_path / "silence.wav"
    for source, path in [
        ("sine=frequency=440:duration=0.25", tone),
        ("anullsrc=r=48000:cl=mono:d=0.25", silence),
    ]:
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", source, str(path)],
            check=True,
        )
    output = tmp_path / "short.mp3"
    stats = audio_tts.normalize(tone, output)
    assert stats["analysis_padding_seconds"] == 1
    decoded = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(output),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    assert len(decoded) / (48000 * 4) == pytest.approx(0.25, abs=1 / 48000)
    measured = audio_tts.measure_loudness(output, analysis_padding=1)
    assert float(measured["input_i"]) == pytest.approx(-18, abs=0.2)
    with pytest.raises(ValueError, match="silent or invalid"):
        audio_tts.normalize(silence, tmp_path / "silent.mp3")
    assert not (tmp_path / "silent.mp3").exists()


@pytest.mark.parametrize("mode", ["parent-killed", "cancel-during-launch"])
def test_model_lock_lifetime_and_launch_cancellation(mode, monkeypatch, tmp_path):
    import psutil

    ready = tmp_path / "worker-pid"
    code = """
import os, signal, subprocess, sys, time
from pathlib import Path
import audio_tts
mode, directory = sys.argv[1:]
audio_tts.tempfile.gettempdir = lambda: directory
audio_tts.macos_memory = lambda: None
audio_tts.prepare_signals()
original = subprocess.Popen
def launch(*args, **kwargs):
    worker = original(*args, **kwargs)
    Path(directory, "worker-pid").write_text(str(worker.pid))
    if mode == "cancel-during-launch":
        os.kill(os.getpid(), signal.SIGTERM)
    return worker
audio_tts.subprocess.Popen = launch
worker_code = (
    "import os,signal,sys,time; from pathlib import Path; "
    "signal.pthread_sigmask(signal.SIG_UNBLOCK, [signal.SIGINT,signal.SIGTERM,signal.SIGHUP]); "
    "os.fstat(int(sys.argv[1])); Path(sys.argv[2]).write_text(str(os.getpid())); time.sleep(30)"
)
with audio_tts.model_lock() as lock:
    try:
        audio_tts.supervise(
            ["uv", "run", "--no-project", "--python", sys.executable, "python", "-c", worker_code,
             str(lock.fileno()), str(Path(directory, "worker-ready"))],
            Path(directory, "log"), 1, os.environ.copy(), lock_fd=lock.fileno(),
        )
    except KeyboardInterrupt:
        raise SystemExit(130)
"""
    parent = subprocess.Popen([sys.executable, "-c", code, mode, str(tmp_path)], cwd=audio_tts.ROOT)
    worker_pid = None
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists()
        worker_pid = int(ready.read_text())
        monkeypatch.setattr(audio_tts.tempfile, "gettempdir", lambda: str(tmp_path))
        if mode == "parent-killed":
            child_ready = tmp_path / "worker-ready"
            while not child_ready.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert child_ready.exists(), (tmp_path / "log").read_text()
            parent.kill()
            parent.wait(timeout=5)
            with pytest.raises(RuntimeError, match="already running"), audio_tts.model_lock():
                pass
        else:
            assert parent.wait(timeout=10) == 130
            assert (
                not psutil.pid_exists(worker_pid)
                or psutil.Process(worker_pid).status() == psutil.STATUS_ZOMBIE
            )
            with audio_tts.model_lock():
                pass
    finally:
        if parent.poll() is None:
            parent.terminate()
            parent.wait(timeout=5)
        if worker_pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(worker_pid, signal.SIGKILL)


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
