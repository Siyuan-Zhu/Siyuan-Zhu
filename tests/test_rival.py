"""Private rival editions: made from the public night's own posts, kept privately, picked blind. Fakes only."""

from __future__ import annotations

import base64
import dataclasses
import json
import logging
import re
import sys
import threading
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import rival_run
from src.state_store import InMemoryStateStore, JsonFileStateStore
from src.zeitgeist import adk_pipeline as pipeline
from src.zeitgeist import embedding_migration as em
from src.zeitgeist import evidence_archive, rival, spend_guard
from src.zeitgeist import model_choice as mc
from src.zeitgeist import visual_router as vr
from src.zeitgeist.edition_execution import taken_down_id
from src.zeitgeist.collectors import embed_missing_items
from tests.test_run_record_wiring import SLATE, _edition_setup
from tests.test_understanding_pipeline import _reply

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
DAY, NEXT_DAY = "2026-11-21", "2026-11-22"
NAME = "feeds_only"
STAGE = {"prefer_visual_mode": "blueprint", "offline_demo": True}
LINE = re.compile(r"\[rival\] kept=[01] posts=\d+ left_out=\d+ calls=\d+ cost_usd=\d+\.\d{4} reason=[A-Za-z]+")
ACCOUNT, SECRET = "zq_private_account", "Zqprivate words of a person"


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    for name in ("ZEITGEIST_OWN_GROUP", "ZEITGEIST_REFLECTOR", "ZEITGEIST_RETURNING_LEAD", "ZEITGEIST_LINKS",
                 "ZEITGEIST_FAILED_NIGHT_ARCHIVE", "ZEITGEIST_ART_DIRECTOR_MODEL"):
        monkeypatch.delenv(name, raising=False)


def _rows(day=DAY):
    rows = [{
        "url_hash": f"feed{i}", "source_id": f"m1_seed_{i}", "bucket": "MACRO", "tier": "M1", "origin": "curated_M1_M3",
        "title": f"Seeded title {i}", "summary": f"Seeded summary {i} about looms and weaving",
        "url": f"https://example.invalid/seed/{i}", "published_at": f"{day}T09:00:00+00:00", "fetched_at": f"{day}T09:30:00+00:00",
    } for i in range(3)] + [{
        "url_hash": f"post{i}", "source_id": f"o3_ig_{ACCOUNT}", "bucket": "ORBIT", "tier": "O3", "origin": "curated_O1_O3",
        "title": SECRET, "summary": f"{SECRET} {i}", "url": f"https://example.invalid/p/{i}",
        "published_at": f"{day}T09:00:00+00:00", "fetched_at": f"{day}T09:30:00+00:00",
    } for i in range(2)]
    return {row["url_hash"]: {**row, "embedding_model": em.EMBED_2} for row in embed_missing_items(rows, client=None)}


def _calibration():
    return em.calibration_document(em.Calibration("accepted", DAY, 200, (0.99, 0.98, 0.97, 0.995), 4, 0.1, 5))


class _Guard:
    """A month's money: the ceiling, and what is already spent or reserved."""

    def __init__(self, ceiling="30", exposure="10"):
        self.month = {"cash_ceiling_usd": ceiling, "cash_exposure_usd": exposure}

    def snapshot(self):
        return self.month


@pytest.fixture
def night(tmp_path, monkeypatch):
    """A public edition made with fakes, its archive and record stored: (root, store, the Director's client)."""
    client, _ = _edition_setup(tmp_path, monkeypatch, switch="1")
    client.replies = [_reply(selected_cluster_id="cluster_0", candidate_words=SLATE)] * 4
    store = JsonFileStateStore(repo_root=tmp_path)
    store.save_calibration(em.CALIBRATION_DOCUMENT, _calibration())
    _public_night(tmp_path, store, DAY)
    monkeypatch.setenv(mc.EMBEDDING_ENV, em.EMBED_2)
    assert SECRET in client.prompts[0], "the public edition did read the private posts"
    client.prompts.clear()
    return tmp_path, store, client


