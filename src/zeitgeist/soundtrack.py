"""The optional soundtrack piece for an edition.

The file is read for display only: anything wrong with it means no piece, never
a failed build.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit

SOUNDTRACK_PATH = "data/soundtrack.json"
RECORDING_PATH = "data/soundtrack_recording.json"
SCHEMA_VERSION = 1
FIELDS = ("date", "word", "title", "credit", "maker", "licence", "licence_url", "source", "url")
# "played by" when the performer did not write the piece.
CREDITS = {"by", "played by"}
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
SOURCES = {
    "www.jamendo.com": "Jamendo",
    "archive.org": "Internet Archive",
    "freemusicarchive.org": "Free Music Archive",
    "commons.wikimedia.org": "Wikimedia Commons",
}
# The names that the query of a listening page's address may hold, by host. A host that is not here may have no query.
QUERY_NAMES = {
    "images.unsplash.com": frozenset({"ixid", "ixlib", "fit", "crop"}),
    "prod-1.storage.jamendo.com": frozenset({"trackid", "format", "from"}),
}
# The files of one listening night: its date, then .json, .webp or -dark.webp, and nothing else.
_LISTEN_NAME = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})(\.json|\.webp|-dark\.webp)")
RECORDING_FIELDS = ("date", "url", "stream_url", "seconds", "loudness")
LOUDNESS_VALUES = 120
ADDRESS_LIMIT = 600
# Cc covers line breaks and tabs; Cs cannot be written as UTF-8.
_REFUSED_CATEGORIES = {"Cc", "Cs", "Zl", "Zp"}
_DIRECTION_CODES = {0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def listen_night(name: str) -> str | None:
    """The date of a listening file's name, or None when the name is not one of the three or the date is not real."""
    match = _LISTEN_NAME.fullmatch(name)
    if not match:
        return None
    try:
        datetime.date.fromisoformat(match[1])
    except ValueError:
        return None
    return match[1]


def is_webp(raw: bytes) -> bool:
    """True for a whole WebP file that holds one picture and nothing else: no second part, which could carry a text."""
    if raw[:4] != b"RIFF" or raw[8:16] not in (b"WEBPVP8 ", b"WEBPVP8L"):
        return False
    picture = int.from_bytes(raw[16:20], "little")
    return int.from_bytes(raw[4:8], "little") + 8 == len(raw) == 20 + picture + picture % 2


def known_query(address: str) -> bool:
    """True when the address has no query, or one that holds only the names its host may have, each once."""
    _, mark, query = address.partition("?")
    names = [part.partition("=")[0] for part in query.split("&")] if mark else []
    return len(names) == len(set(names)) and QUERY_NAMES.get(urlsplit(address).netloc, frozenset()).issuperset(names)


def load_json(raw: bytes) -> object:
    """JSON in which no object, at any depth, names a key twice: a reader would check only the last of the two."""
    def once(pairs: list) -> dict:
        found = dict(pairs)
        if len(found) != len(pairs):
            raise ValueError("a key stands twice")
        return found
    return json.loads(raw.decode("utf-8"), object_pairs_hook=once)


def public_json(value: object) -> bytes:
    """The bytes of a listening file in the public repository."""
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _check_text(name: str, value: object, limit: int | None = None) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{name} must be a non-empty string without outer spaces")
    limit = limit or (SHORT_LIMIT if name in SHORT_FIELDS else LONG_LIMIT)
    if len(value) > limit:
        raise ValueError(f"{name} is too long")
    for char in value:
        if unicodedata.category(char) in _REFUSED_CATEGORIES or ord(char) in _DIRECTION_CODES:
            raise ValueError(f"{name} holds a control or direction character")
    return value


def _check_link(url: str, source: str) -> None:
    if any(char.isspace() or char in "#?" for char in url):
        raise ValueError("url must not hold spaces, a query or a fragment")
    parts = urlsplit(url)
    # Comparing the raw host part also refuses a user name, a port or capitals.
    if parts.scheme != "https" or SOURCES.get(parts.netloc) != source:
        raise ValueError("url must be an https link on the named source")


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
    if piece["credit"] not in CREDITS:
        raise ValueError("unknown credit")
    _check_link(piece["url"], piece["source"])
    return {"schema_version": version, **piece}


def _read_json(path: Path) -> object:
    with path.open("rb") as handle:
        raw = handle.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("soundtrack file is too large")
    return load_json(raw)


def read_piece(path: Path) -> dict:
    return validate_piece(_read_json(path))


def validate_recording(payload: object) -> dict:
    """The facts of the recording that the listening page plays; loudness is null for a plain line."""
    if not isinstance(payload, dict) or set(payload) != {"schema_version", *RECORDING_FIELDS}:
        raise ValueError("recording must hold exactly the expected keys")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported recording schema_version")
    date = _check_text("date", payload["date"])
    if not _DATE.fullmatch(date):
        raise ValueError("date must be YYYY-MM-DD")
    datetime.date.fromisoformat(date)
    url, stream = (_check_text(name, payload[name], ADDRESS_LIMIT) for name in ("url", "stream_url"))
    for name, value in (("url", url), ("stream_url", stream)):
        if urlsplit(value).scheme != "https":
            raise ValueError(f"{name} must be an https link")
    seconds, loudness = payload["seconds"], payload["loudness"]
    if type(seconds) is not int or not 10 <= seconds <= 3600:
        raise ValueError("seconds must be a whole number from 10 to 3600")
    if loudness is not None and not (
        isinstance(loudness, list) and len(loudness) == LOUDNESS_VALUES
        and all(type(value) is int and 0 <= value <= 100 for value in loudness)
    ):
        raise ValueError("loudness must be 120 whole numbers from 0 to 100, or null")
    return {"schema_version": SCHEMA_VERSION, "date": date, "url": url, "stream_url": stream, "seconds": seconds,
            "loudness": loudness}


def read_recording(path: Path) -> dict:
    return validate_recording(_read_json(path))


def load_piece(root: Path | str, date: str, word: str) -> dict | None:
    """The piece for this edition, or None. Never raises.

    The file stays in place after its day, so a piece for another edition is normal and
    silent. A damaged file prints one line on stderr, since some callers put JSON on stdout.
    """
    try:
        piece = read_piece(Path(root) / SOUNDTRACK_PATH)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        print("[soundtrack] ignored: invalid", file=sys.stderr)
        return None
    matches = piece["date"] == date and piece["word"].casefold() == word.casefold()
    return piece if matches else None
