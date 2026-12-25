# Agents Guide for utils

This repository contains standalone utility scripts and a macOS SwiftPM
transcription launcher. Use the notes below to run and validate them safely
and follow the established style.

Project focus areas:
- PDF to Markdown conversion for scientific papers (Mathpix SDK).
- Audio transcription (OpenAI API, local whisper-cpp with optional pyannote diarization, or MLX VibeVoice-ASR on Apple Silicon).
- TIDAL playlist import from classical music review pages (Gramophone-style MHTML/MD).

If you need broader project context, read `GEMINI.md`.

-------------------------------------------------------------------------------
Build / Lint / Test Commands
-------------------------------------------------------------------------------

There is no repository-wide build step. Python scripts run via `uv run` (avoid `python3` for normal runs); the transcription launcher has its own SwiftPM build and tests.

Linting (optional):
- `ruff check .`
- `ruff format --check .`

Gramophone cover matching uses Pillow, ImageHash, NumPy and scikit-image locally.
Run the PEP 723 script with uv. For the optional artwork tests, run
`uv run --no-project --with requests --with Pillow --with ImageHash --with scikit-image python -B -m unittest discover -p 'test_tidal*.py'`.

Python environment setup:
- Dependencies use PEP 723 and `uv run`; Whisper adds pyannote only for `--diarization`. No manual install needed.

System dependencies (manual):
- `brew install ffmpeg whisper-cpp jq`
- Java 11+ is needed by `pdf_convert_opendataloader.py`: `brew install --cask temurin`.

Run scripts (examples):
- `uv run ./pdf_convert_mathpix_sdk.py input.pdf -o output.md`
- `uv run ./pdf_convert_marker.py input.pdf -o output.md`
- `uv run ./pdf_convert_docling.py input.pdf -o output.md`
- `uv run ./pdf_convert_llamaparse.py input.pdf -o output.md`
- `uv run ./pdf_convert_pymupdf4llm.py input.pdf -o output.md`
- `uv run ./pdf_convert_opendataloader.py input.pdf -o output.md`
- `uv run ./pdf_convert_paddleocr_vl.py input.pdf -o output.md`
- `uv run ./pdf_convert_mineru.py input.pdf -o output.md`
- `uv run ./pdf_convert_unlimited_ocr.py input.pdf -o output.md`
- `uv run ./tidal_import_page_to_playlist.py test.md --dry-run`
- `uv run ./audio_folder_to_m4b.py "/path/to/Audiobook Collection" --dry-run`
- `./audio_transcribe_openai.sh recording.m4a output.txt`
- `uv run ./audio_transcribe_whisper.py interview.m4a`
- `uv run ./audio_transcribe_whisper.py interview.m4a --diarization --num-speakers 2`
- `uv run ./audio_transcribe_vibevoice.py interview.m4a`

Single-test guidance:
- Use a small fixture file to validate behavior, e.g.
  `./audio_transcribe_openai.sh sample.m4a sample.txt`
- For quick syntax checks on Python scripts: run via `uv run` with `--help` or a small fixture input.

-------------------------------------------------------------------------------
Swift launcher validation (mandatory for app changes):
- Whenever a PR changes the Swift app's source, tests, `Package.swift`, build
  scripts, packaging, resources, or `.github/workflows/swift.yml`, **dispatch**
  the native macOS Swift workflow for that PR branch and verify it before
  merging. Do this even for small changes; documentation-only and unrelated
  Python changes do not require native Swift validation.
- Ordinary PR pushes only parse Swift syntax on Linux; they do not compile
  SwiftUI/AppKit, run native tests, or verify the app bundle.
- After pushing the complete patch, run
  `gh workflow run swift.yml --repo pavelkrotkov/utils --ref YOUR_PR_BRANCH`
  or select **Actions → Swift → Run workflow → PR branch** in GitHub.
  Alternatively, transition a same-repo draft PR to **Ready for review** to
  run the native job on its exact head SHA; connected GitHub agents can do
  this without CLI or workflow-dispatch access. Re-draft and mark ready again
  after any later Swift changes. Never use `--ref main` for unmerged PR code.
- Inspect `gh run list --repo pavelkrotkov/utils --workflow swift.yml --limit 5`
  and the new run's details. Confirm its `macos-15` (M1) job passes `swift test`,
  `Scripts/make-app.sh`, `plutil` and `codesign`; record the run URL and
  tested commit SHA in the PR. A rerun checks the **original** SHA: dispatch a
  fresh workflow after any further app changes.
- If workflow dispatch or native validation is unavailable, explain the blocker
  and do **not** merge the app-changing PR based on syntax-only CI. A local
  Mac can run `cd TranscriptionLauncher && swift test && make app`; actual
  Finder cold/warm behavior still requires manual testing when relevant.

