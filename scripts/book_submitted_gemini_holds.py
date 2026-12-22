#!/usr/bin/env python3
"""Owner-run booking of submitted Gemini holds that never got a usage receipt, at their full held amount.

A Gemini call that was submitted but whose usage receipt never reached the ledger leaves a reservation counted at its
full maximum. Booking it as settled at that maximum never under-counts and leaves the cash exposure unchanged; it only
lets the ledger reach zero holds that could still get a receipt. A hold qualifies by rule: Gemini, reserved, submitted,
no usage receipt, billing reference, observed amount or freeze marker, and created and submitted at least 24 hours ago.
Holds already final at their full amount (settle_unanswered_holds' rule) stay open and are left to that script; any
other open hold makes this script refuse entirely. Plan by default; --apply with the planned digest makes one
conditional commit of the ledger and a durable receipt named by that digest. A repeated or uncertain dispatch
reconciles from that receipt. Owner-run only: it refuses inside GitHub Actions.
"""
import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.settle_unanswered_holds import _LEDGER_FREEZE, MIN_AGE, REFERENCE_PREFIX, _open, _summaries
from scripts.settle_unanswered_holds import _reason as final_at_full_reason
from src.state_store import PublicationConflict, PublicationOutcomeUnknown
from src.zeitgeist.automatic_spend import _time, assert_credit_only_funding, cash_exposure, digest
from src.zeitgeist.automatic_spend_runtime import PrivateFirestoreStore
from src.zeitgeist.spend_guard import money

BASIS = 'full_hold_submitted_no_usage_receipt'
# The fields that mark a submission; settle's rule refuses them, this script requires one.
_SUBMISSION = ('submitted_at', 'provider_request_id')


def receipt_id(month, plan_sha):
    return 'book_submitted_gemini_holds_%s_%s' % (month, plan_sha[:16])


def _reason(record, now):
    """Why an open hold cannot be booked here, or None when it qualifies.

    Apart from its submission, a qualifying hold must pass settle_unanswered_holds' own rule; then it must be a Gemini
    hold submitted at least 24 hours ago. An unsubmitted hold that passes is final at full: settle's to book, not ours.
    """
    if not isinstance(record, dict):
        return 'unreadable'
    reason = final_at_full_reason({k: v for k, v in record.items() if k not in _SUBMISSION}, now)
    if reason is not None:
        return reason
    if record.get('submitted_at') is None:
        return 'not submitted'
    if record.get('provider') != 'gemini':
        return 'not a Gemini hold'
    try:
        submitted = _time(record['submitted_at'])
    except (RuntimeError, TypeError, ValueError):
        return 'unreadable time'
    return None if now - submitted >= MIN_AGE else 'younger than 24 hours'


def _blocking(ledger, now):
    """Open holds that could still get a usage receipt: all but those final at their full amount (PR 217's rule)."""
    return sum(1 for record in _open(ledger).values() if final_at_full_reason(record, now) is not None)


def _select(ledger, now):
    booked, tolerated, refused = {}, 0, {}
    for ident, record in _open(ledger).items():
        reason = _reason(record, now)
        if reason is None:
            booked[ident] = record
        elif final_at_full_reason(record, now) is None:
            tolerated += 1
        else:
            refused[reason] = refused.get(reason, 0) + 1
    if refused:
        detail = ', '.join('%d %s' % (count, reason) for reason, count in sorted(refused.items()))
        raise RuntimeError('%d open hold(s) cannot be booked (%s); %d qualify, %d final at full; the ledger is not changed'
                           % (sum(refused.values()), detail, len(booked), tolerated))
    return booked, tolerated


def _short(ident):
    return hashlib.sha256(ident.encode()).hexdigest()[:12]


def _report(mode, month, booked, tolerated, before, after, blocking_after, plan_sha):
    counts, totals = _summaries((e['provider'], e['operation'], e['max_gross_usd']) for e in booked.values())
    return {'mode': mode, 'month': month, 'booked_count': len(booked), 'booked_by_provider_operation': counts,
            'booked_max_gross_usd_by_provider': totals, 'booked_keys': sorted(_short(i) for i in booked),
            'final_at_full_left_open': tolerated, 'cash_exposure_before_usd': before,
            'cash_exposure_after_usd': after, 'blocking_holds_after': blocking_after,
            'receipt_id': receipt_id(month, plan_sha), 'plan_sha256': plan_sha}


def _already_booked(prior, month, plan_sha, ledger, now):
    """A durable receipt exists: every hold it names must still be booked as it recorded."""
    rid, booked = receipt_id(month, plan_sha), prior.get('booked')
    if (prior.get('schema_version') != 1 or prior.get('month') != month or prior.get('plan_sha256') != plan_sha
            or not isinstance(booked, dict) or not booked):
        raise RuntimeError('Booking receipt requires reconciliation')
    for ident, entry in booked.items():
        record = ledger.get('reservations', {}).get(ident, {})
        mark = record.get('owner_booked')
        if (record.get('status') != 'settled' or record.get('actual_gross_usd') != entry['max_gross_usd']
                or record.get('max_gross_usd') != entry['max_gross_usd']
                or record.get('billing_reference') != REFERENCE_PREFIX + rid
                or not isinstance(mark, dict) or mark.get('receipt_id') != rid):
            raise RuntimeError('Booking receipt requires reconciliation')
    tolerated = sum(1 for record in _open(ledger).values() if final_at_full_reason(record, now) is None)
    return _report('already_booked', month, booked, tolerated, prior['cash_exposure_before_usd'],
                   prior['cash_exposure_after_usd'], _blocking(ledger, now), plan_sha)


