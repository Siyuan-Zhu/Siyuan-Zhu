"""The take-downs of music, as the night's choice reads them and as the join reads them: one rule for both.

The take-down tool (it is not on this branch) keeps one private record for each night whose music was taken down: of kind
"music_withdrawn" when the night keeps its page, of kind "page_withdrawn" when the whole page went. Either names the track page
and the maker. A track or a maker named in any of them is never offered again, however long ago.

The records are one list, and nothing in it is ever deleted: a take-down that was a mistake is undone by an entry of its own. The
list is written only through take_down() and undo(), which count the entry in the same act, and read through checked(), which
trusts no list that may be short.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import unicodedata
from typing import Any, Iterable, Mapping, Set, Tuple
from urllib.parse import unquote

KIND = "music_withdrawn"
PAGE_KIND = "page_withdrawn"
KINDS = (KIND, PAGE_KIND)
ALL_KIND = "all_jamendo_withdrawn"
# The undo of one take-down: an entry of its own beside it, with a mark of the take-down exactly as it stood.
UNDONE_KIND, UNDONE_END = "take_down_undone", ":undone"
LISTED = (*KINDS, ALL_KIND, UNDONE_KIND)
# A list is read whole: take-downs have no written_at, so they sort last and a smaller limit would cut them first.
WHOLE_LIST = 100_000
# How many entries the list has held at least, and the names of those that have one. Firestore lists by name and its list can end
# early without an error: this name comes after every "withdrawn:…", so a list without it is short. It has no written_at,
# because the store deletes old records by that field.
COUNT_ID, COUNT_KIND = "withdrawn_count", "take_down_count"
# How often a writer tries to see its entry counted.
WRITES = 4
_TRACK_PAGE = re.compile(r"/track/([0-9]{1,12})(?:/|\Z)")

Marks = Tuple[Set[str], Set[str]]


def folded(maker: object) -> str:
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
        if isinstance(record.get("maker"), str) and folded(record["maker"]):
            makers.add(folded(record["maker"]))
    return tracks, makers


def _mark(record: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()


def _standing(records: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The take-downs without the undone ones. One that was written again since is another one, and stands."""
    records = list(records)
    undone = {record.get("undoes") for record in records if record["kind"] == UNDONE_KIND}
    return [record for record in records if record["kind"] != UNDONE_KIND and _mark(record) not in undone]


def standing(store: Any, key: str) -> Mapping[str, Any] | None:
    """The record under this name, whatever it is; None when there is none or it is undone. Raises what the store raises."""
    record = store.load_run_record(key)
    if record is None or (store.load_run_record(key + UNDONE_END) or {}).get("undoes") == _mark(record):
        return None
    return record


def load_marks(store: Any) -> Marks:
    """The marks of every take-down that stands, counted or not. Raises when the store does: a caller that cannot read them offers nothing."""
    return withdrawn_marks(record for record in _standing(_read(store)[0]) if record["kind"] in KINDS)


def names(marks: Marks, track_page: object, maker: object) -> bool:
    """Whether a take-down names this track page or this maker."""
    page = _TRACK_PAGE.search(str(track_page or ""))
    return bool(page and page[1] in marks[0]) or folded(maker) in marks[1]


_TRACK = re.compile(r"(?:/track/|[?&]trackid=)([0-9]{1,12})(?![0-9])")


def _track_key(address: object) -> str | None:
    """What tells one track from another: Jamendo's number, on its page or in the address of its sound, else the page's own address."""
    text = str(address or "").strip()
    if found := _TRACK.search(text):
        return found[1]
    return unquote(text).replace(" ", "_") if text.startswith("https://") else None


