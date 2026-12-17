"""Which Instagram accounts are read each night, what a failed read does, and a private log of what was heard.

Every behavior here has its own switch and is off unless the variable is exactly "1".
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .orbit_roster import HANDLE

logger = logging.getLogger(__name__)

FALLBACK = "ZEITGEIST_INTAKE_FALLBACK"
PRIVATE_ORBIT = "ZEITGEIST_PRIVATE_ORBIT"
ANNOUNCEMENT_YIELDS = "ZEITGEIST_ANNOUNCEMENT_YIELDS"
LOG = "ZEITGEIST_INTAKE_LOG"
NEW_ACCOUNTS_WAIT = "ZEITGEIST_NEW_ACCOUNTS_WAIT"
SWITCHES = (FALLBACK, PRIVATE_ORBIT, ANNOUNCEMENT_YIELDS, LOG, NEW_ACCOUNTS_WAIT)

ACCOUNTS_DOCUMENT = "orbit_accounts"
LOG_DOCUMENT = "intake_log"
# The approved Apify request is at most 20 accounts. Chosen accounts go first and take turns: the counter moves
# 8 places a night, so with up to 28 of them nobody waits two nights, and the 3 days asked for cover the gap.
ACCOUNTS_A_NIGHT = 20
POSTS_PER_ACCOUNT = 3
NEWER_THAN = "3 days"
LOG_NIGHTS = 60
SILENT_NIGHTS = 14
# The score compares an account's last days with its last 14, so it cannot judge one followed for less.
WAIT_DAYS = 14


def switch_on(name: str, environ: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if environ is None else environ).get(name) == "1"


def _names(value: Any) -> List[str]:
    if not isinstance(value, list):
        raise ValueError("The account list is not a list")
    return list(dict.fromkeys(str(name).strip().lstrip("@").lower() for name in value))


def private_accounts(store: Any) -> Optional[Tuple[List[str], Set[str]]]:
    """The chosen accounts and the block list from the private document, or None when it cannot be used.

    One malformed chosen name refuses the whole list, so a typing mistake is noticed. The block list may hold
    words that are no account, such as part of a post's address. The job log is public: it gets no name.
    """
    try:
        document = store.load_calibration(ACCOUNTS_DOCUMENT)
        chosen = _names(document["handles"])
        if not chosen or not all(HANDLE.fullmatch(name) for name in chosen):
            raise ValueError("The account list is empty or holds a malformed name")
        return chosen, set(_names(document.get("blocklist", [])))
    except Exception as exc:
        logger.warning("Private account list unavailable (%s); using the public list", type(exc).__name__)
        return None


_CLOCK = re.compile(r"\b\d{1,2}(:\d{2})?\s?(am|pm|a\.m\.|p\.m\.)(?![a-z])", re.I)
_INVITES = re.compile(
    r"\b(join us|you.re invited|invite (your|a) friend|rsvp|doors open at"
    r"|see you (there|tomorrow|sunday|this|soon|in the house)"
    r"|can(no|.)t wait to (see|worship|come together|be in)"
    r"|tickets?\b.{0,40}\b(now|available|on sale|bio)|(now playing|opens|only) in (select )?theaters"
    r"|register (now|today|at)|service times|services? starts?|worship starts)\b", re.I)
_VERSION = re.compile(r"(v?\d+\.\d+[\w.\-]*|[\w\-]+==\d[\w.]*)", re.I)


def announces(item: Any) -> bool:
    """True when a post gives a clock time, invites or sells, or is titled with only a version number."""
    title, summary = (str((item.get(key) if isinstance(item, dict) else getattr(item, key, "")) or "").strip()
                      for key in ("title", "summary"))
    text = f"{title} {summary}"
    return bool(_VERSION.fullmatch(title) or _CLOCK.search(text) or _INVITES.search(text))


def yield_first_place(groups: List[Any]) -> List[Any]:
    """The same groups; when most of the first one's posts announce something, the next that does not leads.

    Only the first five can lead, so the word step still sees the same five.
    """
    def mostly_announces(group: Any) -> bool:
        return 2 * sum(announces(item) for item in group.items) > len(group.items)

    lead = next((index for index, group in enumerate(groups[:5]) if not mostly_announces(group)), 0)
    return [groups[lead], *groups[:lead], *groups[lead + 1:]] if lead else groups


def _account(row: Mapping[str, Any]) -> str:
    return str(row.get("source_id") or "").partition("_ig_")[2]


def new_sources(store: Any, now: datetime, config: Mapping[str, Any]) -> Set[str]:
    """Source ids of the chosen accounts first logged less than 14 days ago; none with the switch off.

    An account taken off the private list and added again starts anew. Accounts on the public list were followed
    before the log began, so they are never new. If the log cannot be read, no account is treated as new, as with
    the switch off. Both prefixes are given, because the engine may have found an account before it was chosen.
    """
    if not switch_on(NEW_ACCOUNTS_WAIT):
        return set()
    try:
        known = set(_names(config.get("curated_o3_instagram_handles") or []))
        first: Dict[str, str] = {}
        nights = (store.load_calibration(LOG_DOCUMENT) or {}).get("nights") or {}
        for date in sorted(nights):
            accounts = nights[date].get("accounts") or {}
            if nights[date].get("list") == "private":
                first = {name: since for name, since in first.items() if name in accounts}
            for name in accounts:
                first.setdefault(name, date)
        new = [name for name, date in first.items()
               if name not in known and (now.date() - datetime.fromisoformat(date).date()).days < WAIT_DAYS]
        return {f"{tier}_ig_{name}" for name in new for tier in ("o3", "o4")}
    except Exception as exc:
        logger.warning("New accounts not known (%s); every account counts in full", type(exc).__name__)
        return set()


def log_night(
    store: Any, date: str, *, chosen: Sequence[str], asked: Iterable[str], posts: Sequence[Mapping[str, Any]],
    failed: Set[str], rows: Iterable[Mapping[str, Any]], health: Mapping[str, Any], reason: Optional[str], source: str,
) -> None:
    """Add the night to the private log. Never raises; a failure is named by its type only."""
    try:
        document = store.load_calibration(LOG_DOCUMENT) or {}
        nights = dict(document.get("nights") or {})
        heard, asked, rows = {_account(post) for post in posts}, set(asked), list(rows)
        result = health.get("instagram")

        def status(name: str) -> str:
            if result == "unavailable" or name not in asked:
                return "not-read"
            return "read" if name in heard else "failed" if name in failed else "empty"

        stored = {_account(row) for row in rows}
        seen = Counter(name for night in nights.values() for name in night.get("accounts") or ())
        sides = Counter(str(row.get("bucket") or "").upper() for row in rows)
        nights[date] = {
            "instagram": result, "reason": reason, "list": source,
            "skipped_records": health.get("instagram_skipped_record_count", 0),
            "accounts": {name: status(name) for name in chosen},
            "silent": [name for name in chosen if name not in stored and seen[name] >= SILENT_NIGHTS],
            "orbit": sides["ORBIT"], "world": sides["MACRO"],
            "groups": dict(Counter(str(row.get("tier") or row.get("source_tier") or "unknown") for row in rows)),
        }
        kept = dict(sorted(nights.items())[-LOG_NIGHTS:])
        store.save_calibration(LOG_DOCUMENT, {"schema_version": 1, "nights": kept})
    except Exception as exc:
        logger.warning("Intake log not written: %s", type(exc).__name__)
