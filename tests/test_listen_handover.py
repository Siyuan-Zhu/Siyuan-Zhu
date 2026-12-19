"""The join of the listening page: the recording file, the half, the checks and the public files."""
import hashlib
import io
import json
import os
import re
import struct
import subprocess
import sys

from PIL import Image

import pytest

from scripts import write_listen_record
from src.sound import handover
from src.sound.edition import read_night
from src.zeitgeist import listen_handover
from src.zeitgeist.plate import edition_lines
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH, public_json, read_recording, validate_recording
from tests import listen_records
from tests.listen_records import feed_entry, half_of

RECORDING = {
    "schema_version": 1, "date": "2030-02-03", "url": "https://www.jamendo.com/track/1000001",
    "stream_url": "https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32", "seconds": 223,
    "loudness": [step % 101 for step in range(120)],
}


def test_a_recording_with_loudness_passes_and_so_does_one_without():
    assert validate_recording(RECORDING) == RECORDING
    assert validate_recording({**RECORDING, "loudness": None})["loudness"] is None


@pytest.mark.parametrize("change", [
    {"extra": 1}, {"schema_version": 2}, {"schema_version": True}, {"date": "2030-2-3"}, {"date": "2030-02-30"},
    {"url": ""}, {"url": " https://a.example/x"}, {"stream_url": "http://a.example/x"}, {"stream_url": "https://a.example/x\n"},
    {"seconds": 223.5}, {"seconds": True}, {"seconds": 9}, {"seconds": 3601},
    {"loudness": [1] * 119}, {"loudness": [1] * 121}, {"loudness": [1.5] * 120}, {"loudness": [101] + [1] * 119},
    {"loudness": [-1] + [1] * 119}, {"loudness": [True] * 120}, {"loudness": "none"},
])
def test_a_damaged_recording_is_refused(change):
    with pytest.raises(ValueError):
        validate_recording({**RECORDING, **change})


def test_a_missing_key_is_refused():
    with pytest.raises(ValueError):
        validate_recording({key: value for key, value in RECORDING.items() if key != "loudness"})


def test_the_file_is_read_and_a_large_one_is_refused(tmp_path):
    path = tmp_path / "recording.json"
    path.write_text(json.dumps(RECORDING), encoding="utf-8")
    assert read_recording(path) == RECORDING
    path.write_text(json.dumps(RECORDING) + " " * 20000, encoding="utf-8")
    with pytest.raises(ValueError, match="too large"):
        read_recording(path)
    assert RECORDING_PATH == "data/soundtrack_recording.json"


DAY = "2030-02-03"
PUBLICATION = listen_records.PUBLICATION


def webp(colour):
    """One small real WebP picture."""
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), colour).save(buffer, "WEBP", lossless=True)
    return buffer.getvalue()


LIGHT, DARK = webp("#ffffff"), webp("#000000")
LOUDNESS = [step % 101 for step in range(120)]


class FakeStore:
    def __init__(self, records):
        self.records = records

    def load_run_record(self, run_id):
        return self.records.get(run_id)

    def load_run_records(self, *, kind=None, limit=50):
        return [record for record in self.records.values() if isinstance(record, dict) and record.get("kind") == kind][:limit]


def document(half, reason=None, kind="listen_half"):
    return {"kind": kind, "date": DAY, "publication_id": PUBLICATION, "written_at": "2030-02-03T12:00:00+00:00",
            "half": half, "reason": reason}


def bind_plates(root, **changes):
    """The edition's manifest for the two plates as they are now."""
    files = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
             for name in ("assets/daily_pulse_light.webp", "assets/daily_pulse_dark.webp")}
    manifest = {"version": 1, "date": DAY, "publication_id": PUBLICATION, "files": files, **changes}
    (root / "assets/pulse_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def make_root(tmp_path, template="S1_PLATE", loudness="shape"):
    night = listen_records.night(template, DAY)
    (tmp_path / "data").mkdir()
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/daily_pulse_light.webp").write_bytes(LIGHT)
    (tmp_path / "assets/daily_pulse_dark.webp").write_bytes(DARK)
    bind_plates(tmp_path)
    feed_with(tmp_path, ("2030-02-02", "f" * 20), (DAY, PUBLICATION))
    (tmp_path / SOUNDTRACK_PATH).write_text(json.dumps(night["piece"]), encoding="utf-8")
    recording = {"schema_version": 1, "date": DAY, "url": night["piece"]["url"], "stream_url": night["recording"]["address"],
                 "seconds": night["recording"]["seconds"],
                 "loudness": LOUDNESS if loudness == "shape" else None}
    (tmp_path / RECORDING_PATH).write_text(json.dumps(recording), encoding="utf-8")
    return tmp_path


def store_with(half=None):
    return FakeStore({f"listen:{DAY}": document(half_of() if half is None else half)})


def listen_files(root):
    folder = root / "data/listen"
    return sorted(path.name for path in folder.iterdir()) if folder.exists() else []


def change_file(root, path, **changes):
    value = json.loads((root / path).read_text(encoding="utf-8"))
    (root / path).write_text(json.dumps({**value, **changes}), encoding="utf-8")


def snapshot(root):
    """Every file of the folder, byte for byte."""
    return {name: (root / "data/listen" / name).read_bytes() for name in listen_files(root)}


def current_files(root, day=DAY):
    """The night's files as a good join wrote them for the plates that the manifest names now: a current record, with music."""
    record = {**listen_records.night("S1_PLATE", day), "plates": {"light": hashlib.sha256(LIGHT).hexdigest(), "dark": hashlib.sha256(DARK).hexdigest()}}
    folder = root / "data/listen"
    folder.mkdir(exist_ok=True)
    (folder / f"{day}.json").write_bytes(public_json(handover.public_record(record)))
    (folder / f"{day}.webp").write_bytes(LIGHT)
    (folder / f"{day}-dark.webp").write_bytes(DARK)


def assert_refused(root, reason, store=None):
    """The join gives this one word, and the files of the night that were there stay as they were."""
    if not listen_files(root):
        current_files(root)
    before = snapshot(root)
    assert handover.join(DAY, store or store_with(), root) == reason
    assert before and snapshot(root) == before


def test_a_matching_night_writes_the_record_and_both_plates(tmp_path):
    root = make_root(tmp_path)
    answer = handover.join(DAY, store_with(), root)
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]
    record = json.loads((root / answer[0]).read_text(encoding="utf-8"))
    expected = listen_records.night("S1_PLATE", DAY)
    expected["recording"]["shape"] = [round(value / 100, 2) for value in LOUDNESS]
    expected["plates"] = {"light": hashlib.sha256(LIGHT).hexdigest(), "dark": hashlib.sha256(DARK).hexdigest()}
    assert record == {**expected, "publication_id": PUBLICATION}
    assert (root / answer[1]).read_bytes() == LIGHT and (root / answer[2]).read_bytes() == DARK
    assert read_night(record).date.isoformat() == DAY


@pytest.mark.parametrize("template", listen_records.TEMPLATES)
def test_every_template_gives_a_record_the_page_reader_accepts(template, tmp_path):
    root = make_root(tmp_path, template)
    answer = handover.join(DAY, store_with(half_of(template)), root)
    read_night(json.loads((root / answer[0]).read_text(encoding="utf-8")))


def test_a_recording_without_loudness_gives_a_plain_line(tmp_path):
    root = make_root(tmp_path, loudness=None)
    answer = handover.join(DAY, store_with(), root)
    record = json.loads((root / answer[0]).read_text(encoding="utf-8"))
    assert record["recording"]["shape"] is None and read_night(record).shape is None


@pytest.mark.parametrize("store, reason", [
    (FakeStore({}), "no_half"),
    (FakeStore({f"listen:{DAY}": document(None, kind="other")}), "no_half"),
    (FakeStore({f"listen:{DAY}": document(None)}), "no_half"),
    (FakeStore({f"listen:{DAY}": document(None, reason="no_photograph")}), "no_photograph"),
])
def test_a_night_without_a_half_gives_the_reason_and_no_file(store, reason, tmp_path):
    assert_refused(make_root(tmp_path), reason, store)


def test_another_publication_is_stale_and_its_record_and_plates_stay(tmp_path):
    root = make_root(tmp_path)
    feed_with(root, (DAY, "f" * 20))
    folder = root / "data/listen"
    folder.mkdir()
    for name in (f"{DAY}.json", f"{DAY}.webp", f"{DAY}-dark.webp", "2030-02-02.json"):
        (folder / name).write_text("old", encoding="utf-8")
    assert_refused(root, "stale_edition")


def test_a_missing_piece_gives_no_piece(tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "no_piece")


