#!/usr/bin/env python3
"""Makes a rehearsal of the night possible at any hour: puts this checkout back to the night before and fills an empty store of its own.

Runs only in the engine's container (deploy/engine/start.py rehearse), where origin is a repository inside the container. The code stays the newest one;
only the files that the last edition wrote go back. The store gets what those files hold and, from the real records, the four private documents that a
night reads: the roster, the accounts, the realms and the director's calibration. They stay in the same private database. Prints counts, never contents.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

MANIFEST = "assets/pulse_manifest.json"
CODE = ("src/", "scripts/", "tests/", "tools/", "deploy/", ".github/")
NIGHT_USD = Decimal("0.60")   # kept free for each real night still to come this month, and for the rehearsal. One costs about 0.43
PREFIX = re.compile(r"staging_cloud_[0-9]{14}_\Z")


class Refused(Exception):
    """The rehearsal stops before anything is written."""


def git(root: Path, *words: str) -> str:
    return subprocess.run(["git", *words], cwd=root, check=True, capture_output=True, text=True, timeout=120).stdout


def shortage(ledger: dict, now: datetime) -> str | None:
    """Why a rehearsal could leave the real nights short, or None. It pays from the same month and from the same credits as they do."""
    from src.zeitgeist import automatic_spend as spend
    month_ends = datetime(now.year, now.month, monthrange(now.year, now.month)[1], tzinfo=timezone.utc) + timedelta(days=1)

    def nights_until(end: datetime) -> int:
        """The night that ends early on the day after `now`, and each later one that begins before `end`."""
        return sum(1 for day in range(1, 40) if (now + timedelta(days=day)).replace(hour=8, minute=0) < end)
    if spend.money(ledger["cash_ceiling_usd"]) - spend.cash_exposure(ledger) < NIGHT_USD * (1 + nights_until(month_ends)):
        return "the month has no room for it"
    for provider in ledger.get("credit_only_providers", []):
        account, by_run, used, open_charges = ledger["providers"][provider], {}, Decimal(0), Decimal(0)
        for record in ledger["reservations"].values():
            if record["provider"] == provider and not record.get("credit_excluded"):
                held, known = spend.money(record["max_gross_usd"]), spend._known(record)
                if run := record.get("execution_owner"):
                    by_run[run] = by_run.get(run, Decimal(0)) + held
                used += spend.money(record["actual_gross_usd"]) if known else held
                open_charges += Decimal(0) if known else held
        if provider == "apify" and open_charges:
            return "a charge of an earlier night is still open"   # it stops every night once the credit that it belongs to has ended
        left = min(spend.money(account["credit_baseline_usd"]) - used, spend.money(account["remaining_credit_usd"]) - open_charges)
        ends = min(month_ends, spend._time(account["allowance_expires_at"])) if provider == "apify" else month_ends
        if left < max(by_run.values(), default=Decimal(0)) * (1 + nights_until(ends)):   # measured by the dearest night in the record
            return f"the credit at {provider} could run out before the real nights are made"
    return None


def night_before(root: Path, today: date) -> int:
    """Puts back the files of every edition dated today or later, as one commit on top of main. Returns how many files went back."""
    newest = None
    for commit in git(root, "log", "--format=%H", "--", MANIFEST).split():
        if date.fromisoformat(json.loads(git(root, "show", f"{commit}:{MANIFEST}"))["date"]) < today:
            break
        newest = commit
    else:
        raise Refused("no edition before today is in the history")
    if newest is None:
        return 0
    before = f"{newest}^"
    files = [name for name in git(root, "diff", "--name-only", before, newest).splitlines()]
    if any(name.startswith(CODE) for name in files):
        raise Refused("the last edition's commit holds code")
    there = set(git(root, "ls-tree", "-r", "--name-only", before).splitlines())
    for name in files:
        if name in there:
            git(root, "checkout", before, "--", name)
        else:
            git(root, "rm", "--quiet", "--ignore-unmatch", "--", name)
    git(root, "-c", "user.name=rehearsal", "-c", "user.email=rehearsal@localhost", "commit", "--quiet", "-m", "The night before, for a rehearsal")
    return len(files)


def fill(root: Path, store, real) -> int:
    """Writes the rehearsal's store, each document only if it isn't there. Returns how many."""
    from scripts.migrate_release_state import _conditional_document_write, migrate_release_state
    from src.zeitgeist import intake, judge_calibration
    if not PREFIX.match(store.collection_prefix) or real.collection_prefix:
        raise Refused("the rehearsal's store has not its own name")
    documents = migrate_release_state(root, target_backend="json")["documents"]
    # That tool shapes old files and drops what it doesn't know, like the edition's name. What the files hold stands above it.
    pulse, feed = (json.loads((root / f"data/{name}.json").read_text("utf-8")) for name in ("zeitgeist_state", "pulse_feed"))
    documents["profile_state"]["daily_pulse"] |= pulse
    documents["pulse_feed"]["v1"] |= feed
    documents["pulse_history"] |= {entry["date"][:10]: entry for entry in feed["entries"]}
    documents["profile_state"]["orbit_roster"] = real.load_orbit_roster()
    for name in (intake.ACCOUNTS_DOCUMENT, "orbit_realms", judge_calibration.DOCUMENT_NAME):
        if (kept := real.load_calibration(name)) is not None:
            documents["profile_state"][name] = kept
    client, written = store._get_client(), 0
    for collection, held in documents.items():
        for name, document in held.items():
            _conditional_document_write(client, store._col(collection), name, None, document)
            written += 1
    return written


def month_record(now: datetime) -> dict:
    """The real spending record of this month, read and never written."""
    from src.zeitgeist.automatic_spend_runtime import PrivateFirestoreStore
    found = PrivateFirestoreStore().read(now.astimezone(timezone.utc).strftime("%Y-%m"))
    if not found.exists:
        raise Refused("the month has no spending record")
    return found.to_dict()


def main(env=os.environ, root: Path = ROOT, now: datetime | None = None, ledger=month_record) -> int:
    from src.state_store import get_state_store
    try:
        if "://" in (origin := git(root, "remote", "get-url", "origin").strip()) or not Path(origin).is_dir():
            raise Refused("origin is not a repository in this container")
        now = now or datetime.now(ZoneInfo("America/New_York"))
        if short := shortage(ledger(now), now.astimezone(timezone.utc)):
            raise Refused(short)
        files = night_before(root, now.date())
        git(root, "push", "--quiet", "--force", "origin", "HEAD:refs/heads/main")
        git(root, "fetch", "--quiet", "origin", "main")
        documents = fill(root, get_state_store(repo_root=root, backend="firestore", collection_prefix=env.get("FIRESTORE_COLLECTION_PREFIX", "")),
                         get_state_store(repo_root=root, backend="firestore", collection_prefix=""))
    except Exception as fault:
        print(f"[rehearsal] not prepared: {fault if isinstance(fault, Refused) else type(fault).__name__}")
        return 1
    print(f"[rehearsal] ready: {files} files of the last edition put back, {documents} documents in a store of its own")
    return 0


if __name__ == "__main__":
    sys.exit(main())
