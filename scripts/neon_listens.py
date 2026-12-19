#!/usr/bin/env python3
"""Ask Gemini 4 Neon to listen: first which instrument plays, then which of two pieces of music belongs to a day.

load DIR runs on the owner's machine only. It reads DIR/input.json and the files it names and stores one private
run record per item, the audio and the photo as base64 text. input.json is
{"hearing": [{"id", "audio"}], "days": [{"id", "word", "phrase", "photo", "clips": [file, file]}]}, and it may hold
"voices": [{"id", "clips": [file, file]}] too; any other key is refused, so an answer can never be uploaded with the
questions.

run --max-usd N runs in the owner-started workflow, N at most 2 dollars in total across every start. It asks every
hearing item once, then each day with its clips as stored, then each day with them swapped, then for each voices item
whether a human voice is in each of its two clips, on Gemini 4 Neon through the spend guard, and stores each reply as
a private record. A stored question is never asked again. It goes on after a call only if the guard settled that
call's hold at or below the hold with no prompt tokens above the admitted count, books each call at the ledger's figure, and makes no call between 03:00 and 05:00 in New York. It prints
numbers only, publishes nothing and writes no edition data. The voices items have a limit of their own inside the two
dollars, and the third unreadable reply ends them. Once the run has opened the store it deletes their clips at its end,
also after a fault, and prints how many there were before and after; their answers stay.

export FILE on the owner's machine writes one row per question, readable by the owner only, outside any git checkout:
the stored answer and how the reply ended, or reason "not_asked".

forget on the owner's machine then deletes the stored questions, audio and photos, never the answers, so the nightly
run does not read them.
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import logging
import os
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Set, Tuple
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_arms_local import _inside_git_checkout, _write_private
from scripts.compare_notice import (
    Budget, CappedGuard, CapReached, RecordNotStored, _client_and_guard, _money, reply_facts)
from src.zeitgeist import run_record
from src.zeitgeist.automatic_guard import request_digest
from src.zeitgeist.spend_guard import (
    NEON_MODEL, SpendBlocked, adts_seconds, guard_genai_client, money, refused_before_dispatch)

KIND = "neon_listen"
INPUT_KIND = "neon_listen_input"
MODEL = NEON_MODEL
MAX_USD = Decimal("2")
# What the voices items may cost over all starts, inside the two dollars.
VOICES_MAX_USD = Decimal("0.72")
VOICES_WORDS = ("none", "heard", "unsure")
UNREADABLE_LIMIT = 3
# Two clips a call, each at most 40.5 seconds.
ALLOWANCE_SECONDS = 81
# The Neon policy's output cap: medium thinking counts against it, and a lower cap cut replies off.
MAX_OUTPUT_TOKENS = 6000
# Two words are the whole answer; the rest is room for medium thinking.
VOICES_MAX_OUTPUT_TOKENS = 1500
RECORD_LIMIT = 5000
RECORD_BYTES = 900_000
ANSWER_CHARS = 2000
ID_RE = re.compile(r"[a-z0-9-]{1,20}")
NEW_YORK = ZoneInfo("America/New_York")
QUIET_HOURS = range(3, 5)
PHOTO_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
HEARING_KEYS = {"id", "audio"}
DAY_KEYS = {"id", "word", "phrase", "photo", "clips"}
VOICES_KEYS = {"id", "clips"}
NO_REPLY = "no_reply:"

HEARING_PROMPT = ('Listen to this recording. Which one of these instruments plays the main part: piano, guitar, '
                  'cello, violin or organ? Answer as JSON: {"instrument": "..."}')
DAY_PROMPT = ('One day is shown here as a word, a phrase and a photograph. Then come two pieces of music, the first '
              'and the second. One of them was chosen for this day and the other was chosen for a different day. '
              'Listen to both. Which one belongs to this day? If neither seems to fit, choose the closer one. '
              'Answer as JSON: {"belongs": 1 or 2, "why": "one short sentence"}')
VOICES_PROMPT = ('Here are two recordings, the first and the second. Listen to each one by itself, from its start to '
                 'its end. Is there a human voice anywhere in it? A human voice is any sound made by a person\'s voice: '
                 'sung words, singing without words, humming, a choir, speech, or a sampled shout. For each recording '
                 'answer "none" if there is no human voice in it, "heard" if there is one, or "unsure" if you cannot '
                 'tell. Answer as JSON: {"first": "none" or "heard" or "unsure", "second": "none" or "heard" or '
                 '"unsure"}')

COUNTS_LINE = "[neon_listens] hearing=%d days=%d calls=%d stopped=%d"
LOAD_LINE = "[neon_listens] hearing=%d days=%d"
VOICES_LINE = "[neon_listens] voices=%d"
CLIPS_LINE = "[neon_listens] clips_before=%d clips_after=%d"
EXPORT_LINE = "[neon_listens] answers=%d"
FORGET_LINE = "[neon_listens] forgotten=%d"
NOT_ASKED = "not_asked"
REFUSED_LINE = "[neon_listens] refused=%d"
FAILED_LINE = "[neon_listens] failed=1"
REFUSE_CAP, REFUSE_CLIENT, REFUSE_ACTIONS, REFUSE_CHECKOUT, REFUSE_EXISTS, REFUSE_HOURS, REFUSE_INPUT = range(1, 8)
# Why a run stopped early: the cap, the spend guard, a record not stored, a hold, the quiet hours, unreadable replies.
STOP_CAP, STOP_BLOCKED, STOP_UNSTORED, STOP_HOLD, STOP_HOURS, STOP_UNREADABLE = range(1, 7)


class QuietHours(RuntimeError):
    """No call is made between 03:00 and 05:00 in New York."""


class TooManyUnreadable(RuntimeError):
    """Three replies about voices were cut, blocked or of another shape, so no more are bought."""


class HoldNotSettled(RuntimeError):
    """A call's hold is not settled at or below what was held, or its prompt was billed above the admitted count."""


