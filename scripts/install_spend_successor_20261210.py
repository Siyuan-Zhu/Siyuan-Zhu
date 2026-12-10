#!/usr/bin/env python3
"""One-time install of the last-good Apify build successor spend policy (plan by default, --apply to write).

Removes exactly providers.apify.actor_build and actor_build_id from the installed December successor
(58673dd8), so the build a run uses comes from the month ledger's providers.apify.last_good_build. Keeps that
field when a completed collection already set it; otherwise seeds it from the ledger's resolved build, proven by a
settled Apify run of it (the plan prints seed_source for the owner to confirm). Moves the ledger's policy pointer,
and records a durable receipt, in ONE conditional commit. Prices, limits, the cash ceiling and every reservation
stay byte-identical. A repeated or uncertain dispatch reconciles by reading back, never by replaying.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.state_store import PublicationConflict, PublicationOutcomeUnknown
from src.zeitgeist.automatic_spend import digest, validate_policy
from src.zeitgeist.automatic_spend_runtime import LAST_GOOD_SUCCESSOR_RECEIPT_ID, PrivateFirestoreStore
from src.zeitgeist.provider_lifecycle import APIFY_START_REQUEST_SECONDS
from src.zeitgeist.spend_guard import SpendBlocked
from src.zeitgeist.spend_successor import (
    LAST_GOOD_BASE_POLICY_SHA256, LAST_GOOD_REMOVED_KEYS, assert_no_hold_in_flight, build_last_good_successor,
    field_diff, last_good_ledger, last_good_seed_choice, pointer_ledger)

BASE_POLICY_SHA256 = LAST_GOOD_BASE_POLICY_SHA256
CHANGE = 'providers.apify: actor_build and actor_build_id removed; ledger seeded with last_good_build'
_SHA = re.compile(r'[a-f0-9]{64}')


def _request_window_seconds(policy):
    """The longest any provider request can stay in flight, including the Apify start POST."""
    longest = max(int(pinned['account']['max_request_duration_seconds'])
                  for pinned in policy['providers'].values())
    return longest + int(APIFY_START_REQUEST_SECONDS)


def _open_count(ledger):
    return sum(1 for record in (ledger.get('reservations') or {}).values()
               if record.get('status') != 'settled')


def _report(mode, old_sha, new_sha, policy_diff, ledger_diff, seed, ledger, reservations_unchanged,
            source=None, proof_observed_at=None):
    return {'mode': mode, 'old_policy_sha256': old_sha, 'new_policy_sha256': new_sha,
            'receipt_id': LAST_GOOD_SUCCESSOR_RECEIPT_ID, 'policy_diff': policy_diff, 'ledger_diff': ledger_diff,
            'seed_build': {'number': seed['number'], 'id': seed['id']},
            'seed_source': source, 'seed_proof_observed_at': proof_observed_at,
            'open_reservation_count': _open_count(ledger), 'reservations_unchanged': reservations_unchanged}


def install(store, *, old_sha, apply=False, expected_new_sha=None, expected_seed_build=None, now=None):
    now = now or datetime.now(timezone.utc)
    old = store.read('policy_' + old_sha).to_dict()
    validate_policy(old, old_sha, now)
    new = build_last_good_successor(old)
    new_sha = digest(new)
    validate_policy(new, new_sha, now)
    month = now.strftime('%Y-%m')
    policy_diff = field_diff(old, new)

    receipt_snapshot = store.read(LAST_GOOD_SUCCESSOR_RECEIPT_ID)
    if receipt_snapshot.exists:
        # Already installed: prove it from the durable receipt, without writing. Nightly runs may have moved
        # last_good_build since, so the ledger is checked by its policy pointer only.
        receipt = receipt_snapshot.to_dict()
        seed = receipt.get('seed')
        if (receipt.get('old_policy_sha256') != old_sha or receipt.get('new_policy_sha256') != new_sha
                or receipt.get('month') != month or receipt.get('change') != CHANGE
                or receipt.get('schema_version') != 1 or not isinstance(seed, dict)):
            raise RuntimeError('Install receipt identity mismatch')
        current = store.read(month).to_dict()
        if (store.read('policy_' + new_sha).to_dict() != new
                or current.get('automatic_policy_sha256') != new_sha):
            raise RuntimeError('Install receipt requires reconciliation')
        return _report('already_applied', old_sha, new_sha, policy_diff,
                       field_diff(pointer_ledger(current, old_sha), current), seed, current,
                       digest(current) == receipt.get('after_sha256'))

    ledger_snapshot = store.read(month)
    if not ledger_snapshot.exists:
        raise RuntimeError('No ledger for this month; install after the month handoff')
    ledger = ledger_snapshot.to_dict()
    if (ledger.get('automatic_policy_sha256') != old_sha or ledger.get('reconciliation_required')
            or ledger.get('closed_for_rollover') or ledger.get('month') != month):
        raise RuntimeError('Ledger changed or frozen; install must be replanned')
    window = _request_window_seconds(old)
    if (now + timedelta(seconds=window)).strftime('%Y-%m') != month:
        raise RuntimeError('Too close to the month boundary to install; retry in the new month')
    assert_no_hold_in_flight(ledger, now=now, duration_seconds=window)
    seed, source, proof_observed_at = last_good_seed_choice(ledger, moved_at=now.isoformat())
    if store.read('policy_' + new_sha).exists:
        raise RuntimeError('Unexpected successor policy without an install receipt')
    after = last_good_ledger(ledger, new_sha, seed)
    unchanged = digest(after['reservations']) == digest(ledger['reservations'])
    receipt = {'schema_version': 1, 'old_policy_sha256': old_sha, 'new_policy_sha256': new_sha,
               'month': month, 'observed_at': now.isoformat(), 'seed': seed, 'seed_source': source,
               'before_sha256': digest(ledger), 'after_sha256': digest(after), 'change': CHANGE}
    ledger_diff = field_diff(ledger, after)
    if not apply:
        return _report('plan', old_sha, new_sha, policy_diff, ledger_diff, seed, ledger, unchanged,
                       source, proof_observed_at)
    if expected_new_sha != new_sha:
        raise RuntimeError('Apply requires the planned new policy digest')
    if expected_seed_build != seed['number']:
        raise RuntimeError('Apply requires the planned seed build')
    try:
        store.commit([('policy_' + new_sha, new, store.read('policy_' + new_sha)),
                      (month, after, ledger_snapshot),
                      (LAST_GOOD_SUCCESSOR_RECEIPT_ID, receipt, receipt_snapshot)])
    except PublicationOutcomeUnknown:
        pass
    except PublicationConflict:
        raise RuntimeError('Install rejected by a precondition; replan') from None
    final = store.read(month).to_dict()
    if (store.read(LAST_GOOD_SUCCESSOR_RECEIPT_ID).to_dict() != receipt or final != after
            or store.read('policy_' + new_sha).to_dict() != new):
        raise RuntimeError('Install outcome unresolved; read before any further action')
    return _report('applied', old_sha, new_sha, policy_diff, ledger_diff, seed, final,
                   digest(final['reservations']) == digest(ledger['reservations']), source, proof_observed_at)


def readback(store, *, now=None):
    """Read-only: whether the install receipt, the successor policy document and the ledger pointer agree."""
    now = now or datetime.now(timezone.utc)
    snapshot = store.read(LAST_GOOD_SUCCESSOR_RECEIPT_ID)
    if not snapshot.exists:
        raise RuntimeError('No last-good install receipt')
    receipt = snapshot.to_dict()
    new_sha = str(receipt.get('new_policy_sha256'))
    if not _SHA.fullmatch(new_sha):
        raise RuntimeError('Install receipt names no policy digest')
    policy_snapshot = store.read('policy_' + new_sha)
    policy = policy_snapshot.to_dict() if policy_snapshot.exists else None
    policy_ok = (isinstance(policy, dict) and digest(policy) == new_sha
                 and not any(key in policy['providers']['apify'] for key in LAST_GOOD_REMOVED_KEYS))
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
    last_good = ((ledger.get('providers') or {}).get('apify') or {}).get('last_good_build')
    return {'mode': 'readback', 'policy_sha256': new_sha, 'receipt_month': receipt.get('month'),
            'policy_document_matches': policy_ok, 'policy_validates': validates, 'ledger_pointer_matches': pointer_ok,
            'last_good_build': ({'number': last_good.get('number'), 'id': last_good.get('id')}
                                if isinstance(last_good, dict) else None),
            'active': policy_ok and validates and pointer_ok and isinstance(last_good, dict)}


def _installed_successor(store, env_sha):
    """True when the receipt shows the reviewed base already replaced by the policy the workflow now names."""
    snapshot = store.read(LAST_GOOD_SUCCESSOR_RECEIPT_ID)
    receipt = snapshot.to_dict() if snapshot.exists else {}
    return receipt.get('old_policy_sha256') == BASE_POLICY_SHA256 and receipt.get('new_policy_sha256') == env_sha


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--readback', action='store_true')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--expected-new-sha')
    parser.add_argument('--expected-seed-build')
    args = parser.parse_args(argv)
    try:
        if args.readback:
            result = readback(PrivateFirestoreStore())
        else:
            env_sha = os.environ.get('SPEND_POLICY_SHA256') or ''
            if not _SHA.fullmatch(env_sha):
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            store = PrivateFirestoreStore()
            # Once applied, the workflow names the successor; the install then only reads back its receipt.
            if env_sha != BASE_POLICY_SHA256 and not _installed_successor(store, env_sha):
                raise RuntimeError('SPEND_POLICY_SHA256 is not the reviewed installed policy')
            if args.apply and (args.expected_new_sha is None or args.expected_seed_build is None):
                raise RuntimeError('Apply requires --expected-new-sha and --expected-seed-build')
            result = install(store, old_sha=BASE_POLICY_SHA256, apply=args.apply,
                             expected_new_sha=args.expected_new_sha, expected_seed_build=args.expected_seed_build)
    except RuntimeError as exc:
        print(json.dumps({'error': str(exc)}, sort_keys=True))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
