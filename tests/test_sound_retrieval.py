"""The retrieval of tracks for a night: each gene changes the ranking in the stated way. Fakes only; no model, no store."""
from __future__ import annotations

import math
import zlib

import numpy as np
import pytest

from src.sound import catalogue, measured, retrieval
from src.sound.retrieval import Genes, NightTexts, RetrievalError, ranked
from tests.test_catalogue_tags import tagged

VOCAB = ["harbour", "rain", "forest", "kiln", "market", "engine", "lantern", "calm", "melancholy", "jazz"]


def fake_embed(texts):
    """One axis for each word of a small vocabulary; a text counts the words it holds. The same text always gives the same vector."""
    return np.array([[text.casefold().replace(";", " ").replace(",", " ").split().count(word) for word in VOCAB] for text in texts], dtype="float32")


class Spy:
    """An embed function that remembers every batch it was asked for."""

    def __init__(self):
        self.batches = []

    def __call__(self, texts):
        self.batches.append(list(texts))
        return fake_embed(texts)

    @property
    def texts(self):
        return [text for batch in self.batches for text in batch]


def build(tracks):
    return catalogue.build(tracks, fake_embed, model="small-model", revision="r1")


# Titles and the tags of each. "Quiet Hours" says nothing in its title that a query could find: only its tag does.
TRACKS = [
    tagged("Harbour Rain", id="1", moods=["calm"]),
    tagged("Rain Harbour Lantern", id="2", moods=["calm"]),
    tagged("Harbour Lantern Rain Lights", id="3", moods=["calm"]),
    tagged("Forest Rain", id="4"),
    tagged("Kiln Harbour", id="5"),
    tagged("Quiet Hours", id="6", moods=["melancholy"], genres=["ambient"]),
    tagged("Market Day", id="7", genres=["jazz"], instruments=["piano"]),
    tagged("Engine Room", id="8"),
]
MADE = build(TRACKS)
NIGHT = NightTexts(unsaid="harbour rain", phrase="market", feeling="melancholy")


def ids(genes, night=NIGHT, made=MADE, embed=fake_embed, **more):
    return ranked(night, genes, made, embed, **more)


def plain(**changes):
    return Genes(**{"query_sources": ("unsaid",), "index_text": "title", "tags_fusion": False, "mmr": "off", "merge": "rrf", **changes})


# the genes


def test_genes_default_to_the_two_queries_title_only_no_fusion_no_mmr_and_the_old_quota_merge():
    genes = Genes()
    assert (genes.query_sources, genes.index_text, genes.tags_fusion, genes.mmr, genes.merge) == (
        ("unsaid", "phrase"), "title", False, "off", "quota")


def test_sources_are_kept_in_one_fixed_order_whatever_order_they_are_given_in():
    assert Genes(query_sources=["feeling", "unsaid"]).query_sources == ("unsaid", "feeling")
    assert Genes(query_sources=("phrase", "unsaid", "feeling")).query_sources == ("unsaid", "phrase", "feeling")


def test_a_config_round_trips_and_is_read_whole():
    config = {"query_sources": ["unsaid", "feeling"], "index_text": "title+tags", "tags_fusion": True, "mmr": 0.7, "merge": "rrf"}
    genes = Genes.from_config(config)
    assert genes == Genes(query_sources=("unsaid", "feeling"), index_text="title+tags", tags_fusion=True, mmr=0.7, merge="rrf")
    assert genes.config() == config
    assert Genes.from_config({**config, "mmr": "off"}).config()["mmr"] == "off"


@pytest.mark.parametrize("config", [
    {"query_sources": ["unsaid"], "index_text": "title", "tags_fusion": False, "mmr": "off"},
    {"query_sources": ["unsaid"], "index_text": "title", "tags_fusion": False, "merge": "quota"},
    {"query_sources": ["unsaid"], "index_text": "title", "tags_fusion": False, "mmr": "off", "merge": "quota", "extra": 1},
])
def test_a_config_with_a_missing_or_unknown_key_is_refused(config):
    with pytest.raises(RetrievalError):
        Genes.from_config(config)


