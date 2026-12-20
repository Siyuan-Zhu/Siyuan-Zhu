"""The music catalogue: the tracks we may offer, the vectors of their titles, and the nearest titles.

A track is kept with all that its page needs, so that a night asks Jamendo's API nothing. The
embedding model is passed in as a function, so nothing here imports it.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import re
import struct
import unicodedata
from dataclasses import dataclass

import numpy as np

from src.zeitgeist.soundtrack import LICENCES as LICENCE_PAGES

# The model's own prefix for a question that looks for passages; titles are embedded without it.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
NEAR_UNSAID = 250
NEAR_PHRASE = 50
# The phrase list is cut from this many nearest, so that titles already taken do not empty it.
PHRASE_POOL = 400
SCHEMA_VERSION = 2  # 2: a track also has its maker, licence, page, play address and loudness
HEADER_KEY = "header"
# A part has to fit in one document of the store (a little under 1 MiB): 900 vectors of 384 half-floats and their text.
ROWS_PER_PART = 900
# A part is also cut by its measured size, so that it stays well inside one document of the store (1 MiB).
PART_BYTES = 800_000
MAX_AGE_DAYS = 14
# The tags a row keeps (Jamendo's own musicinfo, read from a track's facts), and the limits of a list.
TAG_LISTS = ("genres", "moods", "instruments")
MAX_TAG_CHARS = 40
MAX_TAGS = 12
MIN_SECONDS = 90
MAX_SECONDS = 900
MIN_TITLE = 4
MAX_TITLE = 80
# What the list keeps of a track. Its title is the one that its maker gave: tracks of one row may write it differently.
KEPT = ("id", "title", "maker_id", "seconds", "maker", "licence_url", "url", "stream_url", "loudness")
# The public files may hold no dollar sign, so a name with one is not offered.
DOLLAR = chr(36)
LICENCES = {page for name, page in LICENCE_PAGES.items() if name.startswith("CC BY ")}

# Titles that name a kind of piece, not a piece.
_DULL = re.compile(
    r"^(main |end |opening )?(titles?|credits?|theme|intro(duction)?|outro|prologue|epilogue|finale|overture"
    r"|suite|untitled|track|part|piece|song|improvisation|composition|instrumental|demo|test)\W*\w{0,4}\Z",
    re.I,
)
# Words and shapes of a working title: mixes, loops, catalogue numbers.
_WORKING = re.compile(
    r"\b(remix|mix|loop|jingle|version|edit|karaoke|ringtone|demo|bpm|sample|beat|remaster(ed)?|vol)\b\.?"
    r"|\b(op|no|opus)\.?\s*\d"
    r"|\d{3,}|_",
    re.I,
)
_NOTE = re.compile(r"\s*[\(\[](from|feat|album|original|instrumental|remaster|score|extended|bonus|\d{4}).*?[\)\]]", re.I)
_NUMBER = re.compile(r"^\d{1,2}[\s.\-]+")


def _plain(title: str) -> str:
    return _NOTE.sub("", _NUMBER.sub("", title)).strip()


def title_key(title: str) -> str:
    """The title folded for comparing: no accents, no capitals, no punctuation."""
    folded = unicodedata.normalize("NFKD", title).casefold()
    return re.sub(r"\W+", " ", folded).strip()


def shown_title(track: dict) -> str | None:
    """The title as we would show it, or None when the track is not one we may offer."""
    shown = _plain(track["title"])
    if not MIN_SECONDS <= track["seconds"] <= MAX_SECONDS or not MIN_TITLE <= len(shown) <= MAX_TITLE:
        return None
    if track["licence_url"] not in LICENCES or _DULL.match(shown) or _WORKING.search(shown) or DOLLAR in shown:
        return None
    return shown if re.search("[a-z]{3}", title_key(shown)) else None


def _tag_words(track: dict, name: str) -> set[str]:
    facts = track.get("facts")
    words = facts.get(name) if isinstance(facts, dict) else None
    clean = {word.strip().casefold() for word in words if isinstance(word, str)} if isinstance(words, list) else set()
    return {word for word in clean if word and len(word) <= MAX_TAG_CHARS}


def _capped(words: dict[str, set[str]]) -> dict[str, list[str]]:
    return {name: sorted(found)[:MAX_TAGS] for name, found in words.items()}


def _empty_tags() -> dict[str, list[str]]:
    return {name: [] for name in TAG_LISTS}


def group_by_title(tracks) -> list[dict]:
    """One row for each title, in title order: the title, the tracks that carry it and their tags.

    Each track keeps its own tags (what one piece is judged by). The tags of a row are the union of the cleaned tags of its
    tracks, for finding a title: each list is sorted and cut to its first MAX_TAGS words. A track without musicinfo has none.
    """
    rows: dict[str, dict] = {}
    seen: set[str] = set()
    words: dict[str, dict[str, set[str]]] = {}
    for track in tracks:
        shown = shown_title(track)
        if shown is None or track["id"] in seen:
            continue
        seen.add(track["id"])
        key = title_key(shown)
        row = rows.setdefault(key, {"title": shown, "tracks": []})
        own = {name: _tag_words(track, name) for name in TAG_LISTS}
        row["tracks"].append({**{name: track[name] for name in KEPT if name in track}, "tags": _capped(own)})
        for name, found in own.items():
            words.setdefault(key, {n: set() for n in TAG_LISTS})[name] |= found
    for key, row in rows.items():
        row["tags"] = _capped(words[key])
    return [rows[key] for key in sorted(rows)]


def tags_of(made: "Catalogue", track_id: str) -> dict[str, list[str]]:
    """The genres, moods and instruments of that track alone: a copy; empty lists for a track not in the list."""
    for row in made.rows:
        for item in row["tracks"]:
            if item["id"] == track_id:
                return {name: list(item["tags"][name]) for name in TAG_LISTS}
    return _empty_tags()


@dataclass
class Catalogue:
    rows: list[dict]
    vectors: np.ndarray
    model: str
    revision: str


def build(tracks, embed, *, model: str, revision: str) -> Catalogue:
    """Filter and group the tracks, then embed each title once. embed takes a list of texts."""
    rows = group_by_title(tracks)
    vectors = np.asarray(embed([row["title"] for row in rows]) if rows else np.zeros((0, 1)), dtype="float32")
    if vectors.ndim != 2 or len(vectors) != len(rows):
        raise ValueError("the embedding function returned the wrong number of vectors")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    vectors = vectors / np.where(norms == 0, 1, norms)
    return Catalogue(rows, vectors.astype("float16"), model, revision)


def nearest_order(vectors: np.ndarray, query: np.ndarray) -> np.ndarray:
    """The rows of vectors from the nearest to the query to the furthest: float32 scores, as stored, and a stable sort, so that
    equal scores keep the order of the rows. nearest_titles and the retrieval of src.sound.retrieval both order by this."""
    return np.argsort(-(np.asarray(vectors, dtype="float32") @ np.asarray(query, dtype="float32")), kind="stable")


def nearest_titles(
    made: Catalogue, embed, unsaid: str, phrase: str, *, near_unsaid: int = NEAR_UNSAID, near_phrase: int = NEAR_PHRASE
) -> list[dict]:
    """The titles nearest the unsaid sentence, then those nearest the phrase that are not yet in.

    Each item is numbered from 1 and holds the title and its tracks.
    """
    query = np.asarray(embed([QUERY_PREFIX + unsaid, QUERY_PREFIX + phrase]), dtype="float32")
    vectors = made.vectors.astype("float32")
    by_unsaid = nearest_order(vectors, query[0])[:near_unsaid]
    chosen = [int(i) for i in by_unsaid]
    taken = set(chosen)
    by_phrase = nearest_order(vectors, query[1])[:PHRASE_POOL]
    chosen += [int(i) for i in by_phrase if int(i) not in taken][:near_phrase]
    return [{"n": n, "title": made.rows[i]["title"], "tracks": made.rows[i]["tracks"]} for n, i in enumerate(chosen, 1)]


class CatalogueError(Exception):
    """The stored set cannot be used. reason is the code for the night's record."""

    def __init__(self, reason: str, detail: str):
        super().__init__(detail)
        self.reason = reason


