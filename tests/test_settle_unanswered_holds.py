"""Owner-run booking of holds that never got a provider answer, at their full held amount.

Synthetic ledgers only: no real identifier, amount or reservation appears here.
"""
import copy
from datetime import datetime, timedelta, timezone
import json

import pytest

from scripts import settle_unanswered_holds as settle
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist.spend_guard import money
from tests.test_automatic_spend import NOW, fixtures, refresh, with_approved_reload
from tests.test_automatic_spend_runtime import PrivateWire

MONTH = '2026-10'
RECEIPT = settle.receipt_id(MONTH)
REPORT_KEYS = {'mode', 'month', 'booked_count', 'booked_by_provider_operation', 'booked_max_gross_usd_by_provider',
               'cash_exposure_before_usd', 'cash_exposure_after_usd', 'open_holds_after', 'receipt_id',
               'plan_sha256'}
LONG_AGO = (NOW - timedelta(days=3)).isoformat()


def hold(provider, operation, maximum, created_at=LONG_AGO, **extra):
    record = {'provider': provider, 'operation': operation, 'max_gross_usd': maximum, 'status': 'reserved',
              'created_at': created_at, 'request_sha256': 'f' * 64, 'execution_owner': 'github-1-1',
              'credential_fingerprint': 'a' * 16, 'allowance_period_id': None}
    record.update(extra)
    return record


def settled():
    return {'provider': 'gemini', 'operation': 'generate_content:gemini-2.5-flash', 'max_gross_usd': '0.05',
            'status': 'settled', 'created_at': LONG_AGO, 'actual_gross_usd': '0.01',
            'billing_reference': 'provider_usage_v1:' + 'b' * 64}


def setup(monkeypatch, reservations=None, ledger_changes=None):
    ledger, policy, _ = fixtures()
    policy = with_approved_reload(policy)
    sha = auto.digest(policy)
    ledger.update(cash_ceiling_usd=policy['cash_ceiling_usd'], credit_only_providers=['apify', 'bfl'], automatic_policy_sha256=sha)
    ledger['reservations'] = reservations if reservations is not None else {
        'native': hold('gemini', 'generate_content:gemini-2.5-flash', '0.054777'),
        'carried': hold('bfl', 'image', '0.12', origin_month='2026-09', carried_from_month='2026-09'),
        'photo': hold('apify', 'batch', '0.17'),
        'done': settled()}
    ledger.update(ledger_changes or {})
    wire = PrivateWire(monkeypatch, {MONTH: ledger, 'policy_' + sha: policy})
    return wire, sha, copy.deepcopy(ledger), policy


def run(wire, sha, **kw):
    return settle.settle(wire.store, sha, now=kw.pop('now', NOW), **kw)


def assert_untouched(wire, ledger):
    assert not wire.posts and wire.docs[MONTH] == ledger and RECEIPT not in wire.docs


