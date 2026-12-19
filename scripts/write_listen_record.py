#!/usr/bin/env python3
"""Write the public listening record for one night by hand: the same join that the nightly music choice runs.

Prints the files that were written, one on each line, or the reason there is no new record. Exits 0 only when a record
was written. This log is public, so nothing that the store prints or raises is shown. The local JSON store holds no
night of the edition; without the real store the command stops. While the switch ZEITGEIST_LISTEN_PAGE is not 1 it
writes nothing and says switch_off.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _nowhere() -> list[int]:
    """Put both outputs of the process itself on /dev/null, also for other programs and for code that is not Python.

    Returns copies of both, the first being where the answer goes.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    kept = [os.dup(1), os.dup(2)]
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    os.dup2(nowhere, 2)
    os.close(nowhere)
    return kept


def _join(day, store):
    # Imported here, where both outputs are off: a failing import gives the answer line and nothing else.
    from src.sound import handover
    from src.zeitgeist import listen_handover

    if not listen_handover.enabled():
        return "switch_off"
    if store is None:
        from src.state_store import FirestoreStateStore, get_state_store

        store = get_state_store(repo_root=ROOT)
        if not isinstance(store, FirestoreStateStore):
            return "local_store"
    return handover.join(day, store, ROOT)


def main(argv=None, store=None, final: bool = False) -> int:
    """Run the join. Both outputs stay on /dev/null from here on, and the answer goes to the descriptor that was kept.

    final is for the command line: the process then ends at once, without its exit handlers, so that nothing which a
    thread, an exit handler, a finaliser or buffered C output writes later can reach the public log. Without it the
    outputs come back after the answer, which is for tests that call main in their own process.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("date", help="the night, as YYYY-MM-DD")
    options = parser.parse_args(argv)
    kept = _nowhere()
    try:
        answer = _join(options.date, store)
    except BaseException:
        answer = "not_written"
    code = 0 if isinstance(answer, list) else 1
    text = (answer if isinstance(answer, str) else "\n".join(answer)) + "\n"
    if final:
        os.write(kept[0], text.encode())
        os._exit(code)
    sys.stdout.flush()
    sys.stderr.flush()
    for number, output in enumerate(kept, 1):
        os.dup2(output, number)
        os.close(output)
    sys.stdout.write(text)
    return code


if __name__ == "__main__":
    raise SystemExit(main(final=True))
