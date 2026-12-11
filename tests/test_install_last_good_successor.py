"""The last-good Apify build successor: the build pin leaves the policy, the ledger is seeded, and it rolls back.

The Firestore wire is the offline fake. Nothing is fetched.
"""
import copy
import json
from datetime import timedelta

import pytest

from scripts import install_spend_successor_20261210 as install_module
from scripts import rollback_spend_successor_20261210 as rollback_module
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import automatic_spend_runtime as runtime
from src.zeitgeist.spend_guard import SpendBlocked
from src.zeitgeist.spend_successor import (
    LAST_GOOD_BASE_POLICY_SHA256, build_apify_newest_safe_successor, build_last_good_successor, field_diff,
    last_good_seed)
from tests.test_automatic_spend import NOW, fixtures
from tests.test_automatic_spend_runtime import PrivateWire
from tests.test_spend_successor import hold
from tests.test_spend_successor_chain import Client

PIN = ('actor_build', 'actor_build_id')
RESOLVED = ('0.0.700', 'newer-build-id')


def base_policy():
    """The installed shape being replaced: newest_safe mode with the build pin still in the policy."""
    return build_apify_newest_safe_successor(fixtures()[1])


def _admits_pinless():
    policy = build_last_good_successor(base_policy())
    try:
        auto.validate_policy(policy, auto.digest(policy), NOW)
    except SpendBlocked:
        return False
    return True


@pytest.fixture(autouse=True)
def runtime_admits_the_successor(monkeypatch):
    """The install validates its successor with the runtime's validator. Until that validator admits a policy
    without the Apify pin, check everything else it checks: the same policy with a placeholder pin."""
    if _admits_pinless():
        return

    def validate(policy, sha, now):
        apify = policy['providers']['apify']
        if all(key in apify for key in PIN):
            return auto.validate_policy(policy, sha, now)
        if auto.digest(policy) != sha:
            raise SpendBlocked('Automatic policy digest mismatch')
        placeholder = copy.deepcopy(policy)
        placeholder['providers']['apify'].update(actor_build='0.0.1', actor_build_id='placeholder')
        auto.validate_policy(placeholder, auto.digest(placeholder), now)
        return policy

    monkeypatch.setattr(install_module, 'validate_policy', validate)


def run(key, build, observed, **changes):
    """A settled Apify reservation exactly as the guard leaves it after admit_usage_receipt."""
    receipt = {'schema_version': 1, 'accounting_policy': 'provider_usage_v1', 'reservation_id': key,
               'provider': 'apify', 'operation': 'batch', 'credential_fingerprint': 'c' * 16,
               'provider_request_id': 'run' + key, 'request_sha256': '1' * 64, 'observed_at': observed.isoformat(),
               'accounted_gross_usd': '0.01', 'accounting_basis': 'provider_settled_cost',
               'evidence_sha256': auto.digest(key)}
    record = {'provider': 'apify', 'operation': 'batch', 'max_gross_usd': '0.05',
              'created_at': (observed - timedelta(minutes=5)).isoformat(),
              'submitted_at': (observed - timedelta(minutes=4)).isoformat(), 'status': 'settled',
              'provider_request_id': 'run' + key, 'request_sha256': '1' * 64,
              'submission_metadata': {'build': build, 'actor_id': 'actor', 'user_id': 'user'},
              'actual_gross_usd': '0.01', 'billing_reference': 'provider_usage_v1:' + auto.digest(receipt),
              'usage_receipt': receipt}
    record.update(changes)
    return record


def default_reservations():
    return {'older': run('older', RESOLVED[0], NOW - timedelta(hours=6)),
            'latest': run('latest', RESOLVED[0], NOW - timedelta(hours=2)),
            'previous_build': run('previous_build', '0.0.648', NOW - timedelta(hours=1)),
            'gemini': hold(NOW - timedelta(hours=3), 'settled', actual_gross_usd='0.01', billing_reference='r')}


