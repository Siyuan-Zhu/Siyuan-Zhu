"""The night's entry and the replay on the repository's real guard with a memory ledger. Fakes only."""
from __future__ import annotations

import datetime
import threading
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts import choose_music as cm
from scripts import replay_music_choice as rp
from src.sound.limits import CALL_USD
from src.state_store import InMemoryStateStore
from src.zeitgeist.own_group import ClosableStore
from src.zeitgeist import run_record
from tests.test_choose_music import DAY, FakeJamendo, Pushed, catalogue_store, embed, reason, record, seed
from tests.test_sound_choice import POSTS, reading
from tests.test_sound_night_guard import Raw as GuardRaw
from tests.test_sound_night_guard import answer, real_guard

D = Decimal


@pytest.fixture(autouse=True)
def a_month_in_which_the_replay_may_spend(monkeypatch):
    # The real guard's ledger stands in October, when month_ceiling allows nothing. It has tests of its own in
    # test_replay_music_choice.py; here one fixed ceiling takes its place.
    monkeypatch.setattr(rp, "month_ceiling", lambda now: D("22.00"))


class StepRaw(GuardRaw):
    """A raw client that answers each of the three calls by its prompt, whatever order the starts reach it."""

    def __init__(self, error=None):
        super().__init__([])
        self.error = error
        self._lock = threading.Lock()

    def generate_content(self, **kwargs):
        with self._lock:
            self.sent.append(kwargs)
        if self.error is not None:
            raise self.error
        text = kwargs["contents"]
        if "numbered list of music titles" in text:
            return answer({"titles": [1]}, 4500)
        if "candidates" in text:
            return answer({"pick": 1, "why": "ok"})
        with self._lock:
            self.readings = getattr(self, "readings", 0) + 1
        return answer(reading(unsaid=f"People are waiting for something to give ({self.readings})."))


def real_deps(raw=None, guard=None, day=DAY, jamendo=None):
    guard = guard or real_guard()
    return SimpleNamespace(raw_client=raw or StepRaw(), base_guard=guard, catalogue_store=catalogue_store(day),
                           embed=embed, model="m", revision="r", jamendo=jamendo or FakeJamendo(),
                           join=lambda d: "no_join", clock=lambda: 0.0)


class MeetingStore(InMemoryStateStore):
    """Holds each reader of one record until both have read it, so two starts see the record absent together."""

    def __init__(self, watched):
        super().__init__()
        self.watched, self.gate = watched, threading.Barrier(2)

    def load_run_record(self, run_id):
        found = super().load_run_record(run_id)
        if run_id == self.watched:
            try:
                self.gate.wait(2)
            except threading.BrokenBarrierError:
                pass
        return found


def test_two_starts_at_once_make_three_calls_and_the_month_counts_them_once(tmp_path):
    store = MeetingStore(cm.run_id(DAY))
    seed(store)
    made = real_deps()
    lines = []

    def start():
        lines.append(cm.run_night(DAY, store, lambda: made, root=tmp_path, push=Pushed()))

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    reasons = sorted(line.split()[0] for line in lines)
    stored = [D(hold) for r in store.load_run_records(kind="soundtrack", limit=50) for hold in r["held_usd"]]
    reserved = made.base_guard.ledger.mutate(lambda document: len(document["reservations"]))
    assert len(made.raw_client.sent) == 3 and reserved == 3 and len(stored) == 3 and sum(stored) <= D("0.15")
    assert reasons == ["soundtrack=already_tried", "soundtrack=chosen"]


def test_an_abandoned_worker_cannot_create_the_record_after_the_store_is_closed():
    store = ClosableStore(InMemoryStateStore())
    store.close()
    with pytest.raises(RuntimeError):
        store.create_run_record(cm.run_id(DAY), {"kind": "soundtrack"})


class MeetingReplayStore(InMemoryStateStore):
    """Holds each reader of the replay's records until both have read them."""

    def __init__(self):
        super().__init__()
        self.gate = threading.Barrier(2)

    def load_run_records(self, *, kind=None, limit=50):
        found = super().load_run_records(kind=kind, limit=limit)
        if kind == rp.KIND:
            try:
                self.gate.wait(1)
            except threading.BrokenBarrierError:
                pass
        return found


