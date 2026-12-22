#!/usr/bin/env python3
"""Answer the take-downs of music on the public branch: the step with a way in of its own.

It needs no switch, no model key and no music service, so a take-down works while the night's music or the listening pages are
switched off. It prints one line and exits 0 when the branch is right, or 1 with a fixed word for what is wrong. It never says
that a take-down is done: the pages on the site are asked by the take-down tool.

An entry that nobody can read stops all new music until a person mends it, so the owner gets one private notice of it, and another
one when the list itself could not be trusted on three evenings.

--first-count stores the number of take-downs for the first time, on purpose. Without that number the list is not trusted.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, List, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.sound import parts, withdrawn
from src.sound.public_state import Report, make_right
from src.zeitgeist import owner_alert
from src.zeitgeist.own_group import run_with_budget

# Which entries the owner was told of. It has a run_id that is no take-down's, so the list of take-downs passes it by.
TOLD_ID = TOLD_KIND = "take_down_notice"
NOTICE_SECONDS = 30.0
# The evenings on which the list could not be trusted, since the last good reading. It is made at the first good one, because before
# the first count no evening is good.
LIST_ID = LIST_KIND = "take_down_list_notice"
UNTRUSTED = {"take_downs_unread", "take_downs_not_counted", "take_downs_missing"}
TELL_AFTER_EVENINGS = 3  # the store may give a short answer for once


def open_store() -> Any:
    """The shared private store, or None: another store does not hold the take-downs."""
    from src.state_store import FirestoreStateStore, get_state_store

    store = get_state_store(repo_root=ROOT)
    return store if isinstance(store, FirestoreStateStore) else None


def tell_owner(store: Any, report: Report) -> None:
    """One private notice of the entries that stop all new music and that the owner was not told of yet.

    An entry is marked as tried before the notice goes out and as told after it, so a start that is cut between the two is followed
    by one more try, and a notice may come twice. None comes when that second try is cut too, or while the store keeps no mark. An
    entry that was mended loses its mark. The marks are no names, because a person may have written anything into one."""
    if not report.stopped_by and report.trouble:
        return  # the list may not have been read, so nobody knows whether an entry was mended
    now = {hashlib.sha256(name.encode()).hexdigest() for name in report.stopped_by}
    held = store.load_run_record(TOLD_ID) or {}
    if withdrawn.UNNAMED in report.stopped_by and held.get("told"):
        return  # it may be one that was told, whose name the store did not give this time; a new one is told when the others are mended
    told, tried = (now & set(held.get(word, ())) for word in ("told", "tried"))
    new = now - told

    def keep(told: set[str], tried: set[str]) -> None:
        store.save_run_record(TOLD_ID, {"run_id": TOLD_ID, "kind": TOLD_KIND, "told": sorted(told), "tried": sorted(tried)})

    if new:
        keep(told | tried, new - tried)
        sent = owner_alert.notify(stage="music", code="take-down-unread")
        keep(now if sent else told, set() if sent else new)
    elif held and not now:
        store.delete_run_record(TOLD_ID)
    elif held and told != set(held.get("told", ())):
        keep(told, set())


def tell_owner_of_the_list(store: Any, report: Report, evening: str) -> None:
    """One private notice when the list could not be trusted on three evenings without a good reading between them. It is marked
    before and after as in tell_owner(). While the store does not answer at all no evening can be marked, so this says nothing then;
    the edition's own alarm does."""
    untrusted = bool(report.trouble & UNTRUSTED)
    if not untrusted and report.trouble and not report.stopped_by:
        return  # the list may not have been read
    held = store.load_run_record(LIST_ID)

    def keep(evenings: list[str], notice: str) -> None:
        if (evenings, notice) != ((held or {}).get("evenings"), (held or {}).get("notice")):
            store.save_run_record(LIST_ID, {"run_id": LIST_ID, "kind": LIST_KIND, "evenings": evenings, "notice": notice})

    if not untrusted:
        return keep([], "")
    if held is None:
        return
    evenings = sorted({*held["evenings"], evening})[-TELL_AFTER_EVENINGS:]
    if len(evenings) < TELL_AFTER_EVENINGS or held["notice"] == "told":
        return keep(evenings, held["notice"])
    before = "told" if held["notice"] == "tried" else "tried"
    keep(evenings, before)
    after = "told" if owner_alert.notify(stage="music", code="take-down-list-untrusted") else "tried"
    if after != before:
        store.save_run_record(LIST_ID, {"run_id": LIST_ID, "kind": LIST_KIND, "evenings": evenings, "notice": after})


def tell(store: Any, report: Report) -> None:
    try:
        tell_owner(store, report)
    finally:  # a mark of the one that cannot be read does not silence the other
        tell_owner_of_the_list(store, report, datetime.now(ZoneInfo("America/New_York")).date().isoformat())


def answer(first_count: bool) -> tuple[str, int]:
    store = open_store()
    if store is None:
        report = Report(trouble={"wrong_store"})
    elif first_count:
        number = withdrawn.first_count(store)
        return ("take_downs=counted_before", 1) if number is None else (f"take_downs=counted count={number}", 0)
    else:
        report = make_right(ROOT, store, clean=lambda taken: parts.clean(
            parts.FirestoreStore(store, parts.COLLECTION), store, taken, datetime.now(timezone.utc).date()))
        run_with_budget(lambda: tell(store, report), NOTICE_SECONDS, name="notice")  # its trouble changes nothing here
    return report.line(), int(bool(report.trouble))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--first-count", action="store_true", help="store the number of take-downs for the first time")
    options = parser.parse_args(argv)
    # What the store or git say may be private, so nothing but the one line is shown.
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            line, code = answer(options.first_count)
    except withdrawn.Unsure as stop:
        line, code = Report(trouble={stop.reason}).line(), 1
    except (Exception, SystemExit):
        line, code = Report(trouble={"error"}).line(), 1
    finally:
        logging.disable(logging.NOTSET)
    print(line, flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