def _public_night(root, store, day):
    """The public edition of a day, archived at 10:30: the engine stamps the real clock, long after these posts."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(evidence_archive.SWITCH_ENV, "1")
        store.save_ingestion_cache_day(day, _rows(day))
        pipeline.ZeitgeistADKOrchestrator(root, state_store=store).run(day, "blueprint", offline_demo=True)
    meta_id = dict(rival_run.nights(store))[day]
    store.save_evidence_archive_doc(meta_id, {**store.load_evidence_archive_doc(meta_id), "written_at": f"{day}T10:30:00+00:00"})


def _run(night, day=DAY, **over):
    root, store, _ = night
    options = {"guard": _Guard(), "max_usd": Decimal("1"), "stage": STAGE, **over}
    return rival_run.run_night(store, options.pop("guard"), NAME, day, root=root, **options)


def _public_records(store):
    """What the store holds of the public night itself."""
    [(_, meta_id)] = rival_run.nights(store)
    meta = store.load_evidence_archive_doc(meta_id)
    return json.dumps([store.load_run_records(kind="daily_run"), meta, *map(store.load_evidence_archive_doc, meta["chunk_ids"])],
                      sort_keys=True, default=str)


def _files(root):
    """Everything a commit or the public state could carry, by content."""
    private = ("data/evidence_archive", "data/run_records")
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and not str(path.relative_to(root)).startswith(private)}


def _staged(monkeypatch, before=lambda engine: None, after=lambda engine: None):
    """Do something just before and after the engine makes the rival."""
    real = pipeline.ZeitgeistADKOrchestrator._run_staged

    def staged(self, *args, **kwargs):
        before(self)
        made = real(self, *args, **kwargs)
        after(self)
        return made

    monkeypatch.setattr(pipeline.ZeitgeistADKOrchestrator, "_run_staged", staged)


def test_the_rival_reads_the_nights_feeds_without_instagram_and_changes_nothing_public(night):
    root, store, client = night
    before, stored = _files(root), _public_records(store)
    line, code = _run(night)
    assert _public_records(store) == stored
    assert code == 0 and LINE.fullmatch(line) and line.startswith("[rival] kept=1 posts=3 left_out=2 ")
    assert _files(root) == before
    [prompt] = client.prompts
    assert "Seeded title" in prompt and SECRET not in prompt and ACCOUNT not in prompt
    [record] = rival.nights(store, NAME)
    assert record["word"] == "Selvedge" and record["groups"] and record["models"]["embedding"] == em.EMBED_2
    assert SECRET not in json.dumps(record) and ACCOUNT not in json.dumps(record)
    assert [row["kind"] for row in store.load_run_records(kind="daily_run")] == ["daily_run"]


def test_a_stored_night_is_grouped_as_an_edition_is_at_the_clock_of_its_archive(night, monkeypatch):
    seen = []
    real = em.cluster_for_run
    monkeypatch.setattr(em, "cluster_for_run",
                        lambda items, run, **kw: seen.append((run, kw["now_utc"])) or real(items, run, **kw))
    assert _run(night)[1] == 0
    [(run, clock)] = seen
    assert run.mode == "migrated" and run.cutoffs is not None
    assert clock.isoformat() == f"{DAY}T10:30:00+00:00"


@pytest.mark.parametrize("sign, value", [("fallback", True), ("cutoffs", None)])
def test_an_edition_grouped_with_older_cutoffs_is_not_kept(night, monkeypatch, sign, value):
    _staged(monkeypatch, after=lambda engine: setattr(engine._run_record_inputs["embedding_run"], sign, value))
    line, code = _run(night)
    assert code == 3 and line.endswith("reason=RuntimeError")


def test_an_ordinary_run_that_collects_nothing_plans_no_grouping(tmp_path, monkeypatch):
    client, _ = _edition_setup(tmp_path, monkeypatch, switch="1")
    monkeypatch.setattr(em, "plan_embedding_run", lambda *a: pytest.fail("planned"))
    pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=JsonFileStateStore(repo_root=tmp_path)).run(
        DAY, "blueprint", offline_demo=True)


def test_both_editions_are_kept_as_seen_and_no_side_is_named(night):
    root, store, _ = night
    assert _run(night)[1] == 0
    both = rival.pair(store, NAME, DAY)
    assert list(both) == ["A", "B"]
    for edition in both.values():
        assert set(edition) == {"word", "sentence", "credit", "light", "dark"}
        assert base64.b64decode(edition["light"])[8:12] == base64.b64decode(edition["dark"])[8:12] == b"WEBP"
    public = base64.b64encode((root / rival.PLATES["light"]).read_bytes()).decode()
    assert public in {edition["light"] for edition in both.values()}


@pytest.mark.parametrize("spoil", [
    lambda mp: None,
    lambda mp: mp.setattr(pipeline, "commission_daily_zeitgeist", lambda *a, **k: 1 / 0),
], ids=["kept", "failed"])
def test_a_night_is_tried_once_whatever_became_of_it(night, monkeypatch, spoil):
    _, _, client = night
    spoil(monkeypatch)
    _run(night)
    client.prompts.clear()
    monkeypatch.setattr(rival_run, "make", lambda *a, **k: pytest.fail("asked again"))
    assert _run(night) == (rival_run.SKIPPED_LINE, 0)


def test_a_run_that_dies_after_paying_is_never_paid_for_again(night, monkeypatch):
    def die(engine):
        raise KeyboardInterrupt

    _staged(monkeypatch, after=die)
    with pytest.raises(KeyboardInterrupt):
        _run(night)
    assert [row["status"] for row in rival.nights(night[1], NAME)] == ["started"]
    assert _run(night) == (rival_run.SKIPPED_LINE, 0)
    assert rival.score(night[1], NAME)["failed"] == 1


def test_a_night_that_another_run_claims_first_is_left_to_it(night, monkeypatch):
    monkeypatch.setattr(rival, "start", lambda *a: False)
    assert _run(night) == (rival_run.SKIPPED_LINE, 0) and night[2].prompts == []


def _older_vectors(monkeypatch):
    """One of the night's allowed posts has a vector of the older model."""
    real = rival.load_parts

    def parts(*args):
        found = real(*args)
        found["intake_rows"][0]["embedding_model"] = em.EMBED_001
        assert found["intake_rows"][0]["bucket"] == "MACRO"
        return found

    monkeypatch.setattr(rival, "load_parts", parts)


