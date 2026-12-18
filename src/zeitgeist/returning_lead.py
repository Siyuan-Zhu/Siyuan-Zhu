"""A theme that led within the last seven nights leads again only when it has a new post.

Only the trial uses the rule: with its switch on, the private run record says how many posts the published lead
shares with earlier leads and which theme the rule would have led with. Both are worked out after the edition is
published and change nothing in it. The log gets one line with a number of posts and a date.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, Mapping, Optional, Sequence, Set

from . import run_record, second_publisher

TRIAL = "ZEITGEIST_RETURNING_LEAD_TRIAL"
RECORD = "returning_lead"
NIGHTS = 7


def _published_lead(record: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """The group of the record that the published word came from."""
    return next((group for group in record.get("groups") or ()
                 if group["cluster_id"] == record.get("chosen_cluster_id")), None)


def _posts(group: Mapping[str, Any]) -> Set[str]:
    return {*group["item_hashes"], *group["instagram_item_hashes"]}


def _earlier_leads(store: Any, date_iso: str) -> Dict[str, Set[str]]:
    """The posts behind the published lead of each of the last seven nights. Of several runs on a night, the last counts."""
    night = date.fromisoformat(date_iso[:10])
    days = {(night - timedelta(days=back)).isoformat() for back in range(1, NIGHTS + 1)}
    leads: Dict[str, Set[str]] = {}
    for record in store.load_run_records(kind="daily_run", limit=run_record.PRUNE_LOAD_LIMIT):  # newest first
        lead = _published_lead(record) if record.get("date") in days else None
        if lead:
            leads.setdefault(record["date"], _posts(lead))
    return leads


def check(themes: Sequence[Any], store: Any, date_iso: str, run_id: str) -> Dict[str, Any]:
    """What the published lead shares with earlier leads, and the rule's lead. Never raises; a failure is named by its type.

    The rule leads with the first theme, in today's order, that has a post no earlier lead had. When there is none,
    today's first theme stays. `leads` names each rule's theme, with None for a rule whose own trial gave no lead.
    """
    try:
        tonight = store.load_run_record(run_id)
        published = _published_lead(tonight)
        if published is None:
            raise LookupError("The record does not hold the published lead")
        earlier = _earlier_leads(store, date_iso)
        used = set().union(*earlier.values())
        new = next((theme for theme in themes if not {str(item.url_hash) for item in theme.items} <= used), None)
        lead = themes[0] if new is None else new
        shared = {day: len(_posts(published) & posts) for day, posts in earlier.items()}
        two = (tonight.get("second_publisher") or {}).get("rule") or {}
        once = (tonight["tests"].get(second_publisher.ONCE) or {}).get("lead") or {}
        return {
            "status": "ok", "reason": None, "changed": lead is not themes[0],
            "why": "no_new_theme" if new is None else "same_theme" if new is themes[0] else "nothing_new",
            "earlier_nights": sorted(earlier), "shares": {day: count for day, count in shared.items() if count},
            "lead": run_record._group(next(rank for rank, theme in enumerate(themes, 1) if theme is lead), lead),
            "leads": {"published": published["cluster_id"], "today": str(themes[0].cluster_id),
                      "returning_lead": str(lead.cluster_id), "second_publisher": two.get("cluster_id"),
                      second_publisher.ONCE: once.get("cluster_id")},
        }
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__, "changed": None, "why": None, "earlier_nights": None,
                "shares": None, "lead": None, "leads": None}


def line(block: Mapping[str, Any]) -> str:
    """The log's line. The log is public, so it names no post, account or theme."""
    if block["status"] != "ok":
        return f"returning_lead=failed error_class={block['reason']}"
    if not block["shares"]:
        return f"This lead shares no post with the leads of the last {NIGHTS} nights ({len(block['earlier_nights'])} found)."
    day, count = max(block["shares"].items(), key=lambda entry: (entry[1], entry[0]))
    return f"This lead shares {count} post{'' if count == 1 else 's'} with the lead of {day}."
