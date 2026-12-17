"""The canary logs provider name and HTTP status per metadata read, never secrets or bodies."""
from datetime import datetime, timezone
import json

import httpx
import pytest

from scripts import probe_profile_readiness as probe
from scripts.provider_preflight import run_preflight
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_provider_preflight import provider_client

NOW = datetime(2026, 10, 30, 12, tzinfo=timezone.utc)
SECRET = 'SYNTHETIC_SECRET_do_not_log'
PROVIDERS = ('apify', 'gemini', 'bfl', 'unsplash')
KEYS = dict(apify='APIFY_TOKEN', gemini='GEMINI_API_KEY', bfl='BFL_API_KEY',
            unsplash='UNSPLASH_ACCESS_KEY')
ALLOWED_FIELDS = {'event', 'provider', 'read', 'http_status', 'outcome'}
OUTCOMES = {'ok', 'http_error', 'transport_error', 'timeout', 'request_error',
            'invalid_response', 'expected_rejection', 'not_reached', 'redirect'}
READS = {'metadata', 'validate_input', 'public_tariff'}


def run_one(provider, handler):
    """Run only one provider's metadata read through the recording client."""
    log = probe.ProviderReadLog()
    client = probe.recording_client_class(log)(transport=httpx.MockTransport(handler))
    env = {KEYS[provider]: SECRET, 'APIFY_INSTAGRAM_BUILD': '0.0.648'}
    run_preflight(client, env, now=NOW, required_models=['gemini-test'])
    return log


def records(log, provider):
    return [r for r in map(json.loads, log.lines()) if r['provider'] == provider]


def hostile(status):
    """A reply whose headers, body and URL-looking text all carry the secret."""
    return lambda req: httpx.Response(
        status, text=f'{SECRET} https://x.invalid/?key={SECRET}',
        headers={'X-Echo': SECRET, 'Set-Cookie': f's={SECRET}'}, request=req)


def raising(exc):
    def handler(req):
        raise exc
    return handler


def success_handler(provider):
    client, _ = provider_client(secret=SECRET)
    return client._transport.handle_request  # the existing mock covers every provider


@pytest.mark.parametrize('provider', PROVIDERS)
def test_every_record_is_allowlisted(provider):
    log = run_one(provider, hostile(200))
    for line in log.lines():
        record = json.loads(line)
        assert set(record) <= ALLOWED_FIELDS
        assert record['provider'] in PROVIDERS and record['outcome'] in OUTCOMES
        assert record['read'] in READS
        assert record['http_status'] is None or 100 <= record['http_status'] <= 599


@pytest.mark.parametrize('provider', PROVIDERS)
def test_success_logs_status_200(provider):
    log = run_one(provider, lambda req: success_handler(provider)(req))
    got = records(log, provider)
    assert got and all(r['http_status'] == 200 for r in got if r['read'] == 'metadata')
    assert {r['outcome'] for r in got} <= {'ok', 'expected_rejection'}
    assert any(r['outcome'] == 'ok' for r in got)


@pytest.mark.parametrize('status', [401, 403, 429, 503])
@pytest.mark.parametrize('provider', PROVIDERS)
def test_non_2xx_logs_status_and_http_error(provider, status):
    got = records(run_one(provider, hostile(status)), provider)
    assert got[0]['http_status'] == status and got[0]['outcome'] == 'http_error'


@pytest.mark.parametrize('exc,outcome', [
    (httpx.ConnectError('boom ' + SECRET), 'transport_error'),
    (httpx.ReadTimeout('slow ' + SECRET), 'timeout'),
    (httpx.RemoteProtocolError('bad ' + SECRET), 'transport_error'),
    (httpx.LocalProtocolError('bad ' + SECRET), 'request_error'),
])
@pytest.mark.parametrize('provider', PROVIDERS)
def test_transport_errors_have_no_status(provider, exc, outcome):
    got = records(run_one(provider, raising(exc)), provider)
    assert got[0]['http_status'] is None and got[0]['outcome'] == outcome


def test_unsplash_non_list_body_is_invalid_response():
    log = run_one('unsplash', lambda req: httpx.Response(200, text='not json ' + SECRET))
    got = records(log, 'unsplash')
    assert got[0]['http_status'] == 200 and got[0]['outcome'] == 'invalid_response'


