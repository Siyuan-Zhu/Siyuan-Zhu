#!/usr/bin/env python3
"""Test the notice instructions against today's on past nights, before they go live.

run --max-usd N runs in the owner-started workflow. It is the second test. It copies each valid reply the first test
got to the exact prompt of a past night ("today") and sends the Director, once and through the spend guard, the same
prompt changed by notice.apply ("notice"). It stores one private run record per night and arm and prints only
numbers. A stored night and arm is never asked again. FIRST_NIGHTS are asked first, and the run stops after them if
a reply was unreadable or too long. It also stops once the pass mark is out of reach.

page OUT_DIR --seed S runs on the owner's machine only. It reads the stored records and writes, readable by the
owner only: first/editions.json (each night as two unlabelled editions, word and gloss only), second/posts.json
(the titles each edition rests on, given to readers after the editions), and, never given to readers,
key/key.json (which letter is which arm) and key/searches.json (each arm's photo searches).

score OUT_DIR VOTES_JSON prints the result. VOTES_JSON is
{"2026-12-01": {"reader 1": {"pick": "A", "unsupported": ["B"]}, ...}}, with three readers for every night, a pick of
A, B or neither, and the letters of the editions whose word the posts do not support.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_arms_local import _inside_git_checkout, _write_private
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive, notice, run_record
from src.zeitgeist.model_choice import GEMINI_4, resolve_run_models
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client, refused_before_dispatch
from src.zeitgeist.understanding import echo_violation

FIRST_KIND = "notice_compare"
KIND = "notice_compare_2"
TODAY, NOTICE = "today", "notice"
MAX_USD = Decimal("2.50")
# Nights whose reply to the first test's longer instructions was cut off at the output limit of 6,000 tokens.
FIRST_NIGHTS = ("2026-11-25", "2026-11-27", "2026-11-28", "2026-11-29")
FIRST_NIGHTS_OUTPUT_TOKENS = 5000
RECORD_LIMIT = 5000
TEMPERATURE = 0.3
READERS = 3
# The reason of a call that left no reply: nothing is known about the instructions, so the night is left out.
NO_REPLY = "no_reply:"
UNREADABLE = "unreadable:"
PAGE_FILES = {"editions": "first/editions.json", "posts": "second/posts.json", "key": "key/key.json",
              "searches": "key/searches.json"}
RETRY_MARK = "PREVIOUS ATTEMPT REJECTED"
HISTORY_RE = re.compile(r"^Forbidden 30-day history words: \[(.*)\](?:\n|\Z)", re.MULTILINE)

COUNTS_LINE = "[compare_notice] nights=%d calls=%d skipped=%d stopped=%d"
REFUSED_LINE = "[compare_notice] refused=%d"
FAILED_LINE = "[compare_notice] failed=1"
PAGE_LINE = "[compare_notice] nights=%d left_out=%d"
SCORE_LINE = "[compare_notice] stories=%d won=%d needed=%s passed=%d nights=%d changed=%d unsupported=%d"
REFUSE_CAP, REFUSE_MODEL, REFUSE_CLIENT, REFUSE_ACTIONS, REFUSE_CHECKOUT, REFUSE_EXISTS = 1, 2, 3, 4, 5, 6
# Why a run stopped early: the cap, the spend guard, a record that could not be stored, a first night whose reply was
# unreadable or too long, a pass mark out of reach, or no "today" replies from the configured model.
STOP_CAP, STOP_BLOCKED, STOP_UNSTORED, STOP_FIRST_NIGHTS, STOP_LOST, STOP_NO_PAIR = 1, 2, 3, 4, 5, 6


class CapReached(RuntimeError):
    """The next call's full reserved cost could take this comparison past its cap."""


class RecordNotStored(RuntimeError):
    """A paid reply could not be stored, so a later start would pay for it again."""


