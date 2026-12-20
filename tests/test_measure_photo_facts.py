"""scripts/measure_photo_facts.py: the paid trial of the model's facts, one store record per night. Fakes only; no paid call, no network."""

import io
import json
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
import pytest

from scripts import measure_photo_facts as measure
from src.sound import see
from src.state_store import InMemoryStateStore
from src.zeitgeist.spend_guard import SpendBlocked

DATES = ("2030-02-03", "2030-02-04")
GOOD = {"subject": "a stage", "boxes": [[0.30, 0.20, 0.50, 0.60]], "confidence": 0.9}


class Fake:
    def __init__(self, replies=None, error=None):
        self.calls = 0
        self._replies, self._error = list(replies or []), error
        self.models = type("Models", (), {"generate_content": self._generate})()

    def _generate(self, **kwargs):
        self.calls += 1
        if self._error is not None:
            raise self._error
        reply = self._replies.pop(0) if self._replies else GOOD
        if hasattr(reply, "text"):
            return reply
        return type("Reply", (), {"text": reply if isinstance(reply, str) else json.dumps(reply)})()


@pytest.fixture
def checkout(tmp_path):
    folder = tmp_path / "assets" / "pulse"
    folder.mkdir(parents=True)
    for date in DATES:
        buffer = io.BytesIO()
        Image.new("RGB", (600, 400), (30, 50, 80)).save(buffer, "WEBP")
        (folder / f"{date}.webp").write_bytes(buffer.getvalue())
    return tmp_path


def run(checkout, client, dates=DATES, store=None, cap=Decimal("0.50")):
    store = InMemoryStateStore() if store is None else store
    counts = measure.run(store, checkout, client, dates, measure.Budget(cap))
    return store, counts


def test_one_record_per_night_with_the_facts_the_prompt_hash_and_the_model(checkout):
    store, counts = run(checkout, Fake())
    assert counts["stored"] == 2 and counts["calls"] == 2
    for date in DATES:
        record = store.load_run_record(f"photo_facts_trial:{date}")
        assert record["kind"] == "photo_facts_trial" and record["date"] == date and record["run_id"] == f"photo_facts_trial:{date}"
        assert record["prompt_sha256"] == see.FACTS_PROMPT_SHA256 and record["model"] == see.MODEL
        assert set(record["facts"]) == {"focus", "keep", "tones"}
        (box,) = record["facts"]["keep"]
        assert box[0] < 0.30 and box[2] > 0.50 and len(record["facts"]["tones"]) == 3 and len(record["facts"]["focus"]) == 2


def test_a_night_the_model_is_not_sure_of_stores_facts_none(checkout):
    store, counts = run(checkout, Fake([{**GOOD, "confidence": 0.1}, "garbage"]))
    assert counts["stored"] == 2 and counts["none"] == 2
    assert all(store.load_run_record(f"photo_facts_trial:{date}")["facts"] is None for date in DATES)


def test_a_night_already_stored_is_not_asked_again(checkout):
    store, _ = run(checkout, Fake())
    client = Fake()
    _, counts = run(checkout, client, store=store)
    assert client.calls == 0 and counts["kept"] == 2 and counts["stored"] == 0


def test_a_missing_photograph_is_counted_and_costs_nothing(checkout):
    (checkout / "assets" / "pulse" / f"{DATES[0]}.webp").unlink()
    client = Fake()
    store, counts = run(checkout, client)
    assert counts["missing"] == 1 and counts["stored"] == 1 and client.calls == 1
    assert store.load_run_record(f"photo_facts_trial:{DATES[0]}") is None


def test_a_refused_spend_stops_the_run_and_stores_nothing(checkout):
    store, counts = run(checkout, Fake(error=SpendBlocked("no room")))
    assert counts["stopped"] == measure.STOP_BLOCKED and counts["stored"] == 0
    assert store.load_run_records(kind="photo_facts_trial") == []


def test_a_failed_call_stops_the_run_with_its_own_code(checkout):
    _, counts = run(checkout, Fake(error=RuntimeError("down")))
    assert counts["stopped"] == measure.STOP_FAILED and counts["stored"] == 0


def test_the_cap_stops_the_run_before_the_next_call(checkout):
    class Capped(Fake):
        def _generate(self, **kwargs):
            if self.calls:
                raise measure.CapReached("the next call could pass the cap")
            return super()._generate(**kwargs)

    _, counts = run(checkout, Capped())
    assert counts["stored"] == 1 and counts["stopped"] == measure.STOP_CAP


