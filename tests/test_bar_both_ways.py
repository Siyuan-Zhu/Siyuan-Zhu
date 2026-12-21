"""The bar's outputs follow the music both ways: bar.js in node under a stand-in for the page, checked by tests/test_bar_both_ways.mjs."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_what_the_bar_shows_at_a_place_is_the_same_forward_and_back():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the bar is not checked both ways")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_bar_both_ways.mjs"))], capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stdout[-6000:] + done.stderr[-2000:]


def test_the_browser_check_of_both_ways_fails_on_a_site_with_no_page(tmp_path):
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI")
        pytest.skip("no node")
    check = Path(__file__).with_name("test_both_ways_browser") / "check.mjs"
    for folder in (tmp_path / "none", tmp_path / "empty"):
        (folder / "site" / "2030-04-03").mkdir(parents=True) if folder.name == "empty" else folder.mkdir()
        done = subprocess.run([node, str(check), str(folder)], capture_output=True, text=True, timeout=60, env={**os.environ, "CHROME": "/no/chrome"})
        assert done.returncode == 1 and "FAIL: no page to check" in done.stdout and "ALL OK" not in done.stdout, done.stdout + done.stderr
