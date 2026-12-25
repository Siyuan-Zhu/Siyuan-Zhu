"""Owner-only readiness reads real factory state without spending or publishing."""
import copy
from datetime import datetime
from decimal import Decimal
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest
from scripts import probe_profile_readiness as probe
from scripts.prepare_cloud_rehearsal import shortage
from src.spend import ledger_fold
from src.zeitgeist.automatic_spend_runtime import MaintenanceResult
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_automatic_spend_runtime import setup, NOW

ROOT = Path(__file__).resolve().parents[1]


def environment(sha='a'*64):
    return dict(GITHUB_EVENT_NAME='workflow_dispatch', GITHUB_ACTOR='Siyuan-Zhu',
        GITHUB_REPOSITORY='Siyuan-Zhu/readme-live-sandbox',
        TARGET_REPO_SLUG='Siyuan-Zhu/readme-live-sandbox', STATE_STORE_BACKEND='firestore',
        GCP_PROJECT_ID='git-readme-features', FIRESTORE_DATABASE_ID='(default)',
        FIRESTORE_COLLECTION_PREFIX='staging_readiness_',
        GCP_WIF_PROVIDER='//iam.googleapis.com/projects/123/locations/global/workloadIdentityPools/p/providers/p',
        SPEND_POLICY_SHA256=sha, PULSE_VOTE_SALT='synthetic-private-salt',
        GEMINI_API_KEY='synthetic-gemini', BFL_API_KEY='synthetic-bfl',
        APIFY_TOKEN='synthetic-apify', UNSPLASH_ACCESS_KEY='synthetic-unsplash',
        APIFY_INSTAGRAM_BUILD='0.0.648', ZEITGEIST_LIVE_COLLECT='1',
        ZEITGEIST_LIVE_LLM='1', ZEITGEIST_LIVE_UNSPLASH='1')


def fixture(tmp_path, monkeypatch):
    for name in ('assets','data'):
        shutil.copytree(ROOT/name,tmp_path/name)
    client=_RecordingFirestoreClient()
    from tests.test_firestore_store import _RecordingDocRef
    def forbidden(*args,**kwargs):
        pytest.fail('readiness attempted canonical application write')
    monkeypatch.setattr(_RecordingDocRef,'set',forbidden)
    monkeypatch.setattr(_RecordingDocRef,'delete',forbidden)
    monkeypatch.setattr(client,'commit_documents',forbidden)
    for doc,filename in [('active_game','game_state'),('daily_pulse','zeitgeist_state'),
                         ('elo_ledger','hall_of_records'),('bot_memory','bot_brain')]:
        client.docs['staging_readiness_profile_state/'+doc]=json.loads(
            (tmp_path/'data'/f'{filename}.json').read_text())
    original=probe.get_state_store
    def factory(**kwargs):
        assert kwargs['backend']=='firestore'
        return original(**kwargs,firestore_client=client)
    monkeypatch.setattr(probe,'get_state_store',factory)
    wire,sha,observer,obs=setup(monkeypatch)
    monkeypatch.setattr(probe,'PrivateFirestoreStore',lambda:wire.store)
    def metadata(policy,env,now):
        result=observer(policy,now)
        for provider in ('apify','gemini','bfl'):
            result[provider]['status']='metadata_verified'
        return result
    monkeypatch.setattr(probe,'observe_provider_metadata',metadata)
    monkeypatch.setattr(probe,'inspect_unsplash',lambda client,key:{'status':'metadata_verified'})
    return client,wire,environment(sha)


def files(root):
    return {str(p.relative_to(root)):p.read_bytes() for p in root.rglob('*') if p.is_file()}


def test_actual_factory_and_controller_plan_leave_all_state_and_bytes_unchanged(tmp_path,monkeypatch):
    client,wire,env=fixture(tmp_path,monkeypatch)
    before=(copy.deepcopy(client.docs),copy.deepcopy(wire.docs),files(tmp_path))
    probe.probe(env,root=tmp_path,now=NOW)
    assert (client.docs,wire.docs,files(tmp_path))==before
    assert not wire.posts


@pytest.mark.parametrize('field,value',[
 ('GITHUB_ACTOR','someone-else'),('GITHUB_EVENT_NAME','schedule'),
 ('GITHUB_REPOSITORY','Siyuan-Zhu/other'),('SPEND_POLICY_SHA256',''),
 ('PULSE_VOTE_SALT',''),('BFL_API_KEY',''),('STATE_STORE_BACKEND','json'),
])
def test_bad_configuration_stops_before_any_factory_or_provider(field,value,monkeypatch):
    env=environment();env[field]=value
    monkeypatch.setattr(probe,'get_state_store',lambda **kw:pytest.fail('read before configuration check'))
    with pytest.raises(RuntimeError):probe.probe(env)


