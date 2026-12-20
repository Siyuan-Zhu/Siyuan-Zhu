"""The photograph-facts trial: the reply reader, the one call, and the owner-run script. Fakes only, no network."""

from __future__ import annotations

import http.server
import json
import threading
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from scripts import photo_facts_trial as trial
from src.zeitgeist import photo_facts as pf
from src.state_store import FirestoreStateStore, InMemoryStateStore
from src.zeitgeist.spend_guard import SpendBlocked

UNSURE = {"focus": [0.5, 0.5], "keep": [], "sure": False}
DAYTIME = datetime(2026, 12, 17, 17, 0, tzinfo=timezone.utc)  # 12:00 in New York
QUIET = datetime(2026, 12, 17, 8, 30, tzinfo=timezone.utc)  # 03:30 in New York
IMAGE = b"\xff\xd8invented image bytes"


def good(**changes):
    reply = {"keep": [{"box_2d": [100, 200, 600, 800], "what": "a lamp"},
                      {"box_2d": [150, 250, 300, 400], "what": "a face"}], "focus": [300, 450]}
    reply.update(changes)
    return json.dumps(reply)


# read_facts


def test_a_good_reply_becomes_shares_with_focus_as_x_then_y_and_boxes_as_left_top_right_bottom():
    assert pf.read_facts(good()) == {"focus": [0.45, 0.3], "keep": [[0.2, 0.1, 0.8, 0.6], [0.25, 0.15, 0.4, 0.3]],
                                     "sure": True}


def test_box_2d_is_ymin_xmin_ymax_xmax_in_thousandths():
    facts = pf.read_facts(good(keep=[{"box_2d": [10, 20, 30, 40], "what": "x"}], focus=[1, 2]))
    assert facts["keep"] == [[0.02, 0.01, 0.04, 0.03]] and facts["focus"] == [0.002, 0.001]


def test_shares_are_rounded_to_four_decimals():
    facts = pf.read_facts(good(keep=[{"box_2d": [1, 2, 333.33333, 3], "what": "x"}], focus=[1000, 0]))
    assert facts["keep"] == [[0.002, 0.001, 0.003, 0.3333]] and facts["focus"] == [0.0, 1.0]


def test_a_fenced_reply_is_read():
    assert pf.read_facts("```json\n" + good() + "\n```")["sure"] is True
    assert pf.read_facts("```\n" + good() + "\n```")["sure"] is True


def test_no_boxes_is_a_sure_answer():
    assert pf.read_facts(good(keep=[])) == {"focus": [0.45, 0.3], "keep": [], "sure": True}


def test_eight_boxes_are_allowed_and_nine_are_not():
    box = {"box_2d": [0, 0, 10, 10], "what": "x"}
    assert pf.read_facts(good(keep=[box] * 8))["sure"] is True
    assert pf.read_facts(good(keep=[box] * 9)) == UNSURE


@pytest.mark.parametrize("raw", [
    "not json", "", "[]", "null", "42", "{}",
    '{"keep": []}', '{"focus": [1, 2]}',
    good(keep="none"), good(keep={"box_2d": [0, 0, 1, 1]}), good(keep=["box"]), good(keep=[{"what": "x"}]),
    good(keep=[{"box_2d": [0, 0, 10], "what": "x"}]), good(keep=[{"box_2d": [0, 0, 10, 10, 5], "what": "x"}]),
    good(keep=[{"box_2d": [0, 0, 10, 1001], "what": "x"}]), good(keep=[{"box_2d": [-1, 0, 10, 10], "what": "x"}]),
    good(keep=[{"box_2d": [0, 0, 10, 0], "what": "x"}]),
    good(keep=[{"box_2d": [0, 0, 0, 10], "what": "x"}]),
    good(keep=[{"box_2d": [10, 0, 5, 10], "what": "x"}]),
    good(keep=[{"box_2d": [0, 10, 10, 5], "what": "x"}]),
    good(keep=[{"box_2d": ["0", 0, 10, 10], "what": "x"}]),
    good(keep=[{"box_2d": [True, 0, 10, 10], "what": "x"}]),
    good(keep=[{"box_2d": [None, 0, 10, 10], "what": "x"}]),
    good(focus=[1001, 5]), good(focus=[5, -1]), good(focus=[5]), good(focus=[1, 2, 3]), good(focus=["a", "b"]),
    good(focus=None), good(focus=500),
    '{"keep": [{"box_2d": [0, 0, NaN, 10]}], "focus": [1, 2]}',
    '{"keep": [], "focus": [NaN, 2]}',
], ids=lambda raw: str(raw)[:48])
def test_any_fault_gives_the_unsure_facts(raw):
    assert pf.read_facts(raw) == UNSURE


def test_the_unsure_facts_are_new_each_time():
    pf.read_facts("nope")["keep"].append([0, 0, 1, 1])
    assert pf.read_facts("nope") == UNSURE


@pytest.mark.parametrize("raw", [None, 5, b"bytes", object()])
def test_read_facts_never_raises(raw):
    assert pf.read_facts(raw) == UNSURE


