"""The one-config member pipeline: a genome in, one pick record per night and one run record out. Fakes only, no model."""
from __future__ import annotations

import io
import json
import random
import re
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import arm_title_filter as atf
from scripts import evolve_member as evo
from src.sound import roles
from src.state_store import InMemoryStateStore

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/evolve_member.yml"
ARM_T = ROOT / ".github/workflows/arm_title_filter.yml"
DAYS = ["2026-11-20-g1", "2026-11-21-g2", "2026-11-22-g3"]
LINE_OF_TEXT = re.compile(r"\[evolve_member\] ([a-z_]+=[-0-9.a-z_]+)( [a-z_]+=[-0-9.a-z_]+)*")
V = roles.Vote


def m11(**changes):
    genome = json.loads(json.dumps(evo.M11))
    genome.update(changes)
    return genome


def three_nights():
    """Invented evenings, four named titles each; adds says how many of the three readers found that title to add something."""
    return [
        {"day": DAYS[0], "word": "Harbour", "sentence": "Quiet harbour mornings", "posts": ["Boats rested at the pier."],
         "named": ["Quiet Harbour Evenings", "Salt Wind", "Paper Boats", "Second Snow"], "adds": {0: 3, 1: 2}},
        {"day": DAYS[1], "word": "Kiln", "sentence": "A small fire kept going", "posts": ["The oven stayed warm all night."],
         "named": ["Small Fire Lanterns", "Long Road", "Copper Rain", "Tall Grass"], "adds": {0: 3, 2: 2}},
        {"day": DAYS[2], "word": "Coin", "sentence": "Counted at noon", "posts": ["They counted the last coins."],
         "named": ["Noon Counting Songs", "River Stones", "Winter Cloth", "Glass Hills"], "adds": {0: 2, 3: 2}},
    ]


def more_nights():
    """The three, plus a second look with an unheard reader's refusal, and a night where nobody found anything to add."""
    nights = three_nights()
    nights.append({"day": "2026-11-23-g4", "word": "Gate", "sentence": "Doors left open", "posts": ["Someone left the gate open."],
                   "named": ["Iron Hinge", "Morning Bus"], "adds": {},
                   "again": {"named": ["Amber Gate", "Blue Door"], "adds": {0: 1, 1: 2}, "veto": [1]}})
    nights.append({"day": "2026-11-24-g5", "word": "Mist", "sentence": "Grey over the field", "posts": ["Fog came in early."],
                   "named": ["Lantern Row", "Field Notes", "Cold Tea"], "adds": {}})
    return nights


def world(nights=None, store=None):
    return atf.fake_world(three_nights() if nights is None else nights, store=store)


def go(w, genome=None, days=None, **more):
    more.setdefault("member", "m11")
    more.setdefault("commit", "abc123")
    return evo.run(w.store, w.made, w.reader, w.days if days is None else days, genome=m11() if genome is None else genome, **more)


def records(store, kind):
    return {r["day"]: r for r in store.load_run_records(kind=kind, limit=500)}


def runs(store):
    return store.load_run_records(kind=evo.RUN_KIND, limit=50)


class Logging(InMemoryStateStore):
    """A store that remembers the kinds of its writes, in order."""

    def __init__(self):
        super().__init__()
        self.writes = []

    def save_run_record(self, run_id, record):
        self.writes.append((record.get("kind"), record.get("status")))
        super().save_run_record(run_id, record)

    def create_run_record(self, run_id, record):
        self.writes.append((record.get("kind"), record.get("status")))
        return super().create_run_record(run_id, record)


# the genome


def test_m11_is_a_valid_genome_and_its_search_rounds_are_the_engines():
    assert evo.parse_genome(evo.M11) == evo.M11
    assert evo.M11["search_rounds"] == len(roles.ROUNDS) - 1
    assert evo.M11["merge"] == "quota" and "merge" in evo.RETRIEVAL_GENES
    assert set(evo.M11) == set(evo.GENES)


def test_the_genome_may_come_as_json_text():
    assert evo.parse_genome(json.dumps(evo.M11)) == evo.M11


@pytest.mark.parametrize("gene,value", [
    ("query_sources", ["unsaid"]), ("query_sources", ["phrase", "feeling", "unsaid"]), ("index_text", "title+tags"),
    ("tags_fusion", True), ("mmr", 0.5), ("mmr", 0.7), ("mmr", 0.9), ("echo", "p90"), ("echo", "p75"), ("echo", "p50"),
    ("veto", "majority_named_except_hurts"), ("voter", "hydrogen"), ("question", "whole_evening"), ("question", "m11_plus_adds_rank"),
    ("selection", "adds_floor_then_standing"), ("selection", "direct_top3"), ("search_rounds", 4), ("merge", "rrf")])
