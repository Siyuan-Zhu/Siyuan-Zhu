"""Arm T, the title filter: faithful replay first, the cut before any pick, one record per night. Fakes only."""
from __future__ import annotations

import io
import re
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
import pytest

from scripts import arm_title_filter as atf
from src.sound import catalogue, measured
from src.state_store import InMemoryStateStore

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/arm_title_filter.yml"
DAYS = ["2026-11-20-g1", "2026-11-21-g2", "2026-11-22-g3"]
LINE_OF_TEXT = re.compile(r"\[arm_title_filter\] ([a-z_]+=[-0-9.a-z]+)( [a-z_]+=[-0-9.a-z]+)*")


def three_nights():
    """Each night names four titles; the readers' favourite is the one that says the night's own line again."""
    return [
        {"day": DAYS[0], "word": "Harbour", "sentence": "Quiet harbour mornings", "posts": ["Boats rested at the pier."],
         "named": ["Quiet Harbour Evenings", "Salt Wind", "Paper Boats", "Second Snow"], "adds": {0: 3, 1: 2}},
        {"day": DAYS[1], "word": "Kiln", "sentence": "A small fire kept going", "posts": ["The oven stayed warm all night."],
         "named": ["Small Fire Lanterns", "Long Road", "Copper Rain", "Tall Grass"], "adds": {0: 3, 2: 2}},
        {"day": DAYS[2], "word": "Coin", "sentence": "Counted at noon", "posts": ["They counted the last coins."],
         "named": ["Noon Counting Songs", "River Stones", "Winter Cloth", "Glass Hills"], "adds": {0: 2, 3: 2}},
    ]


def world(nights=None):
    return atf.fake_world(three_nights() if nights is None else nights)


def run(w, days=None, **more):
    return atf.run(w.store, w.made, w.reader, DAYS if days is None else days, **more)


def stream_of(w, title):
    return next(row["tracks"][0]["stream_url"] for row in w.made.rows if row["title"] == title)


def records(store, kind):
    return {r["date"]: r for r in store.load_run_records(kind=kind, limit=500)}


class Logging(InMemoryStateStore):
    """A store that remembers the order of its writes."""

    def __init__(self):
        super().__init__()
        self.writes = []

    def save_run_record(self, run_id, record):
        self.writes.append(record.get("kind"))
        super().save_run_record(run_id, record)

    def create_run_record(self, run_id, record):
        self.writes.append(record.get("kind"))
        return super().create_run_record(run_id, record)


def near_of(w, night, title):
    line = measured._line(measured.Night(night["word"], night["sentence"]))
    reader, vectors = w.reader, np.asarray(w.made.vectors, dtype="float64")
    row = [r["title"] for r in w.made.rows].index(title)
    unit = vectors[row] / np.linalg.norm(vectors[row])
    return float(unit @ reader.vectors([line])[0])


# the dates


@pytest.mark.parametrize("text,days", [("2026-11-20-g1", ["2026-11-20-g1"]),
                                       (" 2026-11-21-g12 , 2026-11-20-g1,2026-11-20-g1", ["2026-11-20-g1", "2026-11-21-g12"])])
def test_dates_are_a_comma_list_of_practice_ids_sorted_and_once(text, days):
    assert atf.parse_dates(text) == days


@pytest.mark.parametrize("text", ["", " , ", "2026-11-20", "2026-11-20-g0", "2026-11-20-g100", "2026-13-01-g1", "2026-02-30-g1", "2026-11-20-g1;rm",
                                  "2026-11-20-G1", "2026-11-20-g1 2026-11-21-g1", "x" * 500, "2026-11-20-g٣",
                                  ",".join(f"2026-10-{n:02d}-g1" for n in range(1, 29)) + ",2026-11-01-g1,2026-11-02-g1,2026-11-03-g1"])
def test_anything_but_practice_ids_is_refused(text):
    with pytest.raises(atf.Refused) as stopped:
        atf.parse_dates(text)
    assert stopped.value.code == "dates"


