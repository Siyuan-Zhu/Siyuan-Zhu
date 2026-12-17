#!/usr/bin/env python3
"""Test the notice instructions against today's on past nights, before they go live.

run --max-usd N runs in the owner-started workflow. For each archived night it sends the Director the exact
prompt it got that night ("today") and the same prompt changed by notice.apply ("notice"), once each on the
configured Gemini 4 Director model, through the spend guard. It stores one private run record per night and arm
and prints only numbers. A stored night and arm is never asked again.

page OUT_DIR --seed S runs on the owner's machine only. It reads the stored records and writes, readable by the
owner only: editions.json (each night as two unlabelled editions, word and gloss only), posts.json (the titles
each edition rests on, to be shown after the editions), key.json (which letter is which arm) and searches.json
(each arm's photo searches).
"""
from __future__ import annotations

import argparse
import ast
import json
import logging
import math
import os
import random
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_arms_local import _inside_git_checkout, _write_private  # noqa: E402
from src.zeitgeist import adk_pipeline as pipeline  # noqa: E402
from src.zeitgeist import evidence_archive, notice, run_record  # noqa: E402
from src.zeitgeist.model_choice import GEMINI_4, resolve_run_models  # noqa: E402
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client, refused_before_dispatch  # noqa: E402

KIND = "notice_compare"
TODAY, NOTICE = "today", "notice"
MAX_USD = Decimal("5")
RECORD_LIMIT = 5000
TEMPERATURE = 0.3
RETRY_MARK = "PREVIOUS ATTEMPT REJECTED"
HISTORY_RE = re.compile(r"^Forbidden 30-day history words: \[(.*)\](?:\n|\Z)", re.MULTILINE)

COUNTS_LINE = "[compare_notice] nights=%d calls=%d skipped=%d stored=%d stopped=%d"
REFUSED_LINE = "[compare_notice] refused=%d"
FAILED_LINE = "[compare_notice] failed=1"
PAGE_LINE = "[compare_notice] nights=%d"
REFUSE_CAP, REFUSE_MODEL, REFUSE_CLIENT, REFUSE_ACTIONS, REFUSE_CHECKOUT = 1, 2, 3, 4, 5
# Why a run stopped early: the cap, the spend guard, or a record that could not be stored.
STOP_CAP, STOP_BLOCKED, STOP_UNSTORED = 1, 2, 3


class CapReached(RuntimeError):
    """The next call's full reserved cost could take this comparison past its cap."""


class RecordNotStored(RuntimeError):
    """A paid reply could not be stored, so a later start would pay for it again."""


def used_usd(reply: Any, counted: Mapping[str, Any]) -> Optional[Decimal]:
    """What a reply cost at the guard's rates, every token past the prompt billed as output; None if unknown."""
    usage = getattr(reply, "usage_metadata", None)
    prompt, total = getattr(usage, "prompt_token_count", None), getattr(usage, "total_token_count", None)
    rates = [counted.get(f"{side}_token_usd_per_million") for side in ("input", "output")]
    if type(prompt) is not int or type(total) is not int or not 0 < prompt <= total or None in rates:
        return None
    return (prompt * _money(rates[0]) + (total - prompt) * _money(rates[1])) / 1_000_000


class Budget:
    """The money this comparison used: each call at its full reserved cost until its reply says what it used."""

    def __init__(self, cap: Decimal, spent: Decimal = Decimal("0")) -> None:
        self.cap = cap
        self.spent = spent
        self.calls = 0
        self.last: Optional[Decimal] = None
        self._counted: Mapping[str, Any] = {}

    def admit(self, counted: Mapping[str, Any]) -> None:
        maximum = counted.get("maximum")
        if maximum is None:
            raise CapReached("the call has no reserved cost")
        cost = _money(maximum)
        if self.spent + cost > self.cap:
            raise CapReached("the next call could pass the cap")
        self.spent += cost
        self.calls += 1
        self.last = cost
        self._counted = counted

    def settle(self, reply: Any) -> None:
        """Replace the last call's reserved cost with what it used; a reply without usage keeps the reserved cost."""
        used = used_usd(reply, self._counted)
        if used is not None and self.last is not None:
            self.spent += used - self.last
            self.last = used

    def release(self) -> None:
        """Give back the last admission when its call was refused before it was made."""
        if self.last is not None:
            self.spent -= self.last
            self.calls -= 1
            self.last = None


class CappedGuard:
    """The spend guard with one more check, made on the figure the guard itself reserves for the call."""

    def __init__(self, guard: Any, budget: Budget) -> None:
        self._guard = guard
        self._budget = budget

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any) -> Dict[str, Any]:
        counted = self._guard.counted_genai_admission(operation, bounded, count_tokens)
        self._budget.admit(counted)
        return counted

    def __getattr__(self, name: str) -> Any:
        return getattr(self._guard, name)


