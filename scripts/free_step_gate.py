"""The gate of the free steps: refuse only during the edition window, 02:45 to 08:00 in New York.

Free steps ask no paid model: the title filter (stored votes and bge on the runner) and the music run's title list
alone (the Jamendo catalogue). They share the edition's queue, so they keep out of its window and nothing more; they do
not wait for today's edition on main. Paid steps keep their own gate in the workflow. Standard library only: it runs
before anything is installed.
"""
from __future__ import annotations

import datetime
import sys
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")
WINDOW_START = datetime.time(2, 45)
WINDOW_END = datetime.time(8, 0)


def refusal(now: datetime.datetime) -> str | None:
    """The refusal for a run started at now, or None. The window holds its start and not its end."""
    clock = now.astimezone(NEW_YORK).time()
    if WINDOW_START <= clock < WINDOW_END:
        return f"refused: it is {WINDOW_START:%H:%M} to {WINDOW_END:%H:%M} in New York, the edition window"
    return None


def main() -> None:
    reason = refusal(datetime.datetime.now(NEW_YORK))
    if reason:
        sys.exit(reason)


if __name__ == "__main__":
    main()
