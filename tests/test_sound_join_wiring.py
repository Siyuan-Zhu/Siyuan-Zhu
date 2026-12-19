"""The night hands its result to the public step: the real step, the real join and real files, fakes for everything outside.

The public branch is a folder here (tests/public_folder.py); the step on real git is in test_public_state.py and test_sound_reliability.py.
"""
from __future__ import annotations

import json

import pytest

from scripts import choose_music as cm
from src.sound import handover, withdrawn
from src.state_store import InMemoryStateStore
from src.zeitgeist import run_record
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH
from tests import listen_records
import tests.test_choose_music as chooser_tests
from tests.test_choose_music import DAY, ENDINGS, deps_for, live, page_note, reason, record, seed
from tests.listen_records import feed_entry, half_of
from tests.public_folder import on_folder
from tests.test_listen_handover import DARK, LIGHT, PUBLICATION, bind_plates, webp

PIECE_FILES = sorted([SOUNDTRACK_PATH, RECORDING_PATH])
PAGE_FILES = sorted([f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"])
PAGE = f"data/listen/{DAY}.json"
NIGHT_FILES = PAGE_FILES + PIECE_FILES
GONE = "Gone Maker"


def listening_root(tmp_path, store, saved=True):
    """A checkout with the edition's plates and feed, and the edition's saved half in the store unless it is left out."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/daily_pulse_light.webp").write_bytes(LIGHT)
    (tmp_path / "assets/daily_pulse_dark.webp").write_bytes(DARK)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/pulse_feed.json").write_text(
        json.dumps({"entries": [feed_entry(listen_records.night("S1_PLATE", DAY))]}), encoding="utf-8")
    bind_plates(tmp_path, date=DAY)
    if not saved:
        return tmp_path
    run_record.write_run_record(store, f"listen:{DAY}", {
        "kind": "listen_half", "date": DAY, "publication_id": PUBLICATION, "half": half_of(), "reason": None,
        "written_at": "2026-12-19T12:00:00+00:00"})
    return tmp_path


def edition_out(tmp_path, monkeypatch, saved=True, listen="1"):
    """A store with the night's edition and a folder with its plates, the listening switch on."""
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", listen)
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    return store, listening_root(tmp_path, store, saved=saved)


def start(store, root, *, day=DAY, script=None, factory=None, jam=None, answers=None, before=None):
    """One start of the night. Returns its line, the model calls it made and the paths of each push."""
    made, good_factory = deps_for(script, jam=jam)
    with pytest.MonkeyPatch.context() as patch:
        public, pushes = on_folder(patch, store, root, answers, before)
        line = cm.run_night(day, store, factory or good_factory, public=public)
    return line, len(made.raw_client.prompts), pushes


def later_start(store, root, **kwargs):
    """A start for a day whose edition is not out: it chooses nothing, and the public step is all that it does."""
    line, calls, pushes = start(store, root, day="2026-12-20", **kwargs)
    assert reason(line) in ("no_new_edition", "source_withdrawn") and calls == 0
    return pushes


def shown(root, page=PAGE):
    return json.loads((root / page).read_text(encoding="utf-8"))


def files_of(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def piece_maker(root):
    path = root / SOUNDTRACK_PATH
    return json.loads(path.read_text(encoding="utf-8"))["maker"] if path.exists() else None


def put_piece(root, maker=GONE):
    """The night's two record files, as an earlier start left them or a person put them there."""
    edition = cm.Edition("Lantern", "A light kept for whoever comes late.", [])
    for path, content in zip((SOUNDTRACK_PATH, RECORDING_PATH), cm.build_files(DAY, edition, live("1000001", title="Quiet Harbour Nine", maker=maker))):
        (root / path).write_text(json.dumps(content), encoding="utf-8")


def page_with_music(store, root, maker=GONE):
    """The night's current page with a piece by this maker, and the piece's two files."""
    put_piece(root, maker)
    assert sorted(handover.join(DAY, store, root)) == PAGE_FILES and shown(root)["piece"]


def nothing_fits():
    return [chooser_tests.reply(chooser_tests.reading()), chooser_tests.reply({"titles": [1]}),
            chooser_tests.reply({"pick": None, "why": "no"})]


# What a night makes public


def test_a_night_with_a_piece_makes_its_page_and_its_two_record_files_public_in_one_push(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    line, calls, pushes = start(store, root)
    assert reason(line) == "chosen" and calls == 3 and pushes == [NIGHT_FILES]
    assert shown(root)["piece"] == record(store)["piece"] and page_note(store) == "music_public=main_clean silenced=0 added=1 unclear=0"


def test_with_no_saved_half_the_piece_goes_out_alone_and_the_note_says_why_there_is_no_page(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch, saved=False)
    line, _, pushes = start(store, root)
    assert reason(line) == "chosen" and pushes == [PIECE_FILES] and page_note(store).endswith(" page=no_half")


def test_with_the_listening_switch_off_a_piece_goes_out_and_no_page(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch, listen="0")
    line, _, pushes = start(store, root)
    assert reason(line) == "chosen" and pushes == [PIECE_FILES] and not (root / "data/listen").exists()


def test_neither_switch_is_on_by_default_and_nothing_is_reached(monkeypatch):
    monkeypatch.delenv(cm.SWITCH, raising=False)
    monkeypatch.delenv("ZEITGEIST_LISTEN_PAGE", raising=False)
    monkeypatch.setattr(cm, "make_right", lambda *a, **k: pytest.fail("reached"))
    assert cm.main([]) == 0


def test_a_start_that_notes_its_step_late_never_brings_back_a_night_that_another_start_has_paid_for(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    other = []
    line, calls, _ = start(store, root, factory=chooser_tests.failing_model_files(),
                           before=lambda paths: other or other.append(0) or other.append(start(store, root)[:2]))
    assert reason(line) == "model_files" and calls == 0 and (reason(other[1][0]), other[1][1]) == ("chosen", 3)
    assert record(store)["reason"] == "chosen" and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]
    line, calls, _ = start(store, root)
    assert reason(line) == "already_tried" and calls == 0


def test_the_note_is_a_record_of_its_own_that_no_count_of_nights_reads(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    note = store.load_run_record(cm.page_note_id(DAY))
    assert note["date"] == DAY and note["written_at"] and "public" not in record(store)
    assert [night["run_id"] for night in store.load_run_records(kind=cm.KIND, limit=50)] == [cm.run_id(DAY)]


# A page that is there but is not the one for the edition as it is now is asked for like a page that is not there.

NEW_PUBLICATION = "fedcba9876543210fedc"


def new_edition(store, root, what):
    """The edition has gone out again: under a new publication id, or with new plates under the same one."""
    publication_id = PUBLICATION
    if what == "publication":
        publication_id = NEW_PUBLICATION
        entry = {**feed_entry(listen_records.night("S1_PLATE", DAY)), "publication_id": publication_id}
        (root / "data/pulse_feed.json").write_text(json.dumps({"entries": [entry]}), encoding="utf-8")
        saved = store.load_run_record(f"listen:{DAY}")
        store.save_run_record(f"listen:{DAY}", {**saved, "publication_id": publication_id})
    (root / "assets/daily_pulse_light.webp").write_bytes(webp("#336699"))
    bind_plates(root, date=DAY, publication_id=publication_id)


@pytest.mark.parametrize("what", ["publication", "plates"])
def test_a_page_of_the_edition_before_is_written_anew_after_a_night_without_music(what, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, factory=chooser_tests.failing_model_files())
    old = shown(root)
    new_edition(store, root, what)
    line, _, pushes = start(store, root, script=nothing_fits())
    assert reason(line) == "none_fits" and len(pushes) == 1 and set(pushes[0]) <= set(PAGE_FILES)
    now = shown(root)
    assert now["plates"] != old["plates"] and now["publication_id"] == (NEW_PUBLICATION if what == "publication" else PUBLICATION)


@pytest.mark.parametrize("what", ["publication", "plates"])
def test_a_start_that_finds_the_night_done_and_the_edition_out_again_writes_the_page_anew_with_its_music(what, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    old = shown(root)
    new_edition(store, root, what)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and len(pushes) == 1 and set(pushes[0]) <= set(PAGE_FILES)
    assert shown(root)["plates"] != old["plates"] and shown(root)["piece"] == old["piece"]


@pytest.mark.parametrize("broken", PAGE_FILES)
def test_a_page_with_a_file_missing_or_spoilt_is_made_whole_again(broken, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    whole = files_of(root)
    (root / broken).write_bytes(b"{") if broken == PAGE else (root / broken).unlink()
    line, _, pushes = start(store, root)
    assert pushes == [[broken]] and files_of(root) == whole


def test_a_night_that_is_public_as_its_result_says_is_neither_pushed_nor_noted_again(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, script=nothing_fits())
    note = store.load_run_record(cm.page_note_id(DAY))
    line, _, pushes = start(store, root)
    assert reason(line) == "already_tried" and pushes == [] and store.load_run_record(cm.page_note_id(DAY)) == note


# A start that finds the night's result stored puts right what an earlier start left out. It pays for nothing.


def test_a_piece_whose_push_was_lost_goes_out_with_its_page_at_the_next_start_and_is_not_paid_for_again(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    before = files_of(root)
    line, calls, pushes = start(store, root, answers=[False] * 9)
    assert reason(line) == "publish_failed" and calls == 3 and files_of(root) == before
    assert store.load_run_record(cm.page_note_id(DAY))["tell_owner"] is True
    paid = record(store)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [NIGHT_FILES]
    assert shown(root)["piece"] == paid["piece"] and record(store) == paid


def test_a_page_that_was_made_without_the_piece_gets_it_at_the_next_start(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, answers=[False] * 9)
    paid = record(store)
    store.save_run_record(cm.run_id(DAY), {**paid, "reason": "started"})  # as a start reads it that runs beside the paying one
    assert later_start(store, root) and shown(root)["piece"] is None
    store.save_run_record(cm.run_id(DAY), paid)
    assert later_start(store, root) == [sorted([PAGE, *PIECE_FILES])] and shown(root)["piece"] == paid["piece"]


def test_after_a_start_that_died_the_next_start_makes_the_page_without_music_and_pays_nothing(tmp_path, monkeypatch):
    class Died(BaseException):
        pass

    store, root = edition_out(tmp_path, monkeypatch)
    made, factory = deps_for([Died()])
    with pytest.raises(BaseException):
        cm.decide(cm.Run(DAY, store), factory)
    paid = record(store)
    assert paid["reason"] == "started"
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [PAGE_FILES]
    assert shown(root)["piece"] is None and record(store) == paid


def test_a_piece_that_a_person_put_there_for_tonight_s_word_wins_over_the_stored_result(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    put_piece(root)
    assert later_start(store, root) == [[PAGE]] and shown(root)["piece"]["maker"] == piece_maker(root) == GONE


# A take-down wins over every page: one that is there, one that is being made, and one that cannot be built anew.

TRACK_PAGE = "https://www.jamendo.com/track/1000001"
TAKE_DOWNS = {
    "maker": ("withdrawn:2026-12-01", {"kind": "music_withdrawn", "names": "maker", "track": None, "maker": GONE}),
    "track": ("withdrawn:2026-12-01", {"kind": "music_withdrawn", "names": "track", "track": TRACK_PAGE, "maker": "Someone Else"}),
    "all of jamendo": ("withdrawn:all-jamendo", {"kind": "all_jamendo_withdrawn"}),
    "the night": (f"withdrawn:{DAY}", {"kind": "music_withdrawn", "date": DAY, "track": None, "maker": None}),
}


def take_down(store, what):
    run_id, kept = TAKE_DOWNS[what]
    store.save_run_record(run_id, kept)


def withdraw_maker(store, night, maker):
    store.save_run_record(f"withdrawn:{night}", {"kind": "music_withdrawn", "date": night, "names": "maker", "track": None, "maker": maker})


@pytest.mark.parametrize("listen", ["1", "0"])
@pytest.mark.parametrize("half", ["stored", "gone"])
@pytest.mark.parametrize("what", list(TAKE_DOWNS))
def test_a_page_with_a_piece_that_was_taken_down_goes_silent_at_any_start(what, half, listen, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch, listen=listen)
    page_with_music(store, root)
    if half == "gone":
        store.delete_run_record(f"listen:{DAY}")
    before = shown(root)
    take_down(store, what)
    assert later_start(store, root) == [sorted([PAGE, *PIECE_FILES])]
    assert shown(root) == {**before, "piece": None, "recording": None} and piece_maker(root) is None
    assert later_start(store, root) == []


def test_a_night_whose_page_was_taken_down_loses_the_page_and_the_record_files_of_its_date_and_no_other_night_is_silenced(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    page_of_an_old_night(root, GONE)
    store.save_run_record(f"withdrawn:{DAY}", {"kind": "page_withdrawn", "date": DAY, "track": TRACK_PAGE, "maker": GONE})
    line, calls, pushes = start(store, root)
    assert reason(line) == "withdrawn" and calls == 0 and pushes == [sorted(NIGHT_FILES)] and not (root / PAGE).exists()
    assert shown(root, OLD_FILES[1])["piece"]["maker"] == GONE and piece_maker(root) is None
    assert start(store, root)[2] == []


@pytest.mark.parametrize("what", ["the night", "all of jamendo"])
def test_the_newest_night_gets_its_page_and_its_piece_back_after_the_take_down_was_undone(what, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    assert reason(start(store, root)[0]) == "chosen" and shown(root)["piece"]
    before, (key, kept) = files_of(root), TAKE_DOWNS[what]
    withdrawn.take_down(store, key, kept)
    later_start(store, root)
    assert shown(root)["piece"] is None and piece_maker(root) is None
    assert withdrawn.undo(store, key, by="the owner")
    assert later_start(store, root) == [sorted([PAGE, *PIECE_FILES])] and files_of(root) == before


@pytest.mark.parametrize("what,ending", [("maker", "none_passed_checks"), ("track", "none_passed_checks"),
                                         ("all of jamendo", "source_withdrawn"), ("the night", "withdrawn")])
def test_a_take_down_that_comes_during_the_calls_stops_the_piece_and_the_paid_night_keeps_its_holds(what, ending, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    made, factory = deps_for()
    answer = made.raw_client.generate_content

    def generate_content(**kwargs):
        reply = answer(**kwargs)
        if not made.raw_client.script:
            run_id, kept = TAKE_DOWNS[what]
            store.save_run_record(run_id, {**kept, "maker": "A Maker"} if what == "maker" else kept)
            for number in range(1, 7) if what == "track" else ():
                store.save_run_record(f"withdrawn:2026-11-0{number}", {**kept, "track": f"https://www.jamendo.com/track/{number}"})
        return reply

    made.raw_client.generate_content = generate_content
    line, _, pushes = start(store, root, factory=factory)
    assert reason(line) == ending and pushes == [PAGE_FILES] and shown(root)["piece"] is None and piece_maker(root) is None
    assert record(store)["reason"] == ending and record(store)["held_usd"] == ["0.03", "0.03", "0.03"] and "piece" not in record(store)
    line, calls, pushes = start(store, root)
    assert calls == 0 and pushes == [] and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_take_downs_that_cannot_be_read_before_the_piece_goes_out_keep_it_back_until_they_can(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_of_an_old_night(root)
    before = files_of(root)
    made, factory = deps_for()
    read = store.load_run_records

    def load_run_records(**kwargs):
        if kwargs.get("kind") is None and not made.raw_client.script:
            raise RuntimeError("private text")
        return read(**kwargs)

    store.load_run_records = load_run_records
    line, _, pushes = start(store, root, factory=factory)
    assert reason(line) == "publish_failed" and pushes == [] and files_of(root) == before
    assert "take_downs_unread" in page_note(store) and "private text" not in json.dumps([record(store), page_note(store)])
    store.load_run_records = read
    line, calls, pushes = start(store, root)
    assert calls == 0 and pushes == [NIGHT_FILES] and shown(root)["piece"]["maker"] == "A Maker"


@pytest.mark.parametrize("kept,offered", [("A Maker", "A  Maker"), ("A Maker", "A" + chr(160) + "Maker"), ("A  maker ", "A Maker")])
def test_the_spaces_in_a_makers_name_never_hide_it_from_a_take_down(kept, offered, tmp_path, monkeypatch):
    class Spaced(chooser_tests.FakeJamendo):
        def live_track(self, track_id):
            return {**super().live_track(track_id), "maker": offered}

    store, root = edition_out(tmp_path, monkeypatch)
    withdraw_maker(store, "2026-12-01", kept)
    line, _, pushes = start(store, root, jam=Spaced())
    assert reason(line) == "none_passed_checks" and pushes == [PAGE_FILES] and shown(root)["piece"] is None


@pytest.mark.parametrize("when", ["while the piece goes out", "while its push is refused"])
def test_a_take_down_that_comes_while_the_piece_goes_out_is_answered_before_the_start_ends(when, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    line, calls, pushes = start(store, root, before=lambda paths: withdraw_maker(store, DAY, "A Maker"),
                                answers=None if when == "while the piece goes out" else [False, True, True])
    # After a refused push the list is read again, so then the music never goes out at all.
    assert reason(line) == "chosen" and pushes == [NIGHT_FILES, sorted([PAGE, *PIECE_FILES]) if when == "while the piece goes out" else PAGE_FILES]
    assert shown(root)["piece"] is None and piece_maker(root) is None


# A track whose maker or title cannot stand in the public files is refused before it is a candidate, not after the pick.


@pytest.mark.parametrize("changes", [
    {"maker": ""}, {"maker": "M" * 121}, {"maker": "info@maker.example"}, {"maker": "Maker /Users/someone"},
    {"title": "Quiet info@maker.example"}, {"seconds": 90.5}, {"stream_url": "https://prod-1.storage.jamendo.com/?trackid=1&format=mp32&from=" + "a" * 600},
], ids=["no maker", "long maker", "address as maker", "path in the maker", "address in the title", "half seconds", "long stream address"])
def test_a_track_that_the_public_files_would_refuse_is_never_a_candidate(changes, tmp_path, monkeypatch):
    class Odd(chooser_tests.FakeJamendo):
        def live_track(self, track_id):
            return {**super().live_track(track_id), **changes}

    store, root = edition_out(tmp_path, monkeypatch)
    if "title" in changes:
        monkeypatch.setattr(cm.checks, "title_key", lambda title: "one title")
    line, calls, pushes = start(store, root, jam=Odd())
    assert reason(line) == "none_passed_checks" and calls == 2 and pushes == [PAGE_FILES]
    assert record(store)["refusals"][0]["why"] == "not_public" and shown(root)["piece"] is None


def test_a_maker_with_a_handle_in_the_name_is_still_offered(tmp_path, monkeypatch):
    class Handle(chooser_tests.FakeJamendo):
        def live_track(self, track_id):
            return {**super().live_track(track_id), "maker": "Jane Doe (@janedoe)"}

    store, root = edition_out(tmp_path, monkeypatch)
    line, calls, pushes = start(store, root, jam=Handle())
    assert reason(line) == "chosen" and shown(root)["piece"]["maker"] == "Jane Doe (@janedoe)"


# The whole table: every ending, with each page that can be there before it, with the listening switch on and off.

PAGES = ("no page", "current page", "old page", "page with a taken-down piece", "current page without its record files")
# Each ending and the calls that it pays for.
CALLS = {
    "chosen": 3, "publish_failed": 3, "stale_edition": 3, "none_fits": 3, "ledger_not_clean": 3, "no_title_fits": 2, "none_passed_checks": 2,
    "jamendo_unreachable": 2, "nothing_unsaid": 1, "quote_not_found": 1, "reply_cut": 1, "reply_unreadable": 1, "call_failed": 1,
    "spend_refused": 1, "call_limit": 0, "month_limit": 0, "record_unreadable": 0, "archive_missing": 0, "catalogue_missing": 0,
    "catalogue_stale": 0, "model_files": 0, "error": 0, "timeout": 0, "withdrawn": 0, "source_withdrawn": 0, "take_downs_missing": 0,
    "take_down_without_a_name": 0,
    "no_new_edition": 0, "already_tried": 0,
}


def test_the_table_names_every_ending():
    assert set(CALLS) == set(ENDINGS)


@pytest.mark.parametrize("switch", ["on", "off"])
@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("name", list(CALLS))
def test_what_every_ending_makes_public_and_pays(name, page, switch, tmp_path, monkeypatch):
    real_seed, real_deps = chooser_tests.seed, chooser_tests.deps_for
    models = []

    def counted_deps(*args, **kwargs):
        made, factory = real_deps(*args, **kwargs)
        models.append(made.raw_client)
        return made, factory

    monkeypatch.setattr(chooser_tests, "seed", lambda store, *a, **k: real_seed(store, *a, **{"word": "Lantern", **k}))
    monkeypatch.setattr(chooser_tests, "deps_for", counted_deps)
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1" if switch == "on" else "0")
    store = InMemoryStateStore()
    withdrawn.first_count(store)
    root = listening_root(tmp_path, store)
    if page != "no page":
        page_with_music(store, root)
    if page == "old page":
        new_edition(store, root, "publication")
    if page == "page with a taken-down piece":
        take_down(store, "maker")
    if page == PAGES[4]:
        for path in PIECE_FILES:
            (root / path).unlink()
    before = files_of(root)
    make, ok = ENDINGS[name]
    public, pushes = on_folder(monkeypatch, store, root, None if ok else [False] * 99)
    line = make(store, public)
    after = files_of(root)

    # Where the music that was there stays and the page is the edition's, the refused push was never needed.
    needed = name != "publish_failed" or pushes
    assert reason(line) == (name if needed else "chosen") and f" calls={CALLS[name]} " in line
    assert needed or page in PAGES[1:3]
    first_start = 3 if name == "already_tried" else 0
    assert sum(len(model.prompts) for model in models) == first_start + CALLS[name]
    if record(store) is not None:
        assert len(record(store)["held_usd"]) == first_start + CALLS[name]
    if name in ("publish_failed", "take_downs_missing"):
        assert after == before
        return
    if name == "take_down_without_a_name":  # a take-down that can be read is answered, and nothing else is written
        assert (after == before) is (page != PAGES[3]) and piece_maker(root) == (None if page in (PAGES[0], *PAGES[3:]) else GONE)
        return
    # The music that was there stays unless a take-down names it; else the piece of the stored result; else none.
    named = page == PAGES[3] or name in ("withdrawn", "source_withdrawn")
    maker = GONE if page != "no page" and not named else "A Maker" if name in ("chosen", "already_tried") else None
    # Without a result of tonight nothing is written into the record files, not even from the page.
    assert piece_maker(root) == (None if page == PAGES[4] and record(store) is None else maker)
    if switch == "on":
        assert (shown(root)["piece"] or {}).get("maker") == maker
        assert shown(root)["publication_id"] == (NEW_PUBLICATION if page == "old page" else PUBLICATION)
    elif page == "no page":
        assert not (root / PAGE).exists()
    else:
        assert shown(root) == {**json.loads(before[PAGE]), **({"piece": None, "recording": None} if named else {})}
    assert {path for path in {*before, *after} if before.get(path) != after.get(path)} <= set(NIGHT_FILES)
    assert len(pushes) <= 2 and (not pushes or page != "current page" or named)
    del pushes[:]
    assert public().trouble == set() and pushes == []


# A take-down is answered at the end of every start, for every night that has a page, however its own run ended.

OLD_DAY = "2026-12-18"
OLD_FILES = sorted([f"data/listen/{OLD_DAY}.json", f"data/listen/{OLD_DAY}.webp", f"data/listen/{OLD_DAY}-dark.webp"])
OTHER = "Other Maker"


def page_of_an_old_night(root, maker=OTHER):
    """The page of the night before, with a piece by this maker."""
    piece = {**listen_records.night()["piece"], "maker": maker, "date": OLD_DAY, "url": "https://www.jamendo.com/track/1000002"}
    record = {**listen_records.night(), "date": OLD_DAY, "piece": piece}
    (root / "data/listen").mkdir(parents=True, exist_ok=True)
    for path, content in zip(OLD_FILES, (DARK, json.dumps(record).encode(), LIGHT)):
        (root / path).write_bytes(content)


def test_one_push_silences_the_pages_of_two_nights_that_have_a_take_down_each(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    page_of_an_old_night(root)
    withdraw_maker(store, "2026-12-01", GONE)
    withdraw_maker(store, "2026-12-02", OTHER)
    assert later_start(store, root) == [sorted([OLD_FILES[1], PAGE, *PIECE_FILES])]
    assert shown(root)["piece"] is None and shown(root, OLD_FILES[1])["piece"] is None


def test_a_page_whose_piece_no_take_down_names_is_not_touched(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    page_of_an_old_night(root)
    withdraw_maker(store, "2026-12-02", OTHER)
    assert later_start(store, root) == [[OLD_FILES[1]]] and shown(root)["piece"]["maker"] == GONE


def test_a_take_down_whose_push_is_refused_is_tried_again_reported_to_the_owner_and_answered_by_the_next_start(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    withdraw_maker(store, "2026-12-01", GONE)
    before = files_of(root)
    assert len(later_start(store, root, answers=[False] * 9)) == 3 and files_of(root) == before
    note = store.load_run_record(cm.page_note_id("2026-12-20"))
    assert "trouble:push_failed" in note["public"] and note["tell_owner"] is True
    assert later_start(store, root) and shown(root)["piece"] is None


def test_the_record_files_of_a_taken_down_piece_go_alone_when_the_page_is_silent_already(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    take_down(store, "maker")
    later_start(store, root)
    put_piece(root)
    assert later_start(store, root) == [PIECE_FILES] and piece_maker(root) is None