def test_two_replays_at_once_stay_inside_one_total(tmp_path):
    day1, day2 = "2026-12-05", "2026-12-06"
    store = MeetingReplayStore()
    seed(store, day1)
    seed(store, day2)
    made = real_deps()
    results = []

    def start():
        results.append(rp.run_replay(store, made, [day1, day2], max_usd=D("0.15"), today=TODAY))

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    reserved = made.base_guard.ledger.mutate(lambda document: len(document["reservations"]))
    stored = sum((D(hold) for r in store.load_run_records(kind=rp.KIND, limit=50) for hold in r["held_usd"]), D(0))
    assert reserved == 3 and stored <= D("0.15") and sum(r["nights"] for r in results) == 1


def test_a_replay_leaves_no_lock_behind_so_a_later_start_can_go_on():
    store = MeetingReplayStore()
    store.gate.abort()
    seed(store, "2026-12-05")
    rp.run_replay(store, real_deps(), ["2026-12-05"], max_usd=D("0.15"), today=datetime.date(2026, 12, 19))
    assert store.load_run_record(rp.LOCK_ID) is None


DAYS = ["2026-12-05", "2026-12-06", "2026-12-07"]
TODAY = datetime.date(2026, 10, 19)


def test_a_guard_refusal_stops_the_replay_and_does_not_use_up_the_nights():
    store = InMemoryStateStore()
    for day in DAYS:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])
    refused = real_deps(guard=real_guard("1.10"))
    counts = rp.run_replay(store, refused, DAYS, max_usd=D("1.25"), today=TODAY)
    assert counts == {"nights": 1, "calls": 0, "stopped": rp.STOP_REFUSED} and refused.raw_client.sent == []
    later = real_deps()
    again = rp.run_replay(store, later, DAYS, max_usd=D("1.25"), today=TODAY)
    assert again == {"nights": 3, "calls": 9, "stopped": 0} and len(later.raw_client.sent) == 9


def one_night(tmp_path, made):
    store = InMemoryStateStore()
    seed(store)
    line = cm.run_night(DAY, store, lambda: made, root=tmp_path, push=Pushed())
    return line, store


def test_a_provider_error_on_the_first_call_stays_call_failed_on_the_real_guard(tmp_path):
    made = real_deps(raw=StepRaw(error=RuntimeError("503")))
    line, store = one_night(tmp_path, made)
    assert line.split()[0] == "soundtrack=call_failed" and "tell_owner" not in record(store)


class RefusingAtReservation:
    """The real guard, except that the reservation itself is refused after the admission."""

    def __init__(self, guard):
        self._guard = guard

    def invoke_prepared_genai(self, *args, **kwargs):
        from src.zeitgeist.spend_guard import SpendBlocked
        raise SpendBlocked("no room")

    def __getattr__(self, name):
        return getattr(self._guard, name)


def test_a_refusal_at_the_reservation_stays_spend_refused_on_the_real_guard(tmp_path):
    made = real_deps(guard=RefusingAtReservation(real_guard()))
    line, store = one_night(tmp_path, made)
    assert line.split()[:2] == ["soundtrack=spend_refused", "calls=1"] and "tell_owner" not in record(store)


class FreezingJamendo(FakeJamendo):
    """Freezes the ledger between the second call and the third, as a reply that used more than admitted does."""

    def __init__(self, guard):
        super().__init__()
        self.guard = guard

    def live_track(self, track_id):
        self.guard.ledger.mutate(lambda document: document.update(reconciliation_required=True) or True)
        return super().live_track(track_id)


def test_a_frozen_ledger_is_still_ledger_not_clean_on_the_real_guard(tmp_path):
    guard = real_guard()
    made = real_deps(guard=guard, jamendo=FreezingJamendo(guard))
    line, store = one_night(tmp_path, made)
    assert line.split()[0] == "soundtrack=ledger_not_clean" and record(store)["tell_owner"] is True


def reservations(made):
    return made.base_guard.ledger.mutate(lambda document: len(document["reservations"]))


