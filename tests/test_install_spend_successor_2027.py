"""The 2027 successor: six validity dates move to the end of 2027, and it reads back and rolls back.

The Firestore wire is the offline fake. Nothing is fetched.
"""
import copy
import json
from datetime import datetime, timedelta, timezone
from functools import partial

import pytest

from scripts import install_spend_successor_2027 as module
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import automatic_spend_runtime as runtime
from src.zeitgeist.automatic_guard import AutomaticBudgetGuard
from src.zeitgeist.spend_guard import (
    GEMINI_4, HYDROGEN_MODEL, HYDROGEN_OPERATION, NEON_MODEL, NEON_OPERATION, MemoryLedger, SpendBlocked)
from src.zeitgeist.spend_successor import (
    build_apify_newest_safe_successor, build_last_good_successor, build_neon_successor, build_successor,
    successor_ledger)
from tests.test_automatic_spend import NOW
from tests.test_automatic_spend_runtime import PrivateWire
from tests.test_neon_successor import NEON_KW
from tests.test_spend_successor import KW, hold, installed
from tests.test_spend_successor_chain import Client

UNTIL = '2027-12-31T23:59:59Z'
SIX = ['providers.apify.price_valid_until', 'providers.bfl.price_valid_until',
       'providers.gemini.account.request_limits.generate_content:gemini-4-hydrogen.pricing_valid_until',
       'providers.gemini.account.request_limits.generate_content:gemini-4-neon.pricing_valid_until',
       'providers.gemini.price_valid_until', 'valid_until']
LEDGER_LIMITS = ['providers.gemini.request_limits.generate_content:gemini-4-hydrogen.pricing_valid_until',
                 'providers.gemini.request_limits.generate_content:gemini-4-neon.pricing_valid_until']


def paths(diff):
    return sorted(line.split(' ')[1].rstrip(':') for line in diff)


def base():
    """The installed shape: Hydrogen and Neon added, Apify on its last good build, every validity in 2026."""
    ledger, policy = installed()
    policy = build_successor(policy, **KW)
    policy = build_neon_successor(policy, **NEON_KW)
    policy = build_last_good_successor(build_apify_newest_safe_successor(policy))
    ledger = successor_ledger(ledger, policy, auto.digest(policy))
    ledger.update(month=NOW.strftime('%Y-%m'),
                  reservations={'done': hold(NOW - timedelta(hours=3), 'settled', actual_gross_usd='0.01',
                                             billing_reference='r')})
    return ledger, policy


def setup(monkeypatch, change=None):
    ledger, policy = base()
    if change:
        change(policy)
        ledger = successor_ledger(ledger, policy, auto.digest(policy))
    old_sha = auto.digest(policy)
    wire = PrivateWire(monkeypatch, {'policy_' + old_sha: policy, ledger['month']: ledger})
    return wire, old_sha, ledger, policy


def plan(wire, old_sha, **kw):
    return module.install(wire.store, old_sha=old_sha, now=NOW, **kw)


