# Spanish TTS benchmark on the M4 Air

Measured December 2–3, 2026 on a MacBook Air M4, 16 GB unified memory,
macOS 27.0.1, uv 0.13.10 and FFmpeg 9.1. Models ran sequentially through native
MLX; most desktop apps were closed before the main RNE-reference phase.

The target is “ÉL” by Marina Perezagua, the first story in the user-provided
*10 de 30* (2019, volume 1) Spanish EPUB: 1,981 whitespace-separated words and
21 paragraphs. The short passage is its opening paragraph (135 words).
Biography, interview, heading and subtitle are excluded. Text, audio, reference
files and blind keys remain in ignored `tts-runs/`, outside Git.

The shared human reference is [Noticias RNE, December 2 at 13:00](https://www.rtve.es/play/audios/noticias-rne/noticias-rne-02122026-1300h/17340902/),
cropped at 18.75–23.80 s: 5.05 s and 18 words. Two local Whisper passes agree on
those words; the presenter's identity is unverified. All comparison recordings
are synthetic TTS. Earlier macOS Mónica synthetic-reference trials are retained
separately and are not mixed into the tables below.

## Matched human-reference samples

All four receive identical target text, reference waveform and eight external
160-character-bounded segments, with seed 42. Original float WAVs are retained.
RTF = generation loop seconds / generated audio seconds; lower is faster, not a
quality score. Generation includes segment writes, excludes model load and MP3
processing. Peak is aggregate worker physical footprint sampled every 200 ms,
including Metal/compressed allocations, not a hard GPU/OS quota.

| Model | Audio s | Generation s | RTF | Peak GiB | MP3 LUFS | ASR proxy WER |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen Base 1.7B 8-bit | 40.88 | 28.33 | 0.693 | 7.47 | -18.09 | 0.00% |
| Ming 0.5B BF16 | 41.10 | 27.26 | 0.663 | 3.45 | -18.15 | 0.74% |
| F5 Spanish FP32 | 37.93 | 141.67 | 3.735 | 2.44 | -18.11 | 2.96% |
| Reverb BF16 | 38.36 | 8.74 | 0.228 | 3.42 | -18.11 | 0.00% |

## Whole-story stability

All four completed 37 matching external segments of at most 350 characters,
loading each model once per run. This verifies segmented execution and retained
outputs; it does not establish one-context long-form stability or absence of
voice drift, clipped joins, missing words or other audible defects.

| Model | Audio min:s | Generation min:s | RTF | Peak GiB | ASR proxy WER |
| --- | ---: | ---: | ---: | ---: | ---: |
| Qwen Base 1.7B 8-bit | 10:05 | 6:09 | 0.610 | 7.72 | 0.30% |
| Ming 0.5B BF16 | 9:34 | 5:32 | 0.579 | 3.57 | 0.50% |
| F5 Spanish FP32 | 9:20 | 28:39 | 3.066 | 2.95 | 3.58% |
| Reverb BF16 | 9:07 | 1:34 | 0.172 | 4.58 | 0.25% |

ASR proxy WER uses local whisper-cpp large-v3-turbo-q8_0 and Levenshtein word
edit distance. Case, punctuation and acute vowel accents are ignored; ñ/ü are
preserved. Valid spoken number/abbreviation expansions can count as edits.
Whisper errors can also count as edits: these scores do not certify TTS fidelity,
pronunciation, authentic Castilian accent or naturalness. Transcripts and the
reproducible local analysis script are retained with the recordings.

## Native voices and numeric speed

Earlier native-voice whole-story baselines use the same target/350-character
segmentation. Other desktop apps were open for part of this phase.

| Native voice | Audio min:s | Generation min:s | Peak GiB |
| --- | ---: | ---: | ---: |
| Ming default/unconditioned | 10:21 | 5:47 | 3.53 |
| Reverb standard_male | 19:48 | 4:08 | 5.15 |

A separate named-preset short comparison is available in `listen/native-presets/`: Ming `US_James` completed in 25.87 s, producing 47.70 s of audio at 3.44 GiB peak. It is paired with Reverb `standard_male` on the identical opening paragraph and eight segments.

Qwen Base and F5 have no native presets. The optional Qwen CustomVoice checkpoint
is supported by the CLI but was not installed/evaluated. Native voices here are
not certified Castilian voices; score their accent by listening.

The following are actual output durations for the same short RNE-reference
passage, using native model duration control rather than FFmpeg time stretching.

| Model | Speed 0.85, audio s | Speed 1.0, audio s | Speed 1.15, audio s |
| --- | ---: | ---: | ---: |
| Reverb | 45.12 | 38.36 | 33.36 |
| F5 | 44.57 | 37.93 | 33.00 |

Qwen and Ming currently ignore numeric speed; the CLI rejects non-1.0 values
instead of claiming control. Listen to all tempo variants for prosody/artifacts.

## Reproduce the installations

MLX-Audio 0.6.9/MLX 0.32.5 handles Qwen, Ming and Reverb. F5 uses its own locked
project with f5-tts-mlx 0.2.5/MLX 0.22.1 and 32 Euler steps. F5's checkpoint uses
FP32 EMA weights, mapped to MLX without reducing precision. Reverb's BF16 bundle
includes an FP32 Higgs codec. Both projects use Python 3.12 (tested 3.12.16).

Use the lockfiles and `prepare --revision` to fetch these exact commits on a
fresh machine; also pass `--vocoder-revision` for F5. Generation resolves prepared
local snapshots with Hub/Transformers offline flags. See [installation and CLI
instructions](README.md).

| Component | Recorded revision |
| --- | --- |
| [qwen](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16) | `a6eb4f68e4b056f1215157bb696209bc82a6db48` |
| [qwen-8bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit) | `e7dd0585652209fa0d7783659aad4e8a324de11c` |
| [ming](https://huggingface.co/mlx-community/Ming-3.0-tts-0.5B-bf16) | `283b3c342c6fb69a7a87832c97f9799567efe05d` |
| [f5](https://huggingface.co/Juanfa/F5-Spanish-MLX-Compat) | `fa96fe1e5308f88a0ce16b97c8c47a33e40f3eb7` |
| [reverb](https://huggingface.co/nativ-community/Reverb-TTS-bf16) | `e4d91817689c00d8a766bd3cf3385f1be9982025` |
| [F5 Vocos](https://huggingface.co/lucasnewman/vocos-mel-24khz) | `ee89d00fac94b61e1235e0869f3e8d49711b7484` |

## Failures and limits

- Qwen BF16 produced an earlier synthetic-reference short sample (7.44 GiB peak)
  after the MLX free-buffer cache was capped at 256 MiB. Its earlier whole-story
  attempt hit critical system pressure at 7.80 GiB. With the RNE reference, even
  after apps were closed, the short run hit critical pressure at 8.11 GiB. The
  main matched comparison therefore uses the clearly labeled 8-bit checkpoint.
  These are observed workload limits, not proof BF16 can never fit on 16 GB.
- Initial Ming loading and Reverb generation also encountered system-pressure
  stops before the final cache policy/conditions. Later runs succeeded. All
  failures and partial outputs remain archived.
- F5 0.2.6 expects the newer F5-v1 architecture/name; this Spanish checkpoint
  needs the original-model loader, EMA key/layout conversion and older MLX scalar
  API. The isolated 0.2.5/0.22.1 combination completed all trials. An exploratory
  RK4 run was cancelled; the reported trials use the original F5 project's
  32-step Euler default.

## Listening decides quality

The main blind sets are `tts-runs/listen/rne-short/` and `rne-story/`, with neutral
MP3 names and scoring CSVs. Native-voice sets are separate. Reveal keys sit outside
the listening folders; keep them closed until scoring. All original WAVs and
segment inputs remain available for fidelity/codec checks. Blind copies preserve
the normalized MP3 bitstream and remove tags/artwork.

Score naturalness, pronunciation, prosody, authentic Castilian accent, text
fidelity, voice consistency and freedom from artifacts. **No quality winner or
final subjective ranking has been selected.** English/Breeze testing remains
deferred.