-------------------------------------------------------------------------------
Operational Notes (from existing docs)
-------------------------------------------------------------------------------

Environment variables:
- `MATHPIX_APP_ID`, `MATHPIX_APP_KEY` for Mathpix. `MATHPIX_API_KEY` can be used as an app-key fallback.
- `LLAMA_CLOUD_API_KEY` for LlamaParse (LlamaCloud).
- `OPENAI_API_KEY` for OpenAI transcription.
- `TIDAL_CLIENT_ID`, `TIDAL_CLIENT_SECRET` for TIDAL import.
- `HF_TOKEN` for optional pyannote diarization.
- `GGML_METAL_PATH_RESOURCES` is optional for whisper-cpp Metal support.

LlamaCloud API key setup:
- Create a key at https://cloud.llamaindex.ai via API Key -> Generate New Key.

Repository scripts:
- `replace_text.py` edits PDFs and EPUBs in place using PyMuPDF, lxml and regex (leftmost-longest matching). Test on temporary files with `uv run --no-project --with pymupdf==1.26.7 --with lxml --with pytest pytest -q test_replace_text.py`.
- `pdf_convert_run.py` owns a conversion run: the shared CLI skeleton, input/output path resolution, page-selection wiring, locating generated Markdown, copying referenced assets, and error reporting. Each converter supplies a `Backend` (`add_arguments`, `validate`, `convert`) and returns one of `MarkdownText`, `MarkdownDirectory`, or `AlreadyWritten`. Backends raise `ConversionError`; they must not call `sys.exit`.
- `pdf_page_selection.py` owns `--page-range`: one parse into a `PageSelection`, then per-backend projections (`as_one_based`, `as_zero_based`, `as_contiguous`, `as_ranges`, `as_extracted_pdf`). Converters must not re-implement page indexing; `PAGE_RANGE_HELP` is the shared flag help.
- `pdf_convert_mathpix_sdk.py` uses the `mpxpy` SDK.
- `pdf_convert_marker.py` uses `marker-pdf` for simpler PDFs (local conversion).
- `pdf_convert_docling.py` uses Docling for local Markdown conversion.
- `pdf_convert_llamaparse.py` uses LlamaParse (LlamaCloud) for hosted parsing.
- `pdf_convert_pymupdf4llm.py` uses PyMuPDF4LLM for local Markdown conversion.
- `pdf_convert_opendataloader.py` uses OpenDataLoader PDF for local Markdown conversion (requires Java 11+); referenced image assets are copied next to the output file.
- `pdf_convert_paddleocr_vl.py` uses the PaddleOCR-VL vision-language pipeline for local Markdown conversion; downloads models on first run, streams each page directly to Markdown without cross-page restructuring, and forces OMP/BLAS/Paddle thread pools to a small default for resource safety. It declares `psutil` for the parent memory monitor, which imports it lazily only when memory reporting or an abort threshold is enabled.
- `pdf_convert_hybrid.py` uses the shared CLI and supervisor, local PP-DocLayoutV3, PyMuPDF, NumPy and tokenizers. Use cached PaddleOCR-VL 1.6 on CPU or a loopback MLX server. Test with synthetic PDFs and keep pages, caches and audit files outside the repository. See README.md for the Intel Mac Linux container recipe.
- `pdf_convert_mineru.py` wraps the `mineru` CLI for local Markdown conversion; defaults to the CPU-friendly `pipeline` backend (`-b vlm-engine` for the MinerU 2.5 Pro VLM) and forces OMP/BLAS thread pools to a small default for resource safety.
- `pdf_convert_unlimited_ocr.py` runs Unlimited-OCR v1 locally on Apple Silicon via `pdf_unlimited_ocr_mlx.py`. It loads the 4-bit MLX-VLM model once, renders selected pages with PyMuPDF and parses them individually to bound GPU memory and preserve page breaks. The first run downloads model weights. PyMuPDF is pinned to 1.27.2.2 for Intel macOS wheels in portable tests, which use real PDF rendering and a fake MLX runtime.
- `audio_folder_to_m4b.py` converts folders of audio tracks into chaptered M4B audiobooks via ffmpeg (one chapter per track, natural-sorted, with embedded cover art); probes each track once for duration plus audio-stream identity and skips unreadable or audio-less tracks; `.m4b` is output-only, never an accepted input.
- `audio_transcribe_openai.sh` defaults to `gpt-transcribe`, validates JSON `.text`, compresses large files, and requires explicit `--chunk` consent for oversized paid uploads; completed chunk text is cached. Paid API smoke tests require `OPENAI_API_KEY` and `RUN_OPENAI_SMOKE=1`.
- `audio_segments.py` owns ASR JSON decoding for every transcription backend: container shapes, time units (seconds, `t0`/`t1` centiseconds, `offsets` milliseconds), text and speaker key aliases, and capitalised keys. It returns a `Transcript` whose `has_timing` tells whisper whether a diarization merge is possible. Transcription scripts must not re-implement any of this.
- `audio_common.run_with_periodic_progress()` keeps blocking work on its calling thread and emits elapsed-time updates from a timer thread. Keep MLX model loading and inference on the same thread: lazy arrays carry thread-local streams, so moving inference to a fresh progress worker can fail before weight evaluation.
- `audio_resources.py` supervises local Whisper/VibeVoice CLI workers with `psutil` (declared in each script): one concurrent model job, half-RAM aggregate memory budget, 200 ms polling, and reduced CPU thread pools/priority. macOS uses native physical footprint (including Metal/compressed allocations) and pressure: startup requires normal pressure; runtime critical pressure stops immediately. Runtime warnings log once and remain advisory while the worker stays within budget, even when sustained. Low available memory alone is informational on macOS. Other platforms retain RSS and an eighth-RAM system reserve. Monitoring errors fail closed. macOS emergency termination has a 100 ms grace; ordinary cancellation retains two seconds. These sampled guards are not hard OS/GPU quotas; ffmpeg pools are limited separately in `audio_common.py`.
- `audio_transcribe_whisper.py` runs a local whisper-cpp pipeline (mono 16kHz conversion + plain transcript by default). Use `--diarization` to add pyannote speaker diarization and merge speaker labels.
- `audio_transcribe_vibevoice.py` uses `mlx-audio` with VibeVoice-ASR on Apple Silicon, defaults to `mlx-community/VibeVoice-ASR-4bit`, and writes native structured JSON by default; opt-in `--chunk-seconds` splits long files on silence for low-memory Macs (speaker labels reset per chunk).
- VibeVoice waveform encoders use 30-second windows aligned to their output stride, with enough left history for every causal convolution. Trim only duplicate feature frames, concatenate one full-recording feature timeline, and keep one language-model transcription call for global speaker context. Prefill batches contain 512 tokens. Native equivalence checks in `tests/test_vibevoice_encoder_native.py` require MLX/mlx-audio on Apple Silicon; portable CI skips them.
- For a default single-pass VibeVoice run, release waveform tokenizers/connectors only after evaluating their complete features, before lazy language-model weights materialize. Break encoder wrapper self references before clearing the MLX cache. Explicit `--chunk-seconds` runs must retain the encoders for subsequent transcription calls.
- `tidal_import_page_to_playlist.py` imports classical albums from MHTML/MD files to TIDAL playlists using API v2.
- `test_matching.py` helper for testing TIDAL matching (see below).

