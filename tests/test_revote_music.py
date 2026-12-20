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
from src.sound import measured, measured_night, roles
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
    return measured_fakes(raw=model, guard=guard or Policy(), store=stored_list(str(TODAY)))[0]


def readers(word="Kiln", adds=(), belongs=(), count=12):
    return Model(readers=[reads(word, adds, belongs)] * count)


def stored(store, day, named, second=0, beside=None, refusals=(), won=None, reason="chosen", scores=None, again_roles="answered", **more):
    """What the practice path stores of an evening, as far as the revote reads it. won is the title that was taken."""
    first = len(named) - second
    ranking = [{"n": n, "score": (scores or {}).get(n - 1, 0.5), "parts": {"named_place": n, **({"look": 2} if n > first else {})}}
               for n in range(1, len(named) + 1)]
    ranking.append({"n": len(named) + 1, "score": 0.1, "parts": {}})
    place = next((n for n, title in enumerate(named, 1) if title == won), len(named) + 1)
    store.save_run_record(rm.replay_id(day, 0, True), {
        "kind": rm.PRACTICE_KIND, "run_id": rm.replay_id(day, 0, True), "date": day, "reason": reason, "titles_named": list(named),
        "written_at": "2026-12-01T10:00:00+00:00", "roles": {name: again_roles for name in roles.AGAIN_READERS} if second else {},
        "looks": 2 if second else 1, "ranking": ranking, "place": place, "held_usd": ["0.02"] * 7,
        "nights_beside": [other for other in EVENINGS if other != day] if beside is None else list(beside),
        "refusals": [{"title": title, "why": "no_stream"} for title in refusals], "passed_over": {"no_stream": len(refusals)} if refusals else {},
        **more})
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
    assert set(record["votes"]) == set(roles.READERS) and set(record["output_tokens"]) == {"4", "5", "6"}
    assert record["held_usd"] == ["0.02"] * 3 and record["cost_usd"] == ["0.02"] * 3 and record["sent"] == 3 and record["clean"] is True
    assert record["order"][:2] == [0, 1] and record["choice"] == 0 and record["reason"] == "revoted" and record["named_count"] == 5
    assert record["counts"][0] == {"place": 0, "votes_adds": 3, "votes_belongs": 3, "refused": 0} and record["counts"][2]["votes_adds"] == 0
    assert record["readers_heard"] == {"first": 3, "second": 0} and record["choice_checked"] is False


def test_the_readers_are_asked_with_the_room_for_the_thinking_of_a_gemini_4_model():
    model = readers()
    revote(ready(), deps_of(model))
    assert {config["max_output_tokens"] for config in model.configs} == {rv.VOTER_TOKENS} and rv.VOTER_TOKENS == 4000


def test_the_record_keeps_places_and_vote_codes_and_no_title_no_quote_and_no_reader_text():
    store = ready(refusals=[TITLES[3]])
    revote(store, deps_of(readers(adds=TITLES[:2], belongs=[TITLES[2]])))
    text = json.dumps(kept(store))
    for private in (*TITLES, *QUOTES.values(), "quote", "title"):
        assert private not in text
    assert kept(store)["votes"]["reader_1"][0] == {"place": 0, "vote": "adds"} and kept(store)["votes"]["reader_1"][2] == {"place": 2, "vote": "belongs"}
    assert kept(store)["votes"]["reader_1"][4] == {"place": 4, "vote": "none"}


def test_the_guard_holds_and_prices_each_call_at_the_chosen_model_s_own_operation():
    for model_name in (HYDROGEN, NEON):
        guard = Policy()
        revote(ready(), deps_of(readers(adds=TITLES[:1]), guard), model=model_name)
        assert guard.operations == [f"generate_content:{model_name}"] * 3


def test_a_stored_evening_that_sent_a_call_or_holds_money_or_did_not_settle_is_not_asked_again():
    for left in ({"sent": 1}, {"held_usd": ["0.02"]}, {"clean": False}):
        store = ready()
        store.save_run_record(rv.revote_id(HYDROGEN, P1), {"kind": rv.KIND, "run_id": rv.revote_id(HYDROGEN, P1), "date": P1, "reason": "started", "held_usd": [], **left})
        before = kept(store)
        model = readers()
        assert revote(store, deps_of(model))["evenings"] == 0 and model.calls == [] and kept(store) == before


def test_a_stored_evening_is_not_asked_again_and_the_other_model_has_a_record_of_its_own():
    store, model = ready(), readers(adds=TITLES[:1], count=30)
    revote(store, deps_of(model))
    before = kept(store)
    assert revote(store, deps_of(model)) == {"evenings": 0, "calls": 0, "stopped": 0} and kept(store) == before and len(model.calls) == 3
    assert revote(store, deps_of(model), model=NEON)["evenings"] == 1 and kept(store, model=NEON)["model"] == NEON and kept(store) == before