def test_the_prompt_says_what_to_mark_and_how_to_answer():
    text = pf.PROMPT
    for part in ("box_2d", "ymin", "xmin", "ymax", "xmax", "thousandths", "focus", "keep", "JSON", "face"):
        assert part in text
    assert pf.BY == "gemini-boxes@c1"


# ask


class Reply:
    def __init__(self, text, usage=None):
        self.text = text
        self.usage_metadata = usage


class FakeModels:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        result = self.answer(len(self.calls))
        if isinstance(result, BaseException):
            raise result
        return result if isinstance(result, (Reply, SimpleNamespace)) else Reply(result)

    def count_tokens(self, **kwargs):
        raise AssertionError("the fake guard never counts")


class FakeClient:
    def __init__(self, answer=lambda n: good()):
        self.models = FakeModels(answer)


class FakeGuard:
    automatic_accounting_enabled = False

    def __init__(self, cost="0.02", block_after=None):
        self.cost = cost
        self.block_after = block_after
        self.dispatched = 0

    def bounded_genai_request(self, operation, kwargs, **_):
        return kwargs

    def counted_genai_admission(self, operation, bounded, count_tokens):
        return {"maximum": self.cost, "reference": "ref",
                "input_token_usd_per_million": "3", "output_token_usd_per_million": "15"}

    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        if self.block_after is not None and self.dispatched >= self.block_after:
            raise SpendBlocked("invented refusal")
        self.dispatched += 1
        return fn()


def test_ask_makes_one_call_with_the_image_and_the_prompt_and_returns_the_facts_and_the_reply():
    client = FakeClient()
    facts, text = pf.ask(client, "gemini-3.8-flash", IMAGE, "image/jpeg")
    assert facts == pf.read_facts(good()) and text == good()
    (call,) = client.models.calls
    assert call["model"] == "gemini-3.8-flash"
    assert call["config"] == {"temperature": 0, "response_mime_type": "application/json", "max_output_tokens": 1500}
    assert pf.PROMPT in call["contents"]
    part = next(item for item in call["contents"] if not isinstance(item, str))
    assert part.inline_data.data == IMAGE and part.inline_data.mime_type == "image/jpeg"


def test_ask_gives_the_unsure_facts_and_no_text_on_an_exception_and_does_not_retry():
    client = FakeClient(lambda n: RuntimeError("invented fault"))
    assert pf.ask(client, "m", IMAGE, "image/png") == (UNSURE, "")
    assert len(client.models.calls) == 1


def test_ask_on_a_reply_that_cannot_be_read_keeps_the_text():
    facts, text = pf.ask(FakeClient(lambda n: "not json"), "m", IMAGE, "image/png")
    assert facts == UNSURE and text == "not json"


def test_ask_never_raises_on_a_reply_with_no_text():
    class Odd:
        @property
        def text(self):
            raise ValueError("blocked")

    assert pf.ask(FakeClient(lambda n: Odd()), "m", IMAGE, "image/png") == (UNSURE, "")


# the script


def plan(*ids):
    return ",".join(f"2026-12-{day:02d}={name}" for day, name in zip(range(1, 40), ids))


class Fetcher:
    def __init__(self, missing=(), fault=()):
        self.urls, self.missing, self.fault = [], set(missing), set(fault)

    def __call__(self, url):
        self.urls.append(url)
        if any(name in url for name in self.fault):
            raise OSError("invented fault")
        if any(name in url for name in self.missing):
            return None
        return IMAGE, "image/jpeg"


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(fetch=Fetcher(), client=FakeClient(), guard=FakeGuard(), now=DAYTIME,
                            store=InMemoryStateStore(), real_gate=trial._is_firestore)
    monkeypatch.setattr(trial, "_store", lambda: state.store)
    monkeypatch.setattr(trial, "_is_firestore", lambda store: True)
    monkeypatch.setattr(trial, "_fetch", lambda url: state.fetch(url))
    monkeypatch.setattr(trial, "_client_and_guard", lambda: (state.client, state.guard))
    state.clock = None
    monkeypatch.setattr(trial, "_now", lambda: state.clock["now"] if state.clock else state.now)
    return state


def run(*argv):
    return trial.main(["run", *argv])


def output(capsys):
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    return json.loads(lines[0])


@pytest.mark.parametrize("pairs, cap", [
    ("2026-12-01=abc", "0.1"), ("2026-12-01=" + "a" * 21, "0.1"), ("2026-12-01=ab/cdefg", "0.1"),
    ("2026-12-01=abc def", "0.1"), ("2026-12-01=", "0.1"), ("=abcdef", "0.1"),
    ("2026-13-01=abcdef", "0.1"), ("2026-1-1=abcdef", "0.1"), ("20261201=abcdef", "0.1"),
    ("2026-12-01=abcdef,", "0.1"), ("", "0.1"), ("2026-12-01=abcdef,2026-12-01=ghijkl", "0.1"),
    (plan(*["abcdef"] * 2) + ",2026-12-01=ghijkl", "0.1"),
    (",".join(f"2026-{m:02d}-{d:02d}=abcdef" for m in (1, 2) for d in range(1, 17)), "0.1"),
    ("2026-12-01=abcdef", "0.51"), ("2026-12-01=abcdef", "0"), ("2026-12-01=abcdef", "-0.1"),
    ("2026-12-01=abcdef", "abc"), ("2026-12-01=abcdef", ""), ("2026-12-01=abcdef", "NaN"),
    ("2026-12-01=abcdef", "Infinity"), ("2026-12-01=abcdef", "1e-1"),
])
def test_a_bad_plan_or_cap_is_refused_before_any_fetch_or_call(world, capsys, pairs, cap):
    assert run("--plan", pairs, "--max-usd", cap) == 2
    assert world.fetch.urls == [] and world.client.models.calls == []
    assert "{" not in capsys.readouterr().out


