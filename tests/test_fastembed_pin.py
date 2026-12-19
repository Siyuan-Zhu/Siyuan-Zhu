"""The title model comes from one fixed revision of its repository, checked file by file, and the catalogue's label says
which. Fakes only: no network, no download.
"""
from __future__ import annotations

import hashlib
import sys
import types

import pytest

from scripts import build_music_catalogue as build
from scripts import choose_music as cm
from scripts import replay_music_choice as rp
from src.sound import catalogue, choice
from src.state_store import InMemoryStateStore

REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
CONTENTS = {name: f"invented content of {name}".encode() for name in build.MODEL_FILES}


def git_blob_id(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


@pytest.fixture
def fakes(monkeypatch, tmp_path):
    """A huggingface_hub and a fastembed that only record what they were asked."""
    asked = {}

    def snapshot_download(repo_id, **kwargs):
        asked["download"] = (repo_id, kwargs)
        for name, data in asked.get("contents", CONTENTS).items():
            (tmp_path / name).write_bytes(data)
        return str(tmp_path)

    class TextEmbedding:
        def __init__(self, *args, **kwargs):
            asked["embedding"] = (args, kwargs)

        def embed(self, texts, batch_size=256):
            return iter([[1.0, 0.0] for _ in texts])

    hub = types.ModuleType("huggingface_hub")
    hub.snapshot_download = snapshot_download
    fast = types.ModuleType("fastembed")
    fast.TextEmbedding = TextEmbedding
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setitem(sys.modules, "fastembed", fast)
    monkeypatch.setattr(build.importlib.metadata, "version", lambda name: "9.9.9")
    monkeypatch.setattr(build, "MODEL_HASHES", {
        "model_optimized.onnx": hashlib.sha256(CONTENTS["model_optimized.onnx"]).hexdigest(),
        "tokenizer.json": git_blob_id(CONTENTS["tokenizer.json"])})
    monkeypatch.delenv("HF_HUB_DISABLE_TELEMETRY", raising=False)
    return asked, tmp_path


def test_the_pinned_facts_are_the_ones_read_from_the_repository():
    assert (build.MODEL_REPO, build.MODEL_REVISION) == ("Qdrant/bge-small-en-v1.5-onnx-Q", REVISION)
    assert set(build.MODEL_FILES) == {"model_optimized.onnx", "config.json", "ort_config.json", "special_tokens_map.json",
                                      "tokenizer.json", "tokenizer_config.json", "vocab.txt"}
    assert build.MODEL_HASHES == {
        "model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
        "tokenizer.json": "688882a79f44442ddc1f60d70334a7ff5df0fb47"}


def test_the_repository_is_asked_at_the_fixed_revision_for_the_listed_files_with_no_token_and_no_telemetry(fakes):
    asked, _ = fakes
    build.fastembed_function()
    repo, kwargs = asked["download"]
    assert repo == build.MODEL_REPO and kwargs["revision"] == REVISION and kwargs["token"] is False
    assert sorted(kwargs["allow_patterns"]) == sorted(build.MODEL_FILES)
    import os
    assert os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"


def test_the_folder_is_handed_to_fastembed_so_that_it_downloads_nothing(fakes):
    asked, folder = fakes
    build.fastembed_function()
    assert asked["embedding"] == ((build.MODEL,), {"specific_model_path": str(folder)})


def test_the_label_holds_the_package_version_and_the_first_12_of_the_revision(fakes):
    assert build.fastembed_function()[1] == "fastembed-9.9.9+aa8f8b060edb"


def test_a_catalogue_made_under_another_label_is_refused():
    import datetime
    store = types.SimpleNamespace(data={}, put=lambda k, v: None)
    memory = {}
    stored = types.SimpleNamespace(put=memory.__setitem__, get=memory.get, delete=memory.pop)
    made = catalogue.build([{"id": "1", "title": "Quiet Harbour", "maker_id": "2", "seconds": 200,
                             "licence_url": "https://creativecommons.org/licenses/by/4.0/"}],
                           lambda texts: [[1.0, 0.0]] * len(texts), model=build.MODEL, revision="fastembed-9.9.9")
    day = datetime.date(2026, 12, 18)
    catalogue.save(stored, made, day)
    with pytest.raises(catalogue.CatalogueError) as caught:
        catalogue.load(stored, today=day, model=build.MODEL, revision="fastembed-9.9.9+aa8f8b060edb")
    assert caught.value.reason == "catalogue_stale"


@pytest.mark.parametrize("damage", ["model", "tokenizer", "missing", "download"])
def test_a_changed_or_missing_file_ends_with_one_fixed_reason_and_fastembed_is_never_built(fakes, damage):
    asked, _ = fakes
    if damage == "model":
        asked["contents"] = {**CONTENTS, "model_optimized.onnx": b"changed"}
    elif damage == "tokenizer":
        asked["contents"] = {**CONTENTS, "tokenizer.json": b"changed"}
    elif damage == "missing":
        asked["contents"] = {name: data for name, data in CONTENTS.items() if name != "vocab.txt"}
    else:
        sys.modules["huggingface_hub"].snapshot_download = lambda *a, **k: (_ for _ in ()).throw(OSError("offline"))
    with pytest.raises(build.ModelFilesError) as caught:
        build.fastembed_function()
    assert caught.value.reason == "model_files" and "embedding" not in asked


def test_a_night_with_changed_model_files_ends_as_model_files_before_any_call(monkeypatch, tmp_path):
    from tests.test_choose_music import night, reason, seed
    assert "model_files" not in cm.LOG_ONLY  # the night's record must end with this reason, so that a second start may try again
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    monkeypatch.setattr(build, "fastembed_function", lambda: (_ for _ in ()).throw(build.ModelFilesError()))
    store = InMemoryStateStore()
    seed(store)
    with pytest.raises(choice.Stop) as caught:
        cm.real_deps(store)
    assert caught.value.reason == "model_files"


def test_a_replay_with_changed_model_files_is_refused_with_its_own_code(monkeypatch, capsys):
    monkeypatch.setattr(rp, "_store", lambda: __import__("tests.test_replay_music_choice", fromlist=["x"]).firestore())

    def refuse(store, root=None):
        raise choice.Stop("model_files")

    monkeypatch.setattr(rp.night, "real_deps", refuse)
    assert rp.main(["run", "--max-usd", "1", "2026-12-05"]) == 2
    assert capsys.readouterr().out.splitlines()[0] == rp.REFUSED_LINE % rp.REFUSE_MODEL