@pytest.mark.parametrize("change", [{"date": "2030-02-02"}, {"word": "Another"}])
def test_a_piece_of_another_edition_gives_no_piece(change, tmp_path):
    root = make_root(tmp_path)
    change_file(root, SOUNDTRACK_PATH, **change)
    assert_refused(root, "no_piece")


@pytest.mark.parametrize("change", [{"date": "2030-02-02"}, {"url": "https://www.jamendo.com/track/9"}])
def test_a_recording_of_another_night_gives_no_recording(change, tmp_path):
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, **change)
    assert_refused(root, "no_recording")


def test_a_deeply_nested_recording_gives_no_recording(tmp_path):
    root = make_root(tmp_path)
    (root / RECORDING_PATH).write_text("[" * 20000, encoding="utf-8")
    assert_refused(root, "no_recording")


def test_a_stream_with_the_mark_jamendo_adds_is_written(tmp_path):
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url="https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32&from=a%2Fb")
    answer = handover.join(DAY, store_with(), root)
    assert json.loads((root / answer[0]).read_text(encoding="utf-8"))["recording"]["address"].endswith("&from=a%2Fb")


def test_a_client_id_in_the_stream_is_refused(tmp_path):
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url="https://prod-1.storage.jamendo.com/?trackid=1000001&format=mp32&client_id=abc")
    assert_refused(root, "record_refused")


def test_a_missing_recording_gives_no_recording(tmp_path):
    root = make_root(tmp_path)
    (root / RECORDING_PATH).unlink()
    assert_refused(root, "no_recording")


def test_a_stream_from_another_host_cannot_be_played(tmp_path):
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url="https://media.example/audio.mp3")
    assert_refused(root, "source_not_playable")


def test_a_stream_of_another_track_is_refused_by_the_page_reader(tmp_path):
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url="https://prod-1.storage.jamendo.com/?trackid=2&format=mp32")
    assert_refused(root, "record_refused")


def test_five_phrase_lines_are_refused(tmp_path):
    half = half_of("S1_WALL")
    half["lines"]["phrase"] = [dict(half["lines"]["phrase"][0], words=words) for words in (1, 1, 1, 1, 3)]
    assert_refused(make_root(tmp_path, "S1_WALL"), "record_refused", store_with(half))


def test_a_font_outside_the_page_is_refused(tmp_path):
    half = half_of()
    half["lines"]["word"]["font"] = "other"
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


def test_a_weak_colour_is_refused_by_the_page_reader(tmp_path):
    half = half_of()
    half["colours"]["light"]["quiet"] = half["colours"]["light"]["bg"]
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


@pytest.mark.parametrize("template, where", [
    ("S1_PLATE", ()), ("S1_PLATE", ("lines",)), ("S1_PLATE", ("lines", "word")), ("S1_PLATE", ("lines", "phrase", 0)),
    ("S1_PLATE", ("colours",)), ("S1_PLATE", ("colours", "light")), ("S1_PLATE", ("colours", "dark")),
    ("S1_FRAME", ("ink",)),
])
def test_an_extra_key_at_any_level_is_refused(template, where, tmp_path):
    half = half_of(template)
    node = half
    for key in where:
        node = node[key]
    node["extra"] = "private text"
    assert_refused(make_root(tmp_path, template), "record_refused", store_with(half))


def test_a_half_that_already_holds_the_piece_is_refused(tmp_path):
    half = {**half_of(), "piece": listen_records.night()["piece"]}
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


def test_a_missing_plate_gives_no_plate_and_no_file(tmp_path):
    root = make_root(tmp_path)
    (root / "assets/daily_pulse_dark.webp").unlink()
    assert_refused(root, "no_plate")


def test_the_same_night_again_replaces_its_files(tmp_path):
    root = make_root(tmp_path)
    handover.join(DAY, store_with(), root)
    (root / "assets/daily_pulse_light.webp").write_bytes(webp("#336699"))
    bind_plates(root)
    handover.join(DAY, store_with(), root)
    assert (root / f"data/listen/{DAY}.webp").read_bytes() == webp("#336699")
    assert len(listen_files(root)) == 3


def test_a_bad_date_gives_a_reason(tmp_path):
    assert handover.join("30-02-03", store_with(), make_root(tmp_path)) == "bad_date"


def test_the_script_prints_the_files_or_the_reason_and_says_which_in_its_exit_code(tmp_path, monkeypatch, capsys):
    root = make_root(tmp_path)
    monkeypatch.setattr(write_listen_record, "ROOT", root)
    assert write_listen_record.main([DAY], store_with()) == 0
    assert capsys.readouterr().out.split() == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]
    assert write_listen_record.main([DAY], FakeStore({})) == 1
    assert capsys.readouterr().out == "no_half\n"


def feed_with(root, *entries):
    (root / "data/pulse_feed.json").write_text(json.dumps({"entries": [
        feed_entry({**listen_records.night(date=day), "publication_id": publication}) for day, publication in entries]}), encoding="utf-8")


def old_files(root, day=DAY, content="old"):
    folder = root / "data/listen"
    folder.mkdir(exist_ok=True)
    for name in (f"{day}.json", f"{day}.webp", f"{day}-dark.webp"):
        (folder / name).write_text(content, encoding="utf-8")


@pytest.mark.parametrize("id_in_record, id_in_feed", [(None, None), ("", ""), (None, PUBLICATION), (PUBLICATION, None), ("", PUBLICATION)])
def test_a_missing_or_empty_publication_id_on_either_side_is_stale(id_in_record, id_in_feed, tmp_path):
    root = make_root(tmp_path)
    feed_with(root, (DAY, id_in_feed))
    saved = document(half_of())
    saved["publication_id"] = id_in_record
    assert_refused(root, "stale_edition", FakeStore({f"listen:{DAY}": saved}))


def test_a_night_that_is_not_the_newest_touches_nothing(tmp_path):
    root = make_root(tmp_path)
    feed_with(root, ("2030-02-04", "n" * 20), (DAY, PUBLICATION))
    (root / "assets/daily_pulse_light.webp").write_bytes(webp("#123456"))
    old_files(root)
    assert handover.join(DAY, store_with(), root) == "not_the_newest"
    assert [(root / f"data/listen/{DAY}{suffix}").read_text() for suffix in (".json", ".webp", "-dark.webp")] == ["old"] * 3


@pytest.mark.parametrize("day", ["20300203", "2030-W05-1", "2030-02-3", "\N{FULLWIDTH DIGIT TWO}030-02-03", "2030-02-03 ", "../2030-02-03"])
def test_a_date_that_is_not_the_plain_pattern_is_refused_first(day, tmp_path):
    root = make_root(tmp_path)
    assert handover.join(day, store_with(), root) == "bad_date"
    assert listen_files(root) == []


@pytest.mark.parametrize("change", [
    lambda half: half["lines"]["word"].update(font=["x"]),
    lambda half: half["lines"]["word"].update(font={"a": 1}),
    lambda half: half.update(height=10 ** 400),
    lambda half: half.update(template=["S1_PLATE"]),
])
def test_odd_values_are_refused_and_never_raise(change, tmp_path):
    half = half_of()
    change(half)
    root = make_root(tmp_path)
    assert_refused(root, "record_refused", store_with(half))


def test_ink_outside_the_photo_layouts_is_refused(tmp_path):
    half = half_of("S1_PLATE")
    half["ink"] = {"word": "#ffffff", "phrase": "#ffffff", "stop": "#ffffff"}
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


def test_a_photo_layout_without_ink_is_refused(tmp_path):
    half = half_of("S1_FRAME")
    half["ink"] = None
    assert_refused(make_root(tmp_path, "S1_FRAME"), "record_refused", store_with(half))