def test_thirty_pairs_and_a_cap_of_fifty_cents_are_allowed(world, capsys):
    world.guard = FakeGuard(cost="0.01")
    pairs = ",".join(f"2026-11-{day:02d}=abcdef{day}" for day in range(1, 31))
    assert run("--plan", pairs, "--max-usd", "0.50") == 0
    assert output(capsys)["calls"] == 30


def test_without_a_live_client_the_run_is_refused(world, monkeypatch, capsys):
    monkeypatch.setattr(trial, "_client_and_guard", lambda: (None, None))
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 2
    assert world.fetch.urls == [] and "{" not in capsys.readouterr().out


def test_a_run_fetches_each_photograph_asks_once_and_prints_one_json_object_of_numbers_only(world, capsys):
    assert run("--plan", plan("abcdef", "Gh-ijk_l"), "--max-usd", "0.50") == 0
    assert world.fetch.urls == ["https://unsplash.com/photos/abcdef/download?force=true&w=1080",
                                "https://unsplash.com/photos/Gh-ijk_l/download?force=true&w=1080"]
    result = output(capsys)
    assert list(result) == ["by", "nights", "calls", "not_fetched", "stopped", "spent_usd", "unparsed"]
    assert result["unparsed"] == 0
    assert result["by"] == "gemini-boxes@c1" and result["calls"] == 2
    assert result["not_fetched"] == [] and result["stopped"] is None and result["spent_usd"] == "0.0400"
    assert result["nights"] == {"2026-12-01": pf.read_facts(good()), "2026-12-02": pf.read_facts(good())}
    assert "what" not in json.dumps(result) and "lamp" not in json.dumps(result)

    def only_numbers(value):
        if isinstance(value, list):
            return all(only_numbers(item) for item in value)
        return isinstance(value, (int, float, bool))

    assert all(set(facts) == {"focus", "keep", "sure"} and only_numbers(list(facts.values()))
               for facts in result["nights"].values())
    assert {call["model"] for call in world.client.models.calls} == {"gemini-3.8-flash"}


def test_an_unreadable_reply_is_an_unsure_night_that_still_cost_a_call(world, capsys):
    world.client = FakeClient(lambda n: "not json")
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    result = output(capsys)
    assert result["nights"] == {"2026-12-01": UNSURE} and result["calls"] == 1 and result["unparsed"] == 1


def test_unparsed_counts_the_calls_whose_reply_did_not_parse_and_only_those(world, capsys):
    world.client = FakeClient(lambda n: "not json" if n == 2 else good())
    run("--plan", plan("abcdef", "ghijkl", "mnopqr"), "--max-usd", "0.4")
    result = output(capsys)
    assert result["calls"] == 3 and result["unparsed"] == 1 and isinstance(result["unparsed"], int)


def test_a_night_not_fetched_is_not_an_unparsed_reply(world, capsys):
    world.fetch = Fetcher(missing=["abcdef"])
    run("--plan", plan("abcdef"), "--max-usd", "0.4")
    assert output(capsys)["unparsed"] == 0


def test_the_used_cost_replaces_the_reserved_one_when_the_reply_says_it(world, capsys):
    usage = SimpleNamespace(prompt_token_count=1000, total_token_count=1100)
    world.client = FakeClient(lambda n: Reply(good(), usage))
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    # 1000 input tokens at 3 and 100 output tokens at 15 dollars per million.
    assert output(capsys)["spent_usd"] == "0.0045"


def test_the_cap_stops_the_run_before_the_call_that_could_pass_it(world, capsys):
    world.guard = FakeGuard(cost="0.03")
    assert run("--plan", plan("abcdef", "ghijkl", "mnopqr"), "--max-usd", "0.05") == 0
    result = output(capsys)
    assert result["stopped"] == "cap" and result["calls"] == 1 and list(result["nights"]) == ["2026-12-01"]
    assert len(world.client.models.calls) == 1 and world.guard.dispatched == 1
    assert Decimal(result["spent_usd"]) <= Decimal("0.05")


def test_a_cap_below_the_first_reserved_cost_makes_no_call(world, capsys):
    world.guard = FakeGuard(cost="0.40")
    run("--plan", plan("abcdef"), "--max-usd", "0.3")
    result = output(capsys)
    assert result["stopped"] == "cap" and result["calls"] == 0 and result["nights"] == {}
    assert result["spent_usd"] == "0.0000" and world.client.models.calls == []