Repository layout:
- Each script is standalone and intended to be run directly.
- Outputs are typically written next to the input file unless overridden.
- Prefer standalone scripts for simple one-off utilities.
- Extract a shared module when duplication is producing bugs or divergent semantics;
  keep shared modules narrow, local to the affected script cluster, and CLI-friendly.

Execution tips:
- Ensure scripts are executable (`chmod +x <script>` if needed).
- Use absolute paths when invoking tools from other directories.
- Prefer small sample inputs to validate changes before large runs.

-------------------------------------------------------------------------------
Code Style Guidelines
-------------------------------------------------------------------------------

General
- Prefer standalone scripts; use focused shared modules when they prevent duplicated
  behavior from drifting across related scripts.
- Keep changes minimal and focused; do not add dependencies unless necessary.
- Favor clarity over cleverness; explicit control flow is preferred.
- Keep output user-friendly and CLI-oriented; print concise status messages.

Python
- Use Python 3 with `#!/usr/bin/env python3` shebang at top of scripts.
- Standard library imports first, then third-party, then local (if any).
- Use 4-space indentation and PEP 8 style for spacing and line breaks.
- Use `Path` from `pathlib` for filesystem paths when practical.
- Prefer `snake_case` for functions and variables.
- Use `UPPER_SNAKE_CASE` for constants.
- Use `PascalCase` for class names.
- Add type hints in new code when it improves clarity.
- Keep module docstrings at the top for multi-step scripts.
- Keep CLI interfaces in a `main()` function with `argparse`.

Shell
- Use `#!/usr/bin/env bash` and `set -euo pipefail` for safety.
- Quote variables and file paths.
- Use arrays for lists of supported options, as in `audio_transcribe_openai.sh`.

Formatting
- Keep lines reasonably short; wrap long argument lists or strings.
- Prefer f-strings over concatenation for readable messages.
- Use `print(..., file=sys.stderr)` for errors and warnings.

Imports
- Keep unused imports out; remove anything not used.
- Avoid wildcard imports.
- When adding new dependencies, update the guidance in this file.

