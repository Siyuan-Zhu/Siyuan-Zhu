#!/usr/bin/env python3
"""Makes a rehearsal of the night possible at any hour: puts this checkout back to the night before and fills an empty store of its own.

Runs only in the engine's container (deploy/engine/start.py rehearse), where origin is a repository inside the container. The code stays the newest one;
only the files that the last edition wrote go back. The store gets what those files hold and, from the real records, the four private documents that a
night reads: the roster, the accounts, the realms and the director's calibration. They stay in the same private database. Prints counts, never contents.
"""
from __future__ import annotations

from datetime import date, datetime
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
PREFIX = re.compile(r"staging_cloud_[0-9]{14}_\Z")


class Refused(Exception):
    """The rehearsal stops before anything is written."""


def git(root: Path, *words: str) -> str:
    return subprocess.run(["git", *words], cwd=root, check=True, capture_output=True, text=True, timeout=120).stdout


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


def main(env=os.environ, root: Path = ROOT, now: datetime | None = None) -> int:
    from src.state_store import get_state_store
    try:
        if "://" in (origin := git(root, "remote", "get-url", "origin").strip()) or not Path(origin).is_dir():
            raise Refused("origin is not a repository in this container")
        files = night_before(root, (now or datetime.now(ZoneInfo("America/New_York"))).date())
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
