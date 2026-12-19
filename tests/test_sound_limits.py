"""The limits of the nightly music choice: each call, the night and the month. Fakes only."""
from __future__ import annotations

from decimal import Decimal

import pytest

from src.sound import choice, limits
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client, refused_before_dispatch

D = Decimal


def record(day, *holds):
    return {"date": day, "held_usd": list(holds)}


def test_month_room_is_the_limit_less_the_holds_of_this_month_only():
    records = [record("2026-12-01", "0.1000", "0.0500"), record("2026-11-30", "9"), record("2026-12-02")]
    assert limits.month_room(records, "2026-12-19") == D("7.75") - D("0.15")


def test_the_night_may_hold_25_cents_the_month_31_such_nights_and_the_three_calls_what_they_held_before():
    assert limits.NIGHT_USD == D("0.25") and limits.MONTH_USD == D("7.75") == 31 * limits.NIGHT_USD
    assert limits.CALL_USD == (D("0.0504"), D("0.0454"), D("0.0504"))


def test_month_room_refuses_a_figure_it_cannot_read():
    for bad in ({"date": "2026-12-01"}, {"date": "2026-12-01", "held_usd": "0.1"},
                {"date": "2026-12-01", "held_usd": ["lots"]}, {"date": "2026-12-01", "held_usd": ["-1"]},
                {"date": "2026-12-01", "held_usd": ["NaN"]}):
        with pytest.raises(limits.LimitRefused) as stopped:
            limits.month_room([bad], "2026-12-19")
        assert stopped.value.reason == "record_unreadable"


def test_what_may_still_be_held_is_the_least_of_the_months_room_and_the_nights_limit_less_the_holds():
    guard = limits.NightGuard(FakeGuard("0.02", "0.02"), lambda held: None, D("0.10"), call_usd=(D("0.025"),) * 10, night_usd=D("0.25"))
    assert guard.left() == D("0.10")
    guard.counted_genai_admission("op", {}, None)
    assert guard.left() == D("0.08")
    wide = limits.NightGuard(FakeGuard("0.02"), lambda held: None, D("7"), call_usd=(D("0.025"),) * 10, night_usd=D("0.25"))
    assert wide.left() == D("0.25")
    wide.counted_genai_admission("op", {}, None)
    assert wide.left() == D("0.23")


def test_month_room_never_goes_below_zero():
    assert limits.month_room([record("2026-12-01", "8")], "2026-12-19") == 0


class FakeGuard:
    """Stands in for the spend guard: prices every call at the next figure of its list."""

    def __init__(self, *prices):
        self.prices = list(prices)
        self.sent = []
        self.other = "kept"

    def bounded_genai_request(self, operation, kwargs, **narrowing):
        return kwargs

    def counted_genai_admission(self, operation, bounded, count_tokens, **audio):
        return {"maximum": self.prices.pop(0), "reference": "ref"}

    def call(self, provider, operation, maximum, send, expected_reference=None):
        self.sent.append(maximum)
        return send()


class FakeSdk:
    def __init__(self):
        self.models = self
        self.count_tokens = None
        self.calls = 0

    def generate_content(self, **kwargs):
        self.calls += 1
        return "reply"


def night(*prices, room=D("4.65"), saved=None, fail_save=False):
    guard = FakeGuard(*prices)
    log = [] if saved is None else saved

    def save(holds):
        if fail_save:
            raise OSError("store down")
        log.append(list(holds))

    sdk = FakeSdk()
    watched = limits.NightGuard(guard, save, room)
    return guard_genai_client(sdk, watched), guard, sdk, watched, log


def ask(client):
    return client.models.generate_content(model="gemini-4-hydrogen", contents="x")


def test_three_calls_at_ten_percent_above_the_expected_holds_all_pass():
    client, guard, sdk, watched, saved = night("0.0503", "0.0453", "0.0503")
    for _ in range(3):
        assert ask(client) == "reply"
    assert sdk.calls == 3 and watched.held == [D("0.0503"), D("0.0453"), D("0.0503")]


@pytest.mark.parametrize("prices,failing", [(("0.05041",), 0), (("0.0504", "0.04541"), 1),
                                            (("0.0504", "0.0454", "0.05041"), 2)])
