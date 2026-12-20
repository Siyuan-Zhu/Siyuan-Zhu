#!/usr/bin/env python3
"""Ask Gemini once a night to mark what must stay whole in tonight's photograph, and keep the answer private.

It reuses the owner's trial (scripts/photo_facts_trial.py): the same ask through the real spend guard, a placeholder
record first and the final record after, the photograph shrunk to fit 384 pixels, no sampling control, and a night
given_up after two tries. The record is photo_facts:DATE, in the private store only: no file is written and no fact is
printed. The placeholder says "final": false and the finished record "final": true.

Tonight's photograph is the one in data/zeitgeist_state.json (media_provenance.asset_id), used only when that state's
edition date is today in New York. Any other state, a bad id or an id that is not from unsplash is refused with a fixed
code and no call. It is safe to start many times a night: a night whose record has facts or a reason of its own is
skipped, and a night that gave no facts is asked at most twice. Each try is first claimed with a record of its own, so
two starts at once make one call, and a start that finds a placeholder or a claim still in flight (written less than 15
minutes ago, or at a time it cannot read) refuses with the word claimed; a claim older than that, with no placeholder
behind it, is dead and the next try is taken. A second try that never finished is closed once as given_up, with no
call. The record keeps photo_key, a short hash of the photograph's id: a record with facts for the same photograph is
never asked again or overwritten, and another photograph on the same night is asked again from the first try, inside
the same caps, which count every charge of the night.

Caps: a night is charged at most 0.02 dollars in all and a New York month at most 0.50, from the stored charges of the
photo_facts records of that month; a record whose charge cannot be read counts as the whole night cap. A call whose
reserve does not fit the room left is refused before it is made. It makes no call between 02:45 and 05:00 in New York,
runs only in the public repository (GITHUB_REPOSITORY) and only when the store is Firestore.

It prints one JSON line of numbers, dates, true or false and fixed words: no photograph id and no words the model wrote.
A night whose state has no photograph of Unsplash (none, an empty id or another provider) prints {"skipped":
"no_photograph"} and exits 0. When every try left has a dead claim it refuses with code 7 and the word claims_dead, with no
fetch and no call. Exit 0 for a night asked or skipped, 2 for a refusal (the line says which), 3 for a failure, a store that would not
keep a record or a guard that blocked, 4 when the photograph could not be fetched.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import photo_facts_trial as trial
from scripts.compare_notice import _client_and_guard
from scripts.photo_facts_trial import NEW_YORK, PUBLIC_REPOSITORY, _decimal, _is_firestore, _store
from src.zeitgeist import photo_facts, run_record
from src.zeitgeist.photo_facts import BY

KIND = "photo_facts"
NIGHT_CAP = Decimal("0.02")
MONTH_CAP = Decimal("0.50")
RECORD_LIMIT = 5000
STATE_FILE = ROOT / "data" / "zeitgeist_state.json"
QUIET_FROM, QUIET_TO = 2 * 60 + 45, 5 * 60
REFUSE_REPO, REFUSE_QUIET, REFUSE_STORE, REFUSE_STATE, REFUSE_CLIENT, REFUSE_CAP, REFUSE_CLAIMED = 1, 2, 3, 4, 5, 6, 7
WHY = {REFUSE_REPO: "repository", REFUSE_QUIET: "quiet_hours", REFUSE_STORE: "store", REFUSE_STATE: "state",
       REFUSE_CLIENT: "client", REFUSE_CAP: "cap", REFUSE_CLAIMED: "claimed"}
CLAIM_KIND = "photo_facts_claim"
# A placeholder or a claim written less than this long ago belongs to a start that may still be running. It is longer
# than the job's timeout (10 minutes), which a test pins.
IN_FLIGHT = timedelta(minutes=15)
_now = trial._now


def _fetch(url: str) -> Optional[Tuple[bytes, str]]:
    return trial._fetch(url)


def _load_state() -> Any:
    return json.loads(STATE_FILE.read_text(encoding="utf-8"))


def _new_york(now: datetime) -> datetime:
    return now.astimezone(NEW_YORK)


def quiet_now(now: datetime) -> bool:
    """True from 02:45 up to, not including, 05:00 in New York."""
    local = _new_york(now)
    return QUIET_FROM <= local.hour * 60 + local.minute < QUIET_TO


def _charge(record: Optional[Dict[str, Any]]) -> Decimal:
    """What a stored record says its night was charged; none is nothing, and one that says nothing readable is the
    whole night cap."""
    if record is None:
        return Decimal("0")
    number = _decimal(record.get("charged_usd")) if record.get("charged_usd") is not None else None
    return NIGHT_CAP if number is None else number


def _in_month(record: Dict[str, Any], month: str) -> bool:
    day = record.get("date")
    try:
        return date.fromisoformat(day).strftime("%Y-%m") == month
    except (TypeError, ValueError):
        return True  # a record that cannot say its night counts, so the cap holds


def room(store: Any, day: str) -> Optional[Decimal]:
    """What tonight may still be charged: the smaller of the night's cap less its stored charge and the month's cap
    less every stored charge of the month. None when nothing is left."""
    spent = Decimal("0")
    for record in store.load_run_records(kind=KIND, limit=RECORD_LIMIT):
        if record.get("kind") == KIND and _in_month(record, day[:7]):
            spent += _charge(record)
    left = min(NIGHT_CAP - _charge(store.load_run_record(f"{KIND}:{day}")), MONTH_CAP - spent)
    return left if left > 0 else None


NO_PHOTOGRAPH = "no_photograph"


def tonights_photograph(state: Any, today: str) -> Tuple[Optional[str], Optional[str]]:
    """(the Unsplash id, None) when the state's edition date is today and its photograph is a valid id of Unsplash;
    (None, "no_photograph") when the state has no photograph of Unsplash (none, an empty id or another provider), which
    is a normal night; (None, "state") for any fault: another date, a state that cannot be read or an id that is not valid."""
    try:
        if state["date_iso"] != today:
            return None, "state"
        provenance = state.get("media_provenance")
        if provenance is None:
            return None, NO_PHOTOGRAPH
        photo_id = provenance.get("asset_id")
        if photo_id is None or photo_id == "" or provenance.get("provider") != "unsplash":
            return None, NO_PHOTOGRAPH
        if type(photo_id) is not str or not trial.ID_RE.fullmatch(photo_id):
            return None, "state"
        return photo_id, None
    except Exception:
        return None, "state"


def photo_key(photo_id: str) -> str:
    """The first 16 hex characters of the id's sha256: it says which photograph a record is about and is never printed."""
    return hashlib.sha256(photo_id.encode("utf-8")).hexdigest()[:16]


