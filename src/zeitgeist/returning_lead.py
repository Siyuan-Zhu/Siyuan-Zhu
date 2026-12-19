"""A theme that led within the last seven nights leads again only when it has a new post.

Two switches use the rule. The trial (ZEITGEIST_RETURNING_LEAD_TRIAL) changes nothing in the edition: after it is
published, the run record says how many posts the published lead shares with earlier leads and which theme the rule
would have led with, and the log gets one line with a number of posts and a date. The live rule (ZEITGEIST_RETURNING_LEAD)
takes the themes with nothing new out of what the Director is shown, in the edition and in the private run.
Both log one numbers-only line with the seconds and records of the read of earlier nights.
"""

from __future__ import annotations

import re
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from . import own_group, run_record, second_publisher

TRIAL = "ZEITGEIST_RETURNING_LEAD_TRIAL"
RECORD = "returning_lead"
NIGHTS = 7
# The live rule: its own switch, the key of its block in the record, and the time its read of earlier nights may take.
LIVE = "ZEITGEIST_RETURNING_LEAD"
LIVE_RECORD = "returning_live"
READ_SECONDS = 10.0
READ_THREAD = "returning-live-read"
THIN_CHARACTERS = 100
_LINK, _HASHTAG, _MENTION = (re.compile(pattern) for pattern in (r"https?://[!-~]+|www\.[!-~]+", r"#\w+", r"@[A-Za-z0-9._]+"))


def _published_posts(record: Mapping[str, Any], themes: Sequence[Any] = ()) -> Optional[Set[str]]:
    """The posts behind the published word: those of its theme, or of every theme of its link. None when one is missing.

    A record stores five themes. Tonight `themes` gives the others, and the posts found are stored for later nights:
    first the trial's, then the live rule's own, then those of the stored themes.
    """
    tests = record.get("tests")
    for key in (RECORD, LIVE_RECORD):
        stored = (tests.get(key) if isinstance(tests, Mapping) else None)
        stored = stored.get("published_posts") if isinstance(stored, Mapping) else None
        if stored and isinstance(stored, list):
            return set(stored)
    posts = {group["cluster_id"]: {*(group.get("item_hashes") or ()), *(group.get("instagram_item_hashes") or ())}
             for group in record.get("groups") or ()}
    posts.update((str(theme.cluster_id), _posts(theme)) for theme in themes)
    chosen = record.get("chosen_cluster_id")
    members = next((link["member_ids"] for link in record.get("links") or () if link["link_id"] == chosen), [chosen])
    return set().union(*(posts[member] for member in members)) if members and all(m in posts for m in members) else None


def _posts(theme: Any) -> Set[str]:
    return {str(item.url_hash) for item in theme.items}


def _earlier_leads(store: Any, date_iso: str, stats: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[Set[str]]]:
    """The posts behind the published word of each of the last seven nights, or None where they cannot be told.

    Of several runs on a night, only the last counts. `stats` gets the seconds the store's read took and the
    number of records it gave.
    """
    stats = {} if stats is None else stats
    stats.update(seconds=0.0, records=None, started_at=time.monotonic())
    night = date.fromisoformat(date_iso[:10])
    days = {(night - timedelta(days=back)).isoformat() for back in range(1, NIGHTS + 1)}
    last: Dict[str, Mapping[str, Any]] = {}
    started = time.monotonic()
    try:
        records = list(store.load_run_records(kind="daily_run", limit=run_record.PRUNE_LOAD_LIMIT))  # newest first
    finally:
        stats["seconds"] = time.monotonic() - started
    stats["records"] = len(records)
    for record in records:
        if isinstance(record, Mapping) and isinstance(record.get("date"), str) and record["date"] in days:
            last.setdefault(record["date"], record)
    return {day: _lead_or_none(record) for day, record in last.items()}


def _lead_or_none(record: Mapping[str, Any]) -> Optional[Set[str]]:
    """One night's posts, or None when this one record is odd: it must not spoil the other nights."""
    try:
        return _published_posts(record)
    except Exception:
        return None


