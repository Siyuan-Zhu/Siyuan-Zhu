"""The join of the listening page: the recording file, the half, the checks and the public files."""
import hashlib
import io
import json
import os
import logging
import re
import struct
import sys
from datetime import date, timedelta

from PIL import Image

import pytest

from scripts import write_listen_record
from src.sound import handover
from src.sound.edition import read_night
from src.zeitgeist import listen_handover
from src.zeitgeist.plate import edition_lines
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH, read_recording, validate_recording
from tests import listen_records

RECORDING = {
    "schema_version": 1, "date": "2030-02-03", "url": "https://www.jamendo.com/track/1000001/the-door-left-open",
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
PUBLICATION = "0123456789abcdef0123"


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


def half_of(template="S1_PLATE"):
    night = listen_records.public_night(template, DAY)
    return {key: value for key, value in night.items() if key not in {"piece", "recording", "plates"}}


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
    night = listen_records.public_night(template, DAY)
    (tmp_path / "data").mkdir()
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/daily_pulse_light.webp").write_bytes(LIGHT)
    (tmp_path / "assets/daily_pulse_dark.webp").write_bytes(DARK)
    bind_plates(tmp_path)
    (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [
        {"date": "2030-02-02", "publication_id": "f" * 20}, {"date": DAY, "publication_id": PUBLICATION}]}), encoding="utf-8")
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


def assert_refused(root, reason, store=None):
    assert handover.join(DAY, store or store_with(), root) == reason
    assert listen_files(root) == []


def test_a_matching_night_writes_the_record_and_both_plates(tmp_path):
    root = make_root(tmp_path)
    answer = handover.join(DAY, store_with(), root)
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]
    record = json.loads((root / answer[0]).read_text(encoding="utf-8"))
    expected = listen_records.public_night("S1_PLATE", DAY)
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


def test_another_publication_is_stale_and_its_record_and_plates_go(tmp_path):
    root = make_root(tmp_path)
    feed_with(root, (DAY, "f" * 20))
    folder = root / "data/listen"
    folder.mkdir()
    for name in (f"{DAY}.json", f"{DAY}.webp", f"{DAY}-dark.webp", "2030-02-02.json"):
        (folder / name).write_text("old", encoding="utf-8")
    assert handover.join(DAY, store_with(), root) == "stale_edition"
    assert listen_files(root) == ["2030-02-02.json"]


def test_a_missing_piece_gives_no_piece(tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "no_piece")


@pytest.mark.parametrize("change", [{"date": "2030-02-02"}, {"word": "Another"}])
def test_a_piece_of_another_edition_gives_no_piece(change, tmp_path):
    root = make_root(tmp_path)
    change_file(root, SOUNDTRACK_PATH, **change)
    assert_refused(root, "no_piece")


@pytest.mark.parametrize("change", [{"date": "2030-02-02"}, {"url": "https://www.jamendo.com/track/9/other"}])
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


def test_five_phrase_lines_give_too_many_lines(tmp_path):
    half = half_of("S1_WALL")
    half["lines"]["phrase"] = [dict(half["lines"]["phrase"][0], text=word) for word in ("A", "light", "kept", "for", "whoever")]
    half["phrase"] = "A light kept for whoever"
    assert_refused(make_root(tmp_path, "S1_WALL"), "too_many_lines", store_with(half))


def test_a_font_outside_the_page_gives_unknown_font(tmp_path):
    half = half_of()
    half["lines"]["word"]["font"] = "other"
    assert_refused(make_root(tmp_path), "unknown_font", store_with(half))


def test_a_weak_colour_is_refused_by_the_page_reader(tmp_path):
    half = half_of()
    half["colours"]["light"]["quiet"] = half["colours"]["light"]["bg"]
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


@pytest.mark.parametrize("template, where", [
    ("S1_PLATE", ()), ("S1_PLATE", ("lines",)), ("S1_PLATE", ("lines", "word")), ("S1_PLATE", ("lines", "phrase", 0)),
    ("S1_PLATE", ("colours",)), ("S1_PLATE", ("colours", "light")), ("S1_PLATE", ("colours", "dark")),
    ("S1_PLATE", ("photo",)), ("S1_FRAME", ("ink",)),
])
def test_an_extra_key_at_any_level_is_refused(template, where, tmp_path):
    half = half_of(template)
    node = half
    for key in where:
        node = node[key]
    node["extra"] = "private text"
    assert_refused(make_root(tmp_path, template), "record_refused", store_with(half))


def test_a_half_that_already_holds_the_piece_is_refused(tmp_path):
    half = {**half_of(), "piece": listen_records.public_night()["piece"]}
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