Types and Data
- Use `dict`, `list`, and `Optional` from `typing` when clarifying structure.
- Normalize data structures before processing (see JSON parsing patterns).
- Use `Path` objects for file IO, convert to `str` for subprocess calls.

Naming Conventions
- Use descriptive, action-based function names (e.g., `run_whisper`).
- Keep CLI flags lower-case with hyphens (`--num-speakers`).
- Use `*_path` suffix for path variables.
- Use `*_bin` suffix for binary paths (`ffmpeg_bin`, `whisper_bin`).

Error Handling
- Validate inputs early (files exist, environment variables set).
- For user errors: print a clear message and exit with non-zero status.
- For subprocess errors: catch `CalledProcessError` and surface context.
- Avoid swallowing exceptions silently; log and exit when failing.
- For external APIs: check response status codes and report failures.

CLI Behavior
- Provide `--help` coverage for new flags.
- Keep defaults sensible and derived from common use cases.
- When adding flags, update usage examples in the docstring.

I/O
- When writing output files, be explicit about encoding (UTF-8).
- Prefer deterministic file naming (derive from input names).

Logging
- Use short INFO/WARNING/ERROR prefixes for multi-step scripts.
- Provide a `--verbose` option for noisy output when appropriate.

Process and IO hygiene
- Clean up temporary files in `finally` blocks or via `trap` in shell scripts.
- Avoid writing to the project root unless it is the intended output location.
- Use `tempfile` for intermediate artifacts and delete unless `--keep-temp`.

API and Network Usage
- Time out network requests where practical and report failures clearly.
- Include response context (status code, message) when surfacing errors.
- Avoid retry loops without backoff; keep retries explicit and bounded.

CLI UX
- Keep help text up to date with current flags and defaults.
- Print success messages with output paths to make results discoverable.
- Keep exit codes non-zero for failures (use `sys.exit(1)` or `exit 1`).

-------------------------------------------------------------------------------
TIDAL Matching Test Helper
-------------------------------------------------------------------------------

`test_matching.py` is a wrapper for testing and finetuning the TIDAL matching logic.

What it does:
- Runs `tidal_import_page_to_playlist.py --dry-run` on any input file
- Parses output to extract match/no-match results and scores
- Shows summary: total matched, NO MATCH list, score distribution, low-score warnings
- Can compare results against a saved baseline to detect regressions

Usage:
```bash
# Basic test - shows summary
uv run ./test_matching.py input.mhtml

# Save baseline before making changes
uv run ./test_matching.py input.mhtml --save baseline.log

# After changes, compare to detect regressions
uv run ./test_matching.py input.mhtml --compare baseline.log
```

Reusability notes:
- Useful for finetuning matching logic; baseline comparison workflow makes it easy
  to verify changes don't break existing matches.
- Limitation: parses text output using regex, so if log format changes (e.g.,
  different wording for "MATCH:" or "NO MATCH:"), the parsing would break.
- Alternative: same functionality could be built into the main script as a
  `--test-report` flag for more robustness.

Test fixtures:
- `test_2.md` contains 24 problem albums for quick iteration during finetuning.

-------------------------------------------------------------------------------
Agent Notes
-------------------------------------------------------------------------------

There are no Cursor or Copilot rule files in this repo.
If you add one in the future, mirror it here and keep this file updated.

-------------------------------------------------------------------------------
Development Workflow (agents)
-------------------------------------------------------------------------------

Follow this sequence for every change, not just large ones.

1. Pull `main`.
2. Do the work on a new branch in its own git worktree cut from `main`, so
   unrelated work never shares a checkout:
   `git worktree add -b <branch> <path> origin/main`
3. Open the pull request as a draft, then run two review cycles. Each cycle:
   - Wait ~15 minutes for the review bots to post.
   - Action every review comment: implement it if you agree and push the fix;
     refute it in a reply, with evidence, if you disagree.
   - Fix any CI failure and push.
   - Reply to every unresolved review thread whether you agreed or not, then
     resolve it.
   Two cycles matter because the second catches reviews prompted by fixes
   pushed during the first.
4. Merge once every thread is addressed, CI is green, and any required native
   Swift validation above has passed for the current PR head.

Do not merge a pull request whose review threads are still open, and do not
merge on a red or unverified head.

Notes:
- Bot review findings are bug reports until disproven. Verify each against the
  actual diff rather than accepting or dismissing it on the summary alone;
  bots have both caught real defects here and mis-described diffs entirely.
- Checks passing is not proof a change is correct, only that nothing checked
  rejected it. When a defect slips through green CI, add an assertion that
  would have caught it.

Before adding complexity for a speculative or vanishingly unlikely race or security edge case, explain the concrete failure mode, likelihood, and complexity cost to the user and get their buy-in. Do not silently expand scope for theoretical robustness.