# the faithful replay


def test_with_nothing_set_aside_the_rule_gives_the_stored_pick_on_every_night():
    w = world()
    lines = run(w)
    assert "faithful=ok" in " ".join(lines)
    stored = {d: r["title"] for d, r in records(w.store, "soundtrack_measured_practice").items()}
    picks = records(w.store, atf.PICK_KIND)
    assert {d: r["m11_pick"] for d, r in picks.items()} == stored


def test_a_stored_pick_that_the_rule_does_not_give_stops_the_run_with_the_count_and_writes_nothing():
    w = world()
    for day in DAYS[:2]:
        record = w.store.load_run_record(f"soundtrack_measured_practice:{day}")
        record["title"] = "Paper Boats"
        record["track_id"] = "999"
        w.store.save_run_record(record["run_id"], record)
    before = len(w.store.load_run_records(limit=500))
    with pytest.raises(atf.Refused) as stopped:
        run(w)
    assert (stopped.value.code, stopped.value.count) == ("faithful", 2)
    assert len(w.store.load_run_records(limit=500)) == before
    assert not records(w.store, atf.CUT_KIND) and not records(w.store, atf.PICK_KIND)


def test_a_night_that_the_vote_left_silent_has_no_pick_to_keep_and_is_counted_not_replayed():
    w = world()
    record = w.store.load_run_record(f"soundtrack_measured_practice:{DAYS[1]}")
    for name in ("title", "track_id"):
        del record[name]
    record["reason"] = "nothing_left"
    w.store.save_run_record(record["run_id"], record)
    lines = " ".join(run(w))
    assert "no_pick=1" in lines and "nights=2" in lines
    (cut,) = records(w.store, atf.CUT_KIND).values()
    assert cut["no_pick"] == 1 and cut["no_pick_days"] == [DAYS[1]] and cut["nights"] == 2
    assert set(records(w.store, atf.PICK_KIND)) == {DAYS[0], DAYS[2]}


def test_an_evening_or_a_night_record_that_is_not_stored_is_refused_with_the_count():
    w = world()
    w.store.delete_run_record(f"soundtrack_measured_practice:{DAYS[0]}")
    w.store.delete_run_record(f"music_practice:{DAYS[1]}")
    with pytest.raises(atf.Refused) as stopped:
        run(w)
    assert (stopped.value.code, stopped.value.count) == ("missing", 2)


# the again records


def test_an_again_record_never_counts_the_latest_one_without_again_does():
    w = world()
    first = w.store.load_run_record(f"soundtrack_measured_practice:{DAYS[0]}")
    again = dict(first, run_id=f"soundtrack_measured_practice:again1:{DAYS[0]}", again=1, title="Paper Boats", track_id="999",
                 written_at="2999-01-01T00:00:00+00:00")
    w.store.save_run_record(again["run_id"], again)
    older = dict(first, run_id="soundtrack_measured_practice:older", written_at="2001-01-01T00:00:00+00:00", title="Second Snow")
    w.store.save_run_record(older["run_id"], older)
    lines = " ".join(run(w))
    assert "again_ignored=1" in lines and "faithful=ok" in lines
    assert records(w.store, atf.PICK_KIND)[DAYS[0]]["m11_pick"] == first["title"]


# the cut and the picks


def test_the_cut_is_the_75th_percentile_of_every_named_title_and_is_written_before_any_pick():
    w = world()
    w.store = Logging()
    w = atf.fake_world(three_nights(), store=w.store)
    run(w)
    kinds = [k for k in w.store.writes if k in (atf.CUT_KIND, atf.PICK_KIND)]
    assert kinds == [atf.CUT_KIND] + [atf.PICK_KIND] * 3
    every = [near_of(w, night, title) for night in three_nights() for title in night["named"]]
    cut = records(w.store, atf.CUT_KIND)
    (cut_record,) = cut.values()
    assert cut_record["cut"] == pytest.approx(float(np.percentile(every, 75)))
    assert cut_record["titles"] == 12 and cut_record["percentile"] == 75
    assert {r["cut"] for r in records(w.store, atf.PICK_KIND).values()} == {cut_record["cut"]}


