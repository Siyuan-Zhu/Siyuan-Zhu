"""The drawn page of a night: which layout its photograph and its lettering ask for, and the drawing made for that layout.

A job calls draw_night: the photograph's bytes and the checked night in, three files out (the sealed drawing, its colours, and
the layout in numbers). The rule is choose_layout: the same photograph and lettering give the same layout. Whatever goes wrong
gives the layout "photograph" with the reason, and no file; the page then shows the photograph.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from functools import cached_property, lru_cache
import hashlib
import io
import json
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from src.sound import engrave
from src.sound.edition import FONTS, Night, whole_font
from src.sound.engrave import H, W, blur, smooth
from src.sound.listen_page import ASSETS, drawn_files, is_centred, lettering_of

# The edition sets its sentence at this size of the sheet, and the word in a fixed step from it: one step for spaced capitals, one for the rest.
LINE, SPACED_STEP, STEP = 31, 2.618, 4.236
LONGEST_INSIDE = 540  # a wider block of lettering takes too much of the picture away
WIDEST_UNDER = 638  # under the picture the word is at most two thirds as wide as the drawing
WIDEST_SKY, HIGHEST_SKY = 580, 126  # the largest word, and the highest capital, that the owner chose for a sky
# How far the firm edge of a letter reaches: the size of the filter that widens the letters.
EDGE = {"in the sky": 9, "left free": 5}
CALM = .3    # of a capital's height: so far round a word that the page sets itself the strokes grow thin
HAIR = .16   # a tone at which a stroke is still seen, as a hair: right beside the word none is stronger
COARSE = 3  # the sky is searched on a sheet this many times smaller


@dataclass(frozen=True)
class Lettering:
    """What the edition decided for the words of the night."""

    word: str  # as it is shown: in capitals when the plate sets capitals
    phrase: str
    font: str
    weight: int
    tracking: float
    phrase_font: str
    centred: bool

    @classmethod
    def of(cls, night: Night) -> Lettering:
        line = night.word_line
        return cls(night.word.upper() if line.upper else night.word, night.phrase, line.font, line.weight, line.tracking, night.phrase_lines[0].font, is_centred(night))

    def places(self, size: float) -> tuple[list[float], float, float]:
        """Where each letter starts, the width from ink to ink and the height of a capital, with the ink of the first letter at 0."""
        starts, width, cap = _spread(self)
        return [start * size for start in starts], width * size, cap * size

    @property
    def full_size(self) -> float:
        return LINE * (SPACED_STEP if self.tracking > .1 else STEP)


@dataclass(frozen=True)
class Layout:
    """kind is photograph, under, left free, inside or in the sky. The numbers are in units of the sheet (1350 x 900):
    the ink of the word starts at x and stands on base; a block of lettering inside the picture starts at left and is block wide."""

    kind: str
    reason: str
    ground: str = "night"
    x: float = 0
    base: float = 0
    size: float = 0
    width: float = 0
    cap: float = 0
    left: float = 0
    block: float = 0
    bearing: float = 0  # from the pen to the first letter's ink, and from the middle of the line to its baseline, for a word of size 1
    middle: float = 0


def can_shape() -> bool:
    """True when the letters can be measured as a browser sets them, with their kerning."""
    return bool(features.check("raqm"))


@lru_cache(maxsize=32)
def _font(key: str, weight: int, size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(ASSETS / "fonts" / whole_font(FONTS[key][2])), size,
                              layout_engine=ImageFont.Layout.RAQM if can_shape() else ImageFont.Layout.BASIC)
    if key.startswith("corm"):
        font.set_variation_by_axes([weight])
    return font


@lru_cache(maxsize=32)
def _spread(lettering: Lettering) -> tuple[tuple[float, ...], float, float]:
    """places() for a word of size 1. Each letter stands alone, as a browser sets a spaced word: kerned, without ligatures."""
    font, word = _font(lettering.font, lettering.weight, 1000), lettering.word
    plain = {"features": ["-liga"]} if can_shape() else {}

    def length(text: str) -> float:
        return font.getlength(text, **plain)

    pen, starts = 0.0, []
    for here, following in zip(word, [*word[1:], ""]):
        starts.append(pen)
        pen += (length(here + following) - length(following) if following else length(here)) + lettering.tracking * 1000
    first = font.getbbox(word[0], anchor="ls")[0]
    end = starts[-1] + font.getbbox(word[-1], anchor="ls")[2]
    return tuple((start - first) / 1000 for start in starts), (end - first) / 1000, -font.getbbox("H", anchor="ls")[1] / 1000


def _stamp(lettering: Lettering, size: float, x: float, base: float, shape: tuple[int, int], finer: int = 1) -> Image.Image:
    """The word in white on black, finer times larger than the sheet."""
    sheet = Image.new("L", (shape[0] * finer, shape[1] * finer), 0)
    pencil, font = ImageDraw.Draw(sheet), _font(lettering.font, lettering.weight, round(size * finer))
    for letter, start in zip(lettering.word, lettering.places(size)[0]):
        pencil.text(((x + start) * finer, base * finer), letter, font=font, fill=255, anchor="ls")
    return sheet


# The rule


class _Look:
    """What the rule reads from a photograph."""

    def __init__(self, photograph: Image.Image) -> None:
        self.light = engrave.oklab(np.asarray(photograph, float) / 255)[..., 0]
        self.ground = "paper" if self.light.mean() >= engrave.LIGHT_FROM else "night"
        self.cover, _ = engrave.tone(self.light, self.ground)
        self.chroma = engrave.chroma(photograph, self.ground)

    @cached_property
    def _edges(self):
        down, across = np.gradient(blur(self.light, 1.4))
        return np.hypot(across, down) / .012  # 1 is a form that a reader sees

    @cached_property
    def detail(self):
        return blur(self._edges, 6)

    @cached_property
    def fine(self):
        return blur(self._edges, 2.2)


class _Sums:
    """The mean of a map over many rectangles at once."""

    def __init__(self, values) -> None:
        self.table = np.pad(np.asarray(values, float), ((1, 0), (1, 0))).cumsum(0).cumsum(1)

    def mean(self, top, bottom, left, right):
        """For every row of (top, bottom) and every column of (left, right)."""
        t = self.table
        total = t[np.ix_(bottom, right)] - t[np.ix_(top, right)] - t[np.ix_(bottom, left)] + t[np.ix_(top, left)]
        return total / np.outer(bottom - top, right - left)


def _sky(look: _Look):
    """The open sky at the top, as a map from 0 to 1, or None: calm, lighter than what stands in it, and ended above the ground."""
    calm = Image.fromarray(((look.fine < .62) * 255).astype("uint8")).resize((W // 3, H // 3), Image.BOX).point(lambda value: 255 if value > 150 else 0)
    starts = [(abs(x - W / 6), x) for x in range(12, W // 3 - 12, 6) if all(calm.getpixel((x, y)) == 255 for y in (4, 12, 24))]
    if not starts:
        return None
    ImageDraw.floodfill(calm, (min(starts)[1], 12), 128)
    sky = np.asarray(calm.point(lambda value: 255 if value == 128 else 0).resize((W, H), Image.BICUBIC), float) / 255
    sky = smooth(blur(sky, 3), .34, .46)
    open_, light = sky > .5, look.light
    if not .07 < sky.mean() < .6 or light[open_].mean() < light[~open_].mean() + .06 or open_[-60:].mean() > .05:
        return None
    return sky


def _filtered(mask, *filters) -> np.ndarray:
    image = Image.fromarray((mask * 255).astype("uint8"))
    for each in filters:
        image = image.filter(each)
    return np.asarray(image, float) / 255


def _in_the_sky(lettering: Lettering, look: _Look) -> Layout | None:
    """The largest word that stands whole in an open sky with the subject under it."""
    sky = _sky(look)
    if sky is None:
        return None
    best, q = None, COARSE
    subject = np.asarray(Image.fromarray(((1 - sky) * 255).astype("uint8")).resize((W // q, H // q), Image.BOX), float) / 255
    wide = _filtered(subject > .15, ImageFilter.MaxFilter(3))  # all of the subject, with a little air round it
    parts = _Sums(subject)
    for width in range(WIDEST_SKY, 380, -20):
        size = width / lettering.places(1)[1]
        starts, _, cap = lettering.places(size)
        if not 60 <= cap <= HIGHEST_SKY:
            continue
        ink = _stamp(lettering, size, 0, cap + 12, (width + 6, int(cap * 1.4) + 12))
        ink = np.asarray(ink.resize((ink.width // q, ink.height // q), Image.BOX), float) / 255
        h, w = ink.shape
        ys, xs = np.arange(34, 420, 4), np.arange(60, W - width - 60, 3)
        top, left = (ys - 12) // q, xs // q
        ys, top = ys[top + h <= H // q], top[top + h <= H // q]
        xs, left = xs[left + w <= W // q], left[left + w <= W // q]
        if not len(ys) or not len(xs):
            continue
        foot, right, line = (ys + cap).astype(int) // q, (xs + width) // q, ys // q
        reach = parts.mean(top + 4, top + h, left, left + w)
        good = ((reach <= .07) & (parts.mean(foot, (ys + cap + 100).astype(int) // q, left, right) >= .03)  # something stands below
                & (parts.mean(top, top + int(h * .5), left, left + w) <= .004)
                & (parts.mean(line, foot, (xs - 40) // q, left) <= .25) & (parts.mean(line, foot, right, (xs + width + 40) // q) <= .25))  # air at both ends
        cuts = [int(start / q) for start in [*starts, width]]
        whole = [max(1e-6, ink[:, a:b].sum()) for a, b in zip(cuts, cuts[1:])]
        for j, i in zip(*np.nonzero(good)):
            under = ink * wide[top[j]:top[j] + h, left[i]:left[i] + w]
            lost = max(under[:, a:b].sum() / total for a, b, total in zip(cuts, cuts[1:], whole))
            if lost > .012:  # the tip of the subject may rise between two letters, and no letter loses its shape
                continue
            score = width / 900 - abs((xs[i] + width / 2) / W - .5) * 1.4 + min(reach[j, i], .03) * 4 - lost * 4
            if best is None or score > best[0]:
                best = score, Layout("in the sky", "open sky, something stands below", x=float(xs[i]), base=float(ys[j] + cap), size=size, width=width, cap=cap)
    return best and best[1]


def _left_free(lettering: Lettering, look: _Look) -> Layout | None:
    """The word alone in one calm, lit place of a dark photograph."""
    lit, rough, dark = _Sums(look.cover), _Sums(np.minimum(look.detail, 2)), _Sums(look.cover < .34)
    for step in ((1.7, 1.5) if lettering.tracking > .1 else ()) + (1.35, 1.2, 1.05, .9, .75):  # spaced capitals are thin, so they may stand larger
        size = lettering.full_size * step
        _, width, cap = lettering.places(size)
        w, h = int(width + 120), int(cap + 100)
        xs, ys = np.arange(20, W - 20 - w, 8), np.arange(20, int(H * .62) - h, 8)
        if not len(xs) or not len(ys) or cap <= 44:
            continue
        light, form, night = (each.mean(ys, ys + h, xs, xs + w) for each in (lit, rough, dark))
        score = np.where((light > .42) & (form <= .22) & (night < .005),
                         light - form * .6 - np.abs((xs + w / 2) / W - .5) * (.5 if lettering.centred else .1), -9)
        j, i = np.unravel_index(score.argmax(), score.shape)
        if score[j, i] > -9:
            x, y = int(xs[i] + 60), int(ys[j] + 50)
            if lettering.centred:  # a lit place with an end at both sides: in its middle
                ends = np.flatnonzero(look.cover[y:int(y + cap)].mean(0) < .34)
                before, after = ends[ends < x], ends[ends > x + width]
                if len(before) and len(after):
                    x = int((before[-1] + after[0] - width) / 2)
            return Layout("left free", "one calm and lit place", x=x, base=y + cap, size=size, width=width, cap=cap)
    return None


def _no_edge(lettering: Lettering, look: _Look) -> Layout:
    """The words inside the picture where it is empty already, and only a short word; else under the whole picture."""
    size = lettering.full_size
    _, width, cap = lettering.places(size)
    font, words = _font(lettering.phrase_font, 400, LINE), lettering.phrase.split()
    lines = [lettering.phrase]
    if font.getlength(lettering.phrase) > max(420, width * 1.05) and len(words) > 1:
        halves = [(" ".join(words[:at]), " ".join(words[at:])) for at in range(1, len(words))]
        lines = min(halves, key=lambda half: abs(font.getlength(half[0]) - font.getlength(half[1])))
    block = max(width, 300, *(font.getlength(line) for line in lines))
    w, h = int(block + 60), int(cap + 200 + LINE * 1.24 * (len(lines) - 1))
    xs, ys = np.arange(60, W - 60 - w, 6), np.arange(50, H - 70 - h, 6)
    small = min(1, WIDEST_UNDER / width)
    under = Layout("under", "no quiet place, long word", size=size * small, width=width * small, cap=cap * small)
    if not len(xs) or not len(ys):
        return under
    cost = np.clip(blur(look.cover, 10), 0, 1) + .5 * np.minimum(look.detail, 1.5)
    price, busy = _Sums(cost).mean(ys, ys + h, xs, xs + w), _Sums(cost > .55).mean(ys, ys + h, xs, xs + w)
    score = price + busy * .5 + (.45 if lettering.centred else .08) * np.abs((xs + w / 2) / W - (.5 if lettering.centred else .4))
    j, i = np.unravel_index(score.argmin(), score.shape)
    quiet, short = price[j, i] < .30 and busy[j, i] <= .02, block <= LONGEST_INSIDE
    if not quiet:
        return replace(under, reason="no empty place in picture") if short else under
    if not short:
        return replace(under, reason="quiet place, word too long")
    left = float(xs[i] + 30)
    return Layout("inside", "empty place for short word", x=left + ((block - width) / 2 if lettering.centred else 0), base=ys[j] + 30 + cap,
                  size=size, width=width, cap=cap, left=left, block=block)


def _finished(found: Layout, lettering: Lettering, look: _Look) -> Layout:
    """The layout with its numbers rounded and the measures of the first letter and of the line."""
    font = _font(lettering.font, lettering.weight, 1000)
    ascent, descent = font.getmetrics()
    numbers = {name: round(float(value), 4) for name, value in asdict(found).items() if not isinstance(value, str)}
    return replace(found, **numbers | {"bearing": font.getbbox(lettering.word[0], anchor="ls")[0] / 1000, "middle": (ascent - descent) / 2000}, ground=look.ground)


def _stand_under(found: Layout) -> Layout:
    return Layout("under", "letters not measured", size=found.size, width=found.width, cap=found.cap)


def choose_layout(photograph: Image.Image, lettering: Lettering) -> Layout:
    """The layout for a photograph of the size of the sheet. A place in the picture is given only to letters that were measured
    with their kerning; without it the word stands under the picture."""
    look = _Look(photograph)
    if look.chroma < engrave.CHROMA_LEAST:
        return Layout("photograph", "almost no colour in it", look.ground)
    found = None
    if can_shape() and look.ground == "night":  # on paper nothing needs to be left free: the paper is the light
        found = (_in_the_sky(lettering, look) if lettering.centred else None) or _left_free(lettering, look)
    found = found or _no_edge(lettering, look)
    if found.kind == "inside" and not can_shape():
        found = _stand_under(found)
    return _finished(found, lettering, look)


def ask_layout(photograph: Image.Image, lettering: Lettering, kind: str) -> Layout | None:
    """One layout asked on its own: the layout of this kind when the photograph and the lettering allow it, else None. Where choose_layout
    takes the first layout that fits, this asks each of the four rules alone. The same limits hold: a place in the picture needs the measure
    of the letters, a sky a lettering on the middle line, a sky or a free place a dark ground. Under the picture is always possible."""
    if kind not in {"in the sky", "left free", "inside", "under"}:
        raise ValueError(f"no such layout: {kind}")
    look = _Look(photograph)
    if look.chroma < engrave.CHROMA_LEAST:
        return None
    in_the_dark = can_shape() and look.ground == "night"
    if kind == "in the sky":
        found = _in_the_sky(lettering, look) if in_the_dark and lettering.centred else None
    elif kind == "left free":
        found = _left_free(lettering, look) if in_the_dark else None
    else:
        edge = _no_edge(lettering, look)
        if kind == "inside":
            found = edge if edge.kind == "inside" and can_shape() else None
        else:
            found = edge if edge.kind == "under" else Layout("under", "asked for", size=edge.size, width=edge.width, cap=edge.cap)
    return found and _finished(found, lettering, look)


# The drawing for the layout


def set_round_the_word(raw: bytes, lettering: Lettering, layout: Layout, calm: bool = False) -> bytes:
    """The strokes of a drawing (Drawing.raw, as pack_strokes writes them) made for a word that stands in the picture: every stroke
    that passes the word is cut at once, before all others, and near the letters the strokes fill more of their room, so that a
    letter has a firm edge, and no dark gap stays between the strokes round it: without that a thin letter can't be told from the gaps.
    With calm the page sets the word over them in its own type and colour, and all that they do is grow thin round it."""
    letters = np.asarray(_stamp(lettering, layout.size, layout.x, layout.base, (W, H), 2).resize((W, H), Image.BOX), float) / 255
    near = np.clip(blur(letters, 26) * 2.6, 0, .7)
    # A word in a sky is large and its sky is lit; a word left free may be thin, and the same edge would look like an outline.
    near = np.maximum(near, smooth(blur(_filtered(letters, ImageFilter.MaxFilter(EDGE[layout.kind])), 1.5), .3, .7))
    if calm:
        around = np.clip(blur(_filtered(letters, ImageFilter.MaxFilter(EDGE["left free"])), layout.cap * CALM) * 3.2, 0, 1)
    n, m = (int(count) for count in np.frombuffer(raw, "<u4", 2))
    heads = np.frombuffer(raw, "<u2", 6 * n, 8).reshape(6, n).copy()
    turns = np.frombuffer(raw, "i1", 2 * m, 8 + 12 * n).reshape(2, m)
    tones = np.frombuffer(raw, "u1", -1, 8 + 12 * n + 5 * m) / 255
    passes, at, tone_at = np.zeros(n, bool), 0, 0
    tones = tones.copy()
    for i in range(n):
        steps = int(heads[2, i])
        x, y = (heads[side, i] / 32 - 16 + np.cumsum(turns[side, at:at + steps].astype(float)) / 8 for side in (0, 1))
        passes[i] = np.any((x > layout.x - 14) & (x < layout.x + layout.width + 14) & (y > layout.base - layout.cap * 1.12) & (y < layout.base + layout.cap * .3))
        fine = np.arange(4 * (steps - 1) + 1) / 4
        part = slice(tone_at, tone_at + len(fine))
        across, down = (np.interp(fine, np.arange(steps), path) for path in (x, y))
        if calm:
            tones[part] += (np.minimum(tones[part], HAIR) - tones[part]) * engrave.read_map(around, across, down)
        else:
            fill = engrave.read_map(near, across, down)
            tone = np.maximum(tones[part], np.minimum(1, fill * 1.6) * .62)
            tones[part] = np.where(tone > .12, np.where(fill > .9, 1, np.minimum(tone + (1 - tone) * fill, .996)), tone)
        at, tone_at = at + steps, tone_at + len(fine)
    heads[5] = np.where(passes, 0, np.round((.22 + .78 * heads[5] / 65535) * 65535))
    return raw[:8] + heads.tobytes() + raw[8 + 12 * n:8 + 12 * n + 5 * m] + np.round(tones * 255).astype("u1").tobytes()


def draw_night(photograph: bytes, night: Night, folder: Path, layout: str | None = None) -> Layout:
    """Choose the layout and write the three files of the night into the folder, whole or not at all. A layout "photograph" leaves no file.
    With layout (one of the four kinds) that layout is drawn when it is possible for this photograph; else the night gets "photograph"."""
    name, lettering = str(night.date), Lettering.of(night)
    drawing_file, ink_file, layout_file = files = drawn_files(name, folder)
    try:
        for path in files:
            path.unlink(missing_ok=True)
        if not can_shape():
            print(f"drawing {name}: raqm is missing on this machine, so the letters cannot be measured and the word gets no place in the picture", file=sys.stderr)
        sheet = engrave.sheet(engrave.decode(photograph))
        if asked := layout:
            layout = ask_layout(sheet, lettering, asked) or Layout("photograph", f"{asked} is not possible here", _Look(sheet).ground)
        else:
            layout = choose_layout(sheet, lettering)
        if layout.kind == "photograph":
            return layout
        drawing = engrave.draw_photograph(photograph, own=night.colours["light" if layout.ground == "paper" else "dark"]["ink"])
        raw = drawing.raw if layout.kind in {"under", "inside"} else set_round_the_word(drawing.raw, lettering, layout)
        out = io.BytesIO()
        drawing.ink.save(out, "WEBP", quality=88)
        data = engrave.seal(raw, out.getvalue(), name)
        if reason := engrave.breaks_marks(drawing, len(data) + out.tell()):
            raise engrave.NoDrawing(reason)
        numbers = asdict(layout) | {"lettering": lettering_of(night), "sha256": hashlib.sha256(data).hexdigest()}
        engrave.write_whole({ink_file: out.getvalue(), layout_file: json.dumps(numbers).encode(), drawing_file: data})
    except Exception as stop:  # whatever it is, the night has its photograph; the reason goes to the job
        return Layout("photograph", getattr(stop, "reason", type(stop).__name__))
    return layout
