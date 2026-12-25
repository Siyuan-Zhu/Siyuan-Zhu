"""scripts/night_music.py: the night's music on GitHub. Fakes only: no store, no model, no money."""
import datetime
from decimal import Decimal
import json
from pathlib import Path

import pytest

from scripts import night_music, replay_by_measure
from src.sound import by_itself, limits, roles
from src.zeitgeist import run_record
from tests import test_replay_by_measure as measure

DAY = "2026-12-22"
MORNING = datetime.datetime(2026, 12, 22, 9, 5, tzinfo=datetime.timezone.utc)   # 04:05 in New York


class Store:
    def __init__(self, *records):
        self.records = {record["run_id"]: record for record in records}

    def load_run_record(self, key):
        return self.records.get(key)

    def delete_run_record(self, key):
        del self.records[key]

    def load_run_records(self, kind=None, limit=None):
        return [record for record in self.records.values() if record.get("kind") == kind]


def night(day=DAY, **fields):
    return {"run_id": replay_by_measure.replay_id(day), "kind": replay_by_measure.KIND, "date": day, "reason": "chosen", "seconds": 200.0, "sent": 3, "held_usd": [], **fields}


@pytest.fixture
def root(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": DAY}, {"date": "2026-12-21"}]}))
    (tmp_path / "config").mkdir()
    (tmp_path / by_itself.FILE).write_text("on\n")
    return tmp_path


@pytest.fixture
def output(tmp_path, monkeypatch):
    path = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(path))
    return lambda: dict(line.split("=", 1) for line in path.read_text().splitlines())


def test_a_night_with_no_record_is_due(root, output, capsys):
    assert night_music.due(MORNING, lambda: Store(night("2026-12-21")), root) == 0
    assert output() == {"due": "true", "date": DAY} and capsys.readouterr().out == f"[night-music] {DAY} due\n"


@pytest.mark.parametrize("word", ["off\n", "", "ON\n"])
def test_while_the_music_does_not_start_by_itself_nothing_is_due_and_nobody_is_asked(root, output, capsys, word):
    (root / by_itself.FILE).write_text(word)
    assert night_music.due(MORNING, lambda: pytest.fail("the store is not asked"), root) == 0
    assert output() == {"due": "false", "date": DAY} and "nothing to choose: the music doesn't start by itself" in capsys.readouterr().out


@pytest.mark.parametrize("record", [night(), night(reason="none_fits"), {**night(reason="started"), "seconds": None}])
def test_a_night_is_never_chosen_or_paid_for_twice(root, output, record):
    record = {key: value for key, value in record.items() if value is not None}
    assert night_music.due(MORNING, lambda: Store(record), root) == 0 and output()["due"] == "false"


@pytest.mark.parametrize("result, due", [("green", "false"), ("recovered", "false"), ("red", "true"), ("waiting", "true")])
def test_no_piece_is_paid_for_after_the_page_is_up(root, output, result, due):
    page = {"run_id": f"site_publish:{DAY}", "kind": "site_publish", "date": DAY, "result": result}
    assert night_music.due(MORNING, lambda: Store(page), root) == 0 and output()["due"] == due


def test_a_killed_choice_asks_for_a_person(root, output, capsys):
    killed = {key: value for key, value in night(reason="started").items() if key != "seconds"}
    night_music.due(MORNING, lambda: Store(killed), root)
    assert "a person looks" in capsys.readouterr().out


def test_a_night_that_ended_before_it_paid_anything_is_due_again(root, output):
    free = {key: value for key, value in night(reason="no_new_edition", sent=0).items() if key != "seconds"}
    night_music.due(MORNING, lambda: Store(free), root)
    assert output()["due"] == "true"


@pytest.mark.parametrize("now, why", [
    (datetime.datetime(2026, 12, 23, 3, 0, tzinfo=datetime.timezone.utc), "too late"),        # 22:00 in New York
    (datetime.datetime(2026, 12, 23, 9, 5, tzinfo=datetime.timezone.utc), "not on main"),     # the next morning, before its edition
])
def test_nothing_is_chosen_late_or_before_the_edition_and_the_store_is_not_asked(root, output, capsys, now, why):
    assert night_music.due(now, lambda: pytest.fail("the store is not asked"), root) == 0
    assert output()["due"] == "false" and why in capsys.readouterr().out


