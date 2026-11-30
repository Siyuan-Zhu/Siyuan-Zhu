#!/usr/bin/env python3
"""Owner-run booking of spend holds that will never get a provider answer.

A call whose response never arrived leaves a reservation with no submitted_at and no provider record.
Such holds already count at their full maximum, so booking each as settled at that maximum never
under-counts and leaves the cash exposure unchanged; it only lets the ledger reach zero open holds.
A hold qualifies by rule: not settled, no submitted_at, provider_request_id, usage_receipt, billing
reference, observed amount or freeze marker, and created at least 24 hours ago. Any other open hold
makes the script refuse entirely. Plan by default; --apply with the planned digest makes one
conditional commit of the ledger and a durable receipt. A repeated or uncertain dispatch reconciles
from that receipt. One booking per month: a later run reports the receipt and exits non-zero while
any hold is still open.
"""
import argparse
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.state_store import _commit_documents, PublicationConflict, PublicationOutcomeUnknown
from src.zeitgeist import spend_successor
from src.zeitgeist.automatic_spend import _time, assert_credit_only_funding, cash_exposure, digest
from src.zeitgeist.automatic_spend_runtime import PrivateFirestoreStore
from src.zeitgeist.spend_guard import money

MIN_AGE = timedelta(hours=24)
REFERENCE_PREFIX = 'owner_booked_full_hold:'
BASIS = 'full_hold_no_provider_answer'
_LEDGER_FREEZE = ('closed_for_rollover', 'reconciliation_required', 'reconciliation_reasons', 'rollover_target_month',
                  'unreconciled_usage', 'usage_receipt_conflict')
_RECORD_FREEZE = ('reconciliation_required', 'reconciliation_reasons', 'unreconciled_usage',
                  'usage_receipt_conflict', 'reconciled_usage', 'overrun_tolerated')
# One fixed reason per refused hold, first match wins; only counts of these ever leave the script.
_REASONS = (
    ('submitted_at', 'submitted'), ('provider_request_id', 'has a provider request id'),
    ('usage_receipt', 'has a usage receipt'), ('billing_reference', 'has a billing reference'),
    ('actual_gross_usd', 'has an observed amount'), ('unreconciled_observed_gross_usd', 'has an observed amount'))


def receipt_id(month):
    return 'settle_unanswered_holds_' + month


def _reason(record, now):
    """Why an open hold cannot be booked, or None when it qualifies."""
    if not isinstance(record, dict):
        return 'unreadable'
    if record.get('status') != 'reserved':
        return 'not reserved'
    for key, reason in _REASONS:
        if record.get(key) is not None:
            return reason
    if any(key in record for key in _RECORD_FREEZE):
        return 'frozen or marked for reconciliation'
    try:
        money(record.get('max_gross_usd'))
    except RuntimeError:
        return 'unreadable'
    if not isinstance(record['max_gross_usd'], str):
        return 'unreadable'
    try:
        if now - _time(record.get('created_at')) >= MIN_AGE:
            return None
    except (RuntimeError, KeyError, TypeError, ValueError):
        pass
    return 'younger than 24 hours or unreadable creation time'


def _open(ledger):
    return {ident: record for ident, record in ledger.get('reservations', {}).items()
            if not isinstance(record, dict) or record.get('status') != 'settled'}


def _assert_no_open(ledger):
    if _open(ledger):
        raise RuntimeError('An open hold would remain')
    check = getattr(spend_successor, 'assert_no_open_reservation', None)
    if check is not None:
        check(ledger)


def _select(ledger, now):
    booked, refused = {}, {}
    for ident, record in _open(ledger).items():
        reason = _reason(record, now)
        if reason is None:
            booked[ident] = record
        else:
            refused[reason] = refused.get(reason, 0) + 1
    if refused:
        detail = ', '.join('%d %s' % (count, reason) for reason, count in sorted(refused.items()))
        raise RuntimeError('%d open hold(s) cannot be booked (%s); the ledger is not changed'
                           % (sum(refused.values()), detail))
    return booked


def _summaries(records):
    """Counts per provider and operation, and max totals per provider, from (provider, operation, max) rows."""
    counts, totals = {}, {}
    for provider, operation, maximum in records:
        by_operation = counts.setdefault(provider, {})
        by_operation[operation] = by_operation.get(operation, 0) + 1
        totals[provider] = totals.get(provider, money(0)) + money(maximum)
    return counts, {provider: str(total) for provider, total in sorted(totals.items())}


def _report(mode, month, records, before, after, open_after, plan_sha):
    counts, totals = _summaries(records)
    return {'mode': mode, 'month': month, 'booked_count': len(records),
            'booked_by_provider_operation': counts, 'booked_max_gross_usd_by_provider': totals,
            'cash_exposure_before_usd': before, 'cash_exposure_after_usd': after,
            'open_holds_after': open_after, 'receipt_id': receipt_id(month), 'plan_sha256': plan_sha}


