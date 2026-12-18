"""A theme that led within the last seven nights leads again only when it has a new post.

Only the trial uses the rule: with its switch on, the private run record says how many posts the published lead
shares with earlier leads and which theme the rule would have led with. Both are worked out after the edition is
published and change nothing in it. The log gets one line with a number of posts and a date.
"""

from __future__ import annotations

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


def _published_posts(record: Mapping[str, Any], themes: Sequence[Any] = ()) -> Optional[Set[str]]:
    """The posts behind the published word: those of its theme, or of every theme of its link. None when one is missing.

    A record stores five themes. Tonight `themes` gives the others, and the posts found are stored for later nights.
    """
    stored = ((record.get("tests") or {}).get(RECORD) or {}).get("published_posts")
    if stored:
        return set(stored)
    posts = {group["cluster_id"]: {*group["item_hashes"], *group["instagram_item_hashes"]}
             for group in record.get("groups") or ()}
    posts.update((str(theme.cluster_id), _posts(theme)) for theme in themes)
    chosen = record.get("chosen_cluster_id")
    members = next((link["member_ids"] for link in record.get("links") or () if link["link_id"] == chosen), [chosen])
    return set().union(*(posts[member] for member in members)) if members and all(m in posts for m in members) else None


def _posts(theme: Any) -> Set[str]:
    return {str(item.url_hash) for item in theme.items}


def _earlier_leads(store: Any, date_iso: str) -> Dict[str, Optional[Set[str]]]:
    """The posts behind the published word of each of the last seven nights, or None where they cannot be told.

    Of several runs on a night, only the last counts.
    """
    night = date.fromisoformat(date_iso[:10])
    days = {(night - timedelta(days=back)).isoformat() for back in range(1, NIGHTS + 1)}
    last: Dict[str, Mapping[str, Any]] = {}
    for record in store.load_run_records(kind="daily_run", limit=run_record.PRUNE_LOAD_LIMIT):  # newest first
        if record.get("date") in days:
            last.setdefault(record["date"], record)
    return {day: _published_posts(record) for day, record in last.items()}


def check(themes: Sequence[Any], store: Any, date_iso: str, run_id: str) -> Dict[str, Any]:
    """What the published lead shares with earlier leads, and the rule's lead. Never raises; a failure is named by its type.

    The rule leads with the first theme, in today's order, that has a post no earlier lead had. When there is none,
    today's first theme stays. `leads` names each rule's theme, with None for a rule whose own trial gave no lead.
    """
    try:
        tonight = store.load_run_record(run_id)
        published = _published_posts(tonight, themes)
        if published is None:
            raise LookupError("The record does not say which theme was published")
        found = _earlier_leads(store, date_iso)
        earlier = {day: posts for day, posts in found.items() if posts}
        used = set().union(*earlier.values())
        new = next((theme for theme in themes if not _posts(theme) <= used), None)
        lead = themes[0] if new is None else new
        shared = {day: len(published & posts) for day, posts in earlier.items()}
        two = (tonight.get("second_publisher") or {}).get("rule") or {}
        once = (tonight["tests"].get(second_publisher.ONCE) or {}).get("lead") or {}
        return {
            "status": "ok", "reason": None, "changed": lead is not themes[0],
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
                "unresolved_nights": None, "published_posts": None, "shares": None, "lead": None, "leads": None}


def line(block: Mapping[str, Any]) -> str:
    """The log's line. The log is public, so it names no post, account or theme."""
    if block["status"] != "ok":
        return f"returning_lead=failed error_class={block['reason']}"
    if not block["shares"]:
        return f"This lead shares no post with the leads of the last {NIGHTS} nights ({len(block['earlier_nights'])} found)."
    day, count = max(block["shares"].items(), key=lambda entry: (entry[1], entry[0]))
    return f"This lead shares {count} post{'' if count == 1 else 's'} with the lead of {day}."


def read(store: Any, date_iso: str, seconds: Optional[float] = None) -> Dict[str, Optional[Set[str]]]:
    """The posts behind each earlier lead, read within a time limit. Raises TimeoutError, or what the store raised."""
    box: Dict[str, Any] = {}

    def look() -> None:
        try:
            box["found"] = _earlier_leads(store, date_iso)
        except Exception as exc:
            box["error"] = exc

    if not own_group.run_with_budget(look, READ_SECONDS if seconds is None else seconds, name=READ_THREAD):
        raise TimeoutError("The earlier nights were not read in time")
    if "error" in box:
        raise box["error"]
    return box["found"]


def is_new(group: Any, found: Mapping[str, Optional[Set[str]]]) -> bool:
    """True when a theme, link or extra group has a post that no earlier lead had."""
    used = set().union(*(posts for posts in found.values() if posts))
    return not _posts(group) <= used


def apply(themes: Sequence[Any], found: Mapping[str, Optional[Set[str]]]) -> Tuple[List[Any], Dict[str, Any]]:
    """The themes to show, in today's order, and the record's block. When none is new, today's list stays."""
    shown = [theme for theme in themes if is_new(theme, found)]
    block: Dict[str, Any] = {
        "status": "ok", "reason": None, "taken_out": [],
        "earlier_nights": sorted(day for day, posts in found.items() if posts),
        "unresolved_nights": sorted(day for day, posts in found.items() if not posts),
    }
    if not shown:
        return list(themes), {**block, "status": "no_new_theme"}
    block["taken_out"] = [{"cluster_id": str(theme.cluster_id), "rank": rank, "commission_score": float(theme.commission_score)}
                          for rank, theme in enumerate(themes, 1) if not is_new(theme, found)]
    return shown, block


def failed(exc: BaseException) -> Dict[str, Any]:
    """The block for a read that failed: today's themes stay, and the type of the error is named."""
    return {"status": "failed", "reason": type(exc).__name__, "taken_out": [], "earlier_nights": None,
            "unresolved_nights": None}


def live_line(block: Mapping[str, Any]) -> str:
    """The log's line: a number, or the type of the error. The log is public."""
    if block["status"] == "failed":
        return f"returning_live=failed error_class={block['reason']}"
    return f"returning_live taken_out={len(block['taken_out'])}"
