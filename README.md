# Utils

Standalone utility scripts for PDF conversion, Markdown splitting, audio transcription,
and TIDAL import.

## Overview

- PDF to Markdown conversion (Mathpix SDK, Docling, LlamaParse, PyMuPDF4LLM, PaddleOCR-VL, local marker, or Unlimited-OCR on Apple Silicon).
- Markdown splitting into per-section or per-subsection files.
- Audiobook (M4B) conversion from folders of audio tracks, with chapters and cover art.
- Audio transcription (OpenAI API, local whisper-cpp with optional pyannote diarization, or MLX VibeVoice-ASR on Apple Silicon).
- TIDAL playlist import from Gramophone-style MHTML/Markdown pages.

For deeper context, refer to the script headers and inline help.

## Reuse and distribution

Original code and launcher icon: [MIT license](LICENSE). See
[distribution and transcription data](docs/distribution.md) for third-party
terms and local versus cloud uploads.

## Setup

Python dependencies are managed by `uv run` through PEP 723 metadata; optional Whisper diarization adds pyannote only when requested.

System tools (macOS via Homebrew):

```bash
brew install ffmpeg whisper-cpp jq
```

Environment variables:

- `MATHPIX_APP_ID`, `MATHPIX_APP_KEY` for Mathpix. `MATHPIX_API_KEY` can be used as an app-key fallback.
- `LLAMA_CLOUD_API_KEY` for LlamaParse (LlamaCloud).
- `OPENAI_API_KEY` for OpenAI transcription.
- `TIDAL_CLIENT_ID` for TIDAL import (Required).
- `TIDAL_CLIENT_SECRET` for TIDAL import (Optional for some app types).
- `TIDAL_REDIRECT_URI` (Optional, defaults to `http://127.0.0.1:8765/callback`).
- `TIDAL_SCOPES` (Optional, defaults to playlist and search read/write).
- `TIDAL_COUNTRY_CODE` (Optional, defaults to `US`).
- `HF_TOKEN` for optional pyannote diarization.
- `GGML_METAL_PATH_RESOURCES` optional for whisper-cpp Metal support.

## Swift Launcher Validation

Pull requests touching `TranscriptionLauncher/` run a quick Swift syntax check on Linux.
This does **not** type-check or build the macOS app. Full `swift test`, app packaging,
and `plutil`/`codesign` verification run on demand on GitHub's `macos-15`
Apple Silicon (M1) runner.

