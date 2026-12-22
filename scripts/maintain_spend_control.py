#!/usr/bin/env python3
"""Maintain an installed approved private ledger; default is read-only planning."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from decimal import Decimal
from io import StringIO
import json
import logging
import math
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.zeitgeist.automatic_spend_runtime import (
    PrivateFirestoreStore, TransientProviderRead, maintain_spend_control, observe_provider_metadata,
)
from src.zeitgeist import intake, owner_alert
from src.zeitgeist.owner_reasons import public_error_type, public_spend_code
from src.zeitgeist.spend_guard import SpendBlocked
from src.zeitgeist.public_tariff_http import TransientPublicRead, validate_retry_not_before
from scripts.promote_release_state import _private_write

ROOT = Path(__file__).resolve().parents[1]
OBSERVATION_KEYS = frozenset({'schema_version','observed_at','mode','metadata_ok','gemini','bfl','apify','price_snapshots'})
PROVIDER_KEYS = frozenset({'status','http_status','transport_error','credential_fingerprint','account_fingerprint',
    'billing','billing_status','free_tier_verified','inference_performed','required_models',
    'available_required_models','missing_models','balance_credits','cash_allowance_verified',
    'auto_topup_status','credit_expiry_status','tariff_status','generation_performed','request_made',
    'observed_default_build','configured_build','build_pin_verified','build_id','image_digest',
    'required_input_fields','username_contract_verified','input_validation','pricing','actor_started',
    'input_schema_sha256','pinned_build_missing','newest_build','build_contract_ok'})
OMIT_KEYS = frozenset({'error','errors','message','detail','body','body_utf8','raw','raw_body',
    'headers','request','response','authorization','cookie','prompt','contents','policy','env'})


def public_failure(error):
    """No exception message or provider-supplied dynamic field leaves this CLI."""
    if isinstance(error,SpendBlocked):
        return {'code':public_spend_code(error)}
    return {'code':'maintenance-unavailable','error_type':public_error_type(error)}


def _secrets(env):
    return sorted({value for name,value in env.items() if isinstance(value,str) and value
        and any(part in name.upper() for part in ('TOKEN','SECRET','API_KEY','PASSWORD','CREDENTIAL','PRIVATE_KEY'))},key=len,reverse=True)


def _safe_value(value,secrets,depth=0):
    if depth>20:return '[omitted]'
    if isinstance(value,dict):
        return {_safe_value(str(key),secrets,depth+1):_safe_value(child,secrets,depth+1)
            for key,child in value.items() if str(key).casefold() not in OMIT_KEYS}
    if isinstance(value,(list,tuple)):
        return [_safe_value(child,secrets,depth+1) for child in value[:4096]]
    if isinstance(value,str):
        for secret in secrets:value=value.replace(secret,'[redacted]')
        return value
    if isinstance(value,Decimal):return str(value)
    if isinstance(value,float) and not math.isfinite(value):return '[omitted]'
    if value is None or type(value) in (bool,int,float):return value
    return '[omitted]'


def safe_observation(value,secrets):
    if not isinstance(value,dict):return {'status':'observation-unavailable'}
    selected={key:child for key,child in value.items() if key in OBSERVATION_KEYS}
    for provider in ('gemini','bfl','apify'):
        if isinstance(selected.get(provider),dict):
            selected[provider]={key:child for key,child in selected[provider].items() if key in PROVIDER_KEYS}
    return _safe_value(selected,secrets)


@contextmanager
def recorded_observations(report,secrets):
    """Capture returned metadata only, never request arguments or policy objects."""
    from scripts import provider_preflight
    from src.zeitgeist import bfl_tariff,gemini_tariff
    preflight=provider_preflight.run_preflight
    bfl=bfl_tariff.observe_bfl_flux3_tariff
    gemini=gemini_tariff.observe_gemini_tariff
    def metadata(*args,**kwargs):
        value=preflight(*args,**kwargs)
        report['observations']['provider_preflight']=safe_observation(value,secrets)
        return value
    def tariff(original,provider):
        def capture(*args,**kwargs):
            value=original(*args,**kwargs)
            report['observations'].setdefault('price_snapshots',{})[provider]=_safe_value(
                {key:value[key] for key in ('source_url','observed_at','sha256','contract','source_body_sha256') if key in value},secrets)
            return value
        return capture
    with patch.object(provider_preflight,'run_preflight',metadata), \
         patch.object(bfl_tariff,'observe_bfl_flux3_tariff',tariff(bfl,'bfl')), \
         patch.object(gemini_tariff,'observe_gemini_tariff',tariff(gemini,'gemini')):
        yield


class _WriteObservedStore:
    """Track attempted accounting commits before delegating; never retry them."""
    def __init__(self, store):
        self.store, self.write_attempts = store, 0
    def read(self, document_id):
        return self.store.read(document_id)
    def commit(self, writes):
        self.write_attempts += 1
        return self.store.commit(writes)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Apply only a previously approved installed policy")
    parser.add_argument('--private-report',type=Path,help='Private diagnostics outside the checkout; never prints observation data')
    args = parser.parse_args(argv)
    report={'schema_version':1,'status':'pending','stage':'planning_or_commit',
        'mode':'apply' if args.apply else 'plan_only','observations':{}}
    path=None;created=False;summary=None;store=None;temporary=False
    secrets=_secrets(os.environ)
    held={}  # in-memory only: the installed policy and the raw preflight report
    spare={'spare_instagram':True} if intake.without_instagram() else {}
    def observer(policy,now):
        held['policy']=policy
        report['stage']='observing'
        if path is None:
            value=observe_provider_metadata(policy,os.environ,now,**spare)
        else:
            with recorded_observations(report,secrets):
                value=observe_provider_metadata(policy,os.environ,now,**spare)
            report['observations']['combined']=safe_observation(value,secrets)
        report['stage']='planning_or_commit'
        return value
    try:
        if args.private_report is not None:
            candidate=args.private_report.resolve()
            if args.private_report.is_symlink() or candidate.is_relative_to(ROOT):
                raise PermissionError('Private diagnostics require an external private path')
            path=candidate
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            _private_write(path,report,exclusive=True)
            created=True
        previous_logging=logging.root.manager.disable
        try:
            logging.disable(logging.CRITICAL)
            with ExitStack() as stack:
                if args.apply:held['capture']=stack.enter_context(owner_alert.captured_preflight())
                stack.enter_context(redirect_stdout(StringIO()))
                stack.enter_context(redirect_stderr(StringIO()))
                store = _WriteObservedStore(PrivateFirestoreStore())
                result = maintain_spend_control(store,
                    expected_policy_sha=os.environ.get("SPEND_POLICY_SHA256", ""), apply=args.apply,
                    observer=observer, **spare)
        finally:
            logging.disable(previous_logging)
        summary=result.public_status()
        if args.apply:
            _tell_owner_about_the_apify_build(result)
            _tell_owner_about_an_apify_price_rise(result)
            _tell_owner_instagram_is_closed(result,held)
    except BaseException as error:
        now = datetime.now(timezone.utc)
        summary={'status':'blocked','operation':'maintenance',
                 'month':now.strftime('%Y-%m'),**public_failure(error)}
        if (isinstance(error, (TransientPublicRead, TransientProviderRead)) and report['stage']=='observing'
                and store is not None and store.write_attempts == 0):
            try:
                validate_retry_not_before(error.retry_not_before, now=now)
            except (ValueError, TypeError):
                pass  # A malformed/expired classification never authorizes a retry.
            else:
                temporary=True
                summary.update(code=error.transient_code, retryable=True,
                               retry_not_before=error.retry_not_before)
        if args.apply:
            try:
                raw=os.environ.get('ZEITGEIST_RUN_STARTED_AT','')
                try:
                    started=datetime.fromisoformat(raw.replace('Z','+00:00')) if raw else None
                    if started is not None and started.tzinfo is None:started=started.replace(tzinfo=timezone.utc)
                except (ValueError,TypeError):
                    started=None
                capture=held.get('capture')
                sub_cause,details=owner_alert.sub_cause_from_observation(
                    getattr(capture,'report',None),held.get('policy'))
                owner_alert.notify(stage='spend_maintenance',code=summary.get('code'),
                    error_type=summary.get('error_type'),sub_cause=sub_cause,details=details,
                    started_at=started,root=ROOT)
            except BaseException:
                pass
    finally:
        if summary is not None:
            report.update(status=summary['status'],public_diagnostics={key:summary[key]
                for key in ('code','error_type') if key in summary})
        if path is not None and created:
            try:_private_write(path,report)
            except BaseException:
                summary={'status':'blocked','operation':'maintenance',
                    'month':datetime.now(timezone.utc).strftime('%Y-%m'),
                    'code':'private-report-unavailable','error_type':'OSError'}
    print(json.dumps(summary,sort_keys=True))
    if summary['status']!='blocked': return 0
    return 75 if temporary and summary.get('retryable') is True else 2


APIFY_BUILD_ALERT_CODES = {'apify_newer_build_input_changed': 'apify-newer-build-input-changed',
                           'apify_newer_build_unavailable': 'apify-newer-build-unavailable',
                           'apify_pinned_build_missing': 'apify-pinned-build-missing'}


def _tell_owner_about_the_apify_build(result):
    """After a successful refresh that ran on the Apify pin instead of a newer build: one review alert. Never raises."""
    try:
        if getattr(result, 'status', None) != 'refreshed':
            return
        reason = result.plan['after']['providers']['apify'].get('resolved_reason')
        code = APIFY_BUILD_ALERT_CODES.get(reason)
        if code is not None:
            # No root: this review alert must not write the alerted marker, or a later failure would stay silent.
            owner_alert.notify(stage='spend_maintenance', code=code)
    except BaseException:
        pass



def _tell_owner_about_an_apify_price_rise(result):
    """After a successful refresh that accepted an Apify price within the 30% band: one review alert.

    Never raises. Like the build alert it writes no marker, so it never silences a later failure alert.
    """
    try:
        if getattr(result, 'status', None) != 'refreshed':
            return
        if result.plan['after']['providers']['apify'].get('price_band_audit'):
            owner_alert.notify(stage='spend_maintenance', code='apify-price-in-band')
    except BaseException:
        pass


def _tell_owner_instagram_is_closed(result, held):
    """On the first night whose check closed the Instagram service: one private mail. Never raises, writes no marker."""
    try:
        closed = result.instagram_closed()
        if closed and closed['since'] == closed['observed_at']:
            sub_cause, details = owner_alert.sub_cause_from_observation(
                getattr(held.get('capture'), 'report', None), held.get('policy'))
            owner_alert.notify(stage='spend_maintenance', code='instagram-unconfirmed',
                               sub_cause=sub_cause, details=details)
    except BaseException:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
