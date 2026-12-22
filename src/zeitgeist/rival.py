"""Private rival editions: kept whole beside the public edition of the same night, and picked blind.

A rival is another way of making the edition. It gets the posts that the public edition of that night kept in the
evidence archive, and what it makes stays private: one run record (kind rival_edition) with its numbers, and one
archive entry (run id rival-<name>) with both editions as a reader sees them. Which of the two is A is drawn once, when
the rival is kept. `pair` gives A and B without saying which is which; `reveal` says it, once the reader has picked.

This module makes no paid call and prints nothing. What it returns is private.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from . import evidence_archive, run_record
from .edition_execution import taken_down_id

KIND = "rival_edition"
PICK_KIND = "rival_pick"
NAME = re.compile(r"[a-z][a-z0-9_]{1,30}")
SIDES = ("A", "B")
PICKS = (*SIDES, "same")
PLATES = {"light": "assets/daily_pulse_light.webp", "dark": "assets/daily_pulse_dark.webp"}
MANIFEST = "assets/pulse_manifest.json"
STARTED, KEPT, FAILED = "started", "kept", "failed"
RECORDS = 5000


def _checked(name: str) -> str:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("a rival's name is lower-case letters, digits and underscores")
    return name


def record_id(name: str, day: str) -> str:
    return f"{KIND}:{_checked(name)}:{day}"


def _pick_id(name: str, day: str) -> str:
    return f"{PICK_KIND}:{_checked(name)}:{day}"


def _meta_id(name: str, day: str) -> str:
    return f"{day}:rival-{_checked(name)}"


def load_parts(store: Any, meta_id: str, names: Sequence[str]) -> Optional[Dict[str, List[Any]]]:
    """These parts of one archived night, or None when the night or one of its documents is missing."""
    meta = store.load_evidence_archive_doc(meta_id)
    if not meta:
        return None
    wanted = [doc_id for doc_id in meta.get("chunk_ids") or () if str(doc_id).split(":")[-2] in names]
    documents: Dict[str, Any] = {meta_id: {"parts": {name: {} for name in names}, "chunk_ids": wanted}}
    for doc_id in wanted:
        documents[doc_id] = store.load_evidence_archive_doc(doc_id)
        if documents[doc_id] is None:
            return None
    return evidence_archive.assemble(documents, meta_id)


def seen_edition(entry: Mapping[str, Any], root: Path) -> Dict[str, Any]:
    """An edition as its reader sees it: the word, the sentence, the credit and both pictures."""
    return {
        "word": entry.get("artwork_title") or entry.get("word"), "sentence": entry.get("gloss"),
        "credit": entry.get("unsplash_photographer") or None,
        **{side: base64.b64encode((Path(root) / path).read_bytes()).decode("ascii") for side, path in PLATES.items()},
    }


def public_date(root: Path) -> str:
    """The date of the edition whose pictures are in this checkout."""
    return str(json.loads((Path(root) / MANIFEST).read_text(encoding="utf-8"))["date"])[:10]


def start(store: Any, name: str, day: str) -> Optional[bool]:
    """Claim a night before its first paid call: True when claimed, False when it was tried before, None when not stored.

    A run that dies leaves this record, so the night is never paid for twice.
    """
    return run_record.create_run_record(store, record_id(name, day), {
        "kind": KIND, "rival": name, "date": day, "status": STARTED,
        "written_at": datetime.now(timezone.utc).isoformat()})


def keep(store: Any, name: str, day: str, *, rival: Mapping[str, Any], public: Mapping[str, Any],
         record: Mapping[str, Any]) -> None:
    """Store both editions and then the rival's record. Raises when either cannot be stored."""
    documents = evidence_archive.archive_documents(
        date_iso=day, run_id=f"rival-{_checked(name)}",
        parts={"rival": [dict(rival)], "public": [dict(public)]}, extra={"rival_side": secrets.choice(SIDES)})
    evidence_archive.write_archive(store, documents)
    _write(store, record_id(name, day), {**record, "kind": KIND, "rival": name, "date": day, "status": KEPT})


