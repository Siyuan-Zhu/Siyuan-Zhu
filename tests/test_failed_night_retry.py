"""What a failed night does today: the claim it leaves, and what every later try that night does with it.

These tests describe the behaviour as it is, not as it should be. Each night runs the real refresh, the real
generation entry point, the real claim code and the real owner tool on one in-memory store. The providers are
fakes. No network, no Firestore, no paid call.

Not exercised here: the choice, made outside this repository, to start the workflow by hand later in the night, and
a real process kill (the state from just before the paid call is put back).
"""
import copy
from datetime import date, datetime, timedelta, timezone
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from google.genai import types

from scripts import complete_daily_outcome, owner_alert_step, owner_repair, publish_readme
from scripts import refresh_daily_digest as daily
from scripts import run_zeitgeist
from src.state_store import FirestoreStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import collectors, edition_execution, owner_alert, provider_lifecycle, visual_router
from src.zeitgeist.publication import write_publication_manifest
from src.zeitgeist.spend_guard import SpendBlocked, guard_genai_client, refused_before_dispatch
from tests import test_provider_lifecycle_receipts as lifecycle_tests
from tests.test_apify_last_good_build import build_refused, collection_guard
from tests.test_automatic_guard import budget, client, generate
from tests.test_automatic_spend import NOW as GUARD_NOW
from tests.test_owner_repair import GOOD_ENV, FakeClient, FakeRunner
from tests.test_pipeline_launch_acceptance import _live_fixture
from tests.test_understanding_pipeline import HISTORY, _clusters, _reply

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = 'editorial_executions'
MAINTENANCE, GENERATION, README = ('scripts/maintain_spend_control.py', 'scripts/run_zeitgeist.py',
                                   'scripts/build_readme.py')


