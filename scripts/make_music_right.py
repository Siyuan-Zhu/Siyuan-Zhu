#!/usr/bin/env python3
"""Answer the take-downs of music on the public branch: the step with a way in of its own.

It needs no switch, no model key and no music service, so a take-down works while the night's music or the listening pages are
switched off. It prints one line and exits 0 when the branch is right, or 1 with a fixed word for what is wrong. It never says
that a take-down is done: the pages on the site are asked by the take-down tool.

--first-count stores the number of take-downs for the first time, on purpose. Without that number the list is not trusted.
"""
from __future__ import annotations

import argparse
import logging
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from typing import Any, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.sound import parts, withdrawn
from src.sound.public_state import Report, make_right


def open_store() -> Any:
    """The shared private store, or None: another store does not hold the take-downs."""
    from src.state_store import FirestoreStateStore, get_state_store

    store = get_state_store(repo_root=ROOT)
    return store if isinstance(store, FirestoreStateStore) else None


def answer(first_count: bool) -> tuple[str, int]:
    store = open_store()
    if store is None:
        report = Report(trouble={"wrong_store"})
    elif first_count:
        number = withdrawn.first_count(store)
        return ("take_downs=counted_before", 1) if number is None else (f"take_downs=counted count={number}", 0)
    else:
        report = make_right(ROOT, store, clean=lambda taken: parts.clean(
            parts.FirestoreStore(store, parts.COLLECTION), store, taken, datetime.now(timezone.utc).date()))
    return report.line(), int(bool(report.trouble))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--first-count", action="store_true", help="store the number of take-downs for the first time")
    options = parser.parse_args(argv)
    # What the store or git say may be private, so nothing but the one line is shown.
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            line, code = answer(options.first_count)
    except withdrawn.Unsure as stop:
        line, code = Report(trouble={stop.reason}).line(), 1
    except (Exception, SystemExit):
        line, code = Report(trouble={"error"}).line(), 1
    finally:
        logging.disable(logging.NOTSET)
    print(line, flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
