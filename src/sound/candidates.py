"""The candidates of a night, for the private record only: every title that was found, how far it came and why it fell.

A night has one part, a document of its own in a collection of its own: it can be deleted alone, and no reader of the run
records (the edition reads them all) has to load it. It holds track numbers and titles, never a recording or a maker. The
source asks that our copies follow its changes and are kept only as long as they are needed: see remove().

A part store has put(key, bytes), get(key), delete(key) and keys(). The key is the id of the night's own record.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.sound.catalogue import title_key
from src.sound.choice import MAX_TRACKS_PER_TITLE

COLLECTION = "soundtrack_candidates"
# How far a track came.
FOUND, NAMED, LAST_THREE, CHOSEN = "found", "named", "last_three", "chosen"


def rows(titles: Sequence[Mapping[str, Any]], judged: Mapping[str, Optional[str]], record: Mapping[str, Any]) -> List[dict]:
    """One row for each track of each title, in the order in which the titles were found (n, from 1).

    judged holds what the track check said of each track it was asked about, record is the night's own record. why is the
    check's code. A row without one fell where its way ended: a title that was found and not named, a track of a named title
    that was not asked about, or one of the last three that was not picked. chosen is the pick of the third call: how the
    night itself ended, and so whether the piece went out, is the reason that save() keeps beside the rows.
    """
    named = {title_key(title) for title in record.get("titles_named") or ()}
    last = {str(found["track_id"]) for found in record.get("candidates") or ()}
    made = []
    for n, entry in enumerate(titles, 1):
        for track in entry["tracks"][:MAX_TRACKS_PER_TITLE]:
            number = str(track["id"])
            got = (CHOSEN if number == record.get("track_id") else LAST_THREE if number in last
                   else NAMED if title_key(entry["title"]) in named else FOUND)
            made.append({"n": n, "title": entry["title"], "track": number, "got": got, "why": judged.get(number)})
    return made


def _bytes(part: Mapping[str, Any]) -> bytes:
    return json.dumps(part, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def save(parts: Any, key: str, record: Mapping[str, Any], made: Sequence[Mapping[str, Any]]) -> None:
    """Store the part of the night with this record. titles_shown says how many of the titles call 2 could read."""
    head: Dict[str, Any] = {name: record.get(name) for name in ("date", "reason", "titles_shown")}
    parts.put(key, _bytes({**head, "rows": list(made)}))


def load(parts: Any, key: str) -> Optional[dict]:
    """The part of a night, or None for a night that has none."""
    blob = parts.get(key)
    return None if blob is None else json.loads(blob)


def remove(parts: Any, track: Optional[object] = None) -> int:
    """Remove every part, or the rows of one track number from all of them. How many parts changed: 0 when run again.

    It raises what the store raises, so that a take-down never reports a removal that did not happen.
    """
    changed = 0
    for key in parts.keys():
        if track is None:
            parts.delete(key)
        else:
            part = load(parts, key)
            kept = [row for row in part["rows"] if row["track"] != str(track)]
            if len(kept) == len(part["rows"]):
                continue
            parts.put(key, _bytes({**part, "rows": kept}))
        changed += 1
    return changed
