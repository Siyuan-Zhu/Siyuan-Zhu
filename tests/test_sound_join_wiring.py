"""The chooser hands its result to the listening page's join: real files, real join, fakes for everything outside."""
from __future__ import annotations

import json

import pytest

from scripts import choose_music as cm
from src.sound import handover
from src.state_store import InMemoryStateStore
from src.zeitgeist import run_record
from tests import listen_records
import tests.test_choose_music as chooser_tests
from tests.test_choose_music import DAY, ENDINGS, Pushed, deps_for, live, page_note, reason, record, seed
from tests.listen_records import feed_entry, half_of
from tests.test_listen_handover import DARK, LIGHT, PUBLICATION, bind_plates, webp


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


def test_the_chooser_s_two_files_pass_the_real_join(tmp_path):
    store = InMemoryStateStore()
    root = listening_root(tmp_path, store)
    edition = cm.Edition("Lantern", "A light kept for whoever comes late.", [])
    piece, recording = cm.build_files(DAY, edition, live("1000001", title="Quiet Harbour Nine"))
    cm._write(root, cm.PIECE_PATH, piece)
    cm._write(root, cm.RECORDING_PATH, recording)
    assert handover.join(DAY, store, root) == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp",
                                               f"data/listen/{DAY}-dark.webp"]


