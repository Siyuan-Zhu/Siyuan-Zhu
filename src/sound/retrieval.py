"""The tracks nearest a night, by exact search over vectors: numpy only, no vector database, no model call of its own.

The unit of search is the title: the catalogue holds one row for each title, with the tracks that carry it. The list is the first
top titles (TOP = 300) and, for each, all its tracks in the order of its row. The embedding function is passed in (production
passes the pinned bge-small; tests pass a fake). Five genes change the search:
- query_sources: which texts of the night are asked: the unsaid sentence, the phrase, the feeling text. Each gives its own ranking of
  all titles. The nearness of a title is the one of catalogue.nearest_titles (catalogue.nearest_order: float32 scores, a stable
  sort, no rounding), asked with the same query text and prefix, so with the default genes the list is the old one: tested at 3,000
  titles over 24 nights.
- merge: how the rankings of several sources become one list. quota is the old search: the first source (the unsaid) gives its first
  NEAR_FIRST titles, and each later source adds its own best NEAR_LATER titles that are not in yet, taken from its first LATER_POOL
  titles; the sources are taken in the fixed order unsaid, phrase, feeling. With one source only that source's first NEAR_FIRST
  titles are kept. The list is then cut at top, so with three sources the last titles of the feeling are cut. rrf fuses the full
  rankings of all sources by reciprocal rank (RRF, k = 60), so a title that one query alone ranks high still gets in.
- index_text: what is embedded for each track: its title, or its title with its own moods, genres and instruments. With title the
  stored title vectors are used. With title+tags a title is as near as its nearest track, and the title brings all its tracks.
- tags_fusion: a keyword ranking over the tracks' tags (BM25, a title scoring as its best track) is fused with the vector ranking of
  each query by RRF. This happens inside each source, whatever merge is: quota only chooses among the sources, on the rankings that
  fusion has made.
- mmr: the top titles are reordered so that near-duplicates do not fill the first places (maximal marginal relevance, lambda); a
  title is represented by its vector, or with title+tags by the mean of its tracks' vectors.
MMR only reorders the top titles; it never brings in one that was left out, so it cannot change which tracks enter the list, and so
not hubness().

Every order is fixed. A tie in a vector score keeps the order of the rows, which is the order of the title key. RRF scores are rounded
to RRF_PLACES places, so that sums of the same fractions in another order tie, and ties go the same way. The rows are put in title-key
order when the index is built, so the order of the catalogue does not matter.
"""

from __future__ import annotations

import collections
import hashlib
import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from src.sound.catalogue import NEAR_PHRASE, NEAR_UNSAID, PHRASE_POOL, QUERY_PREFIX, Catalogue, nearest_order, title_key

TOP = 300
RRF_K = 60
# The values a gene may take.
SOURCES = ("unsaid", "phrase", "feeling")
INDEX_TEXTS = ("title", "title+tags")
MMR_OFF = "off"
MMR_LAMBDAS = (0.5, 0.7, 0.9)
MERGES = ("quota", "rrf")
# The quota of the old search: titles of the first source, titles that each later source adds, and how far down a later source's
# ranking its new titles are looked for.
NEAR_FIRST = NEAR_UNSAID
NEAR_LATER = NEAR_PHRASE
LATER_POOL = PHRASE_POOL
# The tag lists that go into a track's text, in this order.
TAG_NAMES = ("moods", "genres", "instruments")
# BM25.
BM25_K1 = 1.2
BM25_B = 0.75
# RRF scores are sums of fractions that differ by very little deep in a list: they are rounded to this many places.
RRF_PLACES = 10
BATCH = 256
CONFIG_KEYS = ("query_sources", "index_text", "tags_fusion", "mmr", "merge")


class RetrievalError(ValueError):
    """A gene, a night or an answer of the embedding function that retrieval will not work with."""


@dataclass(frozen=True)
class NightTexts:
    """The texts of a night that a query may use. feeling is None for a night without it. Any object with these names will do."""

    unsaid: str
    phrase: str
    feeling: Optional[str] = None
    day: str = ""