def test_an_evening_that_sent_nothing_and_held_nothing_may_be_asked_again_and_the_old_record_is_kept_under_a_key_of_its_own():
    store = ready()
    old_record = {"kind": rv.KIND, "run_id": rv.revote_id(HYDROGEN, P1), "date": P1, "reason": "spend_refused", "held_usd": [], "roles": {"reader_1": "spend_refused"}}
    store.save_run_record(rv.revote_id(HYDROGEN, P1), old_record)
    model = readers(adds=TITLES[:1])
    assert revote(store, deps_of(model)) == {"evenings": 1, "calls": 3, "stopped": 0}
    assert kept(store)["reason"] == "revoted" and len(model.calls) == 3
    tried = store.load_run_record(f"{rv.KIND}:{HYDROGEN}:tried1:{P1}")
    assert tried["reason"] == "spend_refused" and tried["roles"] == {"reader_1": "spend_refused"}
    assert rv.counted(store) == Decimal("0.06") and rv.export_rows(store, HYDROGEN).keys() == {P1}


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
    assert [row["place"] for row in record["votes"]["reader_1b"]] == [5, 6] and [row["place"] for row in record["votes"]["reader_1"]] == [0, 1, 2, 3, 4]
    assert record["order"][:2] == [5, 6] and record["choice"] == 5 and record["readers_heard"] == {"first": 3, "second": 3}


def test_when_a_call_of_the_first_look_was_refused_the_second_look_is_not_asked():
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)
    guard = Policy(allowed=())
    revote(again, deps_of(readers(), guard))
    assert len(guard.operations) == 3 and kept(again)["roles"]["reader_1b"] == "after_refusal"


def test_a_fault_around_the_votes_of_a_one_look_evening_marks_only_the_first_three_readers(monkeypatch):
    def fault(*a, **k):
        raise RuntimeError("fault")

    monkeypatch.setattr(roles.Asked, "votes", fault)
    store = ready()
    revote(store, deps_of(readers()))
    assert kept(store)["roles"] == {name: "error" for name in roles.READERS} and kept(store)["reason"] == "error"


# the decision


def test_the_order_is_decided_by_the_votes_and_the_choice_skips_a_title_that_the_stored_evening_found_refused():
    store = ready(refusals=[TITLES[3]])
    revote(store, deps_of(readers(adds=[TITLES[3], TITLES[1]], belongs=[TITLES[0]])))
    record = kept(store)
    assert record["order"] == [1, 3, 0, 2, 4] and record["choice"] == 1 and record["choice_checked"] is False
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:5], refusals=[TITLES[1], TITLES[3]])
    revote(again, deps_of(readers(adds=[TITLES[3], TITLES[1]], belongs=[TITLES[0]])))
    assert kept(again)["choice"] == 0 and kept(again)["order"][0] == 1


def test_a_title_that_a_reader_refuses_is_not_in_the_order_and_never_the_choice():
    def unfit(prompt):
        nights, titles = shown(prompt)
        return {number: {"night": "none", **({"unfit": "broken"} if title == TITLES[0] else {})} for number, title in titles.items()}

    store = ready()
    revote(store, deps_of(Model(readers=[unfit] * 3)))
    record = kept(store)
    assert 0 not in record["order"] and record["choice"] == 1 and record["counts"][0]["refused"] == 3 and record["refused_by_readers"] == [0]
    assert record["votes"]["reader_1"][0] == {"place": 0, "vote": "unfit"}


def test_a_title_is_taken_refused_or_unchecked_and_only_the_taken_one_is_known_to_pass_the_checks_of_its_tracks():
    store = ready(refusals=[TITLES[2], TITLES[0]], won=TITLES[2])
    revote(store, deps_of(readers(adds=[TITLES[2]])))
    assert kept(store)["choice"] == 2 and kept(store)["choice_checked"] is True
    unchecked = ready(refusals=[TITLES[0]], won=TITLES[1])
    revote(unchecked, deps_of(readers(adds=[TITLES[3]])))
    assert kept(unchecked)["choice"] == 3 and kept(unchecked)["choice_checked"] is False
    silent = stored(practised(InMemoryStateStore()), P1, TITLES[:5], refusals=TITLES[:5], reason="nothing_left")
    revote(silent, deps_of(readers(adds=[TITLES[2]])))
    assert kept(silent)["choice"] == "none" and kept(silent)["order"][0] == 2 and kept(silent)["choice_checked"] is False


def test_a_title_under_the_floor_of_the_ranking_is_refused_though_the_walk_never_reached_it(monkeypatch):
    monkeypatch.setattr(measured, "FLOOR", 0.3)
    store = ready(scores={0: 0.2})
    revote(store, deps_of(readers(adds=TITLES[:2])))
    assert kept(store)["order"][0] == 0 and kept(store)["choice"] == 1


