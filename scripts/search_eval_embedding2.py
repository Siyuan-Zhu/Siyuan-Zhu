#!/usr/bin/env python3
"""Offline test of the music-title search with Gemini embedding-2 against the live bge-small search (Spec E, private).

run (GitHub Actions only, owner-dispatched) embeds the live title list and the named practice evenings with embedding-2,
once and through the spend guard, within a cap over all starts (0.25 at most). Everything it keeps goes to its own private
Firestore collection, read only by key and holding no title, maker, tag or line: the vectors of each batch as soon as it
is paid for, so a later start never pays for it again; when every batch is in, one document per evening with the score of
every title under each part of each arm, and one meta document (coverage, hashed title keys, cost from the guard's counted
admissions checked against the spend ledger's holds, index size, latency). The log carries numbers and fixed codes only.

score (the owner's machine only) joins those records with the private labels, gives every arm recall@50, recall@200,
MRR and within-night AUC, paired night bootstrap intervals, and the verdict by the rule frozen in the spec.

--local-fake runs both on invented titles and evenings, with a fake provider and the real automatic guard on an
in-memory ledger; it refuses inside Actions.

Before paying, run counts every planned text for free and refuses unless what was spent so far plus the count stays
under four fifths of the cap; it also refuses unless the month's spend ledger keeps the fold rule's room after its holds.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import math
import os
import random
import re
import statistics
import sys
import time
import zlib
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

PROCESS_STARTED = time.monotonic()
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import Budget, CappedGuard, CapReached
from src.sound.catalogue import title_key
from src.spend import ledger_fold
from src.zeitgeist.spend_guard import guard_genai_client, refused_before_dispatch

LINE = "[search_eval_embedding2] "
MODEL = "gemini-embedding-2"
OPERATION = "embed_content:" + MODEL
DIMENSIONS = 768
BATCH = 100  # the guard prices at most 100 texts in one embedding call
# The guard admits no task_type in the embed config, so the task goes in the text, as collectors.EMBEDDING_2_TASK_PREFIX does.
DOC_PREFIX = "title: none | text: "
QUERY_PREFIX = "task: search result | query: "
JOIN = " · "
TAG_LISTS = ("genres", "moods", "instruments")
VOCAB_LISTS = ("genres", "moods")
MAX_TAGS = 12
GROUPS = ("query", "title", "tagword", "artist", "track")  # paid in this order, so a stop drops E1 (track) first
ARM_GROUPS = {"E0": ("query", "title"), "E1": ("query", "track"), "E2": ("query", "title", "artist", "tagword"),
              "E3": ("query", "title", "tagword")}
ARMS = ("B", "Bc", "E0", "E1", "E2w", "E2r", "E3")  # Bc: the bge baseline with the list's middle taken off, a reference
SECONDARY = ("E1", "E2w", "E2r", "E3")
WEIGHTS = {"title": 0.6, "artist": 0.1, "tags": 0.2}
RRF_K = 60
VOCAB_MIN_ROWS = 20
CLASH_PERCENTILE = 25
BOOTSTRAP, SEED = 2000, 11
LEAST_GAIN = 0.10
# The floor, written before the run: no verdict when more than 3 evenings or more than 10 of the 41 passing titles drop out.
MOST_NIGHTS_LOST, MOST_PASSING_LOST, PASS_EXPECTED = 3, 10, 41
NOTE = ("the labelled titles were chosen from bge-built shortlists, which favours B and Bc: "
        "a 'not worth building' may reflect that selection")
MAX_CAP = Decimal("0.25")
ROOM_SHARE = Decimal("0.8")
RATE_PER_MILLION = Decimal("0.20")  # the only embedding-2 input rate the guard's policy check admits
DEADLINE_MINUTES = 60  # from the start of the process; the job has 90, for setup, the last batch and the finish
CALL_TIMEOUT_SECONDS = 60  # a hung call ends as stopped=provider, so the deadline holds
DONE_TRIES = 3  # the vectors of a paid batch: tried three times, so a passing store failure does not mean paying twice
RETRY_PAUSE_SECONDS = 0.5  # times the try number, between those tries
MAIN_REF = "refs/heads/main"
HOLD_BYTES, FOLD_MARGIN = 1600, Decimal("1.5")  # ledger_fold: a plain hold takes about 1.5 kB
BATCH_KIND, NIGHT_KIND = "search_eval_e2_batch", "search_eval_e2_night"
META_ID = "search_eval_e2_meta"
STARTS_ID = "search_eval_e2_starts"
# Its own collection, read only by key: the run records are listed whole by the edition's readers, and these are large.
COLLECTION = "search_eval_embedding2"
RECORD_BYTES = 1_000_000  # under Firestore's 1 MiB document
VECTOR_TYPE, SCORE_TYPE, CLASH_TYPE = "<f2", "<f4", "|u1"  # vectors at half precision; scores at single, so near titles do not tie
SCORE_COLUMNS = 6  # six float columns (e0, e1, artist, tags, bge, bge_c); the clash column adds one byte a title
PRACTICE_ID = re.compile(r"(\d{4}-\d\d-\d\d)-g[1-9]\d?", re.ASCII)
MOST_NIGHTS = 40


class Stop(Exception):
    """A fixed code: why the run stopped or refused."""


# the plan


@dataclass(frozen=True)
class Plan:
    days: List[str]
    texts: Dict[str, List[str]]  # group -> its texts, each once, in a fixed order
    row_title: List[str]
    row_tracks: List[List[str]]
    row_makers: List[List[str]]
    row_words: List[List[str]]  # every tag word of the row
    row_vocab: List[List[str]]  # its genre and mood words


@dataclass(frozen=True)
class Batch:
    group: str
    texts: Tuple[str, ...]
    id: str


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean(words: Any) -> List[str]:
    return sorted({w.strip().casefold() for w in words or [] if isinstance(w, str) and w.strip()})[:MAX_TAGS]


def _words(tags: Any, lists: Sequence[str]) -> List[str]:
    tags = tags if isinstance(tags, dict) else {}
    return sorted({word for name in lists for word in _clean(tags.get(name))})


def tag_text(tags: Any) -> str:
    """'genres: a, b. moods: c. instruments: d', each list sorted and cut as the catalogue cuts it; empty lists left out."""
    tags = tags if isinstance(tags, dict) else {}
    return ". ".join(f"{name}: {', '.join(_clean(tags.get(name)))}" for name in TAG_LISTS if _clean(tags.get(name)))


def make_plan(rows: Sequence[Mapping[str, Any]], lines: Mapping[str, str]) -> Plan:
    """Every text the arms need, with its task prefix, each asked once."""
    days = sorted(lines)
    texts: Dict[str, Dict[str, None]] = {group: {} for group in GROUPS}
    for day in days:
        texts["query"][QUERY_PREFIX + lines[day]] = None
    row_title, row_tracks, row_makers, row_words, row_vocab = [], [], [], [], []
    for row in rows:
        title = DOC_PREFIX + row["title"]
        texts["title"][title] = None
        tracks: List[str] = []
        makers: List[str] = []
        for item in row["tracks"]:
            maker = (item.get("maker") or "").strip()
            text = DOC_PREFIX + JOIN.join(part for part in (row["title"], maker, tag_text(item.get("tags"))) if part)
            if text not in tracks:
                tracks.append(text)
            texts["track"][text] = None
            if maker and maker not in makers:
                makers.append(maker)
                texts["artist"][DOC_PREFIX + maker] = None
        words = _words(row.get("tags"), TAG_LISTS)
        for word in words:
            texts["tagword"][DOC_PREFIX + word] = None
        row_title.append(title)
        row_tracks.append(tracks)
        row_makers.append(makers)
        row_words.append(words)
        row_vocab.append(_words(row.get("tags"), VOCAB_LISTS))
    return Plan(days, {group: list(found) for group, found in texts.items()}, row_title, row_tracks, row_makers, row_words, row_vocab)


def make_batches(plan: Plan) -> List[Batch]:
    """The paid calls in order: each query alone (its time is the query latency), the rest 100 texts at a time."""
    batches = []
    for group in GROUPS:
        texts = plan.texts[group]
        size = 1 if group == "query" else BATCH
        for start in range(0, len(texts), size):
            chunk = tuple(texts[start:start + size])
            batches.append(Batch(group, chunk, sha(group + "\n" + "\n".join(chunk))[:32]))
    return batches


# arrays in the store


def pack(values: Any, dtype: str = VECTOR_TYPE) -> Dict[str, Any]:
    array = np.asarray(values, dtype="float32").astype(dtype)
    return {"shape": list(array.shape), "dtype": dtype, "b64": base64.b64encode(zlib.compress(array.tobytes(), 6)).decode("ascii")}


def unpack(packed: Mapping[str, Any]) -> np.ndarray:
    dtype = packed.get("dtype", VECTOR_TYPE)
    raw = zlib.decompress(base64.b64decode(packed["b64"]))
    return np.frombuffer(raw, dtype=dtype).reshape(packed["shape"]).astype(np.float16 if dtype == VECTOR_TYPE else np.float32)


# the private records: JSON documents by key in the run's own collection


class MemoryHeld:
    """The run's collection in memory, with the methods of src.sound.parts.FirestoreStore that the run uses."""

    def __init__(self) -> None:
        self.data: Dict[str, bytes] = {}

    def get(self, key: str) -> Optional[bytes]:
        return self.data.get(key)

    def put(self, key: str, data: bytes) -> None:
        self.data[key] = data

    def delete(self, key: str) -> None:
        self.data.pop(key, None)

    def keys(self) -> List[str]:
        return list(self.data)


