"""The listening page's colours, taken from the night's photograph.

Method of the page prototype, applied to the photograph itself: the ground is the photograph's strongest lit hue
at a low chroma, each text colour is the lightest (or darkest) step of its hue that reads on both grounds. The
test is made on the colours as they are written (rounded to #rrggbb), so the page's own check cannot disagree.
"""

from __future__ import annotations

import numpy as np

from .edition_look import _contrast, _rel_lum

TEXT_CONTRAST = 4.5
NEUTRAL_CHROMA = 0.02  # a photograph with less chroma than this gives neutral grounds
STEPS = 160

_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005]])
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099],
                [0.0259040371, 0.7827717662, -0.8086757660]])
_IM1, _IM2 = np.linalg.inv(_M1), np.linalg.inv(_M2)
# per theme: ground and playing-ground lightness, their chroma, the ink's lightness
_THEMES = {"dark": (0.172, 0.118, 0.018, 0.925), "light": (0.962, 0.908, 0.014, 0.235)}


def _to_lab(rgb) -> np.ndarray:
    c = np.asarray(rgb, float) / 255
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return np.cbrt(lin @ _M1.T) @ _M2.T


def _to_rgb(lab) -> tuple[int, int, int]:
    lin = np.clip((np.asarray(lab, float) @ _IM2.T) ** 3 @ _IM1.T, 0, 1)
    c = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055) * 255
    return tuple(int(round(v)) for v in np.clip(c, 0, 255))


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % rgb


def _on_both(rgb, grounds) -> float:
    return min(_contrast(_rel_lum(rgb), _rel_lum(g)) for g in grounds)


def _hue(photo) -> np.ndarray:
    """The photograph's strongest lit hue (a, b in OKLab): the fullest of 24 hue bins, weighted by chroma squared."""
    pixels = np.asarray(photo.convert("RGB").resize((240, 160)), float).reshape(-1, 3)
    lab = _to_lab(pixels)
    chroma = np.hypot(lab[:, 1], lab[:, 2])
    lit = (lab[:, 0] > 0.3) & (lab[:, 0] < 0.93) & (chroma > 0.03)
    if lit.sum() >= 40:
        hue = np.arctan2(lab[lit, 2], lab[lit, 1])
        bins = ((hue + np.pi) / (2 * np.pi) * 24).astype(int) % 24
        best = int(np.argmax(np.bincount(bins, weights=chroma[lit] ** 2, minlength=24)))
        return lab[lit][bins == best][:, 1:].mean(0)
    return lab[chroma >= np.quantile(chroma, 0.9)][:, 1:].mean(0)


def _fit(ab, grounds, target: float, start: float, dark: bool) -> tuple[int, int, int]:
    """This hue and chroma at the first lightness, moving away from the grounds, that holds the target as written."""
    for lightness in np.linspace(start, 0.985 if dark else 0.04, STEPS):
        rgb = _to_rgb([lightness, ab[0], ab[1]])
        if _on_both(rgb, grounds) >= target:
            return rgb
    raise ValueError("no colour of this hue reads on the grounds")


def page_colours(photo, word_colour) -> dict:
    """Light and dark colours for the page of a night: bg, bg_play, ink, quiet, accent and word (None without one)."""
    ab = _hue(photo)
    chroma = float(np.hypot(*ab))
    # a neutral photograph has no hue: its unit direction is zero, so every colour is grey
    unit = ab / chroma if chroma >= NEUTRAL_CHROMA else np.zeros(2)
    word = _to_lab(word_colour) if word_colour is not None else None
    out = {}
    for theme, (ground_l, play_l, ground_c, ink_l) in _THEMES.items():
        dark = theme == "dark"
        grounds = tuple(_to_rgb([lightness, *(unit * c)]) for lightness, c in ((ground_l, ground_c), (play_l, ground_c * 0.9)))
        out[theme] = {
            "bg": _hex(grounds[0]), "bg_play": _hex(grounds[1]),
            "ink": _hex(_fit(unit * 0.008, grounds, TEXT_CONTRAST, ink_l, dark)),
            "quiet": _hex(_fit(unit * 0.016, grounds, TEXT_CONTRAST + 0.1, 0.62, dark)),
            "accent": _hex(_fit(unit * min(chroma, 0.105), grounds, TEXT_CONTRAST, 0.62, dark)),
            "word": None if word is None else _hex(_fit(word[1:], grounds, TEXT_CONTRAST, float(word[0]), dark)),
        }
    return out
