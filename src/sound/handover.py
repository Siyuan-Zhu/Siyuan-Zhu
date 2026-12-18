"""The join of the listening page: the edition's private half, the piece and the recording become the public record.

Call join(date) after the piece and the recording are written, or after the night's choice is stored with a reason that
means no music. The answer is the list of public files that changed or went, or one short reason why there is no
record, with the files that went. Commit only the files that the answer names: a temporary file of a join that was
killed can stay in the folder until the next join.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

from src.sound.edition import FONTS, LAYOUTS, NotPlayable, Night, audio, read_night
from src.zeitgeist.soundtrack import (
    FIELDS, PHOTO_PAGE, PHOTO_PROFILE, RECORDING_PATH, SOUNDTRACK_PATH, is_webp, listen_night, load_json, photo_address,
    plain_piece_link, private_text, public_json, read_piece, read_recording,
)

_PUBLICATION = re.compile(r"[0-9a-f]{20}")
_CHECKSUM = re.compile(r"[0-9a-f]{64}")
ROOT = Path(__file__).resolve().parents[2]
FOLDER = "data/listen"
FEED_PATH = "data/pulse_feed.json"
MANIFEST_PATH = "assets/pulse_manifest.json"
# Every reason the edition's half can give; anything else is printed as "other".
HALF_REASONS = frozenset({"no_photograph", "no_address", "no_credit", "no_template", "no_text", "unknown_font",
                          "too_many_lines", "failed"})
# The stored choice of a night ends with one reason. Each of them means a night without music, but for these.
NOT_WITHOUT_MUSIC = frozenset({"started", "chosen", "publish_failed", "withdrawn"})
# The edition's finished plates and the name each gets here; the page builder reads these names.
PLATES = (("assets/daily_pulse_light.webp", ""), ("assets/daily_pulse_dark.webp", "-dark"))
KEEP_DAYS = 365
MAX_PHRASE_LINES = 4

LINE_KEYS = {"text", "align", "x", "base", "size", "tracking", "upper", "font", "weight", "lh", "asc", "desc", "cap"}
COLOUR_KEYS = {"bg", "bg_play", "ink", "quiet", "accent", "word"}
RECORD_KEYS = {
    "schema_version", "date", "word", "phrase", "alt", "template", "centred", "height", "photo_width", "photo_height",
    "lines", "ink", "colours", "photo", "piece", "recording", "publication_id", "plates",
}
# The order of the keys in the public record, at every level.
KEY_ORDER = (
    "schema_version", "date", "word", "phrase", "stop", "alt", "template", "centred", "height", "photo_width", "photo_height",
    "lines", "text", "align", "x", "base", "size", "tracking", "upper", "font", "weight", "lh", "asc", "desc", "cap",
    "ink", "colours", "light", "dark", "bg", "bg_play", "quiet", "accent",
    "photo", "src", "name", "profile", "page",
    "piece", "title", "credit", "maker", "licence", "licence_url", "source", "url",
    "recording", "address", "seconds", "shape", "publication_id", "plates",
)


class Refused(ValueError):
    """A record the page cannot show, with the short reason for the log."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Stopped(str):
    """The reason why a night has no record; removed holds the paths of the old files that went."""

    removed: list[str]

    def __new__(cls, reason: str, removed: list[str] | None = None) -> Stopped:
        stopped = super().__new__(cls, reason)
        stopped.removed = removed or []
        return stopped


def _exact(value: object, names: set[str] | frozenset[str], where: str) -> Mapping:
    if not isinstance(value, dict) or set(value) != set(names):
        raise ValueError(f"{where} must hold exactly the expected keys")
    return value


def check_record(record: object) -> Night:
    """The page's reader, after a check that nothing else than the record can go public with it. Raises ValueError.

    No level holds a key it does not know, no text a private path, no address of the photograph a free text.
    The join runs it before it writes, the export before it copies.
    """
    top = _exact(record, RECORD_KEYS, "the record")
    if private_text(top):
        raise Refused("private_text")
    if type(top["schema_version"]) is not int:
        raise ValueError("unsupported record")
    if not isinstance(top["publication_id"], str) or not _PUBLICATION.fullmatch(top["publication_id"]):
        raise ValueError("publication_id must be 20 hexadecimal characters")
    if not all(isinstance(value, str) and _CHECKSUM.fullmatch(value)
               for value in _exact(top["plates"], {"light", "dark"}, "plates").values()):
        raise ValueError("plates must hold two checksums")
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
    photo = _exact(top["photo"], {"src", "name", "profile", "page"}, "photo")
    if not (photo_address(photo["src"]) and PHOTO_PROFILE.fullmatch(photo["profile"]) and PHOTO_PAGE.fullmatch(photo["page"])):
        raise ValueError("an address of the photograph has another form")
    if top["piece"] is not None or top["recording"] is not None:
        _exact(top["piece"], {"schema_version", *FIELDS}, "piece")
        _exact(top["recording"], {"address", "seconds", "shape"}, "recording")
        if not plain_piece_link(top["piece"]):
            raise ValueError("the piece's address has another form")
    return read_night(record)


def public_record(value: Any) -> Any:
    """A checked record as it goes public: its keys in one order, its numbers with four places at most."""
    if isinstance(value, dict):
        return {key: public_record(value[key]) for key in sorted(value, key=KEY_ORDER.index)}
    if isinstance(value, list):
        return [public_record(part) for part in value]
    if isinstance(value, float):
        value = round(value, 4)
        return int(value) if value.is_integer() else value
    return value


