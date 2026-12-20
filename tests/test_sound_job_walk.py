"""The replay command walked from its first line in the environment of a GitHub job (comparison_run.yml): the real state
store with its REST client, the real spend guard on the shared ledger, the real catalogue store and the real Jamendo
client. Only the model, the embedding model, Jamendo's two addresses and the wire (urlopen and httpx) are faked.
"""
from __future__ import annotations

import datetime
import hashlib
import io
import json
import urllib.error
import urllib.parse
from decimal import Decimal

import httpx
import numpy as np
import pytest

from scripts import build_music_catalogue as build
from scripts import choose_music as cm
from scripts import replay_music_choice as rp
from src import state_store
from src.sound import catalogue, parts, withdrawn
from src.state_store import _firestore_value_to_py, _py_to_firestore_value
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import spend_guard
from tests.test_choose_music import seed
from tests.test_neon_compatibility import listed, neon_successor
from tests.test_sound_night_guard import answer
from tests.test_sound_night_guard import Raw as GuardRaw
from tests.test_sound_catalogue import track
from tests.test_sound_whole_command import ReadingRaw, title_of
from tests.test_successor_compatibility import refreshed

FROZEN = datetime.datetime(2026, 10, 31, 12, tzinfo=datetime.timezone.utc)
# What a job of comparison_run.yml sets for the state store and the spend guard, with the secrets filled in.
JOB_ENV = {
    "GEMINI_API_KEY": "not-a-real-key", "ZEITGEIST_LIVE_LLM": "1", "STATE_STORE_BACKEND": "firestore",
    "FIRESTORE_COLLECTION_PREFIX": "", "GCP_PROJECT_ID": "git-readme-features", "GOOGLE_CLOUD_PROJECT": "git-readme-features",
    "FIRESTORE_PROJECT_ID": "git-readme-features", "FIRESTORE_DATABASE_ID": "(default)", "GCP_WIF_PROVIDER": "",
    "ACTIONS_ID_TOKEN_REQUEST_URL": "https://pipelines.example/oidc?api=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request",
    "JAMENDO_CLIENT_ID": "invented-client-id",
}


