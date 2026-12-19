"""The join of the listening page: the edition's private half, the piece and the recording become the public record.

Call join(date) after the piece and the recording are written, or after the night's choice is stored with a reason that
means no music. The answer is the list of the three public files that were written, or one short reason why there is no
new record. A refusal touches nothing: this module never deletes a night. Commit only the files that the answer names.

The half holds no text. The word, the phrase and the photograph's credit come from the public feed.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any, Iterator, Mapping

from src.sound import withdrawn
from src.sound.edition import NotPlayable, Night, audio, read_night
from src.zeitgeist.soundtrack import (
    FIELDS, RECORDING_PATH, SOUNDTRACK_PATH, clean_text, is_webp, listen_night, load_json, private_text, public_json,
    read_piece, read_recording,
)

_PUBLICATION = re.compile(r"[0-9a-f]{20}")
_CHECKSUM = re.compile(r"[0-9a-f]{64}")
ROOT = Path(__file__).resolve().parents[2]
FOLDER = "data/listen"
FEED_PATH = "data/pulse_feed.json"
MANIFEST_PATH = "assets/pulse_manifest.json"
# The private records that a take-down keeps (kept by the take-down tool, which is not on this branch): one for a night, and one for all of Jamendo.
WITHDRAWN = "withdrawn:{day}"
JAMENDO_WITHDRAWN = "withdrawn:all-jamendo"
# Every reason the edition's half can give; anything else is printed as "other".
HALF_REASONS = frozenset({"no_photograph", "no_address", "no_template", "no_text", "unknown_font", "too_many_lines", "failed"})
# The stored choice of a night has one reason. These three mean that it has not ended with no piece: it has only started,
# or a piece exists and its publishing is not finished.
NOT_ENDED = frozenset({"started", "chosen", "publish_failed"})
# Any other reason is an ended choice without a piece, and the front page shows the newest night in every case, so a night
# without a record gets its page without music. Only these reasons mean that the choice looked and found no music; they
# may take the music out of a record that has it. After every other reason (a failure, a time-out, a limit, a reason that is
# new) a record that is there stays exactly as it is.
WITHOUT_MUSIC = frozenset({"nothing_unsaid", "quote_not_found", "no_title_fits", "none_fits", "none_passed_checks"})
# The edition's finished plates and the name each gets here; the page builder reads these names.
PLATES = (("assets/daily_pulse_light.webp", ""), ("assets/daily_pulse_dark.webp", "-dark"))

LINE_KEYS = {"text", "align", "x", "base", "size", "tracking", "upper", "font", "weight", "lh", "asc", "desc", "cap"}
COLOUR_KEYS = {"bg", "bg_play", "ink", "quiet", "accent", "word"}
RECORD_KEYS = {
    "schema_version", "date", "word", "phrase", "template", "centred", "height", "photo_width", "photo_height",
    "lines", "ink", "colours", "photo", "piece", "recording", "publication_id", "plates",
}
# The half's own values that go into the record as they are; src is the photograph's address.
HALF_KEYS = {"template", "centred", "height", "photo_width", "photo_height", "ink", "colours"}
# The order of the keys in the public record, at every level.
KEY_ORDER = (
    "schema_version", "date", "word", "phrase", "stop", "template", "centred", "height", "photo_width", "photo_height",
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


def _exact(value: object, names: set[str] | frozenset[str], where: str) -> Mapping:
    if not isinstance(value, dict) or set(value) != set(names):
        raise ValueError(f"{where} must hold exactly the expected keys")
    return value


def check_record(record: object) -> Night:
    """The page's reader, and a check that nothing else than the record can go public with it. Raises ValueError.

    No level holds a key it does not know, and no text a private path, address or key. The join runs it before it
    writes, the export before it copies, and the page builder before it builds.
    """
    top = _exact(record, RECORD_KEYS, "the record")
    night = read_night(record)
    if not isinstance(top["publication_id"], str) or not _PUBLICATION.fullmatch(top["publication_id"]):
        raise ValueError("publication_id must be 20 hexadecimal characters")
    if not all(isinstance(value, str) and _CHECKSUM.fullmatch(value)
               for value in _exact(top["plates"], {"light", "dark"}, "plates").values()):
        raise ValueError("plates must hold two checksums")
    for line in (top["lines"]["word"], *_exact(top["lines"], {"word", "phrase"}, "lines")["phrase"]):
        _exact(line, LINE_KEYS, "a line")
    if night.ink:
        _exact(top["ink"], {"word", "phrase", "stop"}, "ink")
    elif top["ink"] is not None:
        raise ValueError("ink belongs to the layouts that set the lettering on the photograph, and to them only")
    _exact(top["photo"], {"src", "name", "profile", "page"}, "photo")
    if night.piece:
        _exact(top["recording"], {"address", "seconds", "shape"}, "recording")
    if private_text(top):
        raise Refused("private_text")
    return night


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


def feed_values(entry: Mapping) -> dict[str, str]:
    """The five values of a page that the edition has already published, from its entry in the public feed."""
    names = {"word": "artwork_title", "phrase": "gloss", "name": "unsplash_photographer", "profile": "unsplash_profile_url",
             "page": "artwork_url"}
    return {name: clean_text(entry.get(field)) for name, field in names.items()}


def record_values(record: Mapping) -> dict[str, str]:
    """The same five values as the record has them."""
    photo = record["photo"]
    return {"word": record["word"], "phrase": record["phrase"], **{name: photo[name] for name in ("name", "profile", "page")}}


def _feed(root: Path) -> dict[str, Any]:
    """The public feed's entry for each of its dates; empty when it cannot be read."""
    try:
        entries = json.loads((root / FEED_PATH).read_text(encoding="utf-8"))["entries"]
        return {entry["date"]: entry for entry in reversed(entries)
                if isinstance(entry["date"], str) and listen_night(entry["date"] + ".json")}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}


