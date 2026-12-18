"""Which Instagram accounts are read each night, what a failed read does, and a private log of what was heard.

Every behavior here has its own switch and is off unless the variable is exactly "1".
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .orbit_roster import HANDLE
from .run_record import FEEDS_ONLY, WITHOUT_INSTAGRAM, is_instagram_item

logger = logging.getLogger(__name__)

FALLBACK = "ZEITGEIST_INTAKE_FALLBACK"
PRIVATE_ORBIT = "ZEITGEIST_PRIVATE_ORBIT"
ANNOUNCEMENT_YIELDS = "ZEITGEIST_ANNOUNCEMENT_YIELDS"
LOG = "ZEITGEIST_INTAKE_LOG"
ONE_VOICE = "ZEITGEIST_ONE_VOICE"
FEEDS_AS_WORLD = "ZEITGEIST_FEEDS_AS_WORLD"
SWITCHES = (FALLBACK, PRIVATE_ORBIT, ANNOUNCEMENT_YIELDS, LOG, ONE_VOICE, FEEDS_AS_WORLD, WITHOUT_INSTAGRAM)

ACCOUNTS_DOCUMENT = "orbit_accounts"
LOG_DOCUMENT = "intake_log"
# The approved Apify request is at most 20 accounts. Chosen accounts go first and take turns: the counter moves
# 8 places a night, so with up to 28 of them nobody waits two nights, and the 3 days asked for cover the gap.
ACCOUNTS_A_NIGHT = 20
POSTS_PER_ACCOUNT = 3
NEWER_THAN = "3 days"
LOG_NIGHTS = 60
SILENT_NIGHTS = 14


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
        logger.warning("Private account list unavailable (%s)", type(exc).__name__)
        return None


def last_good_accounts(store: Any) -> Optional[Tuple[str, List[str]]]:
    """The newest night in the private log whose list was read cleanly, and its accounts; None without one."""
    try:
        nights = (store.load_calibration(LOG_DOCUMENT) or {}).get("nights") or {}
        clean = {date: _names(list(night["accounts"])) for date, night in nights.items()
                 if night.get("list") == "private" and night.get("accounts")}
        if not clean:
            return None
        date = max(clean)
        if not all(HANDLE.fullmatch(name) for name in clean[date]):
            raise ValueError("The logged list holds a malformed name")
        return date, clean[date]
    except Exception as exc:
        logger.warning("No earlier account list could be used (%s)", type(exc).__name__)
        return None


def voices(store: Any) -> Dict[str, str]:
    """For each account that shares a publisher, the one source id they all count as; empty with the switch off.

    "publishers" in the private document gives each group a name and a list of its accounts. It is not a list of
    lists, because Firestore stores none. If the groups cannot be used, every account counts by itself, as with
    the switch off. An account in two groups is a typing mistake and refuses them all.
    """
    if not switch_on(ONE_VOICE):
        return {}
    try:
        publishers = (store.load_calibration(ACCOUNTS_DOCUMENT) or {}).get("publishers", {})
        groups = [_names(group) for group in publishers.values()]
        names = [name for group in groups for name in group]
        if len(set(names)) != len(names) or not all(HANDLE.fullmatch(name) for name in names):
            raise ValueError("A publisher group holds a malformed or repeated name")
        return {f"{tier}_ig_{name}": f"o3_ig_{group[0]}" for group in groups for name in group for tier in ("o3", "o4")}
    except Exception as exc:
        logger.warning("Publisher groups unavailable (%s); every account counts by itself", type(exc).__name__)
        return {}


def left_out(row: Any) -> bool:
    """True for a stored Instagram post on a night without Instagram. It stays stored, so switching off brings it back."""
    return switch_on(WITHOUT_INSTAGRAM) and is_instagram_item(row)


def public_words(text: str) -> str:
    """The text without its claim that the personal orbit was read, on a night without Instagram."""
    if not switch_on(WITHOUT_INSTAGRAM):
        return text
    return re.sub(r"(40% )?personal orbit (and |· )?", "", text, flags=re.I)


def as_world(rows: Iterable[Any]) -> Iterable[Any]:
    """The rows with every orbit feed counted as the wider world, so that only Instagram accounts are the orbit.

    Rows are stored with the labels in the configuration and changed only when they are read. A stored post moves
    on the first night, and switching off brings everything back. On a night without Instagram the feeds are the orbit.
    """
    if not switch_on(FEEDS_AS_WORLD) or switch_on(WITHOUT_INSTAGRAM):
        return rows
    world = {"bucket": "MACRO", "tier": "M1", "source_tier": "MACRO", "origin": "curated_M1_M3",
             "weight": 1.0, "orbit_weight": 1.0}
    return [{**row, **world} if isinstance(row, dict) and str(row.get("bucket") or "").upper() == "ORBIT"
            and "_ig_" not in str(row.get("source_id") or "") and row.get("origin") != "offline_demo" else row
            for row in rows]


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


def log_night(
    store: Any, date: str, *, chosen: Sequence[str], asked: Iterable[str], posts: Sequence[Mapping[str, Any]],
    failed: Set[str], rows: Iterable[Mapping[str, Any]], health: Mapping[str, Any], reason: Optional[str], source: str,
    feeds: Optional[Mapping[str, Any]] = None,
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
        # Stored posts run out during a pause in reading Instagram, so silence is counted anew after one.
        paused = max((night for night in nights if nights[night].get("instagram") == "not_requested"), default="")
        seen = Counter(name for night in nights if night > paused for name in nights[night].get("accounts") or ())
        sides = Counter(str(row.get("bucket") or "").upper() for row in rows)
        nights[date] = {
            "instagram": result, "reason": reason, "list": source,
            "skipped_records": health.get("instagram_skipped_record_count", 0),
            "accounts": {name: status(name) for name in chosen},
            "silent": [name for name in chosen if result != "not_requested" and name not in stored
                       and seen[name] >= SILENT_NIGHTS],
            "orbit": sides["ORBIT"], "world": sides["MACRO"],
            "groups": dict(Counter(str(row.get("tier") or row.get("source_tier") or "unknown") for row in rows)),
            **(feeds or {}),
        }
        kept = dict(sorted(nights.items())[-LOG_NIGHTS:])
        clean = max((night for night in nights if nights[night].get("list") == "private"), default=date)
        kept.setdefault(clean, nights[clean])  # last_good_accounts needs it, however long ago it was
        store.save_calibration(LOG_DOCUMENT, {**document, "schema_version": 1, "nights": kept})
    except Exception as exc:
        logger.warning("Intake log not written: %s", type(exc).__name__)
