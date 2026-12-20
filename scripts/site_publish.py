#!/usr/bin/env python3
"""The night's page goes up by itself, on a GitHub runner after the edition (see src/site_publish/nightly.py).

  site_publish.py                      the night of today (ET): canary on the hidden address, the front only if SITE_FRONT is on
  site_publish.py --rehearse [DATE]    everything up to the local walk; no bucket, no upload
  site_publish.py --rollback [DATE]    a kept night up again (default: the night before the one that is up)

SITE_PUBLISH off (the default) prints "site publish: off" and does nothing. The kept nights live in the private bucket
SITE_KEPT_BUCKET; the night's row is printed with the hidden path masked. Exit 0 green or nothing to do, 1 red, 2 a wrong word.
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

nightly_night, nightly_rollback, nightly_recover = nightly.night, nightly.rollback, nightly.recover
WORK = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "site-publish"
GOOD = ("green", "recovered", "waiting", "already_done", "walked", "rolled_back", "nothing_to_recover")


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


def words_from_inputs(env, after_stop: bool = False) -> list[str] | None:
    """The workflow's inputs (WANT_DATE, WANT_REHEARSE, WANT_ROLLBACK) as this script's own words; None for any other value.
    Read here, never by the shell, so no input is ever shell text."""
    day, back = env.get("WANT_DATE", "").strip(), env.get("WANT_ROLLBACK", "").strip()
    if (day and not DATE.fullmatch(day)) or back not in ("", "rollback", "rollback-force"):
        return None
    words = [day] if day else []
    if after_stop:
        return ["--after-stop", *words]
    if back:
        return ["--rollback", *(["--force"] if back == "rollback-force" else []), *words]
    return ["--rehearse", *words] if env.get("WANT_REHEARSE", "").strip() == "true" else words


def main(argv: list[str]) -> int:
    if os.environ.get("SITE_PUBLISH", "").strip().lower() != "on":
        print("site publish: off")
        return 0
    if argv[:1] == ["--inputs"]:
        if argv[1:] not in ([], ["--after-stop"]):
            print("red: --inputs takes only --after-stop")
            return 2
        argv = words_from_inputs(os.environ, after_stop=argv[1:] == ["--after-stop"])
        if argv is None:
            print("red: the date is not YYYY-MM-DD, or rollback is not empty, rollback or rollback-force")
            return 2
    words = [a for a in argv if not a.startswith("--")]
    flags = [a for a in argv if a.startswith("--")]
    if len(words) > 1 or any(f not in ("--rehearse", "--rollback", "--force", "--after-stop") for f in flags) or ("--force" in flags and "--rollback" not in flags):
        print("red: one date at most, and only --rehearse, --rollback or --rollback --force")
        return 2
    try:
        day = dt.date.fromisoformat(words[0]).isoformat() if words else None
        if words and len(words[0]) != 10:
            raise ValueError
    except ValueError:
        print("red: not a date")
        return 2
    rehearse, back, after = "--rehearse" in argv, "--rollback" in argv, "--after-stop" in argv
    if day and day != today() and not (rehearse or back):
        print("red: only tonight's night goes up; another date only with --rehearse")
        return 2
    kept, alerts = WORK / "kept", WORK / "kept" / "alerts"
    world = bucket = None
    pulled = False
    row: dict = {"result": "red", "why": "unexpected", "steps": []}
    try:
        world = make_world()
        bucket = None if rehearse else make_bucket()
        if bucket is not None:
            shutil.rmtree(kept, ignore_errors=True)
            bucket.pull(kept)
            pulled = True          # only a whole pull may ever be pushed back: the push deletes what the folder lacks
            nightly.ON_WRITE = bucket.push
        if after:
            row = nightly_recover(world, kept, alerts, day or today())
        elif back:
            row = nightly_rollback(world, kept, alerts, day, force="--force" in flags)
        else:
            # waiting until 07:13 if the edition is not on main yet: a later catch-up edition starts this again
            row = nightly_night(world, kept, day or today(), alerts, upload=not rehearse)
    except Exception as stop:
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
    print(masked(row))
    night = day or today()
    if not rehearse and row.get("result") not in ("already_done", "nothing_to_recover"):
        try:   # one record a night; a rollback or a recovery gets its own record and never replaces the night's
            save_night(night if not (back or after) else f"{night}:{'rollback' if back else 'recover'}:{dt.datetime.now(dt.timezone.utc):%H%M%S}", row)
        except Exception:
            print("the night's record could not be saved in the store")
    if row.get("result") not in GOOD:
        if not rehearse:
            try:
                save_alert(night, masked(row.get("why", "")))
            except Exception:
                print("the alert could not be saved in the store")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
