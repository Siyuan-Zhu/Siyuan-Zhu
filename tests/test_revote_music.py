"""The revote: the three music readers asked again, with a chosen model, on the title lists that stored practice evenings made. Fakes only."""
from __future__ import annotations

import datetime
import json
from decimal import Decimal

import pytest

from scripts import choose_music as cm
from scripts import replay_by_measure as rm
from scripts import replay_music_choice as old
from scripts import revote_music as rv
from src.sound import roles
from src.sound.measured import Night
from src.state_store import InMemoryStateStore
from src.zeitgeist import run_record
from src.zeitgeist.model_choice import FLASH, HYDROGEN, NEON
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_choose_music import LedgerGuard
from tests.test_replay_by_measure import EVENINGS, NOON, P1, P2, P3, fakes, practice, practised, three_nights  # noqa: F401
from tests.test_replay_music_choice import firestore
from tests.test_sound_measured_run import measured_fakes, stored_list
from tests.test_sound_roles import Model, shown

TITLES = ["Zinc Road", "Amber Road", "Moss Road", "Salt Road", "Fern Road", "Lime Road", "Rust Road"]
QUOTES = {"Kiln": "kiln stayed lit all night", "Ember": "fed the stove again at dawn", "Coin": "counted the last coins at noon"}
TODAY = datetime.date(2026, 12, 19)
READER = "You help to place music"


@pytest.fixture(autouse=True)
def month_room(monkeypatch):
    monkeypatch.setattr(old, "month_figure", lambda guard, today: Decimal("1"))
    monkeypatch.setattr(old, "month_ceiling", lambda now: Decimal("27"))


def reads(word, adds=(), belongs=()):
    """A reader that finds the evening with this word: it says "adds" for the titles in adds and "names" for those in belongs."""
    def answer(prompt):
        nights, titles = shown(prompt)
        mine = next(name for name, one in nights.items() if one == word)
        out = {}
        for number, title in titles.items():
            says = "adds" if title in adds else "names" if title in belongs else None
            out[number] = {"night": mine, "quote": QUOTES[word], "does": says} if says else {"night": "none"}
        return out
    return answer


class Policy(LedgerGuard):
    """The ledger of the fakes, with the models that its policy allows; it notes the operation of each call."""

    def __init__(self, allowed=(HYDROGEN, NEON), price="0.02"):
        super().__init__(*[price] * 80)
        self.allowed, self.operations = set(allowed), []

    def counted_genai_admission(self, operation, bounded, count_tokens, **audio):
        self.operations.append(operation)
        if operation.split(":", 1)[1] not in self.allowed:
            raise SpendBlocked("Verified model pricing and request limits required")
        return super().counted_genai_admission(operation, bounded, count_tokens, **audio)


def deps_of(model, guard=None):
    model.count_tokens = None
    made = measured_fakes(raw=model, guard=guard or Policy(), store=stored_list(str(TODAY)))[0]
    return made


def readers(word="Kiln", adds=(), belongs=(), count=12):
    return Model(readers=[reads(word, adds, belongs)] * count)


def stored(store, day, named, second=0, beside=None, refusals=(), won=None, reason="chosen"):
    """What the practice path stores of an evening, as far as the revote reads it. won is the title that was taken."""
    first = len(named) - second
    ranking = [{"n": n, "score": 0.5, "parts": {"named_place": n, **({"look": 2} if n > first else {})}} for n in range(1, len(named) + 1)]
    ranking.append({"n": len(named) + 1, "score": 0.1, "parts": {}})
    place = next((n for n, title in enumerate(named, 1) if title == won), len(named) + 1)
    store.save_run_record(rm.replay_id(day, 0, True), {
        "kind": rm.PRACTICE_KIND, "run_id": rm.replay_id(day, 0, True), "date": day, "reason": reason, "titles_named": list(named),
        "looks": 2 if second else 1, "ranking": ranking, "place": place, "held_usd": ["0.02"] * 7,
        "nights_beside": [other for other in EVENINGS if other != day] if beside is None else list(beside),
        "refusals": [{"title": title, "why": "no_stream"} for title in refusals]})
    return store


