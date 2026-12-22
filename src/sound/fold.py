"""Where the word and the sentence of the whole-photograph page stand in a window, as space.css lays them out, without a browser.

compose.py refuses the whole photograph on a night when its word or its sentence would stand below the first screen of one of WINDOWS.
bottom() follows space.css step by step: the photograph's width at the window (its floor, the room kept below it), the top
margin, the gaps, the word's size, and the sentence's lines at its measure, with the page's own fonts shaped as a browser shapes them.
The heights are those of text-box:trim-both cap alphabetic, so each element ends on its last baseline.
tests/test_whole_fold_agreement holds this against headless Chrome.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from src.sound import drawn
from src.sound.edition import Line, Night
from src.sound.listen_page import BARS, _clock
from src.sound.space import longest_part, page_place, page_side

WINDOWS = ((1440, 900), (1280, 720), (1024, 768), (390, 844))
# page.css: the line heights of the word and the sentence; space.css: the widest phone.
WORD_LH, PHRASE_LH, PHONE = 1.04, 1.28, 700
# A line that comes within this many px of its measure counts as broken: a browser's rounding never puts a line more on the page than fold.py counts.
SLACK = 0.5
# Chrome's last baseline can lie 0.1 px below fold.py's: a baseline this close to the bottom of the window counts as below it.
MARGIN = 1.0


def clamp(low: float, value: float, high: float) -> float:
    return max(low, min(value, high))


@lru_cache(maxsize=64)
def _cap(font: str, weight: int) -> float:
    """The height of a capital, in shares of the type size."""
    return -drawn._font(font, weight, 1000).getbbox("H", anchor="ls")[1] / 1000


def width(text: str, font: str, weight: int, size: float, tracking: float = 0.0) -> float:
    """The width of the text at this size, in px, kerned as a browser sets it."""
    return drawn._font(font, weight, 1000).getlength(text) * size / 1000 + tracking * size * len(text)


def lines(text: str, font: str, weight: int, size: float, measure: float, tracking: float = 0.0) -> int:
    """How many lines the text takes at this measure, broken at spaces (text-wrap:balance keeps the count of a greedy break)."""
    count, line = 1, ""
    for word in text.split():
        trial = f"{line} {word}" if line else word
        if line and width(trial, font, weight, size, tracking) > measure - SLACK:
            count, line = count + 1, word
        else:
            line = trial
    return count


def _phrase_font(line: Line) -> str:
    """The sentence is always set in Corm (page.css), upright or italic as the plate has it."""
    return "corm_i" if line.italic else "corm"


@dataclass(frozen=True)
class Page:
    """The numbers of space.css for one night in one window."""

    m: float
    phrase: float
    t: float
    col: float
    W: float
    block: float
    word_px: float


def page(night: Night, vw: float, vh: float) -> Page:
    word, first = night.word_line, night.phrase_lines[0]
    ar, wr, place, side = night.photo_width / night.photo_height, word.size / first.size, page_place(night), page_side(night)
    phone = vw <= PHONE
    m = clamp(20, vw * 0.03, 52)
    phrase = max(17, clamp(22, vw * 0.02, 38) * first.size / 46)
    t = clamp(15, vw * 0.0112, 18)
    col = vw - 2 * m
    big = 1.5 if phone or side == "apart" or place == "on" else 1.15
    if phone:
        W = min(vw, 0.76 * vh * ar)
        block = fit = col
    else:
        below = t * 3 + m * 1.5 if place == "on" else phrase * (wr * 0.95 + 1.9)
        floor = min(night.photo_width * 0.882, vh * ar)
        W = min(col, max(280, floor, (vh - m - below) * ar))
        block = W if place == "on" else max(W, min(col, phrase * 24))
        fit = block * 0.5 if side == "apart" else block
    word_px = min(phrase * wr * big, fit / longest_part(night, "whole"))
    return Page(m, phrase, t, col, W, block, word_px)


def _shown(word: Line) -> str:
    return word.text.upper() if word.upper else word.text


def _word_height(night: Night, size: float, measure: float) -> float:
    """From the top of the word's capitals to its last baseline."""
    word = night.word_line
    count = lines(_shown(word), word.font, word.weight, size, measure + (word.tracking * size if word.upper else 0), word.tracking)
    return _cap(word.font, word.weight) * size + (count - 1) * WORD_LH * size