def test_a_night_that_was_not_fetched_costs_nothing_and_is_named(world, capsys):
    world.fetch = Fetcher(missing=["ghijkl"], fault=["mnopqr"])
    run("--plan", plan("abcdef", "ghijkl", "mnopqr"), "--max-usd", "0.1")
    result = output(capsys)
    assert result["not_fetched"] == ["2026-12-02", "2026-12-03"]
    assert list(result["nights"]) == ["2026-12-01"] and result["calls"] == 1
    assert result["spent_usd"] == "0.0200" and len(world.client.models.calls) == 1


def test_no_call_is_made_between_three_and_five_in_new_york(world, capsys):
    world.now = QUIET
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    result = output(capsys)
    assert result["stopped"] == "quiet_hours" and result["calls"] == 0 and world.client.models.calls == []


def test_the_clock_passing_three_while_a_photograph_is_fetched_stops_the_call_at_admission(world, capsys):
    clock = {"now": datetime(2026, 12, 17, 7, 59, 59, tzinfo=timezone.utc)}  # 02:59:59 in New York
    world.now = None
    world.fetch = Fetcher()
    original = world.fetch.__call__

    def slow(url):
        clock["now"] = datetime(2026, 12, 17, 8, 0, 1, tzinfo=timezone.utc)
        return original(url)

    world.fetch = slow
    world.clock = clock
    run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.4")
    result = output(capsys)
    assert result["stopped"] == "quiet_hours" and result["calls"] == 0 and result["spent_usd"] == "0.0000"
    assert world.client.models.calls == [] and world.guard.dispatched == 0 and result["nights"] == {}


def test_every_night_not_fetched_exits_four_and_one_fetched_night_does_not(world, capsys):
    world.fetch = Fetcher(missing=["abcdef", "ghijkl"])
    assert run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.1") == 4
    result = output(capsys)
    assert result["calls"] == 0 and result["not_fetched"] == ["2026-12-01", "2026-12-02"]
    world.fetch = Fetcher(missing=["abcdef"])
    assert run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.1") == 0
    capsys.readouterr()


def test_a_refusal_by_the_spend_guard_stops_the_run(world, capsys):
    world.guard = FakeGuard(block_after=1)
    run("--plan", plan("abcdef", "ghijkl", "mnopqr"), "--max-usd", "0.4")
    result = output(capsys)
    assert result["stopped"] == "blocked" and list(result["nights"]) == ["2026-12-01"]
    assert len(world.client.models.calls) == 1


def test_a_call_that_fails_after_it_was_admitted_keeps_its_cost_and_the_run_goes_on(world, capsys):
    world.client = FakeClient(lambda n: RuntimeError("invented fault") if n == 1 else good())
    run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.4")
    result = output(capsys)
    assert result["calls"] == 2 and result["nights"]["2026-12-01"] == UNSURE
    assert result["nights"]["2026-12-02"]["sure"] is True


# the fetch


class Response:
    def __init__(self, body, kind):
        self.body, self.headers = body, {"Content-Type": kind}
        self.read_sizes = []
        self.final = None
        self.position = 0

    def geturl(self):
        return self.final

    def read(self, size=-1):
        self.read_sizes.append(size)
        start, self.position = self.position, len(self.body) if size < 0 else min(len(self.body), self.position + size)
        return self.body[start:self.position]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_fetch_takes_a_jpeg_or_png_up_to_five_megabytes_and_nothing_else(monkeypatch):
    seen = {}

    def fake_open(request, timeout=None):
        seen["url"], seen["timeout"] = request.full_url, timeout
        if seen["response"].final is None:
            seen["response"].final = request.full_url
        return seen["response"]

    monkeypatch.setattr(trial, "_open", fake_open)
    seen["response"] = Response(b"abc", "image/png")
    assert trial._fetch("https://unsplash.com/photos/abcdef/download?force=true&w=1080") == (b"abc", "image/png")
    assert seen["timeout"] == 20
    seen["response"] = Response(b"abc", "image/jpeg; charset=binary")
    assert trial._fetch("https://unsplash.com/x") == (b"abc", "image/jpeg")
    seen["response"] = Response(b"abc", "text/html")
    assert trial._fetch("https://unsplash.com/x") is None
    seen["response"] = Response(b"x" * (5 * 1024 * 1024 + 1), "image/jpeg")
    assert trial._fetch("https://unsplash.com/x") is None
    seen["response"] = Response(b"x" * (5 * 1024 * 1024), "image/jpeg")
    assert trial._fetch("https://unsplash.com/x") is not None


@pytest.mark.parametrize("final, taken", [
    ("https://images.unsplash.com/photo-1", True), ("https://unsplash.com/photos/abcdef", True),
    ("https://evil.example/photo.jpg", False), ("http://images.unsplash.com/photo-1", False),
    ("https://notunsplash.com/photo-1", False), ("https://unsplash.com.evil.example/photo-1", False),
    ("https://evil.example/unsplash.com", False), ("https://user@evil.example/.unsplash.com", False),
    ("", False),
])
def test_fetch_refuses_a_photograph_whose_final_address_after_redirects_is_not_https_on_unsplash(monkeypatch, final, taken):
    response = Response(b"abc", "image/jpeg")
    response.final = final or "x"
    if not final:
        response.geturl = lambda: None
    monkeypatch.setattr(trial, "_open", lambda request, timeout=None: response)
    assert (trial._fetch("https://unsplash.com/photos/abcdef/download?force=true&w=1080") is not None) is taken


