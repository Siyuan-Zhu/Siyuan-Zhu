"""The optional soundtrack piece for an edition.

The file is read for display only: anything wrong with it means no piece, never
a failed build.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import html
import io
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import unquote

SOUNDTRACK_PATH = "data/soundtrack.json"
RECORDING_PATH = "data/soundtrack_recording.json"
# The edition whose listening page was seen to answer at its public address. Written last, after the page itself.
LIVE_PATH = "data/listen_live.json"
SITE = "https://readmeproject.app"
SCHEMA_VERSION = 1
FIELDS = ("date", "word", "title", "credit", "maker", "licence", "licence_url", "source", "url")
# "played by" when the performer did not write the piece.
CREDITS = {"by", "played by"}
SHORT_FIELDS = {"title", "maker"}
SHORT_LIMIT = 120
LONG_LIMIT = 300
# A piece is a few hundred bytes; a bigger file is not one.
MAX_FILE_BYTES = 16384
_BY = "https://creativecommons.org/licenses/by/"
# The older attribution licences that Jamendo's makers chose, most of them written for one country.
_OLDER_BY = {"2.0": "at be cl de fr uk", "2.1": "jp", "2.5": "ar bg br ca co dk es hr il it nl pe pl se si tw za", "3.0": "nl"}
LICENCES = {
    "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "Public Domain Mark 1.0": "https://creativecommons.org/publicdomain/mark/1.0/",
    **{f"CC BY {version}": f"{_BY}{version}/" for version in ("2.0", "2.5", "3.0", "4.0")},
    **{f"CC BY {version} {land.upper()}": f"{_BY}{version}/{land}/" for version, lands in _OLDER_BY.items() for land in lands.split()},
}
# The one exact form of a piece's page at each source. A new source needs its own form first.
SOURCES = {
    "Jamendo": re.compile(r"https://www\.jamendo\.com/track/[0-9]{1,12}"),
    "Wikimedia Commons": re.compile(r"https://commons\.wikimedia\.org/wiki/File:[^\s/?#]+"),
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
# The listening files are also searched for these; the edition's own pages may hold an address.
_MORE_PRIVATE_TEXT = (
    r"/var/folders/",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"[\w.+-]+@[\w-]+\.\w{2,}",
    r"/root/",
    r"sk-ant-[A-Za-z0-9_-]{10,}",
    r"\bAKIA[0-9A-Z]{16}\b",
    r"xox[abeoprs]-[A-Za-z0-9-]{10,}",
    r"lin_api_[A-Za-z0-9]{20,}",
)
# A handle: an at sign that opens a word and is followed by a name. One inside a word, after a slash (the photograph's
# profile address) or before a space or a number is not. A title, a maker or a name may hold one: it is theirs to say.
_HANDLE = r"(?<![\w/+@])@[A-Za-z_][A-Za-z0-9_.]{0,29}"
_NAMES = {"title", "maker", "name"}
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
_PHOTO_SRC = re.compile(r"https://images\.unsplash\.com/photo-[0-9]{9,14}-[0-9a-f]{8,16}(?:\?(.+))?")
_PHOTO_QUERY = {"ixid": re.compile(r"([A-Za-z0-9_-]{1,200})((?:%3D){0,2})"), "ixlib": re.compile(r"rb-[0-9]\.[0-9]\.[0-9]"),
                "fit": re.compile("crop"), "crop": re.compile("entropy,edges")}
# What a field of Unsplash's mark (ixid) may say besides a number or nothing. Search words are not in this list.
_MARK_FIELD = re.compile("[0-9]{0,20}|all|collection|en|photo|photo-page|photo-related|photos|random")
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


def _photo_mark(value: str) -> bool:
    """True for Unsplash's mark (ixid): the coded fields are empty, numbers or a few known words."""
    text, padding = _PHOTO_QUERY["ixid"].fullmatch(value).groups()
    needed = -len(text) % 4
    if padding not in ("", "%3D" * needed):
        return False
    try:
        raw = base64.urlsafe_b64decode(text + "=" * needed)
        fields = raw.decode("ascii").split("|")
    except (binascii.Error, UnicodeDecodeError):
        return False
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") == text and all(map(_MARK_FIELD.fullmatch, fields))


def photo_address(address: str) -> bool:
    """True for a photograph's address whose path and query have only the known forms, each name once."""
    match = _PHOTO_SRC.fullmatch(address)
    if not match:
        return False
    parts = [part.partition("=")[::2] for part in match[1].split("&")] if match[1] else []
    return len(dict(parts)) == len(parts) and all(
        name in _PHOTO_QUERY and _PHOTO_QUERY[name].fullmatch(value) and (name != "ixid" or _photo_mark(value))
        for name, value in parts)


def private_text(value: object, handles: bool = True) -> bool:
    """Whether a text anywhere in the value holds a private path or a key, as written or in another coding, however often.

    A handle (@name) counts too, except in the text of a title, a maker or a name.
    """
    if isinstance(value, dict):
        return any(private_text(key) or private_text(part, handles and key not in _NAMES) for key, part in value.items())
    if isinstance(value, (list, tuple)):
        return any(private_text(part, handles) for part in value)
    if not isinstance(value, str):
        return False
    while True:
        if any(re.search(pattern, value) for pattern in PRIVATE_TEXT + _MORE_PRIVATE_TEXT + ((_HANDLE,) if handles else ())):
            return True
        # NFKC turns a full-width slash into a plain one.
        plain = unicodedata.normalize("NFKC", html.unescape(unquote(value)))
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


def has_hidden_char(value: str) -> bool:
    """Whether the text holds a character that a reader cannot see: the page's rule, and the one rule for a piece's text."""
    return bool(hidden_places(value))


def clean_text(value: object) -> str:
    """The text as it may be shown: no hidden character, and one plain space wherever there was any space or line break."""
    if not isinstance(value, str):
        return ""
    hidden = hidden_places(value)
    return " ".join("".join(char for at, char in enumerate(value) if at not in hidden or char.isspace()).split())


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
    # The sources write other spaces too; only single plain ones go further.
    return " ".join(value.split())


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
    if piece["source"] not in SOURCES or not SOURCES[piece["source"]].fullmatch(piece["url"]):
        raise ValueError("url must be the piece's own page on the named source")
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
        if not value.startswith("https://"):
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


def live_record(date: str, publication_id: str) -> dict:
    """What LIVE_PATH holds once the page of this edition has answered."""
    return {"schema_version": SCHEMA_VERSION, "date": date, "publication_id": publication_id}


def live_page(root: Path | str, date: str, publication_id: str) -> str | None:
    """The address of this edition's listening page, or None when it is not known to be there with its music. Never raises."""
    folder = Path(root)
    try:
        if not publication_id or _read_json(folder / LIVE_PATH) != live_record(date, publication_id):
            return None
        night = load_json((folder / "data/listen" / f"{date}.json").read_bytes())
        there = night["publication_id"] == publication_id and night["piece"] is not None
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print("[listen] the picture opens no page: invalid record", file=sys.stderr)
        return None
    return f"{SITE}/{date}/" if there else None
