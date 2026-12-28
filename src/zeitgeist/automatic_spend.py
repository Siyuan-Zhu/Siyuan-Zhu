"""Pure candidates for approved unattended spend controls; no network or writes.

Schema 3 is deliberately not accepted by the legacy schema-2 guard. Installing
this policy, its runtime admission path and the conditional handoff is a separate
reviewed operation. API observation times never replace manual evidence times.
"""
from __future__ import annotations
import copy
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_UP, Decimal, InvalidOperation
import hashlib
import json
import math
import re
from urllib.parse import urlparse

from .spend_guard import EMBEDDING_2_OPERATION, HYDROGEN_OPERATION, NEON_OPERATION, BudgetGuard, SpendBlocked, money

STATIC = ('account_id', 'plan_id', 'credential_fingerprint', 'credit_kind',
          'operation_caps_usd', 'request_limits', 'max_request_duration_seconds')
# Apify proves its account on every refresh (account fingerprint, plan, grant, build), so
# its token may be replaced: the ledger re-binds to a new token for the same verified
# account. Gemini and BFL expose no account identity, so their exact key stays pinned.
REBINDABLE_CREDENTIALS = frozenset({'apify'})


def pinned_keys(provider):
    """Account fields the ledger must keep equal to the approved policy."""
    if provider in REBINDABLE_CREDENTIALS:
        return tuple(key for key in STATIC if key != 'credential_fingerprint')
    return STATIC


TARGET = {'project_id': 'git-readme-features', 'database_id': '(default)', 'collection': 'spend_control'}
MODES = {'gemini': 'cash_only', 'bfl': 'nonrenewable_prepaid', 'apify': 'recurring_free'}
PRICE_HOSTS = {'gemini': {'ai.google.dev'}, 'bfl': {'bfl.ai', 'docs.bfl.ai', 'help.bfl.ai'}, 'apify': {'apify.com', 'api.apify.com', 'docs.apify.com'}}


APIFY_BUILD_MODES = ('pinned', 'newest_safe')
APIFY_FALLBACK_REASONS = ('apify_newer_build_input_changed', 'apify_newer_build_unavailable', 'apify_pinned_build_missing')
# A policy may pin a build (both keys) or, in newest_safe mode only, leave the build to the ledger (neither key).
APIFY_PIN_KEYS = ('actor_build', 'actor_build_id')
# Receipts of last_good_build moves kept on the ledger; older ones drop off so the document stays small.
LAST_GOOD_HISTORY_LIMIT = 30
_BUILD_NUMBER = re.compile(r'\d+\.\d+\.\d+')
_BUILD_ID = re.compile(r'[A-Za-z0-9_-]{1,128}')


def _build_pair(number, build_id):
    if isinstance(number, str) and isinstance(build_id, str) and _BUILD_NUMBER.fullmatch(number) \
            and _BUILD_ID.fullmatch(build_id):
        return number, build_id
    return None


def apify_pin(pinned):
    """The policy's pinned (number, id), or None for a policy that leaves the build to the ledger."""
    if not all(key in pinned for key in APIFY_PIN_KEYS):
        return None
    return pinned['actor_build'], pinned['actor_build_id']


def last_good_build(account):
    """The ledger's last good (number, id), or None when unset or malformed."""
    pointer = account.get('last_good_build') if isinstance(account, dict) else None
    if not isinstance(pointer, dict):
        return None
    return _build_pair(pointer.get('number'), pointer.get('id'))


def apify_anchor(pinned, account):
    """The build a night falls back to: the ledger's last good build, else the policy pin, else None.

    Pinned mode always runs its pin and never reads the ledger pointer.
    """
    if pinned.get('actor_build_mode', 'pinned') != 'newest_safe':
        return apify_pin(pinned)
    return last_good_build(account) or apify_pin(pinned)


def inspection_policy(policy, ledger):
    """A copy of the policy whose Apify pin keys name the anchor build the observer must inspect (or are absent)."""
    view = copy.deepcopy(policy)
    apify = view['providers']['apify']
    anchor = apify_anchor(apify, (ledger.get('providers') or {}).get('apify'))
    for key in APIFY_PIN_KEYS:
        apify.pop(key, None)
    if anchor is not None:
        apify['actor_build'], apify['actor_build_id'] = anchor
    return view


def _newest_ok(newest):
    return (isinstance(newest, dict) and not newest.get('unavailable') and newest.get('status') == 'SUCCEEDED'
            and _build_pair(newest.get('number'), newest.get('id')) is not None
            and newest.get('contract_ok') is True and newest.get('validation_ok') is True)


def apify_pinned_build_gone(fresh, pinned, account=None):
    """True when Apify deleted the anchor build and this refresh validated the actor's latest build in its place.

    Only under newest_safe, which runs the build this refresh resolves. The replacement must be a SUCCEEDED build whose
    input contract and validation both held, and it must be the very build the report verified.
    """
    anchor = apify_anchor(pinned, account)
    newest = fresh.get('newest_build')
    return bool(
        fresh.get('pinned_build_missing') is True
        and pinned.get('actor_build_mode', 'pinned') == 'newest_safe'
        and anchor is not None and fresh.get('configured_build') == anchor[0]
        and _newest_ok(newest) and newest['id'] == fresh.get('build_id'))


def apify_anchor_verified(fresh, pinned, account=None):
    """This refresh verified the anchor build itself: same number and id, SUCCEEDED, input contract held.

    The policy pin must also keep its approved image and schema digests; a last good build proved its contract on
    a completed run instead, so its schema may differ from the one the policy was approved with.
    """
    anchor = apify_anchor(pinned, account)
    if anchor is None or fresh.get('pinned_build_missing') is True:
        return False
    if (fresh.get('configured_build') != anchor[0] or fresh.get('build_pin_verified') is not True
            or fresh.get('build_id') != anchor[1] or fresh.get('build_contract_ok') is not True):
        return False
    if last_good_build(account) is not None and pinned.get('actor_build_mode', 'pinned') == 'newest_safe':
        return True
    return (not (fresh.get('image_digest') is not None and pinned.get('actor_image_digest') is not None
                 and fresh.get('image_digest') != pinned['actor_image_digest'])
            and fresh.get('input_schema_sha256') == pinned['actor_schema_sha256'])


def resolve_apify_build(fresh, pinned, account=None):
    """The night's Apify build under newest_safe: Apify's newest build when its input contract holds, else the anchor.

    The anchor is the ledger's last good build, else the policy pin. Apify prices the actor, not a build, so the
    refresh has already judged the price for every build: exact, in band, or blocked.
    """
    anchor = apify_anchor(pinned, account)
    newest = fresh.get('newest_build')
    if apify_pinned_build_gone(fresh, pinned, account):
        return newest['number'], newest['id'], 'apify_pinned_build_missing'
    verified = apify_anchor_verified(fresh, pinned, account)
    if _newest_ok(newest):
        if anchor is not None and (newest['number'], newest['id']) == anchor:
            return (*anchor, 'pinned_no_newer')
        return newest['number'], newest['id'], 'newest'
    if not verified:
        raise SpendBlocked('Apify account, free grant, usage cycle, build or pricing changed')
    if (not isinstance(newest, dict) or newest.get('unavailable') or newest.get('status') != 'SUCCEEDED'
            or _build_pair(newest.get('number'), newest.get('id')) is None):
        return (*anchor, 'apify_newer_build_unavailable')
    if (newest['number'], newest['id']) == anchor:
        return (*anchor, 'pinned_no_newer')
    return (*anchor, 'apify_newer_build_input_changed')


def approved_apify_build(policy, configured='', *, resolution=None):
    """The Apify Instagram build the run uses.

    Under a policy in pinned mode, the pin. In newest_safe mode, the build that this
    refresh resolved (resolution: the ledger's Apify account); a missing resolution, or
    one an earlier refresh wrote, falls back to the anchor: the ledger's last good build,
    else the pin. With neither, the run stops. A configured build (environment or
    argument) is only an optional assertion: it must equal the chosen build or the run
    stops. Without a policy, the legacy verified numeric build is still required.
    """
    configured = str(configured or '').strip()
    if policy:
        apify = policy['providers']['apify']
        anchor = apify_anchor(apify, resolution)
        chosen = anchor[0] if anchor else None
        if apify.get('actor_build_mode', 'pinned') == 'newest_safe' and isinstance(resolution, dict):
            fresh = resolution.get('automatic_observation_sha256')
            resolved = resolution.get('resolved_build')
            if (fresh and resolution.get('resolved_observation_sha256') == fresh
                    and isinstance(resolved, str) and _BUILD_NUMBER.fullmatch(resolved)):
                chosen = resolved
        if chosen is None:
            raise SpendBlocked('Apify account, free grant, usage cycle, build or pricing changed')
        if configured and configured != chosen:
            raise SpendBlocked('APIFY_INSTAGRAM_BUILD differs from the approved policy pin')
        return chosen
    if not _BUILD_NUMBER.fullmatch(configured):
        from .collectors import IngestionUnavailable
        raise IngestionUnavailable('Verified, pinned APIFY_INSTAGRAM_BUILD required')
    return configured


