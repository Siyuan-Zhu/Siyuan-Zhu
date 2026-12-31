"""How a composed page looks: its ground, its colors and how its letters are set, as numbers for assets/composed-look.css. It asks neither where things stand nor when they move."""
from __future__ import annotations

from typing import TYPE_CHECKING, Mapping

from src.sound.drawn import Lettering, _font
from src.sound.edition import FONTS, TEXT_CONTRAST, Night, contrast
from src.sound.scene import LARGE_CONTRAST

if TYPE_CHECKING:
    from src.site_publish.composition import Composition

ONE_WORD = 75     # percent of its color that a letter keeps before its light has come: with less it looks like a letter of another word beside one that is lit
LINE = 0.78       # so much of the quiet colour a line of one pixel has (composed.css)


def short(value: float) -> str:
    return f"{value:.4f}".rstrip("0").rstrip(".") or "0"


def _mix(one: str, other: str, part: float) -> str:
    """The colour that has this part of the first, the rest of the second."""
    mine, theirs = ([int(colour[at:at + 2], 16) for at in (1, 3, 5)] for colour in (one, other))
    return "#" + "".join(f"{round(a * part + b * (1 - part)):02x}" for a, b in zip(mine, theirs))


def _quiet(ink: str, ground: str) -> str:
    """The colour of a bar at rest: well behind the ink, and never so faint that its line is lost."""
    return next((quiet for part in range(62, 100, 2) if contrast(_mix(quiet := _mix(ink, ground, part / 100), ground, LINE), ground) >= LARGE_CONTRAST), ink)


def _least_lit(word: str, ground: str, least: float = LARGE_CONTRAST) -> int:
    """How much of its colour a letter keeps that no light has reached yet, in percent: three quarters, and more where that can't be read. The browser's mix (oklab) is
    a little darker than _mix, hence the tenth."""
    return next((part for part in range(ONE_WORD, 100, 2) if contrast(_mix(word, ground, part / 100), ground) >= least * 1.1), 100)


def _bearing(lettering: Lettering) -> float:
    """How far right of its place the word's first letter begins to be seen, in ems; the sentence under it begins there too."""
    font, first = _font(lettering.font, lettering.weight, 1000), lettering.word[0]
    inked = font.getmask(first).getbbox()   # getbbox of the font says 0 for every letter that begins right of its place
    return (font.getbbox(first, anchor="ls")[0] + (inked[0] if inked else 0)) / 1000


def _deep(lettering: Lettering) -> float:
    return _font(lettering.font, lettering.weight, 1000).getbbox(lettering.word, anchor="ls")[3] / 1000


def _sentence_long(night: Night) -> float:
    """How long the sentence is on one line, in ems. The composed page sets it in Cormorant, whatever the edition does."""
    return _font("corm_i" if night.phrase_lines[0].italic else "corm", 400, 1000).getlength(night.phrase) / 1000


def cut_out(colours: Mapping[str, str]) -> bool:
    """Whether a drawing's word is cut out of its lines: it has a colour that can't be read on the ground, so the lines grow strong round it, and round every other word they grow thin."""
    return contrast(colours["word"], colours["ground"]) < LARGE_CONTRAST


def numbers(night: Night, page: Composition) -> dict[str, object]:
    """--name and value, for the night's own style."""
    lettering, line, colours = Lettering.of(night), night.word_line, page.colours
    _, width, cap = lettering.places(1)
    ascent, descent = _font(lettering.font, lettering.weight, 1000).getmetrics()
    family, italic, _ = FONTS[line.font]
    return {
        "wf": family, "wt": line.weight, "ws": "italic" if italic else "normal", "tr": short(line.tracking) + "em",
        "wl": short(width), "cap": short(cap), "bear": short(_bearing(lettering)), "mid": short((ascent - descent) / 2000), "deep": short(_deep(lettering)), "sl": short(_sentence_long(night)),
        "bg": colours["ground"], "ink": colours["ink"], "accent": colours["accent"], "quiet": _quiet(colours["ink"], colours["ground"]),
        "word": colours["word"], "least-lit": f"{_least_lit(colours['word'], colours['ground'])}%",
        "beside": colours["ink"] if cut_out(colours) else colours["word"], "foot-lit": f"{_least_lit(colours['word'], colours['ground'], TEXT_CONTRAST)}%"}   # where the word stands on the ground