def _ended_with(saved: Any, day: str) -> str | None:
    """The reason of the night's stored choice when it has ended without a piece; None when it is missing, not this night's,
    unreadable, not ended, or ended with a piece."""
    if not isinstance(saved, dict) or saved.get("kind") != "soundtrack" or saved.get("date") != day:
        return None
    reason = saved.get("reason")
    return reason if isinstance(reason, str) and reason != "" and reason not in NOT_ENDED else None


def _phrase_lines(raw: list, phrase: str) -> Iterator[dict]:
    """The half's lines with the words of the public phrase put back on them, as many on each as the half counted."""
    words = phrase.split()
    for line in raw:
        count = _exact(line, LINE_KEYS - {"text"} | {"words"}, "a line of the phrase")["words"]
        if type(count) is not int or not 0 < count <= len(words):
            raise ValueError("the word counts are not those of the phrase")
        yield {**{key: value for key, value in line.items() if key != "words"}, "text": " ".join(words[:count])}
        del words[:count]  # a word left over is found by the reader, which compares the lines with the phrase


class Unreadable(Refused):
    """The take-downs of music cannot be read, so no music is offered."""

    def __init__(self) -> None:
        super().__init__("no_answer")


class BrokenPiece(Refused):
    """There is a piece file for the night, but it cannot be read or is not a piece. That is not the same as no piece."""

    def __init__(self) -> None:
        super().__init__("no_piece")


NO_TAKE_DOWNS: withdrawn.Marks = (set(), set())


def _taken_down(piece: Mapping, jamendo_withdrawn: bool, marks: withdrawn.Marks | None) -> str | None:
    """The reason when a take-down names this piece, else None; also None for marks that could not be read."""
    if jamendo_withdrawn and piece["source"] == "Jamendo":
        return "source_withdrawn"
    return "withdrawn" if marks is not None and withdrawn.names(marks, piece["url"], piece["maker"]) else None


