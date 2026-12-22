"""The record behind one listening page: an edition, its photograph and its piece of music.

The edition run writes the record; nothing in it is typed by hand. read_night checks every value
before a page exists, because the page is public and the photograph's and the recording's facts
come from outside services.
"""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import os
import re
from typing import Callable, Mapping
from urllib.parse import unquote, urlsplit

from src.zeitgeist.soundtrack import (
    LOUDNESS_VALUES, PHOTO_PAGE, PHOTO_PROFILE, clean_text, photo_address, validate_piece,
)

SCHEMA_VERSION = 1
# The edition is measured on a grid this wide.
GRID = 1200
PHOTO_HOST = "images.unsplash.com"
JAMENDO_HOST = "prod-1.storage.jamendo.com"
# The environment variable that holds the client id of the Jamendo account; its value may never be in a public address.
CLIENT_ID_VARIABLE = "JAMENDO_CLIENT_ID"
RECORDING_HOSTS = {JAMENDO_HOST: "Jamendo", "upload.wikimedia.org": "Wikimedia Commons"}
TEXT_CONTRAST = 4.5
# template: the page layout that mirrors it. Three templates set the lettering on the photograph and share one.
LAYOUTS = {
    "S1_PLATE": "plate", "S1_WALL": "wall", "S1_BLEED": "bleed", "S1_SLEEVE": "sleeve", "S1_ENTRY": "entry",
    "S1_FRAME": "photo", "S1_SUBTITLE": "photo", "S1_CAESURA": "photo",
}
# font key of the edition: (CSS family, italic, file)
FONTS = {
    "corm": ("Corm", False, "corm.woff2"), "corm_i": ("Corm", True, "corm-italic.woff2"),
    "instr": ("Instr", False, "instr.woff2"), "instr_i": ("Instr", True, "instr-italic.woff2"),
    "caslond": ("Caslon", False, "caslon.woff2"), "marc": ("Marc", False, "marcellus.woff2"),
    "gloock": ("Gloock", False, "gloock.woff2"),
}


def whole_font(file: str) -> str:
    """The file that the drawing measures with: a browser takes a character outside the cut from the whole font (<name>-all.woff2). Marcellus is not cut."""
    return file if file == "marcellus.woff2" else file.replace(".woff2", "-all.woff2")


COLOURS = {"bg", "bg_play", "ink", "quiet", "accent", "word"}

_HEX = re.compile(r"#[0-9a-f]{6}")


@dataclass(frozen=True)
class Line:
    text: str
    align: str
    x: float
    base: float
    size: float
    tracking: float
    upper: bool
    font: str
    weight: int
    line_height: float
    ascent: float
    descent: float
    cap: float

    @property
    def italic(self) -> bool:
        return FONTS[self.font][1]


@dataclass(frozen=True)
class Night:
    date: datetime.date
    word: str
    phrase: str
    alt: str
    template: str
    centred: bool
    height: float
    photo_width: float
    photo_height: float
    word_line: Line
    phrase_lines: tuple[Line, ...]
    ink: tuple[str, str, str] | None
    colours: Mapping[str, Mapping[str, str | None]]
    photo_src: str
    photographer: str
    profile: str
    photo_page: str
    # None, None on a night without music.
    piece: Mapping[str, object] | None
    audio: str | None
    seconds: int
    shape: tuple[float, ...] | None
    # The way the art director picked for bar 1 ("frame" or "track"); None leaves it to the date.
    bar_style: str | None = None

    @property
    def layout(self) -> str:
        return LAYOUTS[self.template]


def _text(record: Mapping, name: str, limit: int) -> str:
    value = record.get(name)
    if not isinstance(value, str) or not value or value != value.strip() or len(value) > limit:
        raise ValueError(f"{name} must be 1 to {limit} characters without outer spaces")
    if value != clean_text(value):
        raise ValueError(f"{name} holds a hidden character or another space than a single plain one")
    return value


def _number(record: Mapping, name: str, low: float, high: float) -> float:
    value = record.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    # Infinity and not-a-number fail this too.
    if not low <= value <= high:
        raise ValueError(f"{name} is outside {low} to {high}")
    return float(value)


def _flag(record: Mapping, name: str) -> bool:
    if not isinstance(record.get(name), bool):
        raise ValueError(f"{name} must be true or false")
    return record[name]


def _mapping(record: Mapping, name: str) -> Mapping:
    if not isinstance(record.get(name), dict):
        raise ValueError(f"{name} must be an object")
    return record[name]


def _form(record: Mapping, name: str, right: Callable[[str], object]) -> str:
    value = _text(record, name, 600)
    if not right(value):
        raise ValueError(f"{name} does not have the form of its address")
    return value