def test_nothing_is_written_through_a_link(tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir()
    victims = []
    for name in (f"{DAY}.webp", f"{DAY}-dark.webp", f"{DAY}.json"):
        victim = tmp_path / f"victim-{name}"
        victim.write_text("original", encoding="utf-8")
        (folder / name).symlink_to(victim)
        victims.append(victim)
    assert isinstance(handover.join(DAY, store_with(), root), list)
    assert [victim.read_text() for victim in victims] == ["original"] * 3
    assert not any((folder / name).is_symlink() for name in listen_files(root))


def test_a_folder_that_is_a_link_is_refused(tmp_path):
    root = make_root(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (root / "data/listen").symlink_to(elsewhere)
    assert handover.join(DAY, store_with(), root) == "not_written"
    assert list(elsewhere.iterdir()) == []


@pytest.mark.parametrize("plate", [b"not a picture", webp("#ffffff")[:-4], webp("#ffffff") + b"extra", b"RIFF\x00\x00\x00\x00WEBP"])
def test_a_plate_that_is_not_a_whole_webp_is_refused(plate, tmp_path):
    root = make_root(tmp_path)
    (root / "assets/daily_pulse_light.webp").write_bytes(plate)
    bind_plates(root)
    assert_refused(root, "no_plate")


def test_a_deeply_nested_file_is_refused_not_raised(tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).write_text("[" * 20000, encoding="utf-8")
    assert_refused(root, "no_piece")


@pytest.mark.parametrize("content", ["{", None, '{"entries": []}', '{"entries": 5}', '{"entries": [{"date": 5}]}'])
def test_without_a_readable_feed_nothing_is_touched(content, tmp_path):
    root = make_root(tmp_path)
    old_files(root)
    (root / "data/pulse_feed.json").unlink()
    if content is not None:
        (root / "data/pulse_feed.json").write_text(content, encoding="utf-8")
    (root / f"data/listen/{DAY}.webp.tmp").write_text("half", encoding="utf-8")
    answer = handover.join(DAY, store_with(), root)
    assert answer == "no_feed"
    assert [(root / f"data/listen/{DAY}{suffix}").read_text() for suffix in (".json", ".webp", "-dark.webp")] == ["old"] * 3
    assert len(listen_files(root)) == 4


def test_a_night_that_the_feed_does_not_hold_yet_touches_nothing(tmp_path):
    root = make_root(tmp_path)
    feed_with(root, ("2030-02-02", PUBLICATION))
    old_files(root)
    assert handover.join(DAY, store_with(), root) == "not_the_newest"
    assert len(listen_files(root)) == 3


def with_choice(reason, **changes):
    store = store_with()
    store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason, **changes}
    return store


# The reasons that mean no music was found: only these may take the music out of a record that has it.
NO_MUSIC = ["nothing_unsaid", "quote_not_found", "no_title_fits", "none_fits", "none_passed_checks"]
# Every other reason that the chooser (choose_music.py, choice.py, limits.py, the catalogue and the replay) can store when a
# night ends without a piece. The night still gets its page, but a record that is there stays as it is.
FAILED = ["reply_cut", "reply_unreadable", "archive_missing", "spend_refused", "call_failed", "month_limit", "call_limit",
          "record_unreadable", "model_files", "catalogue_missing", "catalogue_stale", "jamendo_unreachable", "ledger_not_clean",
          "timeout", "error", "stale_edition", "source_withdrawn", "forgotten", "something_new"]


@pytest.mark.parametrize("template", listen_records.TEMPLATES)
@pytest.mark.parametrize("reason", NO_MUSIC + FAILED)
def test_a_night_whose_choice_ended_without_a_piece_is_written_without_music(reason, template, tmp_path):
    root = make_root(tmp_path, template)
    (root / SOUNDTRACK_PATH).unlink()
    store = with_choice(reason)
    store.records[f"listen:{DAY}"] = document(half_of(template))
    answer = handover.join(DAY, store, root)
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]
    record = json.loads((root / answer[0]).read_text(encoding="utf-8"))
    assert record["piece"] is None and record["recording"] is None and record["publication_id"] == PUBLICATION
    assert read_night(record).piece is None


@pytest.mark.parametrize("store", [
    store_with(), with_choice("started"), with_choice("chosen"), with_choice("publish_failed"),
    with_choice(None), with_choice(""), with_choice("no_title_fits", date="2030-02-02"), with_choice("no_title_fits", kind="other"),
])
def test_a_missing_piece_is_never_taken_for_a_night_without_music(store, tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "no_piece", store)


@pytest.mark.parametrize("with_music", [True, False])
@pytest.mark.parametrize("reason", NO_MUSIC + FAILED)
def test_an_ended_choice_changes_a_record_that_is_there_only_for_the_reasons_that_mean_no_music(reason, with_music, tmp_path):
    root = make_root(tmp_path)
    store = store_with()
    if not with_music:
        (root / SOUNDTRACK_PATH).unlink()
        store = with_choice("none_fits")
    before = written(root, store)
    assert (before["piece"] is not None) is with_music
    files = snapshot(root)
    answer = handover.join(DAY, with_choice(reason), root)
    if reason in NO_MUSIC:
        # A valid piece for today's word, which only a person can have put there, wins over a stored "no music".
        assert isinstance(answer, list) and (written(root, with_choice(reason))["piece"] is not None) is with_music
        assert snapshot(root)[f"{DAY}.webp"] == files[f"{DAY}.webp"]
    elif with_music:
        # A valid piece for today's word wins over a failure too: the same record is written again.
        assert isinstance(answer, list) and snapshot(root) == files
    else:
        assert answer == "unchanged" and snapshot(root) == files


@pytest.mark.parametrize("record_there", ["none", "silent", "music"])
@pytest.mark.parametrize("reason", NO_MUSIC)
def test_a_valid_piece_for_todays_word_wins_over_a_stored_reason_of_no_music(reason, record_there, tmp_path):
    root = make_root(tmp_path)
    if record_there != "none":
        (root / SOUNDTRACK_PATH).rename(tmp_path / "piece.json")
        (root / RECORDING_PATH).rename(tmp_path / "recording.json")
        silent_page(root, with_choice(reason))
        (tmp_path / "piece.json").rename(root / SOUNDTRACK_PATH)
        (tmp_path / "recording.json").rename(root / RECORDING_PATH)
        if record_there == "music":
            written(root)
    record = written(root, with_choice(reason))
    assert record["piece"]["title"] == "The Door Left Open" and record["recording"]["seconds"] == 223


@pytest.mark.parametrize("how", ["another word", "another night", "missing", "no recording", "private title"])
@pytest.mark.parametrize("reason", NO_MUSIC)
def test_a_piece_that_is_not_valid_for_todays_word_does_not_win_over_a_stored_reason_of_no_music(reason, how, tmp_path):
    root = make_root(tmp_path)
    if how == "private title":
        change_file(root, SOUNDTRACK_PATH, title="/home/someone/x")
    else:
        without_the_piece(root, how)
    silent_page(root, with_choice(reason))


@pytest.mark.parametrize("reason", NO_MUSIC)
def test_a_take_down_of_all_of_jamendo_still_wins_over_a_piece_and_a_stored_reason_of_no_music(reason, tmp_path):
    root = make_root(tmp_path)
    store = with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn")
    store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason}
    silent_page(root, store)
    silent_page(root, store)


@pytest.mark.parametrize("reason", NO_MUSIC)
def test_a_take_down_of_the_night_still_wins_over_a_piece_and_a_stored_reason_of_no_music(reason, tmp_path):
    root = make_root(tmp_path)
    store = with_take_down(f"withdrawn:{DAY}", "music_withdrawn")
    store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason}
    current_files(root)
    silent_page(root, store)
    assert_refused(root, "withdrawn", store)


@pytest.mark.parametrize("reason", FAILED)
def test_an_ended_choice_leaves_a_current_record_exactly_as_it_is_when_there_is_no_piece(reason, tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    current_files(root)
    before = snapshot(root)
    assert handover.join(DAY, with_choice(reason), root) == "unchanged"
    assert snapshot(root) == before


NEW_PUBLICATION = "fedcba9876543210fedc"


def make_stale(root, how):
    """The edition has moved on: a new publication id, or two new plates, since the record of the night was written."""
    if how == "publication":
        feed_with(root, ("2030-02-02", "f" * 20), (DAY, NEW_PUBLICATION))
        bind_plates(root, publication_id=NEW_PUBLICATION)
        return FakeStore({f"listen:{DAY}": {**document(half_of()), "publication_id": NEW_PUBLICATION}})
    for name, colour in (("light", "#336699"), ("dark", "#993366")):
        (root / f"assets/daily_pulse_{name}.webp").write_bytes(webp(colour))
    bind_plates(root)
    return store_with()


def after_a_failure(root, store, reason):
    """The join after the choice failed: the record that it wrote, with its files."""
    store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason}
    answer = handover.join(DAY, store, root)
    assert isinstance(answer, list), answer
    return json.loads((root / answer[0]).read_text(encoding="utf-8"))


@pytest.mark.parametrize("reason", ["timeout", "call_failed", "something_new"])
@pytest.mark.parametrize("how", ["publication", "plates"])
def test_a_failure_writes_a_record_that_is_not_current_anew_and_keeps_its_music_while_the_piece_is_there(how, reason, tmp_path):
    root = make_root(tmp_path)
    old = written(root)
    store = make_stale(root, how)
    record = after_a_failure(root, store, reason)
    assert record["piece"] == old["piece"] and record["recording"] == old["recording"]
    assert record["publication_id"] == (NEW_PUBLICATION if how == "publication" else PUBLICATION)
    assert (record["plates"] != old["plates"]) is (how == "plates")