def ended(text, finish="STOP", prompt=None, total=None, thoughts=None):
    usage = None if prompt is None else SimpleNamespace(prompt_token_count=prompt, total_token_count=total, thoughts_token_count=thoughts)
    return SimpleNamespace(text=text if isinstance(text, str) else json.dumps(text), usage_metadata=usage,
                           candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))], model_version="m-1")


def record_of(store, date=DATES[0]):
    return store.load_run_record(f"photo_facts_trial:{date}")


@pytest.mark.parametrize("reply, reason, none", [
    (GOOD, "ok", False), ({**GOOD, "confidence": 0.1}, "low_confidence", True), ({**GOOD, "boxes": []}, "empty", True),
    ({"subject": "", "boxes": [], "confidence": 0}, "no_subject", True), ("garbage", "malformed", True),
    (ended(json.dumps(GOOD)[:-9], "MAX_TOKENS"), "cut_off", True),
])
def test_every_record_says_why_and_holds_the_counts_of_the_reply_and_no_text(checkout, reply, reason, none):
    store, _ = run(checkout, Fake([reply]), dates=DATES[:1])
    record = record_of(store)
    assert record["reason"] == reason and (record["facts"] is None) == none
    assert set(record["reply_facts"]) == {"model_version", "finish_reason", "thinking_tokens", "output_tokens"}
    assert '"subject"' not in json.dumps(record) and "a stage" not in json.dumps(record)


def test_the_counts_of_a_reply_are_stored(checkout):
    store, _ = run(checkout, Fake([ended(json.dumps(GOOD)[:-9], "MAX_TOKENS", prompt=1600, total=3600, thoughts=1900)]), dates=DATES[:1])
    assert record_of(store)["reply_facts"] == {"model_version": "m-1", "finish_reason": "MAX_TOKENS", "thinking_tokens": 1900, "output_tokens": 2000}


@pytest.mark.parametrize("reason_reply", [ended("garbage"), ended("", "MAX_TOKENS")])
def test_a_cut_off_or_malformed_night_is_asked_again_on_the_next_start(checkout, reason_reply):
    store, _ = run(checkout, Fake([reason_reply]), dates=DATES[:1])
    assert record_of(store)["reason"] in ("cut_off", "malformed")
    client = Fake([GOOD])
    _, counts = run(checkout, client, dates=DATES[:1], store=store)
    assert client.calls == 1 and counts["stored"] == 1 and counts["kept"] == 0
    assert record_of(store)["reason"] == "ok"


@pytest.mark.parametrize("reply", [GOOD, {**GOOD, "confidence": 0.1}, {**GOOD, "boxes": []}, {"subject": "", "boxes": [], "confidence": 0}])
def test_ok_empty_low_confidence_and_no_subject_nights_are_kept(checkout, reply):
    store, _ = run(checkout, Fake([reply]), dates=DATES[:1])
    client = Fake()
    _, counts = run(checkout, client, dates=DATES[:1], store=store)
    assert client.calls == 0 and counts["kept"] == 1


def test_asking_again_keeps_what_the_earlier_ask_charged(checkout):
    store, _, _, _ = money_run(checkout, lambda b: Guarded(b, [ended("garbage")]), dates=DATES[:1])
    assert Decimal(record_of(store)["charged_usd"]) == RESERVE
    money_run(checkout, lambda b: Guarded(b, [ended(GOOD)]), dates=DATES[:1], store=store)
    record = record_of(store)
    assert record["reason"] == "ok" and Decimal(record["charged_usd"]) == RESERVE * 2


# The money path, against a real Budget and a fake guard

RESERVE = Decimal("0.0348")


class FakeGuard:
    """Admits one call at a reserve, as the spend guard does before a call."""

    def counted_genai_admission(self, operation, bounded, count_tokens):
        return {"maximum": str(RESERVE), "input_token_usd_per_million": "3.00", "output_token_usd_per_million": "15.00"}


class Guarded:
    """The client the spend guard wraps: admit first (the cap may refuse), then call."""

    def __init__(self, budget, replies=None, error=None):
        self._capped, self._replies, self._error = measure.CappedGuard(FakeGuard(), budget), list(replies or []), error
        self.dispatched = 0
        self.models = self

    def generate_content(self, **kwargs):
        self._capped.counted_genai_admission("generate_content:gemini-4-neon", kwargs, None)
        if self._error is not None:
            raise self._error
        self.dispatched += 1
        return self._replies.pop(0) if self._replies else ended(GOOD)


