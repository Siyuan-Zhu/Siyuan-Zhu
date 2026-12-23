"""The icon of a night: one subject of its photograph, in the finish that somebody chose. The photographs are generated."""
import hashlib
import io
import json
from pathlib import Path
import re

import numpy as np
from PIL import Image, ImageDraw
import pytest

from src.sound import compose, listen_page, tab_icon
from src.sound.edition import read_night
from src.sound.listen_page import build_site
from src.sound.moves import Move
from src.sound.space import PhotoFacts
from src.sound.tab_icon import Icon, read_icon
from tests import listen_records
from tools.launch.folders import PATHS

INKS = ("#120c0a", "#efe6d6")
LAMP, STEPS = (0.62, 0.1, 0.72, 0.3), (0.05, 0.6, 0.45, 0.95)
GOLD, WALL = (250, 180, 60), (30, 34, 46)
MIDDLE = (1 / 3, 1 / 4, 2 / 3, 3 / 4)


def photograph(lamp=GOLD, wall=WALL, box=LAMP) -> bytes:
    image = Image.new("RGB", (1200, 800), wall)
    ImageDraw.Draw(image).ellipse([box[0] * 1200, box[1] * 800, box[2] * 1200, box[3] * 800], fill=lamp)
    return png(image)


def png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def noise() -> bytes:
    return png(Image.fromarray(np.random.default_rng(1).integers(0, 255, (400, 600, 3), dtype=np.uint8)))


def pixels(data: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(data)).convert("RGBA"), float)