CANARY_REF='Siyuan-Zhu/Siyuan-Zhu/.github/workflows/provider_canary.yml@refs/heads/main'


class PastGuard(Exception):
    """Sentinel: the owner guard accepted the environment."""


def reaches_past_guard(env,monkeypatch):
    def sentinel(*args,**kwargs):raise PastGuard
    monkeypatch.setattr(probe,'configuration_errors',sentinel)
    try:probe.probe(env)
    except PastGuard:return True
    except RuntimeError as error:
        assert str(error)=='Owner manual dispatch required'
        return False
    raise AssertionError('probe neither refused nor reached the sentinel')


@pytest.mark.parametrize('repo,ref',[
 ('Siyuan-Zhu/Siyuan-Zhu',CANARY_REF),
 ('Siyuan-Zhu/readme-live-sandbox',
  'Siyuan-Zhu/readme-live-sandbox/.github/workflows/provider_canary.yml@refs/heads/main')])
def test_canary_schedule_event_is_accepted(monkeypatch,repo,ref):
    env=environment();env.update(GITHUB_EVENT_NAME='schedule',GITHUB_REPOSITORY=repo,
        GITHUB_WORKFLOW_REF=ref,GITHUB_ACTOR='github-actions[bot]')
    assert reaches_past_guard(env,monkeypatch)


@pytest.mark.parametrize('ref',[
 None,'',
 'Siyuan-Zhu/Siyuan-Zhu/.github/workflows/daily_zeitgeist.yml@refs/heads/main',
 'Siyuan-Zhu/Siyuan-Zhu/.github/workflows/provider_canary.yml.evil@refs/heads/main',
 'Siyuan-Zhu/other/.github/workflows/provider_canary.yml@refs/heads/main',
 'Siyuan-Zhu/readme-live-sandbox/.github/workflows/provider_canary.yml@refs/heads/main'])
def test_schedule_from_other_workflow_refused(monkeypatch,ref):
    env=environment();env.update(GITHUB_EVENT_NAME='schedule',GITHUB_REPOSITORY='Siyuan-Zhu/Siyuan-Zhu')
    if ref is not None:env['GITHUB_WORKFLOW_REF']=ref
    assert not reaches_past_guard(env,monkeypatch)


def test_canary_schedule_from_wrong_repository_refused(monkeypatch):
    env=environment();env.update(GITHUB_EVENT_NAME='schedule',GITHUB_REPOSITORY='Siyuan-Zhu/other',
        GITHUB_WORKFLOW_REF='Siyuan-Zhu/other/.github/workflows/provider_canary.yml@refs/heads/main')
    assert not reaches_past_guard(env,monkeypatch)


@pytest.mark.parametrize('event',['workflow_dispatch','push','pull_request'])
def test_non_owner_dispatch_still_refused(monkeypatch,event):
    env=environment();env.update(GITHUB_EVENT_NAME=event,GITHUB_ACTOR='someone-else',
        GITHUB_WORKFLOW_REF=CANARY_REF)
    assert not reaches_past_guard(env,monkeypatch)
    owner=environment()
    assert reaches_past_guard(owner,monkeypatch)


def test_canary_workflow_mirrors_preflight_job_without_writes():
    text=(ROOT/'.github/workflows/provider_canary.yml').read_text()
    daily=(ROOT/'.github/workflows/daily_zeitgeist.yml').read_text()
    template=daily.split('  profile-preflight:\n',1)[1].split('  studio-footer:',1)[0]
    steps=lambda block:block.split('    runs-on: ubuntu-latest\n',1)[1]
    assert steps(text.split('\njobs:\n',1)[1].split('\n',1)[1])==steps(template)
    assert 'cron: "0 20 * * *"' in text and 'timezone: "America/New_York"' in text
    assert 'workflow_dispatch:' in text and 'group: provider-canary' in text
    assert 'contents: read' in text and 'id-token: write' in text
    assert '81d3e7f516cff858ce7f08f836f67e46d35aa12401c6c2cb513f26e11c737622' in text
    for forbidden in ('inputs.','upload-artifact','--apply','run_zeitgeist.py','build_readme.py','contents: write'):
        assert forbidden not in text