@dataclass(frozen=True)
class Night:
    day: str
    prompts: Dict[str, str]
    shown: Dict[str, List[str]]
    titles: Dict[str, List[str]]
    history: List[str]


def _money(value: Any) -> Decimal:
    return Decimal(str(value if value is not None else 0))


def run_id(day: str, arm: str) -> str:
    return f"{KIND}:{day}:{arm}"


def arm_order(day: str) -> Tuple[str, str]:
    """Which arm goes first, alternating by date so a second start keeps the order."""
    return (TODAY, NOTICE) if date.fromisoformat(day).toordinal() % 2 == 0 else (NOTICE, TODAY)


def nights(store: Any) -> List[Tuple[str, str]]:
    """(date, archive meta id) from the newest daily_run record of each date, newest date first."""
    newest: Dict[str, str] = {}
    for record in store.load_run_records(kind="daily_run", limit=RECORD_LIMIT):
        day = str(record.get("date") or "")[:10]
        if day and record.get("run_id") and day not in newest:
            newest[day] = f"{day}:{record['run_id']}"
    return sorted(newest.items(), reverse=True)


def archived_request(store: Any, meta_id: str) -> Optional[str]:
    """The request of the night's first main-pass packet attempt that was not a retry; None if there is none."""
    meta = store.load_evidence_archive_doc(meta_id)
    if not meta:
        return None
    prefix = f"{meta_id}:director_attempts:"
    chunk_ids = [chunk_id for chunk_id in meta.get("chunk_ids") or () if str(chunk_id).startswith(prefix)]
    documents: Dict[str, Any] = {meta_id: {"parts": {"director_attempts": {}}, "chunk_ids": chunk_ids}}
    for chunk_id in chunk_ids:
        chunk = store.load_evidence_archive_doc(chunk_id)
        if chunk is None:
            return None
        documents[chunk_id] = chunk
    for entry in evidence_archive.assemble(documents, meta_id)["director_attempts"]:
        if not isinstance(entry, dict):
            continue
        request = entry.get("request_text")
        if (entry.get("pass") == "main" and entry.get("packet") is True and isinstance(request, str)
                and RETRY_MARK not in request):
            return request
    return None


def _titles(prompt: str) -> Dict[str, List[str]]:
    """Each candidate's sample titles as the prompt showed them, by candidate id."""
    titles = {}
    for line in prompt.split("\n"):
        if line.startswith(("- Cluster ", "- Link ")) and notice.TITLES_KEY in line:
            head, text = line.split(notice.TITLES_KEY, 1)
            titles[head.split(" ", 2)[2].split(":", 1)[0]] = [str(title) for title in ast.literal_eval(text)]
    return titles


def _history(prompt: str) -> List[str]:
    """The night's forbidden words, as its prompt listed them, so a replay is checked as the night was."""
    match = HISTORY_RE.search(prompt)
    text = match.group(1).strip() if match else ""
    return [] if text in ("", "None") else [word.strip() for word in text.split(",") if word.strip()]


def prepare(day: str, request: str) -> Optional[Night]:
    """Both prompts of a night, or None when the archived prompt cannot take the notice instructions."""
    try:
        changed, shown = notice.apply(request, pipeline._SLATE_LINE)
    except ValueError:
        return None
    return Night(day, {TODAY: request, NOTICE: changed}, shown, _titles(request), _history(request))


def _invalid(reason: str) -> Dict[str, Any]:
    return {"word": None, "gloss": None, "thesis": None, "chosen_cluster_id": None,
            "titles": [], "searches": [], "valid": False, "reason": reason}


def read_reply(raw: Any, arm: str, night: Night) -> Dict[str, Any]:
    """The stored fields of one reply, read and checked as the Director loop reads and checks it. Never raises."""
    reasons = None
    try:
        if arm == NOTICE:
            raw, reasons = notice.take_reasons(raw, night.shown)
        commission = pipeline._coerce_director_commission(pipeline._take_candidate_slate(raw)[0])
    except Exception as error:
        # A JSON array, for one, reaches the commission as an AttributeError.
        fields = _invalid("unreadable:" + type(error).__name__)
        if reasons is not None:
            fields["notice"] = reasons
        return fields
    fields = _invalid("")
    chosen = str(commission.selected_cluster_id).strip()
    valid, reason = pipeline.validate_director_commission(commission, night.history)
    if valid and chosen not in night.shown:
        valid, reason = False, "candidate_not_shown"
    fields.update(word=commission.word, gloss=commission.gloss, thesis=commission.commissioned_thesis,
                  chosen_cluster_id=chosen, titles=night.titles.get(chosen, []),
                  searches=list(commission.unsplash_queries), valid=valid, reason=reason)
    if reasons is not None:
        fields["notice"] = notice.judge_support(reasons, commission.word, chosen, night.shown)
    return fields


