#!/usr/bin/env python3
"""Whose night is it? Music, page and link can be made in Google Cloud or by GitHub's own page job. Both keep to two records in the private store.

  night_parts:DAY   Google's sign of life: the part at work and the time, renewed every minute
  night_taken:DAY   the night is GitHub's. It is never taken back

Both write first and look afterwards. Google gives its sign, then looks for "taken", and stops when it is there. GitHub writes "taken" only when the last sign
is DEAD seconds old, then looks for a new one. If a sign came in that moment, it waits until that part has stopped. So never both, and never neither.
A part that couldn't give a sign, or couldn't look, for QUIET seconds stops by itself, before GitHub calls it dead.

  night_turn.py asked   for GitHub's page job. While START_PARTS is off (scripts/cloud_night.py) it sets make=yes, except after a start of GitHub's own timer
                        that made no edition; with it on it sets on=true, and look decides. Needs no package
  night_turn.py look    sets make=yes and taken to the night's date only when it has written that the night is GitHub's. It fails, and nothing is made, when the
                        store doesn't answer, when the page ended badly, or when no edition came

Before the edition is out there is nothing to take: with a note written then, Google's parts would refuse the night.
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
FINE = ("green", "recovered")   # what a night's record says of a page that is up and was checked
GITHUB, GOOGLE, BADLY, NOBODY = "github", "google", "badly", "nobody"   # whose night it is, the page ended badly, nobody could be asked
SAID = {GITHUB: "the night is GitHub's", GOOGLE: "nothing to make: Google is at work, or the page is up",
        BADLY: "nothing is made: an upload did not end well, so a person looks first", NOBODY: "nothing is made: the store doesn't answer. The next look asks again"}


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


def look(store, day: str, clock=time.time, nap=time.sleep, patience: float = STOPPED) -> str:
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
        if page.get("result") in FINE:
            return GOOGLE
        if page.get("result") == "blocked" or page.get("uploaded"):
            return BADLY
        if ask(lambda: store.load_run_record(note)) is None:
            if sign() is None:
                nap(HANDING_OVER)
            if alive():
                return GOOGLE
            ask(lambda: store.create_run_record(note, {"run_id": note, "kind": "night_taken", "date": day, "at": clock()}))
        if alive():
            nap(STOPPED)
        return GITHUB
    except NoAnswer:
        return NOBODY


def editions() -> list[dict]:
    return json.loads((ROOT / "data/pulse_feed.json").read_text("utf-8")).get("entries", [])


def edition_out(day: str) -> bool:
    return any(entry.get("date") == day for entry in editions())


def made_nothing(event: str, began: str) -> bool:
    """Whether the run before this one was a start of GitHub's own timer that made no edition. Those come hours late, into a night that somebody else has made."""
    if event != "schedule":
        return False
    try:
        newest = max(datetime.fromisoformat(entry["published_at"].replace("Z", "+00:00")) for entry in editions())
        return newest < datetime.fromisoformat(began.replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError, AttributeError):
        print("[night_turn] nobody can say whether the timer's run made an edition, so the page is made as after any edition")
        return False


def tell(**values: str) -> None:
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as out:
            out.writelines(f"{name}={value}\n" for name, value in values.items())


def from_settings():
    from src.state_store import get_state_store
    return get_state_store(repo_root=ROOT)


def main(argv: list[str], now: datetime | None = None, opened=from_settings) -> int:
    event = os.environ.get("GITHUB_EVENT_NAME")
    if argv == ["asked"]:
        # the setting itself, whatever stands behind it in its line
        lines = (ROOT / "scripts/cloud_night.py").read_text("utf-8").splitlines()
        on = any(line.split("#")[0].strip() == "START_PARTS = True" for line in lines)
        make = not on and event != "schedule" and not made_nothing(os.environ.get("RUN_EVENT", ""), os.environ.get("RUN_STARTED_AT", ""))
        if not (on or make):
            print("[night_turn] nothing to make: this start brought no edition")
        tell(on="true" if on else "", make="yes" if make else "")
        return 0
    if argv != ["look"]:
        print("[night_turn] refused: asked or look")
        return 2
    now = now or datetime.now(timezone.utc)
    store = None
    if edition_out(day := day_of(now)):
        # a start by GitHub's own clock does nothing without an answer, so it needn't hold the queue for long
        whose = look(store := opened(), day, **({"patience": 60} if event == "schedule" else {}))
        print(f"[night_turn] {SAID[whose]}")
    else:
        from src.site_publish.nightly import LAST_TRY
        whose = GOOGLE if now.astimezone(NEW_YORK).time() < LAST_TRY else NOBODY
        print("[night_turn] no edition on main" + (" yet" if whose == GOOGLE else f" by {LAST_TRY:%H:%M}: nothing is made"))
    tell(make="yes" if whose == GITHUB else "", taken=day if whose == GITHUB else "")
    if store is not None:   # after the answer, so that nothing here can hold it up
        from scripts import night_rows
        night_rows.show(store, day, now.timestamp())
    return 1 if whose in (BADLY, NOBODY) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
