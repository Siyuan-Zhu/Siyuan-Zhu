"""The catalogue's store on the edition's own Firestore store: the same client, project, database and prefix.

The wire is faked at urlopen; the job's environment is the one of a GitHub job with no default credentials.
"""
from __future__ import annotations

import datetime
import io
import json
import urllib.error
import urllib.parse

import numpy as np
import pytest

from scripts import build_music_catalogue as build
from src import state_store
from src.sound import catalogue
from src.state_store import FirestoreStateStore, InMemoryStateStore, get_state_store
from tests.test_choose_music import Bytes
from tests.test_sound_catalogue import track

DAY = datetime.date(2026, 12, 18)
HOSTS = {"pipelines.example", "sts.googleapis.com", "firestore.googleapis.com"}


class Response:
    def __init__(self, body):
        self._body = json.dumps(body).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


class Wire:
    """GitHub's token endpoint, Google's token exchange and Firestore's REST documents, all in memory."""

    def __init__(self):
        self.docs, self.hosts, self.paths = {}, [], []

    def urlopen(self, req, timeout=10):
        url = urllib.parse.urlsplit(req.full_url)
        self.hosts.append(url.netloc)
        if url.netloc == "pipelines.example":
            return Response({"value": "github-jwt"})
        if url.netloc == "sts.googleapis.com":
            return Response({"access_token": "tok", "expires_in": 3600})
        assert url.netloc == "firestore.googleapis.com" and req.get_header("Authorization") == "Bearer tok"
        path = urllib.parse.unquote(url.path.split("/documents/", 1)[1])
        self.paths.append(path)
        if req.get_method() == "PATCH":
            self.docs[path] = json.loads(req.data.decode("utf-8"))
            return Response({})
        if req.get_method() == "DELETE":
            self.docs.pop(path, None)
            return Response({})
        if path not in self.docs:
            raise urllib.error.HTTPError(req.full_url, 404, "not found", {}, io.BytesIO(b""))
        return Response({**self.docs[path], "updateTime": "2026-12-18T10:00:00Z"})


@pytest.fixture
def job(monkeypatch, tmp_path):
    """The environment of a GitHub job: a token request address, a provider, no key file, no default credentials."""
    wire = Wire()
    monkeypatch.setattr(state_store.urllib.request, "urlopen", wire.urlopen)
    for name in ("GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_APPLICATION_CREDENTIALS_JSON", "FIREBASE_SERVICE_ACCOUNT",
                 "GCP_SA_KEY", "FIRESTORE_ACCESS_TOKEN", "GCP_ACCESS_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "ACTIONS_ID_TOKEN_REQUEST_URL": "https://pipelines.example/oidc?api=1", "ACTIONS_ID_TOKEN_REQUEST_TOKEN": "request",
        "GCP_WIF_PROVIDER": "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/providers/g",
        "STATE_STORE_BACKEND": "firestore", "GCP_PROJECT_ID": "invented-project", "GOOGLE_CLOUD_PROJECT": "invented-project",
        "FIRESTORE_PROJECT_ID": "invented-project", "FIRESTORE_DATABASE_ID": "(default)",
        "FIRESTORE_COLLECTION_PREFIX": "pre_",
    }.items():
        monkeypatch.setenv(name, value)

    def no_default_credentials(*args, **kwargs):
        raise AssertionError("a Firestore client of our own was opened, with no default credentials")

    try:
        from google.cloud import firestore
        monkeypatch.setattr(firestore, "Client", no_default_credentials)
    except ImportError:
        pass
    return wire, get_state_store(repo_root=tmp_path)


def titles(count=2000):
    rng = np.random.default_rng(3)
    tracks = [track(f"Quiet Harbour {chr(97 + i % 26)}{chr(97 + i // 26 % 26)}{chr(97 + i // 676)}", id=str(i + 1))
              for i in range(count)]
    return catalogue.build(tracks, lambda texts: rng.normal(size=(len(texts), 384)), model="m", revision="r")


