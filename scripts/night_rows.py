#!/usr/bin/env python3
"""How each part of the night ended in Google Cloud, for those who can't read its log there.

Each part keeps one record in the private store, night_part:DAY:PART (scripts/cloud_parts.py). GitHub's page job prints them after it has said whose night it
is (scripts/night_turn.py). Its log is public. So whatever a record holds, only the words of this file and whole minutes are printed: what stands in it is
looked up here and never repeated. The records decide nothing. Whether a song may be asked for again or a page sent is in each part's own books.

  night_rows.py   prints today's rows, then how loud today's song is from its start to its end, as numbers alone. It starts nothing;
                  at most it brings the count of take-downs up to date, as the page's job does. SONGS_OF names up to five past days
                  whose songs are told as well
"""
from __future__ import annotations

from contextlib import suppress
from datetime import date, datetime, timezone
from enum import Enum
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PARTS = ("music", "director", "page", "link")
ORDER = ("edition", *PARTS)   # the edition signs for the music while its container starts
PATIENCE = 20   # seconds that a store which doesn't answer may cost a part, or the look
LONGEST = 600   # minutes
UNREAD = "song: could not be read, so its loudness is not known"   # also when the source gives none: the page's tool refuses such a song
LISTENING = 90   # seconds in which the page's own tool must have found the song


class Result(Enum):
    AT_WORK = "at work"
    DONE = "done"
    OFF = "switched off"
    REFUSED = "refused before its first step"
    FAILED = "failed"
    OUT_OF_TIME = "out of time"
    LOST = "stopped, the night was GitHub's or no sign of life got through"


class Why(Enum):
    READY = "getting ready"
    LEDGER = "the books"
    TITLES = "the list of titles"
    SONG = "the choice of the song"
    UPLOAD = "the page's checks and upload"
    BACK = "putting last night back"
    LINK = "the link"
    OTHER = "something else"


STEPS = {   # the steps of the workflow files that run in Google
    "Is there a choice to make": Why.SONG,
    "Renew the list of titles when it is a week old": Why.TITLES,
    "Refresh the spend ledger": Why.LEDGER,
    "Choose the night's music": Why.SONG,
    "The launch tools check this runner first": Why.READY,
    "Publish the night": Why.UPLOAD,
    "After a stop, put the night that was up back": Why.BACK,
    "Check the state store configuration": Why.READY,
    "Add or remove the link in canonical state": Why.LINK,
    "Rebuild the README from canonical state": Why.LINK,
    "Check the plate as GitHub renders it": Why.LINK,
    "Take the link back when GitHub dropped it": Why.LINK,
    "Publish the README": Why.LINK,
    "Read both surfaces": Why.LINK,
    "Red when the page did not come by 11:25 ET": Why.LINK,
}


def name_of(day: str, part: str) -> str:
    return f"night_part:{day}:{part}"


class Row:
    """One part's own record. It is written beside the part's work, and a write that fails or hangs is passed over."""

    def __init__(self, store, day: str, part: str, commit: str, start: str, clock=time.time):
        if part not in PARTS:
            raise ValueError("a part of the night")
        self._store, self._name, self._clock = store, name_of(day, part), clock
        self._row = {"kind": "night_part", "date": day, "part": part, "commit": commit, "start": start,
                     "written_at": datetime.fromtimestamp(time.time(), timezone.utc).isoformat()}   # by this the store clears old records away
        self._waiting: queue.Queue = queue.Queue()
        self._writer = threading.Thread(target=self._write, daemon=True)
        self._writer.start()

    def _write(self) -> None:
        from src.zeitgeist.run_record import write_run_record   # it puts the record's own name in it, without which the music would stop
        while (row := self._waiting.get()) is not None:
            with suppress(BaseException):   # a thread that dies prints the fault's own words
                write_run_record(self._store, self._name, row)

    def begin(self) -> None:
        self._row["began"] = self._clock()
        self._waiting.put(self._row | {"result": Result.AT_WORK.name})

    def end(self, result: Result, why: Why | None = None) -> None:
        if not isinstance(result, Result) or not isinstance(why, (Why, type(None))):
            raise TypeError("a word of this file")   # never a text: a fault's own words would get into the public log
        self._waiting.put(self._row | {"result": result.name, "why": why and why.name, "ended": self._clock()})
        self.wait()

    def wait(self) -> None:
        self._waiting.put(None)
        self._writer.join(PATIENCE)