class StaleStore(InMemoryStateStore):
    """The first read of the night's record finds nothing, as a start that began before another one ended would."""

    def __init__(self, watched):
        super().__init__()
        self.watched, self.stale = watched, True

    def load_run_record(self, run_id):
        found = super().load_run_record(run_id)
        if run_id == self.watched and self.stale:
            self.stale = False
            return None
        return found


def test_a_start_that_did_not_make_the_record_cannot_replace_it_with_its_own_end(tmp_path):
    store = StaleStore(cm.run_id(DAY))
    seed(store)
    finished = {"record_schema": 1, "kind": "soundtrack", "date": DAY, "reason": "chosen", "held_usd": ["0.03"],
                "written_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    assert run_record.write_run_record(store, cm.run_id(DAY), finished)
    for key in list(store._evidence_archive):
        if key.endswith(":published:0"):
            del store._evidence_archive[key]
    made = real_deps()
    line = cm.run_night(DAY, store, lambda: made, root=tmp_path, push=Pushed())
    assert reason(line) == "archive_missing" and record(store)["reason"] == "chosen" and made.raw_client.sent == []


class NoCreateStore(InMemoryStateStore):
    """A store that cannot make a record that is not there yet."""

    def __init__(self, refuse):
        super().__init__()
        self.refuse = refuse

    def create_run_record(self, run_id, document):
        if run_id == self.refuse:
            raise OSError("not stored")
        return super().create_run_record(run_id, document)


def test_a_start_whose_record_was_not_stored_makes_no_call_and_ends_in_error(tmp_path):
    store = NoCreateStore(cm.run_id(DAY))
    seed(store)
    made = real_deps()
    line = cm.run_night(DAY, store, lambda: made, root=tmp_path, push=Pushed())
    assert reason(line) == "error" and made.raw_client.sent == [] and reservations(made) == 0


def test_a_replay_whose_lock_was_not_stored_makes_no_call_and_stops(tmp_path):
    store = NoCreateStore(rp.LOCK_ID)
    seed(store, "2026-12-05")
    made = real_deps()
    counts = rp.run_replay(store, made, ["2026-12-05"], max_usd=D("0.15"), today=datetime.date(2026, 12, 19))
    assert counts == {"nights": 0, "calls": 0, "stopped": rp.STOP_UNSTORED}
    assert made.raw_client.sent == [] and reservations(made) == 0


class OrderStore(InMemoryStateStore):
    def __init__(self):
        super().__init__()
        self.operations = []

    def save_run_record(self, run_id, document):
        self.operations.append(("save", run_id))
        super().save_run_record(run_id, document)

    def delete_run_record(self, run_id):
        self.operations.append(("delete", run_id))
        super().delete_run_record(run_id)


def test_forget_saves_the_kept_sum_before_it_deletes_any_night():
    store = OrderStore()
    for day in ("2026-12-05", "2026-12-06"):
        run_record.write_run_record(store, rp.replay_id(day), {"kind": rp.KIND, "date": day, "held_usd": ["0.03"]})
    store.operations.clear()
    assert rp.forget(store) == 2
    assert store.operations[0] == ("save", rp.KEPT_ID)
    assert {kind for kind, _ in store.operations[1:]} == {"delete"}


def test_the_store_is_closed_after_the_timeout_so_a_worker_left_behind_changes_nothing(tmp_path):
    store = InMemoryStateStore()
    seed(store)
    made = real_deps()
    release = threading.Event()

    def slow():
        release.wait(5)
        return made

    line = cm.run_night(DAY, store, slow, root=tmp_path, push=Pushed(), total_seconds=0.2)
    before = record(store)
    release.set()
    time.sleep(0.5)
    assert reason(line) == "timeout" and before["reason"] == "timeout"
    assert record(store) == before and made.raw_client.sent == [] and reservations(made) == 0


class SwappingJamendo(FakeJamendo):
    """While a replay runs, the lock is removed and another run takes it."""

    def __init__(self, store):
        super().__init__()
        self.store = store

    def live_track(self, track_id):
        self.store.delete_run_record(rp.LOCK_ID)
        self.store.create_run_record(rp.LOCK_ID, {"kind": rp.LOCK_ID, "token": "another run"})
        return super().live_track(track_id)


def test_a_replay_deletes_only_the_lock_that_holds_its_own_token():
    store = InMemoryStateStore()
    seed(store, "2026-12-05")
    own = {}
    original = store.create_run_record

    def spy(run_id, document):
        if run_id == rp.LOCK_ID:
            own.setdefault("token", document.get("token"))
        return original(run_id, document)

    store.create_run_record = spy
    rp.run_replay(store, real_deps(jamendo=SwappingJamendo(store)), ["2026-12-05"], max_usd=D("0.15"), today=TODAY)
    assert own["token"] and own["token"] != "another run"
    assert store.load_run_record(rp.LOCK_ID)["token"] == "another run"


def test_the_replay_stops_after_two_failed_nights_in_a_row_and_does_not_use_up_the_others():
    store = InMemoryStateStore()
    for day in DAYS:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])
    broken = real_deps(raw=StepRaw(error=RuntimeError("503")))
    counts = rp.run_replay(store, broken, DAYS, max_usd=D("1.25"), today=TODAY)
    assert counts == {"nights": 2, "calls": 2, "stopped": rp.STOP_FAILED}
    assert store.load_run_record(rp.replay_id(DAYS[2])) is None


