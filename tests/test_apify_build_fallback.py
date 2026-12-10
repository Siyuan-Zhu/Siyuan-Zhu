"""When Apify deletes the scraper build the spend policy pins, the run uses the actor's current build.

The fallback applies only when the pinned build's own record answers 404, and only to a latest build that is
SUCCEEDED and passes the same input contract as the pin. Anything else fails closed with its own code.
"""
import json
from datetime import datetime

import httpx
import pytest

from scripts import maintain_spend_control as maintenance, provider_preflight
from scripts.provider_preflight import run_preflight
from src.zeitgeist import automatic_spend as auto, owner_alert, owner_reasons
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_automatic_spend import NOW as SPEND_NOW, fixtures, refresh
from tests.test_provider_preflight import NOW, provider_client

PIN = '0.0.648'
PIN_ID = 'pinned-build-id'
LATEST = '0.0.711'
LATEST_ID = 'default-build-id'     # the id provider_client() gives the actor's tagged latest build
B1 = 'automatic-provider-metadata-or-credential-binding-failed'
ENV = {'APIFY_TOKEN': 'DO_NOT_DISCLOSE', 'APIFY_INSTAGRAM_BUILD': PIN, 'APIFY_INSTAGRAM_BUILD_ID': PIN_ID}


def not_found():
    return httpx.Response(404, json={'error': {'type': 'record-not-found', 'message': 'Build was not found'}})


def deleted_pin(*, latest_status='SUCCEEDED', latest_http=200, required=('username',), legacy_refused=True,
                tagged='keep', validate_error=False, pin_http=404, legacy_http=None, correct_http=None,
                latest_number=LATEST, pin_answers_after_404=False):
    """An Apify whose pinned build is gone (the real failure), with a latest build shaped by the arguments."""
    base, requests = provider_client(default_build=LATEST)
    pin_calls = []

    def handler(request):
        path = request.url.path
        if request.method == 'POST':
            requests.append(request)
            if validate_error:
                raise httpx.ConnectError('connection reset')
            body = json.loads(request.content)
            if 'usernames' in body:
                if legacy_http is not None:
                    return httpx.Response(legacy_http, json={'error': {'type': 'x'}})
                return httpx.Response(400 if legacy_refused else 200, json={'valid': not legacy_refused})
            if correct_http is not None:
                return httpx.Response(correct_http, json={'error': {'type': 'x'}})
            return httpx.Response(200, json={'valid': True})
        if path == '/v2/actor-builds/' + PIN_ID:
            seen = pin_calls.append(1) or len(pin_calls)
            if pin_answers_after_404 and seen > 1:
                body = base._transport.handle_request(request).json()
                body['data'].update(id=PIN_ID, buildNumber=PIN)
                return httpx.Response(200, json=body)
            return not_found() if pin_http == 404 else httpx.Response(pin_http, json={'error': {'type': 'x'}})
        if path == '/v2/actor-builds/' + LATEST_ID:
            if latest_http != 200:
                return httpx.Response(latest_http, json={'error': {'type': 'record-not-found'}})
            body = base._transport.handle_request(request).json()
            body['data'].update(buildNumber=latest_number, status=latest_status)
            body['data']['inputSchema']['required'] = list(required)
            return httpx.Response(200, json=body)
        response = base._transport.handle_request(request)
        if tagged != 'keep' and path.rstrip('/').endswith('instagram-post-scraper'):
            body = response.json()
            body['data']['taggedBuilds'] = tagged
            return httpx.Response(200, json=body)
        return response

    return httpx.Client(transport=httpx.MockTransport(handler)), requests


def apify(client, env=ENV):
    return run_preflight(client, dict(env), now=NOW)['apify']


# ---- a) the pin is gone and the latest build is valid --------------------------------------------------------