def test_when_no_reader_answered_there_is_no_choice_that_the_model_made():
    down = RuntimeError("down")
    store = ready()
    revote(store, deps_of(Model(readers=[down] * 3)))
    record = kept(store)
    assert record["choice"] == "none" and record["reason"] == "short_of_readers" and set(record["roles"].values()) == {"call_failed"}
    assert record["order"] == [] and rv.export_rows(store, HYDROGEN) == {}


@pytest.mark.parametrize("change", [
    {"refusals": [{"title": "T%d" % n, "why": "x"} for n in range(measured_night.KEEP)], "passed_over": {"x": measured_night.KEEP}},
    {"passed_over": {"no_stream": 3}},
], ids=["as many refusals as the record keeps", "more refusals counted than listed"])
def test_a_record_whose_list_of_refusals_was_cut_is_not_asked(change):
    store = ready()
    record = store.load_run_record(rm.replay_id(P1, 0, True))
    store.save_run_record(rm.replay_id(P1, 0, True), {**record, **change})
    model = readers()
    assert revote(store, deps_of(model))["calls"] == 0 and kept(store)["reason"] == "refusals_cut" and model.calls == []


@pytest.mark.parametrize("change", [{"reason": "error"}, {"reason": "started"}, {"refusals": None}, {"passed_over": None}], ids=["error", "started", "no refusals", "no counts"])
def test_a_practice_evening_that_did_not_finish_is_not_asked(change):
    store = ready()
    record = store.load_run_record(rm.replay_id(P1, 0, True))
    record = {**record, **change}
    store.save_run_record(rm.replay_id(P1, 0, True), {name: value for name, value in record.items() if value is not None})
    model = readers()
    assert revote(store, deps_of(model))["calls"] == 0 and kept(store)["reason"] == "practice_unfinished" and model.calls == []


# money and refusals


def test_the_total_is_hard_and_an_evening_that_cannot_finish_inside_it_is_not_started():
    store = practised(InMemoryStateStore())
    for day in (P1, P2, P3):
        stored(store, day, TITLES[:5])
    deps = deps_of(readers(count=30))
    assert revote(store, deps, [P1, P2, P3], cap="0.18") == {"evenings": 1, "calls": 3, "stopped": old.STOP_CAP}
    assert rv.counted(store) == Decimal("0.06") and kept(store, P2) is None
    assert revote(store, deps, [P2], cap="0.18")["stopped"] == old.STOP_CAP
    assert revote(store, deps, [P2], cap="0.30")["evenings"] == 1 and rv.counted(store) == Decimal("0.12")


def test_the_sum_of_the_total_is_kept_when_the_records_of_the_evenings_are_gone():
    store = practised(InMemoryStateStore())
    for day in (P1, P2):
        stored(store, day, TITLES[:5])
    deps = deps_of(readers(count=30))
    revote(store, deps, [P1])
    store.delete_run_record(rv.revote_id(HYDROGEN, P1))
    assert rv.counted(store) == Decimal("0.06")
    assert revote(store, deps, [P2], cap="0.18")["stopped"] == old.STOP_CAP
    assert revote(store, deps, [P2], cap="0.21")["evenings"] == 1 and rv.counted(store) == Decimal("0.12")


def test_a_call_that_would_pass_the_rest_of_the_total_is_refused_before_it_goes_out_and_the_evening_says_why():
    store = ready()
    model = readers()
    record = rv.revote_evening(store, deps_of(model, Policy(price="0.02")), HYDROGEN, P1, rv.read_source(store, P1, rm.practice_evenings(store)), Decimal("0.05"))
    assert len(model.calls) == 2 and sorted(record["roles"].values()) == ["answered", "answered", "month_limit"]
    assert sum(Decimal(hold) for hold in record["held_usd"]) == Decimal("0.04")
    assert record["reason"] == "month_limit" and record["choice"] == "none" and record["order"] == [] and record["choice_checked"] is False


def test_a_hold_that_fits_the_limit_of_neon_is_refused_for_hydrogen_and_ends_the_run_with_its_reason():
    for model_name, calls, reason in ((NEON, 3, "revoted"), (HYDROGEN, 0, "call_limit")):
        store, model = ready(), readers(adds=TITLES[:1])
        counts = revote(store, deps_of(model, Policy(price="0.05")), model=model_name)
        assert len(model.calls) == calls and kept(store, model=model_name)["reason"] == reason
        assert counts["stopped"] == (0 if calls else old.STOP_REFUSED)
    assert kept(store, model=HYDROGEN)["choice"] == "none" and kept(store, model=HYDROGEN)["order"] == [] and "sent" not in kept(store, model=HYDROGEN)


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