@pytest.mark.parametrize("changes", [
    {"query_sources": ()},
    {"query_sources": ("unsaid", "unsaid")},
    {"query_sources": ("unsaid", "posts")},
    {"query_sources": "unsaid"},
    {"query_sources": (3,)},
    {"index_text": "tags"},
    {"index_text": "Title"},
    {"index_text": None},
    {"tags_fusion": 1},
    {"tags_fusion": "yes"},
    {"mmr": 0.6},
    {"mmr": "0.5"},
    {"mmr": True},
    {"mmr": 1},
    {"mmr": None},
    {"mmr": "on"},
    {"merge": "RRF"},
    {"merge": "concat"},
    {"merge": None},
    {"merge": True},
])
def test_an_unknown_value_is_refused(changes):
    with pytest.raises(RetrievalError):
        Genes(**changes)


@pytest.mark.parametrize("value", ["off", 0.5, 0.7, 0.9])
def test_every_named_mmr_value_is_taken(value):
    assert Genes(mmr=value).mmr == value


@pytest.mark.parametrize("value", ["quota", "rrf"])
def test_both_merge_values_are_taken(value):
    assert Genes(merge=value).merge == value and Genes(merge=value).config()["merge"] == value


def test_genes_are_frozen():
    genes = Genes()
    with pytest.raises(Exception):
        genes.mmr = 0.5


# the texts of a night


@pytest.mark.parametrize("feeling", [None, "", "   "])
def test_a_feeling_source_without_feeling_text_is_refused_before_anything_is_embedded(feeling):
    spy = Spy()
    with pytest.raises(RetrievalError):
        ranked(NightTexts(unsaid="harbour", phrase="market", feeling=feeling), Genes(query_sources=("unsaid", "feeling")), MADE, spy)
    assert spy.batches == []


def test_a_night_without_feeling_is_fine_when_no_gene_asks_for_it():
    assert ranked(NightTexts(unsaid="harbour rain", phrase="market"), plain(), MADE, fake_embed)


@pytest.mark.parametrize("source", ["unsaid", "phrase"])
def test_a_blank_text_for_a_chosen_source_is_refused(source):
    with pytest.raises(RetrievalError):
        ranked(NightTexts(unsaid=" ", phrase=" "), plain(query_sources=(source,)), MADE, fake_embed)


def test_a_blank_text_of_a_source_that_is_not_chosen_does_not_matter():
    assert ranked(NightTexts(unsaid="harbour", phrase=""), plain(), MADE, fake_embed)


def test_any_object_with_the_texts_as_attributes_is_a_night():
    class Mine:
        unsaid, phrase, feeling = "harbour rain", "market", None

    assert ids(plain(), night=Mine()) == ids(plain())


def test_an_embed_function_that_gives_the_wrong_shape_is_refused():
    with pytest.raises(RetrievalError):
        ranked(NIGHT, plain(), MADE, lambda texts: np.zeros((len(texts) + 1, len(VOCAB))))
    with pytest.raises(RetrievalError):
        ranked(NIGHT, plain(), MADE, lambda texts: np.zeros((len(texts), len(VOCAB) + 1)))


# one source, title only: plain nearness


def test_the_nearest_track_comes_first_and_the_answer_is_a_list_of_track_ids():
    found = ids(plain())
    assert found[0] == "1" and all(isinstance(one, str) for one in found)
    assert len(found) == len(set(found)) == len(TRACKS)


def test_the_list_is_cut_at_top_and_by_default_at_300():
    assert retrieval.TOP == 300
    assert len(ids(plain(), top=3)) == 3 and ids(plain(), top=3) == ids(plain())[:3]
    many = build([tagged(f"Harbour Rain {chr(97 + n // 26)}{chr(97 + n % 26)}", id=str(n)) for n in range(320)])
    assert len(ranked(NIGHT, plain(), many, fake_embed)) == 300


def test_a_non_positive_top_is_refused():
    for top in (0, -1, 2.5, True):
        with pytest.raises(RetrievalError):
            ids(plain(), top=top)


def test_an_empty_catalogue_gives_an_empty_list():
    assert ranked(NIGHT, plain(), build([]), fake_embed) == []


def test_the_order_is_the_order_of_catalogue_nearest_titles_for_one_query():
    found = ids(plain())
    old = catalogue.nearest_titles(MADE, fake_embed, "harbour rain", "market", near_unsaid=len(MADE.rows), near_phrase=0)
    assert found == [item["id"] for entry in old for item in entry["tracks"]]


