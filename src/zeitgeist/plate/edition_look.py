"""Edition look S1: the nightly plate drawn in one of the approved templates.

Pure functions. plan_night decides the template, lettering, gloss face, colour and
alignment for a night; render_edition_pair draws the light and dark plates.
The photograph is always shown whole; only the plate around it is designed here.
"""

from __future__ import annotations

import colorsys
import contextvars
import datetime as dt
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps, features as _pil_features

FONT_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"
WIDTH = 1200
# Plates are laid out on the 1200 px grid and drawn at SCALE times that size, so they stay sharp
# on high-density screens (GitHub shows them at 846 CSS px, about 1692 device px).
SCALE = 2
LOOK_NAME = "s1"
PLATE_MARGIN = 48  # every line of type stays this far from the plate's left and right edges (plan_fits)

TEMPLATES: tuple[str, ...] = (
    "S1_FRAME", "S1_SUBTITLE", "S1_PLATE", "S1_SLEEVE", "S1_BLEED", "S1_ENTRY", "S1_WALL", "S1_CAESURA",
)
ON_PHOTO: tuple[str, ...] = ("S1_FRAME", "S1_SUBTITLE", "S1_CAESURA")
# Date and credit sit on the plate only where the template already has a caption (David, 2026-11-24).
COLOPHON_TEMPLATES: tuple[str, ...] = ("S1_SLEEVE", "S1_ENTRY", "S1_WALL")
ORDER: tuple[str, ...] = (
    "S1_CAESURA", "S1_SUBTITLE", "S1_FRAME", "S1_BLEED", "S1_PLATE", "S1_WALL", "S1_SLEEVE", "S1_ENTRY",
)
VOICES: tuple[str, ...] = ("italic", "wide", "condensed")
VOICE_CYCLE: tuple[str, ...] = ("italic", "wide", "condensed", "italic")
PAIRS: dict[str, tuple[str, ...]] = {"italic": ("sans", "roman"), "wide": ("italic",), "condensed": ("italic",)}
FIRST_EDITION = dt.date(2026, 10, 31)
STOPWORDS = frozenset(
    "a an the of in on to and for with by at into upon through before across from its their".split()
)
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December",
)
THEMES = {
    "light": {"page": (255, 255, 255), "ink": (27, 30, 34)},
    "dark": {"page": (13, 17, 23), "ink": (238, 242, 246)},
}
PHOTO_INK = {"w": (255, 255, 255), "k": (20, 17, 15)}
# (font key, weight, size px, tracking em, uppercase, line height)
VOICE_SPEC = {
    "italic": ("goudy_i", None, 98, 0.0, False, 1.02),
    "wide": ("darker", 500, 64, 0.30, True, 1.10),
    "condensed": ("antonio", 300, 58, 0.10, True, 1.05),
}
GLOSS_SPEC = {
    "italic": ("goudy_i", None, 43, 1.30),
    "roman": ("goudy", None, 41, 1.30),
    "sans": ("darker", 450, 46, 1.20),
}
SK = {"italic": 0.82, "wide": 1.0, "condensed": 0.9}
EK = {"italic": 0.62, "wide": 0.95, "condensed": 0.74}
COL_SPEC = ("darker", 500, 23, 0.13, 1.30)
COL_ALPHA = 0.72
# Lettering v2: shaped text (kerning, ligatures, true small caps), a gloss readable on a
# phone, one Goudy family for word, gloss and the small line, and one quiet line (date and photographer)
# placed by the composition. "v1" keeps the 24 Nov lettering exactly. assets/edition_look.json picks.
# k: today's design, kerned; v2: k plus quiet, separated small lines; v2+<fonts>: v2 in a new type system
# One gloss for every type system (David, 29 Nov 2026): Cormorant at regular weight, its hairlines akin
# to the display faces; Caslon Text read heavy beside them. The gloss takes the posture the word lacks:
# italic beside an upright word, upright only beside Instrument's italic word.
# The upright is set 47 px against the italic's 46 so the two x-heights match (0.386 and 0.395 em).
THIN_GLOSS = {"italic": ("corm_i", 400, 46, 1.28), "roman": ("corm_i", 400, 46, 1.28), "sans": ("corm_i", 400, 46, 1.28)}
THIN_GLOSS_UPRIGHT = {"italic": ("corm_i", 400, 46, 1.28), "roman": ("corm", 400, 47, 1.28), "sans": ("corm", 400, 47, 1.28)}
FONT_SETS = {
    # (font key, weight, size px, tracking em, uppercase, line height) per voice; (key, weight, size, lh) per gloss
    "caslon": {"voice": {"italic": ("caslond", None, 100, -0.005, False, 1.02), "wide": ("caslond", None, 62, 0.16, True, 1.10),
                         "condensed": ("instr", None, 84, 0.0, False, 1.0)},
               "gloss": THIN_GLOSS,
               "keys": ("caslond", "instr")},
    "instrument": {"voice": {"italic": ("instr_i", None, 96, -0.01, False, 1.0), "wide": ("instr", None, 70, 0.10, True, 1.05),
                             "condensed": ("instr", None, 104, -0.01, False, 1.0)},
                   "gloss": THIN_GLOSS_UPRIGHT,
                   "keys": ("instr_i", "instr")},
    # David loved caslon and roman (28 Nov): Caslon Display for the literary voice, spaced Roman capitals
    # for the second voice
    "caslon-roman": {"voice": {"italic": ("caslond", None, 100, -0.005, False, 1.02),
                               "wide": ("corm", 500, 62, 0.20, True, 1.1), "condensed": ("marc", None, 54, 0.18, True, 1.10)},
                     "gloss": THIN_GLOSS,
                     "keys": ("caslond", "corm", "marc")},
    # fashion authority (Vogue, Ledger); David, 28 Nov: best on Sleeve, Bleed and Frame
    "didone": {"voice": {"italic": ("gloock", None, 80, -0.01, False, 1.05), "wide": ("gloock", None, 54, 0.12, True, 1.10),
                         "condensed": ("gloock", None, 72, -0.01, False, 1.05)},
               "gloss": THIN_GLOSS,
               "keys": ("gloock",)},
    "roman": {"voice": {"italic": ("corm", 500, 64, 0.20, True, 1.1), "wide": ("marc", None, 56, 0.18, True, 1.10),
                        "condensed": ("corm", 500, 60, 0.20, True, 1.1)},
              "gloss": THIN_GLOSS,
              "keys": ("corm", "marc")},
}
# v2+rotate: each night a font system suited to its template, rotating by date (David, 28 Nov)
ROTATION = ("caslon", "instrument", "didone", "roman")
DIDONE_TEMPLATES = ("S1_SLEEVE", "S1_BLEED", "S1_FRAME")
LETTERINGS = ("v1", "k", "v2", "v2+rotate") + tuple("v2+" + f for f in FONT_SETS)
_LETTERING: contextvars.ContextVar = contextvars.ContextVar("edition_lettering", default="v1")
GLOSS_SPEC_V2 = {
    "italic": ("goudy_i", None, 48, 1.27),
    "roman": ("goudy", None, 47, 1.27),
}
# v2 pairs: the gloss is always Goudy; beside the italic word it is the roman (concord within one family)
PAIRS_V2: dict[str, tuple[str, ...]] = {"italic": ("roman",), "wide": ("italic",), "condensed": ("italic",)}
# the quiet line: Goudy roman in true small caps with old-style figures, solid ink (never an alpha wash)
# the quiet small lines (David, 28 Nov: quieter than v1, date and credit apart): small tracked capitals
# in solid light grey (never an alpha wash), the date written out, the credit as the name alone
COL_SPEC_V2 = ("darker", 500, 21, 0.13, 1.30)
COL_FEATURES = ("kern",)
COL_INK_V2 = {"light": (136, 140, 146), "dark": (118, 126, 136)}
# a word must out-rank its gloss: its cap height at least this many times the gloss x-height
WORD_OVER_GLOSS = 1.6
WALL_GLOSS_XH = 14.6  # the Wall label's gloss x-height in px on the 1200 grid (v2)


