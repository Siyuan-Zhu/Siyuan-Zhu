#!/usr/bin/env python3
"""Ask twelve past nights once more, each told the scenes of its last seven nights, before that goes live.

run --max-usd N sends the Director the request each night's archive kept, byte for byte, with the scenes that
last_scenes.tell puts before its last line. The nights are asked in order. A night hears what the test's own nights
before it asked for, as it would in service, and the published scenes of the nights before the test. There is no
second try and no photograph. An answer whose word the night's rules refuse still counts, because the scene is what is
tested. Nothing is asked unless all twelve nights are ready: their request is kept, the same model wrote it, and every
scene they need is there. A limit above 0 is refused unless the month could also pay every public edition still to
come. A limit of 0 makes only this check and is free. The limit is MAX_USD at most, over all
starts together. One private record is stored per night, a stored night is never asked again, and only numbers are
printed.

page OUT_DIR --seed S runs on the owner's machine only. It reads the stored records and the archive and writes,
readable by the owner only: first/pairs.json (each night's published and new scene, unlabelled, each with its own word
and sentence; without a night whose new answer was refused or whose word stands in an earlier pair, because no
published edition is like that), second/rows.json (the same scenes as two unlabelled rows of nights, to be read after the pairs), and,
never given to a reader, key/key.json.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import random
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import compare_notice as cn
from scripts.compare_arms_local import _inside_git_checkout, _write_private
from scripts.compare_notice import _client_and_guard, _store
from scripts.rival_run import PUBLIC_NIGHT_USD, room
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import last_scenes
from src.zeitgeist.model_choice import GEMINI_4, resolve_run_models
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client

KIND = "scenes_compare"
ARM = "scenes"
REAL, NEW = "published", "new"
MAX_USD = Decimal("3.50")
FIRST, NIGHTS = date(2026, 12, 12), 12
# How every wording of the notice's instructions so far begins its list of posts.
NUMBERED = "Each sample title begins with its post number."
PAGE_FILES = {"pairs": "first/pairs.json", "rows": "second/rows.json", "key": "key/key.json"}

COUNTS_LINE = "[compare_scenes] nights=%d ready=%d calls=%d readable=%d stopped=%d"
REFUSED_LINE = "[compare_scenes] refused=%d"
FAILED_LINE = "[compare_scenes] failed=1"
PAGE_LINE = "[compare_scenes] pairs=%d only_in_rows=%d left_out=%d"
# Beside compare_notice's own reasons to stop, 1 to 6.
STOP_NOT_READY, STOP_NO_REPLY = 7, 8
# Beside compare_notice's own refusals, 1 to 6.
REFUSE_NO_ROOM = 7


@dataclass(frozen=True)
class Night:
    """One archived night. `request` is None when the night cannot be asked again as it was."""

    word: str
    gloss: str
    scene: str
    request: Optional[str]


def days(before: int = 0) -> List[str]:
    """The test's dates in order, with this many dates before them."""
    return [(FIRST + timedelta(days=n)).isoformat() for n in range(-before, NIGHTS)]


def _one_line(scene: Any) -> str:
    return " ".join(scene.split()) if isinstance(scene, str) else ""


def _can_be_asked(attempt: Mapping[str, Any], model: str) -> bool:
    """Whether the night's first request can go out as it was, with the scenes added, and its answer be read.

    A request with the notice's instructions gets post numbers back in its answer, which this test doesn't take out.
    """
    request = attempt.get("request_text")
    if request is None or attempt.get("model") != model or NUMBERED in request or last_scenes.told(request):
        return False
    try:
        return bool(cn._titles(request)) and last_scenes.tell(request, ["a scene"]) != request
    except ValueError:
        return False


