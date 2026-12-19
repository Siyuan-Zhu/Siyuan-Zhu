"""One whole night with an S1 photograph, with the listening page's switch off and on: the edition is the same."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import socket
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from scripts import build_readme
from src.sound import handover
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import listen_handover as H
from src.zeitgeist import visual_router
from tests.listen_records import IXID, night
from tests.test_evidence_archive import _ArchiveStore, _lines
from tests.test_run_record_wiring import SLATE, _edition_setup
from tests.test_understanding_pipeline import _reply

ALT = "A lamp in a window at dusk."
KEY = "fixture-key-1234"
LIVE = {name: "1" for name in (
    "ZEITGEIST_CHOSEN_GROUP_FIELDS", "ZEITGEIST_COPY_CAP", "ZEITGEIST_DROP_FALSE_FIELDS", "ZEITGEIST_EVIDENCE_ARCHIVE",
    "ZEITGEIST_INTERIM_GROUPING", "ZEITGEIST_LINKS", "ZEITGEIST_OWN_GROUP", "ZEITGEIST_REFLECTOR",
    "ZEITGEIST_RUN_RECORD", "ZEITGEIST_UNDATED_AS_BACKGROUND", "ZEITGEIST_UNDERSTANDING_V1")}
CLOCKS = {"written_at", "updated_at", "published_at", "started_at", "finished_at", "created_at", "recorded_at",
          "duration_seconds", "elapsed_seconds", "generated_at", "run_started_at"}


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the night never goes online")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def _picture(number, size):
    """A distinct photograph per number: a soft gradient with one darker block, so the layout has something to avoid."""
    y, x = np.mgrid[0:size[1], 0:size[0]]
    pixels = np.stack([(60 + number * 9 + x * 60 // size[0]) % 256, (90 + number * 5 + y * 70 // size[1]) % 256,
                       np.full(x.shape, 110 + number * 3)], axis=-1).astype(np.uint8)
    left = (number % 3) * size[0] // 3
    pixels[size[1] // 3:size[1] * 2 // 3, left:left + size[0] // 4] //= 3
    stream = io.BytesIO()
    Image.fromarray(pixels).save(stream, format="PNG")
    return stream.getvalue()


def _fake_photo_world(monkeypatch, raw_query):
    """Unsplash and the photo judge, faked at the edge; the photograph's address carries raw_query.

    As at Unsplash, a search result has no exif and its address a mark with the words that were searched for."""
    def found(photo_id):
        item = photo(photo_id, "ixid=" + base64.urlsafe_b64encode(b"3|0000|0|1|search|7|lantern||0").decode("ascii").rstrip("="))
        del item["exif"]
        return item

    def photo(photo_id, raw_query=raw_query):
        return {"id": photo_id, "urls": {"small": f"https://images.unsplash.com/{photo_id}_small",
                                         "raw": f"https://images.unsplash.com/photo-{photo_id[3:]:0>13}-0123456789ab?{raw_query}"},
                "links": {"html": f"https://unsplash.com/photos/{photo_id}",
                          "download_location": f"https://api.unsplash.com/photos/{photo_id}/download"},
                "user": {"name": "Example Photographer", "links": {"html": "https://unsplash.com/@example"}},
                "exif": {"make": "Example", "model": "Camera"}, "description": f"Photo {photo_id}", "alt_description": ALT}

    def get(client, url, *, params=None, **kwargs):
        if url.endswith("/search/photos"):
            number = sum(map(ord, params["query"])) % 50
            return SimpleNamespace(status_code=200, json=lambda: {"results": [found(f"pic{number + i:05d}") for i in range(6)]})
        if "images.unsplash.com" in url:
            number = int(re.search("(?:pic|photo-)([0-9]+)", url)[1])
            return SimpleNamespace(status_code=200, content=_picture(number, (2400, 1600) if "/photo-" in url else (400, 267)))
        return SimpleNamespace(status_code=200, json=lambda: photo(url.rsplit("/", 1)[-1]))

    def judge(**kwargs):
        count = len([part for part in kwargs["contents"] if not isinstance(part, str)])
        rows = [{"index": i, "semantic_alignment": round(.70 + (i * 7 % count) * .02, 2), "compositional_clarity": round(.95 - i * .01, 2),
                 "editorial_memorability": round(.80 + (i * 5 % count) * .015, 3), "safety_pass": i != 2} for i in range(count)]
        return SimpleNamespace(text=json.dumps({"candidates": rows}), candidates=[])

    monkeypatch.setattr("httpx.Client.get", get)
    monkeypatch.setattr("google.genai.Client", lambda **kwargs: SimpleNamespace(models=SimpleNamespace(generate_content=judge)))
    monkeypatch.setattr(visual_router, "guard_genai_client", lambda client, **kwargs: client)
    real = pipeline.select_and_render_pulse_assets

    def render(*args, **kwargs):
        with monkeypatch.context() as live:
            for name, value in (("ZEITGEIST_LIVE_LLM", "1"), ("ZEITGEIST_LIVE_UNSPLASH", "1"), ("ZEITGEIST_OFFLINE_DEMO", "0"),
                                ("UNSPLASH_ACCESS_KEY", KEY), ("GEMINI_API_KEY", "fixture")):
                live.setenv(name, value)
            return real(*args, **{**kwargs, "offline_demo": False})

    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)


def _seed_full_night(store):
    """150 posts in 14 groups of 2 to 7 and singles, from many sources, ages 1 h to 12 days."""
    from src.zeitgeist.collectors import embed_missing_items

    tiers = ["O1", "O2", "O3", "M1", "M2", "M3"]
    rows, vectors, n = [], [], 0
    for group, size in enumerate([7, 6, 5, 5, 4, 4, 3, 3, 3, 3, 2, 2, 2, 2] + [1] * 99):
        for member in range(size):
            tier = tiers[(group + member * (group % 3)) % 6]
            orbit = tier.startswith("O")
            hours = [2, 9, 20, 30, 50, 70, 100, 200, 290][(group * 2 + member) % 9] if orbit else [2, 9, 20, 30, 50, 70, 90][(group + member) % 7]
            at = (np.datetime64("2026-11-21T10:00:00") - np.timedelta64(hours, "h")).item().isoformat() + "+00:00"
            rows.append({"url_hash": f"full{n}", "source_id": f"{tier.lower()}_src_{(group * 5 + member) % 23}",
                         "bucket": "ORBIT" if orbit else "MACRO", "tier": tier, "origin": "curated_O1_O3" if orbit else "curated_M1_M3",
                         "title": f"Topic {group} view {member}", "summary": f"Post {n} about topic {group}",
                         "caption": f"Caption {n} topic {group}", "url": f"https://example.invalid/full/{n}",
                         "published_at": at, "fetched_at": "2026-11-21T09:30:00+00:00"})
            vectors.append((group, member))
            n += 1
    embedded = embed_missing_items(rows, client=None)
    for row, (group, member) in zip(embedded, vectors):
        vector = np.zeros(len(row["embedding_f16"]) // 2, dtype=np.float16)
        vector[group], vector[200 + member] = 0.97, 0.24
        row["embedding_f16"] = vector.tobytes()
        row["embedding_f16_b64"] = base64.b64encode(vector.tobytes()).decode("ascii")
    for day in {row["published_at"][:10] for row in rows} | {"2026-11-21"}:
        store.save_ingestion_cache_day(day, {row["url_hash"]: row for row in embedded if row["published_at"][:10] == day})


def _stable(value):
    if isinstance(value, dict):
        return {key: _stable(item) for key, item in value.items() if key not in CLOCKS}
    if isinstance(value, list):
        return [_stable(item) for item in value]
    return value


def _night(root, monkeypatch, capsys, switch, raw_query=f"ixid={IXID}"):
    """Run one S1 photograph night; what it left, with the clock readings taken out."""
    root.mkdir()
    with monkeypatch.context() as patch:
        for name, value in LIVE.items():
            patch.setenv(name, value)
        patch.setenv("UNSPLASH_ACCESS_KEY", KEY)  # in a real run the key is set for the whole night
        if switch is None:
            patch.delenv(H.ENV, raising=False)
        else:
            patch.setenv(H.ENV, switch)
        (root / "assets").mkdir()
        (root / "assets/edition_look.json").write_text(json.dumps({"look": "s1", "director": True, "lettering": "v2+rotate"}))
        client, events = _edition_setup(root, patch, switch="1")
        client.replies = [_reply(selected_cluster_id="cluster_0", candidate_words=SLATE)]
        store = _ArchiveStore(root, events)
        _seed_full_night(store)
        _fake_photo_world(patch, raw_query)
        analysis, decision, _ = pipeline.ZeitgeistADKOrchestrator(root, state_store=store).run("2026-11-21", "photo", offline_demo=True)
    out = capsys.readouterr()
    build_readme.build_all_readmes(root, "example/example", state_store=store)
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            raw = path.read_bytes()
            if path.suffix == ".json":
                raw = json.dumps(_stable(json.loads(raw)), sort_keys=True).encode()
            files[str(path.relative_to(root))] = hashlib.sha256(raw.replace(str(root).encode(), b"")).hexdigest()
    kept = [(name, _stable({k: v for k, v in document.items() if k != "switches"})) for name, document in store.records
            if not name.startswith("listen:")]
    return SimpleNamespace(
        result=(analysis.word_of_the_day, analysis.explanation_phrase, decision.selected_mode), files=files, records=kept,
        listen=[document for name, document in store.records if name.startswith("listen:")], lines=[re.sub(r"bytes=[0-9]+", "bytes=N", line) for line in _lines(out.out)],
        errors=_lines(out.err), state=_stable(store.load_pulse_state()), feed=_stable(json.loads((root / "data/pulse_feed.json").read_text())))


def _same_edition(first, second):
    assert (first.result, first.files, first.records, first.errors, first.state, first.feed) == (
        second.result, second.files, second.records, second.errors, second.state, second.feed)


def _listen_lines(night_run):
    return [line for line in night_run.lines if line.startswith("listen_page=")]


def test_the_switch_on_leaves_the_edition_as_it_was_and_says_ready(tmp_path, monkeypatch, capsys):
    off = _night(tmp_path / "off", monkeypatch, capsys, None)
    on = _night(tmp_path / "on", monkeypatch, capsys, "1")
    _same_edition(off, on)
    assert (_listen_lines(off), _listen_lines(on)) == ([], ["listen_page=ready"])
    assert [line for line in on.lines if not line.startswith("listen_page=")] == off.lines
    assert off.listen == [] and len(on.listen) == 1


def test_the_kept_half_is_this_nights_and_the_page_accepts_it(tmp_path, monkeypatch, capsys):
    on = _night(tmp_path / "on", monkeypatch, capsys, "1")
    [record] = on.listen
    half = record["half"]
    entry = on.feed["entries"][0]
    assert record["publication_id"] == entry["publication_id"] == on.state["published_pulse"]["publication_id"]
    joined = handover._build(None, entry["date"], half, entry, True) | {"plates": night()["plates"]}
    shown = handover.check_record(joined)
    assert (shown.word, shown.phrase) == on.result[:2] and shown.photographer == "Example Photographer"
    for private in (KEY, ALT, *on.result[:2], "Example Photographer", "@example", "pic0"):
        assert private not in json.dumps(record), private


def test_a_switch_of_zero_is_off(tmp_path, monkeypatch, capsys):
    off = _night(tmp_path / "off", monkeypatch, capsys, None)
    zero = _night(tmp_path / "zero", monkeypatch, capsys, "0")
    _same_edition(off, zero)
    assert zero.listen == [] and _listen_lines(zero) == []


def test_an_address_holding_the_access_key_gives_no_half(tmp_path, monkeypatch, capsys):
    off = _night(tmp_path / "off", monkeypatch, capsys, None, raw_query=f"ixid={IXID}&client_id={KEY}")
    on = _night(tmp_path / "on", monkeypatch, capsys, "1", raw_query=f"ixid={IXID}&client_id={KEY}")
    _same_edition(off, on)
    assert _listen_lines(on) == ["listen_page=no_address"]
    assert KEY not in json.dumps(on.listen)