def test_a_failed_write_of_the_cut_stops_before_any_pick():
    w = world()

    def refuse(run_id, record):
        raise OSError("no")

    w.store.create_run_record = refuse
    with pytest.raises(atf.Refused) as stopped:
        run(w)
    assert stopped.value.code == "unstored" and not records(w.store, atf.PICK_KIND)


def test_titles_at_or_above_the_cut_are_set_aside_and_the_rule_runs_on_the_rest():
    w = world()
    run(w)
    cut = next(iter(records(w.store, atf.CUT_KIND).values()))["cut"]
    picks = records(w.store, atf.PICK_KIND)
    for night in three_nights():
        record = picks[night["day"]]
        aside = sorted(t for t in night["named"] if near_of(w, night, t) >= cut)
        assert sorted(record["set_aside_titles"]) == aside and record["set_aside"] == len(aside)
        assert record["t_pick"] not in aside
    first = picks[DAYS[0]]
    assert first["m11_pick"] == "Quiet Harbour Evenings" and first["t_pick"] == "Salt Wind" and first["fell_back"] is False
    assert first["model"] == "fake" and first["revision"] == "fake" and first["kind"] == atf.PICK_KIND and first["date"] == DAYS[0]


def test_a_night_with_nothing_choosable_left_keeps_the_stored_pick_and_says_so():
    nights = three_nights()
    nights.append({"day": "2026-11-23-g4", "word": "Zzz", "sentence": "Zzz", "posts": ["Sleep."], "named": ["Zzz Zzz"], "adds": {0: 3}})
    w = world(nights)
    run(w, DAYS + ["2026-11-23-g4"])
    last = records(w.store, atf.PICK_KIND)["2026-11-23-g4"]
    assert last["fell_back"] is True and last["t_pick"] == last["m11_pick"] == "Zzz Zzz" and last["set_aside"] == 1


def test_a_title_the_list_no_longer_has_is_kept_and_counted_not_measured():
    w = world()
    left = [n for n, row in enumerate(w.made.rows) if row["title"] != "Long Road"]
    w.made = catalogue.Catalogue([w.made.rows[n] for n in left], w.made.vectors[left], "fake", "fake")
    lines = " ".join(run(w))
    assert "unmeasured=1" in lines and "titles=11" in lines
    assert "Long Road" not in sum((r["set_aside_titles"] for r in records(w.store, atf.PICK_KIND).values()), [])


def test_each_pick_record_holds_titles_and_ids_only_no_post_text():
    w = world()
    run(w)
    for record in records(w.store, atf.PICK_KIND).values():
        text = repr(record)
        for night in three_nights():
            assert all(post not in text for post in night["posts"]) and night["sentence"] not in text
        assert record["m11_track"] and record["t_track"]


# the tags hook


# These two tests cover the hook only: catalogue.tags_of is not in this branch (it comes with the catalogue tags change), so they
# put a stand-in in its place and prove nothing about the real function.


def test_with_no_tags_function_no_tags_are_written(monkeypatch):
    monkeypatch.delattr(catalogue, "tags_of", raising=False)
    w = world()
    run(w)
    for record in records(w.store, atf.PICK_KIND).values():
        assert "m11_tags" not in record and "t_tags" not in record
    assert next(iter(records(w.store, atf.CUT_KIND).values()))["tags"] == "absent"


def test_with_a_tags_function_each_pick_carries_its_tags(monkeypatch):
    seen = []

    def tags_of(made, track_id):
        seen.append(track_id)
        return {"genres": ["g"], "moods": ["m"], "instruments": ["i"]}

    monkeypatch.setattr(catalogue, "tags_of", tags_of, raising=False)
    w = world()
    run(w)
    for record in records(w.store, atf.PICK_KIND).values():
        assert record["m11_tags"] == record["t_tags"] == {"genres": ["g"], "moods": ["m"], "instruments": ["i"]}
    assert len(seen) == 6
    assert next(iter(records(w.store, atf.CUT_KIND).values()))["tags"] == "present"


