"""Public PDF attachments from publishers and performers, matched by catalogue number."""

import re
from contextlib import contextmanager
from urllib.parse import urlencode, urlsplit

import requests

# Restrict both the query and returned attachments to known public catalogues.
MEDIA = {
    "PTC": "www.pentatonemusic.com",
    "PROSP": "www.solomonsknot.co.uk",
}


@contextmanager
def source_errors(source, errors):
    """Keep independent results when one catalogue page fails."""
    try:
        yield
    except (requests.RequestException, ValueError, RuntimeError, KeyError, TypeError) as exc:
        if errors is None:
            raise
        errors.append(f"{source}: {exc}")


def media_source(catalog):
    number = catalog.split("/")[-1]
    match = re.fullmatch(r"([A-Z]+)[0-9]+", number)
    if not match or match[1] not in MEDIA:
        return None
    params = urlencode({"search": number, "mime_type": "application/pdf", "_fields": "source_url"})
    return f"https://{MEDIA[match[1]]}/wp-json/wp/v2/media?{params}"


def records(value):
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("Expected a list of publisher records")
    return value


def booklet_urls(source):
    from urllib.parse import parse_qs

    parts = urlsplit(source)
    number = parse_qs(parts.query)["search"][0]
    response = requests.get(source, timeout=20)
    response.raise_for_status()
    prefix = f"https://{parts.netloc}/wp-content/uploads/"
    # A search can include the back cover, sales sheet and multiple unrelated releases.
    pattern = re.compile(rf"(?<![A-Za-z0-9]){number}(?![A-Za-z0-9])", re.I)
    for item in records(response.json()):
        url = item["source_url"]
        if not isinstance(url, str):
            raise ValueError("Expected a publisher attachment URL")
        name = url.rsplit("/", 1)[-1]
        if (
            url.startswith(prefix)
            and pattern.search(name)
            and re.search(r"booklet.*\.pdf$", name, re.I)
        ):
            yield url


def work_pages(row, pages):
    """A release may be filed under its composers rather than its marketing title."""
    from tidal_pipeline.normalize import normalize

    words = set(normalize(row["title"]).split())
    words -= {"piano", "concerto", "symphony", "string", "quartet", "sonata", "violin"}
    anchors = {w for w in words if len(w) > 3}
    prefix = row["label_slug"].lower()
    matches = []
    for page in pages:
        label, slug = urlsplit(page).path.rstrip("/").split("/")[-2:]
        if label != prefix and not label.startswith(prefix + "-"):
            continue
        overlap = anchors.intersection(normalize(slug.replace("-", " ")).split())
        if overlap:
            matches.append((len(overlap), page))
    return [page for _, page in sorted(matches, reverse=True)[:3]]


def nmc_variant(variant, catalog):
    return (
        variant.get("sku") == catalog + "_PDF"
        and str(variant.get("title")).lower() in {"booklet pdf", "pdf booklet"}
        and variant.get("price") == 0
        and variant.get("available") is True
        and str(variant.get("id")).isdigit()
    )


def nmc_matches(variants, catalog):
    # NMC reused the NMCD291_PDF SKU on NMCD287. Check the album itself.
    if any(v.get("sku") == catalog for v in variants):
        yield from (v for v in variants if nmc_variant(v, catalog))


def nmc_booklets(catalog, errors=None):
    """List zero-price checkout links separately from direct PDFs."""
    if not re.fullmatch(r"NMCD[0-9]+", catalog or ""):
        return
    host = "https://www.nmcrec.co.uk"
    params = {
        "q": catalog,
        "resources[type]": "product",
        "resources[options][fields]": "variants.sku",
    }
    search = requests.get(host + "/search/suggest.json", params=params, timeout=20)
    search.raise_for_status()
    for product in records(search.json()["resources"]["results"]["products"]):
        with source_errors(catalog, errors):
            handle = product["handle"]
            if not re.fullmatch(r"[a-z0-9-]+", handle):
                continue
            page = f"{host}/products/{handle}"
            result = requests.get(page + ".js", timeout=20)
            result.raise_for_status()
            for variant in nmc_matches(records(result.json()["variants"]), catalog):
                yield {
                    "url": f"{page}?variant={variant['id']}",
                    "title": product["title"],
                    "catalog": catalog,
                }


def document_warning(first_page):
    """Flag a possible programme or press sheet without discarding the PDF."""
    heading = " ".join(first_page.lower().split())[:300]
    if re.search(r"\b(?:temporada|season|spielzeit)\s+\d{4}\s*[-–/]\s*\d{2,4}\b", heading):
        return "season_programme"
    if re.search(r"\b\d{1,2}:\d{2}\s*(?:am|pm)\b", heading) and "presents" in heading:
        return "event_programme"
    if re.search(
        r"\b(?:press release|for immediate release|releases first-ever recording|the new album by)\b",
        heading,
    ):
        return "press_release"
    return None
