"""The public files hold no keyword taken from a post, whatever night it is from. The private record keeps them. Invented names only."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.export_public_release import public_editorial_feed, public_editorial_state
from src.zeitgeist.public_schema import validate_editorial_entry

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ("cluster_keywords", "top_orbit_themes", "top_macro_themes")
TAKEN = ["loomandlantern", "loomandlantern workshop", "teapots"]


def entry(date, **more):
    return {"date": date, "word": "Ember", "gloss": "What still glows", "visual_medium": "PHOTOGRAPHY", **{name: list(TAKEN) for name in FIELDS}, **more}


def test_old_and_new_entries_leave_with_the_word_alone():
    stored = {"version": "2.0", "entries": [entry("2026-01-06"), entry("2026-01-05")]}
    public = public_editorial_feed(stored)
    assert [[night[name] for name in FIELDS] for night in public["entries"]] == [[["Ember"]] * 3] * 2
    assert "loomandlantern" not in json.dumps(public)
    for night in public["entries"]:
        validate_editorial_entry(night)


def test_what_is_stored_keeps_its_keywords():
    stored = {"version": "2.0", "entries": [entry("2026-01-05")]}
    public_editorial_feed(stored)
    assert stored["entries"][0]["cluster_keywords"] == TAKEN


def test_everything_else_in_an_entry_stays_as_it_is():
    stored = entry("2026-01-05", summary="A summary.", headline="A headline", mood_votes={"spot_on": 3})
    public = public_editorial_feed({"entries": [stored]})["entries"][0]
    assert {k: v for k, v in public.items() if k not in FIELDS} == {k: v for k, v in stored.items() if k not in FIELDS}


def test_an_entry_without_the_fields_gets_none():
    public = public_editorial_feed({"entries": [{"date": "2026-01-05", "word": "Ember"}]})["entries"][0]
    assert not set(FIELDS) & set(public)


def test_without_a_word_the_fields_are_empty_and_nothing_breaks():
    nameless = {"date": "2026-01-05", "cluster_keywords": list(TAKEN)}
    assert public_editorial_feed({"entries": [nameless]})["entries"][0]["cluster_keywords"] == []
    public = public_editorial_state({**nameless, "analysis": {"dominant_keywords": list(TAKEN)}})
    assert public["cluster_keywords"] == public["analysis"]["dominant_keywords"] == []


def test_todays_state_leaves_with_the_word_alone():
    stored = {**entry("2026-01-06"), "published_pulse": entry("2026-01-06"),
              "analysis": {"word_of_the_day": "EMBER", "dominant_keywords": "('loomandlantern', 'teapots')"}}
    public = public_editorial_state(stored)
    assert "loomandlantern" not in json.dumps(public) and "teapots" not in json.dumps(public)
    assert public["published_pulse"]["cluster_keywords"] == ["Ember"]


def test_the_files_in_this_repository_are_what_the_door_lets_through():
    for name, door in (("pulse_feed", public_editorial_feed), ("zeitgeist_state", public_editorial_state)):
        held = json.loads((ROOT / f"data/{name}.json").read_text(encoding="utf-8"))
        assert door(held) == held
