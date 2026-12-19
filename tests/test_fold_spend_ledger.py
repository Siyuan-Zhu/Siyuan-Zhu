"""scripts/fold_spend_ledger.py against a store that speaks HTTP: a small one in this file, or the Firestore emulator.

Made-up ledgers only. FOLD_TEST_STORE=127.0.0.1:8080 runs the same tests on an emulator at that address; no other host is taken.
"""
from contextlib import contextmanager
import copy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
from urllib.parse import parse_qs, unquote, urlsplit
import urllib.request

import pytest

from scripts import fold_spend_ledger as script
from src import state_store as state
from src.spend import ledger_fold
from src.spend.ledger_fold import FIELD, fold, unfold
from src.zeitgeist import automatic_spend as auto, spend_guard as spend
from src.zeitgeist.automatic_spend_runtime import PrivateFirestoreStore, maintain_spend_control
from tests import test_automatic_spend_runtime as months
from tests.test_automatic_guard import budget, client, generate
from tests.test_ledger_fold import opened, settled

PROJECT = "git-readme-features"
TURN = datetime(2026, 12, 1, 8, 47, tzinfo=timezone.utc)


class Store(BaseHTTPRequestHandler):
    """What the ledger needs of Firestore's REST interface: conditions on every write, all or nothing, 1 MiB for a document."""

    def log_message(self, *_):
        pass

    def answer(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def write(self, writes):
        server = self.server
        with server.lock:
            for path, fields, condition, _mask in writes:
                there = server.docs.get(path)
                if condition.get("exists") is False and there or condition.get("updateTime") and (not there or there["updateTime"] != condition["updateTime"]):
                    return self.answer(409 if condition.get("exists") is False else 400,
                                       {"error": {"status": "ALREADY_EXISTS" if condition.get("exists") is False else "FAILED_PRECONDITION"}})
                plain = {name: state._firestore_value_to_py(value) for name, value in fields.items()}
                name, exempt = path.rsplit("/", 1)[1], ledger_fold.EXEMPT if path.startswith("spend_control/") else ()
                if (months.firestore_document_size(name, plain) > ledger_fold.DOCUMENT_LIMIT
                        or ledger_fold.measure(name, plain, exempt)[1] > ledger_fold.ENTRY_LIMIT):
                    return self.answer(400, {"error": {"status": "INVALID_ARGUMENT"}})
            for path, fields, _condition, mask in writes:
                server.revision += 1
                kept = {} if mask is None else server.docs[path]["fields"]
                server.docs[path] = {"fields": {**kept, **fields}, "updateTime": "2026-12-19T00:00:00.%06dZ" % server.revision}
            return self.answer(200, server.docs[writes[-1][0]])

    def path_and_query(self):
        parts = urlsplit(self.path)
        return unquote(parts.path).split("/documents", 1)[1].lstrip("/"), {name: values[0] for name, values in parse_qs(parts.query).items()}

    def body(self):
        return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

    def do_GET(self):
        found = self.server.docs.get(self.path_and_query()[0])
        self.answer(200, found) if found else self.answer(404, {"error": {"status": "NOT_FOUND"}})

    def do_PATCH(self):
        path, query = self.path_and_query()
        condition = {"exists": False} if query.get("currentDocument.exists") == "false" else {"updateTime": query.get("currentDocument.updateTime")}
        self.write([(path, self.body()["fields"], condition, None)])

    def do_POST(self):
        self.write([(write["update"]["name"].split("/documents/", 1)[1], write["update"]["fields"], write["currentDocument"], write.get("updateMask"))
                    for write in self.body()["writes"]])


@contextmanager
def a_store(monkeypatch):
    """The real REST client of the repository, pointed at a store on this machine."""
    host, server = os.environ.get("FOLD_TEST_STORE"), None
    if host:
        assert urlsplit("//" + host).hostname == "127.0.0.1"
        urllib.request.urlopen(urllib.request.Request(
            f"http://{host}/emulator/v1/projects/{PROJECT}/databases/(default)/documents", method="DELETE"), timeout=30).close()
    else:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Store)
        server.docs, server.revision, server.lock = {}, 0, threading.Lock()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        host = "127.0.0.1:%d" % server.server_port
    monkeypatch.setenv("FIRESTORE_ACCESS_TOKEN", "owner")
    monkeypatch.setattr(state._FirestoreRestClient, "_base_url",
                        lambda self: f"http://{host}/v1/projects/{self.project_id}/databases/{self.database_id}/documents")
    try:
        yield state._FirestoreRestClient(PROJECT)
    finally:
        if server:
            server.shutdown()
            server.server_close()


