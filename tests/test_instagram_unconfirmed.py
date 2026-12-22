"""A night on which the service that reads Instagram can't be confirmed goes on without it.

The spend check confirms three paid services before any source is read. With ZEITGEIST_WITHOUT_INSTAGRAM and the
stored-post fallback on, a failed check of the Instagram service closes that one service for the night. The other two
still stop the night, and the switch alone changes nothing about what a paid call may cost.
"""
import copy
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from scripts import maintain_spend_control as cli, provider_preflight
from src.zeitgeist import automatic_spend as auto, automatic_spend_runtime as runtime
from src.zeitgeist import bfl_tariff, collectors, gemini_tariff, intake, owner_alert
from src.zeitgeist.automatic_guard import AutomaticBudgetGuard
from src.zeitgeist.owner_reasons import REASONS, resolve
from src.zeitgeist.spend_guard import MemoryLedger, SpendBlocked, refused_before_dispatch
from tests import test_provider_lifecycle_receipts as lifecycle_tests
from tests.test_apify_last_good_build import successor
from tests.test_apify_price_band import setup as priced_setup
from tests.test_automatic_spend import NOW, fixtures
from tests.test_automatic_spend_runtime import PrivateWire, _NoNetworkClient, setup
from tests.test_provider_unreachable_transient import REFUSED, UNREACHABLE, replaced, together, unavailable

HOLD = {'provider': 'apify', 'operation': 'batch', 'max_gross_usd': '.10', 'status': 'reserved',
        'created_at': '2026-10-31T03:00:00+00:00'}


def nested(*path, value):
    def change(obs):
        for key in path[:-1]:
            obs = obs[key]
        obs[path[-1]] = value
    return change


def without(*path):
    def change(obs):
        for key in path[:-1]:
            obs = obs[key]
        del obs[path[-1]]
    return change


def fine(obs):
    pass


GONE = {
    'no-answer': unavailable('apify', transport=True),
    'outage': unavailable('apify', 503),
    'key-refused': unavailable('apify', 401),
    'key-missing': replaced('apify', {'status': 'missing_credentials'}),
    'scraper-gone': replaced('apify', {'status': 'apify_build_missing', 'http_status': 404}),
    'price-changed': nested('apify', 'pricing', value={'post': '.0170'}),
    'other-account': nested('apify', 'account_fingerprint', value='someone-else'),
    'plan-changed': nested('apify', 'billing', 'plan', 'id', value='STARTER'),
    'job-running': nested('apify', 'billing', 'active_actor_job_count', value=1),
    'cycle-over': nested('apify', 'billing', 'usage_cycle', value={
        'startAt': '2026-09-26T00:00:00Z', 'endAt': '2026-10-25T23:59:59.999Z'}),
    'no-bill': without('apify', 'billing'),
    'no-plan': nested('apify', 'billing', 'plan', value=None),
    'no-plan-price': without('apify', 'billing', 'plan', 'monthlyBasePriceUsd'),
    'no-cycle': without('apify', 'billing', 'usage_cycle'),
    'no-cycle-start': without('apify', 'billing', 'usage_cycle', 'startAt'),
    'odd-cycle-end': nested('apify', 'billing', 'usage_cycle', 'endAt', value='soon'),
    'no-credit': without('apify', 'billing', 'remaining_included_credit_usd'),
    'odd-credit': nested('apify', 'billing', 'remaining_included_credit_usd', value=[]),
    'no-prices': without('apify', 'pricing'),
}


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setenv(intake.WITHOUT_INSTAGRAM, '1')
    monkeypatch.setenv(intake.FALLBACK, '1')


@pytest.fixture(autouse=True)
def naps(monkeypatch):
    slept = []
    monkeypatch.setattr(runtime.time, 'sleep', slept.append)
    return slept


@pytest.fixture
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr(owner_alert, 'emit', lambda entry, **kw: sent.append(entry['jsonPayload']['code']) or True)
    return sent


