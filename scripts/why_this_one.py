#!/usr/bin/env python3
"""Print one night's "why this one?" in plain words, from the private run record.

Run on the owner's machine only. It reads the newest daily_run record for the date and never writes.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.zeitgeist.notice import read_candidate

MISSING = "not recorded that night"
RECORD_LIMIT = 1000
# A numbered title starts with its number, as in "2.3 ", inside the quoted string.
NUMBER_PREFIX = re.compile(r"^\d+(?:\.\d+)+\s+")


def parse_posts(evidence_text: Optional[str], chosen_id: Optional[str], *, numbered: bool) -> Optional[List[str]]:
    """The titles of the chosen group or link, or None when they cannot be read."""
    for line in (evidence_text or "").splitlines():
        try:
            candidate = read_candidate(line)
        except ValueError:
            continue
        if candidate is not None and candidate[0] == chosen_id:
            # Only a night asked to cite posts had numbers put before its titles.
            return [NUMBER_PREFIX.sub("", str(title)) if numbered else str(title) for title in candidate[2]]
    return None


def _say(value: Any) -> str:
    return MISSING if value in (None, "", []) else str(value)


def _fit_from_candidates(record: Dict[str, Any], word: Any) -> Optional[str]:
    for entry in record.get("candidate_words") or ():
        if isinstance(entry, dict) and str(entry.get("word", "")).casefold() == str(word or "").casefold():
            return entry.get("fit")
    return None


def _word_block(record: Dict[str, Any]) -> Dict[str, Any]:
    """The why block's word part; an old record has none, so rebuild what the record still holds."""
    block = record.get("why")
    if isinstance(block, dict) and isinstance(block.get("word"), dict):
        return block["word"]
    first = (record.get("main_pass") or {}).get("word") or record.get("word")
    return {"first_pass": first, "applies": not record.get("revised_by_photo_recovery"),
            "fit": _fit_from_candidates(record, first)}


def _notice_status(word: Dict[str, Any]) -> Optional[str]:
    """"ok" when the Director was asked what the word says; "failed" when it was and its answer was unreadable."""
    return (word.get("notice") or {}).get("status")


def _claim_lines(word: Dict[str, Any]) -> List[str]:
    runner_up = word.get("runner_up")
    runner = _say(None if not runner_up else f"{runner_up.get('word')} (fit: {_say(runner_up.get('fit'))})")
    supported = word.get("supported")
    beyond = word.get("says_beyond")
    answered = _notice_status(word) == "ok"
    return [
        f"Fit: {_say(word.get('fit'))}",
        "What it says beyond its subject: "
        + ("nothing; the engine says it only names the subject" if answered and not beyond else _say(beyond)),
        f"The objection: {_say(word.get('objection'))}",
        f"The runner-up: {runner}",
        "Points to a post in its own group: " + (MISSING if supported is None else "yes" if supported else "no"),
    ]


def _score(value: Any) -> str:
    return f"{value:.2f}" if isinstance(value, float) else _say(value)


def _photo_lines(record: Dict[str, Any]) -> List[str]:
    block = record.get("why")
    if not isinstance(block, dict) or "photos" not in block:
        return [MISSING]
    lines = [
        "{mark}{id}  meaning {sem}  clarity {clar}  memorability {mem}  overall {total}  {link}".format(
            mark="* " if photo.get("published") else "  ", id=_say(photo.get("photo_id")),
            sem=_score(photo.get("semantic_alignment")), clar=_score(photo.get("compositional_clarity")),
            mem=_score(photo.get("editorial_memorability")), total=_score(photo.get("composite_score")),
            link=_say(photo.get("link")))
        for photo in block["photos"]
    ]
    if not any(photo.get("published") for photo in block["photos"]):
        lines.append(f"None of these was published. The published image was: {_say(block.get('visual_medium'))}")
    return lines


def render(record: Dict[str, Any]) -> str:
    """One night in plain words. Pure."""
    word = _word_block(record)
    lines = [f"Word: {_say(record.get('word'))}", f"Gloss: {_say(record.get('gloss'))}",
             f"Meaning: {_say(record.get('thesis'))}", "", "The posts"]
    posts = parse_posts(record.get("evidence_text"), record.get("chosen_cluster_id"),
                        numbered=_notice_status(word) in ("ok", "failed"))
    lines += [f"{number}. {title}" for number, title in enumerate(posts, 1)] if posts else [MISSING]
    lines += ["", "The engine's own claim"]
    if not word.get("applies", True):
        lines.append(f"The photo step changed the word. These reasons are for the first one, {_say(word.get('first_pass'))}.")
    block = record.get("why")
    if isinstance(block, dict) and block.get("status") == "failed":
        lines.append(f"The why block failed that night: {_say(block.get('reason'))}")
    lines += _claim_lines(word)
    lines += ["", "The photos (* is the one published; one that fails on meaning or safety loses, whatever its overall score)"] + _photo_lines(record)
    return "\n".join(lines)


def _store() -> Any:
    """The live store unless the environment names another: a local copy holds no night's record."""
    from src.state_store import get_state_store
    from src.zeitgeist.automatic_spend import TARGET

    os.environ.setdefault("GCP_PROJECT_ID", TARGET["project_id"])
    return get_state_store(repo_root=ROOT, backend=os.environ.get("STATE_STORE_BACKEND", "firestore"))


def _newest(records: List[Dict[str, Any]], day: str) -> Optional[Dict[str, Any]]:
    same_day = [r for r in records if isinstance(r, dict) and r.get("date") == day]
    return max(same_day, key=lambda r: str(r.get("written_at") or ""), default=None)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("date", type=date.fromisoformat, help="the night, as YYYY-MM-DD")
    args = parser.parse_args(argv)
    if os.environ.get("GITHUB_ACTIONS"):
        print("refused: this command reads the private store and runs on the owner's machine only")
        return 2
    day = args.date.isoformat()
    record = _newest(_store().load_run_records(kind="daily_run", limit=RECORD_LIMIT), day)
    if record is None:
        print(f"no daily_run record for {day}")
        return 1
    print(render(record))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