@pytest.mark.parametrize("spoil, code", [
    (lambda root, store, mp: (root / rival.MANIFEST).write_text(json.dumps({"date": "2026-11-20"})), "checkout_of_another_night"),
    (lambda root, store, mp: mp.setattr(store, "load_evidence_archive_doc", lambda doc_id: None), "night_not_archived"),
    (lambda root, store, mp: store.save_calibration(em.CALIBRATION_DOCUMENT, {**_calibration(), "status": "rejected"}), "vectors_not_ready"),
    (lambda root, store, mp: mp.setenv(mc.EMBEDDING_ENV, em.EMBED_001), "vectors_not_ready"),
    (lambda root, store, mp: _older_vectors(mp), "vectors_not_ready"),
    (lambda root, store, mp: mp.setenv("ZEITGEIST_RUN_RECORD", "0"), "run_record_off"),
    (lambda root, store, mp: mp.setattr(rival, "start", lambda *a: None), "night_not_claimed"),
])
def test_a_night_that_cannot_be_compared_is_refused_before_any_call_and_leaves_no_record(night, monkeypatch, spoil, code):
    root, store, client = night
    spoil(root, store, monkeypatch)
    assert _run(night) == (rival_run.REFUSED_LINE % code, 2)
    assert client.prompts == [] and rival.nights(store, NAME) == []


# 21 November leaves nine public editions in the month, at 0.60 each, beside this night's limit of 1.
@pytest.mark.parametrize("exposure, fits", [("23.60", True), ("23.61", False)])
def test_a_rival_leaves_room_in_the_month_for_the_public_editions_still_to_come(night, exposure, fits):
    line, code = _run(night, guard=_Guard("30", exposure))
    assert (code == 0) is fits and (line == rival_run.REFUSED_LINE % "month_has_no_room") is not fits


def test_a_failed_night_is_stored_by_the_class_of_its_error_only(night, monkeypatch):
    def refuse(*args, **kwargs):
        raise ValueError(SECRET)

    monkeypatch.setattr(pipeline, "commission_daily_zeitgeist", refuse)
    line, code = _run(night)
    assert code == 3 and LINE.fullmatch(line) and line.endswith("reason=ValueError") and SECRET not in line
    [record] = rival.nights(night[1], NAME)
    assert record["status"] == "failed" and record["reason"] == "ValueError" and SECRET not in json.dumps(record)
    assert rival.pair(night[1], NAME, DAY) is None


def test_the_record_holds_what_the_night_cost(night, monkeypatch):
    _staged(monkeypatch, after=lambda engine: caps[0].admit("generate_content:" + mc.HYDROGEN, _counted("0.40")))
    caps = _caps(monkeypatch)
    line, _ = _run(night)
    [record] = rival.nights(night[1], NAME)
    assert (record["cost_usd"], record["calls"]) == ("0.40", 1) and "calls=1 cost_usd=0.4000" in line


@pytest.mark.parametrize("public, rivals, kept", [
    ("PHOTOGRAPHY", "BESPOKE_SVG", False), ("BESPOKE_SVG", "PHOTOGRAPHY", False),
    ("IMAGEN_3", "BESPOKE_SVG", False), ("BESPOKE_SVG", "BESPOKE_SVG", True), ("PHOTOGRAPHY", "PHOTOGRAPHY", True)])