class ListeningGuard(CappedGuard):
    """CappedGuard that passes the audio allowance on and remembers the identity of the request it admitted."""

    request_sha256: Optional[str] = None

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any, **audio: Any) -> Dict[str, Any]:
        counted = self._guard.counted_genai_admission(operation, bounded, count_tokens, **audio)
        self.request_sha256 = request_digest({"operation": operation, "request": bounded})
        self._budget.admit(counted)
        self._budget.before_call()
        return counted


def _now() -> datetime:
    return datetime.now(timezone.utc)


def quiet(now: datetime) -> bool:
    return now.astimezone(NEW_YORK).hour in QUIET_HOURS


def input_id(item: str, item_id: str) -> str:
    return f"{INPUT_KIND}:{item}:{item_id}"


def run_id(question: str) -> str:
    return f"{KIND}:{question}"


# load


def _file(folder: Path, name: Any) -> bytes:
    if not isinstance(name, str) or not name:
        raise ValueError("a file name is text")
    path = (folder / name).resolve()
    if path.parent != folder or not path.is_file():
        raise ValueError("a file must sit in the input folder")
    return path.read_bytes()


def _audio(folder: Path, name: Any) -> Tuple[str, Any]:
    if not isinstance(name, str) or not name.endswith(".aac"):
        raise ValueError("audio is a raw ADTS .aac file")
    data = _file(folder, name)
    try:
        seconds = adts_seconds(data)
    except SpendBlocked:
        raise ValueError("audio is a raw ADTS .aac file") from None
    return base64.b64encode(data).decode("ascii"), seconds


def _two_clips(folder: Path, names: Any) -> List[str]:
    if not isinstance(names, list) or len(names) != 2:
        raise ValueError("an item has two clips")
    clips = [_audio(folder, name) for name in names]
    if sum(seconds for _, seconds in clips) > ALLOWANCE_SECONDS:
        raise ValueError("the two clips are too long")
    return [clip for clip, _ in clips]


def _photo(folder: Path, name: Any) -> Tuple[str, str]:
    from PIL import Image

    mime = PHOTO_TYPES.get(Path(str(name)).suffix.lower())
    if mime is None:
        raise ValueError("a photo is a JPEG, PNG or WebP")
    data = _file(folder, name)
    try:
        with Image.open(BytesIO(data)) as image:
            ok = max(image.size) <= 384 and getattr(image, "n_frames", 1) == 1
            image.verify()
    except Exception:
        raise ValueError("unreadable photo") from None
    if not ok:
        raise ValueError("a photo is one picture of at most 384 pixels a side")
    return base64.b64encode(data).decode("ascii"), mime


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("a word and a phrase are text")
    return value


