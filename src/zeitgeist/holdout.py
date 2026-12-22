"""A write-once seal on each night, so the night can serve later as an honest holdout.

The seal holds hashes and counts of the night's posts only: no post in clear, and neither the word nor the music, which may be
written after the seal and whose short texts a hash would not hide. It is written before anyone reads the night.
Reading a sealed night goes through open_sealed, which logs who opened it and why and gives back the seal alone (the
night's records are read by the caller through the existing readers); a night that was opened for any
reason but the weekly check counts as seen.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import run_record

SCHEMA_VERSION = 1
KIND = "holdout_seal"
OPEN_KIND = "holdout_open"
INTAKE_MISSING_KIND = "holdout_intake_missing"
INTAKE_MISSING_ID = INTAKE_MISSING_KIND  # never the seal id: this record must not be read as a seal
# The files that make the choice by measure: a changed hash says the method changed since the night was sealed.
METHOD_FILES = ("src/sound/roles.py", "src/sound/measured_night.py", "src/sound/measured.py", "src/sound/choice.py")
RECORD_LIMIT = 100000
WEEKLY = "weekly"


class NotStored(RuntimeError):
    """The store did not take the record: a seal or an opening that is not written must not pass as done."""


def seal_id(day: str) -> str:
    return f"{KIND}:{day}"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def method_sha256_at(root: Path, commit: str) -> str:
    """One hash over the method files, in order, as they were at the commit that made the edition (not as checked out now).
    Fails when the commit or a file is not there: a seal that names the wrong method would mislead every re-exam."""
    digest = hashlib.sha256()
    for name in METHOD_FILES:
        blob = subprocess.run(["git", "show", f"{commit}:{name}"], cwd=root, capture_output=True, check=True).stdout
        digest.update(name.encode("utf-8") + b"\0" + blob + b"\0")
    return digest.hexdigest()


def method_sha256(root: Path) -> str:
    """One hash over the method files, in order, as they are in this checkout."""
    digest = hashlib.sha256()
    for name in METHOD_FILES:
        digest.update(name.encode("utf-8") + b"\0" + (Path(root) / name).read_bytes() + b"\0")
    return digest.hexdigest()


def intake_gap(edition: Any) -> Optional[Tuple[int, int]]:
    """(expected, found) when the group names more posts than the intake rows gave, else None."""
    if edition is None or edition.expected is None or len(edition.posts) == edition.expected:
        return None
    return edition.expected, len(edition.posts)


def record_intake_missing(store: Any, day: str, edition: Any, gap: Tuple[int, int]) -> None:
    """The counts-only record of a night whose intake rows are missing, written once: an earlier one stays."""
    made = run_record.create_run_record(store, f"{INTAKE_MISSING_ID}:{day}", {
        "kind": INTAKE_MISSING_KIND, "status": "intake_missing", "date": day, "expected": gap[0], "found": gap[1],
        "edition_run_id": edition.run_id})
    if made is None:
        raise NotStored("intake_missing_not_stored")


def seal_night(store: Any, day: str, *, edition: Any, edition_commit: str, method_sha256: str,
               now: Callable[[], datetime]) -> str:
    """Seal the night once: "sealed", "exists" (the first seal stays, and tonight's posts and edition run are the same),
    "exists_differs" (the first seal stays, and they are not), "no_posts" (nothing is written), or "intake_missing" (the group
    names more posts than the intake rows gave: nothing is sealed, a counts-only record says so)."""
    if edition is None:
        return "no_posts"
    if (gap := intake_gap(edition)) is not None:
        record_intake_missing(store, day, edition, gap)
        return "intake_missing"
    if not edition.posts:
        return "no_posts"
    ids = [str(post_id) for post_id in edition.post_ids]
    if len(ids) != len(edition.posts):
        raise ValueError("posts and ids differ")
    document = {
        "kind": KIND, "date": day, "sealed_at": now().astimezone(timezone.utc).isoformat(),
        "posts_sha256": _sha256(_canonical(sorted([post_id, text] for post_id, text in zip(ids, edition.posts)))),
        "post_count": len(ids),
        "post_ids_sha256": _sha256(_canonical(sorted(ids))),
        "edition_run_id": edition.run_id, "edition_commit": edition_commit,
        "method_sha256": method_sha256, "schema_version": SCHEMA_VERSION,
    }
    # Through run_record, which writes the record's own name into it: a record without one is read as a hand-made take-down.
    made = run_record.create_run_record(store, seal_id(day), document)
    if made is None:
        raise NotStored("seal_not_stored")
    if made:
        return "sealed"
    first = store.load_run_record(seal_id(day)) or {}
    same = (first.get("posts_sha256") == document["posts_sha256"] and first.get("edition_run_id") == document["edition_run_id"])
    return "exists" if same else "exists_differs"


def open_sealed(store: Any, day: str, *, why: str, who: str, now: Callable[[], datetime]) -> Dict[str, Any]:
    """The seal of the night, after a record of the opening is written. Raises LookupError when the night is not sealed."""
    seal = store.load_run_record(seal_id(day))
    if seal is None:
        raise LookupError("not sealed")
    moment = now().astimezone(timezone.utc)
    record_id = f"{OPEN_KIND}:{day}:{moment.strftime('%Y%m%dT%H%M%SZ')}:{secrets.token_hex(3)}"
    if not run_record.create_run_record(store, record_id, {"kind": OPEN_KIND, "date": day, "why": why, "who": who, "at": moment.isoformat()}):
        raise NotStored("opening_not_stored")
    return seal


def sealed_dates(store: Any) -> List[Dict[str, Any]]:
    """Every sealed date, oldest first, with whether any opening for a reason but the weekly check was made."""
    seen = {str(r.get("date")) for r in store.load_run_records(kind=OPEN_KIND, limit=RECORD_LIMIT) if r.get("why") != WEEKLY}
    days = sorted(str(r.get("date")) for r in store.load_run_records(kind=KIND, limit=RECORD_LIMIT))
    return [{"date": day, "seen": day in seen} for day in days]