def _build(root: Path, day: str, half: Mapping, entry: Mapping, without_music: bool = False, jamendo_withdrawn: bool = False,
           marks: withdrawn.Marks | None = NO_TAKE_DOWNS) -> dict:
    """The record but for its plates, or a Refused naming the reason. A night without music has neither piece nor recording.

    marks are the take-downs of music; None says that they could not be read.
    """
    _exact(half, HALF_KEYS | {"lines", "src"}, "the half")
    lines = _exact(half["lines"], {"word", "phrase"}, "lines")
    values = feed_values(entry)
    record = {
        "schema_version": 1, "date": day, "word": values["word"], "phrase": values["phrase"], **{key: half[key] for key in HALF_KEYS},
        "lines": {"word": {**_exact(lines["word"], LINE_KEYS - {"text"}, "the word's line"), "text": values["word"]},
                  "phrase": list(_phrase_lines(lines["phrase"], values["phrase"]))},
        "photo": {"src": half["src"], **{name: values[name] for name in ("name", "profile", "page")}},
        "piece": None, "recording": None, "publication_id": entry["publication_id"],
    }
    if without_music:
        return record
    try:
        piece = read_piece(root / SOUNDTRACK_PATH)
    except FileNotFoundError:
        raise Refused("no_piece") from None
    except (OSError, ValueError, RecursionError):
        raise BrokenPiece() from None
    if piece["date"] != day or piece["word"] != record["word"]:
        raise Refused("no_piece")
    if reason := _taken_down(piece, jamendo_withdrawn, marks):
        raise Refused(reason)
    if marks is None:
        raise Unreadable()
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
    return {**record, "piece": piece,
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


_TEMPORARY = re.compile(r"(\d{4}-\d{2}-\d{2}(?:\.json|\.webp|-dark\.webp))(?:\.([0-9a-f]{16}))?\.tmp")
STALE_SECONDS = 3600


def _tidy(folder: Path, token: str) -> None:
    """Remove this run's temporary files, and those that an earlier run left more than an hour ago. Never raises: a file that
    stays is only a file, and the files of a run that is still going are not touched."""
    try:
        now = time.time()
        for path in folder.glob("*.tmp"):
            found = _TEMPORARY.fullmatch(path.name)
            try:
                if found and listen_night(found[1]) and (found[2] == token or path.lstat().st_mtime < now - STALE_SECONDS):
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


def _write(root: Path, day: str, record: dict, plates: list[bytes]) -> list[str]:
    """All three files under temporary names of this run first, then each in its place by a rename, the record last.

    A crash leaves the old night, or new plates beside a record that does not name them, which every check refuses.
    """
    folder = root / FOLDER
    names = [f"{day}.webp", f"{day}-dark.webp", f"{day}.json"]
    folder.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(8)
    try:
        for name, content in zip(names, [*plates, public_json(record)]):
            # A name of this run only, made new and never through a link.
            descriptor = os.open(folder / f"{name}.{token}.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(content)
        for name in names:
            os.replace(folder / f"{name}.{token}.tmp", folder / name)
    finally:
        _tidy(folder, token)
    return [f"{FOLDER}/{name}" for name in (names[2], *names[:2])]


def _current(root: Path, day: str, entry: Mapping, jamendo_withdrawn: bool = False,
             marks: withdrawn.Marks | None = NO_TAKE_DOWNS) -> dict | None:
    """The night's record when it is whole, is the one for the edition and the plates as they are now, and holds no piece that
    a take-down names; else None."""
    folder = root / FOLDER
    try:
        names = (f"{day}.json", f"{day}.webp", f"{day}-dark.webp")
        if any(not (folder / name).is_file() or (folder / name).is_symlink() for name in names):
            return None
        record = load_json((folder / names[0]).read_bytes())
        if check_record(record).date.isoformat() != day:
            return None
        if record["piece"] and _taken_down(record["piece"], jamendo_withdrawn, marks):
            return None
        publication_id = entry.get("publication_id")
        if not isinstance(publication_id, str) or not publication_id or record["publication_id"] != publication_id:
            return None
        current = {name: hashlib.sha256(raw).hexdigest() for name, raw in zip(("light", "dark"), _plates(root, day, publication_id))}
        shown = {name: hashlib.sha256((folder / file).read_bytes()).hexdigest() for name, file in (("light", names[1]), ("dark", names[2]))}
        return record if record["plates"] == current == shown else None
    except Exception:
        return None


def _without_music(root: Path, day: str, night_taken_down: bool, jamendo_withdrawn: bool,
                   marks: withdrawn.Marks | None) -> list[str] | None:
    """Take a piece that a take-down names out of the record that is there, with nothing else changed; None when there is none.
    For a night whose edition gives no new record."""
    folder = root / FOLDER
    try:
        record = load_json((folder / f"{day}.json").read_bytes())
        check_record(record)
        if not record["piece"] or not (night_taken_down or _taken_down(record["piece"], jamendo_withdrawn, marks)):
            return None
        plates = [(folder / f"{day}{suffix}.webp").read_bytes() for _, suffix in PLATES]
    except Exception:
        return None
    return _write(root, day, public_record({**record, "piece": None, "recording": None}), plates)


def _marks(store: Any) -> withdrawn.Marks | None:
    """The take-downs of music; None when they cannot be read: no music is offered this time, and a current record stays."""
    try:
        return withdrawn.load_marks(store)
    except (Exception, SystemExit):
        return None


class TakeDowns:
    """What a take-down names, read from the store once: all of Jamendo, and the marks of every night."""

    def __init__(self, store: Any) -> None:
        self.store = store
        self.jamendo = store.load_run_record(JAMENDO_WITHDRAWN) is not None
        self.marks = withdrawn.load_marks(store)


def pages_with_a_piece(root: Path | str = ROOT) -> list[str]:
    """The nights, oldest first, that have a record file in the listening folder; never raises."""
    try:
        return sorted(found for path in (Path(root) / FOLDER).glob("*.json")
                      if path.suffix == ".json" and (found := listen_night(path.name)))
    except OSError:
        return []


def silence(day: str, taken: TakeDowns, root: Path | str = ROOT) -> list[str] | None:
    """Write the night's page again without its piece when a take-down names that piece, or the night; the files written, else
    None. Nothing else is read or changed. Raises what the store raises when the night's own take-down cannot be read."""
    night_taken_down = taken.store.load_run_record(WITHDRAWN.format(day=day)) is not None
    return _without_music(Path(root), day, night_taken_down, taken.jamendo, taken.marks)


def _paid_piece_waits(root: Path, day: str, choice: Any, jamendo_taken_down: bool, marks: withdrawn.Marks | None) -> bool:
    """Whether the night's stored choice is "chosen" and the day's piece is there and is not taken down."""
    if not isinstance(choice, dict) or choice.get("kind") != "soundtrack" or choice.get("date") != day or choice.get("reason") != "chosen":
        return False
    try:
        piece = read_piece(root / SOUNDTRACK_PATH)
    except (OSError, ValueError, RecursionError):
        return False
    return piece["date"] == day and marks is not None and not _taken_down(piece, jamendo_taken_down, marks)


def taken_down_piece_day(root: Path | str, taken: TakeDowns) -> str | None:
    """The night of the piece in the record files (data/soundtrack.json) when a take-down names it, by its track, its maker, its
    night, or all of its source; else None. Only a take-down by name says so: a missing or unreadable file never does."""
    try:
        piece = read_piece(Path(root) / SOUNDTRACK_PATH)
        named = _taken_down(piece, taken.jamendo, taken.marks) or taken.store.load_run_record(WITHDRAWN.format(day=piece["date"]))
    except (OSError, ValueError, RecursionError, KeyError, TypeError):
        return None
    return piece["date"] if named else None


def has_current_page(day: str, store: Any, root: Path | str = ROOT) -> bool:
    """Whether the night's page is whole, is the one for the edition and the plates as they are now, and holds no music that
    was taken down. Never raises."""
    try:
        entry = _feed(Path(root)).get(day)
        if entry is None:
            return False
        jamendo_taken_down, marks = store.load_run_record(JAMENDO_WITHDRAWN) is not None, _marks(store)
        record = _current(Path(root), day, entry, jamendo_taken_down, marks)
        night_taken_down = store.load_run_record(WITHDRAWN.format(day=day)) is not None
        if record is None or (record["piece"] is not None and night_taken_down):
            return False
        # A page without music is not current while a piece that was paid for is there and no take-down names it.
        return record["piece"] is not None or night_taken_down or not _paid_piece_waits(
            Path(root), day, store.load_run_record(f"soundtrack:{day}"), jamendo_taken_down, marks)
    except (Exception, SystemExit):
        return False


def _record(root: Path, day: str, half: Mapping, entry: Mapping, without_music: bool, jamendo_withdrawn: bool,
            marks: withdrawn.Marks | None) -> tuple[dict, list[bytes]]:
    """The night's checked record in its public form, and its plates; raises Refused or another error for what cannot go public."""
    record = _build(root, day, half, entry, without_music, jamendo_withdrawn, marks)
    plates = _plates(root, day, entry["publication_id"])
    record["plates"] = {name: hashlib.sha256(raw).hexdigest() for name, raw in zip(("light", "dark"), plates)}
    check_record(record)
    return public_record(record), plates


def _attempt(day: str, saved: Any, root: Path, feed: Mapping[str, Any], without_music: bool = False,
             jamendo_withdrawn: bool = False, lenient: bool = False,
             marks: withdrawn.Marks | None = NO_TAKE_DOWNS) -> list[str] | str:
    if not isinstance(saved, dict) or saved.get("kind") != "listen_half" or saved.get("date") != day:
        return "no_half"
    publication_id = saved.get("publication_id")
    if not isinstance(publication_id, str) or not publication_id or feed[day].get("publication_id") != publication_id:
        return "stale_edition"
    half = saved.get("half")
    if not isinstance(half, dict):
        reason = saved.get("reason")
        if not reason:
            return "no_half"
        return reason if isinstance(reason, str) and reason in HALF_REASONS else "other"
    try:
        try:
            record, plates = _record(root, day, half, feed[day], without_music, jamendo_withdrawn, marks)
        except Exception as fault:
            # The newest night always has its page. When the music is the fault, whatever it is, and no current record is there,
            # the night is built and checked again without it; a fault in the edition's own half fails that build too, and stays
            # a refusal. A choice that ends later with a piece adds the music by joining again.
            # Where the take-downs cannot be read, or the piece file is there but broken, a current record stays whatever the
            # choice says: silence is for a piece that is absent or is not today's. A record with a piece that was taken down is
            # not current, so it goes silent here.
            if without_music or (not lenient or isinstance(fault, (Unreadable, BrokenPiece))) and _current(
                    root, day, feed[day], jamendo_withdrawn, marks) is not None:
                raise
            record, plates = _record(root, day, half, feed[day], True, jamendo_withdrawn, marks)
    except Refused as stop:
        return stop.reason
    except Exception:
        return "record_refused"
    return _write(root, day, record, plates)


def _join(day: str, choice: Any, saved: Any, root: Path, feed: Mapping[str, Any], music_taken_down: bool, jamendo_taken_down: bool,
          marks: withdrawn.Marks | None) -> list[str] | str:
    """The night as its stored choice says, for a night whose page was not taken down."""
    if music_taken_down:
        shown = _current(root, day, feed[day])
        return "withdrawn" if shown is not None and shown["piece"] is None else _attempt(day, saved, root, feed, True)
    ended = _ended_with(choice, day)
    if ended is None:
        return _attempt(day, saved, root, feed, False, jamendo_taken_down, marks=marks)
    if ended in WITHOUT_MUSIC:
        # A valid piece for today's word wins over a stored "no music", because only a person can have put it there. Without
        # one the night is written without music, whatever record is there. A take-down of the night was answered above, and
        # one of all of Jamendo refuses a Jamendo piece in the build.
        return _attempt(day, saved, root, feed, False, jamendo_taken_down, lenient=True, marks=marks)
    # The choice ended in a failure. A valid piece for today's word wins over it too, as over a stored "no music". Without one
    # a record that is current stays exactly as it is, and any other gives way to a page without music.
    if feed[day].get("publication_id") and _current(root, day, feed[day], jamendo_taken_down, marks) is not None:
        answer = _attempt(day, saved, root, feed, False, jamendo_taken_down, marks=marks)
        return answer if isinstance(answer, list) else "unchanged"
    return _attempt(day, saved, root, feed, False, jamendo_taken_down, lenient=True, marks=marks)


def join(day: str, store: Any, root: Path | str = ROOT) -> list[str] | str:
    """Write the night's public record and its plates; the three paths, or one fixed word and nothing touched.

    Only the newest night of the feed can be written. Old files go only when new ones take their place.
    """
    try:
        root = Path(root)
        if not isinstance(day, str) or not listen_night(f"{day}.json"):
            return "bad_date"
        feed = _feed(root)
        if not feed:
            return "no_feed"
        if day != max(feed):
            return "not_the_newest"
        if (root / FOLDER).is_symlink():
            return "not_written"
        try:
            choice, saved = store.load_run_record(f"soundtrack:{day}"), store.load_run_record(f"listen:{day}")
            night_mark = store.load_run_record(WITHDRAWN.format(day=day))
            jamendo_taken_down = store.load_run_record(JAMENDO_WITHDRAWN) is not None
        except (Exception, SystemExit):
            return "no_answer"
        marks = _marks(store)
        # A take-down of the night's music leaves the night its page; any other take-down of the night takes the whole page.
        music_taken_down = isinstance(night_mark, dict) and night_mark.get("kind") == withdrawn.KIND
        if not music_taken_down and (night_mark is not None or isinstance(choice, dict) and choice.get("reason") == "withdrawn"):
            return "withdrawn"
        answer = _join(day, choice, saved, root, feed, music_taken_down, jamendo_taken_down, marks)
        return answer if isinstance(answer, list) else _without_music(root, day, music_taken_down, jamendo_taken_down, marks) or answer
    except Exception:
        return "not_written"