def read_input(folder: Path) -> Dict[str, Dict[str, Any]]:
    """The input records by run id, checked in full before anything is stored. Raises ValueError."""
    folder = folder.expanduser().resolve()
    data = json.loads((folder / "input.json").read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) - {"voices"} != {"hearing", "days"} or not all(
            isinstance(data[key], list) for key in data):
        raise ValueError('input.json holds "hearing", "days" and perhaps "voices" only')
    records: Dict[str, Dict[str, Any]] = {}
    for position, item in enumerate(data["hearing"]):
        if not isinstance(item, dict) or set(item) != HEARING_KEYS:
            raise ValueError("a hearing item holds id and audio only")
        audio, seconds = _audio(folder, item["audio"])
        if seconds > ALLOWANCE_SECONDS:
            raise ValueError("a recording is too long")
        records[_new_id(records, "hearing", item["id"])] = {"item": "hearing", "id": item["id"], "position": position,
                                                            "audio": audio}
    for position, item in enumerate(data["days"]):
        if not isinstance(item, dict) or set(item) != DAY_KEYS:
            raise ValueError("a day holds id, word, phrase, photo and clips only")
        clips = _two_clips(folder, item["clips"])
        photo, mime = _photo(folder, item["photo"])
        records[_new_id(records, "day", item["id"])] = {
            "item": "day", "id": item["id"], "position": position, "word": _text(item["word"]),
            "phrase": _text(item["phrase"]), "photo": photo, "photo_mime": mime, "clips": clips}
    for position, item in enumerate(data.get("voices", [])):
        if not isinstance(item, dict) or set(item) != VOICES_KEYS:
            raise ValueError("a voices item holds id and clips only")
        records[_new_id(records, "voices", item["id"])] = {"item": "voices", "id": item["id"], "position": position,
                                                           "clips": _two_clips(folder, item["clips"])}
    for key, record in records.items():
        record.update(record_schema=1, kind=INPUT_KIND)
        if len(json.dumps({**record, "run_id": key, "written_at": _now().isoformat()}).encode("utf-8")) >= RECORD_BYTES:
            raise ValueError("an item is too large for one record")
    return records


def _new_id(records: Mapping[str, Any], item: str, item_id: Any) -> str:
    if not isinstance(item_id, str) or not ID_RE.fullmatch(item_id) or input_id(item, item_id) in records:
        raise ValueError("ids are unique and match [a-z0-9-]{1,20}")
    return input_id(item, item_id)


def load(store: Any, folder: Path) -> Dict[str, int]:
    """Store the input records; one already stored must be the same. Raises ValueError before storing anything."""
    records = read_input(Path(folder))
    new = {}
    for key, record in records.items():
        stored = store.load_run_record(key)
        if stored is None:
            new[key] = record
        elif any(stored.get(field) != value for field, value in record.items()):
            raise ValueError("a stored item differs")
    for key, record in new.items():
        if not run_record.write_run_record(store, key, {**record, "written_at": _now().isoformat()}):
            raise ValueError("record not stored")
    items = [r["item"] for r in records.values()]
    return {"hearing": items.count("hearing"), "days": items.count("day"),
            **({"voices": items.count("voices")} if "voices" in items else {})}


# run


def _part(text: str, mime: str) -> Any:
    from google.genai import types

    return types.Part.from_bytes(data=base64.b64decode(text), mime_type=mime)