# the command


def command(monkeypatch, argv=(), actions=None, **env):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("ARM_T_DATES", raising=False)
    if actions is not None:
        monkeypatch.setenv("GITHUB_ACTIONS", actions)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    out = io.StringIO()
    with redirect_stdout(out):
        code = atf.main(list(argv))
    return code, out.getvalue()


def test_outside_github_actions_it_refuses_unless_it_is_the_local_fake(monkeypatch):
    code, out = command(monkeypatch, ["--dates", DAYS[0]])
    assert code == 2 and out.strip() == "[arm_title_filter] refused=actions"
    code, out = command(monkeypatch, [], actions="false", ARM_T_DATES=DAYS[0])
    assert code == 2 and "refused=actions" in out


def test_the_local_fake_refuses_inside_github_actions(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], actions="true", ARM_T_DATES=",".join(DAYS))
    assert code == 2 and out.strip() == "[arm_title_filter] refused=local"


def test_the_local_fake_runs_on_its_own_store_and_prints_numbers_and_codes_only(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], ARM_T_DATES=",".join(DAYS))
    assert code == 0
    for line in out.strip().splitlines():
        assert LINE_OF_TEXT.fullmatch(line), line
    assert "faithful=ok" in out and "cut=" in out and "fell_back=" in out


def test_bad_dates_are_refused_with_a_code(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], ARM_T_DATES="2026-11-20")
    assert code == 2 and out.strip() == "[arm_title_filter] refused=dates"


def test_a_refusal_with_a_count_prints_the_count(monkeypatch):
    code, out = command(monkeypatch, ["--local-fake"], ARM_T_DATES="2026-01-01-g1,2026-01-02-g1")
    assert code == 2 and out.strip() == "[arm_title_filter] refused=missing count=2"


# the workflow


def text():
    return WORKFLOW.read_text(encoding="utf-8")


def test_the_workflow_is_started_by_hand_only_reads_the_repository_and_holds_no_secret():
    body = text()
    on = body[body.index("\non:\n"):body.index("\nconcurrency:\n")]
    assert "workflow_dispatch:" in on
    for trigger in ("schedule", "push", "pull_request", "workflow_run", "repository_dispatch"):
        assert trigger not in on, trigger
    assert "contents: read" in body and "id-token: write" in body and "contents: write" not in body
    assert "secrets." not in body
    for banned in ("upload-artifact", "git push", "git commit", "GEMINI", "JAMENDO", "API_KEY"):
        assert banned not in body, banned
    assert "timeout-minutes: 20" in body


def test_it_has_the_owner_guard_the_env_and_the_queue_of_the_music_run():
    body, music = text(), (ROOT / ".github/workflows/music_run.yml").read_text(encoding="utf-8")

    def block(source, start, end):
        return source[source.index(start):source.index(end)]

    assert block(body, "\nconcurrency:\n", "\npermissions:\n") == block(music, "\nconcurrency:\n", "\npermissions:\n")
    assert block(body, "\npermissions:\n", "\njobs:\n") == block(music, "\npermissions:\n", "\njobs:\n")
    guard = "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' &&"
    assert guard in body
    env = lambda source: source[source.index("    env:\n"):source.index("    steps:\n")]
    for line in env(music).splitlines():
        if line.strip().startswith(("STATE_STORE_BACKEND", "FIRESTORE_", "GCP_", "GOOGLE_CLOUD_PROJECT")):
            assert line in env(body).splitlines(), line
    assert "pip install --require-hashes --only-binary=:all: --no-deps -r requirements-music.txt" in body


