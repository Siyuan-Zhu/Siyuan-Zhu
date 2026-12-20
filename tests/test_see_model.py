"""see.facts_by_model: the facts of a photograph from one call of the model, read strictly. A fake client and invented pictures only; no paid call."""

import hashlib
import io
import json
from types import SimpleNamespace

from PIL import Image
import pytest

from src.sound import see, space
from src.zeitgeist.spend_guard import NEON_MODEL, SpendBlocked

# The prompt as it was frozen before the paid run. A change to the prompt must fail here and be a new decision.
FROZEN_SHA256 = "e75e888f31e5ec95b4ef86fd83c0d19bdaddd18042ead0f80729dad572ae4f4d"

GOOD = {"subject": "a stage with a singer", "boxes": [[0.30, 0.20, 0.50, 0.60]], "confidence": 0.9}


def photograph(size=(900, 600), colour=(40, 60, 90)):
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "WEBP")
    return buffer.getvalue()


class Fake:
    """A client whose one reply is given, and which remembers what it was asked."""

    def __init__(self, reply=None, error=None):
        self.asked = []
        self._reply, self._error = reply, error
        self.models = SimpleNamespace(generate_content=self._generate)

    def _generate(self, **kwargs):
        self.asked.append(kwargs)
        if self._error is not None:
            raise self._error
        if hasattr(self._reply, "text"):
            return self._reply
        text = self._reply if isinstance(self._reply, str) else json.dumps(self._reply)
        return SimpleNamespace(text=text)


def facts(reply, **keywords):
    return see.facts_by_model(photograph(**keywords), Fake(reply))


def test_a_good_reply_gives_the_facts_with_boxes_padded_outward():
    found = facts(GOOD)
    assert isinstance(found, space.PhotoFacts)
    (left, top, right, bottom), = found.keep
    assert left <= 0.30 - see.PAD / 2 and top <= 0.20 - see.PAD / 2 and right >= 0.50 + see.PAD / 2 and bottom >= 0.60 + see.PAD / 2
    assert left < 0.30 and top < 0.20 and right > 0.50 and bottom > 0.60
    assert found.focus == pytest.approx((0.40, 0.40))
    assert len(found.tones) == 3 and all(0 <= tone <= 1 for tone in found.tones)


def test_boxes_are_never_shrunk_and_stay_inside_the_photograph():
    found = facts({**GOOD, "boxes": [[0.0, 0.0, 0.2, 0.3], [0.9, 0.8, 1.0, 1.0]]})
    assert found.keep[0][:2] == (0.0, 0.0) and found.keep[1][2:] == (1.0, 1.0)
    for given, kept in zip(([0.0, 0.0, 0.2, 0.3], [0.9, 0.8, 1.0, 1.0]), found.keep):
        assert kept[0] <= given[0] and kept[1] <= given[1] and kept[2] >= given[2] and kept[3] >= given[3]
        assert all(0 <= value <= 1 for value in kept)


def test_the_tones_are_those_of_space_tones():
    picture = Image.open(io.BytesIO(photograph(colour=(200, 200, 200)))).convert("RGB")
    assert facts(GOOD, colour=(200, 200, 200)).tones == space.tones(picture)


@pytest.mark.parametrize("reply", [
    "not json", "", "[]", "null", '{"subject": "x"}', json.dumps(GOOD)[:-5],
    {**GOOD, "extra": 1},
    {**GOOD, "subject": ""}, {**GOOD, "subject": 7},
    {**GOOD, "confidence": "high"}, {**GOOD, "confidence": True}, {**GOOD, "confidence": 1.5}, {**GOOD, "confidence": -0.1},
    {**GOOD, "boxes": "all"}, {**GOOD, "boxes": [[0.1, 0.1, 0.2]]}, {**GOOD, "boxes": [[0.1, 0.1, 0.2, "x"]]},
    {**GOOD, "boxes": [[0.1, 0.1, 0.2, True]]}, {**GOOD, "boxes": [{"left": 0.1}]},
    {**GOOD, "boxes": []},
    {**GOOD, "boxes": [[0.1, 0.1, 0.2, 0.2]] * 7},
])
def test_any_malformed_reply_gives_none(reply):
    assert facts(reply) is None


def test_nan_and_infinity_are_malformed():
    assert facts('{"subject": "a", "boxes": [[0.1, 0.1, NaN, 0.5]], "confidence": 0.9}') is None
    assert facts('{"subject": "a", "boxes": [[0.1, 0.1, 0.5, 0.5]], "confidence": Infinity}') is None


@pytest.mark.parametrize("box", [[-0.1, 0.1, 0.5, 0.5], [0.1, 0.1, 1.2, 0.5], [0.1, 0.1, 0.5, 1.01], [0.5, 0.1, 0.4, 0.5],
                                 [0.1, 0.5, 0.5, 0.5], [0.1, 0.6, 0.5, 0.2]])
def test_a_box_out_of_range_or_upside_down_gives_none(box):
    assert facts({**GOOD, "boxes": [GOOD["boxes"][0], box]}) is None


@pytest.mark.parametrize("confidence", [0.0, 0.3, see.MIN_CONFIDENCE - 0.01])
def test_a_low_confidence_gives_none(confidence):
    assert facts({**GOOD, "confidence": confidence}) is None


def test_confidence_at_the_least_is_enough():
    assert facts({**GOOD, "confidence": see.MIN_CONFIDENCE}) is not None


def test_a_picture_that_cannot_be_read_gives_none_and_no_call_is_made():
    client = Fake(GOOD)
    assert see.facts_by_model(b"not a picture", client) is None
    assert client.asked == []


