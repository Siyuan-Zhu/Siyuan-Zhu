"""SIY-624: a blocked spend maintenance names its public rule in the job log and the outcome artifact.

On Dec 1 and Dec 8 `maintain_spend_control.py --apply` exited 2 and the run showed only the exit status,
because its public summary line was captured and discarded. These tests pin that the validated summary
reaches stdout and `attempt.json`, and that nothing outside the public vocabulary ever does.
"""
from datetime import datetime, timedelta, timezone
import json
import subprocess

import pytest

from scripts import refresh_daily_digest as daily
from tests.test_daily_digest_freshness import bundle  # noqa: F401  (fixture)

MAINTAIN = 'scripts/maintain_spend_control.py'


def _next_day(published):
    return datetime.combine(published + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).replace(hour=7)


def _summary(now, **fields):
    return {'status': 'blocked', 'operation': 'maintenance', 'month': now.strftime('%Y-%m'), **fields}


def _json_lines(text):
    return [json.loads(line) for line in text.splitlines() if line.startswith('{')]


def _blocked_run(root, store, now, receipt, stdout):
    calls = []

    def runner(command, **kwargs):
        calls.append(command[1])
        raise subprocess.CalledProcessError(2, command, output=stdout, stderr='PRIVATE stderr')

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=now, runner=runner,
                      env={'DAILY_OUTCOME_PATH': str(receipt), 'SPEND_POLICY_SHA256': 'pinned'})
    return calls


def test_blocked_spend_maintenance_prints_and_records_its_public_code(bundle, tmp_path, capsys):
    root, pulse, store, published = bundle
    now = _next_day(published)
    receipt = tmp_path / 'receipt.json'
    summary = _summary(now, code='maintenance-unavailable', error_type='RuntimeError')
    calls = _blocked_run(root, store, now, receipt, json.dumps(summary, sort_keys=True))
    assert calls == [MAINTAIN]  # a spend block is never retried
    assert {'spend_maintenance': summary, 'exit_code': 2} in _json_lines(capsys.readouterr().out)
    outcome = json.loads(receipt.read_text())
    assert outcome['stage'] == 'spend_maintenance' and outcome['failure_category'] == 'spend_control'
    assert outcome['failure_code'] == 'maintenance-unavailable'
    assert outcome['failure_error_type'] == 'RuntimeError'


@pytest.mark.parametrize('mutation', ['extra_field', 'unknown_code', 'unknown_error_type', 'oversized',
                                      'not_json', 'duplicate_key'])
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
    if mutation == 'not_json': raw = 'Traceback (most recent call last): PRIVATE token sk-123'
    if mutation == 'duplicate_key': raw = raw[:-1] + ', "code": "PRIVATE-second-code"}'
    _blocked_run(root, store, now, receipt, raw)
    out = capsys.readouterr().out
    assert 'PRIVATE' not in out and 'spend_maintenance' not in out
    assert 'PRIVATE' not in receipt.read_text()
    outcome = json.loads(receipt.read_text())
    assert 'failure_code' not in outcome and 'failure_error_type' not in outcome
    assert outcome['failure_category'] == 'spend_control'


def test_completion_keeps_the_spend_code(bundle, tmp_path):
    from src.zeitgeist.daily_outcomes import complete_outcome
    root, pulse, store, published = bundle
    now = _next_day(published)
    receipt = tmp_path / 'receipt.json'
    _blocked_run(root, store, now, receipt, json.dumps(
        _summary(now, code='maintenance-unavailable', error_type='RuntimeError')))
    final = complete_outcome(root, {'DAILY_OUTCOME_PATH': str(receipt), 'DAILY_DIGEST_OUTCOME': 'failure',
                                    'DAILY_PUBLISH_OUTCOME': 'skipped'}, now=now)
    assert final['failure_code'] == 'maintenance-unavailable'
    assert final['failure_error_type'] == 'RuntimeError'