class Night:
    """One edition date: several workflow runs, each on a fresh checkout, sharing one store and one claim."""

    runner = None   # called first with each command of a run, so a test can let one fail

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.patch, self.sent, self.runs = tmp_path, monkeypatch, [], 0
        self.pulse = json.loads((ROOT / 'data/zeitgeist_state.json').read_text())
        self.day = date.fromisoformat(self.pulse['date']) + timedelta(days=1)
        self.start = datetime.combine(self.day, datetime.min.time(), tzinfo=timezone.utc).replace(hour=7)
        self.now = self.start
        self.client = FakeClient()
        self.store = FirestoreStateStore(client=self.client, project_id='synthetic', collection_prefix='',
                                         canonical_only=True)
        self.store.load_pulse_state = lambda: copy.deepcopy(self.pulse)
        night = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return night.now
        monkeypatch.setattr(daily, 'datetime', Clock)
        monkeypatch.setattr(edition_execution, 'datetime', Clock)
        monkeypatch.setattr(owner_alert, 'emit', lambda entry, **kw: self.sent.append(entry['jsonPayload']) or True)

    @property
    def claim(self):
        return copy.deepcopy(self.client.docs[(CLAIMS, str(self.day))][0])

    @property
    def alerts(self):
        return [(entry['class'], entry['code']) for entry in self.sent if entry['class'] != 'heartbeat']

    def place(self, trigger):
        """The machine's own variables, in the process and as the run is given them."""
        env = {'GITHUB_RUN_ID': str(1000 + self.runs), 'GITHUB_RUN_ATTEMPT': '1'}
        for name, value in env.items():
            self.patch.setenv(name, value)
        return {**env, 'GITHUB_EVENT_NAME': trigger}

    def run(self, generation, *, minutes=0, trigger='schedule', commit='a' * 40, killed=False):
        """One workflow run up to and including its owner notice; returns (error, commands, receipt)."""
        self.now = self.start + timedelta(minutes=minutes)
        self.runs += 1
        self.root = root = self.tmp / ('checkout' + str(self.runs))
        for name in ('assets', 'data'):
            shutil.copytree(ROOT / name, root / name)
        env = {**self.place(trigger), 'GITHUB_SHA': commit, 'SPEND_POLICY_SHA256': 'pinned'}
        commands, at_kill = [], {}

        def runner(command, **kwargs):
            commands.append(command[1])
            if self.runner:
                self.runner(command, **kwargs)
            if command[1] != GENERATION:
                return
            at_kill.update(docs=copy.deepcopy(self.client.docs), sent=list(self.sent),
                           receipt=(root / '.daily-outcomes/attempt.json').read_bytes())
            try:
                with self.patch.context() as patch:
                    patch.setattr(run_zeitgeist, 'get_state_store', lambda **kw: SimpleNamespace())
                    patch.setattr(run_zeitgeist, 'run_daily_zeitgeist', lambda **kw: generation())
                    run_zeitgeist.main(['--date', str(self.day), '--repo-root', str(root)])
            except Exception:
                raise subprocess.CalledProcessError(1, command) from None

        error = None
        try:
            daily.refresh(root, env=env, now=self.now, store=self.store, runner=runner)
        except Exception as raised:
            error = raised
        if killed:
            # A killed job runs none of refresh's own failure handling, so put the moment of the kill back.
            self.client.docs, self.sent[:] = at_kill['docs'], at_kill['sent']
            (root / '.daily-outcomes/attempt.json').write_bytes(at_kill['receipt'])
            (root / owner_alert.MARKER).unlink(missing_ok=True)
        if error is not None:
            self._workflow_tail(env, digest='failure', publish='skipped')
        return error, commands, json.loads((root / '.daily-outcomes/attempt.json').read_text())

    def push_fails(self):
        self.patch.setattr(publish_readme, 'git_commit_and_push_with_retry', lambda *a, **kw: False)
        self.patch.setenv('ZEITGEIST_TRACK_EXECUTION', '1')
        code = publish_readme.main(['--message', 'synthetic', '--repo-root', str(self.root)])
        env = {'GITHUB_RUN_ID': str(1000 + self.runs), 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40}
        self._workflow_tail(env, digest='success', publish='failure')
        return code

    def _workflow_tail(self, env, *, digest, publish):
        """The two steps the workflow always runs after a failure."""
        with self.patch.context() as patch:
            for name, value in {**env, 'DAILY_DIGEST_OUTCOME': digest, 'DAILY_PUBLISH_OUTCOME': publish}.items():
                patch.setenv(name, value)
            complete_daily_outcome.main(['--repo-root', str(self.root)])
        assert owner_alert_step.main(['--outcome', 'failure'], root=self.root, env=env) == 0

    def owner_retry(self, *, minutes):
        """The owner's plan:retry-today on the same store; returns (exit code, alert code, commands run)."""
        before, tool = len(self.sent), FakeRunner()
        code = owner_repair.main(['--action', 'plan:retry-today'], env=dict(GOOD_ENV),
                                 now=self.start + timedelta(minutes=minutes), store=self.store, runner=tool)
        [entry] = self.sent[before:]
        del self.sent[before:]
        return code, entry['code'], tool.calls


@pytest.fixture
def night(tmp_path, monkeypatch):
    return Night(tmp_path, monkeypatch)


def never():
    pytest.fail('a later run must not generate')


def assert_no_later_run_tries_again(night, *, message, alert):
    """Two scheduled catch-ups, three later starts by hand, one more on a new commit, then the owner's tool."""
    before = night.claim
    later = [(37, 'schedule', 'a'), (97, 'schedule', 'a'), (107, 'workflow_dispatch', 'a'),
             (150, 'workflow_dispatch', 'a'), (345, 'workflow_dispatch', 'a'), (400, 'workflow_dispatch', 'b')]
    for minutes, trigger, commit in later:
        del night.sent[:]
        error, commands, _ = night.run(never, minutes=minutes, trigger=trigger, commit=commit * 40)
        assert str(error) == message
        assert commands == []
        assert night.alerts == [alert]
        assert night.claim == before
    assert night.owner_retry(minutes=410) == (2, 'retry-today-reconcile', [])
    assert night.claim == before