def test_the_limit_of_a_call_is_made_from_the_model_s_own_rates_and_the_room_for_thinking_and_a_full_size_reader_call_fits_it():
    assert (rv.call_limit(HYDROGEN), rv.call_limit(NEON)) == (Decimal("0.0467"), Decimal("0.0933"))
    prompt = roles.reader_prompt([Night("W" * 60, "S " * 150, tuple(("p" * 20 + " ") * 71 for _ in range(7)))] * 3, ["T " + "y" * 60] * 10)
    tokens = len(prompt.encode()) // 4
    for model, (rate_in, rate_out) in ((HYDROGEN, (Decimal("1.50"), Decimal("7.50"))), (NEON, (Decimal("3.00"), Decimal("15.00")))):
        hold = ((tokens + 256) * rate_in + rv.VOTER_TOKENS * rate_out) / 1000000
        assert hold * Decimal("1.1") < rv.call_limit(model)


def test_a_take_down_of_all_jamendo_stops_the_run_before_any_call_and_frees_the_lock():
    store, model = ready(), readers()
    store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"})
    assert revote(store, deps_of(model)) == {"evenings": 0, "calls": 0, "stopped": rv.STOP_WITHDRAWN}
    assert model.calls == [] and kept(store) is None and store.load_run_record(rv.LOCK_ID) is None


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
    stored(store, P1, TITLES[:5], beside=[P3, P2], refusals=[TITLES[4]], won=TITLES[1])
    source = rv.read_source(store, P1, rm.practice_evenings(store))
    assert source.night.day == P1 and [one.day for one in source.beside] == [P3, P2]
    assert source.first == TITLES[:5] and source.second == [] and source.taken == 1 and source.refused == {4}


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


# what the sizes are, before anything is paid


def test_the_dry_run_counts_the_prompts_of_the_readers_and_sends_no_call():
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)
    stored(again, P2, TITLES[:4])
    model = readers()
    seen = []
    deps = deps_of(model)
    lines = rv.dry_lines(again, deps, HYDROGEN, [P1, P2, P3], lambda prompt: seen.append(prompt) or 5000)
    assert model.calls == [] and len(seen) == 9 and all(prompt.startswith(READER) for prompt in seen)
    assert lines[0] == "[revote_music] dry evenings=2 unreadable=1 stored=0 calls=9 largest_tokens=5000 over_limit=0"
    assert lines[1].startswith("[revote_music] dry hold_total=") and kept(again) is None and again.load_run_record(rv.LOCK_ID) is None
    big = rv.dry_lines(again, deps, HYDROGEN, [P2], lambda prompt: 40000)
    assert "calls=3 largest_tokens=40000 over_limit=3" in big[0]


# the command