def claim_id(day: str, key: str, tries: int) -> str:
    """The id that one try of one night's photograph claims, so that two starts cannot both pay for it."""
    return f"{KIND}:{day}:{key}:try{tries}"


def _lately(written_at: Any, now: datetime) -> bool:
    """True when the time is less than IN_FLIGHT ago, or cannot be read: it fails closed, as if its start still runs."""
    try:
        return now - datetime.fromisoformat(written_at) < IN_FLIGHT
    except Exception:
        return True


def _claimer(store: Any, key: str, now: Any) -> Tuple[Any, Any]:
    def claim(day: str, tries: int) -> Any:
        """The try this start holds: the one asked for, or the next after a claim that died (older than IN_FLIGHT with
        no placeholder behind it). False when a live claim holds it, None when a claim cannot be stored."""
        while tries <= trial.MAX_TRIES:
            made = run_record.create_run_record(store, claim_id(day, key, tries), {
                "kind": CLAIM_KIND, "date": day, "tries": tries, "written_at": now().isoformat()})
            if made is None or made:
                return made and tries
            try:
                held = store.load_run_record(claim_id(day, key, tries))
                if _lately(held.get("written_at"), now()):
                    return False
            except Exception:
                return False
            tries += 1
        return False

    def unclaim(day: str, tries: int) -> None:
        try:
            store.delete_run_record(claim_id(day, key, tries))
        except Exception:
            pass

    return claim, unclaim


def _line(**fields: Any) -> Dict[str, Any]:
    return {"by": BY, **fields}


def _refused(code: int, why: Optional[str] = None) -> Tuple[Dict[str, Any], int]:
    return _line(refused=code, why=why or WHY[code]), 2


def _claims_dead(store: Any, key: str, day: str, first: int, now: datetime) -> bool:
    """True when every try left, from first up to the last, has a claim and all of them are dead: the night can never
    be asked, and no start is still running."""
    if first > trial.MAX_TRIES:
        return False
    for tries in range(first, trial.MAX_TRIES + 1):
        held = store.load_run_record(claim_id(day, key, tries))
        if held is None or _lately(held.get("written_at"), now):
            return False
    return True


def _final(record: Dict[str, Any]) -> bool:
    """False only for a placeholder: a record from before the flag counts as final."""
    return record.get("final") is not False