def money_run(checkout, client_of, dates=DATES, cap=Decimal("0.50"), store=None):
    store = InMemoryStateStore() if store is None else store
    budget = measure.Budget(cap)
    client = client_of(budget)
    return store, budget, client, measure.run(store, checkout, client, dates, budget)


def test_a_reply_without_usage_keeps_the_reserve(checkout):
    store, budget, _, counts = money_run(checkout, lambda b: Guarded(b, [ended(GOOD)]), dates=DATES[:1])
    assert budget.spent == RESERVE and counts["calls"] == 1
    record = record_of(store)
    assert Decimal(record["charged_usd"]) == RESERVE and record["settled_from_usage"] is False and "cost_usd" not in record


def test_a_reply_with_usage_settles_to_the_real_cost(checkout):
    reply = ended(GOOD, prompt=1600, total=1900, thoughts=250)
    store, budget, _, _ = money_run(checkout, lambda b: Guarded(b, [reply]), dates=DATES[:1])
    real = Decimal("0.0093")
    assert budget.spent == real
    record = record_of(store)
    assert Decimal(record["charged_usd"]) == real and record["settled_from_usage"] is True


def test_a_refusal_before_dispatch_gives_the_reserve_back_and_stores_nothing(checkout):
    error = SpendBlocked("no room")
    error.refused_before_dispatch = True
    store, budget, client, counts = money_run(checkout, lambda b: Guarded(b, error=error))
    assert budget.spent == 0 and budget.calls == 0 and counts["stopped"] == measure.STOP_BLOCKED and counts["calls"] == 0
    assert store.load_run_records(kind="photo_facts_trial") == []


def test_a_refusal_after_dispatch_keeps_the_reserve(checkout):
    _, budget, _, counts = money_run(checkout, lambda b: Guarded(b, error=SpendBlocked("late")))
    assert budget.spent == RESERVE and counts["calls"] == 1


def test_the_cap_refuses_the_nth_call(checkout):
    folder = checkout / "assets" / "pulse"
    (folder / "2030-02-05.webp").write_bytes((folder / f"{DATES[0]}.webp").read_bytes())
    store, budget, client, counts = money_run(checkout, lambda b: Guarded(b), cap=RESERVE * 2 + Decimal("0.001"),
                                              dates=DATES + ("2030-02-05",))
    assert client.dispatched == 2 and counts["stored"] == 2 and counts["stopped"] == measure.STOP_CAP
    assert budget.spent == RESERVE * 2 <= budget.cap


# A charge is stored once a call is dispatched


def test_an_unreadable_night_does_not_inherit_the_charge_of_the_night_before(checkout):
    (checkout / "assets" / "pulse" / f"{DATES[1]}.webp").write_bytes(b"not a picture")
    store, _, client, _ = money_run(checkout, lambda b: Guarded(b, [ended(GOOD, prompt=1600, total=1900, thoughts=250)]))
    assert client.dispatched == 1
    first, second = record_of(store, DATES[0]), record_of(store, DATES[1])
    assert Decimal(first["charged_usd"]) == Decimal("0.0093") and first["settled_from_usage"] is True
    assert second["reason"] == "unreadable" and second["settled_from_usage"] is False
    assert second["charged_usd"] in (None, "0") or Decimal(second["charged_usd"]) == 0


def test_a_call_that_is_dispatched_has_its_reserve_stored_before_the_reply(checkout):
    seen = []

    class Watching(Guarded):
        def generate_content(self, **kwargs):
            self._capped.counted_genai_admission("generate_content:gemini-4-neon", kwargs, None)
            seen.append(record_of(store))
            return ended(GOOD)

    store = InMemoryStateStore()
    money_run(checkout, lambda b: Watching(b), dates=DATES[:1], store=store)
    assert seen[0]["reason"] == "failed" and Decimal(seen[0]["charged_usd"]) == RESERVE and seen[0]["facts"] is None
    assert record_of(store)["reason"] == "ok"


def test_a_spend_block_after_dispatch_leaves_the_reserve_stored_and_in_the_room(checkout):
    store, _, _, counts = money_run(checkout, lambda b: Guarded(b, error=SpendBlocked("late")), dates=DATES[:1])
    record = record_of(store)
    assert counts["stopped"] == measure.STOP_BLOCKED and record["reason"] == "failed" and Decimal(record["charged_usd"]) == RESERVE
    assert measure.room(store, Decimal("0.50")) == Decimal("0.50") - RESERVE