def test_one_failed_night_between_good_ones_does_not_stop_the_replay():
    store = InMemoryStateStore()
    for day in DAYS:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])

    class FailsOnce(StepRaw):
        def generate_content(self, **kwargs):
            if not self.sent:
                self.error = RuntimeError("503")
            else:
                self.error = None
            return super().generate_content(**kwargs)

    counts = rp.run_replay(store, real_deps(raw=FailsOnce()), DAYS, max_usd=D("1.25"), today=TODAY)
    assert counts["nights"] == 3 and counts["stopped"] == 0


def test_a_night_whose_request_is_the_same_as_an_earlier_one_is_judged_on_its_own_reservations():
    store = InMemoryStateStore()
    for day in DAYS[:2]:
        seed(store, day)
    made = real_deps()
    counts = rp.run_replay(store, made, DAYS[:2], max_usd=D("1.25"), today=TODAY)
    assert counts == {"nights": 2, "calls": 6, "stopped": 0}
    assert [store.load_run_record(rp.replay_id(day))["clean"] for day in DAYS[:2]] == [True, True]


def test_a_night_refused_at_the_reservation_with_nothing_sent_runs_again_and_keeps_no_old_hold():
    store = InMemoryStateStore()
    seed(store, DAYS[0])
    refused = real_deps(guard=RefusingAtReservation(real_guard()))
    first = rp.run_replay(store, refused, DAYS[:1], max_usd=D("1.25"), today=TODAY)
    stored = store.load_run_record(rp.replay_id(DAYS[0]))
    assert first == {"nights": 1, "calls": 1, "stopped": rp.STOP_REFUSED} and stored["reason"] == "spend_refused"
    later = real_deps()
    again = rp.run_replay(store, later, DAYS[:1], max_usd=D("1.25"), today=TODAY)
    final = store.load_run_record(rp.replay_id(DAYS[0]))
    assert again["nights"] == 1 and len(later.raw_client.sent) == 3 and final["reason"] == "chosen"
    assert len(final["held_usd"]) == 3


class RefusingTheSecondReservation(RefusingAtReservation):
    """The first call goes through; the reservation of the second is refused."""

    def __init__(self, guard):
        super().__init__(guard)
        self.invoked = 0

    def invoke_prepared_genai(self, *args, **kwargs):
        self.invoked += 1
        if self.invoked == 2:
            return super().invoke_prepared_genai(*args, **kwargs)
        return self._guard.invoke_prepared_genai(*args, **kwargs)