def held_for(state_store: Any) -> Any:
    """The run's collection on the edition's own Firestore store; any other store raises TypeError."""
    from src.sound.parts import FirestoreStore

    return FirestoreStore(state_store, COLLECTION)


def load(held: Any, key: str) -> Optional[Dict[str, Any]]:
    data = held.get(key)
    return json.loads(data) if data is not None else None


def save(held: Any, key: str, record: Mapping[str, Any]) -> None:
    data = json.dumps(record, separators=(",", ":"), default=str).encode("utf-8")
    if len(data) > RECORD_BYTES:
        raise Stop("record_size")  # the same every time: never tried again
    try:
        held.put(key, data)
    except Exception:
        raise Stop("unstored") from None


def list_fingerprint(plan: Plan) -> str:
    """The title list as the run reads it: every document text, in order."""
    return sha("\n".join(f"{group}\t{text}" for group in GROUPS if group != "query" for text in plan.texts[group]))


def record_bytes(rows: int) -> int:
    """The most an evening's record (or the meta record) can take for this many titles, before paying: raw bytes, base64,
    and a margin for zlib's worst case and the JSON around them."""
    night = rows * (SCORE_COLUMNS * 4 + 1) * 4 // 3
    meta = rows * 23  # a hashed key of 20 characters, quotes and a comma
    return int(max(night, meta) * 1.02) + 4096


def hashed_key(title: str) -> str:
    """The title as the list matches it, hashed: the stored records name no title."""
    return sha(title_key(title))[:20]


def _unit(matrix: Any) -> np.ndarray:
    matrix = np.asarray(matrix, dtype="float64")
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    return matrix / np.where(norms == 0, 1, norms)


# the score parts of one evening


def vocabulary(row_vocab: Sequence[Sequence[str]]) -> List[str]:
    """The genre and mood words that at least VOCAB_MIN_ROWS rows carry."""
    counts: Dict[str, int] = {}
    for words in row_vocab:
        for word in set(words):
            counts[word] = counts.get(word, 0) + 1
    return sorted(word for word, n in counts.items() if n >= VOCAB_MIN_ROWS)


def clash_words(near: Mapping[str, float]) -> set:
    """The words at or below the 25th percentile of their nearness to the evening."""
    if not near:
        return set()
    cut = float(np.percentile(list(near.values()), CLASH_PERCENTILE))
    return {word for word, value in near.items() if value <= cut}


def clashes(words: Sequence[str], low: set) -> bool:
    """A title clashes when it has a vocabulary word and more than half of them clash."""
    return bool(words) and 2 * sum(word in low for word in words) > len(words)