def advance_last_good_build(ledger, policy, *, build, reservation_id, evidence, now):
    """Move providers.apify.last_good_build to the build a completed, accepted collection just ran on.

    Mutates ledger in place and returns True only on a move. Every condition must hold, else nothing changes:
    newest_safe mode; this month's refresh resolved exactly this build (so its input contract and the price checks
    passed) and is still the current observation; the run's own reservation was submitted to Apify with this
    build and has a provider run id; the build is not already the pointer. A move appends one receipt to a
    bounded history.
    """
    apify_policy = policy['providers']['apify']
    account = (ledger.get('providers') or {}).get('apify')
    if apify_policy.get('actor_build_mode', 'pinned') != 'newest_safe' or not isinstance(account, dict):
        return False
    observed = account.get('automatic_observation_sha256')
    pair = _build_pair(account.get('resolved_build'), account.get('resolved_build_id'))
    if not observed or account.get('resolved_observation_sha256') != observed or pair is None or pair[0] != build:
        return False
    record = (ledger.get('reservations') or {}).get(reservation_id)
    if (not isinstance(record, dict) or record.get('provider') != 'apify'
            or not isinstance(record.get('provider_request_id'), str) or not record['provider_request_id']
            or (record.get('submission_metadata') or {}).get('build') != build):
        return False
    previous = last_good_build(account)
    if previous == pair:
        return False
    evidence_sha = digest({'build': pair[0], 'build_id': pair[1], 'observation_sha256': observed,
                           'reservation_id': reservation_id, 'provider_request_id': record['provider_request_id'],
                           'request_sha256': record.get('request_sha256'), 'evidence': copy.deepcopy(evidence)})
    pointer = {'number': pair[0], 'id': pair[1], 'moved_at': now.isoformat(),
               'previous_number': previous[0] if previous else None,
               'previous_id': previous[1] if previous else None, 'evidence_sha256': evidence_sha}
    history = account.get('last_good_build_history')
    history = list(history) if isinstance(history, list) else []
    history.append(dict(pointer))
    account['last_good_build'] = pointer
    account['last_good_build_history'] = history[-LAST_GOOD_HISTORY_LIMIT:]
    return True


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _time(value):
    return BudgetGuard._timestamp(value)


GEMINI_CONTRACT_CONSTANTS = {'schema_version': 2, 'provider': 'gemini', 'api': 'gemini_developer_api',
                             'currency': 'USD', 'service_tier': 'paid_standard', 'unit': '1000000_tokens'}


# Owner-approved price tolerance per provider (2026-11-13; Apify 2026-11-27): a
# current rate up to approved * (1 + band) passes. The base is always the policy-approved rate, never an
# observation. Apify's band applies only under a policy that records its approved price terms.
PRICE_TOLERANCE = {'gemini': Decimal('0.10'), 'bfl': Decimal('0.15'), 'apify': Decimal('0.30')}
APIFY_OPERATION = 'instagram-post-scraper'
# The one Apify rate a collection hold is charged at: a basic-data post on the FREE plan.
APIFY_POST_RATE = 'event_price_usd:post:FREE'
# David (2026-11-13): "if the spend increase isn't significant enough to cause a more than 5 dollar
# monthly increase, take it, prioritize production stability and reliability technically."
# The director reads that as: a provider-reported charge above its hold settles at the reported cost
# while the month's spend increase (month_spend_increase_usd) stays at or below this many USD, and the
# monthly cash ceiling and every credit bound still hold.
TOLERATED_MONTHLY_INCREASE_USD = money('5')
# David, 2026-11-22 and 2026-11-28: the policy's cash ceiling, and with bounded reload on, it EQUALS the monthly
# auto-charge limit attested for the Gemini prepay account. Reload amount and trigger stay 5 and 5. This is the
# ceiling and attested limit before the 20 Dec decision; the most a policy may carry now is APPROVED_CASH_CEILING_USD.
CASH_CEILING_USD = money('30')
# The owner's spending decision of 20 Dec: no policy may carry a ceiling above this.
APPROVED_CASH_CEILING_USD = money('40')
# What the increase counts: 'overruns_only' sums the tolerated overruns above holds; 'both_together'
# also sums the in-band price excess of the month's holds. Any other value blocks on first use.
MONTHLY_INCREASE_BASIS = 'both_together'
_INCREASE_BASES = frozenset({'overruns_only', 'both_together'})
_AUDIT_KEYS = frozenset({'schema_version', 'tolerance', 'basis', 'observed_sha256', 'observed_at', 'above_approval'})
_AUDIT_ENTRY_KEYS = frozenset({'operation', 'rate', 'approved', 'observed'})


def within_price_band(provider, observed, approved):
    """True when `observed <= approved * (1 + band)`. Exact Decimal; a bad or negative value is False."""
    band = PRICE_TOLERANCE.get(provider)
    if band is None:
        return False
    try:
        observed, approved = Decimal(str(observed)), Decimal(str(approved))
    except (InvalidOperation, ValueError, TypeError):
        return False
    if not observed.is_finite() or not approved.is_finite() or observed < 0 or approved < 0:
        return False
    return observed <= approved * (1 + band)


def approved_rate(account, provider, operation, rate_key):
    """The policy-approved rate as a Decimal. Raises KeyError or InvalidOperation when none is approved."""
    if provider == 'gemini' and rate_key in ('input_token_usd_per_million', 'output_token_usd_per_million'):
        value = account['request_limits'][operation][rate_key]
    elif provider == 'bfl' and rate_key == 'unit_price_usd':
        value = account['operation_caps_usd'][operation]
    elif provider == 'apify' and rate_key == 'minimum_run_charge_cap_usd':
        value = account['approved_pricing_terms']['minimum_run_charge_cap_usd']
    elif provider == 'apify' and isinstance(rate_key, str) and rate_key.startswith('event_price_usd:'):
        parts = rate_key.split(':')
        if len(parts) != 3:
            raise KeyError(rate_key)
        value = account['approved_pricing_terms']['event_prices_usd'][parts[1]][parts[2]]
    else:
        raise KeyError(rate_key)
    return Decimal(str(value))


def verified_price_band_audit(account, provider):
    """True when the account's private price_band_audit is well formed and every entry is in band.

    It must record the observation the account itself records (price_observed_sha256/at), name each
    operation and rate once, and each entry must sit above the account's approved rate and within the
    provider's band of it.
    """
    try:
        audit = account.get('price_band_audit')
        if (not isinstance(audit, dict) or set(audit) != _AUDIT_KEYS
                or type(audit['schema_version']) is not int or audit['schema_version'] != 1 or
                audit['tolerance'] != str(PRICE_TOLERANCE[provider]) or audit['basis'] != 'policy_approved_rate' or
                not isinstance(audit['observed_sha256'], str) or not isinstance(audit['observed_at'], str) or
                audit['observed_sha256'] != account.get('price_observed_sha256') or
                audit['observed_at'] != account.get('price_observed_at')):
            return False
        entries = audit['above_approval']
        if not isinstance(entries, list) or not entries:
            return False
        seen = set()
        for entry in entries:
            if (not isinstance(entry, dict) or set(entry) != _AUDIT_ENTRY_KEYS or
                    not isinstance(entry['approved'], str) or not isinstance(entry['observed'], str)):
                return False
            if (entry['operation'], entry['rate']) in seen:
                return False
            seen.add((entry['operation'], entry['rate']))
            approved = approved_rate(account, provider, entry['operation'], entry['rate'])
            recorded, observed = Decimal(entry['approved']), Decimal(entry['observed'])
            if recorded != approved or not approved < observed or not within_price_band(provider, observed, approved):
                return False
        return True
    except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError):
        return False


def charged_rate(account, provider, operation, rate_key):
    """The rate a new hold is charged at: max(approved, verified in-band observed).

    With no audit, or no audit entry for this operation and rate, it is the approved
    rate, so a lower observed rate never lowers a hold. An audit that fails
    verification blocks.
    """
    approved = approved_rate(account, provider, operation, rate_key)
    audit = account.get('price_band_audit')
    if audit is None:
        return approved
    if not verified_price_band_audit(account, provider):
        raise SpendBlocked('Primary price snapshot changed, stale or missing')
    for entry in audit['above_approval']:
        if entry['operation'] == operation and entry['rate'] == rate_key:
            return max(approved, Decimal(entry['observed']))
    return approved


# The rates of one hold, each paired with the key under which the hold records its approved rate.
_RATE_PAIRS = {'gemini': (('input_token_usd_per_million', 'approved_input_token_usd_per_million'),
                          ('output_token_usd_per_million', 'approved_output_token_usd_per_million')),
               'bfl': (('unit_price_usd', 'approved_unit_price_usd'),),
               'apify': ((APIFY_POST_RATE, 'approved_' + APIFY_POST_RATE),)}


def effective_cap(account, provider, operation):
    """The per-call cap a new hold may use now: base * (1 + band) while any charged rate is above approved.

    The base is the policy cap. A provider with no band, or no audited rate above its
    approval for this operation, keeps the base. An audit that fails verification blocks.
    """
    base = money(account.get('operation_caps_usd', {}).get(operation))
    band = PRICE_TOLERANCE.get(provider)
    if band is None:
        return base
    for key, _ in _RATE_PAIRS[provider]:
        try:
            approved = approved_rate(account, provider, operation, key)
        except KeyError:
            continue  # No approved rate for this key (an embedding has no output rate).
        if charged_rate(account, provider, operation, key) > approved:
            return base * (1 + band)
    return base


def hold_cap(account, provider, record):
    """The per-call cap a hold was admitted under, from the rates the hold itself recorded.

    Pure: it reads the record and the policy rates only, never the current audit, so a
    grown-cap hold stays valid after the audit clears. A hold that records no rates (made
    before the band, Apify, an embedding without them) has the policy cap. A recorded
    approved rate that differs from the policy, or a charged rate below its approved rate
    or outside the band, blocks.
    """
    tariff = 'Request exceeds verified operation tariff'
    try:
        base = money(account['operation_caps_usd'][record['operation']])
    except (KeyError, TypeError):
        raise SpendBlocked(tariff) from None
    band = PRICE_TOLERANCE.get(provider)
    if band is None:
        return base
    context = record.get('request_context', {})
    if not isinstance(context, dict):
        raise SpendBlocked(tariff)
    grown = False
    for charged_key, approved_key in _RATE_PAIRS[provider]:
        if charged_key not in context and approved_key not in context:
            continue
        try:
            approved = approved_rate(account, provider, record['operation'], charged_key)
            recorded_approved, charged = Decimal(str(context[approved_key])), Decimal(str(context[charged_key]))
        except (InvalidOperation, KeyError, TypeError, ValueError):
            raise SpendBlocked(tariff) from None
        if (not recorded_approved.is_finite() or recorded_approved != approved or not charged.is_finite()
                or charged < approved or not within_price_band(provider, charged, approved)):
            raise SpendBlocked(tariff)
        grown = grown or charged > approved
    return base * (1 + band) if grown else base


