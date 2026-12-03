# Local TTS evaluation on Apple Silicon

Spanish first; English/Breeze testing is deferred. Listening determines the final
quality ranking. Automated timing and memory measurements do not establish voice
quality, text fidelity, pronunciation, or a Castilian accent.

## Install

Requires Apple Silicon macOS, `uv`, and the `ffmpeg`/`ffprobe` toolchain (`brew install ffmpeg`). Python
dependencies and interpreters are managed exclusively with uv. Two independent
projects avoid changing the transcription tools' dependencies:

```bash
uv sync --frozen --project tts_eval/environments/mlx --python 3.12
uv sync --frozen --project tts_eval/environments/f5 --python 3.12
uv run audio_tts.py prepare --model ming
uv run audio_tts.py prepare --model reverb
uv run audio_tts.py prepare --model qwen
uv run audio_tts.py prepare --model f5
```

Preparation downloads into the shared Hugging Face cache and loads one model at a
time. Its JSON record pins the cached model revision and absolute snapshot path.
F5's separate Vocos model is also recorded and loaded by exact snapshot path;
refreshing the shared cache's `main` reference does not change a prepared run.
To reproduce a recorded run on a fresh machine, pass the recorded model commit
as `prepare --revision SHA`. For F5, also pass `--vocoder-revision SHA`. For example:

```bash
uv run audio_tts.py prepare --model f5 \
  --revision fa96fe1e5308f88a0ce16b97c8c47a33e40f3eb7 \
  --vocoder-revision ee89d00fac94b61e1235e0869f3e8d49711b7484
```

All measured model revisions are listed in `BENCHMARK.md`; choosing no revision
prepares the current upstream default for a new evaluation.
Keep that cache in place. Generation uses that snapshot with Hugging Face and
Transformers offline flags set; no hosted inference or text upload is used.
Preparation may download auxiliary tokenizers/codecs. The locked uv environments
must already be installed before generating offline.

| CLI model | Checkpoint/runtime | Voices and limitations |
| --- | --- | --- |
| `qwen` | Qwen3-TTS 1.7B Base BF16 / MLX-Audio 0.6.9 | Requires reference audio + transcript; no presets; numeric speed unsupported |
| `qwen-8bit` | Same Qwen Base at 8-bit / MLX-Audio 0.6.9 | Explicit memory fallback after BF16 resource failure; independently labeled results |
| `qwen-native` | Qwen3-TTS 1.7B CustomVoice BF16 / MLX-Audio 0.6.9 | Optional additional download; named voices such as Ryan; no cloning; numeric speed unsupported |
| `ming` | Ming 3.0 0.5B BF16 / MLX-Audio 0.6.9 | Native generation and acoustic-prompt cloning; built-in voice IDs; numeric speed unsupported |
| `f5` | Juanfa F5-Spanish MLX / f5-tts-mlx 0.2.5, MLX 0.22.1 | Requires reference + transcript; original checkpoint precision; 32 Euler steps; speed via duration estimate |
| `reverb` | nativ-community Reverb BF16 / MLX-Audio 0.6.9 | Bundled FP32 Higgs codec; presets and cloning; native numeric speed |

