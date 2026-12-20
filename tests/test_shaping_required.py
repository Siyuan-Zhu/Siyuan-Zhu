"""A runner that must shape letters fails, not skips, when it cannot. Generated values only."""
import pytest

from src.sound import drawn
from tests import shaping
from tests.conftest import pytest_runtest_setup


def test_with_the_requirement_set_a_machine_without_raqm_fails_in_plain_words():
    with pytest.raises(pytest.fail.Exception) as raised:
        shaping.settle(False, {shaping.REQUIRE: "1"})
    assert "SOUND_REQUIRE_SHAPING=1" in str(raised.value) and "libraqm0" in str(raised.value)


def test_without_the_requirement_a_machine_without_raqm_skips():
    for environ in ({}, {shaping.REQUIRE: "0"}, {shaping.REQUIRE: ""}):
        with pytest.raises(pytest.skip.Exception):
            shaping.settle(False, environ)


@pytest.mark.parametrize("environ", [{}, {shaping.REQUIRE: "1"}])
def test_a_machine_with_raqm_goes_on(environ):
    shaping.settle(True, environ)


class Marked:
    def __init__(self, marked: bool):
        self.marked = marked

    def get_closest_marker(self, name):
        return object() if self.marked and name == "needs_shaping" else None


def test_a_marked_test_fails_where_the_runner_must_shape_and_cannot(monkeypatch):
    monkeypatch.setattr(drawn, "can_shape", lambda: False)
    monkeypatch.setenv(shaping.REQUIRE, "1")
    with pytest.raises(pytest.fail.Exception):
        pytest_runtest_setup(Marked(True))
    pytest_runtest_setup(Marked(False))
    monkeypatch.delenv(shaping.REQUIRE)
    with pytest.raises(pytest.skip.Exception):
        pytest_runtest_setup(Marked(True))
