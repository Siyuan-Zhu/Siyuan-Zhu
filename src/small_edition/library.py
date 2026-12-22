"""The photo library: photographs for a search, and the camera's record of one. It only reads."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional
from urllib.parse import quote, urlsplit

import httpx

from src.zeitgeist.media_provenance import unsplash_evidence
from src.zeitgeist.visual_router import _candidate_from_unsplash

from .photograph import PER_SEARCH, Row

API = "https://api.unsplash.com"
PICTURES = "images.unsplash.com"


class LibraryUnavailable(RuntimeError):
    """The library gave no usable answer. The message holds nothing of the request."""


class Library:
    def __init__(self, key: str, *, transport: Optional[httpx.BaseTransport] = None) -> None:
        shared = {"timeout": 10, "follow_redirects": False, "transport": transport}
        self._api = httpx.Client(base_url=API, headers={"Authorization": f"Client-ID {key}", "Accept-Version": "v1"}, **shared)
        self._pictures = httpx.Client(**shared)  # the key is for the API only

    def _read(self, path: str, **params: Any) -> Dict[str, Any]:
        reply = self._api.get(path, params=params)
        if reply.status_code != 200:
            raise LibraryUnavailable("The photo library did not answer")
        return reply.json()

    def _thumbnail(self, item: Mapping[str, Any]) -> bytes:
        """The small picture, or nothing: a photograph without one is not looked at."""
        address = str((item.get("urls") or {}).get("small") or "")
        if urlsplit(address).hostname != PICTURES:
            return b""
        try:
            reply = self._pictures.get(address)
        except httpx.HTTPError:
            return b""
        return reply.content if reply.status_code == 200 else b""

    def search(self, query: str, page: int) -> List[Row]:
        found = self._read("/search/photos", query=query, page=page, per_page=PER_SEARCH, orientation="landscape",
                           content_filter="high")["results"]
        rows = (_candidate_from_unsplash(item, self._thumbnail(item)) for item in found)
        return [row for row in rows if row]

    def evidence(self, row: Row) -> Optional[Mapping[str, Any]]:
        """The provenance by the full record of the photograph, which is kept on the row for the pictures."""
        try:
            detail = self._read("/photos/" + quote(str(row["photo_id"]), safe=""))
        except (LibraryUnavailable, httpx.HTTPError):
            return None
        if detail.get("id") != row["photo_id"]:
            return None
        row["_source_detail"] = detail
        return unsplash_evidence(detail)
