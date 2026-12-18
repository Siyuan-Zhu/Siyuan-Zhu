"""The music catalogue: the tracks we may offer, the vectors of their titles, and the nearest titles.

Only the least the search needs is kept: track id, title, maker id and length. The embedding
model is passed in as a function, so nothing here imports it.
"""

from __future__ import annotations

import re
import unicodedata

MIN_SECONDS = 90
MAX_SECONDS = 900
MIN_TITLE = 4
MAX_TITLE = 80
LICENCES = {
    "https://creativecommons.org/licenses/by/3.0/",
    "https://creativecommons.org/licenses/by/4.0/",
}

# Titles that name a kind of piece, not a piece.
_DULL = re.compile(
    r"^(main |end |opening )?(titles?|credits?|theme|intro(duction)?|outro|prologue|epilogue|finale|overture"
    r"|suite|untitled|track|part|piece|song|improvisation|composition|instrumental|demo|test)\W*\w{0,4}$",
    re.I,
)
# Words and shapes of a working title: mixes, loops, catalogue numbers.
_WORKING = re.compile(
    r"\b(remix|mix|loop|jingle|version|edit|karaoke|ringtone|demo|bpm|sample|beat|remaster(ed)?|vol|op|no|opus)\b\.?"
    r"|\d{3,}|_",
    re.I,
)
_NOTE = re.compile(r"\s*[\(\[](from|feat|album|original|instrumental|remaster|score|extended|bonus|\d{4}).*?[\)\]]", re.I)
_NUMBER = re.compile(r"^\d{1,2}[\s.\-]+")


def _plain(title: str) -> str:
    return _NOTE.sub("", _NUMBER.sub("", title)).strip()


def title_key(title: str) -> str:
    """The title folded for comparing: no accents, no capitals, no punctuation."""
    folded = unicodedata.normalize("NFKD", title).casefold()
    return re.sub(r"\W+", " ", folded).strip()


def shown_title(track: dict) -> str | None:
    """The title as we would show it, or None when the track is not one we may offer."""
    shown = _plain(track["title"])
    if not MIN_SECONDS <= track["seconds"] <= MAX_SECONDS or not MIN_TITLE <= len(shown) <= MAX_TITLE:
        return None
    if track["licence_url"] not in LICENCES or _DULL.match(shown) or _WORKING.search(shown):
        return None
    return shown if re.search("[a-z]{3}", title_key(shown)) else None


def group_by_title(tracks) -> list[dict]:
    """One row for each title, in title order: the title and the tracks that carry it."""
    rows: dict[str, dict] = {}
    seen: set[str] = set()
    for track in tracks:
        shown = shown_title(track)
        if shown is None or track["id"] in seen:
            continue
        seen.add(track["id"])
        row = rows.setdefault(title_key(shown), {"title": shown, "tracks": []})
        row["tracks"].append({"id": track["id"], "maker_id": track["maker_id"], "seconds": track["seconds"]})
    return [rows[key] for key in sorted(rows)]