def test_the_order_is_the_order_of_measured_titles_near_for_one_text():
    reader = measured.Reader(fake_embed, lambda text: [(word, 3000, True) for word in text.split()], lambda word: word)
    near = measured.Titles(MADE, reader).near(reader, ["harbour rain"])[:, 0]
    keys = [catalogue.title_key(row["title"]) for row in MADE.rows]
    by_measure = sorted(range(len(keys)), key=lambda n: (-round(float(near[n]), measured.PLACES), keys[n]))
    assert ids(plain()) == [MADE.rows[n]["tracks"][0]["id"] for n in by_measure]


def test_the_title_index_uses_the_stored_title_vectors_and_embeds_only_the_queries():
    spy = Spy()
    ranked(NIGHT, Genes(query_sources=("unsaid", "phrase")), MADE, spy)
    assert len(spy.texts) == 2 and all(text.startswith(catalogue.QUERY_PREFIX) for text in spy.texts)


def test_the_same_inputs_give_the_same_list_every_time():
    genes = Genes(query_sources=("unsaid", "phrase", "feeling"), index_text="title+tags", tags_fusion=True, mmr=0.7)
    assert ids(genes) == ids(genes) == ids(genes, made=build(TRACKS[::-1]))


def test_the_list_does_not_depend_on_the_order_of_the_catalogue_rows():
    turned = catalogue.Catalogue(MADE.rows[::-1], MADE.vectors[::-1], "small-model", "r1")
    for genes in (plain(), Genes(query_sources=("unsaid", "phrase", "feeling"), tags_fusion=True, mmr=0.5)):
        assert ids(genes, made=turned) == ids(genes)


def test_equal_scores_are_ordered_by_title_key_then_track_id():
    quiet = NightTexts(unsaid="calm", phrase="calm")
    assert ids(plain(), night=quiet) == [row["tracks"][0]["id"] for row in MADE.rows]  # the rows are in title-key order
    twin = build([tagged("Harbour Rain", id="20"), tagged("Harbour Rain", id="10"), tagged("Forest Rain", id="30")])
    assert ranked(NightTexts(unsaid="harbour", phrase=""), plain(), twin, fake_embed) == ["20", "10", "30"]  # a row keeps its tracks in order


def test_tracks_of_one_title_share_the_title_vector_and_follow_each_other():
    twin = build([tagged("Harbour Rain", id="1"), tagged("Forest Rain", id="2"), tagged("Harbour Rain", id="3")])
    assert ranked(NightTexts(unsaid="harbour", phrase=""), plain(), twin, fake_embed) == ["1", "3", "2"]


# the index text


def test_the_text_of_a_track_is_its_title_with_its_own_moods_genres_and_instruments_and_nothing_empty():
    spy = Spy()
    two = build([tagged("Cafe Rain", id="1", moods=["warm", "calm"], genres=["jazz"], instruments=["piano"]),
                 tagged("cafe rain", id="2", moods=["sad"]), tagged("Bare Title", id="3")])
    ranked(NIGHT, plain(index_text="title+tags"), two, spy)
    assert sorted(text for text in spy.texts if not text.startswith(catalogue.QUERY_PREFIX)) == sorted([
        "Bare Title", "Cafe Rain; moods: calm, warm; genres: jazz; instruments: piano", "Cafe Rain; moods: sad"])


def test_a_tag_only_hit_is_found_by_title_plus_tags_and_not_by_title_only():
    night = NightTexts(unsaid="harbour melancholy", phrase="")
    assert "6" not in ids(plain(), night=night, top=3)
    assert "6" in ids(plain(index_text="title+tags"), night=night, top=3)


def test_each_track_of_one_title_gets_its_own_vector_from_its_own_tags():
    two = build([tagged("Cafe Rain", id="1", moods=["melancholy"]), tagged("Cafe Rain", id="2", moods=["jazz"]), tagged("Other Place", id="3")])
    night = NightTexts(unsaid="melancholy", phrase="")
    assert ranked(night, plain(index_text="title+tags"), two, fake_embed)[0] == "1"
    # the title is as near as its nearest track, and brings all its tracks in the order of its row
    assert ranked(NightTexts(unsaid="jazz", phrase=""), plain(index_text="title+tags"), two, fake_embed) == ["1", "2", "3"]
    other = build([tagged("Cafe Rain", id="1", moods=["melancholy"]), tagged("Cafe Rain", id="2", moods=["calm"]), tagged("Zed Piece", id="3", moods=["jazz"])])
    assert ranked(NightTexts(unsaid="jazz", phrase=""), plain(index_text="title+tags"), other, fake_embed) == ["3", "1", "2"]