@dataclass
class TakeDowns:
    """What the take-downs reach on the public pages. Each reaches all of the one thing that it names and nothing else."""

    tracks: Set[str] = field(default_factory=set)
    makers: Set[str] = field(default_factory=set)
    nights: Set[str] = field(default_factory=set)
    sources: Set[str] = field(default_factory=set)
    pages: Set[str] = field(default_factory=set)  # nights whose whole page goes; the music of other nights stays
    marks: Marks = field(default_factory=lambda: (set(), set()))  # what the choice never offers again, which is more
    unclear: int = 0  # old records that were read in the narrowest sure way
    nameless: int = 0  # records that name nothing that can be read

    def add(self, record: Mapping[str, Any]) -> None:
        night, track, maker = record.get("date"), _track_key(record.get("track")), folded(record.get("maker"))
        night = night if isinstance(night, str) and night else None
        named = {"track": (self.tracks, track), "maker": (self.makers, maker), "night": (self.nights, night),
                 "source": (self.sources, folded(record.get("source")))}
        if record["kind"] == ALL_KIND:
            reached = [(self.sources, "jamendo")]
        elif record["kind"] == PAGE_KIND:
            reached = [(self.pages, night)]
        elif "names" in record:
            reached = [named.get(str(record["names"]), (set(), None))]
        else:
            # An old record is of a night and tells the track and the maker that it had. The tool that wrote it took away the
            # night's music and the same track on other nights, never all of a maker; only a record with no more says a maker.
            reached = [(self.nights, night), (self.tracks, track)] if night or track else [(self.makers, maker)]
            self.unclear += bool(maker and (night or track))
        reached = [(names, name) for names, name in reached if name]
        self.nameless += not reached
        for names, name in reached:
            names.add(name)

    def name(self, night: object, piece: object, recording: object = None) -> bool:
        """Whether a take-down names this music of this night."""
        piece = piece if isinstance(piece, Mapping) else {}
        recording = recording if isinstance(recording, Mapping) else {}
        addresses = (piece.get("url"), recording.get("address"), recording.get("stream_url"), recording.get("url"))
        return (night in self.nights or folded(piece.get("source")) in self.sources or folded(piece.get("maker")) in self.makers
                or any(_track_key(address) in self.tracks for address in addresses)
                or "jamendo" in self.sources and any("jamendo.com/" in str(address) for address in addresses))


# The only words of an Unsure.
UNSURE = ("take_downs_unread", "take_downs_not_counted", "take_downs_missing", "take_down_not_kept")


