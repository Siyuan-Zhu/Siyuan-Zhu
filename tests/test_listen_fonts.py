"""The listening page's fonts are cut once to the characters our pages can show (tools/fonts/cut.py, checked in CI); the whole font stays beside the cut for a rare character."""
import hashlib
import importlib.util
import os
import subprocess
import sys
import re
from pathlib import Path

import pytest
from PIL import ImageFont

from src.sound import drawn
from src.sound.edition import FONTS as EDITION_FONTS

FONTS = Path(__file__).resolve().parent.parent / "src" / "sound" / "assets" / "fonts"
CSS = FONTS.parent / "page.css"
TOP = 0x10FFFF

# The kept characters are listed three times: here, in KEPT of tools/fonts/cut.py and in the unicode-range rules of page.css. Change all three together.
# name, family, italic, weight, as the stylesheet had them before the cut
CUT = (
    ("corm", "Corm", False, "400 500"), ("corm-italic", "Corm", True, "400 500"), ("darker", "Darker", False, "500"),
    ("instr", "Instr", False, None), ("instr-italic", "Instr", True, None), ("caslon", "Caslon", False, None), ("gloock", "Gloock", False, None),
)
KEPT = [(0x20, 0x7E), (0xA0, 0xFF)] + [(c, c) for c in (0x2018, 0x2019, 0x201C, 0x201D, 0x2013, 0x2014, 0x2026, 0x2032, 0x2033, 0x2009, 0x202F, 0x2022)]
CUT_PY = Path(__file__).resolve().parent.parent / "tools" / "fonts" / "cut.py"


def _cut_module():
    spec = importlib.util.spec_from_file_location("fonts_cut", CUT_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
KEPT_CHARS = {c for low, high in KEPT for c in range(low, high + 1)}
MARCELLUS = "05df3c642b26f4b8c504436fe1e005c7d867858e76720e1b7eaecaa89c4007a7"


def _rules():
    return re.findall(r"@font-face\{([^}]*)\}", CSS.read_text("utf-8"))


def _ranges(text):
    return {c for part in text.split(",") for low, high in [re.fullmatch(r"U\+([0-9A-F]+)(?:-([0-9A-F]+))?", part.strip()).groups()]
            for c in range(int(low, 16), int(high or low, 16) + 1)}


def _pair(name):
    rules = [rule for rule in _rules() if f"url(fonts/{name}.woff2)" in rule or f"url(fonts/{name}-all.woff2)" in rule]
    assert len(rules) == 2, f"{name}: {len(rules)} @font-face rules, two are needed"
    return rules


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_cut_font_has_the_whole_font_and_the_cut_as_two_rules(name, family, italic, weight):
    whole, cut = _pair(name)
    for rule in (whole, cut):
        assert f"font-family:{family};" in rule and "font-display:swap" in rule
        assert ("font-style:italic" in rule) == italic
        assert (f"font-weight:{weight}" in rule) == (weight is not None)
    got = [re.search(r"unicode-range:([^;]+)", rule) for rule in (whole, cut)]
    assert all(got), f"{name}: both rules need a unicode-range"
    outside, inside = _ranges(got[0][1]), _ranges(got[1][1])
    assert inside == KEPT_CHARS
    assert not outside & inside, f"{name}: the two ranges overlap"
    assert outside | inside == set(range(TOP + 1)), f"{name}: some character is in neither range"


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_cut_file_is_smaller_than_the_whole_one(name, family, italic, weight):
    whole, cut = FONTS / f"{name}-all.woff2", FONTS / f"{name}.woff2"
    assert whole.is_file(), f"{whole.name} is missing"
    assert cut.is_file(), f"{cut.name} is missing"
    assert cut.stat().st_size < whole.stat().st_size


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_cut_file_keeps_every_character_of_the_ranges_that_the_whole_font_has(name, family, italic, weight):
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        if os.environ.get("CI"):
            pytest.fail("fonttools is missing in CI, so the cut fonts are not checked")
        pytest.skip("no fonttools here; CI checks the cut fonts")
    whole, cut = (set(TTFont(FONTS / f"{name}{tail}.woff2").getBestCmap()) & KEPT_CHARS for tail in ("-all", ""))
    assert {ord(c) for c in "AZaz09.,"} <= cut
    assert cut == whole, f"{name}: lost {sorted(whole - cut)[:10]}"


def test_marcellus_stays_whole():
    assert hashlib.sha256((FONTS / "marcellus.woff2").read_bytes()).hexdigest() == MARCELLUS
    assert not (FONTS / "marcellus-all.woff2").exists()
    rules = [rule for rule in _rules() if "marcellus" in rule]
    assert len(rules) == 1 and "unicode-range" not in rules[0]


def _face(name, tail):
    font = ImageFont.truetype(str(FONTS / f"{name}{tail}.woff2"), 1000)
    if name.startswith("corm"):
        font.set_variation_by_axes([400])
    return font


@pytest.mark.parametrize("key", ["corm", "corm_i", "instr", "instr_i", "caslond", "gloock"])
def test_the_drawing_measures_a_rare_character_with_the_whole_font(key):
    """A browser takes a character outside the cut from the whole font, so the drawing must measure it there."""
    euro, rare = chr(0x20AC), chr(0x20AC) + chr(0x2122) + chr(0x1EBF)
    name = EDITION_FONTS[key][2][: -len(".woff2")]
    assert _face(name, "-all").getlength(rare) != _face(name, "").getlength(rare), "the probe must tell the two files apart"
    assert drawn._font(key, 400, 1000).getlength(euro) == _face(name, "-all").getlength(euro)


@pytest.mark.parametrize("name,family,italic,weight", CUT)
def test_a_kept_character_has_the_same_advance_and_ink_in_the_cut_and_the_whole_font(name, family, italic, weight):
    """Shaped as a browser shapes it: a character that the cut shapes differently must not be in the cut."""
    whole, cut = _face(name, "-all"), _face(name, "")
    for char in sorted(KEPT_CHARS):
        assert cut.getlength(chr(char)) == whole.getlength(chr(char)), hex(char)
        # The cut drops hinting, so the ink may differ by a unit of a thousand where the whole font's hinting rounds it.
        assert all(abs(a - b) <= 2 for a, b in zip(cut.getbbox(chr(char), anchor="ls"), whole.getbbox(chr(char), anchor="ls"))), hex(char)


def test_the_list_of_kept_characters_is_the_same_in_the_script_and_here():
    assert sorted(_cut_module().KEPT) == sorted(KEPT)


def test_the_check_names_a_missing_file_and_does_not_crash(tmp_path, capsys):
    assert _cut_module().check(tmp_path) == 1
    assert "corm.woff2" in capsys.readouterr().out


def test_the_check_without_a_folder_says_how_to_call_it():
    done = subprocess.run([sys.executable, str(CUT_PY), "--check"], capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and "usage" in (done.stdout + done.stderr).lower()