def components(plan: Plan, vectors: Mapping[str, Any], bge_rows: Any, bge_query: Callable[[str], Any],
               lines: Mapping[str, str]) -> Tuple[Dict[str, Dict[str, np.ndarray]], List[float]]:
    """Each evening's parts: e0, e1, artist, tags (NaN where a title lacks the field), bge, clash; and the seconds of each
    brute-force pass over the titles."""
    def matrix(texts: Sequence[str]) -> np.ndarray:
        return _unit(np.stack([vectors[t] for t in texts])) if texts else np.zeros((0, DIMENSIONS))

    titles = matrix(plan.row_title)
    tracks, track_at = matrix(plan.texts["track"]), {t: n for n, t in enumerate(plan.texts["track"])}
    makers, maker_at = matrix(plan.texts["artist"]), {t[len(DOC_PREFIX):]: n for n, t in enumerate(plan.texts["artist"])}
    word_vec = {t[len(DOC_PREFIX):]: _unit(vectors[t]) for t in plan.texts["tagword"]}
    row_tags = np.full((len(plan.row_title), DIMENSIONS), np.nan)
    for i, words in enumerate(plan.row_words):
        if words:
            row_tags[i] = _unit(np.mean([word_vec[w] for w in words], axis=0))
    vocab = vocabulary(plan.row_vocab)
    vocab_set = set(vocab)
    bge = _unit(bge_rows)
    middle = bge.mean(axis=0)  # as measured._middle
    bge_c = _unit(bge - middle)
    found, seconds = {}, []
    for day in plan.days:
        q = _unit(vectors[QUERY_PREFIX + lines[day]])
        started = time.perf_counter()
        e0 = titles @ q
        seconds.append(time.perf_counter() - started)
        by_track, by_maker = tracks @ q, makers @ q
        e1 = np.array([max(by_track[track_at[t]] for t in ts) for ts in plan.row_tracks])
        artist = np.array([max(by_maker[maker_at[m]] for m in ms) if ms else np.nan for ms in plan.row_makers])
        low = clash_words({w: float(word_vec[w] @ q) for w in vocab})
        clash = np.array([clashes([w for w in words if w in vocab_set], low) for words in plan.row_vocab])
        bq = _unit(np.asarray(bge_query(lines[day]), dtype="float64").reshape(-1))
        found[day] = {"e0": e0, "e1": e1, "artist": artist, "tags": row_tags @ q, "bge": bge @ bq, "bge_c": bge_c @ _unit(bq - middle),
                      "clash": clash}
    return found, seconds


# the arms, the ranks and the measures


def _filled(values: np.ndarray) -> np.ndarray:
    have = ~np.isnan(values)
    return np.where(have, values, values[have].mean() if have.any() else 0.0)


def _ranks(values: np.ndarray) -> np.ndarray:
    """1 + the number strictly higher, among the values that are not NaN; NaN stays NaN."""
    have = ~np.isnan(values)
    ordered = np.sort(values[have])
    ranks = np.full(values.shape, np.nan)
    ranks[have] = 1 + len(ordered) - np.searchsorted(ordered, values[have], side="right")
    return ranks


def arm_scores(c: Mapping[str, Any]) -> Dict[str, np.ndarray]:
    e0 = np.asarray(c["e0"], dtype="float64")
    fields = {"title": e0, "artist": np.asarray(c["artist"], dtype="float64"), "tags": np.asarray(c["tags"], dtype="float64")}
    weighted = sum(WEIGHTS[name] * _filled(values) for name, values in fields.items())
    fused = np.zeros_like(e0)
    for name, values in fields.items():
        ranks = _ranks(values)
        fused += np.where(np.isnan(ranks), 0.0, WEIGHTS[name] / (RRF_K + np.nan_to_num(ranks)))
    filtered = np.where(np.asarray(c["clash"]).astype(bool), -math.inf, e0)
    return {"B": np.asarray(c["bge"], dtype="float64"), "Bc": np.asarray(c["bge_c"], dtype="float64"), "E0": e0, "E1": np.asarray(c["e1"], dtype="float64"),
            "E2w": weighted, "E2r": fused, "E3": filtered}


def rank_of(scores: np.ndarray, i: int) -> Optional[int]:
    """1 + the number of titles scored strictly higher; None for a title the filter took out."""
    if scores[i] == -math.inf:
        return None
    return 1 + int((scores > scores[i]).sum())


METRICS = ("r50", "r200", "mrr", "auc")


def measures(nights: Mapping[str, Sequence[Tuple[bool, float, Optional[int]]]], days: Sequence[str]) -> Dict[str, Any]:
    """recall@50, recall@200 and MRR over passing titles, and analyse.py's within-night AUC, over these days (repeats count)."""
    conc = pairs = 0.0
    ranks: List[float] = []
    every: List[float] = []
    n_fail = 0
    for day in days:
        passed = [x for x in nights[day] if x[0]]
        failed = [x for x in nights[day] if not x[0]]
        n_fail += len(failed)
        for p in passed:
            for f in failed:
                pairs += 1
                conc += 1 if p[1] > f[1] else 0.5 if p[1] == f[1] else 0
        ranks += [math.inf if p[2] is None else p[2] for p in passed]
        every += [math.inf if x[2] is None else x[2] for x in nights[day]]
    r = np.array(ranks, dtype="float64") if ranks else np.array([np.nan])
    a = np.array(every, dtype="float64") if every else np.array([np.nan])
    return {"r50": float(np.mean(r <= 50)), "r200": float(np.mean(r <= 200)), "mrr": float(np.mean(1 / r)),
            "r200_all": float(np.mean(a <= 200)),
            "auc": conc / pairs if pairs else math.nan, "median_rank": float(np.median(r)), "n_pass": len(ranks), "n_fail": n_fail}


def paired_interval(arm: Mapping[str, Any], base: Mapping[str, Any], days: Sequence[str]) -> Dict[str, Dict[str, List[float]]]:
    """Percentile intervals (95 and 99) of arm minus base over a paired bootstrap of the nights, as analyse.boot."""
    rng = random.Random(SEED)
    diffs: Dict[str, List[float]] = {m: [] for m in METRICS}
    days = list(days)
    for _ in range(BOOTSTRAP):
        sample = [rng.choice(days) for _ in days]
        a, b = measures(arm, sample), measures(base, sample)
        for m in METRICS:
            if not (math.isnan(a[m]) or math.isnan(b[m])):
                diffs[m].append(a[m] - b[m])
    return {m: {"95": [float(np.percentile(xs, 2.5)), float(np.percentile(xs, 97.5))],
                "99": [float(np.percentile(xs, 0.5)), float(np.percentile(xs, 99.5))]}
            for m, xs in diffs.items() if xs}


def compare(arm: Mapping[str, Any], base: Mapping[str, Any], days: Sequence[str]) -> Dict[str, Any]:
    a, b = measures(arm, days), measures(base, days)  # unrounded: the decision reads these; only the printing rounds
    return {**{m: a[m] - b[m] for m in METRICS if not (math.isnan(a[m]) or math.isnan(b[m]))},
            "ci": paired_interval(arm, base, days)}


def _passes_b(table: Mapping[str, Any], level: str) -> bool:
    return table["ci"]["r200"][level][0] > 0 and table["r200"] >= LEAST_GAIN and table["mrr"] >= 0


