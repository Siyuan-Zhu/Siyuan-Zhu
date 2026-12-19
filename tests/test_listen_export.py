"""The public export carries the recording file and the listening records, and refuses a wrong one."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image
import pytest

from scripts import export_public_release as export
from src.zeitgeist.soundtrack import RECORDING_PATH, SOUNDTRACK_PATH
from tests import listen_records, test_public_export

accepted = test_public_export.accepted
source_checkout = test_public_export.source_checkout

DAY = "2030-02-03"


def webp():
    """One small real WebP picture."""
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "#336699").save(buffer, "WEBP", lossless=True)
    return buffer.getvalue()


PLATE = webp()
STREAM = listen_records.night("S1_PLATE", DAY)["recording"]["address"]
PIECE = listen_records.night("S1_PLATE", DAY)["piece"]
PLATES = dict.fromkeys(("light", "dark"), hashlib.sha256(PLATE).hexdigest())


def recording(day=DAY, **changes):
    night = listen_records.night("S1_PLATE", day)
    return {"schema_version": 1, "date": day, "url": night["piece"]["url"], "stream_url": night["recording"]["address"],
            "seconds": 223, "loudness": [step % 101 for step in range(120)], **changes}


def listen_record(day=DAY, publication_id="0123456789abcdef0123", **changes):
    return {**listen_records.night("S1_PLATE", day), "plates": PLATES, "publication_id": publication_id, **changes}


def listen_files(day=DAY, **changes):
    return {f"data/listen/{day}.json": json.dumps(listen_record(day, **changes)), f"data/listen/{day}.webp": PLATE,
            f"data/listen/{day}-dark.webp": PLATE}


# A feed that has dropped the nights of these tests, and one that still holds the night.
LATER = {"2031-01-01": {}}
FEED = {DAY: listen_records.feed_entry(listen_record())}


def pin(accepted, tmp_path, monkeypatch, files):
    """Commit these files into a copy of the source fixture and export from that."""
    bundle, plan, _ = accepted
    source = tmp_path / "pinned-source"
    shutil.copytree(export.ROOT, source)
    for relative, content in files.items():
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, Path):
            target.symlink_to(content)
        else:
            target.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    environment = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    command = ["git", "-C", str(source), "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
               "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    for args in (("add", "-A"), ("commit", "-qm", "Pin the source", "--allow-empty")):
        subprocess.run(command + list(args), env=environment, check=True, capture_output=True)
    head = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    monkeypatch.setattr(export, "ROOT", source)
    return lambda destination: export.export_release(source, head, bundle, plan, plan["plan_sha256"], destination)



def tree(tmp_path, files, piece=True):
    """Write files under a folder; the inventory the export would hold for them."""
    everything = {**files, **({SOUNDTRACK_PATH: json.dumps(PIECE)} if piece else {})}
    for relative, content in everything.items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return {relative: {} for relative in everything}


def check(tmp_path, files, feed=None, piece=True):
    return export.check_listening_files(tmp_path, tree(tmp_path, files, piece), LATER if feed is None else feed)


def without(files, suffix):
    return {key: value for key, value in files.items() if not key.endswith(suffix)}


def test_whole_nights_and_a_matching_recording_are_kept(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording()), **listen_files()}, FEED) == {}


def test_a_recording_with_the_mark_jamendo_adds_is_kept(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording(stream_url=STREAM + "&from=a%2Fb"))}) == {}


@pytest.mark.parametrize("mark", ["q7x2m9k4", "Q7X2M9K4", "%71" + "7x2m9k4"])
def test_a_client_id_in_a_stream_address_leaves_out_the_recording_and_the_night(mark, tmp_path, monkeypatch):
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "q7x2m9k4")
    address = STREAM + "&from=" + mark
    record = {**listen_records.night("S1_PLATE", DAY), "plates": PLATES, "recording": {**listen_records.night()["recording"], "address": address}}
    files = {RECORDING_PATH: json.dumps(recording(stream_url=address)), f"data/listen/{DAY}.json": json.dumps(record),
             f"data/listen/{DAY}.webp": PLATE, f"data/listen/{DAY}-dark.webp": PLATE}
    assert check(tmp_path, files, FEED) == {"recording": "wrong_file", DAY: "wrong_file"}


@pytest.mark.parametrize("mark", ["app-a1b2c3", "app%2Da1b2c3"])
def test_the_form_of_the_account_mark_leaves_out_the_recording_without_the_variable(mark, tmp_path, monkeypatch):
    monkeypatch.delenv("JAMENDO_CLIENT_ID", raising=False)
    files = {RECORDING_PATH: json.dumps(recording(stream_url=STREAM + "&from=" + mark))}
    assert check(tmp_path, files) == {"recording": "wrong_file"}


def test_a_recording_alone_is_kept(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording(loudness=None))}) == {}


def test_a_feed_that_has_dropped_the_date_keeps_the_night(tmp_path):
    assert check(tmp_path, listen_files(), LATER) == {}


@pytest.mark.parametrize("name, files, reason", [
    ("record with an extra key", listen_files(extra="private text"), "wrong_file"),
    ("record with a private path", listen_files(photo={**listen_record()["photo"], "name": "/home/someone/photo"}), "wrong_file"),
    ("record that is not JSON", {**listen_files(), f"data/listen/{DAY}.json": "{"}, "wrong_file"),
    ("record too deep", {**listen_files(), f"data/listen/{DAY}.json": "[" * 20000}, "wrong_file"),
    ("record of another date", listen_files(date="2030-02-04"), "wrong_file"),
    ("record without an id", listen_files(publication_id=""), "stale_edition"),
    ("record without its record", without(listen_files(), ".json"), "incomplete"),
    ("record without its light plate", {key: value for key, value in listen_files().items() if key != f"data/listen/{DAY}.webp"}, "incomplete"),
    ("record without its dark plate", without(listen_files(), "-dark.webp"), "incomplete"),
    ("plate that is not a picture", {**listen_files(), f"data/listen/{DAY}.webp": b"not a picture"}, "wrong_file"),
    ("plate of twelve bytes", {**listen_files(), f"data/listen/{DAY}-dark.webp": b"RIFF\x00\x00\x00\x00WEBP"}, "wrong_file"),
    ("plate with a wrong length", {**listen_files(), f"data/listen/{DAY}.webp": PLATE + b"x"}, "wrong_file"),
])
def test_a_wrong_night_is_left_out_whole_with_a_fixed_reason(name, files, reason, tmp_path):
    assert check(tmp_path, files, FEED) == {DAY: reason}


@pytest.mark.parametrize("change", [
    {"publication_id": "f" * 20}, {"publication_id": ""}, {"publication_id": None}, {"artwork_title": "Candle"}, {"artwork_title": "LANTERN"},
    {"gloss": "Another phrase."}, {"unsplash_photographer": "Robin Sample"}, {"unsplash_profile_url": "https://unsplash.com/@robinsample"},
    {"artwork_url": "https://unsplash.com/photos/anotherid"}, {"gloss": None},
])
def test_a_night_whose_public_values_are_not_the_feed_s_is_stale(change, tmp_path):
    assert check(tmp_path, listen_files(), {DAY: {**FEED[DAY], **change}}) == {DAY: "stale_edition"}


@pytest.mark.parametrize("feed, left", [
    ({"2030-02-04": {}}, {}), ({"2030-02-02": {}}, {DAY: "stale_edition"}), ({"2030-02-02": {}, "2030-02-04": {}}, {DAY: "stale_edition"}),
    ({}, {DAY: "stale_edition"}),
])
def test_a_date_that_the_feed_does_not_hold_is_kept_only_when_it_is_older_than_the_whole_feed(feed, left, tmp_path):
    assert check(tmp_path, listen_files(), feed) == left


def test_one_wrong_night_does_not_take_another_with_it(tmp_path):
    other = {"data/listen/2030-02-04.json": json.dumps(listen_record("2030-02-04", "a" * 20)),
             "data/listen/2030-02-04.webp": PLATE, "data/listen/2030-02-04-dark.webp": PLATE}
    assert check(tmp_path, {**listen_files(extra=1), **other}) == {DAY: "wrong_file"}


@pytest.mark.parametrize("name, files, reason", [
    ("extra key", {RECORDING_PATH: json.dumps({**recording(), "extra": 1})}, "wrong_file"),
    ("short loudness", {RECORDING_PATH: json.dumps(recording(loudness=[1] * 119))}, "wrong_file"),
    ("not JSON", {RECORDING_PATH: "{"}, "wrong_file"),
    ("deeply nested", {RECORDING_PATH: "[" * 20000}, "wrong_file"),
    ("another host", {RECORDING_PATH: json.dumps(recording(stream_url="https://media.example/audio.mp3"))}, "wrong_file"),
    ("client_id key", {RECORDING_PATH: json.dumps(recording(stream_url=STREAM + "&client_id=abc"))}, "wrong_file"),
    ("second from", {RECORDING_PATH: json.dumps(recording(stream_url=STREAM + "&from=a&from=b"))}, "wrong_file"),
    ("another date", {RECORDING_PATH: json.dumps(recording(date="2030-02-04"))}, "not_the_piece"),
    ("another url", {RECORDING_PATH: json.dumps(recording(url="https://www.jamendo.com/track/9"))}, "not_the_piece"),
])
def test_a_wrong_recording_file_is_left_out(name, files, reason, tmp_path):
    assert check(tmp_path, files) == {"recording": reason}


def test_a_recording_without_a_piece_is_left_out(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording())}, piece=False) == {"recording": "not_the_piece"}


def twice(text, key, hidden):
    """The same JSON with one key written twice: a plain reader would see only the last."""
    assert text.count(f'"{key}": ') == 1
    return text.replace(f'"{key}": ', f'"{key}": {json.dumps(hidden)}, "{key}": ')


@pytest.mark.parametrize("key", ["src", "publication_id", "profile", "maker", "seconds"])
def test_a_night_with_a_key_twice_is_left_out(key, tmp_path):
    files = listen_files()
    files[f"data/listen/{DAY}.json"] = twice(files[f"data/listen/{DAY}.json"], key, "the text of a post")
    assert check(tmp_path, files) == {DAY: "wrong_file"}


def test_a_recording_with_a_key_twice_is_left_out(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: twice(json.dumps(recording()), "seconds", "the text of a post")}) == {"recording": "wrong_file"}


def test_a_private_path_written_with_escapes_is_found(tmp_path):
    files = listen_files(photo={**listen_record()["photo"], "name": "/home/someone/photo"})
    slash = chr(92) + "u002f"
    files[f"data/listen/{DAY}.json"] = files[f"data/listen/{DAY}.json"].replace("/home/", slash + "home" + slash)
    assert check(tmp_path, files) == {DAY: "wrong_file"}


def test_a_recording_that_holds_a_key_is_left_out(tmp_path):
    stream = STREAM + "&from=ghp_" + "a" * 24
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording(stream_url=stream))}) == {"recording": "wrong_file"}


def test_a_record_under_the_name_of_another_date_is_left_out(tmp_path):
    record = listen_record("2030-02-04", "a" * 20)
    assert check(tmp_path, {**listen_files(), f"data/listen/{DAY}.json": json.dumps(record)}, piece=False) == {DAY: "wrong_file"}


@pytest.mark.parametrize("value", ["A whole post could stand here.", "z" * 20, "A" * 20])
def test_a_night_whose_publication_id_is_something_else_is_left_out(value, tmp_path):
    assert check(tmp_path, listen_files(publication_id=value)) == {DAY: "wrong_file"}


def test_a_night_without_music_is_kept_and_so_is_a_piece_file_that_no_night_of_its_date_holds(tmp_path):
    silent = listen_files(piece=None, recording=None)
    assert check(tmp_path, silent, piece=False) == {}
    earlier = {SOUNDTRACK_PATH: json.dumps({**PIECE, "date": "2030-02-02"}), RECORDING_PATH: json.dumps(recording("2030-02-02"))}
    assert check(tmp_path, {**silent, **earlier}, piece=False) == {}


def test_a_piece_and_its_recording_do_not_go_out_beside_a_page_without_music(tmp_path):
    silent = listen_files(piece=None, recording=None)
    files = {**silent, RECORDING_PATH: json.dumps(recording())}
    assert check(tmp_path, files) == {"piece": "not_in_night", "recording": "not_the_piece"}


def test_a_piece_with_a_client_id_in_its_address_does_not_go_out_beside_a_page_without_music(tmp_path, monkeypatch):
    monkeypatch.setenv("JAMENDO_CLIENT_ID", "q7x2m9k4")
    files = {**listen_files(piece=None, recording=None), RECORDING_PATH: json.dumps(recording(stream_url=STREAM + "&from=q7x2m9k4"))}
    assert check(tmp_path, files) == {"piece": "not_in_night", "recording": "not_the_piece"}


def test_a_piece_goes_out_beside_a_page_that_holds_this_very_piece(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording()), **listen_files()}) == {}


def test_a_piece_goes_out_when_no_page_of_its_night_is_in_the_export(tmp_path):
    """With the listening page switched off no night is in the repository, and the two files go out as they did before."""
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording())}) == {}


def test_a_night_with_another_piece_than_the_piece_file_of_its_date_is_left_out(tmp_path):
    other = {**PIECE, "title": "Another Title"}
    assert check(tmp_path, listen_files(piece=other)) == {DAY: "not_the_piece"}


def test_a_piece_file_of_another_date_or_none_leaves_the_night_alone(tmp_path):
    other = listen_files(piece={**PIECE, "title": "Another Title"})
    earlier = {SOUNDTRACK_PATH: json.dumps({**PIECE, "date": "2030-02-02"})}
    assert check(tmp_path, {**other, **earlier}, piece=False) == {}
    assert check(tmp_path, other, piece=False) == {}


def test_a_link_in_place_of_a_file_is_left_out_even_when_its_content_would_pass(tmp_path):
    inventory = tree(tmp_path, {RECORDING_PATH: json.dumps(recording()), **listen_files()})
    for path in (RECORDING_PATH, f"data/listen/{DAY}-dark.webp"):
        inventory[path] = {"mode": "120000"}
    assert export.check_listening_files(tmp_path, inventory, LATER) == {DAY: "wrong_file", "recording": "wrong_file"}


def test_a_plate_that_is_not_the_one_the_record_names_is_left_out(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "#993366").save(buffer, "WEBP", lossless=True)
    for end in (".webp", "-dark.webp"):
        assert check(tmp_path, {**listen_files(), f"data/listen/{DAY}{end}": buffer.getvalue()}) == {DAY: "wrong_file"}
    for plates in (None, {}, {"light": PLATES["light"]}, {**PLATES, "extra": "x"}, {**PLATES, "dark": "the text of a post"}):
        assert check(tmp_path, listen_files(plates=plates)) == {DAY: "wrong_file"}


@pytest.mark.parametrize("cut", [4, 12])
def test_a_plate_that_does_not_decode_is_left_out_even_when_the_record_names_it(cut, tmp_path):
    picture = PLATE[20:-cut]
    broken = b"RIFF" + (12 + len(picture) + len(picture) % 2).to_bytes(4, "little") + PLATE[8:16] + len(picture).to_bytes(4, "little") + picture + bytes(len(picture) % 2)
    plates = dict.fromkeys(("light", "dark"), hashlib.sha256(broken).hexdigest())
    files = {**listen_files(plates=plates), f"data/listen/{DAY}.webp": broken, f"data/listen/{DAY}-dark.webp": broken}
    assert check(tmp_path, files) == {DAY: "wrong_file"}


@pytest.mark.parametrize("title", ['Prelude:"x"', "A" + chr(92) + "B", "Me@Home", "Rock @ Night", "Live @2x"])
def test_a_title_with_signs_that_only_look_like_a_path_is_kept(title, tmp_path):
    piece = {**PIECE, "title": title}
    files = {SOUNDTRACK_PATH: json.dumps(piece), RECORDING_PATH: json.dumps(recording()), **listen_files(piece=piece)}
    assert check(tmp_path, files, piece=False) == {}


@pytest.mark.parametrize("title", ["/home/someone", "%2Fhome%2Fsomeone", "%252Fhome%252Fsomeone", "/root/x", "sk-ant-" + "a" * 24,
                                   "AKIA" + "A" * 16, "xoxb-" + "1" * 12 + "-" + "a" * 12, "lin_api_" + "a" * 30])
def test_a_private_text_in_the_piece_takes_the_whole_music_of_the_night_with_it(title, tmp_path):
    piece = {**PIECE, "title": title}
    files = {SOUNDTRACK_PATH: json.dumps(piece), RECORDING_PATH: json.dumps(recording()), **listen_files(piece=piece)}
    assert check(tmp_path, files, piece=False) == {"piece": "wrong_file", DAY: "wrong_file", "recording": "not_the_piece"}


def test_a_piece_whose_address_holds_more_than_the_track_is_left_out(tmp_path):
    piece = {**PIECE, "url": PIECE["url"] + "/the-text-of-a-post"}
    assert check(tmp_path, {SOUNDTRACK_PATH: json.dumps(piece)}, piece=False) == {"piece": "wrong_file"}


def test_a_link_in_place_of_the_piece_is_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "STATIC_FILES", set())
    monkeypatch.setattr(export, "WORKFLOWS", set())
    (tmp_path / "data").mkdir()
    (tmp_path / "other.json").write_text(json.dumps(PIECE), encoding="utf-8")
    (tmp_path / SOUNDTRACK_PATH).symlink_to("../other.json")
    git = ["git", "-C", str(tmp_path), "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
           "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "A link")):
        subprocess.run(git + list(args), check=True, capture_output=True)
    head = subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip()
    inventory = export.source_inventory(tmp_path, head)
    assert list(inventory) == [SOUNDTRACK_PATH]
    assert export.check_listening_files(tmp_path, inventory, LATER) == {"piece": "wrong_file"}


def test_only_real_dates_and_exact_names_are_selected():
    for name in ("2030-02-03.json", "2030-02-03.webp", "2030-02-03-dark.webp"):
        assert export.selected_source("data/listen/" + name)
    for name in ("2030-02-30.json", "2030-02-03.tmp", "2030-02-03-notes.json", "2030-02-03.json.bak", "x.json"):
        assert not export.selected_source("data/listen/" + name)
    assert not export.selected_source("data/listen/sub/2030-02-03.json")


def test_the_export_keeps_whole_nights_and_leaves_a_wrong_one_out_without_stopping(accepted, tmp_path, monkeypatch, capsys):
    """The one full export of this file: each costs about 8 s, because it runs one git command for each source file."""
    # Older than the feed of the fixture, so that the feed does not have to hold them.
    day, other, linked, quiet_day = ("2020-02-0" + number for number in "3456")
    wrong = listen_files(other, photo={**listen_record()["photo"], "name": "/home/someone/private text"})
    link = {f"data/listen/{linked}.json": Path(f"{day}.json"), f"data/listen/{linked}.webp": PLATE, f"data/listen/{linked}-dark.webp": PLATE}
    quiet = listen_files(quiet_day, piece=None, recording=None)
    # In two parts, because this very file is exported too.
    planted = "planted" + "-in-a-name"
    link |= {f"data/listen/{day}-{planted}.json": json.dumps(planted), f"data/listen/{planted}.txt": planted,
             f"data/listen/{planted}/{day}.json": planted, f"data/soundtrack_{planted}.json": json.dumps(planted)}
    good = {SOUNDTRACK_PATH: json.dumps({**PIECE, "date": day}), RECORDING_PATH: json.dumps(recording(day)), **listen_files(day), **quiet}
    report = pin(accepted, tmp_path, monkeypatch, {**good, **wrong, **link})(tmp_path / "out")
    for relative, content in good.items():
        assert relative in report["export_files"]
        exported = (tmp_path / "out" / relative).read_bytes()
        if relative.endswith(".json"):
            # What was checked is written out, not the bytes as they came.
            assert json.loads(exported) == json.loads(content) and exported.startswith(b'{\n  "schema_version": 1,\n  "date": ')
            assert exported == (json.dumps(json.loads(exported), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        else:
            assert exported == (content if isinstance(content, bytes) else content.encode("utf-8"))
    for relative in {**wrong, **link}:
        assert relative not in report["export_files"] and relative not in report["source_files"]
        assert not (tmp_path / "out" / relative).exists()
    everything = [path for path in (tmp_path / "out").rglob("*") if path.is_file()]
    assert not [path for path in everything if planted in str(path) or planted.encode() in path.read_bytes()]
    assert planted not in json.dumps(report)
    assert capsys.readouterr().err.splitlines() == [f"left out listening night {day}: wrong_file" for day in (other, linked)]


def test_the_finished_listening_files_are_checked_once_more_for_private_text(accepted, tmp_path, monkeypatch):
    day = "2020-02-03"
    run = pin(accepted, tmp_path, monkeypatch, {SOUNDTRACK_PATH: json.dumps({**PIECE, "date": day}), **listen_files(day)})
    real = export._write_checked

    def spoilt(root, inventory):
        real(root, inventory)
        path = root / f"data/listen/{day}.json"
        path.write_text(path.read_text("utf-8").replace("Avery Example", "avery&#47;home&#47;x"), "utf-8")
    monkeypatch.setattr(export, "_write_checked", spoilt)
    with pytest.raises(ValueError, match="Private"):
        run(tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_loading_the_script_does_not_load_the_page_code():
    code = ("import sys; sys.path.insert(0, %r); import scripts.export_public_release; "
            "print([m for m in sys.modules if m == 'src.sound' or m.startswith('src.sound.')])" % str(export.ROOT))
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd="/")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"