def test_every_declared_value_is_accepted(gene, value):
    assert evo.parse_genome(m11(**{gene: value}))[gene] == (sorted(value, key=evo.SOURCES.index) if gene == "query_sources" else value)


@pytest.mark.parametrize("gene,value", [
    ("query_sources", []), ("query_sources", ["unsaid", "unsaid"]), ("query_sources", ["posts"]), ("query_sources", "unsaid"),
    ("index_text", "tags"), ("tags_fusion", 1), ("tags_fusion", "true"), ("mmr", 0.6), ("mmr", "0.5"), ("mmr", True), ("mmr", "on"),
    ("echo", "p80"), ("echo", 75), ("veto", "majority"), ("voter", "flash"), ("question", "m12"), ("selection", "standing"),
    ("listening", "on"), ("listening", False), ("search_rounds", 3), ("search_rounds", True), ("search_rounds", 2.0), ("search_rounds", "2"),
    ("merge", "sum"), ("merge", None)])
def test_any_other_value_is_refused(gene, value):
    with pytest.raises(atf.Refused) as stopped:
        evo.parse_genome(m11(**{gene: value}))
    assert stopped.value.code == "genome"


@pytest.mark.parametrize("raw", ["", "[]", "not json", "{", json.dumps(dict(evo.M11, colour="blue")),
                                 json.dumps({k: v for k, v in evo.M11.items() if k != "echo"}), 7, None])
def test_an_unknown_or_missing_key_or_a_genome_that_is_no_object_is_refused(raw):
    with pytest.raises(atf.Refused) as stopped:
        evo.parse_genome(raw)
    assert stopped.value.code == "genome"


@pytest.mark.parametrize("name", ["m11", "M11", "t", "vote-v2", "m11-search", "a" * 24])
def test_a_member_is_a_short_plain_name(name):
    assert evo.member_name(name) == name


@pytest.mark.parametrize("name", ["", "a" * 25, "m11:x", "m 11", "m11/..", "-m11", "m11\n", "m" + chr(0x661)])
def test_any_other_member_name_is_refused(name):
    with pytest.raises(atf.Refused) as stopped:
        evo.member_name(name)
    assert stopped.value.code == "member"


def test_the_method_hash_is_sha256_of_the_canonical_genome_and_the_commit():
    import hashlib
    text = json.dumps(evo.M11, sort_keys=True, separators=(",", ":"))
    assert evo.canonical(evo.M11) == text
    assert evo.method_hash(evo.M11, "abc") == hashlib.sha256((text + "\n" + "abc").encode("utf-8")).hexdigest()
    assert evo.method_hash(evo.M11, "abc") != evo.method_hash(evo.M11, "abd")
    turned = evo.parse_genome(m11(query_sources=["phrase", "unsaid"]))
    assert evo.method_hash(turned, "abc") == evo.method_hash(evo.M11, "abc")
    assert evo.method_hash(evo.parse_genome(m11(echo="p75")), "abc") != evo.method_hash(evo.M11, "abc")


@pytest.mark.parametrize("text,cap", [("", None), ("  ", None), ("1", Decimal("1")), ("2.50", Decimal("2.50")), ("10", Decimal("10"))])
def test_a_cap_is_empty_or_a_positive_amount_of_ten_at_most(text, cap):
    assert evo.parse_cap(text) == cap


@pytest.mark.parametrize("text", ["0", "-1", "10.01", "1.001", "abc", "1e2", "NaN", "Infinity"])
def test_any_other_cap_is_refused(text):
    with pytest.raises(atf.Refused) as stopped:
        evo.parse_cap(text)
    assert stopped.value.code == "cap"


# the stored votes replay M11


def test_the_m11_genome_reproduces_every_stored_pick():
    w = world(more_nights())
    lines = " ".join(go(w))
    assert "faithful=ok" in lines
    stored = {d: r["title"] for d, r in atf.stored_nights(w.store, w.days)[1].items()}
    picks = records(w.store, evo.PICK_KIND)
    assert {d: r["title"] for d, r in picks.items()} == stored
    assert {(r["set_aside"], r["fell_back"], r["cut"]) for r in picks.values()} == {(0, False, None)}


