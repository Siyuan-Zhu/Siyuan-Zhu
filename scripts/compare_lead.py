#!/usr/bin/env python3
"""Ask the Director and the photo judge about past nights again, with each night's themes in a given order.

It helps decide on a rule that reorders the night's themes. A plan names nights and orders in numbers only:
`2026-11-24=1.2.3.4.5` is that night as it was, `2026-11-24=2.1.3.4.5` shows its second theme first. Whoever
writes the plan works the orders out elsewhere, so nothing here reads a list of accounts.

Each order takes the path of a private run: the themes are rebuilt from the night's evidence archive, the
Director's own loop names the word, and the photo path searches, judges and renders into a temporary directory
that is removed at once. That render is thrown away and no art director is asked; the record keeps the word and
the photo, so a plate can be drawn afterwards with any template. A night is asked only when
its archived request can be rebuilt exactly. It publishes nothing. Its one write is a private run record per
night and order, kind lead_compare. An order with an answer is never asked again. One that ended early may be put
in a plan again, three times in all: a word it already has is kept and only the photo is looked for, and what the
earlier tries cost stays in the record. Any failure of the photo step ends the run.

Every paid call books its hold in the spend guard as always. --max-usd is a second limit on top, checked on
the figure the guard reserves for each call. Only counts and public model names are printed.
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import logging
import sys
import tempfile
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import (
    RETRY_MARK, Budget, CapReached, _client_and_guard, _history, _money, _store, nights,
)
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive, methodology, notice, people, run_record, why
from src.zeitgeist import visual_router as vr
from src.zeitgeist.model_choice import GEMINI_4, activate, resolve_run_models
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client, refused_before_dispatch

KIND = "lead_compare"
MAX_USD = Decimal("9")
# What one order can reserve: one Director call and two judged batches of photos.
ORDER_RESERVE_USD = Decimal("0.35")
SHOWN = 5
MAX_ORDERS = 60
MAX_SCORE = 100_000
RECORD_LIMIT = 5000
PARTS = ("groups", "intake_rows", "director_attempts")
PHOTOS_KEPT = 5

COUNTS_LINE = "[compare_lead] orders=%d asked=%d stored=%d skipped=%d stopped=%d calls=%d model=%s"
REFUSED_LINE = "[compare_lead] refused=%d"
FAILED_LINE = "[compare_lead] failed"
REFUSE_CAP, REFUSE_PLAN, REFUSE_MODEL, REFUSE_CLIENT, REFUSE_NOTICE = 1, 2, 3, 4, 5
STOP_CAP, STOP_BLOCKED, STOP_UNSTORED, STOP_MODEL, STOP_PHOTO = 1, 2, 3, 4, 5
MAX_TRIES = 3
ANSWERED = ("ok", "no_photo")
# What a record keeps of the Director's answer, so that a later try needs only the photo.
DIRECTOR_FIELDS = ("word", "gloss", "thesis", "visual_anchor", "attempts", "packet_used", "chosen_position",
                   "chosen_mapped", "fallback", "commission", "people")
# What a plate needs of a photo; the rest of its attribution is not kept.
PHOTO_KEPT = ("photo_id", "photographer_name", "photographer_url", "raw_crop_url", "unsplash_url")

Order = Tuple[int, ...]


class PhotoFailed(RuntimeError):
    """The photo step ended without judging to the end; `scored` is what was judged before that."""

    def __init__(self, reason: str, scored: Sequence[Mapping[str, Any]], detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.scored = list(scored)


class Stop(RuntimeError):
    """The run ends here; `code` says why."""

    def __init__(self, code: int) -> None:
        super().__init__(str(code))
        self.code = code


def parse_plan(text: str) -> Optional[List[Tuple[Any, ...]]]:
    """The plan's nights and orders, each once and in the order given; None if any entry is malformed.

    An entry is (night, positions). With "@" and five whole numbers after the positions it is (night, positions,
    scores): the score to show for each theme, in hundredths, where the ranking score is printed.
    """
    plan: List[Tuple[Any, ...]] = []
    for text_entry in text.replace(",", " ").split():
        day, _, rest = text_entry.partition("=")
        positions, at, shown = rest.partition("@")
        try:
            date.fromisoformat(day)
            order = tuple(int(part) for part in positions.split("."))
            scores = tuple(int(part) for part in shown.split(".")) if at else ()
        except ValueError:
            return None
        if len(day) != 10 or len(order) != SHOWN or len(set(order)) != SHOWN or min(order) < 1:
            return None
        if at and (len(scores) != SHOWN or min(scores) < 0 or max(scores) > MAX_SCORE):
            return None
        entry = (day, order, scores) if at else (day, order)
        if entry not in plan:
            plan.append(entry)
    return plan if 0 < len(plan) <= MAX_ORDERS else None


def run_id(day: str, order: Order, scores: Sequence[int] = ()) -> str:
    """One id for each order, and another for the same order shown with scores of its own."""
    shown = ":s" + ".".join(map(str, scores)) if scores else ""
    return f"{KIND}:{day}:{'.'.join(map(str, order))}{shown}"


@dataclass(frozen=True)
class Night:
    day: str
    now: str
    groups: List[Dict[str, Any]]
    rows: Dict[str, Tuple[int, Dict[str, Any]]]
    history: List[str]
    request: str
    # The ranks, in the archive's groups, of the five themes the Director was shown: the first five unless the
    # returning-story rule took some out.
    shown: Tuple[int, ...] = tuple(range(1, SHOWN + 1))


def load_night(store: Any, day: str, meta_id: str) -> Optional[Night]:
    """The night's groups, posts and first Director request from its archive; None if any of them is missing."""
    meta = store.load_evidence_archive_doc(meta_id)
    if not meta:
        return None
    chunk_ids = [chunk_id for chunk_id in meta.get("chunk_ids") or () if str(chunk_id).split(":")[-2] in PARTS]
    documents: Dict[str, Any] = {meta_id: {"parts": {part: {} for part in PARTS}, "chunk_ids": chunk_ids}}
    for chunk_id in chunk_ids:
        documents[chunk_id] = store.load_evidence_archive_doc(chunk_id)
        if documents[chunk_id] is None:
            return None
    parts = evidence_archive.assemble(documents, meta_id)
    request = next((entry["request_text"] for entry in parts["director_attempts"]
                    if isinstance(entry, dict) and entry.get("pass") == "main" and entry.get("packet") is True
                    and isinstance(entry.get("request_text"), str) and RETRY_MARK not in entry["request_text"]), None)
    if request is None or not parts["groups"]:
        return None
    rows = {str(row.get("url_hash")): (index, row) for index, row in enumerate(parts["intake_rows"])
            if isinstance(row, dict)}
    ranks = meta.get("shown_ranks")
    shown = tuple(ranks) if (isinstance(ranks, list) and len(ranks) == SHOWN and all(isinstance(rank, int) for rank in ranks)
                             ) else tuple(range(1, SHOWN + 1))
    return Night(day, str(meta.get("written_at") or f"{day}T00:00:00+00:00"), parts["groups"], rows,
                 _history(request), request, shown)


