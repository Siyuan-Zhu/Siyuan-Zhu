"""The night's piece by measure: the switch, the roles asked, the way down the ranking, and the record.

Code decides. A check that fails, a check that cannot be answered and an address that does not answer all mean the next title.
A night is silent only when every title left is under the floor, when no title is left, or when no play address answers;
the record says which, with its number. A model is asked for search lines in rounds, for ten titles and for votes, and once more for lines
when no title won two votes (src/sound/roles.py): whatever goes wrong with it, the arithmetic goes on with what is there. What it answered is stored at once, and a stored night is never
asked again, so the same night keeps its piece. Everything outside (the list, the probe, the client, the record writer) is
passed in.
"""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

from src.sound import choice, measured, roles, withdrawn
from src.sound.catalogue import LICENCES, MAX_SECONDS, MIN_SECONDS, Catalogue, CatalogueError, shown_title
from src.sound.checks import public_files
from src.sound.choice import Outcome
from src.sound.jamendo import TRACK_PAGE
from src.sound.measured import Night, Ranked, Reader

# Which way the night's piece is chosen. Anything but "measured" is the way with questions.
CHOOSER = "ZEITGEIST_MUSIC_CHOOSER"
QUESTIONS, MEASURED = "questions", "measured"
# The tracks of this many editions are not offered again.
EDITIONS = 30
# How many play addresses are asked in a night at most, and the seconds that must be left for one more.
TRIES = 12
PROBE_LEFT = 20.0
# The seconds that must be left before each call of the searcher, of the readers, and of the second look (its searcher and its readers
# both follow): a call may take a minute, and the walk comes after it.
SEARCHER_LEFT = 100.0
READERS_LEFT = 100.0
AGAIN_LEFT = 160.0
# So many more when a title has its votes already: a night that has a winner must not lose it to the clock.
WINNER_LEFT = 40.0
# How many earlier nights are looked up at most to find those that stand beside tonight.
RIVALS_LOOKED_UP = 8
# How many places of the ranking the private record keeps.
KEEP = 40
# What a track of the list must tell, so that a piece can be made of it without asking its source.
TRACK_FIELDS = {"id", "title", "maker_id", "seconds", "maker", "licence_url", "url", "stream_url", "loudness"}


def way(environ: Optional[Mapping[str, str]] = None) -> str:
    """The way that the switch names; an unknown name is the way with questions."""
    named = (os.environ if environ is None else environ).get(CHOOSER, "")
    return MEASURED if named == MEASURED else QUESTIONS


def _played(record: Mapping[str, Any]) -> Any:
    """The track of the night's page: the panel's pick, or the measured one where the panel left it standing (src/sound/panel.py)."""
    if record.get("reason") != "chosen" or str(record.get("picked_by")).startswith("none:"):
        return None
    return record.get("picked_track_id") or record.get("track_id")


def used_lately(records: Iterable[Mapping[str, Any]], day: str) -> Set[str]:
    """The tracks of the last 30 editions before this night, from the nights' records.

    The same way as the photographs of the edition (_photo_history_ids in src/zeitgeist/visual_router.py): the newest 30
    entries, silent ones too, and the fixed number of what each one showed. They go out before anything is compared.
    """
    earlier = sorted((record for record in records if "" < str(record.get("date") or "") < day),
                     key=lambda record: str(record["date"]), reverse=True)
    return {str(track) for record in earlier[:EDITIONS] if (track := _played(record))}


def whole(made: Catalogue) -> Catalogue:
    """The list, once every track of it tells what a piece needs; a list from before that is none, with the reason for the record."""
    if not all(TRACK_FIELDS <= set(track) for row in made.rows for track in row["tracks"]):
        raise CatalogueError("catalogue_missing", "the tracks of the stored catalogue do not tell all that a piece needs")
    return made


def _without(made: Catalogue, used: Set[str]) -> Catalogue:
    """The list without these tracks, and without a title that has no other."""
    rows, keep = [], []
    for n, row in enumerate(made.rows):
        tracks = [track for track in row["tracks"] if str(track["id"]) not in used]
        if tracks:
            rows.append({**row, "tracks": tracks})
            keep.append(n)
    return Catalogue(rows, made.vectors[np.array(keep, dtype=int)], made.model, made.revision)


