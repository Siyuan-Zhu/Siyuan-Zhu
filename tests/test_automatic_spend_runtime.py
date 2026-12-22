"""Actual REST encoding, fake private server, no provider or cloud operations."""
import copy
from datetime import datetime, timedelta, timezone
import io
import json
from urllib.error import HTTPError

import pytest

from src import state_store as stores
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import automatic_spend_runtime as runtime
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_automatic_spend import fixtures, NOW


class PrivateWire:
    def __init__(self, monkeypatch, docs):
        self.docs = copy.deepcopy(docs)
        self.versions = {key: 1 for key in docs}
        self.posts = []
        self.reject_post = None
        self.unknown_post = None
        self.unknown_before_post = None
        self.before_post = None
        self.observations = 0
        monkeypatch.setattr(stores.urllib.request, "urlopen", self.urlopen)
        client = stores._FirestoreRestClient("git-readme-features", access_token="private-token")
        self.store = runtime.PrivateFirestoreStore(client)

    def revision(self, key):
        return "2026-11-01T00:00:00.%06dZ" % self.versions[key]

    def urlopen(self, request, **kwargs):
        assert request.full_url.startswith("https://firestore.googleapis.com/v1/projects/git-readme-features/databases/(default)/documents")
        path = request.full_url.split("/documents", 1)[1]
        if request.method == "GET":
            key = path.removeprefix("/spend_control/")
            if key not in self.docs:
                raise HTTPError(request.full_url, 404, "private missing", {}, io.BytesIO())
            body = {"fields": {k: stores._py_to_firestore_value(v) for k,v in self.docs[key].items()},
                    "updateTime": self.revision(key)}
        else:
            assert request.method == "POST" and path == ":commit"
            payload = json.loads(request.data)
            self.posts.append(payload)
            if self.before_post:
                callback, self.before_post = self.before_post, None
                callback(self)
            if len(self.posts) == self.unknown_before_post:
                raise TimeoutError("private uncertain dispatch")
            if len(self.posts) == self.reject_post:
                raise HTTPError(request.full_url, 400, "private detail", {}, io.BytesIO(b"private balance"))
            decoded = []
            for write in payload["writes"]:
                key = write["update"]["name"].split("/documents/spend_control/", 1)[1]
                pre = write["currentDocument"]
                if (pre.get("exists") is False and key in self.docs or
                    "updateTime" in pre and (key not in self.docs or pre["updateTime"] != self.revision(key))):
                    raise HTTPError(request.full_url, 412, "private conflict", {}, io.BytesIO())
                decoded.append((key, {k: stores._firestore_value_to_py(v) for k,v in write["update"]["fields"].items()}))
            for key, value in decoded:
                self.docs[key] = dict(self.docs.get(key, {}), **value)
                self.versions[key] = self.versions.get(key, 0) + 1
            if len(self.posts) == self.unknown_post:
                raise TimeoutError("private accepted response was lost")
            body = {"commitTime": "now"}
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        return Response(json.dumps(body).encode())


def setup(monkeypatch, now=NOW, *, legacy=False):
    ledger, policy, obs = fixtures(now)
    if legacy:
        ledger["schema_version"] = 2
    sha = auto.digest(policy)
    wire = PrivateWire(monkeypatch, {"policy_"+sha: policy, ledger["month"]: ledger})
    def observe(policy_copy, observed_now):
        wire.observations += 1
        assert policy_copy == policy and observed_now == now
        return copy.deepcopy(obs)
    return wire, sha, observe, obs


def run(wire, sha, observer, now=NOW, apply=True):
    return runtime.maintain_spend_control(wire.store, expected_policy_sha=sha,
        observer=observer, now=now, apply=apply)


def test_plan_has_no_writes_and_public_status_has_no_private_accounting(monkeypatch):
    wire, sha, observe, _ = setup(monkeypatch)
    result = run(wire, sha, observe, apply=False)
    assert result.public_status() == {"status":"planned", "operation":"refresh", "month":"2026-10"}
    assert not wire.posts and wire.observations == 1
    assert "providers" not in repr(result)


@pytest.mark.parametrize("kind", ["missing_hash", "wrong_hash", "legacy", "policy_tamper"])
def test_unapproved_state_blocks_before_metadata_or_writes(monkeypatch, kind):
    wire, sha, observe, _ = setup(monkeypatch, legacy=kind=="legacy")
    if kind == "missing_hash": sha = ""
    if kind == "wrong_hash": sha = "a"*64
    if kind == "policy_tamper": wire.docs["policy_"+sha]["cash_ceiling_usd"] = "3"
    with pytest.raises(SpendBlocked): run(wire, sha, observe)
    assert not wire.posts and wire.observations == 0


