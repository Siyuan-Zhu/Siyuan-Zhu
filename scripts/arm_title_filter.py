#!/usr/bin/env python3
"""Arm T, the title filter: set aside the named titles that sit closest to the night's own line, then let the vote's rule choose.

It reads the stored practice evenings (kind music_practice) and the stored choice made on each of them (kind
soundtrack_measured_practice; only the record of the first turn is read, found by its own id; "again" turns are counted and left unread). Nothing is asked of
any model and nothing is paid: the votes are the stored reader answers.

1. Faithful replay: with nothing set aside, roles.decide on the stored answers must give the stored pick on every night that has one,
   and its counts (named_place, votes_adds, votes_belongs, refused) must equal the stored ranking's for every named title. If not, the
   run stops with refused=faithful and the number of nights that differ.
2. Nearness of every named title to its night's line (measured._line, Titles.near, the pinned bge-small); the cut is the 75th
   percentile over all named titles of the given nights, stored as a record of kind arm_t_cut before any pick is made.
3. Per night: the titles at or above the cut are set aside and roles.decide runs on the rest. A night with no choosable title left keeps
   the stored pick (fell_back). One record of kind arm_t_pick per night. A title that is chosen only now has its tracks checked
   (licence, length, take-downs, public files) and a play address tried, up to the engine's tries; the record says so (stream_tried).

The log carries numbers and fixed codes only. It runs in GitHub Actions only, or with --local-fake on an in-memory store with a fake
embedder, which refuses inside Actions.
"""
from __future__ import annotations

import argparse
import os
import re
import string
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import replay_by_measure as rbm
from src.sound import catalogue, choice, measured, measured_night, roles, withdrawn
from src.sound.catalogue import title_key
from src.sound.measured import Night, Reader
from src.zeitgeist import run_record

LINE = "[arm_title_filter] "
CUT_KIND = "arm_t_cut"
PICK_KIND = "arm_t_pick"
DATES_ENV = "ARM_T_DATES"
NEW_CUT_ENV = "ARM_T_NEW_CUT"
PERCENTILE = 75
MOST_DAYS = rbm.PRACTICE_MOST
PRACTICE_ID = re.compile(r"(\d{4}-\d\d-\d\d)-g[1-9]\d?", re.ASCII)


class Refused(Exception):
    """A fixed code, the number of things that it counts when there is one, and the days that it names when there are some."""

    def __init__(self, code: str, count: Optional[int] = None, days: Optional[Sequence[str]] = None) -> None:
        super().__init__(code)
        self.code, self.count, self.days = code, count, list(days) if days else None


def parse_dates(text: str) -> List[str]:
    """The practice ids in a comma list, sorted, each once: 2026-11-24-g3 and no other form."""
    names = [name.strip() for name in text.split(",") if name.strip()]
    days = sorted(set(names))
    for name in days:
        found = PRACTICE_ID.fullmatch(name)
        try:
            date.fromisoformat(found.group(1)) if found else None
        except ValueError:
            found = None
        if not found:
            raise Refused("dates")
    if not 1 <= len(days) <= MOST_DAYS:
        raise Refused("dates")
    return days


# what is stored


def stored_nights(store: Any, days: Sequence[str]) -> Tuple[Dict[str, Night], Dict[str, Dict[str, Any]], int]:
    """The evenings and, for each, the record of its first choice under its own id; and how many "again" turns of these days exist
    and are left unread. Raises Refused("missing", n) with the number of days that lack either."""
    # practice_evenings does scan: it reads the stored music_practice records, newest first, up to RECORD_LIMIT of them, so an evening
    # beyond that limit counts as lacking below. The reads after it are bounded: one load by id for each given day (30 at most) and
    # for each of its 3 "again" turns.
    evenings = rbm.practice_evenings(store)
    found = {day: store.load_run_record(rbm.replay_id(day, practice=True)) for day in days}
    again = sum(store.load_run_record(rbm.replay_id(day, turn, practice=True)) is not None for day in days for turn in range(1, rbm.AGAIN + 1))
    lacking = [day for day in days if day not in evenings or not isinstance(found[day], dict) or found[day].get("again")]
    if lacking:
        raise Refused("missing", len(lacking))
    return evenings, found, again


