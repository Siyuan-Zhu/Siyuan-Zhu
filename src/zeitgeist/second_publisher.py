"""A theme leads because at least two publishers met on it.

Only the trial uses the rule: with its switch on, the private run record says which theme the rule would have led
with. It is worked out after the edition is published and changes nothing in it.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Mapping, Sequence

from . import intake, run_record
from .orbit_roster import HANDLE

TRIAL = "ZEITGEIST_SECOND_PUBLISHER_TRIAL"
GROUPS = "shared_publishers"
FEED = re.compile(r"[om]\d_(?!ig_)[a-z0-9_]+")


def shared_publishers(store: Any) -> Dict[str, str]:
    """For each source that shares a publisher, the first source of its group. Raises when the list cannot be used.

    Each group in the private document has a name and a list of its sources: "@account" for an Instagram account,
    and the source id for a feed, which starts with its tier, as in "m1_". This list is apart from the one ZEITGEIST_ONE_VOICE reads.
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


def measure(theme: Any, shared: Mapping[str, str]) -> Dict[str, Any]:
    """The rule's score: (publishers - 1) x the share of the theme's weight that is recent x its cohesion.

    A score that is not a number counts as 0, because one would spoil the whole order.
    """
    publishers = len({_publisher(item, shared) for item in theme.items})
    weight = sum(float(item.weight) for item in theme.items)
    recent = float(theme.w_recent) / weight if weight else 0.0
    score = (publishers - 1) * recent * float(theme.s_intra)
    return {"publishers": publishers, "recent_share": recent, "rule_score": score if math.isfinite(score) else 0.0}


def order(themes: Sequence[Any], shared: Mapping[str, str]) -> List[Any]:
    """The same themes, highest score first. Equal scores keep their order, so a night of zeros stays as it was."""
    return sorted(themes, key=lambda theme: -measure(theme, shared)["rule_score"])


def trial(themes: Sequence[Any], store: Any) -> Dict[str, Any]:
    """Today's leading theme beside the rule's, for the private record. Never raises; a failure is named by its type."""
    def entry(theme: Any) -> Dict[str, Any]:
        rank = next(index for index, other in enumerate(themes, 1) if other is theme)
        return {**run_record._group(rank, theme), **measure(theme, shared)}

    try:
        shared = shared_publishers(store)
        today, lead = entry(themes[0]), entry(order(themes, shared)[0])
        if not lead["rule_score"]:
            why = "no_second_publisher"
        elif lead["rank"] == 1:
            why = "same_theme"
        else:
            why = "today_has_one_publisher" if today["publishers"] == 1 else "higher_score"
        return {"status": "ok", "reason": None, "changed": lead["rank"] != 1, "why": why, "today": today, "rule": lead}
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__, "changed": None, "why": None, "today": None, "rule": None}
