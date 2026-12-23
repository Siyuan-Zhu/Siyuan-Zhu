"""The count of a piece in fives: tests/test_bar_count.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_strokes_that_count_the_piece():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the count is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_bar_count.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
