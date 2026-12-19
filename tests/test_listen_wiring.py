"""The edition's half of the listening page: what the run keeps, and that it never changes the edition."""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from src.sound import handover
from src.zeitgeist import listen_handover as H
from src.zeitgeist import visual_router as VR
from src.zeitgeist.plate import edition_look as L
from tests.listen_records import PHOTO_SRC, feed_entry, half_of, night
from tests.test_evidence_archive import _untimed
from tests.test_run_record_wiring import _RecordingStore, _edition

WORD = "Lantern"
GLOSS = "A light kept for whoever comes late."
DATE = "2026-12-02"
CREDIT = "Photograph by Avery Example"
RAW = (PHOTO_SRC +
       "&w=2400&h=1600&fit=crop&crop=entropy,edges&q=90&fm=jpg")
ATTRIBUTION = {"photographer_name": "Avery Example", "photographer_url": "https://unsplash.com/@averyexample",
               "unsplash_url": "https://unsplash.com/photos/exampleid", "raw_crop_url": RAW}


@pytest.fixture(autouse=True)
def _switch_unset(monkeypatch):
    monkeypatch.delenv(H.ENV, raising=False)


def _photo() -> Image.Image:
    img = Image.new("RGB", (1200, 800), (30, 34, 40))
    ImageDraw.Draw(img).ellipse([480, 300, 720, 540], fill=(200, 80, 60))
    return img


def _draw(drawn=None, lettering="v2+caslon", photo=None):
    return VR._render_edition_look(photo or _photo(), word=WORD, gloss=GLOSS, date_iso=DATE, history=[], credit=CREDIT,
                                   lettering=lettering, **({} if drawn is None else {"drawn": drawn}))


def _pulse(drawn, medium="PHOTOGRAPHY", attribution=None):
    return SimpleNamespace(date=DATE, word=WORD, gloss=GLOSS, visual_medium=medium,
                           attribution=ATTRIBUTION if attribution is None else attribution,
                           _listen_inputs={"drawn": drawn})


def _drawn_night(**options) -> dict:
    drawn = {}
    assert _draw(drawn, **options) is not None
    return drawn


# What is drawn

def test_drawn_holds_the_plan_that_drew_and_what_it_drew() -> None:
    photo, drawn = _photo(), {}
    template = _draw(drawn, photo=photo)[0]
    assert drawn["plan"].template == template
    assert (drawn["photo"], drawn["word"], drawn["gloss"], drawn["date_iso"], drawn["credit"]) == (
        photo, WORD, GLOSS, DATE, CREDIT)


def test_drawn_is_optional_and_the_plates_are_the_same_with_it() -> None:
    assert _draw() == _draw({})


def test_a_director_plan_that_fails_to_draw_leaves_the_rotation_plan(monkeypatch) -> None:
    director = L.NightPlan("S1_WALL", "italic", "roman", False, "none", False, None, "standard", "v2+caslon")
    monkeypatch.setattr(VR, "_art_director_plan", lambda *a, **k: director)
    real, calls = L.render_edition_pair, []

    def refuse_the_first(*args, **kwargs):
        calls.append(kwargs["plan"])
        if len(calls) == 1:
            raise ValueError("the director's plan will not draw")
        return real(*args, **kwargs)

    monkeypatch.setattr(L, "render_edition_pair", refuse_the_first)
    drawn = {}
    VR._render_edition_look(_photo(), word=WORD, gloss=GLOSS, date_iso=DATE, history=[], credit=CREDIT,
                            director=True, lettering="v2+caslon", drawn=drawn)
    assert calls[0] == director and drawn["plan"] is calls[1] and drawn["plan"] != director


