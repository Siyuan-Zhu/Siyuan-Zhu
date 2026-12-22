#!/usr/bin/env python3
"""Replay past nights with ZEITGEIST_ANNOUNCEMENT_YIELDS on: which theme would have led?

It reads each night's archive and applies the engine's own rule (intake.yield_first_place) to the ranked themes. It asks
no model, spends nothing and writes nothing. The log is public, so it prints dates, ranks and fixed words only.

A theme that the rule for returning leads took out that night stays out, because that rule comes after this one. What the
replay leaves aside: another lead on one night would have changed which themes count as returning on the nights after it,
and that rule also drops a first theme with hardly any text, so on a rare night the real run would have led with the next.
"""
from __future__ import annotations

import argparse
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import _store, nights
from src.zeitgeist import intake, rival

SHOWN = 5
MAX_NIGHTS = 60


def load(store: Any, day: str, meta_id: str) -> Optional[str]:
    """The night's line without its date, or None when its archive is not there or not whole."""
    parts = rival.load_parts(store, meta_id, ("groups", "intake_rows"))
    if not parts or not parts["groups"]:
        return None
    rows = {str(row["url_hash"]): row for row in parts["intake_rows"]}
    themes = [SimpleNamespace(rank=group["rank"], items=[rows[key] for key in group["item_hashes"]])
              for group in sorted(parts["groups"], key=lambda group: group["rank"])]
    shown = store.load_evidence_archive_doc(meta_id).get("shown_ranks") or [theme.rank for theme in themes[:SHOWN]]
    offered = [theme for theme in intake.yield_first_place(themes) if theme.rank in shown]
    # The record counts what the Director was shown, the archive counts every theme.
    chosen = (store.load_run_record(meta_id.partition(":")[2]) or {}).get("chosen_rank")
    word_from = shown[chosen - 1] if chosen and chosen <= len(shown) else "unknown"
    announces = ",".join("yes" if intake.mostly_announces(theme) else "no" for theme in themes[:SHOWN])
    lead, would = shown[0], offered[0].rank
    return (f"announces={announces} lead={lead} would_lead={would} changed={'no' if would == lead else 'yes'} "
            f"word_from={word_from}")


def replay(store: Any, count: int) -> List[str]:
    lines = []
    for day, meta_id in nights(store)[:count]:
        try:
            found = load(store, day, meta_id) or "no_archive"
        except Exception:  # one odd night must not end the replay, and its error could hold private text
            found = "unreadable"
        lines.append(f"{day} {found}")
    return [*lines, f"nights={len(lines)} replayed={sum('changed=' in line for line in lines)} "
                    f"changed={sum('changed=yes' in line for line in lines)}"]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nights", required=True, help=f"how many of the newest nights, 1 to {MAX_NIGHTS}")
    asked = parser.parse_args(argv).nights
    if not (asked.isascii() and asked.isdigit() and 0 < int(asked) <= MAX_NIGHTS):
        print("[replay_lead] refused")
        return 2
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):  # the store may name a private thing
            lines = replay(_store(), int(asked))
    except Exception:
        lines = None
    finally:
        logging.disable(logging.NOTSET)
    for line in lines or ["failed"]:
        print(f"[replay_lead] {line}")
    return 0 if lines else 3


if __name__ == "__main__":
    raise SystemExit(main())
