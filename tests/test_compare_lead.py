"""The lead comparison: past nights asked again in a given order, through fakes. Invented posts only."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from scripts import compare_lead as cl
from src.state_store import InMemoryStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import evidence_archive, people, spend_guard
from src.zeitgeist import visual_router as vr
from src.zeitgeist.spend_guard import SpendBlocked

ROOT = Path(__file__).resolve().parents[1]
CONFIG = pipeline.load_orbit_config(ROOT / "config" / "orbit_sources.json")
DAY = "2026-12-01"
AS_IT_WAS = (1, 2, 3, 4, 5)
SECOND_FIRST = (2, 1, 3, 4, 5)
SUBJECTS = ("kiln", "tide", "loom", "orchard", "ferry", "quarry")


@pytest.fixture(autouse=True)
def _no_switches(monkeypatch):
    for name in [name for name in __import__("os").environ if name.startswith("ZEITGEIST_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", "gemini-4-neon")
    monkeypatch.setenv("ZEITGEIST_JUDGE_MODEL", "gemini-4-neon")


def _night_parts():
    rows, groups = [], []
    for rank, subject in enumerate(SUBJECTS, 1):
        hashes = []
        for n in (1, 2):
            hashes.append(f"{subject}{n}")
            rows.append({"url_hash": f"{subject}{n}", "source_id": f"m1_writer_{subject}{n}", "tier": "M1",
                         "bucket": "MACRO", "title": f"An invented note about the {subject}, part {n}",
                         "summary": f"Invented summary {n} on the {subject}.", "url": f"https://example.test/{subject}/{n}",
                         "published_at": f"{DAY}T0{n}:00:00+00:00", "weight": 1.0})
        groups.append({"rank": rank, "cluster_id": f"cluster_{subject}", "cluster_keywords": [subject, "invented"],
                       "silhouette_score": 0.5, "w_recent": 2.0, "w_base_daily": 0.0, "breakout_surge": 1.0,
                       "velocity": 2.0, "orbit_resonance": 1.0, "s_intra": 0.9, "unique_sources_count": 2,
                       "unique_sources": [f"m1_writer_{subject}1", f"m1_writer_{subject}2"],
                       "commission_score": 7.0 - rank, "item_count": 2, "item_hashes": hashes})
    return rows, groups


def _store(*, request=None, drop_post=None, shown=AS_IT_WAS):
    store = InMemoryStateStore()
    run_id = f"daily_run:{DAY}:77:1"
    written = f"{DAY}T06:00:00+00:00"
    store.save_run_record(run_id, {"kind": "daily_run", "date": DAY, "run_id": run_id, "written_at": written})
    rows, groups = _night_parts()
    if request is None:
        night = cl.Night(DAY, written, groups, {row["url_hash"]: (i, row) for i, row in enumerate(rows)}, ["Ember"], "")
        request = pipeline._build_packet_director_prompt(cl.themes(night, shown), ["Ember"], None, written, slate=True)
    attempt = {"pass": "main", "attempt": 1, "packet": True, "request_text": request, "reply_text": "{}"}
    rows = [row for row in rows if row["url_hash"] != drop_post]
    documents = evidence_archive.archive_documents(
        date_iso=DAY, run_id=run_id, now_utc=__import__("datetime").datetime.fromisoformat(written),
        parts={"groups": groups, "intake_rows": rows, "director_attempts": [attempt]},
        extra={} if shown == AS_IT_WAS else {"shown_ranks": list(shown)})
    evidence_archive.write_archive(store, documents)
    return store


def _loaded(store):
    return cl.load_night(store, DAY, dict(cl.nights(store))[DAY])


def test_a_night_on_which_the_rule_changed_the_five_is_still_faithful():
    night = _loaded(_store(shown=(2, 3, 4, 5, 6)))
    assert night.shown == (2, 3, 4, 5, 6) and cl.faithful(night)


def test_a_night_without_shown_ranks_is_as_before():
    night = _loaded(_store())
    assert night.shown == AS_IT_WAS and cl.faithful(night)


def test_a_request_that_does_not_match_the_shown_themes_is_not_faithful():
    night = _loaded(_store(shown=(2, 3, 4, 5, 6)))
    assert not cl.faithful(cl.dataclasses.replace(night, shown=AS_IT_WAS))


def _reply(prompt, _n=0):
    first = re.search(r"- Cluster (cluster_[a-z]+):", prompt).group(1)
    return json.dumps({
        "selected_cluster_id": first, "word": "Lantern", "gloss": "A small light kept going",
        "commissioned_thesis": "An invented thesis about waiting.", "visual_anchor": "a lamp on a sill",
        "unsplash_queries": ["lamp on sill", "window at dusk", "kept flame"],
        "imagen_commission_prompt": "a lamp", "palette_hex": ["#101010"] * 5})


class Usage:
    prompt_token_count, total_token_count = 1_000, 2_000     # 0.018 dollars at the fake guard's rates


class Reply:
    def __init__(self, text, usage=None):
        self.text = text
        self.usage_metadata = usage


class FakeModels:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        result = self.answer(kwargs["contents"], len(self.calls))
        if isinstance(result, BaseException):
            raise result
        return result if isinstance(result, Reply) else Reply(result)

    def count_tokens(self, **kwargs):
        raise AssertionError("the fake guard never counts")


class FakeClient:
    def __init__(self, answer=_reply):
        self.models = FakeModels(answer)


class FakeGuard:
    """What guard_genai_client uses of a guard: each call reserves the cost; after block_after calls it refuses."""

    automatic_accounting_enabled = False

    def __init__(self, cost="0.10", block_after=None, costs=()):
        self.cost, self.block_after, self.dispatched, self.costs = cost, block_after, 0, list(costs)

    def bounded_genai_request(self, operation, kwargs, **_):
        return kwargs

    def counted_genai_admission(self, operation, bounded, count_tokens):
        return {"maximum": self.costs.pop(0) if self.costs else self.cost, "reference": "ref",
                "input_token_usd_per_million": "3", "output_token_usd_per_million": "15"}

    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        if self.block_after is not None and self.dispatched >= self.block_after:
            raise SpendBlocked("invented refusal")
        self.dispatched += 1
        return fn()


class Plate:
    attribution = {"photo_id": "invented1", "photographer_name": "An Invented Name", "raw_crop_url": "https://example.test/p",
                   "exif": {"iso": 200}, "media_provenance": {"tags": [["nested"], ["lists"]]}, "download_location": "x"}
    curatorial_archetype, text_quadrant, palette_hex = "POETIC_CINEMA", "upper_left", ["#101010"] * 5
    composite_critic_score, semantic_alignment_score = 0.8, 0.7


def _judge(batches=2, judge=None, published=Plate):
    """A photo path that judges the way visual_router does: through the wrapper that module holds."""
    judge = judge or FakeClient(lambda prompt, n: "{}")

    def photo(commission, day, judge_model, history):
        client = vr.guard_genai_client(judge, credential_key="invented")
        for _ in range(batches):
            client.models.generate_content(model=judge_model, contents="nine invented photos")
        row = {"photo_id": "invented1", "semantic_alignment": 0.7, "compositional_clarity": 0.6,
               "editorial_memorability": 0.5, "composite_score": 0.8, "safety_pass": True, "thumbnail": b"x"}
        return published, [row]

    return photo


def _run(store, plan=((DAY, AS_IT_WAS), (DAY, SECOND_FIRST)), *, client=None, guard=None, max_usd="5", photo=None):
    """Never the real photo path: it would search the network."""
    return cl.run_plan(store, client or FakeClient(), guard or FakeGuard(), list(plan), max_usd=Decimal(max_usd),
                       config=CONFIG, photo=photo or _judge())


def _stored(store):
    """By order; an order shown with scores of its own is under (order, scores)."""
    return {(tuple(r["order"]), tuple(r["shown_scores"])) if "shown_scores" in r else tuple(r["order"]): r
            for r in store.load_run_records(kind=cl.KIND, limit=100)}


@pytest.mark.parametrize("text,orders", [
    (f"{DAY}=1.2.3.4.5", 1), (f"{DAY}=1.2.3.4.5,{DAY}=2.1.3.4.5", 2), (f"{DAY}=1.2.3.4.5 {DAY}=1.2.3.4.5", 1),
    ("", None), (f"{DAY}=1.2.3.4", None), (f"{DAY}=1.1.3.4.5", None), (f"{DAY}=0.1.2.3.4", None),
    ("2026-13-01=1.2.3.4.5", None), (f"{DAY}=a.b.c.d.e", None), (f"{DAY}", None),
    (",".join(f"{DAY}={n}.{n + 1}.{n + 2}.{n + 3}.{n + 4}" for n in range(1, cl.MAX_ORDERS + 2)), None),
])
def test_a_plan_is_nights_and_five_positions_or_nothing(text, orders):
    plan = cl.parse_plan(text)
    assert (plan is None) if orders is None else (len(plan) == orders)


def test_each_order_shows_the_director_its_first_theme_first_and_is_stored():
    store, client = _store(), FakeClient()
    counts = _run(store, client=client)
    assert counts == {"orders": 2, "asked": 2, "stored": 2, "skipped": 0, "stopped": 0, "calls": 6}
    first_shown = [re.search(r"- Cluster (cluster_[a-z]+):", call["contents"]).group(1) for call in client.models.calls]
    assert first_shown == ["cluster_kiln", "cluster_tide"]
    stored = _stored(store)
    assert {order: r["chosen_position"] for order, r in stored.items()} == {AS_IT_WAS: 1, SECOND_FIRST: 2}
    record = stored[SECOND_FIRST]
    assert (record["status"], record["word"], record["kind"], record["date"]) == ("ok", "Lantern", cl.KIND, DAY)
    assert record["photo"]["photo_id"] == "invented1" and record["photos_scored"] == 1
    assert record["photo"]["raw_crop_url"] == "https://example.test/p" and record["photo"]["archetype"] == "POETIC_CINEMA"
    assert set(record["photo"]) == {*cl.PHOTO_KEPT, "archetype", "text_quadrant", "palette_hex", "composite_score",
                                    "semantic_alignment"}
    assert "thumbnail" not in record["photos"][0] and Decimal(record["cost_usd"]) == Decimal("0.30")


def test_the_night_as_it_was_sends_the_archived_request():
    store, client = _store(), FakeClient()
    _run(store, plan=[(DAY, AS_IT_WAS)], client=client)
    assert client.models.calls[0]["contents"] == cl.load_night(store, DAY, dict(cl.nights(store))[DAY]).request


SCORES = (42, 31, 0, 0, 0)


@pytest.mark.parametrize("text,entry", [
    (f"{DAY}=2.1.3.4.5@42.31.0.0.0", (DAY, SECOND_FIRST, SCORES)),
    (f"{DAY}=2.1.3.4.5@42.31.0.0", None), (f"{DAY}=2.1.3.4.5@42.31.0.0.-1", None), (f"{DAY}=2.1.3.4.5@a.b.c.d.e", None),
    (f"{DAY}=2.1.3.4.5@", None), (f"{DAY}=2.1.3.4.5@1.2.3.4.5@1.2.3.4.5", None), (f"{DAY}=2.1.3.4.5@0.42.0.31.0.0", None),
    (f"{DAY}=2.1.3.4.5@100001.0.0.0.0", None),
])
def test_an_order_may_carry_the_five_scores_to_show_in_hundredths(text, entry):
    plan = cl.parse_plan(text)
    assert plan == ([entry] if entry else None)


def test_the_same_order_with_and_without_scores_is_two_entries_with_two_ids():
    plan = cl.parse_plan(f"{DAY}=2.1.3.4.5,{DAY}=2.1.3.4.5@42.31.0.0.0,{DAY}=2.1.3.4.5@42.31.0.0.0")
    assert plan == [(DAY, SECOND_FIRST), (DAY, SECOND_FIRST, SCORES)]
    assert cl.run_id(DAY, SECOND_FIRST) != cl.run_id(DAY, SECOND_FIRST, SCORES)
    assert cl.run_id(DAY, SECOND_FIRST, SCORES) != cl.run_id(DAY, SECOND_FIRST, (42, 30, 0, 0, 0))


def test_an_order_with_scores_shows_them_where_the_ranking_score_was_and_nothing_else_changes():
    client, store = FakeClient(), _store()
    counts = _run(store, plan=[(DAY, AS_IT_WAS), (DAY, SECOND_FIRST), (DAY, SECOND_FIRST, SCORES)], client=client)
    assert (counts["asked"], counts["stored"]) == (3, 3)
    as_it_was, plain, scored = (call["contents"] for call in client.models.calls)
    lines = lambda text: [line for line in text.split("\n") if line.startswith("- Cluster ")]
    assert [line.split("commission_score=")[1].split(",")[0] for line in lines(scored)] == ["0.42", "0.31", "0.00", "0.00", "0.00"]
    cut = lambda line: line.split("commission_score=")[0] + line.split("commission_score=")[1].split(",", 1)[1]
    assert [cut(line) for line in lines(scored)] == [cut(line) for line in lines(plain)]
    rest = lambda text: [line for line in text.split("\n") if not line.startswith("- Cluster ")]
    assert rest(scored) == rest(plain) == rest(as_it_was)
    stored = _stored(store)
    assert stored[(SECOND_FIRST, SCORES)]["shown_scores"] == list(SCORES) and "shown_scores" not in stored[SECOND_FIRST]
    assert stored[(SECOND_FIRST, SCORES)]["archived_scores"] == stored[SECOND_FIRST]["archived_scores"] == [5.0, 6.0, 4.0, 3.0, 2.0]
    assert stored[(SECOND_FIRST, SCORES)]["chosen_position"] == 2


def test_a_stored_order_with_scores_is_not_asked_again_and_leaves_the_plain_one_alone():
    store = _store()
    _run(store, plan=[(DAY, SECOND_FIRST)])
    client = FakeClient()
    counts = _run(store, plan=[(DAY, SECOND_FIRST), (DAY, SECOND_FIRST, SCORES), (DAY, SECOND_FIRST, SCORES)], client=client)
    assert (counts["asked"], counts["stored"]) == (1, 3) and len(_stored(store)) == 2


def test_a_stored_order_is_never_asked_again():
    store = _store()
    _run(store)
    again = FakeClient()
    assert _run(store, client=again)["calls"] == 0 and again.models.calls == []


def test_a_night_whose_request_cannot_be_rebuilt_is_not_asked():
    client = FakeClient()
    counts = _run(_store(request="Another night's request.\nForbidden 30-day history words: [Ember]\n"), client=client)
    assert (counts["skipped"], counts["asked"], counts["calls"]) == (2, 0, 0) and client.models.calls == []


def test_a_position_the_night_does_not_have_is_skipped():
    assert _run(_store(), plan=[(DAY, (1, 2, 3, 4, 9))])["skipped"] == 1


def test_photo_judging_counts_against_the_cap_and_stops_the_run():
    store, judge = _store(), FakeClient(lambda prompt, n: "{}")
    counts = _run(store, max_usd="0.45", photo=_judge(batches=9, judge=judge))
    assert (counts["stopped"], counts["calls"], len(judge.models.calls)) == (cl.STOP_CAP, 4, 3)
    assert _stored(store)[AS_IT_WAS]["status"] == "photo_stopped" and SECOND_FIRST not in _stored(store)


def test_once_the_cap_is_reached_not_even_a_cheaper_call_is_made():
    """The pipeline hands a failed call to a cheaper model; the cap must not let that one through."""
    judge, refused = FakeClient(lambda prompt, n: "{}"), []

    def photo(commission, day, judge_model, history):
        client = vr.guard_genai_client(judge, credential_key="invented")
        for _ in range(2):
            try:
                client.models.generate_content(model=judge_model, contents="nine invented photos")
            except Exception as error:
                refused.append(type(error).__name__)
        return None, []

    store = _store()
    counts = _run(store, plan=[(DAY, AS_IT_WAS)], guard=FakeGuard(costs=["0.10", "0.50", "0.01"]), max_usd="0.45",
                  photo=photo)
    assert (counts["stopped"], counts["calls"], judge.models.calls) == (cl.STOP_CAP, 1, [])
    assert refused == ["CapReached", "CapReached"]
    assert _stored(store)[AS_IT_WAS]["status"] == "photo_stopped"


def test_a_model_failure_ends_the_run_and_no_other_model_answers():
    """The pipeline would hand the Director's failed call to Flash and go on; one order may be lost, never the plan."""
    client = FakeClient(lambda prompt, n: RuntimeError("invented outage"))
    store = _store()
    counts = _run(store, client=client)
    assert (counts["stopped"], counts["asked"]) == (cl.STOP_MODEL, 1)
    assert [call["model"] for call in client.models.calls] == ["gemini-4-neon"]
    assert _stored(store)[AS_IT_WAS]["status"] == "stopped" and SECOND_FIRST not in _stored(store)


