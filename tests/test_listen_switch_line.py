"""The nightly workflow can turn the listening page's private half record on, and it is off until a variable says 1."""

from __future__ import annotations

from pathlib import Path

from src.zeitgeist import listen_handover

DAILY = Path(__file__).resolve().parents[1] / ".github/workflows/daily_zeitgeist.yml"


def test_the_edition_step_gets_the_switch_and_it_is_off_without_the_variable():
    name = listen_handover.ENV
    steps = [step for step in DAILY.read_text(encoding="utf-8").split("\n      - ") if "refresh_daily_digest.py" in step and "env:" in step]
    assert steps
    for step in steps:
        assert f"          {name}: " + chr(36) + "{{ vars." + name + " || '0' }}\n" in step