def fail(store: Any, name: str, day: str, reason: str, numbers: Mapping[str, Any]) -> None:
    """Store why a night gave no rival edition."""
    _write(store, record_id(name, day), {
        **numbers, "kind": KIND, "rival": name, "date": day, "status": FAILED, "reason": reason,
        "written_at": datetime.now(timezone.utc).isoformat()})


def _write(store: Any, run_id: str, record: Mapping[str, Any]) -> None:
    if not run_record.write_run_record(store, run_id, dict(record)):
        raise RuntimeError("the record was not stored")


def nights(store: Any, name: str) -> List[Dict[str, Any]]:
    """The records of this rival, newest night first. They hold its word, so a reader finds a night with `waiting`."""
    _checked(name)
    records = [row for row in store.load_run_records(kind=KIND, limit=RECORDS) if row.get("rival") == name]
    return sorted(records, key=lambda row: str(row["date"]), reverse=True)


def waiting(store: Any, name: str) -> List[str]:
    """The dates that have a pair and no pick yet, oldest first, and nothing else about them."""
    return sorted(str(night["date"]) for night in nights(store, name) if _can_be_shown(store, night)
                  and store.load_run_record(_pick_id(name, str(night["date"]))) is None)


def pair(store: Any, name: str, day: str) -> Optional[Dict[str, Dict[str, Any]]]:
    """Both editions of a kept night as {"A": ..., "B": ...}, with nothing that says which is the rival."""
    if not _can_be_shown(store, store.load_run_record(record_id(name, day))):
        return None
    parts = load_parts(store, _meta_id(name, day), ("rival", "public"))
    if parts is None or not parts["rival"] or not parts["public"]:
        return None
    side = _rival_side(store, name, day)
    other = SIDES[1 - SIDES.index(side)]
    editions = {side: parts["rival"][0], other: parts["public"][0]}
    return {label: editions[label] for label in SIDES}


def _can_be_shown(store: Any, night: Optional[Mapping[str, Any]]) -> bool:
    """Whether a night's pair may reach the reader, by the rival's record. The record is stored last, so a pair without
    it belongs to a night that failed. An edition that was taken down is never shown again."""
    return bool(night) and night["status"] == KEPT and store.load_run_record(taken_down_id(night["date"])) is None


def _rival_side(store: Any, name: str, day: str) -> str:
    return str(store.load_evidence_archive_doc(_meta_id(name, day))["rival_side"])


def pick(store: Any, name: str, day: str, choice: str, *, seen_before: bool) -> None:
    """Store the reader's pick for a night, once. `seen_before`: they had met one of the two already.

    A pick made after seeing the public edition is not blind, so the score counts it apart.
    """
    if choice not in PICKS:
        raise ValueError("a pick is A, B or same")
    if type(seen_before) is not bool:
        raise ValueError("say whether one of the two had been seen before")
    if not _can_be_shown(store, store.load_run_record(record_id(name, day))):
        raise LookupError("no pair is kept for this night")
    if store.load_run_record(_pick_id(name, day)) is not None:
        raise ValueError("this night has a pick already")
    _write(store, _pick_id(name, day), {
        "kind": PICK_KIND, "rival": name, "date": day, "choice": choice, "seen_before": seen_before,
        "written_at": datetime.now(timezone.utc).isoformat()})


def reveal(store: Any, name: str, day: str) -> str:
    """Which side was the rival. Raises until the night has a pick."""
    if store.load_run_record(_pick_id(name, day)) is None:
        raise LookupError("pick first")
    return _rival_side(store, name, day)


def score(store: Any, name: str) -> Dict[str, Any]:
    """How the picks fell, apart for nights picked blind and for nights whose public edition had been seen."""
    picks = {how: {"rival": 0, "public": 0, "same": 0} for how in ("blind", "seen")}
    counts = {"waiting": 0, "failed": 0}
    for night in nights(store, name):
        day = str(night["date"])
        chosen = store.load_run_record(_pick_id(name, day))
        if night["status"] != KEPT:
            counts["failed"] += 1
        elif chosen is None:
            counts["waiting"] += _can_be_shown(store, night)
        else:
            choice = chosen["choice"]
            if choice != "same":
                choice = "rival" if choice == _rival_side(store, name, day) else "public"
            picks["seen" if chosen["seen_before"] else "blind"][choice] += 1
    return {**picks, **counts}