@dataclass(frozen=True)
class Genes:
    """One setting of the search genes. The defaults are the old search: the two queries on titles alone, no fusion, no MMR, quota."""

    query_sources: Sequence[str] = ("unsaid", "phrase")
    index_text: str = "title"
    tags_fusion: bool = False
    mmr: Any = MMR_OFF
    merge: str = "quota"

    def __post_init__(self) -> None:
        sources = self.query_sources
        if not isinstance(sources, (list, tuple)) or not sources:
            raise RetrievalError("query_sources must be a non-empty list")
        if any(not isinstance(one, str) or one not in SOURCES for one in sources):
            raise RetrievalError(f"query_sources may hold only {', '.join(SOURCES)}")
        if len(set(sources)) != len(sources):
            raise RetrievalError("a query source is named twice")
        if not isinstance(self.index_text, str) or self.index_text not in INDEX_TEXTS:
            raise RetrievalError(f"index_text must be one of {', '.join(INDEX_TEXTS)}")
        if type(self.tags_fusion) is not bool:
            raise RetrievalError("tags_fusion must be true or false")
        if not (self.mmr == MMR_OFF and isinstance(self.mmr, str)) and not (type(self.mmr) is float and self.mmr in MMR_LAMBDAS):
            raise RetrievalError(f"mmr must be off or one of {', '.join(map(str, MMR_LAMBDAS))}")
        if not isinstance(self.merge, str) or self.merge not in MERGES:
            raise RetrievalError(f"merge must be one of {', '.join(MERGES)}")
        object.__setattr__(self, "query_sources", tuple(one for one in SOURCES if one in sources))

    def config(self) -> Dict[str, Any]:
        """The genes as plain data, as from_config reads them."""
        return {"query_sources": list(self.query_sources), "index_text": self.index_text, "tags_fusion": self.tags_fusion, "mmr": self.mmr,
                "merge": self.merge}

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "Genes":
        """The genes of a config that holds exactly the five keys; a missing or another key is refused."""
        if not isinstance(config, Mapping) or set(config) != set(CONFIG_KEYS):
            raise RetrievalError(f"a config holds exactly these keys: {', '.join(CONFIG_KEYS)}")
        return cls(**{key: config[key] for key in CONFIG_KEYS})


# the index: what is known of each title and track before any night