def _picture():
    from io import BytesIO

    from PIL import Image

    held = BytesIO()
    Image.new("RGB", (60, 40), "grey").save(held, "JPEG")
    return held.getvalue()


def _unsplash(monkeypatch, *, search=200, detail=200, found=3, mark=0.9):
    """The real photo path with a fake Unsplash and a fake judge; returns the searches made and the judge."""
    import httpx
    from google import genai

    for name in ("UNSPLASH_ACCESS_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "invented")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    monkeypatch.setenv("ZEITGEIST_LIVE_UNSPLASH", "1")
    searches, picture = [], _picture()

    def item(name):
        return {"id": name, "urls": {"raw": f"https://images.unsplash.com/{name}", "small": f"https://images.unsplash.com/{name}"},
                "links": {"download_location": f"https://api.unsplash.com/photos/{name}/download"},
                "exif": {"make": "Invented", "model": "Camera"},
                "user": {"name": "An Invented Name", "links": {"html": "https://unsplash.com/@invented"}}}

    def answer(request):
        if request.url.host == "images.unsplash.com":
            return httpx.Response(200, content=picture)
        if request.url.path.startswith("/search/"):
            searches.append(request.url.params["query"])
            return httpx.Response(search, json={"results": [item(f"invented{n}") for n in range(found)]})
        return httpx.Response(detail, json=item(request.url.path.rsplit("/", 1)[-1]))

    def verdicts(contents, _n):
        count = sum(isinstance(part, str) and part.startswith("Candidate index") for part in contents)
        return json.dumps({"candidates": [{"index": n, "semantic_alignment": mark, "compositional_clarity": mark,
                                           "editorial_memorability": mark, "safety_pass": True} for n in range(count)]})

    real, judge = httpx.Client, FakeClient(verdicts)
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: real(transport=httpx.MockTransport(answer), **kwargs))
    monkeypatch.setattr(genai, "Client", lambda **_: judge)
    return searches, judge


