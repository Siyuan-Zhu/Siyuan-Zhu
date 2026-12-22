#!/usr/bin/env python3
"""Make one private rival edition from the posts of tonight's public edition, and keep both for a blind pick.

    RIVAL=feeds_only RIVAL_MAX_USD=1.00 python scripts/rival_run.py

It runs after the public edition is out. The posts come from that night's private evidence archive; a rival's own rule
then says which of them it may read, and its engine makes a whole edition in a temporary folder. feeds_only reads
every post except those from Instagram and uses the edition's own engine. small_edition reads every post and uses
src/small_edition, with the edition's own picture. Nothing is collected: no feed is read again and no account is asked.
A rival has its own last nights in place of the public ones, so that it neither repeats itself nor avoids a word only
the public edition used.

It publishes nothing. Every write of the engine to the store is refused. What is kept is private, and
src/zeitgeist/rival.py keeps it. A night is claimed before its first paid call and tried once, whatever becomes of it.

Every paid call books its hold in the spend guard as always. RIVAL_MAX_USD is a second limit for this one night, counted
at each call's full reserved cost until its reply says what it used. A night starts only when the month has room for
it and for the public editions still to come. A call for a model other than the night's own ends the night: the
public edition would go on with a spare model, and the two would no longer be equal. The log is public, so it gets
one line of counts and codes.
"""
from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import threading
from calendar import monthrange
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import CapReached, _money, _store, nights, used_usd
from src.small_edition.library import Library
from src.small_edition.night import small_edition
from src.small_edition.picture import draw
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import embedding_migration as em
from src.zeitgeist import rival, run_record, spend_guard
from src.zeitgeist import visual_router as vr
from src.zeitgeist.model_choice import activate, resolve_run_models
from src.zeitgeist.publication_commit import PublicationWorkspace

MAX_USD = Decimal("1.50")
# Kept free for each public edition still to come this month. One costs about 0.43.
PUBLIC_NIGHT_USD = Decimal("0.60")
# Each rival, by what it may read of the night's posts.
RIVALS: Mapping[str, Callable[[Mapping[str, Any]], bool]] = {
    "feeds_only": lambda row: not run_record.is_instagram_item(row),
    "small_edition": lambda row: True,
}

PHOTOGRAPH = "PHOTOGRAPHY"

LINE = "[rival] kept=%d posts=%d left_out=%d calls=%d cost_usd=%s reason=%s"
REFUSED_LINE = "[rival] refused=%s"
SKIPPED_LINE = "[rival] skipped=already_tried"


class Refused(RuntimeError):
    """The night cannot be asked. Nothing was paid and nothing is stored. The code is public."""


class OtherPicture(RuntimeError):
    """The two editions have different kinds of picture, so a pick would be about that."""


class SpareModel(RuntimeError):
    """The engine made the rival with its spare model, as it does when the first one gives up."""


class NoPhotograph(RuntimeError):
    """No photograph carried the rival's word."""


class NightCap:
    """This night's own limit. Its calls may come from several threads, as the art director's do."""

    def __init__(self, cap: Decimal, models: Sequence[str]) -> None:
        self.cap, self.models = cap, frozenset(models)
        self.spent, self.calls = Decimal("0"), 0
        self.stopped = ""  # "money" or "model" once a call was refused; from then on every call is
        self._lock, self._mine = threading.Lock(), threading.local()

    def admit(self, operation: str, counted: Mapping[str, Any]) -> None:
        with self._lock:
            if not self.stopped and operation.partition(":")[2] not in self.models:
                self.stopped = "model"
            elif not self.stopped and (counted.get("maximum") is None or self.spent + _money(counted["maximum"]) > self.cap):
                self.stopped = "money"
            if self.stopped:
                raise CapReached(self.stopped)
            self.spent += _money(counted["maximum"])
            self.calls += 1
        self._mine.last = (_money(counted["maximum"]), counted)

    def settle(self, reply: Any) -> None:
        """Put what the reply used in place of what was reserved. A call that failed keeps its full reserve."""
        reserved, counted = self._mine.last
        used = used_usd(reply, counted)
        if used is not None:
            with self._lock:
                self.spent += used - reserved


