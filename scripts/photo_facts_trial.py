#!/usr/bin/env python3
"""Ask Gemini to mark what must stay whole in the photograph of past nights, as a trial run by the owner.

run --plan PLAN --max-usd N runs in the owner-started workflow. PLAN is DATE=UNSPLASH_ID pairs separated by commas,
at most 30. N is more than 0 and at most 0.50 dollars over this run. For each pair it fetches the photograph from
unsplash.com, then asks src/zeitgeist/photo_facts.py about it once, through the spend guard. A photograph that cannot
be fetched costs nothing. The photograph is shrunk to fit 384 pixels (the most the spend guard prices) and sent as a JPEG; no
sampling control is sent. It runs only in the public repository (GITHUB_REPOSITORY), so the sandbox and forks cannot spend
a second 0.50. It stops before a call that could pass the cap, and makes no call between 03:00 and 05:00 in
New York.

Each asked night leaves one private record, photo_facts_trial:DATE: the facts, why there are none when they are unsure
(photo_facts.REASONS), the reply's finish reason and token counts, what the night was charged, the model. No reply text,
photograph id or label is stored. Before each call a placeholder record (reason failed, the reserve as the charge) is
stored, so a call that dies is still counted. N is a total for all starts together, 0.50 at most: a start may spend the
smaller of N and 0.50 less what the stored records say earlier starts charged, and refuses when nothing is left. A night
whose record has facts or a reason of its own is not asked again; one that is malformed, cut_off or failed is asked again
on the next start, except that a night with no facts on its second try is given_up. Each record counts its tries. The
cap across starts needs the real store: the run refuses unless STATE_STORE_BACKEND is firestore and the store is
Firestore. It publishes nothing. It prints one JSON object of numbers, true or false, dates and fixed words (the kinds
and directions in the facts, and the word that says why a run stopped), with no free text: the words the model wrote
stay in the private record.
"""
from __future__ import annotations

import argparse
import json
import re
import logging
import os
import sys
import time
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from urllib.parse import urlsplit
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import Budget, CappedGuard, CapReached, RecordNotStored, _client_and_guard, _money, reply_facts
from src.zeitgeist import photo_facts, run_record
from src.zeitgeist.photo_facts import BY
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client, refused_before_dispatch

MODEL = "gemini-3.8-flash"
MAX_USD = Decimal("0.50")
MAX_PAIRS = 30
MAX_BYTES = 5 * 1024 * 1024
FETCH_SECONDS = 20
FETCH_TOTAL_SECONDS = 30
PHOTO_HOSTS = ("unsplash.com", "images.unsplash.com")
IMAGE_TYPES = ("image/jpeg", "image/png")
PHOTO_URL = "https://unsplash.com/photos/%s/download?force=true&w=1080"
ID_RE = re.compile(r"[A-Za-z0-9_-]{6,20}")
CAP_RE = re.compile(r"\d+(?:\.\d+)?")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
NEW_YORK = ZoneInfo("America/New_York")
QUIET_HOURS = range(3, 5)
REFUSED_LINE = "[photo_facts_trial] refused=%d"
FAILED_LINE = "[photo_facts_trial] failed=1"
REFUSE_CAP, REFUSE_PLAN, REFUSE_CLIENT, REFUSE_STORE, REFUSE_SPENT, REFUSE_REPO = 1, 2, 3, 4, 5, 6
# The one repository where the 0.50 dollars may be spent: the sandbox and any fork are refused.
PUBLIC_REPOSITORY = "Siyuan-Zhu/Siyuan-Zhu"
# The spend guard prices an inline image only when it is a single raster of at most 384 pixels on its long side.
MAX_SIDE = 384
KIND = "photo_facts_trial"
RECORD_LIMIT = 5000
MAX_TRIES = 2


class QuietHours(RuntimeError):
    """No call is made between 03:00 and 05:00 in New York."""


class AlreadyClaimed(RuntimeError):
    """Another start already claimed this try of the night, so this one makes no call."""


_monotonic = time.monotonic


def _now() -> datetime:
    return datetime.now(timezone.utc)


def quiet(now: datetime) -> bool:
    return now.astimezone(NEW_YORK).hour in QUIET_HOURS


def _cap(text: str) -> Optional[Decimal]:
    if not CAP_RE.fullmatch(text.strip()):
        return None
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") < cap <= MAX_USD else None