def test_a_deleted_pin_falls_back_to_the_valid_latest_build():
    client, requests = deleted_pin()
    report = apify(client)
    assert report['status'] == 'metadata_verified'
    assert report['pinned_build_missing'] is True
    assert report['configured_build'] == PIN and report['build_pin_verified'] is False
    assert (report['build_id'], report['newest_build']['id']) == (LATEST_ID, LATEST_ID)
    newest = report['newest_build']
    assert (newest['number'], newest['status']) == (LATEST, 'SUCCEEDED')
    assert newest['contract_ok'] is True and newest['validation_ok'] is True
    assert report['username_contract_verified'] is True
    assert report['input_validation']['build'] == LATEST
    # Read-only: the fallback adds GETs and the non-billable validate-input POST, never a run.
    assert {r.method for r in requests} <= {'GET', 'POST'}
    assert all(r.url.path.endswith('/validate-input') for r in requests if r.method == 'POST')
    assert not any('/runs' in r.url.path for r in requests)


def test_the_fallback_checks_the_latest_build_against_the_same_contract_as_the_pin():
    client, requests = deleted_pin()
    apify(client)
    posted = [json.loads(r.content) for r in requests if r.method == 'POST']
    assert {'usernames', 'username'} == {key for body in posted for key in body if key in ('usernames', 'username')}
    assert {r.url.params['build'] for r in requests if r.method == 'POST'} == {LATEST}


def test_the_fallback_run_is_ready_to_resolve_for_spend_maintenance():
    client, _ = deleted_pin()
    report = apify(client)
    assert report['pricing']['event_prices_usd'] and report['billing']['status'] != 'unknown'


# ---- b) the pin is gone and there is no usable latest build -----------------------------------------------

UNUSABLE = [
    pytest.param({'latest_http': 404}, id='latest-build-record-missing'),
    pytest.param({'tagged': {}}, id='no-latest-tag'),
    pytest.param({'tagged': {'latest': {'buildNumber': LATEST}}}, id='latest-tag-without-id'),
    pytest.param({'latest_status': 'FAILED'}, id='latest-not-succeeded'),
    pytest.param({'latest_status': 'RUNNING'}, id='latest-still-building'),
    pytest.param({'required': ()}, id='latest-does-not-require-username'),
    pytest.param({'legacy_refused': False}, id='latest-accepts-the-legacy-field'),
]


@pytest.mark.parametrize('shape', UNUSABLE)
def test_a_deleted_pin_without_a_usable_latest_build_is_apify_build_missing(shape):
    client, _ = deleted_pin(**shape)
    report = apify(client)
    assert report['status'] == 'apify_build_missing'
    assert report['http_status'] == 404
    assert 'build_id' not in report and 'newest_build' not in report
    assert 'DO_NOT_DISCLOSE' not in json.dumps(report)


@pytest.mark.parametrize('shape,http', [({'latest_http': 500}, 500), ({'latest_http': 503}, 503),
                                          ({'validate_error': True}, None)])
def test_an_outage_while_checking_the_latest_build_is_not_a_missing_build(shape, http):
    # Nothing was learned about the build, so the report stays the unavailable provider it always was.
    client, _ = deleted_pin(**shape)
    report = apify(client)
    assert report['status'] == 'unavailable' and report['http_status'] == http


def test_apify_build_missing_is_not_provider_unreachable():
    client, _ = deleted_pin(latest_status='FAILED')
    report = run_preflight(client, dict(ENV), now=NOW)
    assert report['metadata_ok'] is False
    assert report['apify']['status'] not in ('unavailable', 'metadata_verified')
    cause, details = owner_alert.sub_cause_from_observation(report, {'providers': {'apify': {'account': {}}}})
    assert cause == 'apify_build_missing' and details == {'provider': 'apify', 'http_status': 404}


# ---- c) the pin exists: nothing changes ---------------------------------------------------------------------