def test_the_job_store_is_the_firestore_state_store(job):
    assert isinstance(job[1], FirestoreStateStore)


def test_the_catalogue_store_refuses_a_store_that_is_not_the_firestore_state_store():
    with pytest.raises(TypeError):
        build.FirestoreStore(InMemoryStateStore(), build.COLLECTION)


def test_two_thousand_titles_are_saved_in_parts_and_loaded_again_through_the_state_stores_own_client(job):
    wire, state = job
    made = titles()
    catalogue.save(build.FirestoreStore(state, build.COLLECTION), made, DAY)
    assert len(wire.docs) > 3 and set(wire.hosts) == HOSTS
    assert all(path.startswith("pre_" + build.COLLECTION + "/") for path in wire.paths)
    reference = Bytes()
    catalogue.save(reference, made, DAY)
    store = build.FirestoreStore(state, build.COLLECTION)
    assert set(reference.data) == {path.split("/", 1)[1] for path in wire.docs}
    assert all(store.get(key) == blob for key, blob in reference.data.items())
    loaded = catalogue.load(store, today=DAY, model="m", revision="r")
    assert loaded.rows == made.rows and np.array_equal(loaded.vectors, made.vectors)


def test_one_part_missing_is_catalogue_missing_and_not_an_error(job):
    wire, state = job
    store = build.FirestoreStore(state, build.COLLECTION)
    catalogue.save(store, titles(), DAY)
    first = json.loads(store.get("header"))["parts"][0]
    del wire.docs[f"pre_{build.COLLECTION}/{first}"]
    with pytest.raises(catalogue.CatalogueError) as caught:
        catalogue.load(store, today=DAY, model="m", revision="r")
    assert caught.value.reason == "catalogue_missing"


def test_a_catalogue_never_saved_is_catalogue_missing(job):
    with pytest.raises(catalogue.CatalogueError) as caught:
        catalogue.load(build.FirestoreStore(job[1], build.COLLECTION), today=DAY, model="m", revision="r")
    assert caught.value.reason == "catalogue_missing"


def test_no_script_opens_a_firestore_client_of_its_own():
    from pathlib import Path
    source = Path(build.__file__).read_text(encoding="utf-8")
    assert "firestore.Client" not in source and "google.cloud" not in source


def test_the_builder_refuses_a_store_that_is_not_firestore_before_it_lists_anything(monkeypatch, capsys):
    monkeypatch.setattr(state_store, "get_state_store", lambda repo_root=None: InMemoryStateStore())
    monkeypatch.setattr(build.jamendo, "client_from_environment", lambda: object())
    monkeypatch.setattr(build, "fastembed_function", lambda: pytest.fail("the model was loaded"))
    assert build.main([]) == 2


@pytest.mark.parametrize("stored,word", [
    ({"withdrawn:all-jamendo": {"kind": "all_jamendo_withdrawn"}}, "source_withdrawn"), ({"withdrawn:all-jamendo:2": {"kind": "all_jamendo_withdrawn"}}, "source_withdrawn"),
    ({"withdrawn_count": {"kind": "take_down_count", "ids": ["withdrawn:a"]}}, "take_downs_missing")], ids=["its own name", "a second name", "a short list"])
def test_the_builder_stops_before_its_first_request_while_all_jamendo_is_withdrawn(stored, word, monkeypatch, capsys):
    from tests.test_firestore_store import _RecordingFirestoreClient

    state = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="test-proj", canonical_only=True)
    for key, told in stored.items():
        state.save_run_record(key, told)
    asked = []

    class Client:
        def list_page(self, year, offset):
            asked.append(year)
            return [], False

    monkeypatch.setattr(state_store, "get_state_store", lambda repo_root=None: state)
    monkeypatch.setattr(build.jamendo, "client_from_environment", lambda: Client())
    monkeypatch.setattr(build, "fastembed_function", lambda: pytest.fail("the model was loaded"))
    assert build.main([]) == 1
    assert asked == [] and capsys.readouterr().err.strip() == f"catalogue not built: {word}"