@pytest.mark.parametrize("lost", ["missing", "another word", "another night"])
def test_a_failure_writes_a_record_that_is_not_current_anew_without_music_when_the_piece_is_gone(lost, tmp_path):
    root = make_root(tmp_path)
    written(root)
    without_the_piece(root, lost)
    record = after_a_failure(root, make_stale(root, "publication"), "timeout")
    assert record["piece"] is None and record["recording"] is None


def test_a_failure_writes_a_record_anew_with_the_piece_that_is_there_even_when_the_old_one_had_none(tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).rename(tmp_path / "piece.json")
    assert written(root, with_choice("none_fits"))["piece"] is None
    (tmp_path / "piece.json").rename(root / SOUNDTRACK_PATH)
    record = after_a_failure(root, make_stale(root, "publication"), "timeout")
    assert record["piece"]["title"] == "The Door Left Open"


@pytest.mark.parametrize("damage", ["garbage", "unknown key", "a plate is missing", "another night"])
def test_a_failure_writes_a_damaged_record_anew_with_the_piece_that_is_there(damage, tmp_path):
    root = make_root(tmp_path)
    written(root)
    path = root / f"data/listen/{DAY}.json"
    if damage == "garbage":
        path.write_text("{", encoding="utf-8")
    elif damage == "unknown key":
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "planted": 1}), encoding="utf-8")
    elif damage == "a plate is missing":
        (root / f"data/listen/{DAY}-dark.webp").unlink()
    else:
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "date": "2030-02-02"}), encoding="utf-8")
    record = after_a_failure(root, store_with(), "timeout")
    assert record["piece"]["title"] == "The Door Left Open"
    assert handover.join(DAY, with_choice("timeout"), root)[0].endswith(".json")


@pytest.mark.parametrize("reason", FAILED)
def test_an_ended_choice_writes_files_that_are_not_a_record_anew_without_music_when_there_is_no_piece(reason, tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    old_files(root)
    record = after_a_failure(root, store_with(), reason)
    assert record["piece"] is None


@pytest.mark.parametrize("record_there", ["none", "garbage", "silent", "music"])
@pytest.mark.parametrize("reason", FAILED)
def test_a_valid_piece_for_todays_word_wins_over_a_failed_choice_too(reason, record_there, tmp_path):
    root = make_root(tmp_path)
    if record_there == "garbage":
        old_files(root)
    elif record_there != "none":
        (root / SOUNDTRACK_PATH).rename(tmp_path / "piece.json")
        (root / RECORDING_PATH).rename(tmp_path / "recording.json")
        silent_page(root, with_choice("none_fits"))
        (tmp_path / "piece.json").rename(root / SOUNDTRACK_PATH)
        (tmp_path / "recording.json").rename(root / RECORDING_PATH)
        if record_there == "music":
            written(root)
    record = after_a_failure(root, store_with(), reason)
    assert record["piece"]["title"] == "The Door Left Open" and record["recording"]["seconds"] == 223


@pytest.mark.parametrize("reason", FAILED)
def test_a_take_down_wins_over_a_piece_and_a_failed_choice(reason, tmp_path):
    root = make_root(tmp_path)
    for store in (with_take_down(f"withdrawn:{DAY}", "music_withdrawn"), with_other_night_taken_down(track=TRACK),
                  with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn")):
        assert written(root)["piece"]
        store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason}
        silent_page(root, store)
        before = snapshot(root)
        assert isinstance(handover.join(DAY, store, root), str) and snapshot(root) == before


@pytest.mark.parametrize("reason", FAILED)
def test_a_take_down_gives_a_night_without_a_record_its_page_without_music_after_a_failed_choice(reason, tmp_path):
    for number, store in enumerate((with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn"),
                                    with_other_night_taken_down(maker="Sample Ensemble"))):
        (tmp_path / str(number)).mkdir()
        root = make_root(tmp_path / str(number))
        store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason}
        silent_page(root, store)


@pytest.mark.parametrize("reason", ["started", "chosen", "publish_failed"])
def test_a_choice_that_is_not_ended_writes_the_music_as_before_and_without_a_piece_nothing(reason, tmp_path):
    root = make_root(tmp_path)
    assert written(root, with_choice(reason))["piece"]["title"] == "The Door Left Open"
    (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "no_piece", with_choice(reason))


@pytest.mark.parametrize("silent", [True, False])
def test_a_half_of_another_date_is_refused(silent, tmp_path):
    store = with_choice("no_title_fits" if silent else "chosen")
    store.records[f"listen:{DAY}"]["date"] = "2030-02-02"
    assert_refused(make_root(tmp_path), "no_half", store)


@pytest.mark.parametrize("with_piece", [True, False])
def test_a_withdrawn_choice_never_puts_the_music_back(with_piece, tmp_path):
    root = make_root(tmp_path)
    if not with_piece:
        (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "withdrawn", with_choice("withdrawn"))


def silent_page(root, store):
    """The join writes the night, and its record has no music."""
    answer = handover.join(DAY, store, root)
    assert isinstance(answer, list), answer
    record = json.loads((root / answer[0]).read_text(encoding="utf-8"))
    assert record["piece"] is None and record["recording"] is None and read_night(record).piece is None
    return record


def without_the_piece(root, how):
    if how == "missing":
        (root / SOUNDTRACK_PATH).unlink()
    elif how == "another word":
        change_file(root, SOUNDTRACK_PATH, word="Another")
    elif how == "another night":
        change_file(root, SOUNDTRACK_PATH, date="2030-02-02")
    elif how == "no recording":
        (root / RECORDING_PATH).unlink()
    elif how == "not playable":
        change_file(root, RECORDING_PATH, stream_url="https://upload.wikimedia.org/x.mp3")


CASES = [("no choice", store_with), ("started", lambda: with_choice("started")), ("chosen", lambda: with_choice("chosen")),
         ("publish_failed", lambda: with_choice("publish_failed"))]
LOST = ["missing", "another word", "another night", "no recording", "not playable"]


@pytest.mark.parametrize("how", LOST)
@pytest.mark.parametrize("name, make", CASES)
def test_the_newest_night_without_a_record_gets_a_page_without_music_when_its_music_is_not_there(name, make, how, tmp_path):
    root = make_root(tmp_path)
    without_the_piece(root, how)
    silent_page(root, make())


def test_the_newest_night_gets_a_page_without_music_while_all_of_jamendo_is_taken_down(tmp_path):
    silent_page(make_root(tmp_path), with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn"))


@pytest.mark.parametrize("how", LOST)
@pytest.mark.parametrize("name, make", CASES)
def test_a_night_with_a_current_record_is_not_written_again_when_its_music_is_not_there(name, make, how, tmp_path):
    root = make_root(tmp_path)
    written(root)
    without_the_piece(root, how)
    assert_refused(root, {"no recording": "no_recording", "not playable": "source_not_playable"}.get(how, "no_piece"), make())


def test_a_current_record_with_music_goes_silent_when_all_of_jamendo_is_taken_down(tmp_path):
    root = make_root(tmp_path)
    written(root)
    store = with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn")
    silent_page(root, store)
    assert_refused(root, "source_withdrawn", store)


@pytest.mark.parametrize("later", [None, "chosen"])
def test_a_page_without_music_gets_its_music_when_the_choice_ends_later_with_a_piece(later, tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).rename(tmp_path / "piece.json")
    (root / RECORDING_PATH).rename(tmp_path / "recording.json")
    silent_page(root, with_choice("started"))
    (tmp_path / "piece.json").rename(root / SOUNDTRACK_PATH)
    (tmp_path / "recording.json").rename(root / RECORDING_PATH)
    record = written(root, store_with() if later is None else with_choice(later))
    assert record["piece"]["title"] == "The Door Left Open" and record["recording"]["seconds"] == 223


def spoil_the_music(root, how):
    """The chosen piece or its address cannot go public, though the half of the edition is fine."""
    address = listen_records.night()["recording"]["address"]
    if how == "private title":
        change_file(root, SOUNDTRACK_PATH, title="/home/someone/x")
    elif how == "private maker":
        change_file(root, SOUNDTRACK_PATH, maker="sk-ant-" + "a" * 24)
    elif how == "client id":
        change_file(root, RECORDING_PATH, stream_url=address + "&from=q7x2m9k4")
    elif how == "account mark":
        change_file(root, RECORDING_PATH, stream_url=address + "&from=app-a1b2c3")
    elif how == "shape":
        change_file(root, RECORDING_PATH, loudness=None, seconds=3601)


SPOILT = ["private title", "private maker", "client id", "account mark", "shape"]


@pytest.mark.parametrize("how", SPOILT)
def test_music_that_cannot_go_public_gives_the_night_a_page_without_music_when_no_current_record_is_there(how, tmp_path, monkeypatch):
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "q7x2m9k4")
    root = make_root(tmp_path)
    spoil_the_music(root, how)
    silent_page(root, store_with())