def test_files_older_than_a_year_go_and_the_rest_stay(tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir()
    today = date.fromisoformat(DAY)
    old, edge = (today - timedelta(days=366)).isoformat(), (today - timedelta(days=365)).isoformat()
    for stamp in (old, edge):
        for name in (f"{stamp}.json", f"{stamp}.webp", f"{stamp}-dark.webp"):
            (folder / name).write_text("x", encoding="utf-8")
    (folder / "notes.txt").write_text("x", encoding="utf-8")
    handover.join(DAY, store_with(), root)
    assert listen_files(root) == sorted([f"{DAY}.json", f"{DAY}.webp", f"{DAY}-dark.webp", f"{edge}.json", f"{edge}.webp",
                                         f"{edge}-dark.webp", "notes.txt"])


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
        {"date": day, "publication_id": publication} for day, publication in entries]}), encoding="utf-8")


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


@pytest.mark.parametrize("half, reason", [(None, "no_photograph"), (None, None), ("piece", None)])
def test_every_refusal_of_the_newest_night_deletes_its_old_files(half, reason, tmp_path):
    root = make_root(tmp_path)
    old_files(root)
    value = {**half_of(), "piece": 1} if half == "piece" else None
    store = FakeStore({f"listen:{DAY}": document(value, reason=reason)})
    assert handover.join(DAY, store, root) in {"no_photograph", "no_half", "record_refused"}
    assert listen_files(root) == []


def test_a_missing_piece_deletes_the_old_files_of_the_newest_night(tmp_path):
    root = make_root(tmp_path)
    old_files(root)
    (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "no_piece")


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
    assert handover.join(DAY, store_with(half), root) in {"record_refused", "unknown_font"}
    assert listen_files(root) == []


def test_ink_outside_the_photo_layouts_is_refused(tmp_path):
    half = half_of("S1_PLATE")
    half["ink"] = {"word": "#ffffff", "phrase": "#ffffff", "stop": "#ffffff"}
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


def test_a_photo_layout_without_ink_is_refused(tmp_path):
    half = half_of("S1_FRAME")
    half["ink"] = None
    assert_refused(make_root(tmp_path, "S1_FRAME"), "record_refused", store_with(half))


