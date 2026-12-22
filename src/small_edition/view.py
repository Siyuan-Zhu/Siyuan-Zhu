"""The day in twenty posts, chosen by arithmetic so that as much of the day as possible is close to one of them.

No post is scored for speed, size of its subject or newness. Each source has one vote, shared among its posts of the
day and multiplied by the weight the owner gave it.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, List, Sequence, Tuple

import numpy as np

from src.zeitgeist.methodology import (
    _extract_unit_embedding_f32, _is_personal_orbit_item, _parse_utc_datetime, copy_text, is_captionless,
    item_date_known, resolve_orbit_tier_weight,
)

WINDOWS_HOURS = (24, 48, 72)
ENOUGH_POSTS = 60
SHOWN_POSTS = 20
ALONE = 1e-6  # what a post near nothing adds: a place, once the shared subjects are shown


class NoDay(ValueError):
    """The stored posts hold no day to read."""


@dataclass(frozen=True, repr=False)  # it holds posts, and logs are public
class ShownPost:
    """A post that stands for a part of the day: its share of the day's weight and the sources behind that share."""

    item: Any
    share: float
    sources: int


@dataclass(frozen=True, repr=False)  # it holds posts, and logs are public
class DayView:
    shown: Tuple[ShownPost, ...]
    posts: Tuple[Any, ...]  # every post of the day
    left_out: int  # posts of the same hours without text, a date of their own or a vector
    hours: int
    sources: int
    alone: float  # the share of the day that is close to none of the shown posts
    orbit: float  # the share of the day's weight that comes from the orbit; recorded, never corrected


def _source(item: Any) -> str:
    return str(item.source_id)


def _measured(item: Any) -> bool:
    try:
        vector = _extract_unit_embedding_f32(item)
    except ValueError:  # the stored bytes are damaged
        return False
    return bool(np.isfinite(vector).all()) and bool(vector.any())


def _readable(item: Any) -> bool:
    """A post with text, a date of its own and a stored vector."""
    return item_date_known(item) and not is_captionless(item) and bool(copy_text(item)) and _measured(item)


def posts_of_the_day(items: Sequence[Any], end: datetime) -> Tuple[List[Any], int]:
    """The readable posts of the 24 hours before `end`; of 48 or 72 when there are too few.

    One source's copies of one text count once. The order is by time and then by address, so it never depends on
    the order of the store.
    """
    dated = sorted(((_parse_utc_datetime(item.published_at), str(item.url_hash), item) for item in items
                    if _readable(item)), key=lambda row: row[:2])
    for hours in WINDOWS_HOURS:
        seen = set()
        day = []
        for published, _, item in dated:
            key = (_source(item), copy_text(item))
            if end - timedelta(hours=hours) < published <= end and key not in seen:
                seen.add(key)
                day.append(item)
        if len(day) >= ENOUGH_POSTS:
            break
    return day, hours


def _nearness(vectors: np.ndarray, sources: Sequence[str]) -> np.ndarray:
    """0 for a pair that is not clearly closer than two unrelated posts, up to 1 for the same text.

    Clearly closer is three standard deviations above the usual closeness of two sources' posts. Both are read from
    the lower half of the pairs, as for a normal curve, because one large subject raises the upper half.
    """
    similarity = vectors @ vectors.T
    low, quarter = np.percentile(similarity[np.not_equal.outer(sources, sources)], [10, 25])
    deviation = (quarter - low) / (1.2816 - 0.6745)
    clearly = min(quarter + (0.6745 + 3) * deviation, 0.999)
    near = np.clip((similarity - clearly) / (1.0 - clearly), 0.0, 1.0)
    np.fill_diagonal(near, 1.0)
    return near


def _standing_for(near: np.ndarray) -> np.ndarray:
    """How well each post would stand for the others. For itself a post counts no more than for its nearest neighbor,
    so that posts near nothing come after every shared subject."""
    standing = near.copy()
    np.fill_diagonal(standing, 0.0)
    np.fill_diagonal(standing, np.maximum(standing.max(axis=0), ALONE))
    return standing


def _weights(day: Sequence[Any]) -> np.ndarray:
    per_source = Counter(_source(item) for item in day)
    weights = np.array([resolve_orbit_tier_weight(item) / per_source[_source(item)] for item in day], dtype=float)
    if not weights.sum() > 0:
        raise NoDay("The day's sources have no weight")
    return weights / weights.sum()


def view_of_the_day(items: Sequence[Any], end: datetime) -> DayView:
    """Pick posts one at a time; each adds the most to how close the day is to the picked ones."""
    day, hours = posts_of_the_day(items, end)
    sources = [_source(item) for item in day]
    if len(set(sources)) < 2:
        raise NoDay("The day has fewer than two sources")
    vectors = [_extract_unit_embedding_f32(item).astype(float) for item in day]
    if len({vector.shape for vector in vectors}) > 1:
        raise NoDay("The day's posts were measured in two ways")
    near = _nearness(np.vstack(vectors), sources)
    standing = _standing_for(near)
    weights = _weights(day)
    picked: List[int] = []
    covered = np.zeros(len(day))
    while len(picked) < min(SHOWN_POSTS, len(day)):
        # Rounded, so that a tie goes to the earlier post on every machine.
        gains = np.round(weights @ np.maximum(standing - covered[:, None], 0.0), 12)
        gains[picked] = -1.0
        best = int(np.argmax(gains))
        if gains[best] <= 0:
            break
        picked.append(best)
        covered = np.maximum(covered, standing[:, best])
    stands_with = np.argmax(near[:, picked], axis=1)
    alone = covered <= 0
    shown = []
    for position, index in enumerate(picked):
        behind = [row for row in range(len(day)) if not alone[row] and stands_with[row] == position]
        shown.append(ShownPost(day[index], float(weights[behind].sum()), len({sources[row] for row in behind})))
    start = end - timedelta(hours=hours)
    left_out = sum(start < _parse_utc_datetime(item.published_at) <= end and not _readable(item) for item in items)
    return DayView(
        shown=tuple(shown), posts=tuple(day), left_out=left_out, hours=hours,
        sources=len(set(sources)), alone=float(weights[alone].sum()),
        orbit=float(sum(weight for weight, item in zip(weights, day) if _is_personal_orbit_item(item))),
    )