def test_a_present_pin_is_used_and_no_fallback_is_reported():
    client, _ = provider_client()
    report = run_preflight(client, {'APIFY_TOKEN': 'DO_NOT_DISCLOSE', 'APIFY_INSTAGRAM_BUILD': PIN}, now=NOW)['apify']
    assert report['status'] == 'metadata_verified' and report['build_pin_verified'] is True
    assert 'pinned_build_missing' not in report
    assert report['configured_build'] == PIN


# ---- d) every other mismatch still fails exactly as before -----------------------------------------------

@pytest.mark.parametrize('http', [400, 401, 403, 429, 500, 503])
def test_only_a_404_on_the_pinned_build_triggers_the_fallback(http):
    client, _ = deleted_pin(pin_http=http)
    report = apify(client)
    assert report['status'] == 'unavailable' and report['http_status'] == http


def test_a_404_on_anything_but_the_pinned_build_record_is_not_a_missing_pin():
    base, _ = deleted_pin()
    def handler(request):
        if request.url.path.endswith('/users/me/limits'):
            return not_found()
        return base._transport.handle_request(request)
    report = apify(httpx.Client(transport=httpx.MockTransport(handler)))
    assert report['status'] == 'unavailable' and report['http_status'] == 404
    assert 'pinned_build_missing' not in report


def test_a_pinned_id_that_answers_with_another_build_number_is_still_refused():
    base, _ = provider_client(build='0.0.999')
    report = apify(base, dict(ENV, APIFY_INSTAGRAM_BUILD=PIN))
    assert report['status'] == 'unavailable' and 'pinned_build_missing' not in report


# ---- spend maintenance: the pin check accepts the fallback only for a deleted pin ---------------------------

FALLBACK = {'number': '0.0.711', 'id': 'fallback-build-id', 'status': 'SUCCEEDED', 'contract_ok': True,
            'validation_ok': True, 'input_schema_sha256': 'f' * 64}


def deleted_pin_observation(mode='newest_safe', **changes):
    ledger, policy, observation = fixtures()
    policy['providers']['apify']['actor_build_mode'] = mode
    ledger['automatic_policy_sha256'] = auto.digest(policy)
    observation['apify'].update(build_pin_verified=False, build_id=FALLBACK['id'], pinned_build_missing=True,
                                newest_build=dict(FALLBACK), input_schema_sha256=FALLBACK['input_schema_sha256'],
                                image_digest=None)
    observation['apify'].update(changes)
    return ledger, policy, observation


def resolved(after):
    account = after['providers']['apify']
    return account.get('resolved_build'), account.get('resolved_build_id'), account.get('resolved_reason')


def test_a_deleted_pin_resolves_to_the_validated_fallback_in_the_ledger():
    ledger, policy, observation = deleted_pin_observation()
    after = refresh(ledger, policy, observation)
    assert resolved(after) == ('0.0.711', 'fallback-build-id', 'apify_pinned_build_missing')
    account = after['providers']['apify']
    assert account['resolved_observation_sha256'] == auto.digest(observation)
    assert auto.approved_apify_build(policy, '', resolution=account) == '0.0.711'


def test_a_deleted_pin_does_not_change_the_pinned_policy_facts():
    ledger, policy, observation = deleted_pin_observation()
    refresh(ledger, policy, observation)
    assert policy['providers']['apify']['actor_build'] == PIN
    assert policy['providers']['apify']['actor_build_id'] == 'immutable-test-build'


@pytest.mark.parametrize('change', [
    pytest.param({'pinned_build_missing': False}, id='flag-false'),
    pytest.param({'pinned_build_missing': 'yes'}, id='flag-not-a-bool'),
    pytest.param({'configured_build': '0.0.650'}, id='configured-build-is-not-the-pin'),
    pytest.param({'newest_build': dict(FALLBACK, id='another-build-id')}, id='fallback-is-not-the-reported-build'),
])
def test_a_fully_validated_latest_build_runs_whatever_the_report_says_about_the_pin(change):
    # The latest build carries its own contract and validation proof, so the night follows it.
    ledger, policy, observation = deleted_pin_observation(**change)
    newest = observation['apify']['newest_build']
    assert resolved(refresh(ledger, policy, observation)) == (newest['number'], newest['id'], 'newest')


