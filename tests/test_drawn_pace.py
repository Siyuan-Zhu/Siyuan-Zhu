"""The pace of the colour on a drawn page: the pure functions in drawn.js, checked by tests/test_drawn_pace.mjs with node."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_pace_of_the_colour_keeps_its_promises():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the pace of the colour is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_drawn_pace.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]


def test_a_drawn_page_takes_the_colour_at_the_pace_of_the_prototype():
    source = (Path(__file__).parent.parent / "src" / "sound" / "assets" / "drawn.js").read_text("utf-8")
    assert re.search(r"const PACE = 'prototype'", source)