def questions(store: Any) -> List[Tuple[str, List[Any], List[int]]]:
    """(question, contents, clip order) in the order they are asked."""
    inputs = store.load_run_records(kind=INPUT_KIND, limit=RECORD_LIMIT)
    hearing = sorted((r for r in inputs if r.get("item") == "hearing"), key=lambda r: r["position"])
    days = sorted((r for r in inputs if r.get("item") == "day"), key=lambda r: r["position"])
    asked = [(f"hearing:{r['id']}", [HEARING_PROMPT, _part(r["audio"], "audio/aac")], [0]) for r in hearing]
    for order, name in (([0, 1], "stored"), ([1, 0], "swapped")):
        for r in days:
            first, second = (_part(r["clips"][index], "audio/aac") for index in order)
            asked.append((f"day:{r['id']}:{name}", [
                DAY_PROMPT, f"Word: {r['word']}", f"Phrase: {r['phrase']}", _part(r["photo"], r["photo_mime"]),
                "The first piece:", first, "The second piece:", second], order))
    for r in sorted((r for r in inputs if r.get("item") == "voices"), key=lambda r: r["position"]):
        first, second = (_part(clip, "audio/aac") for clip in r["clips"])
        asked.append((f"voices:{r['id']}", [
            VOICES_PROMPT, "The first recording:", first, "The second recording:", second], [0, 1]))
    return asked


def book(guard: Any, request_sha256: Optional[str], budget: Budget, store: Any, question: str,
         booked: Set[str]) -> bool:
    """Book the last call at its ledger figure, on the budget and its record, and say whether its hold settled cleanly.

    The figure is the settled amount, or the held one while the hold is not settled. Clean means exactly one hold for
    the request not booked before in this run (an identical question asked twice makes an identical request), settled
    at or below the hold, no reconciliation asked for and no prompt tokens above the admitted
    count. Never raises.
    """
    def read(document: Dict[str, Any]) -> Tuple[bool, List[Dict[str, Any]]]:
        return bool(document.get("reconciliation_required")), [
            (key, copy.deepcopy(record)) for key, record in (document.get("reservations") or {}).items()
            if request_sha256 and record.get("request_sha256") == request_sha256 and key not in booked]
    clean = False
    try:
        frozen, found = guard.ledger.mutate(read)
        if len(found) == 1:
            key, record = found[0]
            booked.add(key)
            settled = record.get("status") == "settled" and "actual_gross_usd" in record
            cost = money(record["actual_gross_usd"] if settled else record["max_gross_usd"])
            budget.spent += cost - budget.last
            budget.last = cost
            clean = (settled and not frozen and not record.get("reconciliation_required")
                     and cost <= money(record["max_gross_usd"])
                     and not (record.get("usage_receipt") or {}).get("prompt_tokens_over_admitted"))
        stored = store.load_run_record(run_id(question))
        if stored is not None and stored.get("cost_usd") != str(budget.last):
            clean = run_record.write_run_record(store, run_id(question), {**stored, "cost_usd": str(budget.last)}) and clean
    except Exception:
        return False
    return clean


def voices_heard(record: Mapping[str, Any]) -> Optional[List[str]]:
    """The words for the first and the second clip, or None when the stored reply is cut, missing or of another shape."""
    if record.get("reason") != "answered" or record.get("finish_reason") != "STOP":
        return None
    try:
        answer = json.loads(record.get("answer") or "")
        # A null is no word: str() would turn it into "none".
        words = [answer[place].strip().lower() for place in ("first", "second")]
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    return words if all(word in VOICES_WORDS for word in words) else None


def ask(client: Any, budget: Budget, store: Any, question: str, contents: List[Any], order: List[int]) -> None:
    """Make one call, with no retry, and store its record at the held cost, saved before the call too as
    compare_notice.ask does."""
    item, item_id = question.split(":")[:2]

    def save(answer: Optional[str], reason: str, facts: Optional[Mapping[str, Any]] = None) -> None:
        record = {"record_schema": 1, "kind": KIND, "question": question, "item": item, "id": item_id,
                  "clip_order": order, "model": MODEL, "written_at": _now().isoformat(),
                  "cost_usd": str(budget.last), "answer": answer, "reason": reason, **(facts or {})}
        if not run_record.write_run_record(store, run_id(question), record):
            raise RecordNotStored("record not stored")

    budget.last = None
    budget.before_call = lambda: save(None, NO_REPLY + "interrupted")
    try:
        reply = client.models.generate_content(
            model=MODEL, contents=contents,
            config={"response_mime_type": "application/json",
                    "max_output_tokens": VOICES_MAX_OUTPUT_TOKENS if item == "voices" else MAX_OUTPUT_TOKENS})
    except RecordNotStored:
        budget.release()
        raise
    except Exception as error:
        if budget.last is None:
            raise
        if refused_before_dispatch(error):
            budget.release()
            store.delete_run_record(run_id(question))
            raise
        # The call may be paid for, so its cost stands and it is never made again.
        save(None, NO_REPLY + type(error).__name__)
        if isinstance(error, SpendBlocked):
            raise
    else:
        try:
            text = reply.text
        except Exception:
            text = None
        save(text[:ANSWER_CHARS] if isinstance(text, str) else None, "answered", reply_facts(reply))


