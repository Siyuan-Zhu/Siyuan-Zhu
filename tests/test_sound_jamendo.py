"""Jamendo helpers and client, with a fake transport: no network."""
import json
import re
from pathlib import Path
import urllib.parse

import pytest

from src.sound import checks, jamendo


def test_loudness_is_120_whole_numbers_from_the_mean_of_eight():
    peaks = [10] * 8 + [20, 30] * 4 + [100] * 944
    waveform = json.dumps({"peaks": peaks})
    values = jamendo.loudness(waveform)
    assert len(values) == 120
    assert values[:3] == [10, 25, 100]
    assert all(type(v) is int and 0 <= v <= 100 for v in values)


@pytest.mark.parametrize("bad", [None, "", "not json", "{}", '{"peaks": [1, 2]}', '{"peaks": ["a"] }', 5,
                                 json.dumps({"peaks": [float("nan")] * 960}), '{"peaks": [' + ",".join(["1e999"] * 960) + "]}",
                                 '{"peaks": [' + ",".join(["9" * 400] * 960) + "]}", "[" * 100_000])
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


def test_list_page_asks_for_instrumental_attribution_tracks():
    made, transport, _ = client(reply([listed()]))
    tracks, more = made.list_page(2015, 400)
    assert more is False
    basic = {"id": "7", "title": "Tide \x26 Stone", "maker_id": "9", "seconds": 200,
             "licence_url": "https://creativecommons.org/licenses/by/4.0/", "maker": "A. Maker", "url": "https://www.jamendo.com/track/7"}
    assert len(tracks) == 1 and basic.items() <= tracks[0].items()
    url, headers, timeout, limit = transport.asked[0]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert query["vocalinstrumental"] == ["instrumental"] and query["limit"] == ["200"] and query["offset"] == ["400"]
    assert query["datebetween"] == ["2015-01-01_2015-12-31"] and query["client_id"] == [SECRET]
    assert query["include"] == ["musicinfo lyrics"] and query["audioformat"] == ["mp32"]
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


# An answer with every field and every form that Jamendo gave on 19 December 2026. The names, numbers and marks are invented.
REAL_FORM = (Path(__file__).parent / "fixtures" / "jamendo_track_answer.json").read_text(encoding="utf-8")


def as_jamendo(url, headers, timeout, limit):
    """Answers as the service does: a request that names no format gets the address of the smaller file (mp31)."""
    if "Range" in headers:
        return 206, {"content-type": "audio/mpeg"}, b"x" * 2001
    kind = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("audioformat", ["mp31"])[0]
    return 200, {"content-type": "application/json"}, REAL_FORM.replace("format=mp32", f"format={kind}").encode()


def test_a_track_in_the_form_that_jamendo_really_gives_passes_the_whole_rule():
    made = jamendo.Jamendo(SECRET, transport=as_jamendo, sleep=lambda seconds: None)
    track = made.live_track("1000007")
    assert track["stream_url"] and "format=mp32" in track["stream_url"]
    assert checks.judge_track({"id": "1000007", "title": "Tide \x26 Stone", "maker_id": "1000009"}, made, set(), set()) is None
    piece, recording = checks.public_files("2030-02-03", "Harbour", track)
    assert piece["maker"] == "A. Maker" and recording["stream_url"] == track["stream_url"] and len(recording["loudness"]) == 120


def test_live_track_sees_lyrics_and_a_singer():
    made, _, _ = client(reply([live(lyrics="la la", musicinfo={"lang": "en", "gender": "female", "tags": {}})]))
    track = made.live_track("7")
    assert track["lyrics"] is True and track["lang"] == "en" and track["gender"] == "female" and track["tags"] == set()


def test_live_track_keeps_what_the_source_says_about_the_sound_as_separate_facts():
    info = {"lang": "", "gender": "", "vocalinstrumental": "instrumental", "speed": "low", "acousticelectric": "acoustic",
            "tags": {"genres": ["ambient"], "instruments": ["piano", "cello"], "vartags": ["calm", "slow"]}}
    made, _, _ = client(reply([live(musicinfo=info)]))
    assert made.live_track("7")["facts"] == {"speed": "low", "acoustic": "acoustic", "genres": ["ambient"],
                                              "instruments": ["piano", "cello"], "moods": ["calm", "slow"]}


def test_live_track_facts_are_empty_when_the_source_gives_none():
    made, _, _ = client(reply([live(musicinfo={"tags": "odd"})]))
    assert made.live_track("7")["facts"] == {"speed": "", "acoustic": "", "genres": [], "instruments": [], "moods": []}


def test_live_track_is_none_when_the_track_is_gone_and_refuses_a_bad_id():
    made, transport, _ = client(reply([]))
    assert made.live_track("7") is None
    with pytest.raises(ValueError):
        made.live_track("7 8")
    assert len(transport.asked) == 1


