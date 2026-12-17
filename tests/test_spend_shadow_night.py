"""The shadow in the nightly run: it prints one line, and nothing it does reaches the edition."""
from datetime import datetime, timezone
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace

import pytest

from src.spend import ledger, shadow
from src.zeitgeist import adk_pipeline as pipeline
from tests.spend_memory_store import MemoryStore
from tests.test_run_record_wiring import _RecordingStore, _edition_setup
from tests.test_spend_shadow import ENVIRON, SECRET, Client, holds_of, old

LINE = re.compile(r"spend_shadow=(ok kind=(edition|test) holds=\d+ admitted=\d+ refused=\d+ unreadable=\d+ settled=\d+ "
                  r"reasons=\S+|skipped reason=[a-z_]+|failed error_class=[A-Za-z_]+)")


@pytest.fixture(autouse=True)
def night(monkeypatch):
    monkeypatch.setattr(ledger, "wait", lambda attempt: None)
    for name, value in ENVIRON.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ZEITGEIST_SPEND_SHADOW", "1")
    monkeypatch.delenv("SPEND_LIMITS", raising=False)
    monkeypatch.delenv("FIRESTORE_COLLECTION_PREFIX", raising=False)


def this_month():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def own_ledger(*records):
    created = datetime.now(timezone.utc).isoformat()
    return {this_month(): {"reservations": {f"r{n}": old(created=created, ended=created, **more)
                                            for n, more in enumerate(records)}}}


class Store:
    """What the pipeline sees of the state store: only a way to get the Firestore client."""

    def __init__(self, client=None, fails=None):
        self.client, self.fails, self.asked = client, fails, 0

    def _get_client(self):
        self.asked += 1
        if self.fails:
            raise self.fails
        return self.client


@pytest.fixture
def memory(monkeypatch):
    memory = MemoryStore()
    monkeypatch.setattr(pipeline.spend_ledger, "FirestoreStore", lambda client: memory)
    return memory


def test_with_the_switch_off_nothing_is_asked_or_printed(monkeypatch, capsys):
    monkeypatch.setenv("ZEITGEIST_SPEND_SHADOW", "0")
    store = Store()
    pipeline._spend_shadow(store)
    assert store.asked == 0 and capsys.readouterr().out == ""


def test_with_the_switch_on_the_runs_holds_are_replayed_and_one_line_is_printed(memory, capsys):
    pipeline._spend_shadow(Store(Client(own_ledger({}, {}))))
    [text] = capsys.readouterr().out.splitlines()
    assert LINE.fullmatch(text) and "holds=2 admitted=2" in text and "kind=edition" in text
    assert len(holds_of(memory, this_month())) == 2


def test_the_same_night_replayed_twice_books_once(memory, capsys):
    client = Client(own_ledger({}, {}))
    pipeline._spend_shadow(Store(client))
    pipeline._spend_shadow(Store(client))
    assert len(holds_of(memory, this_month())) == 2


def test_the_line_names_no_account_key_or_request(memory, capsys):
    pipeline._spend_shadow(Store(Client(own_ledger({}))))
    assert SECRET not in capsys.readouterr().out


def test_a_store_that_is_not_firestore_is_skipped(capsys):
    pipeline._spend_shadow(object())
    assert capsys.readouterr().out == "spend_shadow=skipped reason=no_firestore\n"


def test_a_client_that_raises_gives_a_line_with_the_class_and_never_raises(capsys):
    pipeline._spend_shadow(Store(fails=RuntimeError(SECRET)))
    assert capsys.readouterr().out == "spend_shadow=failed error_class=RuntimeError\n"


def test_a_ledger_that_cannot_be_read_refuses_every_hold_and_the_line_says_so(memory, capsys):
    memory.unreadable = True
    pipeline._spend_shadow(Store(Client(own_ledger({}, {}))))
    [text] = capsys.readouterr().out.splitlines()
    assert LINE.fullmatch(text) and "admitted=0 refused=2" in text and "reasons=ledger_unreadable:2" in text