@pytest.fixture
def store(monkeypatch):
    with a_store(monkeypatch) as client_of_the_store:
        yield client_of_the_store


def a_month(monkeypatch, count=500):
    """A guard whose month has the size and the shape of a December: settled holds as the guard writes them, two open, one over its hold."""
    guard = budget()
    month = guard.ledger.document
    month["reservations"] = {**months.month_of_holds(monkeypatch, count, TURN)[0]["reservations"], "open-1": opened(provider_request_id="open-1"),
                             "open-2": opened(provider_request_id=None), "photo": settled(provider="bfl", actual_gross_usd="0.07", max_gross_usd="0.07")}
    guard.ledger = spend.FirestoreLedger(PROJECT, month["month"])
    return guard, month


def run(capsys, *words):
    code = script.main(list(words))
    return code, json.loads(capsys.readouterr().out)


def stored(store, name="2026-10", collection="spend_control"):
    return store.get_document(collection, name).to_dict()


def add_a_hold(name):
    spend.FirestoreLedger(PROJECT, "2026-10").mutate(lambda month: month["reservations"].update({name: settled(provider_request_id=name)}))


def test_a_month_is_folded_by_the_hash_of_its_plan_used_and_unfolded(monkeypatch, store, capsys):
    guard, month = a_month(monkeypatch)
    store.set_document("spend_control", "2026-10", month)
    code, plan = run(capsys, "2026-10")
    assert code == 0 and plan["mode"] == "plan" and (plan["holds"], plan["open"]) == (503, 2)
    assert plan["bytes"][1] < plan["bytes"][0] / 3 and plan["index_entries"][1] < 1_000
    assert stored(store) == month

    code, told = run(capsys, "2026-10", "--apply", "--plan", "0" * 64)
    assert code == 1 and told == {"mode": "stopped", "reason": "plan_differs"} and stored(store) == month

    code, told = run(capsys, "2026-10", "--apply", "--plan", plan["plan"])
    assert code == 0 and (told["mode"], told["stands"], told["same_ledger"]) == ("applied", "folded", True)
    assert stored(store) == fold(month) and unfold(stored(store)) == month
    copied = stored(store, "2026-10-" + auto.digest(month)[:16], script.ARCHIVE)
    assert copied["ledger_sha256"] == auto.digest(month)
    assert run(capsys, "2026-10")[1]["mode"] == "nothing_to_do"

    api, calls = client(guard)
    generate(api)
    with pytest.raises(TimeoutError):
        generate(client(guard, failure=TimeoutError())[0])
    now = unfold(stored(store))
    assert len(calls) == 1 and ledger_fold.is_folded(stored(store))
    assert sorted(now["reservations"][name]["status"] for name in now["reservations"].keys() - month["reservations"].keys()) == ["reserved", "settled"]
    assert {name: now["reservations"][name] for name in month["reservations"]} == month["reservations"]

    code, back = run(capsys, "2026-10", "--unfold")
    assert code == 0 and back["to"] == "plain"
    code, told = run(capsys, "2026-10", "--unfold", "--apply", "--plan", back["plan"])
    assert code == 0 and (told["stands"], told["same_ledger"]) == ("plain", True)
    assert stored(store) == now and FIELD not in stored(store)