class StopEarly(RuntimeError):
    """The second test has its answer, or cannot give one, before every night is asked."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def used_usd(reply: Any, counted: Mapping[str, Any]) -> Optional[Decimal]:
    """What a reply cost at the guard's rates, every token past the prompt billed as output; None if unknown."""
    usage = getattr(reply, "usage_metadata", None)
    prompt, total = getattr(usage, "prompt_token_count", None), getattr(usage, "total_token_count", None)
    rates = [counted.get(f"{side}_token_usd_per_million") for side in ("input", "output")]
    if type(prompt) is not int or type(total) is not int or not 0 < prompt <= total or None in rates:
        return None
    return (prompt * _money(rates[0]) + (total - prompt) * _money(rates[1])) / 1_000_000


def reply_facts(reply: Any) -> Dict[str, Any]:
    """The model version, why the reply ended and its token counts; None for what it does not say."""
    usage = getattr(reply, "usage_metadata", None)

    def count(name: str) -> Optional[int]:
        value = getattr(usage, name, None)
        return value if type(value) is int else None

    prompt, total = count("prompt_token_count"), count("total_token_count")
    finish = getattr((getattr(reply, "candidates", None) or [None])[0], "finish_reason", None)
    return {"model_version": getattr(reply, "model_version", None),
            "finish_reason": None if finish is None else str(getattr(finish, "name", finish)),
            "thinking_tokens": count("thoughts_token_count"),
            "output_tokens": None if prompt is None or total is None else total - prompt}


class Budget:
    """The money this comparison used: each call at its full reserved cost until its reply says what it used."""

    def __init__(self, cap: Decimal, spent: Decimal = Decimal("0")) -> None:
        self.cap = cap
        self.spent = spent
        self.calls = 0
        self.last: Optional[Decimal] = None
        # True when the last call's cost came from its reply's usage, even when that equals the reserve.
        self.settled = False
        # Runs once a call is admitted and before it is made.
        self.before_call: Callable[[], None] = lambda: None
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
        self.settled = False
        self._counted = counted

    def settle(self, reply: Any) -> None:
        """Replace the last call's reserved cost with what it used; a reply without usage keeps the reserved cost."""
        used = used_usd(reply, self._counted)
        if used is not None and self.last is not None:
            self.spent += used - self.last
            self.last = used
            self.settled = True

    @property
    def reserved_tokens(self) -> Any:
        """The input tokens that the guard reserved for the last call."""
        return self._counted.get("admitted_input_tokens")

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

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any, **allowed: Any) -> Dict[str, Any]:
        counted = self._guard.counted_genai_admission(operation, bounded, count_tokens, **allowed)
        self._budget.admit(counted)
        self._budget.before_call()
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


def run_id(day: str, arm: str, kind: str = KIND) -> str:
    return f"{kind}:{day}:{arm}"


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


def archived_parts(store: Any, meta_id: str, names: Sequence[str]) -> Optional[Dict[str, List[Any]]]:
    """These parts of a night's archive; None when the night or one of its chunks is missing."""
    meta = store.load_evidence_archive_doc(meta_id)
    if not meta:
        return None
    prefixes = tuple(f"{meta_id}:{name}:" for name in names)
    chunk_ids = [chunk_id for chunk_id in meta.get("chunk_ids") or () if str(chunk_id).startswith(prefixes)]
    documents: Dict[str, Any] = {meta_id: {"parts": {name: {} for name in names}, "chunk_ids": chunk_ids}}
    for chunk_id in chunk_ids:
        chunk = store.load_evidence_archive_doc(chunk_id)
        if chunk is None:
            return None
        documents[chunk_id] = chunk
    return evidence_archive.assemble(documents, meta_id)


def first_attempt(attempts: Sequence[Any]) -> Optional[Mapping[str, Any]]:
    """The night's first main-pass packet attempt that was not a retry; None if there is none."""
    for entry in attempts:
        if not isinstance(entry, dict):
            continue
        request = entry.get("request_text")
        if (entry.get("pass") == "main" and entry.get("packet") is True and isinstance(request, str)
                and RETRY_MARK not in request):
            return entry
    return None