def _refusal(live: Mapping[str, Any], night: Night, day: str, marks: withdrawn.Marks) -> Optional[str]:
    """Why this track may not be taken, from what the list tells; None when it may. A check that breaks is a refusal too.

    live has the title as its maker wrote it: public_files cleans it, and cleaning a clean title again can spoil it."""
    try:
        if live["licence_url"] not in LICENCES:
            return "licence"
        if not MIN_SECONDS <= live["seconds"] <= MAX_SECONDS:
            return "length"
        if withdrawn.names(marks, TRACK_PAGE.format(id=live["id"]), live["maker"]):
            return "withdrawn"
        if not live["loudness"]:
            return "no_loudness"
        try:
            public_files(day, night.word, live)
        except ValueError:
            return "not_public"
        return None
    except Exception:
        return "check_failed"


def _answers(plays: Callable[[str], bool], address: str) -> bool:
    try:
        return plays(address) is True
    except Exception:
        return False


# the night


def choose(night: Night, others: Sequence[Night], made: Catalogue, *, reader: Reader, plays: Callable[[str], bool], used: Set[str],
           marks: withdrawn.Marks, day: str, write_record: Callable[[Mapping[str, Any]], None], client: Any = None,
           posts_of: Callable[[Night], Night] = lambda other: other, left: Callable[[], float] = lambda: float("inf"),
           money: Callable[[], Decimal] = lambda: Decimal("Infinity"), seen: Any = None) -> Outcome:
    """Search, rank, go down the ranking, and say how the night ended. Never raises.

    plays(address) tells whether a play address answers. used holds the tracks that are not offered, marks the take-downs.
    client is the guarded model client, or None for arithmetic alone. posts_of(night) gives an earlier night with its posts, and
    raises when they cannot be read. left() gives the seconds that the night still has, money() the dollars that its calls may still hold. seen,
    when given, gets the first titles and what was said of their tracks, for the private part of the night. write_record merges
    fields into the night's private record and raises if it cannot. The outcome has the track with all that the public files
    need, and the title as its own maker wrote it: the row's title is only for the ranking and the readers.
    """
    passed: Dict[str, int] = {}
    refusals: List[Dict[str, str]] = []
    asked = roles.Asked(client)

    def told() -> Dict[str, Any]:
        return {"roles": dict(asked.said), **{name: dict(used) for name, used in asked.used.items()},
                **({"refused_calls": dict(asked.refused)} if asked.refused else {})}

    def may_ask(needed: float, *names: str, ready: bool = True) -> bool:
        """Whether these calls may go out: there is a client, there is something to ask about, and the time for them and the walk."""
        why = "no_client" if client is None else "no_titles" if not ready else "no_time" if left() < needed else None
        asked.said.update({name: why for name in names if why})
        return why is None

    def refuse(title: str, why: str) -> None:
        passed[why] = passed.get(why, 0) + 1
        if len(refusals) < KEEP:
            refusals.append({"title": title, "why": why})

    def rivals(apart: Sequence[Night], pool: Catalogue) -> List[Night]:
        """The earlier nights that stand beside tonight: the nearest in meaning whose posts can be read. One that shares a post with
        tonight or with a night already taken, or tells the same story, is passed by: a title would belong to both, and nobody
        could vote."""
        found: List[Night] = []
        for other in measured.nearest(night, apart, pool, reader)[:RIVALS_LOOKED_UP]:
            try:
                other = other if other.posts else posts_of(other)
            except Exception:
                continue
            if other.posts and all(measured.apart(one, [other]) and not measured.same_story(one, other, pool, reader)
                                   for one in (night, *found)):
                found.append(other)
            if len(found) == roles.RIVALS:
                break
        return found

    def ranked() -> List[Ranked]:
        """The ranking of the night: the titles of the looks as the readers voted, then every other title. What a reader refused is
        not in it; the record keeps it, behind all others."""
        pool, apart = _without(made, used), measured.apart(night, others)
        search = measured.Search(night, apart, pool, reader)
        lines: Dict[str, List[str]] = {}
        unsaid: Dict[str, Any] = {}
        shown: List[Tuple[str, List[str]]] = []

        def keep(**more: Any) -> None:
            """The record as it stands, stored before the next call is paid for."""
            write_record({"search_lines": dict(lines), "unsaid": dict(unsaid), **more, **told()})

        def looked(round_lines: Sequence[str]) -> None:
            shown.extend(zip(round_lines, search.look(round_lines)))

        first = asked.first(night) if may_ask(SEARCHER_LEFT, roles.ROUNDS[0], ready=bool(pool.rows)) else None
        if first:
            unsaid["searcher_1"], lines["searcher_1"] = first
            looked(first[1])
        keep()
        if may_ask(SEARCHER_LEFT, roles.ROUNDS[1], ready=bool(first)):
            more = asked.second(night, unsaid["searcher_1"], shown)
            if more:
                lines["searcher_2"] = more
                looked(more)
        keep()
        flat = [title for _, group in shown for title in group]
        picks = asked.third(night, flat) if may_ask(SEARCHER_LEFT, roles.ROUNDS[2], ready=bool(flat)) else []
        keep()
        found = search.rank([line for group in lines.values() for line in group])
        items = {item.title: item for item in found.titles}
        named = list(dict.fromkeys(flat[number - 1] for number in picks))
        named += [item.title for item in found.titles if item.title not in named][:roles.TITLES - len(named)]
        votes, beside = {}, []
        if named and may_ask(READERS_LEFT, *roles.READERS):
            try:
                beside = rivals(apart, pool)
                if beside:
                    votes = asked.votes(night, beside, named)
                else:  # with no other night beside it, "it belongs to this one" says nothing
                    asked.said.update({name: "no_other_nights" for name in roles.READERS})
            except Exception:  # the votes are a help: a fault around them leaves the order of the arithmetic
                votes = {}
                asked.said.update({name: "error" for name in roles.READERS if name not in asked.said})
        keep(reader_answers=asked.answers, titles_named=named)
        again, votes_again = [], {}

        def look_again(why: str, spare: float) -> None:
            """The second look: more titles, and the readers' votes for them. spare is the time that a winner keeps for its tracks."""
            nonlocal again, votes_again
            if money() < roles.AGAIN_USD:  # its four calls must fit in what is left, as one
                asked.said[roles.AGAIN] = "no_money"
            elif may_ask(AGAIN_LEFT + spare, roles.AGAIN):
                got = asked.again(night, asked.told_of(named, repeats), why)
                if got:
                    unsaid["searcher_4"], lines["searcher_4"] = got
                    keep()
                    ranking = search.rank(got[1])
                    again = [item.title for item in ranking.titles if item.title not in named][:roles.TITLES]
                    items.update({item.title: item for item in ranking.titles if item.title in again})
            if may_ask(READERS_LEFT + spare, *roles.AGAIN_READERS, ready=bool(again)):
                votes_again = asked.votes(night, beside, again, again=True, first=len(named) + 1)

        repeats = {n for n, title in enumerate(named) if measured.repeats(title, night, reader)}
        free, _, counted = roles.decide(list(votes.values()), len(named), repeats, asked.vetoed)
        few = len(free) < roles.FINALISTS and bool(votes or asked.vetoed)
        wanted = any(roles.passes(count) and n not in repeats for n, count in enumerate(counted))
        if few or (len(votes) >= roles.READERS_LEAST and not wanted):
            try:
                look_again(roles.FEW_LEFT if few else "", WINNER_LEFT if wanted else 0)
            except Exception:  # the first look stands, whatever happens in the second; what was refused in it stays refused
                votes_again = {}
                asked.said.update({name: "error" for name in roles.AGAIN_READERS if name not in asked.said})
        every = named + again
        both = [(votes.get(one), votes_again.get(two)) for one, two in zip(roles.READERS, roles.AGAIN_READERS)]
        repeats = {n for n, title in enumerate(every) if measured.repeats(title, night, reader)}
        vetoed = {n for n in asked.vetoed if n < len(every)}
        order, refused, counts = roles.decide(
            [(one or [roles.Vote()] * len(named)) + (two or [roles.Vote()] * len(again)) for one, two in both if one or two],
            len(every), repeats, vetoed)
        placed = [Ranked(items[title].title, items[title].tracks, items[title].score,
                         {**items[title].parts, "named_place": n, **({"look": 2} if n > len(named) else {}),
                          **({"repeats": 1} if n - 1 in repeats else {}), **counts[n - 1]})
                  for n, title in enumerate(every, 1)]
        titles = [placed[n] for n in order] + [item for item in found.titles if item.title not in every]
        listed = titles + [placed[n] for n in refused]
        # A refused title may stand far down; it is kept all the same. titles_named is the titles of the looks, the first look first:
        # the numbers in the readers' answers and named_place in the ranking count in that order.
        kept = [(n, item) for n, item in enumerate(listed, 1) if n <= KEEP or "named_place" in item.parts]
        write_record({
            **told(), "reader_answers": asked.answers, "nights_beside": [other.day for other in beside], "looks": 2 if again else 1,
            "other_nights": len(apart), "nights_that_share_a_post": len(others) - len(apart),
            "tracks_used_lately": len(used), "titles_ranked": len(listed), "titles_refused": len(refused), "said_again": found.said_again,
            "titles_named": every,
            "ranking": [{"n": n, "score": item.score, "parts": item.parts} for n, item in kept]})
        if seen is not None:
            seen.found([{"title": item.title, "tracks": item.tracks} for _, item in kept])
            seen.live.update({str(track["id"]): track for _, item in kept for track in item.tracks})
        return titles

    def walk(titles: Sequence[Ranked]) -> Tuple[Optional[Tuple[int, Ranked, Dict[str, Any]]], str, Dict[str, Any]]:
        """The first title that passes the checks, with its place and its track; or None and the reason with its number."""
        tries = 0
        for place, item in enumerate(titles, 1):
            if measured.FLOOR is not None and item.score < measured.FLOOR:
                refuse(item.title, "under_floor")
                continue
            for track in item.tracks[:choice.MAX_TRACKS_PER_TITLE]:
                why = _refusal(track, night, day, marks)
                if why is None:
                    rest = left()
                    if tries == TRIES or rest < PROBE_LEFT:
                        return None, "no_stream_answers", {"tries": tries, **({"seconds_left": round(rest)} if rest < PROBE_LEFT else {})}
                    tries += 1
                    why = None if _answers(plays, track["stream_url"]) else "no_stream"
                if seen is not None:
                    seen.said(track, why)
                if why is None:
                    return (place, item, dict(track)), "chosen", {}
                refuse(item.title, why)
        if titles and set(passed) == {"under_floor"}:
            return None, "under_floor", {"best_score": max(item.score for item in titles), "floor": measured.FLOOR}
        return None, "nothing_left", {"titles": len(titles), "passed_over": sum(passed.values())}

    def run() -> Outcome:
        taken, reason, number = walk(ranked())
        write_record({"passed_over": dict(passed), "refusals": refusals})
        if taken is None:
            write_record({"silent_because": number})
            return Outcome(reason)
        place, item, live = taken
        if seen is not None:  # it may stand below the places that are kept
            seen.live[str(live["id"])] = live
        write_record({"place": place, "score": item.score, "score_parts": item.parts,
                      "chosen_by": "votes" if item.parts.get("votes_belongs") else "arithmetic",
                      "track_id": str(live["id"]), "maker_id": str(live["maker_id"])})
        return Outcome("chosen", shown_title(live), live)

    try:
        outcome = run()
    except Exception as error:
        outcome = Outcome("error", detail=type(error).__name__)
    try:
        write_record({"reason": outcome.reason})
    except Exception as error:
        if outcome.reason == "chosen":
            outcome = Outcome("error", detail=type(error).__name__)
    return outcome
