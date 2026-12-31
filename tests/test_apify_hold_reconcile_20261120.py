"""One-time settlement of the stale 2026-11-20 Apify hold from Apify's own run record.

Twin of test_apify_hold_reconcile.py for the second hold, run after its allowance period ended
under the credit-only reload policy shape. Synthetic accounting values only: the reviewed
constants are the sole real identifiers.
"""
import copy
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import httpx
from types import SimpleNamespace

import pytest

from scripts import apify_hold_reconcile as shared
from scripts import reconcile_apify_hold_20261120 as hold
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import provider_lifecycle as lifecycle
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_automatic_spend import fixtures, refresh, with_approved_reload
from tests.test_automatic_spend_runtime import PrivateWire

# After the hold's allowance period (2026-10-26 to 2026-11-25T23:59:59.999Z) ended.
NOW = datetime(2026, 11, 26, 7, tzinfo=timezone.utc)
USER = 'SyntheticUser01'
OLD_TOKEN, NEW_TOKEN = 'c' * 16, 'd' * 16
OPERATION = 'instagram-post-scraper'
FINISHED = '2026-11-20T08:19:00.000Z'


def run_body(**changes):
    body = {'id': hold.RUN_ID, 'userId': USER, 'actId': lifecycle.APIFY_ACTOR_ID,
            'status': 'SUCCEEDED', 'buildNumber': '0.0.648', 'finishedAt': FINISHED, 'usageTotalUsd': 0.0034,
            'chargedEventCounts': {'post': 2}, 'accountedChargedEventCounts': {'post': 2}}
    body.update(changes)
    return body


def reservation(**changes):
    """Mirrors the real record's exact key set with synthetic values."""
    record = {
        'operation': OPERATION, 'status': 'reserved',
        'request_sha256': hashlib.sha256(b'synthetic request').hexdigest(),
        'provider': 'apify',
        'submission_metadata': {'actor_id': lifecycle.APIFY_ACTOR_ID, 'build': '0.0.648', 'user_id': USER},
        'credential_fingerprint': OLD_TOKEN,
        'allowance_period_id': '2026-10-26T00:00:00.000Z/2026-11-25T23:59:59.999Z',
        'automatic_policy_sha256': auto.digest('older approved policy'),
        'max_gross_usd': hold.MAX, 'submitted_at': '2026-11-20T08:17:44.512331Z',
        'created_at': hold.CREATED_AT, 'request_context': {},
        'provider_request_id': hold.RUN_ID}
    record.update(changes)
    return record


class FakeRuns:
    def __init__(self, *bodies):
        self.bodies = list(bodies)
        self.calls = []

    def __call__(self, run_id):
        self.calls.append(run_id)
        if not self.bodies:
            raise AssertionError('The run was read again')
        return copy.deepcopy(self.bodies.pop(0))


def setup(monkeypatch, **record_changes):
    # main() takes no time of its own, and the made-up policy ends one day: the program's clock stands still too.
    monkeypatch.setattr('scripts.apify_hold_reconcile.datetime', SimpleNamespace(now=lambda zone: NOW))
    ledger, policy, _ = fixtures(NOW)
    policy = with_approved_reload(policy)
    for item in (policy['providers']['apify']['account'], ledger['providers']['apify']):
        item['operation_caps_usd'] = {OPERATION: '.20'}
    policy['providers']['apify']['account_fingerprint'] = hashlib.sha256(USER.encode()).hexdigest()[:16]
    sha = auto.digest(policy)
    account = ledger['providers']['apify']
    account['credential_fingerprint'] = NEW_TOKEN
    account['credential_rebinds'] = [{'from': OLD_TOKEN, 'to': NEW_TOKEN, 'at': '2026-11-10T00:00:00Z'}]
    ledger.update(month='2026-11', automatic_policy_sha256=sha, cash_ceiling_usd='30.00',
                  credit_only_providers=policy['credit_only_providers'],
                  reservations={hold.RESERVATION_ID: reservation(**record_changes)})
    wire = PrivateWire(monkeypatch, {'2026-11': ledger, 'policy_' + sha: policy})
    return wire, sha, ledger, policy


def stable():
    return FakeRuns(run_body(), run_body())