def test_two_kinds_of_picture_are_not_compared(night, monkeypatch, public, rivals, kept):
    real = rival_run.load_night
    monkeypatch.setattr(rival_run, "load_night", lambda *a: dataclasses.replace(
        real(*a), public={**real(*a).public, "visual_medium": public}))
    _staged(monkeypatch, after=lambda engine: setattr(
        engine, "last_published_pulse", dataclasses.replace(engine.last_published_pulse, visual_medium=rivals, attribution={})))
    line, code = _run(night)
    assert (code == 0) is kept and line.endswith("reason=none" if kept else "reason=OtherPicture")


@pytest.mark.parametrize("change, code", [
    (lambda record: {**record, "models": {**record["models"], "fallback_fired": True}}, "public_on_spare_model"),
    (lambda record: {**record, "models": {**record["models"], "director": mc.FLASH}}, "public_on_other_models"),
    (lambda record: {**record, "models": {**record["models"], "judge": mc.HYDROGEN}}, "public_on_other_models"),
    (lambda record: {**record, "models": None}, "night_without_record")])
def test_a_public_night_on_a_spare_other_or_unknown_model_is_not_compared(night, change, code):
    _, store, client = night
    [public] = store.load_run_records(kind="daily_run")
    store.save_run_record(public["run_id"], change(public))
    assert _run(night) == (rival_run.REFUSED_LINE % code, 2) and client.prompts == []


def test_the_engine_is_given_the_rivals_own_past_nights(night, monkeypatch):
    _, store, _ = night
    past = {"status": "kept", "entry": {"date": "2026-11-20", "word": "Mine"}}
    rival.fail(store, NAME, "2026-11-20", "x", {})
    store.save_run_record(rival.record_id(NAME, "2026-11-20"), {
        **store.load_run_record(rival.record_id(NAME, "2026-11-20")), **past})
    store.load_pulse_feed_history = lambda days: [{"date": DAY, "word": "Tonight"}, {"date": "2026-11-20", "word": "Theirs"}]
    seen = []
    _staged(monkeypatch, before=lambda engine: seen.extend(engine._state_store.load_pulse_feed_history(30)))
    assert _run(night)[1] == 0
    assert [entry["word"] for entry in seen] == ["Mine"]


def test_a_rival_remembers_the_night_it_made_itself(night, monkeypatch):
    root, store, client = night
    public = []
    store.load_pulse_feed_history = lambda days: list(public)
    assert _run(night)[1] == 0
    public.append({"date": DAY, "word": "Theirs"})
    client.replies = [_reply(selected_cluster_id="cluster_0", candidate_words=SLATE, word="Plumbline",
                             gloss="A straight line to build by.")] * 4
    _public_night(root, store, NEXT_DAY)
    seen = []
    _staged(monkeypatch, before=lambda engine: seen.append(
        (engine._state_store.load_pulse_feed_history(30), engine._state_store.load_pulse_state()["archetype_history_30d"][0])))
    line, code = _run(night, NEXT_DAY)
    assert code == 0, line
    [([entry], layout)] = seen
    first = rival.nights(store, NAME)[1]
    assert entry == first["entry"] and entry["date"] == DAY and entry["artwork_title"] == first["word"]
    assert layout == first["layout"]
    assert rival.waiting(store, NAME) == [DAY, NEXT_DAY]


def test_a_rival_collects_nothing(night, monkeypatch):
    real, asked = pipeline.ZeitgeistADKOrchestrator._run_staged, []
    monkeypatch.setattr(pipeline.ZeitgeistADKOrchestrator, "_run_staged",
                        lambda self, *args, **kwargs: asked.append(kwargs["live_collect"]) or real(self, *args, **kwargs))
    assert _run(night)[1] == 0 and asked == [False]


# The store a rival sees


def _view(own=(), history=(), records=()):
    base = InMemoryStateStore()
    base.load_pulse_feed_history = lambda days=30: list(history)
    base.load_run_records = lambda *, kind=None, limit=50: list(records)
    return rival_run.NightStore(base, {}, own, DAY)


def test_a_rival_follows_its_own_past_nights_and_never_tonights_public_one():
    own = [{"date": "2026-11-22", "status": "kept", "entry": {"date": "2026-11-22", "word": "Later"}},
           {"date": "2026-11-20", "status": "kept", "entry": {"date": "2026-11-20", "word": "Mine"}},
           {"date": "2026-11-19", "status": "failed"}]
    view = _view(own, history=[{"date": "2026-11-22", "word": "Later"}, {"date": DAY, "word": "Tonight"},
                               {"date": "2026-11-20", "word": "Theirs"}, {"date": "2026-11-19", "word": "Older"}],
                 records=[{"date": "2026-11-20", "word": "Theirs"}, {"date": "2026-11-19", "word": "Older"}])
    assert [entry["word"] for entry in view.load_pulse_feed_history()] == ["Mine", "Older"]
    assert [row.get("word", "Mine") for row in view.load_run_records(kind="daily_run")] == ["Mine", "Older"]


