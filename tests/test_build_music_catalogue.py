"""The weekly catalogue build, with fake Jamendo, embedding and store."""
import datetime
import json
import sys

import numpy as np
import pytest

from scripts import build_music_catalogue as build
from src.sound import catalogue, jamendo
from tests.test_sound_catalogue import MemoryStore, fake_embed, track

DAY = datetime.date(2026, 12, 18)


class FakeJamendo:
    def __init__(self, pages):
        self.pages = pages
        self.asked = []

    def list_page(self, year, offset):
        self.asked.append((year, offset))
        page = self.pages.get((year, offset), [])
        return page, len(page) >= 2


def pages():
    return {
        (2020, 0): [track("Harbour Lights", id="1"), track("Forest Walk", id="2")],
        (2020, 200): [track("Winter Engine", id="3")],
        (2021, 0): [track("Harbour Lights", id="2"), track("Lantern Forest", id="4")],
        (2021, 200): [],
    }


def test_collect_reads_each_year_until_a_page_says_no_more():
    fake = FakeJamendo(pages())
    tracks = build.collect(fake, [2020, 2021])
    assert [t["id"] for t in tracks] == ["1", "2", "3", "2", "4"]
    assert fake.asked == [(2020, 0), (2020, 200), (2021, 0), (2021, 200)]


def test_collect_stops_a_year_that_never_ends():
    endless = type("E", (), {"list_page": lambda self, year, offset: ([track(id=str(offset))], True)})()
    assert len(build.collect(endless, [2020])) == build.MAX_PAGES


def test_run_stores_a_catalogue_that_loads_back():
    store = MemoryStore()
    summary = build.run(FakeJamendo(pages()), fake_embed, store, [2020, 2021], DAY, model="small-model", revision="r1")
    loaded = catalogue.load(store, today=DAY, model="small-model", revision="r1")
    assert summary == {"tracks": 5, "titles": len(loaded.rows)} and len(loaded.rows) == 4


def test_run_keeps_the_old_set_when_nothing_was_listed():
    store = MemoryStore()
    with pytest.raises(jamendo.JamendoError):
        build.run(FakeJamendo({}), fake_embed, store, [2020], DAY, model="m", revision="r")
    assert store.puts == []


def test_the_script_imports_without_the_embedding_package():
    assert "fastembed" not in sys.modules


def test_without_a_client_id_the_script_stops_and_says_which_variable(monkeypatch, capsys):
    monkeypatch.delenv("JAMENDO_CLIENT_ID", raising=False)
    assert build.main([]) == 2
    assert "JAMENDO_CLIENT_ID" in capsys.readouterr().err
