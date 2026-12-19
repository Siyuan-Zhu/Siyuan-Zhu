"""The live check of one track before it is offered. Fakes only."""
import datetime

import pytest

from src.sound import checks
from src.sound.jamendo import JamendoError

BY4 = "https://creativecommons.org/licenses/by/4.0/"
TODAY = datetime.date(2026, 12, 19)


def live(**changes):
    base = {"id": "7", "title": "Slow Tide", "maker_id": "70", "seconds": 200, "licence_url": BY4, "maker": "A Maker",
            "url": "https://www.jamendo.com/track/7", "tags": {"ambient"}, "lang": "", "gender": "", "lyrics": False,
            "vocalinstrumental": "instrumental",
            "stream_url": "https://prod-1.storage.jamendo.com/?trackid=7&format=mp32&from=mark", "loudness": [10] * 120}
    return {**base, **changes}


class FakeJamendo:
    def __init__(self, track=None, stream=True, error=None):
        self.track, self.stream, self.error, self.asked = track, stream, error, []

    def live_track(self, track_id):
        self.asked.append(("live", track_id))
        if self.error:
            raise self.error
        return self.track

    def stream_ok(self, track_id):
        self.asked.append(("stream", track_id))
        return self.stream


LISTED = {"id": "7", "maker_id": "70", "seconds": 200, "title": "Slow Tide"}


def judge(track=None, *, stream=True, error=None, used_tracks=(), used_makers=()):
    jamendo = FakeJamendo(live() if track is None else track, stream, error)
    return checks.judge_track(LISTED, jamendo, set(used_tracks), set(used_makers)), jamendo


def test_a_good_track_passes_after_every_check_including_the_stream():
    code, jamendo = judge()
    assert code is None and jamendo.asked == [("live", "7"), ("stream", "7")]


@pytest.mark.parametrize("track,code", [
    (None, "gone"),
    (live(licence_url="https://creativecommons.org/licenses/by/1.0/"), "licence"),
    (live(licence_url="https://creativecommons.org/licenses/by-nc/4.0/"), "licence"),
    (live(title="Another Name"), "title_changed"),
    (live(seconds=89), "length"), (live(seconds=901), "length"),
    (live(gender="female"), "may_be_sung"), (live(gender="male"), "may_be_sung"), (live(lang="en"), "may_be_sung"),
    (live(lyrics=True), "may_be_sung"), (live(vocalinstrumental="vocal"), "may_be_sung"),
    (live(vocalinstrumental=""), "may_be_sung"), (live(tags={"ambient", "vocal"}), "may_be_sung"),
    (live(loudness=None), "no_loudness"),
    (live(stream_url=None), "no_stream"),
    (live(maker=""), "not_public"), (live(maker="M" * 121), "not_public"), (live(maker="info@maker.example"), "not_public"),
    (live(title="Slow" + chr(0x200B) + "Tide"), "hidden_text"),
    (live(title="Slow Tide" + chr(0xAD)), "hidden_text"),
    (live(maker="A" + chr(0xE0041) + " Maker"), "hidden_text"),
])
def test_each_refusal_has_its_fixed_code_and_the_stream_is_not_asked(track, code):
    if track is None:
        jamendo = FakeJamendo(None)
        assert checks.judge_track(LISTED, jamendo, set(), set()) == code
    else:
        got, jamendo = judge(track)
        assert got == code
    assert ("stream", "7") not in jamendo.asked


def test_a_title_in_other_case_is_the_same_title():
    assert judge(live(title="slow tide"))[0] is None


def test_the_boundaries_of_length_pass():
    assert judge(live(seconds=90))[0] is None and judge(live(seconds=900))[0] is None


def test_a_gender_that_is_neither_male_nor_female_is_not_a_singer():
    assert judge(live(gender="none"))[0] is None


def test_a_track_used_recently_or_a_maker_used_recently_is_refused():
    assert judge(used_tracks={"7"})[0] == "track_recent"
    assert judge(used_makers={"70"})[0] == "maker_recent"


def test_a_stream_that_does_not_answer_is_refused():
    assert judge(stream=False)[0] == "no_stream"


def test_jamendo_not_answering_is_its_own_code():
    assert judge(error=JamendoError("request failed: URLError"))[0] == "jamendo_unreachable"


def record(day, track="7", maker="70", reason="chosen"):
    return {"date": day, "reason": reason, "track_id": track, "maker_id": maker}


def test_a_track_counts_for_60_nights_and_a_maker_for_14():
    records = [record("2026-10-20", "a", "x"), record("2026-10-19", "b", "y"),
               record("2026-12-05", "c", "z"), record("2026-12-04", "d", "w")]
    tracks, makers = checks.recently_used(records, TODAY)
    assert tracks == {"a", "c", "d"} and makers == {"z"}


def test_only_nights_with_a_published_piece_count_and_today_does_not():
    records = [record("2026-12-18", "a", reason="does_not_carry"), record("2026-12-19", "b"),
               {"date": "2026-12-18", "reason": "chosen"}, record("2026-12-17", "e", "f")]
    assert checks.recently_used(records, TODAY) == ({"e"}, {"f"})


DOLLAR = chr(36)


def test_a_maker_with_a_dollar_sign_is_refused_because_the_public_files_may_not_hold_one():
    code, _ = judge(live(maker="Cash" + DOLLAR + "Money"))
    assert code == "maker_name"


@pytest.mark.parametrize("tag", ["gospel", "klezmer", "sufi"])
def test_a_tag_that_names_the_music_of_one_tradition_and_not_a_voice_does_not_refuse_an_instrumental_track(tag):
    code, _ = judge(live(tags={"ambient", tag}))
    assert code is None
