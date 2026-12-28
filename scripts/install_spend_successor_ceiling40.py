"""One-time install of the successor spend policy that raises cash_ceiling_usd from 30.00 to 40.00 (plan by default;
--apply, --readback).

By the owner's spending decision of 20 Dec. With bounded reload the ceiling equals the attested monthly auto-charge
limit, so the owner gives his observation of that limit: --observed-limit 40.00, --observed-at <UTC time he saw it,
like 2026-12-20T14:30:00Z> and --reference <his text>. The policy changes in the ceiling, approved_at (set to
--observed-at) and the attestation's limit, observed_at and reference; every other date, price, cap, limit and pin
stays byte-identical. The new digest depends on the three values. The install moves the month ledger's policy
pointer and its cash_ceiling_usd, and records a durable receipt, in ONE commit. The holds are not touched, but moving
approved_at forward has a cost: admit_usage_receipt validates the policy at a hold's created_at, so a usage receipt
(apify_hold_reconcile settles through it) is refused for any hold made before the new approval, and such a hold can
afterwards only stay booked at its full amount (settle_unanswered_holds), never be settled lower. So the install
stops while any open hold could still get a usage receipt: every open hold must be final at its full amount, by the
rule settle_unanswered_holds uses (no submission or provider record, at least 24 hours old, MIN_AGE there; 24 hours is
also the receipt freshness bound in admit_usage_receipt). --plan prints how many open holds there are and how many block.
A repeated or uncertain dispatch reconciles by reading back, never by replaying.

The release that runs this must already validate a 40.00 ceiling (automatic_spend.APPROVED_CASH_CEILING_USD).
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.install_spend_successor_2027 import _SHA, _commit, _open_count, _ready_ledger
from src.zeitgeist.automatic_spend import digest, money, validate_policy
from src.zeitgeist.automatic_spend_runtime import CEILING_SUCCESSOR_RECEIPT_ID, PrivateFirestoreStore
from src.zeitgeist.spend_guard import SpendBlocked
from scripts.settle_unanswered_holds import _reason as unfinished_reason
from src.zeitgeist.spend_successor import (
    CEILING_SUCCESSOR_FROM_USD, CEILING_SUCCESSOR_TO_USD, build_ceiling_successor, ceiling_ledger, field_diff)

# The installed policy: the one the workflows name today.
BASE_POLICY_SHA256 = '81d3e7f516cff858ce7f08f836f67e46d35aa12401c6c2cb513f26e11c737622'
CHANGE = f'cash_ceiling_usd {CEILING_SUCCESSOR_FROM_USD} to {CEILING_SUCCESSOR_TO_USD}'


def _blocking_holds(ledger, now):
    """Open holds that could still get a usage receipt: all but those already final at their full amount."""
    return sum(1 for record in (ledger.get('reservations') or {}).values()
               if record.get('status') != 'settled' and unfinished_reason(record, now) is not None)


def _report(mode, old_sha, new_sha, policy_diff, ledger_diff, ledger, reservations_unchanged, now):
    return {'mode': mode, 'old_policy_sha256': old_sha, 'new_policy_sha256': new_sha,
            'receipt_id': CEILING_SUCCESSOR_RECEIPT_ID, 'policy_diff': policy_diff, 'ledger_diff': ledger_diff,
            'open_reservation_count': _open_count(ledger), 'blocking_hold_count': _blocking_holds(ledger, now),
            'reservations_unchanged': reservations_unchanged}


def install(store, *, old_sha, observed_limit_usd, observed_at, reference, apply=False, expected_new_sha=None, now=None):
    now = now or datetime.now(timezone.utc)
    month = now.strftime('%Y-%m')
    old = store.read('policy_' + old_sha).to_dict()
    validate_policy(old, old_sha, now)
    new = build_ceiling_successor(old, observed_limit_usd=observed_limit_usd, observed_at=observed_at,
                                  reference=reference)
    new_sha = digest(new)
    validate_policy(new, new_sha, now)
    policy_diff = field_diff(old, new)

    receipt_snapshot = store.read(CEILING_SUCCESSOR_RECEIPT_ID)
    if receipt_snapshot.exists:
        receipt = receipt_snapshot.to_dict()
        if (receipt.get('schema_version') != 1 or receipt.get('old_policy_sha256') != old_sha
                or receipt.get('new_policy_sha256') != new_sha or receipt.get('month') != month
                or receipt.get('change') != CHANGE):
            raise RuntimeError('Install receipt identity mismatch')
        current = store.read(month).to_dict()
        if (store.read('policy_' + new_sha).to_dict() != new or current.get('automatic_policy_sha256') != new_sha
                or money(current.get('cash_ceiling_usd')) != money(new['cash_ceiling_usd'])):
            raise RuntimeError('Install receipt requires reconciliation')
        return _report('already_applied', old_sha, new_sha, policy_diff,
                       field_diff(ceiling_ledger(current, old, old_sha), current), current,
                       digest(current) == receipt.get('after_sha256'), now)

    ledger_snapshot, ledger = _ready_ledger(store, month, old_sha, old, now, 'install')
    if money(ledger.get('cash_ceiling_usd')) != money(old['cash_ceiling_usd']):
        raise RuntimeError('Ledger changed or frozen; install must be replanned')
    if store.read('policy_' + new_sha).exists:
        raise RuntimeError('Unexpected successor policy without an install receipt')
    after = ceiling_ledger(ledger, new, new_sha)
    unchanged = digest(after['reservations']) == digest(ledger['reservations'])
    ledger_diff = field_diff(ledger, after)
    if not apply:
        return _report('plan', old_sha, new_sha, policy_diff, ledger_diff, ledger, unchanged, now)
    if expected_new_sha != new_sha:
        raise RuntimeError('Apply requires the planned new policy digest')
    if _blocking_holds(ledger, now):
        raise RuntimeError('An open hold could still get a usage receipt; every open hold must be final at its full '
                           'amount before the install')
    receipt = {'schema_version': 1, 'old_policy_sha256': old_sha, 'new_policy_sha256': new_sha, 'month': month,
               'installed_at': now.isoformat(), 'before_sha256': digest(ledger), 'after_sha256': digest(after),
               'change': CHANGE}
    _commit(store, [('policy_' + new_sha, new, store.read('policy_' + new_sha)),
                    (month, after, ledger_snapshot),
                    (CEILING_SUCCESSOR_RECEIPT_ID, receipt, receipt_snapshot)], 'Install')
    final = store.read(month).to_dict()
    if (store.read(CEILING_SUCCESSOR_RECEIPT_ID).to_dict() != receipt or final != after
            or store.read('policy_' + new_sha).to_dict() != new):
        raise RuntimeError('Install outcome unresolved; read before any further action')
    return _report('applied', old_sha, new_sha, policy_diff, ledger_diff, final,
                   digest(final['reservations']) == digest(ledger['reservations']), now)


def readback(store, *, now=None):
    """Read-only: whether the receipt, the successor policy and the month ledger agree on the ceiling."""
    now = now or datetime.now(timezone.utc)
    snapshot = store.read(CEILING_SUCCESSOR_RECEIPT_ID)
    if not snapshot.exists:
        raise RuntimeError('No ceiling install receipt')
    receipt = snapshot.to_dict()
    new_sha = str(receipt.get('new_policy_sha256'))
    if not _SHA.fullmatch(new_sha):
        raise RuntimeError('Install receipt names no policy digest')
    policy_snapshot = store.read('policy_' + new_sha)
    policy = policy_snapshot.to_dict() if policy_snapshot.exists else None
    policy_ok = isinstance(policy, dict) and digest(policy) == new_sha
    validates = False
    if policy_ok:
        try:
            validate_policy(policy, new_sha, now)
            validates = True
        except SpendBlocked:
            pass
    ledger_snapshot = store.read(now.strftime('%Y-%m'))
    ledger = ledger_snapshot.to_dict() if ledger_snapshot.exists else {}
    pointer_ok = ledger.get('automatic_policy_sha256') == new_sha
    ceiling_ok = policy_ok and money(ledger.get('cash_ceiling_usd')) == money(policy['cash_ceiling_usd'])
    policy_ceiling = policy.get('cash_ceiling_usd') if policy_ok else None
    attested = policy['providers']['gemini']['bounded_auto_reload_attestation'].get(
        'monthly_auto_charge_limit_usd') if policy_ok else None
    return {'mode': 'readback', 'policy_sha256': new_sha, 'receipt_month': receipt.get('month'),
            'policy_document_matches': policy_ok, 'policy_validates': validates,
            'policy_ceiling_usd': policy_ceiling, 'attested_limit_usd': attested, 'ledger_pointer_matches': pointer_ok,
            'ledger_ceiling_matches': ceiling_ok,
            'active': (policy_ok and validates and policy_ceiling == CEILING_SUCCESSOR_TO_USD and pointer_ok
                       and ceiling_ok)}


def _installed_successor(store, env_sha):
    """True when the receipt shows the reviewed base already replaced by the policy the run now names."""
    snapshot = store.read(CEILING_SUCCESSOR_RECEIPT_ID)
    receipt = snapshot.to_dict() if snapshot.exists else {}
    return receipt.get('old_policy_sha256') == BASE_POLICY_SHA256 and receipt.get('new_policy_sha256') == env_sha


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true', help='read-only diff against the live policy (default)')
    mode.add_argument('--readback', action='store_true', help='read-only check that the successor is active')
    parser.add_argument('--apply', action='store_true', help='write the install')
    parser.add_argument('--expected-new-sha', help='the new_policy_sha256 the install plan printed')
    parser.add_argument('--observed-limit', help='the monthly auto-charge limit Google shows, 40.00')
    parser.add_argument('--observed-at', help='UTC time the owner saw it, like 2026-12-20T14:30:00Z')
    parser.add_argument('--reference', help="the owner's own reference text for what he saw")
    args = parser.parse_args(argv)
    try:
        if args.apply and (args.plan or args.readback):
            raise RuntimeError('--apply writes only the install')
        if args.readback:
            result = readback(PrivateFirestoreStore())
        else:
            env_sha = os.environ.get('SPEND_POLICY_SHA256') or ''
            if not _SHA.fullmatch(env_sha):
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            store = PrivateFirestoreStore()
            # Once applied, the run may name the successor; the install then only reads back its receipt.
            if env_sha != BASE_POLICY_SHA256 and not _installed_successor(store, env_sha):
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            if None in (args.observed_limit, args.observed_at, args.reference):
                raise RuntimeError('Needs --observed-limit, --observed-at and --reference')
            if args.apply and args.expected_new_sha is None:
                raise RuntimeError('Apply requires --expected-new-sha')
            result = install(store, old_sha=BASE_POLICY_SHA256, observed_limit_usd=args.observed_limit,
                             observed_at=args.observed_at, reference=args.reference, apply=args.apply,
                             expected_new_sha=args.expected_new_sha)
    except RuntimeError as exc:
        print(json.dumps({'error': str(exc)}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