def test_a_prepared_index_gives_the_same_list_and_asks_the_model_for_nothing_more():
    spy = Spy()
    genes = plain(index_text="title+tags")
    index = retrieval.build_index(MADE, spy, "title+tags")
    after_build = len(spy.batches)
    assert after_build >= 1
    assert ranked(NIGHT, genes, MADE, spy, index=index) == ranked(NIGHT, genes, MADE, fake_embed)
    assert len(spy.texts) == len(TRACKS) + 1  # the documents once, and one query
    with pytest.raises(RetrievalError):
        ranked(NIGHT, plain(), MADE, fake_embed, index=index)  # an index of another index text


# tags fusion


def test_a_track_found_only_by_its_tags_is_found_with_fusion_on_and_not_off():
    night = NightTexts(unsaid="harbour melancholy", phrase="")
    assert "6" not in ids(plain(tags_fusion=False), night=night, top=3)
    assert "6" in ids(plain(tags_fusion=True), night=night, top=3)


def test_with_fusion_on_a_title_match_and_a_tag_match_together_beat_either_alone():
    found = ids(plain(tags_fusion=True), night=NightTexts(unsaid="harbour calm", phrase=""))
    assert set(found[:3]) == {"1", "2", "3"}  # three title hits that are also tagged calm
    assert found[3] == "5" and found.index("6") > 3


def test_a_tag_is_matched_by_whole_words_without_case_or_accents():
    cased = build([tagged("Zed One", id="1", moods=["Mélancholy"]), tagged("Harbour Rain", id="2"), tagged("Forest Walk", id="3")])
    night = NightTexts(unsaid="harbour MELANCHOLY", phrase="")
    assert ranked(night, plain(tags_fusion=True), cased, fake_embed, top=2) == ["1", "2"]
    part = build([tagged("Zed One", id="1", moods=["melancholy"]), tagged("Harbour Rain", id="2"), tagged("Forest Walk", id="3")])
    assert ranked(NightTexts(unsaid="harbour melan", phrase=""), plain(tags_fusion=True), part, fake_embed, top=1) == ["2"]


def test_a_rarer_tag_word_counts_for_more_than_a_common_one():
    many = build([tagged(f"Plain {chr(97 + n)}", id=str(n), moods=["calm"]) for n in range(6)] + [tagged("Plain z", id="9", moods=["melancholy"]), tagged("Harbour Rain", id="10")])
    index = retrieval.build_index(many, fake_embed, "title")
    assert retrieval.keyword_ranked(index, "calm melancholy") == ["9", "0", "1", "2", "3", "4", "5"]  # the tracks with no tag hit are not listed
    assert retrieval.keyword_ranked(index, "the nothing") == []


def test_the_bm25_average_length_is_taken_over_the_tracks_that_have_tags():
    five = build([tagged("Aa One", id="1", moods=["calm"]), tagged("Bb Two", id="2", moods=["calm", "warm", "soft"]),
                  tagged("Cc Three", id="3"), tagged("Dd Four", id="4")])
    index = retrieval.build_index(five, fake_embed, "title")
    idf = math.log(1 + (4 - 2 + 0.5) / (2 + 0.5))
    average = (1 + 3) / 2
    expected = [idf * (retrieval.BM25_K1 + 1) / (1 + retrieval.BM25_K1 * (1 - retrieval.BM25_B + retrieval.BM25_B * n / average)) for n in (1, 3)]
    assert retrieval._keyword_scores(index, "calm").tolist() == pytest.approx(expected + [0.0, 0.0], abs=1e-9)
    assert retrieval.keyword_ranked(index, "calm") == ["1", "2"]


def test_fusion_changes_nothing_for_a_night_whose_words_are_in_no_tag():
    night = NightTexts(unsaid="harbour rain", phrase="")
    bare = build([tagged(row_title, id=str(n)) for n, row_title in enumerate(["Harbour Rain", "Rain Harbour Lantern", "Forest Rain", "Market Day"])])
    assert ranked(night, plain(tags_fusion=True), bare, fake_embed) == ranked(night, plain(tags_fusion=False), bare, fake_embed)