def _read_role(entries: Any, offset: int, count: int) -> Tuple[List[roles.Vote], bool]:
    """One reader's stored answers for the titles offset+1 to offset+count as votes, and whether the reader was heard: as in
    Asked.votes, a reader that left too many titles out gives no votes."""
    by_number = {entry.get("title_number"): entry for entry in entries if isinstance(entry, dict)} if isinstance(entries, list) else {}
    votes, answered = [], 0
    for n in range(count):
        entry = by_number.get(offset + n + 1) or {}
        answered += entry.get("night", "unanswered") != "unanswered"
        counts = entry.get("counts")
        unfit = entry.get("unfit")
        votes.append(roles.Vote(adds=counts == "adds", belongs=counts in ("adds", "belongs"), unfit=unfit if isinstance(unfit, str) and unfit else None))
    return votes, count > 0 and answered >= roles.ANSWERED_LEAST * count


def votes_of(record: Mapping[str, Any], count: int) -> Tuple[List[List[roles.Vote]], Set[int]]:
    """The readers' votes over all the titles named (first look, then second look) as the night's own code joined them, and the
    places (from 0) that a reader refused."""
    answers = record.get("reader_answers") if isinstance(record.get("reader_answers"), dict) else {}
    first = [len(answers[role]) for role in roles.READERS if isinstance(answers.get(role), list)]
    later = [entry.get("title_number") for role in roles.AGAIN_READERS if isinstance(answers.get(role), list) for entry in answers[role]
             if isinstance(entry, dict) and isinstance(entry.get("title_number"), int)]
    named = max(first) if first else (min(later) - 1 if later else count)
    named = min(named, count)
    rows, vetoed = [], set()
    for one, two in zip(roles.READERS, roles.AGAIN_READERS):
        v1, heard1 = _read_role(answers.get(one), 0, named)
        v2, heard2 = _read_role(answers.get(two), named, count - named)
        if heard1 or heard2:
            rows.append((v1 if heard1 else [roles.Vote()] * named) + (v2 if heard2 else [roles.Vote()] * (count - named)))
    for role in (*roles.READERS, *roles.AGAIN_READERS):
        for entry in answers.get(role) or []:
            if isinstance(entry, dict) and entry.get("unfit") and isinstance(entry.get("title_number"), int):
                vetoed.add(entry["title_number"] - 1)
    return rows, {n for n in vetoed if 0 <= n < count}


def choose(named: Sequence[str], votes: Sequence[Sequence[roles.Vote]], repeats: Set[int], vetoed: Set[int], keep: Sequence[int],
           skip: Set[str], usable: Callable[[int], Optional[Mapping[str, Any]]]) -> Optional[Tuple[int, Mapping[str, Any]]]:
    """The first title (its place, and its track) that the vote's own rule gives among the places in keep, leaving out the titles in
    skip and any title with no track that usable() takes."""
    free, _, _ = roles.decide([[row[i] for i in keep] for row in votes], len(keep),
                              {j for j, i in enumerate(keep) if i in repeats}, {j for j, i in enumerate(keep) if i in vetoed})
    for j in free:
        place = keep[j]
        if title_key(named[place]) in skip:
            continue
        track = usable(place)
        if track is not None:
            return place, track
    return None


# the run


def overlapping_days(store: Any, days: Sequence[str]) -> List[str]:
    """The days among these that any stored cut already has, sorted. Every stored cut is read: the limit is as large as a count can
    be, as the store reads the whole collection whatever the limit, so no cut is left out for being old."""
    taken: Set[str] = set()
    for one in store.load_run_records(kind=CUT_KIND, limit=sys.maxsize):
        stored = one.get("days")
        if isinstance(stored, list):
            taken.update(day for day in stored if isinstance(day, str))
    return sorted(taken & set(days))


