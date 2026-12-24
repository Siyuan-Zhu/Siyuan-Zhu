"""The art director's whole night in front of the repository's real spend guard, with an invented model and a ledger in memory: what it costs, and what is left of a
night whose machine dies. Nothing is asked or paid."""
from collections import Counter
import copy
from dataclasses import replace
from decimal import Decimal
import io
import json

from PIL import Image
import pytest

from src.site_publish import director_purse as purse
from src.site_publish.art_director import ArtDirector, night
from src.site_publish.composer import Built
from tests.test_page_art_director import PLAIN, Model, build, near, tonight
from tests.test_director_purse import Raw
from tests.test_sound_night_guard import real_guard


def shown(said: bytes) -> bytes:
    """A real picture that carries what an invented eye reads."""
    data = io.BytesIO()
    Image.new("RGB", (1571, 1149), (90, 60, 40)).save(data, "JPEG", comment=said)
    return data.getvalue()


def said(picture: bytes) -> bytes:
    with Image.open(io.BytesIO(picture)) as opened:
        return opened.info["comment"]


def pictured(built: Built) -> Built:
    return Built({name: shown(picture) for name, picture in built.pictures.items()}, built.files)


class Killed(BaseException):
    """The machine is gone; nothing in the program hears of it."""


class Date:
    """One date: its private record, its ledger, and the model that is asked. dies: at which question the machine does."""

    def __init__(self, thoughts=600):
        self.guard, self.kept, self.thoughts, self.steps = real_guard(), {}, thoughts, []

    def run(self, dies=0, limit=None):
        date, model = self, Model(wrong=near("count", "space", "distance", True))

        class Provider(Raw):
            def generate_content(self, **request):
                *pictures, question = request["contents"]
                date.steps.append(date.step)
                if len(date.steps) == dies:
                    raise Killed
                self.answers = [model(date.step, question.removesuffix(purse.AGAIN), [(said(one.inline_data.data), "image/jpeg") for one in pictures])]
                return super().generate_content(**request)

        raw = Provider(thoughts=self.thoughts)
        record = copy.deepcopy(self.kept)
        director = None
        own = purse.Purse(self.guard, raw, record, self.keep, purse.MONTH_USD, pause=lambda _: None, to_choose=lambda: director.to_choose if director else 0)

        def ask(step, question, pictures):
            self.step = step
            return own.ask(step, question, pictures)
        there = tonight()
        there = replace(there, photograph=shown(there.photograph), with_places=tuple(map(shown, there.with_places)))
        director = ArtDirector("2026-12-16", there, [], lambda page: pictured(build(page)), ask, pictured(PLAIN))
        end = night(director)
        self.cost = sum(map(Decimal, own.ended()["cost_usd"]))
        return end

    def keep(self, record):
        self.kept = json.loads(json.dumps(record))
        return True


@pytest.mark.parametrize("thoughts", [300, 1000, 1500])
def test_a_night_stays_inside_its_money_and_chooses_among_what_is_finished(thoughts):
    date = Date(thoughts)
    end = date.run()
    many = len(end.record["finished"])
    assert end.why == "settled" and many >= 1 and date.cost <= purse.NIGHT_USD
    assert date.steps.count("choose settle") == (many > 1) and 1 <= date.steps.count("choose better") <= 2 * many


def test_with_more_money_the_same_night_finishes_three(monkeypatch):
    """What three pages need, by the prices that the guard counts today."""
    monkeypatch.setattr(purse, "NIGHT_USD", Decimal("0.80"))
    date = Date(300)
    end = date.run()
    assert (end.short, len(end.record["finished"])) == (False, 3) and date.cost > Decimal("0.50")


def test_a_night_that_dies_at_any_question_ends_with_the_same_page_and_asks_only_the_lost_one_again():
    """The lost question counts with its highest price. So there may be a little less discussion after it, or no money to ask it again."""
    whole = Date()
    end = whole.run()
    for at in range(1, len(whole.steps) + 1):
        date = Date()
        with pytest.raises(Killed):
            date.run(dies=at)
        again = date.run()
        assert again.file == end.file and date.cost <= purse.NIGHT_USD, at
        twice = [asked for asked, times in Counter(date.kept["asked"]).items() if times > 1]
        assert twice in ([], [date.kept["asked"][at - 1]]), at