def _phrase_height(night: Night, size: float, measure: float) -> float:
    """From the top of the sentence's capitals to its last baseline. Each line of the plate begins a line (<br>) and may break again."""
    font = _phrase_font(night.phrase_lines[0])
    count = sum(lines(line.text, font, 400, size, measure) for line in night.phrase_lines)
    return _cap(font, 400) * size + (count - 1) * PHRASE_LH * size


def _sound_width(night: Night, p: Page) -> float:
    """The column of the bar beside the sentence: as wide as the bar's one line (page.css), and at least 15 times its type size. The bar's
    max-width of 24em is a share of a width that the grid does not know yet, so it does not narrow the column."""
    if not night.piece:
        return 0.0
    title = width(str(night.piece["title"]), _phrase_font(night.phrase_lines[0]), 400, p.t)
    time = drawn._font("corm", 500, 1000).getlength(_clock(night.seconds), features=["tnum", "lnum"]) * 15 / 1000
    mark = 44 - 2 * 15.5
    line = mark + p.t + title + time if BARS[night.template] == 1 else max(title, mark + 2 * max(0.6 * p.t, 18) + time)
    return max(min(15 * p.t, p.col), line)


def _phrase_measure(night: Night, p: Page, phone: bool) -> float:
    """The width of the sentence's column on a page that sets it under the photograph."""
    side = page_side(night)
    if phone or side == "centre":
        return p.col - 2 * p.m if phone and side == "centre" else p.block
    if side == "left":
        return p.block - 2 * p.phrase - _sound_width(night, p)
    word = night.word_line
    return p.block - 2 * p.phrase - width(_shown(word), word.font, word.weight, p.word_px, word.tracking)


def _cramped(night: Night, vw: float, vh: float) -> bool:
    """Whether the sentence's column is narrower than its longest word, which a browser breaks inside and fold.py does not count."""
    if page_place(night) == "on" and vw > PHONE:
        return False
    p, font = page(night, vw, vh), _phrase_font(night.phrase_lines[0])
    longest = max(width(word, font, 400, p.phrase) for line in night.phrase_lines for word in line.text.split())
    return _phrase_measure(night, p, vw <= PHONE) < longest


def bottom(night: Night, vw: float, vh: float) -> float:
    """The lowest baseline of the word and the sentence on the whole-photograph page, in px from the top of the window.

    On a phone the plate is centred in the first window when it is shorter than it; then nothing stands below it, so the value is the
    one without centring, which is above the window just when the centred one is."""
    p = page(night, vw, vh)
    place, side, phone = page_place(night), page_side(night), vw <= PHONE
    H = p.W / (night.photo_width / night.photo_height)
    word = _word_height(night, p.word_px, p.block)
    top = 0.0 if side == "apart" and not phone else p.m
    if place == "on" and not phone:
        u = p.W / 1200

        def baseline(line: Line, size: float, count: int, height: float) -> float:
            font = line.font if line is night.word_line else _phrase_font(line)
            return top + (line.base - line.cap) / night.height * H + _cap(font, line.weight) * size + (count - 1) * height * size

        first = night.phrase_lines[0]
        size = min(p.phrase, u * first.size)
        if first.align == "center":
            size = max(15, size)
        return max(baseline(night.word_line, u * night.word_line.size, 1, 0),
                   baseline(first, size, len(night.phrase_lines), first.line_height / first.size))
    phrase = _phrase_height(night, p.phrase, _phrase_measure(night, p, phone))
    if place == "above":
        return top + word + 0.95 * p.phrase + H + p.phrase + phrase
    word_base = top + H + 1.2 * p.phrase + word
    if side == "apart" and not phone:
        return max(word_base, top + H + phrase)
    return word_base + 1.07 * p.phrase + phrase


def below_at(night: Night, vw: float, vh: float) -> bool:
    """Whether the word or the sentence stands below the first screen of this window, or where a browser's count of lines may differ."""
    return bottom(night, vw, vh) > vh - MARGIN or _cramped(night, vw, vh)


def below(night: Night) -> list[str]:
    """The windows of WINDOWS in which the word or the sentence of the whole-photograph page stands below the first screen."""
    return [f"{vw}x{vh}" for vw, vh in WINDOWS if below_at(night, vw, vh)]
