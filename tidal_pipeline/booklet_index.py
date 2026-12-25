"""Reuse only complete, reviewed editions from the local booklet index."""


def linked(entry):
    if not isinstance(entry, dict):
        return False
    url = entry.get("url")
    return isinstance(url, str) and bool(url.strip())


def part_ids(value):
    if not isinstance(value, list):
        raise ValueError("ids and parts must be arrays")
    return [str(key) for key in value]


def complete_set(ids, entries):
    if not all(map(linked, entries)) or len(set(ids)) != len(ids):
        return False
    if len({item["url"] for item in entries}) != 1:
        return False
    return all(sorted(part_ids(item.get("parts", ids))) == sorted(ids) for item in entries)


def reviewed_source(row, index):
    """A review URL is a fallback only when the recording has no TIDAL ID."""
    keys = part_ids(row.get("ids", [])) or [str(row.get("id") or row.get("review"))]
    entries = [index.get(key) for key in keys]
    if not complete_set(keys, entries):
        return None
    code = row.get("barcode")
    known = entries[0].get("barcode")
    if code and known and str(code).zfill(14) != str(known).zfill(14):
        return None
    return entries[0]


def has_booklet(source):
    if not linked(source):
        return False
    return source.get("kind") in {"pdf", "reader", "publisher", "purchase"} or any(
        linked(source.get(k)) for k in ("booklet_listing", "single_track_listing")
    )


def verified_pdf(source):
    return source.get("kind") == "pdf" and not source.get("validation")
