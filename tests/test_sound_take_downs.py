"""The night's choice refuses all that a take-down tells; the listening page loses only the one thing that it names."""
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
    answer = checks.judge_track(listed, jamendo, set(), set(), withdrawn.checked(store, count_needed=False).marks)
    assert answer == ("withdrawn" if named else None)


@pytest.mark.parametrize("names", ["track", "maker", None])
@pytest.mark.parametrize("changes,refused", CASES)
def test_the_page_loses_only_what_the_take_down_names(names, changes, refused, tmp_path):
    root = make_root(tmp_path)
    store = store_with()
    store.records["withdrawn:2030-02-01"] = kept("music_withdrawn", **changes, **({"names": names} if names else {}))
    # An old record, without names, is of a night and its track: never all of the maker.
    if refused and (changes["track"] in (TRACK, TRACK + "/the-name") if names != "maker" else changes["maker"].strip().casefold() == MAKER.casefold()):
        silent_page(root, store)
    else:
        assert written(root, store)["piece"]["title"] == "The Door Left Open"


def test_the_take_down_of_a_page_of_another_night_silences_no_music(tmp_path):
    root = make_root(tmp_path)
    store = store_with()
    store.records["withdrawn:2030-02-01"] = kept("page_withdrawn", track=TRACK, maker=MAKER)
    assert written(root, store)["piece"]["title"] == "The Door Left Open"
