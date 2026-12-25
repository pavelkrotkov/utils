"""Album records and the offline search backend."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import asdict, dataclass
from typing import Protocol, runtime_checkable

from tidal_pipeline.serde import parse_list, parse_string


@dataclass
class AlbumHit:
    id: str
    title: str
    artists: list[str]
    release_date: str
    copyright: str
    cover_url: str = ""
    album_type: str = ""
    barcode: str = ""

    @classmethod
    def from_dict(cls, candidate: dict) -> AlbumHit:
        return cls(
            id=parse_string(candidate.get("id")),
            barcode=parse_string(candidate.get("barcode")),
            cover_url=parse_string(candidate.get("cover_url")),
            album_type=parse_string(candidate.get("album_type")),
            title=parse_string(candidate.get("title")),
            artists=parse_list(candidate.get("artists")),
            release_date=parse_string(candidate.get("release_date")),
            copyright=parse_string(candidate.get("copyright")),
        )


@dataclass
class AlbumDetail:
    id: str
    title: str
    artists: list[str]
    release_date: str
    copyright: str
    track_count: int | None = None
    album_type: str = ""
    cover_url: str = ""
    barcode: str = ""


@runtime_checkable
class SearchBackend(Protocol):
    def search_albums(self, query: str, limit: int = 5) -> list[AlbumHit]: ...

    def get_album_details(self, album_id: str) -> AlbumDetail | None: ...


class CachedSearchBackend:
    """Offline SearchBackend backed by cached truth-record candidates."""

    def __init__(self, truth_records: Iterable[dict]) -> None:
        self._hits_by_query: dict[str, list[AlbumHit]] = {}
        self._details_by_id: dict[str, AlbumDetail] = {}
        self._seen_by_query: dict[str, set[str]] = {}

        for record in truth_records:
            if not isinstance(record, dict):
                continue
            for raw_candidate in record.get("candidates") or []:
                if not isinstance(raw_candidate, dict):
                    continue
                hit = AlbumHit.from_dict(raw_candidate)
                # Match the first occurrence used for cached query hits.
                self._details_by_id.setdefault(
                    hit.id,
                    AlbumDetail(
                        **asdict(hit),
                        track_count=raw_candidate.get("track_count"),
                    ),
                )
                for query in filter(None, raw_candidate.get("queries") or []):
                    self._add_query_hit(str(query), hit)

    def _add_query_hit(self, query: str, hit: AlbumHit) -> None:
        """Add a cached hit once per query, keeping metadata from the first occurrence."""
        if not query:
            return
        seen = self._seen_by_query.setdefault(query, set())
        if hit.id in seen:
            return
        seen.add(hit.id)
        self._hits_by_query.setdefault(query, []).append(hit)

    def search_albums(self, query: str, limit: int = 5) -> list[AlbumHit]:
        return list(self._hits_by_query.get(query, []))[:limit]

    def get_album_details(self, album_id: str) -> AlbumDetail | None:
        return self._details_by_id.get(str(album_id))
