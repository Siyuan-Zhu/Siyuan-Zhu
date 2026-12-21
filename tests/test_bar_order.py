"""When the bar comes in on a drawn page, and a bar that comes or goes mid-draw: tests/test_bar_order.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_bar_waits_for_the_drawing():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the order of the bar and the drawing is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_bar_order.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
