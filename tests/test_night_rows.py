"""Why a part of the night in Google stopped, told in the public log of GitHub's page job. Stand-ins only: no network, no store."""
from datetime import datetime, timedelta, timezone
import hashlib
import inspect
import json
import re
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from scripts import cloud_parts, night_rows, night_turn
from scripts.night_rows import Result, Row, Why, lines
from src.sound import withdrawn
from src.state_store import InMemoryStateStore
from src.zeitgeist import run_record

ROOT = Path(__file__).resolve().parents[1]
DAY, NOW = "2030-01-02", datetime(2030, 1, 2, 9, 25, tzinfo=timezone.utc).timestamp()
PARTS = ("music", "page", "link")
SECRET = "AIzaSy-a-key /hidden-4711 Slow Snow Traceback: OSError('10.0.0.1')"


def row(store, part, result=None, why=None, began=NOW - 600, ended=NOW - 360):
    times = iter((began, ended))
    one = Row(store, DAY, part, "c0ffee", "zeitgeist-x-1", clock=lambda: next(times))
    one.begin()
    if result:
        one.end(result, why)
    else:
        one.wait()
    return store


def sign(store, part, ago):
    store.save_run_record(f"night_parts:{DAY}", {"run_id": f"night_parts:{DAY}", "part": part, "at": NOW - ago})
    return store


def read(store):
    return lines(store, DAY, PARTS, NOW)


def test_a_night_without_a_stop_gives_a_line_for_each_part():
    store = InMemoryStateStore()
    for part in PARTS:
        row(store, part, Result.DONE)
    assert read(store) == ["music: done, 4 min", "page: done, 4 min", "link: done, 4 min"]


@pytest.mark.parametrize("result, why, said", [
    (Result.FAILED, Why.UPLOAD, "page: failed, the page's checks and upload, 4 min"),
    (Result.OUT_OF_TIME, Why.UPLOAD, "page: out of time, the page's checks and upload, 4 min"),
    (Result.REFUSED, None, "page: refused before its first step, 4 min"),
    (Result.OFF, None, "page: switched off, 4 min"),
    (Result.LOST, None, "page: stopped, the night was GitHub's or no sign of life got through, 4 min"),
])
def test_a_stop_says_which_and_why(result, why, said):
    assert read(row(InMemoryStateStore(), "page", result, why))[1] == said


def test_a_part_that_works_one_that_broke_off_and_one_that_never_came():
    store = row(row(InMemoryStateStore(), "music", Result.DONE), "page")
    assert read(sign(store, "page", 60))[1:] == ["page: at work", "link: not yet"]
    assert read(sign(store, "page", night_turn.DEAD))[1:] == ["page: broke off", "link: never got to its first step"]
    assert read(sign(row(store, "link"), "link", 60))[1:] == ["page: broke off", "link: at work"]   # its last word was lost, or the machine was


def test_while_the_first_part_is_on_its_way_nothing_reads_as_broken():
    assert read(sign(InMemoryStateStore(), "edition", 120)) == [f"{part}: not yet" for part in PARTS]   # the edition signs for the music's container


@pytest.mark.parametrize("damage", [{"began": -1e308, "ended": 1e308}, {"ended": 10 ** 400}, {"began": -10 ** 400}])
def test_a_damaged_number_costs_no_other_line(damage):
    store = InMemoryStateStore()
    for part in PARTS:
        row(store, part, Result.DONE)
    store.save_run_record(f"night_part:{DAY}:music", store.load_run_record(f"night_part:{DAY}:music") | damage)
    assert read(store) == ["music: done", "page: done, 4 min", "link: done, 4 min"]
    store.save_run_record(f"night_parts:{DAY}", {"part": "page", "at": 10 ** 400})
    assert read(store)[1:] == ["page: done, 4 min", "link: done, 4 min"]


def test_a_night_with_nothing_written_down_says_so():
    assert read(InMemoryStateStore()) == [f"{part}: never got to its first step" for part in PARTS]