def spend_check(monkeypatch, capsys, *changes):
    """The real command, observer and books. Only the network, the price pages, the store and the clock are fakes.

    `changes` holds one for each time the services are asked; the last one stays.
    """
    ledger, policy, observation = priced_setup()
    sha = auto.digest(policy)
    wire = PrivateWire(monkeypatch, {'policy_' + sha: policy, ledger['month']: ledger})
    prices = observation.pop('price_snapshots')
    answers = [copy.deepcopy(observation) for _ in changes]
    for answer, change in zip(answers, changes):
        change(answer)
    monkeypatch.setenv('SPEND_POLICY_SHA256', sha)
    monkeypatch.setattr(cli, 'PrivateFirestoreStore', lambda: wire.store)
    monkeypatch.setattr(runtime.httpx, 'Client', _NoNetworkClient)
    monkeypatch.setattr(provider_preflight, 'APIFY_ACTOR', 'pinned')
    monkeypatch.setattr(provider_preflight, 'run_preflight',
                        lambda *a, **k: answers.pop(0) if len(answers) > 1 else copy.deepcopy(answers[0]))
    monkeypatch.setattr(bfl_tariff, 'observe_bfl_flux3_tariff', lambda *a, **k: prices['bfl'])
    monkeypatch.setattr(gemini_tariff, 'observe_gemini_tariff', lambda *a, **k: prices['gemini'])
    monkeypatch.setattr(cli, 'maintain_spend_control',
                        lambda store, **options: runtime.maintain_spend_control(store, now=NOW, **options))

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    monkeypatch.setattr(cli, 'datetime', Frozen)
    code = cli.main(['--apply'])
    return code, json.loads(capsys.readouterr().out), wire


def prepare(ledger, policy, observation, *, now=NOW, spare=True):
    return auto.prepare_refresh(ledger, policy, observation, expected_policy_sha=auto.digest(policy), now=now,
                                spare_instagram=spare)['after']


@pytest.mark.parametrize('change', GONE.values(), ids=GONE)
def test_the_night_goes_on_when_only_the_instagram_service_fails_its_check(
        monkeypatch, capsys, switched_on, mails, change):
    code, summary, wire = spend_check(monkeypatch, capsys, change)
    assert (code, summary) == (0, {'status': 'refreshed', 'operation': 'refresh', 'month': '2026-10'})
    accounts = wire.docs['2026-10']['providers']
    assert accounts['apify']['unconfirmed'] == {'since': NOW.isoformat(), 'observed_at': NOW.isoformat()}
    assert all('unconfirmed' not in accounts[name] for name in ('gemini', 'bfl'))
    assert all(accounts[name]['automatic_observed_at'] == NOW.isoformat() for name in ('gemini', 'bfl'))
    assert len(wire.posts) == 1


@pytest.mark.parametrize('missing', [intake.WITHOUT_INSTAGRAM, intake.FALLBACK])
@pytest.mark.parametrize('change,expected', [
    (GONE['outage'], (75, UNREACHABLE)), (GONE['key-refused'], (2, REFUSED)),
    (GONE['price-changed'], (2, 'automatic-apify-account-free-grant-usage-cycle-build-or-pricing-changed')),
], ids=['outage', 'key-refused', 'price-changed'])
def test_without_both_switches_the_night_stops_as_before(monkeypatch, capsys, switched_on, mails, missing, change, expected):
    monkeypatch.delenv(missing)
    code, summary, wire = spend_check(monkeypatch, capsys, change)
    assert (code, summary['code']) == expected and wire.posts == []


@pytest.mark.parametrize('other,expected', [
    (unavailable('gemini', 401), (2, REFUSED)), (unavailable('bfl', 402), (2, REFUSED)),
    (unavailable('gemini', 503), (75, UNREACHABLE)), (unavailable('bfl', transport=True), (75, UNREACHABLE)),
    (nested('bfl', 'credential_fingerprint', value='f' * 16), (2, REFUSED)),
], ids=['gemini-key', 'bfl-credit', 'gemini-outage', 'bfl-no-answer', 'bfl-other-key'])
@pytest.mark.parametrize('instagram', [GONE['outage'], GONE['key-refused'], fine],
                         ids=['instagram-out', 'instagram-refused', 'instagram-fine'])
def test_the_other_two_services_still_stop_the_night(
        monkeypatch, capsys, switched_on, mails, other, expected, instagram):
    code, summary, wire = spend_check(monkeypatch, capsys, together(instagram, other))
    assert (code, summary['code']) == expected and wire.posts == []


def test_a_short_outage_costs_two_more_free_reads_and_no_posts(monkeypatch, capsys, switched_on, mails, naps):
    _, _, wire = spend_check(monkeypatch, capsys, GONE['outage'], GONE['no-answer'], fine)
    assert naps == [30, 90] and mails == []
    assert 'unconfirmed' not in wire.docs['2026-10']['providers']['apify']


def test_a_longer_outage_closes_the_service_after_the_last_read(monkeypatch, capsys, switched_on, mails, naps):
    code, _, wire = spend_check(monkeypatch, capsys, GONE['outage'])
    assert code == 0 and naps == [30, 90] and len(wire.posts) == 1
    assert 'unconfirmed' in wire.docs['2026-10']['providers']['apify']