def test_a_rival_sees_no_record_of_its_own_day_whatever_its_kind():
    records = [{"date": "2026-11-22", "kind": "pointer"}, {"date": DAY, "kind": "daily_run"}, {"date": "2026-11-20", "kind": "pointer"}]
    view = _view(records=records)
    assert view.load_run_records() == view.load_run_records(kind="daily_run") == records[2:]


def test_a_rival_looks_back_as_far_as_the_public_edition_did():
    history = [{"date": f"2026-{month:02d}-{day:02d}"} for month in (11, 10) for day in range(21 if month == 11 else 31, 0, -1)]
    view = _view()
    view._store.load_pulse_feed_history = lambda days=30: history[:days]
    looked = view.load_pulse_feed_history()
    assert len(looked) == 30 and looked[0]["date"] == "2026-11-20"


def test_a_rival_starts_from_the_page_layouts_before_tonight_and_then_from_its_own():
    own = [{"date": "2026-11-20", "status": "kept", "entry": {}, "layout": "mine"}]
    for date, nights, expected in ((DAY, (), ["b", "c"]), (DAY, own, ["mine", "c"]), ("2026-11-20", (), ["tonight", "b", "c"])):
        view = _view(nights)
        view._store.load_pulse_state = lambda: {"date_iso": date, "archetype_history_30d": ["tonight", "b", "c"]}
        assert view.load_pulse_state()["archetype_history_30d"] == expected


def test_the_public_pictures_never_pass_for_the_rivals(night, monkeypatch):
    def check(engine):
        assert not any((engine.repo_root / path).exists() for path in rival.PLATES.values())

    _staged(monkeypatch, before=check, after=lambda engine: (engine.repo_root / rival.PLATES["dark"]).unlink())
    line, code = _run(night)
    assert code == 3 and line.endswith("reason=FileNotFoundError") and rival.pair(night[1], NAME, DAY) is None


@pytest.mark.parametrize("write", ["save_pulse_state", "save_ingestion_cache_day", "save_calibration", "save_orbit_roster",
                                   "save_evidence_archive_doc", "set_needs_git_reconcile", "delete_run_record"])
def test_a_rival_cannot_write(write):
    with pytest.raises(PermissionError):
        getattr(_view(), write)


# The night's own limit


def _counted(maximum="0.40"):
    return {"maximum": maximum, "input_token_usd_per_million": "1", "output_token_usd_per_million": "10"}


def _reply_of(prompt, total):
    return SimpleNamespace(usage_metadata=SimpleNamespace(prompt_token_count=prompt, total_token_count=total))


def _caps(monkeypatch):
    """Every limit the run makes."""
    made, real = [], rival_run.NightCap
    monkeypatch.setattr(rival_run, "NightCap", lambda *args: made.append(real(*args)) or made[-1])
    return made


def test_only_the_nights_own_models_may_answer(night, monkeypatch):
    monkeypatch.setenv(mc.JUDGE_ENV, mc.HYDROGEN)
    [public] = night[1].load_run_records(kind="daily_run")
    night[1].save_run_record(public["run_id"], {**public, "models": {**public["models"], "judge": mc.HYDROGEN}})
    caps = _caps(monkeypatch)
    _run(night)
    assert caps[0].models == {mc.HYDROGEN, mc.NEON}


def test_a_rival_made_with_the_spare_model_is_not_kept(night, monkeypatch):
    _staged(monkeypatch, after=lambda engine: setattr(engine._run_record_inputs["run_models"], "fallback_fired", True))
    line, code = _run(night)
    assert code == 3 and line.endswith("reason=SpareModel")


def test_each_thread_settles_its_own_call():
    cap = rival_run.NightCap(Decimal("5"), ["m"])
    cap.admit("generate_content:m", _counted("0.40"))
    other = threading.Thread(target=lambda: cap.admit("generate_content:m", _counted("0.30")))
    other.start()
    other.join()
    cap.settle(_reply_of(10_000, 11_000))
    assert cap.spent == Decimal("0.32")


