"""The free steps' gate: refuse only during the edition window, 02:45 to 08:00 in New York. Paid paths keep the old gate.

An owner-ordered rule change: the free steps (the title filter, and the music run's title list alone) no longer wait for
the daytime hours or for today's edition on main. Every paid path keeps the old gate unchanged.
"""
from __future__ import annotations

import ast
import datetime
import hashlib
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

ROOT = Path(__file__).resolve().parents[1]
MUSIC = ROOT / ".github/workflows/music_run.yml"
ARM = ROOT / ".github/workflows/arm_title_filter.yml"
NEW_YORK = ZoneInfo("America/New_York")
FREE_GATE = "Refuse during the edition window"
OLD_GATE = "Refuse at night and before today's edition"
OLD_HOUR = "refused: it is 22:00 or later in New York"
# sha256 of the paid gate step (the step's own lines, without its if: line). It changes only on purpose: the last change
# let a paid run start at any hour before 22:00 once today's edition is on main.
OLD_GATE_SHA256 = "56b2562a1bb4e67816c25f56063df6d3b7895fcc93874f28e9da3d77afd7dec6"


def _ny(text):
    return datetime.datetime.fromisoformat(text).replace(tzinfo=NEW_YORK)


def _gate():
    from scripts import free_step_gate
    return free_step_gate


@pytest.mark.parametrize("day", ["2026-12-19", "2026-07-19"])  # winter (EST) and summer (EDT)
@pytest.mark.parametrize("clock, refused", [
    ("02:44", False), ("02:45", True), ("02:50", True), ("07:59", True), ("08:00", False), ("23:40", False), ("12:00", False),
])
def test_a_free_run_is_refused_only_from_02_45_to_08_00_in_new_york(day, clock, refused):
    gate = _gate()
    assert (gate.refusal(_ny(f"{day}T{clock}")) is not None) is refused


@pytest.mark.parametrize("utc, refused", [
    ("2026-12-19T07:50", True),   # winter: 02:50 in New York
    ("2026-12-19T13:00", False),  # winter: 08:00
    ("2026-07-19T06:50", True),   # summer: 02:50 in New York
    ("2026-07-19T12:00", False),  # summer: 08:00
    ("2026-07-19T11:59", True),   # summer: 07:59
    ("2026-12-20T04:40", False),  # winter: 23:40
])
def test_the_window_is_read_on_the_new_york_clock_across_daylight_saving(utc, refused):
    now = datetime.datetime.fromisoformat(utc).replace(tzinfo=datetime.timezone.utc)
    assert (_gate().refusal(now) is not None) is refused


def test_the_window_is_two_named_constants():
    gate = _gate()
    assert gate.WINDOW_START == datetime.time(2, 45) and gate.WINDOW_END == datetime.time(8, 0)
    assert str(gate.NEW_YORK) == "America/New_York"


def _main_at(monkeypatch, now):
    gate = _gate()

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            assert str(tz) == "America/New_York"
            return now.astimezone(tz)

    monkeypatch.setattr(gate.datetime, "datetime", Clock)
    try:
        gate.main()
    except SystemExit as stopped:
        return stopped.code or 0
    return 0


