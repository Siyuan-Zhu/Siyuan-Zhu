"""Search eval with embedding-2: the plan, the fusion, the measures, the decision, and the paid path through the real guard."""
import copy
import math
import re
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from google.genai import types

from scripts import search_eval_embedding2 as se
from src.state_store import FirestoreStateStore, InMemoryStateStore
from src.zeitgeist.spend_guard import SpendBlocked
from src.zeitgeist import automatic_spend as auto
from tests.test_automatic_guard import budget as automatic_budget
from tests.test_embedding2_guard import embedding2_limits
from tests.test_firestore_store import _RecordingFirestoreClient

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/search_eval_embedding2.yml"
SCRIPT = ROOT / "scripts/search_eval_embedding2.py"
SIGN = chr(36)
MID = " · "


def track(n, maker="Maker One", genres=(), moods=(), instruments=()):
    return {"id": str(n), "maker": maker, "tags": {"genres": list(genres), "moods": list(moods), "instruments": list(instruments)}}


def row(title, *tracks):
    tags = {name: sorted({w for t in tracks for w in t["tags"][name]}) for name in ("genres", "moods", "instruments")}
    return {"title": title, "tracks": list(tracks), "tags": tags}


ROWS = [
    row("Quiet Harbour", track(1, "Ana", ["ambient"], ["calm"]), track(2, "Ben", ["piano"], [], ["piano"])),
    row("Salt Wind", track(3, "Ana")),
    row("Paper Boats", track(4, "", ["rock"], ["energetic"])),
]
LINES = {"2026-11-20-g1": "Harbour. Quiet mornings", "2026-11-21-g2": "Kiln. A small fire"}


# the plan


def test_every_text_carries_its_task_prefix_and_is_asked_once():
    plan = se.make_plan(ROWS, LINES)
    assert plan.texts["query"] == [se.QUERY_PREFIX + LINES[d] for d in sorted(LINES)]
    assert plan.texts["title"] == [se.DOC_PREFIX + r["title"] for r in ROWS]
    assert plan.texts["artist"] == [se.DOC_PREFIX + "Ana", se.DOC_PREFIX + "Ben"]
    assert all(t.startswith(se.DOC_PREFIX) for g in ("title", "tagword", "artist", "track") for t in plan.texts[g])
    for group, texts in plan.texts.items():
        assert len(texts) == len(set(texts)), group


def test_a_track_text_is_title_maker_and_its_own_tags_and_leaves_out_what_is_missing():
    plan = se.make_plan(ROWS, LINES)
    assert plan.row_tracks[0] == [se.DOC_PREFIX + "Quiet Harbour" + MID + "Ana" + MID + "genres: ambient. moods: calm",
                                  se.DOC_PREFIX + "Quiet Harbour" + MID + "Ben" + MID + "genres: piano. instruments: piano"]
    assert plan.row_tracks[1] == [se.DOC_PREFIX + "Salt Wind" + MID + "Ana"]
    assert plan.row_tracks[2] == [se.DOC_PREFIX + "Paper Boats" + MID + "genres: rock. moods: energetic"]
    assert plan.row_makers[2] == []


def test_tag_words_cover_all_three_lists_and_the_vocabulary_only_genres_and_moods():
    plan = se.make_plan(ROWS, LINES)
    assert plan.row_words[0] == ["ambient", "calm", "piano"]
    assert plan.row_vocab[0] == ["ambient", "calm", "piano"]
    assert plan.row_vocab[1] == []
    assert plan.row_vocab[2] == ["energetic", "rock"]
    assert se.DOC_PREFIX + "energetic" in plan.texts["tagword"]


def test_batches_follow_the_group_order_hold_at_most_100_texts_and_ask_each_query_alone():
    rows = [row(f"Title {n}", track(n, f"M{n}")) for n in range(250)]
    batches = se.make_batches(se.make_plan(rows, LINES))
    assert [b.group for b in batches][:2] == ["query", "query"]
    groups = [b.group for b in batches]
    assert groups == sorted(groups, key=se.GROUPS.index)
    assert max(len(b.texts) for b in batches) == 100
    assert all(len(b.texts) == 1 for b in batches if b.group == "query")
    assert len({b.id for b in batches}) == len(batches)
    assert se.make_batches(se.make_plan(rows, LINES))[3].id == batches[3].id


# fusion and measures


def comp(e0, e1=None, artist=None, tags=None, bge=None, clash=None):
    n = len(e0)
    nan = [math.nan] * n
    return {"e0": np.array(e0, float), "e1": np.array(e1 or e0, float), "artist": np.array(artist or nan, float),
            "tags": np.array(tags or nan, float), "bge": np.array(bge or e0, float), "bge_c": np.array(bge or e0, float),
            "clash": np.array(clash or [False] * n)}