@pytest.mark.parametrize("how", SPOILT)
def test_music_that_cannot_go_public_leaves_a_current_record_alone(how, tmp_path, monkeypatch):
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "q7x2m9k4")
    root = make_root(tmp_path)
    written(root)
    spoil_the_music(root, how)
    before = snapshot(root)
    assert isinstance(handover.join(DAY, store_with(), root), str) and snapshot(root) == before


@pytest.mark.parametrize("text", ["/home/someone/x", "sk-ant-" + "a" * 24])
def test_a_fault_in_the_half_of_the_edition_stays_a_refusal_even_without_music(text, tmp_path):
    root = make_root(tmp_path)
    change_entry(root, unsplash_photographer=text)
    assert handover.join(DAY, store_with(), root) == "private_text" and listen_files(root) == []


def test_a_half_that_cannot_be_read_stays_a_refusal_even_without_music(tmp_path):
    root = make_root(tmp_path)
    half = half_of()
    half["colours"] = {}
    assert handover.join(DAY, store_with(half), root) == "record_refused" and listen_files(root) == []


TRACK = listen_records.night()["piece"]["url"]


def with_other_night_taken_down(**changes):
    """A store that holds the take-down of an earlier night, in the form that the take-down tool (it is not on this branch) keeps."""
    store = store_with()
    store.records["withdrawn:2030-02-01"] = {"kind": "music_withdrawn", "date": "2030-02-01", "track": "https://www.jamendo.com/track/9",
                                             "maker": "Someone Else", "recording": None, "at": "2030-02-02T09:00:00+00:00", **changes}
    return store


@pytest.mark.parametrize("changes", [{"track": TRACK}, {"track": TRACK + "/the-name"}, {"maker": "Sample Ensemble"},
                                     {"maker": "  sample ENSEMBLE "}, {"track": None, "maker": "SAMPLE ensemble"}])
def test_a_track_or_a_maker_that_a_take_down_names_is_never_offered_again_and_the_night_gets_a_page_without_music(changes, tmp_path):
    root = make_root(tmp_path)
    silent_page(root, with_other_night_taken_down(**changes))


@pytest.mark.parametrize("changes", [{"track": TRACK}, {"maker": "Sample Ensemble"}])
def test_a_take_down_makes_a_current_record_with_that_piece_silent(changes, tmp_path):
    root = make_root(tmp_path)
    written(root)
    silent_page(root, with_other_night_taken_down(**changes))
    assert_refused(root, "withdrawn", with_other_night_taken_down(**changes))


@pytest.mark.parametrize("changes", [{}, {"track": "https://www.jamendo.com/track/10000011"}, {"maker": "Sample Ensembles"},
                                     {"track": "not an address", "maker": ""}, {"track": None, "maker": None}])
def test_a_take_down_of_another_track_and_maker_changes_nothing(changes, tmp_path):
    root = make_root(tmp_path)
    assert written(root, with_other_night_taken_down(**changes))["piece"]["title"] == "The Door Left Open"


@pytest.mark.parametrize("error", [RuntimeError, SystemExit, OSError])
def test_take_downs_that_cannot_be_read_give_no_music_this_time(error, tmp_path):
    class Unreadable(FakeStore):
        def load_run_records(self, **_):
            raise error("private text")

    root = make_root(tmp_path)
    silent_page(root, Unreadable(store_with().records))


@pytest.mark.parametrize("reason", [None, "none_fits"])
def test_take_downs_that_cannot_be_read_leave_a_current_record_as_it_is(reason, tmp_path):
    class Unreadable(FakeStore):
        def load_run_records(self, **_):
            raise RuntimeError("private text")

    root = make_root(tmp_path)
    written(root)
    store = Unreadable(store_with().records)
    if reason:
        store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": reason}
    before = snapshot(root)
    assert isinstance(handover.join(DAY, store, root), str) and snapshot(root) == before


def break_the_piece(root, how):
    path = root / SOUNDTRACK_PATH
    if how == "garbage":
        path.write_text("{", encoding="utf-8")
    elif how == "too large":
        path.write_text(json.dumps(listen_records.night()["piece"]) + " " * 20000, encoding="utf-8")
    elif how == "unknown key":
        change_file(root, SOUNDTRACK_PATH, planted="x")
    elif how == "deeply nested":
        path.write_text("[" * 20000, encoding="utf-8")
    elif how == "a folder":
        path.unlink()
        path.mkdir()
    elif how == "no permission":
        path.chmod(0)


BROKEN = ["garbage", "too large", "unknown key", "deeply nested", "a folder", "no permission"]


@pytest.mark.parametrize("reason", [None, *NO_MUSIC, *FAILED])
@pytest.mark.parametrize("how", BROKEN)
def test_a_piece_file_that_is_broken_leaves_a_current_record_with_music_as_it_is(how, reason, tmp_path):
    root = make_root(tmp_path)
    written(root)
    before = snapshot(root)
    break_the_piece(root, how)
    try:
        answer = handover.join(DAY, with_choice(reason) if reason else store_with(), root)
    finally:
        (root / SOUNDTRACK_PATH).chmod(0o644) if (root / SOUNDTRACK_PATH).exists() and how == "no permission" else None
    assert isinstance(answer, str) and snapshot(root) == before


@pytest.mark.parametrize("how", ["missing", "another word", "another night"])
@pytest.mark.parametrize("reason", NO_MUSIC)
def test_a_piece_file_that_is_absent_or_not_todays_makes_a_current_record_with_music_silent(how, reason, tmp_path):
    root = make_root(tmp_path)
    written(root)
    without_the_piece(root, how)
    silent_page(root, with_choice(reason))


@pytest.mark.parametrize("how", BROKEN)
@pytest.mark.parametrize("reason", [None, "none_fits", "timeout"])
def test_a_piece_file_that_is_broken_gives_a_night_without_a_record_its_page_without_music(how, reason, tmp_path):
    root = make_root(tmp_path)
    break_the_piece(root, how)
    try:
        silent_page(root, with_choice(reason) if reason else store_with())
    finally:
        if how == "no permission":
            (root / SOUNDTRACK_PATH).chmod(0o644)


def with_take_down(run_id, kind, **changes):
    """A store that holds a take-down record in the form that the take-down tool (it is not on this branch) keeps."""
    store = store_with()
    store.records[run_id] = {"kind": kind, "date": DAY, "at": "2030-02-04T09:00:00+00:00", **changes}
    return store


@pytest.mark.parametrize("kind", ["music_withdrawn", "page_withdrawn", "of_a_new_kind"])
@pytest.mark.parametrize("with_piece", [True, False])
def test_a_take_down_of_the_night_is_never_undone_by_a_join(kind, with_piece, tmp_path):
    root = make_root(tmp_path)
    if not with_piece:
        (root / SOUNDTRACK_PATH).unlink()
    store = with_take_down(f"withdrawn:{DAY}", kind, track="https://www.jamendo.com/track/1000001", maker="Sample Ensemble")
    if kind == "music_withdrawn":
        silent_page(root, store)
    else:
        assert handover.join(DAY, store, root) == "withdrawn" and listen_files(root) == []
    assert_refused(root, "withdrawn", store)


def test_a_take_down_of_all_of_jamendo_stops_a_night_with_a_jamendo_piece(tmp_path):
    store = with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn")
    root = make_root(tmp_path)
    silent_page(root, store)
    assert_refused(root, "source_withdrawn", store)


def test_a_take_down_of_all_of_jamendo_leaves_a_night_without_music_alone(tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    store = with_take_down("withdrawn:all-jamendo", "all_jamendo_withdrawn")
    store.records[f"soundtrack:{DAY}"] = {"kind": "soundtrack", "date": DAY, "reason": "none_fits"}
    answer = handover.join(DAY, store, root)
    assert isinstance(answer, list) and json.loads((root / answer[0]).read_text(encoding="utf-8"))["piece"] is None


@pytest.mark.parametrize("run_id", [f"withdrawn:{DAY}", "withdrawn:all-jamendo"])
def test_a_take_down_that_cannot_be_read_touches_nothing(run_id, tmp_path):
    class Silent(FakeStore):
        def load_run_record(self, key):
            if key == run_id:
                raise RuntimeError("private text")
            return super().load_run_record(key)

    assert_refused(make_root(tmp_path), "no_answer", Silent(store_with().records))


CLIENT_ID = "q7x2m9k4"


@pytest.mark.parametrize("mark", [CLIENT_ID, CLIENT_ID.upper(), "x" + CLIENT_ID + "x", "%71" + CLIENT_ID[1:], "%2571" + CLIENT_ID[1:]])
def test_a_recording_address_that_holds_the_client_id_is_refused_before_anything_is_written(mark, tmp_path, monkeypatch):
    monkeypatch.setenv("JAMENDO_CLIENT_ID", CLIENT_ID)
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url=listen_records.night()["recording"]["address"] + "&from=" + mark)
    monkeypatch.setattr(handover, "_write", lambda *_: pytest.fail("a file was written"))
    assert_refused(root, "record_refused")