@pytest.fixture
def command(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv(old.DATES_ENV, raising=False)
    store = ready()
    stored(store, P2, TITLES[:4])
    shared = firestore()
    for name in (P1, P2, P3):
        shared.save_run_record(f"music_practice:{name}", store.load_run_record(f"music_practice:{name}"))
    for name in (P1, P2):
        shared.save_run_record(rm.replay_id(name, 0, True), store.load_run_record(rm.replay_id(name, 0, True)))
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
    assert command("dry", "--model", model, P1) == (2, f"[revote_music] refused={rv.REFUSE_VOTER}\n")
    assert command.deps.raw_client.calls == [] and command.store.load_run_records(kind=rv.KIND, limit=10) == []


@pytest.mark.parametrize("argv, refused", [
    (("run", "--max-usd", "2.01", "--model", HYDROGEN, P1), old.REFUSE_CAP), (("run", "--max-usd", "0", "--model", HYDROGEN, P1), old.REFUSE_CAP),
    (("run", "--max-usd", "nan", "--model", HYDROGEN, P1), old.REFUSE_CAP), (("run", "--max-usd", "1", "--model", HYDROGEN), old.REFUSE_DATES),
    (("run", "--max-usd", "1", "--model", HYDROGEN, "2026-11-24-g100"), old.REFUSE_DATES),
    (("run", "--max-usd", "1", "--model", HYDROGEN, "2026-11-24-g0"), old.REFUSE_DATES)])
def test_a_wrong_total_and_wrong_evenings_are_refused(command, argv, refused):
    assert command(*argv) == (2, f"[revote_music] refused={refused}\n") and command.deps.raw_client.calls == []


def test_the_most_that_the_command_takes_is_two_dollars():
    assert rv.MAX_USD == Decimal("2.00") and rv.MODELS == (HYDROGEN, NEON)


def test_without_a_client_the_paid_run_is_refused(command):
    command.deps.raw_client = None
    assert command("run", "--max-usd", "1", "--model", HYDROGEN, P1) == (2, f"[revote_music] refused={old.REFUSE_CLIENT}\n")
    assert command("dry", "--model", HYDROGEN, P1) == (2, f"[revote_music] refused={old.REFUSE_CLIENT}\n")


def test_the_dry_command_prints_sizes_only_and_asks_nothing(command):
    command.deps.raw_client.models = command.deps.raw_client
    command.deps.raw_client.count_tokens = lambda **kw: type("Counted", (), {"total_tokens": 4321})()
    code, out = command("dry", "--model", NEON, P1, P2)
    assert code == 0 and out.splitlines()[0] == "[revote_music] dry evenings=2 unreadable=0 stored=0 calls=6 largest_tokens=4321 over_limit=0"
    assert command.deps.raw_client.calls == [] and command.store.load_run_records(kind=rv.KIND, limit=10) == []
    for private in ("Road", "Kiln"):
        assert private not in out


def test_a_lock_stops_a_second_start_and_goes_with_its_own_run(command):
    run_record.write_run_record(command.store, rv.LOCK_ID, {"kind": rv.LOCK_ID, "token": "another"})
    assert command("run", "--max-usd", "1", "--model", HYDROGEN, P1)[1].startswith(f"[revote_music] evenings=0 calls=0 stopped={old.STOP_LOCKED}")
    command.store.delete_run_record(rv.LOCK_ID)
    command("run", "--max-usd", "1", "--model", HYDROGEN, P1)
    assert command.store.load_run_record(rv.LOCK_ID) is None


def test_unlock_deletes_the_lock_alone_and_never_in_actions(command, monkeypatch):
    command("run", "--max-usd", "1", "--model", HYDROGEN, P1)
    def lock(minutes):
        moment = (NOON - datetime.timedelta(minutes=minutes)).isoformat()
        command.store.save_run_record(rv.LOCK_ID, {"kind": rv.LOCK_ID, "run_id": rv.LOCK_ID, "token": "dead", "written_at": moment})

    run_record.write_run_record(command.store, rm.LOCK_ID, {"kind": rm.LOCK_ID, "token": "other"})
    for minutes in (1, 99):  # a run that may still be spending: its limit and a margin have not passed
        lock(minutes)
        assert command("unlock") == (2, f"[revote_music] refused={rv.REFUSE_FRESH_LOCK}\n") and command.store.load_run_record(rv.LOCK_ID)
    for bad in ({}, {"written_at": "not a time"}):  # a lock with no time or an unreadable one counts as old: renew always writes a time, so the rule cannot be dodged
        command.store.save_run_record(rv.LOCK_ID, {"kind": rv.LOCK_ID, "run_id": rv.LOCK_ID, "token": "dead", **bad})
        assert command("unlock") == (0, "[revote_music] unlocked=1\n")
    lock(101)
    assert command("unlock") == (0, "[revote_music] unlocked=1\n") and command("unlock") == (0, "[revote_music] unlocked=0\n")
    assert command.store.load_run_record(rm.LOCK_ID) and kept(command.store) is not None
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert command("unlock") == (2, f"[revote_music] refused={old.REFUSE_ACTIONS}\n")


def test_the_export_gives_each_evening_its_model_choice_order_counts_readers_and_check_in_a_private_file(command, tmp_path):
    command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1, P2)
    command("run", "--max-usd", "2.00", "--model", NEON, P1)
    out = tmp_path / "revote.json"
    assert command("export", "--model", HYDROGEN, str(out)) == (0, "[revote_music] evenings=2 dropped=0\n")
    rows = json.loads(out.read_text())
    assert set(rows) == {P1, P2} and set(rows[P1]) == {"model", "choice", "order", "counts", "readers_heard", "choice_checked", "thinking_level"} and rows[P1]["model"] == HYDROGEN
    assert rows[P1]["choice"] == TITLES[0] and rows[P1]["order"][:2] == TITLES[:2] and rows[P1]["counts"][0]["title"] == TITLES[0]
    assert rows[P1]["readers_heard"] == {"first": 3, "second": 0} and rows[P1]["choice_checked"] is False
    assert out.stat().st_mode & 0o077 == 0
    other = tmp_path / "neon.json"
    command("export", "--model", NEON, str(other))
    assert set(json.loads(other.read_text())) == {P1} and json.loads(other.read_text())[P1]["model"] == NEON


def test_the_export_turns_places_into_titles_and_drops_an_evening_whose_practice_record_is_not_the_one_that_was_revoted():
    store = ready()
    revote(store, deps_of(readers(adds=TITLES[:2])))
    assert rv.export_rows(store, HYDROGEN)[P1]["order"][0] == TITLES[0]
    key = rm.replay_id(P1, 0, True)
    record = store.load_run_record(key)
    text = json.dumps(kept(store))
    assert all(title not in text for title in TITLES) and set(kept(store)["practice"]) == {"written_at", "list_sha256"}
    store.save_run_record(key, {**record, "titles_named": ["Other One", *record["titles_named"][1:]]})  # a title swapped, the same length
    assert rv.export_rows(store, HYDROGEN) == {}
    store.save_run_record(key, {**record, "titles_named": record["titles_named"][:4]})
    assert rv.export_rows(store, HYDROGEN) == {}
    store.save_run_record(key, {**record, "written_at": "2026-12-05T10:00:00+00:00"})  # forgotten and run again with the same titles
    assert rv.export_rows(store, HYDROGEN) == {}
    store.save_run_record(key, record)
    assert rv.export_rows(store, HYDROGEN)[P1]["choice"] == TITLES[0]
    store.delete_run_record(key)
    assert rv.export_rows(store, HYDROGEN) == {}