def test_refresh_unknown_ack_reads_back_once_and_repeating_refresh_is_idempotent(monkeypatch):
    wire, sha, observe, _ = setup(monkeypatch)
    wire.unknown_post = 1
    assert run(wire, sha, observe).status == "refreshed"
    after = copy.deepcopy(wire.docs["2026-10"])
    assert len(wire.posts) == 1
    assert run(wire, sha, observe).status == "refreshed"
    assert wire.docs["2026-10"] == after and len(wire.posts) == 2
    write = wire.posts[0]["writes"][0]
    assert write["currentDocument"] == {"updateTime":"2026-11-01T00:00:00.000001Z"}


def test_refresh_http400_does_not_retry_or_mutate_ledger(monkeypatch):
    wire, sha, observe, _ = setup(monkeypatch)
    before = copy.deepcopy(wire.docs["2026-10"])
    wire.reject_post = 1
    with pytest.raises(RuntimeError): run(wire, sha, observe)
    assert wire.docs["2026-10"] == before and len(wire.posts) == 1


def test_refresh_cas_conflict_never_overwrites_a_concurrent_reservation(monkeypatch):
    wire, sha, observe, _ = setup(monkeypatch)
    def reserve(server):
        server.docs["2026-10"]["reservations"]["concurrent"] = {
            "provider":"gemini", "operation":"generate_content:gemini-2.5-flash",
            "max_gross_usd":".20", "status":"reserved"}
        server.versions["2026-10"] += 1
    wire.before_post = reserve
    with pytest.raises(stores.PublicationConflict): run(wire, sha, observe)
    assert "concurrent" in wire.docs["2026-10"]["reservations"] and len(wire.posts) == 1


def test_refresh_unknown_not_proven_by_readback_stops_without_retry(monkeypatch):
    wire, sha, observe, _ = setup(monkeypatch)
    before = copy.deepcopy(wire.docs["2026-10"])
    wire.unknown_before_post = 1
    with pytest.raises(SpendBlocked, match="unknown"):
        run(wire, sha, observe)
    assert len(wire.posts) == 1 and wire.docs["2026-10"] == before


