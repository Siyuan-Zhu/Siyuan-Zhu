"""The nightly photograph-facts workflow: a backstop schedule, dispatch with no inputs, public repository only."""

from __future__ import annotations

import re
from pathlib import Path

from tests import test_apify_build_source as apify_build_source
from tests.test_comparison_workflow import _job_header, _step_env, _top_level

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/photo_facts_nightly.yml"
COMPARISON = ROOT / ".github/workflows/comparison_run.yml"
PUBLIC = "Siyuan-Zhu/Siyuan-Zhu"
D = chr(36)
SIGN_IN = ("GCP_PROJECT_ID", "GOOGLE_CLOUD_PROJECT", "FIRESTORE_PROJECT_ID", "GCP_WIF_PROVIDER", "FIRESTORE_DATABASE_ID",
           "FIREBASE_SERVICE_ACCOUNT", "GOOGLE_APPLICATION_CREDENTIALS_JSON", "FIRESTORE_COLLECTION_PREFIX", "GEMINI_API_KEY",
           "SPEND_POLICY_SHA256", "ZEITGEIST_LIVE_LLM")


def _text():
    return WORKFLOW.read_text(encoding="utf-8")


def _job_env(text):
    block = text.split("    timeout-minutes: 10\n    env:\n", 1)[1].split("    steps:\n", 1)[0]
    return [line.strip() for line in block.splitlines()]


def _run_env(text):
    """What the run step sees: the job's settings and its own."""
    return _job_env(text) + _step_env(text[text.index("      - name: Photograph facts for tonight"):])


def _steps(text):
    body = text.split("    steps:\n", 1)[1]
    return ["      - " + part for part in body.split("\n      - ")[0:1]] + ["      - " + part for part in body.split("\n      - ")[1:]]


def test_it_runs_on_a_backstop_schedule_and_on_dispatch_with_no_inputs():
    on = _top_level(_text(), "on")
    assert re.search(r"schedule:\n\s+- cron: \"20 10 \* \* \*\"", on)
    assert "workflow_dispatch:" in on and "inputs" not in on
    for trigger in ("push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "inputs." not in _text()


def test_permissions_concurrency_condition_and_setup_match_the_comparison_run():
    text, comparison = _text(), COMPARISON.read_text(encoding="utf-8")
    for key in ("permissions", "concurrency"):
        assert _top_level(text, key) == _top_level(comparison, key), key
    assert "cancel-in-progress: false" in text
    header = _job_header(text)
    header = header.replace("    env:\n" + "".join("      " + line + "\n" for line in _job_env(text)), "")
    assert header == _job_header(comparison).replace(
        "    timeout-minutes: " + D + "{{ inputs.lead_max_usd != '' && 150 || (inputs.notice_max_usd != '' || inputs.listen_max_usd != '' || inputs.facts_max_usd != '') && 60 || 25 }}\n",
        "    timeout-minutes: 10\n").replace(
        "      - uses: actions/checkout@v4\n", "      - uses: actions/checkout@v4\n        with:\n          ref: main\n")
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu'" in header
    assert text.count("timeout-minutes:") == 1
    assert "      - uses: actions/checkout@v4\n        with:\n          ref: main\n" in text
    assert "      - uses: actions/setup-python@v5\n        with:\n          python-version: \"3.11\"\n" in text
    assert "      - run: pip install -r requirements.txt\n" in text
    assert "contents: write" not in text and "contents: read" in text
    for banned in ("upload-artifact", "git push", "git commit", "publish_readme"):
        assert banned not in text, banned


def test_a_step_fails_unless_the_repository_is_the_public_one_and_it_comes_before_the_run_step():
    text = _text()
    guard = text.index("github.repository != '" + PUBLIC + "'")
    step = text[text.rindex("\n      - ", 0, guard):text.index("\n      - ", guard)]
    assert "exit 1" in step and "run:" in step
    assert text.index("      - run: pip install -r requirements.txt") < guard < text.index("run: python scripts/photo_facts_nightly.py")


def test_it_runs_the_script_with_the_firestore_store_and_nothing_from_the_dispatcher():
    text = _text()
    env = _run_env(text)
    assert "STATE_STORE_BACKEND: firestore" in env or 'STATE_STORE_BACKEND: "firestore"' in env
    runs = [line.strip() for line in text.splitlines() if line.strip().startswith("run:") or line.strip().startswith("- run:")]
    assert any(line.endswith("python scripts/photo_facts_nightly.py") for line in runs)
    assert not any(D + "{{" in line for line in runs)


def test_the_sign_in_is_the_comparison_run_s():
    ours, theirs = _run_env(_text()), _step_env(COMPARISON.read_text(encoding="utf-8"))
    for name in SIGN_IN:
        line = next(line for line in theirs if line.startswith(name + ":"))
        assert line in ours, name


def test_no_secret_is_echoed_or_printed():
    text = _text()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("run:", "- run:")):
            assert "secrets." not in stripped and "vars." not in stripped
    for banned in ("set -x", "printenv", "echo " + D, "env |", "toJSON", "ACTIONS_STEP_DEBUG"):
        assert banned not in text, banned
    for line in text.splitlines():
        if "secrets." in line and not line.lstrip().startswith("#"):
            assert re.match(r"^ {6,10}[A-Z_0-9]+: " + re.escape(D) + r"\{\{ secrets\.", line), line


