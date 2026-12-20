"""music_run.yml: the title list and the private replay of the music choice, each step with only the keys it needs."""

from __future__ import annotations

import datetime
import json
import re
import subprocess
import sys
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
    assert _keys(_step("Store the photographs' addresses")) == {"UNSPLASH_ACCESS_KEY"}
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
    assert "if: inputs.nights != ''" in _step("Store the photographs' addresses")
    on = _text()[:_text().index("\nconcurrency:\n")]
    assert re.findall(r"\n      ([a-z_]+):\n", on) == ["build_titles", "nights", "max_usd", "way", "invented", "practice", "revote_model"]
    assert on.count("required: false") == 7
    assert "type: boolean\n        required: false\n        default: false" in on.split("      practice:")[1].split("      revote_model:")[0]
    assert 'type: string\n        required: false\n        default: ""' in on.split("      revote_model:")[1]


def test_no_photograph_is_asked_for_a_practice_evening():
    assert "if: inputs.nights != '' && !inputs.practice" in _step("Store the photographs' addresses")


def test_the_ledger_is_refreshed_before_the_paid_step():
    names = [first for first, _ in _steps()]
    assert names.index("name: Refresh the spend ledger") < names.index("name: Choose music for past nights")
    assert names.index("name: Refresh the spend ledger") < names.index("name: Ask the music readers again")


def test_a_photograph_that_is_gone_cannot_stop_the_paid_choice():
    names = [first for first, _ in _steps()]
    assert names.index("name: Choose music for past nights") < names.index("name: Store the photographs' addresses")


def test_the_addresses_are_asked_for_the_nights_of_the_dispatch():
    part = _step("Store the photographs' addresses")
    assert "SOUND_REPLAY_DATES: " + chr(36) + "{{ inputs.nights }}" in part
    assert "run: python scripts/store_photo_addresses.py" in part and (ROOT / "scripts/store_photo_addresses.py").is_file()


def test_the_inputs_reach_the_commands_only_through_the_environment():
    for first, part in _steps():
        if "        run:" in part:
            body = part.split("        run:", 1)[1]
            assert chr(36) not in body and "inputs." not in body, first


def _utc(text):
    return datetime.datetime.fromisoformat(text).replace(tzinfo=datetime.timezone.utc)


def _run(part, monkeypatch, env=None, now=_utc("2026-12-19T17:30"), returncode=0):
    """The step's own Python, with the clock and the started program replaced."""
    calls = []
    body = part.split("        run: |\n", 1)[1]
    code = "\n".join(line[10:] for line in body.splitlines()) + "\n"
    for name, value in {"MUSIC_WAY": "", "MUSIC_PRACTICE": "false", **(env or {})}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: calls.append(list(command)) or
                        subprocess.CompletedProcess(command, returncode))

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            assert str(tz) == "America/New_York"
            return cls.fromtimestamp(now.timestamp(), tz)

    monkeypatch.setattr(datetime, "datetime", Clock)
    try:
        exec(compile(code, "music_run.yml", "exec"), {"__name__": "__main__"})
    except SystemExit as stopped:
        return stopped.code or 0, calls
    return 0, calls


@pytest.mark.parametrize("invented, extra", [("true", ["--invented"]), ("false", []), ("", [])])
def test_the_replay_gets_its_limit_and_the_invented_days_only_for_true(monkeypatch, invented, extra):
    code, calls = _run(_step("Choose music for past nights"), monkeypatch, {"MUSIC_MAX_USD": " 2.95 ", "MUSIC_INVENTED": invented})
    assert code == 0
    assert calls == [[sys.executable, "scripts/replay_music_choice.py", "run", "--max-usd", "2.95", *extra]]


@pytest.mark.parametrize("invented", ["True", "yes", "1", "flase"])
def test_another_value_for_invented_is_refused_before_anything_is_paid(monkeypatch, invented):
    code, calls = _run(_step("Choose music for past nights"), monkeypatch, {"MUSIC_MAX_USD": "1", "MUSIC_INVENTED": invented})
    assert code and calls == []