def test_a_writer_after_the_plan_is_never_lost(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 20)
    store.set_document("spend_control", "2026-10", month)
    plan = run(capsys, "2026-10")[1]["plan"]
    add_a_hold("between")
    assert run(capsys, "2026-10", "--apply", "--plan", plan) == (1, {"mode": "stopped", "reason": "plan_differs"})

    plan, archived = run(capsys, "2026-10")[1]["plan"], script._archived
    monkeypatch.setattr(script, "_archived", lambda *given: (archived(*given), add_a_hold("last-moment")))
    code, told = run(capsys, "2026-10", "--apply", "--plan", plan)
    assert code == 1 and (told["mode"], told["stands"], told["same_ledger"]) == ("not_confirmed", "plain", False)
    assert stored(store)["reservations"].keys() == month["reservations"].keys() | {"between", "last-moment"}


def test_two_writers_on_a_folded_month_lose_nothing(monkeypatch, store):
    _guard, month = a_month(monkeypatch)
    store.set_document("spend_control", "2026-10", fold(month))
    written = []

    def writer(who):
        for number in range(6):
            name = f"{who}-{number}"
            for _turn in range(30):
                try:
                    add_a_hold(name)
                except spend.SpendBlocked as stop:
                    assert "contention" in str(stop)  # five lost turns: nothing was written
                else:
                    written.append(name)
                    break
    threads = [threading.Thread(target=writer, args=(who,)) for who in ("one", "two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(written) == 12 and unfold(stored(store))["reservations"].keys() == month["reservations"].keys() | set(written)


@pytest.mark.parametrize("read_back,mode", [(True, "not_confirmed"), (False, "not_known")])
def test_with_no_answer_it_says_what_stands_and_writes_once(monkeypatch, store, capsys, read_back, mode):
    _guard, month = a_month(monkeypatch, 20)
    store.set_document("spend_control", "2026-10", month)
    plan, mutate, writes = run(capsys, "2026-10")[1]["plan"], spend.FirestoreLedger.mutate, []

    def no_answer(self, fn, **form):
        writes.append(mutate(self, fn, **form))
        if not read_back:
            monkeypatch.setattr(script, "_read", lambda *_: 1 / 0)
        raise spend.SpendBlocked("Shared spend ledger write outcome unknown; reconciliation required")
    monkeypatch.setattr(spend.FirestoreLedger, "mutate", no_answer)
    code, told = run(capsys, "2026-10", "--apply", "--plan", plan)
    assert code == 1 and told["mode"] == mode and told.get("stands") == ("folded" if read_back else None)
    assert len(writes) == 1 and stored(store) == fold(month)


def test_a_month_that_has_outgrown_the_plain_form_cannot_go_back(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 900)
    with pytest.raises(urllib.request.HTTPError) as refused:
        store.set_document("spend_control", "2026-10", month)
    assert refused.value.code == 400
    store.set_document("spend_control", "2026-10", fold(month))
    code, told = run(capsys, "2026-10", "--unfold")
    assert code == 1 and told["mode"] == "does_not_fit" and told["bytes"][1] > ledger_fold.DOCUMENT_LIMIT
    assert run(capsys, "2026-10", "--unfold", "--apply", "--plan", told["plan"])[1]["mode"] == "does_not_fit"
    assert stored(store) == fold(month)


def test_no_copy_no_change_and_nothing_private_is_said(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 20)
    assert run(capsys, "2026-10") == (1, {"mode": "stopped", "reason": "no_such_month"})
    store.set_document("spend_control", "2026-10", month)
    plan = run(capsys, "2026-10")[1]
    other = fold({**month, "reservations": {}})[FIELD]["zlib_json"]
    store.set_document(script.ARCHIVE, "2026-10-" + auto.digest(month)[:16], {"zlib_json": other})
    assert run(capsys, "2026-10", "--apply", "--plan", plan["plan"]) == (1, {"mode": "stopped", "reason": "copy_differs"})
    assert stored(store) == month
    damaged = fold(month)
    damaged[FIELD]["count"] += 1
    store.set_document("spend_control", "2026-10", damaged)
    assert run(capsys, "2026-10") == (1, {"mode": "stopped", "reason": "LedgerUnreadable"})
    assert set(plan) == {"mode", "month", "to", "holds", "open", "bytes", "index_entries", "last_write", "plan"}


def test_going_back_leaves_room_for_the_nights_after(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 650)
    store.set_document("spend_control", "2026-10", fold(month))
    code, told = run(capsys, "2026-10", "--unfold")
    assert ledger_fold.DOCUMENT_LIMIT - ledger_fold.ROOM_BYTES < told["bytes"][1] <= ledger_fold.DOCUMENT_LIMIT
    assert code == 1 and told["mode"] == "does_not_fit"


def test_going_back_counts_the_index_entries_too(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 20)
    month["notes"] = {"n%05d" % number: number for number in range(17_000)}
    store.set_document("spend_control", "2026-10", fold(month))
    code, told = run(capsys, "2026-10", "--unfold")
    assert told["bytes"][1] < ledger_fold.DOCUMENT_LIMIT - ledger_fold.ROOM_BYTES
    assert told["index_entries"][1] > ledger_fold.ENTRY_LIMIT - ledger_fold.ROOM_ENTRIES
    assert code == 1 and told["mode"] == "does_not_fit"


def test_the_plan_and_the_write_use_the_same_database(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 20)
    store.set_document("spend_control", "2026-10", month)
    plan = run(capsys, "2026-10")[1]["plan"]
    monkeypatch.setenv("FIRESTORE_DATABASE_ID", "staging")
    assert run(capsys, "2026-10", "--apply", "--plan", plan) == (1, {"mode": "stopped", "reason": "database_differs"})
    assert stored(store) == month


def test_what_the_store_says_is_never_printed(monkeypatch, store, capsys):
    _guard, month = a_month(monkeypatch, 20)
    store.set_document("spend_control", "2026-10", month)
    plan = run(capsys, "2026-10")[1]["plan"]

    def says(*_):
        raise RuntimeError("projects/private/databases/x: text of the store")
    monkeypatch.setattr(script, "_archived", says)
    assert run(capsys, "2026-10", "--apply", "--plan", plan) == (1, {"mode": "stopped", "reason": "RuntimeError"})


def test_the_refresh_and_the_turn_of_the_month_work_on_a_folded_month(monkeypatch, store):
    month, policy, observation = months.month_of_holds(monkeypatch, 500, TURN)
    month["reservations"]["open"] = opened()
    sha, observe = auto.digest(policy), lambda *_: copy.deepcopy(observation)
    store.set_document("spend_control", "policy_" + sha, policy)
    store.set_document("spend_control", "2026-11", fold(month))

    def turn():
        return maintain_spend_control(PrivateFirestoreStore(store), expected_policy_sha=sha, observer=observe, now=TURN, apply=True).status
    assert turn() == "handed_off"
    old, new = stored(store, "2026-11"), stored(store, "2026-12")
    assert ledger_fold.is_folded(old) and ledger_fold.is_folded(new)
    assert unfold(old)["reservations"] == month["reservations"] and set(unfold(new)["reservations"]) == {"open"}
    assert turn() == "refreshed" and ledger_fold.is_folded(stored(store, "2026-12"))


def test_the_room_of_a_month_is_counted_as_firestore_counts_it(monkeypatch):
    _guard, month = a_month(monkeypatch, 5)
    for form in (month, fold(month)):
        assert ledger_fold.measure("2026-10", form)[0] == months.firestore_document_size("2026-10", form)
    shapes = {"a": 1, "b": {"c": "x", "d": [1, 2, 2]}, "reservations": {"r": {"s": 1}}}
    assert ledger_fold.measure("2026-10", shapes)[1] == 2 + 2 + 2 + 2
    assert ledger_fold.measure("2026-10", shapes, ledger_fold.EXEMPT)[1] == 2 + 2 + 2