def assert_hold_rates_current(account, provider, operation, context):
    """Block a new hold whose recorded rates are not the account's current charged and approved rates.

    hold_cap checks the recorded rates against the band only. A price refresh between the
    caller's rate read and the reservation keeps verification_reference, so only this exact
    Decimal comparison sees it. A context with no charged-rate key (legacy, Apify, a hold
    without rates) is not checked; one with any is checked on every rate of the provider.
    """
    pairs = _RATE_PAIRS.get(provider, ())
    if not isinstance(context, dict) or not any(charged in context for charged, _ in pairs):
        return
    changed = 'Billing policy changed after token counting; retry admission'
    for charged_key, approved_key in pairs:
        try:
            same = (Decimal(str(context[charged_key])) == charged_rate(account, provider, operation, charged_key)
                    and Decimal(str(context[approved_key])) == approved_rate(account, provider, operation, charged_key))
        except (InvalidOperation, KeyError, TypeError, ValueError):
            raise SpendBlocked(changed) from None
        if not same:
            raise SpendBlocked(changed)


def in_band_excess_usd(record):
    """The hold's cost above what the same hold costs at the approved rates, from its recorded fields.

    Gemini: (admitted input x (charged - approved input rate) + max output x (charged - approved output
    rate)) / 1e6. BFL: charged - approved. A hold that records no rates has none. It uses the hold's
    bound, not the realized output: that over-counts, so it reaches the limit sooner. A malformed or
    below-approved recorded rate blocks.
    """
    tariff = 'Request exceeds verified operation tariff'
    context = record.get('request_context')
    if context is None:
        return Decimal('0')
    if not isinstance(context, dict):
        raise SpendBlocked(tariff)

    def delta(charged_key, approved_key):
        if charged_key not in context and approved_key not in context:
            return None
        try:
            charged, approved = Decimal(str(context[charged_key])), Decimal(str(context[approved_key]))
        except (InvalidOperation, KeyError, TypeError, ValueError):
            raise SpendBlocked(tariff) from None
        if not charged.is_finite() or not approved.is_finite() or approved < 0 or charged < approved:
            raise SpendBlocked(tariff)
        return charged - approved

    excess = Decimal('0')
    deltas = [delta(*pair) for pair in _RATE_PAIRS['gemini']]
    if any(item is not None for item in deltas):
        tokens = (context.get('admitted_input_tokens'), context.get('max_output_tokens'))
        if any(type(item) is not int or item < 0 for item in tokens):
            raise SpendBlocked(tariff)
        excess += sum((Decimal(count) * (rate or 0) for count, rate in zip(tokens, deltas)), Decimal('0')) / 10**6
    unit = delta(*_RATE_PAIRS['bfl'][0])
    post = delta(*_RATE_PAIRS['apify'][0])
    if post is not None:
        posts = context.get('max_posts')
        if type(posts) is not int or posts < 0:
            raise SpendBlocked(tariff)
        excess += post * posts
    return excess + (unit or 0)


def _apify_snapshot_is_its_pricing(pinned, fresh, price, now):
    """True when a policy with approved Apify terms sees a fresh snapshot that is exactly the observed pricing.

    The snapshot is then no separate evidence: the Apify branch compares the prices themselves. Any other mismatch
    (another digest, source or age) still blocks in the snapshot check.
    """
    try:
        return (pinned.get('actor_pricing_terms') is not None and isinstance(fresh.get('pricing'), dict)
                and price.get('sha256') == digest(fresh['pricing'])
                and price.get('source_url') == pinned['price_source_url']
                and timedelta(0) <= now - _time(price.get('observed_at')) <= timedelta(hours=24))
    except (SpendBlocked, TypeError, ValueError):
        return False


def apify_run_limit(posts, charged, floor):
    """Apify's provider-enforced charge limit for one run: one post of headroom above posts at the charged rate,
    never below today's fixed 0.002 a post or the run floor.

    Exact Decimal, rounded up to a millionth of a dollar. A ceiling the provider enforces, not a predicted bill.
    """
    posts = int(posts)
    limit = max(Decimal('0.005'), Decimal(str(floor)), posts * Decimal('0.002'),
                (posts + 1) * Decimal(str(charged)))
    return limit.quantize(Decimal('0.000001'), rounding=ROUND_UP)


def apify_price_review(terms, fresh, active_tier='FREE'):
    """Apify's in-band review of the actor's current price terms against the policy-approved terms.

    None blocks: a changed pricing model, an added or removed event, the account's own tier missing from an event,
    any malformed price, or any price or the minimum run charge above approved * 1.30. Otherwise the audit
    entries, one per price above its approved value, sorted; [] when nothing rose (a price entry re-issued at the
    same prices only changes started_at). Apify may list or stop listing tiers the account does not use: those
    carry no approved price to compare, so they must only hold a valid price, while every tier present in both
    the approved and the observed terms stays inside the band.
    """
    try:
        if not isinstance(terms, dict) or not isinstance(fresh, dict) or fresh.get('model') != terms['model']:
            return None
        approved_events, observed_events = terms['event_prices_usd'], fresh.get('event_prices_usd')
        if not isinstance(observed_events, dict) or set(observed_events) != set(approved_events):
            return None
        entries = []
        for event in sorted(approved_events):
            tiers, approved_tiers = observed_events[event], approved_events[event]
            if not isinstance(tiers, dict) or active_tier not in tiers or active_tier not in approved_tiers:
                return None
            for tier in sorted(tiers):
                observed = Decimal(str(tiers[tier]))
                if not observed.is_finite() or observed < 0:
                    return None
                if tier not in approved_tiers:
                    continue
                approved = Decimal(str(approved_tiers[tier]))
                if not within_price_band('apify', observed, approved):
                    return None
                if observed > approved:
                    entries.append({'operation': APIFY_OPERATION, 'rate': f'event_price_usd:{event}:{tier}',
                                    'approved': str(approved_tiers[tier]), 'observed': str(tiers[tier])})
        approved_minimum = Decimal(str(terms['minimum_run_charge_cap_usd']))
        observed_minimum = Decimal(str(fresh.get('minimum_run_charge_cap_usd')))
        if not within_price_band('apify', observed_minimum, approved_minimum):
            return None
        if observed_minimum > approved_minimum:
            entries.append({'operation': APIFY_OPERATION, 'rate': 'minimum_run_charge_cap_usd',
                            'approved': str(terms['minimum_run_charge_cap_usd']),
                            'observed': str(fresh.get('minimum_run_charge_cap_usd'))})
        return entries
    except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError):
        return None


def gemini_rates_within_approval(account, pinned, price, now):
    """True when Gemini's published current rates are within the approved rates and their band."""
    return gemini_rate_excess(account, pinned, price, now) is not None


# The new models' operations. When the policy budgets one and it is not listed by
# ListModels, not published, or published above its approved rate, a refresh disables
# that operation (refused before any call) instead of blocking everything.
OPTIONAL_OPERATIONS = frozenset({HYDROGEN_OPERATION, NEON_OPERATION, EMBEDDING_2_OPERATION})


def gemini_metadata_verified(fresh, operations):
    """True when the Gemini metadata read is verified, or misses only models that serve
    budgeted optional operations alone (those operations are then disabled)."""
    if fresh.get('status') == 'metadata_verified':
        return True
    models = lambda optional: {op.split(':', 1)[1] for op in operations if (op in OPTIONAL_OPERATIONS) == optional}
    missing = fresh.get('missing_models')
    return (fresh.get('status') == 'incomplete' and isinstance(missing, list) and bool(missing)
            and all(isinstance(model, str) for model in missing)
            and set(missing) <= models(True) - models(False))


def gemini_rate_excess(account, pinned, price, now):
    """Rates above the approved rates but inside the band, or None when any rate is over the band or missing.

    Fields prefixed future_ are read only when the approval outlasts the dated current rate.
    """
    review = gemini_rate_review(account, pinned, price, now)
    if review is None or review[1]:
        return None
    return review[0]


def gemini_rate_review(account, pinned, price, now):
    """(excess, disabled) for Gemini's published current rates, or None to block.

    As gemini_rate_excess, except that an optional operation that is missing from
    the contract, or whose published rates do not fit its approved rates exactly
    (any rate above approval, in band or not), does not block: it is returned in
    the sorted disabled list and contributes no excess.
    """
    excess, disabled = [], []
    try:
        contract = price.get('contract')
        if (not isinstance(contract, dict) or price.get('sha256') != digest(contract) or
                price.get('source_url') != pinned['price_source_url'] or
                not timedelta(0) <= now-_time(price.get('observed_at')) <= timedelta(hours=24)):
            return None
        # Exactly the constants gemini_tariff.normalize_gemini_tariff emits: a change of unit,
        # currency, tier or schema means the rates below no longer mean what was approved.
        if any(contract.get(key) != value for key, value in GEMINI_CONTRACT_CONSTANTS.items()):
            return None
        published = contract['operations']
        limits = account.get('request_limits', {})
        for operation in sorted(set(limits) | set(account.get('operation_caps_usd', {}))):
            entries = _gemini_operation_excess(operation, published.get(operation), limits.get(operation, {}))
            if operation in OPTIONAL_OPERATIONS and entries != []:
                disabled.append(operation)
            elif entries is None:
                return None
            else:
                excess.extend(entries)
        return sorted(excess, key=lambda item: (item['operation'], item['rate'])), disabled
    except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError, SpendBlocked):
        return None