def test_the_dates_reach_the_command_through_the_environment_not_inline():
    body = text()
    on = body[body.index("\non:\n"):body.index("\nconcurrency:\n")]
    assert re.findall(r"\n      ([a-z_]+):\n", on) == ["dates", "new_cut"]
    assert "ARM_T_NEW_CUT: " + chr(36) + "{{ inputs.new_cut }}" in body
    assert "ARM_T_DATES: " + chr(36) + "{{ inputs.dates }}" in body
    for part in re.split(r"(?m)^      - ", body.split("    steps:\n", 1)[1]):
        for run_block in re.findall(r"(?ms)^        run: (.*?)(?=^        \w|\Z)", part):
            assert chr(36) + "{{" not in run_block
    assert "run: python scripts/arm_title_filter.py" in body
    assert "--local-fake" not in body


def test_it_refuses_at_night_and_before_the_edition_with_the_very_step_of_the_music_run():
    def step(source):
        part = source.split("    steps:\n", 1)[1]
        return next(p for p in re.split(r"(?m)^      - ", part) if p.startswith("name: Refuse at night"))

    music = (ROOT / ".github/workflows/music_run.yml").read_text(encoding="utf-8")
    assert step(text()) == step(music)
    first_run = text().index("pip install")
    assert text().index("name: Refuse at night") < first_run


# the stream of a new pick


def test_the_stream_of_a_new_pick_is_tried_and_a_title_whose_stream_is_silent_is_refused():
    w = world()
    tried = []

    def plays(address):
        tried.append(address)
        return address != stream_of(w, "Salt Wind")

    run(w, plays=plays)
    first = records(w.store, atf.PICK_KIND)[DAYS[0]]
    assert stream_of(w, "Salt Wind") in tried and first["t_pick"] not in ("Salt Wind", first["m11_pick"])
    assert first["stream_tried"] is True and first["reached_by_engine"] is False


def test_the_pick_the_engine_reached_is_not_probed_again_and_says_so():
    w = world()
    tried = []
    run(w, plays=lambda address: tried.append(address) or True)
    for record in records(w.store, atf.PICK_KIND).values():
        same = record["t_pick"] == record["m11_pick"]
        assert record["reached_by_engine"] is same and record["stream_tried"] is (not same)
        assert (stream_of(w, record["t_pick"]) in tried) is (not same)


def test_without_a_stream_check_nothing_is_said_to_be_tried():
    w = world()
    run(w)
    assert {r["stream_tried"] for r in records(w.store, atf.PICK_KIND).values()} == {False}


def test_a_night_whose_streams_all_stay_silent_keeps_the_stored_pick_within_the_engines_tries():
    from src.sound import measured_night
    w = world()
    count = []
    run(w, plays=lambda address: count.append(address) and False)
    picks = records(w.store, atf.PICK_KIND)
    assert all(r["fell_back"] and r["t_pick"] == r["m11_pick"] for r in picks.values())
    assert len(count) <= measured_night.TRIES * 3


# errors below the pick


def test_a_difference_in_the_counts_of_any_named_title_refuses_the_faithful_replay():
    w = world()
    record = w.store.load_run_record(f"soundtrack_measured_practice:{DAYS[1]}")
    record["ranking"][3]["parts"]["votes_adds"] += 1
    w.store.save_run_record(record["run_id"], record)
    with pytest.raises(atf.Refused) as stopped:
        run(w)
    assert (stopped.value.code, stopped.value.count) == ("faithful", 1)


def test_a_night_with_no_stored_counts_for_its_named_titles_refuses_the_faithful_replay():
    w = world()
    record = w.store.load_run_record(f"soundtrack_measured_practice:{DAYS[2]}")
    record["ranking"] = record["ranking"][:2]
    w.store.save_run_record(record["run_id"], record)
    with pytest.raises(atf.Refused) as stopped:
        run(w)
    assert (stopped.value.code, stopped.value.count) == ("faithful", 1)


# runs do not overwrite each other


def test_the_run_key_is_the_actions_run_and_attempt_else_a_time_stamp():
    assert atf.make_run_key({"GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2"}) == "123-2"
    assert atf.make_run_key({"GITHUB_RUN_ID": "123"}) == "123-1"
    assert re.fullmatch(r"\d{8}T\d{12}", atf.make_run_key({}))


