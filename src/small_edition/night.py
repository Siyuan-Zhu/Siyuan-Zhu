"""One night of the small edition, from the stored posts to a word, a line and a photograph. It stores nothing."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, Mapping, Optional, Sequence

from .photograph import Photograph, Row, choose_photograph, picture_part
from .view import DayView, view_of_the_day
from .words import Words, write_words


@dataclass(frozen=True)
class SmallEdition:
    view: DayView
    words: Words
    photograph: Photograph

    def private_record(self) -> Dict[str, Any]:
        """Why this edition: the posts that the writer saw, by their ids, and what the word rests on. Private."""
        return {
            "word": self.words.word, "line": self.words.line, "reading": self.words.reading,
            "searches": list(self.words.searches), "rests_on": list(self.words.rests_on),
            "shown_posts": [str(post.item.url_hash) for post in self.view.shown],
            "photo_id": str(self.photograph.row["photo_id"]),
            "numbers": self.numbers(),
        }

    def numbers(self) -> Dict[str, Any]:
        """Numbers only, fit for a public log."""
        rests = [self.view.shown[number - 1] for number in self.words.rests_on]
        return {
            "hours": self.view.hours, "posts": len(self.view.posts), "left_out": self.view.left_out,
            "sources": self.view.sources,
            "shown": len(self.view.shown), "alone": round(self.view.alone, 3), "orbit": round(self.view.orbit, 3),
            "rests_on": len(rests), "rests_on_share": round(sum(post.share for post in rests), 3),
            "writing_calls": self.words.calls, "looks": self.photograph.looks, "photos_seen": self.photograph.seen,
        }


def small_edition(
    items: Sequence[Any], end: datetime, *, client: Any, writer: str, judge: str, used_words: Sequence[str],
    used_photos: Sequence[str], search: Callable[[str, int], Sequence[Row]],
    evidence: Callable[[Row], Optional[Mapping[str, Any]]], part: Callable[[bytes], Any] = picture_part,
) -> Optional[SmallEdition]:
    """The night's edition, or None when no photograph carries it. No day and no words raise.
    An error of the client passes through; it can hold text of the request, so a public log gets only its type.

    `writer` and `judge` are the models for the words and for the photograph. `end` is the moment the public edition was made, so that both read the same day.
    """
    view = view_of_the_day(items, end)
    words = write_words(view, items, used_words, client=client, model=writer)
    photograph = choose_photograph(words, client=client, model=judge, search=search, evidence=evidence,
                                   used_photos=used_photos, part=part)
    return None if photograph is None else SmallEdition(view, words, photograph)
