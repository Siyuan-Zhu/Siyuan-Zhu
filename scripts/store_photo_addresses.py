#!/usr/bin/env python3
"""Store the address at Unsplash of the photograph of past editions, so that a listening page can be made for them.

  store_photo_addresses.py DATE...      (or SOUND_REPLAY_DATES, separated by commas; 14 at most)

An edition's record keeps the photograph's number, not its address. This asks Unsplash for each number once (free, one a
second) and keeps the address in the private record photo_address:DATE. It downloads no photograph and changes no edition.
The log has numbers only. The key is read from UNSPLASH_ACCESS_KEY and is never printed.
"""
from __future__ import annotations

from datetime import datetime, timezone
import datetime as dates
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.zeitgeist.soundtrack import photo_address

KIND = "photo_address"
MOST = 14
_PAGE = re.compile(r"https://unsplash\.com/photos/([A-Za-z0-9_-]{5,40})")


def numbers(feed: dict, days: list[str]) -> dict[str, str]:
    """The photograph's number at Unsplash for each asked day that the public feed has with such a photograph."""
    found = {}
    for entry in feed["entries"]:
        match = _PAGE.fullmatch(str(entry.get("image_url") or ""))
        if entry.get("date") in days and match:
            found[entry["date"]] = match[1]
    return found


def address(detail: object, number: str) -> str | None:
    """The address in Unsplash's answer for this number, or None when a listening page would not take it."""
    if not isinstance(detail, dict) or detail.get("id") != number or not isinstance(detail.get("urls"), dict):
        return None
    raw = detail["urls"].get("raw")
    return raw if isinstance(raw, str) and "ixid=" in raw and photo_address(raw) else None


def run(store, feed: dict, days: list[str], ask, *, sleep=time.sleep, now=lambda: datetime.now(timezone.utc)) -> dict[str, int]:
    """Ask for every day that has no address yet, and store each one as it comes."""
    counts = {"asked": 0, "stored": 0, "kept": 0, "failed": 0}
    known = numbers(feed, days)
    for day in sorted(set(days)):
        number, record = known.get(day), f"{KIND}:{day}"
        if number is None:
            counts["failed"] += 1
            continue
        before = store.load_run_record(record)
        if before is not None and before.get("number") == number:
            counts["kept"] += 1
            continue
        if counts["asked"]:
            sleep(1)
        counts["asked"] += 1
        try:
            found = address(ask(number), number)
        except Exception:
            found = None
        if found is None:
            counts["failed"] += 1
            continue
        store.save_run_record(record, {"run_id": record, "kind": KIND, "written_at": now().isoformat(), "date": day,
                                       "number": number, "src": found})
        counts["stored"] += 1
    return counts


def asked_days(given: list[str]) -> list[str] | None:
    """The dates, or None when there is none, more than MOST, or one is not a date."""
    days = [day.strip() for day in (given or os.environ.get("SOUND_REPLAY_DATES", "").split(",")) if day.strip()]
    try:
        right = all(dates.date.fromisoformat(day).isoformat() == day for day in days)
    except ValueError:
        return None
    return days if right and 1 <= len(days) <= MOST else None


def unsplash(key: str):
    import httpx

    def ask(number: str) -> object:
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            answer = client.get(f"https://api.unsplash.com/photos/{number}",
                                headers={"Authorization": f"Client-ID {key}", "Accept-Version": "v1"})
        return answer.json() if answer.status_code == 200 else None

    return ask


def main(given: list[str]) -> int:
    days, key = asked_days(given), os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()
    if days is None or not key:
        print("refused: 1 to 14 dates and UNSPLASH_ACCESS_KEY are needed")
        return 2
    try:
        from src.state_store import get_state_store

        counts = run(get_state_store(repo_root=ROOT), json.loads((ROOT / "data/pulse_feed.json").read_text(encoding="utf-8")),
                     days, unsplash(key))
    except Exception as error:
        print(f"failed: {type(error).__name__}")
        return 1
    print("photo addresses: " + " ".join(f"{name}={count}" for name, count in counts.items()))
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
