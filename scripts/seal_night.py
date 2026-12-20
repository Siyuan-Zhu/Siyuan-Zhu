#!/usr/bin/env python3
"""Seal one night for later use as a holdout: python scripts/seal_night.py DATE [--commit SHA].

Run after the edition is on main, from the repo root, with the store env. It writes one write-once seal in the private
store (src/zeitgeist/holdout.py) and prints one word: sealed, exists or no_posts. It exits 0 for each of them.
A group made only of Instagram posts names none (expected 0, found 0) and gives no_posts.
When the group names more posts than the intake rows gave, nothing is sealed: it writes a counts-only record, prints
"[seal_night] intake_missing expected=N found=M" and exits 3.
When a seal exists whose posts_sha256 or edition_run_id differ from tonight's, it keeps the seal, prints "exists_differs" and exits 4.
It prints numbers only: on any error it prints "failed " and the error's class to stderr and exits 1, never a text from the store.
Only "no new edition", or a group of Instagram posts alone, counts as no_posts: an archive that cannot be read fails, so a passing fault never drops the night.
--commit gives the commit that published the edition; without it, the newest commit that touched the feed is used,
but only for today (New York): a date before today needs --commit, so a later commit is never named.
A date that is not YYYY-MM-DD, or a commit that is not a hex sha, exits 2.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, Callable, List, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import choose_music
from src.sound import choice
from src.zeitgeist import holdout


EXIT_INTAKE_MISSING = 3
EXIT_EXISTS_DIFFERS = 4


class StoreNotConfigured(RuntimeError):
    """The store env does not name the private store: a seal written anywhere else would be lost."""


def build_store() -> Any:
    from src.state_store import get_state_store

    if os.environ.get("STATE_STORE_BACKEND", "").strip().lower() != "firestore":
        raise StoreNotConfigured()
    return get_state_store(repo_root=ROOT)


def today_new_york(now: Optional[datetime] = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/New_York")).date().isoformat()


def git_commit(root: Path) -> str:
    """The newest commit that touched the published feed, or "none"."""
    out = subprocess.run(["git", "log", "-1", "--format=%H", "--", "data/pulse_feed.json"], cwd=root,
                         capture_output=True, text=True, check=True).stdout.strip()
    return out or "none"


def seal(day: str, commit: Optional[str] = None, report: Callable[[str], None] = lambda line: None) -> str:
    store = build_store()
    try:
        edition = choose_music.read_edition(store, day)
    except choice.Stop as stop:
        if stop.reason != "no_new_edition":
            raise
        edition = None
    if (gap := holdout.intake_gap(edition)) is not None:
        # Decided before any git lookup, and the line comes before the record is written: a bad commit, a clone
        # without feed history or a store that fails still leaves the reason.
        report(f"[seal_night] intake_missing expected={gap[0]} found={gap[1]}")
        holdout.record_intake_missing(store, day, edition, gap)
        return "intake_missing"
    made_by = commit or git_commit(ROOT)
    if made_by == "none":
        raise LookupError("no edition commit")
    return holdout.seal_night(store, day, edition=edition, edition_commit=made_by,
                              method_sha256=holdout.method_sha256_at(ROOT, made_by), now=lambda: datetime.now(timezone.utc))


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        commit = None
        if len(args) == 3 and args[1] == "--commit" and re.fullmatch(r"[0-9a-f]{7,40}", args[2]):
            commit, args = args[2], args[:1]
        if len(args) != 1 or len(args[0]) != 10:
            raise ValueError
        day = datetime.strptime(args[0], "%Y-%m-%d").date().isoformat()
    except ValueError:
        print("usage: seal_night.py YYYY-MM-DD [--commit SHA]", file=sys.stderr)
        return 2
    if commit is None and day < today_new_york():
        # The newest feed commit is later than a past night: it would name a method that did not make that edition.
        print("a past date needs --commit SHA", file=sys.stderr)
        return 2
    logging.disable(logging.CRITICAL)
    out = sys.stdout

    def report(line: str) -> None:
        print(line, file=out, flush=True)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            word = seal(day, commit, report)
    except Exception as error:
        print("failed " + type(error).__name__, file=sys.stderr)
        return 1
    finally:
        logging.disable(logging.NOTSET)
    if word == "intake_missing":
        return EXIT_INTAKE_MISSING
    print(word)
    return EXIT_EXISTS_DIFFERS if word == "exists_differs" else 0


if __name__ == "__main__":
    raise SystemExit(main())