def _already_booked(prior, month, ledger):
    """A durable receipt exists: every hold it names must still be booked as it recorded."""
    booked = prior.get('booked')
    if (prior.get('schema_version') != 1 or prior.get('month') != month or not isinstance(booked, dict)
            or not booked):
        raise RuntimeError('Booking receipt requires reconciliation')
    for ident, entry in booked.items():
        record = ledger.get('reservations', {}).get(ident, {})
        mark = record.get('owner_booked')
        if (record.get('status') != 'settled' or record.get('actual_gross_usd') != entry['max_gross_usd']
                or record.get('max_gross_usd') != entry['max_gross_usd']
                or record.get('billing_reference') != REFERENCE_PREFIX + receipt_id(month)
                or not isinstance(mark, dict) or mark.get('receipt_id') != receipt_id(month)):
            raise RuntimeError('Booking receipt requires reconciliation')
    records = [(e['provider'], e['operation'], e['max_gross_usd']) for e in booked.values()]
    return _report('already_booked', month, records, prior['cash_exposure_before_usd'],
                   prior['cash_exposure_after_usd'], len(_open(ledger)), prior['plan_sha256'])


def settle(store, policy_sha, *, month=None, apply=False, expected_plan_sha=None, now=None):
    now = now or datetime.now(timezone.utc)
    month = month or now.astimezone(timezone.utc).strftime('%Y-%m')
    if not re.fullmatch(r'\d{4}-\d{2}', month):
        raise RuntimeError('Month must be YYYY-MM')
    # By digest only, as the December installer reads the policy it replaces: a later spend release
    # may reject this policy's shape, and booking at the full hold can never raise what is counted.
    policy = store.read('policy_' + policy_sha).to_dict()
    if not policy or digest(policy) != policy_sha:
        raise RuntimeError('Installed policy does not match its digest')
    snapshot = store.read(month)
    if not snapshot.exists:
        raise RuntimeError('Ledger for the month not found')
    ledger = snapshot.to_dict()
    if ledger.get('automatic_policy_sha256') != policy_sha:
        raise RuntimeError('Ledger is under another spend policy')
    journal = store.client.collection('spend_control').document(receipt_id(month))
    prior = journal.get()
    if prior.exists:
        return _already_booked(prior.to_dict(), month, ledger)
    if any(ledger.get(key) for key in _LEDGER_FREEZE):
        raise RuntimeError('Ledger is frozen or awaiting reconciliation')
    chosen = _select(ledger, now)
    after = copy.deepcopy(ledger)
    for ident in chosen:
        record = after['reservations'][ident]
        record.update(status='settled', actual_gross_usd=record['max_gross_usd'],
                      billing_reference=REFERENCE_PREFIX + receipt_id(month),
                      owner_booked={'schema_version': 1, 'basis': BASIS, 'receipt_id': receipt_id(month),
                                    'booked_at': now.isoformat()})
    exposure_before, exposure_after = cash_exposure(ledger), cash_exposure(after)
    if exposure_after != exposure_before:
        raise RuntimeError('Booking would change the cash exposure')
    # The same funding and ceiling checks the engine makes before any new reservation.
    assert_credit_only_funding(after, now=now)
    if exposure_after > money(policy['cash_ceiling_usd']):
        raise RuntimeError('Cash exposure exceeds the ceiling; the ledger stays as it is')
    _assert_no_open(after)
    rows = [(r['provider'], r['operation'], r['max_gross_usd']) for r in chosen.values()]
    booked = {ident: {'provider': r['provider'], 'operation': r['operation'], 'max_gross_usd': r['max_gross_usd']}
              for ident, r in sorted(chosen.items())}
    plan_sha = digest({'before_sha256': digest(ledger), 'month': month, 'receipt_id': receipt_id(month),
                       'booked': booked})
    report = _report('plan', month, rows, str(exposure_before), str(exposure_after), 0, plan_sha)
    if not apply:
        return report
    if not chosen:
        raise RuntimeError('Nothing to book')
    if expected_plan_sha != plan_sha:
        raise RuntimeError('Apply requires the planned plan digest')
    document = {'schema_version': 1, 'month': month, 'policy_sha256': policy_sha, 'booked_at': now.isoformat(),
                'booked': booked, 'cash_exposure_before_usd': str(exposure_before),
                'cash_exposure_after_usd': str(exposure_after), 'plan_sha256': plan_sha,
                'before_sha256': digest(ledger), 'after_sha256': digest(after)}
    try:
        _commit_documents(store.client, [('spend_control', month, after, snapshot),
                                         ('spend_control', receipt_id(month), document, prior)])
    except PublicationOutcomeUnknown:
        pass
    except PublicationConflict:
        raise RuntimeError('Booking rejected by a precondition; replan') from None
    if journal.get().to_dict() != document or store.read(month).to_dict() != after:
        raise RuntimeError('Booking outcome unresolved; read before any further action')
    return dict(report, mode='applied')


def main(argv=None, *, store=None, now=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--month')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-plan-sha')
    args = parser.parse_args(argv)
    try:
        result = settle(store or PrivateFirestoreStore(), os.environ.get('SPEND_POLICY_SHA256', ''),
                        month=args.month, apply=args.apply, expected_plan_sha=args.expected_plan_sha, now=now)
    except RuntimeError as exc:
        # Fixed source-defined refusal texts, with counts only.
        print(json.dumps({'error': str(exc)}, sort_keys=True))
        return 1
    except Exception as exc:
        # Any other failure prints only its type: its message may carry input or private detail.
        print(json.dumps({'error': type(exc).__name__}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True))
    # One booking per month: holds opened after it stay open, and the exit code says so.
    return 1 if result.get('open_holds_after') else 0


if __name__ == '__main__':
    sys.exit(main())