class Frozen(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN.astimezone(tz) if tz else FROZEN.replace(tzinfo=None)


class Wire:
    """GitHub's token address, Google's token exchange, Firestore's documents (urllib and httpx) and Jamendo's two hosts."""

    def __init__(self):
        self.docs, self.hosts, self.versions = {}, [], {}

    def put(self, path, fields):
        self.versions[path] = self.versions.get(path, 0) + 1
        self.docs[path] = fields

    def stamp(self, path):
        return f"2026-10-31T12:00:{self.versions[path] % 60:02d}.{self.versions[path]:06d}Z"

    def firestore(self, method, url, body, update_time):
        path = urllib.parse.unquote(urllib.parse.urlsplit(url).path.split("/documents/", 1)[1])
        if method == "PATCH":
            if update_time is not None and (path not in self.docs or self.stamp(path) != update_time):
                return 412, {"error": {"status": "FAILED_PRECONDITION"}}
            self.put(path, json.loads(body)["fields"])
            return 200, {"fields": self.docs[path], "updateTime": self.stamp(path)}
        if method == "DELETE":
            self.docs.pop(path, None)
            return 200, {}
        if "/" not in path:
            return 200, {"documents": [{"name": f"projects/p/databases/(default)/documents/{key}", "fields": fields,
                                        "updateTime": self.stamp(key)}
                                       for key, fields in self.docs.items() if key.startswith(path + "/")]}
        if path not in self.docs:
            return 404, {}
        return 200, {"fields": self.docs[path], "updateTime": self.stamp(path)}

    def jamendo(self, url):
        parts = urllib.parse.urlsplit(url)
        query = urllib.parse.parse_qs(parts.query)
        if parts.netloc == "api.jamendo.com":
            number = int(query["id"][0])
            return 200, {}, json.dumps({"headers": {"status": "success"}, "results": [{
                "id": str(number), "name": title_of(number - 1), "artist_id": str(100 + number), "artist_name": f"Maker {number}",
                "duration": 200, "license_ccurl": "https://creativecommons.org/licenses/by/4.0/",
                "audio": f"https://prod-1.storage.jamendo.com/?trackid={number}&format=mp32&from=Ab%2Bc-d",
                "waveform": json.dumps({"peaks": [10] * 960}), "lyrics": "",
                "musicinfo": {"vocalinstrumental": "instrumental", "tags": {"genres": ["driftgenre"], "instruments": [], "vartags": []}}}]}).encode()
        return 206, {"content-type": "audio/mpeg"}, b"x" * 100

    def urlopen(self, req, timeout=10):
        url = urllib.parse.urlsplit(req.full_url)
        self.hosts.append(url.netloc)
        if url.netloc == "pipelines.example":
            return _Answer(200, {}, json.dumps({"value": "github-jwt"}).encode())
        if url.netloc == "sts.googleapis.com":
            return _Answer(200, {}, json.dumps({"access_token": "tok", "expires_in": 3600}).encode())
        if url.netloc in ("api.jamendo.com", "prod-1.storage.jamendo.com"):
            status, headers, body = self.jamendo(req.full_url)
            return _Answer(status, headers, body)
        assert url.netloc == "firestore.googleapis.com", url.netloc
        assert req.get_header("Authorization") == "Bearer tok"
        status, body = self.firestore(req.get_method(), req.full_url, req.data, None)
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "error", {}, io.BytesIO(json.dumps(body).encode()))
        return _Answer(200, {}, json.dumps(body).encode())

    def handler(self, request):
        self.hosts.append(request.url.host)
        assert request.url.host == "firestore.googleapis.com" and request.headers["authorization"] == "Bearer tok"
        update = request.url.params.get("currentDocument.updateTime")
        status, body = self.firestore(request.method, str(request.url), request.content, update)
        return httpx.Response(status, json=body)


class _Answer:
    def __init__(self, status, headers, body):
        self.status, self.headers, self._body = status, headers, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=None):
        return self._body if limit is None else self._body[:limit]


class FakeEmbedding:
    """Stands in for the fastembed package, which is not installed here."""

    def __init__(self, name, specific_model_path=None):
        self.name = name

    def embed(self, texts, batch_size=256):
        rng = np.random.default_rng(len(texts))
        return iter(rng.normal(size=(len(texts), 384)))