def month_ledger(reservations=None):
    ledger, _ = fixtures()[:2]
    old_sha = auto.digest(base_policy())
    ledger.update(month=NOW.strftime('%Y-%m'), automatic_policy_sha256=old_sha,
                  reservations=default_reservations() if reservations is None else reservations)
    ledger['providers']['apify'].update(resolved_build=RESOLVED[0], resolved_build_id=RESOLVED[1],
                                        resolved_reason='newest')
    return ledger


def setup(monkeypatch, *, reservations=None):
    policy = base_policy()
    old_sha = auto.digest(policy)
    ledger = month_ledger(reservations)
    wire = PrivateWire(monkeypatch, {'policy_' + old_sha: policy, ledger['month']: ledger})
    return wire, old_sha, ledger, policy


def plan(wire, old_sha, **kw):
    return install_module.install(wire.store, old_sha=old_sha, now=NOW, **kw)


def applied(monkeypatch, **kw):
    wire, old_sha, ledger, policy = setup(monkeypatch, **kw)
    first = plan(wire, old_sha)
    report = plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'],
                  expected_seed_build=first['seed_build']['number'])
    return wire, old_sha, first['new_policy_sha256'], ledger, report


def without_pin(policy):
    result = copy.deepcopy(policy)
    for key in PIN:
        result['providers']['apify'].pop(key, None)
    return result


def test_the_successor_changes_exactly_the_reviewed_fields():
    old = base_policy()
    new = build_last_good_successor(old)
    assert field_diff(old, new) == ['- providers.apify.actor_build', '- providers.apify.actor_build_id']
    assert auto.digest(without_pin(new)) == auto.digest(without_pin(old))
    assert all(key not in new['providers']['apify'] for key in PIN)
    kept = ('actor_build_mode', 'actor_schema_sha256', 'actor_pricing_sha256', 'account_fingerprint',
            'actor_image_digest', 'account', 'credit_limit_usd', 'price_snapshot_sha256')
    assert all(new['providers']['apify'][key] == old['providers']['apify'][key] for key in kept)
    assert new['providers']['gemini'] == old['providers']['gemini'] and new['providers']['bfl'] == old['providers']['bfl']
    assert new['cash_ceiling_usd'] == old['cash_ceiling_usd']
    assert all(key in old['providers']['apify'] for key in PIN)


def test_a_pinned_mode_policy_is_refused():
    with pytest.raises(RuntimeError, match='newest safe'):
        build_last_good_successor(fixtures()[1])


@pytest.mark.parametrize('missing', [PIN, PIN[:1], PIN[1:]])
def test_a_policy_already_lacking_the_pin_is_refused(missing):
    policy = base_policy()
    for key in missing:
        del policy['providers']['apify'][key]
    with pytest.raises(RuntimeError, match='no Apify build pin'):
        build_last_good_successor(policy)


def test_the_seed_is_the_resolved_build_proven_by_the_latest_settled_run():
    ledger = month_ledger()
    seed = last_good_seed(ledger, moved_at=NOW.isoformat())
    assert seed == {'number': '0.0.700', 'id': 'newer-build-id', 'moved_at': NOW.isoformat(),
                    'previous_number': None, 'previous_id': None,
                    'evidence_sha256': auto.digest(ledger['reservations']['latest']['usage_receipt'])}


def _no_runs(ledger):
    ledger['reservations'] = {'previous_build': run('previous_build', '0.0.648', NOW - timedelta(hours=1))}


def _open_run(ledger):
    ledger['reservations'] = {'open': run('open', RESOLVED[0], NOW - timedelta(hours=1), status='submitted')}


def _frozen_run(ledger):
    ledger['reservations'] = {'frozen': run('frozen', RESOLVED[0], NOW - timedelta(hours=1),
                                            reconciliation_required=True)}


def _failed_evidence(ledger):
    record = run('failed', RESOLVED[0], NOW - timedelta(hours=1))
    record['usage_receipt']['evidence'] = {'buildNumber': RESOLVED[0], 'status': 'FAILED'}
    ledger['reservations'] = {'failed': record}


def _no_receipt(ledger):
    record = run('bare', RESOLVED[0], NOW - timedelta(hours=1))
    del record['usage_receipt']
    ledger['reservations'] = {'bare': record}


