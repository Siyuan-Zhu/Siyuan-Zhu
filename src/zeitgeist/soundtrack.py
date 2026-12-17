"""The optional music line shown above the picture credit.

The file is read for display only: anything wrong with it means no line, never
a failed build.
"""

from __future__ import annotations

import datetime
import json
from html import escape
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit

SOUNDTRACK_PATH = "data/soundtrack.json"
SCHEMA_VERSION = 1
FIELDS = ("date", "word", "title", "maker", "licence", "licence_url", "source", "url")
SHORT_FIELDS = {"title", "maker"}
SHORT_LIMIT = 120
LONG_LIMIT = 300
# A piece is a few hundred bytes; a bigger file is not one.
MAX_FILE_BYTES = 16384
LICENCES = {
    "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "Public Domain Mark 1.0": "https://creativecommons.org/publicdomain/mark/1.0/",
    "CC BY 3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC BY 4.0": "https://creativecommons.org/licenses/by/4.0/",
}
HOSTS = frozenset(
    {"www.jamendo.com", "archive.org", "freemusicarchive.org", "commons.wikimedia.org", "musopen.org"}
)
# Cc covers line breaks and tabs; Cs cannot be written as UTF-8.
_REFUSED_CATEGORIES = {"Cc", "Cs", "Zl", "Zp"}
_DIRECTION_CODES = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A))
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _check_text(name: str, value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{name} must be a non-empty string without outer spaces")
    limit = SHORT_LIMIT if name in SHORT_FIELDS else LONG_LIMIT
    if len(value) > limit:
        raise ValueError(f"{name} is too long")
    for char in value:
        if unicodedata.category(char) in _REFUSED_CATEGORIES or ord(char) in _DIRECTION_CODES:
            raise ValueError(f"{name} holds a control or direction character")
    return value


def _check_link(value: str) -> None:
    if any(char.isspace() for char in value) or "#" in value:
        raise ValueError("url must not hold spaces or a fragment")
    parts = urlsplit(value)
    # Comparing the raw host part also refuses a user name, a port or capitals.
    if parts.scheme != "https" or parts.netloc not in HOSTS:
        raise ValueError("url must be an https link on a listed host")


def validate_piece(payload: object) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"schema_version", *FIELDS}:
        raise ValueError("soundtrack must hold exactly the expected keys")
    version = payload["schema_version"]
    if type(version) is not int or version != SCHEMA_VERSION:
        raise ValueError("unsupported soundtrack schema_version")
    piece = {name: _check_text(name, payload[name]) for name in FIELDS}
    if not _DATE.fullmatch(piece["date"]):
        raise ValueError("date must be YYYY-MM-DD")
    datetime.date.fromisoformat(piece["date"])
    if LICENCES.get(piece["licence"]) != piece["licence_url"]:
        raise ValueError("licence and licence_url do not match")
    _check_link(piece["url"])
    return {"schema_version": version, **piece}


def _read(path: Path) -> object:
    with path.open("rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("soundtrack file is too large")
    return json.loads(raw.decode("utf-8"))


def load_piece(root: Path | str, date: str, word: str) -> dict | None:
    """The piece for this edition, or None. Never raises.

    A refusal prints one fixed line on stderr, since stdout carries JSON in some callers.
    """
    path = Path(root) / SOUNDTRACK_PATH
    try:
        piece = validate_piece(_read(path))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        print("[soundtrack] ignored: invalid", file=sys.stderr)
        return None
    if piece["date"] != date or piece["word"].casefold() != word.casefold():
        print("[soundtrack] ignored: other edition", file=sys.stderr)
        return None
    return piece


def line_html(piece: dict) -> str:
    # Placeholder markup until the final line design is chosen.
    link, title, maker = escape(piece["url"]), escape(piece["title"]), escape(piece["maker"])
    licence_link, licence = escape(piece["licence_url"]), escape(piece["licence"])
    return f'Music: <a href="{link}"><i>{title}</i></a> by {maker}, <a href="{licence_link}">{licence}</a>'
