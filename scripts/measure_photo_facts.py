#!/usr/bin/env python3
"""The paid trial of the model's facts for a night's photograph, one store record per night, publishing nothing.

  measure_photo_facts.py --max-usd N [DATE...]      (or PHOTO_FACTS_DATES, separated by commas; 14 at most)

For each date it reads the night's photograph from this checkout (assets/pulse/DATE.webp), asks see.facts_by_model through the guarded
client, and stores photo_facts_trial:DATE with the model's facts only (or None when the model was not sure), the hash of the frozen
prompt and the model. No label is read and none is stored. N is a hard total in dollars for the start, 0.50 at most: a call counts with
its full reserved cost until its reply says what it used, and a call that could pass the cap is not made. A night that has its record is
not asked again. It runs only in GitHub Actions; --local-fake runs the same code on a fake client and an in-memory store (for tests), and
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
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import Budget, CapReached, CappedGuard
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
REFUSE_CAP, REFUSE_OUTSIDE, REFUSE_FAKE_IN_ACTIONS, REFUSE_DATES, REFUSE_CLIENT = 1, 2, 3, 4, 5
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


def run(store: Any, root: Path, client: Any, dates: Sequence[str], budget: Budget) -> Dict[str, int]:
    """Ask for every date that has no record yet, and store each record as it comes. Counts only."""
    counts = {"nights": 0, "calls": 0, "stored": 0, "kept": 0, "none": 0, "missing": 0, "stopped": 0}
    settling = _Settling(client, budget, counts)
    for day in sorted(set(dates)):
        counts["nights"] += 1
        record_id = f"{KIND}:{day}"
        if store.load_run_record(record_id) is not None:
            counts["kept"] += 1
            continue
        try:
            photograph = (root / "assets" / "pulse" / f"{day}.webp").read_bytes()
        except OSError:
            counts["missing"] += 1
            continue
        try:
            facts = see.facts_by_model(photograph, settling)
        except CapReached:
            counts["stopped"] = STOP_CAP
            break
        except see.SpendRefused:
            counts["stopped"] = STOP_BLOCKED
            break
        except Exception:
            counts["stopped"] = STOP_FAILED
            break
        record = {"record_schema": 1, "kind": KIND, "date": day, "facts": _facts_record(facts), "prompt_sha256": see.FACTS_PROMPT_SHA256,
                  "model": see.MODEL, "written_at": datetime.now(timezone.utc).isoformat(),
                  "cost_usd": None if budget.last is None else str(budget.last)}
        if not run_record.write_run_record(store, record_id, record):
            counts["stopped"] = STOP_UNSTORED
            break
        counts["stored"] += 1
        counts["none"] += facts is None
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


def _live(cap: Decimal, days: List[str]) -> Tuple[List[str], int]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or os.environ.get("ZEITGEIST_LIVE_LLM") != "1":
        return [REFUSED_LINE % REFUSE_CLIENT], 2
    from google import genai

    from src.zeitgeist.spend_guard import get_spend_guard

    budget = Budget(cap)
    client = guard_genai_client(genai.Client(api_key=key), CappedGuard(get_spend_guard(credential_keys={"gemini": key}), budget))
    counts = run(_store(), ROOT, client, days, budget)
    return [_line(counts, budget)], 3 if counts["stopped"] in (STOP_BLOCKED, STOP_FAILED, STOP_UNSTORED) else 0


def _fake(cap: Decimal, days: List[str]) -> Tuple[List[str], int]:
    from src.state_store import InMemoryStateStore

    budget = Budget(cap)
    counts = run(InMemoryStateStore(), ROOT, _FakeClient(), days, budget)
    return [_line(counts, budget)], 0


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