class _CappedGuard:
    def __init__(self, guard: Any, cap: NightCap) -> None:
        self._guard, self._cap = guard, cap

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any, **kwargs: Any) -> Dict[str, Any]:
        counted = self._guard.counted_genai_admission(operation, bounded, count_tokens, **kwargs)
        self._cap.admit(operation, counted)
        return counted

    def __getattr__(self, name: str) -> Any:
        return getattr(self._guard, name)


class _SettledClient:
    """A guarded client whose replies are settled on the cap."""

    def __init__(self, client: Any, cap: NightCap) -> None:
        self._client, self._cap, self.models = client, cap, self

    def __getattr__(self, name: str) -> Any:
        target = getattr(self._client.models, name)

        def invoke(*args: Any, **kwargs: Any) -> Any:
            reply = target(*args, **kwargs)
            self._cap.settle(reply)
            return reply

        return invoke


@contextmanager
def under_cap(cap: NightCap) -> Iterator[None]:
    """While open, every Gemini client the engine makes for itself is under the night's limit too.

    The engine takes no client from outside, so its one wrapper is swapped in both places it is looked up.
    """
    real = spend_guard.guard_genai_client

    def guarded(client: Any, guard: Any = None, *, credential_key: Any = None, **kwargs: Any) -> Any:
        guard = guard or spend_guard.get_spend_guard(
            credential_keys={"gemini": credential_key} if credential_key else None)
        return _SettledClient(real(client, _CappedGuard(guard, cap), **kwargs), cap)

    spend_guard.guard_genai_client = vr.guard_genai_client = guarded
    try:
        yield
    finally:
        spend_guard.guard_genai_client = vr.guard_genai_client = real