def test_the_fusion_is_reciprocal_rank_with_k_60():
    assert retrieval.RRF_K == 60
    assert retrieval.rrf_scores([[0, 1, 2], [2]], 3) == pytest.approx([1 / 61, 1 / 62, 1 / 63 + 1 / 61])


# diversity


def test_mmr_off_keeps_the_near_duplicates_together_and_mmr_half_spreads_them():
    night = NightTexts(unsaid="harbour rain", phrase="")
    off = ids(plain(), night=night, top=6)
    half = ids(plain(mmr=0.5), night=night, top=6)
    kin = {"1", "2", "3"}
    assert set(off[:3]) == kin
    assert len(kin & set(half[:3])) < 3 and half[0] == off[0]
    assert set(half) == set(off)  # the same tracks, a different order


def test_a_higher_lambda_spreads_less():
    night = NightTexts(unsaid="harbour rain", phrase="")
    placed = {value: [ids(plain(mmr=value), night=night, top=6).index(track) for track in ("2", "3")] for value in (0.5, 0.7, 0.9)}
    assert sum(placed[0.5]) >= sum(placed[0.7]) >= sum(placed[0.9])
    assert sum(placed[0.5]) > sum(placed[0.9])


def test_mmr_works_over_the_top_list_only_and_never_adds_a_track():
    night = NightTexts(unsaid="harbour rain", phrase="")
    assert set(ids(plain(mmr=0.5), night=night, top=4)) == set(ids(plain(), night=night, top=4))


def test_mmr_with_one_track_or_none_returns_it():
    assert ids(plain(mmr=0.5), top=1) == ids(plain(), top=1)
    assert ranked(NIGHT, plain(mmr=0.5), build([]), fake_embed) == []


# more than one query


def test_a_track_only_the_phrase_finds_is_in_the_list_with_two_sources_and_not_with_one():
    night = NightTexts(unsaid="harbour", phrase="market")
    assert "7" not in ids(plain(), night=night, top=4)
    assert "7" in ids(plain(query_sources=("unsaid", "phrase")), night=night, top=4)


def test_a_track_only_the_feeling_finds_is_in_the_list_when_that_source_is_chosen():
    night = NightTexts(unsaid="harbour", phrase="harbour", feeling="engine")
    assert "8" not in ids(plain(query_sources=("unsaid", "phrase")), night=night, top=4)
    assert "8" in ids(plain(query_sources=("unsaid", "phrase", "feeling")), night=night, top=4)


def test_the_order_in_which_sources_are_named_changes_nothing():
    assert ids(Genes(query_sources=("phrase", "unsaid"))) == ids(Genes(query_sources=("unsaid", "phrase")))


def test_two_lists_are_fused_by_reciprocal_rank_so_a_track_high_in_both_comes_first():
    night = NightTexts(unsaid="harbour rain lantern", phrase="harbour rain market")
    found = ids(plain(query_sources=("unsaid", "phrase")), night=night)
    assert set(found[:3]) == {"1", "2", "3"}


def test_a_tie_of_mirrored_ranks_is_ordered_by_title_key():
    both = build([tagged("Alpha Forest", id="2"), tagged("Zulu Harbour", id="1")])
    night = NightTexts(unsaid="harbour forest forest", phrase="harbour harbour forest")
    assert ranked(night, plain(query_sources=("unsaid", "phrase")), both, fake_embed) == ["2", "1"]


def test_fusion_and_several_sources_and_mmr_work_together():
    genes = Genes(query_sources=("unsaid", "phrase", "feeling"), index_text="title+tags", tags_fusion=True, mmr=0.7)
    found = ids(genes, top=5)
    assert len(found) == 5 and len(set(found)) == 5 and set(found) <= {str(n) for n in range(1, 9)}


# the quota merge: the old list of nearest_titles, exactly

def baseline():
    return Genes(query_sources=("unsaid", "phrase"), index_text="title", tags_fusion=False, mmr="off", merge="quota")


def old_list(night, made=MADE, first=250, later=50):
    entries = catalogue.nearest_titles(made, fake_embed, night.unsaid, night.phrase, near_unsaid=first, near_phrase=later)
    return [item["id"] for entry in entries for item in entry["tracks"]]


def sized(monkeypatch, first, later):
    monkeypatch.setattr(retrieval, "NEAR_FIRST", first)
    monkeypatch.setattr(retrieval, "NEAR_LATER", later)


