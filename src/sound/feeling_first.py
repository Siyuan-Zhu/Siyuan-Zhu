"""Arm F, the wiring before the listening: the evening's text from its feeling, the pool of nearest tracks, the arm's own guard
and a report of how far the moods reach into the catalogue.

Everything is by nearness. The evening's feeling is written as one short text, each track's tags as another, and a small
embedding model (passed in) says which tracks lie nearest. No list of words, and no table from moods to tags, stands anywhere
here; the closed lists belong to the feeling reader and are only read from it.

Nothing here asks a model, opens a store or sends a request. The checks that need the network (does a stream answer) are passed in.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

import numpy as np

from src.sound import checks, feeling, limits, roles
from src.sound.catalogue import QUERY_PREFIX, Catalogue
from src.sound.limits import LimitRefused

POOL_SIZE = 8
# The order in which a track's tags are written as text, and the fields of a reading that go into the evening's text.
TAG_ORDER = ("moods", "genres", "instruments")
FIELDS = tuple(name for name in feeling.CHOICES if name != "sure")
MOODS_MOST = 3

# The arm's own guard: the reader's two slots, each as large as one of the roles' calls and for the same output room, and a night
# limit that is those two slots and no more. The roles' ten slots and their night limit stay as they are.
SLOTS = feeling.CALLS_NEEDED
TOKENS = roles.TOKENS
CALL_USD = roles.CALL_USD[:SLOTS]
NIGHT_USD = sum(CALL_USD, Decimal("0"))


def feeling_text(reading: Mapping[str, Any]) -> str:
    """The one text of an evening: its moods, strongest first, then its four fields, each as name and value.

    reading is the checked object of feeling.FeelingResult. Its sureness and the posts it rests on are not part of it. A value
    that is not on the reader's closed lists raises ValueError, so that no free text can reach the embedding.
    """
    if not isinstance(reading, Mapping):
        raise ValueError("no reading")
    moods = reading.get("moods")
    if (not isinstance(moods, (list, tuple)) or not 1 <= len(moods) <= MOODS_MOST
            or any(not isinstance(mood, str) or mood not in feeling.MOODS for mood in moods) or len(set(moods)) != len(moods)):
        raise ValueError("moods are not on the list")
    parts = [f"moods: {', '.join(moods)}"]
    for name in FIELDS:
        value = reading.get(name)
        if not isinstance(value, str) or value not in feeling.CHOICES[name]:
            raise ValueError(f"{name} is not on the list")
        parts.append(f"{name}: {value}")
    return "; ".join(parts)


def tag_text(tags: Mapping[str, Sequence[str]]) -> str:
    """The text of a track's tags: "moods: ...; genres: ...; instruments: ...", a list left out when it is empty."""
    return "; ".join(f"{name}: {', '.join(tags[name])}" for name in TAG_ORDER if tags.get(name))


@dataclass(frozen=True)
class Pooled:
    """A track of the pool: its id, the title of its row, its own tags, its nearness to the evening's text, and the catalogue track."""

    id: str
    title: str
    tags: Mapping[str, Sequence[str]]
    near: float
    track: Mapping[str, Any]


def _entries(made: Catalogue) -> List[tuple]:
    """Each track that has tags of its own, with its row's title and its text; a track without tags is never near anything."""
    found = []
    for row in made.rows:
        for track in row["tracks"]:
            text = tag_text(track.get("tags") or {})
            if text:
                found.append((row["title"], track, text))
    return found


def _unit(vectors: np.ndarray) -> np.ndarray:
    lengths = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.where(lengths == 0, 1, lengths)


def _near(entries: Sequence[tuple], embed: Callable[[List[str]], Any], questions: Sequence[str]) -> np.ndarray:
    """The nearness of every entry to every question: a matrix of entries by questions.

    A text shared by many tracks is embedded once, in one batch; each question is embedded alone, with the model's prefix for a
    search question, as the catalogue's own search does.
    """
    if not entries:
        return np.zeros((0, len(questions)))
    unique = sorted({text for _, _, text in entries})
    vectors = _unit(np.asarray(embed(unique), dtype="float64"))
    if vectors.ndim != 2 or len(vectors) != len(unique):
        raise ValueError("the embedding function returned the wrong number of vectors")
    place = {text: n for n, text in enumerate(unique)}
    asked = _unit(np.stack([np.asarray(embed([QUERY_PREFIX + question]), dtype="float64").reshape(-1) for question in questions]))
    return vectors[[place[text] for _, _, text in entries]] @ asked.T