def _tags(made: Any, track_id: Any) -> Optional[Any]:
    """The tags of a track when the catalogue has them (catalogue.tags_of), else None."""
    found = getattr(catalogue, "tags_of", None)
    if not callable(found):
        return None
    try:
        return found(made, track_id)
    except Exception:
        return None


def make_run_key(environ: Optional[Mapping[str, str]] = None) -> str:
    """The key of this run: the Actions run and its attempt, else a time stamp."""
    environ = os.environ if environ is None else environ
    if environ.get("GITHUB_RUN_ID"):
        return f"{environ['GITHUB_RUN_ID']}-{environ.get('GITHUB_RUN_ATTEMPT') or 1}"
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")


def _counts_differ(record: Mapping[str, Any], counts: Sequence[Mapping[str, int]], count: int) -> bool:
    """Whether the stored ranking's parts for any named title differ from the counts that decide() gives now."""
    stored = {item["parts"].get("named_place"): item["parts"] for item in record.get("ranking") or []
              if isinstance(item, dict) and isinstance(item.get("parts"), dict)}
    for n in range(count):
        parts = stored.get(n + 1)
        if parts is None or any(parts.get(name) != counts[n].get(name) for name in ("votes_adds", "votes_belongs", "refused")):
            return True
    return False


def run(store: Any, made: Any, reader: Reader, days: Sequence[str], *, plays: Optional[Callable[[str], bool]] = None,
        run_key: Optional[str] = None, new_cut: bool = False) -> List[str]:
    """The whole arm on these stored nights. Returns the lines for the log; raises Refused.

    plays(address) tells whether a play address answers; without it no stream is tried. run_key names this run's records; new_cut
    allows a cut for days that a stored cut already has, whether all of them or some."""
    run_key = run_key or make_run_key()
    try:
        made = measured_night.whole(made)
        marks = withdrawn.checked(store, count_needed=False).marks
    except (catalogue.CatalogueError, withdrawn.Unsure):
        raise Refused("catalogue") from None
    if not made.rows:
        raise Refused("catalogue")
    evenings, stored, again = stored_nights(store, days)
    titles = measured.Titles(made, reader)
    rows = {key: n for n, key in enumerate(titles.keys)}

    cases: List[Dict[str, Any]] = []
    for day in days:
        record, night = stored[day], evenings[day]
        named = [title for title in record.get("titles_named") or [] if isinstance(title, str)]
        votes, vetoed = votes_of(record, len(named))
        repeats = {n for n, title in enumerate(named) if measured.repeats(title, night, reader)}
        pick = record.get("title") if record.get("reason") == "chosen" else None
        walked = {title_key(one["title"]) for one in record.get("refusals") or [] if isinstance(one, dict) and isinstance(one.get("title"), str)}
        cases.append({"day": day, "night": night, "record": record, "named": named, "votes": votes, "vetoed": vetoed, "repeats": repeats,
                      "pick": pick if isinstance(pick, str) and record.get("track_id") else None,
                      "skip": walked - ({title_key(pick)} if isinstance(pick, str) else set())})

    # 1. the faithful replay: nothing set aside, the stored pick on every night that has one
    differ = 0
    for case in cases:
        if case["pick"] is None:
            continue
        got = choose(case["named"], case["votes"], case["repeats"], case["vetoed"], range(len(case["named"])), case["skip"], lambda n: {})
        counts = roles.decide(case["votes"], len(case["named"]), case["repeats"], case["vetoed"])[2]
        differ += (got is None or title_key(case["named"][got[0]]) != title_key(case["pick"])
                   or _counts_differ(case["record"], counts, len(case["named"])))
    if differ:
        raise Refused("faithful", differ)

    # 2. nearness and the cut, stored before any pick
    every: List[float] = []
    unmeasured = 0
    for case in cases:
        near = titles.near(reader, [measured._line(case["night"])])[:, 0]
        case["near"] = [float(near[rows[key]]) if (key := title_key(title)) in rows else None for title in case["named"]]
        unmeasured += case["near"].count(None)
        every += [value for value in case["near"] if value is not None]
    if not every:
        raise Refused("catalogue")
    cut = float(np.percentile(every, PERCENTILE))
    key = run_key
    now = datetime.now(timezone.utc)
    shared = [] if new_cut else overlapping_days(store, days)
    if shared:
        raise Refused("exists", len(shared), shared)
    made_cut = run_record.create_run_record(store, f"{CUT_KIND}:{key}", {
            "record_schema": 1, "kind": CUT_KIND, "date": now.date().isoformat(), "run": key, "days": list(days), "cut": cut,
            "percentile": PERCENTILE, "method": "linear", "titles": len(every), "unmeasured": unmeasured,
            "nights": sum(case["pick"] is not None for case in cases), "no_pick": sum(case["pick"] is None for case in cases),
            "no_pick_days": [case["day"] for case in cases if case["pick"] is None], "model": made.model,
            "revision": made.revision, "tags": "present" if callable(getattr(catalogue, "tags_of", None)) else "absent",
            "written_at": now.isoformat()})
    if made_cut is False:
        raise Refused("exists")
    if not made_cut:
        raise Refused("unstored")

    # 3. the picks
    aside_total = changed = fell_back = no_pick = 0
    for case in cases:
        if case["pick"] is None:
            no_pick += 1
            continue
        named, night = case["named"], case["night"]
        aside = [n for n, value in enumerate(case["near"]) if value is not None and value >= cut]

        tries = [0]

        def usable(n: int) -> Optional[Mapping[str, Any]]:
            if title_key(named[n]) == title_key(case["pick"]):
                return {"id": case["record"]["track_id"]}
            row = made.rows[rows[title_key(named[n])]] if title_key(named[n]) in rows else {"tracks": []}
            for track in row["tracks"][:choice.MAX_TRACKS_PER_TITLE]:
                if measured_night._refusal(track, night, case["day"][:10], marks) is not None:
                    continue
                if plays is None:
                    return track
                if tries[0] >= measured_night.TRIES:
                    return None
                tries[0] += 1
                if measured_night._answers(plays, track["stream_url"]):
                    return track
            return None

        got = choose(named, case["votes"], case["repeats"], case["vetoed"], [n for n in range(len(named)) if n not in aside], case["skip"], usable)
        kept = got is None
        t_title, t_track = (case["pick"], case["record"]["track_id"]) if kept else (named[got[0]], got[1]["id"])
        reached = title_key(t_title) == title_key(case["pick"])
        record: Dict[str, Any] = {
            "record_schema": 1, "kind": PICK_KIND, "date": case["day"], "run": key, "m11_pick": case["pick"], "t_pick": t_title,
            "reached_by_engine": reached, "stream_tried": plays is not None and not reached,
            "m11_track": str(case["record"]["track_id"]), "t_track": str(t_track), "set_aside": len(aside),
            "set_aside_titles": sorted(named[n] for n in aside), "fell_back": kept, "cut": cut, "model": made.model, "revision": made.revision,
            "written_at": datetime.now(timezone.utc).isoformat()}
        for name, track_id in (("m11_tags", record["m11_track"]), ("t_tags", record["t_track"])):
            tags = _tags(made, track_id)
            if tags is not None:
                record[name] = tags
        if not run_record.write_run_record(store, f"{PICK_KIND}:{key}:{case['day']}", record):
            raise Refused("unstored")
        aside_total += len(aside)
        fell_back += kept
        changed += not reached
    return [f"{LINE}faithful=ok nights={len(cases) - no_pick} no_pick={no_pick} again_ignored={again}",
            f"{LINE}titles={len(every)} unmeasured={unmeasured} percentile={PERCENTILE} cut={cut:.6f}",
            f"{LINE}set_aside={aside_total} changed={changed} fell_back={fell_back}"]