def test_the_export_refuses_inside_actions_inside_a_checkout_and_over_a_file(command, tmp_path, monkeypatch):
    command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1)
    assert command("export", "--model", HYDROGEN, str(rm.ROOT / "revote.json")) == (2, f"[revote_music] refused={old.REFUSE_CHECKOUT}\n")
    out = tmp_path / "rows.json"
    assert command("export", "--model", HYDROGEN, str(out))[0] == 0
    assert command("export", "--model", HYDROGEN, str(out)) == (2, f"[revote_music] refused={old.REFUSE_EXISTS}\n")
    assert command("export", "--model", "gemini-3.8-flash", str(tmp_path / "x.json")) == (2, f"[revote_music] refused={rv.REFUSE_VOTER}\n")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert command("export", "--model", HYDROGEN, str(tmp_path / "b.json")) == (2, f"[revote_music] refused={old.REFUSE_ACTIONS}\n")
    assert command("dry", "--model", HYDROGEN, P1) == (2, f"[revote_music] refused={old.REFUSE_ACTIONS}\n")
    assert not (tmp_path / "b.json").exists() and not (rm.ROOT / "revote.json").exists()


def test_the_revote_changes_nothing_of_the_practice_records_or_the_night_by_measure():
    store = ready()
    before = store.load_run_record(rm.replay_id(P1, 0, True))
    revote(store, deps_of(readers(adds=TITLES[:1])))
    assert store.load_run_record(rm.replay_id(P1, 0, True)) == before and store.load_run_records(kind=rm.PRACTICE_KIND, limit=10) == [before]
    assert roles.MODEL == FLASH and roles.Asked(None)._voter == FLASH and roles.Asked(None)._voter_tokens == roles.TOKENS


# readers that failed, the second look that the night never asked, and the lock


@pytest.mark.parametrize("trouble", [RuntimeError("down"), "cut", "left_out"])
def test_an_evening_with_one_reader_that_failed_is_short_of_readers_and_stops_the_run_and_is_not_exported(trouble):
    from tests.test_sound_choice import reply

    bad = {"cut": reply("{", finish="MAX_TOKENS"), "left_out": {"1": {"night": "none"}}}.get(trouble, trouble)
    store = practised(InMemoryStateStore())
    for day in (P1, P2):
        stored(store, day, TITLES[:5])
    model = Model(readers=[reads("Kiln", adds=TITLES[:2])] * 2 + [bad])
    assert revote(store, deps_of(model), [P1, P2]) == {"evenings": 1, "calls": 3, "stopped": old.STOP_FAILED}
    record = kept(store)
    assert record["reason"] == "short_of_readers" and record["choice"] == "none" and record["order"] == [] and kept(store, P2) is None
    assert rv.export_rows(store, HYDROGEN) == {}


def test_a_call_that_could_not_be_marked_as_sent_stops_the_run_as_not_stored(monkeypatch):
    real = run_record.write_run_record
    monkeypatch.setattr(rv.run_record, "write_run_record", lambda store, key, record: False if record.get("sent") else real(store, key, record))
    store = ready()
    model = readers()
    assert revote(store, deps_of(model))["stopped"] == old.STOP_UNSTORED and model.calls == []


@pytest.mark.parametrize("said, asked", [*((code, False) for code in rv.NOT_SENT), ("answered", True), ("call_failed", True)])
def test_the_second_look_is_voted_only_if_the_night_sent_its_calls(said, asked):
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2, again_roles=said)
    model = readers(adds=TITLES[:1])
    revote(again, deps_of(model))
    record = kept(again)
    assert len(model.calls) == (6 if asked else 3) and record["looks_asked"] == (2 if asked else 1)
    assert set(record["roles"]) == set(roles.READERS) | (set(roles.AGAIN_READERS) if asked else set()) and record["named_count"] == 7
    if not asked:
        assert sorted(record["order"]) == list(range(7)) and record["reason"] == "revoted"


def test_a_practice_record_without_the_roles_of_its_calls_is_not_asked():
    store = ready()
    key = rm.replay_id(P1, 0, True)
    store.save_run_record(key, {name: value for name, value in store.load_run_record(key).items() if name != "roles"})
    assert revote(store, deps_of(readers()))["calls"] == 0 and kept(store)["reason"] == "practice_unfinished"


