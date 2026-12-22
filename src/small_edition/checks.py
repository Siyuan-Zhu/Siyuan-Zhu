"""What the writer's text may not hold: words of a stored post, an account name, an address, or other than Latin letters.

The text is compared with every stored post, also those the day left out, because a reader could find any of them.
The searches leave for the photo library, so they are held to more: shorter copied runs, and no word of a post unless
it is an everyday word. A name that a post writes in another script and a search in Latin letters isn't found.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Optional, Sequence, Set, Tuple

from src.zeitgeist.adk_pipeline import _find_non_latin_script_char
from src.zeitgeist.understanding import (
    SOURCE_CHECK_UNAVAILABLE, _handle_pattern, _post_text, _risky_handles, item_handles, source_verdict,
)

COPIED_RUN = 5
SEARCH_RUN = 3
APOSTROPHES = re.compile("['`´′‘’ʼ＇]")
ADDRESS = re.compile(r"@|://|www\.", re.IGNORECASE)
WORDS = re.compile(r"[^\W_]+")
EVERYDAY = frozenset(Path(__file__).with_name("everyday_words.txt").read_text(encoding="utf-8").split())
ENDINGS = (("s", ""), ("es", ""), ("ies", "y"), ("ed", ""), ("ed", "e"), ("ing", ""), ("ing", "e"))
WHOLE_LETTERS = str.maketrans({"ø": "o", "ł": "l", "ı": "i", "đ": "d", "ð": "d", "þ": "th", "æ": "ae", "œ": "oe"})


class CheckUnavailable(ValueError):
    """The edition's own check could not run, so no text can pass it."""


def _plain(text: str) -> str:
    """One spelling for what looks the same: no apostrophes, accents or invisible signs, and lower case."""
    apart = unicodedata.normalize("NFKD", APOSTROPHES.sub("", text))
    return "".join(char for char in apart if unicodedata.category(char) not in ("Cf", "Mn")).casefold().translate(WHOLE_LETTERS)


def _runs(text: str, length: int = COPIED_RUN) -> Set[Tuple[str, ...]]:
    found = WORDS.findall(_plain(text))
    return {tuple(found[start:start + length]) for start in range(len(found) - length + 1)}


def _stored_text(item: Any) -> str:
    return f"{item.title}\n{item.summary}"


def _bases(word: str) -> Set[str]:
    """The word and what it may be a form of."""
    cut = {word[:-len(ending)] + instead for ending, instead in ENDINGS if word.endswith(ending) and len(word) > len(ending) + 2}
    return {word} | cut | {base[:-1] for base in cut if base[-1:] == base[-2:-1]}


def _tells_a_word(search: str, stored: Sequence[Any]) -> bool:
    """Whether a search holds an account name, or a word that is not an everyday one and stands anywhere in a post, also
    inside a tag, a link or a longer word."""
    names = _handles(stored)
    everything = _plain("\n".join([*map(_stored_text, stored), *names]))
    alone = set(WORDS.findall(everything))
    for word in WORDS.findall(_plain(search)):
        bases = _bases(word)
        if bases & names or not bases & EVERYDAY and any(base in (everything if len(base) > 3 else alone) for base in bases):
            return True
    return False


def _handles(stored: Sequence[Any]) -> Set[str]:
    return {handle for item in stored for handle in item_handles(item)}


def _copied(stored: Sequence[Any]) -> Set[Tuple[str, ...]]:
    """The runs of every post as stored, and as shown: without its links, words on both sides of one stand together."""
    return set().union(*(_runs(_stored_text(item)) | _runs(_post_text(item)) for item in stored))


def _other_than_latin(text: str) -> bool:
    return bool(_find_non_latin_script_char(text)) or any(unicodedata.category(char) == "Cf" for char in text)


def text_refusal(fields: Mapping[str, str], shown: Sequence[Any], stored: Sequence[Any]) -> Optional[str]:
    """Why a named text cannot be used, as a fixed sentence, or None."""
    copied = _copied(stored)
    names = [_handle_pattern(name) for name in _risky_handles(sorted(_handles(stored)))]
    for field, text in fields.items():
        if _other_than_latin(text):
            return f"The {field} must have Latin letters only."
        if ADDRESS.search(text):
            return f"The {field} holds an address."
        if _runs(text) & copied:
            return f"The {field} repeats words of a post."
        if any(name.search(text) for name in names):
            return f"The {field} names an account."
        # The edition's check also finds a name written as separate words. Over every stored post that would refuse
        # common words, so it runs over the shown posts, as in the edition.
        _, reason = source_verdict([text], [SimpleNamespace(items=list(shown))])
        if reason == SOURCE_CHECK_UNAVAILABLE:
            raise CheckUnavailable("The check against the posts could not run")
        if reason:
            return f"The {field} copies or names a source."
    return None


def search_refusal(searches: Sequence[str], shown: Sequence[Any], stored: Sequence[Any]) -> Optional[str]:
    """Why the searches cannot leave, or None: a name, a rare word or a run of a post, or even three words in a row from a shown one."""
    copied = _copied(stored)
    told = set().union(*(_runs(_post_text(item), SEARCH_RUN) for item in shown))
    for search in searches:
        if _other_than_latin(search):
            return "The searches must have Latin letters only."
        if _runs(search) & copied or _runs(search, SEARCH_RUN) & told:
            return "A search repeats words of a post."
        if _tells_a_word(search, stored):
            return "A search holds a name or a rare word. Use everyday words only."
    return None