@pytest.mark.parametrize("mark", ["app-a1b2c3", "APP-A1B2C3", "app%2Da1b2c3", "app%252Da1b2c3", "%61pp-7"])
def test_a_recording_address_with_the_form_of_the_account_mark_is_refused_even_without_the_variable(mark, tmp_path, monkeypatch):
    monkeypatch.delenv("JAMENDO_CLIENT_ID", raising=False)
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url=listen_records.night()["recording"]["address"] + "&from=" + mark)
    monkeypatch.setattr(handover, "_write", lambda *_: pytest.fail("a file was written"))
    assert_refused(root, "record_refused")


@pytest.mark.parametrize("mark", ["a%2Fb", "application", "app_1", "app-", "app-a%2Fb", "my-app-1", "ap-p1"])
def test_a_recording_address_with_another_mark_is_kept_without_the_variable(mark, tmp_path, monkeypatch):
    monkeypatch.delenv("JAMENDO_CLIENT_ID", raising=False)
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url=listen_records.night()["recording"]["address"] + "&from=" + mark)
    assert isinstance(handover.join(DAY, store_with(), root), list)


def test_a_recording_address_with_another_mark_is_kept_whatever_the_client_id(tmp_path, monkeypatch):
    monkeypatch.setenv("JAMENDO_CLIENT_ID", CLIENT_ID)
    root = make_root(tmp_path)
    change_file(root, RECORDING_PATH, stream_url=listen_records.night()["recording"]["address"] + "&from=a%2Fb")
    assert isinstance(handover.join(DAY, store_with(), root), list)


FULL_WIDTH = chr(0xFF0F)
PRIVATE = ["/home/someone/x", "See %2Fhome%2Fsomeone", "See %252Fhome%252Fsomeone", "See %25252Fhome%25252Fsomeone", "file://x",
           "C:" + chr(92) + "x", "ghp_" + "a" * 24, "github_pat_" + "a" * 24, "avery@example.org", "avery%40example.org", "/var/folders/ab/cd",
           FULL_WIDTH + "home" + FULL_WIDTH + "someone", "&#47;home&#47;someone", "&#x2F;home&#x2f;someone", "&sol;home&sol;someone",
           "%26sol;home%26sol;someone", "sk-ant-" + "a" * 24, "AKIA" + "A" * 16, "xoxb-" + "1" * 12 + "-" + "a" * 12, "lin_api_" + "a" * 30,
           "/root/x", "See %2Froot%2Fx"]
# Titles, makers and photographers' names may say "@name"; all other text may not.
HANDLES = ["@someone", "Thanks to @some_one.x", "(@someone)", "with%20%40someone", "see.@someone", "see-@someone"]


@pytest.mark.parametrize("text", ["Live @Home", "Jane Doe @janedoe", "Jane Doe (@janedoe)", "@band"])
@pytest.mark.parametrize("where", ["name", "title", "maker"])
def test_a_title_a_maker_and_a_name_may_say_at_a_name(text, where, tmp_path):
    root = make_root(tmp_path)
    if where == "name":
        change_entry(root, unsplash_photographer=text)
    else:
        change_file(root, SOUNDTRACK_PATH, **{where: text})
    assert isinstance(handover.join(DAY, store_with(), root), list)


@pytest.mark.parametrize("text", HANDLES)
def test_every_other_text_keeps_the_handle_check(text, tmp_path):
    from src.zeitgeist.soundtrack import private_text

    assert private_text({"phrase": text}) and private_text({"lines": [{"text": text}]}) and private_text({"credit": text})
    assert not private_text({"title": text, "maker": text, "name": text})



@pytest.mark.parametrize("title", ["Me@Home", "Rock @ Night", "Radio 2@x", "Live @2x", "Back @ 5", "Fish@Chips Remix", "Done @"])
def test_a_title_with_an_at_sign_that_is_not_the_form_of_a_handle_is_kept(title, tmp_path):
    root = make_root(tmp_path)
    change_file(root, SOUNDTRACK_PATH, title=title)
    assert isinstance(handover.join(DAY, store_with(), root), list)


@pytest.mark.parametrize("text", PRIVATE)
@pytest.mark.parametrize("where", ["name", "title"])
def test_a_private_text_is_found_before_anything_is_written(text, where, tmp_path, monkeypatch):
    root = make_root(tmp_path)
    if where == "title":
        change_file(root, SOUNDTRACK_PATH, title=text)
    else:
        change_entry(root, unsplash_photographer=text)
    monkeypatch.setattr(handover, "_write", lambda *_: pytest.fail("a file was written"))
    assert_refused(root, "private_text")


def change_entry(root, **changes):
    """Change the newest entry of the feed."""
    feed = json.loads((root / "data/pulse_feed.json").read_text(encoding="utf-8"))
    feed["entries"][-1].update(changes)
    (root / "data/pulse_feed.json").write_text(json.dumps(feed), encoding="utf-8")


def written(root, store=None):
    answer = handover.join(DAY, store or store_with(), root)
    assert isinstance(answer, list), answer
    return json.loads((root / answer[0]).read_text(encoding="utf-8"))


def test_the_five_public_values_come_from_the_feed(tmp_path):
    root = make_root(tmp_path, "S1_SLEEVE")
    change_entry(root, artwork_title="Candle", gloss="One flame left on for a late guest", unsplash_photographer="Robin Sample",
                 unsplash_profile_url="https://unsplash.com/@robinsample", artwork_url="https://unsplash.com/photos/anotherid")
    change_file(root, SOUNDTRACK_PATH, word="Candle")
    half = half_of("S1_SLEEVE")
    half["lines"]["phrase"][1]["words"] = 5
    record = written(root, store_with(half))
    assert (record["word"], record["phrase"], record["lines"]["word"]["text"]) == ("Candle", "One flame left on for a late guest", "Candle")
    assert [line["text"] for line in record["lines"]["phrase"]] == ["One flame left", "on for a late guest"]
    assert {name: record["photo"][name] for name in ("name", "profile", "page")} == {
        "name": "Robin Sample", "profile": "https://unsplash.com/@robinsample", "page": "https://unsplash.com/photos/anotherid"}
    assert "alt" not in record and read_night(record).alt == "The photograph for Candle, by Robin Sample."


@pytest.mark.parametrize("words", [6, 8, 0, -7, 7.0, True, "7", None, [7]])
def test_word_counts_that_do_not_add_up_to_the_phrase_give_no_page(words, tmp_path):
    half = half_of()
    half["lines"]["phrase"][0]["words"] = words
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


def test_a_line_without_words_gives_no_page(tmp_path):
    half = half_of("S1_SLEEVE")
    half["lines"]["phrase"][0]["words"], half["lines"]["phrase"][1]["words"] = 0, 7
    assert_refused(make_root(tmp_path, "S1_SLEEVE"), "record_refused", store_with(half))


NO_BREAK, THIN = chr(0xA0), chr(0x2009)


def test_every_other_space_becomes_one_plain_space_before_writing(tmp_path):
    root = make_root(tmp_path)
    change_entry(root, gloss=f"A light{NO_BREAK}kept for  whoever{THIN} comes late.", unsplash_photographer=f" Avery{NO_BREAK}{NO_BREAK}Example")
    change_file(root, SOUNDTRACK_PATH, title=f"The{THIN}Door  Left Open", maker=f"Sample{NO_BREAK}Ensemble")
    record = written(root)
    assert (record["phrase"], record["photo"]["name"], record["piece"]["title"], record["piece"]["maker"]) == (
        "A light kept for whoever comes late.", "Avery Example", "The Door Left Open", "Sample Ensemble")


def test_a_piece_with_the_word_in_other_letters_is_another_edition_s(tmp_path):
    root = make_root(tmp_path)
    change_file(root, SOUNDTRACK_PATH, word="LANTERN")
    assert_refused(root, "no_piece")


def test_a_title_with_a_colon_and_a_quotation_mark_is_no_private_path(tmp_path):
    root = make_root(tmp_path)
    change_file(root, SOUNDTRACK_PATH, title='Prelude:"x"')
    assert isinstance(handover.join(DAY, store_with(), root), list)