def test_handoff_unknown_ack_readback_completes_one_conditional_atomic_batch(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, _ = setup(monkeypatch, now)
    wire.unknown_post = 2  # Intent succeeds; canonical batch accepted, ack lost.
    result = run(wire, sha, observe, now)
    assert result.status == "handed_off"
    assert len(wire.posts) == 3
    writes = wire.posts[1]["writes"]
    assert len(writes) == 2 and writes[1]["currentDocument"] == {"exists":False}
    assert wire.docs["2026-10"]["closed_for_rollover"] is True
    assert wire.docs["handoff_2026-11"]["status"] == "complete"
    # Later fresh refresh does not create another handoff or duplicate credits.
    before_credit = wire.docs["2026-11"]["providers"]["apify"]["credit_baseline_usd"]
    run(wire, sha, observe, now)
    assert len(wire.posts) == 4
    assert wire.docs["2026-11"]["providers"]["apify"]["credit_baseline_usd"] == before_credit


def test_pending_handoff_intent_never_redispatches_after_restart(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, _ = setup(monkeypatch, now)
    wire.reject_post = 2  # Crash/rejection after private intent but before apply.
    with pytest.raises(RuntimeError): run(wire, sha, observe, now)
    assert "2026-11" not in wire.docs
    before_posts = len(wire.posts)
    before_observations = wire.observations
    with pytest.raises(SpendBlocked, match="do not redispatch"):
        run(wire, sha, observe, now)
    assert len(wire.posts) == before_posts and wire.observations == before_observations


def test_unknown_unapplied_handoff_stays_pending_and_never_redispatches(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, _ = setup(monkeypatch, now)
    wire.unknown_before_post = 2
    with pytest.raises(SpendBlocked, match="do not redispatch"):
        run(wire, sha, observe, now)
    assert wire.docs["handoff_2026-11"]["status"] == "pending"
    before_posts, before_observations = len(wire.posts), wire.observations
    with pytest.raises(SpendBlocked, match="do not redispatch"):
        run(wire, sha, observe, now)
    assert len(wire.posts) == before_posts and wire.observations == before_observations


def stuck_month(monkeypatch, *, lost=True):
    """The first night of a month whose change of month was sent and lost, or arrived without an answer."""
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, observation = setup(monkeypatch, now)
    setattr(wire, "unknown_before_post" if lost else "unknown_post", 2)
    with monkeypatch.context() as cut:
        if not lost:
            cut.setattr(runtime.accounting, "reconcile_month_handoff", lambda *a: (_ for _ in ()).throw(SpendBlocked("stopped")))
        with pytest.raises(SpendBlocked): run(wire, sha, observe, now)
    return wire, sha, observation


def plan_for_another_month(wire):
    """A plan whose own checksum holds and that is for December, under November's name."""
    plan = wire.docs["handoff_2026-11"]["plan"]
    plan["destination_month"] = "2026-12"
    plan["record_sha256"] = auto.digest({key: value for key, value in plan.items() if key != "record_sha256"})


def free(wire, sha, apply=True, now=datetime(2026,11,1,9,tzinfo=timezone.utc)):
    return runtime.free_stuck_month(wire.store, expected_policy_sha=sha, now=now, apply=apply)


def test_a_lost_change_of_month_is_freed_and_the_next_start_opens_the_month_once(monkeypatch):
    wire, sha, observation = stuck_month(monkeypatch)
    before = copy.deepcopy(wire.docs)
    free(wire, sha, apply=False)
    assert wire.docs == before
    free(wire, sha)
    assert {key for key in wire.docs if wire.docs[key] != before[key]} == {"handoff_2026-11"}
    note = wire.docs["handoff_2026-11"]
    assert note["status"] == "known_rejected" and note["rejected_plan_history"][0]["reason"] == "proved_never_applied"
    later = datetime(2026,11,1,9,5,tzinfo=timezone.utc)
    def observe(policy, now):
        fresh = copy.deepcopy(observation)
        for part in (fresh, *fresh["price_snapshots"].values()):
            part["observed_at"] = later.isoformat()
        return fresh
    assert run(wire, sha, observe, later).status == "handed_off"
    assert run(wire, sha, observe, later).status == "refreshed"
    held = [record for record in before["2026-10"]["reservations"].values() if record["status"] != "settled"]
    assert len(wire.docs["2026-11"]["reservations"]) == len(held)


def test_a_change_of_month_that_arrived_is_left_to_the_engine(monkeypatch):
    wire, sha, _ = stuck_month(monkeypatch, lost=False)
    assert "2026-11" in wire.docs and wire.docs["handoff_2026-11"]["status"] == "pending"
    before = copy.deepcopy(wire.docs)
    with pytest.raises(SpendBlocked, match="changed since"): free(wire, sha)
    assert wire.docs == before


@pytest.mark.parametrize("spoil,why", [
    (lambda wire: wire.versions.update({"2026-10": 2}), "changed since"),
    (lambda wire: wire.docs["2026-10"].update(cash_spent_before_ledger_usd="1"), "changed since"),
    (lambda wire: wire.docs.update({"2026-11": {"month": "2026-11"}}) or wire.versions.update({"2026-11": 1}), "changed since"),
    (lambda wire: plan_for_another_month(wire), "changed since"),
    (lambda wire: wire.docs["handoff_2026-11"]["plan"].update(destination_month="2026-12"), "digest mismatch"),
    (lambda wire: wire.docs["handoff_2026-11"].update(policy_sha256="a"*64), "Invalid"),
    (lambda wire: wire.docs["handoff_2026-11"].update(status="complete"), "No change of month"),
    (lambda wire: wire.docs.pop("handoff_2026-11"), "No change of month"),
])
def test_without_the_whole_proof_nothing_is_freed(monkeypatch, spoil, why):
    wire, sha, _ = stuck_month(monkeypatch)
    spoil(wire)
    before = copy.deepcopy(wire.docs)
    with pytest.raises(SpendBlocked, match=why): free(wire, sha)
    assert wire.docs == before


def test_a_change_of_month_sent_minutes_ago_is_not_freed(monkeypatch):
    wire, sha, _ = stuck_month(monkeypatch)
    with pytest.raises(SpendBlocked, match="still be on its way"):
        free(wire, sha, now=datetime(2026,11,1,0,14,tzinfo=timezone.utc))


def test_definitive_handoff_conflict_replans_on_next_invocation_and_keeps_concurrent_hold(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, observation = setup(monkeypatch, now)
    def concurrent_hold(server):
        if len(server.posts) == 1:
            server.before_post = concurrent_hold  # Wait for the canonical batch.
            return
        server.docs["2026-10"]["reservations"]["accepted-concurrently"] = {
            "provider":"gemini", "operation":"generate_content:gemini-2.5-flash",
            "max_gross_usd":".20", "status":"reserved", "created_at":now.isoformat()}
        server.versions["2026-10"] += 1
    wire.before_post = concurrent_hold
    with pytest.raises(stores.PublicationConflict):
        run(wire, sha, observe, now)
    assert len(wire.posts) == 3  # Intent, rejected batch, durable rejection.
    assert "2026-11" not in wire.docs
    rejected = copy.deepcopy(wire.docs["handoff_2026-11"])
    assert rejected["status"] == "known_rejected"
    history = rejected["rejected_plan_history"]
    assert rejected["rejected_plan_history_sha256"] == auto.digest(history)
    assert history[0]["plan_sha256"] == rejected["plan"]["plan_sha256"]
    assert history[0]["source_before_sha256"] == rejected["plan"]["source_before_sha256"]
    later = now+timedelta(seconds=30)
    def fresh_observe(policy, observed_now):
        assert observed_now == later
        wire.observations += 1
        fresh = copy.deepcopy(observation)
        fresh["observed_at"] = later.isoformat()
        for price in fresh["price_snapshots"].values():
            price["observed_at"] = later.isoformat()
        return fresh
    planned = run(wire, sha, fresh_observe, later, apply=False)
    assert len(wire.posts) == 3 and planned.status == "planned"
    assert "accepted-concurrently" in planned.plan["destination_after"]["reservations"]
    assert wire.docs["handoff_2026-11"] == rejected
    result = run(wire, sha, fresh_observe, later)
    assert result.status == "handed_off" and len(wire.posts) == 6
    assert result.plan["plan_sha256"] != rejected["plan"]["plan_sha256"]
    assert result.plan["source_identity"]["update_time"] != rejected["plan"]["source_identity"]["update_time"]
    destination = wire.docs["2026-11"]
    assert destination["reservations"]["accepted-concurrently"]["max_gross_usd"] == ".20"
    assert destination["providers"]["apify"]["credit_baseline_usd"] == "4.50"
    assert destination["providers"]["gemini"]["automatic_observed_at"] == later.isoformat()
    completed = wire.docs["handoff_2026-11"]
    assert completed["status"] == "complete" and completed["rejected_plan_history"] == history
    assert completed["rejected_plan_history_sha256"] == auto.digest(history)


def test_unknown_rejection_marker_does_not_authorize_replan_without_readback(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, _ = setup(monkeypatch, now)
    def conflict(server):
        if len(server.posts) == 1:
            server.before_post = conflict
            return
        server.versions["2026-10"] += 1
    wire.before_post = conflict
    wire.unknown_before_post = 3  # Canonical rejection known, durable marker unknown.
    with pytest.raises(SpendBlocked, match="outcome unknown"):
        run(wire, sha, observe, now)
    assert wire.docs["handoff_2026-11"]["status"] == "pending"
    posts, observations = len(wire.posts), wire.observations
    with pytest.raises(SpendBlocked, match="do not redispatch"):
        run(wire, sha, observe, now)
    assert len(wire.posts) == posts and wire.observations == observations


def test_rejection_marker_lost_ack_can_be_proved_without_repeating_canonical_batch(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, _ = setup(monkeypatch, now)
    def conflict(server):
        if len(server.posts) == 1:
            server.before_post = conflict
            return
        server.versions["2026-10"] += 1
    wire.before_post = conflict
    wire.unknown_post = 3
    with pytest.raises(stores.PublicationConflict):
        run(wire, sha, observe, now)
    assert len(wire.posts) == 3 and wire.docs["handoff_2026-11"]["status"] == "known_rejected"
    assert run(wire, sha, observe, now).status == "handed_off"
    assert len(wire.posts) == 6
    assert len(wire.docs["handoff_2026-11"]["rejected_plan_history"]) == 1


def test_committed_pending_intent_reconciles_without_metadata_or_batch_replay(monkeypatch):
    now = datetime(2026,11,1,0,1,tzinfo=timezone.utc)
    wire, sha, observe, _ = setup(monkeypatch, now)
    wire.reject_post = 3  # Canonical success; completion marker rejected.
    with pytest.raises(RuntimeError): run(wire, sha, observe, now)
    before = len(wire.posts)
    observed = wire.observations
    assert run(wire, sha, observe, now).status == "reconciled"
    assert len(wire.posts) == before+1 and wire.observations == observed
    assert len(wire.posts[-1]["writes"]) == 1


def test_cli_sanitizes_private_errors_and_never_applies_by_default(monkeypatch, capsys):
    from scripts import maintain_spend_control as cli
    calls = []
    def fail(*args, **kwargs):
        calls.append(kwargs)
        raise RuntimeError("secret-token private balance 9.25")
    monkeypatch.setattr(cli, "maintain_spend_control", fail)
    assert cli.main([]) == 2
    output = capsys.readouterr().out
    assert "secret" not in output and "9.25" not in output and "private" not in output
    assert calls[0]["apply"] is False


def test_failed_dynamic_tariff_never_becomes_fresh_from_old_policy(monkeypatch):
    ledger, policy, obs = fixtures()
    class Client:
        def __init__(self, **kwargs): assert kwargs["follow_redirects"] is False
        def __enter__(self): return self
        def __exit__(self, *args): pass
    from scripts import provider_preflight
    monkeypatch.setattr(runtime.httpx, "Client", Client)
    monkeypatch.setattr(provider_preflight, "run_preflight", lambda *args, **kwargs: obs)
    from src.zeitgeist import gemini_tariff
    def unavailable(*args, **kwargs):
        raise SpendBlocked('Public Gemini tariff observation unavailable; no price inferred')
    monkeypatch.setattr(gemini_tariff, 'observe_gemini_tariff', unavailable)
    policy["providers"]["gemini"]["price_evidence_mode"] = "dynamic_snapshot"
    with pytest.raises(SpendBlocked, match="unavailable"):
        runtime.observe_provider_metadata(policy, {}, NOW)


def test_default_metadata_mapping_uses_actual_actor_tariff_and_preserves_published_evidence(monkeypatch):
    ledger, policy, obs = fixtures()
    from scripts import provider_preflight
    for name in ("gemini", "bfl"):
        pinned = policy["providers"][name]
        pinned["price_evidence_mode"] = "published_validity"
        pinned["published_contract"] = {
            "reference":pinned["price_source_url"], "tariff_sha256":pinned["price_snapshot_sha256"],
            "observed_at":"2026-10-30T15:00:00Z", "valid_from":"2026-10-01T00:00:00Z",
            "valid_until":pinned["price_valid_until"]}
    apify = policy["providers"]["apify"]
    apify["price_source_url"] = provider_preflight.APIFY_BASE+"/actors/"+provider_preflight.APIFY_ACTOR
    apify["price_snapshot_sha256"] = auto.digest(obs["apify"]["pricing"])
    sha = auto.digest(policy)
    ledger["automatic_policy_sha256"] = sha
    before_policy = copy.deepcopy(policy)
    class Client:
        def __init__(self, **kwargs): assert kwargs["follow_redirects"] is False
        def __enter__(self): return self
        def __exit__(self, *args): pass
    def preflight(client, env, **kwargs):
        assert "UNSPLASH_ACCESS_KEY" not in env and "OTHER_SECRET" not in env
        assert kwargs["required_models"] == ["gemini-2.5-flash"]
        return copy.deepcopy(obs)
    monkeypatch.setattr(runtime.httpx, "Client", Client)
    monkeypatch.setattr(provider_preflight, "run_preflight", preflight)
    mapped = runtime.observe_provider_metadata(policy,
        {"UNSPLASH_ACCESS_KEY":"exclude", "OTHER_SECRET":"exclude"}, NOW)
    assert set(mapped["price_snapshots"]) == {"apify"}
    assert mapped["price_snapshots"]["apify"]["sha256"] == auto.digest(obs["apify"]["pricing"])
    after = auto.prepare_refresh(ledger, policy, mapped, expected_policy_sha=sha, now=NOW)["after"]
    assert policy == before_policy
    assert after["providers"]["gemini"]["verified_at"] == ledger["providers"]["gemini"]["verified_at"]


def test_automatic_refresh_observes_bfl_public_tariff_separately_from_authenticated_metadata(monkeypatch):
    ledger, policy, obs = fixtures()
    from scripts import provider_preflight
    from src.zeitgeist import bfl_tariff
    gemini = policy['providers']['gemini']
    gemini['price_evidence_mode'] = 'published_validity'
    gemini['published_contract'] = {'reference':gemini['price_source_url'],
        'tariff_sha256':gemini['price_snapshot_sha256'], 'observed_at':'2026-10-30T15:00:00Z',
        'valid_from':'2026-10-01T00:00:00Z','valid_until':gemini['price_valid_until']}
    apify = policy['providers']['apify']
    apify['price_source_url'] = provider_preflight.APIFY_BASE+'/actors/'+provider_preflight.APIFY_ACTOR
    apify['price_snapshot_sha256'] = auto.digest(obs['apify']['pricing'])
    calls=[]
    class Client:
        def __init__(self, **kwargs):
            assert kwargs['follow_redirects'] is False
            self.headers={}
        def __enter__(self):return self
        def __exit__(self,*args):pass
    def tariff(public_client, *, now):
        assert not public_client.headers and now==NOW
        calls.append('public_bfl_tariff')
        return copy.deepcopy(obs['price_snapshots']['bfl'])
    monkeypatch.setattr(runtime.httpx,'Client',Client)
    monkeypatch.setattr(provider_preflight,'run_preflight',lambda *args,**kwargs:copy.deepcopy(obs))
    monkeypatch.setattr(bfl_tariff,'observe_bfl_flux3_tariff',tariff)
    mapped=runtime.observe_provider_metadata(policy,{'BFL_API_KEY':'synthetic-private'},NOW)
    assert calls==['public_bfl_tariff'] and set(mapped['price_snapshots'])=={'bfl','apify'}
    ledger['automatic_policy_sha256']=auto.digest(policy)
    assert auto.prepare_refresh(ledger,policy,mapped,expected_policy_sha=auto.digest(policy),now=NOW)['after']
    mapped['price_snapshots']['bfl']['sha256']='0'*64
    with pytest.raises(SpendBlocked):
        auto.prepare_refresh(ledger,policy,mapped,expected_policy_sha=auto.digest(policy),now=NOW)


def test_gemini_current_tariff_is_observed_without_credentials_or_future_embedding_claims(monkeypatch):
    ledger,policy,obs=fixtures()
    from scripts import provider_preflight
    from src.zeitgeist import gemini_tariff
    for provider in ('apify','bfl'):
        item=policy['providers'][provider];item['price_evidence_mode']='published_validity'
    calls=[]
    class Client:
        def __init__(self,**kwargs):
            assert kwargs['follow_redirects'] is False
            self.headers={}
        def __enter__(self):return self
        def __exit__(self,*args):pass
    def tariff(client,*,now):
        assert client.headers=={} and now==NOW
        calls.append('anonymous_gemini_tariff')
        return copy.deepcopy(obs['price_snapshots']['gemini'])
    monkeypatch.setattr(runtime.httpx,'Client',Client)
    monkeypatch.setattr(provider_preflight,'run_preflight',lambda *args,**kwargs:copy.deepcopy(obs))
    monkeypatch.setattr(gemini_tariff,'observe_gemini_tariff',tariff)
    before=copy.deepcopy(policy)
    mapped=runtime.observe_provider_metadata(policy,{'GEMINI_API_KEY':'synthetic-private-key'},NOW)
    assert calls==['anonymous_gemini_tariff'] and set(mapped['price_snapshots'])=={'gemini'}
    assert mapped['price_snapshots']['gemini']==obs['price_snapshots']['gemini']
    assert policy==before and 'published_contract' not in policy['providers']['gemini']


class _NoNetworkClient:
    def __init__(self, **kwargs): pass
    def __enter__(self): return self
    def __exit__(self, *exc): return False


@pytest.mark.parametrize('provider,blocked', [('apify', False), ('gemini', True), ('bfl', True)])
def test_observer_leaves_apify_token_binding_to_the_ledger_but_pins_other_keys(monkeypatch, provider, blocked):
    """2026-11-13: a replacement Apify token must reach the ledger re-bind, not die in the observer."""
    from scripts import provider_preflight
    ledger, policy, obs = fixtures()
    obs[provider]['credential_fingerprint'] = 'f'*16
    monkeypatch.setattr(runtime.httpx, 'Client', _NoNetworkClient)
    monkeypatch.setattr(provider_preflight, 'run_preflight', lambda *a, **k: copy.deepcopy(obs))
    if blocked:
        with pytest.raises(SpendBlocked, match='credential binding failed'):
            runtime.observe_provider_metadata(policy, {}, NOW)
    else:
        try:
            runtime.observe_provider_metadata(policy, {}, NOW)
        except SpendBlocked as error:
            assert 'credential binding' not in str(error)


def test_maintenance_applies_an_apify_rebind_once_and_stays_stable(monkeypatch):
    """Production path: maintain_spend_control --apply persists the re-bind; the next night is a no-op re-bind."""
    wire, sha, observe, obs = setup(monkeypatch)
    obs["apify"]["credential_fingerprint"] = "f"*16
    first = run(wire, sha, observe)
    assert first.public_status()["status"] == "refreshed"
    apify = wire.docs["2026-10"]["providers"]["apify"]
    assert apify["credential_fingerprint"] == "f"*16
    assert [r["to"] for r in apify["credential_rebinds"]] == ["f"*16]
    assert wire.docs["policy_"+sha]["providers"]["apify"]["account"]["credential_fingerprint"] == "c"*16
    run(wire, sha, observe)
    assert len(wire.docs["2026-10"]["providers"]["apify"]["credential_rebinds"]) == 1


# Private owner-notice hook (5b): only a committed refresh, or a handoff, exposes notices.
def test_maintenance_result_exposes_notices_only_after_a_committed_refresh(monkeypatch):
    from tests.test_automatic_spend import observe_contract, contract_for
    wire, sha, observe, obs = setup(monkeypatch)
    observe_contract(obs, contract_for(rates=('0.33','2.50')))
    assert run(wire, sha, observe, apply=False).owner_spend_notices() == []
    notices = run(wire, sha, observe, apply=True).owner_spend_notices()
    assert len(notices) == 1 and notices[0]['kind'] == 'price_band' and notices[0]['provider'] == 'gemini'
    assert runtime.MaintenanceResult('blocked', 'refresh', '2026-10', {'after': {}}).owner_spend_notices() == []


def test_handoff_notices_include_a_last_day_overrun_from_the_frozen_source():
    from tests.test_automatic_spend import tolerated_handoff
    ledger, policy, plan = tolerated_handoff(['1.00'])
    rid = 'prior-0'
    assert rid not in plan['destination_after']['reservations']
    r = runtime.MaintenanceResult('handed_off', 'handoff', '2026-12', plan)
    assert rid in {x.get('reservation_id') for x in r.owner_spend_notices()}


def test_handoff_notices_are_deduplicated_by_notice_id_source_first():
    from tests.test_automatic_spend import tolerated_handoff
    ledger, policy, plan = tolerated_handoff(['1.00'])
    twin = dict(plan, destination_after=copy.deepcopy(plan['source_after']))
    notices = runtime.MaintenanceResult('handed_off', 'handoff', '2026-12', twin).owner_spend_notices()
    ids = [x['notice_id'] for x in notices]
    assert len(ids) == len(set(ids)) == 1 and notices == auto.owner_spend_notices(plan['source_after'])


# 1 Dec 2026: the first handoff after a full month of holds stopped spend maintenance. On main the
# private intent held the whole plan, and the plan holds the source ledger twice (source_after and
# writes[0].after). A November ledger that still fits one Firestore document, so every November refresh
# could write it, makes that intent larger than the 1 MiB document limit. Firestore refuses the whole
# commit (HTTP 400 INVALID_ARGUMENT) and nothing is written.
FIRESTORE_DOCUMENT_LIMIT = 1_048_576
DOCUMENT_PREFIX = "projects/git-readme-features/databases/(default)/documents/"


def firestore_size(value):
    """Firestore's storage size of a value (https://firebase.google.com/docs/firestore/storage-size)."""
    if value is None or isinstance(value, bool):
        return 1
    if isinstance(value, (int, float)):
        return 8
    if isinstance(value, bytes):
        return len(value)
    if isinstance(value, str):
        return len(value.encode()) + 1
    if isinstance(value, list):
        return sum(firestore_size(item) for item in value)
    return sum(len(str(key).encode()) + 1 + firestore_size(item) for key, item in value.items())


def firestore_document_size(document_id, fields):
    """Document name (each path segment, plus 16), its fields, plus 32 bytes per document."""
    name = sum(len(part.encode()) + 1 for part in ("spend_control", document_id)) + 16
    return name + firestore_size(fields) + 32


class SizeLimitedWire(PrivateWire):
    """Rejects an oversized document the way Firestore does: HTTP 400 INVALID_ARGUMENT, nothing written."""
    def urlopen(self, request, **kwargs):
        if request.method == "POST":
            for write in json.loads(request.data)["writes"]:
                document_id = write["update"]["name"].split("/spend_control/", 1)[1]
                fields = {k: stores._firestore_value_to_py(v) for k, v in write["update"]["fields"].items()}
                if firestore_document_size(document_id, fields) > FIRESTORE_DOCUMENT_LIMIT:
                    self.rejected_oversized = getattr(self, "rejected_oversized", 0) + 1
                    body = json.dumps({"error": {"status": "INVALID_ARGUMENT"}}).encode()
                    raise HTTPError(request.full_url, 400, "document too large", {}, io.BytesIO(body))
        return super().urlopen(request, **kwargs)


def production_hold(monkeypatch):
    """One settled Gemini hold exactly as the production guard writes it: reserve, bind, usage receipt."""
    from tests.test_automatic_guard import budget, client, generate
    monkeypatch.setenv("GITHUB_RUN_ID", "46610126860")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    guard = budget()
    api, calls = client(guard)
    generate(api)
    (reservation_id, record), = guard.ledger.document["reservations"].items()
    assert len(calls) == 1 and record["status"] == "settled" and record["execution_owner"]
    return reservation_id, record


def month_of_holds(monkeypatch, count, now):
    """A November ledger holding `count` copies of the production hold, each under its own uuid key."""
    import hashlib
    ledger, policy, obs = fixtures(now)
    start, end = "2026-11-26T00:00:00Z", "2026-12-25T23:59:59.999Z"
    ledger.update(month="2026-11", budget_window_start="2026-11-01T00:00:00+00:00")
    ledger["providers"]["apify"].update(allowance_period_id=start + "/" + end,
                                        allowance_starts_at=start, allowance_expires_at=end)
    obs["apify"]["billing"]["usage_cycle"] = {"startAt": start, "endAt": end}
    template_id, template = production_hold(monkeypatch)
    for i in range(count):
        rid = hashlib.sha256(b"hold-%d" % i).hexdigest()[:len(template_id)]
        record = copy.deepcopy(template)
        response = ("%0" + str(len(template["provider_request_id"])) + "d") % i
        record.update(provider_request_id=response, request_sha256=hashlib.sha256(rid.encode()).hexdigest())
        record["usage_receipt"].update(reservation_id=rid, provider_request_id=response,
                                       request_sha256=record["request_sha256"])
        ledger["reservations"][rid] = record
    return ledger, policy, obs


def test_month_handoff_fits_firestore_after_a_month_of_production_holds(monkeypatch):
    now = datetime(2026, 12, 1, 8, 47, tzinfo=timezone.utc)
    ledger, policy, obs = month_of_holds(monkeypatch, 500, now)
    sha = auto.digest(policy)
    # The November ledger fits one document, so each November refresh could write it ...
    assert FIRESTORE_DOCUMENT_LIMIT // 2 < firestore_document_size("2026-11", ledger) < FIRESTORE_DOCUMENT_LIMIT
    # ... but an intent holding the full plan, as main wrote it, does not.
    plan = auto.prepare_month_handoff(ledger, policy, copy.deepcopy(obs), expected_policy_sha=sha,
        source_identity=dict(auto.TARGET, document_id="2026-11", update_time=now.isoformat()), now=now)
    full_plan_intent = {"schema_version": 1, "status": "pending", "policy_sha256": sha, "plan": plan}
    assert firestore_document_size("handoff_2026-12", full_plan_intent) > FIRESTORE_DOCUMENT_LIMIT
    wire = SizeLimitedWire(monkeypatch, {"policy_" + sha: policy, "2026-11": ledger})
    result = run(wire, sha, lambda policy_copy, observed_now: copy.deepcopy(obs), now)
    assert result.status == "handed_off" and result.month == "2026-12"
    assert getattr(wire, "rejected_oversized", 0) == 0
    intent = wire.docs["handoff_2026-12"]
    assert intent["status"] == "complete" and firestore_document_size("handoff_2026-12", intent) < 4096
    assert intent["plan"]["destination_after_sha256"] == auto.digest(wire.docs["2026-12"])
    assert intent["plan"]["source_after_sha256"] == auto.digest(wire.docs["2026-11"])
    assert wire.docs["2026-11"]["closed_for_rollover"] is True
    assert wire.docs["2026-12"]["reservations"] == {}
    # The next run refreshes December; it never repeats the handoff.
    assert run(wire, sha, lambda policy_copy, observed_now: copy.deepcopy(obs), now).status == "refreshed"


def test_an_oversized_private_write_is_refused_whole_and_reports_maintenance_unavailable(monkeypatch):
    """The public trail such a refusal leaves: one RuntimeError, no write, the generic spend_other alert."""
    from scripts.maintain_spend_control import public_failure
    from src.zeitgeist import owner_reasons
    ledger, policy, _ = fixtures(NOW)
    sha = auto.digest(policy)
    wire = SizeLimitedWire(monkeypatch, {"policy_" + sha: policy, ledger["month"]: ledger})
    before = copy.deepcopy(wire.docs)
    oversized = {"schema_version": 1, "status": "pending", "plan": {"padding": "x" * FIRESTORE_DOCUMENT_LIMIT}}
    with pytest.raises(RuntimeError) as raised:
        wire.store.commit([("handoff_2026-12", oversized, wire.store.read("handoff_2026-12"))])
    assert type(raised.value) is RuntimeError and str(raised.value) == "Canonical atomic commit rejected (HTTP 400)"
    assert wire.rejected_oversized == 1 and wire.docs == before
    summary = public_failure(raised.value)
    assert summary == {"code": "maintenance-unavailable", "error_type": "RuntimeError"}
    code, reason = owner_reasons.resolve(stage="spend_maintenance", **summary)
    assert code == "maintenance-unavailable" and reason == owner_reasons.REASONS["spend_other"]
    assert reason.tonight.startswith("No edition work started and nothing was spent.")


def test_intent_record_still_detects_a_divergent_readback(monkeypatch):
    now = datetime(2026, 12, 1, 8, 47, tzinfo=timezone.utc)
    ledger, policy, obs = month_of_holds(monkeypatch, 3, now)
    sha = auto.digest(policy)
    plan = auto.prepare_month_handoff(ledger, policy, obs, expected_policy_sha=sha,
        source_identity=dict(auto.TARGET, document_id="2026-11", update_time=now.isoformat()), now=now)
    record = auto.handoff_intent_record(plan)
    assert auto.reconcile_month_handoff(record, plan["source_after"], plan["destination_after"])["status"] == "known_committed"
    changed = copy.deepcopy(plan["destination_after"])
    changed["reservations"]["concurrent"] = {"provider": "gemini"}
    with pytest.raises(SpendBlocked, match="divergent"):
        auto.reconcile_month_handoff(record, plan["source_after"], changed)
    with pytest.raises(SpendBlocked, match="divergent"):
        auto.reconcile_month_handoff(record, None, plan["destination_after"])
    tampered = dict(record, destination_after_sha256=auto.digest(changed))
    with pytest.raises(SpendBlocked, match="digest mismatch"):
        auto.reconcile_month_handoff(tampered, plan["source_after"], changed)
