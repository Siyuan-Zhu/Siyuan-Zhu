"""A photograph that comes out of the page's shade with the piece (src/sound/shade.py): where the shade lies, how the piece opens it, and what the page says of it."""
import copy
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import numpy as np
from PIL import Image
import pytest

from src.site_publish.composed_build import Builder
from src.site_publish.composition import Impossible, read
from src.site_publish.night_page import page_of
from src.sound import shade
from src.sound.composed import ComposedPage
from src.sound.edition import read_night
from src.sound.listen_page import build_site
from tests.test_composition import SOTTO_VOCE, changed
from tests.test_listen_page import night, plates  # noqa: F401 (plates is a fixture)

DATE, GROUND = "2030-02-03", "#1e1a18"
STYLE = re.sub(r"/\*.*?\*/", "", (Path(shade.__file__).parent / "assets/shade.css").read_text("utf-8"), flags=re.S)


def a_room(lit=(232, 224, 214), wall=(74, 58, 48), door=(8, 7, 7), size=(600, 400), light=(300, 100, 420, 220)):
    """A dim wall with a patch of light on it and a doorway that is darker than the page."""
    picture = Image.new("RGB", size, wall)
    picture.paste(lit, light)
    picture.paste(door, (60, 120, 160, 340))
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def in_the_shade(**more):
    file = changed(changed(changed(copy.deepcopy(SOTTO_VOCE), "arrival", "word"), "act", "by", "ground"), "word", "phone", "head")
    return file | {"moves": {"kind": "shade", "light": None}, "frame": {"kind": "window", "focus": [.5, .5], "shows": None}, "bar": "line", "keep": []} | more


def alpha(photograph=None):
    with Image.open(io.BytesIO(shade.cover(photograph or a_room(), GROUND))) as mask:
        return np.asarray(mask.getchannel("A").resize((600, 400), Image.BOX), float) / 255


def test_the_shade_lies_on_what_is_dim_and_neither_on_the_light_nor_on_what_is_darker_than_the_page():
    mask = alpha()
    assert mask[150, 360] < .04 and mask[230, 110] < .04 and mask[320, 500] > .96


def test_nothing_on_the_page_gets_darker_when_the_shade_goes():
    photograph, ground = np.asarray(Image.open(io.BytesIO(a_room())), float), np.array([int(GROUND[at:at + 2], 16) for at in (1, 3, 5)], float)
    before = photograph + (ground - photograph) * (alpha() * (1 - shade.REST))[..., None]
    assert ((photograph - before) @ shade.CLEAR).min() > -1.5


@pytest.mark.parametrize("light", [(300, 100, 310, 110), (170, 0, 600, 400)])
def test_a_photograph_with_too_little_or_too_much_light_has_no_shade(light):
    with pytest.raises(shade.NoShade, match="of the photograph"):
        shade.cover(a_room(light=light), GROUND)
    with pytest.raises(Impossible, match="of the photograph"):
        page_of(read_night(night()), read(in_the_shade()), a_room(light=light))


@pytest.mark.parametrize("ground", ["#f2ece2", "#4a3a30"])
def test_a_ground_as_light_as_the_photograph_gives_no_shade(ground):
    with pytest.raises(shade.NoShade, match="covers"):
        shade.cover(a_room(), ground)


QUIET, LOUD = [.4] * 30, [.7] * 30


def test_a_sudden_rise_that_lasts_is_found_and_a_single_loud_figure_is_not():
    assert shade.rises(QUIET + LOUD + QUIET + LOUD, 240) == [60, 180]   # where the louder passages begin
    assert shade.rises(QUIET + [.8] + QUIET * 3, 242) == []
    assert shade.rises([.3 + .004 * at for at in range(120)], 240) == []   # it only swells


def test_the_largest_rises_count_and_two_close_ones_are_one():
    # from .2 to .4 and, ten seconds later, to .75; then a small rise and two large ones
    steps = [.2] * 20 + [.4] * 5 + [.75] * 15 + [.3] * 10 + [.5] * 10 + [.2] * 10 + [.6] * 10 + [.2] * 10 + [.7] * 30
    assert shade.rises(steps, 240) == [50, 140, 180]


def test_a_rise_that_leaves_no_time_to_come_out_does_not_count():
    assert shade.rises([.4] * 112 + [.7] * 8, 240) == []


@pytest.mark.parametrize("shape", [QUIET + LOUD + QUIET + LOUD, QUIET * 4, (), LOUD * 4])
def test_the_shade_only_ever_opens_and_is_gone_before_the_end(shape):
    corners = shade.course(shape, 240)
    places, ways = zip(*corners)
    assert corners[0] == (0, 0) and corners[-1] == (shade.WHOLE, 1) and list(places) == sorted(set(places)) and list(ways) == sorted(ways)


def test_each_rise_brings_more_than_the_one_before_it_and_begins_when_it_is_heard():
    corners = shade.course(QUIET + LOUD + QUIET + LOUD, 240)
    assert [corners[1][0], corners[3][0]] == [60 / 240, 180 / 240] and corners[2][0] == pytest.approx((60 + shade.TAKES) / 240, abs=.0001)
    first, last = corners[2][1] - corners[1][1], corners[4][1] - corners[3][1]
    assert first > .2 and last == pytest.approx(first * shade.GROWS, abs=.002)