@pytest.mark.parametrize('change', [
    pytest.param({'newest_build': dict(FALLBACK, contract_ok=False)}, id='fallback-fails-contract'),
    pytest.param({'newest_build': dict(FALLBACK, validation_ok=False)}, id='fallback-fails-validation'),
    pytest.param({'newest_build': dict(FALLBACK, status='FAILED')}, id='fallback-not-succeeded'),
    pytest.param({'newest_build': {'unavailable': True}}, id='fallback-unavailable'),
    pytest.param({'newest_build': dict(FALLBACK, number='latest')}, id='fallback-number-malformed'),
    pytest.param({'account_fingerprint': 'someone-else'}, id='account-changed'),
])
def test_a_deleted_pin_fallback_that_is_not_fully_validated_is_refused(change):
    ledger, policy, observation = deleted_pin_observation(**change)
    with pytest.raises(SpendBlocked):
        refresh(ledger, policy, observation)


def test_a_deleted_pin_fallback_is_refused_in_pinned_mode():
    # Pinned mode runs the pin itself, which no longer exists; there is nothing it could resolve.
    ledger, policy, observation = deleted_pin_observation(mode='pinned')
    with pytest.raises(SpendBlocked):
        refresh(ledger, policy, observation)


def test_a_price_change_still_blocks_when_the_pin_is_gone():
    ledger, policy, observation = deleted_pin_observation(pricing={'post': '.0030'})
    with pytest.raises(SpendBlocked):
        refresh(ledger, policy, observation)


@pytest.mark.parametrize('change', [
    pytest.param({'build_pin_verified': False, 'pinned_build_missing': None}, id='unverified-pin'),
    pytest.param({'build_id': 'another-id', 'pinned_build_missing': None}, id='different-build-id'),
    pytest.param({'configured_build': '0.0.650', 'pinned_build_missing': None}, id='different-build-number'),
    pytest.param({'input_schema_sha256': 'f' * 64, 'pinned_build_missing': None}, id='changed-schema'),
])
def test_every_other_pin_mismatch_still_blocks(change):
    ledger, policy, observation = fixtures()
    policy['providers']['apify']['actor_build_mode'] = 'newest_safe'
    ledger['automatic_policy_sha256'] = auto.digest(policy)
    observation['apify'].update(change)
    observation['apify'].pop('pinned_build_missing', None)
    with pytest.raises(SpendBlocked):
        refresh(ledger, policy, observation)


def test_a_present_valid_pin_still_resolves_as_before():
    ledger, policy, observation = fixtures()
    policy['providers']['apify']['actor_build_mode'] = 'newest_safe'
    ledger['automatic_policy_sha256'] = auto.digest(policy)
    observation['apify']['newest_build'] = dict(FALLBACK, number='0.0.648', id='immutable-test-build')
    assert resolved(refresh(ledger, policy, observation)) == ('0.0.648', 'immutable-test-build', 'pinned_no_newer')


# ---- e) the owner is told, in its own words ------------------------------------------------------------

def reason(sub_cause):
    return owner_reasons.resolve(stage='spend_maintenance', code=B1, sub_cause=sub_cause)[1]


def test_apify_build_missing_has_its_own_owner_alert_line():
    missing, unreachable = reason('apify_build_missing'), reason('provider_unreachable')
    assert missing != unreachable
    assert missing.headline == 'Apify has no usable scraper build'
    assert missing.cls == 'owner-act'
    assert 'retries on its own' not in missing.tonight and not missing.fix.startswith('Nothing to do')
    assert 'apify_build_missing' in owner_alert.SUB_CAUSES


