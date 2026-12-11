"""The scraper follows Apify's latest build and falls back to the last build that served a good run.

The build identity leaves the immutable policy: the ledger keeps a small last_good_build pointer that moves only
after a build passed its input contract, the price checks and a completed collection whose dataset was accepted.
Under a policy that still pins a build, the pin is the fallback of last resort while the pointer is unset.
"""
import copy
import json
import logging
from datetime import datetime, timezone

import httpx
import pytest

from scripts import maintain_spend_control as maintenance
from scripts.provider_preflight import run_preflight
from src.zeitgeist import automatic_spend as auto, collectors, provider_lifecycle
from src.zeitgeist.automatic_guard import AutomaticBudgetGuard
from src.zeitgeist.collectors import IngestionUnavailable
from src.zeitgeist.spend_guard import MemoryLedger, SpendBlocked
from tests import test_provider_lifecycle_receipts as lifecycle_tests
from tests.test_apify_price_band import setup as priced_setup
from tests.test_automatic_spend import NOW, fixtures, refresh
from tests.test_provider_preflight import NOW as PREFLIGHT_NOW, provider_client

PIN, PIN_ID = '0.0.648', 'immutable-test-build'
GOOD, GOOD_ID = '0.0.640', 'last-good-build-id'
NEWER = {'number': '0.0.700', 'id': 'newer-build-id', 'status': 'SUCCEEDED', 'contract_ok': True,
         'validation_ok': True, 'input_schema_sha256': 'f' * 64}
OP = 'instagram-post-scraper'


def seed(number=GOOD, build_id=GOOD_ID):
    return {'number': number, 'id': build_id, 'moved_at': '2026-10-30T00:00:00+00:00',
            'previous_number': None, 'previous_id': None, 'evidence_sha256': 'a' * 64}


def successor(policy):
    apify = policy['providers']['apify']
    apify['actor_build_mode'] = 'newest_safe'
    apify.pop('actor_build')
    apify.pop('actor_build_id')
    return policy


def nightly(*, shape='successor', last_good=True, newest=NEWER, anchor_ok=True, mode='newest_safe'):
    """Ledger, policy and an observation whose anchor is the last good build (or the pin when unset)."""
    ledger, policy, observation = fixtures()
    policy['providers']['apify']['actor_build_mode'] = mode
    if shape == 'successor':
        successor(policy)
    ledger['automatic_policy_sha256'] = auto.digest(policy)
    apify = observation['apify']
    if last_good:
        ledger['providers']['apify']['last_good_build'] = seed()
        apify.update(configured_build=GOOD, build_id=GOOD_ID, input_schema_sha256='9' * 64, image_digest=None)
    elif shape == 'successor':
        apify.update(configured_build=None, build_pin_verified=False, build_id=newest and newest.get('id'),
                     input_schema_sha256=None, image_digest=None)
        anchor_ok = False
    apify['build_contract_ok'] = anchor_ok
    if newest is not None:
        apify['newest_build'] = copy.deepcopy(newest)
    return ledger, policy, observation


def resolved(after):
    account = after['providers']['apify']
    return account.get('resolved_build'), account.get('resolved_build_id'), account.get('resolved_reason')


# ---- the policy without a build pin -------------------------------------------------------------------------

def test_the_validator_accepts_the_pinned_shape_and_the_successor_shape():
    policy = fixtures()[1]
    for mode in ('pinned', 'newest_safe'):
        policy['providers']['apify']['actor_build_mode'] = mode
        auto.validate_policy(policy, auto.digest(policy), NOW)
    unpinned = successor(copy.deepcopy(policy))
    auto.validate_policy(unpinned, auto.digest(unpinned), NOW)


@pytest.mark.parametrize('key', ['actor_build', 'actor_build_id'])
def test_the_validator_refuses_a_policy_with_only_one_pin_key(key):
    policy = fixtures()[1]
    policy['providers']['apify']['actor_build_mode'] = 'newest_safe'
    policy['providers']['apify'].pop(key)
    with pytest.raises(SpendBlocked):
        auto.validate_policy(policy, auto.digest(policy), NOW)