def test_a_day_whose_first_call_was_answered_is_not_sent_again_after_a_refusal_at_the_second():
    store = InMemoryStateStore()
    seed(store, DAYS[0])
    first_made = real_deps(guard=RefusingTheSecondReservation(real_guard()))
    first = rp.run_replay(store, first_made, DAYS[:1], max_usd=D("1.25"), today=TODAY)
    stored = store.load_run_record(rp.replay_id(DAYS[0]))
    assert first["stopped"] == rp.STOP_REFUSED and stored["reason"] == "spend_refused" and len(first_made.raw_client.sent) == 1
    again_made = real_deps()
    again = rp.run_replay(store, again_made, DAYS[:1], max_usd=D("1.25"), today=TODAY)
    assert again["nights"] == 0 and again_made.raw_client.sent == []


class FreezingAfterTheFirstReply(StepRaw):
    """The first reply uses more than was admitted: the ledger asks for a reconciliation."""

    def __init__(self, guard):
        super().__init__()
        self.guard = guard

    def generate_content(self, **kwargs):
        reply = super().generate_content(**kwargs)
        if len(self.sent) == 1:
            self.guard.ledger.mutate(lambda document: document.update(reconciliation_required=True) or True)
        return reply


def test_a_day_that_ended_with_a_frozen_ledger_is_not_sent_again_after_the_ledger_is_settled():
    store = InMemoryStateStore()
    seed(store, DAYS[0])
    guard = real_guard()
    frozen = real_deps(raw=FreezingAfterTheFirstReply(guard), guard=guard)
    first = rp.run_replay(store, frozen, DAYS[:1], max_usd=D("1.25"), today=TODAY)
    stored = store.load_run_record(rp.replay_id(DAYS[0]))
    assert stored["reason"] == "spend_refused" and stored["clean"] is False and first["stopped"] == rp.STOP_HOLD
    guard.ledger.mutate(lambda document: document.update(reconciliation_required=False) or True)
    again_made = real_deps(guard=guard)
    again = rp.run_replay(store, again_made, DAYS[:1], max_usd=D("1.25"), today=TODAY)
    assert again["nights"] == 0 and again_made.raw_client.sent == []


class BetweenDays(FakeJamendo):
    """Does something to the store during the first night, as another start or an unlock would."""

    def __init__(self, act):
        super().__init__()
        self.act, self.done = act, False

    def live_track(self, track_id):
        if not self.done:
            self.done = True
            self.act()
        return super().live_track(track_id)


def test_a_replay_stops_before_the_next_day_when_its_lock_is_no_longer_its_own():
    store = InMemoryStateStore()
    for day in DAYS[:2]:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])

    def another_start_takes_the_lock():
        store.delete_run_record(rp.LOCK_ID)
        store.create_run_record(rp.LOCK_ID, {"kind": rp.LOCK_ID, "token": "another run"})

    made = real_deps(jamendo=BetweenDays(another_start_takes_the_lock))
    counts = rp.run_replay(store, made, DAYS[:2], max_usd=D("1.25"), today=TODAY)
    assert counts == {"nights": 1, "calls": 3, "stopped": rp.STOP_LOCKED} and len(made.raw_client.sent) == 3


def test_a_replay_reads_the_sum_again_before_each_day_so_another_start_s_holds_count():
    store = InMemoryStateStore()
    for day in DAYS[:2]:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])

    def another_start_holds_money():
        run_record.write_run_record(store, rp.replay_id("2026-11-01"), {
            "kind": rp.KIND, "date": "2026-11-01", "reason": "chosen", "held_usd": ["1.20"],
            "written_at": "2026-12-19T01:00:00+00:00"})

    made = real_deps(jamendo=BetweenDays(another_start_holds_money))
    counts = rp.run_replay(store, made, DAYS[:2], max_usd=D("1.25"), today=TODAY)
    assert counts == {"nights": 1, "calls": 3, "stopped": rp.STOP_CAP} and len(made.raw_client.sent) == 3


class MonthFigure:
    """The real guard, but with the month's figure the shared ledger reports set by the test: the real ledger refuses
    to run at all with cash on it, so a figure that high cannot be put there."""

    def __init__(self, guard, figure, month="2026-10"):
        self._guard, self.figure, self.month = guard, figure, month

    def snapshot(self):
        return {**self._guard.snapshot(), "cash_exposure_usd": str(self.figure), "month": self.month}

    def __getattr__(self, name):
        return getattr(self._guard, name)