def parse_plan(text: str) -> Optional[List[Tuple[str, str]]]:
    """The (date, id) pairs, or None when the plan is empty, too long, repeats a date or has a bad date or id."""
    pairs: List[Tuple[str, str]] = []
    for item in text.split(","):
        day, equals, photo_id = item.partition("=")
        if not equals or not DATE_RE.fullmatch(day) or not ID_RE.fullmatch(photo_id):
            return None
        try:
            date.fromisoformat(day)
        except ValueError:
            return None
        pairs.append((day, photo_id))
    if not 0 < len(pairs) <= MAX_PAIRS or len({day for day, _ in pairs}) != len(pairs):
        return None
    return pairs


def _shrunk(photo: Tuple[bytes, str]) -> Optional[Tuple[bytes, str]]:
    """The photograph as a JPEG that fits 384 pixels, as the photo critic sends it; None when it is not a picture.
    The boxes are shares of the frame, so they stay true."""
    try:
        with Image.open(BytesIO(photo[0])) as opened:
            # Browsers show a photograph the way its EXIF turn says, and the boxes are in the frame people see.
            picture = ImageOps.exif_transpose(opened).convert("RGB")
        picture.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
        encoded = BytesIO()
        picture.save(encoded, format="JPEG", quality=85)
        return encoded.getvalue(), "image/jpeg"
    except Exception:
        return None


def _unsplash(url: Any) -> bool:
    """True for an https address on exactly unsplash.com or images.unsplash.com."""
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and parts.hostname in PHOTO_HOSTS
    except Exception:
        return False


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Refuses any redirect hop that does not go to https on unsplash.com or images.unsplash.com, before it is made."""

    def redirect_request(self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: str) -> Any:
        if not _unsplash(newurl):
            raise OSError("redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(request: Any, timeout: float) -> Any:
    return urllib.request.build_opener(_SameHostRedirects()).open(request, timeout=timeout)


def _fetch(url: str) -> Optional[Tuple[bytes, str]]:
    """The photograph and its type, or None when it cannot be had in 30 seconds, is not a jpeg or png from unsplash,
    or is over 5 MB."""
    try:
        deadline = _monotonic() + FETCH_TOTAL_SECONDS
        request = urllib.request.Request(url, headers={"User-Agent": "photo-facts-trial"})
        with _open(request, FETCH_SECONDS) as response:
            mime = str(response.headers.get("Content-Type", "")).split(";")[0].strip().lower()
            if mime not in IMAGE_TYPES or not _unsplash(response.geturl()):
                return None
            body = b""
            while len(body) <= MAX_BYTES:
                if _monotonic() > deadline:
                    return None
                piece = response.read(min(65536, MAX_BYTES + 1 - len(body)))
                if not piece:
                    break
                body += piece
        return (body, mime) if 0 < len(body) <= MAX_BYTES and _monotonic() <= deadline else None
    except Exception:
        return None


class Watched:
    """The guarded client, remembering a refusal the one-call reader would hide and settling each reply's cost."""

    def __init__(self, client: Any, budget: Budget, now: Callable[[], datetime],
                 quiet_now: Optional[Callable[[datetime], bool]] = None) -> None:
        self._quiet = quiet_now or quiet
        self.refusal: Optional[BaseException] = None
        self.settled = False
        # Set by the run for each night: stores the night's charge once its call is admitted, before it is dispatched.
        self.place: Callable[[], None] = lambda: None
        self.models = self
        self._client, self._budget, self._now = client, budget, now

    def _check_hours(self) -> None:
        # Runs once a call is admitted and before it is made, so a clock that passed 03:00 since the loop began is seen.
        if self._quiet(self._now()):
            self._budget.release()
            raise QuietHours()
        self.place()

    def generate_content(self, **kwargs: Any) -> Any:
        self._budget.last = None
        self._budget.settled = self.settled = False
        self._budget.before_call = self._check_hours
        try:
            reply = self._client.models.generate_content(**kwargs)
        except BaseException as error:
            if isinstance(error, (CapReached, SpendBlocked, QuietHours, RecordNotStored, AlreadyClaimed)):
                self.refusal = error
            # RecordNotStored and AlreadyClaimed come from the hook that runs before dispatch, so the admission is given back.
            if self._budget.last is not None and (
                    refused_before_dispatch(error) or isinstance(error, (RecordNotStored, AlreadyClaimed))):
                self._budget.release()
            raise
        self._budget.settle(reply)
        self.settled = self._budget.settled
        return reply


