"""The frequent words of the night's posts are published without any account's name. Synthetic data only."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import numpy as np
import pytest

from scripts.export_public_release import public_editorial_state
from src.state_store import FirestoreStateStore, JsonFileStateStore, _public_publication_paths
from src.zeitgeist import adk_pipeline as pipeline
from tests.test_evidence_archive import _ArchiveStore, _untimed
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_run_record_wiring import _edition_setup

PARTS = ("quillhaven", "spindlery")
ACCOUNT = ".".join(PARTS)

@pytest.fixture
def account(request, monkeypatch):
    monkeypatch.setitem(globals(), "ACCOUNT", request.param)
    return request.param


def _seed_with_the_account(store):
    """Six feed posts and three posts of one account that writes its own name, each with a vector of its own."""
    from src.zeitgeist.collectors import embed_missing_items

    rows = [{
        "url_hash": f"seed{i}", "source_id": f"m1_seed_{i}", "bucket": "MACRO", "tier": "M1", "origin": "curated_M1_M3",
        "title": f"Seeded title {i}", "summary": f"Seeded summary {i} about looms and weaving",
        "caption": f"Seeded caption {i}", "url": f"https://example.invalid/seed/{i}",
        "published_at": "2026-11-21T09:00:00+00:00", "fetched_at": "2026-11-21T09:30:00+00:00",
    } for i in range(6)] + [{
        "url_hash": f"own{i}", "source_id": "o3_ig_" + ACCOUNT, "bucket": "ORBIT", "tier": "O3", "origin": "curated_O3",
        "title": f"Morning at {ACCOUNT} {i}", "summary": f"{ACCOUNT} opens its door, day {i}, says {ACCOUNT}",
        "caption": f"{ACCOUNT} opens its door, day {i}, says {ACCOUNT}", "url": f"https://example.invalid/own/{i}",
        "published_at": "2026-11-21T09:00:00+00:00", "fetched_at": "2026-11-21T09:30:00+00:00",
    } for i in range(3)]
    embedded = embed_missing_items(rows, client=None)
    for i, row in enumerate(embedded):
        vector = np.zeros(len(row["embedding_f16"]) // 2, dtype=np.float16)
        vector[i] = 1.0
        row["embedding_f16"] = vector.tobytes()
        row["embedding_f16_b64"] = base64.b64encode(vector.tobytes()).decode("ascii")
    store.save_ingestion_cache_day("2026-11-21", {row["url_hash"]: row for row in embedded})


def _night(tmp_path, monkeypatch, *, understanding="1"):
    """One whole offline night: what was stored, what was counted, what stayed, and the order of the steps."""
    from src.zeitgeist import publication_commit

    _, events = _edition_setup(tmp_path, monkeypatch, switch="0")
    monkeypatch.setenv("ZEITGEIST_UNDERSTANDING_V1", understanding)
    store = _ArchiveStore(tmp_path, events)
    _seed_with_the_account(store)
    seen = SimpleNamespace(stored=[], counted=[], steps=[])

    def spy(owner, name, note):
        real = getattr(owner, name)

        def call(*args, **kwargs):
            result = real(*args, **kwargs)
            note(args, result)
            return result

        monkeypatch.setattr(owner, name, call)

    spy(pipeline, "analyze_seven_bucket_orbit", lambda args, result: seen.counted.extend(result.dominant_keywords))
    spy(pipeline, "select_and_render_pulse_assets", lambda args, result: seen.steps.append("drawn"))
    spy(pipeline, "_words_without_accounts", lambda args, result: seen.steps.append(list(args[0])))
    spy(publication_commit, "publish_bundle", lambda args, result: seen.stored.append(json.loads(json.dumps(args[1]))))
    analysis, _, _ = pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run(
        "2026-11-21", "blueprint", offline_demo=True)
    seen.kept = list(analysis.dominant_keywords)
    return seen


@pytest.mark.parametrize("account", [
    "quillhaven.spindlery", "quillhaven.spindlery.co", "quillhaven_spindlery_7", "the.quillhaven.spindlery",
    "quillhavenspindlery", "quill7haven.spindlery"], indirect=True)
def test_an_account_name_in_the_posts_reaches_no_public_file(tmp_path, monkeypatch, account):
    night = _night(tmp_path, monkeypatch)
    gone = [word for word in night.counted if word not in night.kept]
    # The plant worked: the night's own count holds most of the name, in one word or in several.
    assert len("".join(gone)) >= len("quillhavenspindlery")
    public = {path: (tmp_path / path).read_bytes().decode("utf-8", "ignore").lower()
              for path in _public_publication_paths(tmp_path) if (tmp_path / path).is_file()}
    assert {"README.md", "data/zeitgeist_state.json", "data/pulse_feed.json", "assets/daily_pulse.svg",
            "assets/pulse_manifest.json"} <= set(public)
    assert [(path, word) for path, text in public.items() for word in (*gone, "spindlery") if word in text] == []
    # The night keeps its other words in their order. Of the list, the public file holds the word of the day alone.
    assert len(night.kept) >= 3 and night.kept == [word for word in night.counted if word in night.kept]
    analysis = json.loads(public["data/zeitgeist_state.json"])["analysis"]
    assert analysis["dominant_keywords"] == [analysis["word_of_the_day"]]


def test_the_stored_state_has_no_name_so_a_later_rebuild_has_none(tmp_path, monkeypatch):
    """A vote or a game move writes the public file again from the stored state, by the export or the mirror."""
    night = _night(tmp_path, monkeypatch)
    [stored] = night.stored
    assert stored["analysis"]["dominant_keywords"] == night.kept
    mirror = tmp_path / "mirror"
    firestore = FirestoreStateStore(client=_RecordingFirestoreClient(), project_id="t", canonical_only=True,
                                    mirror_store=JsonFileStateStore(repo_root=mirror))
    firestore._mirror_projection("zeitgeist_state.json", stored)
    for text in (json.dumps(public_editorial_state(stored)), (mirror / "data/zeitgeist_state.json").read_text()):
        analysis = json.loads(text)["analysis"]
        assert analysis["dominant_keywords"] == [analysis["word_of_the_day"]]
        assert not any(part in text.lower() for part in PARTS)


def test_the_filter_runs_once_on_this_list_alone_and_after_the_artwork_is_drawn(tmp_path, monkeypatch):
    night = _night(tmp_path, monkeypatch)
    assert night.steps == ["drawn", night.counted]


def test_with_the_understanding_switch_off_the_list_is_as_it_was(tmp_path, monkeypatch):
    night = _night(tmp_path, monkeypatch, understanding="0")
    assert night.steps == ["drawn"] and night.kept == night.counted and set(PARTS) <= set(night.kept)


def _post(account, mentions=()):
    return SimpleNamespace(source_id="o3_ig_" + account, mentioned_handles=list(mentions), extra=None)


ALL = ("loom", "loomline", "river", "studio", "open-source", "tea")


@pytest.mark.parametrize("name, gone", [
    ("loomline", {"loom", "loomline"}),          # whole, as one word; the shorter word is inside it
    ("river.studio", {"river", "studio"}),       # whole, as its parts
    ("riverstudio", {"river", "studio"}),        # written as two words in the post
    ("the_river.studio.co", {"river", "studio"}),  # fillers and short parts are never counted
    ("river1984", {"river"}),                    # digits are never counted
    ("opensource", {"open-source"}),             # written with a hyphen in the post
    ("studioabc", {"studio"}),                   # six of nine letters: two thirds
    ("riverabc", set()),                         # five of eight letters: less than two thirds
    ("river.studio.abcdef", set()),              # eleven of seventeen letters: less than two thirds
    ("loomlineabcdef", set()),                   # eight of fourteen: a letter inside two words counts once
    ("river_river", {"river"}),                  # a word that stands in the name twice
    ("steam.tea", {"tea"}),                      # and one that also stands inside another part
    ("river.mill.house", set()),                 # one part alone is a word
    ("source", {"open-source"}),                 # a longer word that holds a whole name of six letters
    ("sourc", set()),                            # of five letters
    ("1984", set()),                             # no letters at all
])
@pytest.mark.parametrize("mentioned", [False, True])
def test_a_name_goes_whole_or_nearly_whole_and_every_other_word_stays_in_order(name, gone, mentioned):
    posts = [_post("zzz", [name]) if mentioned else _post(name)]
    assert pipeline._words_without_accounts(ALL, posts, "Selvedge") == tuple(w for w in ALL if w not in gone)


def test_the_word_of_the_day_is_left_when_nothing_is_or_when_the_comparison_fails(monkeypatch):
    assert pipeline._words_without_accounts(("loomline",), [_post("loomline")], "Selvedge") == ("Selvedge",)

    def broken(*args, **kwargs):
        raise RuntimeError("names broke")

    monkeypatch.setattr(pipeline, "item_handles", broken)
    assert pipeline._words_without_accounts(("loom", "tea"), [_post(ACCOUNT)], "Selvedge") == ("Selvedge",)


def test_the_filter_changes_nothing_that_is_chosen_or_drawn(tmp_path, monkeypatch):
    """What the Director is shown, the edition and the artwork are the same with the filter and without it."""
    seen = {}
    for name in ("with", "without"):
        with monkeypatch.context() as patch:
            if name == "without":
                patch.setattr(pipeline, "_words_without_accounts", lambda words, items, word: tuple(words))
            root = tmp_path / name
            client, events = _edition_setup(root, patch, switch="0")
            store = _ArchiveStore(root, events)
            _seed_with_the_account(store)
            told, _, _ = pipeline.ZeitgeistADKOrchestrator(root, state_store=store).run("2026-11-21", "blueprint", offline_demo=True)
            state = json.loads((root / "data/zeitgeist_state.json").read_text())
            entry = _untimed(state["published_pulse"])
            seen[name] = (client.prompts, entry, state["analysis"], state["visual_decision"],
                          [(root / "assets" / f).read_bytes() for f in (
                              "daily_pulse.svg", "daily_pulse_light.webp", "daily_pulse_dark.webp")])
            assert (set(PARTS) <= set(told.dominant_keywords)) is (name == "without")
    assert seen["with"] == seen["without"] and seen["with"][0]
