"""Tests for the private "why" block and the command that prints one night in plain words."""
import importlib.util
import json
from pathlib import Path

import pytest

from src.zeitgeist import run_record, why

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "why_this_one.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("why_this_one", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CANDIDATES = [{"word": "Lantern", "fit": "strong"}, {"word": "Kettle", "fit": "weak"}]
NOTICE = {
    "status": "ok", "reason": None,
    "words": [{"word": "Lantern", "fit": "close", "angle": "light at dusk", "posts": ["a"]}],
    "says_beyond": "a mood of waiting", "objection": "only two posts", "runner_up": "Kettle",
    "supported": True, "posts": ["a", "b"],
}


def _photo(photo_id, composite, semantic=0.5, **extra):
    return {"render_call": 1, "chosen": False, "photo_id": photo_id, "unsplash_url": f"https://example.test/{photo_id}", "semantic_alignment": semantic,
            "compositional_clarity": 0.4, "editorial_memorability": 0.3, "composite_score": composite, **extra}


def _build(**over):
    args = dict(published_word="Lantern", first_word="Lantern", candidate_words=CANDIDATES, notice=NOTICE,
                photo_rows=[_photo("p1", 70, chosen=True)], render_calls=1,
                visual_medium="PHOTOGRAPHY")
    args.update(over)
    return why.build_why(**args)


# --- switch ---

def test_switch_is_on_only_for_one():
    assert why.SWITCH_ENV == "ZEITGEIST_WHY"
    assert why.why_enabled({"ZEITGEIST_WHY": "1"}) is True
    assert why.why_enabled({"ZEITGEIST_WHY": "true"}) is False
    assert why.why_enabled({}) is False


def test_switch_reads_process_environment_by_default(monkeypatch):
    monkeypatch.setenv("ZEITGEIST_WHY", "1")
    assert why.why_enabled() is True


# --- build_why ---

def test_word_block_from_notice():
    block = _build()
    assert block["status"] == "ok" and block["reason"] is None
    word = block["word"]
    assert word["published"] == "Lantern" and word["first_pass"] == "Lantern" and word["applies"] is True
    assert word["fit"] == "close" and word["angle"] == "light at dusk" and word["posts"] == ["a"]
    assert word["says_beyond"] == "a mood of waiting" and word["objection"] == "only two posts"
    assert word["runner_up"] == {"word": "Kettle", "fit": "weak"}
    assert word["supported"] is True


def test_without_notice_fit_comes_from_candidates_and_supported_is_none():
    word = _build(notice=None)["word"]
    assert word["fit"] == "strong" and word["supported"] is None
    assert word["angle"] is None and word["objection"] is None and word["runner_up"] is None


def test_runner_up_not_in_candidates_has_no_fit():
    notice = dict(NOTICE, runner_up="Unlisted")
    assert _build(notice=notice)["word"]["runner_up"] == {"word": "Unlisted", "fit": None}


def test_photo_recovery_changed_the_word():
    word = _build(published_word="Ember")["word"]
    assert word["applies"] is False and word["published"] == "Ember" and word["first_pass"] == "Lantern"
    assert word["fit"] == "close"


def test_photos_top_three_plus_published_and_only_listed_fields():
    rows = [
        _photo("a", 60, image_bytes=b"\x00\x01", image_data_uri="data:image/png;base64,AAAA"),
        _photo("b", 90), _photo("c", 80), _photo("d", 80, semantic=0.9), _photo("low", 10, chosen=True),
    ]
    photos = _build(photo_rows=rows)["photos"]
    assert [p["photo_id"] for p in photos] == ["b", "d", "c", "low"]
    assert [p["published"] for p in photos] == [False, False, False, True]
    assert set(photos[0]) == {"photo_id", "link", "semantic_alignment", "compositional_clarity",
                              "editorial_memorability", "composite_score", "safety_pass", "published"}


def test_published_photo_inside_top_three_is_not_repeated():
    rows = [_photo("a", 90), _photo("b", 80, chosen=True)]
    photos = _build(photo_rows=rows)["photos"]
    assert [p["photo_id"] for p in photos] == ["a", "b"]


def test_photos_judged_in_an_earlier_render_are_left_out():
    """Photo recovery renders again, often for another word, so the earlier scores do not compare."""
    rows = [_photo("old", 95), _photo("new", 80, render_call=2, chosen=True)]
    assert [p["photo_id"] for p in _build(photo_rows=rows, render_calls=2)["photos"]] == ["new"]
    # A third render that made an image judged no photo, so there is none to show.
    assert _build(photo_rows=rows, render_calls=3)["photos"] == []


