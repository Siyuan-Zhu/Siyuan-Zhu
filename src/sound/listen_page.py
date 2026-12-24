"""Build the listening pages: one static page for each edition, with or without music.

A page shows its edition again in live type, with the faces, the colours and the sides of its plate, in one of three layouts (space.py). When the edition has
a piece of music, the page adds one bar that plays the piece when the reader presses it. An edition
without music gets the same page with no bar, no music credit and no sound host. A record that
fails a check is left out and named in the report, never half built.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field, replace
import datetime
import gzip
import hashlib
from html import escape, unescape
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import time
import zlib
from html.parser import HTMLParser
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Collection, Iterable, Mapping, Sequence
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from src.sound.edition import FONTS, GRID, JAMENDO_HOST, PHOTO_HOST, Line, Night, contrast
from src.sound.handover import check_record
from src.sound.scene import AIR_BESIDE, SCENES, Dress, warmed, worn
from src.sound.space import (
    APART, BRIGHT, DEFAULT_SPACE, LIGHT, OFF_MIDDLE, SHEET_W, UNSEEN, PhotoFacts, dress, is_dark, longest_part, place_and_side, photo_hold, pick_space, to_sheet, veils,
)

if TYPE_CHECKING:   # composed.py builds on this module
    from src.sound.composed import ComposedPage

SITE = "https://readmeproject.app"
EDITION = "https://github.com/Siyuan-Zhu"
PRIVACY_PATH = "/privacy/"
# The statement that the terms of the music source ask for, one line each, with music while any page of the site has music.
PRIVACY_LINES = {
    True: ("Page · Hostinger", "Photograph · Unsplash", "Music · Jamendo", "Each sees your IP address. The site counts nothing."),
    False: ("Page · Hostinger", "Photograph · Unsplash", "Each sees your IP address. The site counts nothing."),
}
ASSETS = Path(__file__).parent / "assets"
# The style of a composed page, in the order in which its files stand in the one that a visitor loads (composed.css says what each holds).
COMPOSED = ("composed.css", "composed-look.css", "composed-where.css", "composed-picture.css", "composed-when.css", "composed-print.css")
# Candidates for the photograph: a phone at density 2 (390 wide), the plate at density 1, a phone at density 3 (1170), the widest layout at density 1, density 2.
PHOTO_WIDTHS = (780, 1040, 1170, 1296, 2080)
FALLBACK_WIDTH = 1296
# The width of the sheet that a drawing is made on.
SHEET = SHEET_W
SMALL_FONT = "darker.woff2"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
# Bar 3 draws the recording's loudness, 2 is a plain line, 1 sets everything on one line.
BARS = {"S1_PLATE": 3, "S1_WALL": 3, "S1_BLEED": 3, "S1_SLEEVE": 2, "S1_ENTRY": 1, "S1_FRAME": 1, "S1_SUBTITLE": 1, "S1_CAESURA": 1}
# On a phone the credits are set as a label or as a contents entry (page.css, data-phone), and bar 1 is drawn as a frame or as a track (data-line).
# Both of each are in use, in turn. The night's date picks, so a page built twice is the same. The pick is a coin of the date's own (its SHA-256), not its
# ordinal: the edition turns colour, device and voice on cycles of 2 and 4 nights, and a way that followed one of them would always come with the same look.
CREDIT_WAYS = ("label", "entry")
LINE_WAYS = ("frame", "track")
# Line heights of the word and the phrase in page.css.
WORD_RATIO, PHRASE_RATIO = 1.04, 1.28
WAITING_GROUNDS = ("#1c1c1c", "#f2f2f2")


@dataclass
class SiteReport:
    nights: list[str] = field(default_factory=list)
    left_out: list[tuple[str, str]] = field(default_factory=list)
    # For each night: which picture the page uses, why the photograph if not the template's file, when, how fast, how heavy. No text from a source.
    pictures: dict[str, dict[str, object]] = field(default_factory=dict)


# The template's own file


@dataclass(frozen=True)
class TemplateKind:
    """What the page can read of one template's own file: its name in the night's folder, its version and its greatest length."""

    name: str
    version: int
    longest: int
    # A kind that is sealed the way engrave.py seals its drawing: the file starts with the seal (its prefix and the version), the lengths and
    # checksums of both files and the night. Its companion is the second file, the ink picture. The names are those in the night's folder.
    seal: str | None = None
    companion: str | None = None
    # A kind whose page is laid out for the words of its night: without a layout that fits, the page is the photograph page.
    laid_out: bool = False


@dataclass(frozen=True)
class TemplateFile:
    """The file as its maker wrote it: the version of the template, the night, and the length and hash that the maker saw."""

    version: int
    night: str
    length: int
    sha256: str
    data: bytes


@dataclass(frozen=True)
class SealedFiles:
    """The two files of a sealed kind as engrave_night() writes them: NIGHT.bin (data) and NIGHT-ink.webp (ink). The page reads the seal itself."""

    data: bytes
    ink: bytes
    # The layout in numbers, as draw_night() writes it, for a kind that is laid out for the words of its night.
    layout: Mapping[str, object] | None = None


def lettering_of(night: Night) -> list[object]:
    """What a layout was made for. A night whose word or type was changed after that needs a new drawing."""
    line = night.word_line
    return [night.word, line.font, line.weight, line.tracking, line.upper]


def is_centred(night: Night) -> bool:
    """Whether the edition's template sets the lettering on the middle line."""
    return night.template in {"S1_PLATE", "S1_FRAME", "S1_SUBTITLE", "S1_WALL"} or (night.template == "S1_BLEED" and night.centred)


def drawn_files(night: str, folder: Path) -> tuple[Path, Path, Path]:
    """Where a night's drawing, its colours and its layout are."""
    return folder / f"{night}.bin", folder / f"{night}-ink.webp", folder / f"{night}.json"


def read_drawn(night: str, folder: Path) -> SealedFiles | None:
    """The files of a night, or None when one is missing or cannot be read. plan_picture() checks what is in them."""
    drawing, ink, layout = drawn_files(night, folder)
    try:
        return SealedFiles(drawing.read_bytes(), ink.read_bytes(), json.loads(layout.read_text("utf-8")))
    except (OSError, ValueError, RecursionError):
        return None


@dataclass(frozen=True)
class Picture:
    """What the page shows in the photograph's place: the template's file (name, and its companion), or the photograph, and why."""

    name: str | None = None
    reason: str | None = None
    companion: str | None = None
    layout: Mapping[str, object] | None = None


# The drawing that stands in for the photograph on every template: template id -> kind. 400 KB is the limit that engrave.py keeps.
DRAWN = TemplateKind(name="drawing.bin", version=1, longest=400 * 1024, seal="DRAWN", companion="drawing-ink.webp", laid_out=True)
TEMPLATE_KINDS: Mapping[str, TemplateKind] = {template: DRAWN for template in BARS}
# The layouts of the drawn page, as drawn.py names them, and their names in the page. The numbers are in units of the sheet, with their greatest value.
DRAWN_LAYOUTS = {"under": "under", "inside": "inside", "left free": "free", "in the sky": "sky"}
# The largest word under a drawing on a narrow screen, as the owner chose it: on paper a share of the width of the window, on the dark ground a size.
WORD_UNDER = {"paper": "17vw", "night": "84px"}
# A phone of the usual width, the part of the sheet that stands in it between the margins when all of the sheet is as wide as the screen, and the
# lowest capital in which a word in a picture is still read before its sentence.
PHONE, PHONE_REACH, PHONE_CAPITAL = 390, 1210, 18
LAYOUT_NUMBERS = {"x": 1350, "base": 900, "size": 400, "width": 1350, "cap": 400, "left": 1350, "block": 1350, "bearing": 1, "middle": 1}
THEMES = {"paper": "light", "night": "dark"}
# The squares of a drawn night for the browser's media controls, by size in px, as named in the night's folder.
ART = {size: f"art-{size}.webp" for size in (64, 128, 256, 512)}
# The icon of a night, by size in px. A dense screen loads the one of TAB_LOADS; a home screen or the favourites take the largest.
TAB_ICON, TAB_LOADS = "tab-{}.png", 64
PLAYER = 512   # the size that goes to the media controls