def test_the_m11_pair_of_veto_and_selection_gives_decide_on_every_stored_night():
    w = world(more_nights())
    _, stored, _ = atf.stored_nights(w.store, w.days)
    evenings = atf.rbm.practice_evenings(w.store)
    from src.sound import measured
    for day in w.days:
        record = stored[day]
        named = record["titles_named"]
        votes, vetoed = atf.votes_of(record, len(named))
        refusals, counted = evo.refusal_table(record, len(named))
        repeats = {n for n, t in enumerate(named) if measured.repeats(t, evenings[day], w.reader)}
        kept, gone = evo.veto("any_one", votes, refusals, counted)
        assert kept == votes and gone == vetoed
        assert evo.select("m11_standing", kept, len(named), repeats, gone) == roles.decide(votes, len(named), repeats, vetoed)


def test_the_m11_pair_gives_decide_on_many_built_tables():
    rng = random.Random(7)
    kinds = [V(), V(belongs=True), V(adds=True, belongs=True), V(unfit="side"), V(unfit="hurts")]
    for _ in range(400):
        count = rng.randint(0, 7)
        readers = rng.randint(0, 3)
        votes = [[rng.choice(kinds) for _ in range(count)] for _ in range(readers)]
        repeats = {n for n in range(count) if rng.random() < 0.2}
        vetoed = {n for n in range(count) if rng.random() < 0.1}
        refusals = {n: [("side", False)] for n in vetoed}
        for row in votes:
            for n, vote in enumerate(row):
                if vote.unfit:
                    refusals.setdefault(n, []).append((vote.unfit, True))
        kept, gone = evo.veto("any_one", votes, refusals, [readers] * count)
        assert kept == votes and gone == set(refusals)
        assert evo.select("m11_standing", kept, count, repeats, gone) == roles.decide(votes, count, repeats, gone)


# the T genome is arm T


def test_the_t_genome_gives_arm_ts_picks_on_the_same_nights():
    nights = more_nights()
    one, two = world(nights), world(nights)
    atf.run(one.store, one.made, one.reader, one.days, run_key="1-1")
    go(two, m11(echo="p75"), member="t", run_key="1-1")
    arm = {r["date"]: r for r in one.store.load_run_records(kind=atf.PICK_KIND, limit=50)}
    ours = records(two.store, evo.PICK_KIND)
    assert set(arm) == {d for d, r in ours.items() if r["title"] is not None}
    for day, record in arm.items():
        mine = ours[day]
        assert (mine["title"], mine["set_aside"], mine["fell_back"], mine["cut"]) == (
            record["t_pick"], record["set_aside"], record["fell_back"], record["cut"])


def test_with_the_streams_tried_the_t_genome_still_gives_arm_ts_picks():
    one, two = world(), world()
    bad = next(row["tracks"][0]["stream_url"] for row in one.made.rows if row["title"] == "Salt Wind")
    atf.run(one.store, one.made, one.reader, one.days, run_key="1-1", plays=lambda a: a != bad)
    go(two, m11(echo="p75"), member="t", run_key="1-1", plays=lambda a: a != bad)
    arm = {r["date"]: r["t_pick"] for r in one.store.load_run_records(kind=atf.PICK_KIND, limit=50)}
    assert {d: r["title"] for d, r in records(two.store, evo.PICK_KIND).items()} == arm


@pytest.mark.parametrize("echo,percentile", [("p90", 90), ("p75", 75), ("p50", 50)])
def test_each_echo_value_cuts_at_its_percentile(echo, percentile, monkeypatch):
    seen = []
    real = atf.cut_of
    monkeypatch.setattr(atf, "cut_of", lambda every, p: seen.append(p) or real(every, p))
    w = world()
    go(w, m11(echo=echo))
    assert seen == [percentile]
    (run,) = runs(w.store)
    assert run["cut"] == pytest.approx(next(iter(records(w.store, evo.PICK_KIND).values()))["cut"])


def test_echo_off_measures_nothing(monkeypatch):
    monkeypatch.setattr(atf, "measure", lambda *a, **k: pytest.fail("measured"))
    w = world()
    go(w)
    assert runs(w.store)[0]["cut"] is None


# the veto, on built tables


def test_any_one_refusal_removes_a_title():
    votes = [[V(unfit="side"), V(adds=True, belongs=True)], [V(adds=True, belongs=True)] * 2, [V(adds=True, belongs=True)] * 2]
    kept, gone = evo.veto("any_one", votes, {0: [("side", True)]}, [3, 3])
    assert gone == {0} and kept == votes