def test_result_is_plain_json_even_when_rows_carry_bytes():
    rows = [_photo("a", 90, image_bytes=b"\xff", image_data_uri="data:image/png;base64,AAAA")]
    block = _build(photo_rows=rows)
    json.dumps(block)
    run_record._plain(block)


def test_error_returns_failed_with_class_name():
    block = _build(photo_rows=[5])
    assert block["status"] == "failed" and block["reason"] == "TypeError"
    assert block["photos"] == []


def test_bad_candidates_do_not_raise():
    block = _build(candidate_words=None, notice=None, photo_rows=None)
    assert block["status"] in {"ok", "failed"}
    assert block["photos"] == []


# --- the command ---

EVIDENCE = (
    "- Cluster g1: commission_score=1.00, velocity=0.50, orbit_resonance=0.20, keywords=['tea'], "
    "sample_titles=['Kettle on the hob', 'Steam at six']\n"
    "- Cluster g2: commission_score=0.90, velocity=0.40, orbit_resonance=0.10, keywords=['lamp', 'dusk'], "
    "sample_titles=['2.1 Lamp in the window', \"2.2 It's dusk again\"]\n"
    "- Link l1: groups=['g1', 'g2'], realms=['a'], sources=2, similarity=0.50, keywords=[], "
    "sample_titles=['Tea and lamps']"
)


def _record(**over):
    record = {
        "kind": "daily_run", "date": "2026-12-01", "written_at": "2026-12-01T08:00:00+00:00",
        "word": "Lantern", "gloss": "a light carried", "thesis": "people wait by lamps",
        "chosen_cluster_id": "g2", "evidence_text": EVIDENCE, "candidate_words": CANDIDATES,
        "revised_by_photo_recovery": False, "main_pass": {"word": "Lantern", "gloss": "a light carried"},
        "why": _build(),
    }
    record.update(over)
    return record


def test_parse_posts_numbered_and_unnumbered():
    script = _load_script()
    assert script.parse_posts(EVIDENCE, "g2", numbered=True) == ["Lamp in the window", "It's dusk again"]
    assert script.parse_posts(EVIDENCE, "g1", numbered=False) == ["Kettle on the hob", "Steam at six"]
    assert script.parse_posts(EVIDENCE, "l1", numbered=False) == ["Tea and lamps"]


def test_a_number_that_belongs_to_a_title_is_kept_on_a_night_without_post_numbers():
    script = _load_script()
    assert script.parse_posts(EVIDENCE, "g2", numbered=False)[0] == "2.1 Lamp in the window"


def test_a_title_holding_the_titles_key_is_still_read():
    line = "- Cluster g7: keywords=[], sample_titles=['what sample_titles=[] means', 'Second']"
    assert _load_script().parse_posts(line, "g7", numbered=False) == ["what sample_titles=[] means", "Second"]


def test_parse_posts_missing_cases_return_none():
    script = _load_script()
    assert script.parse_posts(EVIDENCE, "g9", numbered=False) is None
    assert script.parse_posts(None, "g2", numbered=False) is None
    assert script.parse_posts("- Cluster g2: sample_titles=[oops", "g2", numbered=False) is None
    assert script.parse_posts(EVIDENCE, None, numbered=False) is None


def test_render_full_record():
    text = _load_script().render(_record())
    for expected in ("Lantern", "a light carried", "people wait by lamps", "The posts",
                     "1. Lamp in the window", "2. It's dusk again", "The engine's own claim",
                     "close", "a mood of waiting", "only two posts", "Kettle", "https://example.test/p1"):
        assert expected in text
    assert "not recorded" not in text and "—" not in text


def test_render_old_record_uses_candidate_words():
    record = _record()
    del record["why"]
    text = _load_script().render(record)
    assert "strong" in text
    assert "not recorded that night" in text
    assert "The posts" in text


def test_render_says_when_photo_step_changed_the_word():
    record = _record(word="Ember", revised_by_photo_recovery=True)
    record["why"] = _build(published_word="Ember")
    text = _load_script().render(record)
    assert "photo step changed the word" in text
    assert "first one" in text


