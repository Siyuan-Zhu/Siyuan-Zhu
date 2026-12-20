"""The nightly photograph-facts workflow: a backstop schedule, dispatch with no inputs, public repository only."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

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
    body = "\n" + text.split("    steps:\n", 1)[1]
    return ["      - " + part for part in body.split("\n      - ")[1:]]


def test_it_runs_on_a_backstop_schedule_and_on_dispatch_with_no_inputs():
    on = _top_level(_text(), "on")
    assert re.findall(r"- cron: \"([^\"]+)\"", on) == ["0 10 * * *", "20 11 * * *", "40 12 * * *"]
    assert "workflow_dispatch:" in on and "inputs" not in on
    for trigger in ("push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "inputs." not in _text()


HOURS_IF = "        if: steps.hours.outputs.quiet != 'true'\n"


def _plain(text):
    """The workflow without its first step and the condition each later step carries from it."""
    start = text.index("      - id: hours\n")
    text = text[:start] + text[text.index("      - uses: actions/checkout@v4", start):]
    return text.replace(HOURS_IF, "")


def test_permissions_concurrency_condition_and_setup_match_the_comparison_run():
    text, comparison = _text(), COMPARISON.read_text(encoding="utf-8")
    for key in ("permissions", "concurrency"):
        assert _top_level(text, key) == _top_level(comparison, key), key
    assert "cancel-in-progress: false" in text
    header = _job_header(_plain(text))
    header = header.replace("    env:\n" + "".join("      " + line + "\n" for line in _job_env(text)), "")
    # The same header, but the job runs only in the public repository (the sandbox skips, it does not fail), its timeout
    # is 10 minutes and it checks out main.
    assert header == _job_header(comparison).replace(
        "    timeout-minutes: " + D + "{{ inputs.lead_max_usd != '' && 150 || (inputs.notice_max_usd != '' || inputs.listen_max_usd != '' || inputs.facts_max_usd != '') && 60 || 25 }}\n",
        "    timeout-minutes: 10\n").replace(
        "      (github.repository == 'Siyuan-Zhu/readme-live-sandbox' || github.repository == 'Siyuan-Zhu/Siyuan-Zhu')\n",
        "      github.repository == 'Siyuan-Zhu/Siyuan-Zhu'\n").replace(
        "      - uses: actions/checkout@v4\n", "      - uses: actions/checkout@v4\n        with:\n          ref: main\n")
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu'" in header
    assert "readme-live-sandbox" not in text
    assert text.count("timeout-minutes:") == 1
    assert "contents: write" not in text and "contents: read" in text
    for banned in ("upload-artifact", "git push", "git commit", "publish_readme"):
        assert banned not in text, banned


def test_no_step_checks_the_repository_because_the_job_condition_admits_only_the_public_one():
    text = _text()
    assert "Refuse outside" not in text and "github.repository !=" not in text and "exit 1" not in text
    header = text.split("    runs-on:", 1)[0]
    assert "github.repository == '" + PUBLIC + "'" in header and "github.repository ==" not in header.replace(
        "github.repository == '" + PUBLIC + "'", "")


def test_the_window_in_which_a_start_counts_as_running_is_longer_than_the_job_timeout():
    from datetime import timedelta

    from scripts import photo_facts_nightly as nightly

    (minutes,) = re.findall(r"^    timeout-minutes: (\d+)\n", _text(), re.M)
    assert nightly.IN_FLIGHT > timedelta(minutes=int(minutes))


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
    assert text.index("      - run: pip install -r requirements.txt") < refresh < text.index("run: python scripts/photo_facts_nightly.py")
    step = text[text.rindex("\n      - ", 0, refresh):text.index("\n      - ", refresh)]
    theirs = music[music.index("      - name: Refresh the spend ledger"):]
    theirs = theirs[:theirs.index("\n      - name: Choose music")]
    own = ("FIREBASE_SERVICE_ACCOUNT:", "GOOGLE_APPLICATION_CREDENTIALS_JSON:")  # its own two, beside the music run's
    ours = [line for line in step.splitlines() if line.strip() and not line.strip().startswith(own + ("if:",))]
    assert ours == [line for line in theirs.splitlines() if line.strip() and not line.strip().startswith("if:")]
    assert "if: steps.hours.outputs.quiet != 'true'" in step and "continue-on-error" not in text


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


def test_the_header_says_what_is_true_of_the_trigger_and_the_token():
    head = _text().split("\non:\n", 1)[0]
    flat = " ".join(line.lstrip("# ") for line in head.splitlines())
    assert "Nothing dispatches it yet" in flat and "the schedule is the trigger" in flat
    assert "The OIDC token (id-token: write) is available to every step, as in the other paid workflows" in flat
    assert "main trigger is a dispatch" not in flat


def test_the_first_step_has_no_credentials_and_every_other_step_waits_for_its_answer():
    text = _text()
    steps = _steps(text)
    first, rest = steps[0], steps[1:]
    assert first.startswith("      - id: hours\n") and "env:" not in first and "secrets." not in first and "vars." not in first
    assert "- uses:" not in first and "GEMINI_API_KEY" not in first
    for name in ("GOOGLE_APPLICATION_CREDENTIALS_JSON", "FIREBASE_SERVICE_ACCOUNT", "GEMINI_API_KEY"):
        assert name not in text[:text.index("      - name: Refresh the spend ledger")], name
    for step in rest:
        assert "if: steps.hours.outputs.quiet != 'true'" in step, step.splitlines()[0]


def _hours(tmp_path, monkeypatch, instant):
    """Run the first step's code as it is written, with the clock set to this UTC instant."""
    import datetime

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz)

    out = tmp_path / "output"
    out.write_text("", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr(datetime, "datetime", Clock)
    body = _text().split("      - id: hours\n", 1)[1].split("        run: |\n", 1)[1].split("      - uses:", 1)[0]
    exec(compile("\n".join(line[10:] for line in body.splitlines()), "hours", "exec"), {"__name__": "hours"})
    return out.read_text(encoding="utf-8").strip()


def _utc(*parts):
    from datetime import datetime, timezone

    return datetime(*parts, tzinfo=timezone.utc)


@pytest.mark.parametrize("instant, quiet", [
    (_utc(2026, 12, 17, 5, 0), False), (_utc(2026, 12, 17, 7, 44), False), (_utc(2026, 12, 17, 7, 45), True),
    (_utc(2026, 12, 17, 8, 0), True), (_utc(2026, 12, 17, 9, 59), True), (_utc(2026, 12, 17, 10, 0), False), (_utc(2026, 12, 17, 9, 59, 59), True), (_utc(2026, 12, 17, 10, 0, 0), False),
    (_utc(2026, 12, 17, 7, 44, 59), False),
    (_utc(2026, 12, 17, 10, 20), False),
    (_utc(2026, 7, 15, 6, 44), False), (_utc(2026, 7, 15, 6, 45), True), (_utc(2026, 7, 15, 8, 59), True),
    (_utc(2026, 7, 15, 9, 0), False),
    (_utc(2027, 3, 14, 6, 59), False), (_utc(2027, 3, 14, 7, 0), True), (_utc(2027, 3, 14, 9, 0), False)])
def test_the_first_step_says_quiet_from_02_45_up_to_05_00_in_new_york(tmp_path, monkeypatch, instant, quiet):
    assert _hours(tmp_path, monkeypatch, instant) == "quiet=" + ("true" if quiet else "false")


def test_the_first_step_reads_the_new_york_clock_and_needs_nothing_installed():
    first = _steps(_text())[0]
    assert 'zoneinfo.ZoneInfo("America/New_York")' in first and "shell: python3 {0}" in first