def test_a_deleted_fallback_build_tells_the_owner_once_and_needs_no_re_pin():
    code = maintenance.APIFY_BUILD_ALERT_CODES['apify_pinned_build_missing']
    _, entry = owner_reasons.resolve(stage='spend_maintenance', code=code)
    assert code in owner_reasons.SPEND_CODES
    assert entry.cls == 'watch-on-it' and 'last good' in entry.headline.lower()
    assert 're-pin' not in entry.fix.lower()
    assert entry != reason('provider_unreachable')


POLICY = {'providers': {
    'gemini': {'account': {'operation_caps_usd': {'generate:model-a': 1}, 'credential_fingerprint': 'bbbbbb2222222222'}},
    'apify': {'actor_build': PIN, 'actor_build_id': PIN_ID, 'account': {'credential_fingerprint': 'aaaaaa1111111111'}}}}


def test_the_maintenance_cli_exits_2_with_the_new_sub_cause(monkeypatch, tmp_path, capsys):
    class NoWrites:
        def commit(self, values):
            pytest.fail('No accounting write permitted')
    calls, emitted = [], []
    monkeypatch.setattr(maintenance, 'ROOT', tmp_path)
    monkeypatch.setattr(maintenance, 'PrivateFirestoreStore', NoWrites)
    monkeypatch.setattr(owner_alert, 'emit', lambda entry, **kw: emitted.append(entry) or True)
    real = owner_alert.notify
    monkeypatch.setattr(owner_alert, 'notify', lambda **kw: calls.append(kw) or real(**kw))
    client, _ = deleted_pin(latest_status='FAILED')
    missing = run_preflight(client, dict(ENV), now=NOW)['apify']
    monkeypatch.setattr(provider_preflight, 'run_preflight', lambda *a, **k: {
        'observed_at': 'x', 'gemini': {'status': 'metadata_verified', 'credential_fingerprint': 'bbbbbb2222222222'},
        'apify': missing})
    monkeypatch.setattr(maintenance, 'maintain_spend_control', lambda store, **kw: kw['observer'](POLICY, SPEND_NOW))
    assert maintenance.main(['--apply']) == 2
    summary = json.loads(capsys.readouterr().out)
    assert summary['status'] == 'blocked' and 'retryable' not in summary
    assert calls[0]['sub_cause'] == 'apify_build_missing'
    assert calls[0]['details'] == {'provider': 'apify', 'http_status': 404}
    assert len(emitted) == 1 and emitted[0]['jsonPayload']['headline'] == 'Apify has no usable scraper build'


def test_the_private_report_keeps_the_fallback_evidence():
    client, _ = deleted_pin()
    private = maintenance.safe_observation({'apify': apify(client)}, [])
    kept = private['apify']
    assert kept['pinned_build_missing'] is True and kept['newest_build']['id'] == LATEST_ID


def test_a_refresh_that_ran_on_the_fallback_build_alerts_the_owner_to_re_pin(monkeypatch):
    sent = []
    monkeypatch.setattr(owner_alert, 'notify', lambda **kw: sent.append(kw))
    ledger, policy, observation = deleted_pin_observation()
    plan = {'after': refresh(ledger, policy, observation)}

    class Result:
        status = 'refreshed'
    result = Result()
    result.plan = plan
    maintenance._tell_owner_about_the_apify_build(result)
    assert sent == [{'stage': 'spend_maintenance', 'code': 'apify-pinned-build-missing'}]


# ---- review fixes: an outage is not a missing build; a code bug is not a missing build ------------------------

OUTAGE_STATUSES = [429, 500, 502, 503]