def test_apify_expected_validation_400_has_its_own_label():
    client, _ = provider_client(secret=SECRET)
    log = probe.ProviderReadLog()
    rec = probe.recording_client_class(log)(transport=client._transport)
    run_preflight(rec, {'APIFY_TOKEN': SECRET, 'APIFY_INSTAGRAM_BUILD': '0.0.648'}, now=NOW)
    validate = [r for r in records(log, 'apify') if r['read'] == 'validate_input']
    assert [(r['http_status'], r['outcome']) for r in validate] == [
        (400, 'expected_rejection'), (200, 'ok')]
    assert all(r['outcome'] == 'ok' for r in records(log, 'apify') if r['read'] == 'metadata')


@pytest.mark.parametrize('status', [None, 200, 403])
@pytest.mark.parametrize('provider', PROVIDERS)
def test_secrets_never_appear_in_log_lines(provider, status):
    handler = raising(httpx.ConnectError(SECRET)) if status is None else hostile(status)
    log = run_one(provider, handler)
    assert SECRET not in '\n'.join(log.lines())


def test_unreached_providers_are_listed_once_as_not_reached():
    log = probe.ProviderReadLog()
    assert [json.loads(l) for l in log.lines()] == [
        dict(event='provider_metadata_read', provider=p, read='metadata',
             http_status=None, outcome='not_reached') for p in PROVIDERS]


def test_unknown_hosts_are_not_recorded():
    log = probe.ProviderReadLog()
    client = probe.recording_client_class(log)(
        transport=httpx.MockTransport(lambda req: httpx.Response(200)))
    client.get('https://example.invalid/?token=' + SECRET)
    assert all(json.loads(l)['outcome'] == 'not_reached' for l in log.lines())


def test_recorder_failure_never_changes_the_request_result(monkeypatch):
    log = probe.ProviderReadLog()
    monkeypatch.setattr(log, 'note', lambda *a, **k: 1 / 0, raising=False)
    client = probe.recording_client_class(log)(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json={})))
    assert client.get('https://api.bfl.ai/v1/credits').status_code == 200
    with pytest.raises(httpx.ConnectError):
        probe.recording_client_class(log)(transport=httpx.MockTransport(
            raising(httpx.ConnectError('x')))).get('https://api.bfl.ai/v1/credits')


# --- through main(): records print after the suppression block -----------------

def lines_of(out):
    return [json.loads(l) for l in out.strip().splitlines()]


def run_main(monkeypatch, capsys, body, failure=False, stages=()):
    def fake_probe(env, stage):
        print('dependency stdout ' + SECRET)
        for name in stages:
            stage(name)
        body()
        if failure:
            raise failure if isinstance(failure, BaseException) else RuntimeError(SECRET)
    monkeypatch.setattr(probe, 'probe', fake_probe)
    code = probe.main()
    return code, capsys.readouterr()


@pytest.mark.parametrize('failure', [False, True])
def test_main_logs_records_then_unchanged_summary(monkeypatch, capsys, failure):
    def reads():
        c = httpx.Client(transport=httpx.MockTransport(hostile(503)))  # patched class
        c.get('https://api.bfl.ai/v1/credits', headers={'x-key': SECRET})
        c.get('https://api.unsplash.com/photos?client_id=' + SECRET)
    code, out = run_main(monkeypatch, capsys, reads, failure)
    assert code == (2 if failure else 0) and out.err == '' and SECRET not in out.out
    parsed = lines_of(out.out)
    ready = dict(status='ready', mode='read_only', paid_calls=0, ledger_writes=0)
    assert parsed[-1] == (dict(ready, status='blocked', stage='owner_guard', error_type='RuntimeError')
                          if failure else ready)
    by = {r['provider']: r for r in parsed[:-1]}
    assert list(by) == list(PROVIDERS)
    assert (by['bfl']['http_status'], by['bfl']['outcome']) == (503, 'http_error')
    assert (by['unsplash']['http_status'], by['unsplash']['outcome']) == (503, 'http_error')
    assert by['apify']['outcome'] == by['gemini']['outcome'] == 'not_reached'


def test_main_logs_when_probe_raises_after_a_read(monkeypatch, capsys):
    def reads():
        httpx.Client(transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={'data': {}}))).get(
            'https://api.apify.com/v2/users/me')
    code, out = run_main(monkeypatch, capsys, reads, failure=True)
    assert code == 2
    assert {r['provider']: r['outcome'] for r in lines_of(out.out)[:-1]}['apify'] == 'ok'