def test_a_final_address_on_another_host_counts_as_not_fetched_and_costs_nothing(world, monkeypatch, capsys):
    response = Response(b"abc", "image/jpeg")
    response.final = "https://evil.example/photo.jpg"
    monkeypatch.setattr(trial, "_fetch", trial.__dict__["_fetch"])
    monkeypatch.setattr(trial, "_open", lambda request, timeout=None: response)
    world.fetch = trial._fetch
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 4
    result = output(capsys)
    assert result["not_fetched"] == ["2026-12-01"] and result["calls"] == 0 and result["spent_usd"] == "0.0000"
    assert world.client.models.calls == []


def test_fetch_gives_none_on_any_fault(monkeypatch):
    def fake_open(request, timeout=None):
        raise OSError("invented fault")

    monkeypatch.setattr(trial, "_open", fake_open)
    assert trial._fetch("https://unsplash.com/x") is None


def test_a_fetch_that_trickles_past_thirty_seconds_in_total_stops(monkeypatch):
    clock = {"now": 100.0}

    class Trickle(Response):
        def read(self, size=-1):
            clock["now"] += 5
            return b"x" if self.position < 3 else b""

    response = Trickle(b"abcdef", "image/jpeg")
    response.final = "https://images.unsplash.com/photo-1"
    monkeypatch.setattr(trial, "_monotonic", lambda: clock["now"])
    monkeypatch.setattr(trial, "_open", lambda request, timeout=None: response)
    assert trial._fetch("https://unsplash.com/x") is None
    clock["now"] = 100.0
    quick = Response(b"abcdef", "image/jpeg")
    quick.final = "https://images.unsplash.com/photo-1"
    monkeypatch.setattr(trial, "_open", lambda request, timeout=None: quick)
    assert trial._fetch("https://unsplash.com/x") == (b"abcdef", "image/jpeg")


# the redirect hops and the exact hosts


@pytest.mark.parametrize("url, taken", [
    ("https://unsplash.com/photos/abcdef", True), ("https://images.unsplash.com/photo-1", True),
    ("https://evil.unsplash.com/photo-1", False), ("https://plus.unsplash.com/photo-1", False),
    ("https://a.images.unsplash.com/photo-1", False), ("http://images.unsplash.com/photo-1", False),
    ("https://UNSPLASH.com.evil.example/", False), ("https://evil.example/", False), (None, False),
])
def test_only_https_on_unsplash_com_and_images_unsplash_com_are_taken(url, taken):
    assert trial._unsplash(url) is taken


class Serve:
    """A local server on 127.0.0.1 that sends the given reply to every request and remembers the paths asked."""

    def __init__(self, status=200, location=None, body=b"x", kind="image/jpeg"):
        self.paths = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.paths.append(self.path)
                self.send_response(status)
                if location:
                    self.send_header("Location", location() if callable(location) else location)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/photo"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_a_redirect_to_a_host_that_is_not_unsplash_is_never_followed():
    target = Serve()
    first = Serve(status=302, location=lambda: target.url)
    try:
        assert trial._fetch(first.url) is None
        assert first.paths == ["/photo"] and target.paths == []
    finally:
        first.close()
        target.close()


def test_without_a_redirect_the_opener_still_reads_a_plain_reply_but_the_final_host_is_checked():
    plain = Serve()
    try:
        assert trial._fetch(plain.url) is None  # a local address is not unsplash
        assert plain.paths == ["/photo"]
    finally:
        plain.close()


def test_the_redirect_handler_allows_a_hop_to_an_exact_unsplash_host_only():
    handler = trial._SameHostRedirects()
    request = trial.urllib.request.Request("https://unsplash.com/photos/abcdef/download")
    headers = {}
    for target in ("https://images.unsplash.com/photo-1", "https://unsplash.com/photo-1"):
        assert handler.redirect_request(request, None, 302, "Found", headers, target) is not None
    for target in ("https://evil.unsplash.com/x", "http://images.unsplash.com/x", "https://evil.example/x"):
        with pytest.raises(OSError):
            handler.redirect_request(request, None, 302, "Found", headers, target)


# the wrapper


@pytest.mark.parametrize("where", ["client", "trial"])
def test_any_exception_prints_only_the_fixed_failed_line_and_exits_nonzero(world, monkeypatch, capsys, where):
    def boom(*args, **kwargs):
        print("a private line from a library")
        raise RuntimeError("private exception text")

    monkeypatch.setattr(trial, "_client_and_guard" if where == "client" else "run_trial", boom)
    code = run("--plan", plan("abcdef"), "--max-usd", "0.1")
    out = capsys.readouterr()
    assert code == 3 and out.out == "[photo_facts_trial] failed=1\n" and out.err == ""


def test_an_interrupt_prints_only_the_fixed_failed_line(world, monkeypatch, capsys):
    def stop(*args, **kwargs):
        raise KeyboardInterrupt("private")

    monkeypatch.setattr(trial, "run_trial", stop)
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 3
    assert capsys.readouterr().out == "[photo_facts_trial] failed=1\n"