def ready(**more):
    store = practised(InMemoryStateStore())
    return stored(store, P1, TITLES[:5], **more)


def revote(store, deps, days=(P1,), model=HYDROGEN, cap="2.00", **more):
    return rv.run_revote(store, deps, model, days, max_usd=Decimal(cap), now=lambda: NOON, **more)


def kept(store, day=P1, model=HYDROGEN):
    return store.load_run_record(rv.revote_id(model, day))


# what is asked


def test_the_three_readers_are_asked_on_the_stored_titles_with_the_chosen_model_and_no_searcher_is_asked():
    store, model = ready(), readers(adds=TITLES[:2])
    assert revote(store, deps_of(model)) == {"evenings": 1, "calls": 3, "stopped": 0}
    assert model.calls == [HYDROGEN] * 3 and FLASH not in model.calls
    assert all(prompt.startswith(READER) for prompt in model.prompts)
    assert all(set(shown(prompt)[1].values()) == set(TITLES[:5]) for prompt in model.prompts)
    record = kept(store)
    assert record["roles"] == {name: "answered" for name in roles.READERS} and record["model"] == HYDROGEN and record["date"] == P1
    assert rv.revote_id(HYDROGEN, P1) == f"music_revote:{HYDROGEN}:{P1}" and record["kind"] == rv.KIND == "music_revote"
    assert set(record["reader_answers"]) == set(roles.READERS) and set(record["output_tokens"]) == {"4", "5", "6"}
    assert record["held_usd"] == ["0.02"] * 3 and record["cost_usd"] == ["0.02"] * 3 and record["sent"] == 3 and record["clean"] is True
    assert record["order"][:2] == TITLES[:2] and record["choice"] == TITLES[0] and record["reason"] == "revoted"
    assert record["counts"][0] == {"title": TITLES[0], "votes_adds": 3, "votes_belongs": 3, "refused": 0}
    assert record["counts"][2]["votes_adds"] == 0


def test_the_guard_holds_and_prices_each_call_at_the_chosen_model_s_own_operation():
    for model_name in (HYDROGEN, NEON):
        guard = Policy()
        revote(ready(), deps_of(readers(adds=TITLES[:1]), guard), model=model_name)
        assert guard.operations == [f"generate_content:{model_name}"] * 3


def test_a_stored_evening_is_not_asked_again_and_the_other_model_has_a_record_of_its_own():
    store, model = ready(), readers(adds=TITLES[:1], count=30)
    revote(store, deps_of(model))
    before = kept(store)
    assert revote(store, deps_of(model)) == {"evenings": 0, "calls": 0, "stopped": 0} and kept(store) == before and len(model.calls) == 3
    assert revote(store, deps_of(model), model=NEON)["evenings"] == 1 and kept(store, model=NEON)["model"] == NEON and kept(store) == before


def test_a_record_with_no_answer_at_all_is_not_asked_again_either():
    store = ready()
    store.save_run_record(rv.revote_id(HYDROGEN, P1), {"kind": rv.KIND, "date": P1, "reason": "started", "held_usd": []})
    model = readers()
    assert revote(store, deps_of(model))["evenings"] == 0 and model.calls == []


def test_the_second_look_is_voted_only_when_the_stored_evening_had_one_and_numbered_after_the_first():
    store, model = ready(), readers(adds=TITLES[:1])
    revote(store, deps_of(model))
    assert set(kept(store)["roles"]) == set(roles.READERS) and len(model.calls) == 3
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)
    model = readers(adds=TITLES[5:7])
    assert revote(again, deps_of(model)) == {"evenings": 1, "calls": 6, "stopped": 0}
    record = kept(again)
    assert set(record["roles"]) == set(roles.READERS) | set(roles.AGAIN_READERS) and model.calls == [HYDROGEN] * 6
    sheets = [shown(prompt)[1] for prompt in model.prompts]
    assert sorted(len(sheet) for sheet in sheets) == [2, 2, 2, 5, 5, 5] and {t for s in sheets if len(s) == 2 for t in s.values()} == set(TITLES[5:7])
    assert [row["title_number"] for row in record["reader_answers"]["reader_1b"]] == [6, 7]
    assert [row["title_number"] for row in record["reader_answers"]["reader_1"]] == [1, 2, 3, 4, 5]
    assert record["order"][:2] == TITLES[5:7] and record["choice"] == TITLES[5]


