# Spanish evaluation status

The primary cloning comparison now uses a 5.05-second, 18-word human news
reference from [Noticias RNE, 2 December 2026, 13:00](https://www.rtve.es/play/audios/noticias-rne/noticias-rne-02122026-1300h/17340902/),
cropped at 18.75–23.80 seconds. Two local Whisper passes agree on its words.
Speaker identity is unverified. Human-reference trials are in progress. The
synthetic-reference measurements below are retained as an earlier baseline.

Hardware: MacBook Air M4, 16 GB unified memory, macOS, other desktop apps open.
Evaluation date: December 2, 2026 (America/New_York). Test text: the first story,
“ÉL” by Marina Perezagua, from the user-provided *10 de 30* (2019, volume 1)
EPUB. Full body: 1,981 whitespace-separated words, 21 paragraphs. Biography,
interview and subtitle are excluded. Text/audio/provenance remain in ignored
`tts-runs/`; none are included in Git.

Short trial: identical opening paragraph, 160-character segmentation.
Cloning uses one synthetic macOS Mónica (es_ES) recording, 4.647 seconds, and its
exact transcript. This tests synthetic prompt transfer, not human voice cloning.
No subjective quality ranking or Castilian accent certification has been assigned.

| Trial | Audio seconds | Generation seconds | RTF | Peak footprint GiB |
| --- | ---: | ---: | ---: | ---: |
| Qwen Base BF16 (synthetic clone) | 41.44 | 44.98 | 1.085 | 7.44 |
| Ming BF16 (native) | 46.30 | 27.48 | 0.593 | 3.43 |
| Reverb BF16 (native, initial cache policy) | 81.28 | 12.51 | 0.154 | 5.87 |

F5 and the full-story/speed trials are still in progress. RTF excludes model load
and MP3 processing; footprint is sampled at 200 ms, including Metal/compressed
allocations. Original float WAV and individual segments are retained. Different
output durations may indicate pace differences, omissions or repetitions; only
listening/fidelity review can distinguish them.

## Reproduced failures and corrections

- Ming's initial load was stopped at critical system pressure (2.80 GiB worker
  footprint); a later load and native generation succeeded. This does not prove
  Ming cannot fit on 16 GB.
- Reverb's initial 350-character run hit critical pressure at 4.39 GiB. Shorter
  segments completed; later trials also cap MLX's free-buffer cache at 256 MiB.
- Qwen BF16 and an explicit 8-bit fallback each hit critical pressure near
  7.94 GiB before the cache cap. BF16 then completed with a 256 MiB reusable cache
  limit, preserving BF16 weights. The earlier failures remain archived.
- F5 0.2.6 expects the newer F5-v1 model filename/architecture, incompatible with
  this Spanish checkpoint. F5 0.1.9 has additional scalar API incompatibilities
  with current MLX; F5 0.2.5 + MLX 0.22.1 resolves the original-model/scalar APIs.
  The checkpoint also requires the upstream EMA-key/layout conversion.
- The initial 32-step RK4 experiment was cancelled after one segment; final F5
  evaluation uses the original F5 project's 32-step Euler default.

## Interpretation

Full-story trials are segmented, not one unbroken model context. Listen for
missing/repeated words, pronunciation, prosody, authentic Castilian accent,
cross-segment voice consistency and join artifacts. Numeric speed is unsupported
by the current Qwen and Ming adapters and is explicitly rejected. Reverb and F5
speed trials use 0.85/1/1.15. Native and shared-reference clone trials remain
separate. Qwen Base and F5 have no native presets; optional Qwen CustomVoice is a
separate checkpoint. English/Breeze testing remains deferred.
