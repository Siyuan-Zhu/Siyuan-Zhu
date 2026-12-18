"""The public export carries the recording file and the listening records, and refuses a wrong one."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from scripts import export_public_release as export
from src.zeitgeist.soundtrack import RECORDING_PATH
from tests import listen_records, test_public_export

accepted = test_public_export.accepted
source_checkout = test_public_export.source_checkout

DAY = "2030-02-03"
PLATE = b"RIFF\x00\x00\x00\x00WEBPVP8 "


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


def test_valid_files_are_exported_with_their_bytes(accepted, tmp_path, monkeypatch):
    files = {RECORDING_PATH: json.dumps(recording()), **listen_files()}
    report = pin(accepted, tmp_path, monkeypatch, files)(tmp_path / "out")
    for relative, content in files.items():
        assert relative in report["export_files"]
        assert (tmp_path / "out" / relative).read_bytes() == (content if isinstance(content, bytes) else content.encode("utf-8"))


def test_without_the_files_the_export_has_none(accepted, tmp_path, monkeypatch):
    report = pin(accepted, tmp_path, monkeypatch, {})(tmp_path / "out")
    assert not [name for name in report["export_files"] if name.startswith("data/listen") or name == RECORDING_PATH]


def test_a_recording_alone_is_exported(accepted, tmp_path, monkeypatch):
    report = pin(accepted, tmp_path, monkeypatch, {RECORDING_PATH: json.dumps(recording(loudness=None))})(tmp_path / "out")
    assert RECORDING_PATH in report["export_files"]


BAD = {
    "recording with an extra key": {RECORDING_PATH: json.dumps({**recording(), "extra": 1})},
    "recording with a short loudness": {RECORDING_PATH: json.dumps(recording(loudness=[1] * 119))},
    "recording that is not JSON": {RECORDING_PATH: "{"},
    "record with an extra key": listen_files(extra="private text"),
    "record with a private path": listen_files(alt="/home/someone/photo"),
    "record that is not JSON": {**listen_files(), f"data/listen/{DAY}.json": "{"},
    "record of another date": {**listen_files(), "data/listen/2030-02-04.json": json.dumps(listen_record())},
    "record without its light plate": {key: value for key, value in listen_files().items() if key != f"data/listen/{DAY}.webp"},
    "plate without a record": {key: value for key, value in listen_files().items() if not key.endswith(".json")},
    "plate that is not a picture": {**listen_files(), f"data/listen/{DAY}.webp": b"not a picture"},
}


@pytest.mark.parametrize("name", BAD)
def test_a_wrong_file_stops_the_export(name, accepted, tmp_path, monkeypatch):
    run = pin(accepted, tmp_path, monkeypatch, BAD[name])
    with pytest.raises(ValueError):
        run(tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_loading_the_script_does_not_load_the_page_code():
    code = ("import sys; sys.path.insert(0, %r); import scripts.export_public_release; "
            "print([m for m in sys.modules if m == 'src.sound' or m.startswith('src.sound.')])" % str(export.ROOT))
    result = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd="/")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"
