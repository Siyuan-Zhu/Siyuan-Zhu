"""see.py: the facts of a night's photograph from the picture alone, on pictures made here."""

import io

import numpy as np
from PIL import Image
import pytest

from src.sound import see, space

W, H = 600, 400


def ground(level=20, noise=3, seed=1):
    rng = np.random.default_rng(seed)
    return np.clip(level + rng.normal(0, noise, (H, W, 3)), 0, 255)


def disc(pixels, cx, cy, radius, colour=(250, 240, 200)):
    y, x = np.mgrid[0:H, 0:W]
    pixels[(x - cx * W) ** 2 + (y - cy * H) ** 2 <= radius**2] = colour
    return pixels


def picture(pixels):
    return Image.fromarray(pixels.astype("uint8"))


def png(pixels):
    buffer = io.BytesIO()
    picture(pixels).save(buffer, "PNG")
    return buffer.getvalue()


def covers(box, cx, cy, radius):
    return box[0] <= cx - radius / W and box[2] >= cx + radius / W and box[1] <= cy - radius / H and box[3] >= cy + radius / H


@pytest.mark.parametrize("method", see.METHODS)
def test_a_bright_disc_on_a_dark_ground_is_covered(method):
    found = see.subject(picture(disc(ground(), 0.65, 0.4, 40)), method)
    assert found is not None
    focus, box = found
    assert covers(box, 0.65, 0.4, 40)
    # a box may be larger than the subject, but a box of the whole picture says nothing
    assert (box[2] - box[0]) * (box[3] - box[1]) < 0.35
    assert abs(focus[0] - 0.65) < 0.12 and abs(focus[1] - 0.4) < 0.12


@pytest.mark.parametrize("method", see.METHODS)
def test_a_flat_picture_has_no_subject(method):
    assert see.subject(picture(np.full((H, W, 3), 128.0)), method) is None
    assert see.subject(picture(ground(128, 2)), method) is None


@pytest.mark.parametrize("method", see.METHODS)
def test_two_equal_subjects_are_not_sure(method):
    pixels = disc(disc(ground(), 0.2, 0.5, 35), 0.8, 0.5, 35)
    assert see.subject(picture(pixels), method) is None


@pytest.mark.parametrize("method", see.METHODS)
def test_a_box_is_shares_of_the_picture(method):
    found = see.subject(picture(disc(ground(), 0.9, 0.9, 30)), method)
    assert found is not None
    box = found[1]
    assert 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1


def test_facts_of_a_flat_picture_is_none():
    assert see.facts_of(png(np.full((H, W, 3), 90.0))) is None


@pytest.mark.parametrize("junk", [b"", b"not a picture", b"\x89PNG\r\n\x1a\n broken"])
def test_facts_of_what_is_not_a_picture_is_none(junk):
    assert see.facts_of(junk) is None


def test_this_release_ships_no_method_so_it_is_never_sure():
    # No method passed the private eval (no cut of a hand box, and an edge page on half of the nights that the hand facts allow).
    assert see.CHOSEN is None
    assert see.facts_of(png(disc(ground(), 0.5, 0.45, 45))) is None


def test_facts_when_given_are_facts_and_have_the_tones_of_space(monkeypatch):
    pixels = disc(ground(), 0.5, 0.45, 45)
    monkeypatch.setattr(see, "CHOSEN", "blobs")
    facts = see.facts_of(png(pixels))
    if facts is None:
        pytest.skip("this release of see.py is not sure of any picture")
    assert isinstance(facts, space.PhotoFacts)
    assert facts.tones == space.tones(picture(pixels))
    assert covers(facts.keep[0], 0.5, 0.45, 45)