def run_listening(store: Any, raw_client: Any, guard: Any, *, max_usd: Decimal,
                  now: Callable[[], datetime] = _now) -> Dict[str, int]:
    """Ask every stored question not yet answered, within max_usd over all starts. Counts only."""
    counts = {"hearing": 0, "days": 0, "calls": 0, "stopped": 0}
    stored = store.load_run_records(kind=KIND, limit=RECORD_LIMIT)
    budget = Budget(min(max_usd, MAX_USD), sum((_money(r.get("cost_usd")) for r in stored), Decimal("0")))
    listening = ListeningGuard(guard, budget)
    client = guard_genai_client(raw_client, listening, max_input_audio_seconds=ALLOWANCE_SECONDS)
    booked: Set[str] = set()
    voices = [r for r in stored if r.get("item") == "voices"]
    unreadable = sum(voices_heard(r) is None for r in voices)
    try:
        for question, contents, order in questions(store):
            if store.load_run_record(run_id(question)) is not None:
                continue
            about_voices = question.startswith("voices:")
            if about_voices and "voices" not in counts:
                # Voices come last, so what the other kinds cost is final here.
                counts["voices"] = 0
                others = budget.spent - sum((_money(r.get("cost_usd")) for r in voices), Decimal("0"))
                budget.cap = min(budget.cap, others + VOICES_MAX_USD)
            if about_voices and unreadable >= UNREADABLE_LIMIT:
                raise TooManyUnreadable()
            if quiet(now()):
                raise QuietHours()
            clean = False
            try:
                ask(client, budget, store, question, contents, order)
            finally:
                if budget.last is not None:
                    counts[{"hearing": "hearing", "day": "days"}.get(question.split(":")[0], "voices")] += 1
                    clean = book(guard, listening.request_sha256, budget, store, question, booked)
            if not clean:
                raise HoldNotSettled()
            if about_voices:
                unreadable += voices_heard(store.load_run_record(run_id(question))) is None
    except CapReached:
        counts["stopped"] = STOP_CAP
    except SpendBlocked:
        counts["stopped"] = STOP_BLOCKED
    except RecordNotStored:
        counts["stopped"] = STOP_UNSTORED
    except HoldNotSettled:
        counts["stopped"] = STOP_HOLD
    except QuietHours:
        counts["stopped"] = STOP_HOURS
    except TooManyUnreadable:
        counts["stopped"] = STOP_UNREADABLE
    counts["calls"] = budget.calls
    return counts


# main


def _store() -> Any:
    from src.state_store import get_state_store

    return get_state_store(repo_root=ROOT)


def _cap(text: str) -> Optional[Decimal]:
    try:
        cap = Decimal(text)
    except InvalidOperation:
        return None
    return cap if cap.is_finite() and Decimal("0") < cap <= MAX_USD else None


def _run_main(max_usd: str, lines: List[str]) -> int:
    """Add the lines to print to lines, so that they outlive a fault, and return the exit code."""
    cap = _cap(max_usd)
    if cap is None:
        lines.append(REFUSED_LINE % REFUSE_CAP)
        return 2
    if quiet(_now()):
        lines.append(REFUSED_LINE % REFUSE_HOURS)
        return 2
    store = _store()
    try:
        code = _ask_main(store, cap, lines)
    finally:
        before, after = delete_voices(store)
        if before:
            lines.append(CLIPS_LINE % (before, after))
    return 3 if after else code


def _ask_main(store: Any, cap: Decimal, lines: List[str]) -> int:
    client, guard = _client_and_guard()
    if client is None:
        lines.append(REFUSED_LINE % REFUSE_CLIENT)
        return 2
    counts = run_listening(store, client, guard, max_usd=cap, now=_now)
    lines.append(COUNTS_LINE % tuple(counts[name] for name in ("hearing", "days", "calls", "stopped")))
    if "voices" in counts:
        lines.append(VOICES_LINE % counts["voices"])
    return 3 if counts["stopped"] in (STOP_BLOCKED, STOP_UNSTORED, STOP_HOLD, STOP_UNREADABLE) else 0