def test_the_record_is_built_in_one_order_with_four_places(tmp_path):
    half = half_of("S1_FRAME")
    half["height"], half["lines"]["word"]["x"] = 800.00001234567, 599.12345678
    turned = json.loads(json.dumps(half), object_pairs_hook=lambda pairs: dict(reversed(pairs)))
    written = []
    for name, value in (("one", half_of("S1_FRAME") | {"height": 800, "lines": half["lines"]}), ("two", turned)):
        (tmp_path / name).mkdir()
        root = make_root(tmp_path / name, "S1_FRAME")
        written.append((root / handover.join(DAY, store_with(value), root)[0]).read_bytes())
    assert written[0] == written[1] and b"599.1235" in written[0] and b"599.12345" not in written[0]


def bound(root, plate):
    (root / "assets/daily_pulse_light.webp").write_bytes(plate)
    bind_plates(root)


@pytest.mark.parametrize("form", [b"VP8 ", b"VP8L"])
def test_a_plate_that_is_only_a_text_is_refused(form, tmp_path):
    text = b"the text of a post, 32 bytes long"[:32]
    root = make_root(tmp_path)
    bound(root, b"RIFF" + struct.pack("<I", 12 + len(text)) + b"WEBP" + form + struct.pack("<I", len(text)) + text)
    assert_refused(root, "no_plate")