def _decimal(value: Any) -> Optional[Decimal]:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def _charged(record: Optional[Dict[str, Any]]) -> Decimal:
    """What a stored record says its night was charged in all (a schema-1 record: its cost_usd). No record is nothing; a
    record that says nothing readable, or null, is the whole cap."""
    if record is None:
        return Decimal("0")
    value = record.get("charged_usd")
    if value is None:
        value = record.get("cost_usd")
    number = None if value is None else _decimal(value)
    return MAX_USD if number is None else number


def _count(record: Optional[Dict[str, Any]], name: str) -> int:
    value = None if record is None else record.get(name)
    return value if type(value) is int and value >= 0 else 0


def room(store: Any, cap: Decimal) -> Optional[Decimal]:
    """What a start may spend: the smaller of its cap and MAX_USD less what every earlier start charged, so that MAX_USD
    holds in all. None when nothing is left."""
    spent = sum((_charged(record) for record in store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
                 if record.get("kind") == KIND), Decimal("0"))
    left = min(cap, MAX_USD - spent)
    return left if left > 0 else None


def _is_firestore(store: Any) -> bool:
    from src.state_store import FirestoreStateStore

    return os.environ.get("STATE_STORE_BACKEND", "").strip().lower() == "firestore" and isinstance(store, FirestoreStateStore)


def _store() -> Any:
    from src.state_store import get_state_store

    return get_state_store(repo_root=ROOT)


def _restore(store: Any, record_id: str, earlier: Optional[Dict[str, Any]]) -> None:
    """A call refused before dispatch cost nothing: put the night's record back as it was."""
    try:
        if earlier is None:
            store.delete_run_record(record_id)
        else:
            run_record.write_run_record(store, record_id, earlier)
    except Exception:
        pass