def _in_flight(record: Dict[str, Any], now: datetime) -> bool:
    """A placeholder written lately, or one whose time cannot be read: its start may still be running."""
    return not _final(record) and _lately(record.get("written_at"), now)


def _finished(record: Optional[Dict[str, Any]]) -> bool:
    """A night whose record has facts or a reason of its own, or that has had its two tries and the second one ended."""
    return (record is not None and record.get("by") == BY and (
        record.get("reason") not in photo_facts.MEASURE_AGAIN
        or (trial._count(record, "tries") >= trial.MAX_TRIES and _final(record))))


def _reason(record: Optional[Dict[str, Any]]) -> Optional[str]:
    reason = None if record is None else record.get("reason")
    return reason if reason in photo_facts.REASONS else None


def _run() -> Tuple[Dict[str, Any], int]:
    import os

    if os.environ.get("GITHUB_REPOSITORY") != PUBLIC_REPOSITORY:
        return _refused(REFUSE_REPO)
    now = _now()
    if quiet_now(now):
        return _refused(REFUSE_QUIET)
    store = _store()
    if not _is_firestore(store):
        return _refused(REFUSE_STORE)
    today = _new_york(now).date().isoformat()
    try:
        photo_id, fault = tonights_photograph(_load_state(), today)
    except Exception:
        photo_id, fault = None, "state"
    if fault == NO_PHOTOGRAPH:
        return _line(skipped=NO_PHOTOGRAPH), 0
    if photo_id is None:
        return _refused(REFUSE_STATE)
    key = photo_key(photo_id)
    record_id = f"{KIND}:{today}"
    earlier = store.load_run_record(record_id)
    if earlier is not None and _in_flight(earlier, now):
        return _refused(REFUSE_CLAIMED)
    if earlier is not None and earlier.get("photo_key") == key:
        if _finished(earlier):
            return _line(date=today, skipped=True, calls=0, reason=_reason(earlier), stopped=None, final=_final(earlier)), 0
        if not _final(earlier) and trial._count(earlier, "tries") >= trial.MAX_TRIES:
            # A second try that never finished is closed once, with no call, instead of being skipped for ever.
            closed = {**earlier, "reason": photo_facts.GIVEN_UP, "final": True, "written_at": now.isoformat()}
            if not run_record.write_run_record(store, record_id, closed):
                return _line(date=today, skipped=False, calls=0, reason=None, stopped="unstored", final=False), 3
            return _line(date=today, skipped=False, calls=0, reason=photo_facts.GIVEN_UP, stopped=None, final=True), 0
    first = (trial._count(earlier, "tries") if earlier is not None and earlier.get("photo_key") == key else 0) + 1
    if _claims_dead(store, key, today, first, now):
        return _refused(REFUSE_CLAIMED, "claims_dead")
    client, guard = _client_and_guard()
    if client is None:
        return _refused(REFUSE_CLIENT)
    left = room(store, today)
    if left is None:
        return _refused(REFUSE_CAP)
    claim, unclaim = _claimer(store, key, lambda: _now())
    result = trial.run_trial([(today, photo_id)], lambda url: _fetch(url), client, guard, store, max_usd=left,
                             now=lambda: _now(), kind=KIND, quiet_now=quiet_now, mark_final=True,
                             extra={"photo_key": key}, claim=claim, unclaim=unclaim)
    stopped = result["stopped"]
    if stopped == "quiet_hours":
        return _refused(REFUSE_QUIET)
    if stopped == "cap":
        return _refused(REFUSE_CAP)
    if stopped == "claimed":
        return _refused(REFUSE_CLAIMED)
    after = store.load_run_record(f"{KIND}:{today}")
    out = _line(date=today, skipped=False, calls=result["calls"], reason=_reason(after) if result["calls"] else None,
                stopped=stopped, final=None if after is None else after.get("final") is True,
                tries=trial._count(after, "tries"), not_fetched=bool(result["not_fetched"]),
                spent_usd=result["spent_usd"])
    if result["not_fetched"]:
        return out, 4
    return out, 3 if stopped in ("blocked", "unstored") else 0


def main(argv: Optional[List[str]] = None) -> int:
    if argv:
        return 2
    hidden = StringIO()
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(hidden), redirect_stderr(hidden):
            try:
                line, code = _run()
            except BaseException:
                # Interrupts included: their messages are never printed.
                line, code = _line(failed=True), 3
    finally:
        logging.disable(logging.NOTSET)
    print(json.dumps(line))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
