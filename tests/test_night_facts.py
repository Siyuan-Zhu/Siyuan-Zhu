"""What code finds on a real photograph for the art director."""
import io

from PIL import Image, ImageDraw
import pytest

from src.site_publish import night_facts, quiet
from src.site_publish.composition import Impossible
from src.sound.edition import read_night
from tests import listen_records


def photograph(*things) -> bytes:
    """A plain dark wall with restless stretches on it, in shares of its width."""
    image = Image.new("RGB", (1200, 800), (24, 22, 20))
    pen = ImageDraw.Draw(image)
    for left, right in things:
        for x in range(round(left * 1200), round(right * 1200), 12):
            pen.rectangle((x, 0, x + 5, 800), fill=(230, 225, 215))
    data = io.BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def facts(picture: bytes):
    return night_facts.tonight(read_night(listen_records.night()), picture, "image/png")


def test_a_phone_is_offered_places_on_every_side_of_the_photograph():
    middles = [(place.box[0] + place.box[2]) / 2 for place in facts(photograph()).phone]
    assert len(middles) <= quiet.MOST and min(middles) < .25 and max(middles) > .75 and any(.4 < middle < .6 for middle in middles)


@pytest.mark.parametrize("restless, free", [((0, .6), lambda left, right: left >= .6), ((.4, 1), lambda left, right: right <= .4)])
def test_no_place_lies_on_what_is_restless(restless, free):
    found = facts(photograph(restless))
    assert found.phone and all(free(place.box[0], place.box[2]) for place in (*found.wide, *found.phone))


def test_every_place_on_a_phone_fits_into_one_upright_window_and_no_two_are_the_same():
    places = facts(photograph()).phone
    assert all(place.box[2] - place.box[0] <= night_facts.PHONE * 800 / 1200 for place in places)
    assert all(quiet._apart(one.box, other.box) for at, one in enumerate(places) for other in places[:at])


def test_both_pictures_with_the_places_are_small_enough_for_the_guard():
    for picture in facts(photograph()).with_places:
        with Image.open(io.BytesIO(picture)) as opened:
            assert opened.format == "JPEG" and max(opened.size) <= night_facts.SHOWN


def test_a_refused_page_hears_only_what_is_wrong_with_it_and_all_of_that():
    """Its ink would be mended without a word, so it isn't a reason; the word that is too small and the thing that a phone cuts away are both told at once."""
    picture = Image.new("RGB", (1200, 800), (24, 22, 20))
    picture.paste((236, 232, 226), (0, 0, 60, 60))
    data = io.BytesIO()
    picture.save(data, "PNG")
    night = read_night(listen_records.night())
    colour = lambda shade: {"is": shade, "of": "the wall"}
    file = {"act": {"verb": "wait", "by": "visitor", "says": "It waits."}, "picture": {"kind": "photograph", "starts": None}, "frame": {"kind": "window", "focus": [.5, .5], "phone": [.95, .5], "shows": None},
            "word": {"place": "wall", "on": "the wall", "wide": [.3, .3, .7, .45], "phone": [.86, .3, .9, .34]}, "sentence": "bar", "moves": {"kind": "nothing", "light": None}, "bar": "line",
            "arrival": "photograph", "keep": [[.05, .3, .2, .6]], "colours": {"ground": colour("#181614"), "ink": colour("#3a3a3a"), "accent": colour("#ece8e2"), "word": colour("#ece8e2")},
            "icon": {"of": [.1, .1, .4, .4], "finish": "color"}}
    with pytest.raises(Impossible) as refused:
        night_facts.fit(night, data.getvalue())(file)
    parts = {(one.part, one.window) for one in refused.value.reasons}
    assert {("the word", "a phone"), ("thing 1 that must be seen", "a phone")} <= parts and "ink" not in str(refused.value)