def test_a_malformed_record_is_counted_and_the_others_still_go_in(memory, capsys):
    pipeline._spend_shadow(Store(Client(own_ledger({}, {"created_at": None}, {"actual_gross_usd": "lots"}))))
    [text] = capsys.readouterr().out.splitlines()
    assert "holds=3 admitted=1 refused=0 unreadable=2" in text
    assert len(holds_of(memory, this_month())) == 1


class Hanging(Client):
    def __init__(self):
        super().__init__({})
        self.release = threading.Event()

    def get_document(self, collection, doc_id):
        self.release.wait(10)
        return SimpleNamespace(exists=True, to_dict=lambda: own_ledger({})[this_month()])


def test_a_store_that_hangs_costs_the_budget_and_no_more_and_writes_nothing_afterwards(memory, monkeypatch, capsys):
    monkeypatch.setattr(shadow, "BUDGET_SECONDS", 0.2)
    client = Hanging()
    started = time.monotonic()
    pipeline._spend_shadow(Store(client))
    assert time.monotonic() - started < 2
    assert capsys.readouterr().out == "spend_shadow=failed error_class=TimeoutError\n"
    client.release.set()
    time.sleep(0.3)
    assert memory.writes == 0


def test_the_budget_is_thirty_seconds_at_most():
    assert shadow.BUDGET_SECONDS <= 30


# the edition itself

class GetsAClient(_RecordingStore):
    client = None
    fails = None

    def _get_client(self):
        if self.fails:
            raise self.fails
        return self.client


def edition(tmp_path, monkeypatch, store_cls):
    _edition_setup(tmp_path, monkeypatch, switch="1")
    for name, value in ENVIRON.items():
        monkeypatch.setenv(name, value)
    store = store_cls(tmp_path, [])
    orchestrator = pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store)
    analysis, decision, _ = orchestrator.run("2026-11-21", "blueprint", offline_demo=True)
    return store, (analysis.word_of_the_day, analysis.explanation_phrase, decision.selected_mode)


def test_the_edition_is_the_same_whatever_the_shadow_finds(tmp_path, monkeypatch, memory, capsys):
    monkeypatch.setenv("ZEITGEIST_SPEND_SHADOW", "0")
    (tmp_path / "off").mkdir()
    _, expected = edition(tmp_path / "off", monkeypatch, _RecordingStore)
    assert "spend_shadow" not in capsys.readouterr().out
    monkeypatch.setenv("ZEITGEIST_SPEND_SHADOW", "1")
    seen = {}
    for name, fault in (("fine", None), ("raises", RuntimeError("synthetic")), ("malformed", None)):
        (tmp_path / name).mkdir()

        class Case(GetsAClient):
            client = Client(own_ledger({}, {"created_at": None}) if name == "malformed" else own_ledger({}))
            fails = fault

        _, result = edition(tmp_path / name, monkeypatch, Case)
        seen[name] = LINE.search(capsys.readouterr().out).group(0)
        assert result == expected
    assert seen["fine"].startswith("spend_shadow=ok") and seen["raises"] == "spend_shadow=failed error_class=RuntimeError"
    assert "unreadable=1" in seen["malformed"]


def test_a_hanging_store_delays_the_edition_by_the_budget_at_most(tmp_path, monkeypatch, memory, capsys):
    monkeypatch.setattr(shadow, "BUDGET_SECONDS", 0.3)
    hanging = Hanging()

    class Case(GetsAClient):
        client = hanging

    started = time.monotonic()
    _, result = edition(tmp_path, monkeypatch, Case)
    hanging.release.set()
    assert result[0] == "Selvedge" and "spend_shadow=failed error_class=TimeoutError" in capsys.readouterr().out
    assert time.monotonic() - started < 20


def test_the_three_workflows_carry_the_same_switch_line():
    line = "ZEITGEIST_SPEND_SHADOW: " + chr(36) + "{{ vars.ZEITGEIST_SPEND_SHADOW || '0' }}"
    for name in ("daily_zeitgeist", "private_run", "comparison_run"):
        text = (Path(__file__).resolve().parents[1] / ".github/workflows" / f"{name}.yml").read_text()
        assert text.count(line) == 1