def archived_request(store: Any, meta_id: str) -> Optional[str]:
    """The request of the night's first main-pass packet attempt that was not a retry; None if there is none."""
    parts = archived_parts(store, meta_id, ("director_attempts",))
    attempt = first_attempt(parts["director_attempts"]) if parts else None
    return attempt["request_text"] if attempt else None


def _titles(prompt: str) -> Dict[str, List[str]]:
    """Each candidate's sample titles as the prompt showed them, by candidate id."""
    candidates = filter(None, map(notice.read_candidate, prompt.split("\n")))
    return {candidate_id: [str(title) for title in titles] for candidate_id, _, titles in candidates}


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
    """The stored fields of one reply, both arms read and checked by the same rules. Never raises.

    The echo check is stricter than the live one: the archive does not say which titles are personal, so a run of
    words taken from any title counts. A chosen id that was not shown is mapped to the top group, as the live loop
    does, and flagged.
    """
    reasons = None
    try:
        if arm == NOTICE:
            raw, reasons = notice.take_reasons(raw, night.shown)
        commission = pipeline._coerce_director_commission(pipeline._take_candidate_slate(raw)[0])
    except Exception as error:
        # A JSON array, for one, reaches the commission as an AttributeError.
        return {**_invalid(UNREADABLE + type(error).__name__), **({} if reasons is None else {"notice": reasons})}
    valid, reason = pipeline.validate_director_commission(commission, night.history)
    if valid:
        titles = [{"title": title, "bucket": "ORBIT"} for shown in night.titles.values() for title in shown]
        echo = echo_violation(
            [commission.word, commission.gloss, commission.commissioned_thesis, commission.visual_anchor,
             *commission.unsplash_queries, commission.imagen_commission_prompt], [SimpleNamespace(items=titles)])
        valid, reason = echo is None, echo or reason
    chosen = str(commission.selected_cluster_id).strip()
    mapped = chosen not in night.titles
    if mapped:
        chosen = next(iter(night.titles))
    fields = {"word": commission.word, "gloss": commission.gloss, "thesis": commission.commissioned_thesis,
              "chosen_cluster_id": chosen, "chosen_mapped": mapped, "titles": night.titles[chosen],
              "visual_anchor": commission.visual_anchor, "searches": list(commission.unsplash_queries),
              "valid": valid, "reason": reason}
    if reasons is not None:
        fields["notice"] = notice.judge_support(reasons, commission.word, "" if mapped else chosen, night.shown)
    return fields


def ask(client: Any, budget: Budget, store: Any, night: Night, arm: str, model: str, kind: str = KIND) -> None:
    """Make one call, with no retry, and store its record, of this comparison or of the `kind` given.

    The record is stored before the call too, at its full reserved cost, so a run that dies between the paid reply
    and its record never pays for that call again. Raises what stops the run: CapReached, RecordNotStored or
    SpendBlocked.
    """
    key = run_id(night.day, arm, kind)

    def save(fields: Mapping[str, Any]) -> None:
        record = {"record_schema": 1, "kind": kind, "date": night.day, "arm": arm, "model": model,
                  "written_at": datetime.now(timezone.utc).isoformat(), "cost_usd": str(budget.last), **fields}
        if not run_record.write_run_record(store, key, record):
            raise RecordNotStored("record not stored")

    budget.last = None
    budget.before_call = lambda: save(_invalid(NO_REPLY + "interrupted"))
    try:
        reply = client.models.generate_content(model=model, contents=night.prompts[arm],
                                               config=pipeline._director_config(model, TEMPERATURE))
    except RecordNotStored:
        budget.release()
        raise
    except Exception as error:
        if budget.last is None:
            raise
        if refused_before_dispatch(error):
            budget.release()
            store.delete_run_record(key)
            raise
        # The call may be paid for, so its cost stands and it is never made again.
        save(_invalid(NO_REPLY + type(error).__name__))
        if isinstance(error, SpendBlocked):
            raise
    else:
        budget.settle(reply)
        save({**read_reply(reply, arm, night), **reply_facts(reply)})