def _run_really(store, plan, client):
    return cl.run_plan(store, client, FakeGuard(), list(plan), max_usd=Decimal("5"), config=CONFIG)


def test_the_real_photo_path_stores_a_photo_and_asks_nobody_but_the_judge(monkeypatch):
    searches, judge = _unsplash(monkeypatch)
    store, client = _store(), FakeClient()
    counts = _run_really(store, [(DAY, AS_IT_WAS)], client)
    record = _stored(store)[AS_IT_WAS]
    assert (counts["stopped"], counts["calls"], record["status"]) == (0, 2, "ok") and record["photos_scored"] == 3
    assert record["photo"]["photo_id"].startswith("invented") and record["photo"]["raw_crop_url"]
    assert (len(client.models.calls), len(judge.models.calls)) == (1, 1)
    assert sorted(searches) == ["kept flame", "lamp on sill", "window at dusk"]


def test_a_refused_photo_search_ends_the_run_and_a_later_run_looks_for_the_photo_only(monkeypatch):
    with monkeypatch.context() as patch:
        _unsplash(patch, search=403)
        store, client = _store(), FakeClient()
        counts = _run_really(store, [(DAY, AS_IT_WAS), (DAY, SECOND_FIRST)], client)
    record = _stored(store)[AS_IT_WAS]
    assert (counts["stopped"], counts["asked"], len(client.models.calls)) == (cl.STOP_PHOTO, 1, 1)
    assert (record["status"], record["word"], record["photos_scored"]) == ("photo_failed:PhotoSearchUnavailable", "Lantern", 0)
    assert record["failure_detail"] == "Unsplash search unavailable"
    assert SECOND_FIRST not in _stored(store)

    searches, _ = _unsplash(monkeypatch)
    other = FakeClient(lambda prompt, n: _reply(prompt).replace("Lantern", "Another"))
    counts = _run_really(store, [(DAY, AS_IT_WAS)], other)
    again = _stored(store)[AS_IT_WAS]
    assert other.models.calls == [] and counts["calls"] == 1 and "failure_detail" not in again
    assert (again["status"], again["word"], again["chosen_position"], again["tries"]) == ("ok", "Lantern", 1, 2)
    assert Decimal(again["cost_usd"]) == Decimal(record["cost_usd"]) + Decimal("0.10")
    assert sorted(searches) == ["kept flame", "lamp on sill", "window at dusk"]