@pytest.fixture
def job(monkeypatch, tmp_path):
    wire = Wire()
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS_JSON", "FIREBASE_SERVICE_ACCOUNT",
                 "GCP_SA_KEY", "FIRESTORE_ACCESS_TOKEN", "GCP_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    ledger, policy = neon_successor()
    fingerprint = hashlib.sha256(JOB_ENV["GEMINI_API_KEY"].encode()).hexdigest()[:16]
    policy["providers"]["gemini"]["account"]["credential_fingerprint"] = fingerprint
    ledger["providers"]["gemini"]["credential_fingerprint"] = fingerprint
    ledger["automatic_policy_sha256"] = auto.digest(policy)
    observed = listed(policy)
    observed["gemini"]["credential_fingerprint"] = fingerprint
    ledger = refreshed(ledger, policy, observed)
    for item in ledger["providers"].values():
        item["verified_at"] = "2026-10-27T00:00:00Z"
    sha = auto.digest(policy)
    wire.put(f"spend_control/policy_{sha}", {k: _py_to_firestore_value(v) for k, v in policy.items()})
    wire.put("spend_control/2026-10", {k: _py_to_firestore_value(v) for k, v in ledger.items()})
    for name, value in {**JOB_ENV, "SPEND_POLICY_SHA256": sha}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(state_store.urllib.request, "urlopen", wire.urlopen)
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(wire.handler), **kw))
    monkeypatch.setattr(spend_guard, "datetime", Frozen)
    monkeypatch.setattr(rp, "datetime", Frozen)
    # month_ceiling allows nothing in October; it has tests of its own in test_replay_music_choice.py.
    monkeypatch.setattr(rp, "month_ceiling", lambda now, cap: Decimal("22.00"))
    import sys
    import types
    fake = types.ModuleType("fastembed")
    fake.TextEmbedding = FakeEmbedding
    monkeypatch.setitem(sys.modules, "fastembed", fake)
    # The pinned model files, as invented bytes with their own hashes; the download itself is the one thing not walked.
    folder = tmp_path / "model"
    folder.mkdir()
    for name in build.MODEL_FILES:
        (folder / name).write_bytes(f"invented {name}".encode())
    hub = types.ModuleType("huggingface_hub")
    hub.snapshot_download = lambda repo_id, **kwargs: str(folder)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    blob = b"invented tokenizer.json"
    monkeypatch.setattr(build, "MODEL_HASHES", {
        "model_optimized.onnx": hashlib.sha256(b"invented model_optimized.onnx").hexdigest(),
        "tokenizer.json": hashlib.sha1(b"blob %d\0" % len(blob) + blob).hexdigest()})
    monkeypatch.setattr(build.importlib.metadata, "version", lambda name: "0.0.0")
    from google import genai
    raw = ReadingRaw()
    monkeypatch.setattr(genai, "Client", lambda api_key: raw)
    monkeypatch.setattr(jamendo_sleep(), "sleep", lambda seconds: None, raising=False)
    return wire, raw


def jamendo_sleep():
    import time
    return time


def test_the_replay_command_runs_from_its_first_line_in_the_environment_of_a_job(job, capsys, tmp_path, monkeypatch):
    wire, raw = job
    state = state_store.get_state_store(repo_root=tmp_path)
    assert isinstance(state, state_store.FirestoreStateStore)
    days = ["2026-10-20", "2026-10-21"]
    for day in days:
        seed(state, day, posts=[f"The kiln stayed lit all night on {day}. Nobody went to bed.",
                                f"Rain again on {day}. The roof will not hold.", "Sale on lamps this week."])
    tracks = [{"id": str(i), "title": title_of(i - 1), "maker_id": str(100 + i), "seconds": 200,
               "licence_url": "https://creativecommons.org/licenses/by/4.0/"} for i in range(1, 81)]
    embed, revision = build.fastembed_function()
    catalogue.save(build.FirestoreStore(state, build.COLLECTION),
                   catalogue.build(tracks, embed, model=build.MODEL, revision=revision), FROZEN.date())
    monkeypatch.setattr(rp, "ROOT", tmp_path)
    code = rp.main(["run", "--max-usd", "1.0", *days])
    out = capsys.readouterr().out
    assert code == 0 and out.splitlines()[0] == "[replay_music_choice] nights=2 calls=6 stopped=0"
    assert out.splitlines()[1] == "[replay_music_choice] asked=2 pieces=2 silent=0"
    # Every host the job reaches, besides the model's own (faked at the client) and the embedding model's download.
    assert set(wire.hosts) == {"pipelines.example", "sts.googleapis.com", "firestore.googleapis.com",
                               "api.jamendo.com", "prod-1.storage.jamendo.com"}
    assert len(raw.sent) == 6
    held = cm.candidate_store(state)
    assert {key: len(part["rows"]) for key, part in parts.whole(held).items()} == {rp.replay_id(day): 80 for day in days}
    withdrawn.first_count(state)
    taken = withdrawn.TakeDowns(tracks={"1"})
    assert parts.clean(held, state, taken, datetime.date.today()) >= 2 and parts.clean(held, state, taken, datetime.date.today()) == 0
    assert all(len(part["rows"]) == 79 for part in parts.whole(held).values())