def test_e2_weighted_gives_a_missing_field_the_mean_of_the_titles_that_have_it():
    c = comp([0.5, 0.5, 0.5], artist=[0.9, 0.1, math.nan], tags=[0.2, 0.4, math.nan])
    s = se.arm_scores(c)["E2w"]
    assert s[2] == pytest.approx(0.6 * 0.5 + 0.1 * 0.5 + 0.2 * 0.3)
    assert s[0] == pytest.approx(0.6 * 0.5 + 0.1 * 0.9 + 0.2 * 0.2)


def test_e2_rrf_is_weighted_and_a_missing_field_adds_nothing():
    c = comp([0.9, 0.5], artist=[0.1, math.nan], tags=[0.2, 0.8])
    s = se.arm_scores(c)["E2r"]
    assert s[0] == pytest.approx(0.6 / 61 + 0.1 / 61 + 0.2 / 62)
    assert s[1] == pytest.approx(0.6 / 62 + 0.2 / 61)


def test_e3_drops_the_titles_that_clash_and_keeps_the_e0_order_of_the_rest():
    s = se.arm_scores(comp([0.9, 0.8, 0.1], clash=[True, False, False]))["E3"]
    assert s[0] == -math.inf and list(s[1:]) == [0.8, 0.1]


def test_the_clash_rule_is_a_majority_of_vocabulary_words_in_the_lowest_quarter():
    words = ["a", "b", "c", "d", "e", "f", "g", "h"]
    near = dict(zip(words, [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]))
    low = se.clash_words(near)
    assert low == {"a", "b"}
    assert se.clashes(["a", "b", "h"], low) is True
    assert se.clashes(["a", "h"], low) is False
    assert se.clashes([], low) is False


def test_vocabulary_keeps_words_carried_by_enough_rows():
    rows = [["ambient", "calm"]] * 20 + [["rare"]]
    assert se.vocabulary(rows) == ["ambient", "calm"]


def test_rank_is_one_plus_strictly_higher_and_a_filtered_title_has_none():
    scores = np.array([0.9, 0.5, 0.5, -math.inf])
    assert se.rank_of(scores, 1) == 2 and se.rank_of(scores, 2) == 2
    assert se.rank_of(scores, 3) is None


def labelled(day, title, passed):
    return {"night": day, "title": title, "pass": passed}


def test_measures_give_recall_mrr_and_within_night_auc():
    nights = {"d1": [(True, 0.9, 1), (False, 0.2, 300)], "d2": [(True, 0.3, 120), (False, 0.4, 60), (True, -math.inf, None)]}
    m = se.measures(nights, ["d1", "d2"])
    assert m["r50"] == pytest.approx(1 / 3) and m["r200"] == pytest.approx(2 / 3)
    assert m["mrr"] == pytest.approx((1 + 1 / 120 + 0) / 3)
    assert m["auc"] == pytest.approx((1 + 0 + 0) / 3)
    assert m["n_pass"] == 3 and m["n_fail"] == 2


def test_recall_is_pooled_over_passing_titles_across_nights_as_analyse_does():
    nights = {"d1": [(True, 0.9, 1), (True, 0.8, 2), (True, 0.7, 3)], "d2": [(True, 0.1, 900)]}
    assert se.measures(nights, ["d1", "d2"])["r200"] == pytest.approx(3 / 4)  # a mean of nights would give 1/2
    assert se.measures(nights, ["d2", "d2", "d1"])["r200"] == pytest.approx(3 / 5)  # a resampled night counts each time


def test_recall_over_all_labelled_titles_counts_passing_and_failing_alike():
    nights = {"d1": [(True, 0.9, 1), (False, 0.8, 150), (False, 0.1, 900)], "d2": [(True, 0.1, 400)]}
    m = se.measures(nights, ["d1", "d2"])
    assert m["r200_all"] == pytest.approx(2 / 4) and m["r200"] == pytest.approx(1 / 2)


def test_the_paired_bootstrap_of_an_arm_against_itself_is_zero_and_is_seeded():
    nights = {f"d{n}": [(True, 0.5, n + 1), (False, 0.1, 400)] for n in range(5)}
    ci = se.paired_interval(nights, nights, sorted(nights))
    assert ci["r200"]["95"] == [0.0, 0.0] and ci["mrr"]["99"] == [0.0, 0.0]
    better = {d: [(True, 0.5, 1), (False, 0.1, 400)] for d in nights}
    assert se.paired_interval(better, nights, sorted(nights)) == se.paired_interval(better, nights, sorted(nights))


def table(r200, lo95, lo99, mrr):
    return {"r200": r200, "mrr": mrr, "ci": {"r200": {"95": [lo95, 1], "99": [lo99, 1]}, "mrr": {"95": [-1, 1], "99": [-1, 1]}}}