def ask(client: Any, budget: Budget, night: Night, arm: str, model: str) -> Tuple[Dict[str, Any], Optional[SpendBlocked]]:
    """One call, no retry: the record it leaves, and the SpendBlocked to stop on after storing it.

    Raises CapReached, and a SpendBlocked from before the call was made.
    """
    budget.last = None
    blocked = None
    try:
        reply = client.models.generate_content(model=model, contents=night.prompts[arm],
                                               config=pipeline._director_config(model, TEMPERATURE))
    except SpendBlocked as error:
        if budget.last is None or refused_before_dispatch(error):
            budget.release()
            raise
        # The call was made and its hold stands: stored like any failed call, then the run stops.
        blocked = error
        fields = _invalid("no_reply:SpendBlocked")
    except Exception as error:
        if budget.last is None:
            raise
        # No reply, but the call may be paid for: stored so it is never made again.
        fields = _invalid("no_reply:" + type(error).__name__)
    else:
        budget.settle(reply)
        fields = read_reply(reply, arm, night)
    return {"record_schema": 1, "kind": KIND, "date": night.day, "arm": arm, "model": model,
            "written_at": datetime.now(timezone.utc).isoformat(), "cost_usd": str(budget.last),
            **fields}, blocked


def run_comparison(store: Any, raw_client: Any, guard: Any, *, model: str, max_usd: Decimal) -> Dict[str, int]:
    """Ask both arms on every archived night not yet stored, within max_usd. Counts only."""
    counts = {"nights": 0, "calls": 0, "skipped": 0, "stored": 0, "stopped": 0}
    stored = store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    budget = Budget(max_usd, sum((_money(record.get("cost_usd")) for record in stored), Decimal("0")))
    client = guard_genai_client(raw_client, CappedGuard(guard, budget))
    try:
        for day, meta_id in nights(store):
            counts["nights"] += 1
            pending = [arm for arm in arm_order(day) if store.load_run_record(run_id(day, arm)) is None]
            if not pending:
                continue
            request = archived_request(store, meta_id)
            night = prepare(day, request) if request is not None else None
            if night is None:
                counts["skipped"] += 1
                continue
            for arm in pending:
                record, blocked = ask(client, budget, night, arm, model)
                if not run_record.write_run_record(store, run_id(day, arm), record):
                    raise RecordNotStored("record not stored")
                counts["stored"] += 1
                if blocked is not None:
                    raise blocked
    except CapReached:
        counts["stopped"] = STOP_CAP
    except SpendBlocked:
        counts["stopped"] = STOP_BLOCKED
    except RecordNotStored:
        counts["stopped"] = STOP_UNSTORED
    counts["calls"] = budget.calls
    return counts


def build_page(records: Sequence[Mapping[str, Any]], *, seed: Any) -> Dict[str, Dict[str, Any]]:
    """The four page files for every night with both arms stored. Pure; the letters are fixed by seed and date."""
    by_night: Dict[str, Dict[str, Mapping[str, Any]]] = {}
    for record in records:
        by_night.setdefault(str(record.get("date")), {})[str(record.get("arm"))] = record
    editions, posts, key, searches = {}, {}, {}, {}
    for day in sorted(by_night):
        arms = by_night[day]
        if set(arms) != {TODAY, NOTICE}:
            continue
        order = [TODAY, NOTICE]
        random.Random(f"{seed}:{day}").shuffle(order)
        letters = dict(zip("AB", order))
        editions[day] = {letter: {"word": arms[arm].get("word"), "gloss": arms[arm].get("gloss")}
                         for letter, arm in letters.items()}
        posts[day] = {letter: list(arms[arm].get("titles") or []) for letter, arm in letters.items()}
        chosen = {arm: arms[arm].get("chosen_cluster_id") for arm in (TODAY, NOTICE)}
        invalid = {arm: arms[arm].get("reason") for arm in (TODAY, NOTICE) if arms[arm].get("valid") is not True}
        key[day] = {
            **letters, "chosen": chosen,
            "changed": None if None in chosen.values() else chosen[TODAY] != chosen[NOTICE],
            "invalid": invalid, "lost_by": NOTICE if NOTICE in invalid else None,
        }
        searches[day] = {arm: list(arms[arm].get("searches") or []) for arm in (TODAY, NOTICE)}
    return {"editions.json": editions, "posts.json": posts, "key.json": key, "searches.json": searches}


def needed_wins(units: int) -> Optional[int]:
    """The fewest wins with a one-sided chance of at most 5% if both arms were equal; None if no count is."""
    for wins in range(units + 1):
        if 20 * sum(math.comb(units, i) for i in range(wins, units + 1)) <= 2 ** units:
            return wins
    return None


