"""SIY-624 part 2: a provider the spend check could not reach is retryable, not a same-commit lock.

On Dec 8 the spend check's provider metadata read failed with `provider_unreachable`. Every failure of that
read raised the same SpendBlocked, so the CLI exited 2, the claim was recorded `blocked`, and every later run
on the same commit was refused with "Deterministic failure already recorded". The price-page read already has
a zero-write retryable path (exit 75, claim `preflight_retryable`); these tests pin that an unreachable
provider takes it too, and that every refusal stays exit 2 / blocked.
"""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import subprocess

import httpx
import pytest

from scripts import maintain_spend_control as cli, provider_preflight, refresh_daily_digest as daily
from src.zeitgeist import automatic_spend_runtime as runtime, edition_execution
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_automatic_spend import NOW, fixtures
from tests.test_automatic_spend_runtime import _NoNetworkClient, setup
from tests.test_daily_digest_freshness import bundle  # noqa: F401  (fixture)
from tests.test_edition_execution import Memory

REFUSED = 'automatic-provider-metadata-or-credential-binding-failed'
UNREACHABLE = 'transient-provider-unreachable'
PRICE_READ = 'transient-anonymous-price-read'
APPROVED_GEMINI_KEY = 'a' * 16
APPROVED_KEYS = {'gemini': APPROVED_GEMINI_KEY, 'bfl': 'b' * 16}


def unavailable(provider, http_status=None, fingerprint=None, transport=False):
    """What run_preflight reports when a provider answered nothing usable.

    `transport` marks a request that never got an answer; an unreadable reply has neither a status nor that mark.
    """
    def change(obs):
        report = {'status': 'unavailable', 'http_status': http_status}
        if transport:
            report['transport_error'] = True
        if provider in APPROVED_KEYS:  # the runner's key is fingerprinted locally, even when the request failed
            report['credential_fingerprint'] = fingerprint or APPROVED_KEYS[provider]
        obs[provider] = report
    return change


def replaced(provider, report):
    return lambda obs: obs.__setitem__(provider, report)


def together(*changes):
    def change(obs):
        for each in changes:
            each(obs)
    return change


def run_cli(monkeypatch, capsys, change):
    """The real controller and observer through the CLI; only the network and the clock are stubbed."""
    wire, sha, _, obs = setup(monkeypatch)
    change(obs)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    monkeypatch.setattr(cli, 'PrivateFirestoreStore', lambda: wire.store)
    monkeypatch.setattr(runtime.httpx, 'Client', _NoNetworkClient)
    monkeypatch.setattr(provider_preflight, 'run_preflight', lambda *a, **k: copy.deepcopy(obs))
    controller = cli.maintain_spend_control
    monkeypatch.setattr(cli, 'maintain_spend_control', lambda store, **kw: controller(store, now=NOW, **kw))

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(cli, 'datetime', Frozen)
    code = cli.main(['--apply'])
    return code, json.loads(capsys.readouterr().out), wire


UNREACHABLE_CASES = {
    'gemini-transport-error': unavailable('gemini', transport=True),
    'gemini-429': unavailable('gemini', 429),
    'gemini-500': unavailable('gemini', 500),
    'gemini-502': unavailable('gemini', 502),
    'gemini-503': unavailable('gemini', 503),
    'gemini-504': unavailable('gemini', 504),
    'bfl-transport-error': unavailable('bfl', transport=True),
    'apify-503': unavailable('apify', 503),
    'two-providers-unreachable': together(unavailable('gemini', transport=True), unavailable('bfl', 503)),
}


@pytest.mark.parametrize('change', UNREACHABLE_CASES.values(), ids=UNREACHABLE_CASES)
def test_unreachable_provider_exits_75_with_a_retryable_public_summary_and_writes_nothing(monkeypatch, capsys, change):
    code, summary, wire = run_cli(monkeypatch, capsys, change)
    assert code == 75
    assert set(summary) == {'status', 'operation', 'month', 'code', 'retryable', 'retry_not_before'}
    assert (summary['status'], summary['operation'], summary['month']) == ('blocked', 'maintenance', '2026-10')
    assert summary['code'] == UNREACHABLE and summary['retryable'] is True
    assert NOW < datetime.fromisoformat(summary['retry_not_before']) <= NOW + timedelta(hours=1)
    assert wire.posts == []


