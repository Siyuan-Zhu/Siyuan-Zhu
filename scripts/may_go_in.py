#!/usr/bin/env python3
"""May this pull request go in now? Whoever merges asks right before the merge. It only reads.

  may_go_in.py NUMBER                      yes (exit 0) or no (exit 1), with the reason
  may_go_in.py NUMBER --anyway "REASON"    for a repair that can't wait: yes, and a line for the board

The edition's push is refused when code reached main after its start, and by then it has been paid for (src/state_store.py). The link's push is refused in
the same way. So code stays out from 2:45 in New York until the edition is out and its page job has ended, or until noon, and at any hour while GitHub makes
an edition, a page, the link, a visitor's move or a take-down. Data goes in at any time: a night can wait for its choice.

It can't see an edition or a rehearsal that somebody starts by hand in Google Cloud. Whoever starts one says so.
"""
from __future__ import annotations

from datetime import datetime, time, timezone
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
NEW_YORK = ZoneInfo("America/New_York")
SHUT, OPEN = time(2, 45), time(12)   # what still starts by itself after noon begins with the new code, and is seen while it runs
REPOSITORY = "repos/Siyuan-Zhu/Siyuan-Zhu"
DATA = ("data/", "config/", "docs/")   # and the texts beside them. Whatever else there is counts as code: the page is built with a file out of tests/
OWNERS = "config/orbit_sources.json"   # the owner's own change of it goes along with a push, and that push is refused when main changed the file too
WRITES = {"daily_zeitgeist.yml": "an edition", "mobile_interject.yml": "an edition", "listening_link.yml": "the link",
          "community_game_move.yml": "a visitor's move", "take_down_edition.yml": "a take-down"}
# the names of the runs that make a night's page (site_publish.yml); the last one comes with the parts in Google
OF_THE_NIGHT = ("after the edition", "tonight", "looks after Google")


def is_code(path: str) -> bool:
    return path == OWNERS or not (path.startswith(DATA) or "/" not in path and path.endswith(".md"))


def when(said: str) -> datetime:
    return datetime.fromisoformat(said.replace("Z", "+00:00"))


def shut_since(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(NEW_YORK).date(), SHUT, NEW_YORK)


def answer(now: datetime, files: list[str], *, edition: datetime | None, linked: bool, writing: str, runs: list[dict]) -> tuple[bool, str]:
    """edition: when today's was made, once it is on main. linked: the README links today's page. writing: what GitHub is writing to main at the moment.
    runs: GitHub's page jobs; page says how the part that makes the page ended."""
    if not files:
        return False, "no changed file found"
    if not any(map(is_code, files)):
        return True, "no code in it"
    if writing:
        return False, f"{writing} is being made"
    if any(run["status"] != "completed" for run in runs):
        return False, "a page job is at work"
    if now < shut_since(now):
        return True, "the night hasn't begun"
    if now.astimezone(NEW_YORK).time() >= OPEN:
        return True, "it's past noon, and nothing is at work"
    if edition is None:
        return False, "today's edition isn't out yet"
    if linked or any(run["title"].endswith(OF_THE_NIGHT) and run["page"] not in (None, "skipped") and when(run["at"]) >= edition for run in runs):
        return True, "the edition is out and its page job has ended"
    return False, "the edition is out, and its page job hasn't ended yet"


def github(path: str):
    return json.loads(subprocess.run(["gh", "api", path], check=True, capture_output=True, text=True, timeout=60).stdout)


def read_files(number: int, api=github) -> list[str]:
    """What the request changes, by its old and its new name."""
    files, page = [], 1
    while found := api(f"{REPOSITORY}/pulls/{number}/files?per_page=100&page={page}"):
        files += [name for one in found for name in (one["filename"], one.get("previous_filename")) if name]
        page += 1
    return files


def read_main(day: str, tree: Path = ROOT) -> dict:
    """GitHub's newest main. The local tree and its branches stay as they are."""
    def git(*words: str) -> str:
        return subprocess.run(["git", *words], cwd=tree, check=True, capture_output=True, text=True, timeout=120).stdout
    git("fetch", "--quiet", "origin", "main")
    main = git("rev-parse", "FETCH_HEAD").strip()
    entries = json.loads(git("show", f"{main}:data/pulse_feed.json"))["entries"]
    return {"edition": next((when(entry["published_at"]) for entry in entries if entry["date"] == day), None),
            "linked": f"readmeproject.app/{day}/" in git("show", f"{main}:README.md")}


def read_writing(api=github) -> str:
    for workflow, what in WRITES.items():
        if any(run["status"] != "completed" for run in api(f"{REPOSITORY}/actions/workflows/{workflow}/runs?per_page=50")["workflow_runs"]):
            return what
    return ""


def read_runs(now: datetime, api=github) -> list[dict]:
    runs = []
    for found in api(f"{REPOSITORY}/actions/workflows/site_publish.yml/runs?per_page=50")["workflow_runs"]:
        run = {"title": found["display_title"], "at": found["created_at"], "status": found["status"], "page": None}
        if run["status"] == "completed" and when(run["at"]) >= shut_since(now):
            jobs = api(f"{REPOSITORY}/actions/runs/{found['id']}/jobs?per_page=100")["jobs"]
            run["page"] = next((job["conclusion"] for job in jobs if job["name"] == "publish"), None)
        runs.append(run)
    return runs


def look(number: int, now: datetime) -> tuple[bool, str]:
    return answer(now, read_files(number), writing=read_writing(), runs=read_runs(now), **read_main(str(now.astimezone(NEW_YORK).date())))


def main(argv: list[str], now: datetime | None = None, look=look) -> int:
    if not (len(argv) == 1 or len(argv) == 3 and argv[1] == "--anyway" and argv[2].strip()) or not argv[0].isdecimal() or not int(argv[0]):
        print('refused: a request\'s number, and maybe --anyway "why it can\'t wait"')
        return 2
    now = (now or datetime.now(timezone.utc)).astimezone(NEW_YORK)
    try:
        yes, why = look(int(argv[0]), now)
    except Exception as fault:   # without an answer it's no
        yes, why = False, f"nobody could be asked ({type(fault).__name__})"
    if not yes and len(argv) == 3:
        print("yes, against the check. For your board:")
        print(f"{now:%Y-%m-%d %H:%M}, #{argv[0]} went in all the same. The check said: {why}. The reason: {argv[2].strip()}")
        return 0
    print(f"{'yes' if yes else 'no'}: {why}")
    return 0 if yes else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
