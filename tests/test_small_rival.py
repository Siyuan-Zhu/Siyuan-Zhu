"""The small edition as a private rival: a whole night from the stored posts to both pictures. Fakes only, no network."""
from __future__ import annotations

import dataclasses
import json
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from google.genai import types
from PIL import Image

from scripts import rival_run
from src.small_edition import library
from src.small_edition.night import small_edition
from src.zeitgeist import rival, spend_guard
from src.zeitgeist import model_choice as mc
from tests.test_hydrogen_admission_allowance import counter
from tests.test_neon_compatibility import NEON_MODEL, neon_guard
from tests.test_rival import ACCOUNT, DAY, LINE, SECRET, WORKFLOWS, _counted, _files, _Guard, _reply_of, _switches, night  # noqa: F401
from tests.test_small_edition import END, GOOD, _day

NAME = "small_edition"
WORDS = {"reading": "Steady hands across the day.", "word": "Tenor", "line": "What the day holds together.",
         "posts": [1, 2, 3], "searches": ["quiet harbor morning", "empty loom room", "hands at rest"]}


def _jpeg(size):
    out = BytesIO()
    Image.linear_gradient("L").resize(size).convert("RGB").save(out, format="JPEG")
    return out.getvalue()


def _photo(photo_id, **over):
    return {"id": photo_id, "urls": {"raw": f"https://images.unsplash.com/{photo_id}", "small": f"https://images.unsplash.com/{photo_id}?w=400"},
            "links": {"download_location": f"https://api.unsplash.com/photos/{photo_id}/download"},
            "user": {"name": "Made Up", "links": {"html": "https://unsplash.com/@made_up"}},
            "exif": {"make": "Made", "model": "Up", "exposure_time": "1/60", "aperture": "4", "focal_length": "35", "iso": 200}, **over}


class Unsplash:
    """The photo library's answers, and what was asked."""

    def __init__(self, fail=None):
        self.asked, self.fail = [], fail

    def __call__(self, request):
        self.asked.append(request)
        path = request.url.path
        if self.fail and self.fail in str(request.url):
            return httpx.Response(503)
        if request.url.host == "images.unsplash.com":
            return httpx.Response(200, content=_jpeg(size=(480, 320) if "w=400" in str(request.url) else (2400, 1600)))
        if path == "/search/photos":
            query, page = request.url.params["query"], request.url.params["page"]
            return httpx.Response(200, json={"results": [_photo(f"{query.split()[0]}{page}{n}") for n in range(3)]})
        return httpx.Response(200, json=_photo(path.rsplit("/", 1)[1]))


@pytest.fixture
def photos(monkeypatch):
    answers = Unsplash()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: httpx.MockTransport(answers).handle_request(request))
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "k")
    monkeypatch.setenv("ZEITGEIST_LIVE_UNSPLASH", "1")
    return answers


@pytest.fixture
def model(monkeypatch):
    """A scripted model behind the spend guard's own place, so that the night's limit counts its calls."""
    fake = SimpleNamespace(replies=[WORDS, {"best": [0], "safe": [0]}], asked=[])

    def wrap(client, guard=None, **kwargs):
        def generate_content(**call):
            guard.counted_genai_admission("generate_content:" + call["model"], call, None)
            fake.asked.append(call)
            reply = fake.replies.pop(0)
            return SimpleNamespace(text=json.dumps(reply), usage_metadata=_reply_of(1_000, 2_000).usage_metadata)
        return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))

    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(spend_guard, "guard_genai_client", wrap)
    monkeypatch.setattr(spend_guard, "get_spend_guard", lambda **kwargs: SimpleNamespace(
        counted_genai_admission=lambda *a, **k: _counted("0.10")))
    monkeypatch.setattr(rival_run.vr, "_art_director_plan", lambda *a, **k: None)
    return fake


@pytest.fixture
def with_photograph(night, monkeypatch):
    """The public night, as if its picture were a photograph: the fakes drew it."""
    real = rival_run.load_night
    monkeypatch.setattr(rival_run, "load_night", lambda *a: dataclasses.replace(
        real(*a), public={**real(*a).public, "visual_medium": "PHOTOGRAPHY"}))
    return night


def _run(night, **over):
    root, store, _ = night
    return rival_run.run_night(store, _Guard(), NAME, DAY, root=root, **{"max_usd": Decimal("1"), **over})