REFUSED_CASES = {
    'gemini-401-key-rejected': unavailable('gemini', 401),
    'apify-403-key-rejected': unavailable('apify', 403),
    'gemini-400-bad-key': unavailable('gemini', 400),
    'bfl-402-no-credit': unavailable('bfl', 402),
    'apify-404': unavailable('apify', 404),
    'credentials-missing': replaced('bfl', {'status': 'missing_credentials'}),
    'metadata-incomplete': replaced('gemini', {'status': 'incomplete', 'credential_fingerprint': APPROVED_GEMINI_KEY}),
    'key-not-approved': replaced('gemini', {'status': 'metadata_verified', 'credential_fingerprint': 'f' * 16,
                                             'available_required_models': {'gemini-2.5-flash': ['generateContent']}}),
    'unreachable-but-key-changed': unavailable('gemini', 503, fingerprint='f' * 16),
    'unreachable-then-rejected': together(unavailable('gemini', 503), unavailable('bfl', 401)),
    'rejected-then-unreachable': together(unavailable('gemini', 401), unavailable('bfl', 503)),
    'unreachable-and-credentials-missing': together(unavailable('gemini', transport=True),
                                                    replaced('apify', {'status': 'missing_credentials'})),
    'unreadable-reply': unavailable('gemini'),
    'unreadable-reply-then-unreachable': together(unavailable('bfl'), unavailable('gemini', transport=True)),
    'bfl-key-changed-and-503': unavailable('bfl', 503, fingerprint='f' * 16),
}


@pytest.mark.parametrize('change', REFUSED_CASES.values(), ids=REFUSED_CASES)
def test_every_refusal_stays_exit_2_and_blocked(monkeypatch, capsys, change):
    code, summary, wire = run_cli(monkeypatch, capsys, change)
    assert code == 2
    assert summary == {'status': 'blocked', 'operation': 'maintenance', 'month': '2026-10', 'code': REFUSED}
    assert wire.posts == []


# The claim: deferred (retryable) versus blocked (locked to the commit) -------------------------------------

RNOW = datetime(2026, 11, 5, 7, tzinfo=timezone.utc)


def first_run_then_catch_up(bundle, monkeypatch, tmp_path, *, returncode, code):
    root, pulse, store, published = bundle
    clock = [datetime.combine(published + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).replace(hour=7)]

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]
    monkeypatch.setattr(daily, 'datetime', Frozen)
    monkeypatch.setattr(edition_execution, 'datetime', Frozen)
    memory = Memory()
    monkeypatch.setattr(edition_execution, '_commit_documents', memory.commit)
    receipt = tmp_path / 'receipt.json'
    env = {'SPEND_POLICY_SHA256': 'pinned', 'GITHUB_RUN_ID': 'first', 'DAILY_OUTCOME_PATH': str(receipt)}
    monkeypatch.setattr(edition_execution, 'for_store', lambda *args: edition_execution.EditionExecution(
        memory, edition=str(clock[0].date()), owner=env['GITHUB_RUN_ID']))
    commands = []

    def runner(command, **kwargs):
        commands.append(command[1])
        if len(commands) == 1:
            summary = {'status': 'blocked', 'operation': 'maintenance', 'month': clock[0].strftime('%Y-%m'), 'code': code}
            if returncode == 75:
                summary.update(retryable=True, retry_not_before=(clock[0] + timedelta(minutes=5)).isoformat())
            raise subprocess.CalledProcessError(returncode, command, output=json.dumps(summary))

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, env=env, now=clock[0], runner=runner)
    stage_after_failure = memory.value['stage']
    recorded = json.loads(receipt.read_text())
    clock[0] += timedelta(minutes=37)
    env['GITHUB_RUN_ID'] = 'catchup'
    try:
        later = daily.refresh(root, store=store, env=env, now=clock[0], runner=runner)
    except RuntimeError as refusal:
        later = refusal
    return stage_after_failure, recorded, later, commands, memory


@pytest.mark.parametrize('code', [UNREACHABLE, PRICE_READ])
def test_a_deferred_spend_failure_lets_the_same_commit_retry_at_the_next_catch_up(bundle, monkeypatch, tmp_path, code):
    stage, recorded, later, commands, memory = first_run_then_catch_up(
        bundle, monkeypatch, tmp_path, returncode=75, code=code)
    assert stage == 'preflight_retryable'
    assert recorded['failure_code'] == code
    if code == UNREACHABLE:
        assert recorded['recovery_action'] == 'wait_provider_catchup'
        assert 'provider' in recorded['recovery_guidance'] and 'pricing' not in recorded['recovery_guidance']
    else:
        assert recorded['recovery_action'] == 'wait_configured_catchup'
    assert recorded['retry_not_before'] is not None and recorded['canonical_commit'] == 'not_attempted'
    assert later is True and memory.value['attempt'] == 2
    assert commands.count('scripts/run_zeitgeist.py') == 1


