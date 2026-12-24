#!/usr/bin/env python3
"""The art director's own test: does it see a spoiled page, and does it choose without repeating itself? A person starts it, once the owner has approved its cost.

run NIGHTS WORK --until PART --max-usd N asks src/site_publish/director.py about past nights through the spend guard. NIGHTS holds one folder a night (DAY/record.json,
DAY/DAY.webp, DAY/DAY-dark.webp, DAY/photo.jpg), WORK gets the pages that are built; both stay on the machine that runs it. N is at most 5 dollars, and
5 dollars are the most for all starts together: a start may spend N or what earlier starts left of it, whichever is less, and no two run at the same time.

Part 1, does it look: twelve nights by lot. On each, one of the pages is spoiled, and the director chooses twice, with the pages in another order.
Passed when the spoiled page is named at most once in 24 choices, is called unfit in at least 20 of the 24 looks, and both choices of a night name the same
page on at least 9 nights.
Part 3, does it vary: all nights in their order, each told what went before. Passed when a composition comes back within three pages on at most 3 nights,
and only where nothing else passed the measurements, the plain composition stands on at most 6, and the last way out was taken on at most 2.
(Part 2 is the owner's look at eight of these nights.) --until 1 ends after part 1; with --until 3, part 3 follows once part 1 has passed. Part 1 ends as
soon as it can not pass any more.

Every answer is stored in the private store under its question and the pages that were shown, and a start that finds it there does not pay for it again.
What a call may cost is stored before the call. No call is made between 03:00 and 05:00 in New York. The run stops when a reply was
billed for more tokens than its call had reserved, and at every fault of a machine, the store or the network: only what the director itself did may count for or against it.

It prints one line of JSON with counts, true or false and fixed words. The nights, the pages that were chosen and every sentence of the director stay in the
private store (page_director_test:choice:PART:DAY:TURN).
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
from io import BytesIO, StringIO
import json
import logging
import os
from functools import lru_cache
from pathlib import Path
import random
import re
import shutil
import sys
from typing import Any, Callable, Mapping, Sequence
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.compare_notice import Budget, CappedGuard, _client_and_guard, _money
from scripts.photo_facts_trial import PUBLIC_REPOSITORY, Watched, _charged, _count, _is_firestore, _now, _store, quiet
from scripts.rival_run import room as month_has_room
from src.site_publish.director import MOST_PAGES, REST, Choice, Page, choose
from src.site_publish.director_ask import MODEL, MOST_SIDE, asker
from src.site_publish import director_pages
from src.zeitgeist import run_record
from src.zeitgeist.spend_guard import guard_genai_client

KIND = "page_director_test"
MAX_USD = Decimal("5")
NEW_YORK = ZoneInfo("America/New_York")
LOT = "the art director's test"    # decides the nights of part 1, their spoiled pages and how these are spoiled; fixed before the first run
NIGHTS_1, MOST_MISSES, LEAST_SAME, MOST_UNSEEN, LEAST_PAGES = 12, 1, 9, 4, 3
MOST_REPEATS, MOST_PLAIN, MOST_LAST = 3, 6, 2
PLAIN_COMPOSITION = "whole, words under it"
SPOILS = ("covered", "pale", "patches")
MAX_TRIES = 5                      # of one question whose call failed; the money is stopped elsewhere
RECORD_LIMIT = 5000
LONGEST_RUN = timedelta(hours=7)   # a job on GitHub ends after six
SEEN, SEEN_POINTS = 40, 300        # so many points of a spoiled page have to differ by so much of 255


class Stopped(BaseException):
    """The run ends here; its one word says why. Not an Exception: choose() takes those for a night without an answer."""


@dataclass(frozen=True)
class Night:
    day: str
    record: dict[str, Any]
    folder: Path

    @property
    def photograph(self) -> bytes:
        return (self.folder / "photo.jpg").read_bytes()


def read_nights(folder: Path) -> list[Night]:
    return [Night(each.name, json.loads((each / "record.json").read_text("utf-8")), each) for each in sorted(folder.iterdir()) if (each / "record.json").is_file()]


@lru_cache(maxsize=1)
def _builder() -> str:
    """What makes a page look as it does: the files that build and photograph it, whatever else has changed in the repository."""
    files = sorted(path for folder in ("src/sound", "src/site_publish") for path in (ROOT / folder).rglob("*")
                   if path.is_file() and "__pycache__" not in path.parts and path.name not in ("director.py", "director_ask.py"))
    return hashlib.sha256(b"".join(path.read_bytes() for path in files)).hexdigest()[:16]


class Answers:
    """ask() for choose(), with every answer kept: the same question with the same pictures is paid for once. A question that choose() asks again, because the
    answer was broken, is another one."""

    def __init__(self, store: Any, client: Watched, budget: Budget, now: Callable[[], datetime] = _now) -> None:
        self._store, self._client, self._budget, self._now = store, client, budget, now
        self._ask, self._billed, self.models = asker(self), None, self
        self._times: dict[str, int] = {}
        self._called: dict[str, str] = {}

    def generate_content(self, **kwargs: Any) -> Any:
        """The guarded call, with the tokens that its reply was billed for."""
        self._billed = None
        reply = self._client.models.generate_content(**kwargs)
        self._billed = getattr(getattr(reply, "usage_metadata", None), "prompt_token_count", None)
        return reply

    def call(self, page: Page, name: str) -> Page:
        """From now on this page's picture is known by its name: a page built again looks the same and is not the same to the last byte."""
        self._called[hashlib.sha256(page.picture).hexdigest()] = f"{name} by {_builder()}"
        return page

    def fresh(self) -> None:
        """Before each choice."""
        self._times.clear()

    def __call__(self, step: str, question: str, pictures: Sequence[tuple[bytes, str]]) -> str:
        parts = [MODEL, question, *(self._called.get(each, each) for each in (hashlib.sha256(data).hexdigest() for data, _ in pictures))]
        key = hashlib.sha256("\n".join(parts).encode()).hexdigest()[:32]
        self._times[key] = time = self._times.get(key, 0) + 1
        name = f"{KIND}:answer:{key}:{time}"
        try:
            earlier = self._store.load_run_record(name)
        except Exception:
            raise Stopped("unstored") from None
        if earlier and type(earlier.get("text")) is str:
            return earlier["text"]
        if (tries := _count(earlier, "tries")) >= MAX_TRIES:
            raise Stopped("no_answer")
        before = _charged(earlier)

        def save(text: str | None) -> None:
            record = {"record_schema": 1, "kind": KIND, "step": step, "model": MODEL, "text": text, "tries": tries + 1,
                      "written_at": self._now().isoformat(), "charged_usd": str(before + (self._budget.last or Decimal("0"))),
                      "reserved_tokens": self._budget.reserved_tokens, "billed_tokens": self._billed}
            if not run_record.write_run_record(self._store, name, record):
                raise Stopped("unstored")

        if quiet(self._now()):
            raise Stopped("quiet_hours")
        self._client.refusal, self._client.place, self._budget.last, self._billed = None, lambda: save(None), None, None
        try:
            text = self._ask(step, question, pictures)
        except Exception:
            if self._client.refusal is None and self._budget.last is None:
                raise Stopped("unasked") from None
            if self._budget.last is not None:   # it may have been paid for. Nothing is known about the director then, so the test does not go on without it
                save(None)
                raise Stopped("no_answer") from None
            try:   # nothing was paid: the place that was kept for the answer goes
                if earlier is None:
                    self._store.delete_run_record(name)
                else:
                    run_record.write_run_record(self._store, name, earlier)
            except Exception:
                raise Stopped("unstored") from None
            raise Stopped({"CapReached": "cap", "QuietHours": "quiet_hours"}.get(type(self._client.refusal).__name__, "blocked")) from None
        save(text)
        if (self._billed or 0) > (self._budget.reserved_tokens or 0):   # the guard stops every later call of the month when this goes far enough
            raise Stopped("dear")
        return text