def test_the_lock_is_written_again_before_each_evening(monkeypatch):
    store = practised(InMemoryStateStore())
    for day in (P1, P2):
        stored(store, day, TITLES[:5])
    writes = []
    real = run_record.write_run_record
    monkeypatch.setattr(rv.run_record, "write_run_record", lambda s, key, record: writes.append(key) or real(s, key, record))
    revote(store, deps_of(readers(count=30)), [P1, P2])
    assert writes.count(rv.LOCK_ID) == 2


def test_an_evening_is_moved_aside_only_when_the_new_reason_differs_from_the_stored_one():
    store = practised(InMemoryStateStore())
    for _ in range(2):
        revote(store, deps_of(readers()), [P1])
    assert kept(store)["reason"] == "no_practice_record" and store.load_run_record(f"{rv.KIND}:{HYDROGEN}:tried1:{P1}") is None
    stored(store, P1, TITLES[:5])
    revote(store, deps_of(readers()), [P1])
    assert kept(store)["reason"] == "revoted" and store.load_run_record(f"{rv.KIND}:{HYDROGEN}:tried1:{P1}")["reason"] == "no_practice_record"


def test_the_record_says_the_floor_and_the_thinking_level_and_the_export_drops_an_evening_whose_floor_changed(monkeypatch):
    guard = Policy()
    guard.ledger.document["providers"]["gemini"]["request_limits"] = {f"generate_content:{HYDROGEN}": {"thinking_level": "medium"}}
    store = ready()
    revote(store, deps_of(readers(adds=TITLES[:1]), guard))
    assert kept(store)["floor"] is None and kept(store)["thinking_level"] == "medium"
    assert rv.export_rows(store, HYDROGEN)[P1]["thinking_level"] == "medium"
    monkeypatch.setattr(measured, "FLOOR", 0.3)
    assert rv.export_rows(store, HYDROGEN) == {}


def test_a_policy_that_cannot_be_read_gives_no_thinking_level():
    store = ready()
    revote(store, deps_of(readers()))
    assert kept(store)["thinking_level"] is None


def test_the_dry_run_looks_at_the_withdrawals_first(command):
    command.store.save_run_record("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn", "run_id": "withdrawn:all-jamendo"})
    assert command("dry", "--model", HYDROGEN, P1)[1] == f"[revote_music] dry stopped={rv.STOP_WITHDRAWN}\n"


def test_a_run_that_stopped_names_why_in_plain_words(command, monkeypatch):
    monkeypatch.setattr(old, "month_ceiling", lambda now: Decimal("1.1"))
    code, out = command("run", "--max-usd", "1", "--model", HYDROGEN, P1)
    assert code == 1 and out.splitlines()[0] == f"[revote_music] evenings=0 calls=0 stopped={old.STOP_MONTH}" and "[revote_music] stopped_because=month_ceiling" in out


# a second review: a failed first look, a lost lock, the room of a one-look night

def test_a_first_look_with_a_reader_that_did_not_answer_gives_no_second_look():
    from tests.test_sound_choice import reply

    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)
    model = Model(readers=[reads("Kiln", adds=TITLES[:2])] * 5 + [reply("{", finish="MAX_TOKENS")])
    assert revote(again, deps_of(model)) == {"evenings": 1, "calls": 3, "stopped": old.STOP_FAILED}
    record = kept(again)
    assert len(model.calls) == 3 and record["reason"] == "short_of_readers" and record["order"] == []
    assert {record["roles"][name] for name in roles.AGAIN_READERS} == {"after_failure"}


def test_after_a_call_that_could_not_be_marked_no_further_call_goes_out_and_the_count_of_sent_calls_stays_right(monkeypatch):
    real = run_record.write_run_record
    monkeypatch.setattr(rv.run_record, "write_run_record", lambda store, key, record: False if record.get("sent") == 2 else real(store, key, record))
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)
    model = readers()
    assert revote(again, deps_of(model))["stopped"] == old.STOP_UNSTORED
    assert len(model.calls) == 1 and kept(again)["sent"] == 1


def test_a_run_whose_lock_was_taken_mid_evening_sends_no_further_call_and_leaves_the_other_lock():
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)

    def takes(prompt):
        again.save_run_record(rv.LOCK_ID, {"kind": rv.LOCK_ID, "token": "second-run", "written_at": NOON.isoformat()})
        return reads("Kiln", adds=TITLES[:2])(prompt)

    model = Model(readers=[takes] * 12)
    assert revote(again, deps_of(model))["stopped"] == old.STOP_UNSTORED
    assert len(model.calls) <= 3 and again.load_run_record(rv.LOCK_ID)["token"] == "second-run"