@pytest.mark.parametrize('mode', ['pinned', None, 'latest'])
def test_the_successor_shape_is_refused_under_any_other_mode(mode):
    policy = successor(fixtures()[1])
    if mode is None:
        policy['providers']['apify'].pop('actor_build_mode')
    else:
        policy['providers']['apify']['actor_build_mode'] = mode
    with pytest.raises(SpendBlocked):
        auto.validate_policy(policy, auto.digest(policy), NOW)


# ---- nightly resolution ---------------------------------------------------------------------------------------

def test_latest_ok_runs_the_latest_build():
    after = refresh(*nightly())
    assert resolved(after) == ('0.0.700', 'newer-build-id', 'newest')


@pytest.mark.parametrize('change', [{'contract_ok': False}, {'validation_ok': False}])
def test_a_latest_build_with_a_bad_contract_falls_back_to_the_last_good_build(change):
    after = refresh(*nightly(newest=dict(NEWER, **change)))
    assert resolved(after) == (GOOD, GOOD_ID, 'apify_newer_build_input_changed')


@pytest.mark.parametrize('newest', [{'unavailable': True}, dict(NEWER, status='FAILED'), {}])
def test_a_missing_latest_build_falls_back_to_the_last_good_build(newest):
    after = refresh(*nightly(newest=newest))
    assert resolved(after) == (GOOD, GOOD_ID, 'apify_newer_build_unavailable')


def test_latest_and_last_good_both_bad_blocks():
    with pytest.raises(SpendBlocked):
        refresh(*nightly(newest=dict(NEWER, contract_ok=False), anchor_ok=False))


def test_a_last_good_build_with_a_bad_contract_does_not_block_a_good_latest_build():
    after = refresh(*nightly(anchor_ok=False))
    assert resolved(after) == ('0.0.700', 'newer-build-id', 'newest')


def test_an_unverified_last_good_build_cannot_be_the_fallback():
    ledger, policy, observation = nightly(newest={'unavailable': True})
    observation['apify']['build_pin_verified'] = False
    with pytest.raises(SpendBlocked):
        refresh(ledger, policy, observation)


def test_a_report_for_another_build_than_the_last_good_one_cannot_be_the_fallback():
    ledger, policy, observation = nightly(newest={'unavailable': True})
    observation['apify']['build_id'] = 'someone-elses-build'
    with pytest.raises(SpendBlocked):
        refresh(ledger, policy, observation)


def test_without_a_last_good_build_the_successor_follows_a_good_latest_build():
    after = refresh(*nightly(last_good=False))
    assert resolved(after) == ('0.0.700', 'newer-build-id', 'newest')


def test_without_a_last_good_build_a_bad_latest_build_blocks():
    with pytest.raises(SpendBlocked):
        refresh(*nightly(last_good=False, newest=dict(NEWER, contract_ok=False)))


def test_under_the_pinned_policy_the_last_good_build_is_the_fallback_before_the_pin():
    after = refresh(*nightly(shape='pinned', newest={'unavailable': True}))
    assert resolved(after) == (GOOD, GOOD_ID, 'apify_newer_build_unavailable')


def test_under_the_pinned_policy_the_pin_is_the_last_resort_while_no_build_is_recorded():
    ledger, policy, observation = nightly(shape='pinned', last_good=False, newest={'unavailable': True})
    assert resolved(refresh(ledger, policy, observation)) == (PIN, PIN_ID, 'apify_newer_build_unavailable')


def test_pinned_mode_ignores_the_last_good_build():
    ledger, policy, observation = nightly(shape='pinned', mode='pinned')
    observation['apify'].update(configured_build=PIN, build_id=PIN_ID, input_schema_sha256='e' * 64,
                                image_digest='sha256:' + 'd' * 64)
    account = refresh(ledger, policy, observation)['providers']['apify']
    assert not any(key.startswith('resolved_') for key in account)
    assert auto.apify_anchor(policy['providers']['apify'], account) == (PIN, PIN_ID)


def test_a_refresh_alone_never_moves_the_last_good_build():
    after = refresh(*nightly())
    assert after['providers']['apify']['last_good_build'] == seed()
    assert 'last_good_build_history' not in after['providers']['apify']


