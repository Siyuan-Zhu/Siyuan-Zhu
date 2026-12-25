"""Whether the night's music starts by itself: one word in one file, read by GitHub's job and by Google's (src/sound/by_itself.py)."""
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

from scripts import cloud_parts, night_music
from src.site_publish import runner
from src.sound import by_itself
from tests.test_cloud_parts import NOW, START, SWITCHES

ROOT = Path(__file__).resolve().parents[1]


def tree(folder, held):
    (folder / "config").mkdir()
    if held is not None:
        (folder / by_itself.FILE).write_bytes(held)
    return folder


@pytest.mark.parametrize("held, starts", [
    (b"on\n", True), (b"on", True), (b"off\n", False), (b"", False), (None, False), (b"ON\n", False), (b"on off\n", False), (b"on\non\n", False), (b"\xff\xfeo\x00n\x00", False),
    (b"true", False), (b"1", False), (b'"on"', False)])
def test_only_the_one_word_on_starts_it(tmp_path, held, starts):
    assert by_itself.starts(tree(tmp_path, held)) is starts


def test_a_folder_in_its_place_means_off(tmp_path):
    (tmp_path / by_itself.FILE).mkdir(parents=True)
    assert by_itself.starts(tmp_path) is False


def test_the_file_on_main_holds_one_of_the_two_words():
    assert (ROOT / by_itself.FILE).read_text("utf-8") in ("on\n", "off\n")


def test_there_is_no_second_switch():
    """A repository variable of that name does nothing any more, on GitHub or in Google."""
    for path in [*ROOT.glob(".github/workflows/*.yml"), *ROOT.glob("scripts/*.py"), *ROOT.glob("src/**/*.py"), *ROOT.glob("deploy/**/*.py"), *ROOT.glob("deploy/**/*.tf")]:
        assert "SITE_MUSIC" not in path.read_text("utf-8"), path.name


def test_no_start_by_hand_can_say_on():
    """It is read from the files of main, and neither from a form nor from a setting."""
    form = (ROOT / ".github/workflows/site_publish.yml").read_text("utf-8")
    assert "music" not in re.search(r"(?s)workflow_dispatch:\n(.*?)\nconcurrency:", form)[1]
    assert form.count("ref: main") == 3   # each of the three jobs takes main, whoever starts it


def test_everybody_asks_the_same_file():
    assert night_music.starts is by_itself.starts and runner.starts is by_itself.starts and cloud_parts.starts is by_itself.starts


@pytest.mark.parametrize("held, told", [(b"on\n", "starts=on\n"), (b"off\n", "starts=\n"), (None, "starts=\n")])
def test_the_question_before_the_jobs_needs_no_package_and_takes_no_setting(tmp_path, held, told):
    tree(tmp_path, held)
    program = tmp_path / "src/sound/by_itself.py"
    program.parent.mkdir(parents=True)
    shutil.copy(by_itself.__file__, program)
    subprocess.run([sys.executable, "-I", "-S", str(program), "on"], env={"GITHUB_OUTPUT": str(tmp_path / "out"), "SITE_MUSIC": "on"}, cwd=ROOT, check=True)
    assert (tmp_path / "out").read_text() == told


@pytest.mark.parametrize("word, code_runs", [("on", True), ("off", False)])
def test_google_leaves_the_music_alone_while_it_is_off_and_fetches_no_key(tmp_path, word, code_runs):
    tree(tmp_path, word.encode())
    fetched, ran = [], []
    code = cloud_parts.main(["music"], START, run=lambda script, given, seconds: ran.append(script) or "success", now=NOW, switches=lambda bucket, now: SWITCHES,
                            keys=lambda wanted: fetched.append(wanted) or dict.fromkeys(wanted, "k"), turn_of=lambda *_: None, starts=lambda root: by_itself.starts(tmp_path))
    assert code == 0 and bool(ran) is bool(fetched) is code_runs
