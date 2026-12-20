"""The tracks nearest a night, by exact search over vectors: numpy only, no vector database, no model call of its own.

The embedding function is passed in (production passes the pinned bge-small; tests pass a fake). Four genes change the search:
- query_sources: which texts of the night are asked: the unsaid sentence, the phrase, the feeling text. Each gives its own ranking of
  all tracks.
- merge: how the rankings of several sources become one list. quota is the old search, catalogue.nearest_titles: the first source
  (the unsaid) gives its first NEAR_FIRST titles, and each later source adds its own best NEAR_LATER titles that are not in yet, taken
  from its first LATER_POOL titles; the sources are taken in the fixed order unsaid, phrase, feeling. A title counts once and brings
  all its tracks, which follow each other. With one source only that source's first NEAR_FIRST titles are kept. The list is then cut
  at top (TOP), so with three sources the last titles of the feeling are cut. rrf fuses the full rankings of all sources by
  reciprocal rank (RRF, k = 60), so a track that one query alone ranks high still gets in.
- index_text: what is embedded for each track: its title, or its title with its own moods, genres and instruments.
- tags_fusion: a keyword ranking over the tracks' tags (BM25) is fused with the vector ranking of each query by RRF. This happens
  inside each source, whatever merge is: quota only chooses among the sources, on the rankings that fusion has made.
- mmr: the top list is reordered so that near-duplicates do not fill the first places (maximal marginal relevance, lambda).
The list is the first TOP track ids. MMR only reorders those tracks; it never brings in one that was left out, so it cannot change
which tracks enter the list, and so not hubness().

Every order is fixed: scores are rounded and ties go to the title key, then the track id, so the same inputs give the same list
whatever the order of the catalogue.
"""

from __future__ import annotations

import collections
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from src.sound.catalogue import NEAR_PHRASE, NEAR_UNSAID, PHRASE_POOL, QUERY_PREFIX, Catalogue, title_key
from src.sound.measured import PLACES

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
# RRF scores are sums of fractions that differ by very little deep in a list: they are rounded to this many places, not to PLACES.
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


# the index: what is known of each track before any night


@dataclass
class Index:
    """The tracks in catalogue order with one vector each, and the keyword counts of their tags. Built once, used for every night."""

    index_text: str
    track_ids: List[str]
    vectors: np.ndarray
    tie: np.ndarray
    rows: np.ndarray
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


def build_index(catalogue: Catalogue, embed: Callable[[List[str]], Any], index_text: str) -> Index:
    """The index of a catalogue. With index_text title the stored title vectors are used and nothing is embedded."""
    if not isinstance(index_text, str) or index_text not in INDEX_TEXTS:
        raise RetrievalError(f"index_text must be one of {', '.join(INDEX_TEXTS)}")
    rows_of, ids, titles, tags = [], [], [], []
    for n, row in enumerate(catalogue.rows):
        for item in row["tracks"]:
            rows_of.append(n)
            ids.append(str(item["id"]))
            titles.append(row["title"])
            tags.append(item.get("tags") or {})
    if not ids:
        return Index(index_text, [], np.zeros((0, int(np.shape(catalogue.vectors)[-1]) if np.ndim(catalogue.vectors) == 2 else 0), "float32"),
                     np.zeros(0, dtype=int), np.zeros(0, dtype=int))
    if index_text == "title":
        vectors = np.asarray(catalogue.vectors, dtype="float32")[rows_of]
    else:
        texts = [track_text(title, own) for title, own in zip(titles, tags)]
        vectors = _unit(np.concatenate([_embedded(embed, texts[start:start + BATCH]) for start in range(0, len(texts), BATCH)]))
    keys = [(title_key(title), n) for n, title in enumerate(titles)]  # a row keeps its tracks in its own order
    tie = np.empty(len(ids), dtype=int)
    tie[sorted(range(len(ids)), key=lambda n: keys[n])] = np.arange(len(ids))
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
    return Index(index_text, ids, vectors, tie, np.array(rows_of, dtype=int), terms, lengths)


# the orders


def _by(scores: np.ndarray, tie: np.ndarray) -> np.ndarray:
    """The positions, best score first; equal scores go by tie, which numbers the tracks in order of title key, then place in the row."""
    return np.lexsort((tie, -scores))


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


def _keyword_order(index: Index, text: str) -> np.ndarray:
    """The positions of the tracks that hold at least one word of the text in their tags, best BM25 score first."""
    count = len(index.track_ids)
    scores = np.zeros(count)
    average = float(index.lengths[index.lengths > 0].mean()) if (index.lengths > 0).any() else 1.0
    for word in dict.fromkeys(_words(text)):
        if word not in index.terms:
            continue
        places, counts = index.terms[word]
        idf = math.log(1 + (count - len(places) + 0.5) / (len(places) + 0.5))
        scores[places] += idf * counts * (BM25_K1 + 1) / (counts + BM25_K1 * (1 - BM25_B + BM25_B * index.lengths[places] / average))
    scores = np.round(scores, RRF_PLACES)
    matched = np.flatnonzero(scores > 0)
    return matched[_by(scores[matched], index.tie[matched])]


def keyword_ranked(index: Index, text: str) -> List[str]:
    """The ids of the tracks whose tags hold a word of the text, best first; a track with no hit is not listed."""
    return [index.track_ids[n] for n in _keyword_order(index, text)]


def _order_for(index: Index, vector: np.ndarray, text: str, fusion: bool) -> np.ndarray:
    """One query's ranking of every track: by cosine, and with fusion on, fused by RRF with the keyword ranking of the tags."""
    order = _by(np.round(index.vectors @ vector, PLACES), index.tie)
    if not fusion:
        return order
    keyword = _keyword_order(index, text)
    if not len(keyword):
        return order
    return _by(np.round(_rrf([order, keyword], len(order)), RRF_PLACES), index.tie)


