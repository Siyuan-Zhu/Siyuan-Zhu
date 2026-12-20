#!/usr/bin/env python3
"""The paid trial of the model's facts for a night's photograph, one store record per night, publishing nothing.

  measure_photo_facts.py --max-usd N [DATE...]      (or PHOTO_FACTS_DATES, separated by commas; 14 at most)

For each date it reads the night's photograph from this checkout (assets/pulse/DATE.webp), asks see.facts_by_model through the guarded
client, and stores photo_facts_trial:DATE with the model's facts only (or None), why there are none (see.REASONS), the finish reason and token
counts of the reply, what the night was charged, the hash of the frozen prompt and the model. No label and no reply text is stored. N is a
hard total in dollars, 0.50 at most, for all starts together: a start may spend N less what the stored records say earlier starts charged,
and refuses to start when nothing is left. A call counts with its full reserved cost until its reply says what it used, and a call that
could pass the cap is not made. A night that has its record is not asked again, except one whose reason is cut_off or malformed: that is
not a measurement of the model, so the next start asks again. It runs only in GitHub Actions; --local-fake runs the same code on a fake client and an in-memory store (for tests), and
is refused in Actions. The log has numbers and fixed codes only.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import Budget, CapReached, CappedGuard, reply_facts
from src.sound import see
from src.zeitgeist import run_record
from src.zeitgeist.spend_guard import guard_genai_client, refused_before_dispatch

KIND = "photo_facts_trial"
MAX_USD = Decimal("0.50")
MOST_NIGHTS = 14
DATES_ENV = "PHOTO_FACTS_DATES"
DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
REFUSED_LINE = "[measure_photo_facts] refused=%d"
FAILED_LINE = "[measure_photo_facts] failed=1"
COUNTS_LINE = "[measure_photo_facts] nights=%d calls=%d stored=%d kept=%d none=%d missing=%d stopped=%d spent_usd=%s"
REFUSE_CAP, REFUSE_OUTSIDE, REFUSE_FAKE_IN_ACTIONS, REFUSE_DATES, REFUSE_CLIENT, REFUSE_SPENT = 1, 2, 3, 4, 5, 6
RECORD_LIMIT = 5000
# Why a start stopped early: the cap, the spend guard, a call that failed, or a record that could not be stored.
STOP_CAP, STOP_BLOCKED, STOP_FAILED, STOP_UNSTORED = 1, 2, 3, 4
FAKE_REPLY = {"subject": "a fake subject", "boxes": [[0.3, 0.2, 0.5, 0.6]], "confidence": 0.9}


class _FakeClient:
    """A client with one canned reply, for --local-fake."""

    def __init__(self) -> None:
        self.models = self

    def generate_content(self, **kwargs: Any) -> Any:
        return type("Reply", (), {"text": json.dumps(FAKE_REPLY)})()


class _Settling:
    """The guarded client of the start: counts its calls, settles each at what its reply used, gives back one refused before dispatch."""

    def __init__(self, client: Any, budget: Budget, counts: Dict[str, int]) -> None:
        self._models, self._budget, self._counts = client.models, budget, counts
        self.models = self

    def generate_content(self, **kwargs: Any) -> Any:
        self._budget.last = None
        self._budget.settled = False
        try:
            reply = self._models.generate_content(**kwargs)
        except CapReached:
            raise
        except Exception as error:
            if refused_before_dispatch(error):
                self._budget.release()
            else:
                self._counts["calls"] += 1
            raise
        self._counts["calls"] += 1
        self._budget.settle(reply)
        return reply


def _facts_record(facts: Any) -> Optional[Dict[str, Any]]:
    if facts is None:
        return None
    return {"focus": list(facts.focus), "keep": [list(box) for box in facts.keep], "tones": list(facts.tones)}


def _decimal(value: Any) -> Optional[Decimal]:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() and number >= 0 else None


def _charged(record: Optional[Dict[str, Any]]) -> Decimal:
    """What a stored record says its night was charged in all; nothing when it says nothing, the whole cap when it cannot be read."""
    value = None if record is None else record.get("charged_usd")
    if value is None:
        return Decimal("0")
    number = _decimal(value)
    return MAX_USD if number is None else number


def room(store: Any, cap: Decimal) -> Optional[Decimal]:
    """What this start may spend: its cap, less what every earlier start charged, so that MAX_USD holds in all. None when nothing is left."""
    spent = sum((_charged(record) for record in store.load_run_records(kind=KIND, limit=RECORD_LIMIT) if record.get("kind") == KIND), Decimal("0"))
    left = min(cap, MAX_USD - spent)
    return left if left > 0 else None


def run(store: Any, root: Path, client: Any, dates: Sequence[str], budget: Budget) -> Dict[str, int]:
    """Ask for every date that has no record yet (or whose record is cut_off or malformed), and store each record as it comes. Counts only."""
    counts = {"nights": 0, "calls": 0, "stored": 0, "kept": 0, "none": 0, "missing": 0, "stopped": 0}
    settling = _Settling(client, budget, counts)
    for day in sorted(set(dates)):
        counts["nights"] += 1
        record_id = f"{KIND}:{day}"
        earlier = store.load_run_record(record_id)
        if earlier is not None and earlier.get("reason") not in see.MEASURE_AGAIN:
            counts["kept"] += 1
            continue
        try:
            photograph = (root / "assets" / "pulse" / f"{day}.webp").read_bytes()
        except OSError:
            counts["missing"] += 1
            continue
        try:
            reading = see.read_by_model(photograph, settling)
        except CapReached:
            counts["stopped"] = STOP_CAP
            break
        except see.SpendRefused:
            counts["stopped"] = STOP_BLOCKED
            break
        except Exception:
            counts["stopped"] = STOP_FAILED
            break
        # charged_usd is what the night has cost in all starts: an earlier cut_off or malformed ask stays in the sum, so the cap holds.
        charged = _charged(earlier) + (budget.last or Decimal("0")) if earlier is not None or budget.last is not None else None
        record = {"record_schema": 2, "kind": KIND, "date": day, "facts": _facts_record(reading.facts), "reason": reading.reason,
                  "reply_facts": reply_facts(reading.reply), "prompt_sha256": see.FACTS_PROMPT_SHA256, "model": see.MODEL,
                  "written_at": datetime.now(timezone.utc).isoformat(), "charged_usd": None if charged is None else str(charged),
                  "settled_from_usage": budget.settled}
        if not run_record.write_run_record(store, record_id, record):
            counts["stopped"] = STOP_UNSTORED
            break
        counts["stored"] += 1
        counts["none"] += reading.facts is None
    return counts


def _line(counts: Dict[str, int], budget: Budget) -> str:
    return COUNTS_LINE % (*(counts[name] for name in ("nights", "calls", "stored", "kept", "none", "missing", "stopped")), f"{budget.spent:.4f}")


def _cap(text: str) -> Optional[Decimal]:
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") < cap <= MAX_USD else None


def _dates(given: Sequence[str]) -> Optional[List[str]]:
    days = list(given) or [part.strip() for part in os.environ.get(DATES_ENV, "").split(",") if part.strip()]
    try:
        for day in days:
            if not DAY.fullmatch(day):
                return None
            date.fromisoformat(day)
    except ValueError:
        return None
    return days if days and len(set(days)) <= MOST_NIGHTS else None


def _store() -> Any:
    from src.state_store import get_state_store

    return get_state_store(repo_root=ROOT)


def start(store: Any, make_client: Callable[[Budget], Any], cap: Decimal, days: List[str], root: Path = ROOT) -> Tuple[List[str], int]:
    """One start: its budget is what the cap leaves after every earlier start; with nothing left it refuses before any call."""
    left = room(store, cap)
    if left is None:
        return [REFUSED_LINE % REFUSE_SPENT], 2
    budget = Budget(left)
    counts = run(store, root, make_client(budget), days, budget)
    return [_line(counts, budget)], 3 if counts["stopped"] in (STOP_BLOCKED, STOP_FAILED, STOP_UNSTORED) else 0


def _live(cap: Decimal, days: List[str]) -> Tuple[List[str], int]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or os.environ.get("ZEITGEIST_LIVE_LLM") != "1":
        return [REFUSED_LINE % REFUSE_CLIENT], 2
    from google import genai

    from src.zeitgeist.spend_guard import get_spend_guard

    guard = get_spend_guard(credential_keys={"gemini": key})
    return start(_store(), lambda budget: guard_genai_client(genai.Client(api_key=key), CappedGuard(guard, budget)), cap, days)


def _fake_store() -> Any:
    from src.state_store import InMemoryStateStore

    return InMemoryStateStore()


def _fake(cap: Decimal, days: List[str]) -> Tuple[List[str], int]:
    return start(_fake_store(), lambda budget: _FakeClient(), cap, days, ROOT)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-usd", required=True)
    parser.add_argument("--local-fake", action="store_true")
    parser.add_argument("dates", nargs="*")
    args = parser.parse_args(argv)
    cap = _cap(args.max_usd)
    in_actions = os.environ.get("GITHUB_ACTIONS") == "true"
    if cap is None:
        refusal = REFUSE_CAP
    elif in_actions and args.local_fake:
        refusal = REFUSE_FAKE_IN_ACTIONS
    elif not in_actions and not args.local_fake:
        refusal = REFUSE_OUTSIDE
    else:
        days = _dates(args.dates)
        refusal = REFUSE_DATES if days is None else 0
    if refusal:
        print(REFUSED_LINE % refusal)
        return 2
    # Library prints and log records can carry private text; none of it leaves this process.
    hidden = StringIO()
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(hidden), redirect_stderr(hidden):
            try:
                lines, code = (_fake if args.local_fake else _live)(cap, days)
            except BaseException:
                lines, code = [FAILED_LINE], 3
    finally:
        logging.disable(logging.NOTSET)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