def test_one_call_with_the_frozen_prompt_the_night_model_and_one_small_image():
    client = Fake(GOOD)
    assert see.facts_by_model(photograph(size=(1600, 1000)), client) is not None
    (asked,) = client.asked
    assert asked["model"] == see.MODEL == NEON_MODEL
    parts = asked["contents"]
    assert see.FACTS_PROMPT in parts
    images = [part.model_dump(exclude_none=True)["inline_data"] for part in parts if not isinstance(part, str)]
    assert len(images) == 1 and images[0]["mime_type"] == "image/jpeg"
    with Image.open(io.BytesIO(images[0]["data"])) as sent:
        assert max(sent.size) <= 384 and abs(sent.width / sent.height - 1.6) < 0.02
    assert asked["config"] == {"response_mime_type": "application/json", "max_output_tokens": see.MAX_OUTPUT_TOKENS}
    assert set(asked) == {"model", "contents", "config"}


def test_a_refused_spend_is_an_error_never_none():
    with pytest.raises(see.SpendRefused):
        see.facts_by_model(photograph(), Fake(error=SpendBlocked("no room")))


def test_a_failed_call_is_not_hidden_as_none():
    with pytest.raises(RuntimeError):
        see.facts_by_model(photograph(), Fake(error=RuntimeError("down")))


def test_the_prompt_is_frozen():
    assert see.FACTS_PROMPT_SHA256 == hashlib.sha256(see.FACTS_PROMPT.encode("utf-8")).hexdigest()
    assert see.FACTS_PROMPT_SHA256 == FROZEN_SHA256


def test_the_prompt_asks_for_what_is_read():
    for word in ("subject", "boxes", "confidence", "left", "top", "right", "bottom", "JSON"):
        assert word in see.FACTS_PROMPT


# The output limit, and why a None happened


def ended(text, finish="STOP", usage=None):
    candidate = SimpleNamespace(finish_reason=SimpleNamespace(name=finish))
    return SimpleNamespace(text=text, candidates=[candidate], usage_metadata=usage)


def reading(reply, **keywords):
    return see.read_by_model(photograph(**keywords), Fake(reply))


def test_the_call_limits_the_output_to_room_for_thinking_and_the_short_reply_within_the_policy_and_about_a_cent_and_a_half_of_output():
    from src.zeitgeist.spend_guard import NEON_OUTPUT_TOKENS

    assert see.MAX_OUTPUT_TOKENS == 2000 and see.MAX_OUTPUT_TOKENS < min(NEON_OUTPUT_TOKENS)
    # The output half of the reserve at Neon's 15 USD a million: 0.03 USD, with about 0.005 USD of input on top, near 0.035 USD a call.
    assert see.MAX_OUTPUT_TOKENS * 15 / 1_000_000 == pytest.approx(0.03)


def test_a_good_reply_has_the_reason_ok_and_the_facts():
    found = reading(GOOD)
    assert found.reason == "ok" and isinstance(found.facts, space.PhotoFacts) and found.reply is not None
    assert see.facts_by_model(photograph(), Fake(GOOD)) == found.facts


@pytest.mark.parametrize("reply, reason", [
    ("not json", "malformed"), ("", "malformed"), ("[]", "malformed"), (json.dumps(GOOD)[:-5], "malformed"),
    ({**GOOD, "extra": 1}, "malformed"), ({**GOOD, "confidence": "high"}, "malformed"), ({**GOOD, "confidence": 1.5}, "malformed"),
    ({**GOOD, "subject": 7}, "malformed"), ({**GOOD, "boxes": [[0.1, 0.1, 0.2]]}, "malformed"),
    ({**GOOD, "boxes": [[0.5, 0.1, 0.4, 0.5]]}, "malformed"), ({**GOOD, "boxes": [[0.1, 0.1, 0.2, 0.2]] * 7}, "malformed"),
    ({**GOOD, "boxes": []}, "empty"),
    ({**GOOD, "confidence": 0.3}, "low_confidence"),
    ({"subject": "", "boxes": [], "confidence": 0}, "no_subject"),
    ({**GOOD, "subject": "  "}, "no_subject"),
])
def test_a_none_says_why(reply, reason):
    found = reading(reply)
    assert found.facts is None and found.reason == reason


@pytest.mark.parametrize("text", [json.dumps(GOOD)[:-12], "", None, '{"subject": "a stage with a singer", "boxes": [[0.3, 0.2'])
def test_a_reply_cut_off_at_the_limit_is_cut_off_never_malformed_or_not_sure(text):
    found = see.read_by_model(photograph(), Fake(ended(text, "MAX_TOKENS")))
    assert found.facts is None and found.reason == "cut_off"


def test_cut_off_wins_even_when_the_cut_text_happens_to_read():
    assert see.read_by_model(photograph(), Fake(ended(json.dumps(GOOD), "MAX_TOKENS"))).reason == "cut_off"


def test_a_reply_that_ended_by_itself_is_read_by_its_text():
    assert see.read_by_model(photograph(), Fake(ended(json.dumps(GOOD)))).reason == "ok"
    assert see.read_by_model(photograph(), Fake(ended("{"))).reason == "malformed"


def test_a_picture_that_cannot_be_read_has_its_own_reason_and_no_reply():
    client = Fake(GOOD)
    found = see.read_by_model(b"not a picture", client)
    assert found.facts is None and found.reason == "unreadable" and found.reply is None and client.asked == []
