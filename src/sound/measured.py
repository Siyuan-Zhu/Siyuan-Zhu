"""The titles ranked for a night by measure: arithmetic on the vectors of texts, and no question to a model.

rank() and look() are pure: the same night, other nights, list and search lines give the same order. It reads no clock, draws nothing by
chance and asks nobody. It makes a short list and puts every other title behind it. Two ways fill the short list:
- score_titles(), the steady formula: one score for each title. It is the one function to replace for another formula.
- searches(): each search line and each text of the night brings its own best titles, and they are taken in turns.
Without search lines the steady formula makes the list alone. Every number that decides stands in one place, below.
"""

from __future__ import annotations

import collections
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

from src.sound.catalogue import Catalogue, title_key

# The steady formula: what each nearness adds or takes off.
LINE = 0.7            # to "word. sentence"
POSTS = 1.2           # to the posts: each alone, then the mean
SENTENCE = 0.5        # to the one nearest sentence of the posts
OTHER_LINES = 0.25    # off: to the nearest of the other nights' words and sentences, this many of them
OTHER_LINES_READ = 5
OTHER_POSTS = 0.5     # off: to the posts of the other nights
PHRASE = 0.03         # for a title that reads as language and not as a label
SAID_IN_LINE = 0.06   # off: the share of the title's own words that word or sentence say
SAID_IN_POSTS = 0.04  # off: the same for the posts
TOO_NEAR = 0.07       # a title nearer to "word. sentence" than the best title less this gains no more there, and loses
TOO_NEAR_LOSS = 1.0   # this much of what is above

# The searches: how many titles each one looks at and may bring, and what is taken off.
LOOKED_AT = 40
BROUGHT = 5
# The titles that a search line shows to the searcher.
LOOK_BRINGS = 8
SEARCH_OTHERS = 1.0
SEARCH_SAID = 0.5

# The short list: from the searches, from the steady formula beside them, and from that formula alone.
FROM_SEARCHES = 16
FROM_FORMULA = 6
FORMULA_ALONE = 10

# The part of a post that is read; the embedding model reads no more than about this.
POST_CHARS = 1500
# Scores are compared to this many places, so that a difference of rounding between two machines decides nothing.
PLACES = 5
# A title is left out when this share of it is in the night's word and sentence already, or this share of the word is in it.
SAID_SHARE = 0.5
# Two nights whose middles are this near or nearer tell the same story. Measured: one event told twice 0.85 and 0.99, other nights
# 0.58 at most.
SAME_STORY = 0.7
# No title under this steady score is taken; None: no such limit.
FLOOR: Optional[float] = None

# What tells a phrase from a label. The model's own list of words is in order of use: its little words end at this number.
LITTLE_WORDS_END = 2200
PHRASE_WORDS = (2, 12)
# An ending of two words that stands on this many titles is a stamp, like a maker's name.
STAMP = 20


@dataclass(frozen=True)
class Night:
    """A night as the ranking sees it. post_ids are fixed names of its posts, where they are known; day is its date."""

    word: str
    sentence: str
    posts: Tuple[str, ...] = ()
    post_ids: Tuple[str, ...] = ()
    day: str = ""


@dataclass(frozen=True)
class Reader:
    """How texts are read. embed gives a vector for each text; words gives (word, its number in the model's list of words,
    whether that list holds it whole) for each word of a text; stem gives the stem of a word."""

    embed: Callable[[List[str]], Any]
    words: Callable[[str], List[Tuple[str, int, bool]]]
    stem: Callable[[str], str]
    _kept: Dict[str, np.ndarray] = field(default_factory=dict, repr=False, compare=False)

    def vectors(self, texts: Sequence[str]) -> np.ndarray:
        """One vector of length 1 for each text. Each text is asked for alone: in a batch its neighbours could change it a little."""
        for text in texts:
            if text not in self._kept:
                self._kept[text] = _unit(np.asarray(self.embed([text]), dtype="float64").reshape(-1))
        return np.stack([self._kept[text] for text in texts])


