"""A drawing's light and dark never change places."""
import io

import numpy as np
from PIL import Image
import pytest

from src.site_publish.composition import Impossible, read
from src.site_publish.lines import colourless, upside_down
from src.site_publish.night_page import page_of
from src.sound import engrave
from src.sound.edition import read_night
from tests.shaping import SHAPED
from tests.test_composition import GAUDETE
from tests.test_listen_page import night

PALE, DARK = "#efe8da", "#1a1512"


def photograph(ground: int, thing: int, wide: int = 1200) -> bytes:
    """A soft round thing on a plain ground."""
    down, across = np.mgrid[0:800, 0:wide]
    near = np.clip(1.4 - np.hypot(down - 400, across - wide / 2) / 260, 0, 1)[..., None]
    out = io.BytesIO()
    Image.fromarray((ground * (1 - near) + np.array([thing, thing * .8, thing * .6]) * near).astype(np.uint8)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture(scope="module")
def drawings():
    return {"pale": engrave.draw_photograph(photograph(235, 40)), "dark": engrave.draw_photograph(photograph(20, 230))}


def test_light_and_dark_never_change_places(drawings):
    assert upside_down(drawings["pale"], PALE, DARK) is None and upside_down(drawings["dark"], DARK, PALE) is None
    assert "this one is pale" in upside_down(drawings["pale"], DARK, PALE) and "this one is dark" in upside_down(drawings["dark"], PALE, DARK)


def test_colour_moves_only_where_the_photograph_has_some():
    plain = Image.open(io.BytesIO(photograph(20, 230))).convert("L").convert("RGB")
    out = io.BytesIO()
    plain.save(out, "PNG")
    assert colourless(engrave.draw_photograph(photograph(20, 230)), DARK, "#e4e7e8") is None
    assert "hardly any" in colourless(engrave.draw_photograph(out.getvalue()), DARK, "#e4e4e4")


def gray() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1200, 800), (128, 128, 128)).save(out, "PNG")
    return out.getvalue()


@SHAPED
@pytest.mark.parametrize("picture, why", [(photograph(20, 230, 800), "three wide by two high"), (gray(), "make no lines"), (photograph(235, 40), "a negative of its photograph")])
def test_a_night_whose_photograph_does_not_allow_the_drawing_is_refused_in_a_sentence(picture, why):
    with pytest.raises(Impossible, match=why):
        page_of(read_night(night()), read(GAUDETE), picture)