def answered(ask):
    """What ask gives, or None when it fails or takes longer than PATIENCE."""
    given: queue.Queue = queue.Queue()

    def work():
        try:
            given.put(ask())
        except BaseException:   # a thread that dies prints the fault's own words
            given.put(None)
    threading.Thread(target=work, daemon=True).start()
    try:
        return given.get(timeout=PATIENCE)
    except queue.Empty:
        return None


def ours(words: type[Enum], said) -> Enum | None:
    return words.__members__.get(said) if isinstance(said, str) else None


def moment(at) -> float | None:
    """A time as this file writes it, or None: a damaged one may be anything, and too large to reckon with."""
    return at if type(at) in (int, float) and 0 <= at < 1e11 else None


def minutes(row: dict) -> str:
    began, ended = moment(row.get("began")), moment(row.get("ended"))
    if began is None or ended is None or not 0 <= ended - began <= LONGEST * 60 + 30:
        return ""
    return f", {round((ended - began) / 60)} min"


def line(part: str, row, sign) -> str:
    """sign: the part that gave the last sign of life, when the night is still at work."""
    if row is None:
        return f"{part}: {'not yet' if sign in ORDER and ORDER.index(sign) < ORDER.index(part) else 'never got to its first step'}"
    result = ours(Result, row.get("result")) if isinstance(row, dict) else None
    if result is None:
        return f"{part}: {Why.OTHER.value}"
    if result is Result.AT_WORK:
        return f"{part}: {result.value if sign == part else 'broke off'}"
    why = f", {(ours(Why, row['why']) or Why.OTHER).value}" if row.get("why") is not None else ""
    return f"{part}: {result.value}{why}{minutes(row)}"


def lines(store, day: str, parts, now: float) -> list[str]:
    from scripts.night_turn import DEAD
    last = store.load_run_record(f"night_parts:{day}")
    at = moment(last.get("at")) if isinstance(last, dict) else None
    sign = last.get("part") if at is not None and now - at < DEAD else None
    return [line(part, store.load_run_record(name_of(day, part)), sign if isinstance(sign, str) else None) for part in parts]


def show(store, day: str, now: float) -> None:
    """Never raises: a fault's own words must not get into the public log, and the look has already given its answer."""
    def read():
        from scripts import cloud_parts
        return lines(store, day, [name for name, part in cloud_parts.PARTS.items() if cloud_parts.in_file((ROOT / part.file).read_text("utf-8"), part.job)], now)
    for said in answered(read) or ["nobody could be asked"]:
        print(f"[night_rows] {said}")


def song(day: str, run=subprocess.run) -> str:
    """The seconds of the day's song and its loudness from 0 to 100 in 120 equal steps, found the way the page finds them. The tool prints the track's
    number, so what it says stays here, and only numbers leave."""
    with tempfile.TemporaryDirectory() as folder:
        facts = Path(folder) / "FACTS.json"
        try:
            from src.zeitgeist.soundtrack import validate_recording
            done = run([sys.executable, "tools/launch/make_first.py", "listen", day, "--out", folder, "--main", "HEAD"], cwd=ROOT, capture_output=True, timeout=LISTENING)
            if not facts.is_file():
                return {0: "song: none tonight", 3: "song: not chosen yet"}.get(done.returncode, UNREAD)
            recording = validate_recording(json.loads(facts.read_text("utf-8"))["recording"])
            return f"song: {recording['seconds']} seconds, loudness {' '.join(map(str, recording['loudness']))}"
        except Exception:   # a fault's own words must not get into the public log
            return UNREAD


def past_days(text: str) -> list[str] | None:
    """The days of a text like 2030-01-01,2030-01-02, or None when it says anything else."""
    days = [day.strip() for day in text.split(",")] if text.strip() else []
    try:
        whole = all(date.fromisoformat(day).isoformat() == day for day in days)
    except ValueError:
        return None
    return days if whole and len(days) <= 5 else None


def main(argv: list[str], now: datetime | None = None, opened=None) -> int:
    if argv or (past := past_days(os.environ.get("SONGS_OF", ""))) is None:
        print("[night_rows] refused: it takes no word but up to five past days")
        return 2
    from scripts import cloud_night, night_turn
    if not cloud_night.START_PARTS:
        print("[night_rows] Google makes no part of the night yet")
        return 0
    now = now or datetime.now(timezone.utc)
    if (store := answered(opened or night_turn.from_settings)) is None:
        print("[night_rows] nobody could be asked")
        return 0
    show(store, day := night_turn.day_of(now), now.timestamp())
    print(f"[night_rows] {song(day)}")
    for earlier in past:
        print(f"[night_rows] {earlier}, {song(earlier)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