def test_a_majority_of_counted_readers_with_a_named_fault_removes_a_title_one_does_not():
    votes = [[V(unfit="side"), V(unfit="preaches")], [V(belongs=True), V(unfit="side")], [V(adds=True, belongs=True), V()]]
    refusals = {0: [("side", True)], 1: [("preaches", True), ("side", True)]}
    kept, gone = evo.veto("majority_named_except_hurts", votes, refusals, [3, 3])
    assert gone == {1}
    assert kept[0][0] == V() and kept[0][1] == V(unfit="preaches") and kept[1][1] == V(unfit="side")
    order, refused, counts = evo.select("m11_standing", kept, 2, set(), gone)
    assert order == [0] and refused == [1] and counts[0]["refused"] == 0


def test_one_readers_hurts_still_removes_a_title_even_from_a_reader_who_is_not_counted():
    votes = [[V(unfit="hurts"), V()], [V(adds=True, belongs=True)] * 2, [V(adds=True, belongs=True)] * 2]
    kept, gone = evo.veto("majority_named_except_hurts", votes, {0: [("hurts", True)], 1: [("hurts", False)]}, [3, 3])
    assert gone == {0, 1} and kept == votes


def test_a_refusal_from_a_reader_who_is_not_counted_is_kept_out_of_the_majority():
    votes = [[V(unfit="side")], [V(belongs=True)], [V()]]
    _, gone = evo.veto("majority_named_except_hurts", votes, {0: [("side", True), ("side", False), ("side", False)]}, [3])
    assert gone == set()


def test_with_fewer_than_two_counted_readers_only_hurts_refuses():
    votes = [[V(unfit="side"), V(unfit="hurts")]]
    _, gone = evo.veto("majority_named_except_hurts", votes, {0: [("side", True)], 1: [("hurts", True)]}, [1, 1])
    assert gone == {1}


def test_a_fault_that_has_no_name_is_no_refusal_under_the_majority_rule():
    votes = [[V(unfit="dull")], [V(unfit="dull")], [V()]]
    _, gone = evo.veto("majority_named_except_hurts", votes, {0: [("dull", True), ("dull", True)]}, [3])
    assert gone == set()


def test_the_refusal_table_counts_the_readers_heard_on_each_look():
    w = world(more_nights())
    record = atf.stored_nights(w.store, w.days)[1]["2026-11-23-g4"]
    refusals, counted = evo.refusal_table(record, len(record["titles_named"]))
    assert counted == [3, 3, 2, 2]
    assert refusals == {3: [("side", False)]}


# the selection, on built tables


def test_the_adds_floor_drops_titles_that_nobody_said_add_something():
    votes = [[V(belongs=True), V(adds=True, belongs=True), V()], [V(belongs=True), V(belongs=True), V()]]
    standing = evo.select("m11_standing", votes, 3, {1}, set())
    floor = evo.select("adds_floor_then_standing", votes, 3, {1}, set())
    assert standing[0] == [1, 0, 2]
    assert floor[0] == [1] and floor[1:] == standing[1:]


def test_the_adds_floor_with_nobody_above_it_leaves_nothing_to_take():
    votes = [[V(belongs=True), V()]]
    assert evo.select("adds_floor_then_standing", votes, 2, set(), set())[0] == []


def test_the_direct_choice_takes_the_readers_favourite_of_the_top_three():
    votes = [[V(adds=True, belongs=True)] * 4] * 3
    order = evo.select("direct_top3", votes, 4, set(), set(), direct=[2, 2, 0])[0]
    assert order == [2, 0, 1, 3]
    assert evo.select("direct_top3", votes, 4, set(), set(), direct=[3, 3, None])[0] == [0, 1, 2, 3]
    assert evo.select("direct_top3", votes, 4, set(), set(), direct=[1, 0, None])[0] == [0, 1, 2, 3]


def test_the_direct_choice_needs_the_readers_choices():
    with pytest.raises(ValueError):
        evo.select("direct_top3", [[V()]], 1, set(), set())


# what is paid, and what is not built


@pytest.mark.parametrize("changes", [{"voter": "hydrogen"}, {"question": "whole_evening"}, {"question": "m11_plus_adds_rank"},
                                     {"selection": "direct_top3"}, {"search_rounds": 4}])
def test_a_gene_that_needs_fresh_votes_is_refused_without_a_cap_and_writes_nothing(changes):
    w = world()
    before = len(w.store.load_run_records(limit=500))
    with pytest.raises(atf.Refused) as stopped:
        go(w, m11(**changes))
    assert stopped.value.code == "paid_gene"
    assert len(w.store.load_run_records(limit=500)) == before