def load_nights(store: Any, model: str) -> Dict[str, Night]:
    """The nights of the test and the seven before them, as far as the archive has them."""
    metas, loaded = dict(cn.nights(store)), {}
    for day in days(before=last_scenes.NIGHTS):
        parts = cn.archived_parts(store, metas[day], ("director_attempts", "commissions")) if day in metas else None
        published = next((entry for entry in (parts or {}).get("commissions", ()) if entry.get("pass") == "published"), None)
        if published is None:
            continue
        attempt = cn.first_attempt(parts["director_attempts"]) or {}
        loaded[day] = Night(str(published.get("word") or ""), str(published.get("gloss") or ""),
                            _one_line(published.get("visual_anchor")), attempt["request_text"] if _can_be_asked(attempt, model) else None)
    return loaded


def _before(day: str) -> List[str]:
    """The dates of the seven nights before, newest first."""
    return [(date.fromisoformat(day) - timedelta(days=back)).isoformat() for back in range(1, last_scenes.NIGHTS + 1)]


def ready(nights: Mapping[str, Night], day: str) -> bool:
    return (day in nights and nights[day].request is not None
            and all(near in nights and nights[near].scene for near in [day, *_before(day)]))


def _scene(record: Optional[Mapping[str, Any]]) -> str:
    """The scene of a stored answer; empty when it could not be read."""
    return _one_line((record or {}).get("visual_anchor"))


def run_test(store: Any, raw_client: Any, guard: Any, *, model: str, max_usd: Decimal) -> Dict[str, int]:
    """Ask every night that has no stored answer yet, within max_usd. Counts only."""
    nights = load_nights(store, model)
    records = {record["date"]: record for record in store.load_run_records(kind=KIND, limit=cn.RECORD_LIMIT)}
    counts = {"nights": NIGHTS, "ready": sum(ready(nights, day) for day in days()), "calls": 0, "readable": 0, "stopped": 0}
    if counts["ready"] < NIGHTS:
        return {**counts, "stopped": STOP_NOT_READY}
    if max_usd == 0:
        return counts
    budget = cn.Budget(max_usd, sum((cn._money(record.get("cost_usd")) for record in records.values()), Decimal("0")))
    client = guard_genai_client(raw_client, cn.CappedGuard(guard, budget))
    try:
        for day in days():
            if day in records:
                continue
            scenes = [(_scene(records.get(near)) or nights[near].scene)[:last_scenes.MAX_CHARS] for near in _before(day)]
            request = nights[day].request
            asked = cn.Night(day, {ARM: last_scenes.tell(request, scenes)}, {}, cn._titles(request), cn._history(request))
            cn.ask(client, budget, store, asked, ARM, model, KIND)
            records[day] = store.load_run_record(cn.run_id(day, ARM, KIND))
            if str(records[day].get("reason")).startswith(cn.NO_REPLY):
                raise cn.StopEarly(STOP_NO_REPLY)
    except cn.StopEarly as stop:
        counts["stopped"] = stop.code
    except cn.CapReached:
        counts["stopped"] = cn.STOP_CAP
    except SpendBlocked:
        counts["stopped"] = cn.STOP_BLOCKED
    except cn.RecordNotStored:
        counts["stopped"] = cn.STOP_UNSTORED
    return {**counts, "calls": budget.calls, "readable": sum(bool(_scene(record)) for record in records.values())}


