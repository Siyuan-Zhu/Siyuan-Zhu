"""The way back from the privacy page: tests/test_privacy_back.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_the_way_back_from_the_privacy_page():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the way back from the privacy page is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_privacy_back.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
