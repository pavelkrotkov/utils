#!/usr/bin/env python3
# /// script
# dependencies = ["requests", "beautifulsoup4", "pymupdf==1.27.2.2"]
# ///
"""Find booklet candidates for reviewed albums. Output JSON lines for human review.

uv run tidal_booklets.py reviewed.jsonl --sources booklet-sources.json --offline
uv run tidal_booklets.py reviewed.jsonl --sources booklet-sources.json --find-pdfs
uv run tidal_booklets.py reviewed.jsonl --sources booklet-sources.json --gaps

Input JSON lines: {"title":"...", "artists":["..."], "barcode":"...", "catalog":"LIN/CKD792"}
Use a reviewed TIDAL candidate (with barcode), optionally enriched with a physical
barcode ("cd_barcode") or Naxos label/catalog pair. Never selects a search winner.
For releases sold under another barcode, supply "artist_query" (one surname) and
"label_slug" (the label prefix on eClassical). Only matching work titles are inspected.
A publisher catalogue number such as PTC5187129 or PROSP0115 can be used on its own.
"""

import argparse
import json
from pathlib import Path

from tidal_pipeline.booklet_index import has_booklet, reviewed_source, verified_pdf
from tidal_pipeline.booklet_media import nmc_booklets, source_errors
from tidal_pipeline.booklet_pdf import inspect_pdf
from tidal_pipeline.booklet_sources import documents, sources, supplied_codes
from tidal_pipeline.supraphon import single_track_offers


def fetch_candidates(row, urls, checked, errors):
    for url in urls:
        if url in checked:
            continue
        with source_errors(url, errors):
            checked[url] = inspect_pdf(row, url)


def add_offers(report, key, offers):
    with source_errors(key, report["errors"]):
        for offer in offers:
            report.setdefault(key, []).append(offer)


def candidates(row):
    checked, errors = {}, []
    for source in sources(row):
        with source_errors(source, errors):
            fetch_candidates(row, documents(source, row, errors), checked, errors)
    results = [item for item in checked.values() if item]
    results.sort(
        key=lambda x: (
            not x.get("document_warning"),
            not x["check_number"],
            bool(x["credit_words"]),
            len(x["title_words"]),
            x["pages"],
        ),
        reverse=True,
    )
    report = {"title": row["title"], "id": row.get("id"), "candidates": results, "errors": errors}
    add_offers(report, "free_checkout", nmc_booklets(row.get("catalog"), errors))
    for code in dict.fromkeys(c.lstrip("0").zfill(13) for c in supplied_codes(row)):
        add_offers(report, "single_track_purchase", single_track_offers(code, errors))
    return report


def lookup(row, index, offline, find_pdfs=False):
    if "candidates" in row:
        raise ValueError("Select a reviewed album first, not a ranking report")
    source = reviewed_source(row, index)
    result = {"title": row["title"], "review": row.get("review"), "source": source}
    if offline:
        return result
    # A label essay or a store page should not suppress the search for a full PDF.
    if source and (not find_pdfs or verified_pdf(source)):
        return result
    result.update(candidates(row))
    return result


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("input", type=Path)
    parser.add_argument(
        "--sources",
        type=Path,
        help="Reviewed sources by TIDAL ID or, for unlinked recordings, review URL",
    )
    parser.add_argument(
        "--offline", action="store_true", help="Only match the supplied source index"
    )
    parser.add_argument(
        "--find-pdfs",
        action="store_true",
        help="Search again for recordings with only indirect sources",
    )
    parser.add_argument(
        "--gaps",
        action="store_true",
        help="Emit original rows without a digital booklet source, offline",
    )
    args = parser.parse_args()
    if args.gaps:
        args.offline = True
    if args.find_pdfs and args.offline:
        parser.error("--find-pdfs requires network access")
    if args.offline and not args.sources:
        parser.error("--offline requires --sources")
    return args


def main():
    args = parse_args()
    index = json.loads(args.sources.read_text(encoding="utf-8")) if args.sources else {}
    for line in args.input.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if args.gaps:
            if not has_booklet(lookup(row, index, True)["source"]):
                print(line)
            continue
        print(
            json.dumps(lookup(row, index, args.offline, args.find_pdfs), ensure_ascii=False),
            flush=True,
        )


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as error:
        raise SystemExit(f"ERROR: {error}") from error