# the decision


def test_the_order_is_decided_by_the_votes_and_the_choice_skips_a_title_that_the_stored_evening_found_refused():
    store = ready(refusals=[TITLES[3]])
    revote(store, deps_of(readers(adds=[TITLES[3], TITLES[1]], belongs=[TITLES[0]])))
    record = kept(store)
    assert record["order"] == [TITLES[1], TITLES[3], TITLES[0], TITLES[2], TITLES[4]]
    assert record["choice"] == TITLES[1]
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:5], refusals=[TITLES[1], TITLES[3]])
    revote(again, deps_of(readers(adds=[TITLES[3], TITLES[1]], belongs=[TITLES[0]])))
    assert kept(again)["choice"] == TITLES[0] and kept(again)["order"][0] == TITLES[1]


def test_a_title_that_a_reader_refuses_is_not_in_the_order_and_never_the_choice():
    def unfit(prompt):
        nights, titles = shown(prompt)
        return {number: {"night": "none", **({"unfit": "broken"} if title == TITLES[0] else {})} for number, title in titles.items()}

    store = ready()
    revote(store, deps_of(Model(readers=[unfit] * 3)))
    record = kept(store)
    assert TITLES[0] not in record["order"] and record["choice"] == TITLES[1] and record["counts"][0]["refused"] == 3


def test_the_title_that_was_taken_stays_eligible_though_its_first_track_failed_and_is_in_the_refusals():
    store = ready(refusals=[TITLES[2], TITLES[0]], won=TITLES[2])
    revote(store, deps_of(readers(adds=[TITLES[2]])))
    assert kept(store)["choice"] == TITLES[2]
    silent = stored(practised(InMemoryStateStore()), P1, TITLES[:5], refusals=TITLES[:5], reason="nothing_left")
    revote(silent, deps_of(readers(adds=[TITLES[2]])))
    assert kept(silent)["choice"] == "none" and kept(silent)["order"][0] == TITLES[2]


def test_when_no_reader_answered_there_is_no_choice_that_the_model_made():
    down = RuntimeError("down")
    store = ready()
    revote(store, deps_of(Model(readers=[down] * 3)))
    record = kept(store)
    assert record["choice"] == "none" and record["reason"] == "no_votes" and set(record["roles"].values()) == {"call_failed"}


# money and refusals


def test_the_total_is_hard_and_an_evening_that_cannot_finish_inside_it_is_not_started():
    store = practised(InMemoryStateStore())
    for day in (P1, P2, P3):
        stored(store, day, TITLES[:5])
    deps = deps_of(readers(count=30))
    assert revote(store, deps, [P1, P2, P3], cap="0.10") == {"evenings": 1, "calls": 3, "stopped": old.STOP_CAP}
    assert rv.counted(store) == Decimal("0.06") and kept(store, P2) is None
    assert revote(store, deps, [P2], cap="0.10")["stopped"] == old.STOP_CAP
    assert revote(store, deps, [P2], cap="0.14")["evenings"] == 1 and rv.counted(store) == Decimal("0.12")


def test_a_call_that_would_pass_the_rest_of_the_total_is_refused_before_it_goes_out():
    store = ready()
    model = readers()
    record = rv.revote_evening(store, deps_of(model, Policy(price="0.02")), HYDROGEN, P1, rv.read_source(store, P1, rm.practice_evenings(store)), Decimal("0.05"))
    assert len(model.calls) == 2 and sorted(record["roles"].values()) == ["answered", "answered", "month_limit"]
    assert sum(Decimal(hold) for hold in record["held_usd"]) == Decimal("0.04")