The handoff's MLX-Audio >=0.6.1 requirement matters: older Ming prompt contracts
can produce incorrect words. We pin 0.6.9. Reverb now has a native MLX port, so
PyTorch/MPS is unnecessary here. Reverb's presets in this port are
`standard_male`, `angry_male`, and `sensual_female`; they are not certified
Castilian Spanish voices. F5's card has conflicting license statements (metadata
CC BY-NC 4.0, body CC0); consult upstream before redistributing its outputs.
Reverb weights are CC BY-NC 4.0. No winner is implied by upstream benchmark claims.
Ming rejects voice labels its pinned adapter would silently ignore. Use an
accepted ID such as `US_James`; arbitrary labels such as `Ryan` do not select a
Ming voice.
F5 0.2.5 matches this Spanish checkpoint's original architecture and
`model.safetensors` name; 0.2.6 expects the newer `model_v1.safetensors` and is
incompatible with this checkpoint. The adapter resolves a pinned snapshot locally
without changing cached weight names or converting them to a different architecture.
Its published safetensors contain PyTorch EMA keys/layout, so the loader's
`convert_weights=True` mapping is required; the mapped weights retain their precision.
F5's sampler also requires MLX's older scalar-shape conversion API, so only its
separate environment pins MLX 0.22.1. Sampling uses the original F5 project's
[32-step Euler default](https://github.com/SWivid/F5-TTS/blob/main/src/f5_tts/infer/utils_infer.py).
The native Reverb adapter runs upstream's required local Verbalis Spanish text
normalization (including numbers and abbreviations), and records both the original
segment and the normalized model input for fidelity review.

## Generate

Text files and transcripts are UTF-8. Output directories are created, but existing
MP3s/run directories are never overwritten. `--language es-ES` requests Spanish;
the backends receive their supported Spanish code, which does not guarantee accent.

```bash
uv run audio_tts.py generate --model ming --text-file story.txt \
  --language es-ES --speed 1 -o tts-runs/ming/native.mp3
uv run audio_tts.py generate --model reverb --text-file story.txt \
  --voice standard_male -o tts-runs/reverb/native.mp3
uv run audio_tts.py generate --model qwen --text-file story.txt \
  --reference-audio reference.wav --reference-text reference.txt \
  -o tts-runs/qwen/clone.mp3
```

Use the same 3–10 second single-speaker recording and exact transcript for every
cloning model, without `--voice`. References are resampled to mono 24 kHz; retain
their provenance and distinguish human references from synthetic ones. Synthetic
references evaluate prompt transfer, not human voice-cloning quality. F5 has no
native preset and Qwen Base has none; do not substitute a hidden English prompt.

All backends receive identical bounded text segments (default 350 characters).
Segmentation preserves all words and punctuation, including an unterminated final
sentence. Each worker loads once and synthesizes all segments on the same thread.
This is a segmented long-form test: it does not establish single-context long-form
stability. Check joins and cross-segment voice consistency by listening. F5 rejects
durations beyond its context limit rather than silently clipping them. Qwen/Ming
also have token limits; an audio file alone does not establish that every word was
spoken. The per-segment input text is retained for fidelity review.

One global TTS lock prevents concurrent evaluation models across environments and
worktrees. The worker inherits the lock descriptor so abrupt supervisor loss does
not allow a second model to start while the first worker is still alive. The
parent samples aggregate worker physical footprint every 200 ms, including
Metal/compressed allocations on macOS. Default budget is 8 GiB; critical
system pressure stops the worker, while warning pressure remains advisory. Guards
can overshoot between samples and are not hard GPU/OS quotas. `--memory-gib` changes
the budget. MLX peak allocator memory is reported separately from physical footprint.
Ordinary cancellation allows two seconds for cleanup; memory emergencies use a
100 ms termination grace.
The worker limits MLX's reusable free-buffer cache to 256 MiB, leaving active
tensors and checkpoint precision unchanged. This avoids retaining desktop RAM for
discarded inference intermediates between allocations.

## Outputs and listening

`sample.mp3` is a two-pass EBU R128 normalized listening copy (-18 LUFS, -2 dBTP
target). `sample.run/` retains original float WAV, individual chunks, reference,
configuration, worker log, timing/memory metrics, revision, hashes and loudness
measurements. Failed inference leaves `failure.json` and partial chunks for diagnosis.
Generation time excludes model load and MP3 processing; RTF = generation seconds /
audio seconds (lower is faster). Wall time includes worker startup/load. Downloads
are measured during preparation, not included in inference RTF.
For audible clips shorter than the R128 measurement window, both passes process
one second of padding and then trim it before encoding. The MP3 preserves the
original clip duration; the benchmark records the analysis padding. Silent input
is rejected.

```bash
uv run audio_tts.py blind tts-runs/ming/native.mp3 \
  tts-runs/reverb/native.mp3 -o tts-runs/blind-native
```

Blind exports use randomized neutral names and strip identifying metadata. The
normalized MP3 audio bitstream is copied without another lossy encoding pass. The
mapping is saved outside the listening folder as `blind-native-key.json`. Keep it
and the listening folder's name unique: existing keys are never overwritten.
Attached artwork is dropped along with identifying tags. Keep the key
closed until after scoring the supplied `ratings.csv` (1–5, higher is better;
for artifacts score freedom from artifacts). Compare matching texts and speeds;
keep native and shared-reference cloning trials separate. Score naturalness,
pronunciation, prosody, Castilian accent, fidelity, consistency, and artifacts.
Listen for missing/repeated words, names, dialogue, unusual pauses, clipped endings,
noise, and voice drift. Test speed 0.85/1/1.15 where supported. Preserve failures in
the benchmark table; never assign a listening score from ASR or timing alone.

`tts-runs/` is ignored: do not publish the user's story, reference, audio, or blind
key in the PR. See `BENCHMARK.md` for this Mac's measured results.

## Verified upstream references

- [MLX-Audio](https://github.com/Neywa-Labs/mlx-audio)
- [Qwen Base](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16)
- [Ming BF16 and minimum version](https://huggingface.co/mlx-community/Ming-3.0-tts-0.5B-bf16)
- [F5 Spanish checkpoint](https://huggingface.co/Juanfa/F5-Spanish-MLX-Compat)
- [F5 MLX implementation](https://github.com/lucasnewman/f5-tts-mlx)
- [Reverb upstream](https://github.com/software-mansion-labs/Reverb-TTS)
- [Native MLX Reverb contracts](https://github.com/Neywa-Labs/mlx-audio/tree/main/mlx_audio/tts/models/reverb)