def _night_won(entry: Mapping[str, Any], readers: Optional[Mapping[str, Any]]) -> bool:
    if entry.get("lost_by") == NOTICE:
        return False
    if not readers or len(readers) % 2 == 0:
        raise ValueError("each night needs an odd number of readers")
    letter = next(letter for letter in "AB" if entry.get(letter) == NOTICE)
    picks = sum(vote.get("pick") == letter for vote in readers.values())
    unsupported = sum(letter in (vote.get("unsupported") or ()) for vote in readers.values())
    return 2 * picks > len(readers) and 2 * unsupported < len(readers)


def _counted(entry: Mapping[str, Any]) -> bool:
    """A night whose "today" reply was invalid gives "notice" nothing to beat, so it is left out."""
    return entry.get("lost_by") == NOTICE or TODAY not in (entry.get("invalid") or {})


def _units(key: Mapping[str, Any], posts_shared: Sequence[Sequence[str]]) -> List[List[str]]:
    """Each counted night alone, except a run of nights whose chosen posts overlap, which is one unit."""
    counted = {night for night, entry in key.items() if _counted(entry)}
    units, seen = [], set()
    for run in posts_shared:
        unit = [night for night in run if night in counted]
        if seen & set(unit):
            raise ValueError("a night is in two runs")
        seen |= set(unit)
        if unit:
            units.append(unit)
    return units + [[night] for night in sorted(counted) if night not in seen]


def score(votes: Mapping[str, Mapping[str, Any]], key: Mapping[str, Mapping[str, Any]],
          posts_shared: Sequence[Sequence[str]]) -> Dict[str, Any]:
    """Whether "notice" beat "today" on the readers' votes. Pure.

    A unit (a night, or a run of nights whose posts overlap) is won when most of its nights are won.
    """
    units = _units(key, posts_shared)
    won = 0
    for unit in units:
        results = [_night_won(key[night], votes.get(night)) for night in unit]
        won += 2 * sum(results) > len(results)
    needed = needed_wins(len(units))
    return {"nights": len(units), "won": won, "needed": needed, "passed": needed is not None and won >= needed,
            "changed": sum(entry.get("changed") is True for entry in key.values()), "changed_of": len(key)}


def _store() -> Any:
    from src.state_store import get_state_store

    return get_state_store(repo_root=ROOT)


def _client_and_guard() -> Tuple[Any, Any]:
    """The raw Gemini client and the spend guard it is wrapped with; (None, None) without a live key."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or os.environ.get("ZEITGEIST_LIVE_LLM") != "1":
        return None, None
    from google import genai

    from src.zeitgeist.spend_guard import get_spend_guard

    return genai.Client(api_key=key), get_spend_guard(credential_keys={"gemini": key})


def _cap(text: str) -> Optional[Decimal]:
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") < cap <= MAX_USD else None


def _run_main(max_usd: str) -> Tuple[List[str], int]:
    cap = _cap(max_usd)
    if cap is None:
        return [REFUSED_LINE % REFUSE_CAP], 2
    model = resolve_run_models(pipeline.load_orbit_config(ROOT / "config" / "orbit_sources.json")).current("director")
    if model not in GEMINI_4:
        return [REFUSED_LINE % REFUSE_MODEL], 2
    store = _store()
    client, guard = _client_and_guard()
    if client is None:
        return [REFUSED_LINE % REFUSE_CLIENT], 2
    counts = run_comparison(store, client, guard, model=model, max_usd=cap)
    line = COUNTS_LINE % tuple(counts[name] for name in ("nights", "calls", "skipped", "stored", "stopped"))
    return [line], 3 if counts["stopped"] in (STOP_BLOCKED, STOP_UNSTORED) else 0


def _page_main(out_dir: str, seed: str) -> int:
    if os.environ.get("GITHUB_ACTIONS"):
        print(REFUSED_LINE % REFUSE_ACTIONS)
        return 2
    out = Path(out_dir).expanduser().resolve()
    if _inside_git_checkout(out):
        print(REFUSED_LINE % REFUSE_CHECKOUT)
        return 2
    page = build_page(_store().load_run_records(kind=KIND, limit=RECORD_LIMIT), seed=seed)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    # mkdir leaves an existing directory's mode as it was.
    os.chmod(out, 0o700)
    for name, content in page.items():
        _write_private(out / name, json.dumps(content, indent=2, sort_keys=True) + "\n")
    print(PAGE_LINE % len(page["key.json"]))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("run").add_argument("--max-usd", required=True)
    page = modes.add_parser("page")
    page.add_argument("out_dir")
    page.add_argument("--seed", required=True)
    args = parser.parse_args(argv)
    if args.mode == "page":
        return _page_main(args.out_dir, args.seed)
    # Library prints and log records can carry private text; none of it leaves this process.
    hidden = StringIO()
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(hidden), redirect_stderr(hidden):
            try:
                lines, code = _run_main(args.max_usd)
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