def _line(raw: object) -> Line:
    if not isinstance(raw, dict):
        raise ValueError("a line must be an object")
    if not isinstance(raw.get("font"), str) or raw["font"] not in FONTS:
        raise ValueError("a line uses an unknown font")
    if not isinstance(raw.get("align"), str) or raw["align"] not in {"left", "right", "center"}:
        raise ValueError("a line has an unknown alignment")
    return Line(
        text=_text(raw, "text", 200), align=raw["align"], x=_number(raw, "x", 0, GRID), base=_number(raw, "base", 0, 4000),
        size=_number(raw, "size", 8, 400), tracking=_number(raw, "tracking", -0.2, 1), upper=_flag(raw, "upper"), font=raw["font"],
        weight=400 if raw.get("weight") is None else int(_number(raw, "weight", 100, 900)), line_height=_number(raw, "lh", 8, 600),
        ascent=_number(raw, "asc", 0, 600), descent=_number(raw, "desc", 0, 600), cap=_number(raw, "cap", 1, 600),
    )


def _lettering(record: Mapping, word: str, phrase: str) -> tuple[Line, tuple[Line, ...]]:
    lines = _mapping(record, "lines")
    if not isinstance(lines.get("phrase"), list):
        raise ValueError("lines must hold the word and the phrase")
    word_line, phrase_lines = _line(lines.get("word")), tuple(_line(raw) for raw in lines["phrase"][:5])
    if word_line.text != word or " ".join(line.text for line in phrase_lines) != phrase or len(phrase_lines) > 4:
        raise ValueError("the lines are not the word and the phrase")
    return word_line, phrase_lines


def _ink(record: Mapping) -> tuple[str, str, str]:
    raw = _mapping(record, "ink")
    ink = (raw.get("word"), raw.get("phrase"), raw.get("stop"))
    if not all(isinstance(value, str) and _HEX.fullmatch(value) for value in ink):
        raise ValueError("ink must hold three colours")
    return ink