SEAL_HEAD = 40


def _seal_reason(given: SealedFiles, night: Night, kind: TemplateKind) -> str | None:
    """Why a sealed pair is not whole, in the order that engraving.js checks: seal, version, night, length, checksums, size. None when it is."""
    data, ink = given.data, given.ink
    magic = re.fullmatch(rf"{re.escape(kind.seal or '')}(\d+)", data[:8].rstrip(b"\0").decode("ascii", "replace")) if len(data) >= SEAL_HEAD + 8 else None
    if not magic:
        return "damaged"
    if int(magic.group(1)) != kind.version:
        return "other version"
    length, checksum, ink_length, ink_checksum = struct.unpack("<4I", data[8:24])
    if data[24:40].rstrip(b"\0").decode("ascii", "replace") != str(night.date):
        return "other night"
    if length != len(data) or ink_length != len(ink):
        return "cut"
    if zlib.crc32(data[SEAL_HEAD:]) != checksum or zlib.crc32(ink) != ink_checksum:
        return "damaged"
    return "too long" if len(data) + len(ink) > kind.longest else None


def _layout_reason(given: SealedFiles, night: Night) -> str | None:
    """Why a layout cannot be used for this drawing and these words. None when it can."""
    layout = given.layout if isinstance(given.layout, dict) else {}
    if layout.get("kind") not in [*DRAWN_LAYOUTS] or layout.get("ground") not in [*THEMES]:
        return "damaged"
    for name, most in LAYOUT_NUMBERS.items():
        value = layout.get(name)
        # Infinity and not-a-number fail this too. A letter may begin a little before its pen.
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not -1 <= value <= most:
            return "damaged"
    if layout["size"] < 8 or layout["width"] < 8:
        return "damaged"
    if layout.get("sha256") != hashlib.sha256(given.data).hexdigest():
        return "other drawing"
    return None if layout.get("lettering") == lettering_of(night) else "other lettering"


def plan_picture(night: Night, kinds: Mapping[str, TemplateKind], files: Mapping[str, TemplateFile | SealedFiles]) -> Picture:
    """The template's file when it is whole, of this night and of the version that the page reads. Else the photograph, and the reason."""
    kind = kinds.get(night.template)
    if kind is None:
        return Picture()
    given = files.get(str(night.date))
    if given is None:
        return Picture(reason="missing")
    if kind.seal is not None or isinstance(given, SealedFiles):
        if kind.seal is None or kind.companion is None or not isinstance(given, SealedFiles):
            return Picture(reason="damaged")
        reason = _seal_reason(given, night, kind) or (_layout_reason(given, night) if kind.laid_out else None)
        return Picture(reason=reason) if reason else Picture(name=kind.name, companion=kind.companion, layout=given.layout if kind.laid_out else None)
    if len(given.data) != given.length:
        return Picture(reason="cut")
    if hashlib.sha256(given.data).hexdigest() != given.sha256:
        return Picture(reason="damaged")
    if given.night != str(night.date):
        return Picture(reason="other night")
    if given.version != kind.version:
        return Picture(reason="other version")
    if not 0 < given.length <= kind.longest:
        return Picture(reason="too long" if given.length else "empty")
    return Picture(name=kind.name)


# The night's stylesheet


