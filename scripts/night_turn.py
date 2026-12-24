#!/usr/bin/env python3
"""Whose night is it? Music, page and link can be made in Google Cloud or by GitHub's own page job. Both keep to two records in the private store.

  night_parts:DAY   Google's sign of life: the part at work and the time, renewed every minute
  night_taken:DAY   the night is GitHub's. It is never taken back

Both write first and look afterwards. Google gives its sign, then looks for "taken", and stops when it is there. GitHub writes "taken" only when the last sign
is DEAD seconds old, then looks for a new one. If a sign came in that moment, it waits until that part has stopped. So never both, and never neither.
A part that couldn't give a sign, or couldn't look, for QUIET seconds stops by itself, before GitHub calls it dead.

  night_turn.py asked   for GitHub's page job: sets on=true when START_PARTS is on (scripts/cloud_night.py). Needs no package. While it is off, nothing else here runs
  night_turn.py look    sets google=at_work when the page job has nothing to do, and taken to the night's date when the night is GitHub's

Before the edition is out there is nothing to take: GitHub's page job would write its note, find no edition, and Google's parts would then refuse the night.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import threading
import time
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EVERY, QUIET, DEAD = 60, 10 * 60, 15 * 60   # seconds
STOPPED = QUIET + 60   # after so long every part that saw "taken", or could ask nobody, has stopped
NAP = 5
HANDING_OVER = 5 * 60   # an edition can be on main a few minutes before its job gives the first sign
NEW_YORK = ZoneInfo("America/New_York")
AT_WORK, ALONE = {"google": "at_work", "taken": ""}, {"google": "", "taken": ""}


class NoAnswer(Exception):
    """The store doesn't say."""


def day_of(now: datetime) -> str:
    return str(now.astimezone(NEW_YORK).date())


def insist(ask, seconds: float, clock, nap):
    """Asks the store until it answers, for so many seconds at most."""
    ends = clock() + seconds
    while True:
        try:
            return ask()
        except Exception:
            if clock() + NAP >= ends:
                raise NoAnswer from None
            nap(NAP)


def store_of(switches: dict[str, str]):
    """The private store as the night's steps open it, for a program that has the repository variables and not their names in its own settings."""
    from scripts.cloud_night import PROJECT
    from src.state_store import FirestoreStateStore
    return FirestoreStateStore(canonical_only=True, project_id=PROJECT, database_id=switches.get("FIRESTORE_DATABASE_ID") or "(default)",
                               collection_prefix=switches.get("FIRESTORE_COLLECTION_PREFIX", ""))


class Google:
    """A part's own side."""

    def __init__(self, store, day: str, part: str, clock=time.time, nap=time.sleep):
        self.store, self.day, self.part, self.clock, self.nap = store, day, part, clock, nap
        self.signed = self.free = None   # the last sign, and the last time that the night wasn't taken
        self.stopped, self.over = threading.Event(), threading.Event()

    def sign(self) -> None:
        at = self.clock()
        name = f"night_parts:{self.day}"
        self.store.save_run_record(name, {"run_id": name, "kind": "night_parts", "date": self.day, "part": self.part, "at": at})
        self.signed = at

    def look(self) -> None:
        asked = self.clock()
        if self.store.load_run_record(f"night_taken:{self.day}") is None:
            self.free = asked
        else:
            self.stopped.set()

    def begin(self) -> bool:
        """Whether this part may start. Not when it can't give a sign: GitHub would call it dead."""
        try:
            insist(self.sign, EVERY, self.clock, self.nap)
            insist(self.look, EVERY, self.clock, self.nap)
        except NoAnswer:
            return False
        return not self.lost()

    def beat(self) -> None:
        for ask in (self.sign, self.look):
            try:
                ask()
            except Exception:
                pass   # lost() counts from the last answer

    def lost(self) -> bool:
        """Whether this part has to stop. Asked by the one who runs the step, so a question that hangs can't hide it."""
        return self.stopped.is_set() or None in (self.signed, self.free) or self.clock() - min(self.signed, self.free) >= QUIET

    def keep_on(self) -> None:
        def work():
            while not self.over.wait(EVERY) and not self.lost():
                self.beat()
        threading.Thread(target=work, daemon=True).start()

    def end(self) -> None:
        """No more signs from this part. The next one has DEAD seconds to give its own."""
        self.over.set()


def look(store, day: str, clock=time.time, nap=time.sleep, patience: float = STOPPED) -> dict[str, str]:
    """GitHub's side. A store that doesn't answer is asked until every part in Google that can't reach it either has stopped: patience, in seconds."""
    note = f"night_taken:{day}"

    def ask(question):
        return insist(question, patience, clock, nap)

    def sign():
        return ask(lambda: store.load_run_record(f"night_parts:{day}"))

    def alive() -> bool:
        found = sign()
        return bool(found) and clock() - float(found["at"]) < DEAD

    try:
        page = ask(lambda: store.load_run_record(f"site_publish:{day}")) or {}
        if page.get("result") in ("green", "recovered", "blocked") or page.get("uploaded"):
            return AT_WORK   # the page is up, or an upload ended badly and a person looks first
        if ask(lambda: store.load_run_record(note)) is None:
            if sign() is None:
                nap(HANDING_OVER)
            if alive():
                return AT_WORK
            ask(lambda: store.create_run_record(note, {"run_id": note, "kind": "night_taken", "date": day, "at": clock()}))
        if alive():
            nap(STOPPED)
        return {"google": "", "taken": day}
    except NoAnswer:
        print("[night_turn] the store doesn't answer")
        return ALONE


def edition_out(day: str) -> bool:
    feed = json.loads((ROOT / "data/pulse_feed.json").read_text("utf-8"))
    return any(entry.get("date") == day for entry in feed.get("entries", []))


def tell(**values: str) -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as out:
            out.writelines(f"{name}={value}\n" for name, value in values.items())


def from_settings():
    from src.state_store import get_state_store
    return get_state_store(repo_root=ROOT)


def main(argv: list[str], now: datetime | None = None, opened=from_settings) -> int:
    if argv == ["asked"]:
        # the setting itself, whatever stands behind it in its line
        lines = (ROOT / "scripts/cloud_night.py").read_text("utf-8").splitlines()
        tell(on="true" if any(line.split("#")[0].strip() == "START_PARTS = True" for line in lines) else "")
        return 0
    if argv != ["look"]:
        print("[night_turn] refused: asked or look")
        return 2
    now = now or datetime.now(timezone.utc)
    store = None
    if edition_out(day := day_of(now)):
        # a start by GitHub's own clock does nothing without an answer, so it needn't hold the queue for long
        said = look(store := opened(), day, **({"patience": 60} if os.environ.get("GITHUB_EVENT_NAME") == "schedule" else {}))
        print("[night_turn] " + ("nothing to make: Google is at work, or the page has had its upload" if said["google"] else "the night is GitHub's" if said["taken"] else "nobody could be asked"))
    else:
        from src.site_publish.nightly import LAST_TRY   # after it the page job itself says that there is no edition
        said = AT_WORK if now.astimezone(NEW_YORK).time() < LAST_TRY else ALONE
        print("[night_turn] no edition on main yet")
    tell(**said)
    if store is not None:   # after the answer, so that nothing here can hold it up
        from scripts import night_rows
        night_rows.show(store, day, now.timestamp())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
