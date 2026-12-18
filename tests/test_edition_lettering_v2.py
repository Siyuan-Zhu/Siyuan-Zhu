"""Lettering v2: shaped text, a phone-readable gloss, one quiet line, the switch and fallbacks."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.zeitgeist.plate import edition_look as L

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


def test_v2_quiet_line_is_date_and_photographer_without_a_number() -> None:
    assert L.quiet_line("2026-11-28", CREDIT) == "28 November 2026 · Anne Nygård"
    assert L.quiet_line("2026-11-28", "") == "28 November 2026"
    assert "No." not in L.quiet_line("2026-11-28", CREDIT)


OFF_PHOTO = [t for t in L.TEMPLATES if t not in L.ON_PHOTO]


@pytest.mark.parametrize("template", OFF_PHOTO)
@pytest.mark.parametrize("voice", L.VOICES)
def test_v2_word_outranks_its_gloss(template: str, voice: str) -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan(template, voice, L.PAIRS[voice][0], False, "none", False, lettering="v2")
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


@pytest.mark.skipif(not L.shaping_available(), reason="raqm not installed here")
def test_v2_tracked_glyphs_keep_their_kerning_in_place() -> None:
    # a tiny tracking forces the per-glyph path; it must land where one shaped run lands
    import dataclasses
    with L.use_lettering("v2"):
        st = L.voice_style("wide").scaled(2)
        flat = dataclasses.replace(st, tracking=0.0)
        tiny = dataclasses.replace(st, tracking=1e-6)
        imgs = []
        for s in (flat, tiny):
            im = Image.new("L", (1600, 200), 0)
            L._draw_text(ImageDraw.Draw(im), 20, 150, "AVATAR WAVE", s, 255)
            imgs.append(im)
        diff = sum(abs(a - b) for a, b in zip(imgs[0].tobytes(), imgs[1].tobytes()))
        assert diff < 255 * 40, diff


def test_caesura_word_style_follows_the_lettering() -> None:
    from src.zeitgeist.plate import caesura as C
    with L.use_lettering("v2"):
        v2 = C.word_style("wide", "Vigil")
    v1 = C.word_style("wide", "Vigil")
    assert v1.shaped is False
    assert v1.tracking / v1.size > v2.tracking / v2.size


def test_art_director_plans_carry_the_current_lettering() -> None:
    from src.zeitgeist.plate import art_director as AD
    opt = AD.Option("sleeve.italic.standard", "S1_SLEEVE", "italic", "roman", "standard", False, None)
    with L.use_lettering("v2"):
        plan = AD.to_plan(opt, colour_on=False, device="none")
    assert plan.lettering == "v2"


@pytest.mark.parametrize("template", ["S1_SLEEVE", "S1_ENTRY", "S1_WALL"])
def test_v2_long_names_never_break_the_plate(template: str) -> None:
    credit = "Photograph by Christopher Burns-Montgomery Jr"
    with L.use_lettering("v2"):
        plan = L.NightPlan(template, "italic", "roman", False, "none", False, lettering="v2")
        assert L.plan_fits(plan, "Vigil", GLOSS, "2026-11-28", credit)
        L.render_edition_pair(_photo(), word="Vigil", gloss=GLOSS, date_iso="2026-11-28", credit=credit,
                              plan=plan, scale=2)


def test_v2_balancing_a_long_text_is_quick() -> None:
    import time
    text = " ".join(["word"] * 25)
    with L.use_lettering("v2"):
        st = L.gloss_style("roman")
        t0 = time.time()
        L.wrap_greedy(text, st, 372)
        assert time.time() - t0 < 1.0


OFF_PHOTO = [t for t in L.TEMPLATES if t not in L.ON_PHOTO]


@pytest.mark.parametrize("template", OFF_PHOTO)
@pytest.mark.parametrize("voice", L.VOICES)
@pytest.mark.parametrize("word", ["Vigil", "Prolepsis", "Interregnum"])
def test_v2_small_lines_are_apart_quiet_and_unnumbered(template: str, voice: str, word: str) -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan(template, voice, L.PAIRS[voice][0], False, "none", False, lettering="v2")
        lines = L.layout_lines(plan, word, GLOSS, "2026-11-28", CREDIT)
        cols = [t for role, t, _w in lines if role == "col"]
        assert all("No." not in c and "·" not in c for c in cols)
        if template in L.COLOPHON_TEMPLATES:
            assert sorted(cols) == sorted(["28 November 2026", "Anne Nygård"])
        else:
            assert cols == []
        L.render_edition_pair(_photo(), word=word, gloss=GLOSS, date_iso="2026-11-28", credit=CREDIT,
                              plan=plan, scale=2)


def test_v2_sleeve_puts_the_date_on_the_word_line_and_the_name_below() -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan("S1_SLEEVE", "italic", "sans", False, "none", False, lettering="v2")
        ops, _h, _box = L._builder("S1_SLEEVE")(plan, "Vigil", GLOSS, "2026-11-28", CREDIT)
        word_base = next(op for op in ops if op[0] == "text" and op[1] == "word")[6]
        cols = {op[2]: op[6] for op in ops if op[0] == "text" and op[1] == "col"}
        assert cols["28 November 2026"] == word_base
        assert cols["Anne Nygård"] > word_base + 300


def test_v2_small_lines_are_quieter_than_v1() -> None:
    v1 = L.col_style()
    with L.use_lettering("v2"):
        v2 = L.col_style()
    assert v2.size <= v1.size
    assert sum(L.COL_INK_V2["light"]) / 3 > 120  # lighter than v1's 72% ink on white (about 92)


def test_k_layer_kerns_but_keeps_todays_layout() -> None:
    plan1 = L.NightPlan("S1_SLEEVE", "italic", "sans", False, "none", False)
    with L.use_lettering("k"):
        planK = L.replace(plan1, lettering="k")
        linesK = [(r, t) for r, t, _w in L.layout_lines(planK, "Vigil", GLOSS, "2026-11-28", CREDIT)]
        assert L.voice_style("italic").shaped == L.shaping_available()
    lines1 = [(r, t) for r, t, _w in L.layout_lines(plan1, "Vigil", GLOSS, "2026-11-28", CREDIT)]
    assert linesK == lines1


@pytest.mark.parametrize("fonts", ["caslon", "instrument", "roman", "caslon-roman", "didone"])
@pytest.mark.parametrize("template", L.TEMPLATES)
def test_font_systems_draw_every_template(fonts: str, template: str) -> None:
    lett = "v2+" + fonts
    assert lett in L.LETTERINGS
    with L.use_lettering(lett):
        assert L.voice_style("italic").key in L.FONT_SETS[fonts]["keys"]
        plan = L.plan_night("2026-11-28", [], _photo("dark"), word="Prolepsis", gloss=GLOSS, credit=CREDIT,
                            lettering=lett)
        plan = L.replace(plan, template=template) if template not in L.ON_PHOTO else plan
        L.render_edition_pair(_photo("dark"), word="Prolepsis", gloss=GLOSS, date_iso="2026-11-28", credit=CREDIT,
                              plan=plan, scale=1)


def test_font_systems_leave_v1_alone() -> None:
    with L.use_lettering("v2+caslon"):
        pass
    assert L.voice_style("italic").key == "goudy_i"


@pytest.mark.parametrize("lett", ["v2", "v2+caslon-roman"])
def test_art_director_options_draw_under_the_new_lettering(lett: str) -> None:
    from src.zeitgeist.plate import art_director as AD
    with L.use_lettering(lett):
        options, _required = AD.build_options(_photo("dark"), word="Prolepsis", gloss=GLOSS, date_iso="2026-11-28",
                                              credit=CREDIT, history=[])
        assert options
        for opt in options[:6]:
            plan = AD.to_plan(opt, colour_on=False, device="none")
            assert plan.lettering == lett
            L.render_edition_pair(_photo("dark"), word="Prolepsis", gloss=GLOSS, date_iso="2026-11-28",
                                  credit=CREDIT, plan=plan, scale=1)


@pytest.mark.skipif(not L.shaping_available(), reason="raqm not installed here")
def test_caslon_never_draws_the_historical_long_s() -> None:
    with L.use_lettering("v2+caslon-roman"):
        st = L.voice_style("italic")
        assert st.key == "caslond"
        plain = st.font.getlength("space steel", features=["-liga"])
        assert abs(st.advance("space steel") - plain) < 0.5


def test_rotation_picks_a_suitable_font_system_per_template() -> None:
    import datetime as dtm
    days = [(dtm.date(2026, 12, 1) + dtm.timedelta(days=i)).isoformat() for i in range(24)]
    for t in L.TEMPLATES:
        seen = {L.font_set_for(t, d) for d in days}
        if t in ("S1_SLEEVE", "S1_BLEED", "S1_FRAME"):
            assert seen == {"caslon", "instrument", "didone", "roman"}
        else:
            assert seen == {"caslon", "instrument", "roman"}
    assert L.font_set_for("S1_PLATE", days[0]) != L.font_set_for("S1_PLATE", days[1])


def test_resolve_plan_sets_a_concrete_font_system_and_draws() -> None:
    for t in L.TEMPLATES:
        with L.use_lettering("v2+rotate"):
            plan = L.plan_night("2026-12-03", [], _photo("dark"), word="Prolepsis", gloss=GLOSS, credit=CREDIT,
                                lettering="v2+rotate")
            plan = L.replace(plan, template=t) if t not in L.ON_PHOTO else plan
            plan = L.resolve_plan(plan, _photo("dark"), word="Prolepsis", gloss=GLOSS, date_iso="2026-12-03",
                                  credit=CREDIT)
        assert plan.lettering.startswith("v2+") and plan.lettering != "v2+rotate"
        L.render_edition_pair(_photo("dark"), word="Prolepsis", gloss=GLOSS, date_iso="2026-12-03", credit=CREDIT,
                              plan=plan, scale=1)


def test_v2_wall_small_lines_sit_above_and_below_the_photograph() -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan("S1_WALL", "italic", "roman", False, "none", False, lettering="v2")
        ops, _h, (px, py, pw, ph) = L._builder("S1_WALL")(plan, "Vigil", GLOSS, "2026-11-28", CREDIT)
        cols = {op[2]: op[6] for op in ops if op[0] == "text" and op[1] == "col"}
        assert cols["28 November 2026"] < py
        assert cols["Anne Nygård"] > py + ph


def test_router_resolves_the_rotation(monkeypatch) -> None:
    from src.zeitgeist import visual_router as VR
    seen = []
    real = L.render_edition_pair

    def spy(*a, **k):
        seen.append(k["plan"].lettering)
        return real(*a, **k)

    monkeypatch.setattr(L, "render_edition_pair", spy)
    out = VR._render_edition_look(_photo(), word="Vigil", gloss=GLOSS, date_iso="2026-12-03", history=[],
                                  credit=CREDIT, director=False, lettering="v2+rotate")
    assert out is not None
    assert seen[0].startswith("v2+") and seen[0] != "v2+rotate"


def test_rotation_reaches_didone_with_every_voice() -> None:
    import datetime as dtm
    pairs = set()
    for i in range(64):
        d = dtm.date(2026, 12, 1) + dtm.timedelta(days=i)
        voice = L.VOICE_CYCLE[d.toordinal() % 4]
        if L.font_set_for("S1_SLEEVE", d.isoformat()) == "didone":
            pairs.add(voice)
    assert pairs >= {"italic", "wide", "condensed"}
    with L.use_lettering("v2+didone"):
        assert {L.voice_style(v).key for v in L.VOICES} == {"gloock"}


def test_capitals_are_sized_as_capitals_whatever_the_voice_name() -> None:
    with L.use_lettering("v2+roman"):
        assert L.voice_factor(L.EK, "italic") == L.EK["wide"]
    with L.use_lettering("v2+caslon"):
        assert L.voice_factor(L.EK, "italic") == L.EK["italic"]


@pytest.mark.parametrize("lett", ["v2", "v2+caslon", "v2+roman", "v2+instrument"])
@pytest.mark.parametrize("gloss", ["Digital infrastructure intrudes upon civic soil.",
                                   "The critical threshold where everything turns at once.",
                                   GLOSS])
def test_v2_wall_label_breathes(lett: str, gloss: str) -> None:
    with L.use_lettering(lett):
        plan = L.NightPlan("S1_WALL", "italic", "roman", False, "none", False, lettering=lett)
        ops, _h, (px, py, pw, ph) = L._builder("S1_WALL")(plan, "Imposition", gloss, "2026-11-04", CREDIT)
        glines = [op[2] for op in ops if op[0] == "text" and op[1] == "gloss"]
        assert len(glines) <= 3, glines
        assert all(len(g.split()) >= 2 for g in glines[1:]), glines
        assert pw == 648


def test_v2_entry_draws_no_accent_rule() -> None:
    with L.use_lettering("v2"):
        plan = L.NightPlan("S1_ENTRY", "italic", "roman", True, "rule", False, lettering="v2")
        ops, _h, _box = L._builder("S1_ENTRY")(plan, "Apocrypha", GLOSS, "2026-11-22", CREDIT)
        assert not any(op[0] == "rule" for op in ops)


def test_thin_roman_capitals_on_a_photograph_never_take_colour() -> None:
    with L.use_lettering("v2+roman"):
        st = L.voice_style("italic")
        assert L.word_takes_colour(st) is False
    with L.use_lettering("v2+caslon"):
        assert L.word_takes_colour(L.voice_style("italic")) is True


@pytest.mark.parametrize("lett", ["v2", "v2+caslon", "v2+roman", "v2+instrument", "v2+didone"])
def test_v2_wall_gloss_has_one_x_height_across_systems(lett: str) -> None:
    with L.use_lettering(lett):
        plan = L.NightPlan("S1_WALL", "italic", "italic", False, "none", False, lettering=lett)
        ops, _h, _box = L._builder("S1_WALL")(plan, "Imposition", GLOSS, "2026-11-04", CREDIT)
        gst = next(op for op in ops if op[0] == "text" and op[1] == "gloss")[3]
        assert 13.5 <= L._xh(gst) <= 16.0, L._xh(gst)


@pytest.mark.parametrize("lett", ["v2", "v2+caslon", "v2+roman", "v2+didone"])
def test_every_v2_system_draws_small_lines_in_the_quiet_grey(lett: str) -> None:
    plan = L.NightPlan("S1_SLEEVE", "italic", "roman", False, "none", False, lettering=lett)
    assert L.col_fill(plan, "light") == L._rgba(L.COL_INK_V2["light"])
    assert L.col_fill(plan, "dark") == L._rgba(L.COL_INK_V2["dark"])


def test_director_options_carry_the_nights_system() -> None:
    from src.zeitgeist.plate import art_director as AD
    day = "2026-12-01"
    with L.use_lettering("v2+rotate"):
        options, _req = AD.build_options(_photo("dark"), word="Prolepsis", gloss=GLOSS, date_iso=day, credit=CREDIT,
                                         history=[])
    assert options
    for opt in options:
        plan = AD.to_plan(opt, colour_on=False, device="none")
        assert plan.lettering == "v2+" + L.font_set_for(opt.template, day)


@pytest.mark.parametrize("setting", ["standard", "large"])
def test_a_wall_word_out_ranks_its_gloss_or_the_option_is_refused(setting: str) -> None:
    with L.use_lettering("v2+roman"):
        for voice in L.VOICES:
            plan = L.NightPlan("S1_WALL", voice, "italic", False, "none", False, setting=setting, lettering="v2+roman")
            ops, _h, _box = L._builder("S1_WALL")(plan, "Interregnum", GLOSS, "2026-12-01", CREDIT)
            word = next(op for op in ops if op[0] == "text" and op[1] == "word")[3]
            gst = next(op for op in ops if op[0] == "text" and op[1] == "gloss")[3]
            ok = L._cap(word) >= L.WORD_OVER_GLOSS * L._xh(gst)
            assert ok or not L.plan_fits(plan, "Interregnum", GLOSS, "2026-12-01", CREDIT)


def test_resolve_plan_keeps_the_base_system_when_the_night_cannot_be_placed(monkeypatch) -> None:
    with L.use_lettering("v2+rotate"):
        plan = L.NightPlan("S1_FRAME", "italic", "roman", False, "none", False, placement={"lines": []},
                           lettering="v2+rotate")
    day = next(d for d in (f"2026-12-{i:02d}" for i in range(1, 20)) if L.font_set_for("S1_FRAME", d) != "caslon")
    monkeypatch.setattr(L, "place_on_photo", lambda *a, **k: None)
    out = L.resolve_plan(plan, _photo(), word="Vigil", gloss=GLOSS, date_iso=day, credit=CREDIT)
    assert out.lettering == "v2+caslon" and out.placement == {"lines": []}


def test_router_falls_back_to_v1_when_the_rotation_fails(monkeypatch) -> None:
    from src.zeitgeist import visual_router as VR
    monkeypatch.setattr(L, "resolve_plan", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("rotation broke")))
    out = VR._render_edition_look(_photo(), word="Vigil", gloss=GLOSS, date_iso="2026-12-03", history=[],
                                  credit=CREDIT, director=False, lettering="v2+rotate")
    assert out is not None


def test_names_are_checked_against_the_font_that_draws_them() -> None:
    assert L.name_line("2026-11-28", "Photograph by Nguyễn Văn An") == "Nguyễn Văn An"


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
    sw.write_text(json.dumps({"look": "s1", "lettering": "k"}))
    assert VR.edition_look_lettering(tmp_path) == "k"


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
