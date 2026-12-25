#!/usr/bin/env python3
# /// script
# dependencies = ["requests", "Pillow", "ImageHash", "numpy", "scikit-image"]
# ///
"""Rank Gramophone records (title, credits, image URL, review URL) for manual review.

uv run tidal_gramophone.py rows.json hits.jsonl --year 2025 --barcodes codes.json
uv run tidal_gramophone.py rows.json hits.jsonl --year 2025 --offline --extra more.jsonl --details details.jsonl --covers covers --comparison combined
"""

import argparse
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit

import requests

from tidal_pipeline.client import TidalClient
from tidal_pipeline.normalize import normalize
from tidal_pipeline.releases import exact_editions, load_barcodes, report


def extra_queries(title, artist):
    """Pair a quoted album title with a soloist or conductor, and a work with its ensemble."""
    tokens = normalize(artist).split()
    words = normalize(title).split()
    if not tokens or not words:
        return []
    result = []
    if "/" in artist:
        result.append(f"{words[0]} {tokens[0]}")
    quoted = re.search(r"‘([^’]+)’", title)
    if quoted:
        name = normalize(quoted[1]).split()
        if name:
            result.append(f"{name[0]} {tokens[-1]}")
            result.append(f"{name[-1]} {tokens[:2][-1]}")
    return result


def queries(title, credits, image, review):
    artist = re.sub(r"\bet al\b|\bmandolin/lute\b", "", credits.split("(")[0])
    artist = re.sub(r"\b(org|pf|vn|vc|va|sop|ten|bar|mez|Sols|cond|dir|fl|cl|hp|bs)\b", "", artist)
    names = normalize(artist.split("/")[-1]).split()
    words = normalize(title).split()
    slug = urlsplit(review).path.rstrip("/").split("/")[-1].replace("-", " ")
    # Keep short composer pairs and leading soloists even when the review slug
    # names a different work or the credits end with the conductor.
    lead = normalize(artist).split()[:2]
    return list(
        dict.fromkeys(
            q
            for q in (
                slug,
                *extra_queries(title, artist),
                " ".join(words[:1] + names[-2:]),
                " ".join(names[-2:]),
                " ".join(words[:4]),
                " ".join(words[:2] + names[:2]),
                " ".join(lead),
                " ".join(words[:2]),
                " ".join(words[:3]),
                " ".join(w for w in words if w not in {"js", "of", "the"}),
            )
            if q
        )
    )


def barcode_keys(code):
    # Old caches contain both UPC and zero-padded EAN/GTIN keys.
    return dict.fromkeys("barcode:" + code.lstrip("0").zfill(width) for width in (12, 13, 14))


def pending_barcodes(rows, codes, cache):
    pending = {}
    for row in rows:
        code = codes.get(row[3])
        if code and not any(k in cache or k in pending for k in barcode_keys(code)):
            pending["barcode:" + code] = None
    return pending


def collect(source, output, barcodes=None):
    response = requests.post(
        "https://auth.tidal.com/v1/oauth2/token",
        auth=(os.environ["TIDAL_CLIENT_ID"], os.environ["TIDAL_CLIENT_SECRET"]),
        data={"grant_type": "client_credentials"},
        timeout=20,
    )
    response.raise_for_status()
    token = response.json()["access_token"]
    cache = load_cache(output) if output.exists() else {}
    pending = dict.fromkeys(q for row in source for q in queries(*row) if q not in cache)

    pending.update(pending_barcodes(source, barcodes or {}, cache))

    def search(q):
        client = TidalClient(token, "US")
        for attempt in range(5):
            try:
                lookup = client.albums_by_barcode if q.startswith("barcode:") else None
                hits = lookup(q[8:]) if lookup else client.search_albums(q, 20)
                return [asdict(h) for h in hits]
            except requests.HTTPError as exc:
                if exc.response is None or exc.response.status_code != 429 or attempt == 4:
                    raise
                time.sleep(10 * (attempt + 1))

    with output.open("a", encoding="utf-8") as stream, ThreadPoolExecutor(3) as pool:
        for q, hits in zip(pending, pool.map(search, pending), strict=True):
            print(json.dumps([q, hits], ensure_ascii=False), file=stream, flush=True)


def load_cache(output):
    with output.open(encoding="utf-8") as stream:
        return dict(json.loads(line) for line in stream)


def cached_hits(cache, keys):
    return [h for q in keys for h in cache.get(q, []) if isinstance(h, dict) and h.get("id")]


def rank(row, cache, year, covers=None, comparison="combined", barcode=None):
    from tidal_pipeline.gramophone import rank_candidates

    pool = cached_hits(cache, queries(*row))
    if barcode:
        direct = cached_hits(cache, barcode_keys(barcode))
        exact = exact_editions(pool + direct, barcode)
        if exact:
            return rank_candidates(row, exact, year)
    hits = {h["id"]: h for h in pool}
    ordered = rank_candidates(row, hits, year)
    if covers is None:
        return ordered
    from tidal_pipeline.covers import rerank

    return rerank(row[2], ordered, covers, comparison, row[0])


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--year", type=int, required=True, help="Gramophone selection year")
    parser.add_argument("--offline", action="store_true", help="Use only cached search results")
    parser.add_argument(
        "--extra",
        type=Path,
        action="append",
        default=[],
        help="Additional query cache (repeatable)",
    )
    parser.add_argument("--details", type=Path, help="Cached album metadata keyed by TIDAL ID")
    parser.add_argument(
        "--covers", type=Path, help="Local thumbnail directory. Never downloads images."
    )
    parser.add_argument(
        "--comparison",
        choices=("phash", "ssim", "combined"),
        default="combined",
        help="Local artwork comparison method",
    )
    parser.add_argument(
        "--barcodes", type=Path, help="JSON mapping of review URLs to verified barcode strings"
    )
    args = parser.parse_args()
    if args.covers is not None and not args.covers.is_dir():
        parser.error("--covers must be an existing directory")
    return args


def main():
    args = parse_args()
    rows = json.loads(args.source.read_text(encoding="utf-8"))
    codes = load_barcodes(args.barcodes)
    if not args.offline:
        collect(rows, args.cache, codes)
    cache = load_cache(args.cache)
    # Replaying cached queries keeps the same review path as live retrieval.
    for extra in args.extra:
        cache.update(load_cache(extra))
    if args.details:
        apply_metadata(cache, load_cache(args.details))
    for i, row in enumerate(rows, 1):
        code = codes.get(row[3])
        hits = rank(row, cache, args.year, args.covers, args.comparison, code)
        result = report(i, row, hits)
        if code and not exact_editions(hits, code):
            result["review_flags"].append("barcode_unconfirmed")
        print(json.dumps(result, ensure_ascii=False))


def apply_metadata(cache, details):
    for hits in cache.values():
        for hit in hits:
            if isinstance(hit, dict) and hit.get("id") in details:
                hit["album_type"] = details[hit["id"]][0]


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"ERROR: {error}") from error