def _gemini_operation_excess(operation, observed, approved):
    """One operation's in-band rates above approval, or None when its published rates do not fit."""
    excess = []
    try:
        if not isinstance(observed, dict):
            return None
        input_only = observed.get('billing_basis') == 'input_tokens'
        # Every budgeted operation needs an approved rate to be compared against.
        if 'input_token_usd_per_million' not in approved:
            return None
        if 'output_token_usd_per_million' not in approved and not input_only:
            return None
        if input_only and Decimal(str(approved.get('output_token_usd_per_million', '0'))) != 0:
            return None
        # An approval that outlasts a dated current rate also sees the rate published from the next day,
        # which has no end date (Google's December page under a policy approved through 2027).
        outlasts = False
        if approved.get('pricing_valid_until') is not None and not (
                observed.get('published_rate_schedule') == 'current_only'
                and 'published_current_rate_through_date' not in observed):
            through = date.fromisoformat(observed['published_current_rate_through_date'])
            if through < _time(approved['pricing_valid_until']).date():
                if observed.get('published_future_rate_from_date') != (through + timedelta(days=1)).isoformat():
                    return None
                outlasts = True
        for key in ('input_token_usd_per_million', 'output_token_usd_per_million'):
            rate = observed.get(key)
            # Input-only operations (embeddings) publish no output rate: that is zero.
            if rate is None and key == 'output_token_usd_per_million' and input_only:
                rate = '0'
            if key in approved:
                rate, ceiling = Decimal(str(rate)), Decimal(str(approved[key]))
                if outlasts:
                    rate = max(rate, Decimal(str(observed['future_' + key])))
                if not rate.is_finite() or not ceiling.is_finite() or not within_price_band('gemini', rate, ceiling):
                    return None
                if rate > ceiling:
                    excess.append({'operation': operation, 'rate': key,
                                   'approved': format(ceiling.normalize(), 'f'),
                                   'observed': format(rate.normalize(), 'f')})
        return excess
    except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError, SpendBlocked):
        return None


# Exactly what bfl_tariff.normalize_bfl_flux3_tariff emits (it imports this module, so no import back).
BFL_OPERATION = 'generate_image:flux-3-image'
BFL_CONTRACT_CONSTANTS = {'schema_version': 1, 'provider': 'bfl', 'operation': BFL_OPERATION,
                          'model': 'FLUX 3 Image', 'endpoint': '/v1/flux-3-image', 'resolution': '1.5k',
                          'currency': 'USD', 'unit': 'generated_image', 'quantity': 1}
BFL_REVIEWED_SHAPE = {'resolution': '1.5k', 'aspect_ratio': '3:2', 'grounding': True, 'image_count': 1,
                      'supplied_reference_images': 0, 'explicit_width_height': False}
BFL_REVIEWED_FLAGS = {'per_selected_resolution_tier': True, 'all_supported_aspect_ratios_same_price': True,
                      'user_reference_images_included': True, 'model_retrieved_reference_images_included': True}
BFL_REQUIRED_CLAUSES = (
    'pricing is per image generated.',
    'charges are based on the resolution tier selected in the request',
    'reference images, whether provided by the user or retrieved by the model, and prompts are included at no extra charge.',
    'the per-image rate does not vary with the number of reference images provided',
    'all supported aspect ratios within a tier are charged the same.',
)


def bfl_rate_excess(account, pinned, price, now):
    """In-band excess of BFL's published per-image rate over the approved cap, or None to block.

    Used when the tariff hash differs from the pin. The identity, request shape, flags and the
    required clauses must be unchanged; any other terms text is wording and is ignored. The result
    is [] when the rate is at or below approval, else one entry in the shape of gemini_rate_excess.
    """
    try:
        contract = price.get('contract')
        if (not isinstance(contract, dict) or price.get('sha256') != digest(contract) or
                price.get('source_url') != pinned['price_source_url'] or
                not timedelta(0) <= now-_time(price.get('observed_at')) <= timedelta(hours=24)):
            return None
        # digest() compares type-strictly, so True never stands in for 1.
        if (digest({key: contract.get(key) for key in BFL_CONTRACT_CONSTANTS}) != digest(BFL_CONTRACT_CONSTANTS) or
                digest(contract.get('request_shape')) != digest(BFL_REVIEWED_SHAPE) or
                digest(contract.get('pricing_flags')) != digest(BFL_REVIEWED_FLAGS)):
            return None
        terms = contract.get('pricing_terms')
        if not isinstance(terms, list) or not all(isinstance(term, str) for term in terms):
            return None
        text = ' '.join(terms)
        if any(clause not in text for clause in BFL_REQUIRED_CLAUSES):
            return None
        if set(account.get('operation_caps_usd', {})) != {BFL_OPERATION}:
            return None
        rate_value = contract.get('unit_price_usd')
        if not isinstance(rate_value, str):
            return None
        rate = Decimal(rate_value)
        approved = approved_rate(account, 'bfl', BFL_OPERATION, 'unit_price_usd')
        if not rate.is_finite() or not approved.is_finite() or not within_price_band('bfl', rate, approved):
            return None
        if rate > approved:
            return [{'operation': BFL_OPERATION, 'rate': 'unit_price_usd',
                     'approved': format(approved.normalize(), 'f'), 'observed': format(rate.normalize(), 'f')}]
        return []
    except (AttributeError, InvalidOperation, KeyError, TypeError, ValueError, SpendBlocked):
        return None