@pytest.mark.parametrize("feed", [None, ["2026-12-18"], ["2026-12-17", "2026-12-16"]])
def test_with_today_s_edition_not_on_main_a_free_run_at_23_40_starts(feed, tmp_path, monkeypatch):
    if feed is not None:
        (tmp_path / "data").mkdir()
        (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": d} for d in feed]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert _main_at(monkeypatch, _ny("2026-12-19T23:40")) == 0


def test_main_refuses_in_the_window_with_its_message(monkeypatch):
    code = _main_at(monkeypatch, _ny("2026-12-19T02:50"))
    assert isinstance(code, str) and code.startswith("refused:") and "02:45" in code and "08:00" in code


def test_the_gate_runs_on_the_standard_library_alone():
    # It runs before any pip install.
    tree = ast.parse((ROOT / "scripts/free_step_gate.py").read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add((node.module or "").split(".")[0])
    assert names <= {"__future__", "datetime", "sys", "zoneinfo"}


# the workflows

def _steps(path):
    body = path.read_text(encoding="utf-8").split("    steps:\n", 1)[1]
    return [part for part in re.split(r"(?m)^      - ", body)[1:]]


def _step(path, name):
    found = [part for part in _steps(path) if part.startswith(f"name: {name}\n")]
    assert len(found) == 1, name
    return found[0]


def _condition(part):
    found = re.search(r"(?m)^        if: (.+)", part)
    return found.group(1) if found else None


def _runs(part, inputs):
    """Whether a step runs for these dispatch inputs (only the forms the gates use: inputs.x, ==, !=, &&, ||)."""
    expression = _condition(part)
    if expression is None:
        return True
    assert set(re.findall(r"[!&|=]+", expression)) <= {"==", "!=", "&&", "||"}, expression
    given = {"build_titles": "false", "nights": "", "max_usd": "", **inputs}
    python = re.sub(r"inputs\.([a-z_]+)", lambda m: repr(given[m.group(1)]), expression)
    return eval(python.replace("&&", " and ").replace("||", " or "))


def _exec_old_gate(part, monkeypatch, now):
    body = part.split("        run: |\n", 1)[1]
    code = "\n".join(line[10:] for line in body.splitlines()) + "\n"

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(datetime, "datetime", Clock)
    try:
        exec(compile(code, "music_run.yml", "exec"), {"__name__": "__main__"})
    except SystemExit as stopped:
        return stopped.code or 0
    return 0


def test_both_free_workflows_share_the_one_free_gate_step():
    arm, music = _step(ARM, FREE_GATE), _step(MUSIC, FREE_GATE)
    assert "run: python scripts/free_step_gate.py" in arm
    assert arm == music.replace("        if: inputs.build_titles == 'true'\n", "")
    assert _condition(arm) is None


def test_the_title_filter_has_no_daytime_or_edition_gate_left():
    text = ARM.read_text(encoding="utf-8")
    assert OLD_GATE not in text and "pulse_feed" not in text and "21:59" not in text
    names = [part.splitlines()[0] for part in _steps(ARM)]
    assert names.index(f"name: {FREE_GATE}") < next(i for i, part in enumerate(_steps(ARM)) if "pip install" in part)


def test_the_old_gate_step_is_unchanged_byte_for_byte():
    part = _step(MUSIC, OLD_GATE)
    lines = [line for line in part.splitlines(keepends=True) if not line.startswith("        if: ")]
    assert hashlib.sha256(("      - " + "".join(lines)).encode()).hexdigest() == OLD_GATE_SHA256


@pytest.mark.parametrize("inputs", [
    {"max_usd": "1"},
    {"max_usd": "1", "build_titles": "true"},
    {"nights": "2026-11-24"},
    {"nights": "2026-11-24", "build_titles": "true"},
    {"nights": "2026-11-24-g3", "max_usd": "1", "build_titles": "true"},
    {},
])
def test_a_paid_or_other_path_keeps_the_old_gate_and_is_refused_at_23_40(inputs, tmp_path, monkeypatch):
    old = _step(MUSIC, OLD_GATE)
    assert _runs(old, inputs)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": "2026-12-19"}]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert _exec_old_gate(old, monkeypatch, _ny("2026-12-19T23:40")) == OLD_HOUR


def test_the_title_list_alone_skips_the_old_gate_and_takes_the_free_one():
    inputs = {"build_titles": "true"}
    assert not _runs(_step(MUSIC, OLD_GATE), inputs)
    assert _runs(_step(MUSIC, FREE_GATE), inputs)
    assert _runs(_step(MUSIC, "Build the title list"), inputs)


@pytest.mark.parametrize("inputs", [{"max_usd": "1", "build_titles": "true"}, {"nights": "2026-11-24", "build_titles": "true"}])
def test_the_title_list_beside_a_paid_path_meets_both_gates(inputs):
    assert _runs(_step(MUSIC, OLD_GATE), inputs) and _runs(_step(MUSIC, FREE_GATE), inputs)


def test_without_the_title_list_the_free_gate_does_not_run():
    assert not _runs(_step(MUSIC, FREE_GATE), {"max_usd": "1"})


def test_both_gates_come_before_anything_is_installed_or_run():
    for path in (MUSIC, ARM):
        parts = _steps(path)
        first_work = next(i for i, part in enumerate(parts) if "pip install" in part or ("python scripts/" in part and FREE_GATE not in part))
        gates = [i for i, part in enumerate(parts) if part.startswith(("name: " + FREE_GATE, "name: " + OLD_GATE))]
        assert gates and max(gates) < first_work
