"""The cards of the parts (parts.toml) against what the night's file and the builder really take."""
import copy
import itertools

import pytest

from src.site_publish import parts
from src.site_publish.composition import Impossible, read
from src.sound.composed import unbuilt
from tests.test_composition import SOTTO_VOCE

CARDS = parts.load()
FIELDS = ("picture", "frame", "place", "phone", "moves", "sentence", "bar", "arrival", "touch")


def test_every_word_of_the_file_has_one_whole_card_and_what_it_names_is_there():
    assert parts.loose(CARDS) == []


def test_the_cards_say_what_can_be_built_and_nothing_else():
    """All 18,432 pages that one could ask for, each by the cards and by the builder."""
    places = ("wall", "page")   # the seven quiet places are one card and one way of building
    taken = 0
    for chosen in (dict(zip(FIELDS, words)) for words in itertools.product(*(parts.WORDS[of] if of != "place" else places for of in FIELDS))):
        file = copy.deepcopy(SOTTO_VOCE)
        lit, beside = file["moves"]["light"], chosen["place"] == "page"
        file["act"]["by"] = "visitor"
        file |= {"picture": {"kind": chosen["picture"], "starts": [0, .6, 1, .7] if chosen["moves"] == "color" else None},
                 "frame": {"kind": chosen["frame"], "focus": [.45, .45], "shows": None}, "moves": {"kind": chosen["moves"], "light": lit if chosen["moves"] == "light" else None},
                 "sentence": chosen["sentence"], "bar": chosen["bar"], "arrival": chosen["arrival"],
                 "touch": {"kind": chosen["touch"], "on": "the room", "at": None, "says": "Whoever stays sees it whole."} if chosen["touch"] != "press" else {"kind": "press", "on": None, "at": None, "says": None}}
        file |= {"sense": "under the voice: said low"} if chosen["touch"] == "sense" else {}
        file["word"] |= {"place": chosen["place"]} | ({"wide": None, "phone": None} if beside else {"phone": [.1, .6, .4, .66]}) | ({"phone": chosen["phone"]} if chosen["phone"] != "on it" else {})
        try:
            can = unbuilt(read(file)) is None
        except Impossible:
            can = False
        assert can == (parts.refused(CARDS, chosen) is None), (chosen, parts.refused(CARDS, chosen))
        taken += can
    assert taken > 40


def test_the_director_is_told_only_what_can_be_built():
    said = parts.told(CARDS)
    assert "- window:" in said and "- side:" in said and "- page:" not in said
    assert "only with picture drawing" in said
    assert "on a phone:\n- on it:" in said and "- head:" in said
    held = {card["name"] for card in CARDS if card.get("held")}
    assert "- stay:" in said and held == {"linger", "sense", "shade"} and not any(f"- {name}:" in said for name in held) and "- press:" in said
    assert "src/" not in said and "tests/" not in said and len(said) < 6000


@pytest.mark.parametrize("change, why", [
    (lambda cards: cards.pop(0), "picture photograph has no card"),
    (lambda cards: cards.append(dict(cards[0])), "picture photograph has two cards"),
    (lambda cards: cards[0].update(name="painting"), "no such word"),
    (lambda cards: cards[0].update(needs=" "), "doesn't say: needs"),
    (lambda cards: cards[0].update(proven_by=[]), "proven by nothing"),
    (lambda cards: cards[0].update(proven_by=["tests/test_composed.py:test_that_nobody_wrote"]), "which isn't there"),
    (lambda cards: cards[1].update(only={"frame": "cinema"}), "no such word"),
    (lambda cards: cards[0].pop("seen"), "stood on no night")])
def test_a_card_with_a_gap_is_found(change, why):
    cards = parts.load()
    change(cards)
    assert any(why in one for one in parts.loose(cards))