def check(themes: Sequence[Any], store: Any, date_iso: str, run_id: str,
          stats: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """What the published lead shares with earlier leads, and the rule's lead. Never raises; a failure is named by its type.

    The rule leads with the first theme, in today's order, that has a post no earlier lead had. When there is none,
    today's first theme stays. `leads` names each rule's theme, with None for a rule whose own trial gave no lead.
    """
    stats = {} if stats is None else stats
    try:
        tonight = store.load_run_record(run_id)
        published = _published_posts(tonight, themes)
        if published is None:
            raise LookupError("The record does not say which theme was published")
        found = _earlier_leads(store, date_iso, stats)
        earlier = {day: posts for day, posts in found.items() if posts}
        used = set().union(*earlier.values())
        new = next((theme for theme in themes if not _posts(theme) <= used), None)
        lead = themes[0] if new is None else new
        shared = {day: len(published & posts) for day, posts in earlier.items()}
        two = (tonight.get("second_publisher") or {}).get("rule") or {}
        once = (tonight["tests"].get(second_publisher.ONCE) or {}).get("lead") or {}
        return {
            "status": "ok", "reason": None, "changed": lead is not themes[0],
            "read_seconds": stats["seconds"], "records": stats["records"],
            "why": "no_new_theme" if new is None else "same_theme" if new is themes[0] else "nothing_new",
            "earlier_nights": sorted(earlier), "unresolved_nights": sorted(set(found) - set(earlier)),
            "published_posts": sorted(published), "shares": {day: count for day, count in shared.items() if count},
            "lead": run_record._group(next(rank for rank, theme in enumerate(themes, 1) if theme is lead), lead),
            "leads": {"published": tonight["chosen_cluster_id"], "today": str(themes[0].cluster_id),
                      "returning_lead": str(lead.cluster_id), "second_publisher": two.get("cluster_id"),
                      second_publisher.ONCE: once.get("cluster_id")},
        }
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__, "changed": None, "why": None, "earlier_nights": None,
                "unresolved_nights": None, "published_posts": None, "shares": None, "lead": None, "leads": None,
                "read_seconds": stats.get("seconds"), "records": stats.get("records")}


def line(block: Mapping[str, Any]) -> str:
    """The log's line. The log is public, so it names no post, account or theme."""
    if block["status"] != "ok":
        return f"returning_lead=failed error_class={block['reason']}"
    if not block["shares"]:
        return f"This lead shares no post with the leads of the last {NIGHTS} nights ({len(block['earlier_nights'])} found)."
    day, count = max(block["shares"].items(), key=lambda entry: (entry[1], entry[0]))
    return f"This lead shares {count} post{'' if count == 1 else 's'} with the lead of {day}."


def read_line(block: Mapping[str, Any]) -> str:
    """How long the read of earlier nights took and how many records it gave: numbers only, in the public log."""
    seconds, records = block.get("read_seconds"), block.get("records")
    return f"returning_read seconds={float(seconds or 0.0):.1f} records={'none' if records is None else records}"


def read(store: Any, date_iso: str, seconds: Optional[float] = None,
         stats: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[Set[str]]]:
    """The posts behind each earlier lead, read within a time limit. Raises TimeoutError, or what the store raised.

    `stats` gets the seconds the read took, to its end or to the limit, and the records it gave (None when it failed).
    """
    box: Dict[str, Any] = {}
    stats = {} if stats is None else stats
    stats.update(seconds=0.0, records=None)
    started = time.monotonic()

    def look() -> None:
        try:
            box["found"] = _earlier_leads(store, date_iso, box)
        except Exception as exc:
            box["error"] = exc

    finished = own_group.run_with_budget(look, READ_SECONDS if seconds is None else seconds, name=READ_THREAD)
    stats["seconds"] = time.monotonic() - started
    if not finished:
        raise TimeoutError("The earlier nights were not read in time")
    stats["records"] = box["records"]
    if "error" in box:
        raise box["error"]
    return box["found"]


def is_new(group: Any, found: Mapping[str, Optional[Set[str]]]) -> bool:
    """True when a theme, link or extra group has a post that no earlier lead had."""
    used = set().union(*(posts for posts in found.values() if posts))
    return not _posts(group) <= used


def characters(theme: Any) -> int:
    """How much there is to read in a theme: the characters of its different texts.

    A post's text is its title and summary, once when the summary holds the title. Links, account names and
    hashtags are not counted, and a text that another post of the theme already holds, or is part of, counts once.
    """
    texts: List[str] = []
    for item in theme.items:
        title, summary = (str(getattr(item, key, "") or "").strip() for key in ("title", "summary"))
        text = summary if title.rstrip(".… ") in summary else f"{title}. {summary}".strip(". ")
        texts.append(" ".join(_MENTION.sub("", _HASHTAG.sub("", _LINK.sub("", text))).split()))
    seen: List[str] = []
    for text in sorted(texts, key=len, reverse=True):  # longest first, so that the order of the posts does not matter
        if text and not any(text in other for other in seen):
            seen.append(text)
    return sum(len(text) for text in seen)


