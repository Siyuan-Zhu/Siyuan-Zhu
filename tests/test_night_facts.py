"""What code finds on a real photograph for the art director."""
import io

from PIL import Image, ImageDraw
import pytest

from src.site_publish import night_facts, quiet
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
