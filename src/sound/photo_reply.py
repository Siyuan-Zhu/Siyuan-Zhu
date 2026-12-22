"""What the photo-facts reply says, in the form compose reads.

The producer is the shared photo-facts module, one producer for the whole engine. This module does not import it. It takes the reply as a
plain dict, checks it again on our side by the same rules, and maps it to a Described. Any failure, and a reply with confidence "low",
gives None, so compose falls back exactly as it does with no facts.

The fields that code measures from the image (the tones here; the quiet areas, chroma and form later) are computed from the picture in
src/sound, never taken from the reply.

The reply has exactly these keys: subject {where [x, y], count, size}; keep, a list of {box, what, strict}; heart, a list of boxes with the
length and order of keep, each inside its keep box; direction; resonance; mood; graphic_strength; confidence. Places are shares of the frame,
from its left and its top.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math

from src.sound import space

Box = tuple[float, float, float, float]

_KEYS = {"subject", "keep", "heart", "direction", "resonance", "mood", "graphic_strength", "confidence"}
_SUBJECT_KEYS = {"where", "count", "size"}
_KEEP_KEYS = {"box", "what", "strict"}
_WHAT = {"face", "person", "thing"}
_DIRECTIONS = {"left", "right", "toward", "away", "none"}
_STRENGTHS = {"strong", "middling", "weak"}
_CONFIDENCES = {"low", "mid", "high"}
_RESONANCE_MOST = 120
_KEEP_MOST = 8


@dataclass(frozen=True)
class Described:
    facts: space.PhotoFacts
    heart: tuple[Box, ...]
    direction: str
    strength: str
    mood: tuple[str, ...]
    resonance: str
    confidence: str


class _Bad(Exception):
    pass


def _share(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _Bad
    try:
        number = float(value)
    except OverflowError:
        raise _Bad from None
    if not math.isfinite(number) or not 0 <= number <= 1:
        raise _Bad
    return number


def _pair(value) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise _Bad
    return _share(value[0]), _share(value[1])


def _box(value) -> Box:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise _Bad
    left, top, right, bottom = (_share(item) for item in value)
    if not left < right or not top < bottom:
        raise _Bad
    return left, top, right, bottom


def _list(value) -> list:
    if not isinstance(value, list):
        raise _Bad
    return value


def _exactly(value, keys: set) -> Mapping:
    if not isinstance(value, Mapping) or set(value) != keys:
        raise _Bad
    return value


def _one_of(value, allowed: set) -> str:
    if not isinstance(value, str) or value not in allowed:
        raise _Bad
    return value


def _inside(heart: Box, keep: Box) -> bool:
    return keep[0] <= heart[0] and keep[1] <= heart[1] and heart[2] <= keep[2] and heart[3] <= keep[3]


def _check(reply: Mapping) -> Mapping | None:
    data = _exactly(reply, _KEYS)
    subject = _exactly(data["subject"], _SUBJECT_KEYS)
    focus = _pair(subject["where"])
    count = subject["count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise _Bad
    _share(subject["size"])
    keeps = []
    items = _list(data["keep"])
    if len(items) > _KEEP_MOST:
        raise _Bad
    for item in items:
        item = _exactly(item, _KEEP_KEYS)
        _one_of(item["what"], _WHAT)
        if item["strict"] is not True:
            raise _Bad
        keeps.append(_box(item["box"]))
    hearts = [_box(item) for item in _list(data["heart"])]
    if len(hearts) != len(keeps) or not all(_inside(heart, keep) for heart, keep in zip(hearts, keeps)):
        raise _Bad
    direction = _one_of(data["direction"], _DIRECTIONS)
    resonance = data["resonance"]
    if not isinstance(resonance, str) or len(resonance) > _RESONANCE_MOST:
        raise _Bad
    mood = _list(data["mood"])
    if not 1 <= len(mood) <= 3 or not all(isinstance(word, str) and word and not any(letter.isspace() for letter in word) for word in mood):
        raise _Bad
    strength = _one_of(data["graphic_strength"], _STRENGTHS)
    confidence = _one_of(data["confidence"], _CONFIDENCES)
    if confidence == "low":
        return None
    return {"focus": focus, "keep": tuple(keeps), "heart": tuple(hearts), "direction": direction, "strength": strength,
            "mood": tuple(mood), "resonance": resonance, "confidence": confidence}


def _tones(picture) -> tuple[float, float, float] | None:
    try:
        width, height = picture.size
        if width < 1 or height < 1:
            return None
        return space.tones(picture)
    except Exception:
        return None


def described(reply: Mapping, picture) -> Described | None:
    """The reply as compose reads it, or None when it breaks a rule, is not trusted, or is not a reply at all, or the picture cannot be read."""
    try:
        got = _check(reply)
    except _Bad:
        return None
    if got is None:
        return None
    tones = _tones(picture)
    if tones is None:
        return None
    facts = space.PhotoFacts(focus=got["focus"], keep=got["keep"], heart=got["heart"], tones=tones)
    return Described(facts, got["heart"], got["direction"], got["strength"], got["mood"], got["resonance"], got["confidence"])
