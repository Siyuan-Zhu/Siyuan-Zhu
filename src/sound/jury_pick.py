"""The jury's choosing rule: readers rank the night's candidates and may call some harmful; one track is picked.

Pure and deterministic: no I/O, no clock, no randomness. Candidates come in M11's own order, the chosen one first.
pick never raises on ballots: every bad shape is dropped and counted, and a ballots value that is not a list or tuple
counts as no ballots. A ballot counts only if it is a mapping with a reader, a ranking and a harmful list (send []
when nothing is harmful); every entry is a string; the ranking is exactly a permutation of the candidates; the harmful
list is a repeat-free subset of them; and its reader is a non-empty string not already counted. Reader ids are compared
after strip() and casefold(), so "r0", "R0" and "r0 " are one reader. The first valid ballot of a reader counts, a later
one is invalid, and an invalid ballot does not use up the reader id, so a retry after a malformed send still counts.
Fewer than three valid ballots is never a quiet night: the caller falls back to the old veto mode.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

MIN_VALID_BALLOTS = 3
MAX_CANDIDATES = 6


def _check_candidates(candidates: Any) -> List[str]:
    if not isinstance(candidates, (list, tuple)):
        raise ValueError("candidates must be a list of track ids")
    ids = list(candidates)
    if not 1 <= len(ids) <= MAX_CANDIDATES:
        raise ValueError(f"candidates must hold 1 to {MAX_CANDIDATES} track ids")
    if any(not isinstance(i, str) or not i for i in ids):
        raise ValueError("candidate ids must be non-empty strings")
    if len(set(ids)) != len(ids):
        raise ValueError("candidate ids must be distinct")
    return ids


def _reader_key(reader: Any) -> str:
    if not isinstance(reader, str):
        return ""
    return reader.strip().casefold()


def _is_valid(ballot: Any, ids: Sequence[str], seen: set) -> bool:
    """Judge one ballot; a valid one claims its reader id, an invalid one claims nothing."""
    if not isinstance(ballot, Mapping):
        return False
    key = _reader_key(ballot.get("reader"))
    ranking = ballot.get("ranking")
    harmful = ballot.get("harmful")
    if not key or key in seen:
        return False
    if not isinstance(ranking, (list, tuple)) or not isinstance(harmful, (list, tuple)):
        return False
    if any(not isinstance(i, str) for i in ranking) or any(not isinstance(i, str) for i in harmful):
        return False
    if len(ranking) != len(ids) or set(ranking) != set(ids):
        return False
    if len(set(harmful)) != len(harmful) or not set(harmful) <= set(ids):
        return False
    seen.add(key)
    return True


def pick(candidates: Sequence[str], ballots: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    ids = _check_candidates(candidates)
    k = len(ids)
    if not isinstance(ballots, (list, tuple)):
        ballots = []
    seen: set = set()
    valid = [b for b in ballots if _is_valid(b, ids, seen)]
    scores = {i: 0 for i in ids}
    harmful = {i: 0 for i in ids}
    for b in valid:
        for position, track in enumerate(b["ranking"]):
            scores[track] += k - 1 - position
        for track in b["harmful"]:
            harmful[track] += 1
    barred = [i for i in ids if harmful[i] * 2 > len(valid)]

    picked = None
    if len(valid) < MIN_VALID_BALLOTS:
        reason = "too_few_readers"
        barred = []
    else:
        open_ids = [i for i in ids if i not in barred]
        if open_ids:
            picked = max(open_ids, key=lambda i: (scores[i], -ids.index(i)))
            reason = "picked"
        else:
            reason = "all_barred"
    return {
        "picked": picked,
        "reason": reason,
        "scores": scores,
        "harmful": harmful,
        "barred": barred,
        "valid": len(valid),
        "invalid": len(ballots) - len(valid),
        "order": ids,
    }
