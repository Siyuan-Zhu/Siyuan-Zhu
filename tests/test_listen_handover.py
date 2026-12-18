"""The join of the listening page: the recording file, the half, the checks and the public files."""
import json
from datetime import date, timedelta

import pytest

from scripts import write_listen_record
from src.sound import handover
from src.sound.edition import read_night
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
LIGHT, DARK = b"light plate", b"dark plate"
LOUDNESS = [step % 101 for step in range(120)]


class FakeStore:
    def __init__(self, records):
        self.records = records

    def load_run_record(self, run_id):
        return self.records.get(run_id)


def half_of(template="S1_PLATE"):
    night = listen_records.night(template, DAY)
    return {key: value for key, value in night.items() if key not in {"piece", "recording"}}


def document(half, reason=None, kind="listen_half"):
    return {"kind": kind, "date": DAY, "publication_id": PUBLICATION, "written_at": "2030-02-03T12:00:00+00:00",
            "half": half, "reason": reason}


def make_root(tmp_path, template="S1_PLATE", loudness="shape"):
    night = listen_records.night(template, DAY)
    (tmp_path / "data").mkdir()
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets/daily_pulse_light.webp").write_bytes(LIGHT)
    (tmp_path / "assets/daily_pulse_dark.webp").write_bytes(DARK)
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
    expected = listen_records.night("S1_PLATE", DAY)
    expected["recording"]["shape"] = [round(value / 100, 2) for value in LOUDNESS]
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


@pytest.mark.parametrize("entries", [[{"date": DAY, "publication_id": "f" * 20}], [], "{"])
def test_another_or_unknown_publication_is_stale_and_its_record_and_plates_go(entries, tmp_path):
    root = make_root(tmp_path)
    (root / "data/pulse_feed.json").write_text(entries if isinstance(entries, str) else json.dumps({"entries": entries}), encoding="utf-8")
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
    half = {**half_of(), "piece": listen_records.night()["piece"]}
    assert_refused(make_root(tmp_path), "record_refused", store_with(half))


def test_a_missing_plate_gives_no_plate_and_no_file(tmp_path):
    root = make_root(tmp_path)
    (root / "assets/daily_pulse_dark.webp").unlink()
    assert_refused(root, "no_plate")


def test_the_same_night_again_replaces_its_files(tmp_path):
    root = make_root(tmp_path)
    handover.join(DAY, store_with(), root)
    (root / "assets/daily_pulse_light.webp").write_bytes(b"new light")
    handover.join(DAY, store_with(), root)
    assert (root / f"data/listen/{DAY}.webp").read_bytes() == b"new light"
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
