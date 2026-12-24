#!/usr/bin/env python3
"""Read canonical application and provider metadata without publishing or spending."""
from __future__ import annotations

from calendar import monthrange
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
import logging
import math
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
from scripts.check_runtime_configuration import configuration_errors
from scripts.prepare_cloud_rehearsal import NIGHT_USD
from scripts.provider_preflight import inspect_unsplash
from src.cloud_identity import in_cloud_job
from src.spend import ledger_fold
from src.state_store import get_state_store
from src.zeitgeist import intake
from src.zeitgeist.automatic_spend import cash_exposure, money
from src.zeitgeist.automatic_spend_runtime import (
    PrivateFirestoreStore, _FoldedMonth, maintain_spend_control, observe_provider_metadata,
)
from src.zeitgeist.publication import verify_current_pulse, verify_publication_bundle
from src.zeitgeist.owner_reasons import TRANSIENT_SPEND_CODES, public_error_type, public_spend_code
from src.zeitgeist.spend_guard import SpendBlocked


PROVIDER_HOSTS = {
    'api.apify.com': 'apify',
    'generativelanguage.googleapis.com': 'gemini',
    'api.bfl.ai': 'bfl',
    'api.unsplash.com': 'unsplash',
}
# Anonymous public pricing pages read while the spend plan is checked.
PUBLIC_TARIFF_HOSTS = {
    'ai.google.dev': 'gemini',
    'aistudio.google.com': 'gemini',
    'bfl.ai': 'bfl',
}
PROVIDERS = tuple(PROVIDER_HOSTS.values())
# Every step a blocked run can name. The spend plan calls the three provider steps, then resumes.
STAGES = ('owner_guard', 'configuration', 'policy_pin', 'credentials', 'state_store', 'publication',
          'spend_plan', 'provider_metadata', 'unsplash_metadata', 'provider_status')
_BaseClient = httpx.Client
# An edition starts at 3:47 in New York, so by this hour of the UTC day it is out and paid.
EDITION_OUT_HOUR = 10
MOST_SPARE = 3


class ProviderReadLog:
    """Allowlisted record of each provider metadata request: name, status, outcome.

    Records are built only from fixed vocabularies and an integer status, never from
    URLs, headers, bodies or exception text, so they are safe to print on a public runner.
    """

    def __init__(self):
        self.records = []

    def note(self, request, response=None, error=None):
        host = request.url.host
        provider = PROVIDER_HOSTS.get(host) or PUBLIC_TARIFF_HOSTS.get(host)
        if provider is None:
            return
        tariff = host in PUBLIC_TARIFF_HOSTS
        validate = request.method == 'POST' and request.url.path.endswith('/validate-input')
        status = response.status_code if response is not None else None
        if response is None:
            outcome = ('timeout' if isinstance(error, httpx.TimeoutException)
                       else 'transport_error' if isinstance(
                           error, (httpx.NetworkError, httpx.RemoteProtocolError))
                       else 'request_error')
        elif 200 <= status < 300:
            outcome = 'ok' if tariff or self._well_formed(provider, response) else 'invalid_response'
        elif tariff and 300 <= status < 400:
            outcome = 'redirect'  # the pricing reader checks the target itself
        elif validate and status == 400:
            outcome = 'expected_rejection'  # Apify rejecting the legacy field is the contract
        else:
            outcome = 'http_error'
        self.records.append(dict(
            event='provider_metadata_read', provider=provider,
            read='public_tariff' if tariff else 'validate_input' if validate else 'metadata',
            http_status=status if isinstance(status, int) and 100 <= status <= 599 else None,
            outcome=outcome))

    @staticmethod
    def _well_formed(provider, response):
        try:
            body = json.loads(response.text)
        except Exception:
            return False
        return isinstance(body, list) if provider == 'unsplash' else True

    def lines(self):
        """One JSON line per request, grouped by provider; unreached providers listed once."""
        out = []
        for provider in PROVIDERS:
            mine = [r for r in self.records if r['provider'] == provider] or [dict(
                event='provider_metadata_read', provider=provider, read='metadata',
                http_status=None, outcome='not_reached')]
            out.extend(json.dumps(r, sort_keys=True) for r in mine)
        return out


