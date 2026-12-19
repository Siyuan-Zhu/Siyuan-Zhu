"""The take-downs of music, as the night's choice reads them and as the join reads them: one rule for both.

The take-down tool (it is not on this branch) keeps one private record for each night whose music was taken down: of kind
"music_withdrawn" when the night keeps its page, of kind "page_withdrawn" when the whole page went. Either names the track page
and the maker. A track or a maker named in any of them is never offered again, however long ago.

The records are one list, and nothing in it is ever deleted: a take-down that was a mistake is undone by an entry of its own. The
list is written only through take_down() and undo(), which count the entry in the same act, and read only through checked(), which
reads all of it and trusts no list that may be short. No caller looks for an entry by its name.

An entry counts, and can be undone, only under its own name. One whose run_id is not the name under which it is kept was made by
hand: it is answered like any other, but a person mends it in the store, and no program counts or writes it.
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
# The undo of one entry: an entry of its own beside it, with the name of the one that it undoes and a mark of it exactly as it stood.
UNDONE_KIND, UNDONE_END = "take_down_undone", ":undone"
LISTED = (*KINDS, ALL_KIND, UNDONE_KIND)
# How every entry's name begins, whatever its kind.
PREFIX = "withdrawn:"
# The word for an entry that does not hold its own name, because it was made by hand.
UNNAMED = "unnamed"
# No take-down, though its name may be missing: the first two were written without it in the collection's first days and are never
# deleted, and the other two belong to the night itself, where a person may have mended one.
OTHER_KINDS = ("daily_run", "private_run", "soundtrack", "listen_half")
ALL_ID = PREFIX + "all-jamendo"
# A list is read whole: take-downs have no written_at, so they sort last and a smaller limit would cut them first.
WHOLE_LIST = 100_000
# The names of all the entries that were counted. Firestore lists by name and its list can end early without an error: this name
# comes after every "withdrawn:…", so a list without it is short. It has no written_at, because the store deletes old records by
# that field.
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
    """What tells an entry from itself after a change."""
    told = {name: value for name, value in record.items() if name != "run_id"}
    return hashlib.sha256(json.dumps(told, sort_keys=True, default=str).encode()).hexdigest()


def _standing(records: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The entries without the undone ones, of any kind. One that was written again since is another one, and stands."""
    records = list(records)
    undone = [(record["entry"], record.get("undoes")) for record in records if record.get("kind") == UNDONE_KIND and record.get("entry")]
    return [record for record in records if record.get("kind") != UNDONE_KIND and (record.get("run_id"), _mark(record)) not in undone]


def standing(store: Any, key: str) -> Mapping[str, Any] | None:
    """The record under this one name, for the writer and the undo; None when there is none or it is undone. Never the question what is
    taken down: the same thing can be taken down under another name, and checked() reads them all. Raises what the store raises."""
    record = store.load_run_record(key)
    return record if record is not None and record in _standing((record, store.load_run_record(key + UNDONE_END) or {})) else None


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
    nameless: Set[str] = field(default_factory=set)  # the names of the entries that name nothing that can be read
    unread: Set[str] = field(default_factory=set)  # of those of a kind that nobody reads: each may mean anything, so nothing new goes out

    def add(self, record: Mapping[str, Any]) -> bool:  # False when it names nothing that can be read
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
        for names, name in reached:
            names.add(name)
        return bool(reached)

    def name(self, night: object, piece: object, recording: object = None) -> bool:
        """Whether a take-down names this music of this night."""
        piece = piece if isinstance(piece, Mapping) else {}
        recording = recording if isinstance(recording, Mapping) else {}
        addresses = (piece.get("url"), recording.get("address"), recording.get("stream_url"), recording.get("url"))
        return (str(night) in self.nights or folded(piece.get("source")) in self.sources or folded(piece.get("maker")) in self.makers
                or any(_track_key(address) in self.tracks for address in addresses)
                or "jamendo" in self.sources and any("jamendo.com/" in str(address) for address in addresses))


# The only words of an Unsure.
UNSURE = ("take_downs_unread", "take_downs_not_counted", "take_downs_missing", "take_down_not_kept", "take_down_without_a_name")


