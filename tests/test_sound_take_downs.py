"""One take-down rule for both sides: the night's choice and the listening page's join answer the same for the same records."""
import pytest

from src.sound import checks, withdrawn
from tests import listen_records
from tests.test_listen_handover import DAY, FakeStore, make_root, silent_page, store_with, written
from tests.test_sound_checks import FakeJamendo, live

TRACK = listen_records.night()["piece"]["url"]
MAKER = listen_records.night()["piece"]["maker"]
OTHER = "https://www.jamendo.com/track/10000011"

# The record that a take-down keeps, as changed, and whether it names the piece of the night (this track, or this maker).
CASES = [
    ({"track": TRACK, "maker": "Someone Else"}, True),
    ({"track": TRACK + "/the-name", "maker": "Someone Else"}, True),
    ({"track": OTHER, "maker": MAKER}, True),
    ({"track": OTHER, "maker": "  " + MAKER.upper() + " "}, True),
    ({"track": None, "maker": MAKER.casefold()}, True),
    ({"track": OTHER, "maker": "Someone Else"}, False),
    ({"track": OTHER, "maker": MAKER + "s"}, False),
    ({"track": "not an address", "maker": ""}, False),
    ({"track": None, "maker": None}, False),
]


def kept(kind, **changes):
    """A take-down of an earlier night, in the form that the take-down tool (it is not on this branch) keeps."""
    return {"kind": kind, "date": "2030-02-01", "recording": None, "at": "2030-02-02T09:00:00+00:00", **changes}


@pytest.mark.parametrize("kind", withdrawn.KINDS)
@pytest.mark.parametrize("changes,named", CASES)
def test_the_choice_refuses_what_a_take_down_names_and_nothing_else(kind, changes, named):
    store = FakeStore({"withdrawn:2030-02-01": kept(kind, **changes)})
    track_id = TRACK.rsplit("/", 1)[1]
    jamendo = FakeJamendo(live(id=track_id, maker=MAKER, url=TRACK, stream_url=listen_records.night()["recording"]["address"]))
    listed = {"id": track_id, "maker_id": "70", "seconds": 200, "title": "Slow Tide"}
    answer = checks.judge_track(listed, jamendo, set(), set(), withdrawn.load_marks(store))
    assert answer == ("withdrawn" if named else None)


@pytest.mark.parametrize("kind", withdrawn.KINDS)
@pytest.mark.parametrize("changes,named", CASES)
def test_the_join_gives_the_same_answer_on_the_same_records(kind, changes, named, tmp_path):
    root = make_root(tmp_path)
    store = store_with()
    store.records["withdrawn:2030-02-01"] = kept(kind, **changes)
    if named:
        silent_page(root, store)
    else:
        assert written(root, store)["piece"]["title"] == "The Door Left Open"