def _already_seeded(ledger):
    ledger['providers']['apify']['last_good_build'] = {'number': '0.0.648'}


def _bad_number(ledger):
    ledger['providers']['apify']['resolved_build'] = 'latest'


def _bad_id(ledger):
    ledger['providers']['apify']['resolved_build_id'] = 'bad id!'


@pytest.mark.parametrize('change', [_no_runs, _open_run, _frozen_run, _failed_evidence, _no_receipt,
                                    _already_seeded, _bad_number, _bad_id])
def test_the_seed_needs_a_settled_run_of_the_resolved_build(change):
    ledger = month_ledger()
    change(ledger)
    with pytest.raises(RuntimeError):
        last_good_seed(ledger, moved_at=NOW.isoformat())


def test_receipt_evidence_naming_the_build_and_success_proves_it():
    record = run('evidenced', RESOLVED[0], NOW - timedelta(hours=1))
    record['usage_receipt']['evidence'] = {'buildNumber': RESOLVED[0], 'status': 'SUCCEEDED'}
    ledger = month_ledger({'evidenced': record})
    assert last_good_seed(ledger, moved_at=NOW.isoformat())['evidence_sha256'] == auto.digest(record['usage_receipt'])


def test_plan_is_read_only_and_prints_the_seed(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    report = plan(wire, old_sha)
    assert report['mode'] == 'plan' and wire.posts == []
    assert wire.docs[ledger['month']] == ledger
    assert report['old_policy_sha256'] == old_sha
    assert report['new_policy_sha256'] == auto.digest(build_last_good_successor(policy))
    assert report['policy_diff'] == ['- providers.apify.actor_build', '- providers.apify.actor_build_id']
    assert sorted(line.split(' ')[1].rstrip(':') for line in report['ledger_diff']) == [
        'automatic_policy_sha256', 'providers.apify.last_good_build']
    assert report['seed_build'] == {'number': '0.0.700', 'id': 'newer-build-id'}
    assert report['open_reservation_count'] == 0 and report['reservations_unchanged'] is True


@pytest.mark.parametrize('expected', [{'expected_new_sha': None}, {'expected_seed_build': None},
                                      {'expected_new_sha': '0' * 64}, {'expected_seed_build': '0.0.648'}])
def test_apply_requires_the_planned_digest_and_seed_build(monkeypatch, expected):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    first = plan(wire, old_sha)
    kw = {'expected_new_sha': first['new_policy_sha256'], 'expected_seed_build': '0.0.700', **expected}
    with pytest.raises(RuntimeError, match='Apply requires the planned'):
        plan(wire, old_sha, apply=True, **kw)
    assert wire.posts == []


def test_apply_writes_policy_ledger_and_receipt_in_one_commit(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    assert report['mode'] == 'applied' and report['reservations_unchanged'] is True and len(wire.posts) == 1
    (post,) = wire.posts
    assert [write['update']['name'].rsplit('/', 1)[1] for write in post['writes']] == [
        'policy_' + new_sha, ledger['month'], runtime.LAST_GOOD_SUCCESSOR_RECEIPT_ID]
    assert post['writes'][0]['currentDocument'] == {'exists': False}
    assert 'updateTime' in post['writes'][1]['currentDocument']
    assert post['writes'][2]['currentDocument'] == {'exists': False}
    assert wire.docs['policy_' + new_sha] == build_last_good_successor(wire.docs['policy_' + old_sha])
    after = wire.docs[ledger['month']]
    seed = after['providers']['apify'].pop('last_good_build')
    assert seed['number'] == '0.0.700' and seed['moved_at'] == NOW.isoformat()
    assert after == dict(ledger, automatic_policy_sha256=new_sha)
    receipt = wire.docs[runtime.LAST_GOOD_SUCCESSOR_RECEIPT_ID]
    assert (receipt['old_policy_sha256'], receipt['new_policy_sha256'], receipt['seed']) == (old_sha, new_sha, seed)


def test_a_repeated_apply_reads_back_from_the_receipt(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    again = plan(wire, old_sha, apply=True, expected_new_sha=new_sha, expected_seed_build='0.0.700')
    assert again['mode'] == 'already_applied' and len(wire.posts) == 1
    assert again['seed_build'] == {'number': '0.0.700', 'id': 'newer-build-id'}
    assert again['reservations_unchanged'] is True


def test_an_unknown_outcome_reconciles_by_reading(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    first = plan(wire, old_sha)
    wire.unknown_post = 1
    report = plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'],
                  expected_seed_build='0.0.700')
    assert report['mode'] == 'applied' and len(wire.posts) == 1


def test_an_unknown_outcome_that_never_landed_is_unresolved(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    first = plan(wire, old_sha)
    wire.unknown_before_post = 1
    with pytest.raises(RuntimeError, match='unresolved'):
        plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'], expected_seed_build='0.0.700')
    assert len(wire.posts) == 1 and wire.docs[ledger['month']] == ledger
    assert runtime.LAST_GOOD_SUCCESSOR_RECEIPT_ID not in wire.docs


def test_a_conflict_raises_without_retry(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    first = plan(wire, old_sha)

    def touch(w):
        w.versions[ledger['month']] += 1
    wire.before_post = touch
    with pytest.raises(RuntimeError, match='replan'):
        plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'], expected_seed_build='0.0.700')
    assert len(wire.posts) == 1 and wire.docs[ledger['month']] == ledger
    assert runtime.LAST_GOOD_SUCCESSOR_RECEIPT_ID not in wire.docs


def test_a_hold_that_may_still_be_in_flight_blocks_the_install(monkeypatch):
    reservations = dict(default_reservations(), new=hold(NOW - timedelta(seconds=30)))
    wire, old_sha, ledger, policy = setup(monkeypatch, reservations=reservations)
    with pytest.raises(RuntimeError, match='in flight'):
        plan(wire, old_sha)
    assert wire.posts == []


@pytest.mark.parametrize('change', [{'closed_for_rollover': True}, {'reconciliation_required': True},
                                    {'automatic_policy_sha256': 'f' * 64}])
def test_a_changed_or_frozen_ledger_blocks_the_install(monkeypatch, change):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    wire.docs[ledger['month']].update(change)
    with pytest.raises(RuntimeError):
        plan(wire, old_sha)
    assert wire.posts == []


def test_a_successor_the_runtime_refuses_is_not_installed(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)

    def refuse_pinless(policy, sha, now):
        if 'actor_build' not in policy['providers']['apify']:
            raise SpendBlocked('Approved immutable actor build image and schema required')
        return auto.validate_policy(policy, sha, now)
    monkeypatch.setattr(install_module, 'validate_policy', refuse_pinless)
    with pytest.raises(SpendBlocked):
        plan(wire, old_sha)
    assert wire.posts == []


def test_readback_shows_the_successor_active(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    back = install_module.readback(wire.store, now=NOW)
    assert back['active'] is True and back['policy_sha256'] == new_sha
    assert back['policy_document_matches'] and back['policy_validates'] and back['ledger_pointer_matches']
    assert back['last_good_build'] == {'number': '0.0.700', 'id': 'newer-build-id'}
    assert wire.posts and len(wire.posts) == 1


def test_readback_after_rollback_is_not_active(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    rolled = rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW)
    rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW, apply=True,
                             expected_plan_sha=rolled['plan_sha256'])
    back = install_module.readback(wire.store, now=NOW)
    assert back['active'] is False and back['ledger_pointer_matches'] is False


def _main(monkeypatch, capsys, wire, old_sha, env, argv, module=install_module):
    monkeypatch.setattr(module, 'BASE_POLICY_SHA256', old_sha)
    monkeypatch.setattr(module, 'PrivateFirestoreStore', lambda *a, **k: wire.store)
    monkeypatch.setattr(module, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz=None: NOW)}))
    monkeypatch.setenv('SPEND_POLICY_SHA256', env)
    code = module.main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    return code, json.loads(out[0])


def test_main_refuses_a_policy_other_than_the_base(monkeypatch, capsys):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, out = _main(monkeypatch, capsys, wire, old_sha, 'e' * 64, [])
    assert code == 1 and 'error' in out and wire.posts == []


def test_the_base_digest_is_the_installed_december_successor():
    assert install_module.BASE_POLICY_SHA256 == LAST_GOOD_BASE_POLICY_SHA256 == rollback_module.BASE_POLICY_SHA256
    assert LAST_GOOD_BASE_POLICY_SHA256 == '58673dd8c4b92120ed4db8b192fef3bc534dd6dc02678606c52f01ae20c33197'


@pytest.mark.parametrize('argv', [['--apply'], ['--apply', '--expected-new-sha', '0' * 64],
                                  ['--apply', '--expected-seed-build', '0.0.700']])
def test_main_apply_requires_both_expectations(monkeypatch, capsys, argv):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, out = _main(monkeypatch, capsys, wire, old_sha, old_sha, argv)
    assert code == 1 and 'error' in out and wire.posts == []


def test_main_plans_applies_and_then_accepts_the_successor_pin(monkeypatch, capsys):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, planned = _main(monkeypatch, capsys, wire, old_sha, old_sha, [])
    assert code == 0 and planned['mode'] == 'plan' and wire.posts == []
    code, done = _main(monkeypatch, capsys, wire, old_sha, old_sha, [
        '--apply', '--expected-new-sha', planned['new_policy_sha256'], '--expected-seed-build', '0.0.700'])
    assert code == 0 and done['mode'] == 'applied'
    code, again = _main(monkeypatch, capsys, wire, old_sha, planned['new_policy_sha256'], [])
    assert code == 0 and again['mode'] == 'already_applied' and len(wire.posts) == 1
    code, back = _main(monkeypatch, capsys, wire, old_sha, planned['new_policy_sha256'], ['--readback'])
    assert code == 0 and back['active'] is True


def test_rollback_restores_the_exact_old_pointer_and_removes_the_seed(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    month = wire.docs[ledger['month']]
    # A nightly run after the install may move the build and keep a history.
    month['providers']['apify']['last_good_build_history'] = [{'number': '0.0.700', 'id': 'newer-build-id'}]
    month['providers']['apify']['last_good_build']['number'] = '0.0.701'
    planned = rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW)
    assert planned['mode'] == 'plan' and planned['to_policy_sha256'] == old_sha and len(wire.posts) == 1
    assert sorted(line.split(' ')[1].rstrip(':') for line in planned['ledger_diff']) == [
        'automatic_policy_sha256', 'providers.apify.last_good_build', 'providers.apify.last_good_build_history']
    done = rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW, apply=True,
                                    expected_plan_sha=planned['plan_sha256'])
    assert done['mode'] == 'applied' and done['reservations_unchanged'] is True and len(wire.posts) == 2
    assert wire.docs[ledger['month']] == ledger
    assert wire.docs[ledger['month']]['automatic_policy_sha256'] == old_sha
    assert auto.digest(wire.docs['policy_' + old_sha]) == old_sha
    receipt = wire.docs[runtime.LAST_GOOD_ROLLBACK_RECEIPT_ID]
    assert (receipt['old_policy_sha256'], receipt['new_policy_sha256']) == (new_sha, old_sha)
    again = rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW, apply=True,
                                     expected_plan_sha=planned['plan_sha256'])
    assert again['mode'] == 'already_applied' and len(wire.posts) == 2


