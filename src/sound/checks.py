"""What a track must pass before its piece goes public. Each refusal is a short fixed code.

The choice by questions reads everything about a track again from Jamendo: is it still what the catalogue says, and wordless
(judge_track)? The choice by measure (measured_night.py) trusts the catalogue, which left out what may be sung when it was built,
and asks only whether the play address answers. Both send the track through the checks of the public files (public_files).
"""

from __future__ import annotations

import datetime
from typing import Any, Iterable, Mapping, Optional, Set, Tuple

from src.sound import withdrawn
from src.sound.catalogue import DOLLAR, LICENCES, MAX_SECONDS, MIN_SECONDS, shown_title, title_key
from src.sound.edition import audio
from src.sound.jamendo import TRACK_PAGE, JamendoError
from src.zeitgeist.soundtrack import (
    LICENCES as LICENCE_PAGES, SCHEMA_VERSION, has_hidden_char, private_text, validate_piece, validate_recording,
)

TRACK_NIGHTS = 60
MAKER_NIGHTS = 14
# Tags that mean a voice sings or speaks.
SUNG_TAGS = {"rap", "hiphop", "singersongwriter", "song", "vocal", "vocals", "voice", "choir", "chorus", "opera",
             "spokenword", "acapella"}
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


def public_files(day: str, word: str, live: Mapping[str, Any]) -> Tuple[dict, dict]:
    """The piece and the facts of its recording as they go public, through the checks of the files and of the page that read
    them. Raises ValueError for a track that they refuse."""
    names = {url: name for name, url in LICENCE_PAGES.items()}
    piece = validate_piece({
        "schema_version": SCHEMA_VERSION, "date": day, "word": word, "title": shown_title(live), "credit": "by",
        "maker": live["maker"], "licence": names.get(live["licence_url"]), "licence_url": live["licence_url"],
        "source": "Jamendo", "url": live["url"]})
    recording = validate_recording({
        "schema_version": SCHEMA_VERSION, "date": day, "url": piece["url"], "stream_url": live["stream_url"],
        "seconds": live["seconds"], "loudness": live["loudness"]})
    audio({"address": recording["stream_url"]}, piece)
    if private_text([piece, recording]):
        raise ValueError("private text")
    return piece, recording


_STAND_IN_TRACK = {"title": "Quiet Harbour", "maker": "A Maker", "licence_url": "https://creativecommons.org/licenses/by/4.0/",
                  "seconds": 200,
                  "url": "https://www.jamendo.com/track/1", "loudness": [10] * 120,
                  "stream_url": "https://prod-1.storage.jamendo.com/?trackid=1&format=mp32&from=Ab%2Bc-d"}


def word_fits(word: str) -> bool:
    """Whether the public files would take this word, with a track that they take: asked before the first call is paid for."""
    try:
        public_files("2000-01-01", word, _STAND_IN_TRACK)
    except ValueError:
        return False
    return True


def _fit_for_public(live: Mapping[str, Any]) -> bool:
    """Whether the public files would take this track, whatever the night: the date and the word are stand-ins."""
    try:
        public_files("2000-01-01", "Word", live)
    except ValueError:
        return False
    return True


def judge_track(listed: Mapping[str, Any], jamendo: Any, used_tracks: Set[str], used_makers: Set[str],
                taken_down: Tuple[Set[str], Set[str]] = (set(), set())) -> Optional[str]:
    """None when the track may be offered, else why not. listed holds the catalogue track and its "title".

    taken_down is the marks of withdrawn.checked: the track ids and maker names that may not be offered at all.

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
        # The public files refuse such a title or maker, so this track could only end the night after its calls.
        if has_hidden_char(shown) or has_hidden_char(str(live.get("maker") or "")):
            return "hidden_text"
        if (live["tags"] & SUNG_TAGS or live["lang"] or live["gender"] in SINGER_GENDERS or live["lyrics"]
                or live.get("vocalinstrumental") != "instrumental"):
            return "may_be_sung"
        if withdrawn.names(taken_down, TRACK_PAGE.format(id=track_id), live.get("maker")):
            return "withdrawn"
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
        if not _fit_for_public(live):
            return "not_public"
        return None if jamendo.stream_ok(track_id) else "no_stream"
    except JamendoError:
        return "jamendo_unreachable"
