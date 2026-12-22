"""The adapter from a photo-facts reply to what compose reads: a valid reply maps exactly, anything else gives None."""

from __future__ import annotations

import copy

from PIL import Image
import pytest

from src.sound import photo_reply, space


def reply() -> dict:
    return {
        "subject": {"where": [0.4, 0.5], "count": 2, "size": 0.3},
        "keep": [
            {"box": [0.1, 0.1, 0.5, 0.6], "what": "face", "strict": True},
            {"box": [0.55, 0.2, 0.9, 0.9], "what": "thing", "strict": True},
        ],
        "heart": [[0.2, 0.2, 0.4, 0.4], [0.6, 0.3, 0.8, 0.7]],
        "direction": "left",
        "resonance": "a quiet room after the guests leave",
        "mood": ["calm", "warm"],
        "graphic_strength": "middling",
        "confidence": "high",
    }


@pytest.fixture
def picture() -> Image.Image:
    image = Image.new("L", (16, 16), 40)
    image.paste(220, (0, 8, 8, 16))
    return image


def test_valid_reply_maps_focus_keep_and_tones(picture):
    got = photo_reply.described(reply(), picture)
    assert got is not None
    assert got.facts == space.PhotoFacts(
        focus=(0.4, 0.5),
        keep=((0.1, 0.1, 0.5, 0.6), (0.55, 0.2, 0.9, 0.9)),
        heart=((0.2, 0.2, 0.4, 0.4), (0.6, 0.3, 0.8, 0.7)),
        tones=space.tones(picture),
    )
    assert got.facts.heart == ((0.2, 0.2, 0.4, 0.4), (0.6, 0.3, 0.8, 0.7))
    assert got.direction == "left"
    assert got.strength == "middling"
    assert got.mood == ("calm", "warm")
    assert got.resonance == "a quiet room after the guests leave"
    assert got.confidence == "high"


def test_the_facts_carry_the_heart_and_without_one_each_box_is_its_own(picture):
    got = photo_reply.described(reply(), picture)
    assert got.facts.heart == ((0.2, 0.2, 0.4, 0.4), (0.6, 0.3, 0.8, 0.7))
    data = reply()
    data["heart"] = [box["box"] for box in data["keep"]]
    got = photo_reply.described(data, picture)
    assert got.facts.heart == got.facts.keep
    data["keep"], data["heart"] = [], []
    got = photo_reply.described(data, picture)
    assert got.facts.keep == () and got.facts.heart == ()


def test_mid_confidence_is_kept(picture):
    data = reply()
    data["confidence"] = "mid"
    assert photo_reply.described(data, picture).confidence == "mid"


def test_low_confidence_gives_none(picture):
    data = reply()
    data["confidence"] = "low"
    assert photo_reply.described(data, picture) is None


def test_empty_keep_with_a_subject_is_allowed(picture):
    data = reply()
    data["keep"] = []
    data["heart"] = []
    got = photo_reply.described(data, picture)
    assert got is not None and got.facts.keep == () and got.facts.heart == ()


def _without(path):
    def change(data):
        node = data
        for step in path[:-1]:
            node = node[step]
        del node[path[-1]]
    return change


def _set(path, value):
    def change(data):
        node = data
        for step in path[:-1]:
            node = node[step]
        node[path[-1]] = value
    return change


def _nine(data):
    data["keep"] = [{"box": [0.1, 0.1, 0.5, 0.6], "what": "thing", "strict": True} for _ in range(9)]
    data["heart"] = [[0.2, 0.2, 0.4, 0.4] for _ in range(9)]