@dataclass(frozen=True)
class Ranked:
    """A title with its tracks, its steady score and the parts that tell how it got its place."""

    title: str
    tracks: List[Mapping[str, Any]]
    score: float
    parts: Dict[str, float]


@dataclass(frozen=True)
class Ranking:
    """Every title that may be taken, best first: the first `short` of them are the short list. said_again counts the titles
    that were left out because they say the night's word or sentence again."""

    titles: List[Ranked]
    short: int = 0
    said_again: int = 0


def _unit(vectors: np.ndarray) -> np.ndarray:
    lengths = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.where(lengths == 0, 1, lengths)


def _line(night: Night) -> str:
    return f"{night.word}. {night.sentence}"


def _once(texts: Iterable[str]) -> List[str]:
    """The texts without empty ones; the same text counts once."""
    found: Dict[str, str] = {}
    for text in texts:
        plain = " ".join(text.split())
        if plain:
            found.setdefault(plain.casefold(), plain)
    return list(found.values())


def _posts(night: Night) -> List[str]:
    return _once(post[:POST_CHARS] for post in night.posts)


# the other nights


def _names(night: Night) -> Set[str]:
    return {" ".join(post.split()).casefold() for post in night.posts} | {f"id:{name}" for name in night.post_ids}


def apart(night: Night, others: Iterable[Night]) -> List[Night]:
    """The other nights that share no post with this one: one that shares a post would take the night's own matter off."""
    own = _names(night)
    return [other for other in others if not own & _names(other)]


def nearest(night: Night, others: Sequence[Night], made: Catalogue, reader: Reader) -> List[Night]:
    """The other nights, the one whose word and sentence are nearest to this night's first."""
    if not others or not made.rows:
        return list(others)
    lines = _unit(reader.vectors([_line(night), *map(_line, others)]) - _middle(made))
    near = [round(float(value), PLACES) for value in lines[1:] @ lines[0]]
    return [others[n] for n in sorted(range(len(others)), key=lambda n: (-near[n], others[n].day, _line(others[n])))]


def same_story(night: Night, other: Night, made: Catalogue, reader: Reader) -> bool:
    """Whether two nights tell of one event, by the vector of each: half its word and sentence, half the mean of its posts."""
    def whole(one: Night) -> np.ndarray:
        read = _unit(reader.vectors([_line(one), *_posts(one)]) - _middle(made))
        return _unit(read[0] + read[1:].mean(axis=0) if len(read) > 1 else read[0])

    return round(float(whole(night) @ whole(other)), PLACES) >= SAME_STORY


def _middle(made: Catalogue) -> np.ndarray:
    """The middle of the list, which is taken off: the vectors share one large direction that says nothing."""
    return _unit(made.vectors.astype("float64")).mean(axis=0)


# the guard against a title that says the night again


def _words(text: str) -> List[str]:
    """The words of a text without accents and capitals."""
    plain = "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))
    return re.findall(r"[^\W\d_]+", plain.casefold())


def _same(one: str, two: str) -> bool:
    """Whether two words are one word, with at most three letters more at its end (kiln, kilns)."""
    short, long = sorted((one, two), key=len)
    return one == two or (len(short) >= 4 and len(long) - len(short) <= 3 and long.startswith(short))