def test_the_policy_pin_is_still_identical_everywhere():
    apify_build_source.test_every_workflow_policy_pin_is_identical()
    pin = re.findall(r"SPEND_POLICY_SHA256:\s*['\"]([a-f0-9]{64})['\"]", _text())
    assert len(pin) == 1


def test_the_ledger_is_refreshed_before_the_run_step_with_the_music_run_s_environment():
    text = _text()
    music = (ROOT / ".github/workflows/music_run.yml").read_text(encoding="utf-8")
    command = "run: python scripts/maintain_spend_control.py --apply --private-report /tmp/private-spend-maintenance/evidence.json"
    assert text.count(command) == 1 and command in music
    refresh = text.index(command)
    assert (text.index("      - run: pip install -r requirements.txt") < text.index("github.repository != '" + PUBLIC + "'")
            < refresh < text.index("run: python scripts/photo_facts_nightly.py"))
    step = text[text.rindex("\n      - ", 0, refresh):text.index("\n      - ", refresh)]
    theirs = music[music.index("      - name: Refresh the spend ledger"):]
    theirs = theirs[:theirs.index("\n      - name: Choose music")]
    own = ("FIREBASE_SERVICE_ACCOUNT:", "GOOGLE_APPLICATION_CREDENTIALS_JSON:")  # its own two, beside the music run's
    assert [line for line in step.splitlines() if line.strip() and not line.strip().startswith(own)][2:] == [line for line in theirs.splitlines() if line.strip()][3:]
    assert "if:" not in step and "continue-on-error" not in text


def test_the_refresh_and_the_run_step_see_the_same_store_settings_from_the_job():
    text = _text()
    job = _job_env(text)
    assert "STATE_STORE_BACKEND: firestore" in job
    for name in ("FIRESTORE_COLLECTION_PREFIX", "FIRESTORE_DATABASE_ID", "FIRESTORE_PROJECT_ID", "GCP_PROJECT_ID",
                 "GOOGLE_CLOUD_PROJECT", "GCP_WIF_PROVIDER", "SPEND_POLICY_SHA256"):
        assert sum(line.startswith(name + ":") for line in job) == 1, name
        assert text.count("          " + name + ":") == 0, name  # on no step: only at job level
    assert text.count("STATE_STORE_BACKEND") == 1
    refresh = text[text.index("      - name: Refresh the spend ledger"):text.index("      - name: Photograph facts")]
    assert "STATE_STORE_BACKEND" not in refresh and "firestore" not in refresh.lower()


def test_the_two_credentials_are_on_the_refresh_and_the_run_step_only_and_the_same_on_both():
    text = _text()
    names = ("GOOGLE_APPLICATION_CREDENTIALS_JSON", "FIREBASE_SERVICE_ACCOUNT")
    refresh = text[text.index("      - name: Refresh the spend ledger"):text.index("      - name: Photograph facts")]
    run = text[text.index("      - name: Photograph facts"):]
    head = text[:text.index("      - name: Refresh the spend ledger")]
    for name in names:
        assert name not in head, name  # not at job level, and so not on checkout, setup or install
        assert name not in "".join(_job_env(text)), name
        line = next(line for line in refresh.splitlines() if line.strip().startswith(name + ":"))
        assert line in run.splitlines() and text.count(line) == 2 and text.count(name + ":") == 2
        assert line.strip() == name + ": " + D + "{{ secrets." + name + " }}"
    assert text.count("secrets.GOOGLE_APPLICATION_CREDENTIALS_JSON") == 2
