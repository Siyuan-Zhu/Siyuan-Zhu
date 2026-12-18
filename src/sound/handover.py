"""The join of the listening page: the edition's private half, the piece and the recording become the public record.

The nightly choice calls join(date) after it has written the piece and the recording. The answer is the list of
public files to push, or one short reason why there are none.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping
from urllib.parse import urlsplit

from src.sound.edition import FONTS, LAYOUTS, RECORDING_HOSTS, Night, read_night
from src.zeitgeist.soundtrack import (
    FIELDS, RECORDING_PATH, SOUNDTRACK_PATH, is_webp, listen_night, read_piece, read_recording,
)

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ROOT = Path(__file__).resolve().parents[2]
FOLDER = "data/listen"
FEED_PATH = "data/pulse_feed.json"
# The edition's finished plates and the name each gets here; the page builder reads these names.
PLATES = (("assets/daily_pulse_light.webp", ""), ("assets/daily_pulse_dark.webp", "-dark"))
KEEP_DAYS = 365
MAX_PHRASE_LINES = 4

LINE_KEYS = {"text", "align", "x", "base", "size", "tracking", "upper", "font", "weight", "lh", "asc", "desc", "cap"}
COLOUR_KEYS = {"bg", "bg_play", "ink", "quiet", "accent", "word"}
RECORD_KEYS = {
    "schema_version", "date", "word", "phrase", "alt", "template", "centred", "height", "photo_width", "photo_height",
    "lines", "ink", "colours", "photo", "piece", "recording", "publication_id",
}


class Refused(ValueError):
    """A record the page cannot show, with the short reason for the log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _exact(value: object, names: set[str] | frozenset[str], where: str) -> Mapping:
    if not isinstance(value, dict) or set(value) != set(names):
        raise ValueError(f"{where} must hold exactly the expected keys")
    return value


def check_record(record: object) -> Night:
    """The page's reader, after a check that no level holds a key it does not know. Raises ValueError."""
    top = _exact(record, RECORD_KEYS, "the record")
    lines = _exact(top["lines"], {"word", "phrase"}, "lines")
    phrase = lines["phrase"]
    if not isinstance(phrase, list):
        raise ValueError("the phrase lines must be a list")
    if len(phrase) > MAX_PHRASE_LINES:
        raise Refused("too_many_lines")
    for line in (lines["word"], *phrase):
        font = _exact(line, LINE_KEYS, "a line")["font"]
        if not isinstance(font, str) or font not in FONTS:
            raise Refused("unknown_font")
    if top["ink"] is not None:
        _exact(top["ink"], {"word", "phrase", "stop"}, "ink")
    if (LAYOUTS.get(top["template"]) == "photo") != (top["ink"] is not None):
        raise ValueError("ink belongs to the layouts that set the lettering on the photograph, and to them only")
    for theme in _exact(top["colours"], {"light", "dark"}, "colours").values():
        _exact(theme, COLOUR_KEYS, "a colour set")
    _exact(top["photo"], {"src", "name", "profile", "page"}, "photo")
    _exact(top["piece"], {"schema_version", *FIELDS}, "piece")
    _exact(top["recording"], {"address", "seconds", "shape"}, "recording")
    return read_night(record)


def _paths(day: str) -> list[str]:
    return [f"{FOLDER}/{day}{suffix}" for suffix in (".json", ".webp", "-dark.webp")]


def _remove(root: Path, day: str) -> None:
    """Delete the night's files; a link is deleted itself, never what it points to."""
    for path in _paths(day):
        try:
            (root / path).unlink(missing_ok=True)
        except OSError:
            pass


def _prune(root: Path, today: datetime.date) -> None:
    """Delete the files of nights older than a year: plain files with a night's name only."""
    limit = today - datetime.timedelta(days=KEEP_DAYS)
    for path in (root / FOLDER).iterdir():
        stamp = listen_night(path.name)
        try:
            if stamp and datetime.date.fromisoformat(stamp) < limit and path.is_file() and not path.is_symlink():
                path.unlink()
        except OSError:
            continue