def test_a_feed_that_cannot_be_read_is_no_edition(tmp_path, output):
    (tmp_path / "config").mkdir()
    (tmp_path / by_itself.FILE).write_text("on\n")
    assert night_music.due(MORNING, lambda: pytest.fail("the store is not asked"), tmp_path) == 0 and output()["due"] == "false"


def choose(store, amount="6.00", code=0):
    calls = []
    assert night_music.choose(DAY, amount, MORNING, lambda: store, run=lambda words: calls.append(words) or code) == code
    return calls


def paid(day, cost, **fields):
    return night(f"2026-{day}", paid_from="month", held_usd=[cost], **fields)


def test_a_start_names_the_owners_amount_for_the_month_and_the_night(capsys):
    assert choose(Store(), " 6.00 ") == [["run", "--month-usd", "6.00", DAY]] and "warning" not in capsys.readouterr().out


@pytest.mark.parametrize("day, records, said", [
    ("2026-12-10", [paid(f"12-{n:02}", "0.10") for n in range(1, 11)], None),                      # 5.00 left, 21 nights at 0.10
    ("2026-12-10", [paid(f"12-{n:02}", "0.30") for n in range(1, 11)], "lasts for about 10 more nights, and 21 are still to come"),
    ("2026-12-20", [paid(f"12-{n:02}", "0.30") for n in range(1, 21)], "is used up"),
    ("2026-12-31", [paid(f"12-{n:02}", "0.30") for n in range(12, 32)], None),                     # nothing is still to come
    ("2026-12-10", [paid(f"11-{n:02}", "0.30") for n in range(1, 21)], None),                      # another month
    ("2026-12-10", [night(f"2026-12-{n:02}", held_usd=["0.75"]) for n in range(1, 9)], None),       # tests have their own purse
    ("2026-12-10", [], None),
    ("2026-12-20", [paid(f"12-{n:02}", "0.50" if n % 2 else "0") for n in range(1, 21)], "lasts for about 2 more nights, and 11 are still to come"),   # 1.00 left
])
def test_a_run_warns_before_the_months_money_is_used_up(day, records, said, capsys):
    warning = night_music.month_warning(replay_by_measure.month_costs(Store(*records), day), Decimal("6.00"), day)
    assert warning is None if said is None else said in warning


def test_the_warning_is_printed_and_a_fault_in_it_does_not_fail_the_choice(monkeypatch, capsys):
    choose(Store(*(paid(f"12-{n:02}", "0.75") for n in range(1, 9))))
    assert "::warning::the month's money for music is used up" in capsys.readouterr().out
    choose(Store(), "0.10")   # less than one night needs, and nothing spent yet
    assert "used up" in capsys.readouterr().out
    monkeypatch.setattr(replay_by_measure, "month_costs", lambda store, day: 1 / 0)
    choose(Store())
    assert "the month's money not counted: ZeroDivisionError" in capsys.readouterr().out


def test_when_no_amount_is_set_the_codes_own_limit_holds_and_the_log_says_so(capsys):
    assert choose(Store(), "") == [["run", "--month-usd", str(limits.MONTH_USD), DAY]]
    assert "[night-music] the month's amount: the code's own, none is set\n" in capsys.readouterr().out
    choose(Store(), "6.00")
    assert "[night-music] the month's amount: the owner's\n" in capsys.readouterr().out


class Money:
    """The real choice behind the start, with stand-ins for the store and the model. spent: what the whole month has paid."""

    def __init__(self, monkeypatch, spent="0", price="0.02", paid=None):
        monkeypatch.setattr(replay_by_measure.old, "month_reading", lambda guard, today: (Decimal(spent), Decimal("30")))
        self.store, self.deps, self.stopped = measure.filled(), measure.fakes(price=price), None
        if paid:
            run_record.write_run_record(self.store, replay_by_measure.replay_id("2026-12-01"), {"kind": replay_by_measure.KIND, "date": "2026-12-01", "paid_from": "month", "held_usd": [paid]})

    def night(self):
        def run(words):
            assert words == ["run", "--month-usd", str(limits.MONTH_USD), measure.D1]
            self.stopped = measure.replay(self.store, self.deps, [measure.D1], cap=words[2], by_month=True)["stopped"]
            return 0
        night_music.choose(measure.D1, "", measure.NOON, lambda: self.store, run)
        return [Decimal(cost) for cost in (self.store.load_run_record(replay_by_measure.replay_id(measure.D1)) or {}).get("held_usd", [])]