def test_a_line_a_library_prints_during_a_good_run_is_not_shown(world, monkeypatch, capsys):
    real = trial.run_trial

    def noisy(*args, **kwargs):
        print("a guard line")
        return real(*args, **kwargs)

    monkeypatch.setattr(trial, "run_trial", noisy)
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    assert output(capsys)["calls"] == 1


def test_a_fenced_reply_with_a_trailing_newline_still_parses():
    text = '```json\n{"keep": [{"box_2d": [100, 200, 300, 400], "what": "a face"}], "focus": [500, 500]}\n```\n'
    facts = pf.read_facts(text)
    assert facts["sure"] is True and facts["keep"] == [[0.2, 0.1, 0.4, 0.3]]


# reasons

def ended(text, finish="STOP", usage=None):
    return SimpleNamespace(text=text, usage_metadata=usage, model_version="m-1",
                           candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name=finish))])


def test_a_good_reply_reads_as_ok_with_the_reply_kept_for_its_counts():
    reply = ended(good())
    reading = pf.read(FakeClient(lambda n: reply), "m", IMAGE, "image/png")
    assert reading.reason == "ok" and reading.facts == pf.read_facts(good()) and reading.text == good()
    assert reading.reply is reply


def test_a_reply_that_cannot_be_read_is_malformed():
    reading = pf.read(FakeClient(lambda n: "not json"), "m", IMAGE, "image/png")
    assert reading.reason == "malformed" and reading.facts == UNSURE and reading.text == "not json"


@pytest.mark.parametrize("text", [good(), good()[:-9], "", "not json"])
def test_a_reply_that_stopped_at_the_limit_is_cut_off_whatever_its_text_says(text):
    reading = pf.read(FakeClient(lambda n: ended(text, "MAX_TOKENS")), "m", IMAGE, "image/png")
    assert reading.reason == "cut_off" and reading.facts == UNSURE


def test_a_fault_or_a_reply_with_no_text_is_failed_and_costs_no_retry():
    class Odd(Reply):
        def __init__(self):
            pass

        @property
        def text(self):
            raise ValueError("blocked")

    client = FakeClient(lambda n: RuntimeError("invented fault"))
    reading = pf.read(client, "m", IMAGE, "image/png")
    assert (reading.reason, reading.facts, reading.text, reading.reply) == ("failed", UNSURE, "", None)
    assert len(client.models.calls) == 1
    assert pf.read(FakeClient(lambda n: Odd()), "m", IMAGE, "image/png").reason == "failed"


def test_the_reasons_and_the_ones_asked_again():
    assert pf.REASONS == ("ok", "malformed", "cut_off", "failed")
    assert pf.MEASURE_AGAIN == ("malformed", "cut_off", "failed")


def test_ask_still_hides_the_reason_and_the_reply_limit_is_set():
    assert pf.ask(FakeClient(lambda n: ended(good(), "MAX_TOKENS")), "m", IMAGE, "image/png") == (UNSURE, good())
    assert pf.MAX_OUTPUT_TOKENS == 1500


# the records

DAY1, DAY2 = "2026-12-01", "2026-12-02"
KIND = "photo_facts_trial"


def record(world, day=DAY1):
    return world.store.load_run_record(f"{KIND}:{day}")


def stored(store, day, **fields):
    store.save_run_record(f"{KIND}:{day}", {"kind": KIND, "date": day, "run_id": f"{KIND}:{day}",
                                            "written_at": "2030-02-01T00:00:00+00:00", **fields})


def test_a_night_is_stored_with_its_own_run_id_its_reason_and_numbers_only(world, capsys):
    usage = SimpleNamespace(prompt_token_count=1000, total_token_count=1100, thoughts_token_count=40)
    world.client = FakeClient(lambda n: Reply(good(), usage))
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    saved = record(world)
    assert saved["run_id"] == f"{KIND}:{DAY1}" and saved["kind"] == KIND and saved["date"] == DAY1
    assert saved["reason"] == "ok" and saved["facts"] == pf.read_facts(good()) and saved["by"] == pf.BY
    assert saved["model"] == "gemini-3.8-flash" and len(saved["prompt_sha256"]) == 64
    assert saved["reply_facts"]["output_tokens"] == 100 and saved["reply_facts"]["thinking_tokens"] == 40
    assert Decimal(saved["charged_usd"]) == Decimal("0.0045") and saved["settled_from_usage"] is True
    assert "lamp" not in json.dumps(saved) and "abcdef" not in json.dumps(saved)
    assert list(output(capsys)) == ["by", "nights", "calls", "not_fetched", "stopped", "spent_usd", "unparsed"]


def test_a_reply_without_usage_is_charged_its_reserve(world):
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    assert Decimal(record(world)["charged_usd"]) == Decimal("0.02") and record(world)["settled_from_usage"] is False