def _part(rows: list[dict], vectors: np.ndarray) -> bytes:
    text = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
    return struct.pack(">I", len(text)) + text + vectors.astype("<f2").tobytes()


def _read_part(blob: bytes, dimension: int) -> tuple[list[dict], np.ndarray]:
    (size,) = struct.unpack(">I", blob[:4])
    rows = json.loads(blob[4 : 4 + size])
    vectors = np.frombuffer(blob[4 + size :], dtype="<f2")
    return rows, vectors.reshape(len(rows), dimension)


def _spans(made: Catalogue) -> list[tuple[int, int]]:
    """The row ranges of the parts: at most ROWS_PER_PART rows and at most PART_BYTES measured bytes in each.

    A row's size is its text as stored plus its vector. A row that cannot fit in a part by itself raises ValueError.
    """
    dimension = int(made.vectors.shape[1])
    spans, start, size = [], 0, 4
    for n, row in enumerate(made.rows):
        cost = len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()) + 1 + 2 * dimension
        if 4 + 2 + cost > PART_BYTES:
            raise ValueError("a title is too big for one part")
        if n > start and (n - start >= ROWS_PER_PART or size + cost > PART_BYTES):
            spans.append((start, n))
            start, size = n, 4 + 2
        size += cost
    if made.rows:
        spans.append((start, len(made.rows)))
    return spans


