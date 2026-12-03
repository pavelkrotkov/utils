# Spanish evaluation status

Hardware: MacBook Air M4, 16 GB unified memory. Test text: the first story,
“ÉL” by Marina Perezagua, from the user-provided *10 de 30* (2019, volume 1)
EPUB. Story body: 1,981 whitespace-separated words, 21 paragraphs. Biography,
interview and subtitle are excluded. Text/audio/provenance remain in ignored
`tts-runs/`; none are included in Git.

Evaluation is in progress. No subjective quality ranking has been assigned.

| Model | Installation/load | Spanish audio | Measured limitation |
| --- | --- | --- | --- |
| Ming BF16 | uv environment installed; first load stopped | Pending | Critical macOS memory pressure at 2.80 GiB sampled worker footprint during load |
| Qwen Base BF16 | uv environment installed | Pending | Requires reference; numeric speed unsupported |
| F5 Spanish | Separate uv environment installed | Pending | Requires reference; no native preset |
| Reverb BF16 | uv environment installed; preparation in progress | Pending | Native MLX port uses bundled FP32 codec |

The memory stop occurred while other desktop applications were open. It is not
proof that Ming cannot fit on a 16 GB Mac. The guard stopped before generation;
there is no valid generation speed or quality measurement for that attempt.

Full-story trials use bounded segments, identical across models. Speed trials
will use matching text at 0.85/1/1.15 only where numeric speed is supported.
Native and common-reference cloning trials are separate. Human-reference cloning
quality and authentic Castilian accent remain subject to user listening.
English testing remains deferred.
