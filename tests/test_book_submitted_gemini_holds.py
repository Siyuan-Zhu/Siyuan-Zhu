"""Owner-run booking of submitted Gemini holds that never got a usage receipt, at their full held amount.

Synthetic ledgers only: no real identifier, amount or reservation appears here.
"""
import copy
from datetime import timedelta
import hashlib
import json

import pytest

from scripts import book_submitted_gemini_holds as book
from scripts import settle_unanswered_holds as settle
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist.spend_guard import money
from tests.test_automatic_spend import NOW, fixtures, with_approved_reload
from tests.test_automatic_spend_runtime import PrivateWire

MONTH = '2026-10'
OP = 'generate_content:gemini-2.5-flash'
LONG_AGO = (NOW - timedelta(days=3)).isoformat()
RECENT = (NOW - timedelta(hours=23)).isoformat()
BOOKED_KEYS = ('status', 'actual_gross_usd', 'billing_reference', 'owner_booked')
# A literal copy of the marker PR 224's guard writes on an answered hold whose usage cannot become a receipt (not on main yet).
RECEIPT_UNAVAILABLE = {'reason': 'Gemini usage receipt refused', 'observed_at': LONG_AGO,
                       'usage_fields': ['promptTokenCount', 'totalTokenCount'], 'finish_reasons': ['MAX_TOKENS'],
                       'evidence_sha256': 'c' * 64}


def hold(provider, operation, maximum, created_at=LONG_AGO, **extra):
    record = {'provider': provider, 'operation': operation, 'max_gross_usd': maximum, 'status': 'reserved',
              'created_at': created_at, 'request_sha256': 'f' * 64, 'execution_owner': 'github-1-1',
              'credential_fingerprint': 'a' * 16, 'allowance_period_id': None}
    record.update(extra)
    return record


def submitted(maximum, request_id, at=LONG_AGO, **extra):
    """A Gemini call that was sent and answered, whose usage receipt never reached the ledger."""
    return hold('gemini', OP, maximum, created_at=at, **dict({'submitted_at': at, 'provider_request_id': request_id}, **extra))


def settled():
    return {'provider': 'gemini', 'operation': OP, 'max_gross_usd': '0.05', 'status': 'settled',
            'created_at': LONG_AGO, 'actual_gross_usd': '0.01', 'billing_reference': 'provider_usage_v1:' + 'b' * 64}


def installer_217_blocking_holds(ledger, now):
    """Test-only copy of PR 217's _blocking_holds (scripts/install_spend_successor_ceiling40.py, not on main yet)."""
    return sum(1 for record in (ledger.get('reservations') or {}).values()
               if record.get('status') != 'settled' and settle._reason(record, now) is not None)


def setup(monkeypatch, reservations=None, ledger_changes=None):
    ledger, policy, _ = fixtures()
    policy = with_approved_reload(policy)
    sha = auto.digest(policy)
    ledger.update(cash_ceiling_usd=policy['cash_ceiling_usd'], credit_only_providers=['apify', 'bfl'],
                  automatic_policy_sha256=sha)
    ledger['reservations'] = reservations if reservations is not None else {
        'stuck-one': submitted('0.054777', 'resp-one'),
        'stuck-two': submitted('0.12', 'resp-two'),
        'never-sent': hold('gemini', OP, '0.03'),
        'done': settled()}
    ledger.update(ledger_changes or {})
    wire = PrivateWire(monkeypatch, {MONTH: ledger, 'policy_' + sha: policy})
    return wire, sha, copy.deepcopy(ledger), policy


def run(wire, sha, **kw):
    return book.book(wire.store, sha, now=kw.pop('now', NOW), **kw)


def receipts(wire):
    return [key for key in wire.docs if key.startswith('book_submitted_gemini_holds_')]


def assert_untouched(wire, ledger):
    assert not wire.posts and wire.docs[MONTH] == ledger and not receipts(wire)


def short(ident):
    return hashlib.sha256(ident.encode()).hexdigest()[:12]


