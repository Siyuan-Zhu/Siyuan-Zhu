"""Every script of the page can be read by a browser: two branches that each declare a name join without a conflict and leave a file that no page can run."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "src/sound/assets"


@pytest.mark.parametrize("script", sorted(path.name for path in ASSETS.glob("*.js")))
def test_a_script_can_be_read(script):
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("node is missing in CI, so the scripts are not read")
        pytest.skip("no node")
    read = subprocess.run([node, "--check", str(ASSETS / script)], capture_output=True, text=True, timeout=60)
    assert read.returncode == 0, read.stderr[-2000:]
