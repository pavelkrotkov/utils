"""Ordered album and playlist track lookup across the three TIDAL APIs."""

from urllib.parse import parse_qsl, urlsplit


def records(obj, key):
    items = obj.get(key) if isinstance(obj, dict) else None
    if isinstance(items, list):
        yield from (item for item in items if isinstance(item, dict))


def track_ids(page, key):
    for item in records(page, key):
        if item.get("type") == "tracks" and item.get("id"):
            yield str(item["id"])


def album_tracks(client, album_id, expected):
    ids = {}
    for page in client._pages(f"/albums/{album_id}/relationships/items", {"include": "items"}):
        for key in ("data", "included"):
            ids.update(dict.fromkeys(track_ids(page, key)))
    best = list(ids)
    # Preserve order from one source, never splice partially overlapping editions.
    for fallback in (v1_tracks, web_tracks):
        if best and (expected is None or len(best) >= expected):
            break
        other = fallback(client, album_id)
        if len(other) > len(best):
            best = other
    return best


def v1_tracks(client, album_id):
    offset = 0
    total = None
    ids = {}
    while total is None or offset < total:
        resp = client._req_v1(
            f"/albums/{album_id}/tracks", params={"limit": "100", "offset": str(offset)}
        )
        if resp.status_code != 200:
            break
        data = resp.json()
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list) or not items:
            break
        ids.update(dict.fromkeys(v1_ids(items)))
        # Offsets count raw items, including duplicates and non-track entries.
        offset += len(items)
        if total is None:
            total = data.get("totalNumberOfItems")
    return list(ids)


def v1_ids(items):
    for item in items:
        if isinstance(item, dict) and item.get("id") is not None:
            yield str(item["id"])


def item_ids(container):
    for entry in records(container, "items"):
        item = entry.get("item")
        if not isinstance(item, dict):
            item = entry
        kind = entry.get("type") or item.get("type")
        if (not kind or kind == "track") and item.get("id"):
            yield str(item["id"])


def web_items(doc):
    ids = list(item_ids(doc))
    paths = []
    for row in (doc, *records(doc, "rows")):
        for module in records(row, "modules"):
            if module.get("type") != "ALBUM_ITEMS":
                continue
            paged = module.get("pagedList")
            if isinstance(paged, dict):
                if paged.get("dataApiPath"):
                    paths.append(paged["dataApiPath"])
                ids.extend(item_ids(paged))
            ids.extend(item_ids(module))
    return ids, paths


def web_tracks(client, album_id):
    resp = client._req_web_v1("/pages/album", params={"albumId": str(album_id)})
    if resp.status_code != 200:
        return []
    ids, paths = web_items(resp.json())
    for path in dict.fromkeys(paths):
        # Take only the path and query. Credentials stay on the web API host.
        parsed = urlsplit(path)
        resp = client._req_web_v1(
            "/" + parsed.path.lstrip("/"), params=dict(parse_qsl(parsed.query))
        )
        if resp.status_code == 200:
            more, _ = web_items(resp.json())
            ids.extend(more)
    return list(dict.fromkeys(ids))


def album_ids(item):
    albums = item.get("relationships", {}).get("albums", {}).get("data", [])
    if isinstance(albums, dict):
        albums = [albums]
    return [str(a["id"]) for a in albums if isinstance(a, dict) and a.get("id")]


def track_albums(client, ids):
    unique = list(dict.fromkeys(ids))
    result = {}
    for start in range(0, len(unique), 50):
        params = {"filter[id]": unique[start : start + 50], "include": "albums"}
        resp = client._req("GET", "/tracks", params=params)
        if resp.status_code == 200:
            for item in records(resp.json(), "data"):
                if item.get("id"):
                    result[str(item["id"])] = album_ids(item)
    return result
