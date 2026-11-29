"""Lettering v2 (SIY-279): shaped text, a phone-readable gloss, one quiet line, the switch and fallbacks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.zeitgeist import edition_look as L

CREDIT = "Photograph by Anne Nygård"
GLOSS = "Watchful stillness before a promised arrival."
PHONE = 308 / L.WIDTH


def _photo(kind: str = "dark") -> Image.Image:
    img = Image.new("RGB", (1200, 800), (30, 34, 40))
    d = ImageDraw.Draw(img)
    if kind == "light":
        img.paste((236, 230, 220), (0, 0, 1200, 800))
        d.rectangle([500, 300, 560, 700], fill=(120, 60, 30))
    else:
        d.ellipse([480, 300, 720, 540], fill=(200, 80, 60))
    return img


def _xheight(st: L.Style, text: str = "x") -> float:
    feats = st._feat() if st.shaped else None
    box = st.font.getbbox(st.prep(text), anchor="ls", features=feats) if st.shaped else st.font.getbbox(st.prep(text), anchor="ls")
    return -box[1]


def _capheight(st: L.Style) -> float:
    return _xheight(st, "H")


import os


@pytest.mark.skipif(not os.environ.get("GITHUB_ACTIONS"), reason="checks the GitHub runner only")
def test_the_runner_can_shape_text() -> None:
    # v2 kerning and small caps need raqm (Pillow's wheel plus libfribidi). If this fails on the runner,
    # the daily workflow must install libfribidi0 before tonight's edition, or v2 draws unshaped.
    assert L.shaping_available(), "raqm unavailable on this runner"


def test_v1_is_the_default_and_keeps_the_sans_gloss() -> None:
    assert L.lettering() == "v1"
    assert L.gloss_style("sans").key == "darker"
    assert not L.voice_style("italic").shaped


@pytest.mark.skipif(not L.shaping_available(), reason="raqm not installed here")
def test_v2_kerns_the_italic_wa_pair() -> None:
    with L.use_lettering("v2"):
        st = L.voice_style("italic")
        assert st.shaped
        assert st.width("Wa") < st.width("W") + st.width("a") - 5


@pytest.mark.parametrize("face", ["roman", "italic", "sans"])
def test_v2_gloss_reads_on_a_phone(face: str) -> None:
    with L.use_lettering("v2"):
        st = L.gloss_style(face)
        assert st.key in ("goudy", "goudy_i")
        assert _xheight(st) * PHONE >= 5.0


def test_v2_quiet_line_is_date_and_photographer_without_a_number() -> None:
    assert L.quiet_line("2026-11-28", CREDIT) == "28 November 2026 · Anne Nygård"
    assert L.quiet_line("2026-11-28", "") == "28 November 2026"
    assert "No." not in L.quiet_line("2026-11-28", CREDIT)


def test_v2_quiet_line_letters_stay_near_the_phone_floor() -> None:
    with L.use_lettering("v2"):
        st = L.col_style()
        assert _xheight(st) * PHONE >= 4.0


OFF_PHOTO = [t for t in L.TEMPLATES if t not in L.ON_PHOTO]


@pytest.mark.parametrize("template", OFF_PHOTO)
@pytest.mark.parametrize("voice", L.VOICES)
@pytest.mark.parametrize("word", ["Vigil", "Prolepsis", "Interregnum"])
def test_v2_off_photo_plates_draw_with_one_quiet_line(template: str, voice: str, word: str) -> None:
    with L.use_lettering("v2"):
        face = L.PAIRS_V2[voice][0]
        plan = L.NightPlan(template, voice, face, False, "none", False, lettering="v2")
        lines = L.layout_lines(plan, word, GLOSS, "2026-11-28", CREDIT)
        cols = [t for role, t, _w in lines if role == "col"]
        assert len(cols) <= (2 if template == "S1_WALL" else 1)
        assert all("No." not in c for c in cols)
        if template == "S1_WALL":
            assert " · ".join(cols) == "28 November 2026 · Anne Nygård"
        elif template in L.COLOPHON_TEMPLATES:
            assert cols == ["28 November 2026 · Anne Nygård"]
        else:
            assert cols == []
        light, dark = L.render_edition_pair(_photo(), word=word, gloss=GLOSS, date_iso="2026-11-28",
                                            credit=CREDIT, plan=plan, scale=1)
        assert light.width == L.WIDTH and dark.size == light.size


@pytest.mark.parametrize("template", OFF_PHOTO)
@pytest.mark.parametrize("voice", L.VOICES)
def test_v2_word_outranks_its_gloss(template: str, voice: str) -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan(template, voice, L.PAIRS_V2[voice][0], False, "none", False, lettering="v2")
        builder = L._builder(template)
        ops, _h, _box = builder(plan, "Interregnum", GLOSS, "2026-11-28", CREDIT)
        word = next(op for op in ops if op[0] == "text" and op[1] == "word")[3]
        gloss = next(op for op in ops if op[0] == "text" and op[1] == "gloss")[3]
        assert _capheight(word) >= L.WORD_OVER_GLOSS * _xheight(gloss)


def test_v2_draws_without_shaping(monkeypatch) -> None:
    monkeypatch.setattr(L, "shaping_available", lambda: False)
    with L.use_lettering("v2"):
        plan = L.NightPlan("S1_SLEEVE", "italic", "roman", False, "none", False, lettering="v2")
        light, _dark = L.render_edition_pair(_photo(), word="Vigil", gloss=GLOSS, date_iso="2026-11-28",
                                             credit=CREDIT, plan=plan, scale=1)
        assert light.width == L.WIDTH


def test_plan_lettering_sets_the_context_for_drawing() -> None:
    plan = L.NightPlan("S1_WALL", "italic", "roman", False, "none", False, lettering="v2")
    L.render_edition_pair(_photo(), word="Vigil", gloss=GLOSS, date_iso="2026-11-28", credit=CREDIT,
                          plan=plan, scale=1)
    assert L.lettering() == "v1"  # the context is restored after drawing


def test_plan_night_carries_the_lettering() -> None:
    plan = L.plan_night("2026-11-28", [], _photo(), word="Vigil", gloss=GLOSS, credit=CREDIT, lettering="v2")
    assert plan.lettering == "v2"
    assert L.plan_night("2026-11-28", [], _photo(), word="Vigil", gloss=GLOSS, credit=CREDIT).lettering == "v1"


def test_v2_quiet_line_drops_engine_labels() -> None:
    assert L.quiet_line("2026-11-14", "Editorial Synthesis") == "14 November 2026"
    assert L.quiet_line("2026-11-14", "Unsplash Photography") == "14 November 2026"


def test_v2_tightens_the_spaced_capitals() -> None:
    v1 = L.voice_style("wide")
    with L.use_lettering("v2"):
        v2 = L.voice_style("wide")
    assert v2.tracking / v2.size < v1.tracking / v1.size
    assert v2.tracking / v2.size <= 0.2


def test_v2_wrap_never_leaves_one_word_alone() -> None:
    with L.use_lettering("v2"):
        st = L.gloss_style("roman", 0.77)
        for gloss in [GLOSS, "Claiming a future triumph before proof arrives.",
                      "Mythmaking woven through modern real-life drama.", "The volatile vessel bridging ruin and renewal."]:
            lines = L.wrap_greedy(gloss, st, 372)
            if len(lines) > 1:
                assert len(lines[-1].split()) >= 2, lines


def test_v2_quiet_line_drops_a_name_the_font_cannot_draw() -> None:
    assert L.quiet_line("2026-11-30", "Photograph by Игорь Петров") == "30 November 2026"
    assert L.quiet_line("2026-11-30", "Photograph by Anne Nygård") == "30 November 2026 · Anne Nygård"


@pytest.mark.parametrize("gloss", ["Digital infrastructure intrudes upon civic soil.",
                                   "Layered visions echoing across cinematic memory.",
                                   "A subtle suggestion that hardens into common belief."])
def test_v2_wall_gloss_takes_three_lines_at_most(gloss: str) -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan("S1_WALL", "italic", "roman", False, "none", False, lettering="v2")
        lines = [t for role, t, _w in L.layout_lines(plan, "Imposition", gloss, "2026-11-04", CREDIT) if role == "gloss"]
        assert len(lines) <= 3, lines
        assert all(len(l.split()) >= 2 for l in lines[1:]), lines


def test_router_reads_the_lettering_switch(tmp_path: Path) -> None:
    from src.zeitgeist import visual_router as VR

    (tmp_path / "assets").mkdir()
    sw = tmp_path / "assets" / "edition_look.json"
    sw.write_text(json.dumps({"look": "s1", "director": True, "lettering": "v2"}))
    assert VR.edition_look_lettering(tmp_path) == "v2"
    sw.write_text(json.dumps({"look": "s1"}))
    assert VR.edition_look_lettering(tmp_path) == "v1"
    sw.write_text(json.dumps({"look": "s1", "lettering": "v9"}))
    assert VR.edition_look_lettering(tmp_path) == "v1"


def test_router_falls_back_to_v1_lettering_when_v2_fails(monkeypatch) -> None:
    from src.zeitgeist import visual_router as VR

    real = L.render_edition_pair
    seen = []

    def flaky(*a, **k):
        seen.append(k["plan"].lettering)
        if k["plan"].lettering == "v2":
            raise RuntimeError("v2 broke")
        return real(*a, **k)

    monkeypatch.setattr(L, "render_edition_pair", flaky)
    out = VR._render_edition_look(_photo(), word="Vigil", gloss=GLOSS, date_iso="2026-11-28", history=[],
                                  credit=CREDIT, director=False, lettering="v2")
    assert out is not None
    assert seen[0] == "v2" and seen[-1] == "v1"
