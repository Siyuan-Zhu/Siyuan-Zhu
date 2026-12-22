"""The ceiling successor: cash_ceiling_usd goes from 30.00 to 40.00 by the owner's spending decision of 20 Dec, with
the reload attestation that must equal it. The policy, the month ledger and a receipt change in one commit; it reads
back.

The Firestore wire is the offline fake. Nothing is fetched.
"""
import copy
import json
from datetime import datetime, timedelta, timezone

import pytest

from scripts import install_spend_successor_2027 as earlier_install, install_spend_successor_ceiling40 as module
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import automatic_spend_runtime as runtime
from src.zeitgeist.automatic_guard import AutomaticBudgetGuard
from src.zeitgeist.spend_guard import MemoryLedger, SpendBlocked
from src.zeitgeist.spend_successor import build_ceiling_successor, successor_ledger
from tests.test_automatic_spend import NOW
from tests.test_automatic_spend_runtime import PrivateWire
from tests.test_install_spend_successor_2027 import base as earlier_base
from scripts import settle_unanswered_holds as settle
from tests.test_spend_successor import hold
from tests.test_spend_successor_chain import Client

LEDGER_CEILING_AND_POINTER = ['automatic_policy_sha256', 'cash_ceiling_usd']
# What the owner gives at run time: the limit Google shows, when he saw it, and his own reference text.
INPUTS = dict(observed_limit_usd='40.00', observed_at='2026-10-31T09:00:00Z', reference='placeholder reference text')
FLAGS = ['--observed-limit', INPUTS['observed_limit_usd'], '--observed-at', INPUTS['observed_at'],
         '--reference', INPUTS['reference']]
POLICY_DIFF_PATHS = ['approved_at', 'cash_ceiling_usd', 'providers.gemini.bounded_auto_reload_attestation.observed_at',
                     'providers.gemini.bounded_auto_reload_attestation.monthly_auto_charge_limit_usd',
                     'providers.gemini.bounded_auto_reload_attestation.reference']


def paths(diff):
    return sorted(line.split(' ')[1].rstrip(':') for line in diff)


def base():
    """The installed shape: the policy as it stands, at 30.00, with its ledger on it."""
    ledger, policy = earlier_base()
    policy = earlier_install.build_2027_successor(policy)
    return successor_ledger(ledger, policy, auto.digest(policy)), policy


def setup(monkeypatch, open_holds=None):
    ledger, policy = base()
    ledger['reservations'].update(open_holds or {})
    old_sha = auto.digest(policy)
    wire = PrivateWire(monkeypatch, {'policy_' + old_sha: policy, ledger['month']: ledger})
    return wire, old_sha, ledger, policy


def plan(wire, old_sha, **kw):
    return module.install(wire.store, old_sha=old_sha, now=NOW, **INPUTS, **kw)


def applied(monkeypatch, **kw):
    wire, old_sha, ledger, policy = setup(monkeypatch, **kw)
    first = plan(wire, old_sha)
    report = plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'])
    return wire, old_sha, first['new_policy_sha256'], ledger, report


# The builder

def test_the_builder_changes_the_ceiling_and_the_attestation_that_must_equal_it():
    _, policy = base()
    new = build_ceiling_successor(policy, **INPUTS)
    assert new['cash_ceiling_usd'] == '40.00' and policy['cash_ceiling_usd'] == '30.00'
    assert new['approved_at'] == INPUTS['observed_at']
    reload = new['providers']['gemini']['bounded_auto_reload_attestation']
    old_reload = policy['providers']['gemini']['bounded_auto_reload_attestation']
    assert reload == dict(old_reload, monthly_auto_charge_limit_usd='40', observed_at=INPUTS['observed_at'],
                          reference=INPUTS['reference'])
    new['cash_ceiling_usd'], new['approved_at'] = policy['cash_ceiling_usd'], policy['approved_at']
    new['providers']['gemini']['bounded_auto_reload_attestation'] = old_reload
    assert new == policy
    assert auto.validate_policy(build_ceiling_successor(policy, **INPUTS),
                                auto.digest(build_ceiling_successor(policy, **INPUTS)), NOW)