@pytest.mark.parametrize('change',['missing','identity','word','local_asset','unsplash','policy'])
def test_missing_or_divergent_authority_and_provider_metadata_fail_closed(tmp_path,monkeypatch,change):
    client,wire,env=fixture(tmp_path,monkeypatch)
    key='staging_readiness_profile_state/daily_pulse'
    if change=='missing':del client.docs[key]
    elif change=='identity':client.docs[key]['publication_id']='0'*20
    elif change=='word':client.docs[key]['word']='Divergence'
    elif change=='local_asset':(tmp_path/'assets/daily_pulse.svg').write_text('corrupted')
    elif change=='unsplash':monkeypatch.setattr(probe,'inspect_unsplash',lambda *a:{'status':'unavailable'})
    elif change=='policy':del wire.docs['policy_'+env['SPEND_POLICY_SHA256']]
    before=(copy.deepcopy(client.docs),copy.deepcopy(wire.docs),files(tmp_path))
    with pytest.raises(Exception):probe.probe(env,root=tmp_path,now=NOW)
    assert (client.docs,wire.docs,files(tmp_path))==before
    assert not wire.posts


@pytest.mark.parametrize('folded',[False,True])
def test_the_probe_says_how_full_the_spending_record_is(tmp_path,monkeypatch,folded):
    _,wire,env=fixture(tmp_path,monkeypatch)
    month=NOW.strftime('%Y-%m')
    settled={'provider':'gemini','operation':'o','max_gross_usd':'0','actual_gross_usd':'0','status':'settled','created_at':NOW.isoformat(),'note':'x'*1000}
    wire.docs[month]['reservations'].update({'%032d'%i:settled for i in range(500)})
    if folded:wire.docs[month]=ledger_fold.fold(wire.docs[month])
    percent=probe.probe(env,root=tmp_path,now=NOW)['spend_record_percent']
    assert percent<5 if folded else 50<percent<75
    assert not wire.posts


def month(free,limit='30'):
    """A month's record with this much of its limit left, everything else paid in cash."""
    spent=str(Decimal(limit)-Decimal(free))
    return {'cash_ceiling_usd':limit,'providers':{'gemini':{'credit_baseline_usd':'0'}},
        'reservations':{'0'*32:{'provider':'gemini','max_gross_usd':spent,'actual_gross_usd':spent,'status':'settled'}}}


@pytest.mark.parametrize('when,free,spare',[
 ('2026-12-24T14:00+00:00','4.79',0),   # seven editions to come take 4.20, and one more night 0.60
 ('2026-12-24T14:00+00:00','4.80',1),
 ('2026-12-24T14:00+00:00','5.99',2),
 ('2026-12-24T14:00+00:00','6.00',3),
 ('2026-12-24T14:00+00:00','25.00',3),  # never more: the log is public
 ('2026-12-24T14:00+00:00','0.10',0),
 ('2026-12-25T01:00+00:00','4.80',1),   # the evening of the 24th in New York: the edition of the 25th is still to come
 ('2026-12-25T10:00+00:00','4.80',2),
 ('2026-12-25T05:30-05:00','4.80',2),   # half past ten in UTC, so it is out
 ('2026-12-31T12:00+00:00','0.60',1),
])
def test_the_spare_nights_leave_every_edition_to_come_its_share(when,free,spare):
    assert probe.spare_nights(month(free),'2026-12',datetime.fromisoformat(when))=={'month_spare_nights':spare}


def test_a_spare_night_is_one_that_the_month_would_let_a_rehearsal_have():
    for free in ('4.79','4.80','5.40'):
        now=datetime.fromisoformat('2026-12-24T14:00+00:00')
        assert (probe.spare_nights(month(free),'2026-12',now)=={'month_spare_nights':0})==(shortage(month(free),now) is not None)


@pytest.mark.parametrize('ledger,name',[(None,'2026-12'),({},'2026-12'),(month('9')|{'cash_ceiling_usd':'x'},'2026-12'),(month('9'),'2026-11')])
def test_spare_nights_that_cannot_be_told_are_left_out(ledger,name):
    assert probe.spare_nights(ledger,name,datetime.fromisoformat('2026-12-24T14:00+00:00'))=={}


def test_the_probe_counts_the_spare_nights_of_the_record_it_has_just_checked(tmp_path,monkeypatch):
    _,wire,env=fixture(tmp_path,monkeypatch)
    seen=[]
    monkeypatch.setattr(probe,'spare_nights',lambda *given:seen.append(given) or {'month_spare_nights':2})
    assert probe.probe(env,root=tmp_path,now=NOW)['month_spare_nights']==2
    (ledger,name,now),=seen
    assert name==NOW.strftime('%Y-%m') and now==NOW
    assert ledger['cash_ceiling_usd']==wire.docs[name]['cash_ceiling_usd'] and ledger['providers']
    assert not wire.posts