def carry_today(store: Any, model: str) -> List[str]:
    """Copy the first test's valid "today" replies into this one, at no cost; return their dates.

    Raises StopEarly when there are none or another model wrote one: the two arms would not be comparable.
    """
    first = [record for record in store.load_run_records(kind=FIRST_KIND, limit=RECORD_LIMIT)
             if record.get("arm") == TODAY and record.get("valid") is True]
    if not first or any(record.get("model") != model for record in first):
        raise StopEarly(STOP_NO_PAIR)
    for record in first:
        carried = run_id(record["date"], TODAY)
        if store.load_run_record(carried) is None and not run_record.write_run_record(
                store, carried, {**record, "kind": KIND, "cost_usd": "0"}):
            raise RecordNotStored("record not stored")
    return [record["date"] for record in first]


def can_still_pass(arms: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> bool:
    """Whether "notice" would pass if it won every night it has not lost yet.

    An unasked night is counted with the titles of its "today" edition, so its story is the one those titles give it.
    """
    counted = {day: by_arm for day, by_arm in arms.items()
               if TODAY in by_arm and not str(by_arm.get(NOTICE, {}).get("reason")).startswith(NO_REPLY)}
    runs = units(list(counted), {day: {arm: record.get("titles") or [] for arm, record in by_arm.items()}
                                 for day, by_arm in counted.items()})
    open_ = {day for day, by_arm in counted.items() if by_arm.get(NOTICE, {}).get("valid", True) is True}
    needed = needed_wins(len(runs))
    return needed is not None and sum(2 * len(open_ & set(run)) > len(run) for run in runs) >= needed


def check_before(store: Any, day: str) -> None:
    """Raise StopEarly when what is stored says the run should not go on to `day`."""
    if day in FIRST_NIGHTS:
        return
    arms = by_night(store.load_run_records(kind=KIND, limit=RECORD_LIMIT))
    for first in FIRST_NIGHTS:
        record = arms.get(first, {}).get(NOTICE, {})
        if (str(record.get("reason")).startswith((NO_REPLY, UNREADABLE))
                or not (record.get("output_tokens") or math.inf) <= FIRST_NIGHTS_OUTPUT_TOKENS):
            raise StopEarly(STOP_FIRST_NIGHTS)
    if not can_still_pass(arms):
        raise StopEarly(STOP_LOST)


def run_comparison(store: Any, raw_client: Any, guard: Any, *, model: str, max_usd: Decimal,
                   second: bool = False) -> Dict[str, int]:
    """Ask both arms on every archived night not yet stored, within max_usd. Counts only.

    With `second`, "today" comes from the first test, only its nights are asked, and the run can stop early.
    """
    counts = {"nights": 0, "calls": 0, "skipped": 0, "stopped": 0}
    stored = store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    budget = Budget(max_usd, sum((_money(record.get("cost_usd")) for record in stored), Decimal("0")))
    client = guard_genai_client(raw_client, CappedGuard(guard, budget))
    try:
        asked = nights(store)
        if second:
            carried = carry_today(store, model)
            asked = sorted((night for night in asked if night[0] in carried), key=lambda n: n[0] not in FIRST_NIGHTS)
        for day, meta_id in asked:
            counts["nights"] += 1
            pending = [arm for arm in arm_order(day) if store.load_run_record(run_id(day, arm)) is None]
            if not pending:
                continue
            request = archived_request(store, meta_id)
            night = prepare(day, request) if request is not None else None
            if night is None:
                counts["skipped"] += 1
                continue
            if second:
                check_before(store, day)
            for arm in pending:
                ask(client, budget, store, night, arm, model)
    except StopEarly as stop:
        counts["stopped"] = stop.code
    except CapReached:
        counts["stopped"] = STOP_CAP
    except SpendBlocked:
        counts["stopped"] = STOP_BLOCKED
    except RecordNotStored:
        counts["stopped"] = STOP_UNSTORED
    counts["calls"] = budget.calls
    return counts


def by_night(records: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Mapping[str, Any]]]:
    """The records by date, then by arm."""
    arms: Dict[str, Dict[str, Mapping[str, Any]]] = {}
    for record in records:
        arms.setdefault(str(record.get("date")), {})[str(record.get("arm"))] = record
    return arms


