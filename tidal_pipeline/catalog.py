"""Interpret TIDAL album resources and included artwork."""

from dataclasses import asdict

from tidal_pipeline.releases import valid_barcode
from tidal_pipeline.search_backend import AlbumDetail, AlbumHit
from tidal_pipeline.serde import parse_string

Included = dict[tuple[str, str], dict]


def _thumbnail(files: list) -> str:
    # Aim for the 320px reference used by local cover comparison.
    sizes = {}
    for file in files:
        if not isinstance(file, dict):
            continue
        meta = file.get("meta")
        width = meta.get("width") if isinstance(meta, dict) else None
        if isinstance(width, (float, int)) and isinstance(file.get("href"), str):
            sizes[abs(width - 320)] = file["href"]
    return sizes[min(sizes)] if sizes else ""


def _barcode_hits(data: dict, code: str) -> list[AlbumHit]:
    included = _included(data)
    hits = []
    for item in data["data"]:
        if not isinstance(item, dict) or item.get("type") != "albums" or not item.get("id"):
            raise ValueError("Unexpected TIDAL album resource")
        hit = _album_hit(item, included)
        if valid_barcode(hit.barcode) and hit.barcode.zfill(14) == code.zfill(14):
            hits.append(hit)
    return hits


def _included(data: dict) -> Included:
    items = data.get("included", [])
    if not isinstance(items, list):
        raise ValueError("Expected a TIDAL included list")
    try:
        return {(x["type"], x["id"]): x for x in items}
    except (TypeError, KeyError) as exc:
        raise ValueError("Unexpected included TIDAL resource") from exc


def _search_hits(data: dict, search_node: dict, limit: int) -> list[AlbumHit]:
    included = _included(data)
    # Preserve the search ranking, independent of the included resource order.
    albums = search_node.get("relationships", {}).get("albums", {}).get("data", [])
    return [
        _album_hit(included[("albums", rel["id"])], included)
        for rel in albums[:limit]
        if rel.get("type") == "albums" and ("albums", rel["id"]) in included
    ]


def _cover_url(covers: list, included: Included) -> str:
    for cover in covers:
        art = included.get(("artworks", cover.get("id")), {}).get("attributes", {})
        if art.get("mediaType") == "IMAGE":
            url = _thumbnail(art.get("files") or [])
            if url:
                return url
    return ""


def _album_hit(item: dict, included: Included) -> AlbumHit:
    attr = item.get("attributes", {})
    rel = item.get("relationships") or {}
    artists = [
        included.get(("artists", a["id"]), {}).get("attributes", {}).get("name")
        for a in rel.get("artists", {}).get("data") or []
    ]
    return AlbumHit(
        id=item["id"],
        barcode=parse_string(attr.get("barcodeId")),
        title=parse_string(attr.get("title")),
        artists=list(filter(None, artists)),
        album_type=parse_string(attr.get("albumType")),
        release_date=parse_string(attr.get("releaseDate")),
        copyright=str(attr.get("copyright") or ""),
        cover_url=_cover_url(rel.get("coverArt", {}).get("data") or [], included),
    )


def details(data: dict) -> AlbumDetail | None:
    item = data.get("data")
    if not item or item.get("type") != "albums":
        return None
    included = _included(data)
    hit = _album_hit(item, included)
    return AlbumDetail(**asdict(hit), track_count=item.get("attributes", {}).get("numberOfItems"))