@pytest.mark.parametrize('change', [GONE['key-refused'], GONE['price-changed'], fine],
                         ids=['key-refused', 'price-changed', 'fine'])
def test_a_clear_answer_is_not_asked_for_again(monkeypatch, capsys, switched_on, mails, naps, change):
    assert spend_check(monkeypatch, capsys, change)[0] == 0 and naps == []


def test_without_the_switch_an_outage_is_not_asked_again_here(monkeypatch, capsys, mails, naps):
    assert spend_check(monkeypatch, capsys, GONE['outage'])[0] == 75 and naps == []


def test_a_fault_in_another_answer_is_never_taken_for_instagrams():
    ledger, policy, observation = fixtures()
    del observation['bfl']['balance_credits']
    with pytest.raises(Exception) as caught:
        prepare(ledger, policy, observation)
    with pytest.raises(type(caught.value)):
        prepare(ledger, policy, observation, spare=False)


def test_a_changed_price_at_another_service_still_stops_the_night():
    ledger, policy, observation = fixtures()
    GONE['outage'](observation)
    observation['price_snapshots']['bfl']['sha256'] = 'f' * 64
    with pytest.raises(SpendBlocked, match='Primary price snapshot changed'):
        prepare(ledger, policy, observation)


def test_a_ledger_that_names_another_instagram_account_still_stops_the_night():
    ledger, policy, observation = fixtures()
    ledger['providers']['apify']['account_id'] = 'not-the-approved-one'
    with pytest.raises(SpendBlocked, match='Pinned provider identity'):
        prepare(ledger, policy, observation)


def test_open_charges_that_the_month_cannot_carry_still_stop_the_night():
    ledger, policy, observation = fixtures()
    ledger['reservations'] = {'open': {**HOLD, 'max_gross_usd': '4.50'}, 'other': {
        **HOLD, 'provider': 'gemini', 'operation': next(iter(ledger['providers']['gemini']['operation_caps_usd'])),
        'max_gross_usd': '2.40'}}
    observation['apify']['billing']['remaining_included_credit_usd'] = '1.00'
    with pytest.raises(SpendBlocked, match='exhaust the approved monthly cash ceiling'):
        prepare(ledger, policy, observation)


def test_the_closed_service_keeps_its_books():
    ledger, policy, observation = fixtures()
    ledger['reservations'] = {'open': copy.deepcopy(HOLD)}
    before = copy.deepcopy(ledger['providers']['apify'])
    GONE['price-changed'](observation)
    after = prepare(ledger, policy, observation)
    marker = after['providers']['apify'].pop('unconfirmed')
    assert marker['since'] == NOW.isoformat() and after['providers']['apify'] == before
    assert after['reservations'] == {'open': HOLD} and auto.cash_exposure(after) == auto.cash_exposure(ledger)


def test_the_month_changes_while_the_service_is_closed(monkeypatch):
    new_year = datetime(2026, 11, 1, 0, 1, tzinfo=timezone.utc)
    wire, sha, observe, observation = setup(monkeypatch, new_year)
    wire.docs['2026-10']['reservations'] = {'open': copy.deepcopy(HOLD)}
    GONE['key-refused'](observation)
    result = runtime.maintain_spend_control(wire.store, expected_policy_sha=sha, apply=True, now=new_year,
        observer=lambda policy, now: copy.deepcopy(observation), spare_instagram=True)
    assert result.status == 'handed_off'
    november = wire.docs['2026-11']
    assert november['providers']['apify']['unconfirmed']['since'] == new_year.isoformat()
    assert november['reservations']['open']['status'] == 'reserved'
    assert november['reservations']['open']['max_gross_usd'] == '.10'
    assert wire.docs['2026-10']['closed_for_rollover'] is True


def test_the_service_opens_again_at_the_first_good_check():
    ledger, policy, observation = fixtures()
    good = copy.deepcopy(observation)
    GONE['outage'](observation)
    closed = prepare(ledger, policy, observation)
    opened = prepare(closed, policy, good)
    assert opened == prepare(ledger, policy, good) and 'unconfirmed' not in opened['providers']['apify']