def test_the_probe_counts_in_the_new_month_when_the_old_one_is_handed_over(tmp_path,monkeypatch):
    _,_,env=fixture(tmp_path,monkeypatch)
    now=datetime.fromisoformat('2027-01-01T01:00+00:00')
    monkeypatch.setattr(probe,'maintain_spend_control',lambda *_,**__:MaintenanceResult('planned','handoff','2027-01',{'destination_after':month('30')}))
    assert probe.probe(env,root=tmp_path,now=now)['month_spare_nights']==3


def test_a_spending_record_that_cannot_be_measured_changes_nothing():
    class Store:
        def read(self,name):raise RuntimeError('private')
    assert probe.month_fill(Store(),NOW)=={}


def test_read_only_store_refuses_commit_even_if_future_controller_attempts_it():
    class Store:
        def commit(self,writes):pytest.fail('must not reach mutating store')
    with pytest.raises(RuntimeError):probe.ReadOnlySpendStore(Store()).commit([])


@pytest.mark.parametrize('failure',[False,True])
def test_public_output_is_fixed_even_when_dependency_prints_private_data(monkeypatch,capsys,failure):
    def run(env,stage):
        print('synthetic-private-account 999 secret balance')
        import sys
        print('synthetic-private-stderr',file=sys.stderr)
        if failure:raise RuntimeError('synthetic-private-error')
    monkeypatch.setattr(probe,'probe',run)
    assert probe.main()==(2 if failure else 0)
    out=capsys.readouterr()
    assert out.err=='' and 'synthetic' not in out.out
    *records,summary=[json.loads(line) for line in out.out.splitlines()]
    ready=dict(status='ready',mode='read_only',paid_calls=0,ledger_writes=0)
    assert summary==(dict(ready,status='blocked',stage='owner_guard',error_type='RuntimeError')
        if failure else ready)
    # Only allowlisted provider records may precede the summary; none was reached here.
    assert [(r['provider'],r['outcome']) for r in records]==[
        (name,'not_reached') for name in ('apify','gemini','bfl','unsplash')]


@pytest.mark.parametrize('event,preflight,writer,schedule,actor,repo,expected',[
 ('workflow_dispatch',True,True,True,'Siyuan-Zhu','Siyuan-Zhu/Siyuan-Zhu',(True,False)),
 ('workflow_dispatch',True,False,False,'Siyuan-Zhu','Siyuan-Zhu/readme-live-sandbox',(True,False)),
 ('workflow_dispatch',True,True,True,'someone-else','Siyuan-Zhu/Siyuan-Zhu',(False,False)),
 ('workflow_dispatch',True,True,True,'Siyuan-Zhu','Siyuan-Zhu/other',(False,False)),
 ('workflow_dispatch',False,True,False,'Siyuan-Zhu','Siyuan-Zhu/Siyuan-Zhu',(False,True)),
 ('workflow_dispatch',False,False,True,'Siyuan-Zhu','Siyuan-Zhu/Siyuan-Zhu',(False,False)),
 ('schedule',False,True,True,'Siyuan-Zhu','Siyuan-Zhu/Siyuan-Zhu',(False,True)),
 ('schedule',False,True,False,'Siyuan-Zhu','Siyuan-Zhu/Siyuan-Zhu',(False,False)),
])
def test_workflow_job_truth_table(event,preflight,writer,schedule,actor,repo,expected):
    text=(ROOT/'.github/workflows/daily_zeitgeist.yml').read_text()
    def condition(job):
        block=text.split('  '+job+':\n',1)[1].split('    runs-on:',1)[0]
        expression=block.split('    if: >-\n',1)[1].split('    permissions:',1)[0]
        expression=' '.join(expression.split()).replace('&&',' and ').replace('||',' or ')
        expression=expression.replace('true','True')
        # Quoted workflow variables remain strings after Boolean normalization.
        return eval(expression,{'__builtins__':{}},{
            'github':SimpleNamespace(event_name=event,actor=actor,repository=repo),
            'inputs':SimpleNamespace(preflight_only=preflight,studio_footer_action="none"),
            'vars':SimpleNamespace(ZEITGEIST_WRITER_ENABLED=str(writer),ZEITGEIST_SCHEDULE_ENABLED=str(schedule))})
    assert (condition('profile-preflight'),condition('synthesize-pulse'))==expected
    preflight_job=text.split('  profile-preflight:\n',1)[1].split('  studio-footer:',1)[0]
    assert 'contents: read' in preflight_job and 'id-token: write' in preflight_job
    assert 'probe_profile_readiness.py' in preflight_job
    assert 'upload-artifact' not in preflight_job and '--apply' not in preflight_job
    assert 'run_zeitgeist.py' not in preflight_job and 'build_readme.py' not in preflight_job
    assert 'cron: "40 4,5 * * *"' in text and 'timezone: "America/New_York"' in text
    assert 'default: false' in text