def test_the_quota_sizes_are_those_of_the_old_search():
    assert (retrieval.NEAR_FIRST, retrieval.NEAR_LATER, retrieval.LATER_POOL) == (
        catalogue.NEAR_UNSAID, catalogue.NEAR_PHRASE, catalogue.PHRASE_POOL) == (250, 50, 400)


def test_the_baseline_genes_are_the_defaults_and_give_the_list_of_nearest_titles_in_order():
    assert baseline() == Genes()
    for night in (NIGHT, NightTexts(unsaid="harbour", phrase="market"), NightTexts(unsaid="calm", phrase="calm")):
        assert ids(baseline(), night=night) == old_list(night)


@pytest.mark.parametrize("first,later", [(3, 2), (1, 1), (4, 0), (2, 5), (8, 8)])
def test_the_baseline_equals_nearest_titles_with_small_quotas(monkeypatch, first, later):
    sized(monkeypatch, first, later)
    for night in (NightTexts(unsaid="harbour", phrase="market"), NightTexts(unsaid="harbour rain", phrase="rain forest"),
                  NightTexts(unsaid="market", phrase="harbour")):
        assert ids(baseline(), night=night) == old_list(night, first=first, later=later)


def test_the_phrase_adds_only_titles_the_unsaid_list_did_not_take(monkeypatch):
    sized(monkeypatch, 3, 2)
    night = NightTexts(unsaid="harbour", phrase="harbour market")
    found = ids(baseline(), night=night)
    assert len(found) == len(set(found)) == 5 and found == old_list(night, first=3, later=2)


def test_the_phrase_list_is_cut_from_its_first_400_titles_as_in_the_old_search(monkeypatch):
    sized(monkeypatch, 2, 2)
    monkeypatch.setattr(retrieval, "LATER_POOL", 3)
    monkeypatch.setattr(catalogue, "PHRASE_POOL", 3)
    night = NightTexts(unsaid="harbour", phrase="harbour")
    assert ids(baseline(), night=night) == old_list(night, first=2, later=2)


def test_the_quota_counts_titles_and_gives_all_the_tracks_of_a_title_in_the_order_of_the_row(monkeypatch):
    sized(monkeypatch, 2, 1)
    many = build([tagged("Harbour Rain", id="30"), tagged("Harbour Rain", id="20"), tagged("Harbour Lantern", id="10"),
                  tagged("Forest Rain", id="40"), tagged("Forest Rain", id="50"), tagged("Market Day", id="60"), tagged("Market Day", id="5")])
    for night in (NightTexts(unsaid="harbour", phrase="market"), NightTexts(unsaid="rain", phrase="forest"), NightTexts(unsaid="market", phrase="rain")):
        assert ids(baseline(), night=night, made=many) == old_list(night, many, first=2, later=1)


def test_with_one_source_the_quota_is_that_sources_first_titles(monkeypatch):
    sized(monkeypatch, 3, 2)
    assert ids(Genes(query_sources=("unsaid",)), night=NIGHT) == old_list(NightTexts(unsaid="harbour rain", phrase=""), first=3, later=0)


def test_the_list_is_cut_at_top_after_the_quota_merge(monkeypatch):
    sized(monkeypatch, 3, 2)
    night = NightTexts(unsaid="harbour", phrase="market")
    assert ids(baseline(), night=night, top=4) == old_list(night, first=3, later=2)[:4]


def test_a_third_source_adds_its_own_new_titles_after_the_phrase(monkeypatch):
    sized(monkeypatch, 2, 1)
    night = NightTexts(unsaid="harbour", phrase="market", feeling="engine")
    found = ids(Genes(query_sources=("unsaid", "phrase", "feeling")), night=night)
    assert found[:3] == old_list(night, first=2, later=1)[:3] and len(found) == 4 and found[3] == "8"


def test_quota_applies_among_the_sources_and_keyword_fusion_is_rrf_inside_each_source(monkeypatch):
    sized(monkeypatch, 3, 1)
    night = NightTexts(unsaid="harbour melancholy", phrase="market")
    off = ids(baseline(), night=night)
    on = ids(Genes(query_sources=("unsaid", "phrase"), tags_fusion=True), night=night)
    assert "6" not in off and "7" in off
    assert on[0] == "6" and len(on) == 4 and "7" in on and on[:3] != off[:3]