def test_a_call_that_could_pass_the_limit_is_never_made_and_ends_the_night():
    cap = rival_run.NightCap(Decimal("0.50"), ["m"])
    cap.admit("generate_content:m", _counted())
    cap.settle(_reply_of(10_000, 11_000))
    assert cap.spent == Decimal("0.02") and cap.calls == 1
    cap.admit("generate_content:m", _counted())
    for maximum in ("0.40", "0.01"):
        with pytest.raises(rival_run.CapReached):
            cap.admit("generate_content:m", _counted(maximum))
    assert cap.stopped == "money" and cap.calls == 2 and cap.spent == Decimal("0.42")


@pytest.mark.parametrize("operation, counted, why", [
    ("generate_content:other", _counted(), "model"), ("generate_content:m", _counted(None), "money")])
def test_another_model_or_a_call_without_a_price_ends_the_night(operation, counted, why):
    cap = rival_run.NightCap(Decimal("1"), ["m"])
    with pytest.raises(rival_run.CapReached):
        cap.admit(operation, counted)
    assert cap.stopped == why and cap.calls == 0


def test_every_client_the_engine_makes_is_under_the_limit_and_the_wrapper_is_put_back(monkeypatch):
    made = []

    class Guard:
        def counted_genai_admission(self, operation, bounded, count_tokens, **kwargs):
            return _counted("0.10")

    def wrap(client, guard=None, **kwargs):
        def generate_content(**call):
            guard.counted_genai_admission("generate_content:" + call["model"], call, None)
            made.append(call["model"])
            return _reply_of(1_000, 2_000)
        return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content))

    monkeypatch.setattr(spend_guard, "guard_genai_client", wrap)
    monkeypatch.setattr(vr, "guard_genai_client", wrap)
    monkeypatch.setattr(spend_guard, "get_spend_guard", lambda **kwargs: Guard())
    cap = rival_run.NightCap(Decimal("1"), ["m"])
    with rival_run.under_cap(cap):
        for module in (spend_guard, vr):
            module.guard_genai_client(object(), credential_key="k").models.generate_content(model="m")
        with pytest.raises(rival_run.CapReached):
            spend_guard.guard_genai_client(object(), credential_key="k").models.generate_content(model="other")
    assert made == ["m", "m"] and cap.calls == 2 and cap.spent == Decimal("0.022")
    assert spend_guard.guard_genai_client is wrap and vr.guard_genai_client is wrap


def test_the_whole_night_is_made_under_the_limit(night, monkeypatch):
    class Guard:
        def counted_genai_admission(self, operation, bounded, count_tokens, **kwargs):
            return _counted("1.01")

    def wrap(client, guard=None, **kwargs):
        return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **call: guard.counted_genai_admission(
            "generate_content:" + call["model"], call, None)))

    monkeypatch.setattr(spend_guard, "guard_genai_client", wrap)
    monkeypatch.setattr(spend_guard, "get_spend_guard", lambda **kwargs: Guard())
    _staged(monkeypatch, before=lambda engine: spend_guard.guard_genai_client(object(), Guard()).models.generate_content(model=mc.HYDROGEN))
    line, code = _run(night, max_usd=Decimal("1"))
    assert code == 3 and "calls=0" in line and line.endswith("reason=money")


def test_a_night_that_met_its_limit_is_no_edition_even_when_the_engine_went_on(night, monkeypatch):
    caps = _caps(monkeypatch)

    def refuse(engine):
        with pytest.raises(rival_run.CapReached):
            caps[0].admit("generate_content:other", _counted())

    _staged(monkeypatch, before=refuse)
    line, code = _run(night)
    assert code == 3 and line.endswith("reason=model") and rival.pair(night[1], NAME, DAY) is None


# The blind pick


def _kept(store, day, side):
    edition = {"word": "w", "sentence": "s", "credit": None, "light": "", "dark": ""}
    rival.secrets = SimpleNamespace(choice=lambda sides: side)
    rival.keep(store, NAME, day, rival={**edition, "word": "mine"}, public={**edition, "word": "theirs"}, record={})


@pytest.fixture
def picks(monkeypatch):
    monkeypatch.setattr(rival, "secrets", rival.secrets)
    return InMemoryStateStore()


def test_the_pair_puts_each_edition_on_its_drawn_side(picks):
    for day, side in (("2026-11-01", "A"), ("2026-11-02", "B")):
        _kept(picks, day, side)
        both = rival.pair(picks, NAME, day)
        assert both[side]["word"] == "mine" and {both["A"]["word"], both["B"]["word"]} == {"mine", "theirs"}