def test_the_new_digest_is_stable_and_follows_each_input():
    _, policy = base()
    digests = {auto.digest(build_ceiling_successor(copy.deepcopy(policy), **INPUTS)) for _ in range(2)}
    assert len(digests) == 1 and auto.digest(policy) not in digests
    for key, other in (('observed_at', '2026-10-31T09:01:00Z'), ('reference', 'another reference')):
        assert auto.digest(build_ceiling_successor(policy, **dict(INPUTS, **{key: other}))) not in digests


@pytest.mark.parametrize('ceiling', ['40.00', '35.00', '20.00'])
def test_a_policy_not_at_thirty_is_refused(ceiling):
    _, policy = base()
    policy['cash_ceiling_usd'] = ceiling
    with pytest.raises(RuntimeError, match='30.00'):
        build_ceiling_successor(policy, **INPUTS)


@pytest.mark.parametrize('change, match', [
    ({'observed_limit_usd': '30.00'}, 'must be 40.00'), ({'observed_limit_usd': '41'}, 'must be 40.00'),
    ({'observed_limit_usd': 'x'}, 'monetary'),
    ({'observed_at': '2026-10-31 09:00'}, 'observed_at'), ({'observed_at': '2026-10-31T09:00:00+00:00'}, 'observed_at'),
    ({'observed_at': '2026-10-30T16:00:00Z'}, 'follow'), ({'reference': ''}, 'reference'),
    ({'reference': 'x' * 201}, 'reference'), ({'reference': 'line\nbreak'}, 'reference')])
def test_inputs_that_cannot_stand_for_the_owners_observation_are_refused(change, match):
    _, policy = base()
    with pytest.raises(RuntimeError, match=match):
        build_ceiling_successor(policy, **dict(INPUTS, **change))


def test_a_policy_without_a_reload_attestation_is_refused():
    _, policy = base()
    del policy['providers']['gemini']['bounded_auto_reload_attestation']
    with pytest.raises(RuntimeError, match='attestation'):
        build_ceiling_successor(policy, **INPUTS)


# Plan