def validate_policy(policy, expected_policy_sha, now):
    if digest(policy) != expected_policy_sha or not re.fullmatch('[a-f0-9]{64}', expected_policy_sha):
        raise SpendBlocked('Automatic policy digest mismatch')
    if policy.get('schema_version') != 1 or policy.get('target') != TARGET or not policy.get('approval_reference'):
        raise SpendBlocked('Explicit approved automatic policy required')
    if not _time(policy['approved_at']) <= now < _time(policy['valid_until']):
        raise SpendBlocked('Automatic policy expired or future dated')
    ceiling = money(policy.get('cash_ceiling_usd'))
    if not 0 < ceiling <= APPROVED_CASH_CEILING_USD:
        raise SpendBlocked('Automatic policy exceeds the approved cash ceiling')
    if not isinstance(policy.get('credit_only_providers', []),list) or set(policy.get('credit_only_providers', []))-{'apify','bfl'}:
        raise SpendBlocked('Unapproved credit-only funding configuration')
    if policy.get('usage_accounting') != 'provider_usage_v1' or set(policy.get('providers', {})) != set(MODES):
        raise SpendBlocked('Explicit provider usage-accounting policy required')
    for provider, item in policy['providers'].items():
        if item.get('mode') != MODES[provider] or any(key not in item.get('account', {}) for key in STATIC):
            raise SpendBlocked('Incomplete pinned provider policy')
        account = item['account']
        url = urlparse(item.get('price_source_url', ''))
        if url.scheme != 'https' or url.hostname not in PRICE_HOSTS[provider] or url.username or not re.fullmatch('[a-f0-9]{64}', str(item.get('price_snapshot_sha256', ''))):
            raise SpendBlocked('Pinned primary-provider price evidence required')
        duration = account['max_request_duration_seconds']
        if type(duration) is not int or not 1 <= duration <= 3600:
            raise SpendBlocked('Bounded provider request duration required')
        if not now+timedelta(seconds=duration) < min(_time(item['price_valid_until']), _time(policy['valid_until'])):
            raise SpendBlocked('Pinned provider pricing or policy expires before request completion')
        mode = item.get('price_evidence_mode')
        if mode not in ('dynamic_snapshot', 'published_validity'):
            raise SpendBlocked('Explicit primary tariff evidence mode required')
        if mode == 'published_validity':
            contract = item.get('published_contract', {})
            if (contract.get('tariff_sha256') != item['price_snapshot_sha256'] or
                contract.get('reference') != item['price_source_url'] or
                not _time(contract.get('observed_at')) <= _time(policy['approved_at']) or
                not _time(contract.get('valid_from')) <= now or
                _time(contract.get('valid_until')) < _time(item['price_valid_until'])):
                raise SpendBlocked('Original published tariff validity commitment required')
        if not re.fullmatch('[a-f0-9]{16}', str(account.get('credential_fingerprint', ''))):
            raise SpendBlocked('Pinned credential fingerprint required')
        if provider in ('gemini', 'bfl'):
            evidence = item.get('top_up_disabled_attestation', {})
            reload = item.get('bounded_auto_reload_attestation')
            if provider == 'gemini' and reload is not None:
                if (reload.get('automatic_top_up_enabled') is not True or not reload.get('reference')
                    or reload.get('billing_account_id') != item.get('billing_account_id')
                    or not re.fullmatch(r'[A-F0-9]{6}-[A-F0-9]{6}-[A-F0-9]{6}',str(item.get('billing_account_id','')))
                    or not _time(reload.get('observed_at')) <= _time(policy['approved_at'])
                    or money(reload.get('reload_amount_usd')) != money('5')
                    or money(reload.get('trigger_balance_usd')) != money('5')
                    or ceiling != money(reload.get('monthly_auto_charge_limit_usd'))
                    or policy.get('credit_only_providers') != ['apify','bfl']):
                    raise SpendBlocked('Verified bounded Gemini reload and credit-only peer providers required')
            elif evidence.get('automatic_top_up_enabled') is not False or not evidence.get('reference') or not _time(evidence.get('observed_at')) <= _time(policy['approved_at']):
                raise SpendBlocked('One-time top-up OFF approval is required; never inferred from metadata')
        if provider == 'gemini' and (account['credit_kind'] != 'none' or money(item.get('credit_limit_usd')) != 0):
            raise SpendBlocked('Gemini automation has no allocated prepaid credit')
        if provider == 'bfl' and (account['credit_kind'] != 'prepaid' or money(item.get('credit_unit_usd')) != money('.01')):
            raise SpendBlocked('Reviewed BFL prepaid conversion required')
        if provider == 'apify' and (account['credit_kind'] != 'free' or account['plan_id'] != 'FREE' or money(item.get('credit_limit_usd')) != money('5')):
            raise SpendBlocked('Only the verified FREE five-dollar recurring grant is supported')
        if provider == 'apify' and (
            sum(key in item for key in APIFY_PIN_KEYS) == 1
            or (apify_pin(item) is None and item.get('actor_build_mode') != 'newest_safe')
            or (apify_pin(item) is not None
                and not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', str(item.get('actor_build_id',''))))
            or (item.get('actor_image_digest') is not None  # Apify stopped reporting image digests on 2026-11-27
                and not re.fullmatch(r'(?:sha256:)?[a-f0-9]{64}',str(item.get('actor_image_digest'))))
            or not re.fullmatch(r'[a-f0-9]{64}',str(item.get('actor_schema_sha256','')))):
            raise SpendBlocked('Approved immutable actor build image and schema required')
        if provider == 'apify' and item.get('actor_build_mode', 'pinned') not in APIFY_BUILD_MODES:
            raise SpendBlocked('Approved immutable actor build image and schema required')
        if provider == 'apify' and 'actor_pricing_terms' in item and (
                not isinstance(item['actor_pricing_terms'], dict)
                or digest(item['actor_pricing_terms']) != item.get('actor_pricing_sha256')):
            raise SpendBlocked('Approved immutable actor build image and schema required')
    return policy


def _known(record):
    return record.get('status') == 'settled' and 'actual_gross_usd' in record and bool(record.get('billing_reference'))


_TOLERATED_KEYS = frozenset({'schema_version', 'held_usd', 'actual_usd', 'overrun_usd', 'month_increase_usd',
                             'limit_usd', 'basis', 'observed_at'})


def _tolerated_overrun(record):
    """The overrun of a shape-valid overrun_tolerated record, or None.

    Shape-valid: exactly the mark's keys, schema 1, held and actual equal the record's own
    max_gross_usd and actual_gross_usd, overrun_usd equal to their difference and above zero (all exact
    Decimal), the record settled and its receipt on the provider-settled-cost basis. It reads one record.
    """
    mark = record.get('overrun_tolerated')
    if not isinstance(mark, dict) or set(mark) != _TOLERATED_KEYS \
            or type(mark['schema_version']) is not int or mark['schema_version'] != 1:
        return None
    if not _known(record) or not isinstance(record.get('usage_receipt'), dict) \
            or record['usage_receipt'].get('accounting_basis') != 'provider_settled_cost':
        return None
    try:
        held, actual = Decimal(str(mark['held_usd'])), Decimal(str(mark['actual_usd']))
        overrun = Decimal(str(mark['overrun_usd']))
        max_gross, actual_gross = money(record['max_gross_usd']), money(record['actual_gross_usd'])
    except (InvalidOperation, ValueError, TypeError, SpendBlocked):
        return None
    if not (held.is_finite() and actual.is_finite() and overrun.is_finite()):
        return None
    if held != max_gross or actual != actual_gross or overrun != actual_gross - max_gross or overrun <= 0:
        return None
    return overrun


def month_spend_increase_usd(ledger):
    """The month's spend increase: the only place the amount compared with 5 USD is summed.

    The overrun_usd of every shape-valid overrun_tolerated record, plus (in 'both_together') the
    in_band_excess_usd of every reservation that is not released. An unknown basis blocks, on every call.
    """
    if MONTHLY_INCREASE_BASIS not in _INCREASE_BASES:
        raise SpendBlocked('Explicit approved automatic policy required')
    total = Decimal('0')
    for record in ledger.get('reservations', {}).values():
        total += _tolerated_overrun(record) or 0
        if MONTHLY_INCREASE_BASIS == 'both_together' and record.get('status') != 'released':
            total += in_band_excess_usd(record)
    return total


def verified_tolerated_overrun(ledger, ident):
    """True when the record's overrun was tolerated and still holds: shape-valid, unflagged, and the
    month's spend increase is at or below the limit."""
    record = ledger.get('reservations', {}).get(ident)
    if not isinstance(record, dict) or _tolerated_overrun(record) is None:
        return False
    if record.get('reconciliation_required') or record.get('reconciliation_reasons') or 'usage_receipt_conflict' in record:
        return False
    return month_spend_increase_usd(ledger) <= TOLERATED_MONTHLY_INCREASE_USD


def owner_spend_notices(ledger):
    """Private notices for the owner (5b): in-band price audits, then tolerated overruns.

    Pure and read-only. A notice carries only what the ledger carries: an audit dict on a provider
    account, an overrun_tolerated mark on a reservation. The result is private; never log or print it.
    Providers and reservation ids are in sorted order. notice_id is stable across refreshes.
    """
    notices = []
    providers = ledger.get('providers', {})
    for provider in sorted(providers):
        audit = providers[provider].get('price_band_audit')
        if isinstance(audit, dict):
            audit = copy.deepcopy(audit)
            notices.append({'kind': 'price_band', 'notice_id': digest({
                'kind': 'price_band', 'provider': provider, 'observed_sha256': audit.get('observed_sha256'),
                'above_approval': audit.get('above_approval')}), 'provider': provider, **audit})
    pointer = providers.get('apify', {}).get('last_good_build')
    history = providers.get('apify', {}).get('last_good_build_history')
    if isinstance(pointer, dict) and isinstance(history, list) and history and history[-1] == pointer:
        # Watch level. The scraper moved to a new build after a good run. One notice per move, stable id.
        notices.append({'kind': 'apify_last_good_build', 'level': 'watch', 'notice_id': digest({
            'kind': 'apify_last_good_build', 'evidence_sha256': pointer.get('evidence_sha256')}),
            'provider': 'apify', **{key: copy.deepcopy(pointer.get(key)) for key in (
                'number', 'id', 'previous_number', 'previous_id', 'moved_at', 'evidence_sha256')}})
    reservations = ledger.get('reservations', {})
    for ident in sorted(reservations):
        record = reservations[ident]
        mark = record.get('overrun_tolerated') if isinstance(record, dict) else None
        if isinstance(mark, dict):
            notices.append({'kind': 'tolerated_overrun', 'notice_id': digest({
                'kind': 'tolerated_overrun', 'reservation_id': ident,
                'billing_reference': record.get('billing_reference')}),
                'reservation_id': ident, **copy.deepcopy(mark)})
    return notices


def cash_exposure(ledger):
    """Expired-cycle unknowns cannot consume a new cycle's free allowance."""
    total = money(ledger.get('cash_spent_before_ledger_usd', '0'))
    for ident, record in ledger.get('reservations', {}).items():
        if record.get('provider') not in ledger['providers']:
            raise SpendBlocked('Unknown provider liability cannot be discarded')
        if (_known(record) and money(record['actual_gross_usd']) > money(record['max_gross_usd'])
                and not verified_tolerated_overrun(ledger, ident)):
            raise SpendBlocked('Confirmed overrun requires reconciliation')
    for provider, account in ledger['providers'].items():
        eligible = money(0)
        for record in ledger.get('reservations', {}).values():
            if record['provider'] != provider:
                continue
            gross = money(record['actual_gross_usd'] if _known(record) else record['max_gross_usd'])
            if record.get('credit_excluded'):
                total += gross
            else:
                eligible += gross
        total += max(money(0), eligible - money(account['credit_baseline_usd']))
    return total


def _confirmed(ledger, provider, *, excluded=False):
    return sum((money(r['actual_gross_usd']) for r in ledger.get('reservations', {}).values()
                if r['provider'] == provider and _known(r) and bool(r.get('credit_excluded')) == excluded), money(0))


def assert_credit_only_funding(ledger, *, now=None):
    """Keep independent reload cash separate from every peer cash liability.

    A credit-only peer cannot borrow the Gemini reload allocation. Retain all
    unknown holds and stop when their verified collateral no longer covers them.
    Unattributed prior cash likewise cannot be assumed to belong to that cap.
    """
    peers = ledger.get('credit_only_providers', [])
    if not peers:
        return
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise SpendBlocked('Credit-only funding requires a timezone-aware current time')
    if money(ledger.get('cash_spent_before_ledger_usd', '0')) > 0:
        raise SpendBlocked('Credit-only funding has unattributed prior cash liability')
    for provider in peers:
        eligible, unresolved = money(0), money(0)
        for record in ledger.get('reservations', {}).values():
            if record.get('provider') != provider:
                continue
            gross = money(record['actual_gross_usd'] if _known(record) else record['max_gross_usd'])
            if record.get('credit_excluded'):
                if gross > 0:
                    raise SpendBlocked('Credit-only provider has an uncollateralized retained liability')
            else:
                eligible += gross
                if not _known(record):
                    unresolved += gross
        if eligible > money(ledger['providers'][provider]['credit_baseline_usd']):
            raise SpendBlocked('Credit-only provider has no remaining verified collateral')
        if provider == 'apify' and unresolved > 0:
            account = ledger['providers'][provider]
            if not _time(account['allowance_starts_at']) <= now < _time(account['allowance_expires_at']):
                raise SpendBlocked('Credit-only provider collateral is outside its verified allowance period')


def _rebind_credential(ledger, provider, account, pinned, fresh, observed_at):
    """Bind a replacement token only to the same verified account, with nothing in flight."""
    token = str(fresh.get('credential_fingerprint', ''))
    verified_account = pinned.get('account_fingerprint')
    if (provider not in REBINDABLE_CREDENTIALS or not re.fullmatch('[a-f0-9]{16}', token)
            or not verified_account or fresh.get('account_fingerprint') != verified_account):
        raise SpendBlocked('Provider metadata or credential binding failed')
    # A request created within the provider's maximum duration may still be in flight under
    # the old token. Older unsettled holds stay reserved at their full bound, bound to the old
    # token (conservative), and need separate reconciliation; they cannot be in flight.
    # The window starts when the request could have reached the provider: the later of creation and
    # submission, and the start POST itself may have taken up to its own timeout to land.
    from .provider_lifecycle import APIFY_START_REQUEST_SECONDS
    in_flight_after = _time(observed_at) - timedelta(
        seconds=int(account['max_request_duration_seconds']) + APIFY_START_REQUEST_SECONDS)
    for record in ledger.get('reservations', {}).values():
        if record.get('provider') != provider or _known(record):
            continue
        created = record.get('created_at')
        if not created:
            raise SpendBlocked('Credential change waits until open requests for this provider settle')
        began = _time(created)
        if record.get('submitted_at'):
            began = max(began, _time(record['submitted_at']))
        if began > in_flight_after:
            raise SpendBlocked('Credential change waits until open requests for this provider settle')
    account.setdefault('credential_rebinds', []).append(
        {'from': account['credential_fingerprint'], 'to': token, 'at': observed_at})
    account['credential_fingerprint'] = token


def prepare_refresh(ledger, policy, observation, *, expected_policy_sha, now, spare_instagram=False):
    """A refresh candidate. With `spare_instagram`, a failed check of Apify closes Apify alone and the rest goes on."""
    options, checking = {'expected_policy_sha': expected_policy_sha, 'now': now}, []
    try:
        return _prepare_refresh(ledger, policy, observation, checking=checking, **options)
    except Exception:  # an answer with a missing part fails in many ways, and none of them confirms the service
        # Only what Apify answered. The month's own limits are checked after the accounts.
        if not spare_instagram or checking != ['apify']:
            raise
    return _prepare_refresh(ledger, policy, observation, closed='apify', **options)


def _prepare_refresh(ledger, policy, observation, *, expected_policy_sha, now, closed=None, checking=None):
    """Fresh authenticated metadata + unchanged approved policy -> pure candidate.

    `checking` names the provider whose answer is being judged, and is empty before and after that. A `closed`
    provider keeps its account and its holds as they are, and the guard refuses it new requests.

    `price_snapshots` are normalized primary-provider tariff observations collected
    by the read-only driver. A changed digest blocks; it never invents a new rate.
    """
    validate_policy(policy, expected_policy_sha, now)
    if ledger.get('automatic_policy_sha256') != expected_policy_sha or ledger.get('automatic_accounting_version') != 1 or ledger.get('schema_version') != 3:
        raise SpendBlocked('Legacy ledger requires separately approved policy installation')
    if money(ledger.get('cash_ceiling_usd')) != money(policy['cash_ceiling_usd']):
        raise SpendBlocked('Ledger cash ceiling differs from approved policy')
    if ledger.get('credit_only_providers', []) != policy.get('credit_only_providers', []):
        raise SpendBlocked('Ledger credit-only funding differs from approved policy')
    if ledger.get('closed_for_rollover') or ledger.get('reconciliation_required'):
        raise SpendBlocked('Frozen or unreconciled ledger cannot refresh')
    assert_credit_only_funding(ledger, now=now)
    observed = _time(observation.get('observed_at'))
    if not timedelta(0) <= now-observed <= timedelta(minutes=5):
        raise SpendBlocked('New authenticated metadata observation required')
    candidate = copy.deepcopy(ledger)
    for provider, pinned in policy['providers'].items():
        account = candidate['providers'][provider]
        if any(account.get(key) != pinned['account'][key] for key in pinned_keys(provider)):
            raise SpendBlocked('Pinned provider identity, tariff or request policy changed')
        if provider == closed:
            since = account.get('unconfirmed', {}).get('since', observation['observed_at'])
            account['unconfirmed'] = {'since': since, 'observed_at': observation['observed_at']}
            continue
        if checking is not None:
            checking[:] = [provider]
        fresh = observation.get(provider, {})
        disabled = set()
        verified = (gemini_metadata_verified(fresh, account['operation_caps_usd']) if provider == 'gemini'
                    else fresh.get('status') == 'metadata_verified')
        if not verified:
            raise SpendBlocked('Provider metadata or credential binding failed')
        if fresh.get('credential_fingerprint') != account['credential_fingerprint']:
            _rebind_credential(candidate, provider, account, pinned, fresh, observation['observed_at'])
        if pinned['price_evidence_mode'] == 'dynamic_snapshot':
            price = observation.get('price_snapshots', {}).get(provider, {})
            if provider == 'apify' and _apify_snapshot_is_its_pricing(pinned, fresh, price, now):
                pass  # The Apify branch below judges these prices against the approved terms.
            elif price.get('sha256') != pinned['price_snapshot_sha256'] or price.get('source_url') != pinned['price_source_url'] or not timedelta(0) <= now-_time(price.get('observed_at')) <= timedelta(hours=24):
                # A provider edits its pricing page without changing rates: compare the rates in effect.
                checker = {'gemini': gemini_rate_review, 'bfl': bfl_rate_excess}.get(provider)
                excess = checker(account, pinned, price, now) if checker else None
                if excess is None:
                    raise SpendBlocked('Primary price snapshot changed, stale or missing')
                if provider == 'gemini':
                    excess, rate_disabled = excess
                    disabled.update(rate_disabled)
                account['price_observed_sha256'] = price['sha256']
                account['price_observed_at'] = price['observed_at']
                if excess:
                    account['price_band_audit'] = {
                        'schema_version': 1, 'tolerance': str(PRICE_TOLERANCE[provider]),
                        'basis': 'policy_approved_rate', 'observed_sha256': price['sha256'],
                        'observed_at': price['observed_at'], 'above_approval': excess}
                else:
                    account.pop('price_band_audit', None)
            else:
                # The pinned hash matched: no rate-only audit trail applies to this refresh.
                account.pop('price_observed_sha256', None)
                account.pop('price_observed_at', None)
                account.pop('price_band_audit', None)
        baseline = money(account['credit_baseline_usd'])
        confirmed = _confirmed(candidate, provider)
        if provider == 'gemini':
            methods = fresh.get('available_required_models', {})
            missing = fresh.get('missing_models')
            missing = missing if isinstance(missing, list) else []
            for op in account['operation_caps_usd']:
                method, model = op.split(':', 1)
                required_method = {'generate_content': 'generateContent', 'embed_content': 'embedContent'}.get(method)
                if not required_method or required_method not in methods.get(model, []):
                    if op not in OPTIONAL_OPERATIONS:
                        raise SpendBlocked('Required exact Gemini model/method unavailable')
                    disabled.add(op)
                elif op in OPTIONAL_OPERATIONS and model in missing:
                    # The report's missing list wins over a method map that still lists the model.
                    disabled.add(op)
            # Private refresh evidence: operations refused before any call until a later refresh.
            if disabled:
                account['disabled_operations'] = sorted(disabled)
            else:
                account.pop('disabled_operations', None)
            observed_credit = money(0)
        elif provider == 'bfl':
            observed_credit = money(fresh.get('balance_credits')) * money(pinned['credit_unit_usd'])
            if baseline > money(pinned['credit_limit_usd']):
                raise SpendBlocked('Immutable prepaid tranche was increased')
        else:
            billing = fresh.get('billing', {}); plan = billing.get('plan', {})
            if (fresh.get('account_fingerprint') != pinned['account_fingerprint'] or
                billing.get('status') != 'verified_included_credit_snapshot' or plan.get('id') != 'FREE' or
                plan.get('isEnabled') is not True or money(plan.get('monthlyBasePriceUsd')) != 0 or
                money(plan.get('monthlyUsageCreditsUsd')) != 5 or billing.get('active_actor_job_count') != 0 or
                billing.get('cycle_matches_limits') is not True or billing.get('usage_matches_limits') is not True or
                not (apify_pinned_build_gone(fresh, pinned, account)
                     or apify_anchor_verified(fresh, pinned, account)
                     or (pinned.get('actor_build_mode', 'pinned') == 'newest_safe'
                         and _newest_ok(fresh.get('newest_build'))))):
                raise SpendBlocked('Apify account, free grant, usage cycle, build or pricing changed')
            # The price: the pinned terms exactly, or (under a policy that records them) within the band of them.
            terms = pinned.get('actor_pricing_terms')
            if digest(fresh.get('pricing')) == pinned['actor_pricing_sha256']:
                review = []
            else:
                review = apify_price_review(terms, fresh.get('pricing'), plan.get('id')) if terms is not None else None
            if review is None:
                raise SpendBlocked('Apify account, free grant, usage cycle, build or pricing changed')
            if terms is not None:
                account['approved_pricing_terms'] = copy.deepcopy(terms)
            else:
                account.pop('approved_pricing_terms', None)
            if review:
                account['price_observed_sha256'] = digest(fresh['pricing'])
                account['price_observed_at'] = observation['observed_at']
                account['price_band_audit'] = {
                    'schema_version': 1, 'tolerance': str(PRICE_TOLERANCE[provider]),
                    'basis': 'policy_approved_rate', 'observed_sha256': account['price_observed_sha256'],
                    'observed_at': account['price_observed_at'], 'above_approval': review}
            else:
                account.pop('price_observed_sha256', None)
                account.pop('price_observed_at', None)
                account.pop('price_band_audit', None)
            cycle = billing['usage_cycle']; start, end = _time(cycle['startAt']), _time(cycle['endAt'])
            if not start <= now < end:
                raise SpendBlocked('Apify cycle not active')
            epoch = cycle['startAt'] + '/' + cycle['endAt']
            observed_credit = money(billing['remaining_included_credit_usd'])
            if observed_credit > 5:
                raise SpendBlocked('Observed free credit exceeds the approved grant')
            if epoch != account.get('allowance_period_id'):
                if start < _time(account['allowance_expires_at']) or start <= _time(account['allowance_starts_at']) or epoch in account.get('automatic_grants', {}):
                    raise SpendBlocked('Apify cycle grant repeated or overlaps prior allowance')
                # Retire only evidence-backed settled rows. Old unknown requests
                # retain their full bound as cash; new credit cannot hide them.
                candidate['cash_spent_before_ledger_usd'] = str(money(candidate.get('cash_spent_before_ledger_usd', '0')) + max(money(0), confirmed-baseline) + _confirmed(candidate, provider, excluded=True))
                removed = []
                for key, record in list(candidate['reservations'].items()):
                    if record['provider'] != provider:
                        continue
                    if _known(record):
                        removed.append(key); del candidate['reservations'][key]
                    else:
                        record['credit_excluded'] = True
                candidate.setdefault('retired_settlement_groups', []).append({'provider': provider, 'period': account.get('allowance_period_id'), 'reservation_ids': removed})
                account.setdefault('automatic_grants', {})[epoch] = str(observed_credit)
                account.update(allowance_period_id=epoch, allowance_starts_at=cycle['startAt'], allowance_expires_at=cycle['endAt'])
                baseline, confirmed = observed_credit, money(0)
        account['remaining_credit_usd'] = str(observed_credit)
        account['credit_baseline_usd'] = str(min(baseline, observed_credit+confirmed))
        account.pop('unconfirmed', None)
        account['automatic_observed_at'] = observation['observed_at']
        account['automatic_observation_sha256'] = digest(observation)
        if provider == 'apify' and pinned.get('actor_build_mode', 'pinned') == 'newest_safe':
            build, build_id, reason = resolve_apify_build(fresh, pinned, account)
            account.update(resolved_build=build, resolved_build_id=build_id, resolved_reason=reason,
                           resolved_observation_sha256=account['automatic_observation_sha256'])
            # A refused start may retry only on an anchor this refresh verified itself.
            anchor = apify_anchor(pinned, account)
            if apify_anchor_verified(fresh, pinned, account):
                account.update(fallback_build=anchor[0], fallback_build_id=anchor[1],
                               fallback_observation_sha256=account['automatic_observation_sha256'])
            else:
                for key in ('fallback_build', 'fallback_build_id', 'fallback_observation_sha256'):
                    account.pop(key, None)
        # Preserve real manual observation timestamps and references exactly.
    if checking is not None:
        checking.clear()
    assert_credit_only_funding(candidate, now=now)
    if cash_exposure(candidate) > money(policy['cash_ceiling_usd']):
        raise SpendBlocked('Retained liabilities exhaust the approved monthly cash ceiling')
    return {'before_sha256': digest(ledger), 'policy_sha256': expected_policy_sha, 'after': candidate}


def prepare_month_handoff(source, policy, observation, *, expected_policy_sha, source_identity, now,
                          spare_instagram=False):
    """One CAS batch freezes old source and creates the absent UTC-month ledger."""
    month_start = now.astimezone(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prior = (month_start-timedelta(seconds=1)).strftime('%Y-%m'); month = month_start.strftime('%Y-%m')
    if any(source_identity.get(k) != v for k,v in TARGET.items()) or source_identity.get('document_id') != prior or not source_identity.get('update_time') or source.get('month') != prior:
        raise SpendBlocked('Immediately preceding exact canonical source revision required')
    _time(source_identity['update_time'])
    destination = prepare_refresh(source, policy, observation, expected_policy_sha=expected_policy_sha, now=now,
                                  spare_instagram=spare_instagram)['after']
    pending = {}
    for key, record in destination.get('reservations', {}).items():
        if _known(record):
            continue
        held = copy.deepcopy(record)
        held.pop('actual_gross_usd', None)
        held.update(status='reserved', origin_month=held.get('origin_month', prior), carried_from_month=prior)
        pending[key] = held
    for provider, account in destination['providers'].items():
        account['credit_baseline_usd'] = str(max(money(0), money(account['credit_baseline_usd'])-_confirmed(destination, provider)))
    destination.update(month=month, budget_window_start=month_start.isoformat(), cash_spent_before_ledger_usd='0', reservations=pending)
    destination['budget_policy_origin_start'] = source.get('budget_policy_origin_start', source['budget_window_start'])
    assert_credit_only_funding(destination, now=now)
    if cash_exposure(destination) > money(policy['cash_ceiling_usd']):
        raise SpendBlocked('Carried unknown liabilities exceed the new-month ceiling')
    identity = digest({'source': source_identity, 'before_sha256': digest(source), 'destination': destination})
    frozen = copy.deepcopy(source)
    frozen.update(closed_for_rollover=True, rollover_target_month=month, automatic_handoff_id=identity)
    destination['automatic_handoff_id'] = identity
    plan = {'schema_version': 1, 'handoff_id': identity, 'source_identity': copy.deepcopy(source_identity),
        'source_before_sha256': digest(source), 'source_after': frozen, 'destination_after': destination,
        'writes': [{'document_id': prior, 'precondition': {'update_time': source_identity['update_time']}, 'after': frozen},
                   {'document_id': month, 'precondition': {'exists': False}, 'after': destination}]}
    plan['plan_sha256'] = digest(plan)
    return plan


def handoff_intent_record(plan):
    """The part of a handoff plan its private intent stores: identity plus each write's exact digest.

    The full plan holds the source ledger twice. A month of holds is about half of Firestore's
    1 MiB document limit, so an intent holding the full plan cannot be written (1 Dec 2026).
    The digests prove the same exact readback as the payloads did.
    """
    verify_handoff_plan(plan)
    record = {'schema_version': 2, 'handoff_id': plan['handoff_id'], 'plan_sha256': plan['plan_sha256'],
              'source_identity': copy.deepcopy(plan['source_identity']),
              'source_before_sha256': plan['source_before_sha256'],
              'source_after_sha256': digest(plan['source_after']),
              'destination_month': plan['destination_after']['month'],
              'destination_after_sha256': digest(plan['destination_after'])}
    record['record_sha256'] = digest(record)
    return record


def verify_handoff_plan(plan):
    """A full plan (schema 1) or an intent record (schema 2) whose own digest still holds."""
    if not isinstance(plan, dict):
        raise SpendBlocked('Month handoff plan digest mismatch')
    key = 'record_sha256' if plan.get('schema_version') == 2 else 'plan_sha256'
    if plan.get(key) != digest({k: v for k, v in plan.items() if k != key}):
        raise SpendBlocked('Month handoff plan digest mismatch')


def handoff_destination_month(plan):
    return plan['destination_month'] if plan.get('schema_version') == 2 else plan['destination_after']['month']


def reconcile_month_handoff(plan, source_readback, destination_readback):
    """Known committed only for both exact owned payloads; never dispatch or retry."""
    verify_handoff_plan(plan)
    if plan.get('schema_version') == 2:
        try:
            same = (digest(source_readback) == plan['source_after_sha256']
                    and digest(destination_readback) == plan['destination_after_sha256'])
        except (TypeError, ValueError):
            same = False
    else:
        same = source_readback == plan['source_after'] and destination_readback == plan['destination_after']
    if not same:
        raise SpendBlocked('Month handoff unknown or divergent; do not redispatch')
    return {'status': 'known_committed', 'handoff_id': plan['handoff_id']}


def admit_usage_receipt(ledger, policy, receipt, *, expected_policy_sha, now):
    """Return an exact candidate for a typed receipt; this is not an invoice.

    Invalid/unowned evidence raises without changing the source. Fully bound
    overruns or conflicting observations instead return the higher known
    liability and reconciliation_required=True. The caller MUST persist that
    candidate before raising outside its ledger transaction; raising inside
    mutate would discard the very evidence that must freeze subsequent work.
    """
    if ledger.get('schema_version') != 3 or ledger.get('automatic_policy_sha256') != expected_policy_sha or ledger.get('automatic_accounting_version') != 1:
        raise SpendBlocked('Legacy holds require explicit usage-accounting policy activation')
    if ledger.get('closed_for_rollover'):
        raise SpendBlocked('Settle only the active carried reservation, never the frozen source')
    if receipt.get('schema_version') != 1 or receipt.get('accounting_policy') != 'provider_usage_v1':
        raise SpendBlocked('Unknown usage receipt policy')
    key = receipt.get('reservation_id'); original = ledger.get('reservations', {}).get(key)
    if not original:
        raise SpendBlocked('Usage receipt must identify an existing reservation')
    # Completion uses the policy that admitted this bounded request, rather than
    # requiring enough lifetime to start another full request at completion.
    validate_policy(policy, expected_policy_sha, _time(original['created_at']))
    provider = original['provider']; account = ledger['providers'][provider]
    if any(account.get(k) != policy['providers'][provider]['account'][k] for k in pinned_keys(provider)) or original['operation'] not in account['operation_caps_usd']:
        raise SpendBlocked('Usage receipt policy changed after reservation')
    for field in ('provider', 'operation', 'credential_fingerprint', 'provider_request_id', 'request_sha256'):
        expected = account['credential_fingerprint'] if field == 'credential_fingerprint' else original.get(field)
        if not expected or receipt.get(field) != expected:
            raise SpendBlocked('Usage receipt request or credential binding mismatch')
    if receipt.get('accounting_basis') not in ('provider_settled_cost', 'conservative_response_usage') or not re.fullmatch('[a-f0-9]{64}', str(receipt.get('evidence_sha256', ''))):
        raise SpendBlocked('Typed authenticated usage evidence required')
    observed = _time(receipt.get('observed_at'))
    if not _time(original.get('submitted_at', original['created_at'])) <= observed <= now or now-observed > timedelta(hours=24):
        raise SpendBlocked('Usage receipt timestamp outside request window')
    amount = money(receipt.get('accounted_gross_usd'))
    for other, record in ledger['reservations'].items():
        if other != key and record.get('provider') == provider and record.get('provider_request_id') == receipt['provider_request_id']:
            raise SpendBlocked('Provider response already belongs to another reservation')
    candidate = copy.deepcopy(ledger); record = candidate['reservations'][key]
    reference = 'provider_usage_v1:' + digest({k:v for k,v in receipt.items() if k != 'observed_at'})
    conflict = _known(record) and (record.get('billing_reference') != reference or money(record['actual_gross_usd']) != amount)
    prior_amount = money(record['actual_gross_usd']) if _known(record) else None
    if conflict:
        earlier = record.get('usage_receipt_conflict', {})
        record['usage_receipt_conflict'] = {
            'first_receipt': copy.deepcopy(earlier.get('first_receipt', record.get('usage_receipt'))),
            'first_billing_reference': earlier.get('first_billing_reference', record['billing_reference']),
            'first_accounted_gross_usd': earlier.get('first_accounted_gross_usd', str(prior_amount)),
            'latest_receipt': copy.deepcopy(receipt),
        }
        # A conflicting re-observation is never tolerated: drop an earlier admission's mark too.
        record.pop('overrun_tolerated', None)
    # Never replace stronger known liability/evidence with a smaller or merely
    # different re-observation. Keep the original admission cap for inspection.
    if prior_amount is None or amount > prior_amount or not conflict:
        record.update(status='settled', actual_gross_usd=str(amount), billing_reference=reference,
                      usage_receipt=copy.deepcopy(receipt))
    overrun = money(record['actual_gross_usd']) > money(record['max_gross_usd'])
    tolerated = False
    if (overrun and not conflict and receipt['accounting_basis'] == 'provider_settled_cost'
            and not record.get('reconciliation_required') and not record.get('reconciliation_reasons')):
        # A provider-settled charge above its hold settles while the month's spend increase stays at or
        # below the limit (M2). Count the month with this record settled but not yet marked, so a
        # re-observation does not count it twice; then check the ceiling and credit bounds on the
        # marked candidate. Any failure, the month count included, removes the mark and falls through
        # to the freeze below, because raising here would discard the evidence the caller must persist.
        record.pop('overrun_tolerated', None)
        extra = money(record['actual_gross_usd']) - money(record['max_gross_usd'])
        try:
            total = month_spend_increase_usd(candidate) + extra
            if total <= TOLERATED_MONTHLY_INCREASE_USD:
                record['overrun_tolerated'] = {'schema_version': 1, 'held_usd': record['max_gross_usd'],
                    'actual_usd': record['actual_gross_usd'], 'overrun_usd': str(extra),
                    'month_increase_usd': str(total), 'limit_usd': str(TOLERATED_MONTHLY_INCREASE_USD),
                    'basis': MONTHLY_INCREASE_BASIS, 'observed_at': receipt['observed_at']}
                assert_credit_only_funding(candidate, now=now)
                if cash_exposure(candidate) > money(policy['cash_ceiling_usd']):
                    raise SpendBlocked('Retained liabilities exhaust the approved monthly cash ceiling')
                tolerated = True
        except SpendBlocked:
            record.pop('overrun_tolerated', None)
    if conflict or (overrun and not tolerated):
        candidate['reconciliation_required'] = True
        record['reconciliation_required'] = True
        reasons = set(record.get('reconciliation_reasons', []))
        if conflict:
            reasons.add('usage_receipt_conflict')
        if overrun:
            reasons.add('usage_receipt_overrun')
        record['reconciliation_reasons'] = sorted(reasons)
    return candidate


def gemini_usage_receipt(reservation_id, reservation, response, *, credential_fingerprint, observed_at, request_sha256, policy):
    """Conservative standard-token charge from the SAME authenticated SDK response.

    The caller binds responseId before admission. The admitted input bound is
    retained (including image floors); only provably unused output is released.
    Missing/extra modality or tool usage cannot produce a receipt.
    Every priced model: billed prompt tokens above the admitted figure settle, booked as billed, when the reply
    is text-only, identified, within the input ceiling and output cap, and costs at most the hold; else they freeze.
    """
    operation = reservation['operation']; method, model = operation.split(':', 1)
    limits = policy['providers']['gemini']['account']['request_limits'][operation]
    if method != 'generate_content' or response.get('modelVersion') not in limits['allowed_response_model_versions']:
        raise SpendBlocked('Gemini response model version not pinned')
    usage = response.get('usageMetadata', {})
    counts = {}
    for field in ('promptTokenCount','candidatesTokenCount','totalTokenCount'):
        if field == 'candidatesTokenCount' and field not in usage:
            # A reply that spent its output on thinking can leave the candidates out. The documented total is prompt + tool-use
            # prompt + thoughts + candidates, so the total check below takes it as 0 only when the total is prompt + thoughts.
            counts[field] = 0
            continue
        if type(usage.get(field)) is not int or usage[field] < 0:
            raise SpendBlocked('Complete authenticated Gemini usage counts required')
        counts[field] = usage[field]
    for field in ('thoughtsTokenCount','toolUsePromptTokenCount','cachedContentTokenCount'):
        value = usage.get(field, 0)
        if type(value) is not int or value < 0:
            raise SpendBlocked('Invalid Gemini usage count')
        counts[field] = value
    if counts['toolUsePromptTokenCount'] or counts['cachedContentTokenCount'] > counts['promptTokenCount'] or counts['totalTokenCount'] != counts['promptTokenCount']+counts['candidatesTokenCount']+counts['thoughtsTokenCount']:
        raise SpendBlocked('Unpriced tool use or inconsistent Gemini usage')
    output = counts['candidatesTokenCount']+counts['thoughtsTokenCount']
    context = reservation['request_context']
    # A hold records the rates it was charged at; a hold made before the band records none.
    def rate(key):
        return money(context.get(key, limits[key]))
    over = counts['promptTokenCount'] - context['admitted_input_tokens']
    details = usage.get('candidatesTokensDetails', [])
    text_identified = bool(response.get('responseId')) and isinstance(details, list) and all(
        isinstance(item, dict) and item.get('modality') == 'TEXT' for item in details)
    # A model can bill prompt tokens countTokens cannot see: such a reply settles while its billed cost stays inside the hold.
    overage_settles = (over > 0 and output <= context['max_output_tokens']
        and text_identified and type(limits.get('max_input_tokens')) is int
        and counts['promptTokenCount'] <= limits['max_input_tokens']
        and (money(counts['promptTokenCount'])*rate('input_token_usd_per_million')
             + money(output)*rate('output_token_usd_per_million'))/1000000 <= money(reservation['max_gross_usd']))
    if (over > 0 and not overage_settles) or output > context['max_output_tokens']:
        raise SpendBlocked('Gemini usage exceeds admitted token shape')
    if not response.get('responseId') or any(item.get('modality') != 'TEXT' for item in usage.get('candidatesTokensDetails', [])):
        raise SpendBlocked('Typed text-only Gemini response identity required')
    input_rate, output_rate = rate('input_token_usd_per_million'), rate('output_token_usd_per_million')
    # Booked at the admitted figure, or at the billed prompt tokens when they are above it.
    amount = (money(max(counts['promptTokenCount'], context['admitted_input_tokens']))*input_rate + money(output)*output_rate)/1000000
    receipt = {'schema_version': 1, 'accounting_policy': 'provider_usage_v1', 'reservation_id': reservation_id,
        'provider': 'gemini', 'operation': operation, 'credential_fingerprint': credential_fingerprint,
        'provider_request_id': response['responseId'], 'request_sha256': request_sha256, 'observed_at': observed_at,
        'accounted_gross_usd': str(amount), 'accounting_basis': 'conservative_response_usage',
        'evidence_sha256': digest({'response_id': response['responseId'], 'model': response['modelVersion'], 'usage': usage, 'request_context': context})}
    if overage_settles:
        receipt['prompt_tokens_over_admitted'] = over
    return receipt


EMBEDDING_COMPLETION_OPERATIONS = frozenset({'embed_content:gemini-embedding-001', 'embed_content:gemini-embedding-2'})


def gemini_embedding_receipt(reservation_id, reservation, response, *, credential_fingerprint, observed_at, request_sha256):
    """Known completed embedding: book the FULL admitted cap, not invented usage.

    The pinned SDK drops REST token usage. Counted-input evidence and a valid
    typed result can therefore retire a fulfilled conservative cap only under
    the separately approved provider_usage_v1 policy; no in-month credit is
    released. A local response digest is explicitly not a provider request ID.
    """
    if reservation.get('operation') not in EMBEDDING_COMPLETION_OPERATIONS:
        raise SpendBlocked('Embedding completion policy covers only embedding-001')
    context = reservation.get('request_context', {})
    if type(context.get('counted_input_tokens')) is not int or context['counted_input_tokens'] < 0:
        raise SpendBlocked('Bounded embedding input-count evidence required')
    embeddings = response.get('embeddings')
    if not isinstance(embeddings, list) or not embeddings or len(embeddings) != context.get('embedding_input_count'):
        raise SpendBlocked('Complete typed embedding response required')
    for embedding in embeddings:
        values = embedding.get('values') if isinstance(embedding, dict) else None
        if not isinstance(values, list) or not values or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
            raise SpendBlocked('Finite typed embedding vectors required')
    evidence = digest({'reservation_id': reservation_id, 'request_sha256': request_sha256, 'context': context, 'response': response})
    response_identity = 'local-response-sha256:' + evidence
    return {'schema_version': 1, 'accounting_policy': 'provider_usage_v1', 'reservation_id': reservation_id,
        'provider': 'gemini', 'operation': reservation['operation'], 'credential_fingerprint': credential_fingerprint,
        'provider_request_id': response_identity, 'request_id_kind': 'local_response_digest',
        'request_sha256': request_sha256, 'observed_at': observed_at,
        'accounted_gross_usd': str(money(reservation['max_gross_usd'])),
        'accounting_basis': 'conservative_response_usage', 'evidence_sha256': evidence}