def built(tmp_path, plates, record=None):  # noqa: F811
    record = record or night()
    page = page_of(read_night(record), read(in_the_shade()), a_room())
    out = tmp_path / "site"
    build_site([record], plates, out, pages={DATE: page})
    return out, (out / DATE / "index.html").read_text("utf-8")


def test_the_page_has_the_shade_over_a_photograph_that_nobody_touched(tmp_path, plates):  # noqa: F811
    out, html = built(tmp_path, plates)
    assert re.search(r'<figure><img [^>]*><i class="shade" aria-hidden="true"></i></figure>', html) and 'data-moves="shade"' in html
    corners = json.loads(re.search(r'data-course="([^"]*)"', html)[1])
    assert corners[0] == [0, 0] and corners[-1] == [shade.WHOLE, 1]
    mask = re.search(rf'<link rel="preload" href="(/{DATE}/shade\.[0-9a-f]{{10}}\.webp)" as="image" crossorigin>', html)[1]
    own = next((out / DATE).glob("night.*.css")).read_text("utf-8")
    assert (out / mask[1:]).is_file() and f"--cover:url({mask})" in own and f"--rest:{shade.REST}" in own
    assert f'data-cover="{mask}"' in html
    assert html.index("shade.") < html.index("<main>")   # the shade is there before the photograph is


def test_a_night_without_a_piece_shows_its_photograph_as_it_is(tmp_path, plates):  # noqa: F811
    _, html = built(tmp_path, plates, night() | {"piece": None, "recording": None})
    assert 'data-moves="shade"' in html and 'class="shade"' not in html and "data-course" not in html and "shade." not in html


def test_the_piece_opens_the_shade_and_a_press_a_key_or_a_missing_recording_takes_it_away():
    assert "opacity:calc((1 - var(--rest))*(1 - var(--opened,0))*(1 - var(--gone,0)))" in STYLE   # a browser that doesn't know @property reads the 0
    assert "[data-shade=all] .shade,[data-alone] .shade,[data-music=gone]:not([data-sound=here]) .shade{--gone:1}" in STYLE
    assert "[data-shade=hand] .under{opacity:1" in STYLE


def test_the_mask_is_laid_on_only_once_it_is_there():
    assert re.findall(r"^  (.*)\{.*mask:var\(--cover\)", STYLE, flags=re.M) == ["[data-cover] .shade"]


def test_every_number_that_the_style_reads_is_given(tmp_path, plates):  # noqa: F811
    out, html = built(tmp_path, plates)
    given = "".join(path.read_text("utf-8") for path in (*(out / "a").glob("composed.*.css"), *(out / DATE).glob("night.*.css"))) + STYLE
    asked = {name for name, instead in re.findall(r"var\(--([\w-]+)(,?)", STYLE) if not instead}
    assert asked and all(re.search(rf"--{name}[:{{]", given) for name in asked)


def test_the_shade_takes_no_name_that_another_style_of_the_page_uses():
    own = {"rest", "cover", "opened", "gone", "circle", "hx", "hy", "hr"}
    others = "".join(path.read_text("utf-8") for path in Path(shade.__file__).parent.glob("assets/composed*.css")) + (Path(shade.__file__).parent / "assets/touch.css").read_text("utf-8")
    assert own <= set(re.findall(r"--([\w-]+)", STYLE)) and not own & set(re.findall(r"--([\w-]+)", others))


def test_without_a_script_with_less_motion_and_on_paper_there_is_no_shade():
    first = STYLE.index("@media")
    assert ".shade,.under{display:none}" in STYLE[:first] and STYLE[first:STYLE.index("{", first)] == "@media screen and (prefers-reduced-motion:no-preference) and (forced-colors:none)"
    assert all("[data-shade" in line or line == "[data-cover] .shade" for line in re.findall(r"^  ([^{\n]*\.(?:shade|under)[^{\n]*)\{", STYLE, flags=re.M))   # only the script says data-shade and data-cover
    assert "@media print{.shade,.under{display:none!important}}" in STYLE


def test_a_drawing_has_no_shade_a_shade_needs_its_mask_and_leaves_the_resting_hand_to_itself():
    with pytest.raises(Impossible, match="touch has to be press"):
        read(in_the_shade(sense="A room for prayer.", touch={"kind": "sense", "on": "the light", "at": [.5, .25, .7, .55], "says": "It falls where the word lies."}))
    with pytest.raises(Impossible, match="shade lies over a photograph"):
        read(in_the_shade(picture={"kind": "drawing", "starts": None}, arrival="lines"))
    with pytest.raises(ValueError, match="mask"):
        ComposedPage(read_night(night()), read(in_the_shade()))


def test_nobody_gets_such_a_page_unseen():
    with pytest.raises(Impossible, match="somebody has to look"):
        Builder.composed(object.__new__(Builder), read(in_the_shade()))


def test_the_piece_and_the_hand_open_it():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the shade's script is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_shade_js.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


def test_the_shade_lies_where_the_photograph_lies():
    """Both leave the same hair of the photograph's edge out of the window, or the shade would stand beside what it covers."""
    where = (Path(shade.__file__).parent / "assets/composed-where.css").read_text("utf-8")
    place = re.search(r"^figure img\{position:absolute;(left:.*?height:[^;}]+)", where, re.M)[1]
    assert place in STYLE and "--trim" in place