def test_the_lock_is_renewed_only_while_it_is_still_this_run_s_and_a_failed_renewal_stops_the_run_as_not_stored():
    store = ready()
    real, loads = store.load_run_record, []

    def load(key):
        found = real(key)
        if key == rv.LOCK_ID:
            loads.append(1)
            if len(loads) == 1:  # the check at the start of the evening passed; now another run takes the lock
                store.save_run_record(rv.LOCK_ID, {"kind": rv.LOCK_ID, "token": "second-run", "written_at": NOON.isoformat()})
        return found

    store.load_run_record = load
    model = readers()
    assert revote(store, deps_of(model)) == {"evenings": 0, "calls": 0, "stopped": old.STOP_UNSTORED}
    assert model.calls == [] and real(rv.LOCK_ID)["token"] == "second-run"


def test_a_night_whose_second_look_was_never_sent_needs_room_for_three_calls_only():
    again = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2, again_roles="no_time")
    model = readers(adds=TITLES[:1])
    assert revote(again, deps_of(model), cap=str(rv.call_limit(HYDROGEN) * 3)) == {"evenings": 1, "calls": 3, "stopped": 0}
    sent = stored(practised(InMemoryStateStore()), P1, TITLES[:7], second=2)
    assert revote(sent, deps_of(readers()), cap=str(rv.call_limit(HYDROGEN) * 3))["stopped"] == old.STOP_CAP


def test_no_second_look_when_the_stored_evening_has_no_titles_for_it_even_if_its_roles_say_so():
    store = ready(roles={name: "answered" for name in roles.AGAIN_READERS})
    assert rv.read_source(store, P1, rm.practice_evenings(store)).second_asked is False


def test_a_record_moved_aside_is_left_out_of_the_report_and_the_export_but_its_money_counts_toward_the_total():
    store = ready()
    key = f"{rv.KIND}:{HYDROGEN}:tried1:{P1}"
    store.save_run_record(key, {"kind": rv.KIND, "run_id": key, "date": P1, "model": HYDROGEN, "reason": "started", "held_usd": ["0.5"], "sent": 1})
    assert rv._stored(store) == [] and rv.counted(store) == Decimal("0.5")
    assert rv.export_rows(store, HYDROGEN) == {} and not any("0.5" in line for line in rv.report_lines(store, [P1], HYDROGEN))
    assert revote(store, deps_of(readers()), cap="0.5")["stopped"] == old.STOP_CAP  # the room is the total less what was held, moved aside or not


def test_the_export_says_how_many_evenings_it_dropped_and_why(command, tmp_path):
    command("run", "--max-usd", "2.00", "--model", HYDROGEN, P1, P2)
    key = rm.replay_id(P1, 0, True)
    record = command.store.load_run_record(key)
    command.store.save_run_record(key, {**record, "titles_named": ["Other One", *record["titles_named"][1:]]})
    command.store.delete_run_record(rm.replay_id(P2, 0, True))
    assert command("export", "--model", HYDROGEN, str(tmp_path / "out.json")) == (
        0, "[revote_music] evenings=0 dropped=2\n[revote_music] dropped_because practice_gone=1 titles_changed=1\n")


def test_unlock_deletes_only_a_lock_that_it_found(command, monkeypatch):
    deleted = []
    real = command.store.delete_run_record
    monkeypatch.setattr(command.store, "delete_run_record", lambda key: deleted.append(key) or real(key))
    assert command("unlock") == (0, "[revote_music] unlocked=0\n") and deleted == []
    command.store.save_run_record(rv.LOCK_ID, {"kind": rv.LOCK_ID, "run_id": rv.LOCK_ID, "token": "dead", "written_at": (NOON - datetime.timedelta(minutes=101)).isoformat()})
    assert command("unlock") == (0, "[revote_music] unlocked=1\n") and deleted == [rv.LOCK_ID]


@pytest.mark.parametrize("figure, ceiling", [(None, Decimal("27")), (Decimal("1"), None)])
def test_a_month_figure_or_ceiling_that_cannot_be_read_stops_the_run_before_any_call(monkeypatch, figure, ceiling):
    monkeypatch.setattr(old, "month_figure", lambda guard, today: figure)
    monkeypatch.setattr(old, "month_ceiling", lambda now: ceiling)
    model = readers()
    assert revote(ready(), deps_of(model)) == {"evenings": 0, "calls": 0, "stopped": old.STOP_MONTH} and model.calls == []


@pytest.mark.parametrize("seconds, runs", [(0, True), (60 * 85 - 1, True), (60 * 85, False)])
def test_the_time_limit_of_the_run_is_checked_against_the_clock_it_was_given(seconds, runs):
    ticks = iter([0, seconds])  # the start of the run, then the start of the evening
    model = readers(adds=TITLES[:1])
    counts = revote(ready(), deps_of(model), max_minutes=Decimal("85"), clock=lambda: next(ticks))
    assert counts == ({"evenings": 1, "calls": 3, "stopped": 0} if runs else {"evenings": 0, "calls": 0, "stopped": old.STOP_TIME})
    assert len(model.calls) == (3 if runs else 0)
