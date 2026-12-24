"""One night from its record to the chosen page, and the same night again: the real builder without a browser, the real purse without a provider."""
import copy
from decimal import Decimal
import hashlib
import io
import json
import time
from unittest import mock

from PIL import Image
import pytest

from src.site_publish import composed_build, director_purse as purse, whole_night
from src.site_publish.art_director import night
from src.site_publish.composition import Impossible
from src.sound.listen_page import accepted_nights
from tests.test_composed_build import browser
from tests.test_director_purse import Raw
from tests.test_listen_page import night as recorded, plates  # noqa: F401 (plates is a fixture)
from tests.test_page_art_director import DATA, page
from tests.test_sound_night_guard import real_guard

SEEN = [400, 300, 700, 600]
PLAINLY = {part: "act" if "act" in can else can[0] for part, can in DATA["serves"].items()}

COLOURS = {"ground": "#181614", "ink": "#ebe4e4", "accent": "#f09696", "word": "#ebe4e4"}


def photograph() -> bytes:
    """A plain dark wall, and on it a thing in the page's other colours, which must be seen."""
    image, data = Image.new("RGB", (1200, 800), COLOURS["ground"]), io.BytesIO()
    image.paste(COLOURS["ink"], (420, 380, 520, 480))
    image.paste(COLOURS["accent"], (560, 380, 660, 480))
    image.save(data, "PNG")
    return data.getvalue()


def composed(verb, by, frame, moves, bar):
    asked = page(verb, by, "photograph", frame, moves, bar, "photograph" if by != "light" else "light")
    asked["frame"]["focus"], asked["word"]["on"], asked["serves"] = [500, 500], "the plain wall", PLAINLY
    asked["colours"] = {name: {"is": colour, "of": "the wall"} for name, colour in COLOURS.items()}
    return asked


PAGES = [composed("count", "bar", "window", "nothing", "loudness"), composed("wait", "bar", "small", "nothing", "loudness"), composed("lean in", "place", "paper", "nothing", "line")]
PAGES[1]["word"]["phone"] = PAGES[2]["word"]["phone"] = "foot"   # in these frames a phone has no quiet place wide enough
PAGES[1]["frame"]["focus"] = [500, 900]   # nearer to the middle the bar of its word would lie over the credits


class Honest(Raw):
    """Composes three pages, finds no fault, and takes the first."""

    def __init__(self):
        super().__init__(thoughts=300)
        self.steps = []

    def generate_content(self, **request):
        step, name = self.step.partition(" ")[::2]
        if step == "ideas":
            said = {"must_be_seen": [SEEN], "pages": copy.deepcopy(PAGES), "struck": ""}
        elif step in ("eye", "second"):
            one = next(one for one in DATA["reviewer"] if one["id"] == name)
            said = {**json.loads(f"{{{one['answer']}}}"), "faults": [], "weaker": None}
        else:
            said = {"same": True} if step == "same" else {"page": "A", "why": "Its act is seen at once.", "principle": "act"}
        self.steps.append(self.step)
        self.answers = [json.dumps(said)]
        return super().generate_content(**request)


@pytest.fixture
def run(tmp_path, plates):  # noqa: F811
    record = recorded()
    record["plates"] = {kind: hashlib.sha256((plates / f"{record['date']}{end}.webp").read_bytes()).hexdigest() for kind, end in (("light", ""), ("dark", "-dark"))}
    assert accepted_nights([record], plates)[0]
    kept = {}

    def once(work):
        raw, mine = Honest(), copy.deepcopy(kept)
        date = None
        own = purse.Purse(real_guard(), raw, mine, lambda now: kept.update(json.loads(json.dumps(now))) or True, purse.MONTH_USD, pause=lambda _: None, to_choose=lambda: date.to_choose if date else 0)

        def ask(step, question, pictures):
            raw.step = step
            return own.ask(step, question, pictures)
        plain = {"look": browser(), **{name: mock.Mock(return_value=given) for name, given in (("faults", []), ("changed", []), ("played", []), ("arriving", []), ("kept", []), ("foreign", []), ("icons", {}))}}
        with mock.patch.multiple(composed_build, **plain):
            date = whole_night.director(record, plates, photograph(), "image/png", ask, work, time.monotonic() + 600)
            end = night(date)
        return end, raw.steps, sum(map(Decimal, own.ended()["cost_usd"]))
    return once


def test_a_night_ends_with_a_page_that_was_built_and_the_same_night_again_asks_nothing(run, tmp_path):
    end, steps, cost = run(tmp_path / "work")
    assert (end.by, end.why) == ("director", "settled"), end.record["steps"]
    assert steps[0] == "ideas" and steps[-1] == "choose settle" and 0 < cost <= purse.NIGHT_USD
    (tmp_path / "work/built").rename(tmp_path / "gone")   # another machine: it has the record and the finished pages, and nothing else
    again, asked, paid = run(tmp_path / "work")
    assert again.file == end.file and asked == [] and paid == cost


def test_a_refused_page_hears_no_reason_that_is_none(tmp_path, plates):  # noqa: F811
    """An ink that the page would get put right is no reason, and neither is a place that isn't listed but holds. What is wrong beside them is told."""
    record = recorded()
    record["plates"] = {kind: hashlib.sha256((plates / f"{record['date']}{end}.webp").read_bytes()).hexdigest() for kind, end in (("light", ""), ("dark", "-dark"))}
    date = whole_night.director(record, plates, photograph(), "image/png", mock.Mock(), tmp_path / "work", time.monotonic() + 600)
    date.keep = [(.3, .4, .6, .7)]
    dim = copy.deepcopy(PAGES[0])
    dim["colours"]["ink"]["is"], dim["frame"]["phone"], dim["serves"] = "#3a3a3a", [500, 0], {}
    with pytest.raises(Impossible) as refused:
        date.version(dim)
    assert "thing 1 that must be seen" in str(refused.value) and "serves" in str(refused.value) and "ink" not in str(refused.value)
    unlisted = copy.deepcopy(PAGES[1])
    unlisted["word"]["phone"], unlisted["frame"]["phone"], unlisted["serves"]["icon"] = "a", [500, 450], "act"
    with pytest.raises(Impossible) as refused:
        date.version(unlisted)
    assert "icon can serve" in str(refused.value) and "the list has" not in str(refused.value)
