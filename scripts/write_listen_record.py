#!/usr/bin/env python3
"""Write the public listening record for one night by hand: the same join that the nightly music choice runs.

Prints the files that changed or went, one on each line, or the reason there is no record. Exits 0 only when a record
was written. What the store prints or raises is never shown: this log is public.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import logging
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.sound import handover


def main(argv=None, store=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("date", help="the night, as YYYY-MM-DD")
    options = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        with open(os.devnull, "w", encoding="utf-8") as nowhere, redirect_stdout(nowhere), redirect_stderr(nowhere):
            if store is None:
                from src.state_store import get_state_store

                store = get_state_store(repo_root=ROOT)
            answer = handover.join(options.date, store, ROOT)
    except Exception:
        answer = "not_written"
    finally:
        logging.disable(logging.NOTSET)
    print(answer if isinstance(answer, str) else "\n".join(answer))
    return 0 if isinstance(answer, list) else 1


if __name__ == "__main__":
    raise SystemExit(main())