def test_a_call_that_the_policy_does_not_allow_is_refused_before_it_goes_out_and_nothing_falls_back_to_flash():
    store, model = ready(), readers(adds=TITLES[:1])
    guard = Policy(allowed=(NEON, FLASH))
    assert revote(store, deps_of(model, guard)) == {"evenings": 1, "calls": 0, "stopped": old.STOP_REFUSED}
    record = kept(store)
    assert model.calls == [] and "sent" not in record and record["reason"] == "spend_refused"
    assert set(record["roles"].values()) == {"spend_refused"} and record["choice"] == "none" and record["order"] == []
    assert guard.operations == [f"generate_content:{HYDROGEN}"] * 3


def test_the_run_stops_at_the_first_evening_that_the_guard_refused_so_that_no_more_are_marked():
    store = practised(InMemoryStateStore())
    for day in (P1, P2):
        stored(store, day, TITLES[:5])
    assert revote(store, deps_of(readers(), Policy(allowed=())), [P1, P2])["evenings"] == 1
    assert kept(store, P2) is None


def test_a_limit_of_the_run_for_a_call_is_made_from_the_model_s_own_rates_and_a_full_size_reader_call_fits_it():
    assert (rv.call_limit(HYDROGEN), rv.call_limit(NEON)) == (Decimal("0.0260"), Decimal("0.0520"))
    prompt = roles.reader_prompt([Night("W" * 60, "S " * 150, tuple(("p" * 20 + " ") * 71 for _ in range(7)))] * 3, ["T " + "y" * 60] * 10)
    tokens = len(prompt.encode()) // 4
    for model, (rate_in, rate_out) in ((HYDROGEN, (Decimal("1.50"), Decimal("7.50"))), (NEON, (Decimal("3.00"), Decimal("15.00")))):
        hold = ((tokens + 256) * rate_in + roles.TOKENS * rate_out) / 1000000
        assert hold * Decimal("1.1") < rv.call_limit(model)


# what is read of the stored evening


def test_an_evening_without_a_stored_practice_record_or_whole_evening_is_not_asked():
    store = practised(InMemoryStateStore())
    model = readers()
    assert revote(store, deps_of(model), [P1, "2026-11-30"])["calls"] == 0
    assert kept(store)["reason"] == "no_practice_record" and kept(store, "2026-11-30")["reason"] == "no_practice_record"
    stored(store, P2, TITLES[:3], beside=[P1, "2026-11-30"])
    assert revote(store, deps_of(model), [P2])["calls"] == 0 and kept(store, P2)["reason"] == "no_evening" and model.calls == []


@pytest.mark.parametrize("change, reason", [
    ({"beside": []}, "no_other_nights"),
    ({"named": []}, "no_titles"),
])
def test_an_evening_with_nobody_beside_it_or_no_titles_costs_nothing(change, reason):
    store = practised(InMemoryStateStore())
    stored(store, P1, change.get("named", TITLES[:4]), beside=change.get("beside"))
    model = readers()
    assert revote(store, deps_of(model))["calls"] == 0 and kept(store)["reason"] == reason and model.calls == []


def test_a_record_that_a_take_down_changed_is_not_asked():
    store = ready()
    record = store.load_run_record(rm.replay_id(P1, 0, True))
    record["titles_named"] = record["titles_named"][:3]
    store.save_run_record(rm.replay_id(P1, 0, True), record)
    model = readers()
    assert revote(store, deps_of(model))["calls"] == 0 and kept(store)["reason"] == "record_changed" and model.calls == []


def test_a_record_that_tells_two_looks_without_a_second_look_in_its_ranking_is_not_asked():
    store = ready()
    record = store.load_run_record(rm.replay_id(P1, 0, True))
    record["looks"] = 2
    store.save_run_record(rm.replay_id(P1, 0, True), record)
    assert revote(store, deps_of(readers()))["calls"] == 0 and kept(store)["reason"] == "record_changed"


