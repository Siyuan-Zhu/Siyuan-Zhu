"""The people question: the Director says in its own words what the people in the chosen theme are going through.

Text in, text out. Nothing here calls a provider, writes to a store or prints. The answer rides in the Director's
own reply and is kept only in the private run record; it holds back no theme, word or edition, and it names no
kind of event, group or tone.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from . import notice
from .run_record import is_instagram_item

SWITCH_ENV = "ZEITGEIST_PEOPLE"
RECORD = "people"
# The answer is one or two sentences; a longer one is cut, so a runaway reply cannot make the record too large.
MAX_SAYS_CHARS = 400
MAX_OPENINGS = 5
MAX_OPENING_CHARS = 200
# A shorter opening can begin a title by chance. In bytes, so that a script with short words is not undercounted.
MIN_FOUND_BYTES = 10
# As many words in a row as the check for copies from posts looks at.
REPEATED_WORDS = 5
RETURN_LINE = "\nReturn JSON with keys"
# The two keys stand in the key list where the paragraph wants the answer: before the word.
FIRST_WORD_KEYS = "word, gloss"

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
    return {"status": "not_answered", "reason": reason, "says": None, "posts": [], "found": 0, "kinds": None}


class Question:
    """The people question of one main pass. It goes into the first request and into no other, so a reply that is
    refused, for whatever reason, is asked again with today's request and the night makes no more calls than today.
    """

    def __init__(self, on: bool) -> None:
        self.on = self._open = on
        # Whether the last request sent was the one with the question.
        self._asked = False
        self._answer = not_answered("no_director_reply")

    def put(self, request: str) -> str:
        """The request as it is sent. Never raises: a request that cannot take the paragraph goes out as it is."""
        self._asked, self._open = self._open, False
        if self._asked:
            try:
                # Stands until the reply is read; a later request of the night is sent without the question.
                self._answer = not_answered("asked_request_failed")
                return add(request)
            except Exception:
                self._asked, self._answer = False, not_answered("not_asked")
        return request

    def take(self, raw: Any, *shown: Any) -> Any:
        """The reply without the answer, which is kept also when the reply is refused later."""
        if self._asked:
            raw, self._answer = take_answer(raw, *shown)
        return raw

    def answer(self, accepted: bool) -> Dict[str, Any]:
        """The record's block; `accepted` says that the last reply became the commission."""
        return {**self._answer, "published_reply": accepted and self._asked}


def add(prompt: str) -> str:
    """The prompt with the paragraph just before its last "Return JSON with keys" line, and the two keys in that line.

    The line comes after the evidence, so the last one is the instruction, and a prompt that the notice
    instructions changed still ends with their list line. Raises ValueError when there is none or it does not
    name the word, so the caller keeps the prompt it had.
    """
    at = prompt.rfind(RETURN_LINE) + 1
    keys = prompt.find(FIRST_WORD_KEYS, at)
    if at == 0 or keys < 0:
        raise ValueError("the prompt has no return line with the word")
    return prompt[:at] + PARAGRAPH + prompt[at:keys] + "people, people_posts, " + prompt[keys:]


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
        title = next((title for form in _forms(opening) if len(form.encode("utf-8", "replace")) >= MIN_FOUND_BYTES
                      for title, shown in titles.items() if any(text.startswith(form) for text in shown)), None)
        if title is not None:
            del titles[title]
            found += 1
    return found


def take_answer(
    raw: Any, shown_text: str, clusters: Optional[Sequence[Any]] = (), links: Optional[Sequence[Any]] = None,
    extra_group: Any = None,
) -> Tuple[Any, Dict[str, Any]]:
    """Split the answer from a Director reply: (the reply without the two keys, the record's block). Never raises.

    `shown_text` is the candidate block of the request, which `found` is checked against; the groups are what it
    showed, and `kinds` counts the posts of the one this reply chose, published or not. An unreadable reply is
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
        kinds = _kinds(data.get("selected_cluster_id", "cluster_0"), clusters, links, extra_group)
        if not isinstance(given, str):
            return data, {**not_answered("no_answer" if given is None else "unreadable_answer"), "kinds": kinds}
        openings = [opening.strip()[:MAX_OPENING_CHARS] for opening in listed if isinstance(opening, str)
                    ][:MAX_OPENINGS] if isinstance(listed, list) else []
        return data, {"status": "ok", "reason": None, "says": given.strip()[:MAX_SAYS_CHARS], "posts": openings,
                      "found": _found(openings, shown_text), "kinds": kinds}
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


def _kinds(chosen_id: Any, clusters: Any, links: Optional[Sequence[Any]], extra_group: Any) -> Optional[Dict[str, int]]:
    """How many posts of the chosen theme are Instagram, from his feeds or from the world; None when it was not shown.

    A link counts the posts of its member themes, each once. Never raises.
    """
    try:
        seen, kinds = set(), {"instagram": 0, "feeds": 0, "world": 0}
        for item in _chosen_items(chosen_id, clusters, links, extra_group):
            key = getattr(item, "url_hash", None) or id(item)
            if key not in seen:
                seen.add(key)
                kinds[_kind(item)] += 1
        return kinds
    except Exception:
        return None


def repeats(block: Mapping[str, Any], fields: Sequence[str]) -> bool:
    """Whether five words in a row of the sentence stand in one of the public fields. It is noted, never a refusal."""
    def runs(text: Any) -> set:
        words = re.findall(r"[\w']+", str(text or "").casefold().replace(chr(0x2019), "'"))
        return {tuple(words[at:at + REPEATED_WORDS]) for at in range(len(words) - REPEATED_WORDS + 1)}

    said = runs(block.get("says"))
    return any(said & runs(field) for field in fields)
