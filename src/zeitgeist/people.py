"""The people question: the Director says in its own words what the people in the chosen theme are going through.

Text in, text out. Nothing here calls a provider, writes to a store or prints. The answer rides in the Director's
own reply and is kept only in the private run record; it holds back no theme, word or edition, and it names no
kind of event, group or tone.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import notice
from .run_record import is_instagram_item

SWITCH_ENV = "ZEITGEIST_PEOPLE"
RECORD = "people"
# The answer is one or two sentences; a longer one is cut, so a runaway reply cannot make the record too large.
MAX_SAYS_CHARS = 400
MAX_OPENINGS = 10
MAX_OPENING_CHARS = 200
# A shorter opening can begin a title by chance.
MIN_FOUND_CHARS = 10
RETURN_LINE = "\nReturn JSON with keys"

# Approved word for word; a test holds it to the character.
PARAGRAPH = (
    "Before you choose the word, say what the people in the chosen candidate's posts are going through. Use your "
    "own words and only what those posts tell. Return it as people (at most two sentences; an empty string when "
    "the posts tell of no one's experience) and people_posts (the first words of each sample title it rests on, "
    "at most five). These two keys are private: put post words in no other key, and do not repeat the people "
    "sentence in any other key. Do not make it heavier or lighter than the posts do, and treat everyone in them "
    "with the same care. Neither avoid nor prefer a difficult subject. When the posts tell of people's "
    "experience, let the word, the gloss, visual_anchor, unsplash_queries and imagen_commission_prompt be true "
    "to your answer.\n"
)


def enabled(environ: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(SWITCH_ENV) == "1"


def not_answered(reason: str) -> Dict[str, Any]:
    return {"status": "not_answered", "reason": reason, "says": None, "posts": [], "found": 0, "kinds": None,
            "dropped_at": None}


@dataclass
class Night:
    """What the Director requests of one night share: the main pass, the second model's round and the photo rewrites."""

    attempts: int = 0
    # The request, counted over the whole night, whose reply could not be read; no later request is asked.
    dropped_at: Optional[int] = None
    # The answer of the last accepted reply that gave one. A rewrite keeps the theme, so it holds for later ones.
    answer: Optional[Dict[str, Any]] = None

    def drop(self) -> None:
        self.dropped_at = self.attempts


def add(prompt: str) -> str:
    """The prompt with the paragraph just before its last "Return JSON with keys" line.

    The line comes after the evidence, so the last one is the instruction, and a prompt that the notice
    instructions changed still ends with their list line. Raises ValueError when there is none, so the caller
    keeps the prompt it had.
    """
    at = prompt.rfind(RETURN_LINE)
    if at < 0:
        raise ValueError("the prompt has no return line")
    at += 1
    return prompt[:at] + PARAGRAPH + prompt[at:]


def _plain(text: str) -> str:
    """A title or an opening for comparison: no case, no extra spaces, no closing ellipsis."""
    text = " ".join(text.casefold().split())
    while text.endswith(("...", "…")):
        text = (text[:-3] if text.endswith("...") else text[:-1]).rstrip()
    return text


def _forms(text: str) -> List[str]:
    """The text, and the text without a leading post number such as "1.2": the Director may repeat the number or not."""
    return [form for form in (_plain(text), _plain(re.sub(r"^\s*\d+\.\d+\s+", "", text))) if form]


def _shown_titles(shown_text: str) -> List[str]:
    titles: List[str] = []
    for line in str(shown_text or "").split("\n"):
        try:
            candidate = notice.read_candidate(line)
        except ValueError:
            continue
        if candidate is not None:
            titles.extend(title for title in candidate[2] if isinstance(title, str))
    return titles


def _found(openings: Sequence[str], shown_text: str) -> int:
    """How many openings begin a shown title. A title counts once, also when two candidates show it."""
    titles: Dict[str, set] = {}
    for forms in map(_forms, _shown_titles(shown_text)):
        if forms:
            titles.setdefault(forms[-1], set()).update(forms)
    found = 0
    # The longest first: it fits the fewest titles, so a shorter one cannot take the only title it has.
    for opening in sorted(set(map(_plain, openings)), key=len, reverse=True):
        title = next((title for form in _forms(opening) if len(form) >= MIN_FOUND_CHARS
                      for title, shown in titles.items() if any(text.startswith(form) for text in shown)), None)
        if title is not None:
            del titles[title]
            found += 1
    return found


def take_answer(raw: Any, shown_text: str) -> Tuple[Any, Dict[str, Any]]:
    """Split the answer from a Director reply: (the reply without the two keys, the record's block). Never raises.

    `shown_text` is the candidate block of the attempt, which `found` is checked against. An unreadable reply is
    handed back untouched, for the loop's own handling of a malformed reply; JSON that is not an object is handed
    back parsed, so that the loop refuses it as malformed.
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
            return data, not_answered("unreadable_reply")
        given, listed = data.pop("people", None), data.pop("people_posts", None)
        if given is None:
            return data, not_answered("no_answer")
        if not isinstance(given, str):
            return data, not_answered("unreadable_answer")
        openings = [opening.strip()[:MAX_OPENING_CHARS] for opening in listed if isinstance(opening, str)
                    ][:MAX_OPENINGS] if isinstance(listed, list) else []
        return data, {"status": "ok", "reason": None, "says": given.strip()[:MAX_SAYS_CHARS], "posts": openings,
                      "found": _found(openings, shown_text), "kinds": None, "dropped_at": None}
    except Exception:
        return raw, not_answered("unreadable_reply")


def _chosen_items(chosen_id: Any, clusters: Sequence[Any], links: Optional[Sequence[Any]], extra_group: Any) -> List[Any]:
    chosen = str(chosen_id).strip()
    for link in links or ():
        if str(link.link_id) == chosen:
            return [item for member in link.members for item in member.items]
    for group in (*clusters, *([extra_group] if extra_group is not None else ())):
        if str(group.cluster_id) == chosen:
            return list(group.items)
    raise LookupError("the chosen theme was not shown")


def _kind(item: Any) -> str:
    if is_instagram_item(item):
        return "instagram"
    return "feeds" if getattr(item, "bucket", None) == "ORBIT" else "world"


def finish(
    block: Dict[str, Any], chosen_id: Any, clusters: Optional[Sequence[Any]], links: Optional[Sequence[Any]] = None,
    extra_group: Any = None,
) -> Dict[str, Any]:
    """The block with `kinds`: how many posts of the chosen theme are Instagram, from his feeds or from the world.

    A link counts the posts of its member themes, each once. Never raises; kinds stay None when the theme is not found.
    """
    try:
        seen, kinds = set(), {"instagram": 0, "feeds": 0, "world": 0}
        for item in _chosen_items(chosen_id, list(clusters), links, extra_group):
            key = getattr(item, "url_hash", None) or id(item)
            if key not in seen:
                seen.add(key)
                kinds[_kind(item)] += 1
        return {**block, "kinds": kinds}
    except Exception:
        return {**block, "kinds": None}