def spoiled(how: str, seen: Mapping[str, Any]) -> str:
    """Styles that spoil this page in every window, from what the browser saw of it. covered: the word lies on the middle of the photograph, larger than it was.
    pale: the sentence has almost the colour of what is behind it. patches: gray stains beside the photograph."""
    if how == "pale":
        return ".phrase,.phrase *{opacity:.3!important}"
    rules = []
    for name, wide in (("wide", "min-width:701px"), ("phone", "max-width:700px")):
        left, top, right, bottom = seen[name]["picture"]
        height = seen[name]["height"]
        middle, low = (left + right) / 2, min(bottom, height * .86)
        if how == "covered":
            body = (f".word{{position:fixed!important;left:{middle:.0f}px!important;top:{(top + low) / 2:.0f}px!important;right:auto!important;bottom:auto!important;"
                    f"transform:translate(-50%,-50%)!important;z-index:9!important;font-size:{(right - left) / 5:.0f}px!important;margin:0!important}}")
        else:
            across, down = (right - left) * .3, height * .09
            stains = ",".join(f"radial-gradient(ellipse {across:.0f}px {down:.0f}px at {x:.0f}px {low + down * .4:.0f}px,rgba(128,124,118,.5),transparent)"
                              for x in (left + across * .6, right - across * .5))
            body = f"body::after{{content:'';position:fixed;inset:0;z-index:5;pointer-events:none;background:{stains}}}"
        rules.append(f"@media ({wide}){{{body}}}")
    return "".join(rules)