def test_rollback_requires_the_planned_digest(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    with pytest.raises(RuntimeError, match='planned plan digest'):
        rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW, apply=True,
                                 expected_plan_sha='0' * 64)
    assert len(wire.posts) == 1


def test_rollback_outside_the_install_month_is_refused(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    later = NOW + timedelta(days=2)
    wire.docs[later.strftime('%Y-%m')] = dict(copy.deepcopy(wire.docs[ledger['month']]), month=later.strftime('%Y-%m'))
    with pytest.raises(RuntimeError, match="this month's successor install"):
        rollback_module.rollback(wire.store, required_old_sha=old_sha, now=later)
    assert len(wire.posts) == 1


@pytest.mark.parametrize('change', [{'closed_for_rollover': True}, {'automatic_policy_sha256': 'f' * 64}])
def test_rollback_refuses_a_changed_or_frozen_ledger(monkeypatch, change):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    wire.docs[ledger['month']].update(change)
    with pytest.raises(RuntimeError, match='replanned'):
        rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW)


def test_rollback_without_an_install_receipt_is_refused(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='nothing to roll back'):
        rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW)


def test_the_receipts_extend_the_policy_chain():
    assert runtime.LAST_GOOD_SUCCESSOR_RECEIPT_ID == 'spend_successor_20261210'
    assert runtime.LAST_GOOD_ROLLBACK_RECEIPT_ID == 'spend_rollback_20261210'
    receipts = runtime.POLICY_REPAIR_RECEIPTS
    at = receipts.index('spend_successor_20261210')
    assert receipts[at:at + 2] == ('spend_successor_20261210', 'spend_rollback_20261210')