@dataclass
class Index:
    """The titles in title-key order, their tracks, and the keyword counts of the tracks' tags. Built once, used for every night.

    rows[n] is the title of track n; the tracks of title r are track_ids[starts[r]:starts[r + 1]]. row_vectors has one vector for
    each title; track_vectors one for each track, with title+tags only. fingerprint tells which catalogue the index was made from.
    """

    index_text: str
    fingerprint: str
    track_ids: List[str]
    rows: np.ndarray
    starts: np.ndarray
    row_vectors: np.ndarray
    track_vectors: Optional[np.ndarray] = None
    terms: Dict[str, Tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    lengths: np.ndarray = field(default_factory=lambda: np.zeros(0))


def _unit(vectors: np.ndarray) -> np.ndarray:
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(lengths == 0, 1, lengths)


def _embedded(embed: Callable[[List[str]], Any], texts: List[str]) -> np.ndarray:
    """The vectors of the texts, one row each, or a RetrievalError when the answer is not that."""
    vectors = np.asarray(embed(texts), dtype="float32")
    if vectors.ndim != 2 or len(vectors) != len(texts):
        raise RetrievalError("the embedding function returned the wrong number of vectors")
    return vectors


def _words(text: str) -> List[str]:
    """The words of a text without accents and capitals."""
    plain = "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))
    return re.findall(r"[^\W\d_]+", plain.casefold())


def _tag_words(tags: Mapping[str, Sequence[str]]) -> List[str]:
    return [word for name in TAG_NAMES for tag in tags.get(name) or [] for word in _words(tag)]


def track_text(title: str, tags: Mapping[str, Sequence[str]]) -> str:
    """The text embedded for a track under index_text title+tags: "title; moods: ...; genres: ...; instruments: ...", empty lists left out."""
    parts = [title] + [f"{name}: {', '.join(tags[name])}" for name in TAG_NAMES if tags.get(name)]
    return "; ".join(parts)


def _fingerprint(catalogue: Catalogue) -> str:
    """A hash of what an index is made from: the titles, the ids and tags of their tracks, and the stored title vectors."""
    digest = hashlib.sha256()
    text = [[row["title"], [[str(item["id"]), item.get("tags") or {}] for item in row["tracks"]]] for row in catalogue.rows]
    digest.update(json.dumps(text, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())
    vectors = np.ascontiguousarray(catalogue.vectors)
    digest.update(f"{vectors.shape}{vectors.dtype}".encode())
    digest.update(vectors.tobytes())
    return digest.hexdigest()


def build_index(catalogue: Catalogue, embed: Callable[[List[str]], Any], index_text: str) -> Index:
    """The index of a catalogue. With index_text title the stored title vectors are used and nothing is embedded."""
    if not isinstance(index_text, str) or index_text not in INDEX_TEXTS:
        raise RetrievalError(f"index_text must be one of {', '.join(INDEX_TEXTS)}")
    fingerprint = _fingerprint(catalogue)
    order = sorted((n for n, row in enumerate(catalogue.rows) if row["tracks"]), key=lambda n: title_key(catalogue.rows[n]["title"]))
    if not order:
        return Index(index_text, fingerprint, [], np.zeros(0, dtype=int), np.zeros(1, dtype=int), np.zeros((0, 1), dtype="float32"))
    vectors = np.asarray(catalogue.vectors, dtype="float32")
    if order != list(range(len(catalogue.rows))):
        vectors = vectors[order]
    ids: List[str] = []
    row_of: List[int] = []
    starts = [0]
    titles: List[str] = []
    tags: List[Mapping[str, Sequence[str]]] = []
    for place, n in enumerate(order):
        row = catalogue.rows[n]
        for item in row["tracks"]:
            ids.append(str(item["id"]))
            row_of.append(place)
            titles.append(row["title"])
            tags.append(item.get("tags") or {})
        starts.append(len(ids))
    track_vectors = None
    if index_text == "title+tags":
        texts = [track_text(title, own) for title, own in zip(titles, tags)]
        track_vectors = _unit(np.concatenate([_embedded(embed, texts[start:start + BATCH]) for start in range(0, len(texts), BATCH)]))
        vectors = _unit(np.add.reduceat(track_vectors, np.array(starts[:-1], dtype=int), axis=0))
    found: Dict[str, Tuple[List[int], List[int]]] = {}
    lengths = np.zeros(len(ids))
    for n, own in enumerate(tags):
        words = _tag_words(own)
        lengths[n] = len(words)
        for word, count in collections.Counter(words).items():
            places, counts = found.setdefault(word, ([], []))
            places.append(n)
            counts.append(count)
    terms = {word: (np.array(places), np.array(counts, dtype="float64")) for word, (places, counts) in found.items()}
    return Index(index_text, fingerprint, ids, np.array(row_of, dtype=int), np.array(starts, dtype=int), vectors, track_vectors, terms, lengths)


def _verify(index: Index, genes: "Genes", catalogue: Catalogue) -> None:
    """The index must be the one of these genes' index_text and of this very catalogue: its titles, tracks, tags and vectors."""
    if index.index_text != genes.index_text or index.fingerprint != _fingerprint(catalogue):
        raise RetrievalError("the index is not the one of these genes and this catalogue")


# the orders


def _rrf(lists: Sequence[Sequence[int]], size: int) -> np.ndarray:
    """Reciprocal rank fusion: each list gives 1 / (RRF_K + place) to every position it holds, the best place being 1."""
    scores = np.zeros(size)
    for positions in lists:
        positions = np.asarray(positions, dtype=int)
        scores[positions] += 1.0 / (RRF_K + 1 + np.arange(len(positions)))
    return scores


def rrf_scores(lists: Sequence[Sequence[int]], size: int) -> List[float]:
    """The RRF score of each position 0..size-1 for lists of positions, each best first."""
    return _rrf(lists, size).tolist()


def _keyword_scores(index: Index, text: str) -> np.ndarray:
    """The BM25 score of each track for the words of the text, over the words of the tracks' tags. The average length is taken over
    the tracks that have tags; the number of documents is all tracks. A track with no word of the text scores 0."""
    count = len(index.track_ids)
    scores = np.zeros(count)
    tagged = index.lengths > 0
    average = float(index.lengths[tagged].mean()) if tagged.any() else 1.0
    for word in dict.fromkeys(_words(text)):
        if word not in index.terms:
            continue
        places, counts = index.terms[word]
        idf = math.log(1 + (count - len(places) + 0.5) / (len(places) + 0.5))
        scores[places] += idf * counts * (BM25_K1 + 1) / (counts + BM25_K1 * (1 - BM25_B + BM25_B * index.lengths[places] / average))
    return np.round(scores, RRF_PLACES)


def keyword_ranked(index: Index, text: str) -> List[str]:
    """The ids of the tracks whose tags hold a word of the text, best first; a track with no hit is not listed."""
    scores = _keyword_scores(index, text)
    matched = np.flatnonzero(scores > 0)
    return [index.track_ids[n] for n in matched[np.argsort(-scores[matched], kind="stable")]]


def _keyword_rows(index: Index, text: str) -> np.ndarray:
    """The titles with a keyword hit, best first; a title scores as its best track."""
    best = np.zeros(len(index.starts) - 1)
    np.maximum.at(best, index.rows, _keyword_scores(index, text))
    matched = np.flatnonzero(best > 0)
    return matched[np.argsort(-best[matched], kind="stable")]


def _row_order(index: Index, query: np.ndarray, text: str, fusion: bool) -> np.ndarray:
    """One query's ranking of every title, best first. The query is used as the model gave it, as catalogue.nearest_titles uses it.

    With fusion on, this ranking and the keyword ranking of the tags are fused by RRF."""
    if index.track_vectors is None:
        order = nearest_order(index.row_vectors, query)
    else:
        by_track = index.rows[nearest_order(index.track_vectors, query)]
        _, first = np.unique(by_track, return_index=True)
        order = by_track[np.sort(first)]
    if not fusion:
        return order
    keyword = _keyword_rows(index, text)
    if not len(keyword):
        return order
    return np.argsort(-np.round(_rrf([order, keyword], len(order)), RRF_PLACES), kind="stable")


def _quota(orders: Sequence[np.ndarray]) -> np.ndarray:
    """The titles of the old list of catalogue.nearest_titles: the first NEAR_FIRST of the first order, then of each later order its
    first NEAR_LATER titles that are not yet taken, looked for in its first LATER_POOL titles."""
    taken: set = set()
    chosen: List[int] = []
    for n, order in enumerate(orders):
        if n == 0:
            wanted = [int(row) for row in order[:NEAR_FIRST]]
        else:
            wanted = [int(row) for row in order[:LATER_POOL] if int(row) not in taken][:NEAR_LATER]
        chosen.extend(wanted)
        taken.update(wanted)
    return np.array(chosen, dtype=int)


def _spread(index: Index, pool: np.ndarray, lam: float) -> np.ndarray:
    """MMR over the titles of the pool, which are in order of relevance: relevance is 1 for the first place and falls by an equal step
    to the last; the penalty is the highest cosine to a title taken already. Ties keep the order of the pool."""
    size = len(pool)
    relevance = (size - np.arange(size)) / size
    near = index.row_vectors[pool].astype("float64")
    near = near @ near.T
    left, taken, worst = list(range(size)), [], np.full(size, -np.inf)
    while left:
        gain = np.round(lam * relevance[left] - (1 - lam) * np.where(np.isfinite(worst[left]), worst[left], 0.0), RRF_PLACES)
        best = left.pop(int(np.argmax(gain)))
        taken.append(best)
        worst = np.maximum(worst, near[best])
    return pool[taken]


def _check_genes(genes: Any, top: Any) -> None:
    if not isinstance(genes, Genes):
        raise RetrievalError("genes must be a Genes")
    if type(top) is not int or top < 1:
        raise RetrievalError("top must be a whole number of at least 1")


def _texts(night: Any, genes: Genes) -> List[str]:
    """The text of each chosen source, in the fixed order of the sources; a source without text is refused."""
    found = []
    for source in genes.query_sources:
        text = getattr(night, source, None)
        if not isinstance(text, str) or not text.strip():
            raise RetrievalError(f"the night has no {source} text, and the genes ask for it")
        found.append(text)
    return found


def _pool(night: Any, genes: Genes, catalogue: Catalogue, embed: Callable[[List[str]], Any], top: int, index: Optional[Index],
          verified: bool = False) -> Tuple[Index, np.ndarray]:
    """The index and the first top titles (their numbers), before any MMR. Everything that can be refused is refused before the
    tracks are embedded."""
    _check_genes(genes, top)
    texts = _texts(night, genes)
    if index is None:
        index = build_index(catalogue, embed, genes.index_text)
    elif not verified:
        _verify(index, genes, catalogue)
    if not index.track_ids:
        return index, np.zeros(0, dtype=int)
    queries = _embedded(embed, [QUERY_PREFIX + text for text in texts])
    if queries.shape[1] != index.row_vectors.shape[1]:
        raise RetrievalError("the queries and the tracks have vectors of different lengths")
    orders = [_row_order(index, query, text, genes.tags_fusion) for query, text in zip(queries, texts)]
    if genes.merge == "quota":
        order = _quota(orders)
    elif len(orders) > 1:
        order = np.argsort(-np.round(_rrf(orders, len(index.starts) - 1), RRF_PLACES), kind="stable")
    else:
        order = orders[0]
    return index, order[:top]


def _tracks(index: Index, titles: Sequence[int]) -> List[str]:
    """The ids of the tracks of these titles, title by title, each title's tracks in the order of its row."""
    return [index.track_ids[n] for row in titles for n in range(int(index.starts[row]), int(index.starts[row + 1]))]


def ranked(night: Any, genes: Genes, catalogue: Catalogue, embed: Callable[[List[str]], Any], *, top: int = TOP,
           index: Optional[Index] = None) -> List[str]:
    """The ids of the tracks of the first top titles for a night, best title first, each title's tracks in the order of its row. So
    top counts titles, and the list may hold more than top tracks. night holds the texts the genes ask for (see NightTexts).

    index is the result of build_index for these genes' index_text and this catalogue: pass it when ranking many nights, so that the
    tracks are embedded once. A gene value, a missing text, a bad top or an index of another catalogue is a RetrievalError, before the
    tracks are embedded; so is a wrong answer of embed."""
    index, pool = _pool(night, genes, catalogue, embed, top, index)
    if genes.mmr != MMR_OFF and len(pool) > 1:
        pool = _spread(index, pool, float(genes.mmr))
    return _tracks(index, pool)


@dataclass(frozen=True)
class Hubness:
    """counts: for each track that entered a night's top list, in how many nights; hubs: the commonest 1 percent (at least one track)
    of all tracks, as (id, count), most first, equal counts by id; nights: how many nights were counted."""

    counts: Dict[str, int]
    hubs: List[Tuple[str, int]]
    nights: int


def hubness(nights: Sequence[Any], genes: Genes, catalogue: Catalogue, embed: Callable[[List[str]], Any], *, top: int = TOP,
            share: float = 0.01, index: Optional[Index] = None) -> Hubness:
    """In how many of the nights each track is in the list of the first top titles. A track in the first share of the commonest is a
    hub: it is reported, not removed. MMR only reorders the top titles, so the counts are the same with any mmr gene and it is not
    run here. The genes, top, share and every night are checked before the tracks are embedded."""
    _check_genes(genes, top)
    if type(share) is not float or not 0 < share <= 1:
        raise RetrievalError("share must be a number above 0 and at most 1")
    nights = list(nights)
    for night in nights:
        _texts(night, genes)
    counts: collections.Counter = collections.Counter()
    if index is not None:
        _verify(index, genes, catalogue)
    elif nights:
        index = build_index(catalogue, embed, genes.index_text)
    for night in nights:
        found, pool = _pool(night, genes, catalogue, embed, top, index, verified=True)
        counts.update(_tracks(found, pool))
    size = max(1, math.ceil(share * len(index.track_ids))) if index is not None else 1
    hubs = sorted(counts.items(), key=lambda one: (-one[1], one[0]))[:size]
    return Hubness(dict(counts), hubs, len(nights))
