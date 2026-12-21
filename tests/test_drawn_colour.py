"""How much of a drawn sheet shows its colour, against the pace: tests/test_drawn_colour.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_sheet_shows_the_share_of_colour_that_the_pace_asks():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the colour of the sheet is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_drawn_colour.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