ODD = [SECRET, None, 7, -1, 1e300, float("nan"), float("inf"), True, [SECRET], {"a": SECRET}, "DONE ", "done", "", "x" * 100_000, "Publish the night", "__class__"]


@pytest.mark.parametrize("field", ["part", "date", "run_id", "result", "why", "began", "ended", "commit", "start", "kind", "more"])
def test_nothing_that_stands_in_a_row_is_ever_printed_itself(field, capsys):
    ours = {one.value for one in (*Result, *Why)} | {"broke off", "never got to its first step", "not yet"}
    for odd in ODD:
        store = sign(row(InMemoryStateStore(), "page", Result.FAILED, Why.LINK), "music", 60)
        store.save_run_record(f"night_part:{DAY}:page", store.load_run_record(f"night_part:{DAY}:page") | {field: odd})
        said = read(store)
        assert [line.split(": ")[0] for line in said] == list(PARTS)
        left = said[1].removeprefix("page: ")
        for word in sorted(ours, key=len, reverse=True):
            left = left.replace(word, "")
        assert left.replace("min", "").strip(" ,0123456789") == "" and len(said[1]) < 120, (field, str(odd)[:40], said[1])
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("whole", [SECRET, None, [], 7, {}, {"result": None}])
def test_a_row_of_another_form_is_something_else(whole):
    store = InMemoryStateStore()
    store.load_run_record = lambda name: whole
    assert all(line.split(": ")[1] in ("something else", "never got to its first step") for line in read(store))


@pytest.mark.parametrize("began, ended, said", [(1, 29, "0 min"), (0, 36_000, "600 min"), (0, 36_031, None), (60, 0, None), ("0", 60, None), (0, True, None)])
def test_minutes_are_whole_and_within_a_night(began, ended, said):
    store = row(InMemoryStateStore(), "page", Result.DONE)
    store.save_run_record(f"night_part:{DAY}:page", store.load_run_record(f"night_part:{DAY}:page") | {"began": began, "ended": ended})
    assert read(store)[1] == "page: done" + (f", {said}" if said else "")


def test_only_words_of_our_own_can_be_written():
    one = Row(InMemoryStateStore(), DAY, "page", "c0ffee", "x")
    for wrong in ("failed", SECRET, OSError(SECRET), 3):
        with pytest.raises(TypeError):
            one.end(wrong)
        with pytest.raises(TypeError):
            one.end(Result.FAILED, wrong)
    with pytest.raises(ValueError):
        Row(InMemoryStateStore(), DAY, SECRET, "c0ffee", "x")


def test_a_row_holds_its_own_name_and_the_music_still_reads_the_take_downs():
    """A record without a name of its own is taken for a take-down that nobody can read, and then there is no music."""
    store = InMemoryStateStore()
    for part in night_rows.PARTS:
        row(store, part, Result.FAILED, Why.OTHER)
    kept = store.load_run_records(kind="night_part")
    assert sorted(one["run_id"] for one in kept) == sorted(f"night_part:{DAY}:{part}" for part in night_rows.PARTS)
    assert {one["start"] for one in kept} == {"zeitgeist-x-1"}
    assert withdrawn.first_count(store) is not None
    assert not withdrawn.checked(store).unread
    store.save_run_record(f"night_part:{DAY}:page", {name: value for name, value in kept[0].items() if name != "run_id"})
    assert withdrawn.checked(store).unread


def test_old_rows_are_cleared_away_with_the_other_records():
    store, later = row(InMemoryStateStore(), "page", Result.DONE), datetime.now(timezone.utc) + timedelta(days=181)
    assert run_record.prune_run_records(store, now_utc=later) == 1 and read(store)[1] == "page: never got to its first step"


