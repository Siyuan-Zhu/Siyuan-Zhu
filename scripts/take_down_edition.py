#!/usr/bin/env python3
"""Take one published edition down: out of the README, the feed and the public files.

  take_down_edition.py DATE PUBLICATION_ID            says what it would do and changes nothing
  take_down_edition.py DATE PUBLICATION_ID --apply    does it; run it again if it stopped before the repository was written

When the newest edition goes, the one before it is shown again, with the pictures it was published with (they are read from Git
history, so the checkout needs all of it). The store and the repository are both changed, because the public files are built from the
store. The night also goes on the private take-down list, so that nothing publishes its listening page again; the page that is already
on readmeproject.app leaves with the next upload. Git history and the private record of used words and photographs stay.
"""
from __future__ import annotations

import argparse
import copy
from datetime import date as calendar, datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.sound import withdrawn
from src.state_store import _commit_documents, _normalize_mood_tally, get_state_store, git_commit_and_push_with_retry
from src.zeitgeist.edition_execution import taken_down_id
from src.zeitgeist.edition_pictures import pushed_id
from src.zeitgeist.public_schema import EDITION_METADATA_FIELDS
from src.zeitgeist.publication_commit import PublicationWorkspace

EASTERN = ZoneInfo("America/New_York")
MANIFEST, STATE, FEED = "assets/pulse_manifest.json", "data/zeitgeist_state.json", "data/pulse_feed.json"
# The engine reads these on later nights, so that a word or a layout is not used again too soon.
KEPT_FIELDS = {"recent_words", "archetype_history_30d"}


class Refused(Exception):
    """Nothing was changed; the text says why."""