def test_any_exception_after_dispatch_leaves_the_reserve_stored_and_in_the_room(checkout):
    store, _, _, counts = money_run(checkout, lambda b: Guarded(b, error=RuntimeError("down")), dates=DATES[:1])
    record = record_of(store)
    assert counts["stopped"] == measure.STOP_FAILED and record["reason"] == "failed" and Decimal(record["charged_usd"]) == RESERVE
    assert measure.room(store, Decimal("0.50")) == Decimal("0.50") - RESERVE


def test_a_failed_final_write_leaves_the_reserve_stored_and_in_the_room(checkout):
    class FailsOnce(InMemoryStateStore):
        writes = 0

        def save_run_record(self, run_id, document):
            self.writes += 1
            if self.writes > 1:
                raise OSError("down")
            super().save_run_record(run_id, document)

    store = FailsOnce()
    _, _, _, counts = money_run(checkout, lambda b: Guarded(b), dates=DATES[:1], store=store)
    record = record_of(store)
    assert counts["stopped"] == measure.STOP_UNSTORED and record["reason"] == "failed" and Decimal(record["charged_usd"]) == RESERVE
    assert measure.room(store, Decimal("0.50")) == Decimal("0.50") - RESERVE


def test_a_night_whose_charge_was_left_by_a_failure_is_asked_again_and_keeps_the_charge(checkout):
    store, _, _, _ = money_run(checkout, lambda b: Guarded(b, error=RuntimeError("down")), dates=DATES[:1])
    money_run(checkout, lambda b: Guarded(b, [ended(GOOD)]), dates=DATES[:1], store=store)
    record = record_of(store)
    assert record["reason"] == "ok" and Decimal(record["charged_usd"]) == RESERVE * 2


def test_a_refusal_before_dispatch_takes_the_placeholder_back_and_keeps_an_earlier_record(checkout):
    error = SpendBlocked("no room")
    error.refused_before_dispatch = True
    store, _, _, _ = money_run(checkout, lambda b: Guarded(b, [ended("garbage")]), dates=DATES[:1])
    before = record_of(store)
    money_run(checkout, lambda b: Guarded(b, error=error), dates=DATES[:1], store=store)
    assert record_of(store) == before


# The cap holds across starts


def stored(store, date, charged):
    store.save_run_record(f"photo_facts_trial:{date}", {"kind": "photo_facts_trial", "date": date, "run_id": f"photo_facts_trial:{date}",
                                                          "written_at": "2030-02-01T00:00:00+00:00", "charged_usd": charged})


def test_the_room_is_the_cap_less_what_every_start_charged():
    store = InMemoryStateStore()
    stored(store, "2030-01-01", "0.2000")
    stored(store, "2030-01-02", "0.1500")
    stored(store, "2030-01-03", None)
    assert measure.room(store, Decimal("0.50")) == Decimal("0.15")
    assert measure.room(store, Decimal("0.10")) == Decimal("0.10")


def test_nothing_left_gives_no_room():
    store = InMemoryStateStore()
    stored(store, "2030-01-01", "0.5000")
    assert measure.room(store, Decimal("0.50")) is None
    stored(store, "2030-01-02", "0.0100")
    assert measure.room(store, Decimal("0.50")) is None


def test_a_schema_one_record_counts_its_cost_usd_when_it_has_no_charged_usd():
    store = InMemoryStateStore()
    store.save_run_record("photo_facts_trial:2030-01-01", {"kind": "photo_facts_trial", "date": "2030-01-01", "cost_usd": "0.2000"})
    stored(store, "2030-01-02", "0.1000")
    assert measure.room(store, Decimal("0.50")) == Decimal("0.20")


def test_a_charge_that_cannot_be_read_counts_as_the_whole_cap():
    store = InMemoryStateStore()
    stored(store, "2030-01-01", "lots")
    assert measure.room(store, Decimal("0.50")) is None


