"""What a hand does on the picture: tests/test_touch.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_hand_on_the_picture():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the touches are not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_touch.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