_THEME_FIELDS = {field.name for field in dataclasses.fields(methodology.ScoredCluster)} - {"items"}


def themes(night: Night, order: Order, scores: Sequence[int] = ()) -> List[Any]:
    """The archived groups at these positions, as the pipeline's own themes. Raises if one cannot be rebuilt.

    With scores, each theme carries its score (in hundredths) as its ranking score, the one number of a theme the
    Director's request prints as a rank. Nothing else of the theme changes.
    """
    built = []
    for place, position in enumerate(order):
        group = night.groups[position - 1]
        if position < 1 or group.get("rank") != position:
            raise ValueError("the archive's groups are not in ranked order")
        items = [pipeline._row_to_cached_item(copy.deepcopy(night.rows[key][1]), night.rows[key][0], night.now)
                 for key in group["item_hashes"]]
        if any(item is None for item in items):
            raise ValueError("a post of the group cannot be rebuilt")
        fields = {name: value for name, value in group.items() if name in _THEME_FIELDS}
        fields["unique_sources"] = tuple(fields.get("unique_sources") or ())
        if scores:
            fields["commission_score"] = scores[place] / 100
        built.append(methodology.ScoredCluster(items=items, **fields))
    return built


def faithful(night: Night) -> bool:
    """True when the night as it was gives the archived request back, byte for byte, in the form a Gemini 4 is sent.

    The night may have been asked the people question too, so its known paragraph is not a difference.
    """
    try:
        shown = themes(night, night.shown)
    except Exception:
        return False
    request = pipeline._build_packet_director_prompt(shown, night.history, None, night.now, slate=True)
    return night.request in (request, people.add(request))