# a world of fakes: for --local-fake and for the tests


def fake_embed(texts: Sequence[str]) -> np.ndarray:
    """Letter counts: a text is near the texts that share its letters."""
    return np.array([[text.lower().count(letter) for letter in string.ascii_lowercase] for text in texts], dtype="float64")


def _fake_words(text: str) -> List[Tuple[str, int, bool]]:
    return [(word, 2000 if word in ("the", "a", "of", "on", "through") else 3000, len(word) < 12)
            for word in re.findall(r"\w+|[^\w\s]", text.casefold())]


def fake_reader() -> Reader:
    return Reader(fake_embed, _fake_words, lambda word: word.rstrip("s"))


def fake_nights() -> List[Dict[str, Any]]:
    """Three invented evenings, four named titles each; adds says how many of the three readers found that title to add something."""
    return [
        {"day": "2026-11-20-g1", "word": "Harbour", "sentence": "Quiet harbour mornings", "posts": ["Boats rested at the pier."],
         "named": ["Quiet Harbour Evenings", "Salt Wind", "Paper Boats", "Second Snow"], "adds": {0: 3, 1: 2}},
        {"day": "2026-11-21-g2", "word": "Kiln", "sentence": "A small fire kept going", "posts": ["The oven stayed warm all night."],
         "named": ["Small Fire Lanterns", "Long Road", "Copper Rain", "Tall Grass"], "adds": {0: 3, 2: 2}},
        {"day": "2026-11-22-g3", "word": "Coin", "sentence": "Counted at noon", "posts": ["They counted the last coins."],
         "named": ["Noon Counting Songs", "River Stones", "Winter Cloth", "Glass Hills"], "adds": {0: 2, 3: 2}},
    ]


