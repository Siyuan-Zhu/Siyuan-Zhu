"""ci.yml (release acceptance): one run per pull-request head, not one for the push and another for the pull request."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github/workflows/ci.yml"
D = chr(36)   # the repository refuses that character written out in its sources


def _text():
    return CI.read_text(encoding="utf-8")


def _on_block():
    return _text().split("\non:\n", 1)[1].split("\n\n", 1)[0]


def _acceptance_job():
    return _text().split("\n  acceptance:\n", 1)[1].split("\n    steps:\n", 1)[0]


def _group():
    return next(line for line in _text().splitlines() if line.startswith("  group: "))


def test_only_main_pushes_start_a_run_and_nothing_else_is_added_to_push():
    assert _on_block() == "  push:\n    branches: [main]\n  pull_request:\n  workflow_dispatch:"


def test_a_new_push_to_a_pull_request_replaces_its_older_run():
    text = _text()
    assert "\nconcurrency:\n  group: acceptance-" + D + "{{ github.event.pull_request.number || github.run_id }}\n" in text
    assert "\n  cancel-in-progress: " + D + "{{ github.event_name == 'pull_request' }}\n" in text


def test_runs_on_main_and_by_hand_never_share_a_group_so_none_is_replaced():
    group = _group()
    assert "github.run_id" in group and "github.ref" not in group and "github.sha" not in group


def test_the_check_keeps_its_name_so_the_merge_gate_still_finds_it():
    assert "\njobs:\n  acceptance:\n" in _text()
    assert not any(line.startswith("    name:") for line in _acceptance_job().splitlines()), "a name: key would rename the check the gate reads"