@pytest.mark.parametrize('returncode,code', [(2, REFUSED), (2, UNREACHABLE)])
def test_a_blocked_spend_failure_still_locks_the_commit(bundle, monkeypatch, tmp_path, returncode, code):
    stage, recorded, later, commands, memory = first_run_then_catch_up(
        bundle, monkeypatch, tmp_path, returncode=returncode, code=code)
    assert stage == 'blocked'
    assert isinstance(later, RuntimeError) and 'Deterministic failure already recorded' in str(later)
    assert commands == ['scripts/maintain_spend_control.py']


# The public line and the retry gate -------------------------------------------------------------------------

def test_the_public_spend_line_is_printed_for_an_unreachable_provider(bundle, tmp_path, capsys):
    root, pulse, store, published = bundle
    now = datetime.combine(published + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).replace(hour=7)
    summary = {'status': 'blocked', 'operation': 'maintenance', 'month': now.strftime('%Y-%m'), 'code': UNREACHABLE,
               'retryable': True, 'retry_not_before': (now + timedelta(minutes=5)).isoformat()}

    def runner(command, **kwargs):
        raise subprocess.CalledProcessError(75, command, output=json.dumps(summary, sort_keys=True))

    with pytest.raises(subprocess.CalledProcessError):
        daily.refresh(root, store=store, now=now, runner=runner,
                      env={'DAILY_OUTCOME_PATH': str(tmp_path / 'r.json'), 'SPEND_POLICY_SHA256': 'pinned'})
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith('{')]
    assert {'spend_maintenance': summary, 'exit_code': 75} in lines


def provider_summary(**changes):
    value = {'status': 'blocked', 'operation': 'maintenance', 'month': RNOW.strftime('%Y-%m'), 'code': UNREACHABLE,
             'retryable': True, 'retry_not_before': (RNOW + timedelta(minutes=5)).isoformat()}
    value.update(changes)
    return value


def test_a_valid_unreachable_provider_summary_authorizes_one_deferral():
    error = subprocess.CalledProcessError(75, [], output=json.dumps(provider_summary()))
    assert daily.retryable_maintenance_failure(error, now=RNOW) == (RNOW + timedelta(minutes=5)).isoformat()


@pytest.mark.parametrize('mutation', ['exit_2', 'extra_field', 'wrong_month', 'long_hint', 'not_retryable', 'other_code'])
def test_nothing_else_authorizes_a_deferral(mutation):
    value, returncode = provider_summary(), 75
    if mutation == 'exit_2': returncode = 2
    if mutation == 'extra_field': value['private'] = 'PRIVATE'
    if mutation == 'wrong_month': value['month'] = '2026-12'
    if mutation == 'long_hint': value['retry_not_before'] = (RNOW + timedelta(days=2)).isoformat()
    if mutation == 'not_retryable': value['retryable'] = False
    if mutation == 'other_code': value['code'] = REFUSED
    error = subprocess.CalledProcessError(returncode, [], output=json.dumps(value))
    assert daily.retryable_maintenance_failure(error, now=RNOW) is None


def test_the_unreachable_code_is_a_known_self_heal_reason_for_the_owner():
    from src.zeitgeist import owner_reasons
    public, reason = owner_reasons.resolve(stage='spend_maintenance', code=UNREACHABLE, sub_cause='provider_unreachable')
    assert public == UNREACHABLE and reason.cls == 'self-heal'
    assert 'could not be reached' in reason.headline and 'retries on its own' in reason.tonight


# The real preflight: what counts as "could not be reached" -------------------------------------------------------

KEYS = {'GEMINI_API_KEY': 'g' * 24, 'BFL_API_KEY': 'b' * 24, 'APIFY_TOKEN': 'a' * 24}
HOSTS = {'gemini': 'generativelanguage.googleapis.com', 'bfl': 'api.bfl.ai', 'apify': 'api.apify.com'}


def fingerprint(key):
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def preflight_policy(bfl_key=KEYS['BFL_API_KEY']):
    policy = copy.deepcopy(fixtures()[1])
    policy['providers']['gemini']['account']['credential_fingerprint'] = fingerprint(KEYS['GEMINI_API_KEY'])
    policy['providers']['bfl']['account']['credential_fingerprint'] = fingerprint(bfl_key)
    return policy


class Reply:
    def __init__(self, status, text):
        self.status_code, self.text = status, text


