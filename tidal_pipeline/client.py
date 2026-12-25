"""Public TIDAL client and backwards-compatible imports."""

from __future__ import annotations

from datetime import datetime, timezone

from tidal_pipeline import catalog, tracks
from tidal_pipeline.auth import (
    TIDAL_COUNTRY_CODE,
    TOKEN_FILE_DIR,
    TOKEN_FILE_NAME,
    OAuthHandler,
    get_valid_token,
    load_tokens,
    resolve_country_code,
    save_tokens,
    token_country_code,
)
from tidal_pipeline.catalog import _thumbnail
from tidal_pipeline.releases import valid_barcode
from tidal_pipeline.search_backend import AlbumDetail, AlbumHit, CachedSearchBackend, SearchBackend
from tidal_pipeline.transport import TidalTransport

__all__ = [
    "TIDAL_COUNTRY_CODE",
    "TOKEN_FILE_DIR",
    "TOKEN_FILE_NAME",
    "AlbumDetail",
    "AlbumHit",
    "CachedSearchBackend",
    "OAuthHandler",
    "SearchBackend",
    "TidalClient",
    "_thumbnail",
    "get_valid_token",
    "load_tokens",
    "resolve_country_code",
    "save_tokens",
    "token_country_code",
]


class TidalClient(TidalTransport, SearchBackend):
    # Older callers construct album hits through the client.
    _album_hit = staticmethod(catalog._album_hit)

    def search_albums(self, query: str, limit: int = 5) -> list[AlbumHit]:
        params = {"filter[query]": query, "include": "albums.artists,albums.coverArt"}
        resp = self._req("GET", "/searchResults", params=params)
        resp.raise_for_status()
        data = resp.json()
        results = data.get("data") if isinstance(data, dict) else None
        if not isinstance(results, list):
            raise ValueError("Expected a TIDAL search results list in data")
        if not results:
            return []
        search_node = results[0]
        if not isinstance(search_node, dict) or search_node.get("type") != "searchResults":
            raise ValueError("Unexpected TIDAL search response")
        return catalog._search_hits(data, search_node, limit)

    def albums_by_barcode(self, code: str) -> list[AlbumHit]:
        """Require the returned edition to match even if the service ignores its filter."""
        if not valid_barcode(code):
            raise ValueError("Expected a 12–14 digit barcode")
        params = {"filter[barcodeId]": code, "include": "artists,coverArt"}
        response = self._req("GET", "/albums", params=params)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ValueError("Expected a TIDAL album list in data")
        return catalog._barcode_hits(data, code)

    def get_album_details(self, album_id: str) -> AlbumDetail | None:
        resp = self._req("GET", f"/albums/{album_id}", params={"include": "artists,coverArt"})
        if resp.status_code == 404:
            return None
        resp.raise_for_status()

        return catalog.details(resp.json())

    def get_album_tracks(self, album_id: str, expected: int | None = None) -> list[str]:
        return tracks.album_tracks(self, album_id, expected)

    def get_current_user_id(self) -> str | None:
        resp = self._req("GET", "/users/me")
        if resp.status_code != 200:
            return None
        data = resp.json()
        item = data.get("data") if isinstance(data, dict) else None
        if isinstance(item, dict):
            user_id = item.get("id")
            if user_id:
                return str(user_id)
        return None

    def get_user_collection_id(self) -> str:
        user_id = self.get_current_user_id()
        if not user_id:
            raise RuntimeError("Failed to resolve current user id.")
        resp = self._req("GET", f"/userCollections/{user_id}")
        if resp.status_code != 200:
            raise RuntimeError(
                f"Failed to resolve user collection id: {resp.status_code} {resp.text}"
            )
        return user_id

    def add_albums_to_collection(self, collection_id: str, album_ids: list[str]) -> None:
        chunk_size = 50
        now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        # Collection membership is unique. Playlists can repeat a track.
        unique_ids = list(dict.fromkeys(album_ids))

        for i in range(0, len(unique_ids), chunk_size):
            chunk = unique_ids[i : i + chunk_size]
            body = {
                "data": [
                    {"type": "albums", "id": album_id, "meta": {"addedAt": now}}
                    for album_id in chunk
                ]
            }
            resp = self._req(
                "POST", f"/userCollections/{collection_id}/relationships/albums", json_data=body
            )
            if resp.status_code not in {200, 201, 204}:
                raise RuntimeError(
                    f"Failed to add albums to collection: {resp.status_code} {resp.text}"
                )

    def add_tracks_to_playlist(self, playlist_id: str, track_ids: list[str]) -> None:
        chunk_size = 20
        for i in range(0, len(track_ids), chunk_size):
            chunk = track_ids[i : i + chunk_size]
            body = {"data": [{"type": "tracks", "id": tid} for tid in chunk]}
            self._req("POST", f"/playlists/{playlist_id}/relationships/items", json_data=body)

    def create_playlist(self, name: str, description: str, is_public: bool) -> str:
        body = {
            "data": {
                "type": "playlists",
                "attributes": {"name": name, "description": description, "public": is_public},
            }
        }

        # The create endpoint varies between TIDAL API versions.
        for path in ["/my/playlists", "/playlists"]:
            try:
                resp = self._req("POST", path, json_data=body)
                if resp.status_code == 201:
                    loc = resp.headers.get("Location", "")
                    if loc:
                        return loc.split("/")[-1]
                    if resp.content:
                        return resp.json()["data"]["id"]
            except Exception:
                continue

        raise RuntimeError("Failed to create playlist.")

    def list_playlists(self, limit: int = 100) -> list[dict]:
        return [
            item
            for page in self._pages(f"/my/playlists?page[limit]={limit}")
            for item in tracks.records(page, "data")
        ]

    def get_playlist_track_album_ids(self, playlist_id: str) -> tuple[list[str], list[str]]:
        ids = [
            tid
            for page in self._pages(f"/playlists/{playlist_id}/relationships/items")
            for tid in tracks.track_ids(page, "data")
        ]
        mapping = tracks.track_albums(self, ids)
        return ids, [mapping[tid][0] for tid in ids if mapping.get(tid)]