def test_a_whole_edition_is_made_from_every_post_and_nothing_public_changes(with_photograph, photos, model):
    root, store, _ = with_photograph
    before = _files(root)
    line, code = _run(with_photograph)
    assert LINE.fullmatch(line) and line == "[rival] kept=1 posts=5 left_out=0 calls=2 cost_usd=0.0220 reason=none" and code == 0
    assert _files(root) == before
    both = rival.pair(store, NAME, DAY).values()
    [mine] = [edition for edition in both if edition["word"] == "Tenor"]
    assert mine["sentence"] == WORDS["line"] and mine["credit"] == "Made Up" and mine["light"] and mine["dark"]
    assert SECRET in model.asked[0]["contents"], "the small edition reads every post of the day"


def test_the_record_says_what_the_word_rests_on_and_holds_no_post(with_photograph, photos, model):
    _run(with_photograph)
    [record] = rival.nights(with_photograph[1], NAME)
    assert record["word"] == "Tenor" and record["entry"]["word"] == "Tenor" and record["layout"]
    assert record["rests_on"] == [1, 2, 3] and len(record["shown_posts"]) >= 3
    assert record["models"]["director"] == model.asked[0]["model"]
    said = json.dumps(record)
    assert SECRET not in said and ACCOUNT not in said and "Seeded" not in said


def test_the_words_and_photographs_of_its_own_past_nights_are_not_used_again(with_photograph, photos, model, monkeypatch):
    _, store, _ = with_photograph
    past = {"date": "2026-11-20", "word": "Tenor", "artwork_url": "https://unsplash.com/photos/quiet10"}
    rival.fail(store, NAME, "2026-11-20", "x", {})
    store.save_run_record(rival.record_id(NAME, "2026-11-20"), {
        **store.load_run_record(rival.record_id(NAME, "2026-11-20")), "status": "kept", "entry": past})
    store.load_pulse_feed_history = lambda days: [{"date": DAY, "word": "Tonight"}, {"date": "2026-11-20", "word": "Theirs"}]
    model.replies = [WORDS, {**WORDS, "word": "Ballast"}, {"best": [0], "safe": [0]}]
    assert _run(with_photograph)[1] == 0
    assert "Tenor" in model.asked[0]["contents"] and "Tonight" not in model.asked[0]["contents"]
    [record, _] = rival.nights(store, NAME)
    assert record["word"] == "Ballast" and record["photo_id"] == "quiet11"


def test_the_photograph_and_the_layout_of_tonights_public_edition_are_free_to_be_used(with_photograph, photos, model, monkeypatch):
    root, store, _ = with_photograph
    feed = root / "data" / "pulse_feed.json"
    feed.write_text(json.dumps({"entries": [{"date": DAY, "word": "Tonight", "artwork_url": "https://unsplash.com/photos/quiet10"}]}))
    asked, real = [], rival_run.draw
    monkeypatch.setattr(rival_run, "draw", lambda *args: asked.append(args) or real(*args))
    store.load_pulse_state = lambda: {"date_iso": DAY, "archetype_history_30d": ["tonights", "before"]}
    assert _run(with_photograph)[1] == 0
    [record] = rival.nights(store, NAME)
    assert record["photo_id"] == "quiet10" and asked[0][3] == ["before"]


def test_a_public_drawing_ends_the_night_before_any_call(night, photos, model):  # noqa: F811
    line, code = _run(night)
    assert code == 3 and line.endswith("calls=0 cost_usd=0.0000 reason=OtherPicture")
    assert model.asked == [] and photos.asked == []


def test_a_night_whose_photographs_carry_nothing_has_no_edition(with_photograph, photos, model):
    model.replies = [WORDS, {"best": [], "safe": [0]}, {"best": [], "safe": [0]}]
    line, code = _run(with_photograph)
    assert code == 3 and line.endswith("calls=3 cost_usd=0.0330 reason=NoPhotograph")


def test_a_limit_met_in_the_last_step_ends_the_night_too(with_photograph, photos, model, monkeypatch):
    def direct(*args, **kwargs):  # the art director gives up quietly when a call is refused
        with pytest.raises(rival_run.CapReached):
            spend_guard.guard_genai_client(object(), credential_key="k").models.generate_content(model="other")

    monkeypatch.setattr(rival_run.vr, "edition_look_enabled", lambda root: True)
    monkeypatch.setattr(rival_run.vr, "_render_edition_look", direct)
    line, code = _run(with_photograph)
    assert code == 3 and line.endswith("reason=model") and rival.pair(with_photograph[1], NAME, DAY) is None