class NightStore:
    """The store as a rival sees it: the night's allowed posts, its own past nights, and no way to write.

    Reads pass through. The run record the engine builds is held in `record`; every other write is refused.
    """

    def __init__(self, store: Any, rows: Mapping[str, Dict[str, Any]], own: Sequence[Mapping[str, Any]], day: str) -> None:
        self._store, self._rows, self._day = store, rows, day
        self._own = {str(night["date"]): night for night in own if night.get("status") == rival.KEPT and str(night["date"]) < day}
        self.record: Optional[Dict[str, Any]] = None

    def load_ingestion_cache(self, now_utc: Any = None) -> Dict[str, Dict[str, Any]]:
        return {key: dict(row) for key, row in self._rows.items()}

    def load_pulse_feed_history(self, days: int = 30) -> List[Dict[str, Any]]:
        """The nights before this one. Tonight's public word and photograph are no reason for a rival to avoid them."""
        read = getattr(self._store, "load_pulse_feed_history", None)  # the JSON store keeps none
        history = read(days=days + 1) if read else ()
        entries = [entry for entry in history if str(entry.get("date"))[:10] < self._day][:days]
        return [self._own[entry["date"][:10]]["entry"] if entry["date"][:10] in self._own else entry for entry in entries]

    def load_pulse_state(self) -> Dict[str, Any]:
        """The state as it stood before tonight's public edition, with this rival's own page layouts first."""
        state = dict(self._store.load_pulse_state())
        layouts = list(state.get("archetype_history_30d") or ())
        if str(state.get("date_iso") or state.get("date") or "")[:10] == self._day:
            layouts = layouts[1:]
        own = [str(self._own[day]["layout"]) for day in sorted(self._own, reverse=True) if self._own[day].get("layout")]
        state["archetype_history_30d"] = own + layouts[len(own):]
        return state

    def load_run_records(self, *, kind: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        records = [row for row in self._store.load_run_records(kind=kind, limit=limit) if str(row.get("date") or "")[:10] < self._day]
        if kind != "daily_run":
            return records
        return [*self._own.values(), *(row for row in records if row.get("date") not in self._own)]

    def save_run_record(self, run_id: str, document: Dict[str, Any]) -> None:
        self.record = document

    def __getattr__(self, name: str) -> Any:
        if name.startswith("load_"):
            return getattr(self._store, name)
        raise AttributeError(name) if name.startswith("_") else PermissionError("a rival writes nothing")


@dataclass(frozen=True)
class Night:
    """What a rival needs of a finished public night."""

    day: str
    clock: float
    rows: Mapping[str, Dict[str, Any]]
    left_out: int
    public: Mapping[str, Any]


def load_night(store: Any, name: str, day: str, root: Path) -> Night:
    """The public night from its archive. Raises Refused when the two editions could not be compared."""
    if rival.public_date(root) != day:
        raise Refused("checkout_of_another_night")
    meta_id = dict(nights(store)).get(day)
    meta = store.load_evidence_archive_doc(meta_id) if meta_id else None
    parts = rival.load_parts(store, meta_id, ("intake_rows", "published")) if meta else None
    if not parts or not parts["intake_rows"] or not parts["published"]:
        raise Refused("night_not_archived")
    rows = {str(row["url_hash"]): row for row in parts["intake_rows"]}
    allowed = {key: row for key, row in rows.items() if RIVALS[name](row)}
    if not run_record.run_record_enabled():
        raise Refused("run_record_off")
    # The engine groups by the night's settings, and without these it would quietly take older cutoffs.
    asked = resolve_run_models(pipeline.load_orbit_config(root / "config" / "orbit_sources.json"))
    plan = em.plan_embedding_run(store, asked.embedding)
    if {row.get("embedding_model") for row in allowed.values()} != {em.EMBED_2} or plan is None or plan.mode != "migrated":
        raise Refused("vectors_not_ready")
    models = (store.load_run_record(meta_id.partition(":")[2]) or {}).get("models")
    if not models or models["fallback_fired"]:
        raise Refused("public_on_spare_model" if models else "night_without_record")
    if any(models[role] != asked.current(role) for role in ("director", "judge")):
        raise Refused("public_on_other_models")
    return Night(day, datetime.fromisoformat(meta["written_at"]).timestamp(), allowed, len(rows) - len(allowed),
                 parts["published"][0]["entry"])


@contextmanager
def private_copy(root: Path) -> Iterator[Path]:
    """The checkout in a temporary folder, without the public pictures: they must never pass for the rival's."""
    workspace = PublicationWorkspace(root)
    try:
        for plate in rival.PLATES.values():
            (workspace.path / plate).unlink()
        yield workspace.path
    finally:
        workspace.close()


def make(store: Any, name: str, night: Night, *, root: Path, cap: NightCap,
         stage: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The rival edition as its reader sees it, and its record."""
    view = NightStore(store, night.rows, rival.nights(store, name), night.day)
    with private_copy(root) as copy:
        engine = pipeline.ZeitgeistADKOrchestrator(copy, state_store=view)
        engine.stored_night = True
        with under_cap(cap):
            engine._run_staged(night.day, live_collect=False, now_epoch=night.clock, **stage)
        if cap.stopped:
            raise CapReached(cap.stopped)
        if engine._run_record_inputs["run_models"].fallback_fired:
            raise SpareModel
        grouped = engine._run_record_inputs["embedding_run"]
        if grouped.fallback or grouped.cutoffs is None:
            raise RuntimeError("not grouped as an edition is")
        entry = _entry(engine.last_published_pulse)
        if night.public["visual_medium"] != entry["visual_medium"]:
            raise OtherPicture
        if not pipeline._write_pending_run_record(view, engine):
            raise RuntimeError("the engine gave no record")
        record = {**view.record, "entry": entry, "layout": engine.last_published_pulse.curatorial_archetype,
                  "posts": len(night.rows), "left_out": night.left_out}
        record["models"]["embedding"] = em.EMBED_2  # the engine names it only when it makes the vectors itself
        return rival.seen_edition(entry, copy), record


def make_small(store: Any, name: str, night: Night, *, root: Path, cap: NightCap,
               stage: Mapping[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """The same for the small edition, which has no stages of its own to set."""
    from google import genai

    if night.public["visual_medium"] != PHOTOGRAPH:  # a small edition always has a photograph
        raise OtherPicture
    view = NightStore(store, night.rows, rival.nights(store, name), night.day)
    history = view.load_pulse_feed_history(days=30)
    models = resolve_run_models(pipeline.load_orbit_config(root / "config" / "orbit_sources.json"))
    library, key = Library(os.environ["UNSPLASH_ACCESS_KEY"].strip()), os.environ["GEMINI_API_KEY"].strip()
    with private_copy(root) as copy, under_cap(cap), activate(models):
        items = pipeline.collect_96h_signals(copy, date_iso=night.day, store=view, live_collect=False, now_epoch=night.clock,
                                             offline_demo=False)
        made = small_edition(
            items, datetime.fromtimestamp(night.clock, timezone.utc), writer=models.director, judge=models.judge,
            client=spend_guard.guard_genai_client(genai.Client(api_key=key), credential_key=key),
            used_words=[str(entry.get("artwork_title") or entry.get("word")) for entry in history],
            used_photos=vr._photo_history_ids(history), search=library.search, evidence=library.evidence)
        if made is None:
            raise NoPhotograph
        drawn = draw(made, copy, night.day, view.load_pulse_state()["archetype_history_30d"])
        if cap.stopped:
            raise CapReached(cap.stopped)
        entry = _entry(drawn)
        record = {**made.private_record(), "entry": entry, "layout": drawn.curatorial_archetype,
                  "posts": len(night.rows), "left_out": night.left_out,
                  "models": {role: models.current(role) for role in ("director", "judge", "art_director", "embedding")}}
        return rival.seen_edition(entry, copy), record


def _entry(pulse: Any) -> Dict[str, Any]:
    return {key: value for key, value in pulse.to_feed_entry().items() if key != "image_data_uri"}


def room(guard: Any, max_usd: Decimal, day: str) -> bool:
    """True when the month can pay this night and every public edition still to come."""
    month = guard.snapshot()
    today = date.fromisoformat(day)
    nights_left = monthrange(today.year, today.month)[1] - today.day
    free = _money(month["cash_ceiling_usd"]) - _money(month["cash_exposure_usd"])
    return free >= max_usd + nights_left * PUBLIC_NIGHT_USD


def _code(error: BaseException, cap: NightCap) -> str:
    """A public word for a failure. A message can hold private text, so only the error's class is used."""
    return cap.stopped or re.sub(r"[^A-Za-z]", "", type(error).__name__)[:40]


def run_night(store: Any, guard: Any, name: str, day: str, *, root: Path, max_usd: Decimal,
              stage: Mapping[str, Any] = MappingProxyType({})) -> Tuple[str, int]:
    """Try one night once: (the public line, the exit code)."""
    if store.load_run_record(rival.record_id(name, day)) is not None:
        return SKIPPED_LINE, 0
    try:
        night = load_night(store, name, day, root)
        if not room(guard, max_usd, day):
            raise Refused("month_has_no_room")
        claimed = rival.start(store, name, day)
        if claimed is None:
            raise Refused("night_not_claimed")
    except Refused as error:
        return REFUSED_LINE % error, 2
    if not claimed:
        return SKIPPED_LINE, 0
    models = resolve_run_models(pipeline.load_orbit_config(root / "config" / "orbit_sources.json"))
    cap = NightCap(max_usd, [models.current(role) for role in ("director", "judge", "art_director")])
    reason = "none"
    try:
        maker = make_small if name == "small_edition" else make
        seen, record = maker(store, name, night, root=root, cap=cap, stage=stage)
        rival.keep(store, name, day, rival=seen, public=rival.seen_edition(night.public, root),
                   record={**record, "cost_usd": str(cap.spent), "calls": cap.calls})
    except Exception as error:
        reason = _code(error, cap)
        rival.fail(store, name, day, reason, {"cost_usd": str(cap.spent), "calls": cap.calls})
    kept = reason == "none"
    return LINE % (kept, len(night.rows), night.left_out, cap.calls, f"{cap.spent:.4f}", reason), 0 if kept else 3


def _cap(text: str) -> Optional[Decimal]:
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") < cap <= MAX_USD else None


def main(argv: Optional[List[str]] = None) -> int:
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args(argv)
    name = os.environ.get("RIVAL", "")
    if name not in RIVALS:
        print(REFUSED_LINE % "no_such_rival")
        return 2
    cap = _cap(os.environ.get("RIVAL_MAX_USD", ""))
    if cap is None:
        print(REFUSED_LINE % "limit")
        return 2
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if os.environ.get("ZEITGEIST_LIVE_LLM") != "1" or not key:
        print(REFUSED_LINE % "no_model")
        return 2
    day = datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    line, code = "[rival] failed", 3
    logging.disable(logging.CRITICAL)
    try:
        # The engine prints as it goes, and some of that is private text.
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            try:
                guard = spend_guard.get_spend_guard(credential_keys={"gemini": key})
                line, code = run_night(_store(), guard, name, day, root=ROOT, max_usd=cap)
            except BaseException:
                pass  # interrupts included: an error's own message could hold private text
    finally:
        logging.disable(logging.NOTSET)
    print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
