"""The refuse step of search_eval_embedding2.yml, run as GitHub runs it, with a fixed New York clock and a feed in a temporary folder."""
import json
import subprocess
import sys
from pathlib import Path

import textwrap

import pytest

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "search_eval_embedding2.yml"

CLOCK = """
import datetime as _dt, sys as _sys
from zoneinfo import ZoneInfo as _Zone
class _Fixed(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 21, int(_sys.argv[1]), int(_sys.argv[2]), tzinfo=_Zone("America/New_York")).astimezone(tz)
_dt.datetime = _Fixed
exec(compile(open(_sys.argv[3]).read(), "refuse", "exec"))
"""


def refuse_step() -> str:
    """The run: | block of the step named "Refuse ...", as the runner gets it."""
    step = WORKFLOW.read_text().split("- name: Refuse", 1)[1]
    lines = step.split("run: |", 1)[1].splitlines()[1:]
    block = []
    for line in lines:
        if line.strip() and len(line) - len(line.lstrip()) <= 8:   # back at the step's own indentation: the block ended
            break
        block.append(line)
    return textwrap.dedent("\n".join(block))


def run_refuse(tmp_path, hour, minute, newest="2026-12-21"):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "pulse_feed.json").write_text(json.dumps({"entries": [{"date": "2026-12-20"}, {"date": newest}]}))
    (tmp_path / "refuse.py").write_text(refuse_step())
    return subprocess.run([sys.executable, "-c", CLOCK, str(hour), str(minute), "refuse.py"], cwd=tmp_path, capture_output=True, text=True)


@pytest.mark.parametrize("hour, minute", [(5, 0), (9, 0), (12, 29)])
def test_the_eval_does_not_start_while_the_readme_link_may_need_the_queue(tmp_path, hour, minute):
    done = run_refuse(tmp_path, hour, minute)
    assert done.returncode == 1 and "before 12:30" in done.stderr and "README link" in done.stderr


@pytest.mark.parametrize("hour, minute", [(12, 30), (21, 59)])
def test_the_eval_starts_after_the_link_window_once_today_s_edition_is_on_main(tmp_path, hour, minute):
    assert run_refuse(tmp_path, hour, minute).returncode == 0


def test_the_eval_still_refuses_at_night(tmp_path):
    done = run_refuse(tmp_path, 22, 0)
    assert done.returncode == 1 and "22:00 or later" in done.stderr


def test_the_eval_still_refuses_before_today_s_edition(tmp_path):
    done = run_refuse(tmp_path, 13, 0, newest="2026-12-20")
    assert done.returncode == 1 and "today's edition is not on main" in done.stderr