def book(store, policy_sha, *, month=None, apply=False, plan_digest=None, now=None):
    now = now or datetime.now(timezone.utc)
    month = month or now.astimezone(timezone.utc).strftime('%Y-%m')
    if not re.fullmatch(r'\d{4}-\d{2}', month):
        raise RuntimeError('Month must be YYYY-MM')
    # By digest only, as settle_unanswered_holds reads it: booking at the full hold can never raise what is counted.
    policy = store.read('policy_' + policy_sha).to_dict()
    if not policy or digest(policy) != policy_sha:
        raise RuntimeError('Installed policy does not match its digest')
    snapshot = store.read(month)
    if not snapshot.exists:
        raise RuntimeError('Ledger for the month not found')
    ledger = snapshot.to_dict()
    if ledger.get('automatic_policy_sha256') != policy_sha:
        raise RuntimeError('Ledger is under another spend policy')
    if apply:
        if not isinstance(plan_digest, str) or not re.fullmatch('[a-f0-9]{64}', plan_digest):
            raise RuntimeError('Apply requires the planned plan digest')
        journal = store.client.collection('spend_control').document(receipt_id(month, plan_digest))
        prior = journal.get()
        if prior.exists:
            return _already_booked(prior.to_dict(), month, plan_digest, ledger, now)
    if any(ledger.get(key) for key in _LEDGER_FREEZE):
        raise RuntimeError('Ledger is frozen or awaiting reconciliation')
    chosen, tolerated = _select(ledger, now)
    booked = {ident: {'provider': r['provider'], 'operation': r['operation'], 'max_gross_usd': r['max_gross_usd']}
              for ident, r in sorted(chosen.items())}
    plan_sha = digest({'tool': 'book_submitted_gemini_holds', 'before_sha256': digest(ledger), 'month': month,
                       'policy_sha256': policy_sha, 'booked': booked})
    rid = receipt_id(month, plan_sha)
    after = copy.deepcopy(ledger)
    for ident in chosen:
        record = after['reservations'][ident]
        record.update(status='settled', actual_gross_usd=record['max_gross_usd'],
                      billing_reference=REFERENCE_PREFIX + rid,
                      owner_booked={'schema_version': 1, 'basis': BASIS, 'receipt_id': rid,
                                    'booked_at': now.isoformat()})
    exposure_before, exposure_after = cash_exposure(ledger), cash_exposure(after)
    if exposure_after != exposure_before:
        raise RuntimeError('Booking would change the cash exposure')
    # The same funding and ceiling checks the engine makes before any new reservation.
    assert_credit_only_funding(after, now=now)
    if exposure_after > money(policy['cash_ceiling_usd']):
        raise RuntimeError('Cash exposure exceeds the ceiling; the ledger stays as it is')
    if _blocking(after, now):
        raise RuntimeError('A hold that could still get a usage receipt would remain')
    report = _report('plan', month, booked, tolerated, str(exposure_before), str(exposure_after), 0, plan_sha)
    if not apply:
        return report
    if not chosen:
        raise RuntimeError('Nothing to book')
    if plan_digest != plan_sha:
        raise RuntimeError('Apply requires the planned plan digest')
    document = {'schema_version': 1, 'month': month, 'policy_sha256': policy_sha, 'booked_at': now.isoformat(),
                'booked': booked, 'cash_exposure_before_usd': str(exposure_before),
                'cash_exposure_after_usd': str(exposure_after), 'plan_sha256': plan_sha,
                'before_sha256': digest(ledger), 'after_sha256': digest(after)}
    try:
        store.commit([(month, after, snapshot), (rid, document, prior)])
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
    parser.add_argument('--plan-digest')
    args = parser.parse_args(argv)
    try:
        if os.environ.get('GITHUB_ACTIONS'):
            raise RuntimeError('Owner-run only: refused inside GitHub Actions')
        result = book(store or PrivateFirestoreStore(), os.environ.get('SPEND_POLICY_SHA256', ''),
                      month=args.month, apply=args.apply, plan_digest=args.plan_digest, now=now)
    except RuntimeError as exc:
        # Fixed source-defined refusal texts, with counts only.
        print(json.dumps({'error': str(exc)}, sort_keys=True))
        return 1
    except Exception as exc:
        # Any other failure prints only its type: its message may carry input or private detail.
        print(json.dumps({'error': type(exc).__name__}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 1 if result['blocking_holds_after'] else 0


if __name__ == '__main__':
    sys.exit(main())
