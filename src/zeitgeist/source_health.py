"""Which feeds gave something new tonight, and when a person must act. Off by default; it changes no post.

Feeds are free to read, so a failing one is tried again every night and counts as healthy the first night it works.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from . import owner_alert
from .intake import LOG_DOCUMENT, switch_on

logger = logging.getLogger(__name__)

HEALTH = "ZEITGEIST_SOURCE_HEALTH"
QUIET_DAYS = 30
ALERT_NIGHTS = 7
OK, QUIET = "ok", "quiet since "


def state(answer: Union[str, Sequence[Mapping[str, Any]]], now: datetime) -> str:
    """"ok", or in a few words why the feed gave nothing new. An empty answer is a failure, not a quiet night."""
    if isinstance(answer, str) or not answer:
        return answer or "empty"
    stamp = lambda days: (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # A date more than a day ahead is a mistake and says nothing about the feed.
    dated = [str(row["published_at"]) for row in answer
             if row.get("date_known") is not False and str(row["published_at"]) <= stamp(1)]
    if not dated:
        return "no dates"
    newest = max(dated)
    return OK if newest >= stamp(-QUIET_DAYS) else QUIET + newest[:10]


def read_feeds(config: Mapping[str, Any], now: datetime, fetch: Callable[..., List[Dict[str, Any]]],
               ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Tonight's feed posts as the collector gives them, and what to log (None when off, or when the check fails)."""
    if not switch_on(HEALTH):
        return fetch(config), None
    answers: Dict[str, Any] = {}
    rows = fetch(config, answers_out=answers)
    try:
        states = {name: state(answer, now) for name, answer in answers.items()}
        return rows, {"feeds": {name: why for name, why in states.items() if why != OK}}
    except Exception as exc:
        logger.warning("Feed health not checked: %s", type(exc).__name__)
        return rows, None


def broken(status: str) -> bool:
    """A feed a person can repair: refused, no answer, unreadable or empty. A quiet writer or missing dates are not."""
    return status not in (OK, "no dates") and not status.startswith(QUIET)


def nights_failing(nights: Mapping[str, Mapping[str, Any]], part: str, name: str) -> int:
    """For how many nights in a row, up to the newest, a feed or an account has failed.

    A night on which an account was not read is passed over. A night without a health record ends the count.
    """
    count = 0
    for date in sorted(nights, reverse=True):
        if part == "accounts":
            status = (nights[date].get("accounts") or {}).get(name)
            if status == "not-read":
                continue
            down = status == "failed"
        else:
            down = broken((nights[date].get("feeds") or {}).get(name, OK))
        if not down:
            break
        count += 1
    return count


def tell_owner(store: Any, notify: Callable[..., bool] = owner_alert.notify) -> bool:
    """One private email when a source has failed seven nights in a row, and no other until it has worked again.

    The log keeps who was told about, so a second run on the same date or a night without a reading sends nothing.
    That is written after sending: if the write fails, a second email is better than none. No source is named.
    """
    if not switch_on(HEALTH):
        return False
    try:
        document = store.load_calibration(LOG_DOCUMENT) or {}
        nights = document.get("nights") or {}
        newest = nights[max(nights)] if nights else {}
        failing = {f"{part}:{name}": nights_failing(nights, part, name)
                   for part in ("feeds", "accounts") for name in newest.get(part) or ()}
        told = [name for name in document.get("told") or () if failing.get(name)]
        due = [name for name, count in failing.items() if count >= ALERT_NIGHTS and name not in told]
        sent = bool(due) and notify(stage="sources", code="sources-failing")
        kept = told + due if sent else told
        if kept != (document.get("told") or []):
            store.save_calibration(LOG_DOCUMENT, {**document, "told": kept})
        return sent
    except Exception as exc:
        logger.warning("Failing sources not counted: %s", type(exc).__name__)
        return False
