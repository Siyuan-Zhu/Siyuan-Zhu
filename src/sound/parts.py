"""The private part that each night keeps of the titles it was offered, and how names leave it and the night's own record.

A take-down by name must reach these too: no title and no track number stays that it names. The one place that keeps the name is
the take-down itself, which is how the name is known again. Every part has a fixed term besides.
"""

from __future__ import annotations

import datetime
import json
from typing import Any, Callable, Mapping, Sequence

from src.sound.catalogue import title_key
from src.sound.withdrawn import COUNT_KIND, WHOLE_LIST, TakeDowns, folded
from src.zeitgeist.soundtrack import listen_night

COLLECTION = "soundtrack_candidates"
# The records of the nights, and of the replayed ones, that hold the same fields.
NIGHT_KIND = "soundtrack"
KINDS = (NIGHT_KIND, "soundtrack_replay", "soundtrack_measured_replay", "soundtrack_measured_practice")
# The term of a part: the one that the run records have (run_record.prune_run_records) and the pages of the site.
KEEP_DAYS = 180
# A part with the last name there is. Firestore lists by name and its list can end early without an error, so a list without it is short.
END = "~"
# What a night's record holds of its chosen track.
CHOSEN_FIELDS = ("track_id", "maker_id", "title", "pick_why", "piece", "recording")


class FirestoreStore:
    """Named pieces of bytes on one collection of the edition's own Firestore store: the title list, or the candidates of the nights.

    It uses that store's client, project, database and collection prefix, so it signs in the way the edition does
    (workload identity in a job) and opens no client of its own. Any other store is refused.
    """

    def __init__(self, state_store, collection: str):
        from src.state_store import FirestoreStateStore

        if not isinstance(state_store, FirestoreStateStore):
            raise TypeError("this is kept only in the Firestore state store")
        self._state = state_store
        self._name = collection

    def _collection(self):
        return self._state._get_client().collection(self._state._col(self._name))

    def put(self, key: str, data: bytes) -> None:
        self._collection().document(key).set({"data": data})

    def get(self, key: str) -> bytes | None:
        snapshot = self._collection().document(key).get()
        return snapshot.to_dict()["data"] if snapshot.exists else None

    def delete(self, key: str) -> None:
        self._collection().document(key).delete()

    def keys(self) -> list[str]:
        return [snapshot.id for snapshot in self._collection().stream()]

    def items(self) -> dict[str, bytes]:
        """All of them, in one listing. It can end too early without an error: see whole()."""
        return {snapshot.id: snapshot.to_dict()["data"] for snapshot in self._collection().stream()}


def whole(held: Any) -> dict[str, dict]:
    """Every part by its key. Raises OSError when the list is short, so that a take-down never finds nothing where something is."""
    for _ in range(2):
        found = held.items()
        if END in found:
            return {key: json.loads(blob) for key, blob in found.items() if key != END}
        if held.get(END) is not None:
            break
        if not found:
            return {}
        held.put(END, b"{}")  # parts from before there was a closing one: close them, and look again
    raise OSError("the list of parts is not whole")