def stages_of(env, **kwargs):
    seen = []
    try:
        probe.probe(env, stage=seen.append, **kwargs)
    except Exception as error:
        return seen, error
    return seen, None


def test_a_ready_probe_reports_every_stage_in_order(tmp_path, monkeypatch):
    *_, env = fixture(tmp_path, monkeypatch)
    seen, error = stages_of(env, root=tmp_path, now=NOW)
    assert error is None
    assert seen == ['owner_guard', 'configuration', 'policy_pin', 'credentials', 'state_store',
                    'publication', 'spend_plan',
                    'provider_metadata', 'unsplash_metadata', 'provider_status', 'spend_plan']
    assert set(seen) == set(probe.STAGES)


@pytest.mark.parametrize('field,value,stopped_at', [
    ('GITHUB_ACTOR', 'someone-else', 'owner_guard'),
    ('SPEND_POLICY_SHA256', 'not-a-digest', 'policy_pin'),
    ('PULSE_VOTE_SALT', '', 'configuration'),
    ('BFL_API_KEY', '', 'credentials'),
])
def test_configuration_failures_stop_at_their_stage(field, value, stopped_at, monkeypatch):
    env = environment(); env[field] = value
    monkeypatch.setattr(probe, 'get_state_store', lambda **kw: pytest.fail('read before configuration check'))
    seen, error = stages_of(env)
    assert seen[-1] == stopped_at and isinstance(error, RuntimeError)


def test_a_changed_pricing_page_prints_where_and_why_it_stopped(tmp_path, monkeypatch, capsys):
    """The 14 Dec 2026 incident: Google changed the Gemini pricing page and the run said only 'blocked'."""
    import functools
    from src.zeitgeist.spend_guard import SpendBlocked
    *_, env = fixture(tmp_path, monkeypatch)
    def changed_page(policy, env, now):
        print('synthetic-private-page-text')
        raise SpendBlocked('Public Gemini tariff is unavailable, ambiguous or changed')
    monkeypatch.setattr(probe, 'observe_provider_metadata', changed_page)
    monkeypatch.setattr(probe, 'probe', functools.partial(probe.probe, root=tmp_path, now=NOW))
    monkeypatch.setattr(probe.os, 'environ', env)
    assert probe.main() == 2
    out = capsys.readouterr()
    assert out.err == '' and 'synthetic' not in out.out
    assert out.out.splitlines()[-1] == (
        '{"code": "automatic-public-gemini-tariff-is-unavailable-ambiguous-or-changed", '
        '"ledger_writes": 0, "mode": "read_only", "paid_calls": 0, '
        '"stage": "provider_metadata", "status": "blocked"}')


@pytest.mark.parametrize('switches,ready', [((), False), (('ZEITGEIST_WITHOUT_INSTAGRAM',), False),
                                            (('ZEITGEIST_WITHOUT_INSTAGRAM', 'ZEITGEIST_INTAKE_FALLBACK'), True)])
def test_a_night_without_the_instagram_service_is_ready_only_when_it_may_go_on(tmp_path, monkeypatch, capsys, switches, ready):
    import functools
    _, wire, env = fixture(tmp_path, monkeypatch)
    plain = probe.observe_provider_metadata

    def refused(policy, env, now, **options):
        report = plain(policy, env, now)
        report['apify'] = {'status': 'unavailable', 'http_status': 401}
        return report
    monkeypatch.setattr(probe, 'observe_provider_metadata', refused)
    monkeypatch.setattr(probe, 'probe', functools.partial(probe.probe, root=tmp_path, now=NOW))
    monkeypatch.setattr(probe.os, 'environ', {**env, **{name: '1' for name in switches}})
    assert probe.main() == (0 if ready else 2)
    summary = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert summary['status'] == ('ready' if ready else 'blocked')
    assert (summary.get('without') == 'instagram') is ready and wire.posts == []
