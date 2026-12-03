"""Inference worker: run only through the matching locked uv project."""

import importlib.metadata
import json
import signal
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from audio_resources import SIGNALS, prepare_signals
from tts_eval.common import MODELS, f5_duration_frames

F5_VOCODER = "lucasnewman/vocos-mel-24khz"


def load_f5(snapshot: Path, vocoder_snapshot: Path):
    """Adapt the pinned factory to exact acoustic/vocoder snapshot paths."""
    from f5_tts_mlx import cfm

    original_resolver, original_vocos = cfm.fetch_from_hub, cfm.Vocos
    try:
        cfm.fetch_from_hub = lambda *args, **kwargs: snapshot
        cfm.Vocos = SimpleNamespace(
            from_pretrained=lambda _: original_vocos.from_pretrained(str(vocoder_snapshot))
        )
        return cfm.F5TTS.from_pretrained(MODELS["f5"], convert_weights=True)
    finally:
        cfm.fetch_from_hub, cfm.Vocos = original_resolver, original_vocos


def validate_ming_voice(voice: str | None):
    if voice:
        from mlx_audio.tts.models.bailingmm.bailingmm import _MING3_VOICE_RE

        if not _MING3_VOICE_RE.match(voice):
            raise ValueError(
                f"Ming cannot apply voice {voice!r}; use a supported ID such as US_James"
            )


def main():
    signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)
    prepare_signals()
    import mlx.core as mx
    import numpy as np
    import soundfile as sf

    # MLX otherwise retains freed buffers up to its much larger memory limit.
    # Bound reusable cache without changing weights, active tensors or precision.
    allocator = mx if hasattr(mx, "set_cache_limit") else mx.metal
    allocator.set_cache_limit(256 * 1024**2)
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    output = Path(config["directory"])
    name = config["model"]
    started = time.monotonic()
    if name == "ming":
        validate_ming_voice(config.get("voice"))
    # Keep model loading, evaluation and inference on this same thread (MLX streams).
    if name == "f5":
        from huggingface_hub import snapshot_download

        snapshot = (
            Path(
                snapshot_download(
                    MODELS[name],
                    revision=config.get("revision"),
                    allow_patterns=["model.safetensors", "duration_v2.safetensors", "*.txt"],
                )
            )
            if config["prepare"]
            else Path(config["model_path"])
        )
        vocoder_snapshot = (
            Path(
                snapshot_download(
                    F5_VOCODER,
                    revision=config.get("vocoder_revision"),
                    allow_patterns=["*.yaml", "*.safetensors"],
                )
            )
            if config["prepare"]
            else Path(config["vocoder_path"])
        )
        model = load_f5(snapshot, vocoder_snapshot)
        package = "f5-tts-mlx"
    else:
        from mlx_audio.tts.utils import load_model
        from mlx_audio.utils import get_model_path

        snapshot = get_model_path(config["model_path"], revision=config.get("revision"))
        model = load_model(str(snapshot))
        package = "mlx-audio"
    mx.eval(model.parameters())
    details = {
        "model_id": MODELS[name],
        "package": package,
        "package_version": importlib.metadata.version(package),
        "mlx_version": importlib.metadata.version("mlx"),
        "load_seconds": time.monotonic() - started,
        "snapshot_path": str(snapshot),
        "mlx_cache_limit_mib": 256,
    }
    if name == "f5":
        details["sampler"] = {"steps": 32, "method": "euler"}
        details["vocoder_model_id"] = F5_VOCODER
        details["vocoder_snapshot_path"] = str(vocoder_snapshot)
        details["vocoder_revision"] = vocoder_snapshot.name
    (output / "worker.json").write_text(json.dumps(details, indent=2), encoding="utf-8")
    if config["prepare"]:
        return

    if name == "f5":
        reference, rate = sf.read(config["reference_audio"], dtype="float32")
        if rate != 24000 or reference.ndim != 1:
            raise ValueError("F5 reference must be mono 24 kHz")
        reference = mx.array(reference)
        rms = float(mx.sqrt(mx.mean(reference**2)).item())
        if rms <= 1e-6:
            raise ValueError("Reference audio is silent")
        reference = reference * max(1, 0.1 / rms)
    verbalizer = None
    if name == "reverb":
        from verbalis import Verbalizer

        verbalizer = Verbalizer("es")
    mx.random.seed(config["seed"])
    generated = []
    for index, text in enumerate(config["chunks"]):
        start = time.monotonic()
        model_text = text
        if verbalizer is not None:
            # Native MLX does not include upstream Reverb's required verbalizer.
            model_text = " ".join(
                verbalizer.process(text).translate(str.maketrans("", "", "()[]{}")).split()
            )
        if name == "f5":
            # Explicit duration avoids a missing/English duration predictor.
            # Include reference frames, then trim them exactly as upstream does.
            ref_text = config["reference_text"]
            duration = f5_duration_frames(reference.shape[0], ref_text, text, config["speed"])
            if duration >= 4096:
                raise ValueError("F5 duration exceeds its 4096-frame limit; reduce --chunk-chars")
            wave, _ = model.sample(
                reference[None, :],
                text=[ref_text + " " + text],
                duration=duration,
                steps=32,
                method="euler",
                seed=config["seed"] + index,
            )
            wave = wave[reference.shape[0] :]
            mx.eval(wave)
            audio, rate = np.array(wave, dtype=np.float32), 24000
        else:
            options = {
                "text": model_text,
                "lang_code": "spanish" if name.startswith("qwen") else "es",
                "speed": config["speed"],
            }
            if config.get("reference_audio"):
                options.update(
                    ref_audio=config["reference_audio"], ref_text=config["reference_text"]
                )
                if verbalizer is not None:
                    options["ref_text"] = verbalizer.process(config["reference_text"])
            elif config.get("voice"):
                options["voice"] = config["voice"]
            if name.startswith("qwen") or name == "ming":
                options["max_tokens"] = 2048
            parts = []
            rate = None
            for result in model.generate(**options):
                mx.eval(result.audio)
                if rate is not None and result.sample_rate != rate:
                    raise ValueError("Backend changed sample rate within a segment")
                rate = result.sample_rate
                parts.append(np.array(result.audio, dtype=np.float32).reshape(-1))
            if not parts:
                raise ValueError("Backend returned no audio")
            if rate is None:
                raise ValueError("Backend returned no sample rate")
            audio = np.concatenate(parts)
        if audio.size == 0 or not np.isfinite(audio).all():
            raise ValueError("Backend returned empty or non-finite audio")
        filename = f"chunk-{index:04d}.wav"
        sf.write(output / filename, audio, rate, subtype="FLOAT")
        generated.append(
            {
                "index": index,
                "file": filename,
                "text": text,
                "model_text": model_text,
                "generation_seconds": time.monotonic() - start,
                "audio_seconds": len(audio) / rate,
            }
        )
        details["chunks"] = generated
        details["mlx_peak_gib"] = allocator.get_peak_memory() / 2**30
        (output / "worker.json").write_text(
            json.dumps(details, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(f"INFO: Segment {index + 1}/{len(config['chunks'])} complete", flush=True)
        allocator.clear_cache()


if __name__ == "__main__":
    main()