def _offered(shown: Sequence[Any], themes: Sequence[Any]) -> List[Dict[str, Any]]:
    """The themes the Director is offered, each with its rank in today's order."""
    rank = {id(theme): number for number, theme in enumerate(themes, 1)}
    return [{"cluster_id": str(theme.cluster_id), "rank": rank[id(theme)]} for theme in shown[:run_record.MAX_GROUPS]]


def apply(themes: Sequence[Any], found: Mapping[str, Optional[Set[str]]]) -> Tuple[List[Any], Dict[str, Any]]:
    """The themes to show, in today's order, and the record's block. When none is new, today's list stays.

    STOPGAP, until the test for a "weak" theme replaces it: when taking out old themes makes another theme first
    and that one has fewer than THIN_CHARACTERS to read, it is left out as well, and so on until the first has
    enough. A thin theme further down stays, and so does a night whose own first theme is thin: only what this rule
    causes is guarded. When every new theme is thin, today's list stays (status "all_thin", the counts in "thin").
    Each theme left out is named in "taken_out" with its reason, "old" or "thin", and for a thin one its count.
    """
    new = [theme for theme in themes if is_new(theme, found)]
    block: Dict[str, Any] = {
        "status": "ok", "reason": None, "taken_out": [],
        "earlier_nights": sorted(day for day, posts in found.items() if posts),
        "unresolved_nights": sorted(day for day, posts in found.items() if not posts),
    }
    if not new:
        return list(themes), {**block, "status": "no_new_theme", "shown": _offered(themes, themes)}
    shown, thin = list(new), {}
    if shown[0] is not themes[0]:
        while shown and characters(shown[0]) < THIN_CHARACTERS:
            first = shown.pop(0)
            thin[id(first)] = characters(first)
    rows = [{"cluster_id": str(theme.cluster_id), "rank": rank, "commission_score": float(theme.commission_score)}
            for rank, theme in enumerate(themes, 1)]
    if not shown:
        return list(themes), {**block, "status": "all_thin", "shown": _offered(themes, themes), "thin": [
            {**row, "characters": thin[id(theme)]} for row, theme in zip(rows, themes) if id(theme) in thin]}
    for row, theme in zip(rows, themes):
        if id(theme) in thin:
            block["taken_out"].append({**row, "reason": "thin", "characters": thin[id(theme)]})
        elif not any(theme is kept for kept in shown):
            block["taken_out"].append({**row, "reason": "old"})
    block["shown"] = _offered(shown, themes)
    return shown, block


def live(store: Any, themes: Sequence[Any], date_iso: str) -> Tuple[List[Any], Dict[str, Any]]:
    """The themes to show tonight and the block for the record. Never raises; on a failed read today's themes stay."""
    stats: Dict[str, Any] = {}
    try:
        shown, block = apply(themes, read(store, date_iso, stats=stats))
    except Exception as exc:
        shown, block = list(themes), failed(exc)
    return shown, {**block, "read_seconds": stats.get("seconds"), "records": stats.get("records")}


def remember(block: Dict[str, Any], record: Mapping[str, Any], themes: Sequence[Any]) -> Dict[str, Any]:
    """The block with the posts behind the published lead, which the next nights read. None when they cannot be told."""
    try:
        posts = _published_posts(record, themes)
    except Exception:
        posts = None
    return {**block, "published_posts": None if posts is None else sorted(posts)}


def failed(exc: BaseException) -> Dict[str, Any]:
    """The block for a read that failed: today's themes stay, and the type of the error is named."""
    return {"status": "failed", "reason": type(exc).__name__, "taken_out": [], "shown": None,
            "earlier_nights": None, "unresolved_nights": None}


def live_line(block: Mapping[str, Any]) -> str:
    """The log's line: a number, or the type of the error. The log is public."""
    if block["status"] == "failed":
        return f"returning_live=failed error_class={block['reason']}"
    return f"returning_live taken_out={len(block['taken_out'])}"