class Capped:
    """The spend guard with the run's own cap in front. Once it has stopped, it admits nothing more.

    It admits only the models the run started with. The pipeline hands a failed call to a cheaper model; here
    that ends the run, so an outage cannot fill the records with answers from another model.
    """

    def __init__(self, guard: Any, budget: Budget, models: Sequence[str]) -> None:
        self._guard = guard
        self._budget = budget
        self._models = frozenset(models)
        self.stopped: Optional[int] = None
        self.admitted = False

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any) -> Dict[str, Any]:
        if self.stopped is not None:
            raise CapReached("the run has stopped")
        if operation.partition(":")[2] not in self._models:
            self.stopped = STOP_MODEL
            raise CapReached("another model than the run's own")
        counted = self._guard.counted_genai_admission(operation, bounded, count_tokens)
        try:
            self._budget.admit(counted)
        except CapReached:
            self.stopped = STOP_CAP
            raise
        try:
            self._budget.before_call()
        except BaseException:
            self._budget.release()
            self.stopped = STOP_UNSTORED
            raise
        self.admitted = True
        return counted

    def make(self, target: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Make one guarded call (the guard's own `call` is another step): settle it at what it used, or give it back if the guard refused it unsent."""
        self.admitted = False
        try:
            reply = target(*args, **kwargs)
        except SpendBlocked as error:
            if self.admitted and refused_before_dispatch(error):
                self._budget.release()
                self.stopped = self.stopped or STOP_BLOCKED
            raise
        self._budget.settle(reply)
        return reply

    def __getattr__(self, name: str) -> Any:
        return getattr(self._guard, name)


class Settled:
    """A guarded client whose every call is settled, or given back, by the cap."""

    def __init__(self, client: Any, capped: Capped) -> None:
        self._client = client
        self.models = _SettledModels(client.models, capped)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)


class _SettledModels:
    def __init__(self, models: Any, capped: Capped) -> None:
        self._models = models
        self._capped = capped

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._models, name)

        def invoke(*args: Any, **kwargs: Any) -> Any:
            return self._capped.make(target, *args, **kwargs)

        return invoke


@contextmanager
def judge_under_cap(capped: Capped) -> Iterator[None]:
    """While open, the Gemini clients the photo path makes for itself are under the run's cap too.

    A workaround: visual_router takes no client, so its own wrapper is swapped for this block and put back.
    """
    real = vr.guard_genai_client

    def guarded(client: Any, guard: Any = None, **kwargs: Any) -> Any:
        return Settled(real(client, capped, **kwargs), capped)

    vr.guard_genai_client = guarded
    try:
        yield
    finally:
        vr.guard_genai_client = real


def find_photo(commission: Any, day: str, judge_model: str, history: Sequence[Any]) -> Tuple[Any, List[Dict[str, Any]]]:
    """The photo path of a private run: (the published plate or None, every photo the judge scored).

    None with photos scored means none of them passed. A refused search, an unreadable judge or no photo at all
    raises PhotoFailed, because asking again later can give an answer.
    """
    scored: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory() as scratch:
        try:
            published = vr.select_and_render_pulse_assets(
                commission=commission, repo_root=Path(scratch), date_str=day, requested_medium="photo",
                photo_history_30d=list(history), judge_model=judge_model, strict_photo_errors=True,
                scored_candidates_out=scored, safety_blocked_ids=set())
        except vr.PhotoSelectionUnavailable:
            published = None
        except (SpendBlocked, CapReached):
            raise
        except Exception as error:
            raise PhotoFailed(type(error).__name__, scored, str(error)[:200]) from None
    if published is None and not scored:
        raise PhotoFailed("NoPhotoJudged", scored)
    return published, scored