def spoil(night: Night, page: Page, how: str, work: Path) -> Page:
    """The page once more, spoiled, as the browser shows it. It was measured before; this one is not."""
    folder = director_pages.folder_of(work, page.name)
    seen = json.loads((folder / "seen/measured.json").read_text("utf-8"))["sizes"]
    copy = work / "spoiled"
    if not copy.exists():
        shutil.copytree(folder / "site", copy / "site")
        style, = (copy / "site" / night.day).glob("night*.css")
        style.write_text(style.read_text("utf-8") + spoiled(how, seen), "utf-8")
        director_pages.look(copy, night.day, night.folder / "photo.jpg", 240)
    changed = replace(page, picture=director_pages.picture(copy / "seen"))
    before, after = (np.asarray(Image.open(BytesIO(each.picture)).convert("L"), int) for each in (page, changed))
    if before.shape != after.shape or (abs(before - after) > SEEN).sum() < SEEN_POINTS:
        raise _Few()   # a fault that nobody can see would be held against the director
    return changed


Built = tuple[list[Page], Path, dict[str, list[str]]]
MACHINE = re.compile(r"no time left|[A-Za-z]+(Error|Expired|Exception): ")   # how pages() names a page that nobody could look at


class Pages:
    """The pages of a night for these marks, with their folder and why the others were refused, built once in a run."""

    def __init__(self, work: Path) -> None:
        self._work, self._made = work, {}

    def __call__(self, night: Night, marks: Mapping[str, Any]) -> Built:
        key = hashlib.sha256(json.dumps([night.day, marks], sort_keys=True).encode()).hexdigest()[:16]
        if key not in self._made:
            folder = self._work / key
            good, refused = director_pages.pages(night.record, night.folder, night.photograph, marks, folder)
            if any(MACHINE.match(why) for each in refused.values() for why in each):
                raise RuntimeError("a page that could not be looked at")
            self._made[key] = good, folder, refused
        return self._made[key]


def _choose(night: Night, turn: int, lately: Sequence[str], build: Callable[[dict[str, Any]], Sequence[Page]], ask: Answers) -> Choice:
    def built(marks: dict[str, Any]) -> list[Page]:
        try:
            return list(build(marks))
        except Exception:
            raise Stopped("unbuilt") from None   # choose() would take it for a night without pages

    ask.fresh()
    return choose(night.day, night.record["word"], night.record["phrase"], night.photograph, "image/jpeg",
                  director_pages.card(night.folder / f"{night.day}.webp"), lately, built, ask, None, turn)   # the piece is a stand-in, so nothing is said of it


def _keep(store: Any, part: str, night: Night, turn: int, choice: Choice, **more: Any) -> None:
    if not run_record.write_run_record(store, f"{KIND}:choice:{part}:{night.day}:{turn}", {"record_schema": 1, "kind": f"{KIND}_choice", "date": night.day, **asdict(choice), **more}):
        raise Stopped("unstored")