def test_prune_leaves_names_that_are_not_a_night_and_deletes_old_nights(tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir()
    keep = ["2020-01-01-notes.json", "2020-01-01.backup.json", "2020-01-01x.webp", "2020-01-01.tmp", "README.json", "2020-13-01.json"]
    for name in keep + ["2020-01-01.json", "2020-01-01.webp", "2020-01-01-dark.webp"]:
        (folder / name).write_text("x", encoding="utf-8")
    handover.join(DAY, store_with(), root)
    assert set(listen_files(root)) == set(keep) | {f"{DAY}.json", f"{DAY}.webp", f"{DAY}-dark.webp"}


def test_prune_does_not_follow_links_or_stop_at_a_folder(tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir()
    victim = tmp_path / "victim"
    victim.write_text("keep", encoding="utf-8")
    (folder / "2020-01-01.json").symlink_to(victim)
    (folder / "2020-01-02.json").mkdir()
    (folder / "2020-01-03.json").write_text("x", encoding="utf-8")
    assert isinstance(handover.join(DAY, store_with(), root), list)
    assert victim.read_text() == "keep" and (folder / "2020-01-01.json").is_symlink() and (folder / "2020-01-02.json").is_dir()
    assert not (folder / "2020-01-03.json").exists()


def test_a_prune_error_never_loses_the_night(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    old_files(root, "2020-01-01")
    monkeypatch.setattr(handover, "_prune", lambda *args: (_ for _ in ()).throw(PermissionError("no")))
    answer = handover.join(DAY, store_with(), root)
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp"]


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


def test_a_crash_before_the_record_leaves_no_record_and_no_old_one(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    old_files(root)
    real = os.replace

    def replace(source, target, *args):
        if str(target).endswith(".json"):
            raise OSError("crash")
        return real(source, target, *args)
    monkeypatch.setattr(handover.os, "replace", replace)
    assert handover.join(DAY, store_with(), root) == "not_written"
    assert not (root / f"data/listen/{DAY}.json").exists()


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
    assert answer == "no_feed" and answer.removed == []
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


@pytest.mark.parametrize("template", listen_records.TEMPLATES)
@pytest.mark.parametrize("reason", ["no_title_fits", "timeout"])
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
    store_with(), with_choice("started"), with_choice("chosen"), with_choice("publish_failed"), with_choice("withdrawn"),
    with_choice(None), with_choice(""), with_choice("no_title_fits", date="2030-02-02"), with_choice("no_title_fits", kind="other"),
])
def test_a_missing_piece_is_never_taken_for_a_night_without_music(store, tmp_path):
    root = make_root(tmp_path)
    (root / SOUNDTRACK_PATH).unlink()
    assert_refused(root, "no_piece", store)


@pytest.mark.parametrize("silent", [True, False])
def test_a_half_of_another_date_is_refused(silent, tmp_path):
    store = with_choice("no_title_fits" if silent else "chosen")
    store.records[f"listen:{DAY}"] = document({**half_of(), "date": "2030-02-02"})
    assert_refused(make_root(tmp_path), "record_refused", store)


@pytest.mark.parametrize("text", ["/home/someone/x", "See %2Fhome%2Fsomeone", "See %252Fhome%252Fsomeone", "See %25252Fhome%25252Fsomeone",
                                  "file://x", "C:" + chr(92) + "x", "ghp_" + "a" * 24])
@pytest.mark.parametrize("where", ["alt", "name", "title"])
def test_a_private_text_is_found_before_anything_is_written(text, where, tmp_path, monkeypatch):
    root, half = make_root(tmp_path), half_of()
    if where == "title":
        change_file(root, SOUNDTRACK_PATH, title=text)
    else:
        (half if where == "alt" else half["photo"])[where] = text
    monkeypatch.setattr(handover, "_put", lambda *_: pytest.fail("a file was written"))
    assert_refused(root, "private_text", store_with(half))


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
    return {**listen_records.public_night("S1_PLATE", DAY), "publication_id": PUBLICATION, **changes}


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
    answer = handover.join(DAY, store, root)
    assert answer == "no_answer" and answer.removed == [] and len(listen_files(root)) == 4


def test_the_command_prints_one_fixed_word_when_the_store_fails(tmp_path, monkeypatch, capfd):
    from src import state_store

    class Loud:
        def load_run_record(self, run_id):
            print("private text")
            print("private text", file=sys.stderr)
            logging.getLogger("store").error("private text")
            raise RuntimeError("private text")

    def fail(**_):
        raise RuntimeError("private text")
    monkeypatch.setattr(write_listen_record, "ROOT", make_root(tmp_path))
    assert write_listen_record.main([DAY], Loud()) == 1
    assert capfd.readouterr() == ("no_answer\n", "")
    monkeypatch.setattr(state_store, "get_state_store", fail)
    assert write_listen_record.main([DAY]) == 1
    assert capfd.readouterr() == ("not_written\n", "")


@pytest.mark.parametrize("name", ["_feed", "_clean", "_remove"])
def test_an_error_in_any_step_gives_the_same_reason(name, tmp_path, monkeypatch):
    def fail(*_):
        raise RuntimeError("private text")
    monkeypatch.setattr(handover, name, fail)
    assert handover.join(DAY, FakeStore({}), make_root(tmp_path)) == "not_written"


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


@pytest.mark.parametrize("store", [store_with(), FakeStore({})])
def test_the_next_join_removes_what_a_crash_left(store, tmp_path):
    root = make_root(tmp_path)
    folder = root / "data/listen"
    folder.mkdir()
    for name in (f"{DAY}.webp.tmp", "2030-02-02-dark.webp.tmp", "2030-02-02.json.tmp", "notes.tmp"):
        (folder / name).write_text("half", encoding="utf-8")
    answer = handover.join(DAY, store, root)
    assert [name for name in listen_files(root) if name.endswith(".tmp")] == ["notes.tmp"]
    # A temporary file was never in the repository, so nobody has to push its removal.
    assert not [path for path in (answer if isinstance(answer, list) else answer.removed) if path.endswith(".tmp")]


def test_a_crash_between_the_files_never_leaves_a_record_without_its_plates(tmp_path, monkeypatch):
    root = make_root(tmp_path)
    real, done = os.replace, []

    def replace(source, target, *args):
        if done:
            raise KeyboardInterrupt
        done.append(target)
        return real(source, target, *args)
    monkeypatch.setattr(handover.os, "replace", replace)
    with pytest.raises(KeyboardInterrupt):
        handover.join(DAY, store_with(), root)
    assert done and f"{DAY}.json" not in listen_files(root)


def test_the_answer_names_the_old_nights_that_went(tmp_path):
    root = make_root(tmp_path)
    old_files(root, "2020-01-01")
    old_files(root)
    answer = handover.join(DAY, store_with(), root)
    assert answer == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp", f"data/listen/{DAY}-dark.webp",
                      "data/listen/2020-01-01-dark.webp", "data/listen/2020-01-01.json", "data/listen/2020-01-01.webp"]


def test_a_refusal_names_the_files_it_removed(tmp_path):
    root = make_root(tmp_path)
    old_files(root)
    (root / f"data/listen/{DAY}-dark.webp").unlink()
    answer = handover.join(DAY, FakeStore({}), root)
    assert answer == "no_half" and answer.removed == [f"data/listen/{DAY}.json", f"data/listen/{DAY}.webp"]
    assert handover.join(DAY, FakeStore({}), root).removed == []