def _paths(day: str) -> list[str]:
    return [f"{FOLDER}/{day}{suffix}" for suffix in (".json", ".webp", "-dark.webp")]


def _remove(root: Path, day: str) -> None:
    """Delete the night's files; a link is deleted itself, never what it points to."""
    for path in _paths(day):
        try:
            (root / path).unlink(missing_ok=True)
        except OSError:
            pass


def _clean(root: Path) -> None:
    """Delete the temporary files that a crash left; they were never in the repository."""
    for path in (root / FOLDER).glob("*.tmp"):
        if listen_night(path.name.removesuffix(".tmp")):
            try:
                path.unlink()
            except OSError:
                continue


def _present(root: Path) -> set[str]:
    """The paths of all listening files that are there."""
    return {f"{FOLDER}/{path.name}" for path in (root / FOLDER).glob("*") if listen_night(path.name)}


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


def _without_music(saved: Any, day: str) -> bool:
    """Whether the night's stored choice has ended and says that there is no music."""
    if not isinstance(saved, dict) or saved.get("kind") != "soundtrack" or saved.get("date") != day:
        return False
    reason = saved.get("reason")
    return isinstance(reason, str) and reason != "" and reason not in NOT_WITHOUT_MUSIC


def _build(root: Path, day: str, half: Mapping, publication_id: str, without_music: bool = False) -> dict:
    """The record but for its plates, or a Refused naming the reason. A night without music has neither piece nor recording."""
    _exact(half, RECORD_KEYS - {"piece", "recording", "publication_id", "plates"}, "the half")
    if half["date"] != day:
        raise ValueError("the half belongs to another night")
    if without_music:
        return {**half, "piece": None, "recording": None, "publication_id": publication_id}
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
    try:
        audio({"address": recording["stream_url"]}, piece)
    except NotPlayable:
        raise Refused("source_not_playable") from None
    loudness = recording["loudness"]
    shape = None if loudness is None else [round(value / 100, 2) for value in loudness]
    return {**half, "piece": piece, "publication_id": publication_id,
            "recording": {"address": recording["stream_url"], "seconds": recording["seconds"], "shape": shape}}


def _plates(root: Path, day: str, publication_id: str) -> list[bytes]:
    """The two finished plates, if the edition's manifest says that they are this night's."""
    try:
        manifest = load_json((root / MANIFEST_PATH).read_bytes())
        digests = [manifest["files"][source] for source, _ in PLATES]
        if (manifest["date"], manifest["publication_id"]) != (day, publication_id):
            raise Refused("no_plate")
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        raise Refused("no_plate") from None
    plates = []
    for (source, _), digest in zip(PLATES, digests):
        path = root / source
        if path.is_symlink() or not path.is_file():
            raise Refused("no_plate")
        raw = path.read_bytes()
        if not is_webp(raw) or hashlib.sha256(raw).hexdigest() != digest:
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
    _put(root / paths[0], public_json(record))
    return paths


def _attempt(day: str, saved: Any, root: Path, feed: Mapping[str, Any], without_music: bool = False) -> list[str] | str:
    if not isinstance(saved, dict) or saved.get("kind") != "listen_half":
        return "no_half"
    publication_id = saved.get("publication_id")
    if not isinstance(publication_id, str) or not publication_id or feed.get(day) != publication_id:
        return "stale_edition"
    half = saved.get("half")
    if not isinstance(half, dict):
        reason = saved.get("reason")
        if not reason:
            return "no_half"
        return reason if isinstance(reason, str) and reason in HALF_REASONS else "other"
    try:
        record = _build(root, day, half, publication_id, without_music)
        plates = _plates(root, day, publication_id)
        record["plates"] = {name: hashlib.sha256(raw).hexdigest() for name, raw in zip(("light", "dark"), plates)}
        check_record(record)
        record = public_record(record)
    except Refused as stop:
        return stop.reason
    except Exception:
        return "record_refused"
    return _write(root, day, record, plates)


def join(day: str, store: Any, root: Path | str = ROOT) -> list[str] | Stopped:
    """Write the public record and copy the plates for the night; the paths that changed or went, or a Stopped reason.

    With no readable feed, for a night that is not the newest in it, or with a store that fails, nothing is touched. For the newest night, every
    refusal deletes its old files, so that a record never outlives the edition or the piece it was made for. Never raises.
    """
    try:
        root = Path(root)
        if not isinstance(day, str) or not listen_night(f"{day}.json"):
            return Stopped("bad_date")
        feed = _feed(root)
        if not feed:
            return Stopped("no_feed")
        if day != max(feed):
            return Stopped("not_the_newest")
        if (root / FOLDER).is_symlink():
            return Stopped("not_written")
        try:
            choice, saved = store.load_run_record(f"soundtrack:{day}"), store.load_run_record(f"listen:{day}")
        except Exception:
            return Stopped("no_answer")
        before = _present(root)
        _clean(root)
        try:
            answer = _attempt(day, saved, root, feed, _without_music(choice, day))
        except Exception:
            answer = "not_written"
        if isinstance(answer, str):
            _remove(root, day)
            _clean(root)
            return Stopped(answer, sorted(before - _present(root)))
        try:
            _prune(root, datetime.date.fromisoformat(day))
        except Exception:
            pass
        return [*answer, *sorted(before - _present(root))]
    except Exception:
        return Stopped("not_written")