def test_a_search_refused_again_before_any_paid_call_leaves_the_record_as_it_was(monkeypatch):
    _unsplash(monkeypatch, search=403)
    store = _store()
    _run_really(store, [(DAY, AS_IT_WAS)], FakeClient())
    first = _stored(store)[AS_IT_WAS]
    assert _run_really(store, [(DAY, AS_IT_WAS)], FakeClient())["stopped"] == cl.STOP_PHOTO
    assert _stored(store)[AS_IT_WAS] == first


def test_photos_judged_and_none_passed_is_an_answer_and_is_not_asked_again(monkeypatch):
    _unsplash(monkeypatch, mark=0.2)
    store = _store()
    _run_really(store, [(DAY, AS_IT_WAS)], FakeClient())
    record = _stored(store)[AS_IT_WAS]
    assert (record["status"], record["photos_scored"]) == ("no_photo", 3)
    assert _run_really(store, [(DAY, AS_IT_WAS)], FakeClient())["asked"] == 0


def test_no_photo_found_at_all_is_not_taken_for_an_answer(monkeypatch):
    _unsplash(monkeypatch, found=0, detail=403)
    store = _store()
    assert _run_really(store, [(DAY, AS_IT_WAS)], FakeClient())["stopped"] == cl.STOP_PHOTO
    assert _stored(store)[AS_IT_WAS]["status"].startswith("photo_failed:")


