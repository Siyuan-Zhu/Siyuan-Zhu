"""The optional soundtrack piece for an edition.

The file is read for display only: anything wrong with it means no piece, never
a failed build.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import io
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import unquote, urlsplit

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
# What no public text may hold: private paths, sandbox routes, keys.
PRIVATE_TEXT = (
    r"file://",
    r"/private/tmp/",
    r"/tmp/",
    r"/Users/",
    r"/home/",
    r"[A-Za-z]:\\",
    r"readme-live-sandbox/(?:issues|raw)",
    r"wonsulting-ai-job-search-oct",
    r"(?:apify_api_|gh[pousr]_|AIza|ya29\.)[A-Za-z0-9_-]{20,}",
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
)
# Cc covers line breaks and tabs, Cf the direction codes; Cs cannot be written as UTF-8; Cn and Co have no known shape.
_HIDDEN_CATEGORIES = {"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp"}
# Letters and marks by category that show nothing: fillers and variation selectors.
_BLANK_CODES = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180F, 0x2800, 0x3164, 0xFFA0,
                *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}
# The scripts that spell with the two joiners (U+200C, U+200D), by the first word of their characters' names.
_JOINERS = {0x200C, 0x200D}
_JOINING_SCRIPTS = {"ARABIC", "SYRIAC", "MANDAIC", "NKO", "MONGOLIAN", "DEVANAGARI", "BENGALI", "GURMUKHI", "GUJARATI",
                    "ORIYA", "TAMIL", "TELUGU", "KANNADA", "MALAYALAM", "SINHALA", "KHMER", "MYANMAR"}
# The only forms in which a photograph's facts go public; there is no room in them for a sentence.
PHOTO_PAGE = re.compile(r"https://unsplash\.com/photos/[A-Za-z0-9_-]{5,40}")
PHOTO_PROFILE = re.compile(r"https://unsplash\.com/@[A-Za-z0-9_-]{1,60}")
_JAMENDO_PAGE = re.compile(r"https://www\.jamendo\.com/track/[0-9]{1,12}")
_PHOTO_SRC = re.compile(r"https://images\.unsplash\.com/photo-[0-9]{9,14}-[0-9a-f]{8,16}(?:\?.+)?")
_PHOTO_QUERY = {"ixlib": re.compile(r"rb-[0-9]\.[0-9]\.[0-9]"), "fit": re.compile("crop"), "crop": re.compile("entropy,edges")}
_PHOTO_MARK = re.compile(r"([A-Za-z0-9_-]{1,200})((?:%3D){0,2})")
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
    """True for a whole WebP file that holds one picture, which decodes, and no second part, which could carry a text."""
    if raw[:4] != b"RIFF" or raw[8:16] not in (b"WEBPVP8 ", b"WEBPVP8L"):
        return False
    picture = int.from_bytes(raw[16:20], "little")
    if not int.from_bytes(raw[4:8], "little") + 8 == len(raw) == 20 + picture + picture % 2:
        return False
    from PIL import Image

    try:
        with Image.open(io.BytesIO(raw), formats=["WEBP"]) as image:
            image.load()
    except Exception:
        return False
    return True


def known_query(address: str) -> bool:
    """True when the address has no query, or one that holds only the names its host may have, each once."""
    _, mark, query = address.partition("?")
    names = [part.partition("=")[0] for part in query.split("&")] if mark else []
    return len(names) == len(set(names)) and QUERY_NAMES.get(urlsplit(address).netloc, frozenset()).issuperset(names)


def photo_mark(value: str) -> bool:
    """True for Unsplash's mark (ixid), coded plain characters without a space. A mark with "search" holds search words."""
    match = _PHOTO_MARK.fullmatch(value)
    if not match or match[2] not in ("", "%3D" * (-len(match[1]) % 4)):
        return False
    try:
        raw = base64.urlsafe_b64decode(match[1] + "=" * (-len(match[1]) % 4))
        text = raw.decode("ascii")
    except (binascii.Error, UnicodeDecodeError):
        return False
    same = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") == match[1]
    return same and re.fullmatch("[!-~]+", text) is not None and "search" not in text.lower() and not private_text(text)


def photo_address(address: str) -> bool:
    """True for a photograph's address whose path and query have only the known forms."""
    if not _PHOTO_SRC.fullmatch(address) or not known_query(address):
        return False
    query = address.partition("?")[2]
    parts = [part.partition("=")[::2] for part in query.split("&")] if query else []
    return all(photo_mark(value) if name == "ixid" else _PHOTO_QUERY[name].fullmatch(value) for name, value in parts)


def plain_piece_link(piece: dict) -> bool:
    """True unless a Jamendo page is named with more than its track's number: the rest of the path is free text."""
    return piece["source"] != "Jamendo" or _JAMENDO_PAGE.fullmatch(piece["url"]) is not None


def private_text(value: object) -> bool:
    """Whether a text anywhere in the value holds a private path or a key, as written or percent-coded, however often."""
    if isinstance(value, dict):
        return any(private_text(part) for pair in value.items() for part in pair)
    if isinstance(value, (list, tuple)):
        return any(private_text(part) for part in value)
    if not isinstance(value, str):
        return False
    while True:
        if any(re.search(pattern, value) for pattern in PRIVATE_TEXT):
            return True
        plain = unquote(value)
        if plain == value:
            return False
        value = plain


def _joins(text: str, at: int) -> bool:
    """Whether the joiner at this place stands between two letters of one script that spells with it."""
    if not 0 < at < len(text) - 1:
        return False
    around = (text[at - 1], text[at + 1])
    scripts = {unicodedata.name(char, "").partition(" ")[0] for char in around}
    return len(scripts) == 1 and scripts <= _JOINING_SCRIPTS and all(unicodedata.category(char)[0] in "LM" for char in around)


def hidden_places(text: str) -> set[int]:
    """The places of the characters that a reader cannot see; a joiner that the spelling needs is not one of them."""
    return {at for at, char in enumerate(text)
            if (unicodedata.category(char) in _HIDDEN_CATEGORIES or ord(char) in _BLANK_CODES)
            and not (ord(char) in _JOINERS and _joins(text, at))}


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
    if hidden_places(value):
        raise ValueError(f"{name} holds a hidden character")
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
