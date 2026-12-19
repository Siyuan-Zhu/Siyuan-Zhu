#!/usr/bin/env python3
"""Ask Gemini to mark what must stay whole in the photograph of past nights, as a trial run by the owner.

run --plan PLAN --max-usd N runs in the owner-started workflow. PLAN is DATE=UNSPLASH_ID pairs separated by commas,
at most 30. N is more than 0 and at most 0.50 dollars over this run. For each pair it fetches the photograph from
unsplash.com, then asks src/zeitgeist/photo_facts.py about it once, through the spend guard. A photograph that cannot
be fetched costs nothing. It stops before a call that could pass the cap, and makes no call between 03:00 and 05:00 in
New York. It stores nothing and publishes nothing, and prints one JSON object of numbers and true or false only.
"""
from __future__ import annotations

import argparse
import json
import re
import logging
import sys
import time
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from urllib.parse import urlsplit
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import Budget, CappedGuard, CapReached, _client_and_guard, _money
from src.zeitgeist import photo_facts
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
REFUSE_CAP, REFUSE_PLAN, REFUSE_CLIENT = 1, 2, 3


class QuietHours(RuntimeError):
    """No call is made between 03:00 and 05:00 in New York."""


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

    def __init__(self, client: Any, budget: Budget, now: Callable[[], datetime]) -> None:
        self.refusal: Optional[BaseException] = None
        self.models = self
        self._client, self._budget, self._now = client, budget, now

    def _check_hours(self) -> None:
        # Runs once a call is admitted and before it is made, so a clock that passed 03:00 since the loop began is seen.
        if quiet(self._now()):
            self._budget.release()
            raise QuietHours()

    def generate_content(self, **kwargs: Any) -> Any:
        self._budget.last = None
        self._budget.before_call = self._check_hours
        try:
            reply = self._client.models.generate_content(**kwargs)
        except BaseException as error:
            if isinstance(error, (CapReached, SpendBlocked, QuietHours)):
                self.refusal = error
            if self._budget.last is not None and refused_before_dispatch(error):
                self._budget.release()
            raise
        self._budget.settle(reply)
        return reply


def run_trial(pairs: List[Tuple[str, str]], fetch: Callable[[str], Optional[Tuple[bytes, str]]], raw_client: Any,
              guard: Any, *, max_usd: Decimal, now: Callable[[], datetime] = _now) -> Dict[str, Any]:
    budget = Budget(max_usd)
    watched = Watched(guard_genai_client(raw_client, CappedGuard(guard, budget)), budget, now)
    nights: Dict[str, Any] = {}
    not_fetched: List[str] = []
    stopped: Optional[str] = None
    unparsed = 0
    for day, photo_id in pairs:
        if quiet(now()):
            stopped = "quiet_hours"
            break
        try:
            photo = fetch(PHOTO_URL % photo_id)
        except Exception:
            photo = None
        if photo is None:
            not_fetched.append(day)
            continue
        facts, _ = photo_facts.ask(watched, MODEL, photo[0], photo[1])
        if isinstance(watched.refusal, QuietHours):
            stopped = "quiet_hours"
            break
        if isinstance(watched.refusal, CapReached):
            stopped = "cap"
            break
        if isinstance(watched.refusal, SpendBlocked):
            stopped = "blocked"
            break
        nights[day] = facts
        unparsed += not facts["sure"]
    return {"by": BY, "nights": nights, "calls": budget.calls, "not_fetched": not_fetched, "stopped": stopped,
            "spent_usd": str(_money(budget.spent).quantize(Decimal("0.0001"))), "unparsed": unparsed}


def _run_main(plan: str, max_usd: str) -> Tuple[List[str], int]:
    cap = _cap(max_usd)
    if cap is None:
        return [REFUSED_LINE % REFUSE_CAP], 2
    pairs = parse_plan(plan)
    if pairs is None:
        return [REFUSED_LINE % REFUSE_PLAN], 2
    client, guard = _client_and_guard()
    if client is None:
        return [REFUSED_LINE % REFUSE_CLIENT], 2
    result = run_trial(pairs, _fetch, client, guard, max_usd=cap, now=_now)
    if result["not_fetched"] and len(result["not_fetched"]) == len(pairs):
        code = 4
    else:
        code = 3 if result["stopped"] == "blocked" else 0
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