def build_page(records: Sequence[Mapping[str, Any]], *, seed: Any) -> Tuple[Dict[str, Dict[str, Any]], int]:
    """The four page files, and how many nights are left out because a call left no reply or was never made.

    Pure; the letters are fixed by seed and date.
    """
    page: Dict[str, Dict[str, Any]] = {name: {} for name in PAGE_FILES}
    left_out = 0
    for day, arms in sorted(by_night(records).items()):
        if set(arms) != {TODAY, NOTICE} or any(str(r.get("reason")).startswith(NO_REPLY) for r in arms.values()):
            left_out += 1
            continue
        order = [TODAY, NOTICE]
        random.Random(f"{seed}:{day}").shuffle(order)
        letters = dict(zip("AB", order))
        page["editions"][day] = {letter: {"word": arms[arm].get("word"), "gloss": arms[arm].get("gloss")}
                                 for letter, arm in letters.items()}
        page["posts"][day] = {letter: list(arms[arm].get("titles") or []) for letter, arm in letters.items()}
        chosen = {arm: arms[arm].get("chosen_cluster_id") for arm in (TODAY, NOTICE)}
        invalid = {arm: arms[arm].get("reason") for arm in (TODAY, NOTICE) if arms[arm].get("valid") is not True}
        page["key"][day] = {
            **letters, "chosen": chosen, "changed": None not in chosen.values() and chosen[TODAY] != chosen[NOTICE],
            "invalid": invalid, "lost_by": NOTICE if NOTICE in invalid else None,
            "supported": (arms[NOTICE].get("notice") or {}).get("supported"),
        }
        page["searches"][day] = {arm: list(arms[arm].get("searches") or []) for arm in (TODAY, NOTICE)}
    return page, left_out


def needed_wins(units: int) -> Optional[int]:
    """The fewest wins with a one-sided chance of at most 5% if both arms were equal; None if no count is."""
    for wins in range(units + 1):
        if 20 * sum(math.comb(units, i) for i in range(wins, units + 1)) <= 2 ** units:
            return wins
    return None


def check_votes(votes: Mapping[str, Any], nights_: Sequence[str]) -> None:
    """Refuse votes that are incomplete or misspelled, which would otherwise be counted as something else."""
    for night in nights_:
        readers = votes.get(night) or {}
        if len(readers) != READERS:
            raise ValueError(f"each night needs {READERS} readers")
        for vote in readers.values():
            if vote.get("pick") not in ("A", "B", "neither"):
                raise ValueError("a pick is A, B or neither")
            unsupported = vote.get("unsupported")
            if not isinstance(unsupported, list) or not set(unsupported) <= {"A", "B"}:
                raise ValueError("unsupported is a list of A and B")


def _night_won(entry: Mapping[str, Any], readers: Mapping[str, Any]) -> bool:
    if entry.get("lost_by") == NOTICE:
        return False
    letter = next(letter for letter in "AB" if entry.get(letter) == NOTICE)
    picks = sum(vote["pick"] == letter for vote in readers.values())
    unsupported = sum(letter in vote["unsupported"] for vote in readers.values())
    return 2 * picks > READERS and 2 * unsupported < READERS


def _counted(entry: Mapping[str, Any]) -> bool:
    """A night whose "today" reply was invalid gives "notice" nothing to beat, so it is left out."""
    return entry.get("lost_by") == NOTICE or TODAY not in (entry.get("invalid") or {})