NOTICE_CLASS = {'source_collection': 'owner-act', 'spend_control': 'owner-approve',
                'unknown': 'watch-on-it', 'photo_provider': 'owner-act'}
RECONCILE = dict(message='Edition requires existing-work reconciliation, not new inference',
                 alert=('owner-approve', 'claim-needs-reconciliation'))


def holds(guard):
    return list(guard.ledger.document['reservations'].values())


# The ways a night fails. Each raises what the real code raises and returns the guard whose ledger it used.

def no_source_and_nothing_paid(tmp_path, monkeypatch):
    """The source list gives nothing to ask, so collection stops before its first paid request."""
    guard, _ = collection_guard()
    store = _live_fixture(monkeypatch, tmp_path)
    monkeypatch.delenv('APIFY_TOKEN')
    return guard, lambda: pipeline.collect_96h_signals(tmp_path, store=store, live_collect=True)


def _scraper(monkeypatch, start):
    """The real collector on the real guard; start() is the scraper's answer to the request that starts a run."""
    guard, _ = collection_guard()

    def handle(request):
        if request.method == 'POST':
            return start(request)
        raise httpx.ConnectError('synthetic outage', request=request)
    lifecycle_tests.wire(monkeypatch, handle)
    monkeypatch.setattr(provider_lifecycle, 'utc_now', lambda: GUARD_NOW.isoformat().replace('+00:00', 'Z'))
    return guard, lambda: collectors.fetch_instagram_batch(['handle01'], 'fixture-private-key', spend_guard=guard)


def scraper_unreachable(tmp_path, monkeypatch):
    def down(request):
        raise httpx.ConnectError('synthetic outage', request=request)
    return _scraper(monkeypatch, down)


def scraper_refuses_to_start(tmp_path, monkeypatch):
    return _scraper(monkeypatch, lambda request: build_refused())


def feeds_down_after_the_paid_scraper(tmp_path, monkeypatch):
    guard, _ = collection_guard()
    store = _live_fixture(monkeypatch, tmp_path, omit_tier='M2')

    def paid(*args, **kwargs):
        guard.begin_provider_request('apify', 'instagram-post-scraper', '.01', 'a' * 64).submitted('synthetic-run')
        return []
    monkeypatch.setattr(pipeline, 'fetch_instagram_batch', paid)
    return guard, lambda: pipeline.collect_96h_signals(tmp_path, store=store, live_collect=True)


def first_paid_call_refused(tmp_path, monkeypatch):
    guard = budget()
    guard.ledger.document['providers']['gemini']['automatic_observed_at'] = '2026-10-27T00:00:00Z'
    api, _ = client(guard)
    return guard, lambda: generate(api)


def later_paid_call_refused(tmp_path, monkeypatch):
    guard = budget()
    api, _ = client(guard)

    def work():
        generate(api)
        guard.ledger.document['providers']['gemini']['automatic_observed_at'] = '2026-10-27T00:00:00Z'
        generate(api)
    return guard, work


def unusable_answers(tmp_path, monkeypatch):
    """Every answer is paid for and breaks the gloss rule, until the real Director loop gives up."""
    guard = budget()
    text, calls = _reply(selected_cluster_id='cluster_0', gloss='x' * 80), []

    def answer(**kwargs):
        calls.append(kwargs)
        return types.GenerateContentResponse(
            response_id='synthetic-response-' + str(len(calls)), model_version='gemini-3.8-flash',
            candidates=[{'content': {'role': 'model', 'parts': [{'text': text}]}}],
            usage_metadata={'prompt_token_count': 10, 'candidates_token_count': 5, 'thoughts_token_count': 2,
                            'total_token_count': 17})
    api = guard_genai_client(SimpleNamespace(models=SimpleNamespace(
        generate_content=answer, count_tokens=lambda **kwargs: SimpleNamespace(total_tokens=10))), guard)
    return guard, lambda: pipeline.commission_daily_zeitgeist(_clusters(), HISTORY, genai_client=api)


