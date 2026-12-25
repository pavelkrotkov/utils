"""Bound remote booklet inspection and report evidence for manual review."""

import requests

from tidal_pipeline.booklet_media import document_warning
from tidal_pipeline.normalize import normalize
from tidal_pipeline.releases import number_conflict


def pdf_bytes(url):
    content = bytearray()
    with requests.get(url, timeout=25, stream=True) as response:
        response.raise_for_status()
        for block in response.iter_content(65536):
            content.extend(block)
            if len(content) > 64 * 1024 * 1024:
                raise ValueError("PDF over 64 MiB, review manually")
    if b"%PDF-" not in content[:100]:
        raise ValueError("Not a PDF")
    return content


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

    with pymupdf.open(stream=pdf_bytes(url), filetype="pdf") as doc:
        if len(doc) < 3:
            return None
        if len(doc) > 512:
            raise ValueError("Over 512 pages, review manually")
        pages = []
        remaining = 2_000_000
        for page in doc:
            text = page.get_text()
            remaining -= len(text)
            if remaining < 0:
                raise ValueError("Over two million characters, review manually")
            pages.append(text)
        return {
            "url": url,
            "pages": len(doc),
            "document_warning": document_warning(pages[0]),
            **evidence(row, " ".join(pages)),
        }