def test_without_an_amount_the_money_kept_for_the_editions_is_kept(monkeypatch):
    old = replay_by_measure.old
    most = old.month_ceiling(measure.NOON, Decimal("30"))
    assert most <= 30 - old.CEILING_HEADROOM == Decimal("28.50")
    assert Money(monkeypatch, spent=str(most - limits.NIGHT_USD)).night()
    late = Money(monkeypatch, spent=str(most - limits.NIGHT_USD + Decimal("0.01")))
    assert late.night() == [] and late.stopped == old.STOP_MONTH


def test_without_an_amount_a_night_still_pays_at_most_75_cents(monkeypatch):
    assert limits.NIGHT_USD == Decimal("0.75")
    paid = Money(monkeypatch, price="0.05").night()
    assert paid and sum(paid) <= limits.NIGHT_USD


def test_without_an_amount_a_month_pays_at_most_what_the_code_allows(monkeypatch):
    before = limits.MONTH_USD - roles.NIGHT_USD   # what a choice must find in the month before it starts
    last = Money(monkeypatch, price="0.05", paid=str(before)).night()
    assert last and before + sum(last) <= limits.MONTH_USD == Decimal("7.75")
    late = Money(monkeypatch, paid=str(before + Decimal("0.01")))
    assert late.night() == [] and late.stopped == replay_by_measure.old.STOP_CAP


@pytest.mark.parametrize("amount", [" ", "0", "-1", "abc", "NaN", "Infinity", "7.76", "1e9"])
def test_an_amount_that_is_set_and_that_the_code_does_not_allow_stops_the_choice(amount):
    assert night_music.choose(DAY, amount, MORNING, lambda: pytest.fail("no store"), run=lambda words: pytest.fail("no choice")) == 2


def test_a_choice_that_stopped_makes_the_step_fail():
    choose(Store(), code=1)


PRINT = {"bytes": 8_000_000, "sha256": "a" * 64}


class Keeps(Store):
    def save_run_record(self, key, record):
        self.records[key] = record


def known(store, prints, live={"stream_url": "address"}):
    prints, asked = iter(prints), []

    class Client:
        def live_track(self, track):
            asked.append(track)
            return live
    return night_music.know_again(store, DAY, Client, lambda address: next(prints)), asked


def test_what_the_recording_is_known_by_stands_in_the_nights_record_for_the_piece_that_was_picked():
    store = Keeps(night(track_id="7", picked_track_id="9", title="A Title"))
    assert known(store, [PRINT, PRINT]) == ("stored", ["9"])
    record = store.load_run_record(replay_by_measure.replay_id(DAY))
    assert record["recording_print"] == {"track_id": "9", **PRINT} and (record["title"], record["seconds"], record["reason"]) == ("A Title", 200.0, "chosen")
    assert known(store, []) == ("known already", [])


@pytest.mark.parametrize("prints, live, said", [
    ([PRINT, {**PRINT, "bytes": 1}], {"stream_url": "address"}, "differs from one reading to the next"), ([PRINT, None], {"stream_url": "address"}, "not readable"),
    ([], None, "not readable"), ([], {"stream_url": None}, "not readable")])
def test_a_recording_that_nobody_can_hold_the_source_to_is_not_stored(prints, live, said):
    store = Keeps(night(track_id="7"))
    assert known(store, prints, live)[0] == said and "recording_print" not in store.load_run_record(replay_by_measure.replay_id(DAY))