def _ended_early(**changes):
    """A record as the first version of this command stored it, without the search words and the count of tries."""
    store = _store()
    _run(store, plan=[(DAY, AS_IT_WAS)])
    record = _stored(store)[AS_IT_WAS]
    for name in ("tries", "commission", "photo", "photos", "photos_scored", "packet_used", "chosen_mapped"):
        record.pop(name, None)
    store.save_run_record(record["run_id"], {**record, "status": "stopped", "cost_usd": "0.20", **changes})
    return store


def test_an_older_record_with_a_word_keeps_it_and_searches_with_its_own_words():
    store, client, seen = _ended_early(), FakeClient(), []

    def photo(commission, *rest):
        seen.append((commission.word, commission.unsplash_queries))
        return _judge()(commission, *rest)

    _run(store, plan=[(DAY, AS_IT_WAS)], client=client, photo=photo)
    assert client.models.calls == [] and seen == [("Lantern", ["a lamp on a sill", "Lantern", "A small light kept going"])]
    assert (_stored(store)[AS_IT_WAS]["status"], _stored(store)[AS_IT_WAS]["cost_usd"]) == ("ok", "0.40")


def test_a_later_try_the_guard_refuses_unsent_leaves_the_earlier_record_as_it_was():
    store = _ended_early()
    first = _stored(store)[AS_IT_WAS]
    assert _run(store, plan=[(DAY, AS_IT_WAS)], guard=FakeGuard(block_after=0))["stopped"] == cl.STOP_BLOCKED
    assert _stored(store)[AS_IT_WAS] == first


