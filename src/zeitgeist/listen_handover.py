"""The edition's half of a listening page: what only the edition run knows, kept for the later join.

This module may not import src.sound (the edition run must not load it); the page's own reader checks the result later.
"""

from __future__ import annotations

import unicodedata
from typing import Any, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ALT_LIMIT = 400
# Values of the crop address that belong to the edition's own size, not to the photograph.
SIZE_VALUES = frozenset({"w", "h", "q", "fm"})
_BLANKS = {"Cc", "Zl", "Zp"}
_HIDDEN = {"Cf", "Cs"}


class NoHalf(ValueError):
    """The night has no edition half; reason is a short code for the log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def clean_text(value: object) -> str:
    """Text with control characters and line breaks as spaces, other hidden characters gone, spaces joined."""
    if not isinstance(value, str):
        return ""
    kept = (" " if unicodedata.category(c) in _BLANKS else "" if unicodedata.category(c) in _HIDDEN else c for c in value)
    return " ".join("".join(kept).split())


def _cut(text: str, limit: int) -> str:
    """The text cut at a word within limit (hard, when one word is longer)."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    if text[limit] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip()


def _address(raw: object, access_key: str) -> str:
    parts = urlsplit(raw) if isinstance(raw, str) else None
    if parts is None or parts.scheme != "https" or parts.hostname != "images.unsplash.com":
        raise NoHalf("no_address")
    if access_key and access_key in raw:
        raise NoHalf("no_address")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k not in SIZE_VALUES], safe=",")
    return urlunsplit(parts._replace(query=query, fragment=""))


def photo_facts(medium: Optional[str], attribution: Mapping[str, Any], alt: object, word: str,
                access_key: str = "") -> dict:
    """The photograph's address, credit and alternative text for the page; raises NoHalf with the reason."""
    if medium != "PHOTOGRAPHY":
        raise NoHalf("no_photograph")
    src = _address(attribution.get("raw_crop_url"), access_key)
    name = clean_text(attribution.get("photographer_name"))
    profile, page = attribution.get("photographer_url"), attribution.get("unsplash_url")
    if not name or not isinstance(profile, str) or not isinstance(page, str):
        raise NoHalf("no_credit")
    text = _cut(clean_text(alt), ALT_LIMIT) or f"The photograph for {clean_text(word)}, by {name}."
    return {"src": src, "name": name, "profile": profile, "page": page, "alt": text}