def test_the_decision_needs_the_interval_above_zero_a_tenth_more_and_no_loss_of_mrr():
    assert se.decide({"E0": table(0.12, 0.01, -0.01, 0.0)}, {})["verdict"] == "worth building"
    assert se.decide({"E0": table(0.08, 0.01, 0.01, 0.0)}, {})["verdict"] == "not worth building"
    assert se.decide({"E0": table(0.12, -0.01, -0.02, 0.0)}, {})["verdict"] == "not worth building"
    assert se.decide({"E0": table(0.12, 0.01, 0.01, -0.01)}, {})["verdict"] == "not worth building"


def test_a_secondary_arm_beats_e0_only_with_its_99_interval_above_zero():
    against_b = {"E0": table(0.12, 0.01, 0.0, 0.0), "E1": table(0.20, 0.05, 0.02, 0.01)}
    assert se.decide(against_b, {"E1": table(0.08, 0.01, -0.01, 0.0)})["build"] == "E0"
    assert se.decide(against_b, {"E1": table(0.08, 0.02, 0.01, 0.0)})["build"] == "E1"


def test_when_e0_fails_a_secondary_arm_needs_the_primary_test_at_99():
    against_b = {"E0": table(0.05, -0.02, -0.03, 0.0), "E1": table(0.15, 0.03, 0.01, 0.0)}
    assert se.decide(against_b, {})["build"] == "E1"
    against_b["E1"] = table(0.15, 0.03, -0.01, 0.0)
    assert se.decide(against_b, {})["verdict"] == "not worth building"


def test_vectors_go_to_the_store_and_back_as_half_floats():
    values = np.array([[0.25, -1.0, math.nan]], dtype="float32")
    back = se.unpack(se.pack(values))
    assert back.dtype == np.float16 and back.shape == (1, 3) and back[0, 0] == 0.25 and math.isnan(back[0, 2])


def test_night_scores_keep_single_precision_so_near_titles_do_not_tie():
    values = np.array([0.50001, 0.50003, 0.50005], dtype="float32")
    back = se.unpack(se.pack(values, se.SCORE_TYPE))
    assert len(set(back.tolist())) == 3 and se.rank_of(back, 1) == 2


def test_e0_that_passes_against_b_still_fails_below_the_centred_baseline():
    against_b = {"E0": table(0.12, 0.01, -0.01, 0.0)}
    assert se.decide(against_b, {}, {"E0": table(-0.02, -0.1, -0.1, 0.0)})["verdict"] == "not worth building"
    assert se.decide(against_b, {}, {"E0": table(0.0, -0.1, -0.1, 0.0)})["verdict"] == "worth building"


# the paid path, through the real guard


def real_guard():
    """The automatic guard, as get_spend_guard builds it under SPEND_POLICY_SHA256, with embedding-2 in its policy."""
    guard = automatic_budget()
    account = guard.automatic_policy["providers"]["gemini"]["account"]
    account["request_limits"][se.OPERATION] = embedding2_limits()
    account["operation_caps_usd"][se.OPERATION] = "0.04096"
    guard.expected_policy_sha = auto.digest(guard.automatic_policy)
    guard.ledger.document["automatic_policy_sha256"] = guard.expected_policy_sha
    guard.ledger.document["providers"]["gemini"].update(copy.deepcopy(account))
    return guard


class Provider:
    """A Gemini client that counts a text as its words plus two and embeds it as a fixed function of its letters."""

    def __init__(self):
        self.embedded, self.counted = [], 0
        self.models = SimpleNamespace(embed_content=self.embed_content, count_tokens=self.count_tokens)

    @staticmethod
    def tokens(text):
        return len(text.split()) + 2

    def count_tokens(self, *, model, contents, config=None):
        self.counted += 1
        items = contents if isinstance(contents, list) else [contents]
        texts = [c if isinstance(c, str) else c.parts[0].text for c in items]
        return SimpleNamespace(total_tokens=sum(map(self.tokens, texts)))

    def embed_content(self, *, model, contents, config):
        texts = [c["parts"][0]["text"] if isinstance(c, dict) else c.parts[0].text for c in contents]
        self.embedded.append(texts)
        return types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=se.fake_vector(t).tolist()) for t in texts])


def fake_bge(texts):
    return np.array([se.fake_vector(t)[:16] for t in texts])


def world(**extra):
    rows = [row(f"Title {n}", track(n, f"M{n % 3}", ["ambient"] if n % 2 else ["rock"], ["calm"])) for n in range(12)]
    defaults = dict(store=se.MemoryHeld(), rows=rows, bge_rows=fake_bge([r["title"] for r in rows]), lines=dict(LINES),
                    provider=Provider(), guard=real_guard(), cap=Decimal("0.25"), run_key="run-1", deadline_minutes=75)
    defaults.update(extra)
    return SimpleNamespace(**defaults)


def run(w):
    return se.run(w.store, w.rows, w.bge_rows, fake_bge, w.lines, w.provider, w.guard, cap=w.cap, run_key=w.run_key,
                  ledger=lambda: w.guard.ledger.document, deadline_minutes=w.deadline_minutes)


