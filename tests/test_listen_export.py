"""The public export carries the recording file and the listening records, and refuses a wrong one."""
import io
import json
import os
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


def recording(**changes):
    night = listen_records.night("S1_PLATE", DAY)
    return {"schema_version": 1, "date": DAY, "url": night["piece"]["url"], "stream_url": night["recording"]["address"],
            "seconds": 223, "loudness": [step % 101 for step in range(120)], **changes}


def listen_record(**changes):
    return {**listen_records.night("S1_PLATE", DAY), "publication_id": "0123456789abcdef0123", **changes}


def listen_files(**changes):
    return {f"data/listen/{DAY}.json": json.dumps(listen_record(**changes)), f"data/listen/{DAY}.webp": PLATE,
            f"data/listen/{DAY}-dark.webp": PLATE}


def pin(accepted, tmp_path, monkeypatch, files):
    """Commit these files into a copy of the source fixture and export from that."""
    bundle, plan, _ = accepted
    source = tmp_path / "pinned-source"
    shutil.copytree(export.ROOT, source)
    for relative, content in files.items():
        target = source / relative
        target.parent.mkdir(parents=True, exist_ok=True)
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
    return export.check_listening_files(tmp_path, tree(tmp_path, files, piece), feed or {})


def without(files, suffix):
    return {key: value for key, value in files.items() if not key.endswith(suffix)}


def test_whole_nights_and_a_matching_recording_are_kept(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording()), **listen_files()}, {DAY: "0123456789abcdef0123"}) == {}


def test_a_recording_with_the_mark_jamendo_adds_is_kept(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording(stream_url=STREAM + "&from=a%2Fb"))}) == {}


def test_a_recording_alone_is_kept(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording(loudness=None))}) == {}


def test_a_feed_that_has_dropped_the_date_keeps_the_night(tmp_path):
    assert check(tmp_path, listen_files(), {"2031-01-01": "x" * 20}) == {}


@pytest.mark.parametrize("name, files, reason", [
    ("record with an extra key", listen_files(extra="private text"), "wrong_file"),
    ("record with a private path", listen_files(alt="/home/someone/photo"), "wrong_file"),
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
    assert check(tmp_path, files, {DAY: "0123456789abcdef0123"}) == {DAY: reason}


@pytest.mark.parametrize("feed", [{DAY: "z" * 20}, {DAY: ""}, {DAY: None}])
def test_a_night_that_the_feed_does_not_confirm_is_stale(feed, tmp_path):
    assert check(tmp_path, listen_files(), feed) == {DAY: "stale_edition"}


def test_one_wrong_night_does_not_take_another_with_it(tmp_path):
    other = {"data/listen/2030-02-04.json": json.dumps({**listen_records.night("S1_PLATE", "2030-02-04"), "publication_id": "a" * 20}),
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
    ("another url", {RECORDING_PATH: json.dumps(recording(url="https://www.jamendo.com/track/9/other"))}, "not_the_piece"),
])
def test_a_wrong_recording_file_is_left_out(name, files, reason, tmp_path):
    assert check(tmp_path, files) == {"recording": reason}


def test_a_recording_without_a_piece_is_left_out(tmp_path):
    assert check(tmp_path, {RECORDING_PATH: json.dumps(recording())}, piece=False) == {"recording": "not_the_piece"}


def test_only_real_dates_and_exact_names_are_selected():
    for name in ("2030-02-03.json", "2030-02-03.webp", "2030-02-03-dark.webp"):
        assert export.selected_source("data/listen/" + name)
    for name in ("2030-02-30.json", "2030-02-03.tmp", "2030-02-03-notes.json", "2030-02-03.json.bak", "x.json"):
        assert not export.selected_source("data/listen/" + name)
    assert not export.selected_source("data/listen/sub/2030-02-03.json")


def test_the_export_keeps_whole_nights_and_leaves_a_wrong_one_out_without_stopping(accepted, tmp_path, monkeypatch, capsys):
    """The one full export of this file: each costs about 8 s, because it runs one git command for each source file."""
    other = "2030-02-04"
    wrong = {f"data/listen/{other}.json": json.dumps({**listen_records.night("S1_PLATE", other), "publication_id": "a" * 20,
                                                      "alt": "/home/someone/private text"}),
             f"data/listen/{other}.webp": PLATE, f"data/listen/{other}-dark.webp": PLATE}
    good = {SOUNDTRACK_PATH: json.dumps(PIECE), RECORDING_PATH: json.dumps(recording()), **listen_files()}
    report = pin(accepted, tmp_path, monkeypatch, {**good, **wrong})(tmp_path / "out")
    for relative, content in good.items():
        assert relative in report["export_files"]
        assert (tmp_path / "out" / relative).read_bytes() == (content if isinstance(content, bytes) else content.encode("utf-8"))
    for relative in wrong:
        assert relative not in report["export_files"] and relative not in report["source_files"]
        assert not (tmp_path / "out" / relative).exists()
    assert capsys.readouterr().err.splitlines() == [f"left out listening night {other}: wrong_file"]


def test_loading_the_script_does_not_load_the_page_code():
    code = ("import sys; sys.path.insert(0, %r); import scripts.export_public_release; "
            "print([m for m in sys.modules if m == 'src.sound' or m.startswith('src.sound.')])" % str(export.ROOT))
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd="/")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"