@pytest.mark.parametrize('unknown', [False, True])
def test_terminal_stable_run_settles_once_and_repeat_reconciles(monkeypatch, unknown):
    wire, sha, ledger, policy = setup(monkeypatch)
    wire.unknown_post = 1 if unknown else None
    runs = stable()
    result = hold.reconcile(wire.store, sha, fetch_run=runs, reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert result == {'status': 'applied_or_reconciled', 'actual_gross_usd': '0.0034', 'basis': 'run_usage'}
    assert runs.calls == [hold.RUN_ID, hold.RUN_ID]
    after = wire.docs['2026-11']
    settled = after['reservations'][hold.RESERVATION_ID]
    assert settled['status'] == 'settled' and settled['actual_gross_usd'] == '0.0034'
    assert settled['billing_reference'].startswith('provider_usage_v1:')
    assert 'reconciliation_required' not in after
    # Only the one reservation changes; its admission facts (older policy and token) stay as created.
    expected = copy.deepcopy(ledger)
    expected['reservations'][hold.RESERVATION_ID] = {
        **reservation(), **{k: settled[k] for k in ('status', 'actual_gross_usd', 'billing_reference', 'usage_receipt')}}
    assert after == expected
    assert settled['credential_fingerprint'] == OLD_TOKEN
    assert settled['automatic_policy_sha256'] != sha
    receipt = settled['usage_receipt']
    assert receipt['credential_fingerprint'] == NEW_TOKEN
    normal = lifecycle.usage_receipt(
        SimpleNamespace(reservation_id=hold.RESERVATION_ID, credential_fingerprint=NEW_TOKEN),
        'apify', OPERATION, settled['request_sha256'], hold.RUN_ID, '0.0034', {})
    assert set(receipt) == set(normal)
    assert receipt['accounting_policy'] == 'provider_usage_v1'
    assert receipt['evidence_sha256'] == lifecycle.request_digest(
        {'id': hold.RUN_ID, 'status': 'SUCCEEDED', 'usageTotalUsd': 0.0034, 'finishedAt': FINISHED})
    journal = wire.docs[hold.RECEIPT_ID]
    assert journal['usage_receipt'] == receipt and journal['reservation_id'] == hold.RESERVATION_ID
    assert journal['reservation_credential_fingerprint'] == OLD_TOKEN
    # Repeat or uncertain dispatch reconciles from the durable receipt: no new read, no new write.
    again = hold.reconcile(wire.store, sha, fetch_run=FakeRuns(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert again == result and len(wire.posts) == 1


def test_plan_reads_the_run_but_writes_nothing(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    result = hold.reconcile(wire.store, sha, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, now=NOW)
    assert result == {'status': 'planned', 'actual_gross_usd': '0.0034', 'basis': 'run_usage'}
    assert not wire.posts and wire.docs['2026-11'] == ledger and hold.RECEIPT_ID not in wire.docs


@pytest.mark.parametrize('second', [
    run_body(usageTotalUsd=0.0035),
    run_body(chargedEventCounts={'post': 2}, accountedChargedEventCounts={'post': 1}),
    run_body(status='RUNNING'),
    run_body(finishedAt='2999-01-01T00:00:00Z')])
def test_preliminary_cost_does_not_settle(monkeypatch, second):
    wire, sha, ledger, _ = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='cost|terminal'):
        hold.reconcile(wire.store, sha, fetch_run=FakeRuns(run_body(), second), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and wire.docs['2026-11'] == ledger


@pytest.mark.parametrize('bodies', [
    (run_body(userId='SomeoneElse9'), run_body(userId='SomeoneElse9')),
    (run_body(), run_body(userId='SomeoneElse9')),
    (run_body(actId='SomeOtherActor1'), run_body(actId='SomeOtherActor1')),
    (run_body(id='OtherRun0001'), run_body(id='OtherRun0001'))])
def test_other_account_run_blocks(monkeypatch, bodies):
    wire, sha, ledger, _ = setup(monkeypatch)
    with pytest.raises((RuntimeError, ValueError)):
        hold.reconcile(wire.store, sha, fetch_run=FakeRuns(*bodies), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and wire.docs['2026-11'] == ledger


def test_run_on_unverified_build_blocks(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    other = run_body(buildNumber='0.0.1')
    with pytest.raises(ValueError, match='build'):
        hold.reconcile(wire.store, sha, fetch_run=FakeRuns(other, other), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    missing = run_body(buildNumber=None)
    with pytest.raises(ValueError, match='build'):
        hold.reconcile(wire.store, sha, fetch_run=FakeRuns(missing, missing), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and wire.docs['2026-11'] == ledger


@pytest.mark.parametrize('metadata', [
    {'actor_id': lifecycle.APIFY_ACTOR_ID, 'build': '0.0.648'},
    {'actor_id': lifecycle.APIFY_ACTOR_ID, 'build': '0.0.648', 'user_id': ''},
    {'actor_id': lifecycle.APIFY_ACTOR_ID, 'user_id': USER}, {}])
def test_missing_submission_user_id_blocks(monkeypatch, metadata):
    wire, sha, ledger, _ = setup(monkeypatch, submission_metadata=metadata)
    runs = stable()
    with pytest.raises(RuntimeError, match='submission'):
        hold.reconcile(wire.store, sha, fetch_run=runs, reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and not runs.calls


@pytest.mark.parametrize('reader', [OLD_TOKEN, 'e' * 16, '', None])
def test_reader_token_must_be_the_current_credential(monkeypatch, reader):
    wire, sha, ledger, _ = setup(monkeypatch)
    runs = stable()
    with pytest.raises(RuntimeError, match='credential'):
        hold.reconcile(wire.store, sha, fetch_run=runs, reader_fingerprint=reader, apply=True, now=NOW)
    assert not wire.posts and not runs.calls and wire.docs['2026-11'] == ledger


def test_policy_account_fingerprint_must_match_the_run_owner(monkeypatch):
    wire, sha, _, policy = setup(monkeypatch)
    policy['providers']['apify']['account_fingerprint'] = 'f' * 16
    changed = auto.digest(policy)
    wire.docs['policy_' + changed] = policy
    wire.versions['policy_' + changed] = 1
    wire.docs['2026-11']['automatic_policy_sha256'] = changed
    with pytest.raises(RuntimeError, match='account'):
        hold.reconcile(wire.store, changed, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts


@pytest.mark.parametrize('change', [
    {'status': 'settled'}, {'max_gross_usd': '0.20'}, {'provider_request_id': 'OtherRun0001'},
    {'created_at': '2026-11-20T08:17:43.561695+00:00'}, {'provider': 'bfl'}, {'credit_excluded': True}])
def test_changed_reservation_blocks(monkeypatch, change):
    wire, sha, ledger, _ = setup(monkeypatch, **change)
    runs = stable()
    with pytest.raises((RuntimeError, SpendBlocked)):
        hold.reconcile(wire.store, sha, fetch_run=runs, reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and not runs.calls


def test_missing_reservation_blocks(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    wire.docs['2026-11']['reservations'] = {}
    with pytest.raises(RuntimeError):
        hold.reconcile(wire.store, sha, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts


def test_cost_above_bound_blocks(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    runs = FakeRuns(run_body(usageTotalUsd=0.17), run_body(usageTotalUsd=0.17))
    with pytest.raises(RuntimeError, match='bound'):
        hold.reconcile(wire.store, sha, fetch_run=runs, reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and wire.docs['2026-11'] == ledger


def test_cost_exactly_at_the_bound_settles(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    runs = FakeRuns(run_body(usageTotalUsd='0.16'), run_body(usageTotalUsd='0.16'))
    assert hold.reconcile(wire.store, sha, fetch_run=runs, reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)['actual_gross_usd'] == '0.16'
    assert 'reconciliation_required' not in wire.docs['2026-11']


def test_dispatch_that_never_landed_is_unresolved_then_retries_cleanly(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    wire.unknown_before_post = 1
    with pytest.raises(RuntimeError, match='unresolved'):
        hold.reconcile(wire.store, sha, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert wire.docs['2026-11'] == ledger and hold.RECEIPT_ID not in wire.docs
    assert hold.reconcile(wire.store, sha, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)['actual_gross_usd'] == '0.0034'


def test_ledger_changed_between_read_and_commit_is_refused(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    def touch(w):
        w.versions['2026-11'] += 1
    wire.before_post = touch
    with pytest.raises(Exception):
        hold.reconcile(wire.store, sha, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert wire.docs['2026-11']['reservations'][hold.RESERVATION_ID]['status'] == 'reserved'


def test_receipt_that_disagrees_with_the_ledger_blocks_instead_of_reporting_success(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    hold.reconcile(wire.store, sha, fetch_run=stable(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    wire.docs['2026-11']['reservations'][hold.RESERVATION_ID]['actual_gross_usd'] = '0.16'
    with pytest.raises(RuntimeError, match='reconciliation'):
        hold.reconcile(wire.store, sha, fetch_run=FakeRuns(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)


def test_cli_prints_only_status_and_amount(monkeypatch, capsys):
    wire, sha, _, _ = setup(monkeypatch)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    assert hold.main(['--apply'], store=wire.store, fetch_run=stable(), reader_fingerprint=NEW_TOKEN) == 0
    printed = capsys.readouterr().out
    assert json.loads(printed) == {'status': 'applied_or_reconciled', 'actual_gross_usd': '0.0034', 'basis': 'run_usage'}
    for private in (USER, OLD_TOKEN, NEW_TOKEN, hold.RUN_ID):
        assert private not in printed


OLDEST_AFTER = '2026-11-22T01:00:00.000Z'


class Purged:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, run_id):
        self.calls.append(run_id)
        raise self.error or hold.RunNotFound()


class Oldest:
    def __init__(self, value=OLDEST_AFTER, user=USER):
        self.value, self.user, self.calls = value, user, 0

    def __call__(self):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        if self.value is None or isinstance(self.value, dict):
            return self.value
        return {'startedAt': self.value, 'userId': self.user}


def purged_expected(ledger):
    expected = copy.deepcopy(ledger)
    expected['reservations'][hold.RESERVATION_ID].update(status='settled', actual_gross_usd='0.16')
    return expected


@pytest.mark.parametrize('unknown', [False, True])
def test_purged_run_settles_at_full_bound_once(monkeypatch, unknown):
    wire, sha, ledger, _ = setup(monkeypatch)
    wire.unknown_post = 1 if unknown else None
    oldest = Oldest()
    result = hold.reconcile(wire.store, sha, fetch_run=Purged(), oldest_retained_run_started_at=oldest,
                            reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert result == {'status': 'applied_or_reconciled', 'actual_gross_usd': '0.16', 'basis': 'full_bound_purged'}
    after = wire.docs['2026-11']
    settled = after['reservations'][hold.RESERVATION_ID]
    assert settled['status'] == 'settled' and settled['actual_gross_usd'] == '0.16'
    assert 'reconciliation_required' not in after
    receipt = settled['usage_receipt']
    assert receipt['accounted_gross_usd'] == '0.16' and receipt['credential_fingerprint'] == NEW_TOKEN
    assert receipt['accounting_basis'] == 'conservative_response_usage'
    assert receipt['completion_basis'] == 'provider_record_purged_full_reserved_bound'
    assert receipt['evidence_sha256'] == lifecycle.request_digest(
        {'id': hold.RUN_ID, 'status': 'purged_by_provider_retention',
         'oldest_retained_run_started_at': OLDEST_AFTER, 'reserved_gross_usd': '0.16'})
    assert set(receipt) - {'completion_basis'} == set(lifecycle.usage_receipt(
        SimpleNamespace(reservation_id='r', credential_fingerprint=NEW_TOKEN), 'apify', OPERATION, 'x', 'y', '1', {}))
    stripped = {k: v for k, v in settled.items() if k not in ('billing_reference', 'usage_receipt')}
    assert {k: v for k, v in after.items() if k != 'reservations'} == {k: v for k, v in ledger.items() if k != 'reservations'}
    assert stripped == {**reservation(), 'status': 'settled', 'actual_gross_usd': '0.16'}
    journal = wire.docs[hold.RECEIPT_ID]
    assert journal['usage_receipt'] == receipt and journal['reservation_credential_fingerprint'] == OLD_TOKEN
    again = hold.reconcile(wire.store, sha, fetch_run=FakeRuns(), apply=True, now=NOW)
    assert again == result and len(wire.posts) == 1 and oldest.calls == 1


@pytest.mark.parametrize('oldest', [
    Oldest('2026-11-20T08:17:43.561694+00:00'), Oldest('2026-11-19T00:00:00Z'), Oldest(''), Oldest(None), None,
    Oldest(RuntimeError('no retained runs')), Oldest('not a time'), Oldest({'startedAt': OLDEST_AFTER}),
    Oldest({'userId': USER})])
def test_404_without_purge_proof_blocks(monkeypatch, oldest):
    wire, sha, ledger, _ = setup(monkeypatch)
    with pytest.raises((RuntimeError, SpendBlocked)):
        hold.reconcile(wire.store, sha, fetch_run=Purged(), oldest_retained_run_started_at=oldest,
                       reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and wire.docs['2026-11'] == ledger and hold.RECEIPT_ID not in wire.docs


@pytest.mark.parametrize('code', [401, 403, 429, 500])
def test_other_http_error_blocks(monkeypatch, code):
    wire, sha, ledger, _ = setup(monkeypatch)
    request = httpx.Request('GET', 'https://api.apify.com/v2/actor-runs/' + hold.RUN_ID)
    error = httpx.HTTPStatusError('private detail', request=request, response=httpx.Response(code, request=request))
    oldest = Oldest()
    with pytest.raises(httpx.HTTPStatusError):
        hold.reconcile(wire.store, sha, fetch_run=Purged(error), oldest_retained_run_started_at=oldest,
                       reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert not wire.posts and wire.docs['2026-11'] == ledger and oldest.calls == 0


@pytest.mark.parametrize('user', ['SomeoneElse9', '', None])
def test_oldest_run_from_another_account_blocks(monkeypatch, user):
    wire, sha, ledger, _ = setup(monkeypatch)
    oldest = Oldest(user=user)
    with pytest.raises(RuntimeError, match='account'):
        hold.reconcile(wire.store, sha, fetch_run=Purged(), oldest_retained_run_started_at=oldest,
                       reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert oldest.calls == 1 and not wire.posts and wire.docs['2026-11'] == ledger


class Sequence:
    def __init__(self, *steps):
        self.steps = list(steps)

    def __call__(self, run_id):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def test_purge_needs_two_404s(monkeypatch):
    request = httpx.Request('GET', 'https://api.apify.com/v2/actor-runs/' + hold.RUN_ID)
    server = httpx.HTTPStatusError('private', request=request, response=httpx.Response(500, request=request))
    for second in (run_body(), server, TimeoutError('private')):
        wire, sha, ledger, _ = setup(monkeypatch)
        oldest = Oldest()
        with pytest.raises((RuntimeError, httpx.HTTPStatusError, TimeoutError)):
            hold.reconcile(wire.store, sha, fetch_run=Sequence(hold.RunNotFound(), second),
                           oldest_retained_run_started_at=oldest, reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
        assert not wire.posts and wire.docs['2026-11'] == ledger and oldest.calls == 0
    wire, sha, _, _ = setup(monkeypatch)
    result = hold.reconcile(wire.store, sha, fetch_run=Sequence(hold.RunNotFound(), hold.RunNotFound()),
                            oldest_retained_run_started_at=Oldest(), reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert result['basis'] == 'full_bound_purged'


def test_found_run_still_uses_reported_usage(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    oldest = Oldest()
    result = hold.reconcile(wire.store, sha, fetch_run=stable(), oldest_retained_run_started_at=oldest,
                            reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    receipt = wire.docs['2026-11']['reservations'][hold.RESERVATION_ID]['usage_receipt']
    assert result['basis'] == 'run_usage' and result['actual_gross_usd'] == '0.0034'
    assert receipt['accounting_basis'] == 'provider_settled_cost' and 'completion_basis' not in receipt
    assert oldest.calls == 0


def test_apify_reads_map_404_to_not_found_and_pass_other_errors_through(monkeypatch):
    seen = []
    def handler(request):
        seen.append((request.url.path, dict(request.url.params), request.headers['authorization']))
        if request.url.path.endswith('/actor-runs'):
            return httpx.Response(200, json={'data': {'items': [{'startedAt': OLDEST_AFTER, 'userId': USER}]}})
        return httpx.Response(int(request.url.path.rsplit('/', 1)[1][-3:]), json={})
    real = httpx.Client
    monkeypatch.setattr(shared.httpx, 'Client', lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(hold.RunNotFound):
        hold.apify_fetch('tok')('x404')
    with pytest.raises(httpx.HTTPStatusError):
        hold.apify_fetch('tok')('x500')
    assert hold.apify_oldest_started_at('tok')() == {'startedAt': OLDEST_AFTER, 'userId': USER}
    assert seen[-1][0] == '/v2/actor-runs' and seen[-1][1] == {'desc': '0', 'limit': '1'}
    assert seen[-1][2] == 'Bearer tok'


def test_cli_reports_the_purged_basis(monkeypatch, capsys):
    wire, sha, _, _ = setup(monkeypatch)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    assert hold.main(['--apply'], store=wire.store, fetch_run=Purged(), oldest_retained_run_started_at=Oldest(),
                     reader_fingerprint=NEW_TOKEN) == 0
    assert json.loads(capsys.readouterr().out) == {
        'status': 'applied_or_reconciled', 'actual_gross_usd': '0.16', 'basis': 'full_bound_purged'}


def test_no_literal_dollar_sign_in_the_tool_or_its_tests():
    from pathlib import Path
    for path in (Path(hold.__file__), Path(shared.__file__), Path(__file__)):
        assert chr(36) not in path.read_text(), path


EXPIRED_PERIOD = 'Credit-only provider collateral is outside its verified allowance period'
NEXT_CYCLE = {'startAt': '2026-11-26T00:00:00.000Z', 'endAt': '2026-12-25T23:59:59.999Z'}


def next_cycle_observation(policy):
    """Fresh metadata from the provider's next usage cycle, as the daily refresh would read it."""
    _, _, observation = fixtures(NOW)
    apify = observation['apify']
    apify.update(credential_fingerprint=NEW_TOKEN, account_fingerprint=policy['providers']['apify']['account_fingerprint'])
    apify['billing'].update(usage_cycle=dict(NEXT_CYCLE), remaining_included_credit_usd='5')
    return observation


def test_the_unsettled_hold_blocks_paid_runs_once_its_period_ends(monkeypatch):
    _, _, ledger, policy = setup(monkeypatch)
    with pytest.raises(SpendBlocked, match=EXPIRED_PERIOD):
        auto.assert_credit_only_funding(ledger, now=NOW)
    with pytest.raises(SpendBlocked, match=EXPIRED_PERIOD):
        refresh(ledger, policy, next_cycle_observation(policy), now=NOW)


@pytest.mark.parametrize('runs, oldest, basis', [(stable, None, 'run_usage'), (Purged, Oldest, 'full_bound_purged')])
def test_settled_hold_unblocks_credit_only_funding_and_the_next_cycle_refresh(monkeypatch, runs, oldest, basis):
    wire, sha, _, policy = setup(monkeypatch)
    result = hold.reconcile(wire.store, sha, fetch_run=runs(), oldest_retained_run_started_at=oldest and oldest(),
                            reader_fingerprint=NEW_TOKEN, apply=True, now=NOW)
    assert result['basis'] == basis
    settled = wire.docs['2026-11']
    # The period itself is still the expired one; the settled hold no longer needs its collateral.
    assert settled['providers']['apify']['allowance_expires_at'] == '2026-11-25T23:59:59.999Z'
    assert auto.assert_credit_only_funding(settled, now=NOW) is None
    after = refresh(settled, policy, next_cycle_observation(policy), now=NOW)
    account = after['providers']['apify']
    assert account['allowance_period_id'] == NEXT_CYCLE['startAt'] + '/' + NEXT_CYCLE['endAt']
    assert hold.RESERVATION_ID not in after['reservations']
    assert hold.RESERVATION_ID in after['retired_settlement_groups'][-1]['reservation_ids']
    assert Decimal(after['cash_spent_before_ledger_usd']) == 0
    assert auto.assert_credit_only_funding(after, now=NOW) is None