def _short(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _theme(colours: Mapping[str, str | None]) -> str:
    values = {"bg": colours["bg"], "bg2": colours["bg_play"], "ink": colours["ink"], "quiet": colours["quiet"],
              "accent": colours["accent"], "word": colours["word"] or colours["ink"]}
    return ";".join(f"--{name}:{value}" for name, value in values.items())


def _on_photograph(name: str, line: Line, height: float, line_height: float, smallest: int | None, colour: str) -> str:
    """A line where the edition measured it, as a share of the photograph, so that it scales with it."""
    # The phrase is never larger than elsewhere on these pages. Smaller, it stays inside the place that was measured.
    size = f"calc(var(--u)*{_short(line.size)})" if name == "word" else f"min(var(--phrase),calc(var(--u)*{_short(line.size)}))"
    side, distance = ("right", GRID - line.x) if line.align == "right" else ("left", line.x)
    rules = [f"top:{_short((line.base - line.cap) / height * 100)}%", f"{side}:{_short(distance / GRID * 100)}%", f"color:{colour}", f"text-align:{line.align}",
             f"font-size:max({smallest}px,{size})" if smallest else f"font-size:{size}", f"line-height:{_short(line_height / line.size)}"]
    if line.align == "center":
        rules.append("transform:translateX(-50%)")
    selector = f'html[data-space="whole"][data-place="on"] .{name}'
    return f"{selector}{{{';'.join(rules)}}}\n"


def _trim(name: str, line: Line, ratio: float) -> str:
    """What text-box:trim-both cuts, as negative margins, for browsers that do not know it."""
    half, shift = ratio / 2, (line.ascent - line.descent) / 2 / line.size
    over, under = half + shift - line.cap / line.size, half - shift
    return f".{name}::before{{margin-bottom:-{_short(over)}em}}.{name}::after{{margin-top:-{_short(under)}em}}"


def night_css(night: Night, space: object = DEFAULT_SPACE, facts: PhotoFacts | None = None, cast: str = "") -> str:
    """The numbers and colours of one night in one layout, and the address of its picture of the light. Everything else is in page.css and space.css."""
    space = pick_space(night, space, facts)
    night = dress(night, space, facts)
    word, phrase = night.word_line, night.phrase_lines[0]
    family, italic, _ = FONTS[word.font]
    values = {
        "ar": _short(night.photo_width / night.photo_height), "pr": _short(GRID / night.height), "pf": _short(phrase.size),
        "wf": family, "ww": word.weight, "ws": "italic" if italic else "normal",
        "wt": _short(word.tracking) + "em", "wr": _short(word.size / phrase.size), "wl": _short(longest_part(night, space)),
        "pl": len(night.phrase_lines),
    }
    if place := photo_hold(night, space, facts) if space not in (DEFAULT_SPACE, LIGHT, *OFF_MIDDLE) else None:
        values |= {"fx": _short(place[0] * 100) + "%", "fy": _short(place[1] * 100) + "%", **({"px": _short(place[0]), "py": _short(place[1])} if facts and facts.moves else {})}
    if space in SCENES:
        values |= {"lx": _short(facts.focus[0] * 100) + "%", "ly": _short(facts.focus[1] * 100) + "%"}
        if space in ("room", "spine") and facts.keep:   # a phone shows the middle of what must be seen, and the word stands under it or beside it
            values |= {"kx": _short((min(box[0] for box in facts.keep) + max(box[2] for box in facts.keep)) / 2), "ky": _short(max(box[3] for box in facts.keep))}
        if space == "spine" and facts.keep:   # only at the right of it the photograph runs out
            values["stay-right"] = _short(min(1.0, max(box[2] for box in facts.keep) + AIR_BESIDE))
        if space == "room":
            colours = night.colours["dark"]   # a scene has one ground for every reader
            values["warm"] = warmed(colours["word"] or colours["ink"], colours["accent"])
        if facts.home:
            values |= {"hx": _short(facts.home[0] * 100) + "%", "hy": _short(facts.home[1] * 100) + "%", "far": 1}
    if facts and facts.moves:
        values["lift"] = _short(facts.lift)
    if box := getattr(facts.moves, "box", None) if facts else None:
        # The glow fades out over half the box's own size, at least a sixteenth of the photograph, round it.
        (left, top, right, bottom), soft = box, 1 / 16
        wide, high = max((right - left) / 2, soft), max((bottom - top) / 2, soft)
        values |= {name: _short(value * 100) + "%" for name, value in (("gx", left - wide), ("gy", top - high), ("gw", right - left + 2 * wide), ("gh", bottom - top + 2 * high))}
    if space == LIGHT and cast:
        values["cast"] = f"url({cast})"

    def theme(name: str) -> str:
        grounds = dict(zip(("veil", "foot"), veils(night.colours[name], space, facts))) if place else {}
        return ";".join([_theme(night.colours[name]), *(f"--{key}:{_short(value)}" for key, value in grounds.items())])

    css = [":root{" + "".join(f"--{name}:{value};" for name, value in values.items()) + theme("light") + "}\n",
           "@media (prefers-color-scheme:dark){:root{" + theme("dark") + "}}\n"]
    if night.ink:
        word_ink, phrase_ink, stop_ink = night.ink
        ground = max(WAITING_GROUNDS, key=lambda each: contrast(each, phrase_ink))
        # On a phone and on paper the letters stand under the photograph, in the page's own ink.
        css += ["@media screen and (min-width:701px){\n",
                # A centred phrase may stop shrinking at 15 px, because it grows evenly from its own middle.
                _on_photograph("word", word, night.height, word.size * WORD_RATIO, None, word_ink),
                _on_photograph("phrase", phrase, night.height, phrase.line_height, 15 if phrase.align == "center" else None, phrase_ink),
                f'html[data-space="whole"][data-place="on"] .stop{{color:{stop_ink}}}\n',
                # Until the photograph arrives the lettering stands on the ground that shows it best.
                f'html[data-space="whole"][data-place="on"] figure img{{background:{ground}}}\n',
                f'html[data-space="whole"][data-place="on"] figure .blank{{background:{ground}}}\n}}\n']
    css.append("@supports not (text-box:trim-both cap alphabetic){" + _trim("word", word, WORD_RATIO) + _trim("phrase", phrase, PHRASE_RATIO) + "}\n")
    return "".join(css)


def _axis(night: Night, layout: Mapping[str, object]) -> str:
    """The line on which the lettering of a drawn page stands: the middle, or the side of the picture that holds the word."""
    if layout["kind"] in {"under", "in the sky"} or is_centred(night):
        return "mid"
    return "right" if layout["x"] + layout["width"] / 2 > SHEET / 2 else "left"


def _reach(night: Night, layout: Mapping[str, object], facts: PhotoFacts | None) -> tuple[float, float]:
    """The part of the sheet, from left to right, that holds the word and everything that must be seen of the photograph."""
    start, end = float(layout["x"]), float(layout["x"]) + float(layout["width"])
    boxes = to_sheet(facts, (night.photo_width, night.photo_height))[1] if facts and layout["kind"] != "under" else []
    return min([start, *(box[0] for box in boxes)]), max([end, *(box[2] for box in boxes)])


def _large(layout: Mapping[str, object], reach: tuple[float, float]) -> float:
    """How many times larger than its window a drawing stands on a narrow screen, so that the word can be read: never so large that a part of its reach is cut."""
    width, span = float(layout["width"]), reach[1] - reach[0]
    large = {"inside": min(1.6, PHONE_REACH / width), "in the sky": min(1.75, PHONE_REACH / width), "left free": SHEET / max(860, width + 90)}.get(layout["kind"], 1)
    return large if span <= width else max(1, min(large, PHONE_REACH / span))


def fits_a_phone(night: Night, layout: Mapping[str, object], facts: PhotoFacts | None) -> bool:
    """Whether a phone can show the word, large enough, together with what must be seen. Where that is too wide to stand between the margins, the
    drawing is as wide as the screen and nothing of it is cut. Under the picture the whole drawing is shown."""
    reach = _reach(night, layout, facts)
    if layout["kind"] == "under" or reach == _reach(night, layout, None):
        return True
    return float(layout["cap"]) * _large(layout, reach) * PHONE / SHEET >= PHONE_CAPITAL


def drawn_css(night: Night, layout: Mapping[str, object], facts: PhotoFacts | None = None) -> str:
    """The numbers of one drawn page and its one ground, which the drawing decides and not the reader's theme. The rest is in drawn.css."""
    number, kind = {name: float(layout[name]) for name in LAYOUT_NUMBERS}, layout["kind"]
    theme, middle, width = THEMES[layout["ground"]], number["x"] + number["width"] / 2, number["width"]
    reach = _reach(night, layout, facts)
    large = _large(layout, reach)
    half = SHEET / 2 / large
    shown = night.word.upper() if night.word_line.upper else night.word
    values = {name: number[name] for name in ("x", "base", "size", "bearing", "middle", "left", "block")} | {
        "em": width / number["size"], "large": large, "centre": middle, "end": number["x"] + width, "from": reach[0], "to": reach[1],
        "look": min(max(middle, half), SHEET - half), "drop": int(bool(set(shown) & set("gjpqy")))}
    rules = [f"--{name}:{_short(value)}" for name, value in values.items()] + [f"--loose:{'100vw' if kind == 'inside' and reach == _reach(night, layout, None) else '0px'}", f"--most:{WORD_UNDER[layout['ground']]}", f"color-scheme:{theme}", _theme(night.colours[theme] | {"bg_play": night.colours[theme]["bg"]})]
    return f'[data-layout="drawn"]{{{";".join(rules)}}}\n'


# One night to HTML


def _clock(seconds: int) -> str:
    return f"{seconds // 60}′{seconds % 60:02d}″"


def _spoken(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    parts = [f"{minutes} minute{'' if minutes == 1 else 's'}"] if minutes else []
    return " ".join([*parts, f"{rest} second{'' if rest == 1 else 's'}"])


def _date_text(date: datetime.date) -> str:
    return f"{date.day} {MONTHS[date.month - 1]} {date.year}"


def _with_query(address: str, **values: object) -> str:
    parts = urlsplit(address)
    query = dict(parse_qsl(parts.query, keep_blank_values=True)) | {name: str(value) for name, value in values.items()}
    return urlunsplit(parts._replace(query=urlencode(query)))


def _credit_link(address: str) -> str:
    """Unsplash asks for these two values on every link that credits a photograph."""
    return escape(_with_query(address, utm_source="siyuan_zhu_profile", utm_medium="referral"))


def _photo_height(night: Night, width: int) -> int:
    return round(width * night.photo_height / night.photo_width)


def _figure(night: Night, dark_plate: bool, picture: Picture, space: str, dark: bool, marks: Mapping[str, str], glows: bool = False) -> str:
    candidates = [(width, escape(_with_query(night.photo_src, w=width, h=_photo_height(night, width), fit="crop", auto="format", q=80)))
                  for width in PHOTO_WIDTHS]
    fallback = dict(candidates)[FALLBACK_WIDTH]
    srcset = ", ".join(f"{address} {width}w" for width, address in candidates)
    folder, height, tall = f"/{night.date}/", _photo_height(night, PHOTO_WIDTHS[-1]), f"{round(night.photo_width / night.photo_height * 100)}vh"

    glow = '<i class="glow" aria-hidden="true"></i>' if glows else ""

    def named(name: str) -> str:
        return escape(marks.get(name, name))

    # A phone that shows a part of the photograph gets 1296 and not 2080 pixels of it at density 3, to stay inside the weight of a picture.
    sizes = f"(max-width:760px) 100vw, min(100vw,{tall})" if space in (DEFAULT_SPACE, LIGHT, *OFF_MIDDLE) else f"(max-width:760px) 110vw, max(100vw,{tall})"
    if space == "spine":   # it is as high as the window, and no wider than this
        sizes = f"(max-width:760px) 110vw, min(122vw,{tall})"
    if high := {"room": 72, "spine": 62}.get(space):   # on an upright window it is so many of 100 parts of the window high, so far wider than the window: at 100vw a phone would load a blurred one
        sizes = f"(orientation:portrait) {round(high * night.photo_width / night.photo_height)}vh, " + sizes
    if picture.name and picture.companion:
        # Under a drawing the photograph waits: a browser loads it only when the page shows it, or has no script.
        asked = 'loading="lazy"' if picture.layout else 'fetchpriority="high"'
        # A sealed kind: the figure keeps the photograph, which stays when the template's script refuses a file, and names the two files and the night.
        shown = (f'<figure data-file="{folder}{named(picture.name)}" data-ink="{folder}{named(picture.companion)}" data-night="{night.date}">'
                 f'<img src="{fallback}" srcset="{srcset}" sizes="{sizes}" width="{PHOTO_WIDTHS[-1]}" '
                 f'height="{height}" alt="{escape(night.alt)}" {asked}></figure>')
    elif picture.name:
        # The template's own file stands in the photograph's place. If it does not come, the plate takes over as for a photograph.
        shown = (f'<figure><img src="{folder}{named(picture.name)}" width="{PHOTO_WIDTHS[-1]}" height="{height}" '
                 f'alt="{escape(night.alt)}" fetchpriority="high"></figure>')
    else:
        shown = (f'<figure><img src="{fallback}" srcset="{srcset}" '
                 f'sizes="{sizes}" width="{PHOTO_WIDTHS[-1]}" '
                 f'height="{height}" alt="{escape(night.alt)}" fetchpriority="high">{glow}</figure>')
    plate = named("plate-dark.webp" if dark and dark_plate else "plate.webp")
    other = f'<source media="(prefers-color-scheme:dark)" srcset="{folder}{named("plate-dark.webp")}">' if dark_plate and not dark else ""
    # Shown only when the picture does not come: the finished plate from our own files. The heading and the
    # phrase stay in the page for a listener, so the plate takes the night's alt text.
    return shown + f'<template class="still"><picture>{other}<img src="{folder}{plate}" alt="{escape(night.alt)}" width="{GRID}" height="{round(night.height)}"></picture></template>'


# In a narrow column a line does not end on one of these: the word goes with the one after it.
_BOUND = re.compile(r"\b(a|an|and|as|at|but|by|for|from|in|into|of|on|or|the|to|with) (?=\S)", re.IGNORECASE)


def _phrase_html(night: Night, narrow: bool = False) -> str:
    lines = [escape(_BOUND.sub("\\1\u00a0", line.text) if narrow else line.text) for line in night.phrase_lines]
    if lines[-1].endswith("."):
        lines[-1] = lines[-1][:-1] + '<span class="stop">.</span>'
    return " ".join(f'<span class="part">{line}</span>' for line in lines) if narrow else " <br>".join(lines)


def _mark_svg(bar: int) -> str:
    play = '<path class="play" d="M1.6 1.1 10.4 6 1.6 10.9Z" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linejoin="round"/>'
    pause = ('<g class="pause" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"><path d="M2.6 1.2v9.6M8.4 1.2v9.6"/></g>')
    if bar == 2:
        levels = ((".4", "6", "6"), ("4.55", "0", "12"), ("8.7", "3.7", "8.3"))
        pause = '<g class="pause" fill="currentColor">' + "".join(
            f'<rect class="lv" x="{x}" y="{y}" width="1.9" height="{height}" rx=".95"/>' for x, y, height in levels) + "</g>"
    return f'<svg viewBox="0 0 11 12" aria-hidden="true">{play}{pause}</svg>'


def _sound_html(night: Night, bar: int, art: Sequence[str] = (), photograph: bool = False) -> str:
    title, maker = escape(str(night.piece["title"])), escape(str(night.piece["maker"]))
    italic = " data-italic" if night.phrase_lines[0].italic else ""
    shape = f' data-shape="{" ".join(str(round(value * 100)) for value in night.shape)}"' if night.shape else ""
    name, length = f"“{title}” {night.piece['credit']} {maker}", _clock(night.seconds)
    # What the browser's media controls show after the first play (bar.js): the piece, its maker, and the word with the date as in the tab.
    media = f' data-title="{title}" data-artist="{maker}" data-album="{escape(night.word)} · {_date_text(night.date)}"'
    return (
        '<section class="sound" aria-label="Music for this edition">'
        f'<div class="bar" data-state="ready" data-seconds="{night.seconds}"{shape}{media}>'
        f'<button class="mark" type="button" aria-label="Play {name}" data-name="{name}">{_mark_svg(bar)}</button>'
        f'<p class="title"{italic}>{title}</p>'
        '<div class="track" role="slider" tabindex="0" aria-label="Position in the piece" aria-valuemin="0" '
        f'aria-valuemax="{night.seconds}" aria-valuenow="0" aria-valuetext="0 seconds of {_spoken(night.seconds)}">'
        '<i class="line"></i><i class="dot"></i></div>'
        f'<span class="time" aria-hidden="true" data-full="{length}">{length}</span></div>'
        # The page's own player, without controls and never seen: the bar drives it. It asks for the beginning of the recording only,
        # and the bar comes in when the browser has it.
        f'<audio class="plain" preload="metadata" src="{escape(night.audio)}"></audio>'
        # The picture for the media controls (artwork.py), set by bar.js on the first play. Inside a template no browser loads it before then.
        + (f'<template id="art"{" data-photograph" if photograph else ""}><img alt="" srcset="{", ".join(art)}"></template>' if art else "")
        + '</section>'
    )


DOT = "·\u00a0"   # goes to the next line with what follows it: at the end of a line it would stand alone


def _music_credit(raw: Mapping[str, object]) -> str:
    """The name, then the source and its licence in one piece, which goes to the next line with its dot where the line is too short."""
    piece = {name: escape(str(value)) for name, value in raw.items()}
    maker = piece["maker"] if piece["credit"] == "by" else f'{piece["credit"]} {piece["maker"]}'
    links = f'<a class="nb" href="{piece["url"]}">{piece["source"]}</a> {DOT}<a class="nb" href="{piece["licence_url"]}">{piece["licence"]}</a>'
    return f'<span class="nb">{maker}</span> <span class="end"><span class="dot">{DOT}</span>{links}</span>'


NEAR = 24   # letters: so long a name stands on one line with "Unsplash", under the longer words of a drawing


def _credits_html(night: Night, privacy_link: bool | None = None, narrow: bool = False, icon: str | None = None, shown: str = "Photograph:") -> str:
    music = f'<div class="music-credit"><dt class="caps">Music:</dt><dd>{_music_credit(night.piece)}</dd></div>' if night.piece else ""
    # On a night with music, by the owner's word (19 Dec 2026, 18:12), for Jamendo's API terms 3.1; the privacy page is always on the site.
    # The link carries the night and the mark of its icon, so that the privacy page can lead back to it and show the same icon (privacy.js).
    mark = f"&amp;icon={icon.split('.')[-2]}" if icon else ""
    privacy = f'<a id="privacy" href="{PRIVACY_PATH}?from={night.date}{mark}">Privacy</a>' if (bool(night.piece) if privacy_link is None else privacy_link) else ""
    unsplash = f'<a href="{_credit_link(night.photo_page)}" aria-label="This photograph on Unsplash">Unsplash</a>'
    photograph = f'<a href="{_credit_link(night.profile)}">{escape(night.photographer)}</a>' + (
        f' <span class="end">{DOT}{unsplash}</span>' if narrow else f" {DOT}{unsplash}")
    near = ' class="nb"' if shown != "Photograph:" and len(night.photographer) <= NEAR else ""
    # One wording on every template. The music comes last, so that the place kept for it falls at the foot of the credits.
    return (f'<footer><div class="cred"><time class="fdate caps" datetime="{night.date}">{_date_text(night.date)}</time><dl id="credits">'
            f'<div><dt class="caps">{shown}</dt><dd{near}>{photograph}</dd></div>{music}</dl></div>'
            f'<div class="way"><a id="back" href="{EDITION}">Back to the edition</a>{privacy}</div></footer>')


def _privacy_body(lines: Sequence[str]) -> str:
    """Set as a night page without its picture: the companies as the credits, one item each, then what they see as the phrase, one piece a sentence."""
    companies = "".join(f"<li>{escape(line)}</li>" for line in lines[:-1])
    said = " ".join(f"<span>{escape(sentence)}</span>" for sentence in re.split(r"(?<=\.)\s+", lines[-1]))
    return f'<ul class="src" role="list">{companies}</ul><p class="say">{said}</p>'


def privacy_html(files: Mapping[str, str], music: bool, icon: str) -> str:
    """The privacy page: plain, with no photograph and no bar, and the way back: to the front page, or with privacy.js to the night it was opened from.
    icon is the front page's, and privacy.js shows the one of that night."""
    preload = f'<link rel="preload" href="{files[SMALL_FONT]}" as="font" type="font/woff2" crossorigin>\n'
    return f"""<!doctype html>
<html lang="en" data-layout="note">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer">
<meta name="color-scheme" content="light dark">
<title>Privacy</title>
<link rel="canonical" href="{SITE}{PRIVACY_PATH}">
{icon}
{preload}<link rel="stylesheet" href="{files['page.css']}">
<main><h1>Privacy</h1>{_privacy_body(PRIVACY_LINES[music])}</main>
<footer><div class="way"><a id="back" href="/">Back to the edition</a></div></footer>
<i id="end" hidden></i>
<script src="{files['privacy.js']}" defer></script>
</html>
"""


def turns(date: datetime.date) -> tuple[str, str]:
    """The way of the credits on a phone and the way of bar 1 for the night of this date."""
    coin = hashlib.sha256(date.isoformat().encode("ascii")).digest()
    return CREDIT_WAYS[coin[0] % 2], LINE_WAYS[coin[1] % 2]


def _icon_links(folder: str, marks: Mapping[str, str], files: Mapping[str, str]) -> str:
    """The night's own icon when it has one, else the site's sign. Never both: a browser would take the sign, because it fits every size."""
    if TAB_ICON.format(TAB_LOADS) not in marks:
        return f'<link rel="icon" type="image/svg+xml" href="{files["icon.svg"]}">'
    tab = [f'<link rel="icon" type="image/png" sizes="{size}x{size}" href="{folder}{marks[TAB_ICON.format(size)]}">' for size in (32, 64)]
    return "\n".join([*tab, f'<link rel="apple-touch-icon" href="{folder}{marks[TAB_ICON.format(180)]}">'])


ICON_LINKS = re.compile(r'(?:<link rel="(?:apple-touch-)?icon"[^>]*>\n)+')


def with_icon_of(page: str, front: str) -> str:
    """page with the icon that front names. A page that names none stays as it is."""
    icon = ICON_LINKS.search(front)
    return ICON_LINKS.sub(lambda _: icon[0], page) if icon else page


def night_html(night: Night, files: Mapping[str, str], dark_plate: bool, picture: Picture = Picture(), space: object = DEFAULT_SPACE,
               facts: PhotoFacts | None = None, marks: Mapping[str, str] | None = None, privacy_link: bool | None = None, template_bar: bool = False) -> str:
    """The whole page. files gives each asset's published path, marks each night file's name with the mark of its content (else the plain name).
    A layout that is not known or not allowed gives the whole photograph. A drawn page has bar 3; with template_bar it has its template's own."""
    marks = marks or {}
    space, music, layout = pick_space(night, space, facts), night.piece, picture.layout
    ground = night.colours[THEMES[layout["ground"]]]["bg"] if layout else ""
    dark, night = is_dark(night, space, facts), dress(night, space, facts)
    place, side = place_and_side(night, space)
    # Off the middle the layout places the bar itself (space.css): upright strokes in a column, a plain line under the lying word.
    bar = (3 if layout and not template_bar or space in ("spine", *APART) else 2 if space in SCENES else BARS[night.template]) if music else 0
    bar = 2 if bar == 3 and not night.shape else bar
    state = {"space": space, "place": place, "side": side, "template": night.template, "bar": bar, "state": "ready",
             "credits": "centre" if side == "centre" else "edges", **({} if space in OFF_MIDDLE else {"phone": turns(night.date)[0]}),
             "picture": "template" if picture.name else "photograph"}
    if bar == 1:
        state["line"] = night.bar_style or turns(night.date)[1]
    if moves := facts.moves if facts and music and not picture.name else None:
        # Where the letters lie on the photograph, no light passes behind them.
        kind = getattr(moves, "kind", moves)
        state["moves"] = BRIGHT if kind == "field" and (place == "on" or space == "window") else kind
    if picture.reason:
        state["fallback"] = picture.reason
    if layout:
        state |= {"drawing": DRAWN_LAYOUTS[layout["kind"]], "axis": _axis(night, layout)}
    attributes = "".join(f' data-{name}="{value}"' for name, value in state.items())
    word, folder = escape(night.word), f"/{night.date}/"
    # The tab and a search result name the word and the date only: the piece is named by the bar, and the bar may not come.
    title = f"{word} · {_date_text(night.date)}"
    upper, italic = " data-upper" if night.word_line.upper else "", " data-italic" if night.phrase_lines[0].italic else ""
    art = [f"{folder}{escape(marks[name])} {size}w" for size, name in ART.items() if name in marks]
    sound = _sound_html(night, bar, art, photograph=len(art) == 1) if music else ""
    fonts = dict.fromkeys((FONTS[night.phrase_lines[0].font][2], FONTS[night.word_line.font][2], SMALL_FONT))
    preload = "".join(f'<link rel="preload" href="{files[name]}" as="font" type="font/woff2" crossorigin>\n' for name in fonts)
    theme = "".join(
        f'<meta name="theme-color" media="(prefers-color-scheme:{name})" content="{night.colours[name]["bg"]}" data-play="{night.colours[name]["bg_play"]}">\n'
        for name in ("light", "dark"))
    if layout:
        # This one script runs before the first paint: it turns the answer, which is the photograph page, into the drawn page.
        theme += f'<script src="{files["drawn.js"]}" data-ground="{ground}"></script>\n'
        preload += "".join(f'<link rel="preload" href="{folder}{escape(marks.get(name, name))}" as="fetch" crossorigin>\n' for name in (picture.name, picture.companion))
    summary = escape(f"{night.word}. {night.phrase}")
    # The scripts come last, and the browser is told that they are the least urgent: the words and the colours first, the picture next.
    scripts = f'<script src="{files["engraving.js"]}" defer></script>\n' if layout else ""
    scripts += "".join(f'<script src="{files[name]}" defer fetchpriority="low"></script>\n' for name in (("picture.js", "bar.js") if music else ("picture.js",)))
    style = f'<link rel="stylesheet" href="{files["drawn.css"]}">\n' if layout else ""
    return f"""<!doctype html>
<html lang="en"{attributes}>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer">
<meta name="color-scheme" content="light dark">
{theme}<title>{title}</title>
<meta name="description" content="{summary}">
<link rel="canonical" href="{SITE}{folder}">
{_icon_links(folder, marks, files)}
{preload}<link rel="stylesheet" href="{files['page.css']}">
<link rel="stylesheet" href="{files['space.css']}">
{style}<link rel="stylesheet" href="{folder}{escape(marks.get("night.css", "night.css"))}">
<main><div class="plate"><div class="plate-in"><h1 class="word"{upper}>{word}</h1>{_figure(night, dark_plate, picture, space, dark, marks, "moves" in state)}<p class="phrase"{italic}>{_phrase_html(night, space == "spine")}</p>{sound}</div></div></main>
{_credits_html(night, privacy_link, space in SCENES, marks.get(TAB_ICON.format(TAB_LOADS)))}
<i id="end" hidden></i>
{scripts}</html>
"""


# The site folder


def _policy(nights: Iterable[Night]) -> str:
    # Only the music source's own storage is ever named (a night with a recording from another host is built without music).
    recordings = f"https://{JAMENDO_HOST}" if any(night.audio for night in nights) else "'none'"
    return (f"default-src 'self'; img-src 'self' https://{PHOTO_HOST}; media-src {recordings}; object-src 'none'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def _licences(nights: Iterable[Night]) -> str:
    rows = []
    for night in nights:
        if not (piece := night.piece):
            continue
        rows += [f"{night.date}  {piece['title']}", f"  {piece['credit']} {piece['maker']}, {piece['licence']} {piece['licence_url']}",
                 f"  {piece['source']}: {piece['url']}", ""]
    if rows:
        rows = ["Music on this site", "", *rows]
    return "\n".join([*rows, "Photographs: Unsplash, credited on each page.", "Typefaces: SIL Open Font License 1.1, texts in /fonts/.", ""])


def _marked(name: str, data: bytes) -> str:
    """The name with a mark of the content. New content gets a new name, so a browser and the host's cache may keep such a file."""
    stem, ending = name.rsplit(".", 1)
    return f"{stem}.{hashlib.sha256(data).hexdigest()[:10]}.{ending}"


def _publish_assets(out: Path, assets: Path, drawn: bool, composed: bool = False) -> dict[str, str]:
    """Copy style, script and fonts under names that change with their content, so a browser may keep them. Those of the drawing only for a site that has one."""
    files: dict[str, str] = {}
    (out / "a").mkdir()
    (out / "fonts").mkdir()

    def publish(name: str, data: bytes) -> None:
        files[name] = f"/a/{_marked(name, data)}"
        (out / files[name][1:]).write_bytes(data)

    css = (assets / "page.css").read_text("utf-8")
    for name in sorted(set(re.findall(r"url\(fonts/([\w-]+\.woff2)\)", css))):
        publish(name, (assets / "fonts" / name).read_bytes())
        css = css.replace(f"url(fonts/{name})", f"url({files[name]})")
    publish("page.css", css.encode("utf-8"))
    if composed:   # such a page stands alone: the fonts, and its own style (composed.css)
        faces = [line for line in css.splitlines() if line.startswith("@font-face") and "EntryLabel" not in line]
        publish("composed.css", "\n".join([*faces, *((assets / name).read_text("utf-8") for name in COMPOSED)]).encode("utf-8"))
    kinds = ("drawn.css", "drawn.js") if drawn else (), ("engraving.js",) if drawn or composed else (), ("composed.js", "touch.js", "touch.css") if composed else ()
    for name in ("space.css", "picture.js", "bar.js", "privacy.js", "icon.svg", *(name for kind in kinds for name in kind)):
        data = (assets / name).read_bytes()
        if name.endswith(".js"):  # lines that are only a comment stay in the source, not in what each visitor loads
            data = "\n".join(line for line in data.decode("utf-8").splitlines() if not re.match(r"\s*//", line)).encode("utf-8") + b"\n"
        publish(name, data)
    for path in sorted((assets / "fonts").glob("OFL-*.txt")):
        shutil.copyfile(path, out / "fonts" / path.name)
    return files


def _artwork(night: Night, given: SealedFiles, layout: Mapping[str, object], facts: PhotoFacts | None, folder: Path) -> dict[str, str]:
    """The four squares of the drawing for the media controls, written into the night's folder, by name with the mark of their content.
    A drawing that cannot be painted gives none, and the night is built without them."""
    from src.sound import artwork

    colours = night.colours[THEMES[str(layout["ground"])]]
    try:
        made = artwork.squares(given.data, colours["bg"], colours["ink"], layout["ground"] == "night", str(layout["kind"]), facts,
                               (night.photo_width, night.photo_height))
    except Exception:  # whatever it is, the night has its page; the job reads one word
        print(f"artwork {night.date}: failed", file=sys.stderr)
        return {}
    marks = {ART[size]: _marked(ART[size], data) for size, data in made.items()}
    for size, data in made.items():
        (folder / marks[ART[size]]).write_bytes(data)
    return marks


TEXT_ENDINGS = (".html", ".css", ".js", ".svg")  # what the host compresses on the way


def sent_size(name: str, data: bytes) -> int:
    """The bytes of one file as they travel: text compressed (gzip -9 stands in for the host's brotli and is a little larger), other files whole."""
    return len(gzip.compress(data, 9, mtime=0)) if name.endswith(TEXT_ENDINGS) else len(data)


def _weight(html: str, out: Path, night_files: Mapping[str, bytes]) -> tuple[int, int]:
    """What a first visit to the page loads from us, without the photograph and the music: the page, its style, script, fonts and the night's own
    files. Gives the bytes as sent and the bytes on disk."""
    shared = {path: (out / path[1:]).read_bytes() for path in set(re.findall(r'(?:href|src)="(/a/[^"]+)"', html))}
    files = {"index.html": html.encode("utf-8"), **night_files, **shared}
    return sum(sent_size(name, data) for name, data in files.items()), sum(len(data) for data in files.values())


def _write_site(ordered: Sequence[Night], plates: Path, out: Path, assets: Path, pictures: Mapping[str, Picture],
                templates: Mapping[str, TemplateFile | SealedFiles], spaces: Mapping[str, str], facts: Mapping[str, PhotoFacts],
                privacy_link: bool | None = None, template_bar: bool = False, casts: Mapping[str, bytes] = MappingProxyType({}),
                dresses: Mapping[str, Dress] = MappingProxyType({}), icons: Mapping[str, Mapping[int, bytes]] = MappingProxyType({}),
                pages: Mapping[str, ComposedPage] = MappingProxyType({})) -> dict[str, dict[str, object]]:
    files, notes = _publish_assets(out, assets, any(picture.layout for picture in pictures.values()), any(str(night.date) in pages for night in ordered)), {}
    icon = _icon_links("", {}, files)
    for night in ordered:
        began, folder, dark = time.perf_counter(), out / str(night.date), plates / f"{night.date}-dark.webp"
        folder.mkdir()
        picture, own, marks = pictures[str(night.date)], {}, {}
        if picture.name:
            given = templates[str(night.date)]
            # A drawing is two thirds of its page; packed it loses a third to a half of that. engraving.js unpacks it before it checks it.
            template = gzip.compress(given.data, 9, mtime=0) if picture.layout else given.data
            marks[picture.name] = _marked(picture.name, template)
            (folder / marks[picture.name]).write_bytes(template)
            own[picture.name] = template
            if picture.companion:
                marks[picture.companion] = _marked(picture.companion, given.ink)
                (folder / marks[picture.companion]).write_bytes(given.ink)
                own[picture.companion] = given.ink
        seen = facts.get(str(night.date))
        # A drawn page has the whole photograph as its way back.
        asked, newest = spaces.get(str(night.date)), night is ordered[0]
        dressed = worn(night, dresses.get(str(night.date))) if asked in SCENES else night
        space = DEFAULT_SPACE if picture.layout else pick_space(dressed, asked, seen)
        night = dressed if space in SCENES else night
        if space == LIGHT and not (light := casts.get(str(night.date))):
            space = DEFAULT_SPACE
        if space == LIGHT:
            marks["cast.webp"], own["cast.webp"] = _marked("cast.webp", light), light
            (folder / marks["cast.webp"]).write_bytes(light)
        if page := pages.get(str(night.date)):
            css = page.css
            for name, data in page.drawing.items():
                marks[name] = _marked(name, data)
                (folder / marks[name]).write_bytes(data)
            own |= {name: data for name, data in page.drawing.items() if name not in ("upright.bin", "flat.bin")}   # a visitor loads one of the three
        else:
            css = night_css(night, space, seen, f"/{night.date}/{marks['cast.webp']}" if space == LIGHT else "") + (drawn_css(night, picture.layout, seen) if picture.layout else "")
        marks["night.css"] = _marked("night.css", css.encode("utf-8"))
        (folder / marks["night.css"]).write_bytes(css.encode("utf-8"))
        both = {"plate.webp": plates / f"{night.date}.webp", "plate-dark.webp": dark}
        marks |= {name: _marked(name, plate.read_bytes()) for name, plate in both.items() if plate.is_file()}
        if picture.layout and night.piece:
            looked = seen and replace(seen, moves=None, lift=UNSEEN.lift) != UNSEEN   # what moves says nothing about where to cut
            marks |= _artwork(night, templates[str(night.date)], picture.layout, seen if looked else None, folder)
        for size, data in icons.get(str(night.date), {}).items():
            if size == PLAYER and (ART[PLAYER] in marks or not night.piece):
                continue   # a drawn night has its own square, and a quiet one has no player
            name = ART[PLAYER] if size == PLAYER else TAB_ICON.format(size)
            marks[name] = _marked(name, data)
            (folder / marks[name]).write_bytes(data)
            if size == TAB_LOADS:
                own[name] = data
        html = (page.html(files, marks, privacy_link) if page else
                night_html(night, files, dark.is_file(), picture, space, seen, marks, privacy_link, template_bar))
        (folder / "index.html").write_text(html, "utf-8")
        # A page that is dark for every reader names the dark plate only.
        for name, plate in both.items():
            if name in marks and f"/{marks[name]}" in html:
                shutil.copyfile(plate, folder / marks[name])
        if newest:
            (out / "index.html").write_text(html, "utf-8")
            icon = _icon_links(f"/{night.date}/", marks, files)
        sent, on_disk = _weight(html, out, own | {"night.css": css.encode("utf-8")})
        notes[str(night.date)] = {"template": picture.name or "photograph", "space": "composed" if page else space, "reason": picture.reason, "bytes": sent, "disk_bytes": on_disk,
                                  "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                                  "seconds": round(time.perf_counter() - began, 3)}
    (out / ".htaccess").write_text((assets / "htaccess").read_text("utf-8").replace("{policy}", _policy(ordered)), "utf-8")
    (out / "LICENCES.txt").write_text(_licences(ordered), "utf-8")
    (out / "privacy").mkdir()
    (out / "privacy" / "index.html").write_text(privacy_html(files, any(night.piece for night in ordered), icon), "utf-8")
    return notes


def accepted_nights(records: Iterable[object], plates: Path, without_music: Collection[str] = ()) -> tuple[dict, list[tuple[str, str]]]:
    """The nights that build_site builds, by date, and the records it leaves out with a reason. A record counts only when it is whole, its two
    plates are there and are the ones it names, and no earlier record of its date was taken: the first record that passes is the night's.
    compose.py asks the same function, so that its choice describes the page that is built."""
    nights, left_out = {}, []
    for record in records:
        try:
            night = check_record(record)
            if night.date in nights:
                raise ValueError("a second record for this date")
            # The page asks one host for sound, the music source's own storage; a recording from any other host is refused and the night has no music.
            if str(night.date) in without_music or (night.audio and urlsplit(night.audio).netloc != JAMENDO_HOST):
                night = replace(night, piece=None, audio=None, shape=None)
            for name, ending in (("light", ""), ("dark", "-dark")):
                path = plates / f"{night.date}{ending}.webp"
                if not path.is_file():
                    raise ValueError("the finished plate is missing")
                # A crash between two renames of the join leaves one new plate beside an old one.
                if hashlib.sha256(path.read_bytes()).hexdigest() != record["plates"][name]:
                    raise ValueError("the finished plate is not the one that the record names")
            nights[night.date] = night
        except (ValueError, OSError) as error:
            date = record.get("date") if isinstance(record, dict) else None
            reason = "the finished plate cannot be read" if isinstance(error, OSError) else str(error)
            left_out.append((date[:10] if isinstance(date, str) else "?", reason))
    return nights, left_out


def build_site(records: Iterable[object], plates: Path, out: Path, assets: Path = ASSETS, templates: Mapping[str, TemplateFile | SealedFiles] | None = None,
               kinds: Mapping[str, TemplateKind] = TEMPLATE_KINDS, without_music: Collection[str] = (),
               spaces: Mapping[str, str] | None = None, facts: Mapping[str, PhotoFacts] | None = None, privacy_link: bool | None = None,
               template_bar: bool = False, casts: Mapping[str, bytes] | None = None, dresses: Mapping[str, Dress] | None = None,
               icons: Mapping[str, Mapping[int, bytes]] | None = None, pages: Mapping[str, ComposedPage] | None = None) -> SiteReport:
    """Write the whole site into the empty folder out. plates holds DATE.webp and DATE-dark.webp, each as its record names it.
    templates holds the template's own file for each night (by date) where there is one; a night whose file is not whole, not of its
    night or not of the version that the page reads gets the photograph page. A night named in without_music is built as a night without a
    piece: this is how the check of the site takes the bar off a night whose music address does not answer.
    spaces names a layout for a night (by date) and facts what was seen in its photograph; a night without them gets the whole photograph.
    template_bar gives each drawn night the bar of its template instead of bar 3. casts holds the picture of the light (cast.py) for a night in
    the layout "light"; without it that night gets the whole photograph. dresses holds the colours and the lettering of a night in a scene (scene.py).
    icons holds a night's own icon by size (tab_icon.py); a night without one has the site's sign. pages holds the nights that are built from a file
    of their own (composed.py); for them templates, spaces, casts and dresses say nothing."""
    out, templates = out.resolve(), templates or {}
    if out.exists() and any(out.iterdir()):
        raise ValueError("the output folder is not empty")
    report = SiteReport()
    nights, report.left_out = accepted_nights(records, plates, without_music)
    if not nights:
        raise ValueError("no edition can be shown")
    ordered = [nights[date] for date in sorted(nights, reverse=True)]
    # Built beside its place and then renamed, so that an error never leaves half a site.
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f".{out.name}-", dir=out.parent))
    try:
        pictures = {str(night.date): plan_picture(night, kinds, templates) for night in ordered}
        report.pictures = _write_site(ordered, plates, work, assets, pictures, templates, spaces or {}, facts or {}, privacy_link, template_bar, casts or {},
                                      dresses or {}, icons or {}, pages or {})
        work.chmod(0o755)
        work.replace(out)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    report.nights = [str(night.date) for night in ordered]
    return report


# The check of a built site


@dataclass(frozen=True)
class Answer:
    status: int
    headers: Mapping[str, str] = field(default_factory=dict)  # names in lower case
    body: bytes = b""


Fetch = Callable[[str, str, Mapping[str, str]], Answer]


@dataclass
class SiteCheck:
    failures: list[str] = field(default_factory=list)
    dead_music: list[str] = field(default_factory=list)


class _NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


# A page of ours is read whole (the player stands far down it); nothing of ours is larger.
MOST_READ = 4_000_000


def fetch_over_the_network(method: str, address: str, headers: Mapping[str, str]) -> Answer:
    """One request, with no redirect followed, so that the check sees the answer itself. Never raises: a line that fails answers 0."""
    request = urllib.request.Request(address, method=method, headers={"User-Agent": "listen-site-check", **headers})
    try:
        with urllib.request.build_opener(_NoFollow).open(request, timeout=20) as reply:
            return Answer(reply.status, {name.lower(): value for name, value in reply.headers.items()}, reply.read(MOST_READ))
    except urllib.error.HTTPError as error:
        return Answer(error.code, {name.lower(): value for name, value in error.headers.items()})
    except (OSError, ValueError):
        return Answer(0)


class _Addresses(HTMLParser):
    """Every address that a page names, with the kind of thing it leads to: music (the player), style (a stylesheet) or other."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.found: list[tuple[str, str]] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        kind = "music" if tag == "audio" else "style" if tag == "link" and "stylesheet" in (values.get("rel") or "").split() else "other"
        # data-file and data-ink are the two files of a template that draws its own picture.
        for name in ("href", "src", "data-file", "data-ink"):
            if values.get(name) and not values[name].startswith("#"):
                self.found.append((values[name], kind))
        if values.get("srcset"):
            self.found += [(part.split()[0], "other") for part in values["srcset"].split(",") if part.strip()]


PAGE_HEADERS = ("content-security-policy", "x-content-type-options", "referrer-policy")


def _ask(fetch: Fetch, address: str, headers: Mapping[str, str], good: Callable[[Answer], bool]) -> Answer:
    """One GET, and one more when the first is not good, so that one lost request names nothing."""
    answer = fetch("GET", address, headers)
    return answer if good(answer) else fetch("GET", address, headers)


def _page_faults(path: str, page: Answer) -> list[str]:
    faults = [f"{path}: the answer has no {name}" for name in PAGE_HEADERS if not page.headers.get(name)]
    if not page.headers.get("content-type", "").startswith("text/html"):
        faults.append(f"{path}: the page is not sent as text/html")
    if "set-cookie" in {name.lower() for name in page.headers}:
        faults.append(f"{path}: the page sets a cookie (Set-Cookie)")
    told = page.headers.get("cache-control", "")
    kept = re.search(r"max-age=(\d+)", told)
    if "no-cache" not in told and (not kept or int(kept[1]) > 600):
        faults.append(f"{path}: the page is kept longer than 10 minutes, or not told how long")
    return faults


def _privacy_faults(base: str, fetch: Fetch, music: bool) -> list[str]:
    page = _ask(fetch, base + PRIVACY_PATH, {}, lambda answer: answer.status == 200)
    if page.status != 200:
        return [f"{PRIVACY_PATH}: the page answers {page.status}"]
    faults = _page_faults(PRIVACY_PATH, page)
    # The whole text of the page under its heading, each line apart.
    main = re.search(r"<main>(.*?)</main>", page.body.decode("utf-8", "replace"), re.S)
    text = re.sub(r"<h1>.*?</h1>", "", main[1], flags=re.S) if main else ""
    lines = [" ".join(re.sub(r"<[^>]+>", " ", line).split()) for line in re.split(r"<br\s*/?>|</li>|</p>", text)]
    lines = [unescape(line) for line in lines if line]
    if lines != list(PRIVACY_LINES[music]):
        faults.append(f"{PRIVACY_PATH}: the privacy text is not the one for a site {'with' if music else 'without'} music")
    return faults


def check_site(base: str, nights: Sequence[str], fetch: Fetch = fetch_over_the_network) -> SiteCheck:
    """Open the front page, each night's page, each address and link that they name (the fonts in the stylesheet too, and the two files of a
    template's own picture), and each music address, and name what fails. Each failed request is made once more first.
    A music address that does not answer with sound puts its night in dead_music; build the site again with those nights in without_music.
    Also tries the answers that the host must give: a lost address leads to the front page and is not kept; a missing file is 404; a hidden file is 404.
    Each page must carry the host's headers."""
    base, result, seen = base.rstrip("/"), SiteCheck(), {}
    for path in ["/", *(f"/{date}/" for date in nights)]:
        page = _ask(fetch, base + path, {}, lambda answer: answer.status == 200)
        if page.status != 200:
            result.failures.append(f"{path}: the page answers {page.status}")
            continue
        result.failures += _page_faults(path, page)
        for address, kind in _Addresses(page.body.decode("utf-8", "replace")).found:
            seen.setdefault(urljoin(base + path, address), ([], kind))[0].append(path)
    pending = list(seen)
    while pending:
        address = pending.pop(0)
        paths, kind = seen[address]
        path = paths[0]
        ours = address.startswith(base + "/")
        if kind == "music":
            sound = lambda answer: answer.status in (200, 206) and answer.headers.get("content-type", "").startswith("audio/") and bool(answer.body)
            answer = _ask(fetch, address, {"Range": "bytes=0-1023"}, sound)
            if not sound(answer):
                result.failures.append(f"{path}: the music address does not answer with sound ({answer.status})")
                # The front page is the newest night's page.
                named = {max(nights) if each == "/" else each.strip("/") for each in paths}
                result.dead_music += sorted(date for date in nights if date in named and date not in result.dead_music)
            continue
        answer = _ask(fetch, address, {}, lambda answer: answer.status == 200 or (not ours and 300 <= answer.status < 400))
        if answer.status != 200 and (ours or not 300 <= answer.status < 400):
            result.failures.append(f"{path}: {address} answers {answer.status}")
        elif kind == "style" and ours:
            for found in re.findall(r"url\(\s*[\"']?([^)\"']+)", answer.body.decode("utf-8", "replace")):
                inner = urljoin(address, found)
                if inner not in seen and not found.startswith("data:"):
                    seen[inner] = ([path], "other")
                    pending.append(inner)
    result.failures += _privacy_faults(base, fetch, any(kind == "music" for _, kind in seen.values()))
    lost = fetch("GET", base + "/2000-01-01/", {})
    if lost.status != 302 or urljoin(base + "/2000-01-01/", lost.headers.get("location", "")) != base + "/" or "no-store" not in lost.headers.get("cache-control", ""):
        result.failures.append(f"a lost address does not lead to the front page and stay unkept ({lost.status})")
    if (missing := fetch("GET", base + "/a/missing.js", {})).status != 404:
        result.failures.append(f"a missing file does not answer 404 ({missing.status})")
    if fetch("GET", base + "/.git/config", {}).status != 404:
        result.failures.append("a hidden file does not answer 404")
    return result


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, required=True, help="folder with one JSON record for each edition")
    parser.add_argument("--plates", type=Path, required=True, help="folder with the finished plates")
    parser.add_argument("--out", type=Path, required=True, help="empty folder for the site")
    parser.add_argument("--privacy-link", choices=("music", "always", "never"), default="music", help="which pages link to the privacy page: those of nights with music (the default), all or none; the page is built either way")
    parser.add_argument("--drawings", type=Path, help="folder with the drawings that drawn.draw_night wrote; without one every page is the photograph page")
    parser.add_argument("--photographs", type=Path, help="folder with DATE.jpg or DATE.webp, each photograph without lettering; with it every night is composed (compose.py)")
    parser.add_argument("--photo-facts", type=Path, help="folder with DATE.json, what was seen in each photograph: focus, keep and tones")
    parser.add_argument("--pick", action="append", default=[], metavar="NAME or DATE=NAME",
                        help="the candidate to take for every night, or for one night; the build stops when a night does not have it")
    parser.add_argument("--candidates", type=Path, help="where the drawn candidates are kept (default: beside --out, named after it)")
    parser.add_argument("--window-first", action="store_true", help="take the photograph in the whole window wherever the photo facts allow it")
    parser.add_argument("--template-bar", action="store_true", help="give each drawn night the music bar of its template instead of bar 3")
    parser.add_argument("--with-light", action="store_true", help="offer the pages that only --pick takes (compose.BY_NAME_ONLY), as far as they suit the night")
    options = parser.parse_args(arguments)
    if not options.photographs and (options.pick or options.photo_facts or options.candidates or options.window_first or options.with_light):
        parser.error("--pick, --photo-facts, --candidates, --window-first and --with-light need --photographs")
    records = []
    for path in sorted(options.records.glob("*.json")):
        try:
            records.append(json.loads(path.read_text("utf-8")))
        except (OSError, ValueError, RecursionError):
            print(f"left out {path.name}: not JSON", file=sys.stderr)
    drawings = {path.stem: files for path in sorted(options.drawings.glob("*.bin")) if (files := read_drawn(path.stem, options.drawings))} if options.drawings else {}
    spaces, facts, choices, casts, dresses, icons, private = {}, {}, {}, {}, {}, {}, None
    if options.photographs:
        from src.sound.compose import compose_nights, is_inside
        site = options.out.resolve()
        private = (options.candidates or site.with_name(f"{site.name}-candidates")).resolve()
        try:
            if site.exists() and (not site.is_dir() or any(site.iterdir())):
                print("refused: the output folder is not empty", file=sys.stderr)
                return 2
            if is_inside(private, site):
                print("refused: the candidates folder is inside the output folder, which is the public site", file=sys.stderr)
                return 2
        except OSError as fault:
            print(f"refused: a folder on the path of {site} or {private} cannot be searched ({fault.strerror or type(fault).__name__})", file=sys.stderr)
            return 2
        try:
            composed = compose_nights(records, options.plates, options.photographs, options.photo_facts, private, options.pick, options.window_first, options.with_light)
        except ValueError as refusal:
            print(f"refused: {refusal}", file=sys.stderr)
            return 2
        drawings |= composed.drawings
        spaces, facts, choices, casts, dresses, icons = composed.spaces, composed.facts, composed.choices, composed.casts, composed.dresses, composed.icons
    try:
        report = build_site(records, options.plates, options.out, templates=drawings, spaces=spaces, facts=facts, template_bar=options.template_bar,
                            privacy_link={"music": None, "always": True, "never": False}[options.privacy_link], casts=casts, dresses=dresses, icons=icons)
    except ValueError as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 2
    if options.photographs:
        from src.sound.compose import write_choices
        try:
            write_choices(private, choices, report)
        except OSError as fault:
            print(f"refused: the choices cannot be written in {private} ({fault.strerror or type(fault).__name__})", file=sys.stderr)
            return 2
    print(f"pages: {len(report.nights)}")
    for date, reason in report.left_out:
        print(f"left out {date}: {reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
