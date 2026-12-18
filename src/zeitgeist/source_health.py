"""Which feeds gave something new tonight, who stands in for a broken one, and when a person must act.

Two switches, both off by default. ZEITGEIST_SOURCE_HEALTH records and changes no post. ZEITGEIST_STAND_INS lets a
reserve feed of the same kind take a broken feed's place. Feeds are free to read, so a failing one is tried again
every night and counts as healthy the first night it works.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from . import owner_alert
from .collectors import TIER_WEIGHTS, _resolve_source_tier
from .intake import LOG_DOCUMENT, switch_on

logger = logging.getLogger(__name__)

HEALTH = "ZEITGEIST_SOURCE_HEALTH"
STAND_INS = "ZEITGEIST_STAND_INS"
QUIET_DAYS = 30
ALERT_NIGHTS = 7
RESERVE_HOURS = 96  # as long as a world feed's posts are stored; an older link may be one such a feed brought
OK, QUIET, NO_DATES = "ok", "quiet since ", "no dates"
LIST = "account list"


def state(answer: Union[str, Sequence[Mapping[str, Any]]], now: datetime) -> str:
    """"ok", or in a few words why the feed gave nothing new. An empty answer is a failure, not a quiet night."""
    if isinstance(answer, str) or not answer:
        return answer or "empty"
    stamp = lambda days: (now + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    # A date more than a day ahead is a mistake and says nothing about the feed.
    dated = [str(row["published_at"]) for row in answer
             if row.get("date_known") is not False and str(row["published_at"]) <= stamp(1)]
    if not dated:
        return NO_DATES
    newest = max(dated)
    return OK if newest >= stamp(-QUIET_DAYS) else QUIET + newest[:10]


def read_feeds(config: Mapping[str, Any], now: datetime, fetch: Callable[..., List[Dict[str, Any]]],
               ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Tonight's feed posts, and what to log about the feeds (None when off, or when the check fails).

    The posts are exactly the collector's unless reserves may stand in.
    """
    stand = switch_on(STAND_INS)
    if not (stand or switch_on(HEALTH)):
        return fetch(config), None
    answers: Dict[str, Any] = {}
    rows = fetch(config, answers_out=answers)
    try:
        states = {name: state(answer, now) for name, answer in answers.items()}
        log = {"feeds": _not_ok(states)}
    except Exception as exc:
        logger.warning("Feed health not checked: %s", type(exc).__name__)
        return rows, None
    if not stand:
        return rows, log
    try:
        kept, more = _let_stand_in(config, rows, states, now, fetch)
        return kept, {"feeds": _not_ok(states), **more}
    except Exception as exc:
        logger.warning("No feed was replaced: %s", type(exc).__name__)
        return rows, log


def _not_ok(states: Mapping[str, str]) -> Dict[str, str]:
    return {name: why for name, why in states.items() if why != OK}


def reserve_feeds(config: Mapping[str, Any]) -> List[Dict[str, Any]]:
    return [feed for group in config.get("reserve_feeds") or () for feed in group.get("feeds") or ()]


def _let_stand_in(config: Mapping[str, Any], rows: List[Dict[str, Any]], states: Dict[str, str], now: datetime,
                  fetch: Callable[..., List[Dict[str, Any]]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """The posts with one reserve in the place of each broken feed, and who stands in for whom.

    Reserves are read every night, so a dead one is noticed, but in a call of their own: the collector drops
    repeated links, and a reserve must never push out a post of a chosen feed. One with nothing new is passed over.
    """
    answers: Dict[str, Any] = {}
    reserves = reserve_feeds(config)
    oldest = (now - timedelta(hours=RESERVE_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = [row for row in (fetch({**config, "feeds": reserves}, answers_out=answers) if reserves else [])
             if row["published_at"] >= oldest]
    senders = {row["source_id"] for row in found}
    states.update({name: state(answer, now) for name, answer in answers.items()})
    place: Dict[str, Mapping[str, Any]] = {}
    for group in config.get("reserve_feeds") or ():
        ready = [feed["id"] for feed in group["feeds"] if states[feed["id"]] == OK and feed["id"] in senders]
        down = [feed for feed in config["feeds"] if feed["id"] in group["for"] and broken(states[feed["id"]])]
        place.update(zip(ready, down))
    links = {row["url_hash"] for row in rows}
    added = [{**row, **_labels(place[row["source_id"]])} for row in found
             if row["source_id"] in place and row["url_hash"] not in links]
    return [*rows, *added], {"stand_ins": {name: feed["id"] for name, feed in place.items()}}


def _labels(feed: Mapping[str, Any]) -> Dict[str, Any]:
    """The side and the weight of the feed whose place is taken."""
    weight = TIER_WEIGHTS[feed["tier"]]
    return {"tier": feed["tier"], "source_tier": _resolve_source_tier(feed["tier"]), "bucket": feed["bucket"],
            "origin": feed["origin"], "weight": weight, "orbit_weight": weight}


def broken(status: str) -> bool:
    """A feed a person can repair: refused, no answer, unreadable or empty. A quiet writer or missing dates are not."""
    return status not in (OK, NO_DATES) and not status.startswith(QUIET)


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
    Another on the first night the account list could not be read, and no other until it has been.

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
        unread = newest.get("list") not in (None, "private", "public")
        paused = newest.get("instagram") == "not_requested"  # no account was asked, so none failed or recovered
        told = [name for name in document.get("told") or () if failing.get(name) or (unread and name == LIST)
                or (paused and name.startswith("accounts:"))]
        due = [name for name, count in failing.items() if count >= ALERT_NIGHTS and name not in told
               and not (paused and name.startswith("accounts:"))]
        sent = bool(due) and notify(stage="sources", code="sources-failing")
        kept = told + due if sent else told
        if unread and LIST not in told and notify(stage="sources", code="account-list-unreadable"):
            sent, kept = True, [*kept, LIST]
        if kept != (document.get("told") or []):
            store.save_calibration(LOG_DOCUMENT, {**document, "told": kept})
        return sent
    except Exception as exc:
        logger.warning("Failing sources not counted: %s", type(exc).__name__)
        return False
