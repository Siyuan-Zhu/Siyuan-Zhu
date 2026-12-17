"""The notice instructions: the Director is asked what a word says about the day, and which posts it rests on.

Text in, text out. Nothing here calls a provider, writes to a store or prints. The same function changes a
live prompt and an archived one, so a comparison on past nights tests what would run.
"""

from __future__ import annotations

import ast
import json
import os
from typing import Any, Dict, List, Mapping, Optional, Tuple

SWITCH_ENV = "ZEITGEIST_NOTICE"
PHOTOS_ENV = "ZEITGEIST_NOTICE_PHOTOS"
ANGLES = ("said", "tension", "unsaid")
TITLES_KEY = "sample_titles="

QUESTION_TEXT = (
    "Ask this of the word and the gloss: does this say something about the day, or only name it?\n"
    "Only names it: for a day about a long rail strike, the railway term for a closed line. It is true, and the "
    "reader learns only the topic.\n"
    "Says something: for the same day, a word for what the waiting did to people.\n"
    "These two show the difference. Do not borrow their subject or wording.\n"
    "Before listing words, look in the evidence for three things: what the posts say outright (said), where they "
    "pull against each other (tension), and what they mean but leave unsaid (unsaid). Leave out an angle the "
    "evidence does not hold. Never invent one.\n"
    "A word the posts do not support is worse than a plain one. Between two supported words, prefer the one a "
    "reader can follow with the help of the gloss.\n"
)
PHOTO_TEXT = (
    "Write visual_anchor and unsplash_queries for a scene that carries the meaning of the gloss. A literal scene is "
    "fine when the word is a metaphor. Avoid a scene that shows only the subject's usual place or equipment.\n"
)
LIST_LINE = (
    "Each sample title begins with its post number. Before the commission, list 8 to 12 candidate words the evidence "
    "supports, under the key candidate_words as [{\"word\": \"...\", \"fit\": \"...\", \"angle\": \"said\", "
    "\"posts\": [\"1.2\"]}]. fit is a note of at most 15 words on how it fits the evidence, angle is said, tension or "
    "unsaid, and posts are the numbers the word rests on, all from one candidate. Then choose one and return the "
    "commission keys. Also return says_beyond (one sentence on what the word tells a reader beyond the topic, or an "
    "empty string if it tells nothing more), objection (the strongest reason this word is wrong for the day) and "
    "runner_up (the next best word from the list). Never put a post number in any other key."
)


def notice_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(SWITCH_ENV) == "1"


def photos_enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(PHOTOS_ENV) == "1"


def number_posts(text: str) -> Tuple[str, Dict[str, List[str]]]:
    """Number every sample title as "candidate.title"; return the text and each candidate's numbers.

    Raises ValueError when no candidate line can be read, so the caller keeps the prompt it had.
    """
    lines, shown = [], {}
    for line in text.split("\n"):
        if line.startswith(("- Cluster ", "- Link ")) and TITLES_KEY in line:
            head, titles_text = line.split(TITLES_KEY, 1)
            try:
                titles = ast.literal_eval(titles_text)
            except (SyntaxError, ValueError) as error:
                raise ValueError("unreadable sample titles") from error
            if not isinstance(titles, list):
                raise ValueError("unreadable sample titles")
            position = len(shown) + 1
            numbers = [f"{position}.{index}" for index in range(1, len(titles) + 1)]
            shown[head.split(" ", 2)[2].split(":", 1)[0]] = numbers
            line = head + TITLES_KEY + repr([f"{number} {title}" for number, title in zip(numbers, titles)])
        lines.append(line)
    if not shown:
        raise ValueError("no candidate with sample titles")
    return "\n".join(lines), shown


def apply(prompt: str, list_line: str, *, photos: bool = False) -> Tuple[str, Dict[str, List[str]]]:
    """The prompt with numbered posts, the question and the longer list line in place of `list_line`."""
    if not prompt.endswith(list_line):
        raise ValueError("the prompt does not end with the list line")
    numbered, shown = number_posts(prompt[: -len(list_line)])
    return numbered + QUESTION_TEXT + (PHOTO_TEXT if photos else "") + LIST_LINE, shown


def _text(value: Any) -> Optional[str]:
    return value.strip() or None if isinstance(value, str) else None


def take_reasons(raw: Any, shown: Mapping[str, List[str]]) -> Tuple[Any, Dict[str, Any]]:
    """Split the reasons from a Director reply: (the reply without them, the reasons). Never raises.

    An unreadable reply is handed back untouched, for the loop's own handling of a malformed reply.
    """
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
            return raw, {"status": "failed", "reason": "reply_not_an_object"}
        allowed = {number for numbers in shown.values() for number in numbers}
        words = []
        entries = data.get("candidate_words")
        for entry in entries if isinstance(entries, list) else ():
            if not isinstance(entry, dict) or _text(entry.get("word")) is None:
                continue
            posts = entry.get("posts")
            words.append({
                "word": _text(entry["word"]),
                "fit": _text(entry.get("fit")),
                "angle": entry.get("angle") if entry.get("angle") in ANGLES else None,
                "posts": [p for p in posts if isinstance(p, str) and p in allowed] if isinstance(posts, list) else [],
            })
        reasons = {"status": "ok", "reason": None, "words": words}
        for key in ("says_beyond", "objection", "runner_up"):
            reasons[key] = _text(data.pop(key, None))
        return data, reasons
    except Exception as error:
        return raw, {"status": "failed", "reason": type(error).__name__}


def judge_support(
    reasons: Mapping[str, Any], word: Any, chosen_id: Any, shown: Mapping[str, List[str]],
) -> Dict[str, Any]:
    """The reasons with `supported`, `support_reason` and the chosen word's `posts`.

    Supported means the published word is on the list and cites at least one post of the candidate it was
    chosen for. Whether that post bears the word out is for a reader: code can only check the pointer.
    """
    result = dict(reasons)
    name = str(word or "").strip().casefold()
    entry = next((e for e in reasons.get("words") or () if e["word"].casefold() == name), None)
    posts = list(entry["posts"]) if entry else []
    own = set(shown.get(str(chosen_id).strip(), ()))
    if entry is None:
        reason = "word_not_listed"
    elif not posts:
        reason = "no_posts_cited"
    elif not own & set(posts):
        reason = "posts_from_another_candidate"
    else:
        reason = None
    result.update(supported=reason is None, support_reason=reason, posts=posts)
    return result
