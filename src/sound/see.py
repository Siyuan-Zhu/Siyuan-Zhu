"""The facts of a night's photograph, made from the picture alone (facts_of) or by one call of the model (facts_by_model): where the subject is, and what must be seen whole.

Local and free: numpy and Pillow, no model, no network. facts_of gives None when it is not sure (nothing stands out, several subjects
stand out equally, or the subject is most of the picture). None is always safe: compose then offers only the whole photograph and the drawn
layouts. A box is allowed to be larger than the subject and never smaller: a box too large only makes a space refuse, a box too small can
cut a face.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np
from PIL import Image, UnidentifiedImageError

from src.sound.space import Box, PhotoFacts, tones
from src.zeitgeist.spend_guard import NEON_MODEL, SpendBlocked

METHODS = ("residual", "blobs")
# The method that facts_of uses; None until a method has passed the rule of the eval. Then facts_of is always None.
CHOSEN: str | None = None
SIDE = 96
# Where a subject's mass starts, as a share of the strongest place, and how strong a second subject may be before we are not sure.
START, EQUAL, ALSO = 0.5, 0.6, 0.25
# The least that a picture must vary (0 to 1 of the map's own range after smoothing), the most of the picture a box may be, and the margin.
LEAST_VARIATION, MOST_AREA, MARGIN = 0.02, 0.6, 0.04
# A picture whose greys vary less than this (of 1) has nothing in it.
FLAT = 0.02


def _small(picture: Image.Image) -> np.ndarray:
    picture = picture.convert("RGB")
    scale = SIDE / max(picture.size)
    size = (max(8, round(picture.width * scale)), max(8, round(picture.height * scale)))
    return np.asarray(picture.resize(size, Image.BILINEAR), dtype=float) / 255


def _blur(grid: np.ndarray, sigma: float) -> np.ndarray:
    radius = max(1, int(3 * sigma))
    kernel = np.exp(-0.5 * (np.arange(-radius, radius + 1) / sigma) ** 2)
    kernel /= kernel.sum()
    padded = np.pad(grid, radius, mode="edge")
    padded = np.apply_along_axis(lambda row: np.convolve(row, kernel, "valid"), 1, padded)
    return np.apply_along_axis(lambda column: np.convolve(column, kernel, "valid"), 0, padded)[: grid.shape[0], : grid.shape[1]]


def _unit(grid: np.ndarray) -> np.ndarray:
    low, high = float(grid.min()), float(grid.max())
    return (grid - low) / (high - low) if high - low > 1e-12 else np.zeros_like(grid)


def _residual(pixels: np.ndarray) -> np.ndarray:
    """Spectral residual (Hou and Zhang, 2007): what the picture's spectrum has that an average picture's does not."""
    grey = pixels.mean(axis=2)
    spectrum = np.fft.fft2(grey)
    log = np.log(np.abs(spectrum) + 1e-9)
    average = sum(np.roll(np.roll(log, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9
    back = np.fft.ifft2(np.exp(log - average + 1j * np.angle(spectrum)))
    return _blur(np.abs(back) ** 2, 2.0)


def _skin(pixels: np.ndarray) -> np.ndarray:
    red, green, blue = (pixels[..., index] * 255 for index in range(3))
    cb, cr = 128 - 0.1687 * red - 0.3313 * green + 0.5 * blue, 128 + 0.5 * red - 0.4187 * green - 0.0813 * blue
    lit = (red + green + blue) / 3 > 60
    return ((77 <= cb) & (cb <= 127) & (133 <= cr) & (cr <= 173) & lit).astype(float)


def _blobs(pixels: np.ndarray) -> np.ndarray:
    """Brightness and colour that stand out from their surroundings, and the colours of skin."""
    grey = pixels.mean(axis=2)
    contrast = np.abs(_blur(grey, 1.5) - _blur(grey, 8.0))
    colour = sum(np.abs(_blur(pixels[..., index], 1.5) - _blur(pixels[..., index], 8.0)) for index in range(3)) / 3
    return _blur(_unit(contrast) + 0.5 * _unit(colour) + 0.5 * _blur(_skin(pixels), 2.0), 1.5)


_MAPS: dict[str, Callable[[np.ndarray], np.ndarray]] = {"residual": _residual, "blobs": _blobs}


def _components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    seen, found = np.zeros_like(mask, dtype=bool), []
    for start in zip(*np.nonzero(mask)):
        if seen[start]:
            continue
        seen[start], stack, cells = True, [start], []
        while stack:
            y, x = stack.pop()
            cells.append((y, x))
            for step_y, step_x in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                near = (y + step_y, x + step_x)
                if 0 <= near[0] < mask.shape[0] and 0 <= near[1] < mask.shape[1] and mask[near] and not seen[near]:
                    seen[near] = True
                    stack.append(near)
        found.append(cells)
    return found


def subject(picture: Image.Image, method: str) -> tuple[tuple[float, float], Box] | None:
    """The focus and the box of the one subject that stands out in the picture, as shares; None when it is not sure."""
    pixels = _small(picture)
    height, width = pixels.shape[:2]
    if float(pixels.mean(axis=2).std()) < FLAT:
        return None
    grid = _MAPS[method](pixels)
    if float(grid.max() - grid.min()) <= 1e-12 or np.std(_unit(grid)) < LEAST_VARIATION:
        return None
    grid = _unit(grid)
    parts = [(float(sum(grid[cell] for cell in cells)), cells) for cells in _components(grid >= START)]
    if not parts:
        return None
    parts.sort(key=lambda part: -part[0])
    mass, cells = parts[0]
    if len(parts) > 1 and parts[1][0] >= EQUAL * mass:
        return None
    chosen = [cell for part_mass, part in parts if part_mass >= ALSO * mass for cell in part]
    ys, xs = zip(*chosen)
    box = (min(xs) / width - MARGIN, min(ys) / height - MARGIN, (max(xs) + 1) / width + MARGIN, (max(ys) + 1) / height + MARGIN)
    box = (max(0.0, box[0]), max(0.0, box[1]), min(1.0, box[2]), min(1.0, box[3]))
    if (box[2] - box[0]) * (box[3] - box[1]) > MOST_AREA:
        return None
    weights = np.array([grid[cell] for cell in cells])
    focus = (float((np.array([x + 0.5 for _, x in cells]) * weights).sum() / weights.sum() / width),
             float((np.array([y + 0.5 for y, _ in cells]) * weights).sum() / weights.sum() / height))
    return focus, box


def facts_of(photograph: bytes) -> PhotoFacts | None:
    """What somebody would have seen in the photograph, or None when this code is not sure. Never raises for a bad picture."""
    if CHOSEN is None:
        return None
    try:
        with Image.open(io.BytesIO(photograph)) as opened:
            picture = opened.convert("RGB")
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return None
    found = subject(picture, CHOSEN)
    if found is None:
        return None
    focus, box = found
    return PhotoFacts(focus=focus, keep=(box,), tones=tones(picture))


# The model that reads the photograph: the one the night already sends pictures to (the art director's). The edition's spend policy
# admits it with image input; this adds no provider and no call kind.
MODEL = NEON_MODEL
# The prompt is frozen: the hash of these exact characters is written in the private result before the paid trial, and a test pins it.
FACTS_PROMPT = (
    "You are looking at one photograph that will sit behind a line of text on a web page. "
    "Name the subject that a person looking at it would name in a few words, and mark the parts that must be seen whole, "
    "never cut off at the edge of the page: every face, and the named thing itself.\n"
    "Reply with JSON only, in exactly this form: "
    '{"subject": "<two to six words>", "boxes": [[left, top, right, bottom], ...], "confidence": <a number from 0 to 1>}\n'
    "Each box is given as shares of the picture's width and height, counted from its left edge and its top edge: "
    "0 is the left or top edge and 1 is the right or bottom edge. Left is less than right, and top is less than bottom. "
    "Draw each box a little loose, never tight, so that all of the face or the thing is inside it. Give at most 6 boxes.\n"
    "Confidence is how sure you are that the boxes hold everything that must be seen whole: 1 is certain, "
    "and below 0.5 means you are not sure what the subject is. "
    "If you cannot name one subject, reply with an empty list of boxes and confidence 0."
)
FACTS_PROMPT_SHA256 = hashlib.sha256(FACTS_PROMPT.encode("utf-8")).hexdigest()
# The least confidence that is taken for an answer; a keep box is padded outward by PAD on every side (never shrunk, within the photograph).
MIN_CONFIDENCE, PAD = 0.7, 0.02
MOST_BOXES, MOST_SUBJECT = 6, 80
# The spend guard prices one inline raster of at most this many pixels on its longest side. The boxes are shares, so a small copy gives the same boxes.
SENT_SIDE = 384


class SpendRefused(RuntimeError):
    """The spend guard refused the call. This is not "the model is not sure": nothing was asked."""


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _reply_of(text: object) -> tuple[str, list[Box], float] | None:
    """The subject, boxes and confidence of a reply that has exactly the asked form, else None. Strict: nothing is repaired.

    The subject may be empty (the prompt asks for that when no one subject can be named) and the boxes may be an empty list.
    """
    try:
        said = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not isinstance(said, dict) or set(said) != {"subject", "boxes", "confidence"}:
        return None
    subject, boxes, confidence = said["subject"], said["boxes"], said["confidence"]
    if not isinstance(subject, str) or len(subject.strip()) > MOST_SUBJECT or not _number(confidence) or not 0 <= confidence <= 1:
        return None
    if not isinstance(boxes, list) or len(boxes) > MOST_BOXES:
        return None
    found = []
    for box in boxes:
        if not isinstance(box, list) or len(box) != 4 or not all(_number(value) for value in box):
            return None
        left, top, right, bottom = box
        if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
            return None
        found.append((float(left), float(top), float(right), float(bottom)))
    return subject.strip(), found, float(confidence)


def _padded(box: Box) -> Box:
    return (max(0.0, box[0] - PAD), max(0.0, box[1] - PAD), min(1.0, box[2] + PAD), min(1.0, box[3] + PAD))


def _small_jpeg(picture: Image.Image) -> bytes:
    scale = min(1.0, SENT_SIDE / max(picture.size))
    sent = picture.resize((max(1, round(picture.width * scale)), max(1, round(picture.height * scale))), Image.LANCZOS)
    buffer = io.BytesIO()
    sent.save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


# Why facts_by_model gave no facts. Only "ok" has facts. A night with cut_off or malformed is not a measurement of the model: ask it again.
OK, MALFORMED, EMPTY, LOW_CONFIDENCE, CUT_OFF, NO_SUBJECT, UNREADABLE = (
    "ok", "malformed", "empty", "low_confidence", "cut_off", "no_subject", "unreadable")
REASONS = (OK, MALFORMED, EMPTY, LOW_CONFIDENCE, CUT_OFF, NO_SUBJECT, UNREADABLE)
# A night whose call was dispatched but left no reading (its record holds only the reserve): not a reading reason, so not in REASONS.
FAILED = "failed"
MEASURE_AGAIN = (CUT_OFF, MALFORMED, FAILED)
# The reply limit of the one call: thinking plus the short JSON reply (about 100 tokens). The guard reserves the whole limit at Neon's
# 15 USD a million (0.03 USD) and about 0.005 USD of input (a 384 px picture at 1091 tokens, the prompt and the guard's allowance):
# about 0.035 USD a call, so 14 nights fit in the 0.50 USD cap. It is under the least output the Neon policy allows (4000).
MAX_OUTPUT_TOKENS = 2000


@dataclass(frozen=True)
class Reading:
    """What one ask of the model came to: the facts (None unless reason is ok), why, and the raw reply (None when nothing was asked)."""

    facts: PhotoFacts | None
    reason: str
    reply: Any = None


def _cut_off(reply: Any) -> bool:
    finish = getattr((getattr(reply, "candidates", None) or [None])[0], "finish_reason", None)
    return "MAX_TOKENS" in str(getattr(finish, "name", finish)).upper()


def read_by_model(photograph: bytes, client: Any) -> Reading:
    """Ask the model once about the photograph and say what came of it, with a fixed reason for every None.

    client is the guarded Gemini client. A picture that cannot be read gives reason unreadable before any call. A refused spend raises
    SpendRefused, so that no facts never means "refused". A call that fails otherwise raises what it raised. A reply that stopped at the
    output limit is cut_off whatever its text says.
    """
    try:
        with Image.open(io.BytesIO(photograph)) as opened:
            picture = opened.convert("RGB")
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return Reading(None, UNREADABLE)
    from google.genai import types

    contents = [FACTS_PROMPT, types.Part.from_bytes(data=_small_jpeg(picture), mime_type="image/jpeg")]
    config = {"response_mime_type": "application/json", "max_output_tokens": MAX_OUTPUT_TOKENS}
    try:
        reply = client.models.generate_content(model=MODEL, contents=contents, config=config)
    except SpendBlocked as error:
        raise SpendRefused("the spend guard refused the call") from error
    if _cut_off(reply):
        return Reading(None, CUT_OFF, reply)
    read = _reply_of(getattr(reply, "text", None))
    if read is None:
        return Reading(None, MALFORMED, reply)
    subject, boxes, confidence = read
    if not subject:
        return Reading(None, NO_SUBJECT, reply)
    if not boxes:
        return Reading(None, EMPTY, reply)
    if confidence < MIN_CONFIDENCE:
        return Reading(None, LOW_CONFIDENCE, reply)
    keep = tuple(_padded(box) for box in boxes)
    focus = ((min(box[0] for box in keep) + max(box[2] for box in keep)) / 2, (min(box[1] for box in keep) + max(box[3] for box in keep)) / 2)
    return Reading(PhotoFacts(focus=focus, keep=keep, tones=tones(picture)), OK, reply)


def facts_by_model(photograph: bytes, client: Any) -> PhotoFacts | None:
    """What the model saw in the photograph, from one call, or None (read_by_model says why). Raises as read_by_model does."""
    return read_by_model(photograph, client).facts