@pytest.mark.parametrize("changes", [{"voter": "hydrogen"}, {"search_rounds": 4}])
def test_with_a_cap_the_paid_path_is_a_seam_that_is_not_built(changes):
    w = world()
    before = len(w.store.load_run_records(limit=500))
    with pytest.raises(atf.Refused) as stopped:
        go(w, m11(**changes), cap=Decimal("1"))
    assert stopped.value.code == "paid_gene_not_built"
    assert len(w.store.load_run_records(limit=500)) == before
    with pytest.raises(atf.Refused) as stopped:
        evo.fresh_votes()
    assert stopped.value.code == "paid_gene_not_built"


@pytest.mark.parametrize("changes", [{"query_sources": ["unsaid", "phrase", "feeling"]}, {"index_text": "title+tags"},
                                     {"tags_fusion": True}, {"mmr": 0.7}, {"merge": "rrf"}])
def test_a_retrieval_gene_is_refused_while_retrieval_is_not_built(changes, monkeypatch):
    monkeypatch.setattr(evo, "retrieval_module", lambda: None)
    w = world()
    before = len(w.store.load_run_records(limit=500))
    for cap in (None, Decimal("1")):
        with pytest.raises(atf.Refused) as stopped:
            go(w, m11(**changes), cap=cap)
        assert stopped.value.code == "gene_not_built"
    assert len(w.store.load_run_records(limit=500)) == before


def test_once_retrieval_is_built_its_new_titles_still_need_fresh_votes(monkeypatch):
    monkeypatch.setattr(evo, "retrieval_module", lambda: SimpleNamespace(ranked=lambda night, genes: []))
    with pytest.raises(atf.Refused) as stopped:
        go(world(), m11(mmr=0.7))
    assert stopped.value.code == "paid_gene"


def test_the_feeling_source_is_a_paid_reading_even_once_retrieval_is_built(monkeypatch):
    monkeypatch.setattr(evo, "retrieval_module", lambda: SimpleNamespace(ranked=lambda night, genes: []))
    feeling = m11(query_sources=["feeling"])
    with pytest.raises(atf.Refused) as stopped:
        go(world(), feeling)
    assert stopped.value.code == "paid_gene"
    with pytest.raises(atf.Refused) as stopped:
        go(world(), feeling, cap=Decimal("1"))
    assert stopped.value.code == "paid_gene_not_built"


def test_a_retrieval_module_without_ranked_is_not_built(monkeypatch):
    monkeypatch.setattr(evo, "retrieval_module", lambda: SimpleNamespace())
    with pytest.raises(atf.Refused) as stopped:
        go(world(), m11(mmr=0.7))
    assert stopped.value.code == "gene_not_built"


def test_the_free_genes_need_no_cap():
    for changes in ({"echo": "p50"}, {"veto": "majority_named_except_hurts"}, {"selection": "adds_floor_then_standing"}):
        w = world()
        go(w, m11(**changes))
        assert runs(w.store)[0]["status"] == "picked"


def test_no_stage_asks_a_model_or_the_readers_question():
    text = (ROOT / "scripts/evolve_member.py").read_text(encoding="utf-8")
    for banned in ("anthropic", "claude", "generate_content", "Asked(", "reader_prompt", "guard_genai_client", "genai", "READER_PROMPT"):
        assert banned not in text.lower() if banned.islower() else banned not in text, banned


# the records


def test_each_night_gets_one_pick_record_with_the_declared_fields():
    w = world()
    go(w, m11(echo="p75"), member="t", commit="c0ffee", run_key="9-1")
    picks = records(w.store, evo.PICK_KIND)
    assert set(picks) == set(DAYS)
    genome = evo.parse_genome(m11(echo="p75"))
    for day, record in picks.items():
        assert {"member", "genes", "method_hash", "day", "title", "set_aside", "fell_back", "cut"} <= set(record)
        assert record["member"] == "t" and record["genes"] == genome and record["day"] == day
        assert record["method_hash"] == evo.method_hash(genome, "c0ffee") and record["run"] == "9-1"