BAD = {
    "not a dict": None,
    "missing key": _without(["direction"]),
    "extra key": _set(["extra"], 1),
    "subject extra key": _set(["subject", "extra"], 1),
    "subject missing key": _without(["subject", "size"]),
    "where one number": _set(["subject", "where"], [0.5]),
    "where three numbers": _set(["subject", "where"], [0.5, 0.5, 0.5]),
    "where out of range": _set(["subject", "where"], [1.2, 0.5]),
    "where negative": _set(["subject", "where"], [-0.1, 0.5]),
    "where string": _set(["subject", "where"], ["0.5", "0.5"]),
    "where bool": _set(["subject", "where"], [True, 0.5]),
    "where nan": _set(["subject", "where"], [float("nan"), 0.5]),
    "where inf": _set(["subject", "where"], [float("inf"), 0.5]),
    "count negative": _set(["subject", "count"], -1),
    "count float": _set(["subject", "count"], 1.5),
    "count bool": _set(["subject", "count"], True),
    "size over one": _set(["subject", "size"], 1.1),
    "size negative": _set(["subject", "size"], -0.1),
    "size nan": _set(["subject", "size"], float("nan")),
    "size bool": _set(["subject", "size"], True),
    "keep not a list": _set(["keep"], "none"),
    "keep item not a dict": _set(["keep", 0], [0.1, 0.1, 0.5, 0.6]),
    "keep item extra key": _set(["keep", 0, "extra"], 1),
    "keep item missing key": _without(["keep", 0, "strict"]),
    "box three numbers": _set(["keep", 0, "box"], [0.1, 0.1, 0.5]),
    "box out of range": _set(["keep", 0, "box"], [0.1, 0.1, 1.5, 0.6]),
    "box l not below r": _set(["keep", 0, "box"], [0.5, 0.1, 0.5, 0.6]),
    "box t not below b": _set(["keep", 0, "box"], [0.1, 0.6, 0.5, 0.1]),
    "box nan": _set(["keep", 0, "box"], [0.1, 0.1, float("nan"), 0.6]),
    "box bool": _set(["keep", 0, "box"], [False, 0.1, 0.5, 0.6]),
    "what unknown": _set(["keep", 0, "what"], "animal"),
    "strict false": _set(["keep", 0, "strict"], False),
    "strict not a bool": _set(["keep", 0, "strict"], 1),
    "heart shorter than keep": _set(["heart"], [[0.2, 0.2, 0.4, 0.4]]),
    "heart longer than keep": _set(["heart"], [[0.2, 0.2, 0.4, 0.4], [0.6, 0.3, 0.8, 0.7], [0.2, 0.2, 0.3, 0.3]]),
    "heart outside keep": _set(["heart", 0], [0.05, 0.2, 0.4, 0.4]),
    "heart reaches past keep": _set(["heart", 1], [0.6, 0.3, 0.95, 0.7]),
    "heart box inverted": _set(["heart", 0], [0.4, 0.2, 0.2, 0.4]),
    "heart not a list": _set(["heart"], None),
    "direction unknown": _set(["direction"], "up"),
    "direction not a string": _set(["direction"], 3),
    "resonance over 120": _set(["resonance"], "x" * 121),
    "resonance not a string": _set(["resonance"], 5),
    "mood empty": _set(["mood"], []),
    "mood four words": _set(["mood"], ["a", "b", "c", "d"]),
    "mood not a list": _set(["mood"], "calm"),
    "mood word not a string": _set(["mood", 0], 3),
    "mood word empty": _set(["mood", 0], ""),
    "mood word with a space": _set(["mood", 0], "very calm"),
    "mood word padded": _set(["mood", 0], " calm"),
    "huge int share": _set(["subject", "where"], [10**400, 0.5]),
    "huge negative int share": _set(["subject", "size"], -(10**400)),
    "huge int in a box": _set(["keep", 0, "box"], [0.1, 0.1, 10**400, 0.6]),
    "zero-width heart inside keep": _set(["heart", 0], [0.3, 0.2, 0.3, 0.4]),
    "zero-height heart inside keep": _set(["heart", 0], [0.2, 0.3, 0.4, 0.3]),
    "nine keep boxes": _nine,
    "strength unknown": _set(["graphic_strength"], "huge"),
    "confidence unknown": _set(["confidence"], "certain"),
}


@pytest.mark.parametrize("name", sorted(BAD))
def test_each_rule_gives_none(name, picture):
    change = BAD[name]
    data = None if change is None else copy.deepcopy(reply())
    if change is not None:
        change(data)
    assert photo_reply.described(data, picture) is None


def test_eight_keep_boxes_are_allowed(picture):
    data = reply()
    data["keep"] = [{"box": [0.1, 0.1, 0.5, 0.6], "what": "thing", "strict": True} for _ in range(8)]
    data["heart"] = [[0.2, 0.2, 0.4, 0.4] for _ in range(8)]
    assert photo_reply.described(data, picture) is not None


@pytest.mark.parametrize("box", [[0.1, 0.1, 0.1, 0.5], [0.1, 0.5, 0.5, 0.5], [0.5, 0.1, 0.1, 0.5]])
def test_box_alone_refuses_an_empty_or_inverted_box(box):
    with pytest.raises(photo_reply._Bad):
        photo_reply._box(box)


def test_box_alone_takes_a_real_box():
    assert photo_reply._box([0.1, 0.2, 0.3, 0.4]) == (0.1, 0.2, 0.3, 0.4)


class _Stub:
    size = (10, 10)

    def __init__(self, error):
        self.error = error

    def convert(self, mode):
        raise self.error


@pytest.mark.parametrize("error", [RuntimeError("x"), SyntaxError("x"), EOFError("x"), ValueError("x"), Image.DecompressionBombError("x")])
def test_a_picture_that_cannot_be_read_gives_none(error):
    assert photo_reply.described(reply(), _Stub(error)) is None


def test_a_picture_with_no_size_gives_none():
    assert photo_reply.described(reply(), object()) is None


def test_an_empty_picture_gives_none():
    assert photo_reply.described(reply(), Image.new("L", (0, 0))) is None
    assert photo_reply.described(reply(), Image.new("L", (5, 0))) is None


def test_a_bug_in_the_checks_is_not_hidden(picture, monkeypatch):
    def broken(value):
        raise TypeError("a real bug")

    monkeypatch.setattr(photo_reply, "_pair", broken)
    with pytest.raises(TypeError):
        photo_reply.described(reply(), picture)


def test_boundaries_are_allowed(picture):
    data = reply()
    data["resonance"] = "x" * 120
    data["mood"] = ["one"]
    data["subject"] = {"where": [0, 1], "count": 0, "size": 1}
    data["heart"][0] = [0.1, 0.1, 0.5, 0.6]
    assert photo_reply.described(data, picture) is not None


def test_non_dict_inputs_never_raise(picture):
    for junk in (None, [], "text", 3, [reply()]):
        assert photo_reply.described(junk, picture) is None


def test_the_reply_is_not_changed(picture):
    data = reply()
    before = copy.deepcopy(data)
    photo_reply.described(data, picture)
    assert data == before
