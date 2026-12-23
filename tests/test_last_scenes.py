"""The Director hears which scenes the last seven nights asked for. Synthetic data only."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from src.state_store import JsonFileStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import last_scenes as rule
from src.zeitgeist import run_record
from src.zeitgeist.adk_pipeline import DirectorCommission, commission_daily_zeitgeist
from tests.test_returning_live import NIGHT, _edition, _fixed
from tests.test_run_record_wiring import CASES, SLATE, _call, _Client, _hydrogen
from tests.test_understanding_pipeline import HISTORY, _clusters, _reply, _run_photo_recovery

SWITCH = "ZEITGEIST_LAST_SCENES"
SCENES = ["A ferry rail at noon", "Wet slate steps under a gate"]
TOLD = (
    "These scenes were asked for on the last nights, newest first:\n"
    '- "A ferry rail at noon"\n'
    '- "Wet slate steps under a gate"\n'
    "For visual_anchor, unsplash_queries and imagen_commission_prompt find another place, another source of light "
    "and another thing, unless tonight's word can't be shown without one of them.\n"
)
KEYS = "Return JSON with keys: "


def _night(day, scene, at="09:00", **over):
    return {"kind": "daily_run", "date": day, "written_at": f"{day}T{at}:00+00:00", "visual_anchor": scene, **over}


def _store(*records):
    return SimpleNamespace(load_run_records=lambda **_: list(records))


# The request

@pytest.mark.parametrize("name", sorted(CASES))
def test_the_scenes_stand_right_before_the_keys_and_nothing_else_moves(name):
    prompt = _call(pipeline._build_director_prompt, name)
    told = rule.tell(prompt, SCENES)
    before, keys, after = told.partition(TOLD)
    assert keys == TOLD and after.startswith(KEYS)
    assert before + after == prompt


def test_without_scenes_the_request_is_todays():
    prompt = _call(pipeline._build_director_prompt, "packet")
    assert rule.tell(prompt, []) == prompt


def test_a_post_that_repeats_the_line_of_keys_does_not_move_the_scenes():
    prompt = "Top Candidate Clusters:\n" + KEYS + "a post\n" + KEYS + "word"
    assert rule.tell(prompt, SCENES) == "Top Candidate Clusters:\n" + KEYS + "a post\n" + TOLD + KEYS + "word"


def test_a_request_without_the_line_of_keys_stays_as_it_is():
    assert rule.tell("Another request", SCENES) == "Another request"


@pytest.mark.parametrize("name", sorted(CASES))
def test_an_archived_request_gives_its_scenes_back(name):
    prompt = _call(pipeline._build_director_prompt, name)
    odd = ['a "quoted" lamp', "a caf\u00e9 window \\ rail"]
    assert rule.told(rule.tell(prompt, odd)) == odd
    assert rule.told(prompt) == []
    assert rule.told(rule.tell(prompt, odd).split(rule.ASK)[0]) == []  # a request cut short names none


# The earlier nights

def test_the_last_seven_nights_are_read_newest_first():
    store = _store(_night("2026-11-20", "one"), _night("2026-11-18", "two"), _night("2026-11-14", "three"),
                   _night("2026-11-13", "too old"))
    assert rule.read(store, NIGHT) == ["one", "two", "three"]


def test_tonights_own_earlier_run_is_left_out():
    assert rule.read(_store(_night(NIGHT, "tonight"), _night("2026-11-20", "one")), NIGHT) == ["one"]


def test_only_the_last_run_of_a_night_counts():
    store = _store(_night("2026-11-20", "second run", "10:00"), _night("2026-11-20", "first run"))
    assert rule.read(store, NIGHT) == ["second run"]


@pytest.mark.parametrize("odd", [
    {"kind": "daily_run", "date": "2026-11-20"}, _night("2026-11-20", None), _night("2026-11-20", "  "),
    _night("2026-11-20", ["a list"]), _night(["2026-11-20"], "a date in a list"), None,
])
def test_a_record_without_a_scene_is_left_out_and_the_others_are_read(odd):
    assert rule.read(_store(odd, _night("2026-11-19", "one")), NIGHT) == ["one"]


def test_a_scene_is_one_short_line():
    [scene] = rule.read(_store(_night("2026-11-20", "a  rail\nat noon " + "x" * 400)), NIGHT)
    assert scene.startswith("a rail at noon x") and len(scene) == rule.MAX_CHARS


def test_only_the_editions_own_records_are_read_and_all_of_them():
    asked = []
    rule.read(SimpleNamespace(load_run_records=lambda **kept: asked.append(kept) or []), NIGHT)
    assert asked == [{"kind": "daily_run", "limit": run_record.PRUNE_LOAD_LIMIT}]


def test_a_failed_read_tells_nothing_and_the_line_names_the_error():
    def broken(**_):
        raise ConnectionError("synthetic private text")

    scenes, line = rule.tonight(SimpleNamespace(load_run_records=broken), NIGHT)
    assert scenes == [] and line == "last_scenes=failed error_class=ConnectionError"


def test_a_stalled_read_is_given_up():
    released = threading.Event()
    store = SimpleNamespace(load_run_records=lambda **_: released.wait(30) and [_night("2026-11-20", "too late")])
    try:
        scenes, line = rule.tonight(store, NIGHT, seconds=0.2)
    finally:
        released.set()
    assert scenes == [] and line == "last_scenes=failed error_class=TimeoutError"


def test_the_public_line_holds_a_number_and_no_scene():
    scenes, line = rule.tonight(_store(_night("2026-11-20", "A ferry rail")), NIGHT)
    assert scenes == ["A ferry rail"] and line == "last_scenes told=1"


# Every way the Director is asked

def _asked(replies, scenes, **kept):
    client = _Client(replies)
    commission_daily_zeitgeist(_clusters(), HISTORY, genai_client=client, run_models=_hydrogen(), evidence_packet=True,
                               now_utc="2026-11-21T12:00:00Z", scenes=scenes, **kept)
    return client.prompts


def test_every_attempt_hears_the_scenes_once_the_list_of_words_and_the_older_request_included():
    prompts = _asked(["not json", "not json", _reply()], SCENES)
    assert [prompt.count(TOLD) for prompt in prompts] == [1, 1, 1]
    assert prompts[0].endswith(pipeline._SLATE_LINE) and "most compelling" in prompts[2]


def test_the_notice_request_hears_them_too(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_NOTICE", "1")
    [prompt] = _asked([_reply(candidate_words=SLATE)], SCENES)
    assert prompt.count(TOLD) == 1 and "says_beyond" in prompt


def test_the_owners_own_word_keeps_its_place_after_the_scenes():
    owner = {"enabled": True, "override_word": "Selvedge"}
    [prompt] = _asked([_reply()], SCENES, owner_override=owner)
    assert prompt.index(TOLD) < prompt.index("OWNER EDITORIAL CONSTRAINTS")


# A whole night

PAST = [_night("2026-11-20", SCENES[0]), _night("2026-11-19", SCENES[1])]


@pytest.mark.parametrize("value", [None, "0", "true"])
def test_with_the_switch_off_nothing_is_read_and_the_night_is_todays(tmp_path, monkeypatch, capsys, value):
    monkeypatch.delenv(SWITCH, raising=False)
    bare = _edition(tmp_path / "bare", monkeypatch, capsys, live=None)
    off = _edition(tmp_path / "off", monkeypatch, capsys, live=None, history=PAST, env={SWITCH: value} if value else None)
    assert off.spy["reads"] == 0
    assert (off.prompt, off.edition, off.out) == (bare.prompt, bare.edition, bare.out)
    assert _fixed(off.record) == _fixed(bare.record)


def test_with_the_switch_on_the_edition_tells_them_and_prints_only_a_number(tmp_path, monkeypatch, capsys):
    night = _edition(tmp_path, monkeypatch, capsys, live=None, history=PAST, env={SWITCH: "1"})
    assert TOLD in night.prompt
    assert "last_scenes told=2" in night.out and SCENES[0] not in night.out
    assert night.record["switches"][SWITCH] == "1"


def test_the_record_keeps_tonights_scene_for_the_next_nights(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(SWITCH, raising=False)
    night = _edition(tmp_path, monkeypatch, capsys, live=None)
    assert night.record["visual_anchor"] == "Woven linen edge in raking light"
    assert rule.read(_store(night.record), "2026-11-22") == ["Woven linen edge in raking light"]
    assert "visual_anchor" not in night.edition


def test_after_a_second_wish_the_record_keeps_the_published_scene(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")

    def recover(commission, *, render, revise, history, photo_required):
        revised = DirectorCommission(word="Warp", gloss="threads held taut", commissioned_thesis="Synthetic.",
                                     visual_anchor="A warp beam in rain", selected_cluster_id=commission.selected_cluster_id)
        return revised, render(revised), {"recovered": True}

    staged = _run_photo_recovery(tmp_path, monkeypatch, recover=recover)
    store = JsonFileStateStore(repo_root=tmp_path / "records")
    pipeline._write_pending_run_record(store, staged)
    assert store.load_run_records()[0]["visual_anchor"] == "A warp beam in rain"


def test_a_second_wish_after_a_failed_photograph_hears_them_too(tmp_path, monkeypatch):
    monkeypatch.setenv(SWITCH, "1")
    monkeypatch.setattr(rule, "tonight", lambda store, date_iso: (SCENES, "last_scenes told=2"))
    asked = []

    def recover(commission, *, render, revise, history, photo_required):
        first = pipeline.commission_daily_zeitgeist

        def spy(clusters, **kept):
            asked.append(kept.get("scenes"))
            return DirectorCommission(word="Warp", gloss="threads held taut", commissioned_thesis="Synthetic.",
                                      selected_cluster_id=commission.selected_cluster_id)

        monkeypatch.setattr(pipeline, "commission_daily_zeitgeist", spy)
        revised = revise(commission, change_word=False)
        monkeypatch.setattr(pipeline, "commission_daily_zeitgeist", first)
        return revised, render(revised), {"recovered": True}

    _run_photo_recovery(tmp_path, monkeypatch, recover=recover)
    assert asked == [SCENES]
