"""Compare local thumbnails without transmitting images to a recognition service."""

import re
from hashlib import sha256
from pathlib import Path

import imagehash
import numpy as np
from PIL import Image, ImageOps
from skimage.metrics import structural_similarity


def thumbnail_path(directory: Path, url: str) -> Path:
    """Use the source URL so identical covers from different editions remain distinct."""
    return directory / (sha256(url.encode()).hexdigest() + ".png")


def read_cover(directory, url):
    if not url:
        return None
    try:
        with Image.open(thumbnail_path(directory, url)) as image:
            gray = image.convert("L")
            # Blank placeholders share the same hash, even when their shades differ.
            if np.std(np.asarray(gray.resize((32, 32)))) < 4:
                return None
            return ImageOps.pad(gray, (128, 128), color=255)
    except (OSError, Image.DecompressionBombError):
        return None


def matches(reference, candidate, mode):
    """Use SSIM to corroborate borderline hashes without rejecting tonal variations."""
    if candidate is None:
        return False
    # Compare the 64-bit hashes first. Only borderline pairs need the more
    # expensive structural comparison. Standalone SSIM is a benchmark control.
    if mode != "ssim":
        distance = imagehash.phash(reference) - imagehash.phash(candidate)
        if mode == "phash" or distance <= 8 or distance > 14:
            return distance <= 8
    return (
        structural_similarity(np.asarray(reference), np.asarray(candidate), data_range=255) >= 0.8
    )


def eligible(hit, title):
    """Only promote albums, respecting explicit volume numbers."""
    if hit.get("album_type") != "ALBUM":
        return False
    volume = r"\bvol(?:ume)?\.?\s*(\d+)\b"
    requested = re.search(volume, title, re.I)
    actual = re.search(volume, hit.get("title", ""), re.I)
    return not (requested and actual and int(requested[1]) != int(actual[1]))


def rerank(url, hits, directory, mode="combined", title=""):
    """Keep text order on ties and restrict visual promotion to two runners-up."""
    source = read_cover(directory, url)
    if source is None or len(hits) < 2:
        return hits
    # Shared covers occur on previews. Keep the strongest text match when
    # its cover agrees or the image needed to disprove it is unavailable.
    first = read_cover(directory, hits[0].get("cover_url"))
    if first is None or matches(source, first, mode):
        return hits
    for i, hit in enumerate(hits[1:3], 1):
        if eligible(hit, title) and matches(
            source, read_cover(directory, hit.get("cover_url")), mode
        ):
            return [hit, *hits[:i], *hits[i + 1 :]]
    return hits