def test_a_start_with_room_for_no_call_refuses_before_the_first_call(checkout, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(measure, "ROOT", checkout)
    store = InMemoryStateStore()
    stored(store, "2030-01-01", "0.5000")
    monkeypatch.setattr(measure, "_fake_store", lambda: store)
    assert measure.main(["--max-usd", "0.50", "--local-fake", *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_SPENT
    assert record_of(store) is None


def test_the_budget_of_a_start_is_what_is_left(checkout):
    store = InMemoryStateStore()
    stored(store, "2030-01-01", "0.4800")
    lines, code = measure.start(store, lambda budget: Guarded(budget), Decimal("0.50"), list(DATES), root=checkout)
    assert code == 0 and "calls=0" in lines[0] and "stopped=%d" % measure.STOP_CAP in lines[0]


# The cap across starts needs the real store


def test_in_actions_it_refuses_unless_the_backend_is_firestore_and_the_store_is(capsys, monkeypatch):
    from src.state_store import FirestoreStateStore

    refused = "[measure_photo_facts] refused=%d" % measure.REFUSE_STORE
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("STATE_STORE_BACKEND", "json")
    monkeypatch.setattr(measure, "_store", lambda: InMemoryStateStore())
    assert measure.main(["--max-usd", "0.50", *DATES]) == 2
    monkeypatch.setenv("STATE_STORE_BACKEND", "firestore")
    assert measure.main(["--max-usd", "0.50", *DATES]) == 2
    assert capsys.readouterr().out.strip().splitlines() == [refused, refused]
    monkeypatch.setattr(measure, "_store", lambda: object.__new__(FirestoreStateStore))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert measure.main(["--max-usd", "0.50", *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_CLIENT


# The command


@pytest.mark.parametrize("cap", ["0.51", "1", "0", "-1", "nan", "inf", "x", ""])
def test_a_cap_above_fifty_cents_or_unreadable_is_refused(cap, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert measure.main(["--max-usd", cap, *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_CAP


def test_outside_actions_it_refuses_without_local_fake(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert measure.main(["--max-usd", "0.50", *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_OUTSIDE


def test_local_fake_is_refused_in_actions(capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert measure.main(["--max-usd", "0.50", "--local-fake", *DATES]) == 2
    assert capsys.readouterr().out.strip() == "[measure_photo_facts] refused=%d" % measure.REFUSE_FAKE_IN_ACTIONS


def test_dates_must_be_dates_and_at_most_fourteen(capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert measure.main(["--max-usd", "0.50", "--local-fake", "../x"]) == 2
    assert measure.main(["--max-usd", "0.50", "--local-fake", *[f"2030-01-{day:02d}" for day in range(1, 16)]]) == 2
    assert capsys.readouterr().out.count("refused=%d" % measure.REFUSE_DATES) == 2


def test_local_fake_runs_on_a_fake_client_and_prints_numbers_only(checkout, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(measure, "ROOT", checkout)
    assert measure.main(["--max-usd", "0.50", "--local-fake", *DATES]) == 0
    out = capsys.readouterr().out.strip().splitlines()
    assert out == ["[measure_photo_facts] nights=2 calls=2 stored=2 kept=0 none=0 missing=0 stopped=0 spent_usd=0.0000"]
    assert str(checkout) not in "".join(out)


def test_dates_come_from_the_environment_when_none_are_given(checkout, capsys, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(measure, "ROOT", checkout)
    monkeypatch.setenv("PHOTO_FACTS_DATES", " 2030-02-03, 2030-02-04 ")
    assert measure.main(["--max-usd", "0.50", "--local-fake"]) == 0
    assert "nights=2" in capsys.readouterr().out


# The workflow

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/photo_facts_trial.yml"
MUSIC = ROOT / ".github/workflows/music_run.yml"


def test_only_the_owner_starts_it_by_hand_and_it_can_write_nothing_in_the_repository():
    text = WORKFLOW.read_text(encoding="utf-8")
    on = text[text.index("\non:\n"):text.index("\nconcurrency:\n")]
    assert "workflow_dispatch:" in on and "dates:" in on and "max_usd:" in on
    for trigger in ("schedule", "push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' &&" in text
    assert "contents: read" in text and "contents: write" not in text
    for banned in ("upload-artifact", "git push", "git commit", "hostinger"):
        assert banned not in text, banned


def test_it_has_the_environment_and_the_queue_of_the_music_run():
    text, music = (path.read_text(encoding="utf-8") for path in (WORKFLOW, MUSIC))
    for pattern in (r"(?s)\nconcurrency:\n.*?\npermissions:\n", r"SPEND_POLICY_SHA256: \"[a-f0-9]{64}\"", r"STATE_STORE_BACKEND: .*", r"GCP_PROJECT_ID: .*",
                    r"FIRESTORE_DATABASE_ID: .*", r"GCP_WIF_PROVIDER: .*"):
        assert re.search(pattern, text).group(0) == re.search(pattern, music).group(0), pattern


def test_the_inputs_reach_the_script_by_the_environment_and_the_cap_is_its_own():
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "${{ inputs" not in text.split("      - name: Ask the model", 1)[1].split("run:")[-1]
    assert 'PHOTO_FACTS_DATES: ${{ inputs.dates }}' in text and 'scripts/measure_photo_facts.py --max-usd "$PHOTO_FACTS_MAX_USD"' in text
    assert text.count("GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}") == 2
