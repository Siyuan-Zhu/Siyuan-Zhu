"""music_run.yml: the title list and the private replay of the music choice, each step with only the keys it needs."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/music_run.yml"
COMPARISON = ROOT / ".github/workflows/comparison_run.yml"
PROVIDER_KEYS = {"GEMINI_API_KEY", "BFL_API_KEY", "UNSPLASH_ACCESS_KEY", "APIFY_TOKEN", "APIFY_API_TOKEN", "JAMENDO_CLIENT_ID"}


def _text():
    return WORKFLOW.read_text(encoding="utf-8")


def _steps():
    """Each step of the one job as (first line, whole text)."""
    body = _text().split("    steps:\n", 1)[1]
    parts = re.split(r"(?m)^      - ", body)[1:]
    return [(part.splitlines()[0], part) for part in parts]


def _step(words):
    found = [part for first, part in _steps() if words in first]
    assert len(found) == 1, words
    return found[0]


def _keys(part):
    return {name for name in re.findall(r"(?m)^          ([A-Z_0-9]+):", part) if name in PROVIDER_KEYS}


def test_only_the_owner_starts_it_by_hand_and_it_can_write_nothing_in_the_repository():
    text = _text()
    on = text[text.index("\non:\n"):text.index("\nconcurrency:\n")]
    assert "workflow_dispatch:" in on
    for trigger in ("schedule", "push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' &&" in text
    assert "contents: read" in text and "contents: write" not in text
    for banned in ("upload-artifact", "git push", "git commit", "hostinger"):
        assert banned not in text, banned


def test_it_waits_its_turn_behind_the_edition_as_the_comparison_run_does():
    def block(text):
        return text[text.index("\nconcurrency:\n"):text.index("\npermissions:\n")]
    assert block(_text()) == block(COMPARISON.read_text(encoding="utf-8"))


def test_each_step_holds_only_the_keys_it_needs():
    assert _keys(_step("Build the title list")) == {"JAMENDO_CLIENT_ID"}
    assert _keys(_step("Choose music for past nights")) == {"GEMINI_API_KEY", "JAMENDO_CLIENT_ID"}
    refresh = _keys(_step("Refresh the spend ledger"))
    assert "JAMENDO_CLIENT_ID" not in refresh and "GEMINI_API_KEY" in refresh
    for first, part in _steps():
        if "pip install" in part or "uses:" in first:
            assert "secrets." not in part, first
    job = _text().split("\njobs:\n", 1)[1].split("    steps:\n", 1)[0]
    assert "secrets.JAMENDO" not in job and "API_KEY" not in job and "TOKEN" not in job


def test_the_packages_of_the_music_steps_are_installed_by_hash():
    installs = [part for _, part in _steps() if "requirements-music.txt" in part]
    assert len(installs) == 1
    assert "pip install --require-hashes --only-binary=:all: --no-deps -r requirements-music.txt" in installs[0]


def test_a_one_line_command_with_a_colon_and_a_space_is_quoted():
    # Unquoted, YAML reads it as a second key and GitHub refuses the whole file.
    for line in _text().splitlines():
        found = re.match(r"\s*(?:- )?run: (.+)", line)
        if found and ": " in found.group(1):
            assert found.group(1)[0] in "'\"", line


def test_an_empty_dispatch_builds_nothing_and_asks_nothing():
    assert "if: inputs.build_titles == 'true'" in _step("Build the title list")
    assert "if: inputs.max_usd != ''" in _step("Refresh the spend ledger")
    assert "if: inputs.max_usd != ''" in _step("Choose music for past nights")
    on = _text()[:_text().index("\nconcurrency:\n")]
    assert re.findall(r"\n      ([a-z_]+):\n", on) == ["build_titles", "nights", "max_usd", "invented"]
    assert on.count("required: false") == 4


def test_the_ledger_is_refreshed_before_the_paid_step():
    names = [first for first, _ in _steps()]
    assert names.index("name: Refresh the spend ledger") < names.index("name: Choose music for past nights")


def test_the_inputs_reach_the_commands_only_through_the_environment():
    for first, part in _steps():
        if "        run:" in part:
            body = part.split("        run:", 1)[1]
            assert "${{" not in body, first


def _shell(part):
    body = part.split("        run: |\n", 1)[1]
    return "\n".join(line[10:] for line in body.splitlines()) + "\n"


def _run(tmp_path, part, env):
    """The step's own shell text with python and date replaced by recorders."""
    log = tmp_path / "log"
    (tmp_path / "python").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "' + str(log) + '"\n')
    (tmp_path / "date").write_text('#!/bin/sh\necho "$FAKE_HOUR"\n')
    for name in ("python", "date"):
        (tmp_path / name).chmod(0o755)
    done = subprocess.run(["bash", "-e", "-c", _shell(part)], capture_output=True, text=True,
                          env={"PATH": f"{tmp_path}{os.pathsep}/usr/bin{os.pathsep}/bin", **env})
    return done.returncode, log.read_text().splitlines() if log.exists() else None


@pytest.mark.parametrize("invented, extra", [("true", ["--invented"]), ("false", []), ("", []), ("True", [])])
def test_the_replay_gets_its_limit_and_the_invented_days_only_for_true(tmp_path, invented, extra):
    code, words = _run(tmp_path, _step("Choose music for past nights"), {"MUSIC_MAX_USD": "2.95", "MUSIC_INVENTED": invented})
    assert code == 0 and words == ["scripts/replay_music_choice.py", "run", "--max-usd", "2.95", *extra]


def test_a_limit_with_shell_in_it_stays_one_word(tmp_path):
    code, words = _run(tmp_path, _step("Choose music for past nights"), {"MUSIC_MAX_USD": "1; echo x $(id)", "MUSIC_INVENTED": ""})
    assert code == 0 and words == ["scripts/replay_music_choice.py", "run", "--max-usd", "1; echo x $(id)"]


@pytest.mark.parametrize("hour, code", [("00", 1), ("03", 1), ("08", 1), ("09", 0), ("15", 0), ("21", 0), ("22", 1), ("23", 1)])
def test_it_refuses_to_start_when_it_could_hold_up_the_night(tmp_path, hour, code):
    assert _run(tmp_path, _step("Refuse at night"), {"FAKE_HOUR": hour})[0] == code
    assert "Refuse at night" in _steps()[0][0]