@pytest.mark.parametrize("finish", tab_icon.FINISHES)
def test_the_tab_has_a_circle_and_the_home_screen_and_the_player_a_square(finish):
    made = tab_icon.icons(photograph(), Icon(finish, LAMP), None, INKS)
    assert sorted(made) == [32, 64, 180, 512]
    for size, data in made.items():
        shown = pixels(data)
        assert shown.shape == (size, size, 4) and shown[size // 2, size // 2, 3] == 255
        assert shown[0, 0, 3] == (0 if size in tab_icon.ROUND else 255)
        assert shown[size // 2, 0, 3] > 200


def test_color_keeps_the_photograph_s_own_colours_and_ink_has_only_the_page_s_two():
    color, ink = (pixels(tab_icon.icons(photograph(), Icon(finish, LAMP), None, INKS)[64]) for finish in tab_icon.FINISHES)
    red, green, blue, _ = color[32, 32]
    assert red > green > blue and red - blue > 90
    assert np.abs(ink[32, 32, :3] - (0xEF, 0xE6, 0xD6)).max() <= 12 and np.abs(ink[32, 4, :3] - (0x12, 0x0C, 0x0A)).max() <= 14


def test_a_dark_thing_on_a_pale_page_stays_dark_in_ink():
    made = pixels(tab_icon.icons(photograph(lamp=(10, 10, 10), wall=(230, 230, 230)), Icon("ink", LAMP), None, ("#f6f2e8", "#1b1e22"))[64])
    assert made[32, 32, :3].mean() < 60 and made[32, 4, :3].mean() > 220


def test_the_squares_in_colour_are_the_photograph_as_it_is():
    made = pixels(tab_icon.icons(photograph(), Icon("color", LAMP), None, INKS)[180])
    assert np.abs(made[2, 2, :3] - WALL).max() <= 2


def test_what_was_named_for_the_icon_comes_first_then_the_light_then_what_matters_most():
    facts = PhotoFacts(keep=((0, 0, 1, 1), STEPS), heart=(MIDDLE, STEPS), moves=Move("light", LAMP))
    named, *known = tab_icon.subjects(Icon("ink", STEPS), facts)
    assert named == (STEPS, tab_icon.NAMED) and known == [(box, tab_icon.CLOSE) for box in (LAMP, MIDDLE, STEPS, STEPS, MIDDLE)]
    assert list(tab_icon.subjects(Icon("ink"), None)) == [(MIDDLE, tab_icon.CLOSE)]


def test_a_named_box_is_the_frame_so_the_next_bright_thing_stays_out():
    two = Image.open(io.BytesIO(photograph()))
    ImageDraw.Draw(two).ellipse([668, 140, 708, 180], fill=GOLD)   # a second lamp, left of the first
    named, known = (pixels(tab_icon.icons(png(two), icon, facts, INKS)[64]) for icon, facts in
                    ((Icon("color", LAMP), None), (Icon("color"), PhotoFacts(keep=(LAMP,)))))
    assert named[32, 6, 0] < 90 and known[32, 6, 0] > 200


def test_a_pale_picture_is_lit_less_so_that_a_white_thing_keeps_its_shape():
    across = 60 + 190 * (1 - (1 - np.linspace(0, 1, 64)) ** 3)   # more than half of it is near white
    pale = Image.fromarray(np.broadcast_to(across[None, :, None], (64, 64, 3)).astype("uint8"))
    grey, share = tab_icon._share(pale)
    plain = np.clip((grey - np.percentile(grey, 2)) / (np.percentile(grey, 99.5) - np.percentile(grey, 2)), 0, 1)
    assert (share > 0.92).mean() < ((plain + plain * plain * (3 - 2 * plain)) / 2 > 0.92).mean()


def test_a_subject_that_does_not_read_gives_way_to_the_next_one():
    facts = PhotoFacts(keep=(LAMP,))
    assert tab_icon.icons(photograph(), Icon("color", STEPS), facts, INKS) == tab_icon.icons(photograph(), Icon("color"), facts, INKS) != {}   # the steps are one flat tone


@pytest.mark.parametrize("finish", tab_icon.FINISHES)
def test_a_photograph_in_which_nothing_reads_gives_no_icon(finish):
    assert tab_icon.icons(noise(), Icon(finish, LAMP), None, INKS) == {}
    assert tab_icon.icons(photograph(lamp=WALL), Icon(finish, LAMP), None, INKS) == {}


@pytest.mark.parametrize("box", [(0.0, 0.0, 0.08, 0.1), (0.95, 0.9, 1.0, 1.0), (0.0, 0.2, 1.0, 0.9)])
@pytest.mark.parametrize("how", [tab_icon.NAMED, tab_icon.CLOSE, tab_icon.WIDE])
def test_the_cut_stays_inside_the_photograph(box, how):
    left, top, right, bottom = tab_icon.cut((1200, 800), box, *how)
    assert 0 <= left and 0 <= top and right <= 1200 and bottom <= 800 and right - left == pytest.approx(bottom - top) and bottom - top >= how[1] * 800


def test_the_same_photograph_gives_the_same_bytes():
    once, again = (tab_icon.icons(photograph(), Icon("color", LAMP), None, INKS) for _ in range(2))
    assert once == again


def test_the_choice_is_read_from_its_file():
    assert read_icon({"finish": "ink"}) == Icon("ink") and read_icon({"finish": "color", "of": list(LAMP)}) == Icon("color", LAMP)


@pytest.mark.parametrize("given", [{}, "color", {"of": list(LAMP)}, {"finish": "grey"}, {"finish": ["color"]}, {"finish": "ink", "of": [0.5, 0.5, 0.4, 0.6]},
                                   {"finish": "ink", "of": [0, 0, 1]}, {"finish": "ink", "of": 3}, {"finish": "ink", "more": 1}])
def test_a_choice_that_is_not_right_is_refused(given):
    with pytest.raises((ValueError, TypeError)):
        read_icon(given)


def asked(tmp_path, given, picture=None):
    path = tmp_path / "2030-03-01.json"
    if given is not None:
        path.write_text(given if isinstance(given, str) else json.dumps(given), "utf-8")
    return compose._icons(night(), picture or photograph(), None, None, path)


def night():
    return read_night(listen_records.night(date="2030-03-01"))


@pytest.mark.parametrize("given, said", [(None, "not chosen"), ({"pick": "space: whole"}, "not chosen"), ({"icon": {"finish": "grey"}}, "the file is not right"),
                                         ({"icon": 3}, "the file is not right"), ("{", "the file is not right"), ("[]", "the file is not right")])
def test_nobody_s_choice_or_a_wrong_one_leaves_the_page_its_sign_and_the_log_says_so(tmp_path, given, said):
    assert asked(tmp_path, given) == ({}, said)


def test_the_log_says_the_finish_or_that_nothing_reads(tmp_path):
    given = {"icon": {"finish": "color", "of": list(LAMP)}}
    made, said = asked(tmp_path, given)
    assert said == "color" and len(made) == 4
    assert asked(tmp_path, given, noise()) == ({}, "no subject reads at 16 px")
    assert asked(tmp_path, given, b"no photograph") == ({}, "failed")


def test_a_file_with_only_an_icon_says_nothing_of_the_photograph(tmp_path):
    path = tmp_path / "2030-03-01.json"
    path.write_text(json.dumps({"pick": "space: whole", "music": True, "icon": {"finish": "ink"}}), "utf-8")
    assert compose.read_facts(path) is None
    path.write_text(json.dumps({"icon": {"finish": "ink"}, "keep": [list(LAMP)]}), "utf-8")
    with pytest.raises(ValueError):
        compose.read_facts(path)


def test_the_page_job_knows_every_word_that_the_log_may_have():
    from src.site_publish.runner import ICONS
    source = open(compose.__file__, encoding="utf-8").read()
    body = source[source.index("def _icons("):source.index("def refused(")]
    assert set(ICONS) == {*tab_icon.FINISHES, *re.findall(r'"((?:not chosen|no subject|the file|failed)[^"]*)"', body)}


DATE, ICONS = "2030-03-01", {32: b"small", 64: b"dense", 180: b"home", 512: b"player"}


def built(tmp_path, **more):
    plates = tmp_path / "plates"
    record = listen_records.night(date=DATE)
    plates.mkdir()
    for theme, ending in (("light", ""), ("dark", "-dark")):
        (plates / f"{DATE}{ending}.webp").write_bytes(b"a plate")
        record["plates"][theme] = hashlib.sha256(b"a plate").hexdigest()
    report = build_site([record], plates, tmp_path / "site", **more)
    return report.pictures[DATE], tmp_path / "site"


def links(site, page):
    return re.findall(r'<link rel="(icon|apple-touch-icon)"(?: type="[^"]+")?(?: sizes="([^"]+)")? href="([^"]+)">', (site / page).read_text("utf-8"))


def test_the_page_the_front_page_and_the_privacy_page_name_the_night_s_own_icon_and_not_the_sign_beside_it(tmp_path):
    _, site = built(tmp_path, icons={DATE: ICONS})
    for page in (f"{DATE}/index.html", "index.html"):
        found = links(site, page)
        assert [(kind, size) for kind, size, _ in found] == [("icon", "32x32"), ("icon", "64x64"), ("apple-touch-icon", "")]
        assert [(site / path[1:]).read_bytes() for *_, path in found] == [b"small", b"dense", b"home"]
        [player] = re.findall(r'<template id="art" data-photograph><img alt="" srcset="([^" ]+) 512w"></template>', (site / page).read_text("utf-8"))
        assert (site / player[1:]).read_bytes() == b"player"
    assert links(site, "privacy/index.html") == links(site, "index.html")
    mark = links(site, "index.html")[1][2].split(".")[-2]   # with it the privacy page shows this icon also when another night is on the front page
    assert f'<a id="privacy" href="/privacy/?from={DATE}&amp;icon={mark}">' in (site / DATE / "index.html").read_text("utf-8")
    assert all(re.fullmatch(PATHS.replace("{night}", DATE), str(path.relative_to(site))) for path in site.rglob("*") if path.is_file())


def test_a_quiet_night_has_no_square_for_a_player(tmp_path):
    _, site = built(tmp_path, icons={DATE: ICONS}, without_music=[DATE])
    assert not list(site.rglob("art-*")) and 'id="art"' not in (site / DATE / "index.html").read_text("utf-8")
    assert len(links(site, f"{DATE}/index.html")) == 3


def test_only_the_icon_that_a_dense_screen_loads_counts_in_the_weight(tmp_path):
    (tmp_path / "with").mkdir(), (tmp_path / "without").mkdir()
    heavy, light = built(tmp_path / "with", icons={DATE: ICONS | {64: bytes(3000), 180: bytes(90_000)}})[0], built(tmp_path / "without")[0]
    assert 2_000 < heavy["disk_bytes"] - light["disk_bytes"] < 4_000


def test_a_night_without_an_icon_keeps_the_sign(tmp_path):
    _, site = built(tmp_path)
    [(kind, _, path)] = links(site, f"{DATE}/index.html")
    assert kind == "icon" and path.endswith(".svg")
    assert links(site, "privacy/index.html") == links(site, f"{DATE}/index.html")


def test_the_browser_may_keep_an_icon_because_its_name_changes_with_the_picture(tmp_path):
    rules = (built(tmp_path, icons={DATE: ICONS})[1] / ".htaccess").read_text("utf-8")
    kept = re.search(r'FilesMatch "([^"]+)">\s+Header set Cache-Control "public, max-age=31536000, immutable"', rules)[1]
    assert re.search(kept, "tab-64.0123456789.png") and not re.search(kept, "tab-64.png")


def test_the_privacy_page_s_script_asks_for_the_size_whose_mark_the_link_carries():
    script = (Path(listen_page.__file__).parent / "assets/privacy.js").read_text("utf-8")
    before, after = listen_page.TAB_ICON.format(listen_page.TAB_LOADS).split(".")
    assert f"'{before}.' + found[4] + '.{after}'" in script