@pytest.mark.parametrize("reply, reason", [("not json", "malformed"), (ended(good(), "MAX_TOKENS"), "cut_off")])
def test_an_unsure_night_stores_the_reason_and_no_facts_worth_keeping(world, reply, reason):
    world.client = FakeClient(lambda n: reply)
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    assert record(world)["reason"] == reason and record(world)["facts"] == UNSURE


@pytest.mark.parametrize("reply", ["not json", ended("", "MAX_TOKENS"), RuntimeError("invented fault")])
def test_a_malformed_cut_off_or_failed_night_is_asked_again_on_the_next_start(world, capsys, reply):
    world.client = FakeClient(lambda n: reply)
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    capsys.readouterr()
    world.client = FakeClient()
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    assert len(world.client.models.calls) == 1 and record(world)["reason"] == "ok"
    assert Decimal(record(world)["charged_usd"]) == Decimal("0.04")


def test_a_night_with_its_facts_is_not_asked_or_fetched_again_and_its_facts_are_given(world, capsys):
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    capsys.readouterr()
    world.client, world.fetch = FakeClient(), Fetcher()
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    assert world.client.models.calls == [] and world.fetch.urls == []
    result = output(capsys)
    assert result["calls"] == 0 and result["nights"] == {DAY1: pf.read_facts(good())} and result["unparsed"] == 0
    assert Decimal(record(world)["charged_usd"]) == Decimal("0.02")


def test_a_record_of_another_producer_is_asked_again_and_its_cost_stays_in_the_sum(world):
    stored(world.store, DAY1, record_schema=1, cost_usd="0.1000", facts={"focus": [0.5, 0.5], "keep": [], "tones": []})
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    assert record(world)["by"] == pf.BY and Decimal(record(world)["charged_usd"]) == Decimal("0.12")


def test_a_charge_is_stored_before_the_reply_lands(world):
    seen = []
    world.client = FakeClient(lambda n: seen.append(record(world)) or good())
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    assert seen[0]["reason"] == "failed" and seen[0]["facts"] is None and Decimal(seen[0]["charged_usd"]) == Decimal("0.02")
    assert seen[0]["run_id"] == f"{KIND}:{DAY1}" and record(world)["reason"] == "ok"


def test_a_call_that_fails_after_dispatch_leaves_its_reserve_stored_and_counted(world):
    world.client = FakeClient(lambda n: RuntimeError("invented fault"))
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 0
    assert record(world)["reason"] == "failed" and Decimal(record(world)["charged_usd"]) == Decimal("0.02")
    assert trial.room(world.store, Decimal("0.50")) == Decimal("0.48")


class LateGuard(FakeGuard):
    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        fn()
        raise SpendBlocked("invented late refusal")


def test_a_block_after_the_call_was_dispatched_keeps_the_reserve(world, capsys):
    world.guard = LateGuard()
    run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.4")
    assert output(capsys)["stopped"] == "blocked"
    assert record(world)["reason"] == "failed" and Decimal(record(world)["charged_usd"]) == Decimal("0.02")
    assert record(world, DAY2) is None and trial.room(world.store, Decimal("0.50")) == Decimal("0.48")


class EarlyGuard(FakeGuard):
    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        error = SpendBlocked("invented refusal")
        error.refused_before_dispatch = True
        raise error


def test_a_refusal_before_dispatch_takes_the_placeholder_back_and_the_money_with_it(world, capsys):
    world.guard = EarlyGuard()
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    result = output(capsys)
    assert result["stopped"] == "blocked" and result["spent_usd"] == "0.0000" and record(world) is None
    assert world.store.load_run_records(kind=KIND) == []


def test_a_refusal_before_dispatch_puts_an_earlier_record_back_as_it_was(world):
    world.client = FakeClient(lambda n: "not json")
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    before = record(world)
    world.guard = EarlyGuard()
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    assert record(world) == before


def test_a_charge_that_cannot_be_stored_stops_the_call_before_it_is_made(world, capsys):
    class Down(InMemoryStateStore):
        def save_run_record(self, run_id, document):
            raise OSError("down")

    world.store = Down()
    run("--plan", plan("abcdef"), "--max-usd", "0.1")
    result = output(capsys)
    assert world.client.models.calls == [] and world.guard.dispatched == 0
    assert result["stopped"] == "blocked" and result["spent_usd"] == "0.0000"


def test_a_failed_final_write_leaves_the_reserve_stored_and_stops_with_its_own_word(world, capsys):
    class FailsOnce(InMemoryStateStore):
        writes = 0

        def save_run_record(self, run_id, document):
            self.writes += 1
            if self.writes > 1:
                raise OSError("down")
            super().save_run_record(run_id, document)

    world.store = FailsOnce()
    assert run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.4") == 3
    assert output(capsys)["stopped"] == "unstored"
    assert record(world)["reason"] == "failed" and trial.room(world.store, Decimal("0.50")) == Decimal("0.48")