def month_replay(guard, cap="0.15", days=1, jamendo=None, figures=None):
    store = InMemoryStateStore()
    for day in DAYS[:days]:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])
    made = real_deps(guard=guard, jamendo=jamendo)
    counts = rp.run_replay(store, made, DAYS[:days], max_usd=D(cap), today=TODAY, figures=figures)
    return counts, made


def test_the_month_figure_is_read_from_the_real_guard_and_a_replay_runs_when_it_is_low():
    figures = []
    counts, made = month_replay(real_guard(), figures=figures)
    assert counts == {"nights": 1, "calls": 3, "stopped": 0} and figures == [D("0")]


def test_a_replay_may_bring_the_month_to_exactly_22_usd():
    figures = []
    counts, made = month_replay(MonthFigure(real_guard(), "21.85"), figures=figures)
    assert counts == {"nights": 1, "calls": 3, "stopped": 0} and figures == [D("21.85")]


def test_a_replay_that_would_bring_the_month_one_cent_above_22_usd_does_not_start():
    figures = []
    counts, made = month_replay(MonthFigure(real_guard(), "21.86"), figures=figures)
    assert counts == {"nights": 0, "calls": 0, "stopped": rp.STOP_MONTH} and made.raw_client.sent == []
    assert figures == [D("21.86")]


class UnreadableLedger:
    def __init__(self, guard):
        self._guard = guard

    def snapshot(self):
        raise OSError("ledger down")

    def __getattr__(self, name):
        return getattr(self._guard, name)


def test_a_ledger_that_cannot_be_read_stops_the_replay_before_any_call():
    figures = []
    counts, made = month_replay(UnreadableLedger(real_guard()), figures=figures)
    assert counts == {"nights": 0, "calls": 0, "stopped": rp.STOP_MONTH} and made.raw_client.sent == [] and figures == [None]


def test_a_ledger_of_another_month_stops_the_replay_before_any_call():
    counts, made = month_replay(MonthFigure(real_guard(), "1.00", month="2026-09"))
    assert counts == {"nights": 0, "calls": 0, "stopped": rp.STOP_MONTH} and made.raw_client.sent == []


def test_a_figure_that_rises_between_two_days_because_an_edition_ran_stops_the_replay_before_the_second():
    guard = MonthFigure(real_guard(), "20.00")

    def an_edition_ran():
        guard.figure = "22.50"

    figures = []
    counts, made = month_replay(guard, cap="1.00", days=2, jamendo=BetweenDays(an_edition_ran), figures=figures)
    assert counts == {"nights": 1, "calls": 3, "stopped": rp.STOP_MONTH} and len(made.raw_client.sent) == 3
    assert figures == [D("20.00"), D("22.50")]


def seeded(day=DAYS[0]):
    store = InMemoryStateStore()
    seed(store, day, posts=[f"{post} ({day})" for post in POSTS])
    return store


def replay_once(store, made):
    return rp.run_replay(store, made, DAYS[:1], max_usd=D("1.25"), today=TODAY)


def assert_never_asked_again(store):
    stored = store.load_run_record(rp.replay_id(DAYS[0]))
    assert stored["sent"] >= 1
    later = real_deps()
    assert replay_once(store, later)["nights"] == 0 and later.raw_client.sent == []
    return stored


class LedgerWriteFailsAfterTheReply:
    """The real guard, except that after the reply has come the ledger cannot be written."""

    def __init__(self, guard):
        self._guard = guard

    def invoke_prepared_genai(self, *args, **kwargs):
        from src.zeitgeist.spend_guard import SpendBlocked
        self._guard.invoke_prepared_genai(*args, **kwargs)
        raise SpendBlocked("ledger write failed")

    def __getattr__(self, name):
        return getattr(self._guard, name)


def test_a_day_whose_first_call_was_sent_and_whose_ledger_write_then_failed_is_never_asked_again():
    store = seeded()
    first = real_deps(guard=LedgerWriteFailsAfterTheReply(real_guard()))
    replay_once(store, first)
    assert len(first.raw_client.sent) == 1 and store.load_run_record(rp.replay_id(DAYS[0]))["reason"] == "spend_refused"
    assert_never_asked_again(store)