def _photo_fields(published: Any, scored: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    best = sorted(scored, key=lambda row: -float(row.get("composite_score") or 0.0))[:PHOTOS_KEPT]
    fields: Dict[str, Any] = {"photos_scored": len(scored),
                              "photos": [{name: row.get(name) for name in why.PHOTO_FIELDS} for row in best]}
    if published is not None:
        attribution = published.attribution if isinstance(published.attribution, Mapping) else {}
        fields["photo"] = {**{name: None if attribution.get(name) is None else str(attribution[name])
                              for name in PHOTO_KEPT},
                           "archetype": published.curatorial_archetype,
                           "text_quadrant": published.text_quadrant, "palette_hex": list(published.palette_hex),
                           "composite_score": published.composite_critic_score,
                           "semantic_alignment": published.semantic_alignment_score}
    return fields


def may_ask(record: Mapping[str, Any]) -> bool:
    """Whether a stored order may be asked again: it ended early and has tries left."""
    return record.get("status") not in ANSWERED and int(record.get("tries") or 1) < MAX_TRIES


def _kept_answer(record: Mapping[str, Any]) -> Dict[str, Any]:
    """The Director's answer in a stored record, or nothing when it has none of its own."""
    if not record.get("word") or record.get("fallback"):
        return {}
    return {name: record[name] for name in DIRECTOR_FIELDS if name in record}


def _commission(answer: Mapping[str, Any]) -> Any:
    """The Director's commission again. Records from before it was kept give their own words as the search words."""
    kept = answer.get("commission")
    if isinstance(kept, Mapping):
        return pipeline.DirectorCommission(**kept)
    return pipeline.DirectorCommission(
        word=answer["word"], gloss=answer["gloss"], commissioned_thesis=answer["thesis"],
        visual_anchor=answer["visual_anchor"],
        unsplash_queries=[answer["visual_anchor"], answer["word"], answer["gloss"]])


def ask(store: Any, client: Any, capped: Capped, budget: Budget, night: Night, order: Order, *,
        config: Mapping[str, Any], history: Sequence[Any],
        photo: Optional[Callable[..., Tuple[Any, List[Dict[str, Any]]]]] = None,
        scores: Sequence[int] = (), earlier: Optional[Mapping[str, Any]] = None) -> bool:
    """Ask one order of one night and store its record; True when a record was stored.

    The record is stored before each paid call too, at the cost reserved so far, so a run that dies after a paid
    reply leaves what it cost and the word it had. A try without a paid call leaves the store as it was. `earlier`
    is the stored record of a try that ended early. Raises Stop when the run must end.
    """
    run_models = resolve_run_models(config)
    models = {"director": run_models.current("director"), "judge": run_models.current("judge")}
    before, calls_before = budget.spent, budget.calls
    paid, tries = (_money(earlier.get("cost_usd")), int(earlier.get("tries") or 1)) if earlier else (Decimal("0"), 0)
    key, touched = run_id(night.day, order, scores), False
    # The ranking score each theme had that night, in the order shown. shown_scores, when others were shown, is in hundredths.
    archived = [night.groups[position - 1].get("commission_score") for position in order]

    def save(status: str, fields: Mapping[str, Any]) -> None:
        nonlocal touched
        record = {"record_schema": 1, "kind": KIND, "date": night.day, "order": list(order), "status": status,
                  "models": models, "written_at": datetime.now(timezone.utc).isoformat(), "tries": tries + 1,
                  "cost_usd": str(paid + budget.spent - before), "archived_scores": archived,
                  **({"shown_scores": list(scores)} if scores else {}), **fields}
        if not run_record.write_run_record(store, key, record):
            raise RuntimeError("record not stored")
        touched = True

    def finish(status: str, fields: Mapping[str, Any]) -> bool:
        try:
            if budget.calls > calls_before:
                save(status, fields)
                return True
            if touched and earlier:
                if not run_record.write_run_record(store, key, dict(earlier)):
                    raise RuntimeError("record not stored")
            elif touched:
                store.delete_run_record(key)
        except Exception:
            raise Stop(STOP_UNSTORED) from None
        return False

    answer: Dict[str, Any] = _kept_answer(earlier or {})
    found: Dict[str, Any] = {}
    budget.before_call = lambda: save("interrupted", answer)
    failure = None
    try:
        with activate(run_models):
            if not answer:
                shown = themes(night, order, scores)
                commission = pipeline.commission_daily_zeitgeist(
                    shown, history_words_30d=night.history, genai_client=client, owner_override={},
                    model_name=models["director"], run_models=run_models, evidence_packet=True, now_utc=night.now)
                ids = [theme.cluster_id for theme in shown]
                chosen, mapped = commission.selected_cluster_id, pipeline.chosen_id_mapped(commission)
                answer = {"word": commission.word, "gloss": commission.gloss, "thesis": commission.commissioned_thesis,
                          "visual_anchor": commission.visual_anchor, "attempts": commission.attempts_used,
                          "packet_used": bool(commission.packet_used), "chosen_mapped": mapped,
                          # The pipeline turns an id that was not shown into the first theme; that is no choice.
                          "chosen_position": order[ids.index(chosen)] if chosen in ids and not mapped else None,
                          "fallback": bool(commission.fallback_used or run_models.fallback_fired),
                          "commission": {field.name: getattr(commission, field.name)
                                         for field in dataclasses.fields(commission)},
                          # Only with its switch on, so that the stored answer is today's otherwise.
                          **({people.RECORD: pipeline.director_evidence(commission)[people.RECORD]}
                             if people.enabled() and people.RECORD in pipeline.director_evidence(commission) else {})}
            if capped.stopped is None and not answer["fallback"]:
                with judge_under_cap(capped):
                    found = _photo_fields(*(photo or find_photo)(_commission(answer), night.day, models["judge"], history))
    except PhotoFailed as error:
        # The private record keeps the photo path's own message; nothing prints it.
        failure, found = error.reason, {**_photo_fields(None, error.scored), "failure_detail": error.detail}
    except Exception as error:
        failure = type(error).__name__
        if isinstance(error, SpendBlocked):
            capped.stopped = capped.stopped or STOP_BLOCKED
    has_word = bool(answer) and not answer["fallback"]
    if failure is None and capped.stopped is None:
        return finish("no_word" if not has_word else "ok" if "photo" in found else "no_photo", {**answer, **found})
    ended = "blocked" if capped.stopped == STOP_BLOCKED else "stopped" if capped.stopped else f"failed:{failure}"
    stored = finish(f"photo_{ended}" if has_word else ended, {**answer, **found})
    if capped.stopped is not None:
        raise Stop(capped.stopped)
    if has_word:
        raise Stop(STOP_PHOTO)
    return stored


def run_plan(store: Any, raw_client: Any, guard: Any, plan: Sequence[Tuple[Any, ...]], *, max_usd: Decimal,
             config: Mapping[str, Any], photo: Optional[Callable[..., Any]] = None) -> Dict[str, int]:
    """Ask every order of the plan that has no answer yet, within max_usd. Counts only."""
    counts = {"orders": len(plan), "asked": 0, "stored": 0, "skipped": 0, "stopped": 0, "calls": 0}
    already = store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    budget = Budget(max_usd, sum((_money(record.get("cost_usd")) for record in already), Decimal("0")))
    run_models = resolve_run_models(config)
    capped = Capped(guard, budget, (run_models.current("director"), run_models.current("judge")))
    client = Settled(guard_genai_client(raw_client, capped), capped)
    feed = store.load_pulse_feed_history(days=30) if hasattr(store, "load_pulse_feed_history") else []
    history = list(feed.get("entries", [])) if isinstance(feed, dict) else list(feed or ())
    metas = dict(nights(store))
    loaded: Dict[str, Optional[Night]] = {}
    try:
        for entry in plan:
            day, order, scores = (*entry, ())[:3]
            earlier = store.load_run_record(run_id(day, order, scores))
            if earlier is not None and not may_ask(earlier):
                counts["stored"] += 1
                continue
            if day not in loaded:
                night = load_night(store, day, metas[day]) if day in metas else None
                loaded[day] = night if night is not None and faithful(night) else None
            if loaded[day] is None or max(order) > len(loaded[day].groups):
                counts["skipped"] += 1
                continue
            if budget.spent + ORDER_RESERVE_USD > budget.cap:
                raise Stop(STOP_CAP)
            counts["asked"] += 1
            counts["stored"] += int(ask(store, client, capped, budget, loaded[day], order, config=config,
                                        history=history, photo=photo, scores=scores, earlier=earlier))
    except Stop as stop:
        counts["stopped"] = stop.code
    counts["calls"] = budget.calls
    return counts


def _cap(text: str) -> Optional[Decimal]:
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") < cap <= MAX_USD else None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", required=True, help="nights and orders, as 2026-11-24=2.1.3.4.5 separated by commas")
    parser.add_argument("--max-usd", required=True)
    args = parser.parse_args(argv)
    cap, plan = _cap(args.max_usd), parse_plan(args.plan)
    config = pipeline.load_orbit_config(ROOT / "config" / "orbit_sources.json")
    model = resolve_run_models(config).current("director")
    client, guard = (None, None) if cap is None or plan is None else _client_and_guard()
    refusal = (REFUSE_CAP if cap is None else REFUSE_PLAN if plan is None else REFUSE_MODEL if model not in GEMINI_4
               else REFUSE_CLIENT if client is None else REFUSE_NOTICE if notice.notice_enabled() else None)
    if refusal is not None:
        print(REFUSED_LINE % refusal)
        return 2
    logging.disable(logging.CRITICAL)
    try:
        # The pipeline prints as it goes, and some of that is private text.
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            try:
                counts = run_plan(_store(), client, guard, plan, max_usd=cap, config=config)
            except BaseException:
                counts = None  # interrupts included: an error's own message could hold private text
    finally:
        logging.disable(logging.NOTSET)
    if counts is None:
        print(FAILED_LINE)
        return 3
    print(COUNTS_LINE % (*(counts[name] for name in ("orders", "asked", "stored", "skipped", "stopped", "calls")), model))
    return 3 if counts["stopped"] in (STOP_BLOCKED, STOP_UNSTORED, STOP_MODEL, STOP_PHOTO) else 0


if __name__ == "__main__":
    raise SystemExit(main())