def test_a_write_that_fails_leaves_no_temporary_file(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    monkeypatch.setattr(handover.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    assert_refused(root, "not_written")


def complete_record(**changes):
    return {**listen_records.night("S1_PLATE", DAY), **changes}


def test_a_record_has_the_piece_and_the_recording_or_neither():
    assert handover.check_record(complete_record(piece=None, recording=None)).piece is None
    for name in ("piece", "recording"):
        with pytest.raises(ValueError):
            handover.check_record(complete_record(**{name: None}))


@pytest.mark.parametrize("value", ["A whole post could stand here.", PUBLICATION[:-1], PUBLICATION + "0", PUBLICATION.upper(),
                                   PUBLICATION + "\n", "g" * 20, "", None, 5, [PUBLICATION]])
def test_a_publication_id_is_twenty_hexadecimal_characters(value):
    handover.check_record(complete_record())
    with pytest.raises(ValueError):
        handover.check_record(complete_record(publication_id=value))


@pytest.mark.parametrize("change", [
    {"date": "2030-02-02"}, {"publication_id": "f" * 20},
    {"files": {"assets/daily_pulse_light.webp": "0" * 64, "assets/daily_pulse_dark.webp": hashlib.sha256(DARK).hexdigest()}},
    {"files": {"assets/daily_pulse_light.webp": hashlib.sha256(LIGHT).hexdigest(), "assets/daily_pulse_dark.webp": "0" * 64}},
    {"files": {}}, {"files": None},
])
def test_plates_of_another_night_are_refused(change, tmp_path):
    root = make_root(tmp_path)
    bind_plates(root, **change)
    assert_refused(root, "no_plate")


@pytest.mark.parametrize("content", [None, "{", "[]", "[" * 20000])
def test_plates_without_a_readable_manifest_are_refused(content, tmp_path):
    root = make_root(tmp_path)
    (root / "assets/pulse_manifest.json").unlink()
    if content is not None:
        (root / "assets/pulse_manifest.json").write_text(content, encoding="utf-8")
    assert_refused(root, "no_plate")


def test_a_plate_that_is_a_link_is_refused(tmp_path):
    root = make_root(tmp_path)
    plate = root / "assets/daily_pulse_light.webp"
    plate.rename(root / "elsewhere.webp")
    plate.symlink_to(root / "elsewhere.webp")
    assert_refused(root, "no_plate")


class BrokenStore:
    def load_run_record(self, run_id):
        raise RuntimeError("private text")


class HalfBrokenStore(FakeStore):
    """The first question is answered, the second is not."""

    def __init__(self):
        super().__init__({})
        self.asked = 0

    def load_run_record(self, run_id):
        self.asked += 1
        if self.asked > 1:
            raise TimeoutError("private text")


@pytest.mark.parametrize("store", [BrokenStore(), HalfBrokenStore()])
def test_a_store_that_does_not_answer_touches_nothing(store, tmp_path):
    root = make_root(tmp_path)
    old_files(root)
    (root / f"data/listen/{DAY}.json.tmp").write_text("half", encoding="utf-8")
    assert_refused(root, "no_answer", store)


@pytest.mark.parametrize("name", ["_feed", "_attempt", "_write"])
def test_an_error_in_any_step_gives_the_same_reason(name, tmp_path, monkeypatch):
    def fail(*_):
        raise RuntimeError("private text")
    monkeypatch.setattr(handover, name, fail)
    assert_refused(make_root(tmp_path), "not_written")


@pytest.mark.parametrize("day", [None, 5, ["2030-02-03"]])
def test_a_date_that_is_not_text_is_a_bad_date(day, tmp_path):
    assert handover.join(day, store_with(), make_root(tmp_path)) == "bad_date"


def test_a_file_where_the_folder_should_be_is_not_written(tmp_path):
    root = make_root(tmp_path)
    (root / "data/listen").write_text("x", encoding="utf-8")
    assert handover.join(DAY, store_with(), root) == "not_written"


def test_only_known_reasons_of_the_half_are_passed_on(tmp_path):
    root = make_root(tmp_path)
    source = "".join(open(module.__file__, encoding="utf-8").read() for module in (listen_handover, edition_lines))
    known = {*re.findall(r'(?:NoHalf|Unmeasurable)\("([a-z_]+)"\)', source), "failed"}
    assert len(known) > 5
    for reason in known:
        assert_refused(root, reason, FakeStore({f"listen:{DAY}": document(None, reason=reason)}))
    for reason in ("The text of a post", "no_photograph\n", "NO_TEXT"):
        assert_refused(root, "other", FakeStore({f"listen:{DAY}": document(None, reason=reason)}))


def test_the_next_written_night_removes_what_a_crash_left(tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir()
    for name in (f"{DAY}.webp.tmp", "2030-02-02-dark.webp.tmp", "2030-02-02.json.tmp", "notes.tmp"):
        (folder / name).write_text("half", encoding="utf-8")
        os.utime(folder / name, (1, 1))  # an earlier run, long ago
    answer = handover.join(DAY, store_with(), root)
    assert [name for name in listen_files(root) if name.endswith(".tmp")] == ["notes.tmp"]
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]


def test_a_join_never_deletes_another_night(tmp_path):
    root = make_root(tmp_path)
    old_files(root, "2020-01-01")
    assert len(handover.join(DAY, store_with(), root)) == 3 and len(listen_files(root)) == 6


@pytest.mark.parametrize("done", range(6))
def test_a_crash_at_any_step_leaves_the_old_night_or_one_that_the_checks_refuse(done, tmp_path, monkeypatch):
    from scripts import export_public_release as export

    root = make_root(tmp_path)
    handover.join(DAY, store_with(), root)
    before = snapshot(root)
    for name, colour in (("light", "#336699"), ("dark", "#993366")):
        (root / f"assets/daily_pulse_{name}.webp").write_bytes(webp(colour))
    bind_plates(root)
    steps = []

    def stopping(real):
        def step(*arguments):
            if len(steps) == done:
                raise KeyboardInterrupt
            steps.append(1)
            return real(*arguments)
        return step
    monkeypatch.setattr(handover.os, "replace", stopping(os.replace))
    monkeypatch.setattr(handover.os, "open", stopping(os.open))
    with pytest.raises(KeyboardInterrupt):
        handover.join(DAY, store_with(), root)
    monkeypatch.undo()
    after = {name: content for name, content in snapshot(root).items() if not name.endswith(".tmp")}
    assert set(after) == set(before) and after[f"{DAY}.json"] == before[f"{DAY}.json"]
    feed = {DAY: feed_entry(listen_records.night("S1_PLATE", DAY))}
    left = export.check_listening_files(root, {f"data/listen/{name}": {} for name in after}, feed)
    assert after == before if done <= 3 else left == {DAY: "wrong_file"}


def halves_with_something_missing():
    whole = document(half_of("S1_FRAME"))
    for key in whole:
        if key not in {"written_at", "reason"}:
            yield "document without " + key, {name: value for name, value in whole.items() if name != key}
    for key in whole["half"]:
        yield "half without " + key, {**whole, "half": {name: value for name, value in whole["half"].items() if name != key}}
    for key in whole["half"]["lines"]["word"]:
        cut_short = json.loads(json.dumps(whole))
        del cut_short["half"]["lines"]["word"][key]
        yield "line without " + key, cut_short
    yield "cut JSON", json.dumps(whole)[:200]
    yield "cut half", {**whole, "half": json.dumps(whole["half"])[:200]}
    yield "empty", {}


@pytest.mark.parametrize("name, saved", list(halves_with_something_missing()))
def test_half_a_document_touches_nothing(name, saved, tmp_path):
    root = make_root(tmp_path, "S1_FRAME")
    old_files(root)
    before = snapshot(root)
    assert handover.join(DAY, FakeStore({f"listen:{DAY}": saved}), root) in {"no_half", "stale_edition", "record_refused"}
    assert snapshot(root) == before


@pytest.mark.parametrize("run_id", [f"soundtrack:{DAY}", f"listen:{DAY}", f"withdrawn:{DAY}", "withdrawn:all-jamendo"])
@pytest.mark.parametrize("error", [SystemExit, KeyboardInterrupt])
def test_a_store_that_ends_the_program_inside_the_join_touches_nothing(run_id, error, tmp_path):
    class Ending(FakeStore):
        def load_run_record(self, key):
            if key == run_id:
                raise error("private text")
            return super().load_run_record(key)

    root = make_root(tmp_path)
    old_files(root)
    before = snapshot(root)
    try:
        answer = handover.join(DAY, Ending(store_with().records), root)
    except KeyboardInterrupt:
        answer = "interrupted"  # an interrupt is the person's, and ends the program at once
    assert answer in {"no_answer", "interrupted"} and snapshot(root) == before


def test_an_old_temporary_file_is_replaced_and_a_link_in_its_place_is_never_followed(tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir(parents=True)
    outside = tmp_path / "outside.txt"
    outside.write_text("kept")
    (folder / f"{DAY}.json.tmp").symlink_to(outside)
    (folder / f"{DAY}.webp.tmp").write_bytes(b"left by a crash")
    for path in folder.glob("*.tmp"):
        os.utime(path, (1, 1), follow_symlinks=False)  # long ago
    written(root)
    assert outside.read_text() == "kept"
    assert listen_files(root) == [f"{DAY}-dark.webp", f"{DAY}.json", f"{DAY}.webp"]
    assert not (folder / f"{DAY}.json").is_symlink() and (folder / f"{DAY}.webp").read_bytes() == LIGHT


def test_each_run_has_temporary_names_of_its_own_and_leaves_those_of_a_run_that_is_still_going(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir(parents=True)
    (folder / f"{DAY}.json.0123456789abcdef.tmp").write_bytes(b"another run, now")
    seen = []
    real = os.replace
    monkeypatch.setattr(handover.os, "replace", lambda source, target: (seen.append(os.path.basename(source)), real(source, target))[1])
    written(root)
    written(root)
    assert len(seen) == 6 and len(set(seen)) == 6 and all(name.endswith(".tmp") for name in seen)
    assert (folder / f"{DAY}.json.0123456789abcdef.tmp").read_bytes() == b"another run, now"
    assert listen_files(root) == [f"{DAY}-dark.webp", f"{DAY}.json", f"{DAY}.json.0123456789abcdef.tmp", f"{DAY}.webp"]


def test_a_temporary_file_that_cannot_be_removed_never_turns_a_complete_write_into_a_failure(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir(parents=True)
    (folder / f"{DAY}.webp.tmp").write_bytes(b"left by a crash")
    os.utime(folder / f"{DAY}.webp.tmp", (1, 1))

    def refuse(self, *args, **kwargs):
        raise PermissionError("private text")
    monkeypatch.setattr(type(folder), "unlink", refuse)
    answer = handover.join(DAY, store_with(), root)
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]
    assert (folder / f"{DAY}.webp").read_bytes() == LIGHT


def test_an_import_that_fails_gives_the_answer_line_and_nothing_else():
    code = ("import runpy, sys\n"
            "sys.modules['src.sound.handover'] = None\n"
            "sys.argv = ['write_listen_record.py', sys.argv[1]]\n"
            "runpy.run_path('scripts/write_listen_record.py', run_name='__main__')\n")
    result = subprocess.run([sys.executable, "-B", "-c", code, DAY], cwd=write_listen_record.ROOT, capture_output=True, text=True, timeout=60)
    assert (result.stdout, result.stderr, result.returncode) == ("not_written\n", "", 1)


@pytest.fixture(autouse=True)
def listening_page_switch_on(monkeypatch):
    """The command reads the switch itself; the tests of this file run it as it is when the switch is on."""
    monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", "1")


@pytest.mark.parametrize("switch", [None, "0", "", "true"])
def test_the_command_writes_nothing_and_says_so_while_the_switch_is_off(switch, tmp_path, monkeypatch, capsys):
    if switch is None:
        monkeypatch.delenv("ZEITGEIST_LISTEN_PAGE")
    else:
        monkeypatch.setenv("ZEITGEIST_LISTEN_PAGE", switch)
    root = make_root(tmp_path)
    old_files(root)
    before = snapshot(root)
    monkeypatch.setattr(write_listen_record, "ROOT", root)
    monkeypatch.setattr(handover, "join", lambda *_: pytest.fail("the join ran"))
    assert write_listen_record.main([DAY], store_with()) == 1
    assert capsys.readouterr().out == "switch_off\n" and snapshot(root) == before


def loud_store(error):
    """The code of a store that writes private text in every way it can, and then raises."""
    return ("import logging, os, subprocess, sys\n"
            "from scripts import write_listen_record as command\n"
            "class Store:\n"
            "    def load_run_record(self, run_id):\n"
            "        print('private text'); print('private text', file=sys.stderr)\n"
            "        os.write(1, b'private text'); os.write(2, b'private text')\n"
            "        logging.getLogger('store').error('private text')\n"
            "        subprocess.run([sys.executable, '-c', 'print(\"private text\")'])\n"
            f"        raise {error}('private text')\n"
            "command.ROOT = command.Path(sys.argv[1])\n"
            "raise SystemExit(command.main([sys.argv[2]], Store()))\n")


@pytest.mark.parametrize("error", ["RuntimeError", "SystemExit", "KeyboardInterrupt"])
def test_the_command_prints_one_fixed_word_whatever_the_store_does(error, tmp_path):
    root = make_root(tmp_path)
    old_files(root)
    before = snapshot(root)
    result = subprocess.run([sys.executable, "-B", "-c", loud_store(error), str(root), DAY], cwd=write_listen_record.ROOT,
                            capture_output=True, text=True)
    assert result.stdout in {"no_answer\n", "not_written\n"} and result.stderr == "" and result.returncode == 1
    assert snapshot(root) == before


def test_the_command_does_not_run_on_the_local_store(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STATE_STORE_BACKEND", raising=False)
    monkeypatch.setattr(write_listen_record, "ROOT", make_root(tmp_path))
    monkeypatch.setattr(handover, "join", lambda *_: pytest.fail("the join ran"))
    assert write_listen_record.main([DAY]) == 1
    assert capsys.readouterr().out == "local_store\n"


def late_text_child(marker):
    """The real command, with a store whose join prints later in every way that Python and C allow."""
    return ("import atexit, ctypes, runpy, sys, threading, time\n"
            "import src.state_store as state_store\n"
            "from src.sound import handover\n"
            f"MARK = {marker!r}\n"
            "WAY = sys.argv[2]\n"
            "class Late:\n"
            "    def __del__(self):\n"
            "        print(MARK); print(MARK, file=sys.stderr)\n"
            "def later():\n"
            "    time.sleep(0.5)\n"
            "    print(MARK, flush=True); print(MARK, file=sys.stderr, flush=True)\n"
            "def loud_join(day, store, root):\n"
            "    if WAY == 'thread':\n"
            "        threading.Thread(target=later).start()\n"
            "    if WAY == 'atexit':\n"
            "        atexit.register(lambda: print(MARK))\n"
            "    if WAY == 'finaliser':\n"
            "        handover.kept = Late()\n"
            "    if WAY == 'buffered C output':\n"
            "        ctypes.CDLL(None).printf(MARK.encode())\n"
            "    return ['data/listen/one.json', 'data/listen/two.webp']\n"
            "handover.join = loud_join\n"
            "state_store.get_state_store = lambda **_: object.__new__(state_store.FirestoreStateStore)\n"
            "sys.argv = ['write_listen_record.py', sys.argv[1]]\n"
            "runpy.run_path('scripts/write_listen_record.py', run_name='__main__')\n")


@pytest.mark.parametrize("way", ["thread", "atexit", "finaliser", "buffered C output"])
def test_the_command_prints_nothing_late_whatever_the_way_of_the_store(way):
    marker = "private text from a store"
    result = subprocess.run([sys.executable, "-B", "-c", late_text_child(marker), DAY, way], cwd=write_listen_record.ROOT,
                            capture_output=True, text=True, timeout=60)
    assert result.stdout == "data/listen/one.json\ndata/listen/two.webp\n"
    assert result.stderr == "" and result.returncode == 0