def recording_client_class(log):
    """An httpx.Client that records every provider request without altering its result."""
    class RecordingClient(_BaseClient):
        def send(self, request, **kwargs):
            try:
                response = super().send(request, **kwargs)
            except BaseException as exc:
                _safely(log.note, request, error=exc)
                raise
            _safely(log.note, request, response=response)
            return response
    return RecordingClient


def _safely(function, *args, **kwargs):
    try:
        function(*args, **kwargs)
    except Exception:
        pass  # logging must never change the probe result


class ReadOnlySpendStore:
    """Expose only reads, even if a future controller accidentally tries to write."""
    def __init__(self, store):
        self._store = store

    def read(self, document_id):
        return self._store.read(document_id)

    def commit(self, writes):
        raise RuntimeError('Read-only readiness cannot commit')


def public_reason(error):
    """The fixed public code or exception type for a failure, never its message."""
    try:
        if isinstance(error, SpendBlocked):
            # A provider outage raises with the credential-check message; its class names the real cause.
            transient = getattr(type(error), 'transient_code', None)
            return {'code': transient if transient in TRANSIENT_SPEND_CODES else public_spend_code(error)}
        return {'error_type': public_error_type(error)}
    except Exception:
        return {'error_type': 'UnexpectedError'}


def month_fill(store, now) -> dict:
    """How full this month's spending record is, in percent of what one Firestore document can hold. A full one stops the edition.
    Nothing is said when it can't be read: the probe's own answer never depends on this."""
    month = now.astimezone(timezone.utc).strftime('%Y-%m')
    try:
        snapshot = store.read(month)
        document = snapshot.to_dict()
        if isinstance(snapshot, _FoldedMonth):
            document = ledger_fold.fold(document)
        size, entries = ledger_fold.measure(month, document, ledger_fold.EXEMPT)
        return {'spend_record_percent': math.ceil(100 * max(size / 1_048_576, entries / 40_000))}
    except Exception:
        return {}


def spare_nights(ledger, month, now) -> dict:
    """How many paid nights the month's cash limit could carry beside every edition still to come, each at what a rehearsal keeps free
    for it (NIGHT_USD). The picture service's credit isn't looked at. It stops at MOST_SPARE, because the log is public and a higher count would say
    more of what the month has cost. Nothing is said when it can't be told, as in month_fill."""
    try:
        day = now.astimezone(timezone.utc)
        if day.strftime('%Y-%m') != month:
            return {}
        to_come = monthrange(day.year, day.month)[1] - day.day + (day.hour < EDITION_OUT_HOUR)
        free = money(ledger['cash_ceiling_usd']) - cash_exposure(ledger)
        return {'month_spare_nights': min(MOST_SPARE, max(0, int(free / NIGHT_USD) - to_come))}
    except Exception:
        return {}