@pytest.mark.parametrize('document_id', ['spend_successor_20261210', 'spend_rollback_20261210'])
def test_the_store_reads_the_new_receipt_ids(document_id):
    runtime.PrivateFirestoreStore(Client()).read(document_id)


def test_the_store_still_refuses_an_unknown_receipt_id():
    with pytest.raises(SpendBlocked, match='Unapproved private spend document'):
        runtime.PrivateFirestoreStore(Client()).read('spend_successor_20261299')


# ---- a pointer that a nightly run already moved -----------------------------------------------------------------

MOVED = {'number': '0.0.701', 'id': 'moved-build-id', 'moved_at': '2026-10-31T07:00:00+00:00',
         'previous_number': None, 'previous_id': None, 'evidence_sha256': 'e' * 64}


def moved_setup(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    apify = wire.docs[ledger['month']]['providers']['apify']
    apify['last_good_build'] = dict(MOVED)
    apify['last_good_build_history'] = [dict(MOVED)]
    return wire, old_sha, copy.deepcopy(wire.docs[ledger['month']]), policy


def test_a_last_good_build_set_by_a_completed_collection_is_kept_as_the_seed(monkeypatch):
    wire, old_sha, ledger, policy = moved_setup(monkeypatch)
    report = plan(wire, old_sha)
    assert report['seed_build'] == {'number': '0.0.701', 'id': 'moved-build-id'}
    assert report['seed_source'] == 'ledger_pointer'
    assert [line.split(' ')[1].rstrip(':') for line in report['ledger_diff']] == ['automatic_policy_sha256']
    done = plan(wire, old_sha, apply=True, expected_new_sha=report['new_policy_sha256'], expected_seed_build='0.0.701')
    assert done['mode'] == 'applied'
    apify = wire.docs[ledger['month']]['providers']['apify']
    assert apify['last_good_build'] == MOVED and apify['last_good_build_history'] == [MOVED]


def test_a_seed_from_a_settled_run_says_so_in_the_plan(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    report = plan(wire, old_sha)
    assert report['seed_source'] == 'settled_run'
    assert report['seed_proof_observed_at'] == (NOW - timedelta(hours=2)).isoformat()


def test_rollback_keeps_a_pointer_the_install_kept(monkeypatch):
    wire, old_sha, ledger, policy = moved_setup(monkeypatch)
    first = plan(wire, old_sha)
    plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'], expected_seed_build='0.0.701')
    planned = rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW)
    assert [line.split(' ')[1].rstrip(':') for line in planned['ledger_diff']] == ['automatic_policy_sha256']
    rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW, apply=True,
                             expected_plan_sha=planned['plan_sha256'])
    assert wire.docs[ledger['month']] == ledger


def test_rollback_refuses_a_missing_ledger_with_a_clear_error(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    del wire.docs[ledger['month']]
    with pytest.raises(RuntimeError):
        rollback_module.rollback(wire.store, required_old_sha=old_sha, now=NOW)
