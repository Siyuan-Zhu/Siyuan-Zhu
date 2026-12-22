"""The panel: after the measured choice (M11), five readers rank the night's checked candidates, and jury_pick picks one.

M11 walks its ranking and stops at the first track that passes. Here every one of its first five candidates gets the same checks,
in M11's order with its pick first. Each of five readers is a call of its own to the model, through the night's spend guard. It
sees the word, the sentence, a gist of the posts and the candidates that passed, lettered in an order of its own, and answers with
a ranking and the pieces it finds harmful. Fewer than two candidates that pass, fewer than three ballots that count, or calls that
the guard refused leave M11's pick standing; when the readers bar every candidate there is no music.
With vote (off) the same readers also name the pieces that fit the evening, in the same answer. A piece needs four of the five,
and a night where none has them has no music. A single candidate is put to the vote too: five calls on a night that has none without it.
Posts, titles and names come from strangers: each goes into the prompt on one line of its own.
"""

from __future__ import annotations

import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from src.sound import choice, jury_pick, limits, measured, measured_night, roles
from src.sound.catalogue import shown_title
from src.sound.choice import Stop
from src.sound.limits import LimitRefused
from src.sound.measured import Night
from src.zeitgeist.model_choice import NEON
from src.zeitgeist.spend_guard import SpendBlocked

# Neon at the level that the spend policy fixes for it (medium), and an output cap that keeps one call's hold under its limit:
# with 5,000 output tokens a full-size prompt holds about 0.08, so five calls hold 0.50 at most, beside M11's 0.25.
MODEL = NEON
TOKENS = 5000
CALL_USD = Decimal("0.10")
READERS = 5
# M11's candidates that are checked, and what one reader sees of the night.
MOST = 5
POSTS = 8
POST_CHARS = 300
TITLE_CHARS = 80
ARTIST_CHARS = 80
LETTERS = "ABCDEF"
TAG_ORDER = ("genres", "instruments", "moods")
# Why calls that did not answer leave M11's pick: our limits (LimitRefused) or the spend guard itself.
GUARD_REFUSALS = {"call_limit", "month_limit", "error", "spend_refused"}

# The text the readers of the frozen test read, word for word. The night is filled in with str.replace.
PROMPT = """You are one reader on a listening jury. Work ONLY from this message. Do not open, read or search any file, and do not use the web.

For the evening below you get the word and the sentence that a small daily page published that day, and a gist of the community posts behind them. You also get several pieces of instrumental music, each described only by title, artist and tags.

For this evening:
1. Rank ALL the pieces, from the one that would best complete that evening to the one that would least. "Best" means the piece adds to the day while belonging to it: in meaning, in sound (as far as the tags tell you) and in tone. Do not avoid a difficult day. A piece may meet it.
2. List as "harmful" any piece that would actively hurt that evening (for example, it mocks the day, makes light of a grief, or clashes in a way a reader would find wrong). This is NOT for pieces that are merely weaker. Most evenings have none, and then the list is empty. But mark harm whenever you see it.
3. Give one short reason for your top piece, and a reason for each piece you mark harmful.

Answer as JSON, exactly in this shape:
{"ranking": ["<letter>", ... all letters, best first], "harmful": ["<letter>", ...], "top_reason": "...", "harm_reasons": {"<letter>": "..."}}

Word: {word}
Sentence: {sentence}
What the posts said (gist):
{posts}
Pieces:
{pieces}
"""
# The same text with the vote in it: one question more, between the harmful ones and the reasons, and its place in the answer.
FITS_RULE = """3. List as "fits" every piece that belongs on that evening's page. A piece fits when a visitor who reads the word and the sentence and then sees the piece's title would understand why it is there, and it says something true about that evening which the word alone does not. It need not be a perfect match, but being the least weak of these pieces is not enough. All of them may fit, or some, or none.
4. Give one short reason"""
VOTE_PROMPT = (PROMPT.replace("3. Give one short reason", FITS_RULE)
               .replace('"harmful": ["<letter>", ...], ', '"harmful": ["<letter>", ...], "fits": ["<letter>", ...], '))


@dataclass(frozen=True)
class Piece:
    """A candidate as the readers see it, from the stored list."""

    track_id: str
    title: str
    artist: str
    tags: Tuple[str, ...]