@lru_cache(maxsize=1024)
def _has_glyph(ch: str) -> bool:
    """True when the small-line face draws this character (not its missing-glyph box)."""
    if not ch.strip():
        return True
    # the name is drawn in the small-line face (Darker Grotesque), so check that face
    font = ImageFont.truetype(str(FONT_DIR / FONT_FILES[COL_SPEC_V2[0]]), 40, layout_engine=ImageFont.Layout.BASIC)
    return bytes(font.getmask(ch)) != bytes(font.getmask(chr(0xFFFF)))


ENGINE_LABELS = frozenset({"editorial synthesis", "unsplash photography", "unknown"})
# v2 tightens the spaced capitals so the gaps never outgrow the letters (tracking in em)
V2_TRACKING = {"wide": 0.17, "condensed": 0.06}


def lettering() -> str:
    return _LETTERING.get()


class use_lettering:
    """Context manager: plan and draw with this lettering, restoring the previous one afterwards."""

    def __init__(self, name: str):
        self.name = name if name in LETTERINGS else "v1"
        self.token = None

    def __enter__(self):
        self.token = _LETTERING.set(self.name)
        return self

    def __exit__(self, *exc):
        _LETTERING.reset(self.token)
        return False


def date_line(date_iso: str) -> str:
    d = dt.date.fromisoformat(date_iso[:10])
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def name_line(date_iso: str, credit: str) -> str:
    """The photographer's name alone, or "" (engine labels and names the font cannot draw are dropped)."""
    q = quiet_line(date_iso, credit)
    return q.split(" · ", 1)[1] if " · " in q else ""


def quiet_line(date_iso: str, credit: str) -> str:
    """v2's one small line: the date written out, then the photographer's name ("Photograph by" dropped)."""
    d = dt.date.fromisoformat(date_iso[:10])
    date = f"{d.day} {MONTHS[d.month - 1]} {d.year}"
    name = " ".join("".join(ch for ch in str(credit or "") if ord(ch) < 0x2000).split())
    for lead in ("Photograph by ", "Photo by ", "Photograph: ", "Photo: "):
        if name.startswith(lead):
            name = name[len(lead):]
    if name.lower() in ENGINE_LABELS:
        name = ""  # never print an engine label where a photographer's name belongs
    if name and not all(_has_glyph(ch) for ch in name):
        name = ""  # a name the font cannot draw (for example Cyrillic) is left to the README's credit
    return f"{date} · {name}" if name else date


def shaping_available() -> bool:
    """True when Pillow can shape text (raqm): kerning, ligatures and OpenType features."""
    try:
        return bool(_pil_features.check("raqm"))
    except Exception:
        return False


FONT_FILES = {
    "caslond": "LibreCaslonDisplay-Regular.ttf",
    "instr": "InstrumentSerif-Regular.ttf",
    "instr_i": "InstrumentSerif-Italic.ttf",
    "corm": "CormorantGaramond.ttf",
    "corm_i": "CormorantGaramond-Italic.ttf",
    "marc": "Marcellus-Regular.ttf",
    "gloock": "Gloock-Regular.ttf",
    "goudy": "SortsMillGoudy-Regular.ttf",
    "goudy_i": "SortsMillGoudy-Italic.ttf",
    "darker": "DarkerGrotesque-Variable.ttf",
    "antonio": "Antonio-Variable.ttf",
}


@lru_cache(maxsize=512)
def _font(key: str, weight: Optional[int], size: int, shaped: bool = False) -> ImageFont.FreeTypeFont:
    # v1: basic layout everywhere (no kerning). v2 shapes with raqm when it is available, so kerning
    # pairs and ligatures apply; each shaped line is measured and drawn at its own canvas size.
    engine = ImageFont.Layout.RAQM if shaped else ImageFont.Layout.BASIC
    font = ImageFont.truetype(str(FONT_DIR / FONT_FILES[key]), size, layout_engine=engine)
    if weight is not None:
        font.set_variation_by_axes([weight])
    return font