class Unfinished(Exception):
    """The store holds the change, and the repository or the take-down list does not yet."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def public_files(date: str) -> list[str]:
    return [f"assets/pulse/{date}.webp", *(f"data/listen/{date}{end}" for end in (".json", ".webp", "-dark.webp"))]


def _git(root: Path, *words: str) -> bytes | None:
    done = subprocess.run(["git", *words], cwd=root, capture_output=True, check=False)
    return done.stdout if done.returncode == 0 else None


def bundle_from_history(root: Path, publication_id: str) -> dict[str, bytes] | None:
    """The public files of a publication as they were last committed while it was the current one, or None."""
    for commit in (_git(root, "log", "--format=%H", "--", MANIFEST, STATE) or b"").decode().split():
        manifest = json.loads(_git(root, "show", f"{commit}:{MANIFEST}") or b"{}")
        if manifest.get("publication_id") == publication_id:
            files = {path: _git(root, "show", f"{commit}:{path}") for path in (MANIFEST, STATE, FEED, *manifest["files"])}
            return files if None not in files.values() else None
    return None


def _write(folder: Path, files: dict[str, bytes]) -> None:
    for path, data in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(data)


def _current_state(existing: dict, entry: dict, files: dict[str, bytes], votes: dict) -> dict:
    """The store's current state with entry as the newest edition. Every other field of the edition that goes is set to null, because
    the store merges fields and would keep the ones left out."""
    state = json.loads(files[STATE])
    state.update({key: copy.deepcopy(entry.get(key)) for key in EDITION_METADATA_FIELDS})
    state.update(published_pulse={**copy.deepcopy(entry), "mood_votes": votes}, mood_votes=votes, visitor_mood_tally=votes,
                 state_version=int(existing.get("state_version", 0)) + 1)
    return {**{key: None for key in existing if key not in KEPT_FIELDS}, **state}


def take_down(root: Path, store, date: str, publication_id: str, *, apply: bool = False) -> dict:
    client = store._get_client()

    def read(collection: str, name: str):
        return client.collection(store._col(collection)).document(name).get()

    pulse, feed, record = read("profile_state", "daily_pulse"), read("pulse_feed", "v1"), read("run_records", taken_down_id(date))
    if not pulse.exists or not feed.exists:
        raise Refused("the store has no current edition or no feed")
    existing, envelope = pulse.to_dict(), feed.to_dict()
    entry = next((item for item in envelope["entries"] if item["date"][:10] == date), None)
    unfinished = entry is None and record.exists and record.to_dict().get("publication_id") == publication_id
    if entry is None and not unfinished:
        raise Refused(f"no edition of {date} in the feed")
    if entry is not None and entry.get("publication_id") != publication_id:
        raise Refused(f"the edition of {date} has another publication id")
    rest = [item for item in envelope["entries"] if item is not entry]
    if not rest:
        raise Refused("it is the only edition, and the README needs one to show")
    claim, pushed = read("editorial_executions", date), read("run_records", pushed_id(date))
    published = (claim.exists and claim.to_dict().get("stage") == "published"
                 or pushed.exists and pushed.to_dict().get("publication_id") == publication_id)   # by a start after the one that made it
    if not unfinished and date == utc_now().astimezone(EASTERN).date().isoformat() and not published:
        raise Refused("today's run is not marked as published, so the nightly run would make it again")

    newest = entry is not None and str(existing.get("date"))[:10] == date
    shown = max(rest, key=lambda item: item["date"]) if newest else existing["published_pulse"]
    files = bundle_from_history(root, shown["publication_id"])
    if files is None:
        raise Refused(f"the pictures of {shown['date'][:10]} are not in this checkout's history")
    said = {"date": date, "shown": shown["date"][:10], "removed": public_files(date),
            "still_up": "the night's listening page, until the site publisher uploads again (it doesn't while SITE_PUBLISH is off)"}
    if not unfinished:
        state = existing
        if newest:
            tally = read("pulse_votes", said["shown"])
            state = _current_state(existing, shown, files, _normalize_mood_tally(tally.to_dict() if tally.exists else shown.get("mood_votes")))
        envelope = {**envelope, "entries": rest}
        _check_pages(root, store, files, state, shown, envelope)
        if apply:
            writes = [(store._col("pulse_feed"), "v1", {"entries": rest}, feed),
                      (store._col("run_records"), taken_down_id(date), {"run_id": taken_down_id(date), "kind": "edition_taken_down", "date": date,
                                                                     "publication_id": publication_id, "taken_down_at": utc_now().isoformat()}, record)]
            if newest:
                writes.append((store._col("profile_state"), "daily_pulse", state, pulse))
            _commit_documents(client, writes)
    if not apply:
        return {"status": "unfinished" if unfinished else "plan", **said}
    _write(root / ".publication-recovery" / shown["publication_id"], files)
    if not git_commit_and_push_with_retry(f"fix(pulse): take the edition of {date} down [skip ci]", repo_root=root, store=store, remove=said["removed"]):
        raise Unfinished("the store is changed and the repository is not: run the same command again")
    try:
        withdrawn.take_down(store, withdrawn.PREFIX + date, {"kind": withdrawn.PAGE_KIND, "date": date})
    except withdrawn.Unsure:
        raise Unfinished("the edition is down, but its listening page may not be on the take-down list: run the same command again. If "
                         "that says the same, the list needs its first count (scripts/make_music_right.py --first-count)") from None
    return {"status": "taken_down", **said}


def _check_pages(root: Path, store, files: dict[str, bytes], state: dict, entry: dict, feed: dict) -> None:
    """Build and check the README and every public file in a copy, before anything is written."""
    workspace = PublicationWorkspace(root)
    try:
        _write(workspace.path, files)
        workspace.stage_canonical_game(store)
        workspace.prepare(state, entry, feed)
    finally:
        workspace.close()


def main(argv=None) -> int:
    def day(text: str) -> str:
        return calendar.fromisoformat(text).isoformat()

    def identity(text: str) -> str:
        if not re.fullmatch(r"[0-9a-f]{20}", text):
            raise ValueError(text)
        return text
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("date", type=day)
    parser.add_argument("publication_id", type=identity)
    parser.add_argument("--apply", action="store_true")
    given = parser.parse_args(argv)
    from scripts.check_runtime_configuration import configuration_errors
    if os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or os.environ.get("GITHUB_REF_NAME") != "main" or configuration_errors(os.environ):
        parser.error("it runs only in its workflow, from main, with the store configured")
    try:
        said = take_down(ROOT, get_state_store(ROOT, backend="firestore"), given.date, given.publication_id, apply=given.apply)
    except (Refused, Unfinished) as stop:
        print(f"{type(stop).__name__.lower()}: {stop}")
        return 1
    print(json.dumps(said, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