def photo_search_down(tmp_path, monkeypatch):
    guard = budget()
    api, _ = client(guard)
    monkeypatch.setattr('httpx.Client.get', lambda *args, **kwargs: SimpleNamespace(status_code=503))

    def work():
        generate(api)
        visual_router._fetch_live_unsplash_candidates(['fixture'], access_key='fixture', strict_errors=True)
    return guard, work


def unanswered_paid_call(tmp_path, monkeypatch):
    guard = budget()
    api, _ = client(guard, failure=TimeoutError('synthetic'))
    return guard, lambda: generate(api)


# name: (the failure, the receipt's category, the ledger holds it leaves as (status, settled at zero))
FAILURES = {
    'source outage, nothing paid': (no_source_and_nothing_paid, 'source_collection', []),
    'scraper refuses to start': (scraper_refuses_to_start, 'source_collection', [('settled', True)] * 2),
    'scraper unreachable': (scraper_unreachable, 'source_collection', [('reserved', False)]),
    'feeds down after the paid scraper': (feeds_down_after_the_paid_scraper, 'source_collection',
                                          [('reserved', False)]),
    'first paid call refused': (first_paid_call_refused, 'spend_control', []),
    'later paid call refused': (later_paid_call_refused, 'spend_control', [('settled', False)]),
    'unusable answers': (unusable_answers, 'unknown', [('settled', False)] * 3),
    'photo search down': (photo_search_down, 'photo_provider', [('settled', False)]),
    'unanswered paid call': (unanswered_paid_call, 'unknown', [('reserved', False)]),
}


@pytest.mark.parametrize('name', FAILURES)
def test_a_failure_after_generation_started_ends_the_night(night, tmp_path, monkeypatch, name):
    make, category, expected = FAILURES[name]
    guard, work = make(tmp_path, monkeypatch)
    error, commands, receipt = night.run(work)

    assert isinstance(error, subprocess.CalledProcessError) and commands == [MAINTENANCE, GENERATION]
    assert (receipt['stage'], receipt['status'], receipt['failure_category']) == ('generation', 'failed', category)
    assert (night.claim['stage'], night.claim['failure_category'], night.claim['attempt']) == (
        'requires_reconciliation', 'generation', 1)
    assert night.claim['publication_id'] is None
    assert [(hold['status'], hold.get('actual_gross_usd') == '0') for hold in holds(guard)] == expected
    assert all(hold['execution_owner'] == night.claim['owner'] for hold in holds(guard))
    # The owner is told once, with the typed category of the saved receipt.
    assert night.alerts == [(NOTICE_CLASS[category], category)]
    assert_no_later_run_tries_again(night, **RECONCILE)


def test_the_records_do_not_say_whether_a_failed_night_was_paid_for(tmp_path, monkeypatch):
    """Two source failures, one free, one with an open paid run: same claim, same receipt. Only the ledger differs."""
    left, ledgers = [], []
    for name in ('source outage, nothing paid', 'feeds down after the paid scraper'):
        base = tmp_path / name.replace(' ', '-')
        base.mkdir()
        with monkeypatch.context() as patch:
            night = Night(base, patch)
            guard, work = FAILURES[name][0](base, patch)
            _, _, receipt = night.run(work)
        ledgers.append(len(holds(guard)))
        left.append((night.claim, night.alerts, {key: receipt[key] for key in (
            'stage', 'status', 'failure_category', 'canonical_commit', 'recovery_action')}))
    assert left[0] == left[1]
    assert ledgers == [0, 1]


@pytest.mark.parametrize('make,paid', [(first_paid_call_refused, False), (later_paid_call_refused, True)])
def test_a_refusal_before_dispatch_speaks_for_one_call_not_for_the_night(tmp_path, monkeypatch, make, paid):
    guard, work = make(tmp_path, monkeypatch)
    with pytest.raises(SpendBlocked) as caught:
        work()
    assert refused_before_dispatch(caught.value) is True
    assert bool(holds(guard)) is paid