def test_a_take_down_that_comes_while_the_recording_is_read_stays():
    store, key = Keeps(night(track_id="7", title="A Title")), replay_by_measure.replay_id(DAY)

    def prints():
        yield PRINT
        store.records[key] = night(reason="source_withdrawn")
        yield PRINT
    assert known(store, prints())[0] == "the night changed meanwhile" and store.records[key]["reason"] == "source_withdrawn"


def test_a_night_without_a_piece_asks_for_no_recording():
    assert known(Keeps(night(reason="none_fits")), []) == known(Keeps(), []) == ("no piece", [])


def test_a_choice_stands_when_its_recording_cannot_be_read(monkeypatch, capsys):
    def broken(*_):
        raise RuntimeError("an address that must not be in a public log")
    monkeypatch.setattr(night_music, "know_again", broken)
    choose(Store())
    assert "the recording's print: RuntimeError\n" in capsys.readouterr().out


@pytest.mark.parametrize("hours, stays", [(24, False), (1, True)])
def test_the_lock_of_a_killed_run_goes_and_a_living_one_stays(hours, stays):
    lock = {"run_id": replay_by_measure.LOCK_ID, "written_at": (MORNING - datetime.timedelta(hours=hours)).isoformat()}
    store = Store(lock)
    choose(store)
    assert (replay_by_measure.LOCK_ID in store.records) is stays


def test_a_list_that_could_not_be_renewed_does_not_stop_the_night(capsys):
    assert night_music.renew(MORNING, lambda: Store(), rebuild=lambda store, today: "failed") == 0
    assert capsys.readouterr().out == "[night-music] list of titles: failed\n"


def test_a_fault_is_said_by_its_class_only(monkeypatch, capsys):
    def broken(*_):
        raise RuntimeError("a private text")
    monkeypatch.setattr(night_music, "due", broken)
    assert night_music.main(["due"]) == 3 and capsys.readouterr().out == "[night-music] failed: RuntimeError\n"
    assert night_music.main(["due", "list"]) == 2


# the vote


def voted(day, quiet):
    return night(f"2026-12-{day:02}", picked_by="none:none_fits" if quiet else "panel-gemini", jury={"fits": {}})


def with_vote(monkeypatch, value, *records):
    calls = []
    monkeypatch.setenv("NIGHT", DAY)
    monkeypatch.setenv("MUSIC_MONTH_USD", "6.00")
    monkeypatch.setenv("MUSIC_VOTE", value)
    real = night_music.choose
    monkeypatch.setattr(night_music, "choose", lambda *a, **k: real(*a, store_of=lambda: Store(*records), run=lambda words: calls.append(words) or 0, **k))
    assert night_music.main(["choose"], MORNING) == 0
    return calls[0]


@pytest.mark.parametrize("value, passed", [("on", True), ("", False), ("off", False), ("ON", False), ("1", False)])
def test_the_vote_is_asked_for_only_by_the_word_on(monkeypatch, value, passed):
    assert ("--vote" in with_vote(monkeypatch, value)) is passed


@pytest.mark.parametrize("quiet, nights, warned", [(1, 5, False), (2, 5, True), (2, 10, False), (3, 10, True), (4, 4, False), (0, 9, False)])
def test_a_run_says_when_the_vote_leaves_more_than_one_night_in_five_without_a_piece(monkeypatch, capsys, quiet, nights, warned):
    with_vote(monkeypatch, "on", *(voted(day, day <= quiet) for day in range(1, nights + 1)))
    said = f"::warning::the vote and the panel left {quiet} of the last {nights} nights without a piece"
    assert (said in capsys.readouterr().out) is warned


def test_without_the_vote_nothing_is_said_of_quiet_nights(monkeypatch, capsys):
    with_vote(monkeypatch, "", *(voted(day, True) for day in range(1, 9)))
    assert "without a piece" not in capsys.readouterr().out


def test_a_count_of_quiet_nights_that_fails_does_not_fail_a_night_that_has_its_choice(monkeypatch, capsys):
    monkeypatch.setattr(replay_by_measure, "quiet_share", lambda store: 1 / 0)
    with_vote(monkeypatch, "on")
    assert "quiet nights not counted: ZeroDivisionError" in capsys.readouterr().out