def test_an_order_that_ended_without_a_word_of_its_own_is_asked_whole_again():
    for lost in ({"word": None}, {"fallback": True}):
        client = FakeClient()
        store = _ended_early(**lost)
        _run(store, plan=[(DAY, AS_IT_WAS)], client=client)
        record = _stored(store)[AS_IT_WAS]
        assert len(client.models.calls) == 1 and (record["status"], record["word"], record["cost_usd"]) == ("ok", "Lantern", "0.50")


def test_an_order_is_tried_three_times_at_most():
    assert _run(_ended_early(tries=2), plan=[(DAY, AS_IT_WAS)])["asked"] == 1
    assert _run(_ended_early(tries=3), plan=[(DAY, AS_IT_WAS)])["asked"] == 0


def test_a_run_that_dies_while_photos_are_judged_leaves_the_word_behind():
    def dies(commission, day, judge_model, history):
        _judge(batches=1)(commission, day, judge_model, history)
        raise KeyboardInterrupt

    store = _store()
    with pytest.raises(KeyboardInterrupt):
        _run(store, plan=[(DAY, AS_IT_WAS)], photo=dies)
    record = _stored(store)[AS_IT_WAS]
    assert (record["status"], record["word"], record["cost_usd"]) == ("interrupted", "Lantern", "0.20")
    assert vr.guard_genai_client is spend_guard.guard_genai_client


@pytest.mark.parametrize("repair", ["0", "1"])
def test_an_id_that_was_not_shown_is_never_recorded_as_a_choice(monkeypatch, repair):
    monkeypatch.setenv("ZEITGEIST_CHOSEN_GROUP_FIELDS", repair)
    store = _store()
    _run(store, plan=[(DAY, SECOND_FIRST)],
         client=FakeClient(lambda prompt, n: json.dumps({**json.loads(_reply(prompt)), "selected_cluster_id": "cluster_nowhere"})))
    record = _stored(store)[SECOND_FIRST]
    assert record["word"] == "Lantern" and record["chosen_position"] is None


def test_a_night_archived_without_the_line_a_gemini_4_is_sent_is_not_asked():
    written = f"{DAY}T06:00:00+00:00"
    rows, groups = _night_parts()
    night = cl.Night(DAY, written, groups, {row["url_hash"]: (i, row) for i, row in enumerate(rows)}, ["Ember"], "")
    request = pipeline._build_packet_director_prompt(cl.themes(night, AS_IT_WAS), ["Ember"], None, written, slate=False)
    assert _run(_store(request=request), plan=[(DAY, AS_IT_WAS)])["skipped"] == 1


def test_no_order_starts_without_room_for_all_of_it():
    client = FakeClient()
    counts = _run(_store(), client=client, max_usd="0.34")
    assert (counts["stopped"], counts["asked"], client.models.calls) == (cl.STOP_CAP, 0, [])


def test_what_earlier_runs_spent_counts_toward_the_cap():
    store = _store()
    _run(store, plan=[(DAY, AS_IT_WAS)])
    assert _run(store, max_usd="0.60")["stopped"] == cl.STOP_CAP