def _luminance(colour: str) -> float:
    def channel(value: int) -> float:
        share = value / 255
        return share / 12.92 if share <= 0.04045 else ((share + 0.055) / 1.055) ** 2.4
    red, green, blue = (channel(int(colour[start:start + 2], 16)) for start in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    """The WCAG contrast of two #rrggbb colours."""
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _colours(record: Mapping) -> dict[str, dict[str, str | None]]:
    themes = _mapping(record, "colours")
    if set(themes) != {"light", "dark"}:
        raise ValueError("colours must hold light and dark")
    for theme, raw in themes.items():
        if not isinstance(raw, dict) or set(raw) != COLOURS:
            raise ValueError(f"the {theme} colours must hold exactly the expected names")
        for name, value in raw.items():
            if not (name == "word" and value is None) and not (isinstance(value, str) and _HEX.fullmatch(value)):
                raise ValueError(f"the {theme} {name} is not a colour")
        for name in ("ink", "quiet", "accent", "word"):
            if raw[name] and min(contrast(raw[name], raw[ground]) for ground in ("bg", "bg_play")) < TEXT_CONTRAST:
                raise ValueError(f"the {theme} {name} is too weak on its ground")
    return {theme: dict(raw) for theme, raw in themes.items()}


class NotPlayable(ValueError):
    """The recording is on a host that is not the piece's named source."""


def _holds_client_id(address: str) -> bool:
    """Whether the account's client id, when this process knows it, is in the address, as written or in any percent-coding."""
    client_id = os.environ.get(CLIENT_ID_VARIABLE, "").strip().lower()
    if not client_id:
        return False
    text = address
    for _ in range(8):
        if client_id in text.lower():
            return True
        decoded = unquote(text)
        if decoded == text:
            return False
        text = decoded
    return True  # coded so deeply that nobody can say


def _is_account_mark(address: str) -> bool:
    """Whether the address says "from" an app of the form app-NAME, in any percent-coding. Such a name is an account's."""
    for mark in re.findall(r"[?&]from=([^&#]*)", address):
        for _ in range(8):
            if re.fullmatch(r"app-[A-Za-z0-9]+", mark, re.I):
                return True
            decoded = unquote(mark)
            if decoded == mark:
                break
            mark = decoded
    return False


def audio(recording: Mapping, piece: Mapping) -> str:
    """The address the page plays: the recording's "address", which must be the very recording that the credit links to."""
    address = _text(recording, "address", 600)
    host = urlsplit(address).netloc
    if RECORDING_HOSTS.get(host) != piece["source"]:
        raise NotPlayable("the recording is not on the named source")
    if host == JAMENDO_HOST:
        if _holds_client_id(address) or _is_account_mark(address):
            raise ValueError("the recording address holds the client id or the form of one")
        track = str(piece["url"]).rpartition("/")[2]
        # Jamendo adds a mark of its own to the address it gives out.
        if not re.fullmatch(rf"https://{re.escape(JAMENDO_HOST)}/\?trackid={re.escape(track)}&format=mp32(?:&from=[A-Za-z0-9%._~-]{{1,200}})?", address):
            raise ValueError("the recording is not the credited track")
    else:
        # .../commons/a/ab/NAME, or .../commons/transcoded/a/ab/NAME/NAME.mp3; a query or a fragment has no place in it.
        plain = re.fullmatch(r"https://[A-Za-z0-9:/%._~+,!-]+\.(?:mp3|ogg)", address)
        credited = unquote(urlsplit(str(piece["url"])).path).removeprefix("/wiki/File:").replace(" ", "_")
        credited = credited[:1].upper() + credited[1:]
        name = re.fullmatch(r"/wikipedia/commons/(?:[0-9a-f]/[0-9a-f]{2}/([^/]+)|transcoded/[0-9a-f]/[0-9a-f]{2}/([^/]+)/\2\.[a-z0-9]+)",
                            unquote(urlsplit(address).path))
        if not plain or not name or credited in {".", ".."} or (name[1] or name[2]) != credited:
            raise ValueError("the recording is not the credited file")
    return address


def _shape(recording: Mapping) -> tuple[float, ...] | None:
    raw = recording.get("shape")
    if raw is None:
        return None
    shape = tuple(_number({"shape": value}, "shape", 0, 1) for value in raw) if isinstance(raw, list) else ()
    if len(shape) != LOUDNESS_VALUES or any(round(value, 2) != value for value in shape):
        raise ValueError(f"shape must be {LOUDNESS_VALUES} whole hundredths")
    return shape


def _music(record: Mapping, date: str, word: str) -> tuple:
    """The piece, its address, its length and its loudness. All are empty when the record says that there is no music."""
    if {"piece", "recording"} <= record.keys() and record["piece"] is None and record["recording"] is None:
        return None, None, 0, None
    piece = validate_piece(record.get("piece"))
    if piece != record["piece"]:
        raise ValueError("the piece holds another space than a single plain one")
    if piece["date"] != date or piece["word"] != word:
        raise ValueError("the piece belongs to another edition")
    recording = _mapping(record, "recording")
    if type(recording.get("seconds")) is not int or not 10 <= recording["seconds"] <= 3600:
        raise ValueError("seconds must be a whole number from 10 to 3600")
    return piece, audio(recording, piece), recording["seconds"], _shape(recording)


BAR_STYLES = ("frame", "track")


def _bar_style(record: Mapping) -> str | None:
    value = record.get("bar_style")
    if value is not None and not (isinstance(value, str) and value in BAR_STYLES):
        raise ValueError("bar_style must be frame or track")
    return value


def read_night(record: object) -> Night:
    """The checked edition behind one page. Raises ValueError with the reason."""
    if not isinstance(record, dict) or type(record.get("schema_version")) is not int or record["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported record")
    date = _text(record, "date", 10)
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        raise ValueError("date must be YYYY-MM-DD")
    template = record.get("template")
    if not isinstance(template, str) or template not in LAYOUTS:
        raise ValueError("unknown template")
    word, phrase = _text(record, "word", 60), _text(record, "phrase", 200)
    word_line, phrase_lines = _lettering(record, word, phrase)
    photo = _mapping(record, "photo")
    piece, audio, seconds, shape = _music(record, date, word)
    photographer = _text(photo, "name", 120)
    return Night(
        date=datetime.date.fromisoformat(date), word=word, phrase=phrase, template=template,
        # What the picture shows is not published with the edition, so the page can say only this.
        alt=f"The photograph for {word}, by {photographer}.",
        centred=_flag(record, "centred"), height=_number(record, "height", 200, 4000),
        photo_width=_number(record, "photo_width", 200, GRID), photo_height=_number(record, "photo_height", 100, 2400),
        word_line=word_line, phrase_lines=phrase_lines, ink=_ink(record) if LAYOUTS[template] == "photo" else None,
        colours=_colours(record), photo_src=_form(photo, "src", photo_address), photographer=photographer,
        profile=_form(photo, "profile", PHOTO_PROFILE.fullmatch), photo_page=_form(photo, "page", PHOTO_PAGE.fullmatch),
        piece=piece, audio=audio, seconds=seconds, shape=shape, bar_style=_bar_style(record),
    )