ADDRESS = "https://prod-1.storage.jamendo.com/?trackid=7\x26format=mp32\x26from=Ab%2Bc_d-e.f~g"


def test_stream_check_wants_206_and_audio_mpeg_probes_the_address_jamendo_gave_and_never_sends_the_client_id():
    good = (206, {"content-type": "audio/mpeg"}, b"x")
    made, transport, _ = client(reply([live(audio=ADDRESS)]), good, (200, {"content-type": "audio/mpeg"}, b"x"),
                                (206, {"content-type": "text/html"}, b"x"), OSError("down"))
    made.live_track("7")
    assert made.stream_ok("7") is True
    assert made.stream_ok("7") is False
    assert made.stream_ok("7") is False
    assert made.stream_ok("7") is False
    url, headers, timeout, limit = transport.asked[1]
    assert url == ADDRESS and SECRET not in url and headers["Range"] == "bytes=0-2000" and limit <= 4096


def test_a_listed_track_in_the_form_that_jamendo_really_gives_holds_all_that_its_page_needs():
    made = jamendo.Jamendo(SECRET, transport=as_jamendo, sleep=lambda seconds: None)
    (track,), _ = made.list_page(2020, 0)
    assert track == made.live_track("1000007")
    piece, recording = checks.public_files("2030-02-03", "Harbour", track)
    assert piece["maker"] == "A. Maker" and recording["stream_url"] == track["stream_url"] and len(recording["loudness"]) == 120


def test_an_address_of_the_list_is_probed_with_one_short_request_and_trouble_is_a_no():
    good = (206, {"content-type": "audio/mpeg; x"}, b"x")
    transport = FakeTransport(good, (404, {"content-type": "audio/mpeg"}, b""), (206, {"content-type": "text/html"}, b"x"), OSError("down"))
    assert [jamendo.stream_answers(ADDRESS, transport=transport) for _ in range(4)] == [True, False, False, False]
    url, headers, timeout, limit = transport.asked[0]
    assert url == ADDRESS and headers["Range"] == "bytes=0-2000" and timeout <= 10 and limit <= 4096


def ranges(recording, kind="audio/mpeg"):
    """A source that gives a recording in ranges, as a music host does."""
    def answer(url, headers, timeout, limit):
        answer.asked.append(headers["Range"])
        first, last = map(int, headers["Range"].removeprefix("bytes=").split("-"))
        return 206, {"content-type": kind, "content-range": f"bytes {first}-{min(last, len(recording) - 1)}/{len(recording)}"}, recording[first:last + 1]
    answer.asked = []
    return answer


RECORDING = bytes(range(256)) * 4096   # a megabyte


def test_a_recording_is_known_by_its_length_and_three_short_pieces_and_never_fetched_whole():
    source, waits = ranges(RECORDING), []
    known = jamendo.recording_print(ADDRESS, transport=source, sleep=waits.append)
    assert known["bytes"] == len(RECORDING) and re.fullmatch("[0-9a-f]{64}", known["sha256"])
    assert source.asked == ["bytes=0-65535", "bytes=491520-557055", "bytes=983040-1048575"] and waits == [jamendo.GAP_SECONDS] * 3
    assert jamendo.recording_print(ADDRESS, transport=ranges(RECORDING), sleep=waits.append) == known


@pytest.mark.parametrize("other", [RECORDING[:-256], RECORDING + b"x", b"\1" + RECORDING[1:], RECORDING[:524288] + b"?" + RECORDING[524289:], RECORDING[:-1] + b"\0"],
                         ids=["shorter", "longer", "another start", "another middle", "another end"])
def test_another_recording_has_another_print(other):
    first, second = (jamendo.recording_print(ADDRESS, transport=ranges(each), sleep=lambda seconds: None) for each in (RECORDING, other))
    assert first != second and None not in (first, second)


@pytest.mark.parametrize("source", [
    lambda *_: (200, {"content-type": "audio/mpeg"}, RECORDING[:65536]), lambda *_: (206, {"content-type": "audio/mpeg"}, RECORDING[:65536]), ranges(RECORDING, "text/html"),
    ranges(RECORDING[:9000]), lambda *_: (206, {"content-type": "audio/mpeg", "content-range": "bytes 0-65535/1048576"}, RECORDING[:65536]), lambda *_: 1 / 0],
    ids=["whole", "no length", "no music", "too short", "always the start", "down"])
def test_a_source_that_does_not_answer_in_ranges_gives_no_print(source):
    assert jamendo.recording_print(ADDRESS, transport=source, sleep=lambda seconds: None) is None