def _load_main(folder: str) -> int:
    try:
        counts = load(_store(), Path(folder))
    except (ValueError, OSError):
        print(REFUSED_LINE % REFUSE_INPUT)
        return 2
    print(LOAD_LINE % (counts["hearing"], counts["days"]))
    if "voices" in counts:
        print(VOICES_LINE % counts["voices"])
    return 0


def _question_key(question: str) -> Tuple[int, str]:
    if question.startswith("voices:"):
        return 4, question
    rank = {"stored": 1, "swapped": 2}.get(question.split(":")[-1], 3) if question.startswith("day:") else 0
    return rank, question


def export_rows(store: Any) -> List[Dict[str, Any]]:
    """One row per question known from the stored inputs or answers, in the order they are asked."""
    answers = {str(r.get("question")): r for r in store.load_run_records(kind=KIND, limit=RECORD_LIMIT)}
    known = set(answers)
    for r in store.load_run_records(kind=INPUT_KIND, limit=RECORD_LIMIT):
        known |= ({f"{r['item']}:{r['id']}"} if r.get("item") in ("hearing", "voices")
                  else {f"day:{r['id']}:stored", f"day:{r['id']}:swapped"})
    fields = ("item", "id", "clip_order", "answer", "reason", "finish_reason", "thinking_tokens", "output_tokens",
              "model", "model_version", "cost_usd", "written_at")
    return [{"question": question, **({name: answers[question].get(name) for name in fields}
                                      if question in answers else {"reason": NOT_ASKED})}
            for question in sorted(known, key=_question_key)]


def _export_main(out_file: str) -> int:
    out = Path(out_file).expanduser().resolve()
    if _inside_git_checkout(out.parent):
        print(REFUSED_LINE % REFUSE_CHECKOUT)
        return 2
    if out.exists():
        print(REFUSED_LINE % REFUSE_EXISTS)
        return 2
    rows = export_rows(_store())
    _write_private(out, json.dumps(rows, indent=2, sort_keys=True) + "\n")
    print(EXPORT_LINE % len(rows))
    return 0


def delete_voices(store: Any) -> Tuple[int, int]:
    """Delete the stored clips of the voices items, never an answer or another kind. The clips before and after."""
    def clips() -> Dict[str, int]:
        return {r["run_id"]: len(r["clips"]) for r in store.load_run_records(kind=INPUT_KIND, limit=RECORD_LIMIT)
                if r.get("item") == "voices"}
    before = clips()
    for key in before:
        try:
            store.delete_run_record(key)
        except Exception:
            continue   # the others still go, and the count after says that this one is left
    return sum(before.values()), sum(clips().values())


def forget(store: Any) -> int:
    """Delete every stored input record, never another kind. The number deleted."""
    keys = [record["run_id"] for record in store.load_run_records(kind=INPUT_KIND, limit=RECORD_LIMIT)
            if record["run_id"].startswith(INPUT_KIND + ":")]
    for key in keys:
        store.delete_run_record(key)
    return len(keys)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("run").add_argument("--max-usd", required=True)
    modes.add_parser("load").add_argument("folder")
    modes.add_parser("export").add_argument("out_file")
    modes.add_parser("forget")
    args = parser.parse_args(argv)
    if args.mode != "run":
        if os.environ.get("GITHUB_ACTIONS"):
            print(REFUSED_LINE % REFUSE_ACTIONS)
            return 2
        if args.mode == "forget":
            print(FORGET_LINE % forget(_store()))
            return 0
        return _load_main(args.folder) if args.mode == "load" else _export_main(args.out_file)
    # Library prints and log records can carry private text; none of it leaves this process.
    hidden = StringIO()
    lines: List[str] = []
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(hidden), redirect_stderr(hidden):
            try:
                code = _run_main(args.max_usd, lines)
            except BaseException:
                # Interrupts included: their messages are never printed.
                lines.append(FAILED_LINE)
                code = 3
    finally:
        logging.disable(logging.NOTSET)
    for line in lines:
        print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
