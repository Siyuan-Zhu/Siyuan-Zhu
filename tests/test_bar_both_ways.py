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
