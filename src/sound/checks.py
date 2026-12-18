"""The live check of one track before it may be offered: is it still what the catalogue says, and wordless?

Each refusal is a short fixed code. The catalogue is a week old at most, so everything is read again from Jamendo.
"""

from __future__ import annotations

import datetime
from typing import Any, Iterable, Mapping, Optional, Set, Tuple

from src.sound.catalogue import DOLLAR, LICENCES, MAX_SECONDS, MIN_SECONDS, shown_title, title_key
from src.sound.jamendo import JamendoError

TRACK_NIGHTS = 60
MAKER_NIGHTS = 14
# Tags that mean a voice sings or speaks.
SUNG_TAGS = {"rap", "hiphop", "singersongwriter", "song", "vocal", "vocals", "voice", "choir", "chorus", "opera",
             "spokenword", "acapella", "gospel"}
SINGER_GENDERS = {"male", "female"}


def recently_used(records: Iterable[Mapping[str, Any]], today: datetime.date) -> Tuple[Set[str], Set[str]]:
    """The track ids published in the last 60 nights and the maker ids in the last 14, from the night records."""
    tracks: Set[str] = set()
    makers: Set[str] = set()
    for record in records:
        try:
            days = (today - datetime.date.fromisoformat(str(record.get("date")))).days
        except ValueError:
            continue
        if record.get("reason") != "chosen" or not 1 <= days <= TRACK_NIGHTS:
            continue
        if record.get("track_id"):
            tracks.add(str(record["track_id"]))
        if record.get("maker_id") and days <= MAKER_NIGHTS:
            makers.add(str(record["maker_id"]))
    return tracks, makers


def judge_track(listed: Mapping[str, Any], jamendo: Any, used_tracks: Set[str],
                used_makers: Set[str]) -> Optional[str]:
    """None when the track may be offered, else why not. listed holds the catalogue track and its "title".

    jamendo needs live_track(id) and stream_ok(id). The stream is asked last, so a refusal costs no extra request.
    """
    track_id = str(listed["id"])
    try:
        live = jamendo.live_track(track_id)
        if live is None:
            return "gone"
        if live["licence_url"] not in LICENCES:
            return "licence"
        if not MIN_SECONDS <= live["seconds"] <= MAX_SECONDS:
            return "length"
        shown = shown_title(live)
        if shown is None or title_key(shown) != title_key(listed["title"]):
            return "title_changed"
        if (live["tags"] & SUNG_TAGS or live["lang"] or live["gender"] in SINGER_GENDERS or live["lyrics"]
                or live.get("vocalinstrumental") != "instrumental"):
            return "may_be_sung"
        if DOLLAR in str(live.get("maker") or ""):
            return "maker_name"
        if not live["loudness"]:
            return "no_loudness"
        if track_id in used_tracks:
            return "track_recent"
        if str(live["maker_id"]) in used_makers or str(listed["maker_id"]) in used_makers:
            return "maker_recent"
        if not live.get("stream_url"):
            return "no_stream"
        return None if jamendo.stream_ok(track_id) else "no_stream"
    except JamendoError:
        return "jamendo_unreachable"
