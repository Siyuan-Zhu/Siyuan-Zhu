"""One page from the night's file (src/site_publish/composition.py): build() asks nobody, and the same file gives the same page.

The file says what tonight is: which picture, how it stands in the window, where the word lies on it, what moves with the piece, which bar, what comes first,
and where each colour comes from. Three modules turn it into the page's words (the data- attributes of <html>) and numbers (night.css): composed_look.py says how
it looks, composed_where.py where everything stands, and composed_when.py what moves. Each has its own file of the style (assets/composed.css names them), and none
asks a later one. This module puts them together. The photograph itself is never changed: the page may cut it at the window's edge, let its edge run out, and let
a light that is lit in it grow with the piece.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import gzip
from html import escape, unescape
import io
import json
import re
from typing import TYPE_CHECKING, Mapping

from src.sound import composed_look, composed_when, composed_where, engrave, shade
from src.sound.composed_look import cut_out
from src.sound.composed_when import touched
from src.sound.composed_where import WINDOWS, seat, tall
from src.sound.drawn import Lettering, _font, set_round_the_word
from src.sound.edition import FONTS, Night
from src.sound.listen_page import ART, DOT, SITE, TAB_ICON, TAB_LOADS, Picture, _credits_html, _date_text, _figure, _icon_links, _marked, _sound_html

if TYPE_CHECKING:
    from src.site_publish.composition import Composition

CREDITS_WIDE = 19.8   # of their own size: so long a line of the credits fits in their column on a computer (composed-where.css, footer), with a hair to spare
LEFT = 0.3        # at least so much of the photograph's width and height shows in a small frame


def unbuilt(page: Composition) -> str | None:
    """Why this page can't be built yet, in a sentence for whoever composed it. The file knows more parts than there are pages for."""
    if page.place == "page":
        return "no page is built yet whose word stands beside the photograph: it lies on a quiet part of it"
    if page.picture == "drawing" and page.arrival != "lines":
        return "in a drawing the lines come first, because its word is cut out of them"
    if page.shows and min(page.shows[2] - page.shows[0], page.shows[3] - page.shows[1]) < LEFT:
        return f"too little of the photograph shows: at least {LEFT:.0%} of its width and height stay"
    return None


@dataclass(frozen=True)
class ComposedPage:
    """A night, its composition and its own files by name: those of a drawing (drawing_files), or the mask of a shade (shade.cover)."""

    night: Night
    composition: Composition
    drawing: Mapping[str, bytes] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if why := unbuilt(self.composition):
            raise ValueError(why)
        if self.composition.moves == "shade" and shade.NAME not in self.drawing:
            raise ValueError("a shade needs its mask (shade.cover)")

    @property
    def css(self) -> str:
        css = night_css(self.night, self.composition)
        if self.composition.moves == "shade":
            css += f":root{{--rest:{shade.REST:g};--cover:url(/{self.night.date}/{_marked(shade.NAME, self.drawing[shade.NAME])})}}\n"
        return css

    def html(self, files: Mapping[str, str], marks: Mapping[str, str], privacy_link: bool | None = None) -> str:
        return html(self.night, self.composition, files, marks, privacy_link)


def state(night: Night, page: Composition) -> dict[str, str]:
    """The words of the page, as the style and the scripts read them. A drawing is asked for: composed.js puts it in the photograph's place, and without a script the photograph stays."""
    return {"layout": "composed", "picture": "photograph", **({"asked": "drawing"} if page.picture == "drawing" else {}), **composed_where.words(night, page), **composed_when.words(night, page)}


def night_css(night: Night, page: Composition) -> str:
    """The numbers and colours of the night."""
    values = composed_look.numbers(night, page) | composed_where.numbers(night, page) | composed_when.numbers(page)
    return ":root{" + "".join(f"--{name}:{value};" for name, value in values.items()) + "}\n"


def drawing_files(night: Night, page: Composition, drawing: engrave.Drawing) -> dict[str, bytes]:
    """The files of a drawing (engrave.draw_photograph): its lines twice, each making way for the word in one kind of window, and once whole, and its colours. A visitor loads one."""
    out, lettering = io.BytesIO(), Lettering.of(night)
    drawing.ink.save(out, "WEBP", quality=88)
    lines = {f"{window}.bin": gzip.compress(engrave.seal(set_round_the_word(drawing.raw, lettering, seat(night, page, window), calm=not cut_out(page.colours)), out.getvalue(), str(night.date)), 9, mtime=0)
             for window in WINDOWS if window == "wide" or page.phone}
    lines["flat.bin"] = gzip.compress(engrave.seal(drawing.raw, out.getvalue(), str(night.date)), 9, mtime=0)   # on a phone held sideways the word stands beside the drawing, and on an upright one it may stand over or under it
    return {**lines, "ink.webp": out.getvalue()}


def _photograph(night: Night, page: Composition, marks: Mapping[str, str]) -> str:
    """The photograph's own element, as the scenes of the other pages write it."""
    image = re.search(r"<img .*?>", _figure(night, False, Picture(), "room", True, marks))[0]
    shape = night.photo_width / night.photo_height
    high = f"{round((82 if page.frame == 'paper' else 100) * shape)}vh"   # its width follows the height that its frame gives it
    small = f"(max-aspect-ratio:1/1) {round(100 * tall(page, 'upright') * shape)}vh,{round(100 * tall(page, 'wide') * shape)}vh"
    image = re.sub(r'sizes="[^"]*"', f'sizes="{small if page.frame == "small" else f"max(100vw,{high})"}"', image)
    return image.replace('fetchpriority="high"', 'loading="lazy"') if page.picture == "drawing" else image   # there the press asks for it


