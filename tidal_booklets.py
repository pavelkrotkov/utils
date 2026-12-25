#!/usr/bin/env python3
# /// script
# dependencies = ["requests", "beautifulsoup4", "pymupdf"]
# ///
"""Find booklet candidates for reviewed albums. Output JSON lines for human review.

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

import requests

from tidal_pipeline.booklet_media import document_warning, nmc_booklets
from tidal_pipeline.booklet_sources import documents, sources
from tidal_pipeline.normalize import normalize
from tidal_pipeline.releases import number_conflict
from tidal_pipeline.supraphon import single_track_offers


def evidence(row, text):
    words = set(normalize(text).split())
    title = set(normalize(row["title"]).split())
    credits = set(normalize(" ".join(row.get("artists", []))).split())
    common = {"orchestra", "philharmonic", "symphony", "quartet", "choir", "ensemble"}
    work = {w for w in title if len(w) >= 4} & words
    names = {w for w in credits - common if len(w) >= 4} & words
    return {
        "title_words": sorted(work),
        "credit_words": sorted(names),
        "check_number": number_conflict(row["title"], text),
    }


def inspect_pdf(row, url):
    import pymupdf

    response = requests.get(url, timeout=25)
    response.raise_for_status()
    if b"%PDF-" not in response.content[:100]:
        raise ValueError("Not a PDF")
    with pymupdf.open(stream=response.content, filetype="pdf") as doc:
        if len(doc) < 3:
            return None
        first = doc[0].get_text()
        text = " ".join([first, *(page.get_text() for page in doc.pages(1))])
        return {
            "url": url,
            "pages": len(doc),
            "document_warning": document_warning(first),
            **evidence(row, text),
        }


def fetch_candidates(row, urls, checked, errors):
    for url in urls:
        if url in checked:
            continue
        try:
            checked[url] = inspect_pdf(row, url)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            errors.append(f"{url}: {exc}")


def add_offers(report, key, offers):
    try:
        if listings := list(offers):
            report[key] = listings
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        report["errors"].append(f"{key}: {exc}")


def candidates(row):
    checked, errors = {}, []
    for source in sources(row):
        try:
            fetch_candidates(row, documents(source, row), checked, errors)
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            errors.append(f"{source}: {exc}")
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
    add_offers(report, "free_checkout", nmc_booklets(row.get("catalog")))
    add_offers(report, "single_track_purchase", single_track_offers(row.get("barcode")))
    return report


def conflicting_codes(left, right):
    return bool(left and right and left.zfill(14) != right.zfill(14))


def complete_set(ids, entries):
    if not all(entries) or len(set(ids)) != len(ids):
        return False
    if len({item["url"] for item in entries}) != 1:
        return False
    return all(set(item.get("parts", ids)) == set(ids) for item in entries)


def reviewed_source(row, index):
    """Reuse a reviewed link only for the same edition, including split releases."""
    ids = row.get("ids") or [row.get("id")]
    if ids == [None]:
        # A reviewed release without a TIDAL ID can still have a booklet.
        return index.get(row.get("review"))

    ids = list(map(str, ids))
    entries = [index.get(key) for key in ids]
    if not complete_set(ids, entries):
        return None
    code = row.get("barcode")
    known = entries[0].get("barcode")
    if conflicting_codes(code, known):
        return None
    return entries[0]


def has_booklet(source):
    if not source:
        return False
    return source.get("kind") in {"pdf", "reader", "publisher", "purchase"} or any(
        source.get(k, {}).get("url") for k in ("booklet_listing", "single_track_listing")
    )


def verified_pdf(source):
    return source.get("kind") == "pdf" and not source.get("validation")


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
    parser = argparse.ArgumentParser(description=__doc__)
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
    main()
