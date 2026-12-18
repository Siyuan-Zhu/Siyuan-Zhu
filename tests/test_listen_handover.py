"""The join of the listening page: the recording file, the half, the checks and the public files."""
import copy
import json
from pathlib import Path

import pytest

from src.zeitgeist.soundtrack import RECORDING_PATH, read_recording, validate_recording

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