def probe(env, *, root=ROOT, now=None, stage=lambda name: None):
    """Return the fill of the month's spending record, up to three nights that its limit could carry beside the editions,
    whether the night would go without Instagram, and no other private data.
    Any other failed dependency fails the entire probe.

    `stage` is called with each name in STAGES as the probe reaches that step.
    """
    stage('owner_guard')
    repository = env.get('GITHUB_REPOSITORY')
    owner_dispatch = (env.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
                      and env.get('GITHUB_ACTOR') == 'Siyuan-Zhu')
    # The evening canary is the only scheduled caller; it is identified by its
    # own workflow file in the same repository, never by the (variable) actor.
    canary_schedule = (env.get('GITHUB_EVENT_NAME') == 'schedule'
                       and env.get('GITHUB_WORKFLOW_REF', '').startswith(
                           f'{repository}/.github/workflows/provider_canary.yml@'))
    # Only the owner's Google project starts the engine's job there.
    if (not (owner_dispatch or canary_schedule or in_cloud_job(env))
            or repository not in {
                'Siyuan-Zhu/readme-live-sandbox', 'Siyuan-Zhu/Siyuan-Zhu'}):
        raise RuntimeError('Owner manual dispatch required')
    stage('configuration')
    if configuration_errors(env, daily=True, visitor=not in_cloud_job(env)):   # the visitors' votes stay with GitHub, and so does their salt
        raise RuntimeError('Incomplete reviewed configuration')
    stage('policy_pin')
    if not re.fullmatch('[a-f0-9]{64}', env.get('SPEND_POLICY_SHA256', '')):
        raise RuntimeError('Pinned policy required')
    stage('credentials')
    for name in ('GEMINI_API_KEY', 'BFL_API_KEY', 'APIFY_TOKEN', 'UNSPLASH_ACCESS_KEY'):
        if not env.get(name):
            raise RuntimeError('Provider credential required')

    stage('state_store')
    # Explicit factory mode refuses checkout fallback and performs no mirrors.
    store = get_state_store(repo_root=root, backend='firestore',
                            collection_prefix=env.get('FIRESTORE_COLLECTION_PREFIX', ''))
    if not store.canonical_only:
        raise RuntimeError('Canonical-only store required')
    projection = store.canonical_projections(write_mirrors=False)
    stage('publication')
    manifest = verify_publication_bundle(root, require_manifest=True,
                                         require_current_pulse=True)
    pulse = projection['zeitgeist_state.json']
    verify_current_pulse(pulse, manifest)
    if pulse.get('publication_id') != manifest['publication_id']:
        raise RuntimeError('Canonical publication identity mismatch')

    spare = {'spare_instagram': True} if intake.without_instagram(env) else {}

    def observer(policy, observed_now):
        stage('provider_metadata')
        report = observe_provider_metadata(policy, env, observed_now, **spare)
        stage('unsplash_metadata')
        with httpx.Client(timeout=20, follow_redirects=False) as client:
            report['unsplash'] = inspect_unsplash(client, env['UNSPLASH_ACCESS_KEY'])
        stage('provider_status')
        if any(report.get(provider, {}).get('status') != 'metadata_verified'
               for provider in ('gemini', 'bfl', 'unsplash', *(() if spare else ('apify',)))):
            raise RuntimeError('Provider metadata unavailable')
        stage('spend_plan')
        return report

    stage('spend_plan')
    spend_store = ReadOnlySpendStore(PrivateFirestoreStore())
    now = now or datetime.now(timezone.utc)
    result = maintain_spend_control(spend_store, expected_policy_sha=env['SPEND_POLICY_SHA256'], observer=observer,
                                    now=now, apply=False, **spare)
    # Pending handoff recovery must not be presented as readiness to dispatch.
    if result.status != 'planned':
        raise RuntimeError('Accounting requires reconciliation')
    return {**month_fill(spend_store, now), **spare_nights(result.plan.get('after') or result.plan.get('destination_after'), result.month, now),
            **({'without': 'instagram'} if result.instagram_closed() else {})}


def main():
    status = 'blocked'
    told = {}
    reached = [STAGES[0]]
    log = ProviderReadLog()
    previous_logging = logging.root.manager.disable
    original_client = httpx.Client
    try:
        logging.disable(logging.CRITICAL)
        # Neither dependency prints nor raw exceptions may reach a public runner.
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            httpx.Client = recording_client_class(log)
            told = probe(os.environ, stage=reached.append) or {}
        status = 'ready'
    except BaseException as error:
        told = dict(public_reason(error), stage=reached[-1] if reached[-1] in STAGES else 'unknown')
    finally:
        httpx.Client = original_client
        logging.disable(previous_logging)
    # Printed outside the suppression above; only allowlisted records, then the summary.
    for line in log.lines():
        print(line)
    print(json.dumps({'status': status, 'mode': 'read_only',
                      'paid_calls': 0, 'ledger_writes': 0, **told}, sort_keys=True))
    return 0 if status == 'ready' else 2


if __name__ == '__main__':
    raise SystemExit(main())
