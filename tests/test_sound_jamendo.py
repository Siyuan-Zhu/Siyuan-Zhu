"""Jamendo helpers and client, with a fake transport: no network."""
import json
import urllib.parse

import pytest

from src.sound import jamendo


def test_loudness_is_120_whole_numbers_from_the_mean_of_eight():
    peaks = [10] * 8 + [20, 30] * 4 + [100] * 944
    waveform = json.dumps({"peaks": peaks})
    values = jamendo.loudness(waveform)
    assert len(values) == 120
    assert values[:3] == [10, 25, 100]
    assert all(type(v) is int and 0 <= v <= 100 for v in values)


@pytest.mark.parametrize("bad", [None, "", "not json", "{}", '{"peaks": [1, 2]}', '{"peaks": ["a"] }', 5])
def test_loudness_refuses_a_waveform_that_is_not_960_peaks(bad):
    assert jamendo.loudness(bad) is None


def test_loudness_clamps_out_of_range_peaks():
    values = jamendo.loudness(json.dumps({"peaks": [500] * 960}))
    assert values == [100] * 120


def test_licence_address_turns_to_https():
    assert jamendo.https_licence("http://creativecommons.org/licenses/by/4.0/") == "https://creativecommons.org/licenses/by/4.0/"
    assert jamendo.https_licence(None) == ""


def test_title_is_unescaped_once():
    assert jamendo.plain_title("Rock \x26amp; Roll \x26quot;Two\x26quot;") == 'Rock \x26 Roll "Two"'
    assert jamendo.plain_title("  Dawn \x26#39;s Dusk ") == "Dawn 's Dusk"

def test_stream_address_holds_no_client_id_and_refuses_a_bad_id():
    assert jamendo.stream_url("123") == "https://prod-1.storage.jamendo.com/?trackid=123\x26format=mp32"
    with pytest.raises(ValueError):
        jamendo.stream_url("12/../3")


SECRET = "sekrit-client-id"