def test_the_observer_inspects_the_last_good_build():
    ledger, policy, _ = nightly()
    view = auto.inspection_policy(policy, ledger)['providers']['apify']
    assert (view['actor_build'], view['actor_build_id']) == (GOOD, GOOD_ID)
    assert 'actor_build' not in policy['providers']['apify']
    ledger['providers']['apify'].pop('last_good_build')
    assert 'actor_build' not in auto.inspection_policy(policy, ledger)['providers']['apify']


def test_the_run_uses_the_last_good_build_when_this_refresh_left_no_resolution():
    ledger, policy, _ = nightly()
    account = ledger['providers']['apify']
    assert auto.approved_apify_build(policy, '', resolution=account) == GOOD
    account.pop('last_good_build')
    with pytest.raises(SpendBlocked):
        auto.approved_apify_build(policy, '', resolution=account)


# ---- the last good pointer ------------------------------------------------------------------------------------

def submitted_ledger(build='0.0.700', *, request_id='run123', policy_shape='successor'):
    ledger, policy, observation = nightly(shape=policy_shape)
    after = refresh(ledger, policy, observation)
    after['reservations']['hold-1'] = {'provider': 'apify', 'operation': OP, 'status': 'reserved',
                                       'max_gross_usd': '0.12', 'request_sha256': 'b' * 64,
                                       **({'provider_request_id': request_id} if request_id else {}),
                                       'submission_metadata': {'build': build}}
    return after, policy


def advance(ledger, policy, build='0.0.700', evidence=None):
    return auto.advance_last_good_build(ledger, policy, build=build, reservation_id='hold-1',
                                        evidence=evidence or {'dataset_record_count': 3}, now=NOW)


def test_a_completed_collection_moves_the_pointer_and_writes_a_receipt():
    ledger, policy = submitted_ledger()
    assert advance(ledger, policy) is True
    account = ledger['providers']['apify']
    pointer = account['last_good_build']
    assert (pointer['number'], pointer['id']) == ('0.0.700', 'newer-build-id')
    assert (pointer['previous_number'], pointer['previous_id']) == (GOOD, GOOD_ID)
    assert pointer['moved_at'] == NOW.isoformat()
    assert len(pointer['evidence_sha256']) == 64
    (receipt,) = account['last_good_build_history']
    assert receipt['number'] == '0.0.700' and receipt['evidence_sha256'] == pointer['evidence_sha256']


def test_every_move_is_a_watch_level_notice():
    ledger, policy = submitted_ledger()
    advance(ledger, policy)
    (notice,) = [n for n in auto.owner_spend_notices(ledger) if n['kind'] == 'apify_last_good_build']
    assert notice['level'] == 'watch' and notice['number'] == '0.0.700' and notice['previous_number'] == GOOD


def test_no_move_when_the_build_is_already_the_pointer():
    ledger, policy = submitted_ledger(build=GOOD)
    ledger['providers']['apify'].update(resolved_build=GOOD, resolved_build_id=GOOD_ID)
    before = copy.deepcopy(ledger)
    assert advance(ledger, policy, build=GOOD) is False
    assert ledger == before


@pytest.mark.parametrize('case', ['not-resolved', 'stale-refresh', 'no-run-id', 'other-build-submitted', 'pinned-mode',
                                  'no-reservation'])
def test_no_move_without_contract_price_and_completed_run_evidence(case):
    ledger, policy = submitted_ledger(request_id=None if case == 'no-run-id' else 'run123',
                                      build='0.0.701' if case == 'other-build-submitted' else '0.0.700')
    account = ledger['providers']['apify']
    if case == 'not-resolved':
        account['resolved_build'] = GOOD
    if case == 'stale-refresh':
        account['resolved_observation_sha256'] = 'c' * 64
    if case == 'pinned-mode':
        policy = copy.deepcopy(policy)
        policy['providers']['apify']['actor_build_mode'] = 'pinned'
    if case == 'no-reservation':
        ledger['reservations'].clear()
    before = copy.deepcopy(ledger)
    assert advance(ledger, policy) is False
    assert ledger == before