@pytest.mark.parametrize("store", ["refuses", "hangs"])
def test_a_store_that_does_not_answer_holds_nothing_up(store, monkeypatch, capsys):
    monkeypatch.setattr(night_rows, "PATIENCE", .2)
    silent = InMemoryStateStore()

    def never(*words):
        if store == "hangs":
            time.sleep(5)
        raise OSError(SECRET)
    silent.save_run_record = silent.load_run_record = never
    began = time.monotonic()
    row(silent, "page", Result.DONE)
    night_rows.show(silent, DAY, NOW)
    assert time.monotonic() - began < 2
    assert capsys.readouterr() == ("[night_rows] nobody could be asked\n", "")


class Gone(BaseException):
    pass


def test_a_thread_that_dies_prints_no_word_of_the_fault(monkeypatch, capsys):
    monkeypatch.setattr(night_rows, "PATIENCE", 2)
    store = InMemoryStateStore()

    def never(*words):
        raise Gone(SECRET)
    store.save_run_record = store.load_run_record = never
    row(store, "page", Result.DONE)
    began = time.monotonic()
    night_rows.show(store, DAY, NOW)
    assert time.monotonic() - began < 1 and capsys.readouterr() == ("[night_rows] nobody could be asked\n", "")


# --- the parts write


NIGHT = datetime(2030, 1, 2, 8, 57, 1, tzinfo=timezone.utc)
SWITCHES = {"SITE_PUBLISH": "on", "SITE_FRONT": "on", "LISTENING_LINK": "on", "SITE_KEPT_BUCKET": "gs://b"}
START = {"TARGET_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu", "PATH": "/bin", "HOME": "/h", "CLOUD_RUN_JOB": "zeitgeist-x", "CLOUD_RUN_EXECUTION": "zeitgeist-x-1",
         "ENGINE_GITHUB_TOKEN": "a-github-token", "SWITCHES_BUCKET": "a-bucket"}


def night(name, *, how=None, lost=False, taken=False, switches=SWITCHES, store=None, starts=lambda root: True):
    """One part as Google runs it, with the real sign of life and steps that only say how they end. Gives the store and the line that the log shows."""
    store = store or InMemoryStateStore()
    if taken:
        store.save_run_record(f"night_taken:{DAY}", {"run_id": f"night_taken:{DAY}"})
    turn = night_turn.Google(store, DAY, name, nap=lambda seconds: None)

    def run(script, given, seconds, lost=None):
        if gone:
            turn.stopped.set()
        return next((end for words, end in (how or {}).items() if words in script), "success")
    gone = lost
    code = cloud_parts.main([name], START, run=run, now=NIGHT, switches=lambda bucket, now: switches, keys=lambda wanted: dict.fromkeys(wanted, SECRET), turn_of=lambda *_: turn, starts=starts)
    return code, next(line for line in lines(store, DAY, night_rows.PARTS, time.time()) if line.startswith(name)).removesuffix(", 0 min"), store


@pytest.mark.parametrize("name, given, code, said", [
    ("music", {}, 0, "music: done"),
    ("music", {"starts": lambda root: False}, 0, "music: switched off"),
    ("music", {"how": {"night_music.py due": "failure"}}, 1, "music: failed, the choice of the song"),
    ("page", {"how": {"--inputs": "failure"}}, 1, "page: failed, the page's checks and upload"),
    ("page", {"how": {"--inputs": "cancelled", "--after-stop": "failure"}}, 1, "page: failed, the page's checks and upload"),
    ("page", {"how": {"doctor": "failure"}}, 1, "page: failed, getting ready"),
    ("link", {"how": {"check_runtime": "failure"}}, 1, "link: failed, getting ready"),
    ("page", {"lost": True}, 1, "page: stopped, the night was GitHub's or no sign of life got through"),
    ("page", {"taken": True}, 0, "page: never got to its first step"),
])
def test_each_part_writes_how_it_ended(name, given, code, said):
    assert night(name, **given)[:2] == (code, said)


def test_a_part_that_refuses_a_file_it_does_not_know_says_so(monkeypatch, tmp_path):
    part = cloud_parts.PARTS["page"]
    text = (ROOT / part.file).read_text("utf-8").replace("    timeout-minutes: 180\n", "    timeout-minutes: 180\n    something: new\n")
    (tmp_path / "file.yml").write_text(text)
    monkeypatch.setitem(cloud_parts.PARTS, "page", part._replace(file=tmp_path / "file.yml"))
    assert night("page")[:2] == (2, "page: refused before its first step")