def decide(vs_b: Mapping[str, Mapping[str, Any]], vs_e0: Mapping[str, Mapping[str, Any]],
           vs_bc: Optional[Mapping[str, Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """The rule frozen in the spec: E0 against B first; a secondary arm beats E0 only with its 99% interval above 0. An arm that
    passes against B must also reach the centred baseline's recall@200."""
    vs_bc = vs_bc or {}

    def _passes(table: Mapping[str, Any], level: str, arm: str) -> bool:
        return _passes_b(table, level) and (arm not in vs_bc or vs_bc[arm]["r200"] >= 0)

    if "E0" in vs_b and _passes(vs_b["E0"], "95", "E0"):
        better = [arm for arm in SECONDARY if arm in vs_e0 and vs_e0[arm]["ci"]["r200"]["99"][0] > 0]
        build = max(better, key=lambda arm: vs_e0[arm]["r200"]) if better else "E0"
        return {"verdict": "worth building", "build": build}
    passing = [arm for arm in SECONDARY if arm in vs_b and _passes(vs_b[arm], "99", arm)]
    if passing:
        return {"verdict": "worth building", "build": max(passing, key=lambda arm: vs_b[arm]["r200"])}
    return {"verdict": "not worth building", "build": None}


def floor(*, nights_planned: int, nights_used: int, passing_scored: int, expected_pass: int = PASS_EXPECTED) -> Optional[str]:
    """Why there is no verdict, or None: more than 3 evenings lost, or more than 10 of the expected passing titles."""
    if nights_planned - nights_used > MOST_NIGHTS_LOST:
        return f"nights_lost={nights_planned - nights_used}"
    if expected_pass - passing_scored > MOST_PASSING_LOST:
        return f"passing_lost={expected_pass - passing_scored}"
    return None


# the ledger


def ledger_room(stored: Mapping[str, Any], holds: int, month: str = "0000-00") -> Dict[str, Any]:
    """Whether the month's ledger document keeps the fold rule's room (about 100 holds) after these holds.

    A plain month takes each hold at about 1.5 kB (the reservations field is not indexed in the live database). A folded
    month keeps settled holds compressed, so each new one is taken at the compressed size of those it holds, with a margin,
    plus one plain hold open at a time.
    """
    used, entries = ledger_fold.measure(month, dict(stored), ledger_fold.EXEMPT)
    each = HOLD_BYTES
    if ledger_fold.is_folded(stored):
        kept = stored.get(ledger_fold.FIELD) or {}
        count, packed = kept.get("count") or 0, kept.get("zlib_json") or b""
        if count:
            each = int(Decimal(len(packed)) / Decimal(count) * FOLD_MARGIN) + 1
        projected = used + holds * each + HOLD_BYTES
    else:
        projected = used + holds * each
    limit = ledger_fold.DOCUMENT_LIMIT - ledger_fold.ROOM_BYTES
    return {"ok": projected <= limit and entries <= ledger_fold.ENTRY_LIMIT - ledger_fold.ROOM_ENTRIES,
            "bytes_now": used, "bytes_after": projected, "bytes_limit": limit, "entries": entries, "per_hold": each}


def _holds(stored: Mapping[str, Any]) -> Dict[str, Any]:
    holds = ledger_fold.unfold(dict(stored)).get("reservations")
    return holds if isinstance(holds, dict) else {}


def ledger_check(before: set, stored: Mapping[str, Any], calls: Sequence[int]) -> Dict[str, Any]:
    """This start's holds in the ledger against its own counted calls: the same number, the same tokens, all settled."""
    ours = [hold for name, hold in _holds(stored).items() if name not in before and hold.get("operation") == OPERATION]
    tokens = sorted(int((hold.get("request_context") or {}).get("admitted_input_tokens") or -1) for hold in ours)
    spend = sum((Decimal(str(hold.get("actual_gross_usd") or hold.get("max_gross_usd") or 0)) for hold in ours), Decimal(0))
    settled = sum(hold.get("status") == "settled" for hold in ours)
    return {"holds": len(ours), "settled": settled, "tokens": sum(t for t in tokens if t > 0), "spend": str(spend),
            "matches": tokens == sorted(calls) and settled == len(ours)}


# the paid part


def batch_id(batch: Batch) -> str:
    return f"{BATCH_KIND}:{batch.id}"


def night_id(day: str) -> str:
    return f"{NIGHT_KIND}:{day}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def starts(held: Any) -> Dict[str, Dict[str, Any]]:
    return load(held, STARTS_ID) or {}


def _save_start(held: Any, run_key: str, start: Mapping[str, Any]) -> None:
    every = starts(held)
    every[run_key] = dict(start)
    save(held, STARTS_ID, every)


def spent_so_far(held: Any) -> Decimal:
    """What every start has spent, each paid or perhaps-paid call at the guard's own reserved figure."""
    return sum((Decimal(str(s.get("spent") or 0)) for s in starts(held).values()), Decimal(0))


def fake_vector(text: str) -> np.ndarray:
    """A fixed unit vector for a text: the sum of a vector for each of its words, so texts that share words are near."""
    total = np.zeros(DIMENSIONS)
    for word in re.findall(r"\w+", text.casefold()) or [text]:
        seed = int(hashlib.sha256(word.encode("utf-8")).hexdigest()[:8], 16)
        total += np.random.default_rng(seed).normal(size=DIMENSIONS)
    return (total / (np.linalg.norm(total) or 1)).astype("float32")


def _contents(texts: Sequence[str]) -> List[Any]:
    from google.genai import types

    return [types.Content(parts=[types.Part(text=t)]) for t in texts]  # one Content per text: one vector each


def _count_free(raw_client: Any, texts: Sequence[str]) -> int:
    """The tokens of these texts by countTokens, which is free, 100 texts to a request."""
    total = 0
    for start in range(0, len(texts), BATCH):
        found = raw_client.models.count_tokens(model=MODEL, contents=_contents(texts[start:start + BATCH])).total_tokens
        if type(found) is not int or found < 0:
            raise Stop("count")
        total += found
    return total


class _Timed:
    """The provider's client, keeping the time of the last embedding call."""

    def __init__(self, raw: Any) -> None:
        self.seconds: Optional[float] = None
        self._raw = raw
        self.models = SimpleNamespace(embed_content=self._embed, count_tokens=raw.models.count_tokens)

    def _embed(self, **request: Any) -> Any:
        started = time.perf_counter()
        try:
            return self._raw.models.embed_content(**request)
        finally:
            self.seconds = time.perf_counter() - started


def _ask(client: Any, timed: _Timed, budget: Budget, held: Any, batch: Batch, run_key: str, start: Dict[str, Any],
         calls: List[int]) -> np.ndarray:
    """One paid call with no retry. Before the call, this start's spend and the batch's pending record are stored at the
    guard's reserved figure, so a start that dies after paying counts the call; a later start asks again and counts it again."""
    counted: Dict[str, Any] = {}

    def before() -> None:
        tokens = int(budget._counted.get("admitted_input_tokens") or 0)
        after = {**start, "spent": str(Decimal(start["spent"]) + budget.last), "calls": start["calls"] + 1, "written_at": _now()}
        _save_start(held, run_key, after)  # stored first: this start's figures change only once the store has them
        start.update(after)
        counted.update(tokens=tokens, cost=budget.last)
        save(held, batch_id(batch), {"record_schema": 1, "kind": BATCH_KIND, "status": "pending", "group": batch.group,
                                       "count": len(batch.texts), "cost": str(budget.last), "tokens": counted["tokens"],
                                       "written_at": _now()})

    budget.last = None
    budget.before_call = before
    try:
        reply = client.models.embed_content(model=MODEL, contents=_contents(batch.texts), config={"output_dimensionality": DIMENSIONS})
    except CapReached:
        raise Stop("cap") from None
    except Exception as error:
        if isinstance(error, Stop) or "cost" not in counted:  # nothing was sent: a record that was not stored, or a guard refusal
            if budget.last is not None:
                budget.release()
            raise Stop(str(error) if isinstance(error, Stop) else "blocked") from None
        if refused_before_dispatch(error):
            budget.release()
            start.update(spent=str(Decimal(start["spent"]) - counted["cost"]), calls=start["calls"] - 1, written_at=_now())
            _save_start(held, run_key, start)
            held.delete(batch_id(batch))
            raise Stop("blocked") from None
        raise Stop("provider") from None  # the call may be paid for: its cost stands and its record stays pending
    calls.append(counted["tokens"])
    try:
        vectors = np.array([e.values for e in reply.embeddings], dtype="float32")
    except (AttributeError, TypeError, ValueError):
        raise Stop("reply") from None
    if vectors.shape != (len(batch.texts), DIMENSIONS) or not np.all(np.isfinite(vectors)):
        raise Stop("reply")
    packed = pack(vectors)
    done = {"record_schema": 1, "kind": BATCH_KIND, "status": "done", "group": batch.group, "count": len(batch.texts),
            "cost": str(counted["cost"]), "tokens": counted["tokens"], "seconds": round(timed.seconds or 0.0, 4), "vectors": packed,
            "written_at": _now()}
    for attempt in range(DONE_TRIES):
        try:
            save(held, batch_id(batch), done)
            break
        except Stop as stop:
            if str(stop) != "unstored" or attempt == DONE_TRIES - 1:
                raise
            time.sleep(RETRY_PAUSE_SECONDS * (attempt + 1))
    return unpack(packed).astype("float32")  # the stored precision, as a later start reads it


def _coverage(rows: Sequence[Mapping[str, Any]], plan: Plan) -> Dict[str, Any]:
    tracks = [item for row in rows for item in row["tracks"]]
    return {"rows": len(rows), "tracks": len(tracks), "tracks_with_maker": sum(bool((t.get("maker") or "").strip()) for t in tracks),
            "rows_with_maker": sum(bool(m) for m in plan.row_makers), "rows_with_genre_or_mood": sum(bool(v) for v in plan.row_vocab),
            "rows_with_any_tag": sum(bool(w) for w in plan.row_words), "rows_with_album": 0, "vocabulary": len(vocabulary(plan.row_vocab)),
            "texts": {group: len(texts) for group, texts in plan.texts.items()}}


def _finish(held: Any, plan: Plan, rows: Sequence[Mapping[str, Any]], vectors: Mapping[str, Any], records: Mapping[str, Any],
            bge_rows: Any, bge_embed: Callable[[Sequence[str]], Any], lines: Mapping[str, str], batches: Sequence[Batch]) -> Dict[str, Any]:
    found, seconds = components(plan, vectors, bge_rows, lambda line: np.asarray(bge_embed([line]))[0], lines)
    for day, parts in found.items():
        packed = {name: pack(values, CLASH_TYPE if name == "clash" else SCORE_TYPE) for name, values in parts.items()}
        save(held, night_id(day), {"record_schema": 1, "kind": NIGHT_KIND, "date": day, "line_sha256": sha(lines[day]),
                                   "components": packed, "written_at": _now()})
    by_group = {g: {"tokens": 0, "spend": Decimal(0), "calls": 0} for g in GROUPS}
    for batch in batches:
        by_group[batch.group]["tokens"] += int(records[batch.id].get("tokens") or 0)
        by_group[batch.group]["spend"] += Decimal(str(records[batch.id].get("cost") or 0))
        by_group[batch.group]["calls"] += 1
    cost = {"groups": {g: {**v, "spend": str(v["spend"])} for g, v in by_group.items()},
            "arms": {arm: {"tokens": sum(by_group[g]["tokens"] for g in gs),
                           "spend": str(sum((by_group[g]["spend"] for g in gs), Decimal(0)))} for arm, gs in ARM_GROUPS.items()}}
    n = {g: len(plan.texts[g]) for g in GROUPS}
    size = lambda count: count * DIMENSIONS * 2
    index = {"B": len(rows) * 384 * 2, "Bc": len(rows) * 384 * 2, "E0": size(n["title"]), "E1": size(n["track"]),
             "E2": size(n["title"] + n["artist"] + n["tagword"] + len(rows)), "E3": size(n["title"] + n["tagword"])}
    query_seconds = [float(records[b.id].get("seconds") or 0) for b in batches if b.group == "query"]
    checks = [s.get("ledger") or {} for s in starts(held).values()]
    meta = {"record_schema": 1, "kind": "search_eval_e2_meta", "complete": True, "nights": plan.days, "model": MODEL,
            "dimensions": DIMENSIONS, "prefixes": {"document": DOC_PREFIX, "query": QUERY_PREFIX},
            "title_keys": [hashed_key(row["title"]) for row in rows], "coverage": _coverage(rows, plan), "cost": cost,
            "index_bytes": index,
            "latency": {"query_call_seconds": query_seconds, "query_call_median": statistics.median(query_seconds) if query_seconds else None,
                        "scoring_seconds_median": statistics.median(seconds) if seconds else None},
            "ledger": {"starts": len(checks), "matches": bool(checks) and all(c.get("matches") is True for c in checks),
                       "holds": sum(int(c.get("holds") or 0) for c in checks), "tokens": sum(int(c.get("tokens") or 0) for c in checks),
                       "spend": str(sum((Decimal(str(c.get("spend") or 0)) for c in checks), Decimal(0)))},
            "written_at": _now()}
    save(held, META_ID, meta)
    return meta


def run(held: Any, rows: Sequence[Mapping[str, Any]], bge_rows: Any, bge_embed: Callable[[Sequence[str]], Any],
        lines: Mapping[str, Optional[str]], raw_client: Any, guard: Any, *, cap: Decimal, run_key: str,
        ledger: Callable[[], Mapping[str, Any]], deadline_minutes: float = DEADLINE_MINUTES,
        clock: Callable[[], float] = time.monotonic, began: Optional[float] = None) -> List[str]:
    """The whole paid part on these rows and evenings. Returns the log lines: numbers and fixed codes only. began is when the
    deadline's clock started (the start of the process, in Actions)."""
    began = clock() if began is None else began
    missing = sum(not line for line in lines.values())
    if missing:
        return [LINE + f"refused=missing count={missing}"]
    plan = make_plan(rows, lines)  # type: ignore[arg-type]
    batches = make_batches(plan)
    records: Dict[str, Any] = {}
    vectors: Dict[str, Any] = {}
    for batch in batches:
        found = load(held, batch_id(batch))
        if isinstance(found, dict) and found.get("status") == "done":
            records[batch.id] = found
            vectors.update(zip(batch.texts, unpack(found["vectors"]).astype("float32")))
    pending = [b for b in batches if b.id not in records]
    fingerprint = list_fingerprint(plan)
    if any(s.get("list_sha256") not in (None, fingerprint) for s in starts(held).values()):
        return [LINE + "refused=list_changed"]  # a rebuilt title list: the stored batches belong to another list
    if record_bytes(len(rows)) > RECORD_BYTES:
        return [LINE + f"refused=record_size rows={len(rows)} bytes={record_bytes(len(rows))} limit={RECORD_BYTES}"]
    spent_before = spent_so_far(held)
    out = [LINE + f"texts={sum(len(b.texts) for b in batches)} batches={len(batches)} pending={len(pending)} spent_before={spent_before:.6f}"]
    if pending:
        try:
            tokens = _count_free(raw_client, [t for b in pending for t in b.texts])
        except Exception:
            return out + [LINE + "refused=count"]
        planned = Decimal(tokens) * RATE_PER_MILLION / 1_000_000
        out.append(LINE + f"counted_tokens={tokens} planned_spend={planned:.6f} cap={cap}")
        if spent_before + planned > ROOM_SHARE * cap:
            return out + [LINE + "refused=room_cap"]
        try:
            stored = ledger()
            room = ledger_room(stored, len(pending), datetime.now(timezone.utc).strftime("%Y-%m"))
            before = set(_holds(stored))
        except Exception:
            return out + [LINE + "refused=ledger_unreadable"]
        out.append(LINE + f"ledger_bytes_now={room['bytes_now']} ledger_bytes_after={room['bytes_after']} limit={room['bytes_limit']}")
        if not room["ok"]:
            return out + [LINE + "refused=ledger_room"]
        start: Dict[str, Any] = {"spent": "0", "calls": 0, "list_sha256": fingerprint, "written_at": _now()}
        budget, timed, calls, stopped = Budget(cap, spent_before), _Timed(raw_client), [], "none"
        client = guard_genai_client(timed, CappedGuard(guard, budget))
        try:
            for n, batch in enumerate(pending):
                if n and (clock() - began) / 60 >= deadline_minutes:
                    raise Stop("deadline")
                vectors.update(zip(batch.texts, _ask(client, timed, budget, held, batch, run_key, start, calls)))
                records[batch.id] = load(held, batch_id(batch))
        except Stop as stop:
            stopped = str(stop)
        try:
            start["ledger"] = ledger_check(before, ledger(), calls)
        except Exception:
            start["ledger"] = {"matches": False, "unreadable": True}
        if start["calls"] or calls:
            start["written_at"] = _now()
            try:
                _save_start(held, run_key, start)
            except Stop:
                stopped = "unstored"
        out.append(LINE + f"calls={len(calls)} spent_this_start={Decimal(start['spent']):.6f} stopped={stopped} "
                   f"ledger_holds={start['ledger'].get('holds')} ledger_matches={int(start['ledger'].get('matches') is True)}")
        if stopped != "none":
            return out
    try:
        meta = _finish(held, plan, rows, vectors, records, bge_rows, bge_embed, lines, batches)  # type: ignore[arg-type]
    except Stop as stop:
        return out + [LINE + f"stopped={stop}"]
    return out + [LINE + f"complete=1 nights={len(plan.days)} rows={len(rows)} ledger_matches={int(meta['ledger']['matches'])} "
                  f"spend_total={Decimal(meta['ledger']['spend']):.6f}"]


# the local score


def score(held: Any, labels: Sequence[Mapping[str, Any]], lines: Mapping[str, str], *,
          expected_pass: int = PASS_EXPECTED) -> Dict[str, Any]:
    """Every arm's measures and intervals, and the verdict, from the stored records and the private labels."""
    meta = load(held, META_ID)
    if not isinstance(meta, dict) or meta.get("complete") is not True:
        raise Stop("incomplete")
    at: Dict[str, int] = {}
    for n, key in enumerate(meta["title_keys"]):
        at.setdefault(key, n)
    nights, counts = {}, {"used": 0, "line_differs": 0, "missing": 0}
    for day in meta["nights"]:
        record = load(held, night_id(day))
        if record is None:
            counts["missing"] += 1
        elif not lines.get(day) or sha(lines[day]) != record.get("line_sha256"):
            counts["line_differs"] += 1
        else:
            counts["used"] += 1
            parts = {name: unpack(p).astype("float64") for name, p in record["components"].items()}
            parts["clash"] = parts["clash"] > 0.5
            nights[day] = arm_scores(parts)
    pairs = {"matched": 0, "unmatched": 0, "pass": 0, "fail": 0}
    per_arm: Dict[str, Dict[str, List[Tuple[bool, float, Optional[int]]]]] = {arm: {day: [] for day in nights} for arm in ARMS}
    for label in labels:
        day = label["night"]
        if day not in nights:
            continue
        i = at.get(hashed_key(label["title"]))
        if i is None:
            pairs["unmatched"] += 1
            continue
        pairs["matched"] += 1
        pairs["pass" if label["pass"] else "fail"] += 1
        for arm in ARMS:
            scores = nights[day][arm]
            per_arm[arm][day].append((bool(label["pass"]), float(scores[i]), rank_of(scores, i)))
    days = sorted(nights)
    vs_b = {arm: compare(per_arm[arm], per_arm["B"], days) for arm in ARMS if arm not in ("B", "Bc")}
    vs_e0 = {arm: compare(per_arm[arm], per_arm["E0"], days) for arm in SECONDARY}
    vs_bc = {arm: compare(per_arm[arm], per_arm["Bc"], days) for arm in ("E0", *SECONDARY)}
    labelled_nights = {str(label["night"]) for label in labels}  # the spec's evenings, whatever was dispatched
    why = floor(nights_planned=len(labelled_nights), nights_used=len(labelled_nights & set(nights)), passing_scored=pairs["pass"], expected_pass=expected_pass)
    decision = {"verdict": "no verdict", "build": None, "why": why} if why else decide(vs_b, vs_e0, vs_bc)
    decision["note"] = NOTE
    return {"nights": counts, "pairs": pairs, "arms": {arm: measures(per_arm[arm], days) for arm in ARMS}, "vs_B": vs_b,
            "vs_E0": vs_e0, "vs_Bc": vs_bc, "decision": decision, "cost": meta.get("cost"), "index_bytes": meta.get("index_bytes"),
            "latency": meta.get("latency"), "coverage": meta.get("coverage"), "ledger": meta.get("ledger")}


def _ci(pair: Sequence[float]) -> str:
    return f"[{pair[0]:+.4f}, {pair[1]:+.4f}]"


def score_lines(result: Mapping[str, Any]) -> List[str]:
    out = [LINE + f"nights_used={result['nights']['used']} line_differs={result['nights']['line_differs']} pairs={result['pairs']['matched']} "
           f"pass={result['pairs']['pass']} fail={result['pairs']['fail']} unmatched={result['pairs']['unmatched']}"]
    for arm, m in result["arms"].items():
        line = (f"{arm:4} r50={m['r50']:.3f} r200={m['r200']:.3f} mrr={m['mrr']:.4f} median_rank={m['median_rank']:.0f} "
                f"[diagnostic r200_all={m['r200_all']:.3f} auc={m['auc']:.3f}]")
        t = result["vs_B"].get(arm)
        if t:
            line += f" | vs B r200 {t['r200']:+.3f} 95% {_ci(t['ci']['r200']['95'])} 99% {_ci(t['ci']['r200']['99'])} mrr {t['mrr']:+.4f}"
        out.append(LINE + line)
    for arm, t in result["vs_E0"].items():
        out.append(LINE + f"{arm:4} vs E0 r200 {t['r200']:+.3f} 99% {_ci(t['ci']['r200']['99'])}")
    for arm, t in result["vs_Bc"].items():
        out.append(LINE + f"{arm:4} vs Bc r200 {t['r200']:+.3f} 95% {_ci(t['ci']['r200']['95'])}")
    d = result["decision"]
    return out + [LINE + f"verdict={d['verdict'].replace(' ', '_')} build={d['build']}" + (f" why={d['why']}" if d.get("why") else ""),
                  LINE + "note: " + d["note"]]


# commands


def parse_cap(text: Any) -> Optional[Decimal]:
    try:
        cap = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        return None
    return cap if cap.is_finite() and Decimal(0) < cap <= MAX_CAP else None


def parse_nights(text: Any) -> Optional[List[str]]:
    names = sorted({name.strip() for name in str(text or "").split(",") if name.strip()})
    for name in names:
        found = PRACTICE_ID.fullmatch(name)
        try:
            date.fromisoformat(found.group(1)) if found else None
        except ValueError:
            found = None
        if not found:
            return None
    return names if 1 <= len(names) <= MOST_NIGHTS else None


def _real(days: Sequence[str]) -> Tuple[Any, ...]:
    """The store, the live list's rows and stored bge vectors, the bge function, the evenings' lines, the raw Gemini client,
    the spend guard and the month's ledger reader. Built only inside Actions."""
    from google import genai

    from scripts import replay_by_measure as rbm
    from scripts.build_music_catalogue import COLLECTION as CATALOGUE_COLLECTION, FirestoreStore, MODEL as BGE, ModelFilesError, fastembed_function
    from src.sound import catalogue, measured
    from src.state_store import _FirestoreRestClient, get_state_store
    from src.zeitgeist.automatic_spend import TARGET
    from src.zeitgeist.spend_guard import get_spend_guard

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key or os.environ.get("ZEITGEIST_LIVE_LLM") != "1":
        raise Stop("client")
    store = get_state_store(repo_root=ROOT)
    try:
        held = held_for(store)
    except TypeError:
        raise Stop("store") from None
    try:
        embed, revision = fastembed_function()
    except ModelFilesError:
        raise Stop("model") from None
    try:
        made = catalogue.load(FirestoreStore(store, CATALOGUE_COLLECTION), today=datetime.now(timezone.utc).date(), model=BGE, revision=revision)
    except catalogue.CatalogueError:
        raise Stop("catalogue") from None
    evenings = rbm.practice_evenings(store)
    lines = {day: (measured._line(evenings[day]) if day in evenings else None) for day in days}
    ledger_client = _FirestoreRestClient(TARGET["project_id"], TARGET["database_id"])
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    return (held, made.rows, made.vectors.astype("float32"), lambda texts: np.asarray(embed(list(texts))), lines,
            gemini_client(key), get_spend_guard(credential_keys={"gemini": key}),
            lambda: ledger_client.get_document(TARGET["collection"], month).to_dict())


def gemini_client(key: str) -> Any:
    """The raw Gemini client, waiting at most CALL_TIMEOUT_SECONDS for any one request."""
    from google import genai
    from google.genai import types

    return genai.Client(api_key=key, http_options=types.HttpOptions(timeout=CALL_TIMEOUT_SECONDS * 1000))


def purge(held: Any, *, apply: bool, count: Optional[int]) -> List[str]:
    """The run's collection: listed by kind; deleted only with apply and the count the listing printed. Main runs it only
    after the owner has confirmed, once the verdict is written."""
    keys = sorted(held.keys())
    kinds: Dict[str, int] = {}
    for key in keys:
        kind = key.split(":", 1)[0]
        kinds[kind] = kinds.get(kind, 0) + 1
    out = [LINE + f"collection={collection_name(held)} documents={len(keys)} spent={spent_so_far(held)} "
           + " ".join(f"{k}={n}" for k, n in sorted(kinds.items()))]
    if not apply:
        return out + [LINE + f"dry=1 to delete: purge --apply --count {len(keys)}"]
    if count != len(keys):
        return out + [LINE + "refused=count"]
    for key in keys:
        held.delete(key)
    return out + [LINE + f"deleted={len(keys)} remaining={len(held.keys())}"]  # listed again: a listing can end early


def collection_name(held: Any) -> str:
    """The collection as the store names it, with the store's prefix."""
    state = getattr(held, "_state", None)
    return state._col(COLLECTION) if state is not None else COLLECTION


def _run_key() -> str:
    if os.environ.get("GITHUB_RUN_ID"):
        return f"{os.environ['GITHUB_RUN_ID']}-{os.environ.get('GITHUB_RUN_ATTEMPT') or 1}"
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")


def _run_main(cap_text: str, nights_text: str) -> List[str]:
    cap, days = parse_cap(cap_text), parse_nights(nights_text)
    if cap is None:
        return [LINE + "refused=cap"]
    if days is None:
        return [LINE + "refused=nights"]
    try:
        store, rows, bge_rows, bge_embed, lines, raw, guard, ledger = _real(days)
    except Stop as stop:
        return [LINE + f"refused={stop}"]
    return run(store, rows, bge_rows, bge_embed, lines, raw, guard, cap=cap, run_key=_run_key(), ledger=ledger, began=PROCESS_STARTED)


def fake_world() -> SimpleNamespace:
    """Invented titles, makers, tags, evenings and labels; a provider that counts words and embeds by fake_vector; and the
    real automatic guard on an in-memory ledger with embedding-2 in its policy, built as the tests build it."""
    import copy

    from google.genai import types

    from src.zeitgeist import automatic_spend as auto
    from tests.test_automatic_guard import budget
    from tests.test_embedding2_guard import embedding2_limits

    guard = budget()
    account = guard.automatic_policy["providers"]["gemini"]["account"]
    account["request_limits"][OPERATION] = embedding2_limits()
    account["operation_caps_usd"][OPERATION] = "0.04096"
    guard.expected_policy_sha = auto.digest(guard.automatic_policy)
    guard.ledger.document["automatic_policy_sha256"] = guard.expected_policy_sha
    guard.ledger.document["providers"]["gemini"].update(copy.deepcopy(account))
    places = ["Harbour", "Kiln", "Coin", "River", "Lantern", "Snow", "Copper", "Glass", "Field", "Bell"]
    kinds = [("ambient", "calm"), ("rock", "energetic"), ("classical", "sad"), ("electronic", "happy")]
    rows = []
    for n in range(240):
        genre, mood = kinds[n % 4]
        tags = {"genres": [genre], "moods": [mood], "instruments": ["piano"] if n % 3 == 0 else []}
        rows.append({"title": f"{places[n % 10]} {places[(n // 10) % 10]} {n}", "tags": tags,
                     "tracks": [{"id": str(n), "maker": f"Maker {n % 17}" if n % 29 else "", "tags": tags}]})
    lines = {"2026-11-20-g1": "Harbour. Quiet harbour mornings and calm water", "2026-11-21-g2": "Kiln. A small fire kept going",
             "2026-11-22-g3": "Coin. Counted at noon in the copper light"}

    def count_tokens(*, model: str, contents: Any, config: Any = None) -> Any:
        items = contents if isinstance(contents, list) else [contents]
        return SimpleNamespace(total_tokens=sum(len((c if isinstance(c, str) else c.parts[0].text).split()) + 2 for c in items))

    def embed_content(*, model: str, contents: Any, config: Any) -> Any:
        texts = [c["parts"][0]["text"] if isinstance(c, dict) else c.parts[0].text for c in contents]
        return types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=fake_vector(t).tolist()) for t in texts])

    bge_embed = lambda texts: np.array([fake_vector(t)[:16] for t in texts])
    labels = [{"night": day, "title": rows[i]["title"], "pass": i % 3 == 0}
              for day, first in zip(sorted(lines), (0, 1, 2)) for i in range(first, 240, 23)]
    return SimpleNamespace(store=MemoryHeld(), rows=rows, bge_rows=bge_embed([r["title"] for r in rows]), bge_embed=bge_embed,
                           lines=lines, raw=SimpleNamespace(models=SimpleNamespace(embed_content=embed_content, count_tokens=count_tokens)),
                           guard=guard, labels=labels)