def _spread(index: Index, pool: np.ndarray, lam: float) -> np.ndarray:
    """MMR over the pool, which is in order of relevance: relevance is 1 for the first place and falls by an equal step to the
    last; the penalty is the highest cosine to a track taken already. Ties keep the order of the pool."""
    size = len(pool)
    relevance = (size - np.arange(size)) / size
    near = index.vectors[pool].astype("float64")
    near = near @ near.T
    left, taken, worst = list(range(size)), [], np.full(size, -np.inf)
    while left:
        gain = np.round(lam * relevance[left] - (1 - lam) * np.where(np.isfinite(worst[left]), worst[left], 0.0), RRF_PLACES)
        best = left.pop(int(np.argmax(gain)))
        taken.append(best)
        worst = np.maximum(worst, near[best])
    return pool[taken]


def _quota(orders: Sequence[np.ndarray], index: Index) -> np.ndarray:
    """The old list of catalogue.nearest_titles, over titles: see the module text. orders hold the positions of the tracks."""
    taken: set = set()
    chosen: List[np.ndarray] = []
    for n, order in enumerate(orders):
        rows = index.rows[order]
        _, first = np.unique(rows, return_index=True)
        titles = rows[np.sort(first)]
        wanted = titles[:NEAR_FIRST] if n == 0 else np.array([row for row in titles[:LATER_POOL] if row not in taken][:NEAR_LATER], dtype=int)
        chosen.append(order[np.isin(rows, wanted)])
        taken.update(int(row) for row in wanted)
    return np.concatenate(chosen)


def _texts(night: Any, genes: Genes) -> List[str]:
    """The text of each chosen source, in the fixed order of the sources; a source without text is refused."""
    found = []
    for source in genes.query_sources:
        text = getattr(night, source, None)
        if not isinstance(text, str) or not text.strip():
            raise RetrievalError(f"the night has no {source} text, and the genes ask for it")
        found.append(text)
    return found


def _pool(night: Any, genes: Genes, catalogue: Catalogue, embed: Callable[[List[str]], Any], top: int, index: Optional[Index]) -> Tuple[Index, np.ndarray]:
    """The index and the positions of the first top tracks, before any MMR."""
    if not isinstance(genes, Genes):
        raise RetrievalError("genes must be a Genes")
    if type(top) is not int or top < 1:
        raise RetrievalError("top must be a whole number of at least 1")
    texts = _texts(night, genes)
    if index is None:
        index = build_index(catalogue, embed, genes.index_text)
    elif index.index_text != genes.index_text or index.track_ids != [str(item["id"]) for row in catalogue.rows for item in row["tracks"]]:
        raise RetrievalError("the index is not the one of these genes and this catalogue")
    if not index.track_ids:
        return index, np.zeros(0, dtype=int)
    queries = _unit(_embedded(embed, [QUERY_PREFIX + text for text in texts]))
    if queries.shape[1] != index.vectors.shape[1]:
        raise RetrievalError("the queries and the tracks have vectors of different lengths")
    orders = [_order_for(index, vector, text, genes.tags_fusion) for vector, text in zip(queries, texts)]
    if genes.merge == "quota":
        order = _quota(orders, index)
    elif len(orders) > 1:
        order = _by(np.round(_rrf(orders, len(index.track_ids)), RRF_PLACES), index.tie)
    else:
        order = orders[0]
    return index, order[:top]


def ranked(night: Any, genes: Genes, catalogue: Catalogue, embed: Callable[[List[str]], Any], *, top: int = TOP,
           index: Optional[Index] = None) -> List[str]:
    """The ids of the first top tracks for a night, best first. night holds the texts the genes ask for (see NightTexts).

    index is the result of build_index for these genes' index_text: pass it when ranking many nights, so that the tracks are
    embedded once. A gene value, a missing text or a wrong answer of embed is a RetrievalError, before anything is embedded where
    that can be known earlier.
    """
    index, pool = _pool(night, genes, catalogue, embed, top, index)
    if genes.mmr != MMR_OFF and len(pool) > 1:
        pool = _spread(index, pool, float(genes.mmr))
    return [index.track_ids[n] for n in pool]


@dataclass(frozen=True)
class Hubness:
    """counts: for each track that entered a night's top list, in how many nights; hubs: the commonest 1 percent (at least one track)
    of all tracks, as (id, count), most first, equal counts by id; nights: how many nights were counted."""

    counts: Dict[str, int]
    hubs: List[Tuple[str, int]]
    nights: int


def hubness(nights: Sequence[Any], genes: Genes, catalogue: Catalogue, embed: Callable[[List[str]], Any], *, top: int = TOP,
            share: float = 0.01, index: Optional[Index] = None) -> Hubness:
    """In how many of the nights each track is in the top list. A track in the first share of the commonest is a hub: it is
    reported, not removed. MMR only reorders the top list, so the counts are the same with any mmr gene and it is not run here."""
    if type(share) is not float or not 0 < share <= 1:
        raise RetrievalError("share must be a number above 0 and at most 1")
    nights = list(nights)
    counts: collections.Counter = collections.Counter()
    if nights and index is None and isinstance(genes, Genes):
        index = build_index(catalogue, embed, genes.index_text)
    for night in nights:
        found, pool = _pool(night, genes, catalogue, embed, top, index)
        counts.update(found.track_ids[n] for n in pool)
    size = max(1, math.ceil(share * len(index.track_ids))) if index is not None else 1
    hubs = sorted(counts.items(), key=lambda one: (-one[1], one[0]))[:size]
    return Hubness(dict(counts), hubs, len(nights))