def test_the_receipt_history_is_capped():
    ledger, policy = submitted_ledger()
    account = ledger['providers']['apify']
    account['last_good_build_history'] = [dict(seed('0.0.%d' % i, 'b%d' % i)) for i in range(40)]
    advance(ledger, policy)
    history = account['last_good_build_history']
    assert len(history) == auto.LAST_GOOD_HISTORY_LIMIT == 30
    assert history[-1]['number'] == '0.0.700'


def test_the_pointer_moves_under_the_pinned_policy_too():
    ledger, policy = submitted_ledger(policy_shape='pinned')
    assert advance(ledger, policy) is True


# ---- preflight against a mocked Apify --------------------------------------------------------------------------

LATEST_ID = 'default-build-id'


def apify_api(*, anchor_http=200, anchor_required=('username',), latest_http=200, latest_status='SUCCEEDED',
              latest_required=('username',), validate_http=None):
    """Apify with a last good build GOOD/GOOD_ID and a tagged latest build 0.0.711/LATEST_ID."""
    base, requests = provider_client(build=GOOD, default_build='0.0.711')

    def build_record(request, number, status, required):
        body = base._transport.handle_request(request).json()
        body['data'].update(buildNumber=number, status=status)
        body['data']['inputSchema']['required'] = list(required)
        return httpx.Response(200, json=body)

    def handler(request):
        path = request.url.path
        if request.method == 'POST':
            requests.append(request)
            if validate_http is not None:
                return httpx.Response(validate_http, json={'error': {'type': 'x'}})
            body = json.loads(request.content)
            return httpx.Response(400, json={'valid': False}) if 'usernames' in body else \
                httpx.Response(200, json={'valid': True})
        if path == '/v2/actor-builds/' + GOOD_ID:
            if anchor_http != 200:
                return httpx.Response(anchor_http, json={'error': {'type': 'record-not-found'}})
            return build_record(request, GOOD, 'SUCCEEDED', anchor_required)
        if path == '/v2/actor-builds/' + LATEST_ID:
            if latest_http != 200:
                return httpx.Response(latest_http, json={'error': {'type': 'x'}})
            return build_record(request, '0.0.711', latest_status, latest_required)
        return base._transport.handle_request(request)

    return httpx.Client(transport=httpx.MockTransport(handler)), requests


def preflight(client, anchor=True):
    env = {'APIFY_TOKEN': 'DO_NOT_DISCLOSE'}
    if anchor:
        env.update(APIFY_INSTAGRAM_BUILD=GOOD, APIFY_INSTAGRAM_BUILD_ID=GOOD_ID)
    return run_preflight(client, env, now=PREFLIGHT_NOW)['apify']


def test_preflight_reports_a_good_latest_build_and_the_last_good_build():
    report = preflight(apify_api()[0])
    assert report['status'] == 'metadata_verified'
    assert report['configured_build'] == GOOD and report['build_pin_verified'] is True
    assert report['build_contract_ok'] is True
    assert report['newest_build']['number'] == '0.0.711' and report['newest_build']['contract_ok'] is True


def test_preflight_a_bad_last_good_contract_is_reported_but_a_good_latest_build_still_verifies():
    report = preflight(apify_api(anchor_required=())[0])
    assert report['status'] == 'metadata_verified' and report['build_contract_ok'] is False


def test_preflight_latest_and_last_good_both_bad_is_apify_build_missing():
    report = preflight(apify_api(anchor_required=(), latest_required=())[0])
    assert report['status'] == 'apify_build_missing'


def test_preflight_last_good_missing_and_latest_bad_is_apify_build_missing():
    report = preflight(apify_api(anchor_http=404, latest_status='FAILED')[0])
    assert report['status'] == 'apify_build_missing'


def test_preflight_without_a_last_good_build_inspects_the_latest_build_only():
    report = preflight(apify_api()[0], anchor=False)
    assert report['status'] == 'metadata_verified'
    assert report['configured_build'] is None and report['build_id'] == LATEST_ID
    assert report['newest_build']['id'] == LATEST_ID


def test_preflight_without_a_last_good_build_and_a_bad_latest_build_is_apify_build_missing():
    report = preflight(apify_api(latest_required=())[0], anchor=False)
    assert report['status'] == 'apify_build_missing'