def test_a_full_run_pays_through_the_real_guard_settles_every_hold_and_stores_each_night():
    w = world()
    lines = run(w)
    plan_batches = se.make_batches(se.make_plan(w.rows, w.lines))
    assert len(w.provider.embedded) == len(plan_batches) > 0
    holds = [r for r in w.guard.ledger.document["reservations"].values() if r["operation"] == se.OPERATION]
    assert len(holds) == len(plan_batches) and all(h["status"] == "settled" for h in holds)
    for day in LINES:
        night = se.load(w.store, se.night_id(day))
        assert night is not None and night["line_sha256"] == se.sha(LINES[day])
        assert set(night["components"]) == {"e0", "e1", "artist", "tags", "bge", "bge_c", "clash"}
    meta = se.load(w.store, se.META_ID)
    assert meta["ledger"]["matches"] is True and meta["complete"] is True
    assert any(line.startswith(se.LINE + "complete=1") for line in lines)


def test_the_cap_refuses_before_any_paid_call_when_the_first_batch_would_pass_it(monkeypatch):
    w = world(cap=Decimal("0.0000001"))
    monkeypatch.setattr(se, "ROOM_SHARE", Decimal("1000000"))  # past the free count, so the guard's own figure meets the cap
    lines = run(w)
    assert w.provider.embedded == []
    assert not w.guard.ledger.document.get("reservations")
    assert any("calls=0" in line and "stopped=cap" in line for line in lines)
    assert se.spent_so_far(w.store) == 0


def test_a_tiny_cap_is_refused_by_the_free_count_before_the_guard_is_asked():
    w = world(cap=Decimal("0.0000001"))
    lines = run(w)
    assert w.provider.embedded == [] and not w.guard.ledger.document.get("reservations")
    assert any("refused=room_cap" in line for line in lines)


def test_the_free_count_refuses_a_plan_that_would_use_more_than_four_fifths_of_the_cap():
    w = world()
    need = sum(Provider.tokens(t) for b in se.make_batches(se.make_plan(w.rows, w.lines)) for t in b.texts)
    w.cap = Decimal(need) * Decimal("0.20") / 1_000_000 * Decimal("1.1")
    lines = run(w)
    assert w.provider.embedded == [] and any("refused=room_cap" in line for line in lines)


def test_a_call_that_would_pass_the_cap_mid_run_is_refused_before_it_is_made(monkeypatch):
    w = world()
    monkeypatch.setattr(se, "ROOM_SHARE", Decimal("1000"))  # let the plan through so the per-call cap is what stops it
    need = sum(Provider.tokens(t) for b in se.make_batches(se.make_plan(w.rows, w.lines)) for t in b.texts)
    w.cap = Decimal(need) * Decimal("0.20") / 1_000_000 / 2
    lines = run(w)
    paid = sum(Provider.tokens(t) for texts in w.provider.embedded for t in texts)
    assert 0 < len(w.provider.embedded) and Decimal(paid) * Decimal("0.20") / 1_000_000 <= w.cap
    assert any("stopped=cap" in line for line in lines)


def test_a_second_start_pays_only_for_what_the_first_did_not_store():
    w = world(deadline_minutes=0)
    first = run(w)
    assert any("stopped=deadline" in line for line in first)
    paid_first = len(w.provider.embedded)
    w.deadline_minutes, w.run_key = 75, "run-2"
    run(w)
    total = len(se.make_batches(se.make_plan(w.rows, w.lines)))
    assert len(w.provider.embedded) == total and paid_first < total


def test_spend_is_summed_over_starts_and_the_cap_holds_over_them():
    w = world(deadline_minutes=0)
    run(w)
    spent = se.spent_so_far(w.store)
    assert spent > 0
    w.deadline_minutes, w.run_key, w.cap = 75, "run-2", spent
    paid_before = len(w.provider.embedded)
    lines = run(w)
    assert len(w.provider.embedded) == paid_before
    assert any("refused=room_cap" in line for line in lines)


class RefusedAfterTheRecord(se.MemoryHeld):
    """The store of the run; when the first pending batch record is written, another writer changes the guard's policy."""

    def __init__(self, guard):
        super().__init__()
        self.guard, self.changed = guard, False

    def put(self, key, data):
        super().put(key, data)
        if key.startswith(se.BATCH_KIND) and b'"pending"' in data and not self.changed:
            self.changed = True
            self.guard.ledger.document["providers"]["gemini"]["operation_caps_usd"][se.OPERATION] = "0.0000001"


def test_a_refusal_by_the_real_guard_after_the_pending_record_leaves_no_cost_and_no_record():
    w = world()
    w.store = RefusedAfterTheRecord(w.guard)
    lines = run(w)
    assert w.store.changed and w.provider.embedded == []
    assert not w.guard.ledger.document.get("reservations")
    assert se.spent_so_far(w.store) == 0
    assert not [key for key in w.store.data if key.startswith(se.BATCH_KIND)]
    assert any("stopped=blocked" in line for line in lines)