def _sentence(night: Night, page: Composition) -> str:
    """The night's sentence, and in its place what the word itself says, when a hand asks for it."""
    return f'<span>{escape(night.phrase)}</span> <span class="sense">{escape(page.sense)}</span>' if page.sense else escape(night.phrase)


def _names_beside_labels(credits: str) -> str:
    """The credits, with each line marked that is longer than their column: it breaks behind the name (composed.css, .long). Unmarked, all of it would go under its label and leave that alone."""
    font = _font("corm", 500, 1000)

    def line(found: re.Match[str]) -> str:
        label, names = found[1], found[2]
        if font.getlength(unescape(re.sub(r"<[^>]+>", "", f"{label} {names}"))) / 1000 <= CREDITS_WIDE:
            return found[0]
        if 'class="end"' not in names:
            names = re.sub(re.escape(DOT) + r"(<a .*)", rf'<span class="end"><span class="dot">{DOT}</span>\1</span>', names)
        return f'<dt class="caps">{label}</dt><dd class="long">{names}</dd>'
    return re.sub(r'<dt class="caps">(Photograph:|Music:)</dt><dd>(.*?)</dd>', line, credits)


def _head(night: Night, files: Mapping[str, str], marks: Mapping[str, str]) -> str:
    fonts = dict.fromkeys((FONTS[night.phrase_lines[0].font][2], FONTS[night.word_line.font][2]))
    return "\n".join([
        f"<title>{escape(night.word)} · {_date_text(night.date)}</title>",
        f'<meta name="description" content="{escape(f"{night.word}. {night.phrase}")}">',
        f'<link rel="canonical" href="{SITE}/{night.date}/">',
        _icon_links(f"/{night.date}/", marks, files),
        *(f'<link rel="preload" href="{files[name]}" as="font" type="font/woff2" crossorigin>' for name in fonts)])


def html(night: Night, page: Composition, files: Mapping[str, str], marks: Mapping[str, str], privacy_link: bool | None = None) -> str:
    """The page. files names the shared files, marks the night's own; the bar, the credits and the links are those of every night page (listen_page.py)."""
    folder = f"/{night.date}/"
    words = "".join(f' data-{name}="{escape(value)}"' if value else f" data-{name}" for name, value in state(night, page).items())
    scheme = "dark" if int(page.colours["ground"][3:5], 16) < 128 else "light"
    drawing = ""
    if page.picture == "drawing":
        named = {name: folder + marks[f"{name if name == 'wide' or page.phone else 'flat'}.bin"] for name in (*WINDOWS, "flat")} | {"ink": folder + marks["ink.webp"], "night": str(night.date)} | ({"from": str(list(page.starts))} if page.starts else {})
        drawing = "".join(f' data-{name}="{escape(value)}"' for name, value in named.items())
    upper, italic = " data-upper" if night.word_line.upper else "", " data-italic" if night.phrase_lines[0].italic else ""
    touch = touched(page)
    light = ('<i class="light" aria-hidden="true"></i>' if page.light else "") + ('<i class="dawn" aria-hidden="true"></i>' if touch == "linger" else "")
    hand = f'<link rel="stylesheet" href="{files["touch.css"]}">\n<script src="{files["touch.js"]}" defer></script>\n' if touch else ""
    engraving = f'<script src="{files["engraving.js"]}" defer></script>\n' if drawing else ""
    if page.moves == "shade" and night.piece:   # without a piece nothing would open it
        light += '<i class="shade" aria-hidden="true"></i>'
        corners = json.dumps(shade.course(night.shape or (), night.seconds), separators=(",", ":"))
        hand += f'<link rel="preload" href="{folder}{marks[shade.NAME]}" as="image" crossorigin>\n<link rel="stylesheet" href="{files["shade.css"]}">\n<script src="{files["shade.js"]}" data-course="{corners}" data-cover="{folder}{marks[shade.NAME]}"></script>\n'
    art = [f"{folder}{escape(marks[name])} {size}w" for size, name in ART.items() if name in marks]
    sound = _sound_html(night, 2, art, photograph=len(art) == 1) if night.piece else ""
    bar = f'<script src="{files["bar.js"]}" defer></script>\n' if night.piece else ""
    return f"""<!doctype html>
<html lang="en"{words}>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<meta name="referrer" content="no-referrer">
<meta name="color-scheme" content="{scheme}">
<meta name="theme-color" content="{page.colours["ground"]}" data-play="{page.colours["ground"]}">
{_head(night, files, marks)}
<link rel="stylesheet" href="{files["composed.css"]}">
{hand}<link rel="stylesheet" href="{folder}{marks["night.css"]}">
<script src="{files["composed.js"]}"{drawing}></script>
<main><figure>{_photograph(night, page, marks)}{light}</figure><h1 class="word"{upper}><span>{escape(night.word)}</span></h1><p class="phrase"{italic}>{_sentence(night, page)}</p>{sound}</main>
{_names_beside_labels(_credits_html(night, privacy_link, icon=marks.get(TAB_ICON.format(TAB_LOADS)), shown="Drawn from a photograph by" if drawing else "Photograph:"))}
<i id="end" hidden></i>
{engraving}{bar}</html>
"""
