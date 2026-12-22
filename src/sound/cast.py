"""The light that a photograph throws on the page under it, for the page "light" (space.py): one small picture for each night.

Under the photograph the light lies as on a floor. The lowest row falls nearest; each higher row falls further away, wider and more
spread, and fades before it could stand there as a patch of its own. Round the photograph is a faint glow. All of it stays so dark that
the word and the night's ink can be read on its brightest place. The quieter inks stand below it, and in it space.css gives them the ink.
"""

from __future__ import annotations

import io
from typing import Mapping

import numpy as np
from PIL import Image

from src.sound.edition import TEXT_CONTRAST

# Everything is counted in widths of the photograph, which is ACROSS units wide here. space.css lays the picture out with the same shares.
ACROSS = 160
SIDE, OVER, UNDER = 1.0, 0.35, 0.85
SCALE = 3  # pixels for each unit
BRIGHTEST = 0.06
MAX_BYTES = 20_000
# At least half of the photograph is darker than this luminance, a gray of #595959. On a paler one the light is an even gray floor.
DARK_HALF = 0.1
_LUMINANCE = np.array([0.2126, 0.7152, 0.0722])


def _linear(colour: np.ndarray) -> np.ndarray:
    share = np.asarray(colour, float) / 255
    return np.where(share <= 0.04045, share / 12.92, ((share + 0.055) / 1.055) ** 2.4)


def _encoded(light: np.ndarray) -> np.ndarray:
    light = np.clip(light, 0, 1)
    return np.where(light <= 0.0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - 0.055) * 255


def _of(colour: str) -> np.ndarray:
    return _linear(np.array([int(colour[start:start + 2], 16) for start in (1, 3, 5)]))


def _smooth(share: np.ndarray) -> np.ndarray:
    share = np.clip(share, 0, 1)
    return share * share * (3 - 2 * share)


def _blurred(values: np.ndarray, sigma: float, axis: int) -> np.ndarray:
    reach = int(3 * sigma) + 1
    kernel = np.exp(-np.arange(-reach, reach + 1) ** 2 / (2 * sigma**2))
    padding = [(0, 0)] * values.ndim
    padding[axis] = (reach, reach)
    return np.apply_along_axis(np.convolve, axis, np.pad(values, padding), kernel / kernel.sum(), "valid")


def brightest(colours: Mapping[str, object]) -> float:
    """The most light, as a luminance, on which the word and the ink can be read; a little less than the rule allows, because
    the grain and the browser's scaling lift single places."""
    inks = [str(colours[name]) for name in ("ink", "word") if colours.get(name)]
    faintest = min(float(_of(ink) @ _LUMINANCE) for ink in inks)
    return min(BRIGHTEST, (faintest + 0.05) / (TEXT_CONTRAST + 0.25) - 0.05)


def _floor(thrown: np.ndarray, below: int) -> np.ndarray:
    """The light on the floor, row by row away from the photograph's lower edge."""
    high, wide, _ = thrown.shape
    across, rows, floor = np.arange(wide), np.arange(high), np.zeros((below, wide, 3))
    for down in range(below):
        away = down / ACROSS
        fades = np.exp(-away / 0.5) * (1 - np.exp(-(away + 0.004) / 0.02)) * _smooth((0.45 - away) / 0.20)
        if fades <= 0:
            continue
        mixes = 1.2 + 20 * away  # rows of the photograph that fall together here
        falls = np.exp(-((rows - (high - 1 - down * 1.12)) / mixes) ** 2 / 2) / (mixes * np.sqrt(2 * np.pi))
        line = np.tensordot(falls, thrown, 1)
        source = (across - wide / 2) / (1 + 0.42 * away) + wide / 2  # the light widens
        line = np.stack([np.interp(source, across, line[:, channel]) for channel in range(3)], 1)
        floor[down] = _blurred(line, 1 + 22 * away, 0) * fades
    return floor


def _small(photograph: bytes) -> np.ndarray:
    """The photograph's light, ACROSS wide. ValueError when it cannot be read."""
    try:
        with Image.open(io.BytesIO(photograph)) as opened:
            high = max(1, round(ACROSS * opened.height / opened.width))
            return _linear(np.asarray(opened.convert("RGB").resize((ACROSS, high), Image.Resampling.LANCZOS)))
    except (OSError, ValueError, Image.DecompressionBombError) as fault:
        raise ValueError("the photograph cannot be read") from fault


def is_night(photograph: bytes) -> bool:
    """Whether the photograph is mostly dark, so that what is bright in it throws a light of its own shape."""
    return bool(np.median(_small(photograph) @ _LUMINANCE) < DARK_HALF)


def _packed(field: np.ndarray) -> bytes:
    """The finished light as a WebP file, SCALE times as large, with a grain that keeps the dark tones from showing bands."""
    size = (field.shape[1] * SCALE, field.shape[0] * SCALE)
    large = np.stack([np.asarray(Image.fromarray(field[..., channel].astype("f")).resize(size, Image.Resampling.BICUBIC)) for channel in range(3)], -1)
    chance = np.random.default_rng(7)  # always the same grain, so that a rebuilt page has the same file
    grain = chance.random(large.shape[:2]) - chance.random(large.shape[:2])
    kept = io.BytesIO()
    Image.fromarray(np.clip(np.round(_encoded(large) + grain[..., None] * 0.75), 0, 255).astype("uint8")).save(kept, "WEBP", quality=88, method=6)
    return kept.getvalue()


def cast(photograph: bytes, colours: Mapping[str, object]) -> bytes:
    """The picture of the light (WebP) of one photograph on the ground of these colours. ValueError when it cannot be made or is too big."""
    light = _small(photograph)
    high = len(light)
    bright = light @ _LUMINANCE
    light = light * np.clip(bright / max(np.percentile(bright, 97), 0.05), 0.02, 1)[..., None] ** 0.7  # what is bright throws more
    light = light / max((light @ _LUMINANCE).mean(), 0.004)

    side, over, under = (round(share * ACROSS) for share in (SIDE, OVER, UNDER))
    wide = ACROSS + 2 * side
    plate = np.zeros((over + high + under, wide, 3))
    plate[over:over + high, side:side + ACROSS] = light
    field = 0.10 * _blurred(_blurred(plate, 17, 0), 17, 1)
    field[over + high:] += _floor(plate[over:over + high], under)

    ground = _of(str(colours["bg"]))
    strength = field @ _LUMINANCE
    room = max(0.0, brightest(colours) - float(ground @ _LUMINANCE))
    hue = np.minimum(field / np.maximum(strength, 1e-6)[..., None], 4)
    shown = hue * (room * (1 - np.exp(-1.05 * strength)))[..., None]  # a soft shoulder: no place is lit past the room there is
    down, across = np.arange(len(field))[:, None], np.arange(wide)[None]
    edge = np.minimum(np.minimum(across, across[:, ::-1]) / 60, np.minimum(down / 30, down[::-1] / 60))
    packed = _packed(ground + shown * _smooth(edge)[..., None])
    if len(packed) > MAX_BYTES:
        raise ValueError(f"the picture of the light is too big ({len(packed)} bytes)")
    return packed