class FailsOnce(Provider):
    def __init__(self):
        super().__init__()
        self.failed = False

    def embed_content(self, *, model, contents, config):
        if not self.failed:
            self.failed = True
            raise RuntimeError("the connection broke after the request was sent")
        return super().embed_content(model=model, contents=contents, config=config)


def test_a_provider_failure_after_dispatch_keeps_its_cost_and_the_next_start_asks_again():
    w = world(provider=FailsOnce())
    first = run(w)
    assert any("stopped=provider" in line for line in first)
    lost = se.spent_so_far(w.store)
    assert lost > 0
    pending = [se.load(w.store, key) for key in w.store.data if key.startswith(se.BATCH_KIND)]
    assert [record["status"] for record in pending] == ["pending"]
    w.run_key = "run-2"
    second = run(w)
    assert any(line.startswith(se.LINE + "complete=1") for line in second)
    paid = sum(Provider.tokens(t) for texts in w.provider.embedded for t in texts)
    assert se.spent_so_far(w.store) == lost + Decimal(paid) * Decimal("0.20") / 1_000_000


def test_the_stored_records_hold_no_title_maker_tag_or_line():
    w = world()
    run(w)
    stored = b"".join(w.store.data.values())
    for text in [r["title"] for r in w.rows] + ["ambient"] + list(LINES.values()):
        assert text.encode("utf-8") not in stored, text


def test_the_paid_records_live_only_in_the_firestore_store_and_the_run_needs_the_key(monkeypatch):
    with pytest.raises(TypeError):
        se.held_for(InMemoryStateStore())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(se.Stop):
        se._real(["2026-11-24-g1"])


class FlakyHeld(se.MemoryHeld):
    """The run's collection, failing the first writes that match a test."""

    def __init__(self, fails, times=1):
        super().__init__()
        self.fails, self.left, self.failed = fails, times, 0

    def put(self, key, data):
        if self.left and self.fails(key, data):
            self.left -= 1
            self.failed += 1
            raise OSError("the write did not reach the store")
        super().put(key, data)


def test_a_failed_done_save_after_paying_is_tried_again_so_the_batch_is_never_paid_twice(monkeypatch):
    monkeypatch.setattr(se, "RETRY_PAUSE_SECONDS", 0)
    w = world()
    w.store = FlakyHeld(lambda key, data: key.startswith(se.BATCH_KIND) and b'"done"' in data, times=2)
    first = run(w)
    assert w.store.failed == 2 and any(line.startswith(se.LINE + "complete=1") for line in first)
    total = len(se.make_batches(se.make_plan(w.rows, w.lines)))
    assert len(w.provider.embedded) == total
    w.run_key = "run-2"
    run(w)
    assert len(w.provider.embedded) == total


def test_a_failed_spend_save_before_the_call_leaves_no_phantom_call_and_pays_nothing():
    w = world()
    w.store = FlakyHeld(lambda key, data: key == se.STARTS_ID)
    lines = run(w)
    assert w.provider.embedded == [] and not w.guard.ledger.document.get("reservations")
    assert any("calls=0" in line and "stopped=unstored" in line for line in lines)
    assert se.spent_so_far(w.store) == 0 and se.load(w.store, se.STARTS_ID) is None


def test_a_list_too_large_for_one_evening_record_is_refused_before_any_call(monkeypatch):
    w = world()
    monkeypatch.setattr(se, "RECORD_BYTES", 500)
    lines = run(w)
    assert w.provider.embedded == [] and any("refused=record_size" in line for line in lines)


def test_a_restarted_run_and_a_run_in_one_start_store_the_same_scores():
    once, twice = world(), world(deadline_minutes=0)
    run(once)
    run(twice)
    twice.deadline_minutes, twice.run_key = 75, "run-2"
    run(twice)
    for day in LINES:
        a, b = se.load(once.store, se.night_id(day))["components"], se.load(twice.store, se.night_id(day))["components"]
        assert a == b, day


def test_the_decision_reads_unrounded_differences():
    arm = {"d1": [(True, 0.5, 10001), (False, 0.1, 20000)]}
    base = {"d1": [(True, 0.5, 10000), (False, 0.1, 20000)]}
    assert se.compare(arm, base, ["d1"])["mrr"] < 0


def test_the_gemini_client_waits_at_most_a_minute_for_a_call():
    client = se.gemini_client("not-a-key")
    assert client._api_client._http_options.timeout == se.CALL_TIMEOUT_SECONDS * 1000 == 60000