def test_mmr_after_the_quota_merge_reorders_the_same_tracks():
    night = NightTexts(unsaid="harbour rain", phrase="forest")
    assert set(ids(Genes(mmr=0.5), night=night, top=6)) == set(ids(Genes(), night=night, top=6))


def test_quota_gives_the_same_list_whatever_the_order_the_sources_are_named_in():
    assert ids(Genes(query_sources=("phrase", "unsaid"))) == ids(Genes(query_sources=("unsaid", "phrase")))


# the same list as the old search, at the size of the real catalogue


def seeded_embed(texts):
    """A fixed random vector for each text: near-equal scores happen, as they do with a real model."""
    return np.array([np.random.default_rng(zlib.crc32(text.encode())).normal(size=16) for text in texts], dtype="float32")


def letters(n):
    return "".join(chr(97 + n // 26 ** k % 26) for k in range(3))


def big_catalogue():
    tracks = []
    for n in range(3000):
        tracks.append(tagged(f"Moon {letters(n)}q", id=str(2 * n)))
        if n % 4 == 0:
            tracks.append(tagged(f"Moon {letters(n)}q", id=str(2 * n + 1)))
    return catalogue.build(tracks, seeded_embed, model="small-model", revision="r1")


def test_the_baseline_equals_nearest_titles_flattened_at_the_real_size_over_many_nights():
    made = big_catalogue()
    assert len(made.rows) == 3000 and any(len(row["tracks"]) == 2 for row in made.rows)
    assert (retrieval.NEAR_FIRST, retrieval.NEAR_LATER, retrieval.LATER_POOL, retrieval.TOP) == (250, 50, 400, 300)
    longest = 0
    for n in range(24):
        night = NightTexts(unsaid=f"unsaid {n}", phrase=f"phrase {n}")
        entries = catalogue.nearest_titles(made, seeded_embed, night.unsaid, night.phrase)
        old = [item["id"] for entry in entries for item in entry["tracks"]]
        assert len(entries) == 300
        assert ranked(night, Genes(), made, seeded_embed) == old
        longest = max(longest, len(old))
    assert longest > 300  # top counts titles: a title with two tracks adds both


def test_the_old_search_and_retrieval_share_one_scoring_function():
    vectors = MADE.vectors.astype("float32")
    query = fake_embed(["harbour rain"])[0]
    assert list(catalogue.nearest_order(vectors, query)) == list(np.argsort(-(vectors @ query), kind="stable"))


# top counts titles


def test_top_counts_titles_and_every_track_of_a_title_follows_in_the_order_of_its_row():
    multi = build([tagged("Harbour Rain", id="30"), tagged("Harbour Rain", id="20"), tagged("Forest Rain", id="40"),
                   tagged("Forest Rain", id="50"), tagged("Market Day", id="60")])
    night = NightTexts(unsaid="harbour", phrase="")
    assert ranked(night, plain(), multi, fake_embed, top=1) == ["30", "20"]
    assert ranked(night, plain(), multi, fake_embed, top=2) == ["30", "20", "40", "50"]
    assert ranked(night, plain(mmr=0.5), multi, fake_embed, top=2) == ["30", "20", "40", "50"]


def test_with_title_plus_tags_top_counts_titles_and_a_title_brings_all_its_tracks_in_row_order():
    two = build([tagged("Cafe Rain", id="1", moods=["calm"]), tagged("Cafe Rain", id="2", moods=["jazz"]),
                 tagged("Other Place", id="3", moods=["melancholy"])])
    genes = plain(index_text="title+tags")
    night = NightTexts(unsaid="jazz", phrase="")
    assert ranked(night, genes, two, fake_embed, top=1) == ["1", "2"]
    assert ranked(night, genes, two, fake_embed, top=2) == ["1", "2", "3"]


def test_hubness_counts_the_tracks_of_the_top_titles():
    multi = build([tagged("Harbour Rain", id="30"), tagged("Harbour Rain", id="20"), tagged("Forest Rain", id="40")])
    seen = retrieval.hubness([NightTexts(unsaid="harbour", phrase="")] * 2, plain(), multi, fake_embed, top=1)
    assert seen.counts == {"30": 2, "20": 2}


# refusals come before any embedding


def test_hubness_checks_the_nights_and_top_before_it_embeds_the_tracks():
    calls = []

    def counting(texts):
        calls.append(len(texts))
        return fake_embed(texts)

    genes = Genes(query_sources=("unsaid",), index_text="title+tags")
    good = NightTexts(unsaid="harbour", phrase="")
    for nights, top in (([good, NightTexts(unsaid=" ", phrase="")], 300), ([good], 0), ([good], True)):
        with pytest.raises(RetrievalError):
            retrieval.hubness(nights, genes, MADE, counting, top=top)
    with pytest.raises(RetrievalError):
        ranked(NightTexts(unsaid=" ", phrase=""), genes, MADE, counting)
    assert calls == []


def test_an_index_of_other_vectors_with_the_same_ids_is_refused():
    index = retrieval.build_index(MADE, fake_embed, "title")
    other = catalogue.Catalogue(MADE.rows, MADE.vectors[::-1].copy(), MADE.model, MADE.revision)
    with pytest.raises(RetrievalError):
        ranked(NIGHT, plain(), other, fake_embed, index=index)
    assert ranked(NIGHT, plain(), MADE, fake_embed, index=index) == ids(plain())


def test_an_index_of_other_tags_with_the_same_ids_and_vectors_is_refused():
    index = retrieval.build_index(MADE, fake_embed, "title+tags")
    tagged_again = build([tagged(t["title"], id=t["id"], moods=["other"]) for t in TRACKS])
    with pytest.raises(RetrievalError):
        ranked(NIGHT, plain(index_text="title+tags"), tagged_again, fake_embed, index=index)


# hubness


def test_hubness_counts_in_how_many_nights_each_track_enters_the_top_list():
    nights = [NightTexts(unsaid="harbour", phrase=""), NightTexts(unsaid="harbour rain", phrase=""), NightTexts(unsaid="market", phrase="")]
    seen = retrieval.hubness(nights, plain(), MADE, fake_embed, top=2)
    expected = {}
    for night in nights:
        for track in ids(plain(), night=night, top=2):
            expected[track] = expected.get(track, 0) + 1
    assert seen.counts == expected and seen.nights == 3


def test_hubness_reports_the_top_one_percent_with_a_floor_of_one_track_ties_by_id():
    nights = [NightTexts(unsaid="harbour", phrase="")] * 4
    seen = retrieval.hubness(nights, plain(), MADE, fake_embed, top=3)
    assert len(seen.hubs) == 1 and seen.hubs[0][1] == 4
    big = build([tagged(f"Harbour {chr(97 + n // 26)}{chr(97 + n % 26)}", id=str(n)) for n in range(250)])
    wide = retrieval.hubness(nights, plain(), big, fake_embed, top=5)
    assert len(wide.hubs) == math.ceil(250 * 0.01) == 3
    assert [track for track, _ in wide.hubs] == sorted(wide.counts, key=lambda track: (-wide.counts[track], track))[:3]
    assert len(retrieval.hubness(nights, plain(), big, fake_embed, top=5, share=0.1).hubs) == 5  # only five tracks entered at all


def test_hubness_builds_the_index_once_for_all_nights():
    spy = Spy()
    nights = [NightTexts(unsaid="harbour", phrase=""), NightTexts(unsaid="market", phrase="")]
    retrieval.hubness(nights, plain(index_text="title+tags"), MADE, spy, top=2)
    documents = [text for text in spy.texts if not text.startswith(catalogue.QUERY_PREFIX)]
    assert len(documents) == len(MADE.rows)


def test_hubness_refuses_what_ranked_refuses_and_has_no_nights_to_count_for_an_empty_run():
    with pytest.raises(RetrievalError):
        retrieval.hubness([NightTexts(unsaid="harbour", phrase="")], Genes(query_sources=("unsaid", "feeling")), MADE, fake_embed)
    empty = retrieval.hubness([], plain(), MADE, fake_embed)
    assert empty.counts == {} and empty.hubs == [] and empty.nights == 0


def test_mmr_does_not_change_which_tracks_enter_the_top_list_so_not_the_hubness():
    nights = [NightTexts(unsaid="harbour rain", phrase=""), NightTexts(unsaid="forest", phrase="")]
    assert retrieval.hubness(nights, plain(mmr=0.5), MADE, fake_embed, top=4).counts == retrieval.hubness(nights, plain(), MADE, fake_embed, top=4).counts