def test_render_old_revised_record_uses_first_pass_word_for_fit():
    record = _record(word="Ember", revised_by_photo_recovery=True,
                     main_pass={"word": "Kettle", "gloss": "x"})
    del record["why"]
    text = _load_script().render(record)
    assert "photo step changed the word" in text
    assert "weak" in text


def test_render_failed_why_block_says_so():
    record = _record()
    record["why"] = {"status": "failed", "reason": "KeyError", "word": None, "photos": []}
    text = _load_script().render(record)
    assert "KeyError" in text


class FakeStore:
    def __init__(self, records):
        self.records = records
        self.calls = []

    def load_run_records(self, *, kind=None, limit=50):
        self.calls.append(("load_run_records", kind))
        return [r for r in self.records if kind is None or r["kind"] == kind]

    def __getattr__(self, name):
        if name.startswith(("save", "delete")):
            raise AssertionError("the command must not write: " + name)
        raise AttributeError(name)


def test_main_prints_newest_record_for_the_date(monkeypatch, capsys):
    script = _load_script()
    older = _record(written_at="2026-12-01T01:00:00+00:00", word="Older")
    newer = _record()
    other_kind = _record(kind="private_run", word="Wrong")
    other_day = _record(date="2026-12-02", word="Elsewhere")
    store = FakeStore([older, newer, other_kind, other_day])
    monkeypatch.setattr(script, "_store", lambda: store)
    assert script.main(["2026-12-01"]) == 0
    out = capsys.readouterr().out
    assert "Lantern" in out and "Older" not in out and "Wrong" not in out and "Elsewhere" not in out
    assert store.calls and all(call == ("load_run_records", "daily_run") for call in store.calls)


def test_main_reports_a_night_with_no_record(monkeypatch, capsys):
    script = _load_script()
    monkeypatch.setattr(script, "_store", lambda: FakeStore([]))
    assert script.main(["2026-12-01"]) == 1
    assert "no daily_run record" in capsys.readouterr().out


def test_main_refuses_under_github_actions(monkeypatch, capsys):
    script = _load_script()
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    def boom():
        raise AssertionError("the store must not be opened")

    monkeypatch.setattr(script, "_store", boom)
    assert script.main(["2026-12-01"]) == 2
    assert "refused" in capsys.readouterr().out


def test_main_rejects_a_bad_date(monkeypatch):
    script = _load_script()
    monkeypatch.setattr(script, "_store", lambda: FakeStore([]))
    with pytest.raises(SystemExit):
        script.main(["not-a-date"])


def test_render_names_the_medium_when_no_photo_was_published():
    record = _record()
    record["why"] = _build(photo_rows=[_photo("a", 90)], visual_medium="BESPOKE_SVG")
    text = _load_script().render(record)
    assert "None of these was published. The published image was: BESPOKE_SVG" in text


def test_a_skipped_notice_leaves_the_block_ok_and_says_so():
    block = _build(notice={"status": "skipped", "reason": "reply_refused"})
    assert block["status"] == "ok"
    assert block["word"]["notice"] == {"status": "skipped", "reason": "reply_refused"}


def test_numbers_are_taken_off_the_titles_when_the_reply_could_not_be_read():
    record = _record(why=_build(notice={"status": "failed", "reason": "JSONDecodeError"}))
    text = _load_script().render(record)
    assert "1. Lamp in the window" in text
    assert "only names the subject" not in text


@pytest.mark.parametrize("named, used", [(None, "firestore"), ("json", "json")])
def test_the_command_reads_the_live_store_unless_another_is_named(monkeypatch, named, used):
    from src import state_store
    from src.zeitgeist.automatic_spend import TARGET

    # Set first, so that monkeypatch puts back whatever the command changes.
    monkeypatch.setenv("GCP_PROJECT_ID", "synthetic")
    monkeypatch.delenv("GCP_PROJECT_ID")
    monkeypatch.delenv("STATE_STORE_BACKEND", raising=False)
    if named:
        monkeypatch.setenv("STATE_STORE_BACKEND", named)
    opened = []
    monkeypatch.setattr(state_store, "get_state_store", lambda **kwargs: opened.append(kwargs["backend"]))
    script = _load_script()
    script._store()
    assert opened == [used] and script.os.environ["GCP_PROJECT_ID"] == TARGET["project_id"]


def test_scores_are_printed_with_two_decimals():
    record = _record(why=_build(photo_rows=[_photo("a", 0.7939999999999999, chosen=True)]))
    assert "overall 0.79  " in _load_script().render(record)