@pytest.mark.parametrize("way, script, extra", [
    ("", "replay_music_choice", []), ("questions", "replay_music_choice", []),
    ("measured", "replay_by_measure", []), ("measured_again", "replay_by_measure", ["--again"])])
def test_the_way_names_the_replay_that_is_started(monkeypatch, way, script, extra):
    code, calls = _run(_step("Choose music for past nights"), monkeypatch, {"MUSIC_MAX_USD": "1", "MUSIC_INVENTED": "", "MUSIC_WAY": way})
    assert code == 0 and calls == [[sys.executable, f"scripts/{script}.py", "run", "--max-usd", "1", *extra]]
    assert (ROOT / f"scripts/{script}.py").is_file()


@pytest.mark.parametrize("way, extra", [("measured", ["--practice"]), ("measured_again", ["--again", "--practice"])])
def test_practice_adds_its_flag_for_the_ways_by_measure(monkeypatch, way, extra):
    code, calls = _run(_step("Choose music for past nights"), monkeypatch,
                       {"MUSIC_MAX_USD": "1", "MUSIC_INVENTED": "", "MUSIC_WAY": way, "MUSIC_PRACTICE": "true"})
    assert code == 0 and calls == [[sys.executable, "scripts/replay_by_measure.py", "run", "--max-usd", "1", *extra]]


@pytest.mark.parametrize("way, practice", [("questions", "true"), ("", "true"), ("measured", "True"), ("measured", "yes")])
def test_practice_with_the_questions_or_in_another_form_is_refused_before_anything_is_paid(monkeypatch, way, practice):
    code, calls = _run(_step("Choose music for past nights"), monkeypatch,
                       {"MUSIC_MAX_USD": "1", "MUSIC_INVENTED": "", "MUSIC_WAY": way, "MUSIC_PRACTICE": practice})
    assert code and calls == []


@pytest.mark.parametrize("way, invented", [("Measured", ""), ("measure", ""), ("measured", "true"), ("measured_again", "true")])
def test_another_way_or_the_invented_days_by_measure_are_refused_before_anything_is_paid(monkeypatch, way, invented):
    code, calls = _run(_step("Choose music for past nights"), monkeypatch, {"MUSIC_MAX_USD": "1", "MUSIC_INVENTED": invented, "MUSIC_WAY": way})
    assert code and calls == []


def test_a_failed_replay_fails_the_job(monkeypatch):
    code, _ = _run(_step("Choose music for past nights"), monkeypatch, {"MUSIC_MAX_USD": "1", "MUSIC_INVENTED": ""}, returncode=3)
    assert code == 3


def test_a_limit_with_shell_in_it_stays_one_word(monkeypatch):
    _, calls = _run(_step("Choose music for past nights"), monkeypatch, {"MUSIC_MAX_USD": "1; echo x", "MUSIC_INVENTED": ""})
    assert calls[0][-1] == "1; echo x"


HOUR = "refused: it is not 05:00 to 21:59 in New York"
EDITION = "refused: today's edition is not on main"


