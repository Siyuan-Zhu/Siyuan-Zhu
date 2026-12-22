#!/usr/bin/env python3
"""The night's music on GitHub, after the edition and before its page is built (site_publish.yml). One line for each step; never a title or a text.

  night_music.py due       is there a choice to make for today's edition? Sets due and date for the workflow's next steps
  night_music.py list      renews the list of titles when it is a week old (free): the choice refuses a list of more than 14 days
  night_music.py choose    the measured choice and its panel for that night (scripts/replay_by_measure.py), within MUSIC_MONTH_USD

due says no when today's edition is not on main, from 22:00 New York time, and when the night has paid for a choice: each night pays once, however
often the workflow starts. MUSIC_MONTH_USD is the owner's amount for the nights of one month, limits.MONTH_USD at most; the tests of the music have a
purse of their own. No night holds more than limits.NIGHT_USD. A run warns when the month's money will not last at the pace of its nights so far.
With MUSIC_VOTE on, a piece needs four in five of the panel's readers or the night has no music (src/sound/panel.py), and a run says when the panel
left more than one night in five without a piece.
Exit 0 done or nothing to do, 1 stopped (the money or the month), 2 a missing setting, 3 a fault.
"""
from __future__ import annotations

import calendar
import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import replay_by_measure  # noqa: E402
from src.sound import limits, roles  # noqa: E402

NEW_YORK = ZoneInfo("America/New_York")
LAST_HOUR = 22          # as music_run.yml: it shares the edition's queue and must be done before the next one
LINE = "[night-music] "
QUIET_SHARE = 5         # more than one night in this many without a piece by the vote is too quiet


def newest_edition(root: Path = ROOT) -> str | None:
    try:
        return max(entry["date"] for entry in json.loads((root / "data/pulse_feed.json").read_text("utf-8"))["entries"])
    except Exception:
        return None


def tell(**values: str) -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as out:
            out.writelines(f"{name}={value}\n" for name, value in values.items())


def due(now: datetime.datetime, store_of=replay_by_measure._firestore, root: Path = ROOT) -> int:
    today = now.astimezone(NEW_YORK)
    day, why = today.date().isoformat(), None
    if today.hour >= LAST_HOUR:
        why = "it is too late in the day"
    elif newest_edition(root) != day:
        why = "today's edition is not on main"
    else:
        store = store_of()
        record = replay_by_measure.night_record(store, day)
        if (store.load_run_record(f"site_publish:{day}") or {}).get("result") in ("green", "recovered"):
            why = "the page of the night is up already"
        elif record and replay_by_measure._final(record):
            why = "the night has its choice"
        elif replay_by_measure._asked(record):
            why = "a choice was started and did not end: a person looks"
    print(LINE + f"{day} " + (f"nothing to choose: {why}" if why else "due"))
    tell(due="false" if why else "true", date=day)
    return 0


def renew(now: datetime.datetime, store_of=replay_by_measure._firestore, rebuild=None) -> int:
    """A list that could not be renewed leaves the old one in force: the choice itself says when that is too old."""
    if rebuild is None:
        from scripts.build_music_catalogue import rebuild_if_old as rebuild
    word = rebuild(store_of(), now.astimezone(NEW_YORK).date())
    print(LINE + f"list of titles: {word if re.fullmatch(r'[a-z_]{1,30}', str(word)) else 'other'}")
    return 0


def month_warning(costs: list[Decimal], month: Decimal, day: str) -> str | None:
    """What a run says when the month's money will not last until the month's last night, at the average of its paid nights so far."""
    paid = [cost for cost in costs if cost > 0]
    left, still = month - sum(paid), calendar.monthrange(int(day[:4]), int(day[5:7]))[1] - int(day[8:])
    if not still:
        return None
    if left < roles.NIGHT_USD:   # what a choice must have before it starts
        return "the month's money for music is used up: no music until the next month, or until the owner raises the amount"
    if not paid:
        return None
    lasts = int((left - roles.NIGHT_USD) / (sum(paid) / len(paid))) + 1
    return f"the month's money for music lasts for about {lasts} more nights, and {still} are still to come" if lasts < still else None


def choose(day: str, cap_text: str, now: datetime.datetime, store_of=replay_by_measure._firestore, run=replay_by_measure.main, vote: bool = False) -> int:
    try:
        month = replay_by_measure._cap(cap_text, limits.MONTH_USD)
    except replay_by_measure.old.Refused:
        print(LINE + "MUSIC_MONTH_USD is not an amount that the code allows: nothing chosen")
        return 2
    store = store_of()
    if replay_by_measure._dead(store.load_run_record(replay_by_measure.LOCK_ID), now):   # its run was killed; it would stop every later night
        store.delete_run_record(replay_by_measure.LOCK_ID)
        print(LINE + "took away the lock of a run that was killed")
    code = run(["run", "--month-usd", str(month), *(["--vote"] if vote else []), day])
    try:
        if warning := month_warning(replay_by_measure.month_costs(store, day), month, day):
            print("::warning::" + warning)
    except Exception as fault:   # the choice is made and stored: what is only said about it must not fail the job
        print(LINE + f"the month's money not counted: {type(fault).__name__}")
    if vote:
        try:
            quiet, voted = replay_by_measure.quiet_share(store)
        except Exception as fault:
            print(LINE + f"quiet nights not counted: {type(fault).__name__}")
            return code
        if voted >= QUIET_SHARE and quiet * QUIET_SHARE > voted:
            print(f"::warning::the vote and the panel left {quiet} of the last {voted} nights without a piece, more than one in {QUIET_SHARE}")
    return code


def main(argv: list[str], now: datetime.datetime | None = None) -> int:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    tasks = {"due": lambda: due(now), "list": lambda: renew(now), "choose": lambda: choose(os.environ["NIGHT"], os.environ.get("MUSIC_MONTH_USD", ""), now,
                                                                                           vote=os.environ.get("MUSIC_VOTE") == "on")}
    if len(argv) != 1 or argv[0] not in tasks:
        print(LINE + "one word: due, list or choose")
        return 2
    try:
        return tasks[argv[0]]()
    except Exception as fault:   # the class only: its text may hold what must not be in a public log
        print(LINE + f"failed: {type(fault).__name__}")
        return 3


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
