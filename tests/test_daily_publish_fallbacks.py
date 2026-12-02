"""A failed daily stage keeps the last good edition live, retries only bounded transient reads, and
writes the public spend code to the log and the receipt artifact."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess

import pytest

from scripts import refresh_daily_digest as daily
from tests.test_daily_digest_freshness import bundle  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
MAINTAIN = 'scripts/maintain_spend_control.py'


def _next_day(published):
    return datetime.combine(published + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).replace(hour=8)


def _summary(now, **extra):
    return {'status': 'blocked', 'operation': 'maintenance', 'month': now.strftime('%Y-%m'), **extra}


def _json_lines(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith('{')]


def test_blocked_spend_maintenance_prints_its_public_code_and_records_it(bundle, tmp_path, capsys):
    root, pulse, store, published = bundle
    now = _next_day(published)
    receipt = tmp_path / 'receipt.json'
    summary = _summary(now, code='maintenance-unavailable', error_type='RuntimeError')
    calls = []

    def blocked(command, **kwargs):
        calls.append(command[1])
        raise subprocess.CalledProcessError(2, command, output=json.dumps(summary, sort_keys=True), stderr='PRIVATE')

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=now, runner=blocked,
                      env={'DAILY_OUTCOME_PATH': str(receipt), 'SPEND_POLICY_SHA256': 'pinned'})
    assert calls == [MAINTAIN]  # a spend block is never retried
    assert {'spend_maintenance': summary, 'exit_code': 2} in _json_lines(capsys.readouterr().out)
    outcome = json.loads(receipt.read_text())
    assert outcome['stage'] == 'spend_maintenance' and outcome['failure_category'] == 'spend_control'
    assert outcome['failure_code'] == 'maintenance-unavailable'
    assert outcome['failure_error_type'] == 'RuntimeError'
    assert outcome['previous_edition_date'] == str(published)
    assert outcome['previous_publication_id'] == pulse['publication_id']


@pytest.mark.parametrize('mutation', ['extra_field', 'unknown_code', 'unknown_error_type', 'oversized', 'not_json'])
def test_unrecognised_spend_output_is_never_printed_or_recorded(bundle, tmp_path, capsys, mutation):
    root, pulse, store, published = bundle
    now = _next_day(published)
    receipt = tmp_path / 'receipt.json'
    value = _summary(now, code='maintenance-unavailable', error_type='RuntimeError')
    if mutation == 'extra_field': value['detail'] = 'PRIVATE ledger text'
    if mutation == 'unknown_code': value['code'] = 'PRIVATE-provider-said-so'
    if mutation == 'unknown_error_type': value['error_type'] = 'PRIVATEError'
    raw = json.dumps(value)
    if mutation == 'oversized': raw = json.dumps({**value, 'pad': 'PRIVATE' * 400})
    if mutation == 'not_json': raw = 'Traceback: PRIVATE token sk-123'

    def blocked(command, **kwargs):
        raise subprocess.CalledProcessError(2, command, output=raw)

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=now, runner=blocked,
                      env={'DAILY_OUTCOME_PATH': str(receipt), 'SPEND_POLICY_SHA256': 'pinned'})
    out = capsys.readouterr().out
    assert 'PRIVATE' not in out and 'spend_maintenance' not in out
    outcome = json.loads(receipt.read_text())
    assert 'PRIVATE' not in receipt.read_text()
    assert 'failure_code' not in outcome and 'failure_error_type' not in outcome
    assert outcome['failure_category'] == 'spend_control'


def _frozen_clock(monkeypatch, start):
    clock = [start]

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(daily, 'datetime', Frozen)
    return clock


def test_short_transient_spend_read_retries_once_inline_and_publishes(bundle, tmp_path, monkeypatch, capsys):
    root, pulse, store, published = bundle
    now = _next_day(published)
    clock = _frozen_clock(monkeypatch, now)
    slept, calls = [], []
    output = tmp_path / 'github-output'
    marker = root / daily.MARKER

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    def runner(command, **kwargs):
        calls.append(command[1])
        if len(calls) == 1:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()  # the CLI alerted the owner about the transient read
            value = _summary(clock[0], code='transient-anonymous-price-read', retryable=True,
                             retry_not_before=(clock[0] + timedelta(seconds=30)).isoformat())
            raise subprocess.CalledProcessError(75, command, output=json.dumps(value))

    assert daily.refresh(root, store=store, now=now, runner=runner, sleep=sleep,
                         env={'GITHUB_OUTPUT': str(output), 'SPEND_POLICY_SHA256': 'pinned'}) is True
    assert calls == [MAINTAIN, MAINTAIN, 'scripts/run_zeitgeist.py', 'scripts/build_readme.py']
    assert slept == [30.0]
    assert not marker.exists()  # a later failure in this run still alerts the owner
    assert output.read_text().endswith('publish_required=true\n')
    assert any(line.get('spend_maintenance', {}).get('code') == 'transient-anonymous-price-read'
               for line in _json_lines(capsys.readouterr().out))


@pytest.mark.parametrize('case', ['long_retry_after', 'second_transient'])
def test_inline_spend_retry_is_bounded(bundle, tmp_path, monkeypatch, case):
    root, pulse, store, published = bundle
    now = _next_day(published)
    clock = _frozen_clock(monkeypatch, now)
    slept, calls = [], []
    receipt = tmp_path / 'receipt.json'
    wait = timedelta(minutes=5) if case == 'long_retry_after' else timedelta(seconds=30)

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    def transient(command, **kwargs):
        calls.append(command[1])
        value = _summary(clock[0], code='transient-anonymous-price-read', retryable=True,
                         retry_not_before=(clock[0] + wait).isoformat())
        raise subprocess.CalledProcessError(75, command, output=json.dumps(value))

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=now, runner=transient, sleep=sleep,
                      env={'DAILY_OUTCOME_PATH': str(receipt), 'SPEND_POLICY_SHA256': 'pinned'})
    assert calls == ([MAINTAIN] if case == 'long_retry_after' else [MAINTAIN, MAINTAIN])
    assert len(slept) == (0 if case == 'long_retry_after' else 1)
    assert json.loads(receipt.read_text())['failure_code'] == 'transient-anonymous-price-read'


def test_completion_keeps_the_public_failure_evidence(bundle, tmp_path):
    from src.zeitgeist.daily_outcomes import complete_outcome
    root, pulse, store, published = bundle
    receipt = tmp_path / 'receipt.json'
    now = _next_day(published)
    env = {'DAILY_OUTCOME_PATH': str(receipt), 'SPEND_POLICY_SHA256': 'pinned'}

    def blocked(command, **kwargs):
        raise subprocess.CalledProcessError(2, command, output=json.dumps(
            _summary(now, code='maintenance-unavailable', error_type='RuntimeError')))

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=now, runner=blocked, env=env)
    final = complete_outcome(root, dict(env, DAILY_DIGEST_OUTCOME='failure', DAILY_PUBLISH_OUTCOME='skipped'), now=now)
    assert final['failure_code'] == 'maintenance-unavailable'
    assert final['failure_error_type'] == 'RuntimeError'
    assert final['previous_edition_date'] == str(published)


@pytest.mark.parametrize('failing', [MAINTAIN, 'scripts/run_zeitgeist.py', 'scripts/build_readme.py'])
def test_any_failed_stage_keeps_the_last_good_edition_and_records_which_one(bundle, tmp_path, failing):
    root, pulse, store, published = bundle
    receipt, output = tmp_path / 'receipt.json', tmp_path / 'github-output'
    before = {str(p.relative_to(root)): p.read_bytes() for d in ('assets', 'data') for p in (root / d).rglob('*') if p.is_file()}

    def runner(command, **kwargs):
        if command[1] == failing:
            raise subprocess.CalledProcessError(1, command)

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=_next_day(published), runner=runner,
                      env={'DAILY_OUTCOME_PATH': str(receipt), 'GITHUB_OUTPUT': str(output),
                           'SPEND_POLICY_SHA256': 'pinned'})
    assert output.read_text() == 'publish_required=false\n'  # the push step never runs
    after = {str(p.relative_to(root)): p.read_bytes() for d in ('assets', 'data') for p in (root / d).rglob('*') if p.is_file()}
    assert after == before
    outcome = json.loads(receipt.read_text())
    assert outcome['status'] == 'failed' and outcome['canonical_commit'] != 'committed'
    assert outcome['previous_edition_date'] == str(published)
    assert outcome['previous_publication_id'] == pulse['publication_id']
