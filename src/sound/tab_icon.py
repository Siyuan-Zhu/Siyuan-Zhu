"""The icon of a night: one subject of its photograph. A circle in the browser's tab, a square on a home screen and in the music controls, where the
system rounds the corners itself.

Whoever picks the night's page also decides the finish, from the photograph, the template and the composition: "color" is the photograph's own colours,
"ink" is two tones, the ground and the ink of the page. Nothing here chooses one. A whole photograph is mud at 16 pixels, so the circle holds one thing,
cut close, with its tones spread from dark to light. The squares are seen larger, beside the title of the piece, and are cut wider. The subject that was named is tried first, then what
is known of the photograph. When nothing reads at 16 pixels, or nobody decided, the page keeps the site's own sign.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
import io

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from src.sound.artwork import hexrgb
from src.sound.space import Box, PhotoFacts

FINISHES = ("color", "ink")
ROUND, SQUARE = (32, 64), (180, 512)
# The side of a cut: this much of the subject's longer side, and at least this share of the photograph's height, or a lamp is only a white spot.
CLOSE, WIDE = (1.25, 0.36), (1.6, 0.6)
NAMED = (1.12, 0.0)  # a box that somebody named for the icon is its frame already
EVERYTHING = 0.9  # a box of this much of the photograph's width and height names no subject
PALE = (0.8, 0.3)  # with more than this share of the picture brighter than this, the middle tones go down, so that a white pot keeps its shape
DIM = 0.25  # below this mean the middle tones are lifted, so that a door in a dark hall still has its hall
# How well a circle reads at 16 pixels: the spread of its tones, squared, over the step from one pixel to the next. Of 15 past nights that were looked at,
# the cranes of 9 December, which nobody could read, have 32 in colour and 30 in ink, and the others 43 to 127.
READS = 40
LUMA = np.array((0.2126, 0.7152, 0.0722))
SAME = 8  # of 255: how far a picture that was only packed again may lie from ours on average. WebP at quality 30 gives 5 at most, another icon 19 or more


@dataclass(frozen=True)
class Icon:
    """What somebody decided for the night's icon: the finish, and the box to show, when they named one."""

    finish: str
    of: Box | None = None


def read_icon(given: object) -> Icon:
    """The "icon" of a choice file. ValueError when it is not right."""
    if not isinstance(given, dict) or not {"finish"} <= set(given) <= {"finish", "of"} or given["finish"] not in FINISHES:
        raise ValueError("an icon has a finish, color or ink, and may have an of")
    if (of := given.get("of")) is not None:
        PhotoFacts(keep=(of := tuple(of),))   # it refuses a box that is no share of the photograph
    return Icon(given["finish"], of)


def subjects(icon: Icon, facts: PhotoFacts | None) -> Iterator[tuple[Box, tuple[float, float]]]:
    """What the circle may show and how close it is cut, the best first: what was named for it, the light that follows the piece, what matters most, and
    the middle of the photograph."""
    if icon.of:
        yield icon.of, NAMED
    if facts:
        if getattr(facts.moves, "kind", None) == "light":
            yield facts.moves.box, CLOSE
        for box in (*facts.heart, *facts.keep):
            if box[2] - box[0] < EVERYTHING or box[3] - box[1] < EVERYTHING:
                yield box, CLOSE
    yield (1 / 3, 1 / 4, 2 / 3, 3 / 4), CLOSE


def cut(size: tuple[int, int], box: Box, room: float, least: float) -> tuple[float, float, float, float]:
    """The square round the box, inside the photograph, in its pixels."""
    wide, high = size
    left, top, right, bottom = box[0] * wide, box[1] * high, box[2] * wide, box[3] * high
    side = min(wide, high, max(ROUND[-1], least * high, room * max(right - left, bottom - top)))
    x = min(max((left + right - side) / 2, 0), wide - side)
    y = min(max((top + bottom - side) / 2, 0), high - side)
    return x, y, x + side, y + side