@pytest.mark.parametrize('where', ['anchor', 'latest'])
@pytest.mark.parametrize('http', [429, 500, 503])
def test_preflight_a_transient_status_at_either_build_is_unavailable(where, http):
    client, _ = apify_api(**{where + '_http': http})
    report = preflight(client)
    assert report['status'] == 'unavailable' and report['http_status'] == http


def test_preflight_a_transient_validation_answer_on_the_latest_build_is_unavailable():
    client, _ = apify_api(validate_http=503)
    report = preflight(client)
    assert report['status'] == 'unavailable' and report['http_status'] == 503


def test_preflight_a_transport_failure_on_the_latest_build_is_unavailable():
    base, _ = apify_api()

    def handler(request):
        if request.url.path == '/v2/actor-builds/' + LATEST_ID:
            raise httpx.ConnectError('reset')
        return base._transport.handle_request(request)

    report = preflight(httpx.Client(transport=httpx.MockTransport(handler)))
    assert report['status'] == 'unavailable' and report['transport_error'] is True


def maintenance_exit(monkeypatch, tmp_path, capsys, report):
    """Run the maintenance CLI with an observer that sees this Apify report."""
    from tests.test_apify_build_fallback import cli_exit
    return cli_exit(monkeypatch, tmp_path, capsys, report)


@pytest.mark.parametrize('report,code', [
    ({'status': 'unavailable', 'http_status': 503}, 75),
    ({'status': 'unavailable', 'http_status': None, 'transport_error': True}, 75),
    ({'status': 'apify_build_missing', 'http_status': 404}, 2),
])
def test_the_maintenance_exit_codes_stay(monkeypatch, tmp_path, capsys, report, code):
    assert maintenance_exit(monkeypatch, tmp_path, capsys, report)[0] == code


def test_build_contract_ok_is_kept_in_the_private_report():
    assert 'build_contract_ok' in maintenance.PROVIDER_KEYS


# ---- collection: the real collector through the real guard --------------------------------------------------

def collection_guard(*, last_good=True, anchor_ok=True):
    ledger, policy, observation = priced_setup()
    apify = policy['providers']['apify']
    successor(policy)
    ledger.update(credential_binding_required=True, budget_scope='new_requests_after_cutoff')
    ledger['automatic_policy_sha256'] = auto.digest(policy)
    if last_good:
        ledger['providers']['apify']['last_good_build'] = seed()
    observation['apify'].update(configured_build=GOOD if last_good else None, build_id=GOOD_ID if last_good else None,
                                build_contract_ok=last_good and anchor_ok, newest_build=dict(NEWER),
                                image_digest=None)
    refreshed = auto.prepare_refresh(ledger, policy, observation, expected_policy_sha=auto.digest(policy),
                                     now=NOW)['after']
    for item in refreshed['providers'].values():
        item['verified_at'] = '2026-10-27T00:00:00Z'
    store = MemoryLedger(refreshed)
    guard = AutomaticBudgetGuard(store, policy, auto.digest(policy), lambda: NOW,
                                 credential_fingerprints={'gemini': 'a' * 16, 'bfl': 'b' * 16, 'apify': 'c' * 16},
                                 require_credential_binding=True)
    assert apify is policy['providers']['apify']
    return guard, store


POST = {'ownerUsername': 'handle01', 'shortCode': 'abc123', 'url': 'https://www.instagram.com/p/abc123/',
        'caption': 'A post', 'timestamp': '2026-10-31T10:00:00Z'}