def answering(monkeypatch, replies, default):
    """The real run_preflight over a client that answers by host: an exception is raised, a (status, body) returned."""
    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *exc): return False

        def request(self, method, url, **kwargs):
            action = next((a for host, a in replies.items() if HOSTS[host] in url), default)
            if isinstance(action, Exception):
                raise action
            return Reply(*action)
    monkeypatch.setattr(runtime.httpx, 'Client', Client)


NO_ANSWER = {'connect-timeout': httpx.ConnectTimeout('PRIVATE'), 'connect-error': httpx.ConnectError('PRIVATE'),
             'read-timeout': httpx.ReadTimeout('PRIVATE'), 'http-503': (503, ''), 'http-429': (429, '{}')}


@pytest.mark.parametrize('failure', NO_ANSWER.values(), ids=NO_ANSWER)
def test_no_answer_or_a_retryable_status_from_every_provider_is_an_outage(monkeypatch, failure):
    answering(monkeypatch, {}, failure)
    with pytest.raises(runtime.TransientProviderRead):
        runtime.observe_provider_metadata(preflight_policy(), KEYS, NOW)


UNREADABLE = {
    'bfl-html-page': ('bfl', (200, '<html>maintenance</html>')),
    'bfl-no-credits-field': ('bfl', (200, '{}')),
    'bfl-credits-not-a-number': ('bfl', (200, '{"credits": "many"}')),
    'bfl-json-list': ('bfl', (200, '[]')),
    'bfl-redirect-without-body': ('bfl', (301, '')),
    'gemini-models-not-a-list': ('gemini', (200, '{"models": {"a": 1}}')),
    'gemini-json-list': ('gemini', (200, '[]')),
    'apify-data-missing': ('apify', (200, '{}')),
}


@pytest.mark.parametrize('provider,reply', UNREADABLE.values(), ids=UNREADABLE)
def test_a_reply_that_cannot_be_read_is_a_refusal_not_an_outage(monkeypatch, provider, reply):
    answering(monkeypatch, {provider: reply}, httpx.ConnectTimeout('PRIVATE'))
    with pytest.raises(SpendBlocked) as refused:
        runtime.observe_provider_metadata(preflight_policy(), KEYS, NOW)
    assert not isinstance(refused.value, runtime.TransientProviderRead)


NOT_NETWORK = {'value-error': ValueError('PRIVATE'), 'too-many-redirects': httpx.TooManyRedirects('PRIVATE'),
               'decoding-error': httpx.DecodingError('PRIVATE')}


@pytest.mark.parametrize('error', NOT_NETWORK.values(), ids=NOT_NETWORK)
def test_an_error_that_is_not_a_network_failure_is_a_refusal_not_an_outage(monkeypatch, error):
    answering(monkeypatch, {'bfl': error}, httpx.ConnectTimeout('PRIVATE'))
    with pytest.raises(SpendBlocked) as refused:
        runtime.observe_provider_metadata(preflight_policy(), KEYS, NOW)
    assert not isinstance(refused.value, runtime.TransientProviderRead)


def test_the_preflight_marks_only_a_request_that_got_no_answer(monkeypatch):
    answering(monkeypatch, {'bfl': (200, '<html>maintenance</html>')}, httpx.ConnectTimeout('PRIVATE-DETAIL'))
    env = {**KEYS, 'APIFY_INSTAGRAM_BUILD': '0.0.648'}  # observe_provider_metadata takes the pinned build from the policy
    report = provider_preflight.run_preflight(runtime.httpx.Client(), env, now=NOW)
    assert report['gemini']['transport_error'] is True and report['apify']['transport_error'] is True
    assert report['bfl']['status'] == 'unavailable' and 'transport_error' not in report['bfl']
    assert 'PRIVATE' not in json.dumps(report)


def test_a_changed_bfl_key_is_refused_even_when_its_read_gets_no_answer(monkeypatch):
    answering(monkeypatch, {}, httpx.ConnectTimeout('PRIVATE'))
    with pytest.raises(SpendBlocked) as refused:
        runtime.observe_provider_metadata(preflight_policy(bfl_key='the-approved-bfl-key'), KEYS, NOW)
    assert not isinstance(refused.value, runtime.TransientProviderRead)


def test_an_unavailable_bfl_report_still_carries_the_runner_key_fingerprint(monkeypatch):
    answering(monkeypatch, {}, httpx.ConnectTimeout('PRIVATE'))
    report = provider_preflight.run_preflight(runtime.httpx.Client(), KEYS, now=NOW)
    assert report['bfl']['status'] == 'unavailable'
    assert report['bfl']['credential_fingerprint'] == fingerprint(KEYS['BFL_API_KEY'])