def _share(image: Image.Image) -> tuple[np.ndarray, np.ndarray]:
    """The grey of each pixel, and its place from the darkest (0) to the brightest (1) of the picture, a little steeper in the middle."""
    grey = np.asarray(image, float) @ LUMA
    darkest, brightest = np.percentile(grey, 2), np.percentile(grey, 99.5)
    share = np.clip((grey - darkest) / max(brightest - darkest, 60), 0, 1)
    if share.mean() < DIM:
        share = share**0.8
    elif (share > PALE[0]).mean() > PALE[1]:
        share = share**1.3
    return grey, (share + share * share * (3 - 2 * share)) / 2


def _in_color(image: Image.Image) -> Image.Image:
    grey, share = _share(image)
    lit = np.asarray(image, float) * ((12 + 230 * share) / np.maximum(grey, 6))[..., None]
    return Image.fromarray(np.clip(lit, 0, 255).round().astype(np.uint8))


def _in_ink(image: Image.Image, inks: tuple[str, str]) -> Image.Image:
    dark, light = sorted((hexrgb(each) for each in inks), key=lambda each: float(each @ LUMA))
    return Image.fromarray((dark + (light - dark) * _share(image)[1][..., None]).round().astype(np.uint8))


def reads(image: Image.Image) -> float:
    grey = np.asarray(image.resize((16, 16), Image.Resampling.LANCZOS), float) @ LUMA
    y, x = np.mgrid[:16, :16] - 7.5
    spread = grey[x * x + y * y <= 64].std()
    step = np.abs(np.diff(grey, axis=0)).mean() + np.abs(np.diff(grey, axis=1)).mean()
    return float(spread * spread / step) if step else 0.0


def _circle(image: Image.Image) -> Image.Image:
    side = image.width * 8
    mask = Image.new("L", (side, side))
    ImageDraw.Draw(mask).ellipse((0, 0, side - 1, side - 1), fill=255)
    image = image.convert("RGBA")
    image.putalpha(mask.resize(image.size, Image.Resampling.LANCZOS))
    return image


def _file(image: Image.Image, kind: str, **how: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, kind, **how)
    return buffer.getvalue()


def icons(photograph: bytes, icon: Icon, facts: PhotoFacts | None, inks: tuple[str, str]) -> dict[int, bytes]:
    """The files by size, or none when no subject reads: PNG, and WebP for the largest, which only the music controls ask for. inks are the ground and
    the ink of the page."""
    with Image.open(io.BytesIO(photograph)) as opened:
        image = opened.convert("RGB")

    def square(box: Box, how: tuple[float, float], side: int) -> Image.Image:
        return image.resize((side, side), Image.Resampling.LANCZOS, box=cut(image.size, box, *how))

    def small(box: Box, how: tuple[float, float], side: int) -> Image.Image:
        made = square(box, how, side)
        made = _in_color(made) if icon.finish == "color" else _in_ink(made, inks)
        return made.filter(ImageFilter.UnsharpMask(radius=0.7, percent=60, threshold=0))

    shown = next((subject for subject in subjects(icon, facts) if reads(small(*subject, 64)) >= READS), None)
    if shown is None:
        return {}
    # The squares in colour are the photograph as it is.
    large = {side: square(shown[0], WIDE, side) for side in SQUARE}
    if icon.finish == "ink":
        large = {side: _in_ink(image, inks) for side, image in large.items()}
    home, player = SQUARE
    return {**{side: _file(_circle(small(*shown, side)), "PNG", optimize=True) for side in ROUND},
            home: _file(large[home], "PNG", optimize=True), player: _file(large[player], "WEBP", quality=82)}


def same_picture(ours: bytes, given: bytes) -> bool:
    """Whether given shows our icon: a picture of the same size with nearly the same pixels, whatever it is packed as."""
    def pixels(packed: bytes) -> np.ndarray:
        with Image.open(io.BytesIO(packed), formats=("PNG", "WEBP", "JPEG")) as opened:
            made = np.asarray(opened.convert("RGBA"), float)
        return np.concatenate((made[..., :3] * made[..., 3:] / 255, made[..., 3:]), axis=2)  # what lies under a clear corner doesn't count
    try:
        mine, theirs = pixels(ours), pixels(given)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):  # no picture, or a broken one
        return False
    return mine.shape == theirs.shape and bool(np.abs(mine - theirs).mean() <= SAME)
