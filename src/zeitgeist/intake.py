"""Which Instagram accounts are read each night, what a failed read does, and a private log of what was heard.

Every behavior here has its own switch and is off unless the variable is exactly "1". One is a number instead:
ZEITGEIST_FEEDS_ALONE is how many nights in a row the edition may go out when no recent Instagram post is left.
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from .orbit_roster import HANDLE

logger = logging.getLogger(__name__)

FALLBACK = "ZEITGEIST_INTAKE_FALLBACK"
PRIVATE_ORBIT = "ZEITGEIST_PRIVATE_ORBIT"
ANNOUNCEMENT_YIELDS = "ZEITGEIST_ANNOUNCEMENT_YIELDS"
LOG = "ZEITGEIST_INTAKE_LOG"
HEALTH = "ZEITGEIST_SOURCE_HEALTH"
ONE_VOICE = "ZEITGEIST_ONE_VOICE"
FEEDS_AS_WORLD = "ZEITGEIST_FEEDS_AS_WORLD"
FEEDS_ALONE = "ZEITGEIST_FEEDS_ALONE"
WITHOUT_INSTAGRAM = "ZEITGEIST_WITHOUT_INSTAGRAM"  # read by the spend check, and only with FALLBACK
STORED_POSTS = "ZEITGEIST_REHEARSE_ON_STORED_POSTS"  # set by scripts/cloud_night.py rehearse, never by a workflow
SWITCHES = (FALLBACK, PRIVATE_ORBIT, ANNOUNCEMENT_YIELDS, LOG, ONE_VOICE, FEEDS_AS_WORLD, FEEDS_ALONE,
            WITHOUT_INSTAGRAM)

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


def without_instagram(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether a night may go on when the Instagram service can't be confirmed: only when stored posts may stand in."""
    return switch_on(WITHOUT_INSTAGRAM, environ) and switch_on(FALLBACK, environ)


def on_stored_posts(environ: Optional[Mapping[str, str]] = None) -> bool:
    """Whether this is a rehearsal in the cloud, which reads no Instagram and so leaves the service's credit to the real nights.
    Only a rehearsal's own store counts, so a real night can't lose its posts to this switch."""
    environ = os.environ if environ is None else environ
    return switch_on(STORED_POSTS, environ) and environ.get("FIRESTORE_COLLECTION_PREFIX", "").startswith("staging_cloud_")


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


def _last_good(document: Mapping[str, Any]) -> Optional[Tuple[str, List[str]]]:
    """The newest usable list in the private log, with its night. A damaged one is passed over for an older one."""
    lists = {date: night["accounts"] for date, night in (document.get("nights") or {}).items()
             if isinstance(night, dict) and night.get("list") == "private" and isinstance(night.get("accounts"), dict)}
    saved = document.get("last_good")
    if isinstance(saved, dict) and isinstance(saved.get("date"), str) and isinstance(saved.get("accounts"), list):
        lists.setdefault(saved["date"], saved["accounts"])
    named = {date: _names(list(accounts)) for date, accounts in lists.items()}
    return max(((date, names) for date, names in named.items() if names and all(map(HANDLE.fullmatch, names))), default=None)


def last_good_accounts(store: Any) -> Optional[Tuple[str, List[str]]]:
    """The newest night whose list was read cleanly, and its accounts; None without one."""
    try:
        return _last_good(store.load_calibration(LOG_DOCUMENT) or {})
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


def as_world(rows: Iterable[Any]) -> Iterable[Any]:
    """The rows with every orbit feed counted as the wider world, so that only Instagram accounts are the orbit.

    Rows are stored with the labels in the configuration and changed only when they are read. A stored post moves
    on the first night, and switching off brings everything back.
    """
    if not switch_on(FEEDS_AS_WORLD):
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


def mostly_announces(group: Any) -> bool:
    return 2 * sum(announces(item) for item in group.items) > len(group.items)


def yield_first_place(groups: List[Any]) -> List[Any]:
    """The same groups; when most of the first one's posts announce something, the next that does not leads.

    Only the first five can lead, so the word step still sees the same five.
    """
    lead = next((index for index, group in enumerate(groups[:5]) if not mostly_announces(group)), 0)
    return [groups[lead], *groups[:lead], *groups[lead + 1:]] if lead else groups


def nights_on_feeds_alone() -> int:
    """How many nights in a row may go out without a recent Instagram post: at most 99, and none without the log that
    counts them and the switch that mails the owner about them."""
    value = os.environ.get(FEEDS_ALONE, "")
    return int(value) if re.fullmatch("[0-9]{1,2}", value) and switch_on(LOG) and switch_on(HEALTH) else 0


def night_on_feeds_alone(store: Any, date: str) -> int:
    """Which night in a row this one is. It goes on counting while the edition waits, so a stop stays a stop."""
    nights = (store.load_calibration(LOG_DOCUMENT) or {}).get("nights") or {}
    earlier = max((night for night in nights if night < date), default=None)
    return 1 + (nights[earlier].get("feeds_alone") or 0 if earlier else 0)


def _account(row: Mapping[str, Any]) -> str:
    return str(row.get("source_id") or "").partition("_ig_")[2]


def log_night(
    store: Any, date: str, *, chosen: Sequence[str], asked: Iterable[str], posts: Sequence[Mapping[str, Any]],
    failed: Set[str], rows: Iterable[Mapping[str, Any]], health: Mapping[str, Any], reason: Optional[str], source: str,
    feeds: Optional[Mapping[str, Any]] = None,
) -> bool:
    """Add the night to the private log and say whether it was stored. Never raises; a failure is named by its type only."""
    try:
        document = store.load_calibration(LOG_DOCUMENT) or {}
        nights = dict(document.get("nights") or {})
        # Kept apart from the nights: a second run that day, or sixty bad nights, must not lose it.
        good = (date, list(chosen)) if source == "private" and chosen else _last_good(document)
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
            **(feeds or {}),
        }
        kept = dict(sorted(nights.items())[-LOG_NIGHTS:])
        saved = {"last_good": {"date": good[0], "accounts": good[1]}} if good else {}
        store.save_calibration(LOG_DOCUMENT, {**document, "schema_version": 1, "nights": kept, **saved})
        return True
    except Exception as exc:
        logger.warning("Intake log not written: %s", type(exc).__name__)
        return False
