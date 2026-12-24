"""What the page's art director may spend, in front of the repository's real spend guard with a ledger in memory. Nothing is asked or paid."""
import base64
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import io
import itertools
import json
import threading
from types import SimpleNamespace

from google.genai import types
from PIL import Image
import pytest

from src.site_publish import director_purse as purse
from src.sound.limits import LimitRefused
from tests.test_sound_night_guard import real_guard
from tests.test_successor_compatibility import HYDROGEN_VERSION

DAY = "2026-10-20"
D = Decimal
IDS = itertools.count(1)


def image(size=(1571, 750), kind="JPEG"):
    data = io.BytesIO()
    Image.new("RGB", size, (90, 60, 40)).save(data, kind)
    return data.getvalue()


def words(part) -> str | None:
    return part if isinstance(part, str) else getattr(part, "text", None)


class Raw:
    """The provider: it counts 1,120 tokens for a picture and four letters of text for one, thinks for so many tokens, and answers each call with the next text, or
    raises it. An answer that doesn't fit into its limit comes without a text and is paid for."""

    def __init__(self, *answers, thoughts=1000):
        self.models, self.answers, self.sent, self.thoughts = self, list(answers), [], thoughts

    def count_tokens(self, contents, **_):
        return SimpleNamespace(total_tokens=sum(1120 if words(part) is None else len(words(part)) // 4 + 1 for part in (contents if isinstance(contents, list) else [contents])))

    def generate_content(self, **request):
        self.sent.append(request)
        said = self.answers.pop(0)
        if isinstance(said, Exception):
            raise said
        most, asked = request["config"]["max_output_tokens"], self.count_tokens(request["contents"]).total_tokens
        if self.thoughts + 400 > most:
            said = ""
        thought = min(self.thoughts, most - 400)
        return types.GenerateContentResponse(
            candidates=[{"content": {"parts": [{"text": said}] if said else [], "role": "model"}, "finish_reason": "STOP" if said else "MAX_TOKENS"}],
            response_id=f"synthetic-purse-{next(IDS)}", model_version=HYDROGEN_VERSION,
            usage_metadata={"prompt_token_count": asked, "candidates_token_count": 400, "thoughts_token_count": thought, "total_token_count": asked + 400 + thought})


def a_purse(raw, keep=lambda record: True, room=purse.MONTH_USD, many=0):
    record = {}
    return purse.Purse(real_guard(), raw, record, keep, room, to_choose=lambda: many), record


PICTURES = [(image((1600, 1067), "WEBP"), "image/webp"), (image((1200, 800)), "image/jpeg"), *[(image((1571, 1149)), "image/jpeg")] * 6]


def test_a_look_at_six_pages_is_the_dearest_call_and_stays_inside_its_limit():
    raw = Raw("{}")
    own, record = a_purse(raw)
    assert own.ask("look", "Which page?", PICTURES) == "{}"
    (held,) = map(D, record["held_usd"])
    assert D("0.07") < held <= purse.CALL_USD[0] / D("1.1")   # the guard may add 10% to a price
    assert raw.sent[0]["config"]["max_output_tokens"] == 6000 and len(raw.sent[0]["contents"]) == 9
    assert own.ended()["clean"] is True


def test_the_hold_is_kept_before_the_call_leaves():
    kept = []
    raw = Raw("{}")
    own, _ = a_purse(raw, lambda record: kept.append((len(record["held_usd"]), record["sent"], len(record["asked"]), len(record["said"]), len(raw.sent))) or True)
    own.ask("read", "What is this?", PICTURES[:1])
    assert kept == [(1, 0, 0, 0, 0), (1, 1, 1, 0, 0), (1, 1, 1, 1, 1)]   # its hold, that it leaves, and its answer


@pytest.mark.parametrize("fails_at", [1, 2])
def test_when_the_record_cannot_be_kept_no_call_leaves(fails_at):
    raw, times = Raw("{}"), itertools.count(1)
    own, _ = a_purse(raw, lambda record: next(times) < fails_at)
    with pytest.raises(Exception):
        own.ask("read", "What is this?", PICTURES[:1])
    assert not raw.sent


@pytest.mark.parametrize("thoughts, most", [(1000, 22), (2000, 16), (5000, 9)])   # how long it thinks decides how much it may ask
def test_a_night_ends_when_the_next_question_could_pass_its_limit(thoughts, most):
    raw = Raw(*["{}"] * 60, thoughts=thoughts)
    own, record = a_purse(raw)
    for number in range(most):
        own.ask("ideas", f"What {number}?", PICTURES[:2])
    with pytest.raises(purse.Stop, match="no_money"):
        own.ask("ideas", "What else?", PICTURES[:2])
    assert len(raw.sent) == most and sum(map(D, own.ended()["cost_usd"])) < purse.NIGHT_USD


@pytest.mark.parametrize("step, thoughts, many", [(step, thoughts, many) for step in ("eye place", "answer") for thoughts in (300, 1500) for many in (2, 3)])
def test_a_long_discussion_leaves_the_money_for_the_whole_choice(step, thoughts, many):
    raw = Raw(*["{}"] * 90, thoughts=thoughts)
    own, record = a_purse(raw, many=many)
    with pytest.raises(purse.Stop, match="no_money"):
        for number in range(60):
            own.ask(step, f"What {number}?", PICTURES[:2])
    for number in range(many):
        own.ask("choose better" if number < 2 else "choose settle", f"Which {number}?", PICTURES[2:6] if number < 2 else PICTURES[2:])
    assert D(record["held_usd"][-1]) <= purse.CHOICE_USD and sum(map(D, own.ended()["cost_usd"])) <= purse.NIGHT_USD


def test_that_nothing_could_be_asked_is_kept_and_said_again():
    record, raw = {}, Raw("{}")
    own = purse.Purse(real_guard(), raw, record, lambda _: True, purse.MONTH_USD, left=lambda: 0)
    with pytest.raises(purse.Stop, match="no_time"):
        own.ask("look", "What?", PICTURES[:1])
    with pytest.raises(purse.Stop, match="no_time"):   # the night is read again from its record, with time left
        purse.Purse(real_guard(), raw, json.loads(json.dumps(record)), lambda _: True, purse.MONTH_USD).ask("look", "What?", PICTURES[:1])
    assert not raw.sent


class Slow(Raw):
    """Answers only when it is let, and counts how many questions are out at once."""

    def __init__(self, *answers, **more):
        super().__init__(*answers, **more)
        self.gate, self.lock, self.out, self.most, self.full = threading.Semaphore(0), threading.Lock(), 0, 0, threading.Event()

    def generate_content(self, **request):
        with self.lock:
            self.out += 1
            self.most = max(self.most, self.out)
            if self.out == purse.TOGETHER:
                self.full.set()
        assert self.gate.acquire(timeout=20)
        with self.lock:
            self.out -= 1
            return super().generate_content(**request)


def test_three_questions_are_out_at_once_and_each_keeps_its_own_answer():
    raw = Slow(*["{}"] * 7, thoughts=500)
    own, record = a_purse(raw)
    with ThreadPoolExecutor(7) as pool:
        asked = [pool.submit(own.ask, "look", f"What {number}?", PICTURES[:1]) for number in range(7)]
        assert raw.full.wait(20)
        raw.gate.release(7)
        assert [one.result(30) for one in asked] == ["{}"] * 7
    assert raw.most == purse.TOGETHER and own.ended()["clean"] is True
    assert sorted(record["asked"]) == sorted(answer["of"] for answer in record["said"]) and len(set(record["asked"])) == 7 and record["sent"] == 7


def test_a_question_without_room_waits_for_the_receipts_of_the_others():
    """Two are out with 0.1 held for both, and 0.13 is left for the discussion: a third doesn't fit before one of them is settled."""
    raw = Slow(*["{}"] * 3, thoughts=500)
    own = purse.Purse(real_guard(), raw, {"held_usd": ["0.37"], "sent": 1}, lambda _: True, purse.MONTH_USD)
    with ThreadPoolExecutor(3) as pool:
        asked = [pool.submit(own.ask, "look", f"What {number}?", PICTURES[:1]) for number in range(3)]
        assert not raw.full.wait(1)
        raw.gate.release(3)
        assert [one.result(30) for one in asked] == ["{}"] * 3
    assert raw.most == 2


def test_the_same_words_about_other_pictures_go_out_as_they_are():
    raw = Raw("{}", "{}")
    own, _ = a_purse(raw)
    for pictures in (PICTURES[:2], PICTURES[1::-1]):
        own.ask("compare", "Which says more?", pictures)
    assert [request["contents"][-1] for request in raw.sent] == ["Which says more?"] * 2


def test_a_call_that_the_room_does_not_hold_is_not_sent():
    raw = Raw("{}")
    own, _ = a_purse(raw, room=D("0.03"))
    with pytest.raises(purse.Stop, match="no_money"):
        own.ask("read", "What is this?", PICTURES[:1])
    assert not raw.sent


def test_the_same_question_goes_out_in_other_words_the_second_time():
    raw = Raw("no JSON", "{}")
    own, _ = a_purse(raw)
    for _ in range(2):
        own.ask("read", "What is this?", PICTURES[:1])
    first, second = (request["contents"][-1] for request in raw.sent)
    assert first == "What is this?" and second.startswith(first) and second != first and own.ended()["clean"] is True


def killed(answers, asked):
    """The record of a run that was killed: it asked, and so many of its answers had come."""
    raw = Raw(*["{}"] * asked)
    kept = []
    own, _ = a_purse(raw, lambda record: kept.append(json.loads(json.dumps(record))) or True)
    for number in range(asked):
        own.ask("read", f"What {number}?", PICTURES[:1])
    return next(record for record in reversed(kept) if len(record["said"]) == answers and len(record["asked"]) == asked)


def test_a_run_after_a_killed_one_takes_its_answers_and_pays_only_for_what_never_came():
    record, raw = killed(answers=1, asked=2), Raw('{"second": 1}')
    own = purse.Purse(real_guard(), raw, record, lambda _: True, purse.MONTH_USD)
    assert own.ask("read", "What 0?", PICTURES[:1]) == "{}" and not raw.sent
    assert own.ask("read", "What 1?", PICTURES[:1]) == '{"second": 1}'
    assert raw.sent[0]["contents"][-1] == "What 1?" + purse.AGAIN   # in the ledger it is no second payment of the same request
    assert len(record["held_usd"]) == len(own.ended()["cost_usd"]) == 3 and record["sent"] == 3


def test_the_calls_of_a_killed_run_count_for_the_night_up_to_sixty():
    raw = Raw(*["{}"] * 13, thoughts=500)
    record = {"held_usd": ["0.003"] * 57, "sent": 57}
    own = purse.Purse(real_guard(), raw, record, lambda _: True, purse.MONTH_USD)
    for number in range(3):
        own.ask("read", f"What {number}?", PICTURES[:1])
    with pytest.raises(purse.Stop, match="no_money"):
        own.ask("read", "What else?", PICTURES[:1])
    assert len(raw.sent) == 3 and len(record["held_usd"]) == 60
    dear = purse.Purse(real_guard(), raw, {"held_usd": ["0.48"], "sent": 1}, lambda _: True, purse.MONTH_USD)
    with pytest.raises(purse.Stop, match="no_money"):
        dear.ask("read", "What?", PICTURES[:1])
    assert len(raw.sent) == 3


def test_a_killed_run_counts_what_its_answers_cost_and_not_what_was_held_for_them():
    record, raw = {}, Raw("{}", "{}", "{}", thoughts=100)
    own = purse.Purse(real_guard(), raw, record, lambda _: True, purse.MONTH_USD)
    for number in range(2):
        own.ask("read", f"What {number}?", PICTURES[:1])
    costs, held = own.ended()["cost_usd"], record["held_usd"]
    lost = json.loads(json.dumps({**record, "held_usd": [*held, "0.05"], "sent": 3}))   # a third question was out when the machine went
    again = purse.Purse(real_guard(), raw, lost, lambda _: True, purse.MONTH_USD)
    assert again.ended()["cost_usd"] == [*costs, "0.05"] and all(D(cost) < D(hold) for cost, hold in zip(costs, held))


def busy(code=503):
    from google.genai import errors
    kind = errors.ServerError if code >= 500 else errors.ClientError
    return kind(code, {"error": {"message": "synthetic", "status": "SYNTHETIC"}})


def test_a_busy_provider_is_asked_once_more_after_a_pause_and_not_a_third_time():
    waited, raw = [], Raw(busy(), "{}", busy(), busy(), "{}")
    own = purse.Purse(real_guard(), raw, {}, lambda _: True, purse.MONTH_USD, pause=waited.append)
    assert own.ask("read", "What?", PICTURES[:1]) == "{}" and waited == [purse.PAUSE] and len(raw.sent) == 2
    with pytest.raises(Exception) as fault:
        own.ask("read", "What else?", PICTURES[:1])
    assert not isinstance(fault.value, purse.Stop) and len(raw.sent) == 4


def test_a_question_that_the_provider_refuses_is_not_asked_again():
    raw = Raw(busy(400), "{}")
    with pytest.raises(Exception):
        purse.Purse(real_guard(), raw, {}, lambda _: True, purse.MONTH_USD, pause=lambda _: None).ask("read", "What?", PICTURES[:1])
    assert len(raw.sent) == 1


def test_nothing_is_asked_when_an_answer_could_come_too_late():
    raw, left = Raw("{}"), [purse.CALL_SECONDS, purse.CALL_SECONDS - 1]
    own = purse.Purse(real_guard(), raw, {}, lambda _: True, purse.MONTH_USD, left=lambda: left.pop(0))
    own.ask("read", "What?", PICTURES[:1])
    with pytest.raises(purse.Stop, match="no_time"):
        own.ask("read", "What else?", PICTURES[:1])
    assert len(raw.sent) == 1


def test_an_answer_that_was_cut_off_is_an_empty_one():
    raw = Raw(None)
    assert a_purse(raw)[0].ask("read", "What is this?", PICTURES[:1]) == "" and len(raw.sent) == 1
