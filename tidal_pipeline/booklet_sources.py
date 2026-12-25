"""Discover possible booklet PDFs on public label and distributor sites."""

import re
from itertools import chain
from urllib.parse import quote, urljoin

import requests

from tidal_pipeline.booklet_media import booklet_urls, media_source, work_pages


def supplied_codes(row):
    for name in ("barcode", "cd_barcode"):
        code = str(row.get(name) or "")
        if re.fullmatch(r"[0-9]{12,14}", code):
            yield code


def barcodes(row):
    for code in supplied_codes(row):
        yield code
        # UPC-A and EAN-13 sometimes appear padded to 14 digits on TIDAL.
        for width in (13, 12):
            yield code.lstrip("0").zfill(width)


def gtin(stem):
    total = sum(int(digit) * weight for digit, weight in zip(stem, (3, 1) * 6 + (3,), strict=True))
    return stem + str(-total % 10)


def nearby_editions(barcode):
    """Probe only the observed DG and ECM series. Adjacent editions need human review."""
    code = str(barcode or "").zfill(14)
    match = re.fullmatch(r"(000289486|0002894878)[0-9]+", code)
    if len(code) != 14 or not match or gtin(code[:-1]) != code:
        return
    label = "DGG/" if match[1] == "000289486" else "ECM/"
    for offset in (0, 1, 2, 3):
        stem = str(int(code[:-1]) - offset).zfill(13)
        if stem.startswith(match[1]):
            yield label + gtin(stem)


def naxos_url(catalog):
    if re.fullmatch(r"[A-Z0-9]{3}/[A-Za-z0-9.-]+", catalog):
        label, number = catalog.split("/")
        if number not in {".", ".."}:
            return f"https://cdn.naxosmusiclibrary.com/sharedfiles/booklets/{label}/booklet-{number}.pdf"
    return None


def sources(row):
    catalog = row.get("catalog", "")
    if media := media_source(catalog):
        yield media
    nearby = chain.from_iterable(map(nearby_editions, supplied_codes(row)))
    for edition in dict.fromkeys([catalog, *nearby]):
        if url := naxos_url(edition):
            yield url
    if row.get("artist_query") and row.get("label_slug"):
        yield "https://www.eclassical.com/en/search/" + quote(row["artist_query"], safe="")
    for code in dict.fromkeys(barcodes(row)):
        yield f"https://www.eclassical.com/en/search/{code}"


def links(url, prefix):
    from bs4 import BeautifulSoup

    response = requests.get(url, timeout=20)
    response.raise_for_status()
    page = BeautifulSoup(response.content, "html.parser")
    urls = (urljoin(url, a["href"]) for a in page.select("a[href]"))
    return dict.fromkeys(u for u in urls if u.startswith(prefix) and u != prefix)


def matching_pages(source, row):
    pages = links(source, "https://www.eclassical.com/eclassical/labels/")
    if source.rsplit("/", 1)[-1].isdigit():
        return pages
    return work_pages(row, pages)


def documents(source, row=None, errors=None):
    if "/wp-json/" in source:
        yield from booklet_urls(source)
        return
    if source.endswith(".pdf"):
        yield source
        return
    for page in matching_pages(source, row):
        try:
            attachments = links(page, "https://eclassical.textalk.se/shop/")
        except requests.RequestException as exc:
            if errors is None:
                raise
            errors.append(f"{page}: {exc}")
            continue
        for url in attachments:
            if url.lower().endswith(".pdf"):
                yield url