def test_the_photo_paths_wrapper_is_put_back_even_when_the_photo_path_fails():
    def broken(*_):
        raise RuntimeError("invented")

    store = _store()
    counts = _run(store, plan=[(DAY, AS_IT_WAS)], photo=broken)
    assert vr.guard_genai_client is spend_guard.guard_genai_client
    assert counts["stopped"] == cl.STOP_PHOTO and _stored(store)[AS_IT_WAS]["status"] == "photo_failed:RuntimeError"


def test_the_photo_path_makes_its_clients_only_through_the_wrapper_the_cap_swaps():
    """If visual_router stops making its Gemini clients this way, the cap no longer sees them: change both together."""
    assert vr.guard_genai_client is spend_guard.guard_genai_client
    makes = [line for line in Path(vr.__file__).read_text(encoding="utf-8").splitlines() if "genai.Client(" in line]
    assert makes and all("guard_genai_client(genai.Client(" in line for line in makes)


def test_a_refusal_by_the_spend_guard_ends_the_run_and_keeps_what_was_paid():
    store = _store()
    counts = _run(store, guard=FakeGuard(block_after=1))
    assert (counts["stopped"], counts["calls"]) == (cl.STOP_BLOCKED, 1)
    record = _stored(store)[AS_IT_WAS]
    assert (record["status"], record["word"], record["cost_usd"]) == ("photo_blocked", "Lantern", "0.10")
    assert SECOND_FIRST not in _stored(store)


def test_a_director_call_the_guard_refuses_unsent_costs_nothing_and_leaves_no_record():
    store, client = _store(), FakeClient()
    counts = _run(store, client=client, guard=FakeGuard(block_after=0))
    assert (counts["stopped"], counts["calls"], client.models.calls) == (cl.STOP_BLOCKED, 0, []) and _stored(store) == {}
    assert _run(store)["stored"] == 2


def test_a_reply_settles_its_call_at_what_it_used():
    store = _store()
    _run(store, plan=[(DAY, AS_IT_WAS)], client=FakeClient(lambda prompt, n: Reply(_reply(prompt), Usage())),
         photo=_judge(batches=1, judge=FakeClient(lambda prompt, n: Reply("{}", Usage()))))
    assert Decimal(_stored(store)[AS_IT_WAS]["cost_usd"]) == Decimal("0.036")


def test_an_order_that_fails_before_any_paid_call_stores_nothing():
    store = _store(request=None, drop_post="quarry1")
    counts = _run(store, plan=[(DAY, (6, 1, 2, 3, 4))])
    assert (counts["asked"], counts["stored"], counts["calls"]) == (1, 0, 0) and _stored(store) == {}


def test_replies_that_cannot_be_read_end_the_run_before_any_photo():
    """After unreadable replies the pipeline turns to Flash, which this run does not admit."""
    store, judge = _store(), FakeClient(lambda prompt, n: "{}")
    counts = _run(store, plan=[(DAY, AS_IT_WAS)], client=FakeClient(lambda prompt, n: "not json"), photo=_judge(judge=judge))
    assert counts["stopped"] == cl.STOP_MODEL and judge.models.calls == []
    assert _stored(store)[AS_IT_WAS]["status"] == "stopped" and "photo" not in _stored(store)[AS_IT_WAS]


def test_a_record_that_cannot_be_stored_ends_the_run_before_the_call():
    store, client = _store(), FakeClient()
    store.save_run_record = lambda *_: (_ for _ in ()).throw(RuntimeError("invented"))
    counts = _run(store, client=client)
    assert (counts["stopped"], counts["calls"], client.models.calls) == (cl.STOP_UNSTORED, 0, [])