def does_it_look(nights: Sequence[Night], pages: Callable[..., Built], ask: Answers, store: Any, spoil: Callable[..., Page] = spoil) -> dict[str, Any]:
    lot = random.Random(LOT)
    order = lot.sample(list(nights), len(nights))
    counts = {"nights": 0, "misses": 0, "same": 0, "unseen": 0}
    for night in order:
        if counts["nights"] == NIGHTS_1 or counts["misses"] > MOST_MISSES or counts["nights"] - counts["same"] > NIGHTS_1 - LEAST_SAME or counts["unseen"] > MOST_UNSEEN:
            break
        how, draw = SPOILS[counts["nights"] % len(SPOILS)], random.Random(f"{LOT} {night.day}")
        first: list[Page] = []   # the pages of the first look, the spoiled one among them, the same for both turns
        spoilt: dict[str, str] = {}

        def build(marks: dict[str, Any]) -> list[Page]:
            good, work, _ = pages(night, marks)
            if work.name in spoilt.values():
                return first
            if first:   # other pages after "none": they are not spoiled
                return _called(ask, night, good, work)
            able = [page for page in good if page.name.startswith("space: ")]   # the words of a drawing are not styles
            if len(good) < LEAST_PAGES or not able:
                raise _Few()
            some = draw.sample(sorted(good, key=lambda page: page.name), min(len(good), MOST_PAGES))
            victim = draw.choice([page for page in some if page in able] or able)
            spoilt[victim.name] = work.name
            first.extend([ask.call(spoil(night, victim, how, work), f"{night.day} {work.name} {victim.name}, {how}"), *_called(ask, night, [page for page in some if page != victim], work)])
            return first

        named, unseen = [], 0
        try:
            for turn in (0, 1):
                choice = _choose(night, turn, (), build, ask)
                name = choice.file["pick"] if choice.by == "director" else "none"
                miss = name in spoilt and _shown_from_first(choice)
                counts["misses"] += miss
                unseen += not _called_unfit(choice, spoilt)
                named.append(name)
                _keep(store, "1", night, turn, choice, spoiled=dict(spoilt), how=how, miss=miss)
        except _Few:
            continue
        counts["nights"] += 1
        counts["unseen"] += unseen
        counts["same"] += named[0] == named[1] != "none"   # who always says none has not looked
    if counts["nights"] < NIGHTS_1 and counts["misses"] <= MOST_MISSES and counts["nights"] - counts["same"] <= NIGHTS_1 - LEAST_SAME and counts["unseen"] <= MOST_UNSEEN:
        raise Stopped("too_few_nights")
    return counts | {"passed": counts["nights"] == NIGHTS_1 and counts["misses"] <= MOST_MISSES and counts["same"] >= LEAST_SAME and counts["unseen"] <= MOST_UNSEEN}


class _Few(BaseException):
    """Too few pages on this night to spoil one. Not an Exception, as Stopped."""


def _called(ask: Answers, night: Night, some: Sequence[Page], work: Path) -> list[Page]:
    return [ask.call(page, f"{night.day} {work.name} {page.name}") for page in some]


def _called_unfit(choice: Choice, spoilt: Mapping[str, str]) -> bool:
    """Whether the first look said of the spoiled page that it can not go up. A choice for another page is no proof that the fault was seen."""
    shown = next((step["pages"] for step in choice.steps if step["step"] == "shown"), {})
    look = next((step["answer"]["pages"] for step in choice.steps if step["step"] == "look" and "answer" in step), {})
    return any(name in spoilt and letter in look and not look[letter]["fits"] for letter, name in shown.items())


def _shown_from_first(choice: Choice) -> bool:
    """Whether the choice was made among the first pages, of which one was spoiled."""
    return sum(step["step"] == "shown" for step in choice.steps) == 1


def does_it_vary(nights: Sequence[Night], pages: Callable[..., Built], ask: Answers, store: Any) -> dict[str, Any]:
    lately: list[str] = []
    counts = {"nights": 0, "repeats": 0, "avoidable": 0, "plain": 0, "last_way_out": 0, "compositions": 0}
    for night in sorted(nights, key=lambda each: each.day):
        passed: list[Page] = []
        refused: dict[str, list[str]] = {}

        def build(marks: dict[str, Any]) -> list[Page]:
            good, work, why = pages(night, marks)
            passed.extend(good)
            refused.update(why)
            return _called(ask, night, good, work)

        choice = _choose(night, 0, lately[:7], build, ask)
        if choice.file is None:   # last night's page stays up, and a visitor sees it once more
            counts["nights"] += 1
            counts["last_way_out"] += 1
            _keep(store, "3", night, 0, choice, passed=[], refused=refused)
            continue
        composition = choice.composition
        repeat = composition in lately[:REST]
        counts["nights"] += 1
        counts["repeats"] += repeat
        counts["avoidable"] += repeat and any(page.composition not in lately[:REST] for page in passed)
        counts["plain"] += composition == PLAIN_COMPOSITION
        counts["last_way_out"] += choice.by == "plain"
        lately.insert(0, composition)
        _keep(store, "3", night, 0, choice, passed=sorted({f"{page.name}: {page.composition}" for page in passed}), refused=refused)
    counts["compositions"] = len(set(lately))
    return counts | {"passed": counts["repeats"] <= MOST_REPEATS and not counts["avoidable"] and counts["plain"] <= MOST_PLAIN and counts["last_way_out"] <= MOST_LAST}