def test_the_run_record_has_the_declared_fields_costs_nothing_and_says_picked():
    w = world()
    go(w, member="m11", commit="c0ffee", run_key="9-1")
    (run,) = runs(w.store)
    assert {"member", "genes", "method_hash", "evenings", "run_id", "cost_usd", "status"} <= set(run)
    assert run["member"] == "m11" and run["genes"] == evo.M11 and run["evenings"] == DAYS and run["run"] == "9-1"
    assert run["cost_usd"] == 0 and run["status"] == "picked" and run["method_hash"] == evo.method_hash(evo.M11, "c0ffee")


def test_the_run_record_with_its_cut_is_stored_before_any_pick():
    store = Logging()
    w = world(store=store)
    go(w, m11(echo="p75"))
    kinds = [one for one in store.writes if one[0] in (evo.RUN_KIND, evo.PICK_KIND)]
    assert kinds == [(evo.RUN_KIND, "running")] + [(evo.PICK_KIND, None)] * 3 + [(evo.RUN_KIND, "picked")]


def test_the_same_run_key_never_overwrites():
    w = world()
    go(w, run_key="1-1")
    first = runs(w.store)
    with pytest.raises(atf.Refused) as stopped:
        go(w, run_key="1-1")
    assert stopped.value.code == "exists" and runs(w.store) == first


def test_two_members_on_the_same_nights_keep_their_own_records():
    w = world()
    go(w, member="m11", run_key="1-1")
    go(w, m11(echo="p75"), member="t", run_key="1-1")
    assert {r["member"] for r in runs(w.store)} == {"m11", "t"}
    assert len(w.store.load_run_records(kind=evo.PICK_KIND, limit=50)) == 6


def test_a_night_that_the_vote_left_silent_gets_a_record_with_no_title():
    w = world()
    record = w.store.load_run_record(f"soundtrack_measured_practice:{DAYS[1]}")
    for name in ("title", "track_id"):
        del record[name]
    record["reason"] = "nothing_left"
    w.store.save_run_record(record["run_id"], record)
    lines = " ".join(go(w))
    assert "no_pick=1" in lines
    assert records(w.store, evo.PICK_KIND)[DAYS[1]]["title"] is None


def test_a_stored_pick_the_rule_does_not_give_stops_before_any_write():
    w = world()
    record = w.store.load_run_record(f"soundtrack_measured_practice:{DAYS[0]}")
    record["title"], record["track_id"] = "Paper Boats", "999"
    w.store.save_run_record(record["run_id"], record)
    with pytest.raises(atf.Refused) as stopped:
        go(w)
    assert (stopped.value.code, stopped.value.count) == ("faithful", 1) and not runs(w.store)


def test_the_records_hold_no_post_text():
    w = world()
    go(w, m11(echo="p75"))
    for record in [*records(w.store, evo.PICK_KIND).values(), *runs(w.store)]:
        text = repr(record)
        for night in three_nights():
            assert all(post not in text for post in night["posts"]) and night["sentence"] not in text


def test_the_majority_veto_lets_a_title_that_only_an_unheard_reader_refused_be_taken():
    w = world(more_nights())
    go(w, m11(veto="majority_named_except_hurts"))
    picks = records(w.store, evo.PICK_KIND)
    assert picks["2026-11-23-g4"]["title"] == "Blue Door" and picks["2026-11-23-g4"]["fell_back"] is False
    assert picks[DAYS[0]]["title"] == "Quiet Harbour Evenings"


def test_the_adds_floor_with_nothing_above_it_keeps_the_stored_pick_and_says_so():
    w = world(more_nights())
    go(w, m11(selection="adds_floor_then_standing"))
    assert records(w.store, evo.PICK_KIND)["2026-11-24-g5"]["fell_back"] is True


# the command


def command(monkeypatch, argv=(), actions=None, **env):
    for name in ("GITHUB_ACTIONS", "EVO_MEMBER", "EVO_GENOME", "EVO_DATES", "EVO_CAP"):
        monkeypatch.delenv(name, raising=False)
    if actions is not None:
        monkeypatch.setenv("GITHUB_ACTIONS", actions)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    out = io.StringIO()
    with redirect_stdout(out):
        code = evo.main(list(argv))
    return code, out.getvalue()


def fake_env(**more):
    return {"EVO_MEMBER": "m11", "EVO_GENOME": json.dumps(evo.M11), "EVO_DATES": ",".join(DAYS), **more}