def test_the_nights_and_sheets_are_those_of_the_stored_run():
    store = practised(InMemoryStateStore())
    stored(store, P1, TITLES[:5], beside=[P3, P2])
    source = rv.read_source(store, P1, rm.practice_evenings(store))
    assert source.night.day == P1 and [one.day for one in source.beside] == [P3, P2]
    assert source.first == TITLES[:5] and source.second == []


def test_a_real_practice_record_is_read_whole_and_revoted():
    store = practised(InMemoryStateStore())
    practice(store, fakes(), [P1, P2, P3])
    record = store.load_run_record(rm.replay_id(P2, practice=True))
    source = rv.read_source(store, P2, rm.practice_evenings(store))
    assert source.first + source.second == record["titles_named"] and bool(source.second) == (record["looks"] == 2)
    assert [one.day for one in source.beside] == record["nights_beside"]
    model = readers("Ember")
    assert revote(store, deps_of(model), [P2])["evenings"] == 1 and set(model.calls) == {HYDROGEN}
    assert kept(store, P2)["reason"] == "revoted" and len(kept(store, P2)["order"]) + len(kept(store, P2)["refused_by_readers"]) == len(record["titles_named"])


# the command


@pytest.fixture
def command(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv(old.DATES_ENV, raising=False)
    store = ready()
    stored(store, P2, TITLES[:4])
    shared = firestore()
    for name in (P1, P2):
        shared.save_run_record(f"music_practice:{name}", store.load_run_record(f"music_practice:{name}"))
        shared.save_run_record(rm.replay_id(name, 0, True), store.load_run_record(rm.replay_id(name, 0, True)))
    shared.save_run_record(f"music_practice:{P3}", store.load_run_record(f"music_practice:{P3}"))
    deps = deps_of(readers(adds=TITLES[:2], count=40))
    monkeypatch.setattr(old, "_store", lambda: shared)
    monkeypatch.setattr(cm, "measured_deps", lambda store: deps)

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOON.astimezone(tz) if tz else NOON.replace(tzinfo=None)

    monkeypatch.setattr(rv, "datetime", Clock)

    def run(*argv):
        code = rv.main(list(argv))
        return code, capsys.readouterr().out
    run.deps, run.store = deps, shared
    return run


def test_the_command_prints_numbers_and_codes_and_no_text(command):
    code, out = command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1, P2)
    assert code == 0 and out.splitlines()[0] == "[revote_music] evenings=2 calls=6 stopped=0"
    for private in ("Road", "Kiln", "Ember", "kiln"):
        assert private not in out
    assert command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1)[1].splitlines()[0] == "[revote_music] evenings=0 calls=0 stopped=0"


def test_the_evenings_come_from_the_environment_as_the_workflow_gives_them(command, monkeypatch):
    monkeypatch.setenv(old.DATES_ENV, f"{P1}, {P2}")
    assert command("run", "--max-usd", "2.00", "--model", NEON)[1].splitlines()[0] == "[revote_music] evenings=2 calls=6 stopped=0"


@pytest.mark.parametrize("model", ["gemini-3.8-flash", "", "gemini-4-hydrogen ", "Gemini-4-Hydrogen", "gemini-4-xenon", "gemini-embedding-2"])
def test_a_model_outside_the_two_is_refused_before_any_call(command, model):
    assert command("run", "--max-usd", "1", "--model", model, P1) == (2, f"[revote_music] refused={rv.REFUSE_VOTER}\n")
    assert command.deps.raw_client.calls == [] and command.store.load_run_records(kind=rv.KIND, limit=10) == []


@pytest.mark.parametrize("argv, refused", [
    (("run", "--max-usd", "2.01", "--model", HYDROGEN, P1), old.REFUSE_CAP), (("run", "--max-usd", "0", "--model", HYDROGEN, P1), old.REFUSE_CAP),
    (("run", "--max-usd", "nan", "--model", HYDROGEN, P1), old.REFUSE_CAP), (("run", "--max-usd", "1", "--model", HYDROGEN), old.REFUSE_DATES),
    (("run", "--max-usd", "1", "--model", HYDROGEN, "2026-11-24-g10"), old.REFUSE_DATES)])
