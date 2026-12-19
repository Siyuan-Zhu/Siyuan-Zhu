#!/usr/bin/env python3
"""Write the public listening record for one night by hand: the same join that the nightly music choice runs.

Prints the files that were written, one on each line, or the reason there is no new record. Exits 0 only when a record
was written. This log is public, so nothing that the store prints or raises is shown. The local JSON store holds no
night of the edition; without the real store the command stops.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.sound import handover


@contextmanager
def _silence():
    """Close off both outputs of the process itself, also for other programs and for code that is not Python."""
    sys.stdout.flush()
    sys.stderr.flush()
    kept = [os.dup(1), os.dup(2)]
    nowhere = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(nowhere, 1)
        os.dup2(nowhere, 2)
        yield
    finally:
        sys.stdout.flush()
        sys.stderr.flush()
        for number, output in enumerate(kept, 1):
            os.dup2(output, number)
            os.close(output)
        os.close(nowhere)


def _join(day, store):
    if store is None:
        from src.state_store import FirestoreStateStore, get_state_store

        store = get_state_store(repo_root=ROOT)
        if not isinstance(store, FirestoreStateStore):
            return "local_store"
    return handover.join(day, store, ROOT)


def main(argv=None, store=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("date", help="the night, as YYYY-MM-DD")
    options = parser.parse_args(argv)
    with _silence():
        try:
            answer = _join(options.date, store)
        except BaseException:
            answer = "not_written"
    print(answer if isinstance(answer, str) else "\n".join(answer))
    return 0 if isinstance(answer, list) else 1


if __name__ == "__main__":
    raise SystemExit(main())