def test_a_faithful_refusal_names_the_evenings_that_differ_sorted(monkeypatch):
    w = world()
    for day in (DAYS[2], DAYS[0]):
        record = w.store.load_run_record(f"soundtrack_measured_practice:{day}")
        record["title"], record["track_id"] = "Paper Boats", "999"
        w.store.save_run_record(record["run_id"], record)
    monkeypatch.setattr(atf, "fake_world", lambda: w)
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(EVO_MEMBER="t", EVO_GENOME=json.dumps(m11(echo="p75"))))
    assert code == 2
    assert out.strip() == f"[evolve_member] refused=faithful count=2 days={DAYS[0]},{DAYS[2]}"


def test_outside_github_actions_it_refuses_unless_it_is_the_local_fake(monkeypatch):
    code, out = command(monkeypatch, [], **fake_env())
    assert code == 2 and out.strip() == "[evolve_member] refused=actions"


def test_the_local_fake_refuses_inside_github_actions(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], actions="true", **fake_env())
    assert code == 2 and out.strip() == "[evolve_member] refused=local"


def test_the_local_fake_runs_and_prints_numbers_and_codes_only(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(EVO_MEMBER="t", EVO_GENOME=json.dumps(m11(echo="p75"))))
    assert code == 0
    for line in out.strip().splitlines():
        assert LINE_OF_TEXT.fullmatch(line), line
    assert "faithful=ok" in out and "status=picked" in out and "cost_usd=0" in out


@pytest.mark.parametrize("env,code_text", [({"EVO_GENOME": "{}"}, "genome"), ({"EVO_MEMBER": "a b"}, "member"),
                                           ({"EVO_DATES": "2026-11-20"}, "dates"), ({"EVO_CAP": "-1"}, "cap"),
                                           ({"EVO_MEMBER": "r", "EVO_GENOME": json.dumps(m11(voter="hydrogen"))}, "paid_gene")])
def test_a_refusal_prints_its_code_only(monkeypatch, env, code_text):
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(**env))
    assert code == 2 and out.strip() == "[evolve_member] refused=" + code_text


def test_inside_actions_a_run_without_its_commit_is_refused_before_the_store_is_opened(monkeypatch):
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.setattr(atf, "_real_world", lambda: pytest.fail("opened"))
    code, out = command(monkeypatch, [], actions="true", **fake_env())
    assert code == 2 and out.strip() == "[evolve_member] refused=commit"


def test_a_failure_after_the_run_record_is_made_marks_it_failed():
    class NoPicks(InMemoryStateStore):
        def save_run_record(self, run_id, record):
            if record.get("kind") == evo.PICK_KIND:
                raise OSError("no")
            super().save_run_record(run_id, record)

    w = world(store=NoPicks())
    with pytest.raises(atf.Refused) as stopped:
        go(w)
    assert stopped.value.code == "unstored"
    assert [r["status"] for r in runs(w.store)] == ["failed"]


class Failing(InMemoryStateStore):
    """A store that refuses the writes that match: a pick record, or the run record with a given status."""

    def __init__(self, picks=False, statuses=()):
        super().__init__()
        self.picks, self.statuses = picks, set(statuses)

    def save_run_record(self, run_id, record):
        if (self.picks and record.get("kind") == evo.PICK_KIND) or (record.get("kind") == evo.RUN_KIND and record.get("status") in self.statuses):
            raise OSError("no")
        super().save_run_record(run_id, record)


def test_a_failed_final_write_marks_the_run_failed_and_refuses():
    w = world(store=Failing(statuses={"picked"}))
    with pytest.raises(atf.Refused) as stopped:
        go(w)
    assert stopped.value.code == "unstored"
    assert [r["status"] for r in runs(w.store)] == ["failed"]
    assert len(w.store.load_run_records(kind=evo.PICK_KIND, limit=50)) == 3


@pytest.mark.parametrize("store", [lambda: Failing(picks=True, statuses={"failed"}), lambda: Failing(statuses={"picked", "failed"})])
def test_when_even_the_failed_mark_cannot_be_written_the_refusal_names_the_run(store):
    w = world(store=store())
    with pytest.raises(atf.Refused) as stopped:
        go(w, run_key="77-1")
    assert stopped.value.code == "unstored" and stopped.value.run == "77-1"
    assert evo.RUN_KIND + ":m11:77-1" in str(stopped.value)
    assert [r["status"] for r in runs(w.store)] == ["running"]


def test_the_log_names_the_run_key_of_a_run_left_running(monkeypatch):
    failing = Failing(statuses={"picked", "failed"})
    real = atf.fake_world
    monkeypatch.setattr(atf, "fake_world", lambda: real(three_nights(), store=failing))
    code, out = command(monkeypatch, ["--local-fake"], **fake_env())
    key = runs(failing)[0]["run"]
    assert code == 2 and out.strip() == "[evolve_member] refused=unstored run=" + key