class _Said:
    """What the night says already, measured against the list: a word weighs more the fewer titles have it, so a word such as
    "the" counts for almost nothing without any list of such words."""

    def __init__(self, night: Night, titles: Sequence[Sequence[str]]) -> None:
        self._all = max(len(titles), 1)
        self._found = collections.Counter(word for words in titles for word in set(words))
        self._word = list(dict.fromkeys(_words(night.word)))
        said = {*self._word, *_words(night.sentence)}
        again = {word for word in self._found if any(_same(word, other) for other in said)}
        self._of_word = {word: {own for own in self._word if _same(word, own)} for word in again}

    def _share(self, part: Set[str], whole: Sequence[str]) -> float:
        weight = {word: float(np.log(self._all / self._found.get(word, 1))) for word in whole}
        total = sum(weight.values())
        return sum(weight[word] for word in sorted(part)) / total if total > 0 else len(part) / max(len(weight), 1)

    def title(self, words: Sequence[str]) -> float:
        """The share of a title that the night's word and sentence say already."""
        shared = {word for word in words if word in self._of_word}
        return self._share(shared, words) if shared else 0.0

    def word(self, words: Sequence[str]) -> float:
        """The share of the night's word that a title holds."""
        held = set().union(*(self._of_word.get(word, set()) for word in words))
        return self._share(held, self._word) if held else 0.0


# the list


def _spreads(values: np.ndarray, usable: np.ndarray) -> np.ndarray:
    return (values - values[usable].mean()) / max(float(values[usable].std()), 1e-6)


class Titles:
    """The list as the formulas read it: the vectors, and what is true of its titles on every night."""

    def __init__(self, made: Catalogue, reader: Reader) -> None:
        self.rows = made.rows
        self.keys = [title_key(row["title"]) for row in made.rows]
        self.words = [_words(row["title"]) for row in made.rows]
        self.vectors = _unit(made.vectors.astype("float64"))
        self.middle = _middle(made)
        self.centred = _unit(self.vectors - self.middle)
        read = [reader.words(row["title"]) for row in made.rows]
        letters = [[word for word in words if word[0][:1].isalpha()] for words in read]
        self.content = [own_words(words, reader) for words in letters]
        endings = [tuple(word for word, _, _ in words[-2:]) if len(words) >= 4 else () for words in letters]
        stamps = {ending for ending, count in collections.Counter(endings).items() if ending and count >= STAMP}
        # A phrase: a few words that the model knows whole, with no number or odd sign, one of them not a little word.
        self.phrase = np.array([
            PHRASE_WORDS[0] <= len(words) <= PHRASE_WORDS[1] and all(whole for _, _, whole in words) and bool(content)
            and all(word.isalpha() or word in "',.!?" for word, _, _ in every) and ending not in stamps
            for words, content, every, ending in zip(letters, self.content, read, endings)], dtype=bool)
        joined = np.array([len(words) >= 3 and any(n < LITTLE_WORDS_END and len(word) > 1 or word in "ai" for word, n, _ in words)
                           for words in letters], dtype=bool)
        self.language = joined.astype("float64")
        if (self.phrase & joined).any() and (~self.phrase).any():  # measured on the list itself: phrases against labels
            spread = _unit(self.vectors - self.vectors[self.phrase].mean(axis=0))
            axis = _unit(spread[self.phrase & joined].mean(axis=0) - spread[~self.phrase].mean(axis=0))
            self.language = 0.5 * _spreads(spread @ axis, self.phrase) + joined

    def near(self, reader: Reader, texts: Sequence[str]) -> np.ndarray:
        """The nearness of every title to every text."""
        return self.vectors @ reader.vectors(texts).T

    def said(self, told: Set[str]) -> np.ndarray:
        """For every title the share of its own words that are among these."""
        return np.array([len(content & told) / max(1, len(content)) for content in self.content])


def own_words(words: Sequence[Tuple[str, int, bool]], reader: Reader) -> Set[str]:
    """The stems of the words that are not little words."""
    return {reader.stem(word) for word, n, _ in words if n >= LITTLE_WORDS_END and word.isalpha() and len(word) > 1}


# The words that carry no meaning of their own. The model's list cannot tell them: "city" and "war" stand among its little words too.
LITTLE = frozenset("""a about after all an and are as at be been before but by did do does down for from had has have he her his i if in into is
it its me my of on or our out over she so than that the their them then these they this those through to under up us was we were
when where what who why how will would can ca wo could just still there here with you your""".split())


