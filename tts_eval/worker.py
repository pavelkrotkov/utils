"""Inference worker: run only through the matching locked uv project."""

import importlib.metadata
import json
import sys
import time
from pathlib import Path

from common import MODELS, f5_duration_frames


def main():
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
    # Keep model loading, evaluation and inference on this same thread (MLX streams).
    if name == "f5":
        from f5_tts_mlx import cfm
        from f5_tts_mlx.utils import fetch_from_hub

        snapshot = fetch_from_hub(MODELS[name]) if config["prepare"] else Path(config["model_path"])
        # 0.2.5's factory accepts only Hub IDs. Scope its path resolver to the
        # pinned local snapshot; do not mutate Hub refs or redownload weights.
        original_resolver = cfm.fetch_from_hub
        try:
            cfm.fetch_from_hub = lambda *args, **kwargs: snapshot
            model = cfm.F5TTS.from_pretrained(MODELS[name], convert_weights=True)
        finally:
            cfm.fetch_from_hub = original_resolver
        package = "f5-tts-mlx"
    else:
        from mlx_audio.tts.utils import load_model
        from mlx_audio.utils import get_model_path

        snapshot = get_model_path(config["model_path"])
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