def test_a_reader_counts_once_per_title_however_often_it_refused_it():
    w = world()
    record = atf.stored_nights(w.store, w.days)[1][DAYS[0]]
    answers = record["reader_answers"]["reader_1"]
    answers[1] = dict(answers[1], unfit="side")
    answers.append(dict(answers[1], unfit="preaches"))
    refusals, counted = evo.refusal_table(record, len(record["titles_named"]))
    assert refusals == {1: [("side", True)]}
    _, gone = evo.veto("majority_named_except_hurts", [[V()] * 4] * 3, refusals, counted)
    assert gone == set()
    assert set(refusals) == atf.votes_of(record, len(record["titles_named"]))[1]


def test_m11_with_no_genome_runs_the_m11_genome(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(EVO_GENOME=""))
    assert code == 0 and "status=picked" in out and "echo=off" in out
    assert evo.genome_for("m11", "  ") == evo.M11 and evo.genome_for("M11", "") == evo.M11


def test_m11_with_any_other_genome_is_refused_and_another_member_needs_one(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(EVO_GENOME=json.dumps(m11(echo="p75"))))
    assert code == 2 and out.strip() == "[evolve_member] refused=genome"
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(EVO_GENOME=json.dumps(m11(query_sources=["phrase", "unsaid"]))))
    assert code == 0
    code, out = command(monkeypatch, ["--local-fake"], **fake_env(EVO_MEMBER="t", EVO_GENOME=""))
    assert code == 2 and out.strip() == "[evolve_member] refused=genome"


def test_any_other_failure_prints_only_its_class_name(monkeypatch):
    monkeypatch.setattr(evo, "run", lambda *a, **k: (_ for _ in ()).throw(KeyError("a private title")))
    code, out = command(monkeypatch, ["--local-fake"], **fake_env())
    assert code == 2 and out.strip() == "[evolve_member] refused=error type=KeyError"


# the workflow


def body():
    return WORKFLOW.read_text(encoding="utf-8")


def block(source, start, end):
    return source[source.index(start):source.index(end, source.index(start))]


def test_the_guard_the_queue_and_the_permissions_are_arm_ts():
    ours, theirs = body(), ARM_T.read_text(encoding="utf-8")
    for start, end in (("\nconcurrency:\n", "\npermissions:\n"), ("\npermissions:\n", "\njobs:\n"), ("    if: >-\n", "    runs-on:"),
                       ("    env:\n", "    steps:\n")):
        assert block(ours, start, end) == block(theirs, start, end), start


def test_the_edition_window_gate_is_arm_ts_step_and_comes_before_any_install():
    def step(source):
        part = source.split("    steps:\n", 1)[1]
        return next(p for p in re.split(r"(?m)^      - ", part) if p.startswith("name: Refuse during the edition window"))

    assert step(body()) == step(ARM_T.read_text(encoding="utf-8"))
    assert body().index("name: Refuse during the edition window") < body().index("pip install")


def test_the_workflow_is_started_by_hand_reads_only_and_holds_no_secret():
    text = body()
    on = block(text, "\non:\n", "\nconcurrency:\n")
    assert "workflow_dispatch:" in on
    for trigger in ("schedule", "push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "contents: write" not in text and "secrets." not in text
    for banned in ("upload-artifact", "git push", "git commit", "GEMINI", "JAMENDO", "API_KEY", "--local-fake"):
        assert banned not in text, banned


def test_the_inputs_reach_the_command_through_the_environment_not_inline():
    text = body()
    on = block(text, "\non:\n", "\nconcurrency:\n")
    assert re.findall(r"\n      ([a-z_]+):\n", on) == ["member", "genome", "dates", "cap"]
    for name in ("member", "genome", "dates", "cap"):
        assert "EVO_" + name.upper() + ": " + chr(36) + "{{ inputs." + name + " }}" in text
    for part in re.split(r"(?m)^      - ", text.split("    steps:\n", 1)[1]):
        for run_block in re.findall(r"(?ms)^        run: (.*?)(?=^        \w|\Z)", part):
            assert chr(36) + "{{" not in run_block
    assert "run: python scripts/evolve_member.py" in text


def test_no_dollar_sign_in_the_script_or_its_tests():
    for path in (ROOT / "scripts/evolve_member.py", Path(__file__)):
        assert chr(36) not in path.read_text(encoding="utf-8"), path.name