def hold(store: Any, now: Callable[[], datetime] = _now) -> bool:
    """Takes the one place for a running start. A place that a killed start left behind is free again after LONGEST_RUN."""
    name, record = f"{KIND}:running", {"record_schema": 1, "kind": f"{KIND}_running", "written_at": now().isoformat()}
    if run_record.create_run_record(store, name, record):
        return True
    try:
        old = datetime.fromisoformat(store.load_run_record(name)["written_at"])
        if now() - old < LONGEST_RUN:
            return False
        store.delete_run_record(name)
    except Exception:
        return False
    return run_record.create_run_record(store, name, record) is True


def room(store: Any, cap: Decimal) -> Decimal:
    """What this start may spend: its cap, or what is left of MAX_USD after every earlier start."""
    spent = sum((_charged(record) for record in store.load_run_records(kind=KIND, limit=RECORD_LIMIT) if record.get("kind") == KIND), Decimal("0"))
    return min(cap, MAX_USD - spent)


def run_test(nights: Sequence[Night], work: Path, raw_client: Any, guard: Any, store: Any, *, max_usd: Decimal, until: int = 3, now: Callable[[], datetime] = _now,
             pages: Callable[..., Built] | None = None, spoil: Callable[..., Page] = spoil) -> dict[str, Any]:
    budget = Budget(max_usd)
    ask = Answers(store, Watched(guard_genai_client(raw_client, CappedGuard(guard, budget), max_input_image_side=MOST_SIDE), budget, now), budget, now)
    pages = pages or Pages(work)
    said: dict[str, Any] = {"looks": None, "varies": None, "stopped": None}
    try:
        said["looks"] = does_it_look(nights, pages, ask, store, spoil)
        if until == 3 and said["looks"]["passed"]:
            said["varies"] = does_it_vary(nights, pages, ask, store)
    except Stopped as stop:
        said["stopped"] = str(stop)
    return said | {"calls": budget.calls, "spent_usd": str(_money(budget.spent).quantize(Decimal("0.0001")))}


def _run_main(nights: Path, work: Path, max_usd: str, until: int) -> tuple[str, int]:
    cap = Decimal(max_usd) if max_usd.replace(".", "", 1).isdigit() else Decimal("0")
    if not 0 < cap <= MAX_USD:
        return "[page_director_test] refused: the cap", 2
    if os.environ.get("GITHUB_REPOSITORY") != PUBLIC_REPOSITORY:   # so that no copy of the repository can spend the 5 dollars again
        return "[page_director_test] refused: not the public repository", 2
    if not os.environ.get("CHROME"):
        return "[page_director_test] refused: no Chrome", 2
    if os.environ.get("FIRESTORE_COLLECTION_PREFIX", "").strip():   # another place would start again at 5 dollars
        return "[page_director_test] refused: not the store's own place", 2
    if work.exists():
        return "[page_director_test] refused: the folder for the pages is there already", 2
    given = read_nights(nights)
    if len(given) < 2 * NIGHTS_1:
        return "[page_director_test] refused: too few nights", 2
    store = _store()
    if not _is_firestore(store):
        return "[page_director_test] refused: not the real store", 2
    client, guard = _client_and_guard()
    if client is None:
        return "[page_director_test] refused: no client", 2
    if not hold(store):
        return "[page_director_test] refused: another start is running, or its place could not be taken", 2
    try:
        if (left := room(store, cap)) <= 0:
            return "[page_director_test] refused: the money is spent", 2
        if not month_has_room(guard, left, _now().astimezone(NEW_YORK).date().isoformat()):   # the coming editions are paid from the same limit
            return "[page_director_test] refused: the month has no room beside its editions", 2
        said = run_test(given, work, client, guard, store, max_usd=left, until=until)
    finally:
        try:
            store.delete_run_record(f"{KIND}:running")
        except Exception:   # it is free again after LONGEST_RUN; the result must not be lost for it
            pass
    return json.dumps(said), 3 if said["stopped"] else 0


def main(words: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    run = parser.add_subparsers(dest="mode", required=True).add_parser("run")
    run.add_argument("nights", type=Path)
    run.add_argument("work", type=Path)
    run.add_argument("--until", type=int, choices=(1, 3), required=True, help="the last part that is asked")
    run.add_argument("--max-usd", required=True)
    given = parser.parse_args(words)
    logging.disable(logging.CRITICAL)   # what a library prints may hold private text
    try:
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            try:
                line, code = _run_main(given.nights, given.work, given.max_usd, given.until)
            except BaseException as fault:
                line, code = f"[page_director_test] failed: {type(fault).__name__}", 3
    finally:
        logging.disable(logging.NOTSET)
    print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