def test_plan_counts_the_submitted_gemini_holds_by_short_hash_and_writes_nothing(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    report = run(wire, sha)
    assert report['mode'] == 'plan' and report['month'] == MONTH and report['booked_count'] == 2
    assert report['booked_by_provider_operation'] == {'gemini': {OP: 2}}
    assert report['booked_max_gross_usd_by_provider'] == {'gemini': '0.174777'}
    assert report['booked_keys'] == sorted([short('stuck-one'), short('stuck-two')])
    assert report['final_at_full_left_open'] == 1 and report['blocking_holds_after'] == 0
    assert len(report['plan_sha256']) == 64
    assert report['receipt_id'] == book.receipt_id(MONTH, report['plan_sha256'])
    assert_untouched(wire, ledger)


def test_apply_books_each_at_its_full_amount_and_changes_nothing_else(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    plan = run(wire, sha)
    report = run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    assert report == dict(plan, mode='applied')
    assert len(wire.posts) == 1 and len(wire.posts[0]['writes']) == 2
    after, receipt = wire.docs[MONTH], plan['receipt_id']
    for ident in ('stuck-one', 'stuck-two'):
        record, before = after['reservations'][ident], ledger['reservations'][ident]
        assert record['status'] == 'settled' and record['actual_gross_usd'] == before['max_gross_usd']
        assert record['billing_reference'] == 'owner_booked_full_hold:' + receipt
        assert record['owner_booked'] == {'schema_version': 1, 'basis': 'full_hold_submitted_no_usage_receipt',
                                          'receipt_id': receipt, 'booked_at': NOW.isoformat()}
        assert auto._known(record)
        assert ({k: v for k, v in record.items() if k not in BOOKED_KEYS}
                == {k: v for k, v in before.items() if k != 'status'})
    for ident in ('never-sent', 'done'):
        assert after['reservations'][ident] == ledger['reservations'][ident]
    assert ({k: v for k, v in after.items() if k != 'reservations'}
            == {k: v for k, v in ledger.items() if k != 'reservations'})
    journal = wire.docs[receipt]
    assert journal['plan_sha256'] == plan['plan_sha256'] and journal['month'] == MONTH
    assert set(journal['booked']) == {'stuck-one', 'stuck-two'}
    assert journal['before_sha256'] == auto.digest(ledger) and journal['after_sha256'] == auto.digest(after)


def test_cash_exposure_is_unchanged_and_gemini_confirmed_spend_rises_by_the_booked_total(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    plan = run(wire, sha)
    assert plan['cash_exposure_before_usd'] == plan['cash_exposure_after_usd'] == str(auto.cash_exposure(ledger))
    run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    after = wire.docs[MONTH]
    assert auto.cash_exposure(after) == auto.cash_exposure(ledger)
    assert auto._confirmed(after, 'gemini') == auto._confirmed(ledger, 'gemini') + money('0.174777')


def test_after_the_booking_the_217_installer_rule_counts_no_blocking_hold(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    assert installer_217_blocking_holds(ledger, NOW) == 2
    run(wire, sha, apply=True, plan_digest=run(wire, sha)['plan_sha256'])
    assert installer_217_blocking_holds(wire.docs[MONTH], NOW) == 0


def test_an_unsubmitted_day_old_hold_is_left_open_and_does_not_refuse(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch, reservations={'never-sent': hold('gemini', OP, '0.03'),
                                                       'stuck': submitted('0.05', 'resp-x')})
    plan = run(wire, sha)
    assert plan['booked_count'] == 1 and plan['final_at_full_left_open'] == 1
    run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    assert wire.docs[MONTH]['reservations']['never-sent']['status'] == 'reserved'


@pytest.mark.parametrize('ident, record, why', [
    ('id-young', submitted('0.05', 'resp-y', at=RECENT), 'younger than 24 hours'),
    ('id-just-sent', submitted('0.05', 'resp-y', submitted_at=RECENT), 'younger than 24 hours'),
    ('id-garbled', submitted('0.05', 'resp-y', submitted_at='not a time'), 'unreadable time'),
    ('id-photo', hold('apify', 'batch', '0.17', submitted_at=LONG_AGO, provider_request_id='run-1'), 'not a Gemini hold'),
    ('id-unsent-young', hold('gemini', OP, '0.03', created_at=RECENT), 'younger than 24 hours'),
    ('id-receipted', submitted('0.05', 'resp-y', usage_receipt={}), 'has a usage receipt'),
    ('id-marked', submitted('0.05', 'resp-y', reconciliation_required=True), 'frozen'),
    ('id-released', submitted('0.05', 'resp-y', status='released'), 'not reserved'),
])
def test_one_other_open_hold_refuses_the_whole_ledger(monkeypatch, ident, record, why):
    wire, sha, _, _ = setup(monkeypatch)
    wire.docs[MONTH]['reservations'][ident] = record
    ledger = copy.deepcopy(wire.docs[MONTH])
    with pytest.raises(RuntimeError, match='1 open hold') as raised:
        run(wire, sha)
    text = str(raised.value)
    assert why in text and '2 qualify' in text and '1 final at full' in text and ident not in text
    assert_untouched(wire, ledger)


@pytest.mark.parametrize('changes', [{'closed_for_rollover': True}, {'reconciliation_required': True},
                                     {'unreconciled_usage': {'reason': 'x'}}])
def test_a_frozen_ledger_is_refused(monkeypatch, changes):
    wire, sha, ledger, _ = setup(monkeypatch, ledger_changes=changes)
    with pytest.raises(RuntimeError, match='frozen'):
        run(wire, sha)
    assert_untouched(wire, ledger)


def test_a_ledger_under_another_policy_is_refused(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, ledger_changes={'automatic_policy_sha256': 'c' * 64})
    with pytest.raises(RuntimeError, match='another spend policy'):
        run(wire, sha)
    assert_untouched(wire, ledger)


def test_a_policy_that_does_not_match_its_digest_is_refused(monkeypatch):
    wire, sha, ledger, policy = setup(monkeypatch)
    wire.docs['policy_' + sha] = dict(policy, cash_ceiling_usd='99.00')
    with pytest.raises(RuntimeError, match='digest'):
        run(wire, sha)
    assert_untouched(wire, ledger)


@pytest.mark.parametrize('digest', [None, 'a' * 64])
def test_apply_needs_the_planned_digest_and_otherwise_writes_nothing(monkeypatch, digest):
    wire, sha, ledger, _ = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='plan digest'):
        run(wire, sha, apply=True, plan_digest=digest)
    assert_untouched(wire, ledger)


def test_a_ledger_that_moved_after_the_plan_needs_a_new_plan(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    plan = run(wire, sha)
    wire.docs[MONTH]['reservations']['another'] = submitted('0.01', 'resp-z')
    moved = copy.deepcopy(wire.docs[MONTH])
    with pytest.raises(RuntimeError, match='plan digest'):
        run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    assert_untouched(wire, moved)


def test_a_precondition_conflict_at_commit_writes_nothing(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    plan = run(wire, sha)

    def move(w):
        w.versions[MONTH] += 1
    wire.before_post = move
    with pytest.raises(RuntimeError, match='replan'):
        run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    assert wire.docs[MONTH] == ledger and not receipts(wire)


def test_a_ledger_that_moves_between_the_read_and_the_commit_writes_nothing(monkeypatch):
    # The commit must carry the revision the plan was computed from, not a fresh read taken just before it.
    wire, sha, _, _ = setup(monkeypatch)
    plan = run(wire, sha)
    first_read = wire.store.read
    moved = []

    def read(key):
        snapshot = first_read(key)
        if key == MONTH and not moved:
            moved.append(key)
            wire.docs[MONTH]['reservations']['done']['execution_owner'] = 'github-9-9'
            wire.versions[MONTH] += 1
        return snapshot
    monkeypatch.setattr(wire.store, 'read', read)
    with pytest.raises(RuntimeError, match='replan'):
        run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    after = wire.docs[MONTH]['reservations']
    assert after['done']['execution_owner'] == 'github-9-9' and not receipts(wire)
    assert after['stuck-one']['status'] == after['stuck-two']['status'] == 'reserved'


def test_the_plan_digest_binds_the_whole_ledger_not_only_the_booked_holds(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    plan = run(wire, sha)
    wire.docs[MONTH]['reservations']['done']['execution_owner'] = 'github-9-9'
    moved = copy.deepcopy(wire.docs[MONTH])
    with pytest.raises(RuntimeError, match='plan digest'):
        run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    assert_untouched(wire, moved)


def test_a_hold_submitted_exactly_a_day_ago_qualifies_and_a_second_less_refuses(monkeypatch):
    day = (NOW - timedelta(hours=24)).isoformat()
    wire, sha, _, _ = setup(monkeypatch, reservations={'edge': submitted('0.05', 'resp-e', at=day)})
    assert run(wire, sha)['booked_count'] == 1
    with pytest.raises(RuntimeError, match='younger than 24 hours'):
        run(wire, sha, now=NOW - timedelta(seconds=1))


def test_a_submitted_hold_marked_receipt_unavailable_is_booked_at_full(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, reservations={
        'marked': submitted('0.05', 'resp-m', receipt_unavailable=copy.deepcopy(RECEIPT_UNAVAILABLE))})
    plan = run(wire, sha)
    assert plan['booked_count'] == 1 and plan['booked_keys'] == [short('marked')]
    run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    record = wire.docs[MONTH]['reservations']['marked']
    assert record['status'] == 'settled' and record['actual_gross_usd'] == '0.05'
    assert record['receipt_unavailable'] == RECEIPT_UNAVAILABLE


def test_an_unsubmitted_hold_marked_receipt_unavailable_is_left_open_for_settle(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch, reservations={
        'marked': hold('gemini', OP, '0.03', receipt_unavailable=copy.deepcopy(RECEIPT_UNAVAILABLE)),
        'stuck': submitted('0.05', 'resp-s')})
    plan = run(wire, sha)
    assert plan['booked_keys'] == [short('stuck')] and plan['final_at_full_left_open'] == 1
    run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    assert wire.docs[MONTH]['reservations']['marked']['status'] == 'reserved'


def test_a_lost_commit_response_is_read_back(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    plan = run(wire, sha)
    wire.unknown_post = 1
    assert run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])['mode'] == 'applied'


def test_a_rerun_after_success_is_a_clean_no_op(monkeypatch, capsys):
    wire, sha, _, _ = setup(monkeypatch)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    plan = run(wire, sha)
    assert book.main(['--apply', '--plan-digest', plan['plan_sha256']], store=wire.store, now=NOW) == 0
    docs, posts = copy.deepcopy(wire.docs), len(wire.posts)
    capsys.readouterr()
    assert book.main(['--apply', '--plan-digest', plan['plan_sha256']], store=wire.store, now=NOW) == 0
    again = json.loads(capsys.readouterr().out)
    assert again['mode'] == 'already_booked' and again['booked_count'] == 2
    assert again['plan_sha256'] == plan['plan_sha256'] and again['blocking_holds_after'] == 0
    assert book.main([], store=wire.store, now=NOW) == 0
    assert json.loads(capsys.readouterr().out)['booked_count'] == 0
    assert wire.docs == docs and len(wire.posts) == posts


def test_a_receipt_whose_holds_no_longer_match_requires_reconciliation(monkeypatch):
    wire, sha, _, _ = setup(monkeypatch)
    plan = run(wire, sha)
    run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])
    wire.docs[MONTH]['reservations']['stuck-one']['actual_gross_usd'] = '0.01'
    with pytest.raises(RuntimeError, match='reconciliation'):
        run(wire, sha, apply=True, plan_digest=plan['plan_sha256'])


def test_nothing_to_book_refuses_an_apply(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, reservations={'done': settled()})
    assert run(wire, sha)['booked_count'] == 0
    with pytest.raises(RuntimeError, match='Nothing to book'):
        run(wire, sha, apply=True, plan_digest='a' * 64)
    assert_untouched(wire, ledger)


def test_main_refuses_inside_github_actions_and_writes_nothing(monkeypatch, capsys):
    wire, sha, ledger, _ = setup(monkeypatch)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    plan = run(wire, sha)
    assert book.main(['--apply', '--plan-digest', plan['plan_sha256']], store=wire.store, now=NOW) == 1
    assert 'GitHub Actions' in json.loads(capsys.readouterr().out)['error']
    assert_untouched(wire, ledger)


def test_main_prints_counts_and_hashes_never_an_id_or_request(monkeypatch, capsys):
    wire, sha, _, _ = setup(monkeypatch)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    assert book.main([], store=wire.store, now=NOW) == 0
    out = capsys.readouterr().out
    for private in ('stuck-one', 'stuck-two', 'resp-one', 'resp-two', 'f' * 64, 'a' * 16, 'AAAAAA'):
        assert private not in out
    wire.docs[MONTH]['reservations']['id-young'] = submitted('0.05', 'resp-young', at=RECENT)
    assert book.main([], store=wire.store, now=NOW) == 1
    out = capsys.readouterr().out
    assert 'id-young' not in out and 'resp-young' not in out and 'open hold' in json.loads(out)['error']


def test_a_usage_receipt_arriving_after_the_booking_freezes_for_reconciliation(monkeypatch):
    # Created after the fixture policy's approval, so admit_usage_receipt can bind a receipt to it.
    later = NOW + timedelta(days=2)
    wire, sha, _, policy = setup(monkeypatch, reservations={'stuck': submitted('0.05', 'resp-x', at=NOW.isoformat())})
    plan = run(wire, sha, now=later, month=MONTH)
    run(wire, sha, now=later, month=MONTH, apply=True, plan_digest=plan['plan_sha256'])
    receipt = {'schema_version': 1, 'accounting_policy': 'provider_usage_v1', 'reservation_id': 'stuck',
               'provider': 'gemini', 'operation': OP, 'credential_fingerprint': 'a' * 16,
               'provider_request_id': 'resp-x', 'request_sha256': 'f' * 64,
               'accounting_basis': 'conservative_response_usage', 'evidence_sha256': 'e' * 64,
               'observed_at': (later - timedelta(hours=1)).isoformat(), 'accounted_gross_usd': '0.01'}
    candidate = auto.admit_usage_receipt(wire.docs[MONTH], policy, receipt, expected_policy_sha=sha, now=later)
    record = candidate['reservations']['stuck']
    assert candidate['reconciliation_required'] is True and 'usage_receipt_conflict' in record['reconciliation_reasons']
    assert record['actual_gross_usd'] == '0.05'