def _fake_track(n: int, title: str) -> Dict[str, Any]:
    return {"id": str(n), "title": title, "maker_id": str(100 + n), "seconds": 200, "maker": f"Maker {n}", "licence_url": sorted(catalogue.LICENCES)[0],
            "url": f"https://www.jamendo.com/track/{n}", "loudness": [10] * 120,
            "stream_url": f"https://prod-1.storage.jamendo.com/?trackid={n}&format=mp32&from=Ab%2Bc-d"}


def fake_world(nights: Optional[Sequence[Mapping[str, Any]]] = None, store: Any = None) -> SimpleNamespace:
    """A store with the evenings and their stored choices, a list of titles and a reader: invented, in memory, all consistent.

    A night may also hold: refusals (titles the walk refused), bad_tracks (titles whose track fails the checks), and again (a second look:
    named titles, adds as for the first look but for two readers, and veto: places of those titles that a third reader, who is not
    heard, refused)."""
    from src.state_store import InMemoryStateStore

    nights = list(fake_nights() if nights is None else nights)
    store = InMemoryStateStore() if store is None else store
    reader = fake_reader()
    every = lambda night: [*night["named"], *(night.get("again") or {}).get("named", [])]
    names = sorted({title for night in nights for title in every(night)}, key=title_key)
    rows = []
    for n, name in enumerate(names, 1):
        track = _fake_track(n, name)
        if any(name in night.get("bad_tracks", ()) for night in nights):
            track["licence_url"] = "https://example.invalid/licence"
        rows.append({"title": name, "tracks": [track]})
    vectors = fake_embed(names)
    vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    made = catalogue.Catalogue(rows, vectors.astype("float16"), "fake", "fake")
    ids = {row["title"]: row["tracks"][0]["id"] for row in rows}
    for night in nights:
        day, titles, second = night["day"], every(night), night.get("again") or {}
        first = len(night["named"])
        store.save_run_record(f"music_practice:{day}", {"kind": "music_practice", "run_id": f"music_practice:{day}", "date": day, "word": night["word"],
                                                         "sentence": night["sentence"], "posts": list(night["posts"])})
        answers: Dict[str, List[Dict[str, Any]]] = {}
        adds_of = [0] * len(titles)
        for r, role in enumerate(roles.READERS):
            answers[role] = []
            for n in range(first):
                add = night.get("adds", {}).get(n, 0) > r
                adds_of[n] += add
                answers[role].append({"title_number": n + 1, "night": "tonight", "does": "adds" if add else "names", "quote": None,
                                      "unfit": None, "counts": "adds" if add else None})
        vetoed = {first + n for n in second.get("veto", ())}
        for r, role in enumerate(roles.AGAIN_READERS if second else ()):
            heard = r < 2
            answers[role] = []
            for n in range(len(second["named"])):
                add = heard and second.get("adds", {}).get(n, 0) > r
                adds_of[first + n] += add
                veto = not heard and first + n in vetoed
                answers[role].append({"title_number": first + n + 1, "night": "none" if veto else "tonight" if heard else "unanswered",
                                      "does": "adds" if add else None, "quote": None, "unfit": "side" if veto else None,
                                      "counts": "adds" if add else None})
        order = sorted((n for n in range(len(titles)) if n not in vetoed), key=lambda n: (adds_of[n] < roles.PASSES, -adds_of[n], n))
        best = night.get("pick", order[0] if order else 0)
        ranking = [{"n": n + 1, "score": 0.0, "parts": {"named_place": n + 1, "votes_adds": adds_of[n], "votes_belongs": adds_of[n],
                                                          "refused": int(n in vetoed)}} for n in range(len(titles))]
        replay_id = rbm.replay_id(day, practice=True)
        store.save_run_record(replay_id, {"record_schema": 1, "kind": rbm.PRACTICE_KIND, "run_id": replay_id, "date": day, "reason": "chosen",
                                          "looks": 2 if second else 1, "titles_named": titles, "reader_answers": answers, "ranking": ranking,
                                          "refusals": [{"title": title, "why": "no_stream"} for title in night.get("refusals", ())],
                                          "title": titles[best], "track_id": ids[titles[best]], "clean": True,
                                          "written_at": datetime.now(timezone.utc).isoformat()})
    return SimpleNamespace(store=store, made=made, reader=reader, days=sorted(night["day"] for night in nights))