def test_the_models_are_the_nights_own(with_photograph, photos, model, monkeypatch):
    monkeypatch.setenv(mc.DIRECTOR_ENV, mc.HYDROGEN)
    monkeypatch.setenv(mc.JUDGE_ENV, mc.NEON)
    [public] = with_photograph[1].load_run_records(kind="daily_run")
    with_photograph[1].save_run_record(public["run_id"], {
        **public, "models": {**public["models"], "director": mc.HYDROGEN, "judge": mc.NEON}})
    active = []
    monkeypatch.setattr(rival_run.vr, "edition_look_enabled", lambda root: active.append(mc.active()))
    assert _run(with_photograph)[1] == 0
    assert [call["model"] for call in model.asked] == [mc.HYDROGEN, mc.NEON] and active[0].director == mc.HYDROGEN
    assert rival.nights(with_photograph[1], NAME)[0]["models"]["judge"] == mc.NEON


def test_the_workflow_offers_every_rival_and_makes_the_first_one_by_itself():
    text = (WORKFLOWS / "rival_run.yml").read_text(encoding="utf-8")
    assert f"options: [{', '.join(rival_run.RIVALS)}]" in text
    assert "{{ inputs.rival || vars.ZEITGEIST_RIVAL || 'feeds_only' }}" in text
    assert text.rstrip().endswith("run: python3 scripts/rival_run.py")


def test_both_requests_pass_the_real_spend_guard_and_are_settled():
    def answer(number, reply):
        return types.GenerateContentResponse(
            response_id=f"synthetic-{number}", model_version=NEON_MODEL,
            candidates=[{"content": {"parts": [{"text": json.dumps(reply)}], "role": "model"}, "finish_reason": "STOP"}],
            usage_metadata={"prompt_token_count": 1400, "candidates_token_count": 40, "thoughts_token_count": 300, "total_token_count": 1740})

    guard, replies = neon_guard(), [answer(1, GOOD), answer(2, {"best": [0], "safe": [0]})]
    raw = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **call: replies.pop(0), count_tokens=counter(1400)))
    asked = _library(Unsplash())
    made = small_edition(_day(), END, client=spend_guard.guard_genai_client(raw, guard), writer=NEON_MODEL, judge=NEON_MODEL,
                         used_words=[], used_photos=[], search=asked.search, evidence=asked.evidence)
    assert made.numbers()["photos_seen"] == 9 and replies == []
    assert [hold["status"] for hold in guard.ledger.document["reservations"].values()] == ["settled", "settled"]


# The photo library


def _library(answers):
    return library.Library("k", transport=httpx.MockTransport(answers))


def test_the_library_is_asked_for_safe_landscape_photographs_and_its_key_stays_with_it():
    answers = Unsplash()
    rows = _library(answers).search("quiet harbor", 2)
    assert [row["photo_id"] for row in rows] == ["quiet20", "quiet21", "quiet22"] and all(row["thumb_bytes"] for row in rows)
    asked = answers.asked[0].url.params
    assert (asked["orientation"], asked["content_filter"], asked["per_page"]) == ("landscape", "high", "3")
    for request in answers.asked:
        assert ("authorization" in request.headers) is (request.url.host == "api.unsplash.com")


def test_a_thumbnail_that_does_not_come_leaves_its_photograph_out_only():
    rows = _library(Unsplash(fail="quiet11?")).search("quiet harbor", 1)
    assert [bool(row["thumb_bytes"]) for row in rows] == [True, False, True]


def test_a_thumbnail_from_another_host_is_never_fetched():
    def answers(request):
        assert request.url.host == "api.unsplash.com"
        return httpx.Response(200, json={"results": [_photo("p", urls={"raw": "https://images.unsplash.com/p", "small": "https://example.invalid/p"})]})

    [row] = _library(answers).search("quiet harbor", 1)
    assert row["thumb_bytes"] == b""


def test_a_picture_that_is_too_slow_leaves_its_photograph_out_only():
    whole = Unsplash()

    def slow(request):
        if "quiet11?" in str(request.url):
            raise httpx.ReadTimeout("slow")
        return whole(request)

    assert [bool(row["thumb_bytes"]) for row in _library(slow).search("quiet harbor", 1)] == [True, False, True]


def test_a_search_without_an_answer_ends_the_night():
    with pytest.raises(library.LibraryUnavailable):
        _library(Unsplash(fail="search")).search("quiet harbor", 1)


def test_the_record_of_the_camera_is_read_for_that_photograph():
    row = {"photo_id": "p"}
    assert _library(Unsplash()).evidence(row)["classification"] == "PHOTOGRAPHY" and row["_source_detail"]["id"] == "p"
    assert _library(lambda request: httpx.Response(200, json=_photo("another"))).evidence({"photo_id": "p"}) is None
    assert _library(Unsplash(fail="/photos/p")).evidence({"photo_id": "p"}) is None
