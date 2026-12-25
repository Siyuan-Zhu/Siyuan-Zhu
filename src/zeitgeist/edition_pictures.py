"""The pictures of a finished edition, kept in the private store so that any start can push an edition that its own run didn't.

An edition is stored first and pushed to GitHub some seconds or minutes later. A run that ends in between used to take the pictures
with it, and every later start refused, the next nights' too. So the pictures go into the store just before the edition does: pieces
first, then the head record with their number and checksum. They lie beside the evidence archive under a name of their own, and each
night writes over the last.

A start that finds the store one edition ahead of main pushes that edition with these pictures. It makes nothing and pays nothing.
"""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace
from typing import Any, Mapping

from .edition_approval import require_edition_approval
from .own_group import run_with_budget
from .publication import MANIFEST_PATH

NAME = "edition_pictures"
PIECE_CHARS = 700_000   # a record of the store holds one MiB
KEEP_SECONDS = 30.0
MESSAGE = "chore(pulse): daily zeitgeist synthesis [skip ci]"


def pushed_id(edition: str) -> str:
    """The run record of a start that pushed another run's edition. That run's claim stays as it was: only its owner may change it."""
    return f"edition_pushed:{edition}"


def keep(store: Any, folder: Path, entry: Mapping[str, Any], download_location: str | None) -> str:
    """Keeps the edition that lies ready in folder. Never raises, because a night goes on without it. Returns the line for the log."""
    closed, kept = threading.Event(), []

    def save(name: str, record: dict) -> None:
        if closed.is_set():
            raise TimeoutError
        store.save_evidence_archive_doc(name, record)

    def work() -> None:
        manifest = json.loads((folder / MANIFEST_PATH).read_text("utf-8"))
        files = {path: base64.b64encode((folder / path).read_bytes()).decode() for path in (MANIFEST_PATH, *manifest["files"])}
        packed = json.dumps({"files": files, "entry": dict(entry)})
        pieces = [packed[at:at + PIECE_CHARS] for at in range(0, len(packed), PIECE_CHARS)]
        for number, piece in enumerate(pieces):
            save(f"{NAME}:{number}", {"publication_id": manifest["publication_id"], "piece": piece})
        save(NAME, {"publication_id": manifest["publication_id"], "date": manifest["date"], "pieces": len(pieces),
                    "sha256": hashlib.sha256(packed.encode()).hexdigest(), "download_location": download_location or None})
        kept.append(True)

    in_time = run_with_budget(work, KEEP_SECONDS, name="edition-pictures")
    closed.set()
    return "edition_pictures=" + ("kept" if in_time and kept else "not_kept")


def _lay_out(root: Path, store: Any, publication_id: str) -> dict | None:
    """Puts the kept pictures of this edition where the publisher looks for them. None when they aren't there whole."""
    head = store.load_evidence_archive_doc(NAME)
    if not head or head["publication_id"] != publication_id:
        return None
    packed = "".join((store.load_evidence_archive_doc(f"{NAME}:{number}") or {}).get("piece", "") for number in range(head["pieces"]))
    if hashlib.sha256(packed.encode()).hexdigest() != head["sha256"]:
        return None
    kept, folder = json.loads(packed), root / ".publication-recovery" / publication_id
    for path, data in kept["files"].items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_bytes(base64.b64decode(data))
    (folder / "data").mkdir(exist_ok=True)
    (folder / "data/pulse_feed.json").write_text(json.dumps({"entries": [kept["entry"]]}), "utf-8")
    return head


def _push(root: Path, store: Any, env: Mapping[str, str], now: datetime) -> str:
    from src.state_store import git_commit_and_push_with_retry
    from .visual_router import confirm_published_photo_download
    stored, shown = store.load_pulse_state(), json.loads((root / MANIFEST_PATH).read_text("utf-8"))
    date, publication_id = str(stored["date"])[:10], str(stored["publication_id"])
    if date <= shown["date"]:
        return "not_newer"   # an edition that was taken down leaves the store behind main, and never comes back this way
    if env.get("ZEITGEIST_REVIEW_HOLD_DATE") == date:
        return "held"
    require_edition_approval({"date": date, "publication_id": publication_id})
    head = _lay_out(root, store, publication_id)
    if head is None:
        return "no_pictures"
    if head["download_location"]:   # the photographer's side comes before the push. It may hear twice, and never not at all
        confirm_published_photo_download(SimpleNamespace(attribution={"download_location": head["download_location"]}))
    if not git_commit_and_push_with_retry(MESSAGE, repo_root=root, store=store, expected_publication_id=publication_id):
        return "not_pushed"
    try:
        store.save_run_record(pushed_id(date), {"run_id": pushed_id(date), "kind": "edition_pushed", "date": date, "publication_id": publication_id,
                                                "pushed_by": env.get("CLOUD_RUN_EXECUTION") or env.get("GITHUB_RUN_ID"), "written_at": now.isoformat()})
    except Exception:
        pass   # the edition is out, with or without a note of it
    # This start goes on from the edition that it has just pushed. Git moved this name with the push, so GitHub isn't asked once more.
    branch = (os.environ.get("GITHUB_REF_NAME") or "main").strip() or "main"
    subprocess.run(["git", "merge", "--ff-only", f"origin/{branch}"], cwd=root, check=True, capture_output=True)
    return "pushed"


def push_waiting(root: Path, store: Any, env: Mapping[str, str], now: datetime) -> bool:
    """Pushes the stored edition if it's newer than main's and its pictures were kept. True when main and store agree again."""
    try:
        result = _push(Path(root), store, env, now)
    except Exception as error:
        result = f"failed: {type(error).__name__}"
    if result != "not_newer":   # then no edition was waiting, and the start stops for another reason
        print(json.dumps({"stored_edition": result}), flush=True)
    return result == "pushed"