def _feed(root: Path) -> dict[str, Any]:
    """The public feed's publication id for each of its dates; empty when it cannot be read."""
    try:
        entries = json.loads((root / FEED_PATH).read_text(encoding="utf-8"))["entries"]
        return {entry["date"]: entry.get("publication_id") for entry in reversed(entries)
                if isinstance(entry["date"], str) and listen_night(entry["date"] + ".json")}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def _build(root: Path, day: str, half: Mapping, publication_id: str) -> dict:
    """The record, or a Refused naming the reason."""
    _exact(half, RECORD_KEYS - {"piece", "recording", "publication_id"}, "the half")
    try:
        piece = read_piece(root / SOUNDTRACK_PATH)
    except (OSError, ValueError, RecursionError):
        raise Refused("no_piece") from None
    if piece["date"] != day or piece["word"].casefold() != str(half.get("word", "")).casefold():
        raise Refused("no_piece")
    try:
        recording = read_recording(root / RECORDING_PATH)
    except (OSError, ValueError, RecursionError):
        raise Refused("no_recording") from None
    if recording["date"] != day or recording["url"] != piece["url"]:
        raise Refused("no_recording")
    if RECORDING_HOSTS.get(urlsplit(recording["stream_url"]).netloc) != piece["source"]:
        raise Refused("source_not_playable")
    loudness = recording["loudness"]
    shape = None if loudness is None else [round(value / 100, 2) for value in loudness]
    return {**half, "piece": piece, "publication_id": publication_id,
            "recording": {"address": recording["stream_url"], "seconds": recording["seconds"], "shape": shape}}


def _plates(root: Path) -> list[bytes]:
    plates = []
    for source, _ in PLATES:
        path = root / source
        if path.is_symlink() or not path.is_file():
            raise Refused("no_plate")
        raw = path.read_bytes()
        if not is_webp(raw):
            raise Refused("no_plate")
        plates.append(raw)
    return plates


def _put(path: Path, content: bytes) -> None:
    """Write beside the target under a temporary name, then rename: never through a link, never half a file."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.unlink(missing_ok=True)
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _write(root: Path, day: str, record: dict, plates: list[bytes]) -> list[str]:
    """Old files out, the plates in, the record last: a record never stands without its plates."""
    paths = _paths(day)
    (root / FOLDER).mkdir(parents=True, exist_ok=True)
    _remove(root, day)
    for path, raw in zip(paths[1:], plates):
        _put(root / path, raw)
    _put(root / paths[0], (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return paths


def _attempt(day: str, saved: Any, root: Path, feed: Mapping[str, Any]) -> list[str] | str:
    if not isinstance(saved, dict) or saved.get("kind") != "listen_half":
        return "no_half"
    publication_id = saved.get("publication_id")
    if not isinstance(publication_id, str) or not publication_id or feed.get(day) != publication_id:
        return "stale_edition"
    half = saved.get("half")
    if not isinstance(half, dict):
        reason = saved.get("reason")
        return reason if isinstance(reason, str) and reason else "no_half"
    try:
        record = _build(root, day, half, publication_id)
        check_record(record)
        plates = _plates(root)
    except Refused as stop:
        return stop.reason
    except Exception:
        return "record_refused"
    return _write(root, day, record, plates)


def join(day: str, store: Any, root: Path | str = ROOT) -> list[str] | str:
    """Write the public record and copy the plates for the night; the paths written, or the reason there are none.

    A night that is not the newest in the feed is left alone. For the newest night, every refusal deletes its
    old files, so that a record never outlives the edition or the piece it was made for. Never raises.
    """
    root = Path(root)
    if not _DATE.fullmatch(day):
        return "bad_date"
    try:
        today = datetime.date.fromisoformat(day)
    except ValueError:
        return "bad_date"
    feed = _feed(root)
    if feed and day < max(feed):
        return "not_the_newest"
    if (root / FOLDER).is_symlink():
        return "not_written"
    try:
        answer = _attempt(day, store.load_run_record(f"listen:{day}"), root, feed)
    except OSError:
        answer = "not_written"
    if isinstance(answer, str):
        _remove(root, day)
        return answer
    try:
        _prune(root, today)
    except OSError:
        pass
    return answer