class Unsure(Exception):
    """The list of take-downs cannot be trusted now. The reason is a fixed word; the store's own text goes no further."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _read(store: Any) -> tuple[list[Mapping[str, Any]], bool]:
    """The entries of the list, and whether the store's answer reached the list's end."""
    try:
        listed = [record for record in store.load_run_records(limit=WHOLE_LIST) if isinstance(record, dict)]
    except (Exception, SystemExit):
        raise Unsure("take_downs_unread") from None
    return [record for record in listed if record.get("kind") in LISTED], any(record.get("kind") == COUNT_KIND for record in listed)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _counted(store: Any) -> tuple[int, set[str]]:
    """The stored number of entries and the names of those that have one."""
    try:
        held = store.load_run_record(COUNT_ID) or {}
    except (Exception, SystemExit):
        raise Unsure("take_downs_unread") from None
    number, ids = held.get("count"), held.get("ids", [])
    if type(number) is not int or number < 0 or not isinstance(ids, list):
        raise Unsure("take_downs_not_counted")
    return number, set(ids)


def _count(number: int, ids: Iterable[str]) -> dict[str, Any]:
    return {"kind": COUNT_KIND, "count": number, "ids": sorted(ids), "at": _now()}


def _ids(records: Iterable[Mapping[str, Any]]) -> set[str]:
    return {record["run_id"] for record in records if isinstance(record.get("run_id"), str)}


def first_count(store: Any) -> int | None:
    """Store the number of entries for the first time, on purpose; None when a count is there already."""
    records, _ = _read(store)
    try:
        return len(records) if store.create_run_record(COUNT_ID, _count(len(records), _ids(records))) else None
    except (Exception, SystemExit):
        raise Unsure("take_downs_unread") from None


def take_down(store: Any, key: str, record: Mapping[str, Any]) -> str:
    """Add one take-down to the list and count it in the same act; the only way in which one may be written. Returns the name under
    which it is kept: the key, or the key with a number when another take-down has that name, because one never takes the place of
    another. Raises Unsure when it is not sure that both are kept, and may then be called again: the same one is counted once.

    The entry goes first. A stop between the two leaves a take-down that is answered, and the next reading or writing counts it;
    the other way round it would leave a count that stops every answer."""
    if record.get("kind") not in (*KINDS, ALL_KIND):
        raise Unsure("take_down_not_kept")
    name, number = key, 1
    try:
        while True:
            there = store.load_run_record(name)
            if there is None:
                if store.create_run_record(name, _entry(name, record)):
                    break
            elif _told(there) == _told(record):
                store.save_run_record(name, _entry(name, record))  # the same again; its new time makes it stand after an undo
                break
            else:
                number += 1
                name = f"{key}:{number}"
    except (Exception, SystemExit):
        raise Unsure("take_down_not_kept") from None
    _counts(store, name, new=there is None)
    return name


def _entry(name: str, record: Mapping[str, Any]) -> dict[str, Any]:
    return {**record, "run_id": name, "at": _now()}


def _told(record: Mapping[str, Any]) -> str:
    """What the record says, without the two fields that the writer sets."""
    return _mark({name: value for name, value in record.items() if name not in ("run_id", "at")})


def _counts(store: Any, name: str, new: bool) -> None:
    """Store the entry's name in the count, and return only when it has been seen there."""
    for _ in range(WRITES):  # another writer may have stored its own count since this one was read; what it misses the next reading adds
        number, ids = _counted(store)
        if name in ids:
            return
        try:
            store.save_run_record(COUNT_ID, _count(number + new, ids | {name}))
        except (Exception, SystemExit):
            break
    raise Unsure("take_down_not_kept")


def undo(store: Any, key: str) -> bool:
    """Undo the one take-down that is kept under this name, as it stands now, by an entry of its own; False when none stands there.
    Every later take-down wins, of the same night and the same words too. Raises Unsure as take_down() does.

    It ends the hiding and the ban. It brings nothing back that the take-down has taken out of the private records."""
    try:
        record = standing(store, key)
        if record is None or record.get("kind") not in (*KINDS, ALL_KIND):
            return False
        if "run_id" not in record:  # not from the writer: another entry may be its twin, so it gets its name first
            take_down(store, key, record)
            record = store.load_run_record(key)
        name = key + UNDONE_END
        new = store.load_run_record(name) is None
        store.save_run_record(name, _entry(name, {"kind": UNDONE_KIND, "undoes": _mark(record)}))  # an earlier one undoes nothing any more
    except Unsure:
        raise
    except (Exception, SystemExit):
        raise Unsure("take_down_not_kept") from None
    _counts(store, name, new)
    return True


def checked(store: Any) -> TakeDowns:
    """All the take-downs, or Unsure. The store can answer a short or empty list without an error, so the list must end with its
    count, hold at least as many entries as were counted, and each of those that the count names. A count that is missing is
    trouble too, never zero. The count only grows."""
    number, ids = _counted(store)  # before the list, so that an entry that is written meanwhile is not looked for in vain
    records, whole = _read(store)
    listed = _ids(records)
    if not whole or len(records) < number or ids - listed:
        raise Unsure("take_downs_missing")
    if len(records) > number or listed - ids:
        try:
            store.save_run_record(COUNT_ID, _count(len(records), ids | listed))
        except (Exception, SystemExit):
            pass  # the old count still guards, and the next reading stores the new one
    stand = _standing(records)
    taken = TakeDowns(marks=withdrawn_marks(record for record in stand if record["kind"] in KINDS))
    for record in stand:
        taken.add(record)
    return taken