def run(monkeypatch, start, *, run_status='SUCCEEDED', last_good=True, anchor_ok=True, dataset=(POST,)):
    """start(build) -> httpx.Response | Exception for each start POST; runs report the build they were started on."""
    guard, store = collection_guard(last_good=last_good, anchor_ok=anchor_ok)
    posted = []

    def handle(request):
        if request.method == 'POST':
            build = request.url.params['build']
            posted.append(build)
            answer = start(build)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if request.url.path.endswith('/dataset/items'):
            return httpx.Response(200, json=list(dataset))
        return httpx.Response(200, json={'data': lifecycle_tests.run_body(run_status, buildNumber=posted[-1])})

    lifecycle_tests.wire(monkeypatch, handle)
    monkeypatch.setattr(provider_lifecycle, 'utc_now', lambda: NOW.isoformat().replace('+00:00', 'Z'))
    error = None
    try:
        collectors.fetch_instagram_batch(['handle01', 'handle02'], 'fixture-private-key', spend_guard=guard)
    except IngestionUnavailable as exc:
        error = exc
    ledger = store.mutate(lambda d: copy.deepcopy(d))
    holds = [r for r in ledger['reservations'].values() if r['provider'] == 'apify']
    return posted, holds, ledger['providers']['apify'], error


def started(build):
    return httpx.Response(201, json={'data': lifecycle_tests.run_body('RUNNING', buildNumber=build)})


def build_refused(status=404, kind='record-not-found', message='Build with tag "0.0.700" was not found'):
    return httpx.Response(status, json={'error': {'type': kind, 'message': message}})


def test_a_good_run_on_the_latest_build_moves_the_pointer(monkeypatch):
    posted, holds, account, error = run(monkeypatch, started)
    assert error is None and posted == ['0.0.700']
    assert account['last_good_build']['number'] == '0.0.700'
    assert account['last_good_build']['previous_number'] == GOOD
    assert len(account['last_good_build_history']) == 1


def moves_logged(caplog):
    return [r for r in caplog.records if 'last good build moved' in r.getMessage()]


def test_a_pointer_move_from_a_collection_is_logged_with_its_evidence(monkeypatch, caplog):
    posted, holds, account, error = run(monkeypatch, started)
    pointer = account['last_good_build']
    (record,) = moves_logged(caplog)
    line = record.getMessage()
    assert record.levelno >= logging.WARNING   # visible with Python's default logging, which the repo never lowers
    assert error is None and pointer['number'] == '0.0.700'
    assert '0.0.700' in line and GOOD in line and pointer['evidence_sha256'] in line


def test_a_first_pointer_move_logs_no_previous_build(monkeypatch, caplog):
    posted, holds, account, error = run(monkeypatch, started, last_good=False)
    assert error is None and account['last_good_build']['previous_number'] is None
    (record,) = moves_logged(caplog)
    line = record.getMessage()
    assert '0.0.700' in line and 'None' not in line and 'previous' not in line


def test_a_run_on_the_current_pointer_logs_no_move(monkeypatch, caplog):
    caplog.set_level('INFO', logger=collectors.logger.name)
    posted, _, account, error = run(monkeypatch, lambda b: build_refused() if b == '0.0.700' else started(b))
    assert error is None and posted == ['0.0.700', GOOD] and account['last_good_build'] == seed()
    assert not moves_logged(caplog)


def test_a_run_that_fails_mid_way_never_moves_the_pointer_or_replays(monkeypatch):
    posted, holds, account, error = run(monkeypatch, started, run_status='FAILED')
    assert error is not None and posted == ['0.0.700'] and len(holds) == 1
    assert account['last_good_build'] == seed()


def test_a_definitive_build_refusal_falls_back_to_the_last_good_build(monkeypatch):
    posted, holds, account, error = run(monkeypatch, lambda b: build_refused() if b == '0.0.700' else started(b))
    assert error is None and posted == ['0.0.700', GOOD]
    refused, ran = sorted(holds, key=lambda r: r['created_at'] + r.get('submitted_at', ''))
    refused = next(r for r in holds if 'provider_request_id' not in r)
    assert refused['status'] == 'settled' and refused['actual_gross_usd'] == '0'
    assert refused['billing_reference'].startswith('apify_start_refused:')
    assert account['last_good_build'] == seed()   # the fallback is already the pointer: no move