def test_run_refuses_unless_it_runs_from_main(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF", "refs/heads/sound/embed-eval")
    assert se.main(["run", "--cap", "0.25", "--nights", "2026-11-24-g1"]) == 2
    assert se.LINE + "refused=ref" in capsys.readouterr().out


def test_purge_lists_first_and_deletes_only_with_the_flag_and_the_listed_count():
    w = world()
    run(w)
    count = len(w.store.data)
    listing = se.purge(w.store, apply=False, count=None)
    assert len(w.store.data) == count and any(f"documents={count}" in line for line in listing)
    assert any("refused=count" in line for line in se.purge(w.store, apply=True, count=count - 1))
    assert len(w.store.data) == count
    se.purge(w.store, apply=True, count=count)
    assert w.store.data == {}


def test_the_purge_command_lists_by_default_and_deletes_only_with_apply_and_the_count(monkeypatch, capsys):
    held = se.MemoryHeld()
    for key in (se.META_ID, se.night_id("2026-11-20-g1")):
        se.save(held, key, {"x": 1})
    se.save(held, se.STARTS_ID, {"run-1": {"spent": "0.01", "calls": 1}})
    monkeypatch.setattr("src.state_store.get_state_store", lambda **kw: object())
    monkeypatch.setattr(se, "held_for", lambda state: held)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert se.main(["purge"]) == 0 and len(held.data) == 3
    assert se.main(["purge", "--apply"]) == 2 and len(held.data) == 3
    assert se.main(["purge", "--apply", "--count", "2"]) == 2 and len(held.data) == 3
    assert se.main(["purge", "--apply", "--count", "3"]) == 0 and held.data == {}
    se.save(held, se.META_ID, {"x": 1})
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert se.main(["purge"]) == 2 and se.main(["purge", "--apply", "--count", "1"]) == 2 and len(held.data) == 1


def test_purge_shows_what_is_forgotten_and_lists_again_after_deleting():
    w = world()
    run(w)
    spent, count = se.spent_so_far(w.store), len(w.store.data)
    listing = se.purge(w.store, apply=False, count=None)
    assert any(f"spent={spent}" in line and f"collection={se.COLLECTION} documents={count}" in line for line in listing)
    done = se.purge(w.store, apply=True, count=count)
    assert any(f"deleted={count}" in line and "remaining=0" in line for line in done)


def test_purge_names_the_collection_with_the_store_prefix():
    client = _RecordingFirestoreClient()
    state = FirestoreStateStore(client=client, project_id="test-proj", canonical_only=True, collection_prefix="sandbox_")
    held = se.held_for(state)
    se.save(held, se.META_ID, {"x": 1})
    assert any("collection=sandbox_search_eval_embedding2 documents=1" in line for line in se.purge(held, apply=False, count=None))


def test_the_run_command_starts_the_deadline_clock_at_the_start_of_the_process(monkeypatch):
    seen = {}
    monkeypatch.setattr(se, "_real", lambda days: (se.MemoryHeld(), [], None, None, {}, None, None, None))
    monkeypatch.setattr(se, "run", lambda *a, **kw: seen.update(kw) or ["x"])
    se._run_main("0.25", "2026-11-24-g1")
    assert seen["began"] is se.PROCESS_STARTED


def test_a_third_failed_done_save_stops_with_the_cost_counted_and_the_batch_pending(monkeypatch):
    monkeypatch.setattr(se, "RETRY_PAUSE_SECONDS", 0)
    w = world()
    w.store = FlakyHeld(lambda key, data: key.startswith(se.BATCH_KIND) and b'"done"' in data, times=3)
    lines = run(w)
    assert w.store.failed == 3 and any("calls=1" in line and "stopped=unstored" in line for line in lines)
    assert se.spent_so_far(w.store) > 0
    assert [se.load(w.store, key)["status"] for key in w.store.data if key.startswith(se.BATCH_KIND)] == ["pending"]


def test_an_oversize_record_is_not_tried_again(monkeypatch):
    monkeypatch.setattr(se, "RECORD_BYTES", 10_000)  # a query batch fits; a batch of twelve titles does not
    tries = []
    real_save = se.save

    def save(held, key, record):
        if record.get("status") == "done":
            tries.append(key)
        return real_save(held, key, record)

    monkeypatch.setattr(se, "save", save)
    lines = run(world())
    assert any("stopped=record_size" in line for line in lines)
    assert len(tries) == len(set(tries))


def test_purge_refuses_inside_actions(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert se.main(["purge"]) == 2


def test_the_paid_records_go_to_their_own_collection_and_are_no_run_records():
    client = _RecordingFirestoreClient()
    state = FirestoreStateStore(client=client, project_id="test-proj", canonical_only=True)
    held = se.held_for(state)
    se.save(held, se.META_ID, {"complete": False})
    assert set(client.docs) == {f"search_eval_embedding2/{se.META_ID}"} and state.load_run_records() == []
    assert se.load(held, se.META_ID) == {"complete": False}


def test_a_start_on_a_changed_title_list_is_refused_before_it_pays():
    w = world(deadline_minutes=0)
    run(w)
    paid = len(w.provider.embedded)
    w.rows = w.rows + [row("A New Title", track(99, "M9", ["rock"], ["calm"]))]
    w.bge_rows = fake_bge([r["title"] for r in w.rows])
    w.deadline_minutes, w.run_key = 75, "run-2"
    lines = run(w)
    assert len(w.provider.embedded) == paid and any("refused=list_changed" in line for line in lines)


def test_the_deadline_counts_from_the_start_of_the_process():
    w = world()
    lines = se.run(w.store, w.rows, w.bge_rows, fake_bge, w.lines, w.provider, w.guard, cap=w.cap, run_key=w.run_key,
                   ledger=lambda: w.guard.ledger.document, began=se.time.monotonic() - (se.DEADLINE_MINUTES + 1) * 60)
    assert len(w.provider.embedded) == 1 and any("stopped=deadline" in line for line in lines)


def test_the_deadline_leaves_room_in_the_job_for_setup_the_last_batch_and_the_finish():
    job = int(re.search(r"timeout-minutes: (\d+)", workflow()).group(1))
    assert se.DEADLINE_MINUTES <= job - 25


def test_the_run_refuses_when_the_month_ledger_lacks_room_for_its_holds():
    w = world()
    w.guard.ledger.document["padding"] = "x" * 1_000_000
    lines = run(w)
    assert w.provider.embedded == [] and any("refused=ledger_room" in line for line in lines)


def test_ledger_room_counts_the_planned_holds_against_the_fold_rule():
    small = {"reservations": {}}
    assert se.ledger_room(small, 393)["ok"] is True
    assert se.ledger_room(small, 900)["ok"] is False


def test_a_missing_evening_refuses_before_any_call():
    w = world()
    w.lines["2026-11-22-g3"] = None
    lines = run(w)
    assert w.provider.embedded == [] and any("refused=missing" in line for line in lines)


# local scoring


def test_the_local_score_joins_labels_checks_each_line_and_gives_every_arm_a_row():
    w = world()
    run(w)
    labels = [labelled("2026-11-20-g1", "Title 1", True), labelled("2026-11-20-g1", "Title 2", False),
              labelled("2026-11-21-g2", "Title 3", True), labelled("2026-11-21-g2", "Title 4", False),
              labelled("2026-11-20-g1", "Not In The List", True)]
    lines = dict(LINES)
    lines["2026-11-21-g2"] = "a different line"
    result = se.score(w.store, labels, lines)
    assert result["nights"] == {"used": 1, "line_differs": 1, "missing": 0}
    assert result["pairs"] == {"matched": 2, "unmatched": 1, "pass": 1, "fail": 1}
    assert set(result["arms"]) == {"B", "Bc", "E0", "E1", "E2w", "E2r", "E3"}
    assert all("r200_all" in m and "auc" in m for m in result["arms"].values())
    assert result["decision"]["verdict"] == "no verdict"  # 1 of 2 nights and most passing titles dropped: under the floor
    loose = se.score(w.store, labels, lines, expected_pass=1)
    assert loose["decision"]["verdict"] in ("worth building", "not worth building")  # 1 night and no passing title lost


def test_the_floor_gives_no_verdict_when_too_many_nights_or_passing_titles_drop_out():
    assert se.floor(nights_planned=22, nights_used=19, passing_scored=31) is None
    assert se.floor(nights_planned=22, nights_used=18, passing_scored=41) == "nights_lost=4"
    assert se.floor(nights_planned=22, nights_used=22, passing_scored=30) == "passing_lost=11"
    assert se.floor(nights_planned=22, nights_used=22, passing_scored=50) is None


def test_the_floor_counts_lost_evenings_against_the_labelled_evenings_not_the_dispatched_ones():
    w = world()
    run(w)  # two evenings dispatched
    labels = [labelled(day, f"Title {n}", n % 2 == 0) for day in LINES for n in range(6)]
    labels += [labelled(f"2026-11-{d}-g1", "Title 1", True) for d in (10, 11, 12, 13)]  # four labelled evenings never dispatched
    result = se.score(w.store, labels, dict(LINES), expected_pass=6)
    assert result["decision"]["verdict"] == "no verdict" and result["decision"]["why"] == "nights_lost=4"


def test_the_score_gives_a_verdict_only_above_the_floor():
    w = world()
    run(w)
    labels = [labelled(day, f"Title {n}", n % 2 == 0) for day in LINES for n in range(6)]
    result = se.score(w.store, labels, dict(LINES), expected_pass=6)
    assert result["decision"]["verdict"] in ("worth building", "not worth building")
    assert se.score(w.store, labels, dict(LINES), expected_pass=17)["decision"]["verdict"] == "no verdict"
    assert "selection" in result["decision"]["note"]


# commands, workflow, words


def test_run_refuses_outside_actions_and_the_fake_and_score_refuse_inside(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert se.main(["run", "--cap", "0.25", "--nights", "2026-11-24-g1"]) == 2
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert se.main(["--local-fake"]) == 2
    assert se.main(["score", "--labels", "x", "--lines", "y", "--out", "z"]) == 2


@pytest.mark.parametrize("text", ["0", "0.26", "-1", "abc", "NaN", "Infinity", ""])
def test_a_cap_above_the_brief_or_unreadable_is_refused(text):
    assert se.parse_cap(text) is None


def test_a_cap_up_to_the_brief_is_taken():
    assert se.parse_cap("0.25") == Decimal("0.25") and se.parse_cap(" 0.1 ") == Decimal("0.1")


def test_nights_are_practice_ids_only():
    assert se.parse_nights("2026-11-24-g3, 2026-11-24-g1") == ["2026-11-24-g1", "2026-11-24-g3"]
    for bad in ("2026-11-24", "x", "", "2026-13-40-g1"):
        assert se.parse_nights(bad) is None


def test_the_local_fake_runs_end_to_end(monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert se.main(["--local-fake"]) == 0
    out = capsys.readouterr().out
    assert se.LINE + "complete=1" in out and "verdict=" in out


def workflow():
    return WORKFLOW.read_text(encoding="utf-8")


def steps(source):
    return re.split(r"(?m)^      - ", source.split("    steps:\n", 1)[1])


def test_the_workflow_is_started_by_hand_by_the_owner_and_publishes_nothing():
    body = workflow()
    on = body[body.index("\non:\n"):body.index("\nconcurrency:\n")]
    assert "workflow_dispatch:" in on
    for trigger in ("schedule", "push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert re.findall(r"\n      ([a-z_]+):\n", on) == ["cap", "nights"]
    assert "contents: read" in body and "contents: write" not in body
    for banned in ("upload-artifact", "git push", "git commit", "--local-fake", "cache@"):
        assert banned not in body, banned
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' &&" in body
    assert "github.ref == 'refs/heads/main'" in body[body.index("    if: >-"):body.index("    runs-on:")]


def test_the_workflow_mirrors_the_music_run_queue_env_gate_and_ledger_refresh():
    body, music = workflow(), (ROOT / ".github/workflows/music_run.yml").read_text(encoding="utf-8")

    def block(source, start, end):
        return source[source.index(start):source.index(end)]

    assert block(body, "\nconcurrency:\n", "\npermissions:\n") == block(music, "\nconcurrency:\n", "\npermissions:\n")
    assert block(body, "\npermissions:\n", "\njobs:\n") == block(music, "\npermissions:\n", "\njobs:\n")
    env = lambda source: source[source.index("    env:\n"):source.index("    steps:\n")]
    assert env(body) == env(music)
    step = lambda source, name: next(p for p in steps(source) if p.startswith("name: " + name))
    gate = "Refuse at night and before today's edition"
    after_link = (   # only the eval waits for the README link's window (21 Dec); the music run keeps its 09:00 start
        "        # It also does not start before 12:30. Until then the README link to the night's page (listening_link.yml) may need this\n"
        "        # queue, and a run here would hold it for up to 90 minutes.\n",
        "          if (now.hour, now.minute) < (12, 30):\n"
        "              sys.exit(\"refused: before 12:30 in New York, while the README link to the night's page may still need this queue\")\n")
    assert all(body.count(line) == 1 for line in after_link)
    assert step(body, gate).replace(after_link[0], "").replace(after_link[1], "") == step(music, gate).replace(
        "        if: inputs.build_titles != 'true' || inputs.nights != '' || inputs.max_usd != ''\n", "")
    refresh = "Refresh the spend ledger"
    assert step(body, refresh) == step(music, refresh).replace("        if: inputs.max_usd != ''\n", "")
    assert body.index(gate) < body.index("pip install") < body.index(refresh) < body.index("scripts/search_eval_embedding2.py run")
    assert "pip install --require-hashes --only-binary=:all: --no-deps -r requirements-music.txt" in body


def test_the_inputs_reach_the_command_through_the_environment_and_only_the_paid_steps_hold_keys():
    body = workflow()
    assert "SEARCH_EVAL_CAP: " + SIGN + "{{ inputs.cap }}" in body
    assert "SEARCH_EVAL_NIGHTS: " + SIGN + "{{ inputs.nights }}" in body
    for part in steps(body):
        for run_block in re.findall(r"(?ms)^        run: (.*?)(?=^        \w|\Z)", part):
            assert SIGN + "{{" not in run_block
        if "secrets." in part:
            assert part.startswith(("name: Refresh the spend ledger", "name: Embed and score")), part[:40]
    assert "JAMENDO" not in body


def test_no_currency_sign_or_word_in_the_new_files():
    word = "dol" + "lar"
    for path in (SCRIPT, Path(__file__), WORKFLOW):
        text = path.read_text(encoding="utf-8")
        assert SIGN not in text.replace(SIGN + "{{", ""), path
        assert word not in text.lower(), path