In GitHub, open [Actions → Swift](https://github.com/pavelkrotkov/utils/actions/workflows/swift.yml),
choose **Run workflow**, select `main` (or the branch to test), and run it.
Or mark a same-repository draft PR **Ready for review** to run the same native
checks on its exact head SHA. After later Swift changes, re-draft and mark
ready again. Ordinary PR pushes continue to run syntax checks only.

Or use the authenticated GitHub CLI:

```bash
gh workflow run swift.yml --repo pavelkrotkov/utils --ref main
gh run list --repo pavelkrotkov/utils --workflow swift.yml --limit 5
```

To test locally on a Mac:

```bash
cd TranscriptionLauncher
swift test
make app
```

Agents must dispatch the workflow on the **PR branch** and verify a successful
native run before merging any Swift app source, test, build, or packaging change.
This is on demand (not automatic PR CI); documentation-only and unrelated
Python changes do not need a native run. Rerunning an old job validates its
original commit, **not** the current branch head. See
[TranscriptionLauncher/README.md](TranscriptionLauncher/README.md) for launcher setup.

## PDF Conversion

Mathpix (best for math-heavy PDFs):

```bash
uv run ./pdf_convert_mathpix_sdk.py input.pdf -o output.md
uv run ./pdf_convert_mathpix_sdk.py input.pdf --no-rm-spaces --enable-tables-fallback
uv run ./pdf_convert_mathpix_sdk.py input.pdf --app-id YOUR_ID --app-key YOUR_KEY --timeout 300
```

Docling (local, structured parsing):

```bash
uv run ./pdf_convert_docling.py input.pdf -o output.md
uv run ./pdf_convert_docling.py input.pdf --page-range 1-5
```

All local/hosted PDF converters that support `--page-range` use the same
user-facing syntax: 1-based page numbers, comma-separated lists, ranges, and
`N` for the last page, such as `1-5`, `1,3,5-10`, or `5-N`.

LlamaParse (LlamaCloud, hosted):

```bash
uv run ./pdf_convert_llamaparse.py input.pdf -o output.md
uv run ./pdf_convert_llamaparse.py input.pdf --page-range 1-5
uv run ./pdf_convert_llamaparse.py --fetch-job job_id -o output-3.md
```

Create an API key at https://cloud.llamaindex.ai via API Key -> Generate New Key, then set `LLAMA_CLOUD_API_KEY`.

The script always chunks PDFs, saves `output-<i>.md` partials, and skips existing chunks on rerun to resume.

PyMuPDF4LLM (local, fast layout-aware parsing):

```bash
uv run ./pdf_convert_pymupdf4llm.py input.pdf -o output.md
uv run ./pdf_convert_pymupdf4llm.py input.pdf --page-range 1-5
```

Layout mode requires `pymupdf4llm[layout]` (or `pymupdf4llm[ocr,layout]` for OCR support).

Marker (best for simpler PDFs, local):

```bash
uv run ./pdf_convert_marker.py input.pdf -o output.md
uv run ./pdf_convert_marker.py input.pdf --page-range 1,3,5-N
```

OpenDataLoader PDF (local, requires Java 11+):

```bash
uv run ./pdf_convert_opendataloader.py input.pdf -o output.md
uv run ./pdf_convert_opendataloader.py input.pdf --page-range 1-5 --use-struct-tree
```

Install Java first (`brew install --cask temurin`). Image assets referenced by the
Markdown are copied next to the output file.

PaddleOCR-VL (local vision-language parsing, downloads models on first run):

```bash
uv run ./pdf_convert_paddleocr_vl.py input.pdf -o output.md
uv run ./pdf_convert_paddleocr_vl.py input.pdf --page-range 1-5 --engine transformers
uv run ./pdf_convert_paddleocr_vl.py input.pdf --page-batch-size 4 --layout-batch-size 4 --vlm-batch-size 4 --queues
uv run ./pdf_convert_paddleocr_vl.py input.pdf --memory-interval 10 --memory-abort-percent 90
uv run ./pdf_convert_paddleocr_vl.py input.pdf --mlx-vlm-url http://localhost:8111/
```

A normal run logs the resolved device, inference engine, Paddle CPU/CUDA support,
model version, VLM backend, thread count, batch sizes, and queue setting before
model initialization. `--engine transformers` selects the Transformers inference
engine; it is not automatic Apple GPU acceleration.

On Apple Silicon, the supported Apple GPU path delegates the VLM recognition stage
to an external MLX-VLM service. The converter does not start that service, and the
MLX dependency is intentionally optional. Install it and preload the local
PaddleOCR-VL model in one terminal:

```bash
uv run --with 'mlx-vlm>=0.3.11' mlx_vlm.server \
  --host 127.0.0.1 --port 8111 \
  --model ~/.paddlex/official_models/PaddleOCR-VL-1.6 \
  --trust-remote-code
```

Then run the converter in another terminal, passing the same model ID/path that
the server was started with:

```bash
uv run ./pdf_convert_paddleocr_vl.py input.pdf -o output.md \
  --device cpu \
  --mlx-vlm-url http://127.0.0.1:8111/ \
  --mlx-vlm-model ~/.paddlex/official_models/PaddleOCR-VL-1.6 \
  --threads 4 --memory-interval 10 --memory-abort-percent 90
```

The local model path may differ if the PaddleX cache was relocated. When the
server is preloaded from a local path, `--mlx-vlm-model` is important: without it,
the converter sends the registry-style name `PaddlePaddle/PaddleOCR-VL-1.6`, which
can make the server attempt another Hugging Face download. Keep the server model
and `--pipeline-version v1.6` aligned.

`device=cpu` in the converter log is expected for this setup: layout detection
still runs through the local PaddlePaddle CPU wheel, while VLM recognition runs
through MLX/Metal. MLX uses Apple unified memory, so GPU allocations share the
same physical RAM as the rest of the system.

In a warm-server two-page benchmark on a 16 GB Apple Silicon M4, this path took
41.07 seconds versus 193.76 seconds for native Paddle CPU inference: 4.72x faster
and 79% less elapsed time. The benchmark excludes one-time model preload and is
workload-dependent.

A conservative 16 GB M4 client command is:

```bash
uv run ./pdf_convert_paddleocr_vl.py input.pdf -o output.md --device cpu --mlx-vlm-url http://localhost:8111/ --threads 4 --memory-interval 10 --memory-abort-percent 90
```

Defaults remain page/layout/VLM batch sizes of 1 with asynchronous PaddleX queues
disabled. `--threads` limits both PaddleOCR's CPU inference threads and OMP/BLAS
thread pools; this reduces CPU contention but does not by itself cap memory.
`--memory-interval` reports worker RSS plus system memory use periodically;
`--memory-abort-percent` stops the worker when system usage reaches the configured
percentage (and checks every 5 seconds when no report interval is set). Raise batch
sizes or enable `--queues` only explicitly on larger machines; PaddleX's
asynchronous path can buffer up to 64 batches per stage.

### Hybrid PDF conversion (experimental)

Use this backend for PDFs that mix digital text with scanned regions.
PP-DocLayoutV3 runs on CPU. PyMuPDF supplies visible text, styles and geometry.
The converter uses rulings or repeated numeric positions for HTML tables and
calls PaddleOCR-VL 1.6 on missing or corrupt regions. It keeps figures as PNGs.
The full-page OCR script above is independent.

Place trusted local copies of `PP-DocLayoutV3` and `PaddleOCR-VL-1.6` under
`~/.paddlex/official_models` or pass their parent with `--model-dir`. Install
the script dependencies first with `uv run --python 3.11 pdf_convert_hybrid.py --help`.
Use a fresh output directory. Treat the output, cache and audit files as private.

```bash
# CPU on Apple Silicon or x86-64 Linux
uv run --offline --python 3.11 pdf_convert_hybrid.py input.pdf \
  -o stage/input.md --page-range 1,3-5 --cache-dir private-cache --threads 4

# Apple Silicon with the loopback server above, using the same local weights
uv run --offline --python 3.11 pdf_convert_hybrid.py input.pdf \
  -o stage-mlx/input.md --mlx-vlm-url http://127.0.0.1:8111/ \
  --cache-dir private-cache --memory-interval 10 --memory-abort-percent 90
```

The CPU path needs no server. Only literal HTTP IPv4 loopback endpoints with
an explicit port are accepted for MLX. Requests contain image crops. Redirects
and proxies are disabled. The models load once per backend instance.

Page comments preserve original numbering, including blank pages. A sibling
`input.audit.json` records region coordinates in displayed points, extraction
choices, ignored and reconciled text counts, warnings, cache hits and timings.
Use a private cache directory under your control. Run the same command to
resume. On a cache hit, `seconds` and `fallbacks` describe the original conversion.
Use `elapsed` for this run and count new OCR calls only where `cache_hit` is false.
Each completed page is cached by pixels,
native text and geometry, code, runtime options and model location. Use a
new cache when replacing weights in place. Errors abort document assembly.
A successful exit still requires review of irregular forms, merged cells,
scanned values, signatures, partially populated regions and OCR accuracy.
Keep staging separate from approved output until reviewed.

#### Intel Mac CPU via local Linux container

PaddlePaddle 3.3.1 has no CPython 3.11 Intel macOS wheel. This unverified
container recipe uses its Linux x86-64 wheel. Build with only the source files
in the context and run with networking disabled. Mount one input read-only
and a fresh output directory. Use absolute local paths for bind mounts.

```bash
git archive HEAD Dockerfile.pdf-hybrid pdf_convert_hybrid.py pdf_hybrid \
  pdf_convert_paddleocr_vl.py pdf_paddleocr_supervisor.py \
  pdf_convert_run.py pdf_page_selection.py | \
  docker build --platform linux/amd64 -f Dockerfile.pdf-hybrid -t pdf-hybrid -
mkdir -p stage
docker run --rm --network none --platform linux/amd64 --user "$(id -u):$(id -g)" \
  -v "$HOME/.paddlex/official_models:/models:ro" -v "$PWD/input.pdf:/input.pdf:ro" \
  -v "$PWD/stage:/out" pdf-hybrid /input.pdf -o /out/input.md \
  --model-dir /models --cache-dir /out/cache
```

Unlimited-OCR (local MLX, Apple Silicon macOS):

```bash
uv run ./pdf_convert_unlimited_ocr.py input.pdf -o output.md
uv run ./pdf_convert_unlimited_ocr.py input.pdf --page-range 1-3,5
uv run ./pdf_convert_unlimited_ocr.py input.pdf --model /path/to/local/mlx-checkpoint
```

The converter runs Unlimited-OCR v1 on the Mac GPU using [MLX-VLM](https://github.com/Neywa-Labs/mlx-vlm/blob/main/mlx_vlm/models/unlimited_ocr/README.md).
The default [4-bit checkpoint](https://huggingface.co/mlx-community/Unlimited-OCR-4bit)
is downloaded to the Hugging Face cache on first use and takes about 2.3 GiB on disk.
Once the dependencies and checkpoint are cached, use `HF_HUB_OFFLINE=1 uv run --offline`
for offline runs. A local checkpoint directory can also be passed with `--model`.
PDF pages stay on the Mac.

The model loads once. The converter renders and parses selected pages one at a time,
in document order, using a single global image view to limit GPU memory. Text and
layout are inferred independently for each page. Grounding coordinates are removed
and the Markdown sections are joined with horizontal rules. The token limit
(`--max-tokens`, default 8192) applies to each page. An inference failure or blank
model output leaves any existing Markdown intact.

MinerU (local; `pipeline` backend by default, `-b vlm-engine` for the MinerU 2.5
Pro VLM):

```bash
uv run ./pdf_convert_mineru.py input.pdf -o output.md
uv run ./pdf_convert_mineru.py input.pdf --page-range 1-5 -b pipeline
uv run ./pdf_convert_mineru.py input.pdf -b vlm-engine
```

Models download automatically on first run. Thread pools are forced to 4 by
default (`--threads`) to keep CPU/memory usage bounded. Page ranges must be
contiguous (MinerU limitation).

### PDF converter quality ranking

Output-quality ranking for scientific papers on *Attention Is All You Need*
(15 pages, dense math, four numbered tables). The Unlimited-OCR run and the
OpenDataLoader and PyMuPDF4LLM rechecks used arXiv 1706.03762v7. The original
comparison identified the paper by its unversioned arXiv ID.
[Benchmark PDF](https://arxiv.org/pdf/1706.03762v7) · [Original comparison](https://github.com/pavelkrotkov/utils/pull/164)

This ranking reflects one paper.

| # | Converter | Runs | Notes |
|---|---|---|---|
| 1 | `pdf_convert_mathpix_sdk.py` | Mathpix API (paid) | Reference-quality LaTeX and table structure |
| 2 | `pdf_convert_llamaparse.py` | LlamaCloud API (paid) | Complete output with clean display equations |
| 3 | `pdf_convert_paddleocr_vl.py` | local | Clean math/tables (HTML); native CPU is slow; optional MLX/Metal VLM path; jumbled author block |
| 4 | `pdf_convert_mineru.py` | local | Good structure + display math; occasional table-cell OCR slips (`0(1)`); `-b vlm-engine` likely better on GPU |
| 5 | `pdf_convert_docling.py` | local | Excellent prose/headings but silently drops display equations |
| 6 | `pdf_convert_marker.py` | local | Usable, but misfiles an equation as a table row and drops one heading; current versions need `llama.cpp` (`brew install llama.cpp`) for their default layout/OCR models |
| 7 | `pdf_convert_opendataloader.py` | local | Fast and deterministic, but Markdown fragments math/layout (its JSON mode is stronger) |
| 8 | `pdf_convert_pymupdf4llm.py` | local | Fastest rough text dump; misses section headings, mangles formatting |
| 9 | `pdf_convert_unlimited_ocr.py` | local MLX (Apple Silicon) | Default run stops on page 11. At `--dpi 200` (4-bit), emits display LaTeX and all four HTML tables with incorrect symbols and misplaced values. Both rerun baselines kept the Table 3 metrics on the correct row. |

Unlimited-OCR v1 4-bit (`--dpi 200`) finished all 15 pages in **70.01 s** with a
**3.63 GiB** peak physical memory footprint on a 16 GB M4 MacBook Air. The timing
covers the Python converter process, including model load from cache. The default
150 DPI run hit the 8,192-token limit on page 11 and produced no Markdown.

## Replace text in PDFs and EPUBs

`uv run replace_text.py book.pdf story.epub "old text" "New text"`

`uv run replace_text.py --loose --list marks.txt *.pdf *.epub ""`

Put one search string per line in a UTF-8 file. Blank lines are skipped. All
terms share the same replacement and the longest match at each position wins.
`--loose` ignores spaces and apostrophes between characters in both the search
terms and the documents. It can match across words. In filenames, parentheses
around a whole match are included, so deleting `mark` removes `( mark )` too.

**Edits contents and filenames in place without a backup.** A filename match
alone renames the file. Extensions stay intact. An empty stem or a name collision
leaves the original untouched. Matching ignores case and treats
punctuation literally. Use `""` to delete. EPUB matches can span inline tags.
PDF matches must fit one horizontal line of selectable text. For linked, invisible or rotated matches, the filename still changes, but the
PDF contents stay untouched. The command reports the skipped edit and exits with code 2. Fonts are approximate
and longer replacements shrink to fit. Check the result visually.

Exit codes are 0 for changes, 1 for no matches and 2 for errors. A failed file
doesn't stop the batch or undo successful edits.

## Markdown Tools

Split a Markdown file into smaller Markdown files in the same folder at each `##` or
`###` heading.

```bash
./markdown_split.sh notes.md '##'
./markdown_split.sh notes.md '###'
```

Behavior:

- Uses the full heading text as the output filename.
- Appends ` 2`, ` 3`, etc. only when duplicate heading names collide.
- Writes content before the first matching heading to `<input> Preamble.md`.
- Ignores matching headings inside fenced code blocks.

## Audio & Music Tools

### Audiobook (M4B) Conversion

Convert folders of audio tracks into chaptered M4B audiobooks (one chapter per
track, natural-sorted, with embedded cover art). By default every immediate
subfolder of the input is its own book; use `--single` for one book. Tracks that
ffprobe reports as unreadable or zero-length (e.g. partial re-downloads) are
skipped automatically.

```bash
# A whole collection -> one .m4b per subfolder (output to a sibling dir):
uv run ./audio_folder_to_m4b.py "/path/to/Audiobook Collection"

# A single book folder, with author metadata:
uv run ./audio_folder_to_m4b.py "/path/to/Some Book" --single --artist "Author Name"

# Filter to specific books, or preview without encoding:
uv run ./audio_folder_to_m4b.py "/path/to/Collection" --book Pandas
uv run ./audio_folder_to_m4b.py "/path/to/Collection" --dry-run
```

### TIDAL Import

Match classical album reviews from Gramophone-style Markdown files to TIDAL
catalog entries. The pipeline parses source files into canonical JSON, searches
and scores candidates via the TIDAL API, and supports interactive labelling,
offline evaluation, and weight training.

Parse a source file into canonical album JSON, then match interactively:

```bash
uv run ./tidal_parse_to_json.py input.md --output albums.json
uv run ./tidal_match_from_json.py albums.json --resume
```

Train scoring weights from labelled truth records:

```bash
uv run ./tidal_match_from_json.py albums.json --train-coverage --training-out tidal_match_training.json
```

#### Gramophone ranking and local cover matching

Use `tidal_gramophone.py` for a JSON array of four-element rows containing
the title, credits with the label in parentheses, cover URL and review URL.
The interactive importer above retains its own automatic acceptance thresholds.
Gramophone ranking returns up to five suggestions per row for manual review.

```bash
uv run tidal_gramophone.py rows.json search.jsonl --year 2026
uv run tidal_gramophone.py rows.json search.jsonl --year 2026 --offline --covers covers
```

The first run uses TIDAL client credentials for the US catalog. The second
uses only local data after uv has installed dependencies. Repeat `--extra FILE`
to load supplemental query caches. Use `--details FILE` for JSON lines of
`[album_id, [album_type, track_count, duration, availability]]`.

The optional cover directory contains a PNG for each source or TIDAL image,
named with the SHA-256 hex digest of its UTF-8 URL and a `.png` suffix.
Use `tidal_pipeline.covers.thumbnail_path(directory, url)` to build paths.
The comparison reads these files locally. It does not download missing art.
Missing or blank images leave the text winner in place when its cover cannot
be evaluated. Only full albums among the next two results can move up.
The default compares 64-bit perceptual hashes and checks borderline cases
with SSIM. Use `--comparison phash` or `--comparison ssim` for a single method.
Covers can repeat across releases, so check the work, edition and artists.

Use `--barcodes codes.json` for a mapping of review URLs to trusted
12–14 digit barcode strings. Leading zeroes matter when storing codes.
An exact edition takes precedence over fuzzy ranking. Check `review_flags`
for an unavailable barcode, a possible mismatch or a split release.
`possible_split_release` lists related EPs for a human completeness check.

#### Booklet sources

Give `tidal_booklets.py` one reviewed recording per line. A search report
contains several possible albums, so select the recording first. For example,

```json
{"id":"390036405","title":"Telemann Ino","artists":["Telemann"],"barcode":"761203565825"}
{"title":"L’extase","artists":["Magdalena Kožená","Mitsuko Uchida"],"catalog":"PTC5187129"}
{"title":"Canteloube Martucci Diptyque","artists":["Sonya Yoncheva"],"artist_query":"Yoncheva","label_slug":"onyx"}
```

```bash
uv run tidal_booklets.py reviewed.jsonl
uv run tidal_booklets.py reviewed.jsonl --sources booklet-sources.json --offline
uv run tidal_booklets.py reviewed.jsonl --sources booklet-sources.json --find-pdfs
uv run tidal_booklets.py reviewed.jsonl --sources booklet-sources.json --gaps
```

Use `cd_barcode` for a different physical edition and `catalog` for a Naxos
library code such as `LIN/CKD792`. The script searches eClassical and supported
publisher catalogues, then reads PDFs in memory. Inspect the title, performers
and program before accepting a candidate. Missing text can mean a scanned PDF.
For valid DG (000289486) and ECM (0002894878) barcodes, the search checks Naxos for
the supplied number and the three preceding catalogue numbers with recalculated
check digits. These are leads only. Even the right performance may have a
theatre programme in place of a booklet. A `document_warning` flags possible
programmes and press releases from first-page text and ranks them last.

For manual review, the script reports retrieval errors and PDFs exceeding 64 MiB,
512 pages or two million extracted characters. It never edits the notes.

The optional source index maps TIDAL IDs to objects with `url`, `kind`,
`label` and an optional `barcode`. A review URL can serve as the key for an
album without a TIDAL ID. Use `pdf`, `reader`, `publisher` or `purchase` for
booklet sources. A `commentary`, `excerpt` or `radio` link alone remains in
`--gaps`. For example, this recording has both commentary and a paid booklet.

```json
{"123": {"kind":"commentary","label":"Notes","url":"https://example.org/notes","booklet_listing":{"kind":"purchase","url":"https://example.org/album"}}}
```

Use `single_track_listing` for an offer with a track purchase.
For split releases, supply an `ids` array and map
every part to the same source. Include the complete list of string IDs as
`parts` on each indexed entry to reject incomplete sets. Offline lookup reuses these decisions.
For an NMC catalogue number such as `NMCD288`, the script lists available zero-price booklet variants under `free_checkout`. It checks both the album and booklet SKUs and leaves checkout to the listener.

Supraphon CD barcodes trigger a catalogue search. `single_track_purchase` lists original CD booklets available with a track purchase. Generated A4 profiles are excluded.

`--gaps` emits original rows offline for recordings lacking a digital booklet source. A confirmed purchase listing beside an essay counts as a source.

`--find-pdfs` keeps indirect sources available while searching for a full
booklet. Reserve `kind` of `pdf` for direct booklet links. Set
`validation` to `publisher_link_only` when the publisher lists a PDF that
could not be opened.

#### Evaluation

Measure matching quality offline against a truth file (no API calls):

```bash
uv run ./tidal_eval.py album-debug/best2025.truth.json
uv run ./tidal_eval.py album-debug/best2025.truth.json --verbose
uv run ./tidal_eval.py album-debug/best2025.truth.json --json
```

Use quality gates to catch regressions:

```bash
uv run ./tidal_eval.py album-debug/best2025.truth.json --min-precision 0.90
```

Pass `--weights custom.json` to evaluate alternative scoring weights.

#### Improvement workflow

The truth file (`best2025.truth.json`) is a frozen gold set with cached
candidates and ground-truth labels. What you can improve determines which
tool to use:

| What you're tuning | Tool | API calls? |
|---|---|---|
| Scoring weights / features | `tidal_eval.py` | No |
| Query generation / candidate recall | `tidal_match_from_json.py --batch-review` | Yes |
| Truth labels (new albums) | `tidal_match_from_json.py` | Yes |

Re-scoring is deterministic — `tidal_eval.py` replays the cached candidates
through the same search/scoring/ranking driver without touching the API. If you
improve query generation (surfacing better candidates), re-run the matcher to
refresh the candidate pool, re-label any changed results, then re-eval.

Treat the truth file as read-only unless you deliberately want to extend or
refresh the ground truth.

#### Formal Matching Pipeline

See [TIDAL_ARCHITECTURE.md](TIDAL_ARCHITECTURE.md) for the current formal
pipeline, module map, and implementation invariants.

## Audio Transcription

OpenAI API (cloud transcription, uploads audio to OpenAI):

```bash
./audio_transcribe_openai.sh recording.m4a output.txt
./audio_transcribe_openai.sh --model gpt-transcribe recording.m4a output.txt
./audio_transcribe_openai.sh --chunk long_recording.m4a output.txt
```

Defaults to `gpt-transcribe` with JSON response validation and plain-text output.
As of October 2026, API pricing is **$0.0045/minute**; files have a **25 MB**
upload limit (larger inputs are compressed with ffmpeg).
Use `--model` for another compatible transcription model; the retired-in-2027
models emit a deprecation warning. This path does **not** produce speaker labels,
word timestamps, or subtitle metadata. Use a separately supported transcription
path when that metadata is needed. [OpenAI file transcription guide](https://developers.openai.com/api/docs/guides/speech-to-text).

When a recording still exceeds 25 MB after mono 16 kHz / 32 kbps compression,
the default command prints a silence-aware plan (at most one hour per part)
and stops **without uploading**. Inspect the proposed time boundaries, then
rerun with `--chunk` to authorize separately billed uploads. Each extracted
part is checked against the 25 MB limit before any request. The final transcript
labels each chunk's time range and joins texts in order; these are separate
recognition passes, not a continuous model transcript. If no suitable silence
exists, a hard cut can split words. On failure, the original recording and
existing output remain intact; validated partial transcripts under
`output.txt.openai-chunks/` are reused when the source, model and plan match.

Offline tests use a fake API (`uv run pytest tests/test_audio_transcribe_openai.py`).
Paid integration tests run **only** when explicitly enabled with both
`OPENAI_API_KEY` and `RUN_OPENAI_SMOKE=1`; normal CI makes no paid requests.

Local whisper-cpp (plain transcript by default):

```bash
uv run ./audio_transcribe_whisper.py interview.m4a
uv run ./audio_transcribe_whisper.py interview.m4a --format srt
uv run ./audio_transcribe_whisper.py interview.m4a --max-context -1
```

The local whisper-cpp wrapper defaults to `--max-context 0`, which disables
rolling text context between decode windows and reduces hallucination loops on
dictation or meeting audio with long pauses. For clean, continuous speech where
context carryover may improve accuracy, punctuation, or casing, use
`--max-context -1` to restore whisper-cpp's default behavior.

Apple Silicon VibeVoice-ASR via MLX (structured JSON by default):

```bash
uv run ./audio_transcribe_vibevoice.py interview.m4a
uv run ./audio_transcribe_vibevoice.py interview.m4a --context "speaker names, acronyms"
uv run ./audio_transcribe_vibevoice.py interview.m4a --format vtt -o interview.vtt
uv run ./audio_transcribe_vibevoice.py interview.m4a --format txt -o interview.txt
uv run ./audio_transcribe_vibevoice.py lecture.m4a --chunk-seconds 120

# Re-format an existing JSON transcript without re-transcribing:
uv run ./audio_transcribe_vibevoice.py --from-json interview.vibevoice.json --format vtt
uv run ./audio_transcribe_vibevoice.py --from-json interview.vibevoice.json --format srt -o interview.srt
uv run ./audio_transcribe_vibevoice.py --from-json interview.vibevoice.json --format diarized-txt -o interview.diarized.txt
uv run ./audio_transcribe_vibevoice.py --from-json interview.vibevoice.json --format diarized-breaks -o interview.breaks.txt
```

Enable pyannote speaker diarization when speaker labels are needed:

```bash
uv run ./audio_transcribe_whisper.py interview.m4a --diarization --num-speakers 2
```

Plain local Whisper uses `psutil` for its resource guard. With
`--diarization`, `uv` installs pyannote and its PyTorch dependencies on demand.

By default, the local script prints progress/ETA reports and writes `<input>.txt`.
With `--diarization`, it writes `<input>.spk.txt`. Use `--no-progress` to silence
progress reports or `--progress-interval SECONDS` to adjust their frequency.

Whisper and VibeVoice share the same local `txt`, `srt`, and `vtt` transcript
emitters. Whisper defaults to `diarized-txt` output when `--diarization` is
enabled. The VibeVoice script defaults to `mlx-community/VibeVoice-ASR-4bit`,
writes `<input>.vibevoice.json`, supports `json`, `txt`, `srt`, `vtt`,
`diarized-txt` (speaker-labeled paragraphs), and `diarized-breaks`
(paragraphs separated by `--- speaker change ---` markers), and downloads the
model through Hugging Face on first use. Use
`--from-json <input>.vibevoice.json --format <fmt>` to convert an existing JSON
transcript to any of the other formats without re-running ASR.

## Notes

- Local Whisper and VibeVoice runs share one resource guard: one model job at a
  time, at most four CPU threads (and no more than half the CPU count), lower
  scheduling priority, and a 200 ms memory check. It stops the worker process
  group if combined worker memory exceeds half of physical RAM. On macOS it
  measures physical footprint, including Metal and compressed allocations,
  and requires normal memory pressure at startup. During inference, critical
  pressure stops the job immediately. Warning pressure is advisory: it logs
  once and lets inference continue within the footprint budget. A sustained
  warning alone does not terminate a job. Low reported available memory alone
  does not stop a macOS job.
  Other platforms retain the RSS budget and an eighth-RAM system reserve.
  Unreadable monitoring data fails the job. `--threads` can lower Whisper's limit.
  ffmpeg decoding, encoding, and filter pools use one thread.
- These are safety guardrails, not an OS memory/GPU quota: sampling can overshoot,
  and GPU utilization is not capped. macOS emergency stops allow only 100 ms
  for graceful termination before killing the worker group; ordinary cancellation
  retains the two-second cleanup grace.
  VibeVoice also limits its reusable MLX cache to 256 MiB; MLX's half-RAM allocation
  guideline is not a hard limit. A stopped job fails without publishing a
  transcript; close unused memory-heavy apps or use Whisper.
- VibeVoice loads one lazy model for the entire run, including all audio chunks.
  Before inference it checks the actual model tensor size plus the 256 MiB
  cache allowance against the half-RAM budget, allowing for the process footprint
  measured before model loading. The cached default 4-bit model has 5.32 GiB of
  weights: on a 16 GiB Mac, weights/cache and process overhead must fit within
  the **8 GiB worker budget**. This permits macOS to reclaim caches and manage
  compression rather than requiring 7.57 GiB of reported available memory up
  front. Audio activations and inference can still exceed the budget; smaller
  chunks cannot shrink the weights. The parent reports the sampled peak worker
  footprint at completion. Waveform encoding uses 30-second windows with the
  causal encoder's full left context; only duplicate feature frames are trimmed.
  All features feed one transcription call, preserving speaker context across
  the recording. Language-model prefill uses 512-token batches to limit temporary
  allocations. This differs from `--chunk-seconds`, which makes separate
  transcription calls and resets speaker labels between them.
  In the default single-pass path, completed waveform encoders are released
  after their features are evaluated and before lazy language-model weights
  materialize. Explicit transcription chunks retain encoders for reuse.

- Scripts are standalone and run directly; no central build or test harness.
- Prefer small sample files for quick validation.
- Outputs default next to the input file unless overridden.

## Linting

```bash
ruff check .
ruff format --check .
```