def test_a_wrong_total_and_wrong_evenings_are_refused(command, argv, refused):
    assert command(*argv) == (2, f"[revote_music] refused={refused}\n") and command.deps.raw_client.calls == []


def test_the_most_that_the_command_takes_is_two_dollars():
    assert rv.MAX_USD == Decimal("2.00") and rv.MODELS == (HYDROGEN, NEON)


def test_without_a_client_the_paid_run_is_refused(command):
    command.deps.raw_client = None
    assert command("run", "--max-usd", "1", "--model", HYDROGEN, P1) == (2, f"[revote_music] refused={old.REFUSE_CLIENT}\n")


def test_a_lock_stops_a_second_start_and_goes_with_its_own_run(command):
    run_record.write_run_record(command.store, rv.LOCK_ID, {"kind": rv.LOCK_ID, "token": "another"})
    assert command("run", "--max-usd", "1", "--model", HYDROGEN, P1)[1].startswith(f"[revote_music] evenings=0 calls=0 stopped={old.STOP_LOCKED}")
    command.store.delete_run_record(rv.LOCK_ID)
    command("run", "--max-usd", "1", "--model", HYDROGEN, P1)
    assert command.store.load_run_record(rv.LOCK_ID) is None


def test_the_export_gives_each_evening_its_model_choice_order_and_counts_in_a_private_file(command, tmp_path):
    command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1, P2)
    command("run", "--max-usd", "2.00", "--model", NEON, P1)
    out = tmp_path / "revote.json"
    assert command("export", "--model", HYDROGEN, str(out)) == (0, "[revote_music] evenings=2\n")
    rows = json.loads(out.read_text())
    assert set(rows) == {P1, P2} and set(rows[P1]) == {"model", "choice", "order", "counts"} and rows[P1]["model"] == HYDROGEN
    assert rows[P1]["choice"] == TITLES[0] and rows[P1]["order"][:2] == TITLES[:2] and rows[P1]["counts"][0]["title"] == TITLES[0]
    assert out.stat().st_mode & 0o077 == 0
    other = tmp_path / "neon.json"
    command("export", "--model", NEON, str(other))
    assert set(json.loads(other.read_text())) == {P1} and json.loads(other.read_text())[P1]["model"] == NEON


def test_the_export_refuses_inside_actions_inside_a_checkout_and_over_a_file(command, tmp_path, monkeypatch):
    command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1)
    assert command("export", "--model", HYDROGEN, str(rm.ROOT / "revote.json")) == (2, f"[revote_music] refused={old.REFUSE_CHECKOUT}\n")
    out = tmp_path / "rows.json"
    assert command("export", "--model", HYDROGEN, str(out))[0] == 0
    assert command("export", "--model", HYDROGEN, str(out)) == (2, f"[revote_music] refused={old.REFUSE_EXISTS}\n")
    assert command("export", "--model", "gemini-3.8-flash", str(tmp_path / "x.json")) == (2, f"[revote_music] refused={rv.REFUSE_VOTER}\n")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert command("export", "--model", HYDROGEN, str(tmp_path / "b.json")) == (2, f"[revote_music] refused={old.REFUSE_ACTIONS}\n")
    assert not (tmp_path / "b.json").exists() and not (rm.ROOT / "revote.json").exists()


def test_the_revote_changes_nothing_of_the_practice_records_or_the_night_by_measure():
    store = ready()
    before = store.load_run_record(rm.replay_id(P1, 0, True))
    revote(store, deps_of(readers(adds=TITLES[:1])))
    assert store.load_run_record(rm.replay_id(P1, 0, True)) == before and store.load_run_records(kind=rm.PRACTICE_KIND, limit=10) == [before]
    assert roles.MODEL == FLASH and roles.Asked(None)._voter == FLASH