def repeats(title: str, night: Night, reader: Reader) -> bool:
    """Whether every word of weight in a title, a number too, stands in the night's word, sentence or posts: a name or a thing from
    them, said once more. A title of little words only repeats nothing."""
    def weighty(text: str) -> Set[str]:
        text = re.sub(r"(?:n['’]t|['’](?:ve|ll|re|d|s|m))\b", "", text.casefold())
        plain = " ".join(_words(text) + re.findall(r"\d+", text))
        return {reader.stem(word) for word in plain.split() if word not in LITTLE and (len(word) > 1 or word.isdigit())}

    content = weighty(title)
    return bool(content) and content <= weighty(" ".join([_line(night), *_posts(night)]))


# the steady formula


def score_titles(night: Night, others: Sequence[Night], titles: Titles, reader: Reader) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """The steady formula: one score for each title, higher is better, and the named parts it was made of, title by title.

    Near to the night and above all to its posts, less near to the other nights, and not a copy of the sentence.
    """
    line, none = _line(night), np.zeros(len(titles.rows))
    near = titles.near(reader, [line])[:, 0]
    best = near[titles.phrase].max() if titles.phrase.any() else near.max()
    other_lines = _once(other for other in map(_line, others) if other != line)
    far = np.sort(titles.near(reader, other_lines), axis=1)[:, -OTHER_LINES_READ:].mean(axis=1) if other_lines else none
    parts = {
        "line": LINE * near - TOO_NEAR_LOSS * np.maximum(0, near - (best - TOO_NEAR))
                - SAID_IN_LINE * titles.said(own_words(reader.words(line), reader)),
        "posts": none, "other_lines": -OTHER_LINES * far, "other_posts": none, "phrase": PHRASE * titles.language}
    posts = _posts(night)
    if posts:
        sentences = _once(part for post in posts for part in re.split(r"(?<=[.!?:])\s+", post) if len(part.split()) >= 5) or posts
        parts["posts"] = (POSTS * titles.near(reader, posts).mean(axis=1) + SENTENCE * titles.near(reader, sentences).max(axis=1)
                          - SAID_IN_POSTS * titles.said(own_words(reader.words(" ".join(posts)), reader)))
        others_posts = _once(post for other in others for post in _posts(other))
        if others_posts:
            parts["other_posts"] = -OTHER_POSTS * titles.near(reader, others_posts).mean(axis=1)
    return sum(parts.values()), parts


# the searches


def searches(lines: Sequence[str], night: Night, others: Sequence[Night], titles: Titles, reader: Reader, said: np.ndarray,
             out: np.ndarray) -> List[Tuple[int, int]]:
    """(row, number of the search that brought it) in the order in which the titles are taken: first the best title of every
    search, then the second best. So one word that several lines share cannot fill the list. Rows that are out are never brought.

    The searches are the lines, then the night's own texts: its sentence, word and sentence, and each post.
    """
    def vectors(texts: Sequence[str]) -> np.ndarray:
        return _unit(reader.vectors(texts) - titles.middle)

    own = [_line(night), *_posts(night)]
    near = titles.centred @ vectors([*lines, night.sentence, *own]).T
    whole = titles.centred @ vectors(own).mean(axis=0)
    far = titles.centred @ vectors([_line(other) for other in others]).mean(axis=0) if others else np.zeros(len(whole))
    near[out] = -9
    brought = []
    for n in range(near.shape[1]):
        rows = [int(row) for row in np.argsort(-near[:, n], kind="stable")[:LOOKED_AT] if not out[row]]
        scored = [(round(float(near[row, n] + whole[row] - SEARCH_OTHERS * far[row] - SEARCH_SAID * said[row]), PLACES), row) for row in rows]
        brought.append(sorted(scored, key=lambda one: (-one[0], titles.keys[one[1]]))[:BROUGHT])
    order: Dict[int, int] = {}
    for turn in range(BROUGHT):
        for _, row, n in sorted(((*found[turn], n) for n, found in enumerate(brought, 1) if len(found) > turn),
                                key=lambda one: (-one[0], titles.keys[one[1]], one[2])):
            order.setdefault(row, n)
    return list(order.items())


