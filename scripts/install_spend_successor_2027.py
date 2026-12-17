#!/usr/bin/env python3
"""One-time install of the 2027 successor spend policy (plan by default; --apply, --readback, --rollback).

Moves exactly six validity dates of the installed last-good successor (0aaa97f5) to 2027-12-31T23:59:59Z:
valid_until, the Apify, BFL and Gemini price_valid_until, and the Hydrogen and Neon pricing_valid_until. Every
price, cap, ceiling, pin and reservation stays byte-identical. The install moves the month ledger's policy pointer
and its Gemini limits, and records a durable receipt, in ONE conditional commit; --rollback moves them back to
0aaa97f5 the same way. A repeated or uncertain dispatch reconciles by reading back, never by replaying.

Apply it before 2026-12-31T23:50:00Z. After that the installed policy no longer validates, so this script cannot
replace it and every paid call is refused.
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
from src.state_store import PublicationConflict, PublicationOutcomeUnknown
from src.zeitgeist.automatic_spend import _time, digest, validate_policy
from src.zeitgeist.automatic_spend_runtime import (
    SUCCESSOR_2027_RECEIPT_ID, SUCCESSOR_2027_ROLLBACK_RECEIPT_ID, PrivateFirestoreStore)
from src.zeitgeist.provider_lifecycle import APIFY_START_REQUEST_SECONDS
from src.zeitgeist.spend_guard import GEMINI_4, HYDROGEN_OPERATION, NEON_OPERATION, SpendBlocked
from src.zeitgeist.spend_successor import (
    assert_no_hold_in_flight, field_diff, rollback_ledger, successor_ledger)

# The last-good Apify build successor installed on 10 Dec, which the workflows pin.
BASE_POLICY_SHA256 = '0aaa97f56949a8e5ce5908e4a8cee7e4884cea7ff02486c20c7f9bda3eafcb9a'
VALID_UNTIL_2027 = '2027-12-31T23:59:59Z'
MOVED_DATES = (
    ('valid_until',),
    ('providers', 'apify', 'price_valid_until'),
    ('providers', 'bfl', 'price_valid_until'),
    ('providers', 'gemini', 'price_valid_until'),
    ('providers', 'gemini', 'account', 'request_limits', HYDROGEN_OPERATION, 'pricing_valid_until'),
    ('providers', 'gemini', 'account', 'request_limits', NEON_OPERATION, 'pricing_valid_until'),
)
CHANGE = 'valid_until, Apify/BFL/Gemini price_valid_until and Hydrogen/Neon pricing_valid_until to ' + VALID_UNTIL_2027
_SHA = re.compile(r'[a-f0-9]{64}')


def _parent(policy, path):
    node = policy
    for key in path[:-1]:
        node = node.get(key) if isinstance(node, dict) else None
    if not isinstance(node, dict) or path[-1] not in node:
        raise RuntimeError('Installed policy has no ' + '.'.join(path))
    return node


def build_2027_successor(installed):
    """The installed policy with the six validity dates at the end of 2027; nothing else."""
    successor = copy.deepcopy(installed)
    for path in MOVED_DATES:
        _parent(successor, path)[path[-1]] = VALID_UNTIL_2027
    if successor == installed:
        raise RuntimeError('Installed policy already runs through 2027')
    return successor


def _through_2027(policy):
    try:
        return all(_parent(policy, path)[path[-1]] == VALID_UNTIL_2027 for path in MOVED_DATES)
    except RuntimeError:
        return False


def guard_refuses_2027():
    """The Gemini 4 models whose pricing this release's spend guard admits only until before the new dates.

    The guard reads pricing_valid_until from the ledger and refuses a call past its announced bound, so installing
    before the guard admits 2027 would stop every call to these models at once.
    """
    return sorted(terms.name for terms in GEMINI_4.values()
                  if _time(terms.pricing_announced_until) < _time(VALID_UNTIL_2027))


def _request_window_seconds(policy):
    """The longest any provider request can stay in flight, including the Apify start POST."""
    longest = max(int(pinned['account']['max_request_duration_seconds'])
                  for pinned in policy['providers'].values())
    return longest + int(APIFY_START_REQUEST_SECONDS)


def _ready_ledger(store, month, policy_sha, policy, now, what):
    """The month ledger on policy_sha, unfrozen, with no hold in flight and no month boundary inside a request."""
    snapshot = store.read(month)
    if not snapshot.exists:
        raise RuntimeError(f'No ledger for this month; {what} after the month handoff')
    ledger = snapshot.to_dict()
    if (ledger.get('automatic_policy_sha256') != policy_sha or ledger.get('reconciliation_required')
            or ledger.get('closed_for_rollover') or ledger.get('month') != month):
        raise RuntimeError(f'Ledger changed or frozen; {what} must be replanned')
    window = _request_window_seconds(policy)
    if (now + timedelta(seconds=window)).strftime('%Y-%m') != month:
        raise RuntimeError(f'Too close to the month boundary to {what}; this script cannot {what} after it')
    assert_no_hold_in_flight(ledger, now=now, duration_seconds=window)
    return snapshot, ledger


def _open_count(ledger):
    return sum(1 for record in (ledger.get('reservations') or {}).values()
               if record.get('status') != 'settled')


def _commit(store, writes, what):
    try:
        store.commit(writes)
    except PublicationOutcomeUnknown:
        pass
    except PublicationConflict:
        raise RuntimeError(f'{what} rejected by a precondition; replan') from None


def _report(mode, old_sha, new_sha, policy_diff, ledger_diff, ledger, reservations_unchanged):
    return {'mode': mode, 'old_policy_sha256': old_sha, 'new_policy_sha256': new_sha,
            'receipt_id': SUCCESSOR_2027_RECEIPT_ID, 'policy_diff': policy_diff, 'ledger_diff': ledger_diff,
            'open_reservation_count': _open_count(ledger), 'reservations_unchanged': reservations_unchanged,
            'guard_refuses_2027': guard_refuses_2027()}


def install(store, *, old_sha, apply=False, expected_new_sha=None, now=None):
    now = now or datetime.now(timezone.utc)
    month = now.strftime('%Y-%m')
    old = store.read('policy_' + old_sha).to_dict()
    validate_policy(old, old_sha, now)
    new = build_2027_successor(old)
    new_sha = digest(new)
    validate_policy(new, new_sha, now)
    policy_diff = field_diff(old, new)

    receipt_snapshot = store.read(SUCCESSOR_2027_RECEIPT_ID)
    if receipt_snapshot.exists:
        receipt = receipt_snapshot.to_dict()
        if (receipt.get('schema_version') != 1 or receipt.get('old_policy_sha256') != old_sha
                or receipt.get('new_policy_sha256') != new_sha or receipt.get('month') != month
                or receipt.get('change') != CHANGE):
            raise RuntimeError('Install receipt identity mismatch')
        current = store.read(month).to_dict()
        if store.read('policy_' + new_sha).to_dict() != new or current.get('automatic_policy_sha256') != new_sha:
            raise RuntimeError('Install receipt requires reconciliation')
        return _report('already_applied', old_sha, new_sha, policy_diff,
                       field_diff(rollback_ledger(current, old, old_sha), current), current,
                       digest(current) == receipt.get('after_sha256'))

    ledger_snapshot, ledger = _ready_ledger(store, month, old_sha, old, now, 'install')
    if store.read('policy_' + new_sha).exists:
        raise RuntimeError('Unexpected successor policy without an install receipt')
    after = successor_ledger(ledger, new, new_sha)
    unchanged = digest(after['reservations']) == digest(ledger['reservations'])
    ledger_diff = field_diff(ledger, after)
    if not apply:
        return _report('plan', old_sha, new_sha, policy_diff, ledger_diff, ledger, unchanged)
    if expected_new_sha != new_sha:
        raise RuntimeError('Apply requires the planned new policy digest')
    if guard_refuses_2027():
        raise RuntimeError('The spend guard prices ' + ', '.join(guard_refuses_2027())
                           + ' only through 2026; land the guard change first')
    receipt = {'schema_version': 1, 'old_policy_sha256': old_sha, 'new_policy_sha256': new_sha, 'month': month,
               'observed_at': now.isoformat(), 'before_sha256': digest(ledger), 'after_sha256': digest(after),
               'change': CHANGE}
    _commit(store, [('policy_' + new_sha, new, store.read('policy_' + new_sha)),
                    (month, after, ledger_snapshot),
                    (SUCCESSOR_2027_RECEIPT_ID, receipt, receipt_snapshot)], 'Install')
    final = store.read(month).to_dict()
    if (store.read(SUCCESSOR_2027_RECEIPT_ID).to_dict() != receipt or final != after
            or store.read('policy_' + new_sha).to_dict() != new):
        raise RuntimeError('Install outcome unresolved; read before any further action')
    return _report('applied', old_sha, new_sha, policy_diff, ledger_diff, final,
                   digest(final['reservations']) == digest(ledger['reservations']))


def readback(store, *, now=None):
    """Read-only: whether the receipt, the successor policy, its six dates and the month ledger agree."""
    now = now or datetime.now(timezone.utc)
    snapshot = store.read(SUCCESSOR_2027_RECEIPT_ID)
    if not snapshot.exists:
        raise RuntimeError('No 2027 install receipt')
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
    dates_ok = policy_ok and _through_2027(policy)
    ledger_snapshot = store.read(now.strftime('%Y-%m'))
    ledger = ledger_snapshot.to_dict() if ledger_snapshot.exists else {}
    pointer_ok = ledger.get('automatic_policy_sha256') == new_sha
    limits_ok = (policy_ok and ((ledger.get('providers') or {}).get('gemini') or {}).get('request_limits')
                 == policy['providers']['gemini']['account']['request_limits'])
    return {'mode': 'readback', 'policy_sha256': new_sha, 'receipt_month': receipt.get('month'),
            'policy_document_matches': policy_ok, 'policy_validates': validates, 'dates_through_2027': dates_ok,
            'ledger_pointer_matches': pointer_ok, 'ledger_limits_match': limits_ok,
            'active': policy_ok and validates and dates_ok and pointer_ok and limits_ok}


def _plan_sha(before_sha, after_sha):
    return digest({'before_sha256': before_sha, 'after_sha256': after_sha})


def _rollback_report(mode, old_sha, new_sha, plan_sha, ledger_diff, ledger, reservations_unchanged):
    return {'mode': mode, 'from_policy_sha256': new_sha, 'to_policy_sha256': old_sha, 'plan_sha256': plan_sha,
            'receipt_id': SUCCESSOR_2027_ROLLBACK_RECEIPT_ID, 'ledger_diff': ledger_diff,
            'open_reservation_count': _open_count(ledger), 'reservations_unchanged': reservations_unchanged}


def rollback(store, *, required_old_sha, apply=False, expected_plan_sha=None, now=None):
    """Move the install month's ledger back to the policy the install replaced. Policy documents stay."""
    now = now or datetime.now(timezone.utc)
    month = now.strftime('%Y-%m')
    install_snapshot = store.read(SUCCESSOR_2027_RECEIPT_ID)
    if not install_snapshot.exists:
        raise RuntimeError('No 2027 install receipt; there is nothing to roll back')
    install_receipt = install_snapshot.to_dict()
    old_sha, new_sha = install_receipt.get('old_policy_sha256'), install_receipt.get('new_policy_sha256')
    if (install_receipt.get('schema_version') != 1 or install_receipt.get('month') != month
            or not _SHA.fullmatch(str(old_sha)) or not _SHA.fullmatch(str(new_sha)) or old_sha == new_sha):
        raise RuntimeError("Install receipt is not this month's 2027 install")
    if old_sha != required_old_sha:
        raise RuntimeError('Install receipt does not name the reviewed installed policy')

    receipt_snapshot = store.read(SUCCESSOR_2027_ROLLBACK_RECEIPT_ID)
    if receipt_snapshot.exists:
        receipt = receipt_snapshot.to_dict()
        if (receipt.get('schema_version') != 1 or receipt.get('kind') != 'rollback'
                or receipt.get('old_policy_sha256') != new_sha or receipt.get('new_policy_sha256') != old_sha
                or receipt.get('install_receipt_id') != SUCCESSOR_2027_RECEIPT_ID or receipt.get('month') != month):
            raise RuntimeError('Rollback receipt identity mismatch')
        current = store.read(month).to_dict()
        if current.get('automatic_policy_sha256') != old_sha or not store.read('policy_' + old_sha).exists:
            raise RuntimeError('Rollback receipt requires reconciliation')
        return _rollback_report('already_applied', old_sha, new_sha,
                                _plan_sha(receipt.get('before_sha256'), receipt.get('after_sha256')),
                                [], current, digest(current) == receipt.get('after_sha256'))

    old_snapshot, new_snapshot = store.read('policy_' + old_sha), store.read('policy_' + new_sha)
    if not old_snapshot.exists or not new_snapshot.exists:
        raise RuntimeError('Policy documents named by the install receipt are missing')
    old, new = old_snapshot.to_dict(), new_snapshot.to_dict()
    if digest(old) != old_sha or digest(new) != new_sha:
        raise RuntimeError('Policy documents do not match the install receipt digests')
    validate_policy(old, old_sha, now)
    ledger_snapshot, ledger = _ready_ledger(store, month, new_sha, old, now, 'roll back')
    after = rollback_ledger(ledger, old, old_sha)
    plan_sha = _plan_sha(digest(ledger), digest(after))
    unchanged = digest(after['reservations']) == digest(ledger['reservations'])
    ledger_diff = field_diff(ledger, after)
    if not apply:
        return _rollback_report('plan', old_sha, new_sha, plan_sha, ledger_diff, ledger, unchanged)
    if expected_plan_sha != plan_sha:
        raise RuntimeError('Apply requires the planned plan digest')
    receipt = {'schema_version': 1, 'kind': 'rollback', 'old_policy_sha256': new_sha, 'new_policy_sha256': old_sha,
               'install_receipt_id': SUCCESSOR_2027_RECEIPT_ID, 'month': month, 'observed_at': now.isoformat(),
               'before_sha256': digest(ledger), 'after_sha256': digest(after)}
    _commit(store, [(month, after, ledger_snapshot),
                    (SUCCESSOR_2027_ROLLBACK_RECEIPT_ID, receipt, receipt_snapshot)], 'Rollback')
    final = store.read(month).to_dict()
    if store.read(SUCCESSOR_2027_ROLLBACK_RECEIPT_ID).to_dict() != receipt or final != after:
        raise RuntimeError('Rollback outcome unresolved; read before any further action')
    return _rollback_report('applied', old_sha, new_sha, plan_sha, ledger_diff, final,
                            digest(final['reservations']) == digest(ledger['reservations']))


