"""What must stay whole in a night's photograph, marked by Gemini in a call of its own.

The call is made after the edition is final and never inside the photo critic's call. The owner's trial on past nights
(scripts/photo_facts_trial.py) and the nightly step (scripts/photo_facts_nightly.py) use it; nothing in the daily
edition run imports this module.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

BY = "gemini-boxes@c3"
MAX_BOXES = 8
# The most the spend guard allows a gemini-3.8-flash call; thinking counts against it.
MAX_OUTPUT_TOKENS = 1500
MAX_RESONANCE = 120
MAX_MOOD = 3
MAX_MOOD_WORD = 24
MAX_COUNT = 50

# The model answers in Gemini's own formats: a box is [ymin, xmin, ymax, xmax] and a point is [y, x], in thousandths of
# the height and the width. The facts this module hands on are [left, top, right, bottom] and [x, y], shares from 0 to 1.
PROMPT = (
    "Look at this photograph. Mark what must be seen whole if the photograph is cropped or has words set over part "
    "of it: a box around each face that can be seen, a person's or an animal's, a box around each person, and one "
    "box around the subject where it can be named, the thing the photograph is of. Mark nothing else: no "
    "background, sky or texture. If there is no face and no nameable subject (a pattern, a field, fog), give no "
    "boxes. A box just holds the thing whole, with no extra margin. For each box also give a smaller box, in the same "
    "order, around its heart, drawn tight: for a face or a person, the face itself; for a thing, the centre of the named "
    "thing; never the whole keep box. Words will never sit over a heart. "
    'Answer only JSON: {"subject": {"where": [y, x], "count": 1, "size": 0.25}, '
    '"keep": [{"box_2d": [ymin, xmin, ymax, xmax], "what": "face", "strict": true}], '
    '"heart": [[ymin, xmin, ymax, xmax]], "direction": "left", "resonance": "one line", "mood": ["quiet"], '
    '"graphic_strength": "strong", "confidence": "high"}. '
    "subject.where is the centre of the main subject and subject.count how many equal subjects there are (0 if none). "
    "subject.size is the share of the photograph's area the subject takes, from 0 to 1. what is face, person or thing, "
    "and strict is always true. keep has at most 8 boxes and heart has exactly as many, each inside its box. "
    "direction is where the subject looks or moves: left, right, toward, away or none. resonance is one line of at "
    "most 120 characters on how the photograph moves a reader. mood is one to three single words. graphic_strength is strong, "
    "middling or weak, how well the photograph holds as a picture alone. confidence is low, mid or high. "
    "Boxes and points are in thousandths (0 to 1000) of the height and of the width of the photograph."
)
PROMPT_SHA256 = hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()

# Why an answer is what it is. Only malformed, cut_off and failed give no facts, and a night with one of them is not a
# measurement of the model: the next start of the trial asks it again. The others say little but are answers.
# given_up is the trial's: a night whose reply was malformed twice is not asked a third time.
OK, MALFORMED, EMPTY, LOW_CONFIDENCE, CUT_OFF, NO_SUBJECT, UNREADABLE, FAILED, GIVEN_UP = (
    "ok", "malformed", "empty", "low_confidence", "cut_off", "no_subject", "unreadable", "failed", "given_up")
REASONS = (OK, MALFORMED, EMPTY, LOW_CONFIDENCE, CUT_OFF, NO_SUBJECT, UNREADABLE, FAILED, GIVEN_UP)
MEASURE_AGAIN = (MALFORMED, CUT_OFF, FAILED)

WHATS = ("face", "person", "thing")
DIRECTIONS = ("left", "right", "toward", "away", "none")
STRENGTHS = ("strong", "middling", "weak")
CONFIDENCES = ("low", "mid", "high")
_KEYS = {"subject", "keep", "heart", "direction", "resonance", "mood", "graphic_strength", "confidence"}

_FENCE = re.compile(r"\A```[A-Za-z]*\s*\n(.*?)\n?```\s*\Z", re.DOTALL)


def _number(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1000:
        raise ValueError("not a number from 0 to 1000")
    return float(value)


def _share(value: float) -> float:
    return round(value / 1000, 4)


def _box(raw: Any) -> List[float]:
    """[ymin, xmin, ymax, xmax] given in thousandths, as shares rounded to four places in the order it came. It is
    empty or upside down when the rounded shares say so: that is the box the next step gets."""
    if type(raw) is not list or len(raw) != 4:
        raise ValueError("not a box")
    ymin, xmin, ymax, xmax = (_share(_number(item)) for item in raw)
    if ymax <= ymin or xmax <= xmin:
        raise ValueError("an empty box")
    return [ymin, xmin, ymax, xmax]


def _shares(box: List[float]) -> List[float]:
    ymin, xmin, ymax, xmax = box
    return [xmin, ymin, xmax, ymax]


def _inside(inner: List[float], outer: List[float]) -> bool:
    return inner[0] >= outer[0] and inner[1] >= outer[1] and inner[2] <= outer[2] and inner[3] <= outer[3]


def _word(value: Any, words: Tuple[str, ...]) -> str:
    if type(value) is not str or value not in words:
        raise ValueError("not one of the words")
    return value


def _facts(data: Any) -> Dict[str, Any]:
    if type(data) is not dict or set(data) != _KEYS:
        raise ValueError("not the asked keys")
    subject = data["subject"]
    if type(subject) is not dict or set(subject) != {"where", "count", "size"}:
        raise ValueError("not a subject")
    where, count, size = subject["where"], subject["count"], subject["size"]
    if type(where) is not list or len(where) != 2 or type(count) is not int or not 0 <= count <= MAX_COUNT:
        raise ValueError("not a subject")
    if type(size) not in (int, float) or not math.isfinite(size) or not 0 <= size <= 1:
        raise ValueError("not a share")
    y, x = _number(where[0]), _number(where[1])
    entries, hearts = data["keep"], data["heart"]
    if type(entries) is not list or len(entries) > MAX_BOXES or type(hearts) is not list or len(hearts) != len(entries):
        raise ValueError("not the boxes")
    keep, heart = [], []
    for entry, inner in zip(entries, hearts):
        if type(entry) is not dict or set(entry) != {"box_2d", "what", "strict"} or entry["strict"] is not True:
            raise ValueError("not a keep box")
        outer, core = _box(entry["box_2d"]), _box(inner)
        if not _inside(core, outer):
            raise ValueError("a heart outside its box")
        keep.append({"box": _shares(outer), "what": _word(entry["what"], WHATS), "strict": True})
        heart.append(_shares(core))
    resonance, mood = data["resonance"], data["mood"]
    resonance = resonance.strip() if type(resonance) is str else ""
    if not 0 < len(resonance) <= MAX_RESONANCE or len(resonance.splitlines()) != 1:
        raise ValueError("not one line")
    if (type(mood) is not list or not 0 < len(mood) <= MAX_MOOD
            or any(type(word) is not str or not 0 < len(word) <= MAX_MOOD_WORD or len(word.split()) != 1 or word != word.strip()
                   for word in mood)
            or len({word.casefold() for word in mood}) != len(mood)):
        raise ValueError("not one to three different words")
    return {"subject": {"where": [_share(x), _share(y)], "count": count, "size": size}, "keep": keep, "heart": heart,
            "direction": _word(data["direction"], DIRECTIONS), "resonance": resonance, "mood": list(mood),
            "graphic_strength": _word(data["graphic_strength"], STRENGTHS), "confidence": _word(data["confidence"], CONFIDENCES)}


def _read(text: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    try:
        body = text.strip()
        fenced = _FENCE.match(body)
        facts = _facts(json.loads(fenced.group(1) if fenced else body))
    except Exception:
        return None, MALFORMED
    if facts["confidence"] == "low":
        return facts, LOW_CONFIDENCE
    if facts["subject"]["count"] == 0:
        return facts, NO_SUBJECT
    return facts, OK if facts["keep"] else EMPTY


def read_facts(text: Any) -> Optional[Dict[str, Any]]:
    """The facts of a reply: subject.where as [x, y] and every box as [left, top, right, bottom], shares from 0 to 1;
    None on any fault."""
    return _read(text)[0]


@dataclass(frozen=True)
class Reading:
    """What one ask came to: the facts, why (one of REASONS), the reply text, and the raw reply (None when none came)."""

    facts: Optional[Dict[str, Any]]
    reason: str
    text: str = ""
    reply: Any = None


def _cut_off(reply: Any) -> bool:
    finish = getattr((getattr(reply, "candidates", None) or [None])[0], "finish_reason", None)
    return "MAX_TOKENS" in str(getattr(finish, "name", finish)).upper()


def read(client: Any, model: str, image_bytes: bytes, mime: str) -> Reading:
    """One call, no retry, and a fixed reason for every unsure answer. A reply that stopped at the output limit is
    cut_off whatever its text says; any fault is failed."""
    if not image_bytes:
        return Reading(None, UNREADABLE)
    try:
        from google.genai import types

        reply = client.models.generate_content(
            model=model, contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime), PROMPT],
            config={"response_mime_type": "application/json",
                    "max_output_tokens": MAX_OUTPUT_TOKENS})
        text = reply.text
        if _cut_off(reply):
            return Reading(None, CUT_OFF, text if isinstance(text, str) else "", reply)
        if not isinstance(text, str):
            return Reading(None, MALFORMED, "", reply)
        facts, reason = _read(text)
        return Reading(facts, reason, text, reply)
    except Exception:
        return Reading(None, FAILED)


def ask(client: Any, model: str, image_bytes: bytes, mime: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """One call, no retry: the facts and the reply text. Any fault gives no facts and an empty text."""
    reading = read(client, model, image_bytes, mime)
    return reading.facts, reading.text