def printed(facts: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What the log shows of a night: the facts without the words the model wrote (resonance and mood), which stay in
    the private record."""
    return None if facts is None else {key: value for key, value in facts.items() if key not in ("resonance", "mood")}


def run_trial(pairs: List[Tuple[str, str]], fetch: Callable[[str], Optional[Tuple[bytes, str]]], raw_client: Any,
              guard: Any, store: Any, *, max_usd: Decimal, now: Callable[[], datetime] = _now, kind: str = KIND,
              quiet_now: Optional[Callable[[datetime], bool]] = None, mark_final: bool = False,
              extra: Optional[Dict[str, Any]] = None,
              claim: Optional[Callable[[str, int], Any]] = None,
              unclaim: Optional[Callable[[str, int], None]] = None) -> Dict[str, Any]:
    """The nightly step runs this for one night with its own record kind, quiet hours and the final flag: a placeholder
    says "final": false and the finished record says "final": true. extra is kept in every record, and an earlier record
    that differs in one of its keys is another ask: its tries start again but its charge stays in the sum. claim(day,
    try) is made before each call: None when it could not be stored, False when another start holds the try, or the try
    number it took (which is later than the one asked for when an earlier claim was dead, and is the number the record
    then carries); unclaim gives it back when the call was never dispatched. The trial sets none of these."""
    extra = dict(extra or {})
    hours = quiet_now or quiet
    flag = (lambda final: {"final": final}) if mark_final else (lambda final: {})
    budget = Budget(max_usd)
    watched = Watched(guard_genai_client(raw_client, CappedGuard(guard, budget)), budget, now, hours)
    nights: Dict[str, Any] = {}
    not_fetched: List[str] = []
    stopped: Optional[str] = None
    unparsed = 0
    for day, photo_id in pairs:
        if hours(now()):
            stopped = "quiet_hours"
            break
        # Nothing of an earlier night's call may reach this night's record.
        budget.last = None
        watched.settled = False
        record_id = f"{kind}:{day}"
        earlier = store.load_run_record(record_id)
        other = earlier is not None and any(earlier.get(key) != value for key, value in extra.items())
        if earlier is not None and not other and earlier.get("by") == BY and (
                earlier.get("reason") not in photo_facts.MEASURE_AGAIN or _count(earlier, "tries") >= MAX_TRIES):
            nights[day] = printed(earlier.get("facts"))
            continue
        try:
            photo = fetch(PHOTO_URL % photo_id)
        except Exception:
            photo = None
        photo = None if photo is None else _shrunk(photo)
        if photo is None:
            not_fetched.append(day)
            continue
        # An earlier ask's charge stays in the sum, so the cap holds.
        before = _charged(earlier)
        tries = (0 if other else _count(earlier, "tries")) + 1
        placed: List[bool] = []
        claimed: List[bool] = []
        tried = [tries]

        def place(day: str = day, record_id: str = record_id, before: Decimal = before) -> None:
            if claim is not None:
                taken = claim(day, tried[0])
                if taken is None:
                    raise RecordNotStored("claim not stored")
                if taken is False or taken == 0:
                    raise AlreadyClaimed("try already claimed")
                if taken is not True:
                    tried[0] = taken
                claimed.append(True)
            placeholder = {"record_schema": 2, "kind": kind, "date": day, **flag(False), "by": BY, "prompt_sha256": photo_facts.PROMPT_SHA256, "facts": None,
                           "reason": photo_facts.FAILED, "reply_facts": None, "model": MODEL,
                           "tries": tried[0], "written_at": now().isoformat(), **extra,
                           "charged_usd": str(before + (budget.last or Decimal("0"))), "settled_from_usage": False}
            if not run_record.write_run_record(store, record_id, placeholder):
                raise RecordNotStored("charge not stored")
            placed.append(True)

        watched.place = place
        reading = photo_facts.read(watched, MODEL, photo[0], photo[1])
        refusal = watched.refusal
        tries = tried[0]
        if refusal is not None:
            if budget.last is None and (placed or isinstance(refusal, RecordNotStored)):
                _restore(store, record_id, earlier)
            if budget.last is None and claimed and unclaim is not None:
                unclaim(day, tries)
            stopped = ("quiet_hours" if isinstance(refusal, QuietHours) else "cap" if isinstance(refusal, CapReached)
                       else "unstored" if isinstance(refusal, RecordNotStored)
                       else "claimed" if isinstance(refusal, AlreadyClaimed) else "blocked")
            break
        charged = before + (budget.last or Decimal("0"))
        # A night that gives no facts on its second try is not asked a third time: the next reply would be paid for too.
        reason = photo_facts.GIVEN_UP if reading.reason in photo_facts.MEASURE_AGAIN and tries >= MAX_TRIES else reading.reason
        saved = {"record_schema": 2, "kind": kind, "date": day, **flag(True), "by": BY, "prompt_sha256": photo_facts.PROMPT_SHA256, "facts": reading.facts, "reason": reason,
                 "reply_facts": reply_facts(reading.reply), "model": MODEL, "tries": tries,
                 "written_at": now().isoformat(), **extra, "charged_usd": str(charged),
                 "settled_from_usage": watched.settled}
        if not run_record.write_run_record(store, record_id, saved):
            stopped = "unstored"
            break
        nights[day] = printed(reading.facts)
        unparsed += reading.facts is None
    return {"by": BY, "nights": nights, "calls": budget.calls, "not_fetched": not_fetched, "stopped": stopped,
            "spent_usd": str(_money(budget.spent).quantize(Decimal("0.0001"))), "unparsed": unparsed}


def _run_main(plan: str, max_usd: str) -> Tuple[List[str], int]:
    cap = _cap(max_usd)
    if cap is None:
        return [REFUSED_LINE % REFUSE_CAP], 2
    pairs = parse_plan(plan)
    if pairs is None:
        return [REFUSED_LINE % REFUSE_PLAN], 2
    if os.environ.get("GITHUB_REPOSITORY") != PUBLIC_REPOSITORY:
        return [REFUSED_LINE % REFUSE_REPO], 2
    store = _store()
    if not _is_firestore(store):
        return [REFUSED_LINE % REFUSE_STORE], 2
    client, guard = _client_and_guard()
    if client is None:
        return [REFUSED_LINE % REFUSE_CLIENT], 2
    left = room(store, cap)
    if left is None:
        return [REFUSED_LINE % REFUSE_SPENT], 2
    result = run_trial(pairs, _fetch, client, guard, store, max_usd=left, now=_now)
    if result["not_fetched"] and len(result["not_fetched"]) == len(pairs):
        code = 4
    else:
        code = 3 if result["stopped"] in ("blocked", "unstored") else 0
    return [json.dumps(result)], code


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    run = modes.add_parser("run")
    run.add_argument("--plan", required=True)
    run.add_argument("--max-usd", required=True)
    args = parser.parse_args(argv)
    # Library prints and log records can carry private text; none of it leaves this process.
    hidden = StringIO()
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(hidden), redirect_stderr(hidden):
            try:
                lines, code = _run_main(args.plan, args.max_usd)
            except BaseException:
                # Interrupts included: their messages are never printed.
                lines, code = [FAILED_LINE], 3
    finally:
        logging.disable(logging.NOTSET)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