def test_no_charge_carries_over_from_an_earlier_night(world, monkeypatch):
    usage = SimpleNamespace(prompt_token_count=1000, total_token_count=1100)
    world.client = FakeClient(lambda n: Reply(good(), usage))
    real, asked = pf.read, []

    def second_never_reaches_the_model(client, model, image, mime):
        asked.append(1)
        if len(asked) == 2:
            return pf.Reading(UNSURE, "failed", "", None)
        return real(client, model, image, mime)

    monkeypatch.setattr(pf, "read", second_never_reaches_the_model)
    run("--plan", plan("abcdef", "ghijkl"), "--max-usd", "0.1")
    assert Decimal(record(world)["charged_usd"]) == Decimal("0.0045")
    second = record(world, DAY2)
    assert second["settled_from_usage"] is False and Decimal(second["charged_usd"] or "0") == 0


# the one cap across starts


def test_the_room_is_the_cap_less_what_every_start_charged(world):
    stored(world.store, "2030-01-01", charged_usd="0.2000")
    stored(world.store, "2030-01-02", charged_usd="0.1500")
    stored(world.store, "2030-01-03", charged_usd=None)
    assert trial.room(world.store, Decimal("0.50")) == Decimal("0.15")
    assert trial.room(world.store, Decimal("0.10")) == Decimal("0.10")


def test_every_record_counts_past_the_first_fifty(world):
    for number in range(60):
        stored(world.store, f"2030-01-{number % 28 + 1:02d}-{number}", charged_usd="0.0050")
    assert trial.room(world.store, Decimal("0.50")) == Decimal("0.20")


def test_nothing_left_gives_no_room(world):
    stored(world.store, "2030-01-01", charged_usd="0.5000")
    assert trial.room(world.store, Decimal("0.50")) is None
    stored(world.store, "2030-01-02", charged_usd="0.0100")
    assert trial.room(world.store, Decimal("0.50")) is None


def test_a_schema_one_record_counts_its_cost_usd_when_it_has_no_charged_usd(world):
    stored(world.store, "2030-01-01", record_schema=1, cost_usd="0.2000")
    stored(world.store, "2030-01-02", charged_usd="0.1000")
    assert trial.room(world.store, Decimal("0.50")) == Decimal("0.20")


@pytest.mark.parametrize("charge", ["lots", "-1", "NaN"])
def test_a_charge_that_cannot_be_read_counts_as_the_whole_cap(world, charge):
    stored(world.store, "2030-01-01", charged_usd=charge)
    assert trial.room(world.store, Decimal("0.50")) is None


def test_a_record_of_another_kind_is_not_counted(world):
    world.store.save_run_record("other:1", {"kind": "other", "run_id": "other:1", "charged_usd": "0.4000",
                                            "written_at": "2030-02-01T00:00:00+00:00"})
    assert trial.room(world.store, Decimal("0.50")) == Decimal("0.50")


def test_a_start_with_nothing_left_refuses_before_any_fetch_or_call(world, capsys):
    stored(world.store, "2030-01-01", charged_usd="0.5000")
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 2
    assert capsys.readouterr().out.strip() == "[photo_facts_trial] refused=%d" % trial.REFUSE_SPENT
    assert world.fetch.urls == [] and world.client.models.calls == []


def test_a_start_may_spend_only_what_earlier_starts_left(world, capsys):
    stored(world.store, "2030-01-01", charged_usd="0.4700")
    run("--plan", plan("abcdef", "ghijkl", "mnopqr"), "--max-usd", "0.50")
    result = output(capsys)
    assert result["stopped"] == "cap" and result["calls"] == 1 and Decimal(result["spent_usd"]) <= Decimal("0.03")


# the real store


def test_the_gate_wants_the_firestore_backend_and_a_firestore_store(world, monkeypatch):
    gate = world.real_gate
    firestore = object.__new__(FirestoreStateStore)
    monkeypatch.setenv("STATE_STORE_BACKEND", "firestore")
    assert gate(firestore) is True and gate(InMemoryStateStore()) is False
    monkeypatch.setenv("STATE_STORE_BACKEND", "json")
    assert gate(firestore) is False
    monkeypatch.delenv("STATE_STORE_BACKEND")
    assert gate(firestore) is False


def test_any_other_store_is_refused_before_a_fetch_or_a_call(world, monkeypatch, capsys):
    monkeypatch.setattr(trial, "_is_firestore", world.real_gate)
    monkeypatch.setenv("STATE_STORE_BACKEND", "json")
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 2
    monkeypatch.setenv("STATE_STORE_BACKEND", "firestore")
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 2
    refused = "[photo_facts_trial] refused=%d" % trial.REFUSE_STORE
    assert capsys.readouterr().out.strip().splitlines() == [refused, refused]
    assert world.fetch.urls == [] and world.client.models.calls == [] and world.store.load_run_records() == []


def test_a_firestore_store_passes_the_gate_and_the_client_check_comes_next(world, monkeypatch, capsys):
    monkeypatch.setattr(trial, "_is_firestore", world.real_gate)
    monkeypatch.setenv("STATE_STORE_BACKEND", "firestore")
    monkeypatch.setattr(trial, "_store", lambda: object.__new__(FirestoreStateStore))
    monkeypatch.setattr(trial, "_client_and_guard", lambda: (None, None))
    assert run("--plan", plan("abcdef"), "--max-usd", "0.1") == 2
    assert capsys.readouterr().out.strip() == "[photo_facts_trial] refused=%d" % trial.REFUSE_CLIENT