def units(days: Sequence[str], posts: Mapping[str, Mapping[str, Sequence[str]]]) -> List[List[str]]:
    """The nights in runs: a night joins the one before it when their editions rest on a title in common.

    One long story can fill several nights, and it should not count several times.
    """
    runs: List[List[str]] = []
    for day in sorted(days):
        titles = {title for shown in posts[day].values() for title in shown}
        before = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        if runs and runs[-1][-1] == before and titles & {t for shown in posts[before].values() for t in shown}:
            runs[-1].append(day)
        else:
            runs.append([day])
    return runs


def score(votes: Mapping[str, Mapping[str, Any]], key: Mapping[str, Mapping[str, Any]],
          posts: Mapping[str, Mapping[str, Sequence[str]]]) -> Dict[str, Any]:
    """Whether "notice" beat "today" on the readers' votes. Pure.

    `won` counts stories, the runs of nights from `units`; a story is won when most of its nights are won.
    `changed` and `unsupported` count single nights.
    """
    days = [day for day, entry in key.items() if _counted(entry)]
    check_votes(votes, days)
    runs = units(days, posts)
    won = sum(2 * sum(_night_won(key[day], votes[day]) for day in run) > len(run) for run in runs)
    needed = needed_wins(len(runs))
    return {"stories": len(runs), "won": won, "needed": needed, "passed": needed is not None and won >= needed,
            "nights": len(days),
            "changed": sum(key[day].get("changed") is True for day in days),
            "unsupported": sum(key[day].get("supported") is False for day in days)}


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
    counts = run_comparison(store, client, guard, model=model, max_usd=cap, second=True)
    line = COUNTS_LINE % tuple(counts[name] for name in ("nights", "calls", "skipped", "stopped"))
    return [line], 3 if counts["stopped"] in (STOP_BLOCKED, STOP_UNSTORED, STOP_NO_PAIR) else 0


def _page_main(out_dir: str, seed: str) -> int:
    out = Path(out_dir).expanduser().resolve()
    if _inside_git_checkout(out):
        print(REFUSED_LINE % REFUSE_CHECKOUT)
        return 2
    if out.exists():
        print(REFUSED_LINE % REFUSE_EXISTS)
        return 2
    page, left_out = build_page(_store().load_run_records(kind=KIND, limit=RECORD_LIMIT), seed=seed)
    for folder in sorted({name.split("/")[0] for name in PAGE_FILES.values()}):
        (out / folder).mkdir(mode=0o700, parents=True)
    for name, content in page.items():
        _write_private(out / PAGE_FILES[name], json.dumps(content, indent=2, sort_keys=True) + "\n")
    print(PAGE_LINE % (len(page["key"]), left_out))
    return 0


def _score_main(out_dir: str, votes_file: str) -> int:
    out = Path(out_dir).expanduser()
    key, posts = (json.loads((out / PAGE_FILES[name]).read_text(encoding="utf-8")) for name in ("key", "posts"))
    result = score(json.loads(Path(votes_file).expanduser().read_text(encoding="utf-8")), key, posts)
    print(SCORE_LINE % tuple(result[name] for name in ("stories", "won", "needed", "passed", "nights", "changed", "unsupported")))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("run").add_argument("--max-usd", required=True)
    page = modes.add_parser("page")
    page.add_argument("out_dir")
    page.add_argument("--seed", required=True)
    count = modes.add_parser("score")
    count.add_argument("out_dir")
    count.add_argument("votes_json")
    args = parser.parse_args(argv)
    if args.mode != "run":
        if os.environ.get("GITHUB_ACTIONS"):
            print(REFUSED_LINE % REFUSE_ACTIONS)
            return 2
        return (_page_main(args.out_dir, args.seed) if args.mode == "page"
                else _score_main(args.out_dir, args.votes_json))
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