def applied(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    first = plan(wire, old_sha)
    report = plan(wire, old_sha, apply=True, expected_new_sha=first['new_policy_sha256'])
    return wire, old_sha, first['new_policy_sha256'], ledger, report


def rollback(wire, old_sha, **kw):
    return module.rollback(wire.store, required_old_sha=old_sha, now=NOW, **kw)


# ---- plan --------------------------------------------------------------------------------------------------------

def test_the_base_is_every_2026_validity_and_the_runtime_admits_it():
    _, policy = base()
    assert auto.validate_policy(policy, auto.digest(policy), NOW) == policy
    assert module.BASE_POLICY_SHA256 == '0aaa97f56949a8e5ce5908e4a8cee7e4884cea7ff02486c20c7f9bda3eafcb9a'


def test_plan_is_read_only_and_moves_exactly_the_six_dates(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    report = plan(wire, old_sha)
    assert report['mode'] == 'plan' and wire.posts == [] and wire.docs[ledger['month']] == ledger
    new = module.build_2027_successor(policy)
    assert report['old_policy_sha256'] == old_sha and report['new_policy_sha256'] == auto.digest(new) != old_sha
    assert paths(report['policy_diff']) == SIX
    assert all(line.endswith('-> "2027-12-31T23:59:59Z"') for line in report['policy_diff'])
    assert paths(report['ledger_diff']) == sorted(['automatic_policy_sha256'] + LEDGER_LIMITS)
    assert report['reservations_unchanged'] is True and report['open_reservation_count'] == 0
    assert report['guard_refuses_2027'] == []
    assert auto.validate_policy(new, auto.digest(new), NOW) == new


def test_plan_lists_only_the_dates_that_still_move(monkeypatch):
    """The December successor already carried the policy and Gemini validity through 2027."""
    def december(policy):
        policy['valid_until'] = UNTIL
        policy['providers']['gemini']['price_valid_until'] = UNTIL
    wire, old_sha, ledger, policy = setup(monkeypatch, december)
    assert paths(plan(wire, old_sha)['policy_diff']) == [path for path in SIX
                                                         if path not in ('valid_until', 'providers.gemini.price_valid_until')]


def test_a_policy_already_through_2027_is_refused():
    _, policy = base()
    with pytest.raises(RuntimeError, match='already'):
        module.build_2027_successor(module.build_2027_successor(policy))


def test_a_policy_without_neon_is_refused():
    _, policy = base()
    del policy['providers']['gemini']['account']['request_limits'][NEON_OPERATION]
    with pytest.raises(RuntimeError, match='gemini-4-neon'):
        module.build_2027_successor(policy)


def test_a_published_validity_that_ends_before_2027_blocks_the_plan(monkeypatch):
    def published(policy):
        bfl = policy['providers']['bfl']
        bfl.update(price_evidence_mode='published_validity',
                   published_contract={'tariff_sha256': bfl['price_snapshot_sha256'], 'reference': bfl['price_source_url'],
                                       'observed_at': '2026-10-30T15:00:00Z', 'valid_from': '2026-10-01T00:00:00Z',
                                       'valid_until': '2026-12-31T00:00:00Z'})
    wire, old_sha, ledger, policy = setup(monkeypatch, published)
    with pytest.raises(SpendBlocked, match='published tariff validity'):
        plan(wire, old_sha)
    assert wire.posts == []


def test_a_hold_that_may_still_be_in_flight_blocks_the_plan(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    wire.docs[ledger['month']]['reservations']['new'] = hold(NOW - timedelta(seconds=30))
    with pytest.raises(RuntimeError, match='in flight'):
        plan(wire, old_sha)
    assert wire.posts == []


@pytest.mark.parametrize('change', [{'closed_for_rollover': True}, {'reconciliation_required': True},
                                    {'automatic_policy_sha256': 'f' * 64}])
def test_a_changed_or_frozen_ledger_blocks_the_plan(monkeypatch, change):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    wire.docs[ledger['month']].update(change)
    with pytest.raises(RuntimeError, match='replanned'):
        plan(wire, old_sha)
    assert wire.posts == []


def test_apply_refuses_while_the_guard_prices_gemini_4_only_through_2026(monkeypatch):
    monkeypatch.setattr(module, 'GEMINI_4', {model: terms._replace(pricing_announced_until='2026-12-31T23:59:59Z')
                                             for model, terms in GEMINI_4.items()})
    wire, old_sha, ledger, policy = setup(monkeypatch)
    report = plan(wire, old_sha)
    assert report['guard_refuses_2027'] == ['Hydrogen', 'Neon'] and wire.posts == []
    with pytest.raises(RuntimeError, match='land the guard change first'):
        plan(wire, old_sha, apply=True, expected_new_sha=report['new_policy_sha256'])
    assert wire.posts == [] and wire.docs[ledger['month']] == ledger


# ---- apply -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize('expected', [None, '0' * 64])
def test_apply_requires_the_planned_digest(monkeypatch, expected):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='planned new policy digest'):
        plan(wire, old_sha, apply=True, expected_new_sha=expected)
    assert wire.posts == []


def test_apply_writes_policy_ledger_and_receipt_in_one_commit(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    assert report['mode'] == 'applied' and report['reservations_unchanged'] is True
    (post,) = wire.posts
    assert [write['update']['name'].rsplit('/', 1)[1] for write in post['writes']] == [
        'policy_' + new_sha, ledger['month'], runtime.SUCCESSOR_2027_RECEIPT_ID]
    assert post['writes'][0]['currentDocument'] == {'exists': False}
    assert 'updateTime' in post['writes'][1]['currentDocument']
    assert post['writes'][2]['currentDocument'] == {'exists': False}
    new = wire.docs['policy_' + new_sha]
    assert auto.digest(new) == new_sha and new == module.build_2027_successor(wire.docs['policy_' + old_sha])
    assert wire.docs[ledger['month']] == successor_ledger(ledger, new, new_sha)
    receipt = wire.docs[runtime.SUCCESSOR_2027_RECEIPT_ID]
    assert (receipt['old_policy_sha256'], receipt['new_policy_sha256'], receipt['month']) == (old_sha, new_sha, '2026-10')


def test_a_repeated_apply_is_idempotent(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    after = copy.deepcopy(wire.docs)
    again = plan(wire, old_sha, apply=True, expected_new_sha=new_sha)
    assert again['mode'] == 'already_applied' and again['new_policy_sha256'] == new_sha
    assert again['reservations_unchanged'] is True and len(wire.posts) == 1 and wire.docs == after
    assert plan(wire, old_sha)['mode'] == 'already_applied' and len(wire.posts) == 1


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
    assert wire.docs[ledger['month']] == ledger and runtime.SUCCESSOR_2027_RECEIPT_ID not in wire.docs


def test_a_conflict_raises_without_retry(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    new_sha = plan(wire, old_sha)['new_policy_sha256']

    def touch(w):
        w.versions[ledger['month']] += 1
    wire.before_post = touch
    with pytest.raises(RuntimeError, match='replan'):
        plan(wire, old_sha, apply=True, expected_new_sha=new_sha)
    assert len(wire.posts) == 1 and wire.docs[ledger['month']] == ledger


# ---- readback ----------------------------------------------------------------------------------------------------

def test_readback_shows_the_successor_active(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    back = module.readback(wire.store, now=NOW)
    assert back == {'mode': 'readback', 'policy_sha256': new_sha, 'receipt_month': '2026-10',
                    'policy_document_matches': True, 'policy_validates': True, 'dates_through_2027': True,
                    'ledger_pointer_matches': True, 'ledger_limits_match': True, 'active': True}
    assert len(wire.posts) == 1


def _pointer_moved(docs, new_sha):
    docs['2026-10']['automatic_policy_sha256'] = 'f' * 64


def _ledger_limits_stale(docs, new_sha):
    docs['2026-10']['providers']['gemini']['request_limits'][HYDROGEN_OPERATION]['pricing_valid_until'] = \
        '2026-12-31T23:59:59Z'


def _policy_tampered(docs, new_sha):
    docs['policy_' + new_sha]['valid_until'] = '2027-06-30T23:59:59Z'


@pytest.mark.parametrize('tamper, flag', [(_pointer_moved, 'ledger_pointer_matches'),
                                          (_ledger_limits_stale, 'ledger_limits_match'),
                                          (_policy_tampered, 'policy_document_matches')])
def test_readback_reports_a_mismatch(monkeypatch, tamper, flag):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    tamper(wire.docs, new_sha)
    back = module.readback(wire.store, now=NOW)
    assert back[flag] is False and back['active'] is False


def test_readback_without_an_install_receipt_is_refused(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='No 2027 install receipt'):
        module.readback(wire.store, now=NOW)


# ---- rollback ----------------------------------------------------------------------------------------------------

def test_rollback_restores_the_old_policy_and_ledger_exactly(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    planned = rollback(wire, old_sha)
    assert planned['mode'] == 'plan' and len(wire.posts) == 1
    assert (planned['from_policy_sha256'], planned['to_policy_sha256']) == (new_sha, old_sha)
    assert paths(planned['ledger_diff']) == sorted(['automatic_policy_sha256'] + LEDGER_LIMITS)
    done = rollback(wire, old_sha, apply=True, expected_plan_sha=planned['plan_sha256'])
    assert done['mode'] == 'applied' and done['reservations_unchanged'] is True and len(wire.posts) == 2
    assert wire.docs[ledger['month']] == ledger
    assert auto.digest(wire.docs['policy_' + old_sha]) == old_sha
    receipt = wire.docs[runtime.SUCCESSOR_2027_ROLLBACK_RECEIPT_ID]
    assert (receipt['old_policy_sha256'], receipt['new_policy_sha256']) == (new_sha, old_sha)
    assert module.readback(wire.store, now=NOW)['active'] is False
    again = rollback(wire, old_sha, apply=True, expected_plan_sha=planned['plan_sha256'])
    assert again['mode'] == 'already_applied' and len(wire.posts) == 2


def test_rollback_requires_the_planned_digest(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    with pytest.raises(RuntimeError, match='planned plan digest'):
        rollback(wire, old_sha, apply=True, expected_plan_sha='0' * 64)
    assert len(wire.posts) == 1


def test_rollback_without_an_install_receipt_is_refused(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='nothing to roll back'):
        rollback(wire, old_sha)


def test_rollback_to_a_policy_other_than_the_base_is_refused(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    with pytest.raises(RuntimeError, match='reviewed installed policy'):
        module.rollback(wire.store, required_old_sha='e' * 64, now=NOW)


def test_rollback_outside_the_install_month_is_refused(monkeypatch):
    wire, old_sha, new_sha, ledger, report = applied(monkeypatch)
    later = NOW + timedelta(days=2)
    wire.docs[later.strftime('%Y-%m')] = dict(copy.deepcopy(wire.docs[ledger['month']]), month=later.strftime('%Y-%m'))
    with pytest.raises(RuntimeError, match="this month's 2027 install"):
        module.rollback(wire.store, required_old_sha=old_sha, now=later)
    assert len(wire.posts) == 1


# ---- the turn of the year, with the guard's own price dates ------------------------------------------------------

DECEMBER = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
LAST_MINUTES = datetime(2026, 12, 31, 23, 56, tzinfo=timezone.utc)
NEW_YEAR = datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc)


def installed_in_december(monkeypatch):
    """The live shape on 20 December: the policy and Gemini dates are in 2027, the other four end with 2026."""
    ledger, policy = base()
    policy['valid_until'] = policy['providers']['gemini']['price_valid_until'] = UNTIL
    limits = policy['providers']['gemini']['account']['request_limits']
    for dated, key in ((policy['providers']['apify'], 'price_valid_until'),
                       (policy['providers']['bfl'], 'price_valid_until'),
                       (limits[HYDROGEN_OPERATION], 'pricing_valid_until'),
                       (limits[NEON_OPERATION], 'pricing_valid_until')):
        dated[key] = '2026-12-31T23:59:59Z'
    old_sha = auto.digest(policy)
    ledger = dict(successor_ledger(ledger, policy, old_sha), month='2026-12')
    wire = PrivateWire(monkeypatch, {'policy_' + old_sha: policy, '2026-12': ledger})
    new_sha = module.install(wire.store, old_sha=old_sha, now=DECEMBER)['new_policy_sha256']
    module.install(wire.store, old_sha=old_sha, now=DECEMBER, apply=True, expected_new_sha=new_sha)
    return wire, old_sha, new_sha


@pytest.mark.parametrize('when', [LAST_MINUTES, NEW_YEAR])
def test_every_provider_stays_valid_into_2027_only_under_the_new_policy(monkeypatch, when):
    wire, old_sha, new_sha = installed_in_december(monkeypatch)
    assert auto.validate_policy(wire.docs['policy_' + new_sha], new_sha, when)
    with pytest.raises(SpendBlocked, match='expires before request completion'):
        auto.validate_policy(wire.docs['policy_' + old_sha], old_sha, when)


@pytest.mark.parametrize('model, operation', [(HYDROGEN_MODEL, HYDROGEN_OPERATION), (NEON_MODEL, NEON_OPERATION)])
def test_the_guard_prices_gemini_4_on_new_years_day_only_under_the_new_policy(monkeypatch, model, operation):
    wire, old_sha, new_sha = installed_in_december(monkeypatch)
    for sha, admitted in ((new_sha, True), (old_sha, False)):
        policy = wire.docs['policy_' + sha]
        account = policy['providers']['gemini']['account']
        guard = AutomaticBudgetGuard(MemoryLedger(copy.deepcopy(wire.docs['2026-12'])), policy, sha, lambda: DECEMBER)
        guard.now = lambda: NEW_YEAR
        check = partial(guard._validate_gemini4_policy, model, account['request_limits'][operation],
                        account['max_request_duration_seconds'], account)
        if admitted:
            check()
        else:
            with pytest.raises(SpendBlocked, match='expires before bounded request completion'):
                check()


def test_the_january_handoff_accepts_only_the_new_policy(monkeypatch):
    class Reached(Exception):
        pass

    def observer(policy, now):
        raise Reached
    wire, old_sha, new_sha = installed_in_december(monkeypatch)
    with pytest.raises(Reached):
        runtime.maintain_spend_control(wire.store, expected_policy_sha=new_sha, observer=observer, now=NEW_YEAR)
    with pytest.raises(SpendBlocked, match='expires before request completion'):
        runtime.maintain_spend_control(wire.store, expected_policy_sha=old_sha, observer=observer, now=NEW_YEAR)


def test_a_write_too_close_to_the_month_end_says_there_is_no_second_chance(monkeypatch):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='cannot install after it'):
        module.install(wire.store, old_sha=old_sha, now=datetime(2026, 10, 31, 23, 58, tzinfo=timezone.utc))
    assert wire.posts == []


# ---- command line ------------------------------------------------------------------------------------------------

def _main(monkeypatch, capsys, wire, old_sha, env, argv):
    monkeypatch.setattr(module, 'BASE_POLICY_SHA256', old_sha)
    monkeypatch.setattr(module, 'PrivateFirestoreStore', lambda *a, **k: wire.store)
    monkeypatch.setattr(module, 'datetime', type('Clock', (), {'now': staticmethod(lambda tz=None: NOW)}))
    monkeypatch.setenv('SPEND_POLICY_SHA256', env)
    code = module.main(argv)
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    return code, json.loads(out[0])


def test_main_plans_by_default_applies_reads_back_and_rolls_back(monkeypatch, capsys):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, planned = _main(monkeypatch, capsys, wire, old_sha, old_sha, [])
    assert code == 0 and planned['mode'] == 'plan' and wire.posts == []
    assert _main(monkeypatch, capsys, wire, old_sha, old_sha, ['--plan'])[1] == planned
    new_sha = planned['new_policy_sha256']
    code, done = _main(monkeypatch, capsys, wire, old_sha, old_sha, ['--apply', '--expected-new-sha', new_sha])
    assert code == 0 and done['mode'] == 'applied' and done['new_policy_sha256'] == new_sha
    code, again = _main(monkeypatch, capsys, wire, old_sha, new_sha, ['--apply', '--expected-new-sha', new_sha])
    assert code == 0 and again['mode'] == 'already_applied' and len(wire.posts) == 1
    code, back = _main(monkeypatch, capsys, wire, old_sha, new_sha, ['--readback'])
    assert code == 0 and back['active'] is True
    code, rolled = _main(monkeypatch, capsys, wire, old_sha, old_sha, ['--rollback'])
    assert code == 0 and rolled['mode'] == 'plan' and len(wire.posts) == 1
    code, undone = _main(monkeypatch, capsys, wire, old_sha, old_sha,
                         ['--rollback', '--apply', '--expected-plan-sha', rolled['plan_sha256']])
    assert code == 0 and undone['mode'] == 'applied' and wire.docs[ledger['month']] == ledger


@pytest.mark.parametrize('argv', [['--apply'], ['--rollback', '--apply'], ['--readback', '--apply'],
                                  ['--plan', '--apply', '--expected-new-sha', '0' * 64]])
def test_main_refuses_an_unconfirmed_or_mixed_write(monkeypatch, capsys, argv):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, out = _main(monkeypatch, capsys, wire, old_sha, old_sha, argv)
    assert code == 1 and 'error' in out and wire.posts == []


@pytest.mark.parametrize('argv', [[], ['--rollback']])
def test_main_refuses_a_policy_other_than_the_base(monkeypatch, capsys, argv):
    wire, old_sha, ledger, policy = setup(monkeypatch)
    code, out = _main(monkeypatch, capsys, wire, old_sha, 'e' * 64, argv)
    assert code == 1 and 'reviewed installed policy' in out['error'] and wire.posts == []


# ---- receipts ----------------------------------------------------------------------------------------------------

def test_the_receipts_extend_the_policy_chain():
    assert runtime.SUCCESSOR_2027_RECEIPT_ID == 'spend_successor_2027'
    assert runtime.SUCCESSOR_2027_ROLLBACK_RECEIPT_ID == 'spend_rollback_2027'
    at = runtime.POLICY_REPAIR_RECEIPTS.index('spend_successor_2027')
    assert runtime.POLICY_REPAIR_RECEIPTS[at - 2:at + 2] == (
        'spend_successor_20261210', 'spend_rollback_20261210', 'spend_successor_2027', 'spend_rollback_2027')


@pytest.mark.parametrize('document_id', ['spend_successor_2027', 'spend_rollback_2027'])
def test_the_store_reads_the_new_receipt_ids(document_id):
    runtime.PrivateFirestoreStore(Client()).read(document_id)