def build_page(nights: Mapping[str, Night], records: Sequence[Mapping[str, Any]], *, seed: Any) -> Dict[str, Dict[str, Any]]:
    """The three page files. Pure; the letters are fixed by the seed, for each night and for the rows."""
    answers = {record["date"]: record for record in records if _scene(record)}
    page: Dict[str, Dict[str, Any]] = {"pairs": {}, "rows": {}, "key": {"pairs": {}, "rows": {}, "left_out": [], "only_in_rows": []}}

    def letters(names: str, of: str) -> Dict[str, str]:
        arms = [REAL, NEW]
        random.Random(f"{seed}:{of}").shuffle(arms)
        return dict(zip(names, arms))

    scenes: Dict[str, Dict[str, str]] = {REAL: {}, NEW: {}}
    words: Set[str] = set()
    for day in days():
        if day not in answers:
            page["key"]["left_out"].append(day)
            continue
        night, answer = nights[day], answers[day]
        shown = {REAL: {"word": night.word, "gloss": night.gloss, "scene": night.scene},
                 NEW: {"word": answer["word"], "gloss": answer["gloss"], "scene": _scene(answer)}}
        for arm in scenes:
            scenes[arm][day] = shown[arm]["scene"]
        here = {side["word"].casefold() for side in shown.values()}
        if not answer["valid"] or here & words:
            page["key"]["only_in_rows"].append(day)
            continue
        words |= here
        page["key"]["pairs"][day] = letters("AB", day)
        page["pairs"][day] = {letter: shown[arm] for letter, arm in page["key"]["pairs"][day].items()}
    page["key"]["rows"] = letters("CD", "rows")
    page["rows"] = {letter: scenes[arm] for letter, arm in page["key"]["rows"].items()}
    return page


def _cap(text: str) -> Optional[Decimal]:
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") <= cap <= MAX_USD else None


def _today() -> str:
    """The date by the clock that the ledger's month goes by."""
    return datetime.now(timezone.utc).date().isoformat()


def _model() -> str:
    return resolve_run_models(pipeline.load_orbit_config(ROOT / "config" / "orbit_sources.json")).current("director")


def _run_main(text: str) -> Tuple[str, int]:
    cap, model = _cap(text), _model()
    if cap is None:
        return REFUSED_LINE % cn.REFUSE_CAP, 2
    if model not in GEMINI_4:
        return REFUSED_LINE % cn.REFUSE_MODEL, 2
    client, guard = _client_and_guard() if cap else (None, None)
    if cap and client is None:
        return REFUSED_LINE % cn.REFUSE_CLIENT, 2
    # Today's edition may still be ahead, so its night is kept free as well.
    if cap and not room(guard, cap + PUBLIC_NIGHT_USD, _today()):
        return REFUSED_LINE % REFUSE_NO_ROOM, 2
    counts = run_test(_store(), client, guard, model=model, max_usd=cap)
    line = COUNTS_LINE % tuple(counts[name] for name in ("nights", "ready", "calls", "readable", "stopped"))
    return line, 3 if counts["stopped"] else 0


def _page_main(out_dir: str, seed: str) -> Tuple[str, int]:
    out = Path(out_dir).expanduser().resolve()
    refusal = (cn.REFUSE_ACTIONS if os.environ.get("GITHUB_ACTIONS") else cn.REFUSE_CHECKOUT if _inside_git_checkout(out)
               else cn.REFUSE_EXISTS if out.exists() else None)
    if refusal is not None:
        return REFUSED_LINE % refusal, 2
    store = _store()
    page = build_page(load_nights(store, _model()), store.load_run_records(kind=KIND, limit=cn.RECORD_LIMIT), seed=seed)
    out.mkdir(mode=0o700, parents=True)
    for name, content in page.items():
        path = out / PAGE_FILES[name]
        path.parent.mkdir(mode=0o700)
        _write_private(path, json.dumps(content, indent=2, ensure_ascii=False) + "\n")
    return PAGE_LINE % (len(page["pairs"]), len(page["key"]["only_in_rows"]), len(page["key"]["left_out"])), 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("run").add_argument("--max-usd", required=True)
    page = modes.add_parser("page")
    page.add_argument("out_dir")
    page.add_argument("--seed", required=True)
    args = parser.parse_args(argv)
    # Library prints, log records and error messages can carry private text; none of it leaves this process.
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            try:
                line, code = _run_main(args.max_usd) if args.mode == "run" else _page_main(args.out_dir, args.seed)
            except BaseException:
                line, code = FAILED_LINE, 3
    finally:
        logging.disable(logging.NOTSET)
    print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