def test_plan_books_every_hold_at_its_max_and_writes_nothing(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    report = run(wire, sha)
    assert set(report) == REPORT_KEYS
    assert report['mode'] == 'plan' and report['month'] == MONTH and report['booked_count'] == 3
    assert report['booked_by_provider_operation'] == {
        'gemini': {'generate_content:gemini-2.5-flash': 1}, 'bfl': {'image': 1}, 'apify': {'batch': 1}}
    assert report['booked_max_gross_usd_by_provider'] == {'gemini': '0.054777', 'bfl': '0.12', 'apify': '0.17'}
    assert report['open_holds_after'] == 0 and len(report['plan_sha256']) == 64
    assert_untouched(wire, ledger)


def test_cash_exposure_is_unchanged(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    report = run(wire, sha)
    assert report['cash_exposure_before_usd'] == report['cash_exposure_after_usd']
    assert report['cash_exposure_before_usd'] == str(auto.cash_exposure(ledger))
    applied = run(wire, sha, apply=True, expected_plan_sha=report['plan_sha256'])
    assert auto.cash_exposure(wire.docs[MONTH]) == auto.cash_exposure(ledger)
    assert applied['cash_exposure_after_usd'] == report['cash_exposure_before_usd']


@pytest.mark.parametrize('unknown', [False, True])
def test_apply_books_native_and_carried_holds_and_a_repeat_reconciles(monkeypatch, unknown):
    wire, sha, ledger, _ = setup(monkeypatch)
    plan = run(wire, sha)
    wire.unknown_post = 1 if unknown else None
    report = run(wire, sha, apply=True, expected_plan_sha=plan['plan_sha256'])
    assert report == dict(plan, mode='applied')
    assert len(wire.posts) == 1 and len(wire.posts[0]['writes']) == 2
    after = wire.docs[MONTH]
    reference = 'owner_booked_full_hold:' + RECEIPT
    for ident in ('native', 'carried', 'photo'):
        record, before = after['reservations'][ident], ledger['reservations'][ident]
        assert record['status'] == 'settled' and record['actual_gross_usd'] == before['max_gross_usd']
        assert record['billing_reference'] == reference
        assert record['owner_booked'] == {'schema_version': 1, 'basis': 'full_hold_no_provider_answer',
                                          'receipt_id': RECEIPT, 'booked_at': NOW.isoformat()}
        assert auto._known(record)
        kept = {k: v for k, v in record.items() if k not in ('status', 'actual_gross_usd', 'billing_reference',
                                                              'owner_booked')}
        assert kept == {k: v for k, v in before.items() if k != 'status'}
    assert after['reservations']['carried']['origin_month'] == '2026-09'
    assert after['reservations']['done'] == ledger['reservations']['done']
    assert ({k: v for k, v in after.items() if k != 'reservations'}
            == {k: v for k, v in ledger.items() if k != 'reservations'})
    journal = wire.docs[RECEIPT]
    assert journal['plan_sha256'] == plan['plan_sha256'] and journal['month'] == MONTH
    assert journal['before_sha256'] == auto.digest(ledger) and journal['after_sha256'] == auto.digest(after)
    docs = copy.deepcopy(wire.docs)
    again = run(wire, sha, apply=True, expected_plan_sha=plan['plan_sha256'])
    assert again['mode'] == 'already_booked' and again['booked_count'] == 3
    assert again['plan_sha256'] == plan['plan_sha256'] and len(wire.posts) == 1 and wire.docs == docs
    assert run(wire, sha)['mode'] == 'already_booked'


@pytest.mark.parametrize('expected', [None, 'a' * 64])
def test_apply_needs_the_matching_plan_digest(monkeypatch, expected):
    wire, sha, ledger, _ = setup(monkeypatch)
    with pytest.raises(RuntimeError, match='plan digest'):
        run(wire, sha, apply=True, expected_plan_sha=expected)
    assert_untouched(wire, ledger)


def test_a_ledger_that_moved_after_the_plan_needs_a_new_plan(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    plan = run(wire, sha)
    wire.docs[MONTH]['reservations']['late'] = hold('gemini', 'generate_content:gemini-2.5-flash', '0.01')
    with pytest.raises(RuntimeError):
        run(wire, sha, apply=True, expected_plan_sha=plan['plan_sha256'])
    assert not wire.posts and RECEIPT not in wire.docs


def test_a_precondition_conflict_is_a_replan(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    plan = run(wire, sha)

    def move(w):
        w.versions[MONTH] += 1
    wire.before_post = move
    with pytest.raises(RuntimeError, match='replan'):
        run(wire, sha, apply=True, expected_plan_sha=plan['plan_sha256'])
    assert wire.docs[MONTH] == ledger and RECEIPT not in wire.docs


@pytest.mark.parametrize('extra, why', [
    ({'submitted_at': LONG_AGO}, 'submitted'),
    ({'provider_request_id': 'r'}, 'provider request'),
    ({'usage_receipt': {}}, 'usage receipt'),
    ({'billing_reference': 'x'}, 'billing'),
    ({'reconciliation_required': True}, 'frozen'),
    ({'unreconciled_usage': {'reason': 'x'}}, 'frozen'),
    ({'actual_gross_usd': '0.01'}, 'observed amount'),
    ({'created_at': (NOW - timedelta(hours=23)).isoformat()}, 'younger'),
    ({'created_at': 'not a time'}, 'younger'),
])
def test_one_open_hold_that_does_not_qualify_refuses_the_whole_ledger(monkeypatch, extra, why):
    wire, sha, ledger, _ = setup(monkeypatch)
    wire.docs[MONTH]['reservations']['odd'] = hold('gemini', 'generate_content:gemini-2.5-flash', '0.01', **extra)
    ledger = copy.deepcopy(wire.docs[MONTH])
    with pytest.raises(RuntimeError, match='1 open hold') as raised:
        run(wire, sha, apply=True, expected_plan_sha='a' * 64)
    assert why in str(raised.value) and 'odd' not in str(raised.value)
    assert_untouched(wire, ledger)


def test_a_hold_exactly_a_day_old_qualifies(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, reservations={
        'edge': hold('gemini', 'generate_content:gemini-2.5-flash', '0.01', created_at=(NOW - timedelta(hours=24)).isoformat())})
    assert run(wire, sha)['booked_count'] == 1


@pytest.mark.parametrize('changes', [{'closed_for_rollover': True}, {'reconciliation_required': True},
                                     {'rollover_target_month': '2026-11'}, {'unreconciled_usage': {'reason': 'x'}}])
def test_a_frozen_ledger_is_refused(monkeypatch, changes):
    wire, sha, ledger, _ = setup(monkeypatch, ledger_changes=changes)
    with pytest.raises(RuntimeError, match='frozen'):
        run(wire, sha)
    assert_untouched(wire, ledger)


def test_a_ledger_under_another_policy_is_refused(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, ledger_changes={'automatic_policy_sha256': 'c' * 64})
    with pytest.raises(RuntimeError, match='another spend policy'):
        run(wire, sha)


def test_a_ledger_with_no_open_hold_has_nothing_to_book(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, reservations={'done': settled()})
    assert run(wire, sha)['booked_count'] == 0
    with pytest.raises(RuntimeError, match='Nothing to book'):
        run(wire, sha, apply=True, expected_plan_sha='a' * 64)
    assert_untouched(wire, ledger)


def test_the_month_defaults_to_the_current_utc_month_and_can_be_named(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch)
    assert run(wire, sha)['month'] == MONTH
    assert run(wire, sha, month=MONTH)['month'] == MONTH
    with pytest.raises(RuntimeError, match='Month'):
        run(wire, sha, month='October')


def test_booking_a_credit_only_hold_changes_what_the_handoff_takes_into_the_baseline(monkeypatch):
    wire, sha, ledger, policy = setup(monkeypatch)
    handoff_now = datetime(2026, 11, 1, 0, 1, tzinfo=timezone.utc)
    obs = fixtures(handoff_now)[2]
    identity = dict(auto.TARGET, document_id=MONTH, update_time=handoff_now.isoformat())
    carried = auto.prepare_month_handoff(copy.deepcopy(ledger), policy, obs, expected_policy_sha=sha,
                                         source_identity=identity, now=handoff_now)['destination_after']
    assert set(carried['reservations']) == {'native', 'carried', 'photo'}
    run(wire, sha, apply=True, expected_plan_sha=run(wire, sha)['plan_sha256'])
    booked = wire.docs[MONTH]
    plan = auto.prepare_month_handoff(booked, policy, obs, expected_policy_sha=sha,
                                      source_identity=identity, now=handoff_now)
    destination = plan['destination_after']
    assert destination['reservations'] == {}
    for provider, spent in (('bfl', '0.12'), ('apify', '0.17')):
        assert (money(destination['providers'][provider]['credit_baseline_usd'])
                == money(carried['providers'][provider]['credit_baseline_usd']) - money(spent))
    # The handoff resets the prior month's cash, so a settled cash hold no longer rides into the new month.
    assert auto.cash_exposure(carried) == money('0.054777') and auto.cash_exposure(destination) == money(0)


def test_main_prints_json_and_a_refusal_prints_a_fixed_text_only(monkeypatch, capsys):
    wire, sha, ledger, _ = setup(monkeypatch)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    assert settle.main([], store=wire.store, now=NOW) == 0
    assert json.loads(capsys.readouterr().out)['mode'] == 'plan'
    wire.docs[MONTH]['reservations']['odd'] = hold('gemini', 'x', '0.01', submitted_at=LONG_AGO)
    assert settle.main([], store=wire.store, now=NOW) == 1
    out = capsys.readouterr().out
    assert 'odd' not in out and 'open hold' in json.loads(out)['error']


def test_the_policy_is_checked_by_digest_so_a_later_release_can_still_book(monkeypatch):
    # The next spend release rejects today's installed policy shape; the booking must still run.
    wire, sha, _, _ = setup(monkeypatch)
    def rejects(*args, **kwargs):
        raise RuntimeError('rejected by a later release')
    monkeypatch.setattr(auto, 'validate_policy', rejects)
    monkeypatch.setattr(settle, 'validate_policy', rejects, raising=False)
    assert run(wire, sha)['booked_count'] == 3


def test_a_policy_that_does_not_match_its_digest_is_refused(monkeypatch):
    wire, sha, ledger, policy = setup(monkeypatch)
    wire.docs['policy_' + sha] = dict(policy, cash_ceiling_usd='99.00')
    with pytest.raises(RuntimeError, match='digest'):
        run(wire, sha)
    assert_untouched(wire, ledger)


def test_a_hold_in_any_state_but_reserved_is_refused(monkeypatch):
    wire, sha, ledger, _ = setup(monkeypatch, {
        'odd': hold('gemini', 'generate_content:gemini-2.5-flash', '0.05', status='released')})
    with pytest.raises(RuntimeError, match='not reserved'):
        run(wire, sha)
    assert_untouched(wire, ledger)


def test_main_exits_non_zero_when_a_hold_opened_after_the_booking(monkeypatch, capsys):
    wire, sha, _, _ = setup(monkeypatch)
    plan = run(wire, sha)
    run(wire, sha, apply=True, expected_plan_sha=plan['plan_sha256'])
    wire.docs[MONTH]['reservations']['later'] = hold('gemini', 'generate_content:gemini-2.5-flash', '0.05')
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    capsys.readouterr()
    assert settle.main([], store=wire.store, now=NOW) == 1
    out = json.loads(capsys.readouterr().out)
    assert out['mode'] == 'already_booked' and out['open_holds_after'] == 1