def _fake_main() -> List[str]:
    w = fake_world()
    lines = run(w.store, w.rows, w.bge_rows, w.bge_embed, w.lines, w.raw, w.guard, cap=MAX_CAP, run_key="local-fake",
                ledger=lambda: w.guard.ledger.document)
    if not any(line.startswith(LINE + "complete=1") for line in lines):
        return lines
    return lines + score_lines(score(w.store, w.labels, w.lines, expected_pass=sum(l["pass"] for l in w.labels)))


def _score_main(labels_path: str, lines_path: str, out_dir: str) -> List[str]:
    from scripts.compare_arms_local import _inside_git_checkout, _write_private
    from src.state_store import get_state_store

    out = Path(out_dir).expanduser().resolve()
    if _inside_git_checkout(out):
        return [LINE + "refused=checkout"]
    data = json.loads(Path(labels_path).expanduser().read_text(encoding="utf-8"))
    labels = [{"night": l["night"], "title": l["title"], "pass": bool(l["pass"])} for l in data["labels"] if l.get("set") == "A"]
    evenings = json.loads(Path(lines_path).expanduser().read_text(encoding="utf-8"))
    lines = {day: f"{e['word']}. {e['phrase']}" for day, e in evenings.items()}
    result = score(held_for(get_state_store(repo_root=ROOT)), labels, lines)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write_private(out / "search-eval-e2-result.json", json.dumps(result, indent=1, sort_keys=True, default=str) + "\n")
    return score_lines(result)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--local-fake", action="store_true", help="invented data, fake provider, real guard on an in-memory ledger")
    modes = parser.add_subparsers(dest="mode")
    paid = modes.add_parser("run")
    paid.add_argument("--cap", default=None)
    paid.add_argument("--nights", default=None)
    local = modes.add_parser("score")
    local.add_argument("--labels", required=True)
    local.add_argument("--lines", required=True)
    local.add_argument("--out", required=True)
    gone = modes.add_parser("purge", help="list the run's collection; with --apply and the listed --count, delete it")
    gone.add_argument("--apply", action="store_true")
    gone.add_argument("--count", type=int, default=None)
    args = parser.parse_args(argv)
    actions = os.environ.get("GITHUB_ACTIONS") == "true"
    if args.mode == "purge":
        if actions:
            print(LINE + "refused=actions")
            return 2
        from src.state_store import get_state_store

        lines = purge(held_for(get_state_store(repo_root=ROOT)), apply=args.apply, count=args.count)
        print("\n".join(lines))
        return 0 if not any("refused=" in line for line in lines) else 2
    if args.local_fake or args.mode == "score":
        if actions:
            print(LINE + "refused=actions")
            return 2
        lines = _fake_main() if args.local_fake else _score_main(args.labels, args.lines, args.out)
        print("\n".join(lines))
        return 0 if any(line.startswith(LINE + "verdict=") for line in lines) else 2
    if args.mode != "run":
        parser.print_usage()
        return 2
    if not actions:
        print(LINE + "refused=local")
        return 2
    if os.environ.get("GITHUB_REF") != MAIN_REF:
        print(LINE + "refused=ref")
        return 2
    cap = args.cap if args.cap is not None else os.environ.get("SEARCH_EVAL_CAP", "")
    nights = args.nights if args.nights is not None else os.environ.get("SEARCH_EVAL_NIGHTS", "")
    # Library prints and log records can carry private text; none of it leaves this process.
    hidden = StringIO()
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stdout(hidden), redirect_stderr(hidden):
            try:
                lines = _run_main(cap, nights)
            except BaseException:
                lines = [LINE + "failed=1"]
    finally:
        logging.disable(logging.NOTSET)
    print("\n".join(lines))
    return 0 if any(line.startswith(LINE + "complete=1") for line in lines) else 3


if __name__ == "__main__":
    raise SystemExit(main())