@pytest.mark.parametrize("new, code", [("", 0), ("    something: new\n", 2)], ids=["done", "refused"])
def test_the_page_sent_by_day_leaves_the_nights_row_alone(monkeypatch, tmp_path, new, code):
    store, by_day = row(InMemoryStateStore(), "page", Result.FAILED, Why.UPLOAD), tmp_path / "by_day.json"
    kept = store.load_run_records()
    by_day.write_text(json.dumps({"date": DAY, "action": "tonight", "night": "2030-01-01"}))
    part = cloud_parts.PARTS["page"]
    (tmp_path / "file.yml").write_text((ROOT / part.file).read_text("utf-8").replace("    timeout-minutes: 180\n", "    timeout-minutes: 180\n" + new))
    monkeypatch.setattr(cloud_parts, "BY_DAY", by_day)
    monkeypatch.setitem(cloud_parts.PARTS, "page", part._replace(file=tmp_path / "file.yml"))
    assert cloud_parts.main(["page"], START, run=lambda *words, **more: "success", now=NIGHT.replace(hour=18), switches=lambda bucket, now: SWITCHES,
                            keys=lambda wanted: dict.fromkeys(wanted, "k"), turn_of=lambda *_: night_turn.Google(store, DAY, "page")) == code
    assert store.load_run_records() == kept


def test_a_store_that_takes_no_row_changes_nothing_in_the_part():
    class NoRows(InMemoryStateStore):
        def save_run_record(self, name, record):
            if name.startswith("night_part:"):
                raise OSError(SECRET)
            super().save_run_record(name, record)
    assert night("page", store=NoRows())[0] == 0


def test_a_store_that_goes_silent_at_the_end_does_not_turn_a_finished_part_into_a_lost_one(monkeypatch):
    """The last sign is nearly too old when the part ends, and the row's own waiting carries it over the limit."""
    monkeypatch.setattr(night_rows, "PATIENCE", 1)
    now = [1_000_000.0]
    store = InMemoryStateStore()
    turn = night_turn.Google(store, DAY, "page", lambda: now[0], lambda seconds: None)
    turn.keep_on = lambda: None

    def hangs(name, record):
        now[0] += 5
        time.sleep(3)

    def run(script, given, seconds, lost=None):
        until = time.monotonic() + 10
        while store.load_run_record(f"night_part:{DAY}:page") is None and time.monotonic() < until:   # the first row is on its way in a thread
            time.sleep(.001)
        now[0] += 299
        store.save_run_record = hangs
        return "success"
    assert cloud_parts.main(["page"], START, run=run, now=NIGHT, switches=lambda bucket, now: SWITCHES, keys=lambda wanted: dict.fromkeys(wanted, "k"), turn_of=lambda *_: turn) == 0


@pytest.mark.parametrize("fault", ["the store's name", "no thread"])
def test_a_refusal_stays_a_refusal_when_nobody_can_be_told(monkeypatch, tmp_path, fault):
    (tmp_path / "file.yml").write_text("name: x\nnew: y\njobs:\n")
    monkeypatch.setitem(cloud_parts.PARTS, "page", cloud_parts.PARTS["page"]._replace(file=tmp_path / "file.yml"))

    def refuses(*words, **more):
        raise RuntimeError(SECRET)
    if fault == "no thread":
        monkeypatch.setattr(night_rows.threading, "Thread", lambda **more: SimpleNamespace(start=refuses))
        assert night("page")[0] == 2
    else:
        assert cloud_parts.main(["page"], START, now=NIGHT, switches=lambda bucket, now: SWITCHES, turn_of=refuses) == 2


def test_every_step_that_runs_there_has_its_word():
    """A new step says "something else" until somebody gives it a word here."""
    for name, part in cloud_parts.PARTS.items():
        text = (ROOT / part.file).read_text("utf-8")
        if cloud_parts.in_file(text, part.job):
            assert {step.get("name") for step in cloud_parts.steps_to_run(text, part)} <= set(night_rows.STEPS), name