def test_plan_is_read_only_and_shows_the_five_changed_fields(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    report = plan(wire, old_sha)
    new = build_ceiling_successor(policy, **INPUTS)
    assert report['mode'] == 'plan' and wire.posts == [] and wire.docs[ledger['month']] == ledger
    assert report['old_policy_sha256'] == old_sha and report['new_policy_sha256'] == auto.digest(new)
    assert paths(report['policy_diff']) == sorted(POLICY_DIFF_PATHS)
    assert '~ cash_ceiling_usd: "30.00" -> "40.00"' in report['policy_diff']
    assert paths(report['ledger_diff']) == LEDGER_CEILING_AND_POINTER
    assert report['reservations_unchanged'] is True


def test_plan_digest_follows_the_owners_observation(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    other = module.install(wire.store, old_sha=old_sha, now=NOW, **dict(INPUTS, observed_at='2026-10-31T09:01:00Z'))
    assert other['new_policy_sha256'] != plan(wire, old_sha)['new_policy_sha256']


def test_plan_digest_is_the_same_on_every_run(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    assert plan(wire, old_sha)['new_policy_sha256'] == plan(wire, old_sha)['new_policy_sha256']


def test_old_open_holds_do_not_block_and_stay_as_they_are(monkeypatch):
    old = {'old-1': hold(NOW - timedelta(days=3)), 'old-2': hold(NOW - timedelta(days=2))}
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch, open_holds=old)
    assert report['mode'] == 'applied' and report['open_reservation_count'] == 2 and report['blocking_hold_count'] == 0
    assert report['reservations_unchanged'] is True
    assert wire.docs[ledger['month']]['reservations'] == ledger['reservations']


def test_a_hold_that_may_still_be_in_flight_blocks_the_plan(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    wire.docs[ledger['month']]['reservations']['new'] = hold(NOW - timedelta(seconds=30))
    with pytest.raises(RuntimeError, match='in flight'):
        plan(wire, old_sha)
    assert wire.posts == []


@pytest.mark.parametrize('change', [{'closed_for_rollover': True}, {'reconciliation_required': True},
                                    {'automatic_policy_sha256': 'f' * 64}, {'cash_ceiling_usd': '35.00'}])
def test_a_changed_or_frozen_ledger_blocks_the_plan(monkeypatch, change):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    wire.docs[ledger['month']].update(change)
    with pytest.raises(RuntimeError, match='replanned'):
        plan(wire, old_sha)
    with pytest.raises(RuntimeError, match='replanned'):
        plan(wire, old_sha, apply=True, expected_new_sha='0' * 64)
    assert wire.posts == []


def test_a_policy_document_that_is_not_the_reviewed_one_blocks_the_plan(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    wire.docs['policy_' + old_sha]['approval_reference'] = 'changed'
    with pytest.raises(SpendBlocked, match='digest mismatch'):
        plan(wire, old_sha)
    assert wire.posts == []


def test_a_write_too_close_to_the_month_end_is_refused(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='cannot install after it'):
        module.install(wire.store, old_sha=old_sha, now=datetime(2026, 10, 31, 23, 58, tzinfo=timezone.utc), **INPUTS)
    assert wire.posts == []


# Apply

@pytest.mark.parametrize('expected', [None, '0' * 64])
def test_apply_requires_the_planned_digest(monkeypatch, expected):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='planned new policy digest'):
        plan(wire, old_sha, apply=True, expected_new_sha=expected)
    assert wire.posts == [] and wire.docs[ledger['month']] == ledger


def test_apply_writes_policy_ledger_and_receipt_in_one_commit(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    assert report['mode'] == 'applied' and report['reservations_unchanged'] is True
    (post,) = wire.posts
    assert [write['update']['name'].rsplit('/', 1)[1] for write in post['writes']] == [
        'policy_' + new_sha, ledger['month'], runtime.CEILING_SUCCESSOR_RECEIPT_ID]
    assert post['writes'][0]['currentDocument'] == {'exists': False}
    assert 'updateTime' in post['writes'][1]['currentDocument']
    assert post['writes'][2]['currentDocument'] == {'exists': False}
    new = wire.docs['policy_' + new_sha]
    assert auto.digest(new) == new_sha and new == build_ceiling_successor(wire.docs['policy_' + old_sha], **INPUTS)
    final = wire.docs[ledger['month']]
    assert final['cash_ceiling_usd'] == '40.00' == new['cash_ceiling_usd']
    assert final == dict(ledger, cash_ceiling_usd='40.00', automatic_policy_sha256=new_sha)
    receipt = wire.docs[runtime.CEILING_SUCCESSOR_RECEIPT_ID]
    assert (receipt['old_policy_sha256'], receipt['new_policy_sha256'], receipt['month']) == (old_sha, new_sha, '2026-10')


def test_the_guard_admits_the_new_ledger_and_refuses_one_left_at_thirty(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    policy, final = wire.docs['policy_' + new_sha], wire.docs[ledger['month']]

    def validate(document):
        document = dict(copy.deepcopy(document), credential_binding_required=True,
                        budget_scope='new_requests_after_cutoff', budget_window_start='2026-10-01T00:00:00+00:00',
                        credit_only_providers=['apify', 'bfl'])
        document['providers']['gemini'].update(automatic_observed_at=(NOW - timedelta(hours=1)).isoformat(),
                                               automatic_observation_sha256='a' * 64, remaining_credit_usd='0',
                                               credit_baseline_usd='0')
        guard = AutomaticBudgetGuard(MemoryLedger(document), policy, new_sha, lambda: NOW)
        guard._credential_fingerprint = lambda provider: document['providers'][provider]['credential_fingerprint']
        return guard._validate(document, 'gemini')
    validate(final)
    with pytest.raises(SpendBlocked, match='cash ceiling mismatch'):
        validate(dict(final, cash_ceiling_usd='30.00'))


def test_a_repeated_apply_is_idempotent(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    after = copy.deepcopy(wire.docs)
    again = plan(wire, old_sha, apply=True, expected_new_sha=new_sha)
    assert again['mode'] == 'already_applied' and again['new_policy_sha256'] == new_sha
    assert again['reservations_unchanged'] is True and len(wire.posts) == 1 and wire.docs == after
    assert plan(wire, old_sha)['mode'] == 'already_applied' and len(wire.posts) == 1


def test_a_receipt_with_a_ledger_that_moved_on_needs_reconciliation(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    wire.docs[ledger['month']]['cash_ceiling_usd'] = '30.00'
    with pytest.raises(RuntimeError, match='requires reconciliation'):
        plan(wire, old_sha)


def test_an_unknown_outcome_reconciles_by_reading(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    new_sha = plan(wire, old_sha)['new_policy_sha256']
    wire.unknown_post = 1
    assert plan(wire, old_sha, apply=True, expected_new_sha=new_sha)['mode'] == 'applied'
    assert len(wire.posts) == 1


def test_an_unknown_outcome_that_never_landed_is_unresolved(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    new_sha = plan(wire, old_sha)['new_policy_sha256']
    wire.unknown_before_post = 1
    with pytest.raises(RuntimeError, match='unresolved'):
        plan(wire, old_sha, apply=True, expected_new_sha=new_sha)
    assert wire.docs[ledger['month']] == ledger and runtime.CEILING_SUCCESSOR_RECEIPT_ID not in wire.docs


def test_a_conflict_raises_without_retry(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    new_sha = plan(wire, old_sha)['new_policy_sha256']

    def touch(w):
        w.versions[ledger['month']] += 1
    wire.before_post = touch
    with pytest.raises(RuntimeError, match='replan'):
        plan(wire, old_sha, apply=True, expected_new_sha=new_sha)
    assert len(wire.posts) == 1 and wire.docs[ledger['month']] == ledger


# Readback

def test_readback_shows_the_successor_active(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    back = module.readback(wire.store, now=NOW)
    assert back == {'mode': 'readback', 'policy_sha256': new_sha, 'receipt_month': '2026-10',
                    'policy_document_matches': True, 'policy_validates': True, 'policy_ceiling_usd': '40.00',
                    'attested_limit_usd': '40',
                    'ledger_pointer_matches': True, 'ledger_ceiling_matches': True, 'active': True}
    assert len(wire.posts) == 1


def _pointer_moved(docs, new_sha):
    docs['2026-10']['automatic_policy_sha256'] = 'f' * 64


def _ledger_ceiling_stale(docs, new_sha):
    docs['2026-10']['cash_ceiling_usd'] = '30.00'


def _policy_tampered(docs, new_sha):
    docs['policy_' + new_sha]['cash_ceiling_usd'] = '35.00'


@pytest.mark.parametrize('tamper, flag', [(_pointer_moved, 'ledger_pointer_matches'),
                                          (_ledger_ceiling_stale, 'ledger_ceiling_matches'),
                                          (_policy_tampered, 'policy_document_matches')])
def test_readback_reports_a_mismatch(monkeypatch, tamper, flag):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    tamper(wire.docs, new_sha)
    back = module.readback(wire.store, now=NOW)
    assert back[flag] is False and back['active'] is False


def test_readback_without_an_install_receipt_is_refused(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='No ceiling install receipt'):
        module.readback(wire.store, now=NOW)


# Command line

def _main(monkeypatch, capsys, wire, old_sha, env, argv):
    monkeypatch.setattr(module, 'BASE_POLICY_SHA256', old_sha)
    monkeypatch.setattr(module, 'PrivateFirestoreStore', lambda *a, **k: wire.store)
    monkeypatch.setattr(module, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz=None: NOW)}))
    monkeypatch.setenv('SPEND_POLICY_SHA256', env)
    code = module.main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    return code, json.loads(out[0])


def test_main_plans_by_default_applies_and_reads_back(monkeypatch, capsys):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, planned = _main(monkeypatch, capsys, wire, old_sha, old_sha, FLAGS)
    assert code == 0 and planned['mode'] == 'plan' and wire.posts == []
    assert _main(monkeypatch, capsys, wire, old_sha, old_sha, ['--plan'] + FLAGS)[1] == planned
    new_sha = planned['new_policy_sha256']
    code, done = _main(monkeypatch, capsys, wire, old_sha, old_sha, ['--apply', '--expected-new-sha', new_sha] + FLAGS)
    assert code == 0 and done['mode'] == 'applied' and done['new_policy_sha256'] == new_sha
    code, again = _main(monkeypatch, capsys, wire, old_sha, new_sha, ['--apply', '--expected-new-sha', new_sha] + FLAGS)
    assert code == 0 and again['mode'] == 'already_applied' and len(wire.posts) == 1
    code, back = _main(monkeypatch, capsys, wire, old_sha, new_sha, ['--readback'])
    assert code == 0 and back['active'] is True


@pytest.mark.parametrize('argv', [['--apply'] + FLAGS, ['--readback', '--apply'] + FLAGS,
                                  ['--plan', '--apply', '--expected-new-sha', '0' * 64] + FLAGS,
                                  ['--apply', '--expected-new-sha', '0' * 64] + FLAGS])
def test_main_refuses_an_unconfirmed_wrong_or_mixed_write(monkeypatch, capsys, argv):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, out = _main(monkeypatch, capsys, wire, old_sha, old_sha, argv)
    assert code == 1 and 'error' in out and wire.posts == []


@pytest.mark.parametrize('env', ['e' * 64, '', 'not-a-digest'])
def test_main_refuses_a_live_policy_other_than_the_reviewed_one(monkeypatch, capsys, env):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    new_sha = plan(wire, old_sha)['new_policy_sha256']
    code, out = _main(monkeypatch, capsys, wire, old_sha, env, ['--apply', '--expected-new-sha', new_sha] + FLAGS)
    assert code == 1 and 'reviewed installed policy' in out['error'] and wire.posts == []


@pytest.mark.parametrize('flags', [[], FLAGS[:4], FLAGS[2:], ['--observed-limit', '41', *FLAGS[2:]]])
def test_main_needs_all_three_observations_and_the_right_limit(monkeypatch, capsys, flags):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, out = _main(monkeypatch, capsys, wire, old_sha, old_sha, flags)
    assert code == 1 and 'error' in out and wire.posts == []


def test_the_reviewed_policy_is_the_one_the_workflows_name_today():
    assert module.BASE_POLICY_SHA256 == '81d3e7f516cff858ce7f08f836f67e46d35aa12401c6c2cb513f26e11c737622'


# The receipt

def test_the_receipt_extends_the_policy_chain():
    assert runtime.CEILING_SUCCESSOR_RECEIPT_ID == 'spend_successor_20261220_ceiling'
    assert runtime.POLICY_REPAIR_RECEIPTS[-2:] == ('spend_rollback_2027', 'spend_successor_20261220_ceiling')


def test_the_store_reads_the_new_receipt_id():
    runtime.PrivateFirestoreStore(Client()).read('spend_successor_20261220_ceiling')


# Open holds: only holds that are already final at their full amount are carried over

SUBMITTED = (NOW - timedelta(days=2)).isoformat()
BLOCKING = {'submitted': dict(hold(NOW - timedelta(days=2)), submitted_at=SUBMITTED),
            'has-run': dict(hold(NOW - timedelta(days=2)), provider_request_id='run-1'),
            'young': hold(NOW - timedelta(hours=23))}


@pytest.mark.parametrize('name', sorted(BLOCKING))
def test_a_hold_that_could_still_get_a_usage_receipt_is_counted_in_the_plan_and_refuses_apply(monkeypatch, name):
    wire, old_sha, ledger, policy = setup(monkeypatch, open_holds={'old-final': hold(NOW - timedelta(days=3)),
                                                                    name: BLOCKING[name]})
    report = plan(wire, old_sha)
    assert report['mode'] == 'plan' and report['open_reservation_count'] == 2 and report['blocking_hold_count'] == 1
    with pytest.raises(RuntimeError, match='could still get a usage receipt'):
        plan(wire, old_sha, apply=True, expected_new_sha=report['new_policy_sha256'])
    assert wire.posts == [] and wire.docs[ledger['month']] == ledger


def test_main_refuses_to_apply_over_such_a_hold(monkeypatch, capsys):
    wire, old_sha, ledger, policy = setup(monkeypatch, open_holds={'submitted': BLOCKING['submitted']})
    new_sha = plan(wire, old_sha)['new_policy_sha256']
    code, out = _main(monkeypatch, capsys, wire, old_sha, old_sha, ['--apply', '--expected-new-sha', new_sha] + FLAGS)
    assert code == 1 and 'usage receipt' in out['error'] and wire.posts == []


LATER = datetime(2026, 10, 31, 20, tzinfo=timezone.utc)


def test_a_hold_made_before_the_new_approval_can_afterwards_only_stay_booked_at_full(monkeypatch):
    """It was made after the installed approval and before the observation, so admit_usage_receipt no longer takes a
    receipt for it, while settle_unanswered_holds still books it at its full amount."""
    between = hold(datetime(2026, 10, 30, 18, tzinfo=timezone.utc))
    wire, old_sha, ledger, policy = setup(monkeypatch, open_holds={'between': between})
    first = module.install(wire.store, old_sha=old_sha, now=LATER, **INPUTS)
    assert first['blocking_hold_count'] == 0
    module.install(wire.store, old_sha=old_sha, now=LATER, apply=True, expected_new_sha=first['new_policy_sha256'],
                   **INPUTS)
    new_sha = first['new_policy_sha256']
    receipt = {'schema_version': 1, 'accounting_policy': 'provider_usage_v1', 'reservation_id': 'between'}
    with pytest.raises(SpendBlocked, match='expired or future dated'):
        auto.admit_usage_receipt(wire.docs[ledger['month']], wire.docs['policy_' + new_sha], receipt,
                                 expected_policy_sha=new_sha, now=LATER)
    with pytest.raises(SpendBlocked) as before:
        auto.admit_usage_receipt(ledger, wire.docs['policy_' + old_sha], receipt, expected_policy_sha=old_sha,
                                 now=LATER)
    assert 'future dated' not in str(before.value)
    booked = settle.settle(wire.store, new_sha, now=LATER)
    assert booked['booked_count'] == 1 and booked['open_holds_after'] == 0
    done = settle.settle(wire.store, new_sha, now=LATER, apply=True, expected_plan_sha=booked['plan_sha256'])
    assert done['mode'] == 'applied'
    assert wire.docs[ledger['month']]['reservations']['between']['actual_gross_usd'] == between['max_gross_usd']


# An observation from the future would install a policy every paid call refuses

FUTURE = dict(INPUTS, observed_at=(NOW + timedelta(minutes=1)).strftime('%Y-%m-%dT%H:%M:%SZ'))


def test_a_future_observation_is_refused_by_plan_and_by_apply_and_nothing_is_written(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    before = copy.deepcopy(wire.docs)
    with pytest.raises(SpendBlocked, match='expired or future dated'):
        module.install(wire.store, old_sha=old_sha, now=NOW, **FUTURE)
    for expected in (None, '0' * 64):
        with pytest.raises(SpendBlocked, match='expired or future dated'):
            module.install(wire.store, old_sha=old_sha, now=NOW, apply=True, expected_new_sha=expected, **FUTURE)
    assert wire.posts == [] and wire.docs == before


@pytest.mark.parametrize('extra', [[], ['--apply', '--expected-new-sha', '0' * 64]])
def test_main_refuses_a_future_observation_and_writes_nothing(monkeypatch, capsys, extra):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    before = copy.deepcopy(wire.docs)
    flags = ['--observed-limit', FUTURE['observed_limit_usd'], '--observed-at', FUTURE['observed_at'],
             '--reference', FUTURE['reference']]
    code, out = _main(monkeypatch, capsys, wire, old_sha, old_sha, extra + flags)
    assert code == 1 and 'future dated' in out['error'] and wire.posts == [] and wire.docs == before
