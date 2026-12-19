"""python -m src.sound.live [--repo-root DIR]: ask the public site if it shows this edition, and only then record it.

The README's picture opens the site while data/listen_live.json names the README's own edition. Run this after the
upload, as the last step. It asks the day's page and the front page at the public address. Both must answer by
themselves, without a redirect, and both must show this edition: its day, its word, its phrase and its plate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Sequence

from src.sound.handover import check_record
from src.sound.listen_page import SITE, Answer, Fetch, _ask, fetch_over_the_network, page_marks
from src.zeitgeist.soundtrack import LIVE_PATH, live_record, public_json


def edition(root: Path) -> dict | None:
    """The listening record of the edition that this checkout publishes, or None."""
    try:
        published = json.loads((root / "assets/pulse_manifest.json").read_bytes())
        record = json.loads((root / "data/listen" / f"{published['date']}.json").read_bytes())
        check_record(record)
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    same = (record["date"], record["publication_id"]) == (published["date"], published["publication_id"])
    return record if same else None


def faults(record: dict, base: str = SITE, fetch: Fetch = fetch_over_the_network) -> list[str]:
    """Why the site does not show this edition; empty when it does. Each failed request is made once more first."""
    found, marks, names = [], page_marks(check_record(record)), set()
    for path in (f"/{record['date']}/", "/"):
        page: Answer = _ask(fetch, base + path, {}, lambda answer: answer.status == 200)
        html = page.body.decode("utf-8", "replace")
        if page.status != 200:
            found.append(f"{path}: the page answers {page.status}")
        elif not all(mark in html for mark in marks):
            found.append(f"{path}: the page is not the one of this edition")
        else:
            names |= {name for name in ("plate.webp", "plate-dark.webp") if f"/{record['date']}/{name}" in html}
    for name in sorted(names):
        wanted = record["plates"]["dark" if "dark" in name else "light"]
        right = lambda answer: answer.status == 200 and hashlib.sha256(answer.body).hexdigest() == wanted
        if not right(_ask(fetch, f"{base}/{record['date']}/{name}", {}, right)):
            found.append(f"/{record['date']}/{name}: the plate is not the one of this edition")
    return found


def main(arguments: Sequence[str] | None = None, *, base: str = SITE, fetch: Fetch = fetch_over_the_network) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path("."))
    root = parser.parse_args(arguments).repo_root
    record = edition(root)
    for fault in (found := faults(record, base, fetch) if record else ["this checkout has no listening record of this edition"]):
        print(f"not live: {fault}", file=sys.stderr)
    if found:
        return 1
    (root / LIVE_PATH).write_bytes(public_json(live_record(record["date"], record["publication_id"])))
    print(f"live: {record['date']} {record['publication_id']}, written to {LIVE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
