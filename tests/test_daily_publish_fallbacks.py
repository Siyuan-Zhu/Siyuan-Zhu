"""A failed daily stage keeps the last good edition live, says so, and leaves public evidence."""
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


@pytest.mark.parametrize('message,code', [
    ('Deterministic failure already recorded for this source revision', 'deterministic-failure-recorded'),
    ('Another edition claim is active', 'claim-active'),
    ('Storage unavailable: PRIVATE host detail', 'freshness-unclassified'),
])
def test_freshness_refusal_records_its_public_code_not_its_text(bundle, tmp_path, monkeypatch, message, code):
    root, pulse, store, published = bundle
    receipt = tmp_path / 'receipt.json'

    def refused(*args):
        raise RuntimeError(message)

    monkeypatch.setattr(daily, 'publication_due', refused)
    with pytest.raises(RuntimeError):
        daily.refresh(root, store=store, now=_next_day(published), runner=None,
                      env={'DAILY_OUTCOME_PATH': str(receipt)})
    outcome = json.loads(receipt.read_text())
    assert outcome['stage'] == 'freshness' and outcome['failure_code'] == code
    assert 'PRIVATE' not in receipt.read_text()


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


# Diagnosis bundle -------------------------------------------------------------------------------------------

ENV = {'GITHUB_REPOSITORY': 'Siyuan-Zhu/Siyuan-Zhu', 'GITHUB_RUN_ID': '46610126860', 'GITHUB_RUN_ATTEMPT': '1',
       'GITHUB_SHA': 'd675143c324cab436c991b5d4535e50c21c3f227', 'GEMINI_API_KEY': 'never-export-this-secret'}


def _failed_spend_outcome():
    return {'schema_version': 1, 'edition_date': '2026-12-01', 'run_id': '46610126860', 'run_attempt': '1',
            'source_revision': ENV['GITHUB_SHA'], 'trigger': 'workflow_dispatch', 'stage': 'spend_maintenance',
            'status': 'failed', 'canonical_commit': 'not_attempted', 'git_publication': 'not_started',
            'failure_category': 'spend_control', 'failure_code': 'maintenance-unavailable',
            'failure_error_type': 'RuntimeError', 'previous_publication_id': '0123456789abcdef0123',
            'previous_edition_date': '2026-11-30', 'recovery_action': 'inspect_spend_control',
            'artifact_name': 'publication-recovery-46610126860-1'}


def test_diagnosis_names_stage_code_run_sha_and_the_live_edition():
    from src.zeitgeist import diagnosis
    result = diagnosis.build(_failed_spend_outcome(), ENV)
    assert result['stage'] == 'spend_maintenance'
    assert result['public_code'] == 'maintenance-unavailable' and result['error_type'] == 'RuntimeError'
    assert result['run_url'] == 'https://github.com/Siyuan-Zhu/Siyuan-Zhu/actions/runs/46610126860/attempts/1'
    assert result['source_revision'] == ENV['GITHUB_SHA']
    assert result['public_edition'] == {'state': 'last_good_kept', 'date': '2026-11-30',
                                        'publication_id': '0123456789abcdef0123'}
    assert result['reason']['class'] == 'owner-approve'  # RuntimeError in the spend CLI: our code, needs review
    assert 'scripts/maintain_spend_control.py' in result['starting_points']
    assert all((ROOT / path).exists() for path in result['starting_points'])
    handoff = diagnosis.handoff_markdown(result)
    for fact in (result['run_url'], ENV['GITHUB_SHA'], 'spend_maintenance', 'maintenance-unavailable',
                 '2026-11-30', 'failing test', 'draft PR', 'Do not dispatch', 'SPEND_POLICY_SHA256'):
        assert fact in handoff
    assert 'never-export-this-secret' not in json.dumps(result) + handoff


@pytest.mark.parametrize('status', ['published', 'already_current', 'held_for_review'])
def test_no_diagnosis_for_a_healthy_night(status):
    from src.zeitgeist import diagnosis
    assert diagnosis.build(dict(_failed_spend_outcome(), status=status), ENV) is None


def test_a_failed_push_does_not_claim_the_old_edition_is_still_live():
    from src.zeitgeist import diagnosis
    outcome = dict(_failed_spend_outcome(), stage='publication', failure_category='publication',
                   git_publication='failed', status='requires_reconciliation', failure_code=None)
    assert diagnosis.build(outcome, ENV)['public_edition']['state'] == 'unknown'


def test_bundle_script_writes_artifact_files_and_job_summary_and_never_fails(tmp_path, capsys):
    from scripts import write_diagnosis_bundle as bundle_script
    (tmp_path / '.daily-outcomes').mkdir()
    (tmp_path / '.daily-outcomes/attempt.json').write_text(json.dumps(_failed_spend_outcome()))
    summary = tmp_path / 'step-summary.md'
    env = dict(ENV, GITHUB_STEP_SUMMARY=str(summary))
    assert bundle_script.main(root=tmp_path, env=env) == 0
    written = json.loads((tmp_path / '.daily-outcomes/diagnosis.json').read_text())
    assert written['public_code'] == 'maintenance-unavailable'
    assert 'maintenance-unavailable' in (tmp_path / '.daily-outcomes/fix-handoff.md').read_text()
    assert '2026-11-30' in summary.read_text()
    assert {'diagnosis': written} in _json_lines(capsys.readouterr().out)
    (tmp_path / '.daily-outcomes/attempt.json').write_text('{corrupt')
    assert bundle_script.main(root=tmp_path, env=env) == 0
    assert json.loads((tmp_path / '.daily-outcomes/diagnosis.json').read_text())['stage'] == 'unknown'


def test_bundle_script_removes_a_stale_bundle_after_a_healthy_night(tmp_path):
    from scripts import write_diagnosis_bundle as bundle_script
    (tmp_path / '.daily-outcomes').mkdir()
    (tmp_path / '.daily-outcomes/diagnosis.json').write_text('{}')
    (tmp_path / '.daily-outcomes/attempt.json').write_text(json.dumps(dict(_failed_spend_outcome(), status='published')))
    assert bundle_script.main(root=tmp_path, env=ENV) == 0
    assert not (tmp_path / '.daily-outcomes/diagnosis.json').exists()


def test_daily_workflow_writes_and_preserves_the_diagnosis_bundle():
    text = (ROOT / '.github/workflows/daily_zeitgeist.yml').read_text()
    job = text.split('  synthesize-pulse:', 1)[1]
    final = job.index('      - name: Finalize actual daily and Git publication outcomes')
    step = job.index('      - name: Write public diagnosis bundle')
    upload = job.index('      - name: Preserve daily outcome and any publication recovery assets')
    assert final < step < upload
    block = job[step:upload]
    assert 'if: always()' in block and 'write_diagnosis_bundle.py' in block
    assert 'secrets.' not in block
    assert '.daily-outcomes/diagnosis.json' in job[upload:]
    assert '.daily-outcomes/fix-handoff.md' in job[upload:]
