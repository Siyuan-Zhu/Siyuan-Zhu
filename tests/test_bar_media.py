"""The browser's media controls on a music night: tests/test_bar_media.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_bar_tells_the_media_controls_on_the_first_play_only():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the media controls are not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_bar_media.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