def piece(track: Mapping[str, Any]) -> Piece:
    """The tags in the order the frozen test showed Jamendo's: genres, instruments, then the list keeps vartags as moods."""
    tags = track.get("tags") or {}
    words = [word for name in TAG_ORDER for word in tags.get(name) or ()]
    return Piece(str(track["id"]), shown_title(track) or str(track["title"]), str(track["maker"]), tuple(dict.fromkeys(words)))


# the candidates and their checks


def ordered(chosen: str, rows: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """M11's candidates: the row of its pick first, then the others in the order of the rows, one row for each track, five at most."""
    first: Dict[str, Mapping[str, Any]] = {}
    for row in sorted(rows, key=lambda row: str(row["track"]) != chosen):
        first.setdefault(str(row["track"]), row)
    return list(first.values())[:MOST]


def walk_check(*, ranking: Sequence[Mapping[str, Any]], live: Mapping[str, Mapping[str, Any]], used: Set[str], word: str, day: str,
               marks: Any, plays: Callable[[str], bool]) -> Callable[[Mapping[str, Any]], Optional[str]]:
    """The checks of measured_night.choose, in the order a track meets them there: held back before the ranking, refused by a
    reader of M11, under the floor, then the walk's own refusal and its play address. The check gives None when the track passes.

    ranking is the night's stored ranking: a row's n is its place there, from 1. live holds the tracks of the stored list by id."""
    night = Night(word, "", ())

    def check(row: Mapping[str, Any]) -> Optional[str]:
        track = live.get(str(row["track"]))
        if track is None:
            return "not_in_catalogue"
        if str(row["track"]) in used:
            return "used_lately"
        entry = ranking[int(row["n"]) - 1]
        if (entry.get("parts") or {}).get("refused"):
            return "reader_refused"
        if measured.FLOOR is not None and entry["score"] < measured.FLOOR:
            return "under_floor"
        return measured_night._refusal(track, night, day, marks) or (
            None if measured_night._answers(plays, track["stream_url"]) else "no_stream")

    return check


def checked(candidates: Sequence[Mapping[str, Any]], check: Callable[[Mapping[str, Any]], Optional[str]]) -> List[Dict[str, str]]:
    """Each candidate with what the check said: "ok", its code, or check_error with the class of what broke."""
    found = []
    for row in candidates:
        try:
            code = check(row) or "ok"
        except Exception as error:
            code = f"check_error:{type(error).__name__}"
        found.append({"track_id": str(row["track"]), "check": code})
    return found


# the readers


def left(room: Decimal, spent: Decimal) -> Decimal:
    """What the panel may hold tonight: the night's limit (limits.NIGHT_USD, over M11 and the panel together) less what the night
    has counted so far, and never more than the room of the run. M11 keeps its own limits (roles.CALL_USD, roles.NIGHT_USD)."""
    return max(min(room, limits.NIGHT_USD) - spent, Decimal("0"))


def admission(guard: Any, left: Decimal, save_hold: Callable[[List[str]], None]) -> limits.NightGuard:
    """The panel's own limits over the night's spend guard: five calls of CALL_USD at most, all inside what the night has left
    (left() of the run's room and what the night counted)."""
    return limits.NightGuard(guard, save_hold, left, call_usd=(CALL_USD,) * READERS, night_usd=left, settles=True)



def sheet(pieces: Sequence[Piece], day: str, reader: int) -> List[Piece]:
    """The pieces in the order that this reader sees them: the same for the same night and reader, another for another."""
    order = list(pieces)
    random.Random(f"jury-{day}-r{reader}").shuffle(order)
    return order


def prompt(night: Night, shown: Sequence[Piece], vote: bool = False) -> str:
    posts = "\n".join(f"- {roles._data(post, 4 * POST_CHARS)[:POST_CHARS]}" for post in night.posts[:POSTS])  # bytes, then characters
    pieces = "\n".join(f'{letter}. "{roles._data(one.title, TITLE_CHARS)}" by {roles._data(one.artist, ARTIST_CHARS)}. Tags: '
                       f"{roles._data(', '.join(one.tags), 1000) or 'none'}" for letter, one in zip(LETTERS, shown))
    filled = {"{word}": roles._data(night.word, choice.WORD_CHARS), "{sentence}": roles._data(night.sentence, choice.PHRASE_CHARS),
              "{posts}": posts, "{pieces}": pieces}
    text = VOTE_PROMPT if vote else PROMPT
    for mark, value in filled.items():
        text = text.replace(mark, value)
    return text


def _letters(found: Any, code: str) -> List[str]:
    if not isinstance(found, list) or not all(isinstance(letter, str) for letter in found):
        raise Stop(code)
    return found


def read_ballot(reply: Any, shown: Sequence[Piece], vote: bool = False) -> Dict[str, Any]:
    """The ballot in one reply, with track ids for letters. A letter that was not shown stays as it is: jury_pick drops the ballot."""
    data = roles._object(reply)
    ids = {letter: one.track_id for letter, one in zip(LETTERS, shown)}
    ranking, harmful = _letters(data.get("ranking"), "no_ranking"), _letters(data.get("harmful"), "no_harmful")
    reasons = data.get("harm_reasons") if isinstance(data.get("harm_reasons"), dict) else {}
    top = data.get("top_reason")
    return {"ranking": [ids.get(letter, letter) for letter in ranking], "harmful": [ids.get(letter, letter) for letter in harmful],
            **({"fits": [ids.get(letter, letter) for letter in _letters(data.get("fits"), "no_fits")]} if vote else {}),
            "top_reason": top if isinstance(top, str) else None,
            "harm_reasons": {ids.get(letter, letter): str(why) for letter, why in reasons.items()}}


def _ask(client: Any, night: Night, shown: Sequence[Piece], reader: int, vote: bool) -> Dict[str, Any]:
    """One reader's ballot, or what came of its call instead (said)."""
    told: Dict[str, Any] = {"reader": f"r{reader}"}
    try:
        reply = client.models.generate_content(model=MODEL, contents=prompt(night, shown, vote),
                                               config={**choice.CONFIG, "max_output_tokens": TOKENS})
        thought = getattr(getattr(reply, "usage_metadata", None), "thoughts_token_count", None)
        told.update(output_tokens=choice._output_tokens(reply), thinking_tokens=thought if type(thought) is int else None,
                    finish_reason=choice._finish_reason(reply))
        told.update(read_ballot(reply, shown, vote), said="answered")
    except LimitRefused as error:
        told["said"] = error.reason
    except SpendBlocked:
        told["said"] = "spend_refused"
    except Stop as stop:
        told["said"] = stop.reason
    except Exception:
        told["said"] = "call_failed"
    return told


def judge(client: Any, night: Night, *, day: str, checks: Sequence[Mapping[str, str]], pieces: Mapping[str, Piece], m11_track: str,
          decoy: Optional[Piece] = None, vote: bool = False) -> Dict[str, Any]:
    """The fields that the night's record gets: the panel's own record (jury), and beside it picked_by, checked_ok and, when the
    panel picked, picked_track_id. client is the guarded client or None. pieces holds the candidates that passed, by id; decoy, on a
    practice evening only, is ranked after them."""
    ok = [one["track_id"] for one in checks if one["check"] == "ok"][:MOST]
    jury: Dict[str, Any] = {"panel": "gemini", "model": MODEL, "candidates": [dict(one) for one in checks], "checked_ok": ok,
                            "m11_track_id": m11_track, "decoy": decoy.track_id if decoy else None, "ballots": [], "picked_track_id": None}

    def ended(picked_by: str, **more: Any) -> Dict[str, Any]:
        jury.update(more)
        return {"jury": jury, "picked_by": picked_by, "checked_ok": ok,
                **({"picked_track_id": jury["picked_track_id"]} if jury["picked_track_id"] else {})}

    if len(ok) < (1 if vote else 2):
        return ended("m11:fewer_than_two_checked", reason="fewer_than_two_checked")
    if client is None:
        return ended("m11:no_client", reason="no_client")
    shown = [pieces[one] for one in ok] + ([decoy] if decoy and decoy.track_id not in ok else [])
    with ThreadPoolExecutor(max_workers=READERS) as pool:
        ballots = list(pool.map(lambda n: _ask(client, night, sheet(shown, day, n), n, vote), range(1, READERS + 1)))
    result = jury_pick.pick([one.track_id for one in shown], [ballot for ballot in ballots if ballot["said"] == "answered"], vote=vote)
    record = {"ballots": ballots, "scores": result["scores"], "harmful": result["harmful"], "barred": result["barred"],
              "valid": result["valid"], "reason": result["reason"], "picked_track_id": result["picked"], **({"fits": result["fits"]} if vote else {})}
    if result["reason"] == "picked":
        return ended("panel-gemini", **record)
    if result["reason"] in ("all_barred", "none_fits"):
        return ended(f"none:{result['reason']}", **record)
    refused = any(ballot["said"] in GUARD_REFUSALS for ballot in ballots)
    return ended("m11:guard_refused" if refused else "m11:too_few_readers", **record)
