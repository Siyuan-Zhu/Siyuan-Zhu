"""The take-downs of music, as the night's choice reads them and as the join reads them: one rule for both.

The take-down tool (it is not on this branch) keeps one private record for each night whose music was taken down: of kind "music_withdrawn" when the
night keeps its page, of kind "page_withdrawn" when the whole page went. Either names the track page and the maker. A track or a
maker named in any of them is never offered again, however long ago.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Mapping, Set, Tuple

KIND = "music_withdrawn"
PAGE_KIND = "page_withdrawn"
KINDS = (KIND, PAGE_KIND)
RECORD_LIMIT = 500
_TRACK_PAGE = re.compile(r"/track/([0-9]{1,12})(?:/|\Z)")

Marks = Tuple[Set[str], Set[str]]


def _folded(maker: object) -> str:
    """A maker's name for comparing: one form of the letters (composed), no capitals, and one plain space wherever there was any space."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", " ".join(str(maker or "").split())).casefold())


def withdrawn_marks(records: Iterable[Mapping[str, Any]]) -> Marks:
    """The track ids and the maker names (folded) of the pieces taken down. Never used again, however long ago."""
    tracks: Set[str] = set()
    makers: Set[str] = set()
    for record in records:
        page = _TRACK_PAGE.search(str(record.get("track") or ""))
        if page:
            tracks.add(page[1])
        if isinstance(record.get("maker"), str) and _folded(record["maker"]):
            makers.add(_folded(record["maker"]))
    return tracks, makers


def load_marks(store: Any) -> Marks:
    """The marks of every take-down in the store. Raises whatever the store raises: a caller that cannot read them offers nothing."""
    return withdrawn_marks([record for kind in KINDS for record in store.load_run_records(kind=kind, limit=RECORD_LIMIT)])


def names(marks: Marks, track_page: object, maker: object) -> bool:
    """Whether a take-down names this track page or this maker."""
    page = _TRACK_PAGE.search(str(track_page or ""))
    return bool(page and page[1] in marks[0]) or _folded(maker) in marks[1]