def closed_guard(now):
    """A service that passed its check at NOW and fails it at `now`, with the real guard over that ledger."""
    ledger, policy, observation = priced_setup()
    successor(policy)
    ledger.update(credential_binding_required=True, budget_scope='new_requests_after_cutoff',
                  automatic_policy_sha256=auto.digest(policy))
    observation['apify'].update(configured_build=None, build_id=None, build_contract_ok=False, image_digest=None,
        newest_build={'number': '0.0.700', 'id': 'newest-build', 'status': 'SUCCEEDED', 'contract_ok': True,
                      'validation_ok': True})
    open_ = prepare(ledger, policy, observation)
    for item in open_['providers'].values():
        item['verified_at'] = '2026-10-27T00:00:00Z'

    def guard(document):
        return AutomaticBudgetGuard(MemoryLedger(document), policy, auto.digest(policy), lambda: now,
            credential_fingerprints={'gemini': 'a' * 16, 'bfl': 'b' * 16, 'apify': 'c' * 16},
            require_credential_binding=True)
    later = copy.deepcopy(observation)
    later['observed_at'] = now.isoformat()
    for price in later['price_snapshots'].values():
        price['observed_at'] = now.isoformat()
    GONE['outage'](later)
    return guard(open_), guard(prepare(open_, policy, later, now=now))


def read_instagram(monkeypatch, guard):
    asked = []

    def answer(request):
        asked.append(str(request.url))
        return httpx.Response(500)
    lifecycle_tests.wire(monkeypatch, answer)
    try:
        collectors.fetch_instagram_batch(['handle01'], 'fixture-private-key', spend_guard=guard, skip_bad_records=True)
    except Exception as error:
        return asked, error
    return asked, None


def test_no_request_reaches_a_closed_service_even_hours_after_a_good_check(monkeypatch):
    # The last good check is still under a day old, which was enough for a paid call before.
    was_open, closed = closed_guard(NOW + timedelta(hours=3))
    asked, _ = read_instagram(monkeypatch, was_open)
    assert asked  # the same call reaches the service while it is open
    asked, error = read_instagram(monkeypatch, closed)
    assert asked == [] and refused_before_dispatch(error)
    assert closed.ledger.mutate(lambda document: document['reservations']) == {}


def test_a_closed_service_takes_no_new_charge_and_the_others_do():
    _, closed = closed_guard(NOW)
    operations = {name: next(iter(account['operation_caps_usd']))
                  for name, account in closed.ledger.mutate(lambda d: copy.deepcopy(d['providers'])).items()}
    with pytest.raises(SpendBlocked, match='could not be confirmed'):
        closed._validate(closed.ledger.mutate(copy.deepcopy), 'apify')
    for name in ('gemini', 'bfl'):
        assert closed._validate(closed.ledger.mutate(copy.deepcopy), name)['operation_caps_usd'][operations[name]]


def test_one_private_mail_on_the_first_night_only(monkeypatch, capsys, switched_on, mails):
    code, _, wire = spend_check(monkeypatch, capsys, GONE['key-refused'])
    assert code == 0 and mails == ['instagram-unconfirmed']
    after = copy.deepcopy(wire.docs['2026-10'])
    # The next check, also failed: the first night's date stays and nobody is told twice.
    later = NOW + timedelta(minutes=30)
    _, policy, observation = priced_setup()
    observation['observed_at'] = later.isoformat()
    GONE['key-refused'](observation)
    plan = {'after': prepare(after, policy, observation, now=later)}
    assert plan['after']['providers']['apify']['unconfirmed'] == {
        'since': NOW.isoformat(), 'observed_at': later.isoformat()}
    cli._tell_owner_instagram_is_closed(runtime.MaintenanceResult('refreshed', 'refresh', '2026-10', plan), {})
    assert len(mails) == 1


def test_the_mail_also_goes_out_when_the_month_changes_that_night(mails):
    marker = {'unconfirmed': {'since': NOW.isoformat(), 'observed_at': NOW.isoformat()}}
    cli._tell_owner_instagram_is_closed(runtime.MaintenanceResult('handed_off', 'handoff', '2026-11', {
        'source_after': {}, 'destination_after': {'providers': {'apify': marker}}}), {})
    assert mails == ['instagram-unconfirmed']


def test_a_mail_that_fails_never_stops_the_night(monkeypatch, capsys, switched_on):
    monkeypatch.setattr(owner_alert, 'notify', lambda **kw: 1 / 0)
    assert spend_check(monkeypatch, capsys, GONE['outage'])[0] == 0


def test_the_mail_has_its_own_words():
    assert resolve(stage='spend_maintenance', code='instagram-unconfirmed') == (
        'instagram-unconfirmed', REASONS['instagram-unconfirmed'])


def test_a_good_check_writes_the_same_books_with_the_switch_on_or_off(monkeypatch, capsys, mails):
    _, _, off = spend_check(monkeypatch, capsys, fine)
    monkeypatch.setenv(intake.WITHOUT_INSTAGRAM, '1')
    monkeypatch.setenv(intake.FALLBACK, '1')
    _, _, on = spend_check(monkeypatch, capsys, fine)
    assert on.docs == off.docs and mails == []