def test_nothing_is_kept_when_nothing_drew(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise ValueError("will not draw")

    monkeypatch.setattr(L, "render_edition_pair", refuse)
    drawn = {}
    assert _draw(drawn) is None and drawn == {}


# The half

def _joined(half: dict) -> dict:
    """The record that the join builds from this half and the public feed, for a night without music."""
    entry = feed_entry({**night(date=DATE), "word": WORD, "phrase": GLOSS})
    return {**handover._build(None, DATE, half, entry, True), "plates": night()["plates"]}


def _texts(value):
    for inner in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from _texts(inner)
    if isinstance(value, str):
        yield value


def test_the_half_holds_no_text_at_all() -> None:
    document = H.half_document(_pulse(_drawn_night()), "a" * 20)
    assert set(document) == {"kind", "date", "publication_id", "written_at", "half", "reason"}
    half = document["half"]
    line = set(half_of()["lines"]["word"])
    assert set(half) == set(half_of()) and set(half["lines"]["word"]) == line
    assert all(set(each) == line | {"words"} for each in half["lines"]["phrase"])
    known = re.compile(r"S1_[A-Z]+|left|right|center|[a-z]+(?:_i)?|#[0-9a-f]{6}|https://images[.]unsplash[.]com/[!-~]+")
    assert all(known.fullmatch(text) for text in _texts(half))
    kept = json.dumps(document)
    for text in (WORD, "kept", "whoever", "late.", "Avery", "averyexample", "exampleid"):
        assert text not in kept, text


def test_the_half_joins_with_the_feed_to_a_record() -> None:
    document = H.half_document(_pulse(_drawn_night()), "a" * 20)
    half = document["half"]
    assert (document["kind"], document["date"], document["publication_id"], document["reason"]) == (
        "listen_half", DATE, "a" * 20, None)
    assert handover.check_record(_joined(half)).word == WORD


@pytest.mark.parametrize("lettering", ["v2+caslon", "v2+instrument", "v2+caslon-roman", "v2+didone", "v2+roman"])
def test_every_font_system_gives_a_half_the_page_accepts(lettering) -> None:
    half = H.half_document(_pulse(_drawn_night(lettering=lettering)), "a" * 20)["half"]
    assert handover.check_record(_joined(half)).template == half["template"]


def test_the_word_colour_is_set_only_when_the_plate_coloured_the_word() -> None:
    def colours(colour_on):
        plan = L.NightPlan("S1_FRAME", "wide", "italic", colour_on, "word", False, None, "standard", "v2+caslon")
        drawn = {"plan": plan, "photo": _photo(), "word": WORD, "gloss": GLOSS, "date_iso": DATE, "credit": CREDIT}
        return H.half_document(_pulse(drawn), "a" * 20)["half"]["colours"]

    assert colours(True)["dark"]["word"] and colours(True)["light"]["word"]
    assert colours(False)["dark"]["word"] is None


def test_a_photograph_without_colour_has_no_word_colour() -> None:
    grey = Image.new("RGB", (1200, 800), (128, 128, 128))
    drawn = _drawn_night(photo=grey)
    assert H.half_document(_pulse(drawn), "a" * 20)["half"]["colours"]["light"]["word"] is None


@pytest.mark.parametrize("medium", ["IMAGEN_3", "BESPOKE_SVG", "DIGITAL_ARTWORK"])
def test_a_picture_that_is_not_a_photograph_has_no_half(medium) -> None:
    document = H.half_document(_pulse(_drawn_night(), medium=medium), "a" * 20)
    assert (document["half"], document["reason"]) == (None, "no_photograph")


def test_the_classic_look_has_no_half() -> None:
    document = H.half_document(_pulse({}), "a" * 20)
    assert (document["half"], document["reason"]) == (None, "no_template")


def test_a_pulse_that_kept_nothing_has_no_half() -> None:
    document = H.half_document(SimpleNamespace(date=DATE, word=WORD, gloss=GLOSS, visual_medium="PHOTOGRAPHY",
                                               attribution=ATTRIBUTION), "a" * 20)
    assert document["reason"] == "no_template"


def test_lettering_outside_the_page_fonts_has_no_half() -> None:
    plan = L.NightPlan("S1_PLATE", "wide", "italic", False, "none", False, None, "standard", "v1")
    drawn = {"plan": plan, "photo": _photo(), "word": WORD, "gloss": GLOSS, "date_iso": DATE, "credit": CREDIT}
    assert H.half_document(_pulse(drawn), "a" * 20)["reason"] == "unknown_font"


def test_five_phrase_lines_have_no_half() -> None:
    plan = L.NightPlan("S1_WALL", "italic", "roman", False, "none", False, None, "large", "v2+caslon")
    phrase = "A light kept for whoever comes late to the door of a house on a very long and quiet road"
    drawn = {"plan": plan, "photo": _photo(), "word": WORD, "gloss": phrase, "date_iso": DATE, "credit": CREDIT}
    assert H.half_document(_pulse(drawn), "a" * 20)["reason"] == "too_many_lines"


def _document_for(**changes) -> dict:
    drawn = _drawn_night()
    drawn.update(changes)
    return H.half_document(_pulse(drawn), "a" * 20)


def test_a_phrase_that_the_plate_drew_in_another_way_gives_no_half() -> None:
    document = _document_for(gloss="A light  kept for whoever comes late.")
    assert (document["half"], document["reason"]) == (None, "no_text")


def test_an_address_that_cannot_be_used_has_no_half() -> None:
    attribution = {**ATTRIBUTION, "raw_crop_url": "https://example.com/a?w=1"}
    assert H.half_document(_pulse(_drawn_night(), attribution=attribution), "a" * 20)["reason"] == "no_address"


def test_an_error_while_building_is_a_reason_not_a_failure(monkeypatch) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic")

    monkeypatch.setattr("src.zeitgeist.plate.page_colours.page_colours", fail)
    assert H.half_document(_pulse(_drawn_night()), "a" * 20)["reason"] == "failed"


def test_a_reason_is_read_only_from_the_half_s_own_stops(monkeypatch) -> None:
    class Foreign(Exception):
        reason = "text from another library"

    def fail(*args, **kwargs):
        raise Foreign()

    monkeypatch.setattr("src.zeitgeist.plate.page_colours.page_colours", fail)
    assert H.half_document(_pulse(_drawn_night()), "a" * 20)["reason"] == "failed"


def test_a_fault_outside_the_half_is_named_failed(monkeypatch) -> None:
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(H.own_group, "run_with_budget", fail)
    assert H.run_half(_Store(), _pulse(_drawn_night()), "a" * 20) == "listen_page=failed"


# Saving it

class _Store:
    def __init__(self, fail=False):
        self.records, self.fail = [], fail

    def save_run_record(self, run_id, document):
        if self.fail:
            raise RuntimeError("synthetic")
        self.records.append((run_id, document))


def test_one_private_record_is_saved_for_the_date(capsys) -> None:
    store = _Store()
    assert H.run_half(store, _pulse(_drawn_night()), "a" * 20) == "listen_page=ready"
    [(run_id, document)] = store.records
    assert run_id == "listen:" + DATE and document["half"]["template"] and document["publication_id"] == "a" * 20
    assert capsys.readouterr().out == ""


def test_a_night_without_a_half_saves_its_reason() -> None:
    store = _Store()
    assert H.run_half(store, _pulse({}), "a" * 20) == "listen_page=no_template"
    [(_, document)] = store.records
    assert (document["half"], document["reason"]) == (None, "no_template")


def test_a_save_that_began_before_the_limit_may_end_after_it() -> None:
    release, begun = threading.Event(), threading.Event()

    class Slow(_Store):
        def save_run_record(self, run_id, document):
            begun.set()
            release.wait(5)
            super().save_run_record(run_id, document)

    store = Slow()
    assert H.run_half(store, _pulse(_drawn_night()), "a" * 20, seconds=1.0) == "listen_page=timeout"
    assert begun.is_set() and store.records == []
    release.set()
    time.sleep(0.3)
    assert [run_id for run_id, _ in store.records] == ["listen:" + DATE]


def test_a_store_that_fails_is_named_and_raises_nothing() -> None:
    assert H.run_half(_Store(fail=True), _pulse(_drawn_night()), "a" * 20) == "listen_page=not_saved"


def test_a_stall_is_cut_at_the_budget_and_saves_nothing_later(monkeypatch) -> None:
    release = threading.Event()
    real = H.half_document

    def slow(*args, **kwargs):
        release.wait(5)
        return real(*args, **kwargs)

    monkeypatch.setattr(H, "half_document", slow)
    store, pulse = _Store(), _pulse(_drawn_night())
    started = time.monotonic()
    assert H.run_half(store, pulse, "a" * 20, seconds=0.2) == "listen_page=timeout"
    assert time.monotonic() - started < 3
    release.set()
    time.sleep(0.3)
    assert store.records == []


# The night

CLOCK = {"updated_at", "published_at", "written_at"}


def _without_clock(value):
    if isinstance(value, dict):
        return {k: _without_clock(v) for k, v in value.items() if k not in CLOCK}
    if isinstance(value, list):
        return [_without_clock(v) for v in value]
    return value


def _digest(path: Path) -> str:
    """The file's SHA-256; for the state and the feed, of the content without the clock readings."""
    if path.name in {"pulse_feed.json", "zeitgeist_state.json"}:
        return hashlib.sha256(json.dumps(_without_clock(json.loads(path.read_text())), sort_keys=True).encode()).hexdigest()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _night(root: Path, monkeypatch, on: bool, **changes):
    root.mkdir(parents=True)
    if on:
        monkeypatch.setenv(H.ENV, "1")
    else:
        monkeypatch.delenv(H.ENV, raising=False)
    store, _client, result = _edition(root, monkeypatch, _RecordingStore, switch="0", **changes)
    files = {str(p.relative_to(root)): _digest(p)
             for p in sorted(root.rglob("*"))
             if p.is_file() and p.suffix in {".webp", ".svg", ".json"} and ".publication-recovery" not in p.parts}
    return store, result, files, _untimed(store.load_pulse_state()["published_pulse"])


def test_the_switch_on_changes_nothing_of_the_edition(tmp_path, monkeypatch, capsys) -> None:
    off = _night(tmp_path / "off", monkeypatch, on=False)
    off_out = capsys.readouterr().out
    on = _night(tmp_path / "on", monkeypatch, on=True)
    on_out = capsys.readouterr().out
    assert on[1:] == off[1:]
    assert [r for r, _ in on[0].records if r.startswith("listen:")] == ["listen:2026-11-21"]
    assert [r for r, _ in off[0].records if r.startswith("listen:")] == []
    assert on_out.replace("listen_page=no_photograph\n", "") == off_out
    assert on_out.count("listen_page=") == 1 and "listen_page" not in off_out


@pytest.mark.parametrize("fault", ["raise", "stall"])
def test_a_fault_in_the_half_leaves_the_edition_as_it_was(tmp_path, monkeypatch, capsys, fault) -> None:
    off = _night(tmp_path / "off", monkeypatch, on=False)
    capsys.readouterr()
    release = threading.Event()

    def broken(*args, **kwargs):
        if fault == "raise":
            raise RuntimeError("synthetic")
        release.wait(5)

    monkeypatch.setattr(H, "half_document", broken)
    monkeypatch.setattr(H, "BUDGET_SECONDS", 0.2)
    on = _night(tmp_path / "on", monkeypatch, on=True)
    release.set()
    out = capsys.readouterr().out
    assert on[1:] == off[1:]
    assert [r for r, _ in on[0].records if r.startswith("listen:")] == []
    assert "listen_page=" in out
