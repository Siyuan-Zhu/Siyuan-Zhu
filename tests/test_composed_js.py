"""A composed page whose parts do not come: tests/test_composed_js.mjs with node."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_a_composed_page_whose_parts_do_not_come():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the page is not checked")
        pytest.skip("no node")
    done = subprocess.run([node, str(Path(__file__).with_name("test_composed_js.mjs"))], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