def _lin(v):
    v = np.asarray(v, dtype=np.float64) / 255.0
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def _rel_lum(rgb) -> float:
    r, g, b = (float(_lin(c)) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(la: float, lb: float) -> float:
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _towards(rgb, bg_lum: float, target: float) -> tuple[int, int, int]:
    """Lighten on dark grounds or darken on light grounds until the colour reaches the target contrast."""
    r, g, b = (float(c) for c in rgb)
    up = bg_lum < 0.3
    for _ in range(120):
        if _contrast(_rel_lum((r, g, b)), bg_lum) >= target:
            break
        if up:
            r, g, b = (min(255.0, c + 3 + (255 - c) * 0.03) for c in (r, g, b))
        else:
            r, g, b = (max(0.0, c - 3 - c * 0.03) for c in (r, g, b))
    return (round(r), round(g), round(b))


@dataclass(frozen=True)
class PhotoFacts:
    colour: Optional[tuple[int, int, int]]
    symmetry: float


def _fit_photo(img: Image.Image, size) -> Image.Image:
    return ImageOps.fit(img.convert("RGB"), size, method=Image.Resampling.LANCZOS)


def analyse_photo(img: Image.Image) -> PhotoFacts:
    """The night's colour (None for a black-and-white photograph) and a symmetry measure."""
    full = img.convert("RGB")
    small = full.resize((160, 107))
    q = small.quantize(colors=12, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[:36]
    total = 160 * 107
    best = None
    for n, idx in q.getcolors() or []:
        r, g, b = (v / 255 for v in pal[idx * 3: idx * 3 + 3])
        h, l, s = colorsys.rgb_to_hls(r, g, b)
        share = n / total
        if s < 0.22 or l < 0.16 or l > 0.84 or share < 0.025:
            continue
        score = (s ** 1.6) * (share ** 0.4)
        if best is None or score > best[0]:
            best = (score, h, s)
    colour = None
    if best is not None:
        rr, gg, bb = colorsys.hls_to_rgb(best[1], 0.53, max(0.62, min(0.9, best[2] * 1.5)))
        colour = (round(rr * 255), round(gg * 255), round(bb * 255))
    thumb = np.asarray(full.resize((60, 40)), dtype=np.float64)
    lum = 0.2126 * _lin(thumb[..., 0]) + 0.7152 * _lin(thumb[..., 1]) + 0.0722 * _lin(thumb[..., 2])
    symmetry = float(np.mean(np.abs(lum[:, :30] - lum[:, ::-1][:, :30])))
    return PhotoFacts(colour=colour, symmetry=symmetry)


@dataclass
class Style:
    font: ImageFont.FreeTypeFont
    size: float
    tracking: float
    upper: bool
    line_height: float
    key: str
    weight: Optional[int]
    shaped: bool = False  # v2: raqm layout, so kerning, ligatures and features apply
    features: tuple = ()  # OpenType features for shaped text (for example true small caps)
    # the layout-grid style this one was scaled from: advances follow it, so lines keep their measure
    grid: Optional["Style"] = field(default=None, repr=False, compare=False)

    def scaled(self, factor: int) -> "Style":
        """The same lettering for a canvas factor times larger, with the font rebuilt at that size."""
        if factor == 1:
            return self
        size = self.size * factor
        if self.shaped:
            # shaped lines measure and draw with their own (larger) font, kerning included
            return replace(self, font=_font(self.key, self.weight, round(size), True), size=size,
                           tracking=self.tracking * factor, line_height=self.line_height * factor, grid=None)
        return replace(self, font=_font(self.key, self.weight, round(size)), size=size,
                       tracking=self.tracking * factor, line_height=self.line_height * factor, grid=self)

    def _feat(self):
        return list(self.features) if self.features else None

    def advance(self, text: str) -> float:
        """Pen advance; a scaled style follows its grid style's advances, times the scale."""
        if self.shaped:
            return float(self.font.getlength(text, features=self._feat()))
        if self.grid is None:
            return float(self.font.getlength(text))
        return self.grid.advance(text) * self.size / self.grid.size

    def prep(self, text: str) -> str:
        return text.upper() if self.upper else text

    def width(self, text: str) -> float:
        text = self.prep(text)
        if not text:
            return 0.0
        if not self.tracking:
            return self.advance(text)
        if self.shaped:
            return self.advance(text) + self.tracking * (len(text) - 1)
        return sum(self.advance(ch) for ch in text) + self.tracking * (len(text) - 1)

    def ascent_descent(self):
        return self.font.getmetrics()

    def baseline_in_line(self) -> float:
        asc, desc = self.ascent_descent()
        return (self.line_height - (asc + desc)) / 2 + asc


def _v2() -> bool:
    return _LETTERING.get().startswith("v2")


def _shaped_layer() -> bool:
    return _LETTERING.get() == "k" or _v2()


def _fontset() -> Optional[dict]:
    name = _LETTERING.get()
    if name == "v2+rotate":
        return FONT_SETS["caslon"]  # the base for planning; resolve_plan picks the night's system
    return FONT_SETS.get(name[3:]) if name.startswith("v2+") else None


def voice_factor(table: dict, voice: str) -> float:
    """A per-voice size factor chosen by the lettering's case: a system that sets this voice in capitals
    takes the capitals' factor, one that sets it in lower case takes the italic's (the v1 names assume
    italic = lower case, wide and condensed = capitals)."""
    fs = _fontset()
    if fs is None:
        return table[voice]
    upper = fs["voice"][voice][4]
    if upper and voice == "italic":
        return table["wide"]
    if not upper and voice != "italic":
        return table["italic"]
    return table[voice]


def font_set_for(template: str, date_iso: str) -> str:
    """The night's font system for this template: rotating by date among the systems that suit it."""
    pool = [s for s in ROTATION if s != "didone" or template in DIDONE_TEMPLATES]
    o = dt.date.fromisoformat(date_iso[:10]).toordinal()
    # o // 4 decouples the system from the word voice (which cycles on o % 4), so every system meets
    # every voice; consecutive nights still differ
    return pool[(o + o // 4) % len(pool)]


def resolve_plan(plan, photo, *, word: str, gloss: str, date_iso: str, credit: str):
    """For v2+rotate, the plan with the night's concrete font system (on-photo placement re-measured)."""
    if getattr(plan, "lettering", "v1") != "v2+rotate":
        return plan
    lett = "v2+" + font_set_for(plan.template, date_iso)
    placement = plan.placement
    if plan.template in ON_PHOTO:
        with use_lettering(lett):
            placed = place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, word, gloss, date_iso, credit)
        if placed is None:
            lett = "v2+caslon"  # the base system the plan was measured in
        else:
            placement = placed
    return replace(plan, lettering=lett, placement=placement)


# Libre Caslon's standard ligatures include a historical long s (s t): never wanted on a plate
NO_LIGA_KEYS = ("caslond",)


def _style(key, weight, size, tracking_em, upper, lh, feats: tuple = ()) -> Style:
    s = max(8, round(size))
    if key in NO_LIGA_KEYS and feats:
        feats = tuple(f for f in feats if f != "liga") + ("-liga", "-dlig", "-hlig")
    shaped = _shaped_layer() and shaping_available()
    return Style(_font(key, weight, s, shaped), s, tracking_em * s, upper, lh * s, key, weight,
                 shaped, feats if shaped else ())


def voice_style(voice: str, factor: float = 1.0) -> Style:
    fs = _fontset()
    if fs is not None:
        key, weight, size, tr, up, lh = fs["voice"][voice]
        return _style(key, weight, size * factor, tr, up, lh, ("kern", "liga"))
    key, weight, size, tr, up, lh = VOICE_SPEC[voice]
    if _v2():
        tr = V2_TRACKING.get(voice, tr)
    return _style(key, weight, size * factor, tr, up, lh, ("kern", "liga"))


def gloss_face_v2(face: str) -> str:
    """v2 sets every gloss in Goudy: the sans gloss becomes the roman."""
    return face if face in GLOSS_SPEC_V2 else "roman"


def gloss_style(face: str, factor: float = 1.0, lh: Optional[float] = None, floor: float = 0.0) -> Style:
    # v2 keeps the v1 gloss faces and sizes (David, 28 Nov: the larger gloss read as clutter)
    fs = _fontset()
    key, weight, size, line = (fs["gloss"] if fs is not None else GLOSS_SPEC)[face]
    return _style(key, weight, size * factor, 0.0, False, lh or line, ("kern", "liga"))


def col_style(factor: float = 1.0, tracking_em: Optional[float] = None) -> Style:
    if _v2():
        key, weight, size, tr, lh = COL_SPEC_V2
        return _style(key, weight, size, tr, True, lh, COL_FEATURES)
    key, weight, size, tr, lh = COL_SPEC
    return _style(key, weight, size * factor, tr if tracking_em is None else tracking_em, True, lh)


def fit_word(voice: str, word: str, limit: float, factor: float = 1.0) -> Style:
    st = voice_style(voice, factor)
    w = st.width(word)
    if w > limit:
        f = factor * limit / w
        st = voice_style(voice, f)
        while st.width(word) > limit and st.size > 8:
            f *= 0.98
            st = voice_style(voice, f)
    return st


def _small(word: str) -> bool:
    return word.lower().strip(".,;") in STOPWORDS


def break_gloss(text: str, st: Style, max_width: float) -> list:
    """One line if it fits, else two balanced lines never ending on a small word."""
    words = text.split()
    if st.width(text) <= max_width or len(words) < 2:
        return [text]
    best, best_cost = None, None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        wa, wb = st.width(a), st.width(b)
        if wa > max_width or wb > max_width or _small(words[i - 1]):
            continue
        cost = abs(wa - wb)
        if best_cost is None or cost < best_cost:
            best, best_cost = [a, b], cost
    return best if best is not None else wrap_greedy(text, st, max_width)


def wrap_greedy(text: str, st: Style, max_width: float) -> list:
    lines, cur = [], []
    for w in text.split():
        if cur and st.width(" ".join(cur + [w])) > max_width:
            if len(cur) > 1 and _small(cur[-1]):
                carry = cur.pop()
                lines.append(" ".join(cur))
                cur = [carry, w]
            else:
                lines.append(" ".join(cur))
                cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    if _v2() and len(lines) > 1:
        return balance_lines(text, st, max_width, len(lines)) or lines
    return lines


def balance_lines(text: str, st: Style, max_width: float, count: int) -> Optional[list]:
    """v2: the most even break into count (or count + 1) lines; never a one-word last line, never a line
    ending on a small word. None when no break satisfies the rules."""
    from itertools import combinations

    words = text.split()
    if len(words) > 16:
        return None  # a gloss is at most 12 words; never search breaks for a longer text
    best, _cost = _balance(words, st, max_width, count)
    return best


def _balance(words, st, max_width, count):
    from itertools import combinations

    best, best_cost = None, None
    for k in (count - 1, count, count + 1):
        if k < 1:
            continue
        if k > len(words):
            break
        for cuts in combinations(range(1, len(words)), k - 1):
            bounds = (0,) + cuts + (len(words),)
            lines = [" ".join(words[a:b]) for a, b in zip(bounds, bounds[1:])]
            widths = [st.width(l) for l in lines]
            if max(widths) > max_width:
                continue
            if len(words) >= 4 and len(lines[-1].split()) < 2:
                continue
            cost = sum((max_width - w) ** 2 for w in widths[:-1]) + 0.5 * (max_width - widths[-1]) ** 2
            # a line ending on a small word costs, and a stub of a line costs more
            cost += 0.5 * max_width ** 2 * sum(1 for l in lines[:-1] if _small(l.split()[-1]))
            cost += max_width ** 2 * sum(1 for w in widths[:-1] if w < 0.55 * max_width)
            cost += max(0, k - count) * max_width ** 2  # an extra line only when nothing else works
            if best_cost is None or cost < best_cost:
                best, best_cost = lines, cost
    return best, best_cost


def _draw_text(draw, x, baseline, text, st: Style, fill) -> float:
    """Draw text with its pen at x and return the pen position after it."""
    text = st.prep(text)
    if st.shaped:
        feats = st._feat()
        if st.tracking:
            # each glyph at its kerned pen position plus the tracking, so pairs keep their kerning
            for i, ch in enumerate(text):
                if ch.strip():
                    # pen of glyph i inside one shaped run: kerning to its left neighbour included
                    pen = st.advance(text[:i + 1]) - st.advance(ch) + st.tracking * i
                    draw.text((x + pen, baseline), ch, font=st.font, fill=fill, anchor="ls", features=feats)
            return x + st.width(text)
        draw.text((x, baseline), text, font=st.font, fill=fill, anchor="ls", features=feats)
        return x + st.advance(text)
    if st.tracking:
        for ch in text:
            draw.text((x, baseline), ch, font=st.font, fill=fill, anchor="ls")
            x += st.advance(ch) + st.tracking
        return x
    if st.grid is None:
        draw.text((x, baseline), text, font=st.font, fill=fill, anchor="ls")
        return x + st.advance(text)
    # A scaled style sets each glyph at its pen position on the layout grid, times the scale, so the
    # line keeps its 1x measure and any kerning; the glyph itself is rasterised at the larger size.
    for i, ch in enumerate(text):
        if ch.strip():
            pen = st.advance(text[:i + 1]) - st.advance(ch)
            draw.text((x + pen, baseline), ch, font=st.font, fill=fill, anchor="ls")
    return x + st.advance(text)


def _draw_line(draw, x, baseline, text, st, fill, align="left", stop_fill=None):
    w = st.width(text)
    left = x if align == "left" else (x - w / 2 if align == "center" else x - w)
    if stop_fill is not None and text.endswith("."):
        end = _draw_text(draw, left, baseline, text[:-1], st, fill)
        _draw_text(draw, end, baseline, ".", st, stop_fill)
    else:
        _draw_text(draw, left, baseline, text, st, fill)


@dataclass(frozen=True)
class NightPlan:
    template: str
    voice: str
    gloss_face: str
    colour_on: bool
    device: str
    centred: bool
    placement: Optional[dict] = field(default=None, compare=False)
    setting: str = "standard"  # "large" gives the photograph about one sixth more width (Plate, Sleeve, Entry, Wall)
    lettering: str = "v1"  # "v2": shaped text, readable gloss, one quiet line
    bar_style: Optional[str] = None  # the art director's pick for the page's one-line player: "frame" or "track"; None leaves it to the date


def edition_number(date_iso: str) -> int:
    return (dt.date.fromisoformat(date_iso[:10]) - FIRST_EDITION).days + 1


def device_for(template: str, colour_on: bool, ordinal: int) -> str:
    """The colour device (none, word or rule) for a template on the night with this date ordinal."""
    if not colour_on:
        return "none"
    if template in ON_PHOTO:
        return "word"
    return "word" if (ordinal // 2) % 2 == 0 else "rule"


def plan_night(date_iso: str, history: Sequence[str], photo: Image.Image, *, word: str, gloss: str,
               credit: str, lettering: str = "v1") -> NightPlan:
    """Choose the night's template and treatment. history is most recent first."""
    with use_lettering(lettering) as ctx:
        return replace(_plan_night(date_iso, history, photo, word=word, gloss=gloss, credit=credit),
                       lettering=ctx.name)


def _plan_night(date_iso: str, history: Sequence[str], photo: Image.Image, *, word: str, gloss: str,
                credit: str) -> NightPlan:
    o = dt.date.fromisoformat(date_iso[:10]).toordinal()
    facts = analyse_photo(photo)
    voice = VOICE_CYCLE[o % 4]
    faces = (PAIRS_V2 if _v2() else PAIRS)[voice]
    face = faces[(o // 4) % len(faces)]
    colour_on = facts.colour is not None and o % 2 == 0
    recent = [h for h in history if h in TEMPLATES]
    previous = recent[0] if recent else None
    placements = {t: place_on_photo(photo, t, voice, face, word, gloss, date_iso, credit, facts) for t in ON_PHOTO}
    face_for = {"S1_CAESURA": caesura_face(voice, face)}
    eligible = [t for t in ORDER if t != previous and (t not in ON_PHOTO or placements[t] is not None)]

    def last_use(t: str) -> int:
        return recent.index(t) if t in recent else 10_000

    eligible.sort(key=lambda t: (-last_use(t), ORDER.index(t)))
    # Caesura needs a rare photograph (about two nights a month), so it takes any night that
    # can carry it, unless it ran the night before.
    template = "S1_CAESURA" if "S1_CAESURA" in eligible else eligible[0]
    centred = template == "S1_BLEED" and sum(1 for h in recent if h == template) % 2 == 0
    device = device_for(template, colour_on, o)
    return NightPlan(template, voice, face_for.get(template, face), colour_on, device, centred,
                     placements.get(template))


class _PhotoProbe:
    def __init__(self, photo: Image.Image):
        arr = np.asarray(photo.convert("RGB"), dtype=np.float64)
        self.lum = 0.2126 * _lin(arr[..., 0]) + 0.7152 * _lin(arr[..., 1]) + 0.0722 * _lin(arr[..., 2])
        self.h, self.w = self.lum.shape

    def region(self, x, y, w, h):
        x0, y0 = max(0, int(x - 6)), max(0, int(y - 2))
        x1, y1 = min(self.w, int(np.ceil(x + w + 6))), min(self.h, int(np.ceil(y + h + 2)))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return self.lum[y0:y1, x0:x1]

    def score(self, rects, ink: str):
        worst, max_edge, med = 99.0, 0.0, 0.0
        for (x, y, w, h) in rects:
            reg = self.region(x, y, w, h)
            if reg is None:
                return None
            lo, hi = np.percentile(reg, 2.5), np.percentile(reg, 97.5)
            worst = min(worst, _contrast(1.0, hi) if ink == "w" else _contrast(lo, 0.006))
            hh, ww = (reg.shape[0] - 1) // 2 * 2, (reg.shape[1] - 1) // 2 * 2
            a = reg[0:hh:2, 0:ww:2]
            e = np.abs(a - reg[0:hh:2, 1:ww + 1:2]) + np.abs(a - reg[1:hh + 1:2, 0:ww:2])
            max_edge = max(max_edge, float(e.mean()) if e.size else 0.0)
            med = float(np.median(reg))
        return worst, max_edge, med


def _block_lines(template, voice, face, word, gloss, pos):
    if template == "S1_FRAME":
        wst = fit_word(voice, word, 1000, 0.85 if pos in ("tc", "bc") else 1.0)
        gst = gloss_style(face)
        glines = break_gloss(gloss, gst, 1000)
    else:
        wst = fit_word(voice, word, 600, SK[voice])
        gst, glines = None, []
    gap = 14
    height = wst.line_height + ((gap + gst.line_height * len(glines)) if glines else 0)
    top = 50 if pos[0] == "t" else 800 - 50 - height
    align = {"l": "left", "r": "right", "c": "center"}[pos[1]]
    x = {"left": 58, "right": WIDTH - 58, "center": WIDTH / 2}[align]
    lines = [(word, wst, align, x, top + wst.baseline_in_line())]
    y = top + wst.line_height + gap
    for g in glines:
        lines.append((g, gst, align, x, y + gst.baseline_in_line()))
        y += gst.line_height
    return lines


def _rects(lines):
    out = []
    for text, st, align, x, base in lines:
        w = st.width(text)
        left = x if align == "left" else (x - w / 2 if align == "center" else x - w)
        asc, desc = st.ascent_descent()
        out.append((left, base - asc, w, asc + desc))
    return out


def _subtitle_lines(face, gloss):
    gst = gloss_style(face, 1.12, 1.24)
    glines = break_gloss(gloss, gst, WIDTH - 180)
    top = 800 - 52 - gst.line_height * len(glines)
    return [(g, gst, "center", WIDTH / 2, top + gst.line_height * i + gst.baseline_in_line()) for i, g in enumerate(glines)]


def colophon_text(date_iso: str, credit: str, kind: str) -> list:
    credit = " ".join("".join(ch for ch in str(credit) if ord(ch) < 0x2000).split())
    d = dt.date.fromisoformat(date_iso[:10])
    num = f"No. {edition_number(date_iso)}"
    long = f"{d.day} {MONTHS[d.month - 1]} {d.year}"
    short = f"{d.day:02d}.{d.month:02d}.{d.year}"
    if kind == "two":
        return [f"{num} · {short}", credit]
    if kind == "short":
        return [f"{num} · {short}"]
    if kind == "cred":
        return [credit]
    if kind == "museum":
        return [credit.replace("Photograph by ", ""), num, long]
    return [f"{num} · {long} · {credit}"]


def caesura_face(voice: str, face: str) -> str:
    """Caesura's gloss face: beside the italic word the gloss is the roman, so two italics never meet."""
    return "roman" if voice == "italic" else face


def place_on_photo(photo, template, voice, face, word, gloss, date_iso, credit, facts=None):
    """Where the words go on the photograph, or None when no placement passes the calm test."""
    if template == "S1_CAESURA":
        try:
            from .caesura import place_caesura

            return place_caesura(photo, voice, caesura_face(voice, face), word, gloss)
        except Exception:  # Caesura is tried every night; its failure must not cost the other templates
            import logging

            logging.getLogger(__name__).exception("Caesura placement failed; skipping it tonight")
            return None
    facts = facts or analyse_photo(photo)
    probe = _PhotoProbe(_fit_photo(photo, (WIDTH, 800)))
    if template == "S1_FRAME":
        min_c, max_e, inks = 7.0, 0.009, ("w", "k")
        positions = ["tc", "bc", "tl", "bl", "tr", "br"] if facts.symmetry < 0.05 else ["tl", "bl", "tr", "br"]
    else:
        min_c, max_e, inks, positions = 6.0, 0.011, ("w",), ["tl", "tr"]
    sub = _subtitle_lines(face, gloss) if template == "S1_SUBTITLE" else []
    best = None
    for pos in positions:
        lines = _block_lines(template, voice, face, word, gloss, pos) + sub
        rects = _rects(lines)
        if any(r[0] < 0 or r[0] + r[2] > WIDTH or r[1] < 0 or r[1] + r[3] > 800 for r in rects):
            continue
        for ink in inks:
            s = probe.score(rects, ink)
            if s is None or s[0] < min_c or s[1] > max_e:
                continue
            v = s[0] - s[1] * 120 + (50 if pos in ("tc", "bc") else 0)
            if best is None or v > best["v"] + 0.6:
                best = {"v": v, "pos": pos, "ink": ink, "lines": lines, "rects": rects}
    if best is None:
        return None
    best["colophon"] = []
    best["word_bg"] = float(np.median(probe.region(*best["rects"][0])))
    return best


def _rgba(rgb, alpha: float = 1.0):
    return (int(rgb[0]), int(rgb[1]), int(rgb[2]), int(round(255 * alpha)))


def _composite(base: Image.Image, painter) -> Image.Image:
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    painter(ImageDraw.Draw(overlay))
    out = base.convert("RGBA")
    out.alpha_composite(overlay)
    return out.convert("RGB")


def render_edition_pair(photo, *, word, gloss, date_iso, credit, plan: NightPlan, scale: int = SCALE,
                        captions: bool = True):
    """Light and dark plates for the planned night, WIDTH * scale wide. Layout is on the 1200 px grid.

    captions=False leaves the number, date and credit undrawn; the layout is unchanged (comparison renders).
    """
    facts = analyse_photo(photo)
    with use_lettering(getattr(plan, "lettering", "v1")):
        return tuple(_render(photo, word, gloss, date_iso, credit, plan, facts, th, scale, captions)
                     for th in ("light", "dark"))


def col_fill(plan, theme: str):
    """The small lines' fill: the quiet solid grey in every v2 lettering, v1's ink wash otherwise."""
    if str(getattr(plan, "lettering", "v1")).startswith("v2"):
        return _rgba(COL_INK_V2[theme])
    return _rgba(THEMES[theme]["ink"], COL_ALPHA)


def _builder(template: str):
    return {"S1_PLATE": _layout_plate, "S1_SLEEVE": _layout_sleeve, "S1_BLEED": _layout_bleed,
            "S1_ENTRY": _layout_entry, "S1_WALL": _layout_wall}[template]


def _cap(st: Style) -> float:
    box = st.font.getbbox(st.prep("H"), anchor="ls", features=st._feat()) if st.shaped \
        else st.font.getbbox(st.prep("H"), anchor="ls")
    return float(-box[1])


def _xh(st: Style) -> float:
    box = st.font.getbbox("x", anchor="ls", features=st._feat()) if st.shaped else st.font.getbbox("x", anchor="ls")
    return float(-box[1])


def word_for(voice: str, word: str, limit: float, factor: float, gst: Optional[Style]) -> Style:
    """The fitted word; in v2, a capitals voice that would not out-rank its gloss gives way to the italic."""
    st = fit_word(voice, word, limit, factor)
    if _v2() and gst is not None and st.upper and _cap(st) < WORD_OVER_GLOSS * _xh(gst):
        # capitals that would not out-rank the gloss give way to the system's lower-case voice, if it has one
        lower = next((v for v in VOICES if not voice_style(v).upper), None)
        if lower is not None:
            st = fit_word(lower, word, limit, max(factor, SK[lower]))
    return st


def _scaled_line(text, st: Style, align, x, base, s: int):
    """A line of type moved onto the canvas s times the layout grid, its style rebuilt at that size."""
    return text, st.scaled(s), align, x * s, base * s


def _render(photo, word, gloss, date_iso, credit, plan, facts, theme, s=SCALE, captions=True):
    if plan.template in ON_PHOTO:
        return _render_on_photo(photo, word, gloss, date_iso, credit, plan, facts, s)
    page, ink = THEMES[theme]["page"], THEMES[theme]["ink"]
    page_lum = _rel_lum(page)
    colour = facts.colour if plan.colour_on else None
    word_fill = _towards(colour, page_lum, 4.5) if (colour and plan.device == "word") else ink
    stop_fill = _towards(colour, page_lum, 3.0) if colour else ink
    rule_fill = _towards(colour, page_lum, 3.0) if (colour and plan.device == "rule") else None
    builder = {"S1_PLATE": _layout_plate, "S1_SLEEVE": _layout_sleeve, "S1_BLEED": _layout_bleed,
               "S1_ENTRY": _layout_entry, "S1_WALL": _layout_wall}[plan.template]
    ops, height, (px, py, pw, ph) = builder(plan, word, gloss, date_iso, credit)
    size = (WIDTH * s, int(round(height)) * s)
    texts = _checked_texts(ops, size, s, plan.template)
    canvas = Image.new("RGB", size, page)
    canvas.paste(_fit_photo(photo, (pw * s, ph * s)), (int(px) * s, int(py) * s))

    def paint(draw):
        if rule_fill is not None:
            for op in ops:
                if op[0] == "rule":
                    x0, y0 = op[1] * s, op[2] * s
                    draw.rectangle([x0, y0, x0 + 47 * s - 1, y0 + 5 * s - 1], fill=_rgba(rule_fill))
        for role, text, st, align, x, base in texts:
            if role == "col" and not captions:
                continue
            fill = {"word": _rgba(word_fill), "gloss": _rgba(ink), "col": col_fill(plan, theme)}[role]
            _draw_line(draw, x, base, text, st, fill, align, _rgba(stop_fill) if role == "gloss" else None)

    return _composite(canvas, paint)


def _checked_texts(ops, size, s: int, template: str) -> list:
    """The plate's lines of type on a canvas s times the grid; raises when any leaves the plate."""
    texts = [(op[1],) + _scaled_line(*op[2:], s) for op in ops if op[0] == "text"]
    for _role, text, st, align, x, base in texts:
        w = st.width(text)
        left = x if align == "left" else (x - w / 2 if align == "center" else x - w)
        asc, desc = st.ascent_descent()
        if left < 0 or left + w > size[0] or base - asc < 0 or base + desc > size[1]:
            raise ValueError("text leaves the plate: " + template)
    return texts


def layout_lines(plan: NightPlan, word: str, gloss: str, date_iso: str, credit: str) -> list:
    """(role, text, width) for each line of type, in order: the word, then the gloss lines, then captions."""
    if plan.template in ON_PHOTO:
        if plan.placement is None:
            raise ValueError("no placement")
        lines = list(plan.placement["lines"])
        return [("word" if i == 0 else "gloss", t, st.width(t)) for i, (t, st, _a, _x, _b) in enumerate(lines)]
    builder = {"S1_PLATE": _layout_plate, "S1_SLEEVE": _layout_sleeve, "S1_BLEED": _layout_bleed,
               "S1_ENTRY": _layout_entry, "S1_WALL": _layout_wall}[plan.template]
    ops, _height, _box = builder(plan, word, gloss, date_iso, credit)
    return [(op[1], op[2], op[3].width(op[2])) for op in ops if op[0] == "text"]


def plan_fits(plan: NightPlan, word: str, gloss: str, date_iso: str, credit: str) -> bool:
    """True when an off-photo plan's type stays on its plate (the bounds check, without drawing)."""
    if plan.template in ON_PHOTO:
        return plan.placement is not None
    builder = {"S1_PLATE": _layout_plate, "S1_SLEEVE": _layout_sleeve, "S1_BLEED": _layout_bleed,
               "S1_ENTRY": _layout_entry, "S1_WALL": _layout_wall}[plan.template]
    try:
        ops, height, _box = builder(plan, word, gloss, date_iso, credit)
        texts = _checked_texts(ops, (WIDTH, int(round(height))), 1, plan.template)
    except ValueError:
        return False
    for _role, text, st, align, x, _base in texts:
        w = st.width(text)
        left = x if align == "left" else (x - w / 2 if align == "center" else x - w)
        if left < PLATE_MARGIN or left + w > WIDTH - PLATE_MARGIN:
            return False
    if _v2():
        word_st = next((st for role, _t, st, *_r in texts if role == "word"), None)
        gloss_st = next((st for role, _t, st, *_r in texts if role == "gloss"), None)
        if word_st is not None and gloss_st is not None and _cap(word_st) < WORD_OVER_GLOSS * _xh(gloss_st):
            return False  # the word must out-rank its gloss
    return True


def word_takes_colour(st: Style) -> bool:
    """Thin Cormorant capitals fade in colour on a photograph (art review, 28 Nov): keep them in ink."""
    return not (st.key == "corm" and st.upper)


def _photo_inks(plan, pl, facts):
    """The ink, the word's fill and the stops' fill (RGB) for an on-photo plate."""
    ink = PHOTO_INK[pl["ink"]]
    colour = facts.colour if plan.colour_on else None
    if colour and not word_takes_colour(pl["lines"][0][1]):
        colour = None
    word_fill = _towards(colour, pl["word_bg"], 7.0) if colour else ink
    stop_fill = _towards(colour, pl.get("stop_bg", pl["word_bg"]), 3.0) if colour else ink
    return ink, word_fill, stop_fill


def _render_on_photo(photo, word, gloss, date_iso, credit, plan, facts, s=SCALE):
    pl = plan.placement or place_on_photo(photo, plan.template, plan.voice, plan.gloss_face, word, gloss,
                                          date_iso, credit, facts)
    if pl is None:
        raise ValueError("no calm placement for an on-photo template")
    base = _fit_photo(photo, (WIDTH * s, 800 * s))
    ink, word_fill, stop_fill = _photo_inks(plan, pl, facts)

    def paint(draw):
        for i, line in enumerate(pl["lines"]):
            text, st, align, x, b = _scaled_line(*line, s)
            if i == 0:
                _draw_line(draw, x, b, text, st, _rgba(word_fill), align)
            else:
                _draw_line(draw, x, b, text, st, _rgba(ink), align, _rgba(stop_fill))
        for line in pl["colophon"]:
            text, st, align, x, b = _scaled_line(*line, s)
            _draw_line(draw, x, b, text, st, _rgba(ink, COL_ALPHA), align)

    return _composite(base, paint)


def _txt(role, text, st, align, x, base):
    return ("text", role, text, st, align, x, base)


def _layout_plate(plan, word, gloss, date_iso, credit):
    ops, cx, y = [], WIDTH / 2, 72
    pw = 1080 if plan.setting == "large" else 936
    ph = pw * 2 // 3
    photo_box = ((WIDTH - pw) // 2, y, pw, ph)
    y += ph + 38
    wst = word_for(plan.voice, word, pw, 1.0, gloss_style(plan.gloss_face))
    ops.append(_txt("word", word, wst, "center", cx, y + wst.baseline_in_line()))
    y += wst.line_height
    if plan.device == "rule":
        y += 24
        ops.append(("rule", cx - 23, y))
        y += 26
    else:
        y += 16 if _v2() else 28  # v2: the word and its gloss bind as a pair
    gst = gloss_style(plan.gloss_face)
    for g in break_gloss(gloss, gst, pw):
        ops.append(_txt("gloss", g, gst, "center", cx, y + gst.baseline_in_line()))
        y += gst.line_height
    return ops, y + 88, photo_box


def _layout_sleeve(plan, word, gloss, date_iso, credit):
    large = plan.setting == "large"
    left = 60 if large else 132
    ops, right, y = [], WIDTH - left, 72
    if plan.device == "rule":
        ops.append(("rule", left, y))
        y += 24
    wst = word_for(plan.voice, word, 640, 1.0, gloss_style(plan.gloss_face))
    base = y + wst.baseline_in_line()
    ops.append(_txt("word", word, wst, "left", left, base))
    cst = col_style()
    # v2: the date alone at the top right on the word's baseline; the name alone at the foot (apart, quiet)
    top_text = date_line(date_iso) if _v2() else colophon_text(date_iso, credit, "short")[0]
    ops.append(_txt("col", top_text, cst, "right", right, base))
    y += wst.line_height + 30
    pw = right - left
    ph = pw * 2 // 3
    photo_box = (left, y, pw, ph)
    y += ph + 28
    gst = gloss_style(plan.gloss_face)
    first = y + gst.baseline_in_line()
    credit_text = name_line(date_iso, credit) if _v2() else colophon_text(date_iso, credit, "cred")[0]
    beside = min(640, right - cst.width(credit_text) - left - 64)
    glines = break_gloss(gloss, gst, beside) if beside >= 420 else None
    credit_beside = glines is not None and len(glines) <= 2
    if credit_beside and credit_text:
        ops.append(_txt("col", credit_text, cst, "right", right, first))
    else:
        # The credit cannot sit beside a balanced gloss: give the gloss the full measure and
        # set the credit on its own line beneath, flush with the photograph's right edge.
        glines = break_gloss(gloss, gst, 640)
        if len(glines) > 2:
            raise ValueError("gloss needs more than two lines on the Sleeve plate")
    for g in glines:
        ops.append(_txt("gloss", g, gst, "left", left, y + gst.baseline_in_line()))
        y += gst.line_height
    if not credit_beside and credit_text:
        y += 10
        ops.append(_txt("col", credit_text, cst, "right", right, y + cst.baseline_in_line()))
        y += cst.line_height
    return ops, y + 84, photo_box


def _layout_bleed(plan, word, gloss, date_iso, credit):
    ops, y = [], 800
    photo_box = (0, 0, WIDTH, 800)
    if plan.device == "rule":
        # v2: the rule sits in the band, clear of the photograph's edge
        ops.append(("rule", (WIDTH / 2 - 23) if plan.centred else 58, y + 14 if _v2() else y))
    y += 30
    gst = gloss_style(plan.gloss_face)
    if plan.centred:
        wst = word_for(plan.voice, word, 1084, voice_factor(SK, plan.voice), gst)
        ops.append(_txt("word", word, wst, "center", WIDTH / 2, y + wst.baseline_in_line()))
        y += wst.line_height + 12
        for g in break_gloss(gloss, gst, 1084):
            ops.append(_txt("gloss", g, gst, "center", WIDTH / 2, y + gst.baseline_in_line()))
            y += gst.line_height
    else:
        wst = word_for(plan.voice, word, 520, voice_factor(SK, plan.voice), gst)
        glines = break_gloss(gloss, gst, 1084 - wst.width(word) - 56)
        ops.append(_txt("word", word, wst, "left", 58, y + wst.baseline_in_line()))
        gy = y + wst.baseline_in_line() - gst.baseline_in_line()
        for g in glines:
            ops.append(_txt("gloss", g, gst, "right", WIDTH - 58, gy + gst.baseline_in_line()))
            gy += gst.line_height
        y = max(y + wst.line_height, gy)
    return ops, y + 52, photo_box


def _layout_entry(plan, word, gloss, date_iso, credit):
    width = 952 if plan.setting == "large" else 816
    ops, left, y = [], (WIDTH - width) // 2, 76
    ph = round(width * 2 / 3)
    photo_box = (left, y, width, ph)
    y += ph
    if plan.device == "rule" and not _v2():  # v2: no accent rule on Entry (it read as a macron)
        y += 34
        ops.append(("rule", left, y))
        y += 22
    else:
        y += 38
    gst = gloss_style(plan.gloss_face, lh=1.36)
    wst = word_for(plan.voice, word, 560, voice_factor(EK, plan.voice), gst)
    indent, gap = 1.1 * gst.size, 0.6 * gst.size
    words = gloss.split()
    head_w = wst.width(word) + gap
    best_i, best_cost = None, None
    for i in range(-1, len(words) - 1):
        if 0 <= i < 2 or (i >= 0 and _small(words[i])):
            continue
        l1 = head_w + gst.width(" ".join(words[: i + 1])) if i >= 0 else head_w - gap
        l2 = gst.width(" ".join(words[i + 1:]))
        if l1 > width or l2 > width - indent:
            continue
        cost = abs(l1 - (l2 + indent)) + (60 if i == -1 else 0)
        if best_cost is None or cost < best_cost:
            best_i, best_cost = i, cost
    line_h = max(gst.line_height, wst.line_height * 0.9)
    base = y + gst.baseline_in_line()
    ops.append(_txt("word", word, wst, "left", left, base))
    if best_i is None:
        first, rest = [], wrap_greedy(gloss, gst, width - indent)
    else:
        first, rest = (words[: best_i + 1] if best_i >= 0 else []), [" ".join(words[best_i + 1:])]
    if first:
        ops.append(_txt("gloss", " ".join(first), gst, "left", left + head_w, base))
    for r in rest:
        base += line_h
        ops.append(_txt("gloss", r, gst, "left", left + indent, base))
    y = base + (gst.line_height - gst.baseline_in_line()) + 18
    cst = col_style()
    if _v2():
        # apart: the date as a folio above the photograph's right edge, the name closing the entry
        ops.append(_txt("col", date_line(date_iso), cst, "right", left + width, 76 - 16))
        name = name_line(date_iso, credit)
        lines = [name] if name else []
    else:
        lines = colophon_text(date_iso, credit, "two")
    for c in lines:
        ops.append(_txt("col", c, cst, "right", left + width, y + cst.baseline_in_line()))
        y += cst.line_height
    return ops, y + 84, photo_box


def _layout_wall(plan, word, gloss, date_iso, credit):
    ops = []
    if plan.setting == "large":
        pw, ph, px, py = 858, 572, 48, 96
    elif _v2():
        # a little less photograph gives the label a 360 px measure, so the gloss keeps whole lines
        pw, ph, px, py = 648, 432, 96, 110
    else:
        pw, ph, px, py = 735, 490, 96, 110
    x = px + pw + (30 if plan.setting == "large" else (48 if _v2() else 41))
    width = (WIDTH - PLATE_MARGIN) - x
    foot = py + ph
    photo_box = (px, py, pw, ph)
    if _v2():
        fs = _fontset()
        # one x-height (WALL_GLOSS_XH, inherited from the earlier Caslon Text gloss) whatever the system's gloss face
        probe = gloss_style(plan.gloss_face)
        gst = gloss_style(plan.gloss_face, WALL_GLOSS_XH / (_xh(probe) / probe.size) / probe.size, 1.30)
        wst = word_for(plan.voice, word, width, voice_factor({"italic": 0.70, "wide": 0.9, "condensed": 0.9}, plan.voice), gst)
    else:
        gst = gloss_style(plan.gloss_face, 33 / GLOSS_SPEC[plan.gloss_face][2], 1.32)
        wst = word_for(plan.voice, word, width, 0.6, gst)
    glines = wrap_greedy(gloss, gst, width)
    cst = col_style(26 / 23, 0.09)
    tag = None
    if _v2():
        # David, 28 Nov: the label side read as cluttered; the date sits above the photograph and the
        # photographer below it, both flush with its right edge, so the label holds only word and gloss
        ops.append(_txt("col", date_line(date_iso), cst, "right", px + pw, py - 16))
        name = name_line(date_iso, credit)
        if name:
            ops.append(_txt("col", name, cst, "right", px + pw, py + ph + 16 + cst.baseline_in_line()))
        clines = []
    else:
        clines = colophon_text(date_iso, credit, "museum")
    height = wst.line_height + 12 + gst.line_height * len(glines) + (18 + cst.line_height * len(clines) if clines else 0)
    if plan.device == "rule":
        height += 20
    y = foot - height
    if tag:
        ops.append(_txt("col", tag, cst, "left", x, y + cst.baseline_in_line()))
        y += cst.line_height + 10
    ops.append(_txt("word", word, wst, "left", x, y + wst.baseline_in_line()))
    y += wst.line_height + 12
    if plan.device == "rule":
        ops.append(("rule", x, y))
        y += 20
    for g in glines:
        ops.append(_txt("gloss", g, gst, "left", x, y + gst.baseline_in_line()))
        y += gst.line_height
    y += 18
    for c in clines:
        ops.append(_txt("col", c, cst, "left", x, y + cst.baseline_in_line()))
        y += cst.line_height
    return ops, py + ph + py, photo_box