# the command


def _real_world() -> Tuple[Any, Any, Reader, Callable[[str], bool]]:
    """The store, the list, the reader and the stream check. No client of any paid model is built here."""
    from scripts import choose_music as night
    from scripts.build_music_catalogue import COLLECTION, MODEL, FirestoreStore, ModelFilesError, fastembed_function, model_folder
    from src.sound import jamendo as jamendo_api
    from src.state_store import FirestoreStateStore

    store = rbm.old._store()
    if not isinstance(store, FirestoreStateStore):
        raise Refused("store")
    try:
        embed, revision = fastembed_function()
        reader = night.title_reader(embed, model_folder())
    except ModelFilesError:
        raise Refused("model") from None
    try:
        made = catalogue.load(FirestoreStore(store, COLLECTION), today=datetime.now(night.NEW_YORK).date(), model=MODEL, revision=revision)
    except catalogue.CatalogueError:
        raise Refused("catalogue") from None
    return store, made, reader, jamendo_api.stream_answers


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dates", default=None, help="practice ids, comma separated; else the environment %s" % DATES_ENV)
    parser.add_argument("--local-fake", action="store_true", help="an in-memory store and a fake embedder; refused inside GitHub Actions")
    parser.add_argument("--new-cut", action="store_true", help="allow a cut for days that a stored cut already has (also: %s=true)" % NEW_CUT_ENV)
    args = parser.parse_args(argv)
    actions = os.environ.get("GITHUB_ACTIONS") == "true"
    try:
        if args.local_fake and actions:
            raise Refused("local")
        if not args.local_fake and not actions:
            raise Refused("actions")
        days = parse_dates(args.dates if args.dates is not None else os.environ.get(DATES_ENV, ""))
        if args.local_fake:
            world = fake_world()
            store, made, reader, plays = world.store, world.made, world.reader, (lambda address: True)
        else:
            store, made, reader, plays = _real_world()
        new_cut = args.new_cut or os.environ.get(NEW_CUT_ENV, "").strip().lower() == "true"
        lines = run(store, made, reader, days, plays=plays, new_cut=new_cut)
    except Refused as refused:
        print(LINE + f"refused={refused.code}" + (f" count={refused.count}" if refused.count is not None else "")
              + (f" days={','.join(refused.days)}" if refused.days else ""))
        return 2
    except Exception as error:  # nothing of the error but its class goes to the log
        print(LINE + f"refused=error type={type(error).__name__}")
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