def _feed(folder, *dates):
    (folder / "data").mkdir()
    (folder / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": day, "word": "Kiln"} for day in dates]}), encoding="utf-8")


def _gate(monkeypatch, folder, now):
    monkeypatch.chdir(folder)
    return _run(_step("Refuse at night"), monkeypatch, now=_utc(now))[0]


@pytest.mark.parametrize("now, answer", [
    ("2026-12-19T09:59", HOUR), ("2026-12-19T10:00", 0), ("2026-12-20T02:59", 0), ("2026-12-20T03:00", HOUR),  # winter: 04:59, 05:00, 21:59, 22:00
    ("2026-07-19T08:59", HOUR), ("2026-07-19T09:00", 0), ("2026-07-20T01:59", 0), ("2026-07-20T02:00", HOUR),  # summer: the same four
])
def test_with_today_s_edition_there_it_starts_from_05_00_to_21_59_in_new_york(now, answer, tmp_path, monkeypatch):
    _feed(tmp_path, now[:8] + "19", now[:8] + "18")
    assert _gate(monkeypatch, tmp_path, now) == answer


@pytest.mark.parametrize("dates", [("2026-12-18", "2026-12-17"), ("2026-12-20", "2026-12-19"), (), (None,), (20261219,)])
def test_it_refuses_when_the_newest_edition_of_the_public_feed_is_not_today_s(dates, tmp_path, monkeypatch):
    _feed(tmp_path, *dates)
    assert _gate(monkeypatch, tmp_path, "2026-12-19T17:00") == EDITION


@pytest.mark.parametrize("content", [None, b"", b"{", b"[]", b"null", b'{"entries": null}', b'{"entries": [1]}', b'{"entries": [{}]}', bytes([0xFF, 0xFE])])
def test_it_refuses_when_the_public_feed_is_missing_or_broken(content, tmp_path, monkeypatch):
    if content is not None:
        (tmp_path / "data").mkdir()
        (tmp_path / "data/pulse_feed.json").write_bytes(content)
    assert _gate(monkeypatch, tmp_path, "2026-12-19T17:00") == EDITION


def test_the_gate_reads_the_feed_that_the_page_s_join_takes_for_the_current_edition(tmp_path):
    from src.sound import handover

    _feed(tmp_path, "2026-12-18", "2026-12-19")
    assert handover.FEED_PATH in _step("Refuse at night") and max(handover._feed(tmp_path)) == "2026-12-19"


def test_the_hour_is_checked_before_anything_is_installed_or_run():
    names = [part for _, part in _steps()]
    first_work = next(i for i, part in enumerate(names) if "pip install" in part or "python scripts/" in part)
    assert next(i for i, part in enumerate(names) if "Refuse at night" in part) < first_work


def test_no_dollar_sign_stands_outside_githubs_own_expressions():
    assert chr(36) not in _text().replace(chr(36) + "{{", "")


# the revote: the three readers asked again, with another model, on the lists that stored practice evenings made

REVOTE = "Ask the music readers again"
REVOTE_ENV = {"MUSIC_MAX_USD": "1.50", "MUSIC_INVENTED": "", "MUSIC_PRACTICE": "true"}


def test_the_revote_has_a_step_of_its_own_with_only_the_key_of_the_model_and_the_old_step_stands_aside_for_it():
    assert _keys(_step(REVOTE)) == {"GEMINI_API_KEY"}
    assert "if: inputs.max_usd != '' && inputs.revote_model != ''" in _step(REVOTE)
    assert "if: inputs.max_usd != '' && inputs.revote_model == ''" in _step("Choose music for past nights")
    assert "if: inputs.nights != '' && !inputs.practice" in _step("Store the photographs' addresses")
    for line in ("SOUND_REPLAY_DATES: " + chr(36) + "{{ inputs.nights }}", "MUSIC_REVOTE_MODEL: " + chr(36) + "{{ inputs.revote_model }}"):
        assert line in _step(REVOTE)


@pytest.mark.parametrize("model", ["gemini-4-hydrogen", "gemini-4-neon"])
def test_a_revote_runs_its_script_with_the_model_and_the_limit(monkeypatch, model):
    code, calls = _run(_step(REVOTE), monkeypatch, {**REVOTE_ENV, "MUSIC_REVOTE_MODEL": model})
    assert code == 0 and calls == [[sys.executable, "scripts/revote_music.py", "run", "--max-usd", "1.50", "--model", model]]
    assert (ROOT / "scripts/revote_music.py").is_file()


@pytest.mark.parametrize("model", ["", "gemini-3.8-flash", "gemini-4-hydrogen ", "Gemini-4-Neon", "gemini-4-xenon", "hydrogen"])
def test_any_other_model_for_a_revote_is_refused_before_anything_is_paid(monkeypatch, model):
    code, calls = _run(_step(REVOTE), monkeypatch, {**REVOTE_ENV, "MUSIC_REVOTE_MODEL": model})
    assert code and calls == []


@pytest.mark.parametrize("practice", ["false", "", "True", "yes"])
def test_a_revote_is_only_for_the_stored_practice_evenings(monkeypatch, practice):
    code, calls = _run(_step(REVOTE), monkeypatch, {**REVOTE_ENV, "MUSIC_REVOTE_MODEL": "gemini-4-neon", "MUSIC_PRACTICE": practice})
    assert code and calls == []


def test_a_revote_does_not_take_the_invented_days_and_a_limit_with_shell_in_it_stays_one_word(monkeypatch):
    code, calls = _run(_step(REVOTE), monkeypatch, {**REVOTE_ENV, "MUSIC_REVOTE_MODEL": "gemini-4-neon", "MUSIC_INVENTED": "true"})
    assert code and calls == []
    _, calls = _run(_step(REVOTE), monkeypatch, {**REVOTE_ENV, "MUSIC_REVOTE_MODEL": "gemini-4-neon", "MUSIC_MAX_USD": "1; echo x"})
    assert calls[0][calls[0].index("--max-usd") + 1] == "1; echo x"


GATE = {"MUSIC_PRACTICE": "true", "MUSIC_MAX_USD": "1.00", "MUSIC_INVENTED": "", "MUSIC_NIGHTS": "2026-11-24-g1"}
NOT_ALLOWED = "Refuse a revote that is not allowed"


def test_the_night_step_is_left_as_it_was_and_the_revote_checks_have_a_step_of_their_own_before_the_first_install():
    names = [first for first, _ in _steps()]
    night, own = (next(i for i, part in enumerate(names) if words in part) for words in ("Refuse at night", NOT_ALLOWED))
    first_work = next(i for i, part in enumerate(names) if "pip install" in part or "python scripts/" in part)
    assert night + 1 == own < first_work
    assert "MUSIC_" not in _step("Refuse at night") and "revote" not in _step("Refuse at night")  # arm T copies that step and asserts that it is the same


@pytest.mark.parametrize("model", ["gemini-3.8-flash", "gemini-4-xenon", "x"])
def test_the_step_before_any_install_or_call_refuses_a_model_that_may_not_revote(monkeypatch, model):
    assert _run(_step(NOT_ALLOWED), monkeypatch, {**GATE, "MUSIC_REVOTE_MODEL": model})[0] == "refused: the revote model must be gemini-4-hydrogen, gemini-4-neon or empty"
    for ok in ("", "gemini-4-hydrogen", "gemini-4-neon"):
        assert _run(_step(NOT_ALLOWED), monkeypatch, {**GATE, "MUSIC_REVOTE_MODEL": ok})[0] == 0


@pytest.mark.parametrize("env", [{"MUSIC_PRACTICE": "false"}, {"MUSIC_PRACTICE": ""}, {"MUSIC_PRACTICE": "True"}, {"MUSIC_MAX_USD": ""}, {"MUSIC_MAX_USD": "  "},
                                 {"MUSIC_INVENTED": "true"}, {"MUSIC_INVENTED": "True"}, {"MUSIC_INVENTED": "yes"}, {"MUSIC_NIGHTS": ""}, {"MUSIC_NIGHTS": " "}])
def test_the_step_refuses_a_revote_that_is_not_for_practice_with_a_total_and_without_the_invented_days(monkeypatch, env):
    code = _run(_step(NOT_ALLOWED), monkeypatch, {**GATE, **env, "MUSIC_REVOTE_MODEL": "gemini-4-neon"})[0]
    assert code == "refused: a revote needs practice true, nights, a total in dollars and invented false or empty"
    assert _run(_step(NOT_ALLOWED), monkeypatch, {**GATE, **env, "MUSIC_REVOTE_MODEL": ""})[0] == 0


def test_the_step_takes_the_values_from_the_dispatch_through_its_environment():
    part = _step(NOT_ALLOWED)
    for name, value in (("MUSIC_PRACTICE", "practice"), ("MUSIC_MAX_USD", "max_usd"), ("MUSIC_INVENTED", "invented"), ("MUSIC_NIGHTS", "nights"), ("MUSIC_REVOTE_MODEL", "revote_model")):
        assert f"{name}: " + chr(36) + "{{ inputs." + value + " }}" in part
    assert "shell: python" in part and _keys(part) == set()


def test_the_revote_total_the_script_takes_is_two_dollars_at_most_and_the_description_says_so():
    from decimal import Decimal

    from scripts import revote_music

    assert revote_music.MAX_USD <= Decimal("2.00")
    assert "revote" in _text().split("      max_usd:")[1].split("      way:")[0]