def test_a_stop_in_a_step_without_a_word_says_something_else(monkeypatch):
    monkeypatch.delitem(night_rows.STEPS, "Publish the night")
    assert night("page", how={"--inputs": "failure"})[:2] == (1, "page: failed, something else")


def test_nothing_is_written_while_the_parts_are_off(monkeypatch):
    monkeypatch.setattr(cloud_parts.cloud_night, "START_PARTS", False)
    monkeypatch.setattr(night_rows, "Row", lambda *_: pytest.fail("a row"))
    assert cloud_parts.main(["page"], START, run=lambda *_: "success", now=NIGHT, switches=lambda bucket, now: SWITCHES, keys=lambda wanted: dict.fromkeys(wanted, "k")) == 0


# --- GitHub's look prints


def test_the_look_gives_its_answer_before_it_reads_a_row(monkeypatch, tmp_path, capsys):
    store, out = row(InMemoryStateStore(), "music", Result.FAILED, Why.LEDGER), tmp_path / "out"
    (tmp_path / "data").mkdir()
    (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": DAY}]}))
    monkeypatch.setattr(night_turn, "ROOT", tmp_path)
    monkeypatch.setattr(night_turn.look, "__defaults__", (lambda: NOW, lambda seconds: None, 1))
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    seen = []
    real = store.load_run_record

    def load(name):
        if name.startswith("night_part:"):
            seen.append(out.read_text())
        return real(name)
    store.load_run_record = load
    assert night_turn.main(["look"], datetime.fromtimestamp(NOW, timezone.utc), lambda: store) == 0
    assert seen and set(seen) == {f"make=yes\ntaken={DAY}\n"} and "music: failed, the books, 4 min\n" in capsys.readouterr().out


def test_reading_alone_changes_nothing(monkeypatch, capsys):
    monkeypatch.setattr(cloud_parts.cloud_night, "START_PARTS", True)
    monkeypatch.setattr(night_rows, "song", lambda day: f"song: of {day}")
    store = row(InMemoryStateStore(), "music", Result.DONE)
    before = json.dumps(store.load_run_records())
    assert night_rows.main([], datetime.fromtimestamp(NOW, timezone.utc), lambda: store) == 0
    assert json.dumps(store.load_run_records()) == before and "music: done, 4 min" in capsys.readouterr().out
    assert night_rows.main([SECRET]) == 2 and SECRET not in "".join(capsys.readouterr())
    monkeypatch.setattr(cloud_parts.cloud_night, "START_PARTS", False)
    assert night_rows.main([], opened=lambda: pytest.fail("the store is not asked")) == 0
    assert capsys.readouterr() == ("[night_rows] Google makes no part of the night yet\n", "")


RECORDING = {"schema_version": 1, "date": DAY, "url": "https://example.org/track/4711", "stream_url": "https://example.org/4711.mp3", "seconds": 178, "loudness": list(range(100)) + [100] * 20}


def found(facts, code=0):
    """The page's tool as it answers: a line with the track's number, and the facts in the folder it was given."""
    def run(words, **more):
        assert more["capture_output"] and more["timeout"] and words[2:4] == ["listen", DAY]
        if facts is not None:
            Path(words[words.index("--out") + 1], "FACTS.json").write_text(facts)
        return SimpleNamespace(stdout=f"music: 4711, {SECRET}".encode(), returncode=code)
    return run


def test_the_song_is_told_by_its_length_and_its_loudness_alone(capsys):
    said = night_rows.song(DAY, found(json.dumps({"piece": {"title": SECRET}, "recording": RECORDING})))
    assert said == "song: 178 seconds, loudness " + " ".join(map(str, RECORDING["loudness"]))
    assert capsys.readouterr() == ("", "")


def test_a_song_whose_loudness_nobody_knows_never_reaches_the_page_and_is_told_as_unknown(monkeypatch):
    monkeypatch.syspath_prepend(ROOT / "tools/launch")
    import make_first
    given = {"piece": dict.fromkeys(make_first.NEEDED["piece"], "x"), "recording": RECORDING | {"loudness": None}}
    with pytest.raises(make_first.Refused, match="recording.loudness"):
        make_first.music_of(given, {}, DAY, "x")
    assert night_rows.song(DAY, found(json.dumps(given))) == night_rows.UNREAD == "song: could not be read, so its loudness is not known"


@pytest.mark.parametrize("code, said", [(0, "song: none tonight"), (3, "song: not chosen yet"), (4, night_rows.UNREAD), (1, night_rows.UNREAD)])
def test_without_a_song_it_says_whether_one_may_still_come(code, said):
    assert night_rows.song(DAY, found(None, code)) == said


@pytest.mark.parametrize("facts", [SECRET, "[]", *(json.dumps({"recording": RECORDING | wrong}) for wrong in
                                                   ({"loudness": []}, {"seconds": SECRET}, {"loudness": [SECRET] * 120}))])
def test_facts_that_are_not_whole_are_not_told(facts):
    assert night_rows.song(DAY, found(facts)) == night_rows.UNREAD


def test_a_tool_that_hangs_or_breaks_says_nothing_of_its_own():
    def breaks(*words, **more):
        raise night_rows.subprocess.TimeoutExpired(SECRET, 90)
    assert night_rows.song(DAY, breaks) == night_rows.UNREAD


def test_what_the_editions_run_takes_from_the_rule_of_the_night_is_as_it_was_rehearsed():
    """cloud_night.py calls these. A change here changes the edition's run, and that wants a rehearsal."""
    used = "".join(map(inspect.getsource, (night_turn.Google.__init__, night_turn.Google.sign, night_turn.store_of, night_turn.day_of)))
    assert hashlib.sha256(used.encode()).hexdigest() == "fd6c274504396b4cf77c8704e6b6fe6fb47380d2eec1e0339ae06ae0ceb94145"


def test_several_starts_by_hand_count_as_one():
    text = (cloud_parts.ROOT / ".github/workflows/night_rows.yml").read_text("utf-8")
    assert "\nconcurrency:\n  group: night-rows\n  cancel-in-progress: true\n" in text   # it only reads, so the newest start may end an older one


def test_past_songs_are_told_with_their_day_after_todays(monkeypatch, capsys):
    monkeypatch.setattr(night_rows, "song", lambda day: f"song of {day}")
    monkeypatch.setenv("SONGS_OF", "2029-12-21, 2029-12-22")
    assert night_rows.main([], datetime.fromtimestamp(NOW, timezone.utc), InMemoryStateStore) == 0
    assert capsys.readouterr().out.splitlines()[-3:] == [
        f"[night_rows] song of {DAY}", "[night_rows] 2029-12-21, song of 2029-12-21", "[night_rows] 2029-12-22, song of 2029-12-22"]


@pytest.mark.parametrize("words", [SECRET, "2029-12-21;id", "20291221", "2029-13-01", "2029-12-21,", ",".join(["2029-12-21"] * 6)])
def test_it_takes_nothing_but_five_past_days(monkeypatch, capsys, words):
    monkeypatch.setenv("SONGS_OF", words)
    assert night_rows.main([], opened=lambda: pytest.fail("the store is not asked")) == 2
    assert capsys.readouterr().out == "[night_rows] refused: it takes no word but up to five past days\n"


def test_a_slow_song_cannot_hide_the_lines_before_it():
    step = (cloud_parts.ROOT / ".github/workflows/night_rows.yml").read_text("utf-8").split("- name: How the parts ended")[1]
    assert "run: python -u scripts/night_rows.py" in step   # without -u the lines wait in memory and are lost when the step's time is up
    assert int(re.search(r"timeout-minutes: (\d+)", step)[1]) * 60 >= (1 + 5) * night_rows.LISTENING + night_rows.PATIENCE
