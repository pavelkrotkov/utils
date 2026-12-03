#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11.5"
# dependencies = ["psutil>=7"]
# ///
"""Evaluate local Spanish TTS on Apple Silicon; see tts_eval/README.md.

uv run audio_tts.py prepare --model ming
uv run audio_tts.py generate --model ming --text-file story.txt -o tts-runs/ming/sample.mp3
uv run audio_tts.py blind tts-runs/ming/sample.mp3 tts-runs/reverb/sample.mp3 -o tts-runs/blind
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import math
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from audio_resources import (
    PRESSURE_CRITICAL,
    SIGNALS,
    configure_threads,
    macos_memory,
    prepare_signals,
    stop_worker,
)
from tts_eval.common import MODELS, split_text

ROOT = Path(__file__).resolve().parent


def write_json(path: Path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def environment(model: str) -> Path:
    return ROOT / "tts_eval" / "environments" / ("f5" if model == "f5" else "mlx")


@contextlib.contextmanager
def model_lock():
    """Reserve the model before creating output or preprocessing artifacts."""
    lock_path = Path(tempfile.gettempdir()) / f"utils-audio-{os.getuid()}.lock"
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another local audio model is already running") from exc
        yield lock


def supervise(
    command: list[str], log_path: Path, budget: float, env: dict, lock_fd: int | None = None
) -> dict:
    """Sample physical footprint outside inference; stop on critical pressure."""
    import psutil

    mac = macos_memory()
    if mac and mac.pressure() == PRESSURE_CRITICAL:
        raise RuntimeError("Cannot start during critical macOS memory pressure")
    if mac and mac.pressure() != 1:
        print(
            "WARNING: macOS memory pressure is elevated; enforcing worker footprint budget",
            flush=True,
        )
    peak = 0
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
        worker = None
        grace = 2.0
        try:
            worker = subprocess.Popen(
                command,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                cwd=ROOT,
                pass_fds=() if lock_fd is None else (lock_fd,),
                start_new_session=True,
            )
            signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
            process = psutil.Process(worker.pid)
            last_update = started
            while worker.poll() is None:
                processes = []
                with contextlib.suppress(psutil.NoSuchProcess):
                    processes = [process, *process.children(recursive=True)]
                used = 0
                for child in processes:
                    with contextlib.suppress(psutil.NoSuchProcess):
                        used += mac.footprint(child.pid) if mac else child.memory_info().rss
                peak = max(peak, used)
                critical = mac and mac.pressure() == PRESSURE_CRITICAL
                if used > budget * 2**30 or critical:
                    grace = 0.1
                    reason = "critical macOS pressure" if critical else "worker budget exceeded"
                    raise RuntimeError(f"Memory guard: {reason} (peak {peak / 2**30:.2f} GiB)")
                if time.monotonic() - last_update >= 30:
                    print(
                        f"INFO: Working; elapsed {time.monotonic() - started:.0f}s, peak {peak / 2**30:.2f} GiB",
                        flush=True,
                    )
                    last_update = time.monotonic()
                time.sleep(0.2)
            if worker.returncode:
                raise RuntimeError(f"Worker exited {worker.returncode}; see {log_path}")
        finally:
            signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
            try:
                if worker is not None:
                    stop_worker(worker, grace=grace)
            finally:
                signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
    return {
        "wall_seconds": time.monotonic() - started,
        "peak_worker_gib": peak / 2**30,
        "memory_metric": "physical footprint" if mac else "RSS",
        "sample_interval_seconds": 0.2,
    }


def media(command: list[str]):
    return run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-threads", "2", *command]
    )


def measure_loudness(source: Path, analysis_padding: float = 0) -> dict:
    filters = f"apad=pad_dur={analysis_padding}," if analysis_padding else ""
    measurement = run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-threads",
            "2",
            "-i",
            str(source),
            "-af",
            filters + "loudnorm=I=-18:TP=-2:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
    ).stderr
    try:
        return json.loads(measurement[measurement.rfind("{") : measurement.rfind("}") + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"ffmpeg loudnorm produced no valid statistics: {measurement[-500:]}"
        ) from exc


def normalize(source: Path, output: Path) -> dict:
    """Two-pass EBU R128; temporary padding handles sub-window utterances."""
    stats = measure_loudness(source)
    padding = 0
    if not math.isfinite(float(stats["input_i"])) and math.isfinite(float(stats["input_tp"])):
        # R128's 400ms gate cannot measure shorter clips. Extend both passes;
        # trim the temporary padding before encoding the listening copy.
        padding = 1
        stats = measure_loudness(source, analysis_padding=padding)
    if not all(
        math.isfinite(float(stats[k])) for k in ("input_i", "input_tp", "input_lra", "input_thresh")
    ):
        raise ValueError("Cannot normalize silent or invalid audio")
    filters = (
        "loudnorm=I=-18:TP=-2:LRA=11:linear=true:"
        f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
        f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']}"
    )
    if padding:
        duration = float(
            run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(source),
                ],
                capture_output=True,
                text=True,
            ).stdout
        )
        # Both passes must see the same padded signal. Trim only after gain
        # application so loudnorm does not fall back on an unmeasurable clip.
        filters = f"apad=pad_dur={padding},{filters},atrim=duration={duration:.9f}"
    media(
        [
            "-i",
            str(source),
            "-af",
            filters,
            "-ar",
            "48000",
            "-map_metadata",
            "-1",
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(output),
        ]
    )
    return {**stats, "analysis_padding_seconds": padding}


def synthesize(args):
    if sys.platform != "darwin" or os.uname().machine != "arm64":
        raise ValueError("These environments require Apple Silicon macOS")
    prepare = args.command == "prepare"
    if prepare and args.vocoder_revision and args.model != "f5":
        raise ValueError("--vocoder-revision applies only to f5")
    if not math.isfinite(args.memory_gib) or args.memory_gib <= 0:
        raise ValueError("--memory-gib must be positive and finite")
    if not prepare:
        if not all(shutil.which(binary) for binary in ("ffmpeg", "ffprobe")):
            raise ValueError("ffmpeg and ffprobe are required")
        if args.output.suffix.lower() != ".mp3":
            raise ValueError("Output must end in .mp3")
        if not math.isfinite(args.speed) or args.speed <= 0:
            raise ValueError("Speed must be positive and finite")
        if args.speed != 1 and (args.model.startswith("qwen") or args.model == "ming"):
            raise ValueError("This backend ignores numeric speed; use speed 1.0")
        if bool(args.reference_audio) != bool(args.reference_text):
            raise ValueError("Provide both --reference-audio and --reference-text")
        if args.model in ("qwen", "qwen-8bit", "f5") and not args.reference_audio:
            raise ValueError("This model requires a reference recording and exact transcript")
        if args.reference_audio and (args.voice or args.model == "qwen-native"):
            raise ValueError("Use a cloning model without --voice when providing a reference")
        if args.model == "f5" and args.voice:
            raise ValueError("F5 has no native preset voices")
        if args.model == "qwen-native" and not args.voice:
            raise ValueError("Qwen CustomVoice requires --voice (for example Ryan)")
        text = args.text_file.read_text(encoding="utf-8").strip()
        chunks = split_text(text, args.chunk_chars)
        if not chunks:
            raise ValueError("Text file is empty")
        if args.reference_text and not args.reference_text.read_text(encoding="utf-8").strip():
            raise ValueError("Reference transcript is empty")
        directory = args.output.resolve().parent / (args.output.stem + ".run")
        if args.output.exists() or directory.exists():
            raise ValueError("Output/run directory already exists; choose a new output path")
    else:
        directory = args.models_dir.resolve() / (args.model + ".prepare")
        if directory.exists():
            directory = directory.with_name(f"{directory.name}-{time.time_ns()}")
    model_record = args.models_dir.resolve() / f"{args.model}.json"
    if not prepare:
        record = json.loads(model_record.read_text(encoding="utf-8"))
        if args.model == "f5" and "vocoder_snapshot_path" not in record:
            raise ValueError("Run prepare --model f5 again to pin its Vocos snapshot")
    with model_lock() as lock:
        directory.mkdir(parents=True)
        config: dict[str, Any] = {
            "model": args.model,
            "prepare": prepare,
            "directory": str(directory),
        }
        if prepare:
            config["model_path"] = MODELS[args.model]
            config["revision"] = args.revision
            config["vocoder_revision"] = args.vocoder_revision
        else:
            config["model_path"] = record["snapshot_path"]
            if args.model == "f5":
                config["vocoder_path"] = record["vocoder_snapshot_path"]
            config.update(
                chunks=chunks,
                speed=args.speed,
                voice=args.voice,
                seed=args.seed,
                language=args.language,
            )
            if args.reference_audio:
                reference = directory / "reference.wav"
                media(
                    [
                        "-i",
                        str(args.reference_audio.resolve()),
                        "-ac",
                        "1",
                        "-ar",
                        "24000",
                        str(reference),
                    ]
                )
                config.update(
                    reference_audio=str(reference),
                    reference_text=args.reference_text.read_text(encoding="utf-8").strip(),
                )
        write_json(directory / "config.json", config)
        configure_threads()
        env = os.environ.copy()
        env.update(HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", TOKENIZERS_PARALLELISM="false")
        if not prepare:
            env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        command = [
            "uv",
            "run",
            "--frozen",
            "--project",
            str(environment(args.model)),
            "python",
            "-m",
            "tts_eval.worker",
            str(directory / "config.json"),
        ]
        try:
            metrics = supervise(
                command, directory / "worker.log", args.memory_gib, env, lock_fd=lock.fileno()
            )
        except BaseException as exc:
            write_json(directory / "failure.json", {"error": str(exc), "model": args.model})
            raise
        if prepare:
            worker = json.loads((directory / "worker.json").read_text(encoding="utf-8"))
            snapshot = Path(worker["snapshot_path"])
            prepared_record = {
                "model_id": MODELS[args.model],
                "snapshot_path": str(snapshot),
                "revision": snapshot.name,
                **metrics,
            }
            if args.model == "f5":
                for key in ("vocoder_model_id", "vocoder_snapshot_path", "vocoder_revision"):
                    prepared_record[key] = worker[key]
            write_json(model_record, prepared_record)
            print(f"INFO: Prepared {args.model}: {model_record}")
            return
        worker = json.loads((directory / "worker.json").read_text(encoding="utf-8"))
        chunk_records = worker["chunks"]
        if len(chunk_records) != len(chunks):
            raise RuntimeError("Worker did not complete every text segment")
        listing = directory / "concat.txt"
        listing.write_text(
            "".join(f"file '{chunk['file']}'\n" for chunk in chunk_records), encoding="utf-8"
        )
        original = directory / "original.wav"
        media(
            ["-f", "concat", "-safe", "1", "-i", str(listing), "-c:a", "pcm_f32le", str(original)]
        )
        loudness = normalize(original, args.output.resolve())
        generation = sum(c["generation_seconds"] for c in chunk_records)
        duration = sum(c["audio_seconds"] for c in chunk_records)
        write_json(
            directory / "benchmark.json",
            {
                **metrics,
                **worker,
                "generation_seconds": generation,
                "audio_seconds": duration,
                "rtf": generation / duration,
                "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "mode": "clone" if args.reference_audio else "native",
                "model_revision": record["revision"],
                "speed": args.speed,
                "voice": args.voice,
                "reference_sha256": hashlib.sha256(
                    Path(config["reference_audio"]).read_bytes()
                ).hexdigest()
                if args.reference_audio
                else None,
                "loudness_measurement": loudness,
                "quality_ranking": "awaiting user listening",
            },
        )
        print(f"INFO: Saved {args.output}; original and benchmark: {directory}")


def blind(args):
    sources = [p.resolve() for p in args.samples]
    if len(sources) < 2 or len(set(sources)) != len(sources):
        raise ValueError("Provide at least two distinct samples")
    if not all(p.is_file() and p.suffix.lower() == ".mp3" for p in sources):
        raise ValueError("Blind samples must be existing MP3 files")
    key_path = args.output.parent / (args.output.name + "-key.json")
    if key_path.exists():
        raise ValueError(f"Blind key already exists: {key_path}; choose a new listening folder")
    random.SystemRandom().shuffle(sources)
    args.output.mkdir(parents=True, exist_ok=False)
    key = {}
    for index, source in enumerate(sources, 1):
        name = f"sample-{index:02d}.mp3"
        # Strip identifying tags while preserving the normalized audio bitstream.
        media(
            [
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-map_metadata",
                "-1",
                "-c:a",
                "copy",
                str(args.output / name),
            ]
        )
        key[name] = str(source)
    with key_path.open("x", encoding="utf-8") as key_file:
        json.dump(key, key_file, indent=2, ensure_ascii=False)
        key_file.write("\n")
    (args.output / "ratings.csv").write_text(
        "sample,naturalness,pronunciation,prosody,Castilian_accent,fidelity,consistency,artifacts,notes\n"
        + "".join(f"{name},,,,,,,,\n" for name in key),
        encoding="utf-8",
    )
    print(f"INFO: Blind samples: {args.output}; keep the sibling key file closed while listening")


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    for command in ("prepare", "generate"):
        s = sub.add_parser(command)
        s.add_argument("--model", choices=MODELS, required=True)
        s.add_argument("--models-dir", type=Path, default=Path("tts-runs/models"))
        s.add_argument("--memory-gib", type=float, default=8)
        if command == "prepare":
            s.add_argument(
                "--revision", help="Exact model commit SHA to restore a recorded benchmark"
            )
            s.add_argument("--vocoder-revision", help="Exact Vocos commit SHA (F5 only)")
        if command == "generate":
            s.add_argument("--text-file", type=Path, required=True)
            s.add_argument(
                "--language",
                choices=["es-ES"],
                default="es-ES",
                help="Spanish only; accent requires listening verification",
            )
            s.add_argument("--voice", help="Backend voice name; use qwen-native for Qwen presets")
            s.add_argument("--speed", type=float, default=1)
            s.add_argument("--reference-audio", type=Path)
            s.add_argument(
                "--reference-text", type=Path, help="UTF-8 file with exact reference transcript"
            )
            s.add_argument("--chunk-chars", type=int, default=350)
            s.add_argument("--seed", type=int, default=42)
            s.add_argument("-o", "--output", type=Path, required=True)
        s.set_defaults(action=synthesize)
    s = sub.add_parser("blind")
    s.add_argument("samples", type=Path, nargs="+")
    s.add_argument("-o", "--output", type=Path, required=True)
    s.set_defaults(action=blind)
    return p


def main():
    args = parser().parse_args()
    if args.command in ("prepare", "generate"):
        prepare_signals()
    try:
        args.action(args)
    except KeyboardInterrupt:
        print("ERROR: Cancelled; worker stopped", file=sys.stderr)
        raise SystemExit(130) from None
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