def _title_passes(track: Mapping[str, Any], day: str, word: str) -> bool:
    """Whether the public files would take this track's title and facts; a check that breaks is a refusal."""
    try:
        checks.public_files(day, word, track)
    except Exception:
        return False
    return True


def _answers(plays: Callable[[str], bool], address: Any) -> bool:
    try:
        return plays(address) is True
    except Exception:
        return False


def pool(night_text: str, made: Catalogue, embed: Callable[[List[str]], Any], k: int = POOL_SIZE, *,
         plays: Callable[[str], bool], day: str, word: str) -> List[Pooled]:
    """The k tracks nearest the evening's text whose title passes the public checks and whose stream answers, nearest first.

    plays(address) is True when the stream answers. Tracks are taken in order of nearness (equal nearness keeps the order of the
    catalogue); the title is checked before the stream, and the walk stops at k, so the streams asked for are those of the pool and
    of the tracks passed over. day and word are the evening's, for the checks of the public files.
    """
    if not isinstance(night_text, str) or not night_text.strip():
        raise ValueError("no text for the evening")
    entries = _entries(made)
    near = _near(entries, embed, [night_text])[:, 0]
    found: List[Pooled] = []
    for n in np.argsort(-near, kind="stable"):
        if len(found) >= k:
            break
        title, track, _ = entries[int(n)]
        if _title_passes(track, day, word) and _answers(plays, track.get("stream_url")):
            found.append(Pooled(str(track["id"]), title, track["tags"], float(near[n]), track))
    return found


def coverage(made: Catalogue, embed: Callable[[List[str]], Any], cut: float, *,
             moods: Sequence[str] = feeling.MOODS) -> Dict[str, Dict[str, Any]]:
    """For each mood of the reader's list: within, the number of tracks at least cut near that word alone, and eighth, the
    nearness of the POOL_SIZE-th nearest track (None when the catalogue has fewer tagged tracks). Nearness only; no word list."""
    entries = _entries(made)
    near = _near(entries, embed, list(moods))
    report: Dict[str, Dict[str, Any]] = {}
    for column, mood in enumerate(moods):
        ranked = np.sort(near[:, column])[::-1]
        report[mood] = {"within": int((near[:, column] >= cut).sum()),
                        "eighth": float(ranked[POOL_SIZE - 1]) if len(ranked) >= POOL_SIZE else None}
    return report


def _output_tokens(bounded: Any) -> Optional[int]:
    config = bounded.get("config") if isinstance(bounded, Mapping) else None
    value = config.get("max_output_tokens") if isinstance(config, Mapping) else getattr(config, "max_output_tokens", None)
    return value if type(value) is int else None


def _refuse_unless_room_is_plain(request: Any) -> None:
    tokens = _output_tokens(request)
    if tokens is None or not 1 <= tokens <= TOKENS:
        raise LimitRefused("call_limit")


class _Guard(limits.NightGuard):
    """The repo's night guard, and a call that may write more than TOKENS tokens, or says nothing of it, is refused first.

    The money limit alone would let a larger call through when it fits the call's figure, so the room is checked itself. The
    caller's own request is read before the spend guard under this one rewrites it (it fills in a missing count and turns text, a
    float or a bool into a whole number), so only a plain whole number from the caller is taken. The request that the spend guard
    returns is checked again before it is priced or held.
    """

    def bounded_genai_request(self, operation: str, kwargs: Any, **narrowing: Any) -> Any:
        _refuse_unless_room_is_plain(kwargs)
        return self._guard.bounded_genai_request(operation, kwargs, **narrowing)

    def counted_genai_admission(self, operation: str, bounded: Any, count_tokens: Any, **audio: Any) -> Dict[str, Any]:
        _refuse_unless_room_is_plain(bounded)
        return super().counted_genai_admission(operation, bounded, count_tokens, **audio)


def feeling_guard(base_guard: Any, save_hold: Callable[[List[str]], None], room: Decimal, *, settles: bool = True) -> limits.NightGuard:
    """The guard of the feeling reader's calls, apart from the roles' guard: SLOTS calls, each of at most TOKENS output tokens
    and CALL_USD, and NIGHT_USD for the night. Built as the other paid paths build theirs: the repo's NightGuard over the real spend
    guard (base_guard), with save_hold keeping each hold before its call and room the month's room (limits.month_room)."""
    return _Guard(base_guard, save_hold, room, call_usd=CALL_USD, night_usd=NIGHT_USD, settles=settles)
