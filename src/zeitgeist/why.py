"""The private "why" block of a night's run record: why this word and this photo.

Pure. No I/O, and it never raises: a failure becomes a block with status "failed".
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Mapping, Optional, Sequence

SWITCH_ENV = "ZEITGEIST_WHY"
TOP_PHOTOS = 3
PHOTO_FIELDS = ("photo_id", "semantic_alignment", "compositional_clarity",
                "editorial_memorability", "composite_score", "safety_pass")


def why_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(SWITCH_ENV) == "1"


def _same(a: Any, b: Any) -> bool:
    return isinstance(a, str) and isinstance(b, str) and a.strip().casefold() == b.strip().casefold()


def _plain_value(value: Any) -> Any:
    """Keep strings, numbers and booleans; anything else (raw bytes, objects) becomes None."""
    return value if value is None or isinstance(value, (str, int, float, bool)) else None


def _candidate_fit(candidate_words: Optional[Sequence[Mapping[str, Any]]], word: Any) -> Optional[str]:
    for entry in candidate_words or ():
        if _same(entry.get("word"), word):
            return entry.get("fit")
    return None


def _word_block(published_word, first_word, candidate_words, notice) -> Dict[str, Any]:
    notice = notice or {}
    # The notice speaks for the first pass; photo recovery may have changed the word after it.
    own = next((entry for entry in notice.get("words") or () if _same(entry.get("word"), first_word)), {})
    runner_up = notice.get("runner_up")
    return {
        "published": published_word,
        "first_pass": first_word,
        "applies": _same(published_word, first_word),
        "fit": own.get("fit") or _candidate_fit(candidate_words, first_word),
        "angle": own.get("angle"),
        "posts": own.get("posts", notice.get("posts")),
        "says_beyond": notice.get("says_beyond"),
        "objection": notice.get("objection"),
        "runner_up": None if not runner_up else {"word": runner_up, "fit": _candidate_fit(candidate_words, runner_up)},
        # Only that the word points to a post of its own candidate. Whether the post bears it out is for a reader.
        "supported": notice.get("supported") if notice else None,
        "support_reason": notice.get("support_reason"),
        "notice": {"status": notice.get("status"), "reason": notice.get("reason")} if notice else None,
    }


def _rank_key(row: Mapping[str, Any]):
    def number(name: str) -> float:
        value = row.get(name)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else float("-inf")
    return (-number("composite_score"), -number("semantic_alignment"))


def _photo_block(photo_rows: Optional[Sequence[Mapping[str, Any]]], render_calls: int) -> List[Dict[str, Any]]:
    """The highest-scoring photos of the render that published, and the published one if it is not among them.

    An earlier render judged its photos for another word or another search, so its scores do not compare. The last
    render may have judged none, when it made an image.
    """
    rows = sorted((row for row in photo_rows or () if row["render_call"] == render_calls), key=_rank_key)
    shown = rows[:TOP_PHOTOS] + [row for row in rows[TOP_PHOTOS:] if row.get("chosen")]
    return [{**{name: _plain_value(row.get(name)) for name in PHOTO_FIELDS},
             "link": _plain_value(row.get("unsplash_url")), "published": bool(row.get("chosen"))} for row in shown]


def build_why(*, published_word, first_word, candidate_words, notice, photo_rows, render_calls,
              visual_medium) -> Dict[str, Any]:
    """`photo_rows` are the edition's scored photos, each with its `render_call`, of `render_calls`, and `chosen`."""
    try:
        return {
            "status": "ok",
            "reason": None,
            "word": _word_block(published_word, first_word, candidate_words, notice),
            "photos": _photo_block(photo_rows, render_calls),
            "visual_medium": _plain_value(visual_medium),
        }
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__, "word": None, "photos": [], "visual_medium": None}