def save(store, made: Catalogue, today: datetime.date) -> None:
    """Write the whole set. The parts go first and the header last, so a set is read only when complete.

    store needs put(key, bytes), get(key) and delete(key). The parts of the set it replaces are
    removed after the new header is in place.
    """
    chunks = [_part(made.rows[a:b], made.vectors[a:b]) for a, b in _spans(made)]
    digest = hashlib.sha256(b"".join(chunks)).hexdigest()
    # The digest is in the keys, so a second save on the same day never touches the parts of a set in use.
    blobs = {f"{today.isoformat()}-{digest[:12]}-{n:03d}": chunk for n, chunk in enumerate(chunks)}
    header = {
        "schema_version": SCHEMA_VERSION, "date": today.isoformat(), "model": made.model, "revision": made.revision,
        "dimension": int(made.vectors.shape[1]), "count": len(made.rows), "parts": list(blobs), "sha256": digest,
    }
    previous = _old_parts(store)
    for key, blob in blobs.items():
        store.put(key, blob)
    store.put(HEADER_KEY, json.dumps(header).encode())
    for key in previous:
        if key not in blobs:
            store.delete(key)


def _old_parts(store) -> list[str]:
    try:
        return [str(key) for key in json.loads(store.get(HEADER_KEY))["parts"]]
    except (TypeError, ValueError, KeyError):
        return []


def stored_count(store) -> int | None:
    """The number of titles in the stored set by its header, or None without a readable header of the present kind of list."""
    try:
        header = json.loads(store.get(HEADER_KEY) or b"")
        count = header["count"] if header["schema_version"] == SCHEMA_VERSION else None
    except (ValueError, KeyError, TypeError):
        return None
    return count if type(count) is int else None


def header_age_days(store, today: datetime.date) -> int | None:
    """The days since the stored header's date, or None when there is no readable header."""
    try:
        return (today - datetime.date.fromisoformat(json.loads(store.get(HEADER_KEY) or b"")["date"])).days
    except (ValueError, KeyError, TypeError):
        return None


def load(store, *, today: datetime.date, model: str, revision: str) -> Catalogue:
    """The stored set, or a CatalogueError: missing (absent, half-written, damaged) or stale (old or another model)."""
    try:
        header = json.loads(store.get(HEADER_KEY) or b"")
        if header["schema_version"] != SCHEMA_VERSION:
            raise ValueError("schema")
        date = datetime.date.fromisoformat(header["date"])
        parts = [store.get(key) for key in header["parts"]]
        if any(part is None for part in parts):
            raise ValueError("a part is missing")
        if hashlib.sha256(b"".join(parts)).hexdigest() != header["sha256"]:
            raise ValueError("checksum")
        pieces = [_read_part(part, header["dimension"]) for part in parts]
        # A list stored before tags were kept has none: its rows read as untagged until the weekly rebuild.
        rows = [
            {**row, "tags": row.get("tags") or _empty_tags(),
             "tracks": [{**item, "tags": item.get("tags") or _empty_tags()} for item in row["tracks"]]}
            for part_rows, _ in pieces for row in part_rows
        ]
        vectors = np.concatenate([part_vectors for _, part_vectors in pieces]) if pieces else np.zeros((0, header["dimension"]), "<f2")
        if len(rows) != header["count"] or len(vectors) != header["count"]:
            raise ValueError("count")
        stored_model, stored_revision = header["model"], header["revision"]
    except (ValueError, KeyError, TypeError, struct.error) as error:
        raise CatalogueError("catalogue_missing", f"the stored catalogue is absent or not whole: {error}") from None
    if (today - date).days > MAX_AGE_DAYS:
        raise CatalogueError("catalogue_stale", f"the catalogue is from {date.isoformat()}")
    if (stored_model, stored_revision) != (model, revision):
        raise CatalogueError("catalogue_stale", "the catalogue was made with another model")
    return Catalogue(rows, vectors.astype("float16"), stored_model, stored_revision)