def test_a_pair_whose_record_was_not_stored_is_no_pair(picks, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(rival.run_record, "write_run_record", lambda *a: False)
        with pytest.raises(RuntimeError):
            _kept(picks, DAY, "A")
    rival.fail(picks, NAME, DAY, "RuntimeError", {})
    assert rival.pair(picks, NAME, DAY) is None
    with pytest.raises(LookupError):
        rival.pick(picks, NAME, DAY, "A", seen_before=False)


def test_a_night_whose_edition_was_taken_down_is_never_shown_again(picks):
    for day in ("2026-11-01", "2026-11-02"):
        _kept(picks, day, "A")
    rival.pick(picks, NAME, "2026-11-01", "A", seen_before=False)
    for day in ("2026-11-01", "2026-11-02"):
        picks.save_run_record(taken_down_id(day), {"run_id": taken_down_id(day), "kind": "edition_taken_down", "date": day})
        assert rival.pair(picks, NAME, day) is None
    with pytest.raises(LookupError):
        rival.pick(picks, NAME, "2026-11-02", "A", seen_before=False)
    assert rival.waiting(picks, NAME) == []
    assert rival.score(picks, NAME)["waiting"] == 0 and rival.score(picks, NAME)["blind"]["rival"] == 1


def test_nothing_is_revealed_before_a_pick_and_a_pick_is_made_once(picks):
    _kept(picks, DAY, "B")
    with pytest.raises(LookupError):
        rival.reveal(picks, NAME, DAY)
    rival.pick(picks, NAME, DAY, "A", seen_before=False)
    assert rival.reveal(picks, NAME, DAY) == "B"
    with pytest.raises(ValueError):
        rival.pick(picks, NAME, DAY, "B", seen_before=False)


@pytest.mark.parametrize("day, choice, seen, error", [
    ("2026-11-09", "A", False, LookupError), (DAY, "C", False, ValueError), (DAY, "A", None, ValueError)])
def test_a_pick_without_a_pair_or_an_answer_is_refused(picks, day, choice, seen, error):
    _kept(picks, DAY, "A")
    with pytest.raises(error):
        rival.pick(picks, NAME, day, choice, seen_before=seen)


def test_the_score_keeps_blind_picks_apart_and_an_old_night_can_still_be_picked(picks):
    plan = [("2026-11-01", "A", "A", False), ("2026-11-02", "B", "A", False), ("2026-11-03", "A", "same", False),
            ("2026-11-04", "A", "A", True), ("2026-11-05", "B", None, None)]
    for day, side, choice, seen in plan:
        _kept(picks, day, side)
        if choice:
            rival.pick(picks, NAME, day, choice, seen_before=seen)
    rival.fail(picks, NAME, "2026-11-06", "cap", {})
    assert rival.score(picks, NAME) == {
        "blind": {"rival": 1, "public": 1, "same": 1}, "seen": {"rival": 1, "public": 0, "same": 0}, "waiting": 1, "failed": 1}
    assert rival.waiting(picks, NAME) == ["2026-11-05"]
    rival.pick(picks, NAME, "2026-11-05", "A", seen_before=True)
    assert rival.waiting(picks, NAME) == [] and rival.score(picks, NAME)["seen"]["public"] == 1


@pytest.mark.parametrize("name", ["", "Feeds", "a/b", "x:y"])
def test_a_name_that_could_break_a_document_id_is_refused(name):
    with pytest.raises(ValueError):
        rival.record_id(name, DAY)


# The command


@pytest.fixture
def limit(monkeypatch):
    monkeypatch.setenv("RIVAL", NAME)
    monkeypatch.setenv("RIVAL_MAX_USD", "1")


@pytest.mark.parametrize("name", [None, "", "other"])
def test_a_rival_nobody_built_is_refused(name, limit, monkeypatch, capsys):
    monkeypatch.delenv("RIVAL") if name is None else monkeypatch.setenv("RIVAL", name)
    monkeypatch.setattr(rival_run, "_store", lambda: pytest.fail("the store was opened"))
    assert rival_run.main([]) == 2
    assert capsys.readouterr().out == "[rival] refused=no_such_rival\n"


@pytest.mark.parametrize("limit", ["", "0", "-1", "1.51", "nan", "many"])
def test_a_limit_outside_the_range_is_refused(limit, monkeypatch, capsys):
    monkeypatch.setenv("RIVAL", NAME)
    monkeypatch.setenv("RIVAL_MAX_USD", limit)
    assert rival_run.main([]) == 2
    assert capsys.readouterr().out == "[rival] refused=limit\n"


def test_without_a_live_key_nothing_is_read(limit, monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(rival_run, "_store", lambda: pytest.fail("the store was opened"))
    assert rival_run.main([]) == 2
    assert capsys.readouterr().out == "[rival] refused=no_model\n"


def test_the_log_holds_one_line_whatever_happens(limit, monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")

    logged = []
    handler = logging.Handler()
    handler.emit = logged.append
    monkeypatch.setattr(logging.getLogger(), "handlers", [handler])

    def fail():
        print(SECRET)
        print(SECRET, file=sys.stderr)
        logging.critical(SECRET)
        raise KeyboardInterrupt(SECRET)

    monkeypatch.setattr(spend_guard, "get_spend_guard", lambda **kwargs: _Guard())
    monkeypatch.setattr(rival_run, "_store", fail)
    assert rival_run.main([]) == 3
    captured = capsys.readouterr()
    assert captured.out == "[rival] failed\n" and captured.err == "" and logged == []


# The workflow

RUN = WORKFLOWS / "rival_run.yml"
# Settings of the nightly step that a rival does without. A new nightly setting fails the test below until it is
# either passed to the rival or named here.
NOT_FOR_A_RIVAL = {
    "APIFY_TOKEN", "APIFY_API_TOKEN", "BFL_API_KEY",  # nothing to collect, no picture to buy
    "ZEITGEIST_REVIEW_HOLD_DATE", "DAILY_TRIGGER_SCHEDULE", "COMMUNITY_GAME_ENABLED",  # about publishing
    "ZEITGEIST_SOURCE_HEALTH", "ZEITGEIST_STAND_INS", "ZEITGEIST_INTAKE_FALLBACK", "ZEITGEIST_INTAKE_LOG",
    "ZEITGEIST_PRIVATE_ORBIT",  # about collecting
    "ZEITGEIST_EVIDENCE_ARCHIVE", "ZEITGEIST_FAILED_NIGHT_ARCHIVE", "ZEITGEIST_SPEND_SHADOW", "ZEITGEIST_OWN_GROUP",
    "ZEITGEIST_REFLECTOR", "ZEITGEIST_REFLECTOR_MODEL", "ZEITGEIST_RETURNING_LEAD_TRIAL",
    "ZEITGEIST_SECOND_PUBLISHER_TRIAL",  # steps after a publication
}


def _env(path, step):
    block = path.read_text(encoding="utf-8").split(f"      - name: {step}\n", 1)[1].split("        env:\n", 1)[1]
    lines = {}
    for line in block.splitlines():
        if not line.startswith("          "):
            break
        name, _, value = line.strip().partition(": ")
        lines[name] = value
    return lines


def test_the_rival_gets_every_setting_that_shapes_an_edition_and_no_key_it_could_buy_with():
    nightly = _env(WORKFLOWS / "daily_zeitgeist.yml", "Run Daily Zeitgeist Pipeline & Rebuild README")
    own = _env(RUN, "Rival edition from the night's stored posts")
    assert own.pop("RIVAL_MAX_USD") and own.pop("RIVAL") and own.pop("ZEITGEIST_LIVE_COLLECT") == '"0"'
    assert own == {name: value for name, value in nightly.items()
                   if name not in NOT_FOR_A_RIVAL | {"ZEITGEIST_LIVE_COLLECT"}}
    assert NOT_FOR_A_RIVAL <= set(nightly)


def test_the_rivals_workflow_can_write_nothing_public_and_starts_by_itself_only_with_a_limit_set():
    text = RUN.read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    for banned in ("contents: write", "git push", "git commit", "publish_readme", "upload-artifact", "schedule:",
                   "refresh_daily_digest", "pull_request", "GITHUB_TOKEN"):
        assert banned not in code, banned
    assert "contents: read" in code and "group: readme-state-writer" in code
    condition = " ".join(code.split("    if: >-\n", 1)[1].split("    runs-on:", 1)[0].split())
    assert condition == (
        "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' && "
        "(github.repository == 'Siyuan-Zhu/readme-live-sandbox' || github.repository == 'Siyuan-Zhu/Siyuan-Zhu') && "
        "(github.event_name == 'workflow_dispatch' || "
        "(vars.ZEITGEIST_RIVAL_MAX_USD != '' && github.event.workflow_run.conclusion == 'success'))")
    name = (WORKFLOWS / "daily_zeitgeist.yml").read_text(encoding="utf-8").splitlines()[0].partition(": ")[2]
    assert f'workflows: ["{name}"]' in code


def test_the_nightly_workflow_does_not_know_about_rivals():
    assert "rival" not in (WORKFLOWS / "daily_zeitgeist.yml").read_text(encoding="utf-8").lower()
