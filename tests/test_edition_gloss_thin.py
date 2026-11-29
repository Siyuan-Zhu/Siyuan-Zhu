"""The gloss in every type system is Cormorant at regular weight (David, 29 Nov 2026: a thinner phrase)."""

from __future__ import annotations

import pytest
from PIL import Image, ImageDraw

from src.zeitgeist import edition_look as L

SYSTEMS = tuple(L.FONT_SETS)
# the shipped Caslon Text gloss (Libre Caslon Text italic 400, 40 px), measured 29 Nov 2026 with the helper below
CASLON_TEXT_INK = 0.414


def _ink_per_xheight(st: L.Style, text: str = "minimum") -> float:
    """Ink coverage of a stem-heavy word, normalised by its advance and x-height: stroke weight."""
    font = st.font
    left, top, right, bottom = font.getbbox(text, anchor="ls")
    img = Image.new("L", (right - left + 8, bottom - top + 8), 255)
    ImageDraw.Draw(img).text((4 - left, 4 - top), text, font=font, fill=0, anchor="ls")
    ink = sum(255 - p for p in img.tobytes()) / 255
    xh = -font.getbbox("x", anchor="ls")[1]
    return ink / (font.getlength(text) * xh)


@pytest.mark.parametrize("system", SYSTEMS)
@pytest.mark.parametrize("face", ["italic", "roman", "sans"])
def test_every_gloss_is_cormorant_regular(system: str, face: str) -> None:
    key, weight, _size, _lh = L.FONT_SETS[system]["gloss"][face]
    assert key in ("corm", "corm_i")
    assert weight == 400


@pytest.mark.parametrize("system", SYSTEMS)
@pytest.mark.parametrize("voice", list(L.VOICE_SPEC))
def test_the_gloss_takes_the_posture_the_word_lacks(system: str, voice: str) -> None:
    with L.use_lettering("v2+" + system):
        word_italic = L.voice_style(voice).key.endswith("_i")
        gloss_italic = L.gloss_style(L.PAIRS_V2[voice][0]).key.endswith("_i")
    assert word_italic != gloss_italic


@pytest.mark.parametrize("system", SYSTEMS)
def test_the_gloss_is_thinner_than_the_caslon_text_gloss(system: str) -> None:
    with L.use_lettering("v2+" + system):
        for face in ("italic", "roman"):
            assert _ink_per_xheight(L.gloss_style(face)) < 0.85 * CASLON_TEXT_INK


@pytest.mark.parametrize("system", SYSTEMS)
def test_the_gloss_stays_beneath_the_word(system: str) -> None:
    with L.use_lettering("v2+" + system):
        for voice in L.VOICE_SPEC:
            gst = L.gloss_style(L.PAIRS_V2[voice][0])
            wst = L.word_for(voice, "Narthex", 936, 1.0, gst)
            cap = -wst.font.getbbox("H", anchor="ls")[1]
            xh = -gst.font.getbbox("x", anchor="ls")[1]
            assert cap >= L.WORD_OVER_GLOSS * xh


@pytest.mark.skipif(not L.shaping_available(), reason="raqm not installed here")
def test_the_cormorant_gloss_draws_no_st_ligature() -> None:
    with L.use_lettering("v2+caslon"):
        for face in ("italic", "roman"):
            st = L.gloss_style(face)
            plain = st.font.getlength("steel act", features=["-liga", "-dlig"])
            assert abs(st.advance("steel act") - plain) < 0.5
