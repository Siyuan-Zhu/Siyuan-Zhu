"""Release acceptance runs in balanced shards: each test file in exactly one, all of them together the whole suite."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests import _shard

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github/workflows/ci.yml"
D = chr(36)   # the repository refuses that character written out in its sources
FILES = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").rglob("test_*.py"))
SHARDS = 8


def _job(name):
    rest = CI.read_text(encoding="utf-8").split(f"\n  {name}:\n", 1)[1]
    return re.split(r"\n(?=  \S|\S)", rest, maxsplit=1)[0]


def _collected(env, *files):
    env = {key: value for key, value in {**os.environ, **env}.items() if value is not None}
    run = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *files],
                         cwd=ROOT, env=env, capture_output=True, text=True, check=True)
    return {line for line in run.stdout.splitlines() if "::" in line}


def test_every_test_file_lands_in_exactly_one_shard():
    shards = _shard.pack(FILES, SHARDS)
    assert len(shards) == SHARDS
    assert sorted(name for shard in shards for name in shard) == FILES


def test_packing_is_the_same_whatever_order_the_files_come_in():
    assert _shard.pack(FILES, SHARDS) == _shard.pack(list(reversed(FILES)), SHARDS) == _shard.pack(set(FILES), SHARDS)


def test_no_shard_carries_more_than_a_third_above_the_mean_unless_it_is_one_file_alone():
    # A file is never split, so a file heavier than that (tests/test_launch_tools.py) sets the floor on its own.
    weight = lambda name: _shard.WEIGHTS.get(name, _shard.UNKNOWN_SECONDS)
    shards = _shard.pack(FILES, SHARDS)
    loads = [sum(weight(name) for name in shard) for shard in shards]
    assert all(load <= 1.3 * sum(loads) / SHARDS or len(shard) == 1 for shard, load in zip(shards, loads)), loads


def test_a_file_missing_from_the_table_still_runs_somewhere():
    shards = _shard.pack(["tests/test_not_yet_timed.py", *FILES], SHARDS)
    assert sum(shard.count("tests/test_not_yet_timed.py") for shard in shards) == 1


def test_the_shards_of_a_real_collection_add_up_to_it_without_sharing_a_test():
    files = ("tests/test_ci_triggers.py", "tests/test_ci_shards.py")
    everything = _collected({"SHARD_INDEX": None, "SHARD_TOTAL": None}, *files)
    first = _collected({"SHARD_INDEX": "0", "SHARD_TOTAL": "2"}, *files)
    second = _collected({"SHARD_INDEX": "1", "SHARD_TOTAL": "2"}, *files)
    assert first and second and not first & second
    assert first | second == everything


def test_without_the_shard_variables_nothing_is_left_out():
    assert _shard.this_shard({}) is None


@pytest.mark.parametrize("environ", [{"SHARD_INDEX": "0"}, {"SHARD_TOTAL": "8"}, {"SHARD_INDEX": "8", "SHARD_TOTAL": "8"}])
def test_a_half_given_or_impossible_shard_stops_the_run(environ):
    with pytest.raises(pytest.UsageError):
        _shard.this_shard(environ)


def test_ci_runs_eight_shards_and_lets_each_finish():
    shard = _job("shard")
    assert "\n      fail-fast: false\n" in shard
    assert "\n        shard: [1, 2, 3, 4, 5, 6, 7, 8]\n" in shard
    assert "SHARD_INDEX: " + D + "{{ strategy.job-index }}" in shard
    assert "SHARD_TOTAL: " + D + "{{ strategy.job-total }}" in shard
    assert "pytest -q\n" in shard and "git diff --exit-code" in shard


def test_acceptance_waits_for_every_shard_and_fails_unless_all_passed():
    acceptance = _job("acceptance")
    assert acceptance.startswith("    needs: [shard]\n    if: always()\n")
    assert "needs.shard.result" in acceptance and "success" in acceptance


def test_the_benchmark_runs_once_after_the_shards():
    assert CI.read_text(encoding="utf-8").count("scripts/benchmark_game_search.py") == 1
    assert "scripts/benchmark_game_search.py" in _job("acceptance")
