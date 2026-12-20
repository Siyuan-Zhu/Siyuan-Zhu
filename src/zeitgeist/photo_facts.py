"""What must stay whole in a night's photograph, marked by Gemini in a call of its own.

The call is made after the edition is final and never inside the photo critic's call. For now only the owner's trial
on past nights uses it (scripts/photo_facts_trial.py); nothing in the nightly run imports this module.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

BY = "gemini-boxes@c1"
MAX_BOXES = 8
# The most the spend guard allows a gemini-3.8-flash call; thinking counts against it.
MAX_OUTPUT_TOKENS = 1500

PROMPT = (
    "Look at this photograph. Mark what must be seen whole if the photograph is cropped or has words set over part "
    "of it. Mark a box around each face that can be seen, a person's or an animal's. Mark one box around the "
    "subject where it can be named, the thing the photograph is of. Mark nothing else: no background, sky or "
    "texture. If there is no face and no nameable subject (a pattern, a field, fog), give no boxes. A face inside "
    "the subject's box gets its own box too. A box just holds the thing whole, with no extra margin. Also give the "
    "point where the eye goes first. "
    'Answer only JSON: {"keep": [{"box_2d": [ymin, xmin, ymax, xmax], "what": "a few words"}], "focus": [y, x]}. '
    "All numbers are in thousandths (0 to 1000) of the height and of the width of the photograph."
)

# Why an answer is what it is. Only "ok" has facts. A malformed, cut_off or failed night is not a measurement of the model:
# the next start of the trial asks it again.
OK, MALFORMED, CUT_OFF, FAILED = "ok", "malformed", "cut_off", "failed"
REASONS = (OK, MALFORMED, CUT_OFF, FAILED)
MEASURE_AGAIN = (MALFORMED, CUT_OFF, FAILED)

PROMPT_SHA256 = hashlib.sha256(PROMPT.encode("utf-8")).hexdigest()

_FENCE = re.compile(r"\A```[A-Za-z]*\s*\n(.*?)\n?```\s*\Z", re.DOTALL)


def _unsure() -> Dict[str, Any]:
    return {"focus": [0.5, 0.5], "keep": [], "sure": False}


def _number(value: Any) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1000:
        raise ValueError("not a number from 0 to 1000")
    return float(value)


def _share(value: float) -> float:
    return round(value / 1000, 4)


def _read(text: Any) -> Tuple[Dict[str, Any], str]:
    try:
        body = text.strip()
        fenced = _FENCE.match(body)
        data = json.loads(fenced.group(1) if fenced else body)
        boxes, focus = data["keep"], data["focus"]
        if type(boxes) is not list or len(boxes) > MAX_BOXES or type(focus) is not list or len(focus) != 2:
            return _unsure(), MALFORMED
        keep: List[List[float]] = []
        for entry in boxes:
            raw = entry["box_2d"]
            if type(raw) is not list or len(raw) != 4:
                return _unsure(), MALFORMED
            ymin, xmin, ymax, xmax = (_number(item) for item in raw)
            if ymax <= ymin or xmax <= xmin:
                return _unsure(), MALFORMED
            keep.append([_share(xmin), _share(ymin), _share(xmax), _share(ymax)])
        y, x = _number(focus[0]), _number(focus[1])
        return {"focus": [_share(x), _share(y)], "keep": keep, "sure": True}, OK
    except Exception:
        return _unsure(), MALFORMED


def read_facts(text: Any) -> Dict[str, Any]:
    """Focus as [x, y] and keep as [left, top, right, bottom] boxes, all shares from 0 to 1; any fault is unsure."""
    return _read(text)[0]


@dataclass(frozen=True)
class Reading:
    """What one ask came to: the facts, why (one of REASONS), the reply text, and the raw reply (None when none came)."""

    facts: Dict[str, Any]
    reason: str
    text: str = ""
    reply: Any = None


def _cut_off(reply: Any) -> bool:
    finish = getattr((getattr(reply, "candidates", None) or [None])[0], "finish_reason", None)
    return "MAX_TOKENS" in str(getattr(finish, "name", finish)).upper()


def read(client: Any, model: str, image_bytes: bytes, mime: str) -> Reading:
    """One call, no retry, and a fixed reason for every unsure answer. A reply that stopped at the output limit is
    cut_off whatever its text says; any fault is failed."""
    try:
        from google.genai import types

        reply = client.models.generate_content(
            model=model, contents=[types.Part.from_bytes(data=image_bytes, mime_type=mime), PROMPT],
            config={"temperature": 0, "response_mime_type": "application/json",
                    "max_output_tokens": MAX_OUTPUT_TOKENS})
        text = reply.text
        if _cut_off(reply):
            return Reading(_unsure(), CUT_OFF, text if isinstance(text, str) else "", reply)
        if not isinstance(text, str):
            return Reading(_unsure(), MALFORMED, "", reply)
        facts, reason = _read(text)
        return Reading(facts, reason, text, reply)
    except Exception:
        return Reading(_unsure(), FAILED)


def ask(client: Any, model: str, image_bytes: bytes, mime: str) -> Tuple[Dict[str, Any], str]:
    """One call, no retry: the facts and the reply text. Any fault gives the unsure facts and an empty text."""
    reading = read(client, model, image_bytes, mime)
    return reading.facts, reading.text