def test_main_restores_httpx_client(monkeypatch, capsys):
    original = httpx.Client
    run_main(monkeypatch, capsys, lambda: None)
    assert httpx.Client is original


def test_owner_guard_failure_logs_no_provider_reads_and_no_secrets(monkeypatch, capsys):
    env = {'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_ACTOR': 'someone-else',
           'GITHUB_REPOSITORY': 'Siyuan-Zhu/Siyuan-Zhu', KEYS['bfl']: SECRET}
    monkeypatch.setattr(probe.os, 'environ', env)
    assert probe.main() == 2
    out = capsys.readouterr()
    parsed = lines_of(out.out)
    assert out.err == '' and SECRET not in out.out
    assert [r['outcome'] for r in parsed[:-1]] == ['not_reached'] * 4
    assert parsed[-1]['status'] == 'blocked'


# --- a blocked summary names where it stopped and why, from fixed lists only -----

def summary_of(monkeypatch, capsys, error, stages=()):
    code, out = run_main(monkeypatch, capsys, lambda: None, failure=error, stages=stages)
    assert code == 2 and out.err == '' and SECRET not in out.out
    return lines_of(out.out)[-1]


def test_spend_block_prints_its_public_code_and_stage(monkeypatch, capsys):
    error = SpendBlocked('Public Gemini tariff is unavailable, ambiguous or changed')
    got = summary_of(monkeypatch, capsys, error,
                     stages=('owner_guard', 'configuration', 'spend_plan', 'provider_metadata'))
    assert got == dict(status='blocked', mode='read_only', paid_calls=0, ledger_writes=0,
                       stage='provider_metadata',
                       code='automatic-public-gemini-tariff-is-unavailable-ambiguous-or-changed')


def test_unknown_spend_message_and_tampered_code_stay_private(monkeypatch, capsys):
    error = SpendBlocked('key=' + SECRET)
    error.public_diagnostics.update(code=SECRET, provider=SECRET, status=SECRET)
    got = summary_of(monkeypatch, capsys, error, stages=('spend_plan',))
    assert (got['stage'], got['code']) == ('spend_plan', 'budget-admission-rejected')
    assert set(got) == {'status', 'mode', 'paid_calls', 'ledger_writes', 'stage', 'code'}


def test_unlisted_exception_type_is_reported_as_unexpected(monkeypatch, capsys):
    error = type('LeakyTokenError_' + SECRET, (Exception,), {})(SECRET)
    got = summary_of(monkeypatch, capsys, error, stages=('state_store',))
    assert (got['stage'], got['error_type']) == ('state_store', 'UnexpectedError')


def test_a_stage_outside_the_list_is_not_printed(monkeypatch, capsys):
    got = summary_of(monkeypatch, capsys, RuntimeError(SECRET), stages=(SECRET,))
    assert got['stage'] == 'unknown'


def test_a_provider_outage_prints_the_transient_code(monkeypatch, capsys):
    from src.zeitgeist.automatic_spend_runtime import TransientProviderRead
    error = TransientProviderRead(not_before=NOW, observed_at=NOW)
    got = summary_of(monkeypatch, capsys, error, stages=('provider_metadata',))
    assert got['code'] == 'transient-provider-unreachable'


@pytest.mark.parametrize('url,status,provider,outcome', [
    ('https://ai.google.dev/gemini-api/docs/pricing', 301, 'gemini', 'redirect'),
    ('https://aistudio.google.com/docs/pricing', 200, 'gemini', 'ok'),
    ('https://aistudio.google.com/docs/pricing', 503, 'gemini', 'http_error'),
    ('https://bfl.ai/pricing', 200, 'bfl', 'ok'),
    ('https://bfl.ai/pricing', 404, 'bfl', 'http_error'),
])
def test_public_pricing_page_reads_are_logged(url, status, provider, outcome):
    log = probe.ProviderReadLog()
    client = probe.recording_client_class(log)(transport=httpx.MockTransport(
        lambda req: httpx.Response(status, text='<html>' + SECRET, headers={'X-Echo': SECRET})))
    client.get(url + '?q=' + SECRET)
    got = [r for r in records(log, provider) if r['read'] == 'public_tariff']
    assert got == [dict(event='provider_metadata_read', provider=provider, read='public_tariff',
                        http_status=status, outcome=outcome)]
    assert SECRET not in '\n'.join(log.lines())
