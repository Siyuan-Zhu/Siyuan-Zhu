"""A theme leads because at least two publishers met on it.

Only the trial uses the rule: with its switch on, the private run record says which theme the rule would have led
with, and a second line says the same for the rule with each post counted for the lead once. Both are worked out
after the edition is published and change nothing in it.
"""

from __future__ import annotations

import math
import re
from datetime import date, timedelta
from typing import AbstractSet, Any, Dict, List, Mapping, Sequence, Tuple

from . import intake, run_record
from .orbit_roster import HANDLE

TRIAL = "ZEITGEIST_SECOND_PUBLISHER_TRIAL"
GROUPS = "shared_publishers"
ONCE = "counts_once"
USED_FOR_DAYS = 14
# They pass on pieces that others published, so one piece can look like two publishers. Counted, never ranked by.
LINK_SITES = frozenset({"m1_hn_frontpage", "m1_techmeme", "m2_ap_top_news", "m4_scout_hn_frontpage"})
FEED = re.compile(r"[om]\d_(?!ig_)[a-z0-9_]+")


def shared_publishers(store: Any) -> Dict[str, str]:
    """For each source that shares a publisher, the first source of its group. Raises when the list cannot be used.

    Each group in the private document has a name and a list of its sources: "@account" for an Instagram account,
    and the source id for a feed, which starts with its tier, as in "m1_". This list is apart from the one
    ZEITGEIST_ONE_VOICE reads.
    """
    document = store.load_calibration(intake.ACCOUNTS_DOCUMENT) or {}
    found: Dict[str, str] = {}
    for members in document[GROUPS].values():
        if not isinstance(members, list) or len(members) < 2:
            raise ValueError("A publisher needs a list of two sources or more")
        members = [str(member).strip().lower() for member in members]
        for member in members:
            known = HANDLE.fullmatch(member[1:]) if member.startswith("@") else FEED.fullmatch(member)
            if not known or member in found:
                raise ValueError("A publisher holds a malformed or repeated source")
            found[member] = members[0]
    if not found:
        raise ValueError("The publisher list is empty")
    return found


def _publisher(item: Any, shared: Mapping[str, str]) -> str:
    # An account keeps its name when it moves between tiers, so the tier is left out.
    feed, instagram, account = str(item.source_id).lower().partition("_ig_")
    source = f"@{account}" if instagram else feed
    return shared.get(source, source)


def measure(theme: Any, shared: Mapping[str, str], used: AbstractSet[str] = frozenset()) -> Dict[str, Any]:
    """The rule's score: (publishers - 1) x the share of the theme's weight that is recent x its cohesion.

    A post in `used` is no voice, so only publishers with another post count. A score that is not a number counts
    as 0, because one would spoil the whole order.
    """
    publishers = len({_publisher(item, shared) for item in theme.items if str(item.url_hash) not in used})
    weight = sum(float(item.weight) for item in theme.items)
    recent = float(theme.w_recent) / weight if weight else 0.0
    score = max(0, publishers - 1) * recent * float(theme.s_intra)
    return {"publishers": publishers, "recent_share": recent, "rule_score": score if math.isfinite(score) else 0.0}


def order(themes: Sequence[Any], shared: Mapping[str, str], used: AbstractSet[str] = frozenset()) -> List[Any]:
    """The same themes, highest score first. Equal scores keep their order, so a night of zeros stays as it was.

    Themes that score the same without their `used` posts stand in the order they have when every post counts.
    """
    return sorted(themes, key=lambda theme: (-measure(theme, shared, used)["rule_score"],
                                             -measure(theme, shared)["rule_score"]))


def _entry(
    theme: Any, themes: Sequence[Any], shared: Mapping[str, str], used: AbstractSet[str] = frozenset(),
) -> Dict[str, Any]:
    rank = next(index for index, other in enumerate(themes, 1) if other is theme)
    own = {_publisher(item, shared) for item in theme.items if str(item.source_id) not in LINK_SITES}
    return {**run_record._group(rank, theme), **measure(theme, shared, used), "publishers_without_link_sites": len(own)}


def trial(themes: Sequence[Any], store: Any) -> Dict[str, Any]:
    """Today's leading theme beside the rule's, for the private record. Never raises; a failure is named by its type."""
    try:
        shared = shared_publishers(store)
        today, lead = (_entry(theme, themes, shared) for theme in (themes[0], order(themes, shared)[0]))
        if not lead["rule_score"]:
            why = "no_second_publisher"
        elif lead["rank"] == 1:
            why = "same_theme"
        else:
            why = "today_has_one_publisher" if today["publishers"] == 1 else "higher_score"
        return {"status": "ok", "reason": None, "changed": lead["rank"] != 1, "why": why, "today": today, "rule": lead}
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__, "changed": None, "why": None, "today": None, "rule": None}


def _used(store: Any, date_iso: str) -> Tuple[AbstractSet[str], int]:
    """The posts behind this line's own leads of the last 14 days, and the number of nights they come from.

    Of several runs on one night, the last one that has a lead from this line counts.
    """
    night = date.fromisoformat(date_iso[:10])
    days = {(night - timedelta(days=back)).isoformat() for back in range(1, USED_FOR_DAYS + 1)}
    leads: Dict[str, Any] = {}
    for record in store.load_run_records(kind="daily_run", limit=run_record.PRUNE_LOAD_LIMIT):  # newest first
        lead = ((record.get("tests") or {}).get(ONCE) or {}).get("lead")
        if lead and record.get("date") in days:
            leads.setdefault(record["date"], lead)
    used = {post for lead in leads.values() for post in (*lead["item_hashes"], *lead["instagram_item_hashes"])}
    return used, len(leads)


def once(themes: Sequence[Any], store: Any, date_iso: str) -> Dict[str, Any]:
    """The rule's leading theme when a post counts for the lead once. Never raises; a failure is named by its type.

    When no theme has two publishers with a new post, the second-publisher rule decides.
    """
    try:
        shared = shared_publishers(store)
        used, earlier = _used(store, date_iso)
        first, theme = order(themes, shared)[0], order(themes, shared, used)[0]
        lead = _entry(theme, themes, shared, used)
        why = ("no_new_second_publisher" if not lead["rule_score"] else
               "same_theme" if theme is first else "used_before")
        return {"status": "ok", "reason": None, "changed": theme is not first, "why": why, "earlier_nights": earlier,
                "lead": lead}
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__, "changed": None, "why": None, "earlier_nights": None,
                "lead": None}
