"""One night's questions to the model: how many, until when and for how much money, and no answer paid for twice.

Everything that was asked stands in one private file of the night. A night that is stopped and started again reads the answers from it and goes on from there:
the questions are the same because the night draws its lots from the date (art_director.py). The money that is left is told by the spend guard, which counts by the date.
"""
from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Callable, Sequence

from src.site_publish.composer import Built, Stop
from src.site_publish.composition import Composition, Impossible, Reason

MOST = 80                # questions of a night, those that were lost on the way included. The money ends it long before; this stops a night that goes in a circle
CHOOSING = "choose"      # the step for which money is set aside, in the first word
LONGEST = 90.0           # seconds that a question or a page may take: neither is begun later than this before the end
AGAIN = 20.0             # seconds until a question that a machine dropped is asked once more

Pictures = Sequence[tuple[bytes, str]]


def _read(kept: Path) -> dict[str, Any]:
    """What was asked before. A file that was cut off holds nothing any more; the spend guard still knows what was paid."""
    try:
        night = json.loads(kept.read_text("utf-8"))
        if type(night["asked"]) is list and type(night["answers"]) is dict:
            return night
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        pass
    return {"asked": [], "answers": {}}


def _put(path: Path, text: str) -> None:
    part = path.with_suffix(".part")
    part.write_text(text, "utf-8")
    os.replace(part, path)


def kept_pages(make: Callable[[Composition], Built], folder: Path) -> Callable[[Composition], Built]:
    """make, a builder of pages, that builds none twice: a night that is started again needs no time for what it has. A page that was refused is refused again
    with the same reasons and the same picture, because both are a part of the next question."""
    def made(page: Composition) -> Built:
        place = folder / hashlib.sha256(repr(page).encode()).hexdigest()
        if (whole := place / "files.txt").exists():
            return Built({picture.stem: picture.read_bytes() for picture in sorted(place.glob("*.jpg")) if not picture.stem.startswith("refused-")}, whole.read_text("utf-8"))
        if (no := place / "refused.json").exists():
            raise Impossible(*(Reason(**one) for one in json.loads(no.read_text("utf-8"))), pictures=[one.read_bytes() for one in sorted(place.glob("refused-*.jpg"))])
        try:
            built = make(page)
        except Impossible as fault:
            place.mkdir(parents=True, exist_ok=True)
            for left in place.glob("refused-*.jpg"):   # of a night that was cut off just here
                left.unlink()
            for number, picture in enumerate(fault.pictures, 1):
                (place / f"refused-{number}.jpg").write_bytes(picture)
            _put(no, json.dumps([asdict(one) for one in fault.reasons], ensure_ascii=False))
            raise
        place.mkdir(parents=True, exist_ok=True)
        for name, picture in built.pictures.items():
            (place / f"{name}.jpg").write_bytes(picture)
        _put(whole, built.files)   # written last: a folder without it was cut off
        return built
    return made


class Questions:
    """ask() for the art director. aside says what the choice between finished pages may still cost (ArtDirector.to_choose): nothing else is asked once only that is left. until is the end of the night's time, as time.time() gives it; highest says what a question may cost at most and left what may still be
    spent, both in the same money."""

    def __init__(self, ask: Callable[[str, str, Pictures], str], kept: Path, until: float, highest: Callable[[str, str, Pictures], float], left: Callable[[], float],
                 now: Callable[[], float] = time.time, wait: Callable[[float], None] = time.sleep, aside: Callable[[], float] = lambda: 0.0) -> None:
        self._ask, self._kept, self._until, self._highest, self._left, self._now, self._wait, self._aside = ask, kept, until, highest, left, now, wait, aside
        self._night: dict[str, Any] = _read(kept)

    def __call__(self, step: str, question: str, pictures: Pictures) -> str:
        key = hashlib.sha256(json.dumps([step, question, [[hashlib.sha256(data).hexdigest(), mime] for data, mime in pictures]]).encode()).hexdigest()
        if key in self._night["answers"]:
            return self._night["answers"][key]
        try:
            text = self._once(key, step, question, pictures)
        except Stop:
            raise
        except Exception:   # a machine that is busy for a moment doesn't cost the night its page
            self._wait(AGAIN)
            text = self._once(key, step, question, pictures)
        self._night["answers"][key] = text
        self._keep()
        return text

    def in_time(self, make: Callable[..., Any]) -> Callable[..., Any]:
        """make, a builder of pages, for as long as there is time: pages take more of it than questions."""
        def made(*given: Any) -> Any:
            self._time()
            return make(*given)
        return made

    def _once(self, key: str, step: str, question: str, pictures: Pictures) -> str:
        self._time()
        aside = 0.0 if step.partition(" ")[0] == CHOOSING else self._aside()
        if len(self._night["asked"]) >= MOST or self._highest(step, question, pictures) > self._left() - aside:
            raise Stop("no_money")
        self._night["asked"].append([step, key])   # kept before it is asked: an answer that is lost has still been paid for
        self._keep()
        return self._ask(step, question, pictures)

    def _time(self) -> None:
        if self._now() + LONGEST > self._until:
            raise Stop("no_time")

    def _keep(self) -> None:
        _put(self._kept, json.dumps(self._night, ensure_ascii=False))
