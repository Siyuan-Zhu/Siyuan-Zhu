#!/usr/bin/env python3
"""The night's page goes up on a GitHub runner after the edition, once data/page_choice/DATE.json names it (see src/site_publish/nightly.py).

  site_publish.py                      the night of today (ET): canary on the hidden address, the front only if SITE_FRONT is on
  site_publish.py --rehearse           main's newest edition up to the local walk; no bucket, no upload
  site_publish.py --first-copy         the site that is up into the empty bucket, read from the host; no upload
  site_publish.py --rollback [DATE]    a kept night up again (default: the night before the one that is up); --force skips the proof of what is up
  site_publish.py --again DATE         the night that is up, its page made again after a repair; the page that was up is the way back
  site_publish.py --after-stop         after a killed run: the night that was up goes back up

SITE_PUBLISH off (the default) prints "site publish: off" and does nothing but a rehearsal or the first copy. The kept nights live in the private
bucket SITE_KEPT_BUCKET; the night's row is printed with the hidden path masked. Exit 0 green or nothing to do, 1 red, 2 a wrong word.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.site_publish import nightly  # noqa: E402
from src.site_publish.shared_lock import Held  # noqa: E402

nightly_night, nightly_rollback, nightly_recover, nightly_first = nightly.night, nightly.rollback, nightly.recover, nightly.first
WORK = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "site-publish"
LOCKED = 185 * 60   # seconds: longer than the job may live (site_publish.yml), so a run that hangs has ended before its lock has
GOOD = ("green", "recovered", "waiting", "already_done", "walked", "rolled_back", "nothing_to_recover", "held")


def today() -> str:
    from zoneinfo import ZoneInfo
    return dt.datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def make_world():
    from src.site_publish.runner import RunnerWorld
    return RunnerWorld()


def make_bucket():
    from src.site_publish.runner import Bucket
    where = os.environ.get("SITE_KEPT_BUCKET", "").strip()
    if not where.startswith("gs://"):
        raise nightly.Red("SITE_KEPT_BUCKET is not set")
    return Bucket(where)


def make_lock():
    """The one lock of all runs, on GitHub or elsewhere, under a name that every step of this run has."""
    from src.site_publish.runner import access_token
    from src.site_publish.shared_lock import SharedLock
    holder = f"github {os.environ.get('GITHUB_RUN_ID', os.getpid())} {os.environ.get('GITHUB_RUN_ATTEMPT', 1)}"
    return SharedLock(make_bucket().name, holder, LOCKED, access_token, over=stopped_in_google)


def taken_over() -> bool:
    """Whether GitHub has this night to itself and every job in Google has stopped (scripts/night_turn.py). Not in a run that is repeated on a later day."""
    return os.environ.get("NIGHT_TAKEN", "").strip() == today()


def stopped_in_google(holder: str) -> bool:
    """Whether this holder of the lock is one of tonight's jobs in Google and GitHub has the night. Such a job has its start in UTC as its number."""
    from zoneinfo import ZoneInfo
    began = re.fullmatch(r"github (\d{14}) 1", holder)
    return began is not None and taken_over() and dt.datetime.strptime(began[1] + "+0000", "%Y%m%d%H%M%S%z").astimezone(ZoneInfo("America/New_York")).date().isoformat() == today()


def _store_write(key: str, record: dict) -> None:
    """Through the shared writer, which puts the record's own name in it; a write that fails is said by the caller."""
    from src.state_store import get_state_store
    from src.zeitgeist.run_record import write_run_record
    if not write_run_record(get_state_store(repo_root=ROOT), key, record):
        raise OSError("the store did not take the record")


def save_alert(day: str, text: str) -> None:
    """The alert of the night in the private store, for the morning check (the failed run is the other signal)."""
    _store_write(f"site_alert:{day}", {"kind": "site_alert", "date": day, "text": text})


def save_night(day: str, row: dict) -> None:
    """One run record a night in the private store: the last try's row, masked."""
    _store_write(f"site_publish:{day}", {"kind": "site_publish", "date": day, **json.loads(masked(row))})


def masked(value) -> str:
    text = json.dumps(value, default=str, sort_keys=True)
    hidden = os.environ.get("SITE_HIDDEN_PATH", "").strip()
    return text.replace(hidden, "***") if hidden else text


DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
ACTIONS = {"": [], "tonight": [], "rehearsal": ["--rehearse"], "first copy": ["--first-copy"], "rollback": ["--rollback"], "rollback by force": ["--rollback", "--force"]}
WHILE_OFF = (["--rehearse"], ["--first-copy"])


