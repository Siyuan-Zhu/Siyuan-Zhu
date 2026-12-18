"""The join of the listening page: the edition's private half, the piece and the recording become the public record.

The nightly choice calls join(date) after it has written the piece and the recording. The answer is the list of
public files to push, or one short reason why there are none.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import shutil
from typing import Any, Mapping
from urllib.parse import urlsplit

from src.sound.edition import FONTS, RECORDING_HOSTS, Night, read_night
from src.zeitgeist.soundtrack import FIELDS, RECORDING_PATH, SOUNDTRACK_PATH, read_piece, read_recording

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
        if _exact(line, LINE_KEYS, "a line")["font"] not in FONTS:
            raise Refused("unknown_font")
    if top["ink"] is not None:
        _exact(top["ink"], {"word", "phrase", "stop"}, "ink")
    for theme in _exact(top["colours"], {"light", "dark"}, "colours").values():
        _exact(theme, COLOUR_KEYS, "a colour set")
    _exact(top["photo"], {"src", "name", "profile", "page"}, "photo")
    _exact(top["piece"], {"schema_version", *FIELDS}, "piece")
    _exact(top["recording"], {"address", "seconds", "shape"}, "recording")
    return read_night(record)


def _paths(day: str) -> list[str]:
    return [f"{FOLDER}/{day}{suffix}" for suffix in (".json", ".webp", "-dark.webp")]


def _remove(root: Path, day: str) -> None:
    for path in _paths(day):
        (root / path).unlink(missing_ok=True)


def _prune(root: Path, today: datetime.date) -> None:
    """Delete the files of nights older than a year."""
    limit = today - datetime.timedelta(days=KEEP_DAYS)
    for path in (root / FOLDER).glob("*"):
        try:
            stamp = datetime.date.fromisoformat(path.name[:10])
        except ValueError:
            continue
        if path.suffix in {".json", ".webp"} and stamp < limit:
            path.unlink(missing_ok=True)


def _published(root: Path, day: str) -> str | None:
    """The publication id of the day's entry in the public feed, or None."""
    try:
        entries = json.loads((root / FEED_PATH).read_text(encoding="utf-8"))["entries"]
        found = [entry["publication_id"] for entry in entries if entry["date"] == day]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return found[0] if len(found) == 1 and isinstance(found[0], str) else None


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


def _write(root: Path, day: str, record: dict) -> list[str]:
    """Plates first, the record last: a record never stands without its plates."""
    paths = _paths(day)
    (root / FOLDER).mkdir(parents=True, exist_ok=True)
    for (source, _), path in zip(PLATES, paths[1:]):
        shutil.copyfile(root / source, root / path)
    target = root / paths[0]
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, target)
    return paths


def join(day: str, store: Any, root: Path | str = ROOT) -> list[str] | str:
    """Write the public record and copy the plates for the night; the paths written, or the reason there are none.

    Nothing is written for a refusal. A record of the same date from another publication is deleted.
    """
    root = Path(root)
    try:
        date = datetime.date.fromisoformat(day)
    except ValueError:
        return "bad_date"
    saved = store.load_run_record(f"listen:{day}")
    if not isinstance(saved, dict) or saved.get("kind") != "listen_half":
        return "no_half"
    if saved.get("publication_id") != _published(root, day):
        _remove(root, day)
        return "stale_edition"
    half = saved.get("half")
    if not isinstance(half, dict):
        reason = saved.get("reason")
        return reason if isinstance(reason, str) and reason else "no_half"
    try:
        record = _build(root, day, half, saved["publication_id"])
        check_record(record)
        if not all((root / source).is_file() for source, _ in PLATES):
            raise Refused("no_plate")
    except Refused as stop:
        return stop.reason
    except ValueError:
        return "record_refused"
    paths = _write(root, day, record)
    _prune(root, date)
    return paths