def test_a_second_run_for_the_same_days_is_refused_unless_a_new_cut_is_asked_for_and_the_first_stays():
    w = world()
    run(w, run_key="1-1")
    with pytest.raises(atf.Refused) as stopped:
        run(w, run_key="2-1")
    assert stopped.value.code == "exists" and stopped.value.days == DAYS
    run(w, run_key="2-1", new_cut=True)
    assert len(w.store.load_run_records(kind=atf.CUT_KIND, limit=50)) == 2
    assert len(w.store.load_run_records(kind=atf.PICK_KIND, limit=50)) == 6


def seed_cut(w, name, days, written_at):
    w.store.save_run_record(f"{atf.CUT_KIND}:{name}", {"kind": atf.CUT_KIND, "run_id": f"{atf.CUT_KIND}:{name}", "run": name, "days": list(days), "written_at": written_at})


def test_a_cut_that_shares_only_some_days_is_refused_and_names_them_and_nothing_is_written():
    w = world()
    seed_cut(w, "old", [DAYS[1], "2026-11-10-g1"], "2026-12-01T00:00:00+00:00")
    with pytest.raises(atf.Refused) as stopped:
        run(w, run_key="2-1")
    assert stopped.value.code == "exists" and stopped.value.days == [DAYS[1]]
    assert [r["run"] for r in w.store.load_run_records(kind=atf.CUT_KIND, limit=50)] == ["old"]
    assert w.store.load_run_records(kind=atf.PICK_KIND, limit=50) == []


def test_every_shared_day_is_named_once_from_any_stored_cut():
    w = world()
    seed_cut(w, "one", [DAYS[2]], "2026-12-01T00:00:00+00:00")
    seed_cut(w, "two", [DAYS[0], DAYS[2], "2026-11-10-g1"], "2026-12-02T00:00:00+00:00")
    with pytest.raises(atf.Refused) as stopped:
        run(w, run_key="2-1")
    assert stopped.value.days == [DAYS[0], DAYS[2]]


def test_a_cut_for_other_days_only_does_not_stop_the_run():
    w = world()
    seed_cut(w, "old", ["2026-11-10-g1", "2026-11-11-g2"], "2026-12-01T00:00:00+00:00")
    run(w, run_key="2-1")
    assert len(w.store.load_run_records(kind=atf.CUT_KIND, limit=50)) == 2
    assert len(w.store.load_run_records(kind=atf.PICK_KIND, limit=50)) == 3


def test_a_stored_cut_beyond_the_record_limit_still_stops_an_overlapping_run():
    w = world()
    seed_cut(w, "oldest", [DAYS[0]], "2025-01-01T00:00:00+00:00")
    for n in range(atf.rbm.old.RECORD_LIMIT):
        seed_cut(w, f"other-{n}", [f"2026-10-{n % 28 + 1:02d}-g1"], f"2026-12-01T{n // 60:02d}:{n % 60:02d}:00+00:00")
    assert len(w.store.load_run_records(kind=atf.CUT_KIND, limit=atf.rbm.old.RECORD_LIMIT)) == atf.rbm.old.RECORD_LIMIT
    with pytest.raises(atf.Refused) as stopped:
        run(w, run_key="2-1")
    assert stopped.value.code == "exists" and stopped.value.days == [DAYS[0]]


def test_a_stored_cut_with_no_readable_days_is_skipped_and_does_not_stop_the_run():
    w = world()
    w.store.save_run_record(f"{atf.CUT_KIND}:odd", {"kind": atf.CUT_KIND, "run_id": f"{atf.CUT_KIND}:odd", "days": "not a list", "written_at": "2026-12-01T00:00:00+00:00"})
    w.store.save_run_record(f"{atf.CUT_KIND}:none", {"kind": atf.CUT_KIND, "run_id": f"{atf.CUT_KIND}:none", "written_at": "2026-12-01T00:00:01+00:00"})
    run(w, run_key="2-1")
    assert len(w.store.load_run_records(kind=atf.CUT_KIND, limit=50)) == 3