def test_a_stream_nobody_gave_an_address_for_is_not_probed():
    made, transport, _ = client()
    assert made.stream_ok("7") is False and transport.asked == []


def test_live_track_keeps_the_stream_address_exactly_as_given_or_none():
    made, _, _ = client(reply([live(audio=ADDRESS)]), reply([live(audio="http://prod-1.storage.jamendo.com/?trackid=7\x26format=mp32")]),
                        reply([live()]))
    assert made.live_track("7")["stream_url"] == ADDRESS
    assert made.live_track("7")["stream_url"] is None
    assert made.stream_ok("7") is False
    assert made.live_track("7")["stream_url"] is None


HOST = "https://prod-1.storage.jamendo.com/"


@pytest.mark.parametrize("address", [
    "http://prod-1.storage.jamendo.com/?trackid=7\x26format=mp32",
    "https://prod-2.storage.jamendo.com/?trackid=7\x26format=mp32",
    "https://user@prod-1.storage.jamendo.com/?trackid=7\x26format=mp32",
    "https://prod-1.storage.jamendo.com:8443/?trackid=7\x26format=mp32",
    "https://prod-1.storage.jamendo.com/a?trackid=7\x26format=mp32",
    "https://prod-1.storage.jamendo.com?trackid=7\x26format=mp32",
    HOST + "?trackid=7\x26format=mp32\x26x=1",
    HOST + "?trackid=7",
    HOST + "?format=mp32",
    HOST + "?trackid=7\x26format=mp31",
    HOST + "?trackid=8\x26format=mp32",
    HOST + "?trackid=7\x26trackid=7\x26format=mp32",
    HOST + "?trackid=7\x26format=mp32\x26from=a\x26from=b",
    HOST + "?trackid=7\x26format=mp32\x26from=",
    HOST + "?trackid=7\x26format=mp32\x26from=" + "a" * 201,
    HOST + "?trackid=7\x26format=mp32\x26from=a b",
    HOST + "?trackid=7\x26format=mp32\x26from=a/b",
    HOST + "?trackid=7\x26format=mp32\x26from=a\n",
    HOST + "?trackid=7\x26format=mp32#frag",
    HOST + "?trackid=7\x26format=mp32\x26",
    HOST + "?trackid=7\x26format=mp32\x26from=" + SECRET,
    HOST + "?trackid=7\x26format=mp32\x26from=" + SECRET.replace("-", "%2D"),
    HOST + "?trackid=7\x26format=mp32\x26from=%73ekrit-client-id",
    HOST + "?trackid=7\x26format=mp32\x26from=%2573ekrit-client-id",
    None, 7, "",
])
def test_a_stream_address_outside_the_accepted_shape_is_refused(address):
    assert jamendo.checked_stream(address, "7", SECRET) is None


def test_the_longest_accepted_mark_is_200_characters():
    address = HOST + "?trackid=7\x26format=mp32\x26from=" + "a" * 200
    assert jamendo.checked_stream(address, "7", SECRET) == address
    assert jamendo.checked_stream(HOST + "?trackid=7\x26format=mp32", "7", SECRET) == HOST + "?trackid=7\x26format=mp32"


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


@pytest.mark.parametrize("address", [
    "HTTPS://prod-1.storage.jamendo.com/?trackid=7\x26format=mp32",
    "https://prod-1.storage.jamendo.com/?format=mp32\x26trackid=7",
    "https://prod-1.storage.jamendo.com/?trackid=7\x26from=ab\x26format=mp32",
    "https://prod-1.storage.jamendo.com/?trackid=7\x26format=mp32\x26from=ab#",
])
def test_the_stream_address_follows_the_listening_page_s_order_and_lower_case_scheme(address):
    assert jamendo.checked_stream(address, "7", SECRET) is None


def test_the_stream_rule_is_the_listening_page_s_rule_for_every_address_in_the_table():
    from src.sound.edition import audio

    piece = {"source": "Jamendo", "url": "https://www.jamendo.com/track/7"}
    for address in [HOST + "?trackid=7\x26format=mp32", HOST + "?trackid=7\x26format=mp32\x26from=Ab%2Bc-d",
                    HOST + "?trackid=8\x26format=mp32", HOST + "?format=mp32\x26trackid=7"]:
        try:
            audio({"address": address}, piece)
            accepted = True
        except ValueError:
            accepted = False
        assert (jamendo.checked_stream(address, "7", SECRET) == address) == accepted


def test_a_track_id_of_more_than_twelve_digits_is_refused():
    assert jamendo.checked_stream(HOST + "?trackid=1234567890123\x26format=mp32", "1234567890123", SECRET) is None
    assert jamendo.checked_stream(HOST + "?trackid=123456789012\x26format=mp32", "123456789012", SECRET) is not None