def test_a_hold_can_be_left_without_the_name_of_its_run(monkeypatch):
    """The hold is written first and named in a second write, so a stop between the two leaves it unnamed."""
    monkeypatch.setenv('GITHUB_RUN_ID', '1001')
    guard = budget()
    api, calls = client(guard)
    real = guard.ledger.mutate

    def lose_the_naming(update):
        if update.__name__ == 'bind':
            raise SpendBlocked('Shared spend ledger write outcome unknown; reconciliation required')
        return real(update)
    monkeypatch.setattr(guard.ledger, 'mutate', lose_the_naming)
    with pytest.raises(SpendBlocked):
        generate(api)
    [hold] = holds(guard)
    assert hold['status'] == 'reserved' and 'execution_owner' not in hold and calls == []


def test_a_job_killed_during_a_paid_call_ends_the_night(night, tmp_path, monkeypatch):
    guard, work = unanswered_paid_call(tmp_path, monkeypatch)
    _, _, receipt = night.run(work, killed=True)
    assert (night.claim['stage'], night.claim['failure_category']) == ('generation', None)
    assert [hold['status'] for hold in holds(guard)] == ['reserved']
    assert (receipt['stage'], receipt['status'], receipt['failure_category']) == ('generation', 'unknown', None)
    assert night.alerts == [('watch-on-it', 'unknown')]
    assert_no_later_run_tries_again(night, **RECONCILE)


def new_edition(night):
    """What a good generation leaves: the day's edition in the private store and in this run's checkout."""
    root, day = night.root, str(night.day)
    old = json.loads((root / 'assets/pulse_manifest.json').read_text())
    shutil.copy(root / 'assets/pulse' / (old['date'] + '.webp'), root / 'assets/pulse' / (day + '.webp'))
    feed = json.loads((root / 'data/pulse_feed.json').read_text())
    entry = next(item for item in feed['entries'] if str(item['date'])[:10] == old['date'])
    feed['entries'].insert(0, {**entry, 'date': day})
    (root / 'data/pulse_feed.json').write_text(json.dumps(feed))
    manifest = write_publication_manifest(
        root, date=day, archive_path='assets/pulse/' + day + '.webp',
        **{key: old[key] for key in ('word', 'gloss', 'archetype', 'medium')},
        **{key: old[key] for key in ('media_provenance', 'media_correction') if key in old})
    for part in (night.pulse, *(night.pulse.get(key) for key in ('published_pulse', 'analysis', 'visual_decision'))):
        for key in ('date', 'date_iso'):
            if isinstance(part, dict) and key in part:
                part[key] = day
    night.pulse['publication_id'] = manifest['publication_id']
    (root / 'data/zeitgeist_state.json').write_text(json.dumps(night.pulse))
    return {}


def test_a_saved_edition_whose_push_failed_and_whose_pictures_are_gone_waits_and_nothing_is_paid_again(night):
    error, commands, _ = night.run(lambda: new_edition(night))
    assert error is None and commands == [MAINTENANCE, GENERATION, README]
    assert night.push_fails() == 1

    receipt = json.loads((night.root / '.daily-outcomes/attempt.json').read_text())
    assert (receipt['status'], receipt['canonical_commit'], receipt['git_publication'], receipt['recovery_action']) == (
        'requires_reconciliation', 'committed', 'failed', 'reconcile_retained_publication')
    assert (night.claim['stage'], night.claim['publication_id']) == ('publication', night.pulse['publication_id'])
    assert night.alerts == [('owner-approve', 'publication')]
    # This night kept no pictures, so a later run can't push it. It stops before it reaches the claim: the private edition is newer than the
    # public page. With the pictures the next run pushes it: tests/test_stored_edition.py.
    assert_no_later_run_tries_again(night, message='Current pulse date does not match publication manifest',
                                    alert=('owner-approve', 'saved-edition-not-public'))