def put(held: Any, key: str, part: Mapping[str, Any]) -> None:
    if held.get(END) is None:
        held.put(END, b"{}")
    held.put(key, json.dumps(part, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def without(record: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], goes: Callable[[str], bool]) -> tuple[dict, list]:
    """The night's record and the rows of its part without the tracks that go, and without a title that no other track has."""
    stays = [row for row in rows if not goes(row["track"])]
    offered = [*rows, *({"title": one["title"], "track": one["track_id"]} for one in record.get("candidates") or ())]
    lost = {title_key(row["title"]) for row in offered if goes(row["track"])} - {title_key(row["title"]) for row in stays}
    new = {name: value for name, value in record.items() if name not in CHOSEN_FIELDS or not goes(str(record.get("track_id")))}
    if isinstance(new.get("recording_print"), dict) and goes(str(new["recording_print"].get("track_id"))):   # it may belong to the panel's pick
        del new["recording_print"]
    if record.get("candidates"):
        new["candidates"] = [one for one in record["candidates"] if not goes(one["track_id"])]
    if record.get("titles_named"):
        new["titles_named"] = [title for title in record["titles_named"] if title_key(title) not in lost]
    if isinstance(record.get("jury"), dict):
        new.update(_panel_without(record, goes))
    if record.get("refusals"):  # the code stays, so that the night still tells how many fell and why
        new["refusals"] = [{**one, "title": ""} if title_key(one["title"]) in lost else one for one in record["refusals"]]
    return new, stays


def _panel_without(record: Mapping[str, Any], goes: Callable[[str], bool]) -> dict:
    """The panel's fields (src/sound/panel.py) without the tracks that go. A pick that goes leaves the night without the panel's pick."""
    jury = dict(record["jury"])
    jury.update({name: [one for one in jury[name] if not goes(str(one))] for name in ("checked_ok", "barred")
                 if isinstance(jury.get(name), list)})
    jury.update({name: {one: value for one, value in jury[name].items() if not goes(one)}
                 for name in ("scores", "harmful", "fits") if isinstance(jury.get(name), dict)})
    if isinstance(jury.get("candidates"), list):
        jury["candidates"] = [one for one in jury["candidates"] if not goes(str(one.get("track_id")))]
    for name in ("m11_track_id", "decoy", "picked_track_id"):
        if jury.get(name) is not None and goes(str(jury[name])):
            jury[name] = None
    if isinstance(jury.get("ballots"), list):
        jury["ballots"] = [_ballot_without(ballot, goes) for ballot in jury["ballots"]]
    fields: dict = {"jury": jury}
    if isinstance(record.get("checked_ok"), list):
        fields["checked_ok"] = [one for one in record["checked_ok"] if not goes(str(one))]
    if record.get("picked_track_id") is not None and goes(str(record["picked_track_id"])):
        fields.update(picked_track_id=None, picked_by="none:taken_down")
    return fields


def _ballot_without(ballot: Mapping[str, Any], goes: Callable[[str], bool]) -> dict:
    """A ballot without the tracks that go; the reason for a top piece that goes goes with it."""
    ranking = [str(one) for one in ballot.get("ranking") or ()]
    new = {**ballot, "ranking": [one for one in ranking if not goes(one)],
           "harmful": [one for one in ballot.get("harmful") or () if not goes(str(one))],
           "harm_reasons": {one: why for one, why in (ballot.get("harm_reasons") or {}).items() if not goes(one)}}
    if "fits" in ballot:
        new["fits"] = [one for one in ballot["fits"] if not goes(str(one))]
    if ranking and goes(ranking[0]):
        new["top_reason"] = None
    return new


def _over(store: Any, key: str, first: str) -> bool:
    """Whether the term of this part is over. An invented day has no date in its key: its part lives as long as its record."""
    if listen_night(key[-10:] + ".json"):
        return key[-10:] < first
    return str((store.load_run_record(key) or {}).get("written_at") or "")[:10] < first


def clean(held: Any, store: Any, taken: TakeDowns, today: datetime.date) -> int:
    """Take out what the take-downs name, and the parts whose term is over. How many documents changed: 0 when run again.

    A take-down tells a maker by name, and a title that was only offered has the maker's number. So the number is learned from
    every night that saw the name. A night that is still running is left for the next start: it saves its record whole, with its
    holds. The record goes before the part, because only the part tells which titles belong to whom. Raises what the store raises.
    """
    nights = whole(held)
    over = [key for key in nights if _over(store, key, str(today - datetime.timedelta(KEEP_DAYS)))]
    for key in over:
        held.delete(key)
        del nights[key]
    changed = len(over)
    if not (taken.tracks or taken.makers or taken.nights or taken.sources):
        return changed
    yesterday = str(today - datetime.timedelta(1))
    listed = store.load_run_records(limit=WHOLE_LIST)
    if not any(record.get("kind") == COUNT_KIND for record in listed):  # its name comes after every night's, as END does in its list
        raise OSError("the list of records is not whole")
    records = {record["run_id"]: record for record in listed
               if record.get("kind") in KINDS and record.get("run_id") and (record.get("reason") != "started" or str(record.get("date")) < yesterday)}
    seen = [(row["track"], row.get("maker"), row.get("name")) for part in nights.values() for row in part["rows"]]
    seen += [(str(record.get("track_id")), record.get("maker_id"), (record.get("piece") or {}).get("maker")) for record in records.values()]
    makers = {maker for _, maker, name in seen if maker and folded(name) in taken.makers}
    tracks = taken.tracks | {track for track, maker, _ in seen if maker in makers}
    for key in {**records, **nights}:
        record, part = records.get(key, {}), nights.get(key, {"rows": []})
        own = key.removeprefix(NIGHT_KIND + ":") in taken.nights and str(record.get("track_id"))
        new, stays = without(record, part["rows"], lambda track: "jamendo" in taken.sources or track in tracks or track == own)
        if new != record:
            store.save_run_record(key, new)
            changed += 1
        if len(stays) < len(part["rows"]):
            put(held, key, {**part, "rows": stays})
            changed += 1
    return changed