def test_a_night_with_a_piece_pushes_what_the_join_wrote_with_its_own_two_files(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    root = listening_root(tmp_path, store)
    made, factory = deps_for()
    push = Pushed()
    line = cm.run_night(DAY, store, factory, root=root, push=push, join=cm.join_for(store, root))
    assert reason(line) == "chosen"
    assert [paths for paths, _ in push.calls] == [[cm.PIECE_PATH, cm.RECORDING_PATH], [
        f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]]
    assert page_note(store) == "3 files"


def test_with_no_saved_half_the_join_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    root = listening_root(tmp_path, store, saved=False)
    made, factory = deps_for()
    push = Pushed()
    cm.run_night(DAY, store, factory, root=root, push=push, join=cm.join_for(store, root))
    assert push.calls[0][0] == [cm.PIECE_PATH, cm.RECORDING_PATH] and page_note(store) == "no_half"


def test_neither_switch_is_on_by_default_and_the_join_is_not_reached(monkeypatch):
    monkeypatch.delenv(cm.SWITCH, raising=False)
    monkeypatch.delenv("ZEITGEIST_LISTEN_PAGE", raising=False)
    monkeypatch.setattr(handover, "join", lambda *a, **k: (_ for _ in ()).throw(AssertionError("joined")))
    assert cm.main([]) == 0

# Every ending of the night, with the real join and the real files: what is written, what is pushed, what is stored.

PIECE_FILES = [cm.PIECE_PATH, cm.RECORDING_PATH]
NOT_ASKED = {"no_new_edition", "publish_failed"}
PAGE_FILES = [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]


def night_with_real_join(name, tmp_path, monkeypatch, record_before=None):
    """The ending, run against a checkout with the saved half and the plates and the real join. record_before: None for a
    night with no page yet, "music" for a current page with music, "no_piece_file" for the same with its piece files gone."""
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    real_seed = chooser_tests.seed
    monkeypatch.setattr(chooser_tests, "seed", lambda store, *a, **k: real_seed(store, *a, **{"word": "Lantern", **k}))
    store = InMemoryStateStore()
    root = listening_root(tmp_path, store)
    before = None
    if record_before:
        edition = cm.Edition("Lantern", "A light kept for whoever comes late.", [])
        piece, recording = cm.build_files(DAY, edition, live("1000001", title="Quiet Harbour Nine"))
        cm._write(root, cm.PIECE_PATH, piece)
        cm._write(root, cm.RECORDING_PATH, recording)
        assert handover.join(DAY, store, root) == PAGE_FILES
        before = (root / PAGE_FILES[0]).read_bytes()
        if record_before == "no_piece_file":
            (root / cm.PIECE_PATH).unlink()
            (root / cm.RECORDING_PATH).unlink()
    make, wanted, push_ok = ENDINGS[name]
    push = Pushed(ok=push_ok)
    line = make(root, store, cm.join_for(store, root), push)
    page = root / PAGE_FILES[0]
    return line, store, push, before, (page.read_bytes() if page.exists() else None)


@pytest.mark.parametrize("name", list(ENDINGS))
def test_each_ending_gives_the_night_its_page_without_music_or_leaves_it(name, tmp_path, monkeypatch):
    line, store, push, before, after = night_with_real_join(name, tmp_path, monkeypatch)
    assert reason(line) == name
    pushes = [paths for paths, _ in push.calls]
    if name == "chosen":
        assert json.loads(after)["piece"]["title"] and pushes == [[cm.PIECE_PATH, cm.RECORDING_PATH], PAGE_FILES]
        assert page_note(store) == "3 files"
    elif name == "already_tried":
        assert json.loads(after)["piece"]["title"] and pushes == [PAGE_FILES]
    elif name in NOT_ASKED:
        assert after is None and pushes == ([[cm.PIECE_PATH, cm.RECORDING_PATH]] if name == "publish_failed" else [])
    else:
        assert json.loads(after)["piece"] is None and pushes == [PAGE_FILES]
        assert page_note(store) == "3 files"
        assert record(store) is None or record(store)["reason"] == name


@pytest.mark.parametrize("state", ["music", "no_piece_file"])
@pytest.mark.parametrize("name", [n for n in ENDINGS if n != "chosen"])
def test_no_ending_but_a_piece_makes_a_current_page_worse(name, state, tmp_path, monkeypatch):
    line, store, push, before, after = night_with_real_join(name, tmp_path, monkeypatch, state)
    if name in ("withdrawn", "source_withdrawn"):
        # the page's push, with the record files of the piece that the take-down names, or one of their own after it
        pushed = [rest for rest in ([p for p in paths if p not in PIECE_FILES] for paths, _ in push.calls) if rest]
        assert json.loads(after)["piece"] is None and pushed == [PAGE_FILES]
        return
    assert reason(line) == name and after == before
    assert [paths for paths, _ in push.calls if paths == PAGE_FILES] == []
    assert json.loads(after)["piece"]["title"] == "Quiet Harbour Nine"


# Starts one after another, with the real join: what a later start finds and does.

def edition_out(tmp_path, monkeypatch, saved=True):
    """A store with the night's edition and a checkout with its plates, the listening switch on."""
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")
    store = InMemoryStateStore()
    seed(store, word="Lantern")
    return store, listening_root(tmp_path, store, saved=saved)


def start(store, root, *, script=None, factory=None, jam=None, push=None, join=None):
    """One start of the night. Returns its line, the model calls it made and its pushes."""
    made, good_factory = deps_for(script, jam=jam)
    push = push or Pushed()
    line = cm.run_night(DAY, store, factory or good_factory, root=root, push=push, join=join or cm.join_for(store, root))
    return line, len(made.raw_client.prompts), [paths for paths, _ in push.calls]


def test_a_start_that_notes_its_page_late_never_brings_back_a_night_that_another_start_has_paid_for(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    paid = []

    def slow_join(day):
        line, calls, _ = start(store, root)
        paid.append((reason(line), calls))
        return cm.join_for(store, root)(day)

    line, calls, _ = start(store, root, factory=chooser_tests.failing_model_files(), join=slow_join)
    assert reason(line) == "model_files" and calls == 0 and paid == [("chosen", 3)]
    assert record(store)["reason"] == "chosen" and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]
    line, calls, _ = start(store, root)
    assert reason(line) == "already_tried" and calls == 0


def test_the_page_s_note_is_a_record_of_its_own_that_no_count_of_nights_reads(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    note = store.load_run_record(cm.page_note_id(DAY))
    assert page_note(store) == "3 files" and note["date"] == DAY and note["written_at"] and "join" not in record(store)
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


def shown(root):
    return json.loads((root / PAGE_FILES[0]).read_text(encoding="utf-8"))


def nothing_fits():
    return [chooser_tests.reply(chooser_tests.reading()), chooser_tests.reply({"titles": [1]}),
            chooser_tests.reply({"pick": None, "why": "no"})]


@pytest.mark.parametrize("what", ["publication", "plates"])
def test_a_page_of_the_edition_before_is_written_anew_after_a_night_without_music(what, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, factory=chooser_tests.failing_model_files())
    old = shown(root)
    new_edition(store, root, what)
    line, _, pushes = start(store, root, script=nothing_fits())
    assert reason(line) == "none_fits" and pushes == [PAGE_FILES]
    now = shown(root)
    assert now["plates"] != old["plates"] and now["publication_id"] == (NEW_PUBLICATION if what == "publication" else PUBLICATION)


@pytest.mark.parametrize("broken", range(3))
def test_a_page_with_a_file_missing_or_spoilt_is_written_anew(broken, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, factory=chooser_tests.failing_model_files())
    whole = [(root / name).read_bytes() for name in PAGE_FILES]
    (root / PAGE_FILES[broken]).write_bytes(b"{") if broken == 0 else (root / PAGE_FILES[broken]).unlink()
    line, _, pushes = start(store, root, script=nothing_fits())
    assert pushes == [PAGE_FILES] and [(root / name).read_bytes() for name in PAGE_FILES] == whole


def test_a_current_page_is_neither_written_nor_pushed_nor_noted_again(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, factory=chooser_tests.failing_model_files())
    note = store.load_run_record(cm.page_note_id(DAY))
    line, _, pushes = start(store, root, script=nothing_fits())
    assert reason(line) == "none_fits" and pushes == [] and store.load_run_record(cm.page_note_id(DAY)) == note


def test_with_the_listening_switch_off_a_piece_writes_and_pushes_no_page_though_the_half_is_stored(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    monkeypatch.delenv("ZEITGEIST_LISTEN_PAGE")
    line, _, pushes = start(store, root)
    assert reason(line) == "chosen" and pushes == [[cm.PIECE_PATH, cm.RECORDING_PATH]]
    assert not (root / "data/listen").exists() and page_note(store) is None


# A start that finds the night's record asks for the page that an earlier start left out. It pays for nothing.


class SecondFails(Pushed):
    """The piece goes out and the page does not."""

    def __call__(self, root, paths, message):
        super().__call__(root, paths, message)
        return len(self.calls) == 1


def fresh_checkout(root, *lost):
    """What a later job sees: the files that were never pushed are not there."""
    for name in lost:
        (root / name).unlink()


def test_after_a_page_push_that_failed_the_next_start_makes_the_page_with_its_music_and_pays_nothing(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, push=SecondFails())
    paid = record(store)
    fresh_checkout(root, *PAGE_FILES)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [PAGE_FILES]
    assert shown(root)["piece"]["url"] == json.loads((root / cm.PIECE_PATH).read_text())["url"] and record(store) == paid


def test_after_a_piece_push_that_failed_the_next_start_makes_the_page_without_music_and_pays_nothing(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, push=Pushed(ok=False))
    paid = record(store)
    fresh_checkout(root, cm.PIECE_PATH, cm.RECORDING_PATH)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [PAGE_FILES]
    assert shown(root)["piece"] is None and record(store) == paid


def test_after_a_start_that_died_the_next_start_makes_the_page_without_music_and_pays_nothing(tmp_path, monkeypatch):
    class Died(BaseException):
        pass

    store, root = edition_out(tmp_path, monkeypatch)
    made, factory = deps_for([Died()])
    run = cm.Run(DAY, store)
    with pytest.raises(BaseException):
        cm.decide(run, factory)
    assert record(store)["reason"] == "started"
    paid = record(store)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [PAGE_FILES]
    assert shown(root)["piece"] is None and record(store) == paid


@pytest.mark.parametrize("what", ["publication", "plates"])
def test_a_start_that_finds_the_night_done_and_the_edition_out_again_writes_the_page_anew_with_its_music(what, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    old = shown(root)
    new_edition(store, root, what)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [PAGE_FILES]
    assert shown(root)["plates"] != old["plates"] and shown(root)["piece"] == old["piece"]


# A take-down wins over every page: one that is there, one that is being made, and one that cannot be built anew.

GONE = "Gone Maker"
TRACK_PAGE = "https://www.jamendo.com/track/1000001"
TAKE_DOWNS = {
    "maker": ("withdrawn:2026-12-01", {"kind": "music_withdrawn", "track": None, "maker": GONE}),
    "track": ("withdrawn:2026-12-01", {"kind": "page_withdrawn", "track": TRACK_PAGE, "maker": "Someone Else"}),
    "all of jamendo": (cm.JAMENDO_WITHDRAWN, {"kind": "all_jamendo_withdrawn"}),
    "the night": (f"withdrawn:{DAY}", {"kind": "music_withdrawn", "track": None, "maker": None}),
}


def take_down(store, what):
    run_id, kept = TAKE_DOWNS[what]
    store.save_run_record(run_id, kept)


def page_with_music(store, root, maker=GONE):
    """The night's current page with a piece by this maker, and the piece's two files."""
    edition = cm.Edition("Lantern", "A light kept for whoever comes late.", [])
    piece, recording = cm.build_files(DAY, edition, live("1000001", title="Quiet Harbour Nine", maker=maker))
    cm._write(root, cm.PIECE_PATH, piece)
    cm._write(root, cm.RECORDING_PATH, recording)
    assert handover.join(DAY, store, root) == PAGE_FILES and shown(root)["piece"]


@pytest.mark.parametrize("piece_files", ["there", "gone"])
@pytest.mark.parametrize("what", list(TAKE_DOWNS))
@pytest.mark.parametrize("ending", ["none_fits", "model_files", "already_tried"])
def test_a_current_page_with_a_piece_that_was_taken_down_goes_silent_after_any_start(ending, what, piece_files, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    if piece_files == "gone":
        fresh_checkout(root, cm.PIECE_PATH, cm.RECORDING_PATH)
    if ending == "already_tried":
        run_record.write_run_record(store, cm.run_id(DAY), {"kind": "soundtrack", "date": DAY, "reason": "chosen", "held_usd": ["0.03"]})
    take_down(store, what)
    line, calls, pushes = start(store, root, script=nothing_fits(),
                                factory=chooser_tests.failing_model_files() if ending == "model_files" else None)
    if piece_files == "there":  # the record files of the piece go too, in the page's push or in one of their own
        assert any(set(PIECE_FILES) <= set(paths) for paths in pushes)
        pushes = [rest for rest in ([p for p in paths if p not in PIECE_FILES] for paths in pushes) if rest]
    assert pushes == [PAGE_FILES] and shown(root)["piece"] is None and shown(root)["recording"] is None


@pytest.mark.parametrize("what", list(TAKE_DOWNS))
def test_a_page_whose_edition_cannot_be_built_anew_still_loses_a_piece_that_was_taken_down(what, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    before = shown(root)
    store.delete_run_record(f"listen:{DAY}")
    take_down(store, what)
    assert handover.join(DAY, store, root) == PAGE_FILES
    assert shown(root) == {**before, "piece": None, "recording": None}
    assert handover.has_current_page(DAY, store, root)


def test_a_take_down_of_the_whole_page_is_not_answered_with_a_new_page(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    store.save_run_record(f"withdrawn:{DAY}", {"kind": "page_withdrawn", "track": None, "maker": None})
    line, calls, pushes = start(store, root)
    assert reason(line) == "withdrawn" and pushes == [] and not (root / "data/listen").exists()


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
    assert reason(line) == ending and pushes == [PAGE_FILES] and shown(root)["piece"] is None
    assert not (root / cm.PIECE_PATH).exists()
    assert record(store)["reason"] == ending and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]
    line, calls, pushes = start(store, root)
    assert calls == 0 and pushes == [] and record(store)["held_usd"] == ["0.03", "0.03", "0.03"]


def test_take_downs_that_cannot_be_read_again_before_publishing_stop_the_piece(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    made, factory = deps_for()
    read = store.load_run_records

    def load_run_records(*, kind=None, limit=50):
        if kind == "music_withdrawn" and not made.raw_client.script:
            raise RuntimeError("private text")
        return read(kind=kind, limit=limit)

    store.load_run_records = load_run_records
    line, _, pushes = start(store, root, factory=factory)
    assert reason(line) == "error" and pushes == [PAGE_FILES] and shown(root)["piece"] is None
    assert record(store)["held_usd"] == ["0.03", "0.03", "0.03"] and "private text" not in json.dumps(record(store))


@pytest.mark.parametrize("kept,offered", [("A Maker", "A  Maker"), ("A Maker", "A" + chr(160) + "Maker"), ("A  maker ", "A Maker")])
def test_the_spaces_in_a_makers_name_never_hide_it_from_a_take_down(kept, offered, tmp_path, monkeypatch):
    class Spaced(chooser_tests.FakeJamendo):
        def live_track(self, track_id):
            return {**super().live_track(track_id), "maker": offered}

    store, root = edition_out(tmp_path, monkeypatch)
    store.save_run_record("withdrawn:2026-12-01", {"kind": "music_withdrawn", "track": None, "maker": kept})
    line, _, pushes = start(store, root, jam=Spaced())
    assert reason(line) == "none_passed_checks" and pushes == [PAGE_FILES] and shown(root)["piece"] is None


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

NOTHING, SILENT, KEPT, NEW = "nothing", "a page without music", "a page with the piece that was there", "a page with tonight's piece"
# Not asked for a page, but a take-down that is in the store is answered at the end of every start: the piece is taken out of the
# page that is there and nothing else is written.
SWEPT = "the page that was there, without the piece that was taken down"
PAGES = ("no page", "current page", "old page", "page with a taken-down piece")
WITHOUT_A_PIECE = (SILENT, NOTHING, KEPT, SILENT)
# Each ending: what it makes of each of the four pages with the switch on, and the calls it pays for.
TABLE = {
    "chosen": ((NEW, NEW, NEW, NEW), 3),
    "publish_failed": ((NOTHING, NOTHING, NOTHING, SWEPT), 3),
    "no_new_edition": ((NOTHING, NOTHING, NOTHING, SWEPT), 0),
    "already_tried": ((NEW, NOTHING, NEW, NEW), 0),
    "withdrawn": ((SILENT, SILENT, SILENT, SILENT), 0),
    "source_withdrawn": ((SILENT, SILENT, SILENT, SILENT), 0),
    "stale_edition": (WITHOUT_A_PIECE, 3),
    "none_fits": (WITHOUT_A_PIECE, 3),
    "ledger_not_clean": (WITHOUT_A_PIECE, 3),
    "no_title_fits": (WITHOUT_A_PIECE, 2),
    "none_passed_checks": (WITHOUT_A_PIECE, 2),
    "jamendo_unreachable": (WITHOUT_A_PIECE, 2),
    "nothing_unsaid": (WITHOUT_A_PIECE, 1),
    "quote_not_found": (WITHOUT_A_PIECE, 1),
    "reply_cut": (WITHOUT_A_PIECE, 1),
    "reply_unreadable": (WITHOUT_A_PIECE, 1),
    "call_failed": (WITHOUT_A_PIECE, 1),
    "spend_refused": (WITHOUT_A_PIECE, 1),
    "call_limit": (WITHOUT_A_PIECE, 0),
    "month_limit": (WITHOUT_A_PIECE, 0),
    "record_unreadable": (WITHOUT_A_PIECE, 0),
    "archive_missing": (WITHOUT_A_PIECE, 0),
    "catalogue_missing": (WITHOUT_A_PIECE, 0),
    "catalogue_stale": (WITHOUT_A_PIECE, 0),
    "model_files": (WITHOUT_A_PIECE, 0),
    "error": (WITHOUT_A_PIECE, 0),
    "timeout": (WITHOUT_A_PIECE, 0),
}


def files_of(root):
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def test_the_table_names_every_ending():
    assert set(TABLE) == set(ENDINGS)


@pytest.mark.parametrize("switch", ["on", "off"])
@pytest.mark.parametrize("page", PAGES)
@pytest.mark.parametrize("name", list(TABLE))
def test_what_every_ending_writes_pushes_and_pays(name, page, switch, tmp_path, monkeypatch):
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
    root = listening_root(tmp_path, store)
    if page != "no page":
        page_with_music(store, root)
    if page == "old page":
        new_edition(store, root, "publication")
    if page == "page with a taken-down piece":
        take_down(store, "maker")
    before = files_of(root)
    make, _, push_ok = ENDINGS[name]
    push = Pushed(ok=push_ok)
    line = make(root, store, cm.join_for(store, root), push)
    outcomes, calls = TABLE[name]
    outcome = outcomes[PAGES.index(page)] if switch == "on" else NOTHING

    after = files_of(root)
    pushes = [paths for paths, _ in push.calls]
    music = [[cm.PIECE_PATH, cm.RECORDING_PATH]] if name in ("chosen", "publish_failed") else []
    # The piece in the record files that the page held is named by the take-down of the night, of all of Jamendo, or of its maker:
    # its two files go at the end of the start, with the page's push or in a push of their own.
    named = (switch == "on" and name not in ("chosen", "publish_failed", "already_tried") and page != "no page"
             and (page == "page with a taken-down piece" or name in ("withdrawn", "source_withdrawn")))
    if named:
        assert any(set(PIECE_FILES) <= set(paths) for paths in pushes) and not any((root / p).exists() for p in PIECE_FILES)
        pushes = [rest for rest in ([p for p in paths if p not in PIECE_FILES] for paths in pushes) if rest]
    swept_twice = outcome == SWEPT and not push_ok  # a push that fails is tried once more
    assert reason(line) == name and pushes == music + ([] if outcome == NOTHING else [PAGE_FILES] * (2 if swept_twice else 1))
    may_change = set(PAGE_FILES if outcome != NOTHING else ()) | (
        {cm.PIECE_PATH, cm.RECORDING_PATH} if music or name == "already_tried" or named else set())
    assert {path for path in {*before, *after} if before.get(path) != after.get(path)} <= may_change
    if outcome != NOTHING:
        assert handover.has_current_page(DAY, store, root)
        piece = shown(root)["piece"]
        assert (piece and piece["maker"]) == {SILENT: None, SWEPT: None, KEPT: GONE, NEW: "A Maker"}[outcome]
        assert page_note(store) == ({SWEPT: "silence_push_failed" if swept_twice else None}).get(outcome, "3 files")
    else:
        assert page_note(store) is None

    first_start = 3 if name == "already_tried" else 0
    assert f" calls={calls} " in line
    assert sum(len(model.prompts) for model in models) == first_start + calls
    if record(store) is not None:
        assert len(record(store)["held_usd"]) == first_start + calls


# A take-down that is in the store wins at the end of every start, for every night that has a page: the one that came while
# this start was pushing, and the one whose own run never changed a file (the shared queue keeps one waiting run and drops others).

OLD_DAY = "2026-12-18"
OLD_FILES = [f"data/listen/{OLD_DAY}.json", f"data/listen/{OLD_DAY}.webp", f"data/listen/{OLD_DAY}-dark.webp"]
OTHER = "Other Maker"


def page_of_an_old_night(root, maker=OTHER):
    """The page of the night before, with a piece by this maker, beside the page of the night."""
    from src.zeitgeist.soundtrack import load_json
    record = load_json((root / PAGE_FILES[0]).read_bytes())
    record = {**record, "date": OLD_DAY, "piece": {**record["piece"], "maker": maker, "date": OLD_DAY}}
    plates = [(root / name).read_bytes() for name in PAGE_FILES[1:]]
    handover._write(root, OLD_DAY, handover.public_record(record), plates)


def start_for(day, store, root, push=None, factory=None):
    made, good_factory = deps_for()
    push = push or Pushed()
    line = cm.run_night(day, store, factory or good_factory, root=root, push=push, join=cm.join_for(store, root))
    return line, [paths for paths, _ in push.calls]


def withdraw_maker(store, night, maker):
    store.save_run_record(f"withdrawn:{night}", {"kind": "music_withdrawn", "date": night, "track": None, "maker": maker})


def test_a_take_down_that_comes_while_the_page_is_pushed_is_seen_before_the_start_ends(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)

    class Race(Pushed):
        def __call__(self, root, paths, message):
            made = super().__call__(root, paths, message)
            if paths == PAGE_FILES and len(self.calls) == 2:
                withdraw_maker(store, DAY, "A Maker")
            return made

    line, calls, pushes = start(store, root, push=Race())
    assert reason(line) == "chosen"
    assert pushes == [[cm.PIECE_PATH, cm.RECORDING_PATH], PAGE_FILES, PAGE_FILES + [cm.PIECE_PATH, cm.RECORDING_PATH]]
    assert shown(root)["piece"] is None and not (root / cm.PIECE_PATH).exists() and not (root / cm.RECORDING_PATH).exists()


def test_a_take_down_that_comes_while_the_piece_is_pushed_is_seen_before_the_start_ends(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)

    class Race(Pushed):
        def __call__(self, root, paths, message):
            if paths != PAGE_FILES:
                withdraw_maker(store, DAY, "A Maker")
            return super().__call__(root, paths, message)

    line, calls, pushes = start(store, root, push=Race())
    assert shown(root)["piece"] is None and pushes[-1] == [cm.PIECE_PATH, cm.RECORDING_PATH]
    assert not (root / cm.PIECE_PATH).exists() and not (root / cm.RECORDING_PATH).exists()


@pytest.mark.parametrize("ending", ["no_new_edition", "already_tried"])
def test_a_take_down_whose_own_run_was_dropped_is_answered_by_the_next_start_for_an_old_night(ending, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    withdraw_maker(store, "2026-12-01", GONE)
    day = DAY if ending == "already_tried" else "2026-12-20"
    if ending == "already_tried":
        run_record.write_run_record(store, cm.run_id(DAY), {"kind": "soundtrack", "date": DAY, "reason": "chosen", "held_usd": ["0.03"]})
    line, pushes = start_for(day, store, root)
    assert reason(line) == ending and shown(root)["piece"] is None and shown(root)["recording"] is None
    assert any(set(PAGE_FILES) <= set(paths) for paths in pushes) and any(set(PIECE_FILES) <= set(paths) for paths in pushes)


def test_one_start_silences_the_pages_of_two_nights_that_have_a_take_down_each(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    page_of_an_old_night(root)
    withdraw_maker(store, "2026-12-01", GONE)
    withdraw_maker(store, "2026-12-02", OTHER)
    line, pushes = start_for("2026-12-20", store, root)
    assert reason(line) == "no_new_edition" and pushes == [OLD_FILES, PAGE_FILES + PIECE_FILES]  # oldest night first
    old = json.loads((root / OLD_FILES[0]).read_text(encoding="utf-8"))
    assert old["piece"] is None and old["recording"] is None and shown(root)["piece"] is None


def test_a_page_whose_piece_no_take_down_names_is_not_touched_by_the_end_of_a_start(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    page_of_an_old_night(root)
    withdraw_maker(store, "2026-12-02", OTHER)
    before = files_of(root)
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [OLD_FILES] and shown(root)["piece"]["maker"] == GONE
    assert {path for path, raw in files_of(root).items() if before.get(path) != raw} == {OLD_FILES[0]}


def test_a_push_of_a_silenced_page_that_fails_is_tried_once_more_and_then_reported(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    withdraw_maker(store, "2026-12-01", GONE)
    line, pushes = start_for("2026-12-20", store, root, push=Pushed(ok=False))
    assert reason(line) == "no_new_edition" and pushes == [PAGE_FILES + PIECE_FILES] * 2
    note = store.load_run_record(cm.page_note_id(DAY))
    assert note["join"] == "silence_push_failed" and note["date"] == DAY and note["tell_owner"] is True


def test_with_the_listening_switch_off_the_end_of_a_start_silences_nothing(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    withdraw_maker(store, "2026-12-01", GONE)
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "0")
    before = files_of(root)
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [] and files_of(root) == before and store.load_run_record(cm.page_note_id(DAY)) is None


def test_take_downs_that_cannot_be_read_at_the_end_of_a_start_leave_every_page_as_it_is(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    withdraw_maker(store, "2026-12-01", GONE)
    read = store.load_run_records
    calls = []

    def load_run_records(*, kind=None, limit=50):
        if kind == "music_withdrawn" and calls:
            raise RuntimeError("down")
        calls.append(kind)
        return read(kind=kind, limit=limit)

    before = files_of(root)
    store.load_run_records = load_run_records
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [] and files_of(root) == before


# A night whose whole page was taken down: the sweep takes the piece out of what is still there and writes nothing else.


def test_the_sweep_takes_the_piece_out_of_a_page_that_was_taken_down_and_changes_nothing_else_of_it(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    before = shown(root)
    store.save_run_record(f"withdrawn:{DAY}", {"kind": "page_withdrawn", "date": DAY, "track": None, "maker": None})
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [PAGE_FILES + PIECE_FILES] and shown(root) == {**before, "piece": None, "recording": None}


@pytest.mark.parametrize("day", [DAY, "2026-12-20"])
def test_the_sweep_never_writes_a_page_back_for_a_night_whose_page_was_taken_away(day, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    for name in PAGE_FILES:
        (root / name).unlink()
    store.save_run_record(f"withdrawn:{DAY}", {"kind": "page_withdrawn", "date": DAY, "track": None, "maker": None})
    line, pushes = start_for(day, store, root)
    assert pushes == [PIECE_FILES] and not any((root / "data/listen").iterdir())  # only the piece's record files go


# Music that was paid for is shown: a silent page is not a current page while the stored choice is "chosen" and its piece is there.


def test_a_silent_page_that_is_older_than_the_night_s_paid_piece_is_made_again_with_the_piece_by_the_next_start(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root, factory=chooser_tests.failing_model_files())
    assert shown(root)["piece"] is None
    silent = {name: (root / name).read_bytes() for name in PAGE_FILES}
    line, calls, pushes = start(store, root, push=SecondFails())
    assert reason(line) == "chosen" and calls == 3 and shown(root)["piece"]
    fresh_checkout(root, *PAGE_FILES)
    for name, raw in silent.items():
        (root / name).write_bytes(raw)
    assert not handover.has_current_page(DAY, store, root)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and calls == 0 and pushes == [PAGE_FILES]
    assert shown(root)["piece"]["maker"] == "A Maker"
    line, calls, pushes = start(store, root)
    assert pushes == []


def test_a_silent_page_stays_current_when_the_piece_of_the_day_was_taken_down(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    start(store, root)
    withdraw_maker(store, DAY, "A Maker")
    start(store, root)
    assert shown(root)["piece"] is None and handover.has_current_page(DAY, store, root)
    line, calls, pushes = start(store, root)
    assert reason(line) == "already_tried" and pushes == []


# The two record files of a piece that a take-down names go with the page, in the same push; those of a piece that none names stay.

@pytest.mark.parametrize("kind", ["maker", "track", "all of jamendo", "the night"])
def test_the_push_that_silences_a_page_also_takes_away_the_two_record_files_of_a_piece_that_a_take_down_names(kind, tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    take_down(store, kind)
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [PAGE_FILES + PIECE_FILES]
    assert shown(root)["piece"] is None and not any((root / path).exists() for path in PIECE_FILES)


def test_the_record_files_of_a_piece_that_a_take_down_names_go_alone_when_the_page_is_already_silent(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    take_down(store, "maker")
    start_for("2026-12-20", store, root)
    assert shown(root)["piece"] is None
    edition = cm.Edition("Lantern", "A light kept for whoever comes late.", [])
    piece, recording = cm.build_files(DAY, edition, chooser_tests.live("1000001", title="Quiet Harbour Nine", maker=GONE))
    cm._write(root, cm.PIECE_PATH, piece)
    cm._write(root, cm.RECORDING_PATH, recording)
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [PIECE_FILES] and not any((root / path).exists() for path in PIECE_FILES)


def test_the_record_files_of_a_piece_that_no_take_down_names_stay_and_so_do_those_of_a_missing_file(tmp_path, monkeypatch):
    store, root = edition_out(tmp_path, monkeypatch)
    page_with_music(store, root)
    withdraw_maker(store, "2026-12-02", OTHER)
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [] and all((root / path).exists() for path in PIECE_FILES)
    for path in PIECE_FILES:
        (root / path).unlink()
    take_down(store, "maker")
    line, pushes = start_for("2026-12-20", store, root)
    assert pushes == [PAGE_FILES] and shown(root)["piece"] is None
