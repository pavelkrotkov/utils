"""Find Supraphon original CD booklet offers, excluding printable profiles."""

import re

import requests

from tidal_pipeline.booklet_media import source_errors

ROOT = "https://www.supraphonline.cz"


def page(path, **params):
    from bs4 import BeautifulSoup

    response = requests.get(ROOT + path, params=params, timeout=15)
    response.raise_for_status()
    return BeautifulSoup(response.content, "html.parser")


def original_booklet(text, number):
    return (
        re.search(rf"Katalogové číslo: SU {number}-[02]\b", text) is not None
        and "Booklet původního CD ke stažení v PDF" in text
        and "zakoupenu minimálně jednu skladbu z tohoto alba" in text
    )


def single_track_offers(barcode, errors=None):
    match = re.fullmatch(r"0099925([0-9]{4})[02][0-9]", str(barcode or "").zfill(13))
    if not match:
        return
    number = match[1]
    search = page("/vyhledavani", q="SU " + number)
    paths = dict.fromkeys(
        a["href"].split("?")[0] for a in search.select('.albumlist a[href^="/album/"]')
    )
    for path in list(paths)[:4]:
        with source_errors(path, errors):
            album = page(path)
            if original_booklet(album.get_text(" ", strip=True), number):
                yield {
                    "url": ROOT + path,
                    "title": album.title.get_text(strip=True),
                    "catalog": "SU " + number,
                }