@pytest.mark.parametrize('answer', [
    pytest.param(lambda b: httpx.Response(500, json={'error': {'type': 'internal-error'}}), id='5xx'),
    pytest.param(lambda b: httpx.Response(429, json={'error': {'type': 'rate-limit-exceeded'}}), id='429'),
    pytest.param(lambda b: httpx.ReadTimeout('lost'), id='timeout'),
    pytest.param(lambda b: httpx.RemoteProtocolError('lost response'), id='lost-response'),
    pytest.param(lambda b: build_refused(message='Actor was not found'), id='404-not-about-the-build'),
    pytest.param(lambda b: httpx.Response(404, json={'data': lifecycle_tests.run_body('RUNNING')}), id='404-with-run'),
    pytest.param(lambda b: httpx.Response(403, json={'error': {'type': 'insufficient-permissions',
                                                               'message': 'build'}}), id='403'),
])
def test_an_ambiguous_start_failure_never_replays_or_opens_a_second_hold(monkeypatch, answer):
    posted, holds, account, error = run(monkeypatch, answer)
    assert error is not None and posted == ['0.0.700'] and len(holds) == 1
    assert holds[0]['status'] != 'settled' or 'apify_start_refused' not in holds[0].get('billing_reference', '')
    assert account['last_good_build'] == seed()


def test_an_invalid_dataset_never_replays_or_moves_the_pointer(monkeypatch):
    guard_posts = []

    def answer(build):
        guard_posts.append(build)
        return started(build)

    original = lifecycle_tests.wire

    def wire(monkeypatch_, handle):
        def bad_dataset(request):
            if request.url.path.endswith('/dataset/items'):
                return httpx.Response(200, json={'not': 'a list'})
            return handle(request)
        original(monkeypatch_, bad_dataset)

    monkeypatch.setattr(lifecycle_tests, 'wire', wire)
    posted, holds, account, error = run(monkeypatch, answer)
    assert error is not None and posted == ['0.0.700'] and len(holds) == 1
    assert account['last_good_build'] == seed()


def test_a_refusal_of_the_last_good_build_itself_does_not_retry(monkeypatch):
    posted, holds, account, error = run(monkeypatch, lambda b: build_refused(), last_good=True)
    assert error is not None and posted == ['0.0.700', GOOD]
    assert all(r['status'] == 'settled' and r['actual_gross_usd'] == '0' for r in holds) and len(holds) == 2


def test_a_refusal_without_a_last_good_build_releases_the_hold_and_stops(monkeypatch):
    posted, holds, account, error = run(monkeypatch, lambda b: build_refused(), last_good=False)
    assert error is not None and posted == ['0.0.700'] and len(holds) == 1
    assert holds[0]['actual_gross_usd'] == '0'


def test_the_observer_sends_no_build_pin_when_the_policy_and_ledger_have_none(monkeypatch):
    from scripts import provider_preflight
    from src.zeitgeist import automatic_spend_runtime as runtime
    from tests.test_apify_build_fallback import POLICY
    seen = {}

    def fake(client, env, **kwargs):
        seen.update(env)
        return {'apify': {'status': 'apify_build_missing', 'http_status': 404}, 'gemini': {}, 'bfl': {}}

    monkeypatch.setattr(provider_preflight, 'run_preflight', fake)
    policy = successor(copy.deepcopy(POLICY))
    with pytest.raises(SpendBlocked):
        runtime.observe_provider_metadata(policy, {'APIFY_TOKEN': 't'}, NOW)
    assert seen.get('APIFY_TOKEN') == 't'     # the preflight ran
    assert 'APIFY_INSTAGRAM_BUILD' not in seen and 'APIFY_INSTAGRAM_BUILD_ID' not in seen


def test_maintenance_hands_the_observer_the_last_good_build(monkeypatch):
    from src.zeitgeist import automatic_spend_runtime as runtime
    ledger, policy, observation = nightly()

    class Snapshot:
        def __init__(self, value):
            self.value, self.exists = value, value is not None
        def to_dict(self):
            return copy.deepcopy(self.value)

    documents = {'policy_' + auto.digest(policy): policy, '2026-10': ledger}
    store = type('Store', (), {'read': lambda self, key: Snapshot(documents.get(key)), 'commit': lambda self, w: None})()
    monkeypatch.setattr(runtime, '_data', lambda snapshot: snapshot.to_dict() if snapshot.exists else None)
    seen = []
    runtime.maintain_spend_control(store, expected_policy_sha=auto.digest(policy), now=NOW,
                                   observer=lambda view, now: seen.append(view) or observation)
    (view,) = seen
    assert (view['providers']['apify']['actor_build'], view['providers']['apify']['actor_build_id']) == (GOOD, GOOD_ID)