class FakeTransport:
    """Answers from a queue and keeps what was asked."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked = []

    def __call__(self, url, headers, timeout, limit):
        self.asked.append((url, dict(headers), timeout, limit))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeClock:
    def __init__(self):
        self.now = 100.0
        self.slept = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def reply(results, status="success", code=0):
    body = json.dumps({"headers": {"status": status, "code": code, "error_message": SECRET}, "results": results})
    return 200, {"content-type": "application/json"}, body.encode()


def client(*answers):
    clock = FakeClock()
    transport = FakeTransport(*answers)
    made = jamendo.Jamendo(SECRET, transport=transport, clock=clock.clock, sleep=clock.sleep)
    return made, transport, clock


def listed(**over):
    return {
        "id": "7", "name": "Tide \x26amp; Stone", "duration": 200, "artist_id": "9", "artist_name": "A. Maker",
        "license_ccurl": "http://creativecommons.org/licenses/by/4.0/", **over,
    }


def test_list_page_asks_for_instrumental_attribution_tracks_and_returns_plain_records():
    made, transport, _ = client(reply([listed()]))
    tracks, more = made.list_page(2015, 400)
    assert more is False
    assert tracks == [{
        "id": "7", "title": "Tide \x26 Stone", "maker_id": "9", "seconds": 200,
        "licence_url": "https://creativecommons.org/licenses/by/4.0/",
    }]
    url, headers, timeout, limit = transport.asked[0]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert query["vocalinstrumental"] == ["instrumental"] and query["limit"] == ["200"] and query["offset"] == ["400"]
    assert query["datebetween"] == ["2015-01-01_2015-12-31"] and query["client_id"] == [SECRET]
    assert headers["User-Agent"] == "Mozilla/5.0" and 0 < timeout <= 60 and limit > 0


def test_list_page_skips_a_record_without_the_facts_it_needs():
    made, _, _ = client(reply([listed(id="x"), listed(duration=None), listed(name=5), listed(id="8")]))
    tracks, more = made.list_page(2015, 0)
    assert [t["id"] for t in tracks] == ["8"] and more is False


def test_list_page_says_more_follows_only_when_the_page_was_full():
    made, _, _ = client(reply([listed(id=str(n)) for n in range(1, 201)]), reply([listed(id="x")] * 200))
    assert made.list_page(2015, 0)[1] is True
    tracks, more = made.list_page(2015, 200)
    assert tracks == [] and more is True


def test_requests_are_at_least_a_second_apart():
    made, _, clock = client(reply([]), reply([]), reply([]))
    made.list_page(2015, 0)
    assert clock.slept == []
    made.list_page(2015, 200)
    made.list_page(2015, 400)
    assert len(clock.slept) == 2 and all(s >= 1.0 for s in clock.slept)


def test_a_failed_answer_raises_without_the_client_id():
    for answer in (reply([], status="failed", code=5), (500, {}, b"x"), (200, {}, b"not json"), OSError(SECRET), (200, {}, b"x" * 5_000_001)):
        made, _, _ = client(answer)
        with pytest.raises(jamendo.JamendoError) as caught:
            made.list_page(2015, 0)
        assert SECRET not in str(caught.value) and SECRET not in repr(caught.value.__cause__)


def live(**over):
    base = listed(
        shareurl="https://www.jamendo.com/track/7", lyrics="", waveform=json.dumps({"peaks": [50] * 960}),
        musicinfo={"lang": "", "gender": "", "vocalinstrumental": "instrumental", "tags": {"genres": ["ambient"], "instruments": ["piano"], "vartags": []}},
    )
    return {**base, **over}


def test_live_track_returns_the_facts_the_check_needs():
    made, transport, _ = client(reply([live()]))
    track = made.live_track("7")
    assert track["id"] == "7" and track["title"] == "Tide \x26 Stone" and track["maker_id"] == "9" and track["maker"] == "A. Maker"
    assert track["seconds"] == 200 and track["licence_url"].startswith("https://")
    assert track["tags"] == {"ambient", "piano"} and track["lang"] == "" and track["gender"] == "" and track["lyrics"] is False
    assert track["loudness"] == [50] * 120 and track["url"] == "https://www.jamendo.com/track/7"
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(transport.asked[0][0]).query)
    assert query["id"] == ["7"]


def test_live_track_sees_lyrics_and_a_singer():
    made, _, _ = client(reply([live(lyrics="la la", musicinfo={"lang": "en", "gender": "female", "tags": {}})]))
    track = made.live_track("7")
    assert track["lyrics"] is True and track["lang"] == "en" and track["gender"] == "female" and track["tags"] == set()


def test_live_track_is_none_when_the_track_is_gone_and_refuses_a_bad_id():
    made, transport, _ = client(reply([]))
    assert made.live_track("7") is None
    with pytest.raises(ValueError):
        made.live_track("7 8")
    assert len(transport.asked) == 1


def test_stream_check_wants_206_and_audio_mpeg_and_never_sends_the_client_id():
    good = (206, {"content-type": "audio/mpeg"}, b"x")
    made, transport, _ = client(good, (200, {"content-type": "audio/mpeg"}, b"x"), (206, {"content-type": "text/html"}, b"x"), OSError("down"))
    assert made.stream_ok("7") is True
    assert made.stream_ok("7") is False
    assert made.stream_ok("7") is False
    assert made.stream_ok("7") is False
    url, headers, timeout, limit = transport.asked[0]
    assert url == jamendo.stream_url("7") and SECRET not in url and headers["Range"] == "bytes=0-2000" and limit <= 4096


def test_client_id_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("JAMENDO_CLIENT_ID", raising=False)
    with pytest.raises(jamendo.JamendoError):
        jamendo.client_from_environment()
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "  " + SECRET + " ")
    assert isinstance(jamendo.client_from_environment(), jamendo.Jamendo)
    assert SECRET not in repr(jamendo.client_from_environment())


def test_live_track_keeps_what_jamendo_now_says_about_voices():
    made, _, _ = client(reply([live(musicinfo={"lang": "", "gender": "", "vocalinstrumental": "vocal", "tags": {}})]))
    assert made.live_track("7")["vocalinstrumental"] == "vocal"
    made, _, _ = client(reply([live(musicinfo={"lang": "", "gender": "", "tags": {}})]))
    assert made.live_track("7")["vocalinstrumental"] == ""