class ClosingTheMonthAfterTheFirstReply(StepRaw):
    """The ledger moves on to the next month once the first reply has come."""

    def __init__(self, guard):
        super().__init__()
        self.guard = guard

    def generate_content(self, **kwargs):
        reply = super().generate_content(**kwargs)
        if len(self.sent) == 1:
            self.guard.ledger.mutate(lambda document: document.update(month="2026-11") or True)
        return reply


def test_a_day_whose_ledger_closes_for_the_new_month_after_call_1_is_never_asked_again():
    store = seeded()
    guard = real_guard()
    first = real_deps(raw=ClosingTheMonthAfterTheFirstReply(guard), guard=guard)
    replay_once(store, first)
    assert len(first.raw_client.sent) == 1
    assert_never_asked_again(store)


class AnsweringWithoutFigures(StepRaw):
    """The first reply carries no usage figures."""

    def generate_content(self, **kwargs):
        reply = super().generate_content(**kwargs)
        if len(self.sent) == 1:
            reply.usage_metadata = None
        return reply


def test_a_day_answered_without_usage_figures_and_then_refused_is_never_asked_again_and_counts_its_full_hold():
    store = seeded()
    first = real_deps(raw=AnsweringWithoutFigures(), guard=RefusingTheSecondReservation(real_guard()))
    replay_once(store, first)
    stored = assert_never_asked_again(store)
    assert len(first.raw_client.sent) == 1 and len(stored["held_usd"]) >= 1
    assert rp._held(stored) == sum((D(hold) for hold in stored["held_usd"]), D(0)) and rp._held(stored) > D("0.04")


class NoRoomForTheSentMark(InMemoryStateStore):
    """Cannot save a night's record once it says a call was sent."""

    def save_run_record(self, run_id, document):
        if document.get("sent"):
            raise OSError("store down")
        return super().save_run_record(run_id, document)


def test_when_the_sent_record_cannot_be_saved_the_call_does_not_leave():
    store = NoRoomForTheSentMark()
    seed(store, DAYS[0], posts=[f"{post} ({DAYS[0]})" for post in POSTS])
    made = real_deps()
    counts = replay_once(store, made)
    assert made.raw_client.sent == [] and counts["stopped"] == rp.STOP_UNSTORED


def test_a_replay_stops_before_the_next_day_when_its_lock_is_gone():
    store = InMemoryStateStore()
    for day in DAYS[:2]:
        seed(store, day, posts=[f"{post} ({day})" for post in POSTS])
    made = real_deps(jamendo=BetweenDays(lambda: store.delete_run_record(rp.LOCK_ID)))
    counts = rp.run_replay(store, made, DAYS[:2], max_usd=D("1.25"), today=TODAY)
    assert counts == {"nights": 1, "calls": 3, "stopped": rp.STOP_LOCKED}


def test_the_old_hold_of_a_night_that_runs_again_is_not_counted_against_the_total():
    store = seeded()
    refused = real_deps(guard=RefusingAtReservation(real_guard()))
    replay_once(store, refused)
    assert rp._held(store.load_run_record(rp.replay_id(DAYS[0]))) > 0
    later = real_deps()
    counts = rp.run_replay(store, later, DAYS[:1], max_usd=sum(CALL_USD, D(0)), today=TODAY)
    assert counts == {"nights": 1, "calls": 3, "stopped": 0}


def with_baseline(guard, amount):
    def write(document):
        document["providers"]["gemini"]["credit_baseline_usd"] = amount
        return True

    guard.ledger.mutate(write)
    return guard


def test_a_credit_baseline_of_zero_lets_the_month_figure_stand_and_another_baseline_stops_the_replay():
    figures = []
    counts, made = month_replay(with_baseline(real_guard(), "0"), figures=figures)
    assert counts["stopped"] == 0 and figures == [D("0")]
    figures = []
    counts, made = month_replay(with_baseline(real_guard(), "5.00"), figures=figures)
    assert counts == {"nights": 0, "calls": 0, "stopped": rp.STOP_MONTH} and made.raw_client.sent == [] and figures == [None]
