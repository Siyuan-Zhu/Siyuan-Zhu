"""The one place that decides what a test does on a machine that cannot measure letters as a browser sets them (no raqm)."""
import os

import pytest

REQUIRE = "SOUND_REQUIRE_SHAPING"
MESSAGE = (
    "raqm is not installed here, so the letters of the drawn page cannot be measured as a browser sets them. "
    "CI must test the drawing production runs: install libraqm0, libfribidi0 and libharfbuzz0b."
)

# Put this on every test that needs the letters shaped. tests/conftest.py acts on it.
SHAPED = pytest.mark.needs_shaping


def settle(can_shape: bool, environ=os.environ) -> None:
    """Return when the letters can be shaped. Otherwise fail when SOUND_REQUIRE_SHAPING=1, and skip when it is not set."""
    if can_shape:
        return
    if environ.get(REQUIRE) == "1":
        pytest.fail(f"{REQUIRE}=1 but {MESSAGE}", pytrace=False)
    pytest.skip("raqm not installed here")