def test_a_call_above_its_limit_is_refused_before_it_is_sent(prices, failing):
    client, guard, sdk, watched, saved = night(*prices)
    for _ in range(failing):
        ask(client)
    with pytest.raises(limits.LimitRefused) as stopped:
        ask(client)
    assert stopped.value.reason == "call_limit" and refused_before_dispatch(stopped.value)
    assert sdk.calls == failing and len(watched.held) == failing


def test_a_fourth_call_is_refused():
    client, guard, sdk, watched, saved = night("0.03", "0.03", "0.03", "0.03")
    for _ in range(3):
        ask(client)
    with pytest.raises(limits.LimitRefused) as stopped:
        ask(client)
    assert stopped.value.reason == "call_limit" and sdk.calls == 3


def test_a_price_the_guard_did_not_give_is_refused():
    client, guard, sdk, watched, saved = night(None)
    with pytest.raises(limits.LimitRefused) as stopped:
        ask(client)
    assert stopped.value.reason == "call_limit" and sdk.calls == 0


@pytest.mark.parametrize("last, passes", [("0.05", True), ("0.0501", False)])
def test_the_night_is_summed_at_the_full_hold_and_may_reach_its_limit_but_not_pass_it(last, passes):
    watched = limits.NightGuard(FakeGuard("0.1", "0.1", last), lambda holds: None, D("4.65"), call_usd=(D("0.1"),) * 3)
    for _ in range(2):
        watched.counted_genai_admission("op", {}, None)
    if passes:
        watched.counted_genai_admission("op", {}, None)
        assert sum(watched.held) == limits.NIGHT_USD
        return
    with pytest.raises(limits.LimitRefused) as stopped:
        watched.counted_genai_admission("op", {}, None)
    assert stopped.value.reason == "call_limit" and watched.held == [D("0.1")] * 2


def test_a_month_without_room_refuses_with_its_own_code():
    client, guard, sdk, watched, saved = night("0.03", room=D("0.02"))
    with pytest.raises(limits.LimitRefused) as stopped:
        ask(client)
    assert stopped.value.reason == "month_limit" and sdk.calls == 0


def test_the_hold_is_saved_before_the_call_is_sent():
    seen = []
    client, guard, sdk, watched, saved = night("0.03")
    sdk.generate_content = lambda **kw: seen.append(list(saved)) or "reply"
    ask(client)
    assert seen == [[["0.03"]]]


def test_a_hold_that_cannot_be_saved_sends_nothing():
    client, guard, sdk, watched, saved = night("0.03", fail_save=True)
    with pytest.raises(limits.LimitRefused) as stopped:
        ask(client)
    assert stopped.value.reason == "error" and sdk.calls == 0 and watched.held == []


def test_every_limit_is_a_spend_refusal_so_the_guard_marks_it_unsent():
    assert issubclass(limits.LimitRefused, SpendBlocked)


# the ledger after the calls


class FakeLedger:
    def __init__(self, document):
        self.document = document

    def mutate(self, fn):
        return fn(self.document)


def settled(digest, held="0.03", actual="0.02", **changes):
    return {"request_sha256": digest, "status": "settled", "max_gross_usd": held, "actual_gross_usd": actual, **changes}


def ledger_guard(*reservations, **document):
    guard = FakeGuard()
    guard.ledger = FakeLedger({"reservations": {f"r{n}": item for n, item in enumerate(reservations)}, **document})
    return guard


def test_the_admission_remembers_the_identity_of_each_request():
    client, guard, sdk, watched, saved = night("0.03", "0.03")
    client.models.generate_content(model="gemini-4-hydrogen", contents="first")
    client.models.generate_content(model="gemini-4-hydrogen", contents="second")
    assert len(watched.digests) == 2 and watched.digests[0] != watched.digests[1]


def test_clean_holds_each_settle_at_or_below_the_hold():
    guard = ledger_guard(settled("a"), settled("b"))
    assert limits.holds_clean(guard, ["a", "b"]) is True


@pytest.mark.parametrize("reservation", [
    settled("a", actual="0.04"),
    settled("a", reconciliation_required=True),
    settled("a", usage_receipt={"prompt_tokens_over_admitted": True}),
])
def test_a_settlement_that_is_over_or_flagged_is_not_clean(reservation):
    assert limits.holds_clean(ledger_guard(reservation), ["a"]) is False