class Unsure(Exception):
    """The list of take-downs cannot be trusted now. The reason is a fixed word; the store's own text goes no further."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _read(store: Any) -> tuple[list[Mapping[str, Any]], bool]:
    """The entries of the list, with those of a kind that nobody reads, and whether the store's answer reached the list's end."""
    try:
        listed = [record for record in store.load_run_records(limit=WHOLE_LIST) if isinstance(record, dict)]
    except (Exception, SystemExit):
        raise Unsure("take_downs_unread") from None
    return [record for record in listed if _is_an_entry(record)], any(record.get("kind") == COUNT_KIND for record in listed)


def _is_an_entry(record: Mapping[str, Any]) -> bool:
    return record.get("kind") in LISTED or _of_an_unknown_kind(record)


def _of_an_unknown_kind(record: Mapping[str, Any]) -> bool:
    """Whether this may be a take-down that nobody can read. The store's list does not tell under which name a record is kept. Every
    program writes the name into its record, so one without it was made by hand, and may be one."""
    if record.get("run_id"):
        return str(record["run_id"]).startswith(PREFIX)
    if record.get("kind") is None:
        return "at" in record  # the time of a take-down; without it there is nothing that says what this is
    return record["kind"] not in (COUNT_KIND, *OTHER_KINDS)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _counted(store: Any, needed: bool = True) -> set[str] | None:
    """The names in the stored count; None when no count was ever made and none is needed."""
    try:
        held = store.load_run_record(COUNT_ID)
    except (Exception, SystemExit):
        raise Unsure("take_downs_unread") from None
    if held is None and not needed:
        return None
    ids = (held or {}).get("ids")
    if not isinstance(ids, list):
        raise Unsure("take_downs_not_counted")
    return set(map(str, ids))


def _count(ids: Set[str]) -> dict[str, Any]:
    return {"kind": COUNT_KIND, "count": len(ids), "ids": sorted(ids), "at": _now()}


def _own_names(store: Any, records: Iterable[Mapping[str, Any]]) -> set[str]:
    """The names of those of these entries that count. Each is asked for in the store."""
    return {_own_name(store, record) for record in records if record.get("kind") in LISTED} - {UNNAMED}


def first_count(store: Any) -> int | None:
    """Store the count for the first time, on purpose, and say its number; None when a count is there already."""
    ids = _own_names(store, _read(store)[0])
    try:
        return len(ids) if store.create_run_record(COUNT_ID, _count(ids)) else None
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
            elif there.get("run_id") == name and _told(there) == _told(record):
                store.save_run_record(name, _entry(name, record))  # the same again; its new time makes it stand after an undo
                break
            else:
                number += 1
                name = f"{key}:{number}"
    except (Exception, SystemExit):
        raise Unsure("take_down_not_kept") from None
    _counts(store, name)
    return name


def _entry(name: str, record: Mapping[str, Any]) -> dict[str, Any]:
    return {**record, "run_id": name, "at": _now()}


def _told(record: Mapping[str, Any]) -> str:
    """What the record says, without the two fields that the writer sets."""
    return _mark({name: value for name, value in record.items() if name not in ("run_id", "at")})


def _counts(store: Any, name: str) -> None:
    """Store the entry's name in the count, and return only when it has been seen there."""
    for _ in range(WRITES):  # another writer may have stored its own count since this one was read; what it misses the next reading adds
        ids = _counted(store)
        if name in ids:
            return
        try:
            store.save_run_record(COUNT_ID, _count(ids | {name}))
        except (Exception, SystemExit):
            break
    raise Unsure("take_down_not_kept")


def undo(store: Any, key: str, by: str) -> bool:
    """Undo the one entry that is kept under this name, as it stands now, by an entry of its own that says which, who and when;
    False when none stands there that counts, or when its undo would take the place of something made by hand. No other entry is
    written, and nothing is deleted. Every later take-down wins, of the same night and the same words too. An entry of a kind that
    nobody reads is undone in the same way. Raises Unsure as take_down() does.

    It ends the hiding and the ban. It brings nothing back that the take-down has taken out of the private records."""
    if not by.strip():
        raise ValueError("an undo says who")
    name = key + UNDONE_END
    try:
        record, there = standing(store, key), store.load_run_record(name)
        if record is None or record.get("run_id") != key or not _is_an_entry(record):
            return False
        if there is not None and (there.get("run_id"), there.get("kind")) != (name, UNDONE_KIND):
            return False
        store.save_run_record(name, _entry(name, {"kind": UNDONE_KIND, "entry": key, "undoes": _mark(record), "by": by}))
    except (Exception, SystemExit):
        raise Unsure("take_down_not_kept") from None
    _counts(store, name)
    return True


def _own_name(store: Any, record: Mapping[str, Any]) -> str:
    """The name under which this very entry is kept, or "unnamed": a copy made by hand may hold the name of another entry."""
    try:
        return record["run_id"] if store.load_run_record(record.get("run_id")) == record else UNNAMED
    except (Exception, SystemExit):
        return UNNAMED


def checked(store: Any, count_needed: bool = True) -> TakeDowns:
    """All the take-downs that stand, under whatever name each is kept, or Unsure: the one way to read them.

    The store can answer a short or empty list without an error, so the list must end with its count and hold each entry that the
    count names. A count that is missing is trouble too, never an empty one. The count only grows. A caller that puts nothing out
    and may run before the first count says that it needs none; one that is there guards that caller too, and without one the entry
    that matters to it most is also asked for by its name. An entry that nobody can read, or that names nothing, is trouble for such
    a caller; the others get it in unread or nameless, because they answer the rest of the list all the same."""
    ids = _counted(store, count_needed)  # before the list, so that an entry that is written meanwhile is not looked for in vain
    found, whole = _read(store)
    if ids is not None:
        if not whole or ids - {str(record.get("run_id")) for record in found if record.get("kind") in LISTED}:
            raise Unsure("take_downs_missing")
        if new := _own_names(store, (record for record in found if str(record.get("run_id")) not in ids)):
            try:
                store.save_run_record(COUNT_ID, _count(ids | new))
            except (Exception, SystemExit):
                pass  # the old count still guards, and the next reading stores the new one
    taken, marked = TakeDowns(), []
    for record in _standing(found):
        known = record.get("kind") in LISTED
        if not known or not taken.add(record):
            (taken.nameless if known else taken.unread).add(_own_name(store, record))
        if record.get("kind") in KINDS:
            marked.append(record)
    if (taken.unread or taken.nameless) and not count_needed:
        raise Unsure("take_down_without_a_name")
    taken.marks = withdrawn_marks(marked)
    if ids is None:
        try:
            taken.sources |= {"jamendo"} if standing(store, ALL_ID) else set()
        except (Exception, SystemExit):
            raise Unsure("take_downs_unread") from None
    return taken