def words_from_inputs(env) -> list[str] | None:
    """The workflow's inputs (WANT_ACTION, WANT_DATE) as this script's own words; None for any other value. Read here, never by the shell,
    so no input is ever shell text."""
    day, words = env.get("WANT_DATE", "").strip(), ACTIONS.get(env.get("WANT_ACTION", "").strip())
    if words is None or day and not DATE.fullmatch(day):
        return None
    if day and env.get("WANT_ACTION", "").strip() == "tonight":
        words = ["--again"]
    return [*words, day] if day else words


def newest_edition() -> str:
    return max(entry["date"] for entry in json.loads((ROOT / "data/pulse_feed.json").read_text("utf-8"))["entries"])


def main(argv: list[str]) -> int:
    if argv == ["--inputs"]:
        argv = words_from_inputs(os.environ)
        if argv is None:
            print("red: an action that the workflow does not have, or a date that is not YYYY-MM-DD")
            return 2
    flags, words = [a for a in argv if a.startswith("--")], [a for a in argv if not a.startswith("--")]
    rehearse, back, after, copy, again = (flag in flags for flag in ("--rehearse", "--rollback", "--after-stop", "--first-copy", "--again"))
    if flags not in (*ACTIONS.values(), ["--after-stop"], ["--again"]) or again and not words or words and (not (back or again) or len(words) > 1 or not DATE.fullmatch(words[0])):
        print("red: one of --rehearse, --first-copy, --rollback [--force] [DATE], --again DATE, --after-stop, or nothing")
        return 2
    if os.environ.get("SITE_PUBLISH", "").strip().lower() != "on" and flags not in WHILE_OFF:
        print("site publish: off")
        return 0
    day = words[0] if words else None
    by_hand = os.environ.get("WANT_ACTION", "").strip() == "tonight"   # chosen in the workflow's form; the edition's start leaves it empty
    kept, alerts = WORK / "kept", WORK / "kept" / "alerts"
    world = bucket = lock = None
    pulled = refused = False
    row: dict = {"result": "red", "why": "unexpected", "steps": []}
    try:
        world = make_world()
        bucket = None if rehearse else make_bucket()
        if bucket is not None:
            lock = make_lock()
            lock.take()   # before the first read: at its end a run deletes in the bucket what it did not have
            for old in kept.iterdir() if kept.exists() else ():   # the bucket is the truth; the work of a killed run (dot names) says what it put up
                if not old.name.startswith("."):
                    shutil.rmtree(old) if old.is_dir() else old.unlink()
            bucket.pull(kept)
            pulled = True          # only a whole pull may ever be pushed back: the push deletes what the folder lacks
            nightly.ON_WRITE = bucket.push
        if after:
            row = nightly_recover(world, kept, alerts, today())
        elif copy:
            row = nightly_first(world, kept)
        elif back:
            row = nightly_rollback(world, kept, alerts, day, force="--force" in flags)
        elif taken_over() and (row := nightly_recover(world, kept, alerts, today()))["result"] != "nothing_to_recover":
            after = True   # a job in Google broke off in the middle of an upload: the page that was up is back, and a person looks
        else:
            # waiting until 07:13 if the edition is not on main yet: a later catch-up edition starts this again
            row = nightly_night(world, kept, day or (newest_edition() if rehearse else today()), alerts, upload=not rehearse, **({"again": True} if again else {"by_hand": True} if by_hand else {}))
    except Exception as stop:
        refused = isinstance(stop, Held)
        row = {"result": "red", "why": str(stop) if isinstance(stop, nightly.Red) else f"unexpected {type(stop).__name__}", "steps": []}
    finally:
        nightly.ON_WRITE = None
        if world is not None and hasattr(world, "close"):
            world.close()
        if bucket is not None and pulled:
            try:
                bucket.push(kept)
            except Exception as lost:
                row = {**row, "result": "red", "kept": f"not saved: {type(lost).__name__}"}
        if lock is not None:
            lock.release()
    print(masked(row))
    night = day or today()
    if not (rehearse or copy or refused) and row.get("result") not in ("already_done", "nothing_to_recover"):
        try:   # one record a night; a rollback, a recovery or a night made again gets its own record and never replaces the night's
            save_night(night if not (back or after or again) else f"{night}:{'rollback' if back else 'recover' if after else 'again'}:{dt.datetime.now(dt.timezone.utc):%H%M%S}", row)
        except Exception:
            print("the night's record could not be saved in the store")
    if row.get("result") not in GOOD:
        print(f"::error::{masked(row.get('why', 'no reason given'))}")
        if not (rehearse or copy):
            try:
                save_alert(night, masked(row.get("why", "")))
            except Exception:
                print("the alert could not be saved in the store")
        return 1
    if row.get("taken_down"):   # nothing else went wrong; the run fails so that GitHub tells the owner
        print("::error::a night or a piece that was taken down is still on the site, or nobody can say whether one is")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