def cli_exit(monkeypatch, tmp_path, capsys, report):
    """Run the maintenance CLI on a report taken from the real preflight; return (exit code, alert calls)."""
    class NoWrites:
        def commit(self, values):
            pytest.fail('No accounting write permitted')
    calls = []
    monkeypatch.setattr(maintenance, 'ROOT', tmp_path)
    monkeypatch.setattr(maintenance, 'PrivateFirestoreStore', NoWrites)
    monkeypatch.setattr(owner_alert, 'emit', lambda entry, **kw: True)
    real = owner_alert.notify
    monkeypatch.setattr(owner_alert, 'notify', lambda **kw: calls.append(kw) or real(**kw))
    monkeypatch.setattr(provider_preflight, 'run_preflight', lambda *a, **k: {
        'observed_at': 'x', 'gemini': {'status': 'metadata_verified', 'credential_fingerprint': 'bbbbbb2222222222'},
        'apify': report})
    monkeypatch.setattr(maintenance, 'maintain_spend_control', lambda store, **kw: kw['observer'](POLICY, SPEND_NOW))

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return SPEND_NOW
    monkeypatch.setattr(maintenance, 'datetime', Frozen)
    code = maintenance.main(['--apply'])
    capsys.readouterr()
    return code, calls


@pytest.mark.parametrize('field', ['legacy_http', 'correct_http'])
@pytest.mark.parametrize('status', OUTAGE_STATUSES)
def test_R1_validate_input_outage_on_the_fallback(monkeypatch, tmp_path, capsys, field, status):
    client, _ = deleted_pin(**{field: status})
    report = apify(client)
    assert report['status'] == 'unavailable' and report['http_status'] == status
    assert 'pinned_build_missing' not in report
    code, calls = cli_exit(monkeypatch, tmp_path, capsys, report)
    assert code == 75                       # the same exit a 429/5xx on the pin already gives
    assert [c['sub_cause'] for c in calls] == ['provider_unreachable']   # never "no usable scraper build"


def test_R1_a_connection_error_validating_the_fallback_is_a_transport_outage(monkeypatch, tmp_path, capsys):
    client, _ = deleted_pin(validate_error=True)
    report = apify(client)
    assert report['status'] == 'unavailable' and report['http_status'] is None
    assert report['transport_error'] is True
    assert cli_exit(monkeypatch, tmp_path, capsys, report)[0] == 75


@pytest.mark.parametrize('field', ['legacy_http', 'correct_http'])
@pytest.mark.parametrize('status', [401, 403, 404, 422])
def test_R1_any_other_validate_input_status_on_the_fallback_is_unavailable_not_missing(field, status):
    client, _ = deleted_pin(**{field: status})
    report = apify(client)
    assert report['status'] == 'unavailable' and report['http_status'] == status
    assert 'transport_error' not in report


def test_R1_a_refused_input_on_the_fallback_is_still_a_missing_build():
    # 400 on the correct field is Apify saying the build rejects our input: nothing to run.
    client, _ = deleted_pin(correct_http=400)
    assert apify(client)['status'] == 'apify_build_missing'


def test_R2_a_code_bug_inside_the_fallback_is_not_reported_as_a_missing_build(monkeypatch):
    client, _ = deleted_pin()

    def broken(*args, **kwargs):
        raise TypeError('bug')
    monkeypatch.setattr(provider_preflight, '_build_contract', broken)
    report = apify(client)
    assert report['status'] != 'apify_build_missing'
    assert report['status'] == 'unavailable' and 'pinned_build_missing' not in report


def test_F2_a_latest_tag_that_points_at_the_pinned_build_is_not_a_fallback():
    # The pin's record answered 404, yet the latest tag names the same build and its record now answers 200.
    client, _ = deleted_pin(tagged={'latest': {'buildId': PIN_ID, 'buildNumber': PIN}}, pin_answers_after_404=True)
    report = apify(client)
    assert report['status'] == 'unavailable'
    assert 'pinned_build_missing' not in report and report.get('build_pin_verified') is not True


def test_F2_a_latest_build_with_the_pinned_number_is_not_a_fallback():
    client, _ = deleted_pin(latest_number=PIN)
    report = apify(client)
    assert report['status'] == 'unavailable'
    assert 'pinned_build_missing' not in report
