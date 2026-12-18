"""The grave-day question: the Director says if the theme it chose is about real deaths or an attack.

Text in, text out. Nothing here calls a provider, writes to a store or prints. The answer rides in the Director's
own reply and is kept only in the private run record; it holds back no theme, word or edition.
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Mapping, Optional

SWITCH_ENV = "ZEITGEIST_GRAVE_DAY"
RECORD = "grave_day"
# A reason is one sentence; a longer one is cut, so a runaway reply cannot make the record too large to store.
MAX_WHY_CHARS = 400
RETURN_LINE = "\nReturn JSON with keys"

PARAGRAPH = (
    "First decide whether the candidate you choose reports real people killed, dead or badly hurt, or an attack on "
    "people. Fiction, sport, history told as history and figures of speech do not count. Return this as "
    "about_deaths_or_attack (true or false) and about_deaths_why (one sentence). Do not avoid such a candidate: "
    "choose it when it is the most telling. When it is true, the word and the gloss are plain and respectful, with "
    "no pun, irony or cheer, and they do not claim more than the evidence says. visual_anchor, unsplash_queries and "
    "imagen_commission_prompt then ask for a quiet, sober scene, with no victims, weapons, wreckage or celebration.\n"
)


def enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(SWITCH_ENV) == "1"


def not_answered(reason: str) -> Dict[str, Any]:
    return {"status": "not_answered", "reason": reason, "answer": None, "why": None}


def add(prompt: str) -> str:
    """The prompt with the paragraph just before its last "Return JSON with keys" line.

    The line comes after the evidence, so the last one is the instruction. Raises ValueError when there is none,
    so the caller keeps the prompt it had.
    """
    at = prompt.rfind(RETURN_LINE)
    if at < 0:
        raise ValueError("the prompt has no return line")
    at += 1
    return prompt[:at] + PARAGRAPH + prompt[at:]


def read_answer(raw: Any) -> Dict[str, Any]:
    """The answer in a Director reply, as the record's block. Never raises; a reply it cannot read is not answered."""
    try:
        text = raw.text if isinstance(getattr(raw, "text", None), str) else raw
        if isinstance(text, str):
            text = text.strip()
            if text.startswith("```"):
                text = "\n".join(line for line in text.splitlines() if not line.strip().startswith("```"))
            data = json.loads(text)
        else:
            data = dict(text)
        if not isinstance(data, dict):
            return not_answered("unreadable_reply")
        given = data.get("about_deaths_or_attack")
        if given is None:
            return not_answered("no_answer")
        if isinstance(given, str):
            given = {"yes": True, "true": True, "no": False, "false": False}.get(given.strip().casefold())
        if not isinstance(given, bool):
            return not_answered("unreadable_answer")
        why = data.get("about_deaths_why")
        why = why.strip()[:MAX_WHY_CHARS] or None if isinstance(why, str) else None
        return {"status": "ok", "reason": None, "answer": given, "why": why}
    except Exception:
        return not_answered("unreadable_reply")