def test_a_new_cut_asked_for_is_allowed_over_a_partial_overlap():
    w = world()
    seed_cut(w, "old", [DAYS[1]], "2026-12-01T00:00:00+00:00")
    run(w, run_key="2-1", new_cut=True)
    assert len(w.store.load_run_records(kind=atf.CUT_KIND, limit=50)) == 2


def test_the_refusal_line_names_the_shared_days(monkeypatch):
    def refuse(*args, **kwargs):
        raise atf.Refused("exists", 2, days=[DAYS[0], DAYS[2]])

    monkeypatch.setattr(atf, "run", refuse)
    code, out = command(monkeypatch, ["--local-fake"], ARM_T_DATES=",".join(DAYS))
    assert code == 2 and out.strip() == f"[arm_title_filter] refused=exists count=2 days={DAYS[0]},{DAYS[2]}"


def test_the_same_run_key_never_overwrites_even_with_a_new_cut():
    w = world()
    run(w, run_key="1-1")
    first = w.store.load_run_record(f"{atf.CUT_KIND}:1-1")
    with pytest.raises(atf.Refused) as stopped:
        run(w, run_key="1-1", new_cut=True)
    assert stopped.value.code == "exists" and w.store.load_run_record(f"{atf.CUT_KIND}:1-1") == first


# what the walk may take


def test_a_stored_refusal_of_the_second_best_title_is_never_chosen():
    nights = three_nights()
    nights[0]["refusals"] = ["Salt Wind"]
    w = world(nights)
    run(w)
    first = records(w.store, atf.PICK_KIND)[DAYS[0]]
    assert first["m11_pick"] == "Quiet Harbour Evenings" and first["t_pick"] != "Salt Wind"


def test_a_track_that_fails_the_checks_moves_the_pick_to_the_next_title():
    nights = three_nights()
    nights[0]["bad_tracks"] = ["Salt Wind"]
    w = world(nights)
    run(w)
    first = records(w.store, atf.PICK_KIND)[DAYS[0]]
    assert first["t_pick"] != "Salt Wind" and first["fell_back"] is False


def test_a_second_look_reads_an_unheard_readers_veto_as_the_engine_does():
    nights = three_nights()
    nights[0]["adds"] = {}
    nights[0]["again"] = {"named": ["Amber Gate", "Blue Door"], "adds": {0: 1, 1: 2}, "veto": [1]}
    w = world(nights)
    run(w)
    first = records(w.store, atf.PICK_KIND)[DAYS[0]]
    assert first["m11_pick"] == "Amber Gate" and "Blue Door" not in (first["m11_pick"], first["t_pick"])


# the command, again


def test_any_other_failure_prints_only_its_class_name(monkeypatch):
    def broken(*a, **k):
        raise KeyError("a private title")

    monkeypatch.setattr(atf, "run", broken)
    code, out = command(monkeypatch, ["--local-fake"], ARM_T_DATES=",".join(DAYS))
    assert code == 2 and out.strip() == "[arm_title_filter] refused=error type=KeyError"


def test_the_gate_step_has_a_line_above_it_about_this_jobs_own_limit():
    body = text()
    above = body[:body.index("      - name: Refuse at night")].rstrip().splitlines()[-1]
    assert above.strip().startswith("#") and "20 minutes" in above


def test_the_engines_tries_cap_the_streams_asked_in_a_night(monkeypatch):
    from src.sound import measured_night
    monkeypatch.setattr(measured_night, "TRIES", 2)
    w = world()
    asked = []
    run(w, days=[DAYS[0]], plays=lambda address: asked.append(address) or False)
    first = records(w.store, atf.PICK_KIND)[DAYS[0]]
    assert len(asked) == 2 and first["fell_back"] is True and first["t_pick"] == first["m11_pick"]