def _installed_successor(store, env_sha):
    """True when the receipt shows the reviewed base already replaced by the policy the run now names."""
    snapshot = store.read(SUCCESSOR_2027_RECEIPT_ID)
    receipt = snapshot.to_dict() if snapshot.exists else {}
    return receipt.get('old_policy_sha256') == BASE_POLICY_SHA256 and receipt.get('new_policy_sha256') == env_sha


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--plan', action='store_true', help='read-only diff against the live policy (default)')
    mode.add_argument('--readback', action='store_true', help='read-only check that the successor is active')
    mode.add_argument('--rollback', action='store_true', help='plan, or with --apply write, the rollback')
    parser.add_argument('--apply', action='store_true', help='write the install, or with --rollback the rollback')
    parser.add_argument('--expected-new-sha', help='the new_policy_sha256 the install plan printed')
    parser.add_argument('--expected-plan-sha', help='the plan_sha256 the rollback plan printed')
    args = parser.parse_args(argv)
    try:
        if args.apply and (args.plan or args.readback):
            raise RuntimeError('--apply writes only the install or, with --rollback, the rollback')
        if args.readback:
            result = readback(PrivateFirestoreStore())
        elif args.rollback:
            # As for the earlier rollbacks, the run names the policy being restored.
            if os.environ.get('SPEND_POLICY_SHA256') != BASE_POLICY_SHA256:
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            if args.apply and args.expected_plan_sha is None:
                raise RuntimeError('Rollback apply requires --expected-plan-sha')
            result = rollback(PrivateFirestoreStore(), required_old_sha=BASE_POLICY_SHA256, apply=args.apply,
                              expected_plan_sha=args.expected_plan_sha)
        else:
            env_sha = os.environ.get('SPEND_POLICY_SHA256') or ''
            if not _SHA.fullmatch(env_sha):
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            store = PrivateFirestoreStore()
            # Once applied, the run may name the successor; the install then only reads back its receipt.
            if env_sha != BASE_POLICY_SHA256 and not _installed_successor(store, env_sha):
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            if args.apply and args.expected_new_sha is None:
                raise RuntimeError('Apply requires --expected-new-sha')
            result = install(store, old_sha=BASE_POLICY_SHA256, apply=args.apply,
                             expected_new_sha=args.expected_new_sha)
    except RuntimeError as exc:
        print(json.dumps({'error': str(exc)}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
