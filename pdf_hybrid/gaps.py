"""Recover detector misses from dark pixels outside assigned boxes."""

import numpy as np
import pymupdf as pdf

from pdf_hybrid.layout import SCALE, Region


def _mask(pix, layout, rules):
    # Suppress known regions, native glyphs and thin ruling lines.
    rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
    mask = rgb.mean(axis=2) < 175
    for r in [b.box for b in layout] + [s.box for b in layout for s in b.items] + rules:
        left, t, rgt, bot = map(round, r * SCALE)
        mask[max(0, t - 3) : bot + 3, max(0, left - 3) : rgt + 3] = False
    return mask


def _merge(merged, band, mask):
    # Join small separated marks into a single signature crop.
    return (
        merged
        and band[0] - merged[-1][-1] < 10
        and len(merged[-1]) < 40
        and mask[merged[-1]].sum(axis=1).max() < 24
    )


def _bands(mask):
    rows = np.flatnonzero(mask.sum(axis=1) > 3)
    bands = np.split(rows, np.flatnonzero(np.diff(rows) > 2) + 1)
    merged = []
    for band in bands:
        if len(band) < 3:
            continue
        if _merge(merged, band, mask):
            merged[-1] = np.concatenate([merged[-1], band])
        else:
            merged.append(band)
    return merged


def gaps(pix, layout, rules):
    mask = _mask(pix, layout, rules)
    for band in _bands(mask):
        if len(band) < 6:
            continue
        y, z = int(band[0]), int(band[-1]) + 1
        cols = np.flatnonzero(mask[y:z].any(axis=0))
        if not cols.size:
            continue
        left, r = int(cols[0]), int(cols[-1]) + 1
        if r - left < 8:
            continue
        box = pdf.Rect(left, y, r, z) / SCALE
        label = "gap_image" if box.height > 22 or mask[y:z, left:r].mean() > 0.65 else "gap_text"
        yield Region(label, box)