# the ranking


class Search:
    """One night's view of the list, made once: the steady scores, what the night says already, and the titles shown so far.

    look() brings the nearest titles of search lines that were not shown yet; rank() makes the whole order.
    """

    def __init__(self, night: Night, others: Sequence[Night], made: Catalogue, reader: Reader) -> None:
        self.night, self.made, self.reader = night, made, reader
        self.shown: Set[int] = set()
        self.titles = Titles(made, reader) if made.rows else None
        if self.titles is None:
            return
        self.others = apart(night, others)
        scores, self.parts = score_titles(night, self.others, self.titles, reader)
        if np.shape(scores) != (len(made.rows),) or not np.all(np.isfinite(scores)):
            raise ValueError("the formula did not give one number for each title")
        say = _Said(night, self.titles.words)
        self.said = np.array([say.title(words) for words in self.titles.words])
        self.out = np.array([share >= SAID_SHARE or say.word(words) >= SAID_SHARE for share, words in zip(self.said, self.titles.words)],
                            dtype=bool)
        self.scores = [round(float(score), PLACES) + 0.0 for score in scores]
        self.steady = sorted((row for row in range(len(self.scores)) if not self.out[row]),
                             key=lambda row: (not self.titles.phrase[row], -self.scores[row], self.titles.keys[row]))

    def look(self, lines: Sequence[str]) -> List[List[str]]:
        """For each line its nearest titles that are not out and not shown yet; a title is shown once, under the first line."""
        if self.titles is None or not lines:
            return [[] for _ in lines]
        near = np.round(self.titles.centred @ _unit(self.reader.vectors(lines) - self.titles.middle).T, PLACES)
        found = []
        for n in range(len(lines)):
            rows: List[int] = []
            for row in np.argsort(-near[:, n], kind="stable"):
                if len(rows) == LOOK_BRINGS:
                    break
                if not self.out[row] and int(row) not in self.shown:
                    rows.append(int(row))
                    self.shown.add(int(row))
            found.append([self.made.rows[row]["title"] for row in rows])
        return found

    def rank(self, lines: Sequence[str] = ()) -> Ranking:
        """Every title of the list that may be taken, best first, with its score and the parts of it.

        With search lines the short list is what the searches bring, with the best of the steady formula beside it; without them it
        is the best of that formula. Behind it come all other titles by that formula. A title that says the night again is left out,
        and an other night that shares a post with this one too, whoever calls. Equal scores are ordered by the title key.
        """
        if self.titles is None:
            return Ranking([])
        titles, found = self.titles, {}
        if lines:
            found = dict(searches(lines, self.night, self.others, titles, self.reader, self.said, self.out)[:FROM_SEARCHES])
        short = list(dict.fromkeys([*found, *self.steady[:FROM_FORMULA if found else FORMULA_ALONE]]))
        return Ranking([
            Ranked(self.made.rows[row]["title"], self.made.rows[row]["tracks"], self.scores[row],
                   {**{name: round(float(part[row]), PLACES) + 0.0 for name, part in self.parts.items()},
                    "said_again": round(float(self.said[row]), PLACES), **({"search": found[row]} if row in found else {})})
            for row in dict.fromkeys([*short, *self.steady])], len(short), int(self.out.sum()))


def rank(night: Night, others: Sequence[Night], made: Catalogue, reader: Reader, lines: Sequence[str] = ()) -> Ranking:
    """The ranking of a night by one search; see Search.rank."""
    return Search(night, others, made, reader).rank(lines)