def test_a_frozen_ledger_or_a_doubled_hold_is_not_clean():
    assert limits.holds_clean(ledger_guard(settled("a"), reconciliation_required=True), ["a"]) is False
    assert limits.holds_clean(ledger_guard(settled("a"), settled("a")), ["a"]) is False


def test_a_call_that_failed_or_was_refused_leaves_an_open_or_no_hold_and_that_is_not_a_ledger_fault():
    open_hold = {"status": "reserved", "request_sha256": "a", "max_gross_usd": "0.03"}
    assert limits.holds_clean(ledger_guard(open_hold), ["a"]) is True
    assert limits.holds_clean(ledger_guard(), ["a"]) is True
    assert limits.holds_clean(ledger_guard(settled("a")), ["a", "b"]) is True


def test_a_ledger_that_cannot_be_read_is_not_clean():
    assert limits.holds_clean(object(), ["a"]) is False


# the largest prompts, against each call's limit at the guard's rates
#
# The count of tokens is cautious for each script: bytes of UTF-8 for each token. English 2.5 (one token for 2.5
# letters), Chinese 3 (one token for each character), Hindi 3 (one token for each character), Arabic 2 (one token
# for each character). The whole prompt, our English rules too, is counted at the rate of the script, which is more
# than it needs.
BYTES_PER_TOKEN = {"English": D("2.5"), "Chinese": D("3"), "Hindi": D("3"), "Arabic": D("2")}
LETTER = {"English": "a", "Chinese": chr(0x4E2D), "Hindi": chr(0x0915), "Arabic": chr(0x0639)}
INPUT_USD_PER_TOKEN, OUTPUT_USD_PER_TOKEN, ALLOWANCE = D("0.0000015"), D("0.0000075"), 256


def hold_for(prompt, call, script):
    """The guard's hold for a prompt: (input tokens + its allowance) x rate + the output cap x rate."""
    tokens = D(len(prompt.encode("utf-8"))) / BYTES_PER_TOKEN[script] + ALLOWANCE
    return tokens * INPUT_USD_PER_TOKEN + choice.OUTPUT_TOKENS[call] * OUTPUT_USD_PER_TOKEN


def fullest_posts(letter):
    """The posts that fill the most of what call 1 and call 3 allow: one post as long as it may be."""
    size = len(letter.encode("utf-8"))
    for length in range(choice.POSTS_BYTES // size, 0, -1):
        shown = choice.fit_posts([letter * length])
        if shown:
            return shown
    raise AssertionError("no post fits")


def largest_prompts(script):
    letter = LETTER[script]
    shown = fullest_posts(letter)
    words = [letter * choice.FACT_WORD_CHARS] * 4
    facts = {"speed": letter * 24, "acoustic": letter * 24, "genres": words, "instruments": words, "moods": words}
    found = [choice.Candidate(letter * choice.TITLE_CHARS, {"id": "1"}, choice.clean_facts(facts))] * choice.MAX_CANDIDATES
    living = letter * choice.LIVING_CHARS
    word, phrase, unsaid = letter * 60, letter * 300, letter * choice.UNSAID_CHARS
    names = choice.fit_titles(word, phrase, unsaid, living, [letter * choice.TITLE_CHARS] * 300)
    return [choice.reader_prompt(shown), choice.titles_prompt(word, phrase, unsaid, living, names),
            choice.pick_prompt(shown, living, found)]


@pytest.mark.parametrize("script", list(BYTES_PER_TOKEN))
@pytest.mark.parametrize("call", [0, 1, 2])
def test_the_largest_prompt_of_each_call_holds_no_more_than_the_call_s_limit_in_every_script(call, script):
    assert hold_for(largest_prompts(script)[call], call, script) <= limits.CALL_USD[call]


@pytest.mark.parametrize("script", list(BYTES_PER_TOKEN))
def test_the_three_largest_holds_stay_under_the_night(script):
    assert sum(hold_for(p, call, script) for call, p in enumerate(largest_prompts(script))) <= limits.NIGHT_USD