# ---- review fixes ----------------------------------------------------------------------------------------------

def test_a_refresh_records_a_fallback_only_for_an_anchor_it_verified():
    account = refresh(*nightly())['providers']['apify']
    assert (account['fallback_build'], account['fallback_build_id']) == (GOOD, GOOD_ID)
    assert account['fallback_observation_sha256'] == account['automatic_observation_sha256']
    unverified = refresh(*nightly(anchor_ok=False))['providers']['apify']
    assert not any(key.startswith('fallback_') for key in unverified)


def test_a_refused_start_does_not_retry_on_a_last_good_build_tonight_did_not_verify(monkeypatch):
    posted, holds, account, error = run(monkeypatch, lambda b: build_refused() if b == '0.0.700' else started(b),
                                        anchor_ok=False)
    assert error is not None and posted == ['0.0.700'] and len(holds) == 1
    assert holds[0]['actual_gross_usd'] == '0'


def test_a_failed_ledger_read_never_offers_a_fallback_build():
    class Broken:
        def mutate(self, fn):
            raise RuntimeError('ledger unreachable')
    guard = type('Guard', (), {'ledger': Broken(), 'automatic_policy': nightly(shape='pinned')[1]})()
    assert collectors._apify_fallback_build(guard) is None


@pytest.mark.parametrize('dataset', [(), ({'error': 'not_found', 'url': 'https://www.instagram.com/handle01',
                                           'username': 'handle01'},)])
def test_an_accepted_batch_without_posts_does_not_move_the_pointer(monkeypatch, dataset):
    posted, holds, account, error = run(monkeypatch, started, dataset=dataset)
    assert error is None and account['last_good_build'] == seed()


def test_a_frozen_or_foreign_ledger_never_takes_a_pointer_move():
    guard, store = collection_guard()
    for change in ({'closed_for_rollover': True}, {'automatic_policy_sha256': 'f' * 64}):
        document = store.mutate(lambda d: copy.deepcopy(d))
        document['reservations']['hold-1'] = {'provider': 'apify', 'provider_request_id': 'run1',
                                              'submission_metadata': {'build': '0.0.700'}}
        document.update(change)
        frozen = MemoryLedger(document)
        guard.ledger = frozen
        assert guard.record_apify_last_good_build('hold-1', '0.0.700', {}) is False
        assert frozen.document['providers']['apify']['last_good_build'] == seed()


# ---- the month rollover --------------------------------------------------------------------------------------

HANDOFF_AT = datetime(2026, 11, 1, 0, 1, tzinfo=timezone.utc)


@pytest.mark.parametrize('shape', ['successor', 'pinned'])
def test_the_month_handoff_carries_the_pointer_and_its_history_into_the_new_month(shape):
    ledger, policy, observation = nightly(shape=shape)
    account = ledger['providers']['apify']
    older = seed('0.0.630', 'older-build-id')
    account['last_good_build'] = seed()
    account['last_good_build_history'] = [older, seed()]
    observation['observed_at'] = HANDOFF_AT.isoformat()
    for snapshot in observation['price_snapshots'].values():
        snapshot['observed_at'] = HANDOFF_AT.isoformat()
    source_before = copy.deepcopy(ledger)

    plan = auto.prepare_month_handoff(
        ledger, policy, observation, expected_policy_sha=auto.digest(policy),
        source_identity=dict(auto.TARGET, document_id='2026-10', update_time=HANDOFF_AT.isoformat()), now=HANDOFF_AT)

    carried = plan['destination_after']
    assert carried['month'] == '2026-11'
    destination = carried['providers']['apify']
    assert json.dumps(destination['last_good_build'], sort_keys=True) == json.dumps(
        source_before['providers']['apify']['last_good_build'], sort_keys=True)
    assert json.dumps(destination['last_good_build_history'], sort_keys=True) == json.dumps(
        source_before['providers']['apify']['last_good_build_history'], sort_keys=True)
    assert destination['last_good_build_history'][-1] == destination['last_good_build']
    assert ledger == source_before