@pytest.mark.parametrize("argv,code", [
    (["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "9.01"], cl.REFUSE_CAP),
    (["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "0"], cl.REFUSE_CAP),
    (["--plan", f"{DAY}=1.2.3", "--max-usd", "1"], cl.REFUSE_PLAN),
    (["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "1"], cl.REFUSE_CLIENT),
])
def test_the_command_refuses_with_a_number_only(monkeypatch, capsys, argv, code):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert cl.main(argv) == 2 and capsys.readouterr().out == cl.REFUSED_LINE % code + "\n"


def test_the_command_refuses_a_director_that_is_not_gemini_4(monkeypatch, capsys):
    monkeypatch.setenv("ZEITGEIST_DIRECTOR_MODEL", "gemini-3.8-flash")
    monkeypatch.setattr(cl, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    assert cl.main(["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "1"]) == 2
    assert capsys.readouterr().out == cl.REFUSED_LINE % cl.REFUSE_MODEL + "\n"


def test_the_command_refuses_while_the_notice_instructions_are_on(monkeypatch, capsys):
    monkeypatch.setenv("ZEITGEIST_NOTICE", "1")
    monkeypatch.setattr(cl, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    assert cl.main(["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "1"]) == 2
    assert capsys.readouterr().out == cl.REFUSED_LINE % cl.REFUSE_NOTICE + "\n"


def test_an_error_prints_one_fixed_line_and_nothing_of_its_message(monkeypatch, capsys):
    def broken():
        raise RuntimeError("an invented private text")

    monkeypatch.setattr(cl, "_store", broken)
    monkeypatch.setattr(cl, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    assert cl.main(["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "1"]) == 3
    out = capsys.readouterr()
    assert (out.out, out.err) == (cl.FAILED_LINE + "\n", "")


def test_the_command_prints_counts_and_the_model_and_nothing_from_the_night(monkeypatch, capsys):
    store = _store()
    monkeypatch.setattr(cl, "_store", lambda: store)
    monkeypatch.setattr(cl, "_client_and_guard", lambda: (FakeClient(), FakeGuard()))
    monkeypatch.setattr(cl, "find_photo", _judge())
    assert cl.main(["--plan", f"{DAY}=1.2.3.4.5,{DAY}=2.1.3.4.5", "--max-usd", "5"]) == 0
    out = capsys.readouterr()
    assert re.fullmatch(r"\[compare_lead\] orders=2 asked=2 stored=2 skipped=0 stopped=0 calls=6 model=gemini-[a-z0-9.-]+\n",
                        out.out) and out.err == ""


# The people answer: kept in the stored answer with its switch on, absent with it off


PEOPLE_SAYS = "Invented sentence on what the people are going through."


def _people_reply(prompt, _n=0):
    return json.dumps({**json.loads(_reply(prompt)), "people": PEOPLE_SAYS, "people_posts": ["An invented note"]})


def test_with_the_people_switch_off_the_stored_answer_has_no_people_key(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    store = _store()
    _run(store, client=FakeClient(_people_reply))
    assert all("people" not in record for record in _stored(store).values())


def test_with_the_people_switch_on_the_stored_answer_keeps_the_answer(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    monkeypatch.setenv("ZEITGEIST_PEOPLE", "1")
    store = _store()
    _run(store, client=FakeClient(_people_reply))
    for record in _stored(store).values():
        assert record["people"]["status"] == "ok" and record["people"]["says"] == PEOPLE_SAYS
        assert record["people"]["found"] == 1 and record["word"] == "Lantern"


def test_a_later_try_keeps_the_people_answer_of_the_earlier_one():
    kept = cl._kept_answer({"word": "Lantern", "fallback": False, "people": {"status": "ok"}})
    assert kept["people"] == {"status": "ok"}


def test_nothing_of_the_answer_is_printed(monkeypatch, capsys):
    monkeypatch.setenv("ZEITGEIST_RUN_RECORD", "1")
    monkeypatch.setenv("ZEITGEIST_PEOPLE", "1")
    store = _store()
    monkeypatch.setattr(cl, "_store", lambda: store)
    monkeypatch.setattr(cl, "_client_and_guard", lambda: (FakeClient(_people_reply), FakeGuard()))
    monkeypatch.setattr(cl, "find_photo", _judge())
    assert cl.main(["--plan", f"{DAY}=1.2.3.4.5", "--max-usd", "5"]) == 0
    out = capsys.readouterr()
    assert re.fullmatch(r"\[compare_lead\] orders=1 asked=1 stored=1 skipped=0 stopped=0 calls=3 model=gemini-[a-z0-9.-]+\n",
                        out.out) and out.err == ""
    assert PEOPLE_SAYS not in out.out + out.err


def test_the_paid_people_answer_is_stored_with_the_record_switch_unset(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_PEOPLE", "1")
    store = _store()
    _run(store, client=FakeClient(_people_reply))
    assert [record["people"]["says"] for record in _stored(store).values()] == [PEOPLE_SAYS] * 2


def _archived_request():
    return cl.load_night(_store(), DAY, dict(cl.nights(_store()))[DAY]).request


def test_a_night_that_was_asked_the_people_question_is_still_faithful():
    store = _store(request=people.add(_archived_request()))
    night = cl.load_night(store, DAY, dict(cl.nights(store))[DAY])
    assert people.PARAGRAPH in night.request and cl.faithful(night) is True
    assert _run(store)["stored"] == 2


def test_only_the_known_paragraph_at_its_own_place_is_taken_out():
    plain = _archived_request()
    for request in (people.add(plain).replace("people", "persons", 1), people.PARAGRAPH + plain,
                    people.add(people.add(plain))):
        store = _store(request=request)
        assert cl.faithful(cl.load_night(store, DAY, dict(cl.nights(store))[DAY])) is False
