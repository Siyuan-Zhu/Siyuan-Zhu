"""Taking one published edition down: scripts/take_down_edition.py. Git is real and local; the store is a stand-in."""
import copy
from datetime import datetime, timezone
import json
import shutil

from PIL import Image
import pytest

from scripts import refresh_daily_digest
from scripts import take_down_edition as tool
from src import state_store as state
from src.game.engine import create_initial_game_state
from src.sound import withdrawn
from src.zeitgeist import edition_execution
from src.zeitgeist.publication import verify_publication_bundle, write_publication_manifest
from tests.test_firestore_store import _RecordingFirestoreClient
from tests.test_generated_publication_retry import ROOT, git

FIRST, SECOND, THIRD = "2026-10-29", "2026-10-30", "2026-10-31"
LATER = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)


def publish(root, date, word, colour, entries):
    """One night: its pictures, manifest, state and feed, committed as the nightly run commits them."""
    for name in ("daily_pulse_light", "daily_pulse_dark", f"pulse/{date}"):
        Image.new("RGB", (60, 40), colour).save(root / f"assets/{name}.webp")
    (root / "assets/daily_pulse.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" data-publication-layout="curatorial"><metadata id="mood-votes">{{}}</metadata><rect fill="{colour}"/></svg>')
    archive = f"assets/pulse/{date}.webp"
    manifest = write_publication_manifest(root, date=date, word=word, gloss=f"The line of {word}.", archetype="POETIC_CINEMA",
                                          medium="PHOTOGRAPHY", archive_path=archive)
    entry = {"date": date, "word": word, "gloss": f"The line of {word}.", "visual_medium": "PHOTOGRAPHY", "curatorial_archetype": "POETIC_CINEMA",
             "fallback_webp_path": archive, "publication_id": manifest["publication_id"], "mood_votes": {"spot_on": 0, "too_sunny": 0, "too_heavy": 0}}
    entries.insert(0, entry)
    pulse = {**{key: value for key, value in entry.items() if key not in ("mood_votes", "fallback_webp_path")}, "published_pulse": entry,
             "analysis": {"word": word}, "visitor_mood_tally": entry["mood_votes"], "state_version": len(entries)}
    (root / "data/zeitgeist_state.json").write_text(json.dumps(pulse))
    (root / "data/pulse_feed.json").write_text(json.dumps({"entries": entries}))
    git(root, "add", "."); git(root, "commit", "-m", f"edition of {date}")
    return pulse


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    monkeypatch.setenv("TARGET_REPO_SLUG", "Siyuan-Zhu/readme-live-sandbox")
    monkeypatch.setattr(tool, "utc_now", lambda: LATER)
    origin, root = tmp_path / "origin.git", tmp_path / "event"
    git(tmp_path, "init", "--bare", str(origin)); git(tmp_path, "clone", str(origin), str(root)); git(root, "checkout", "-b", "main")
    git(root, "config", "user.name", "Fixture"); git(root, "config", "user.email", "fixture@example.invalid")
    shutil.copytree(ROOT / "assets", root / "assets", ignore=shutil.ignore_patterns("pulse"))
    shutil.copytree(ROOT / "config", root / "config")
    (root / "assets/pulse").mkdir()
    (root / "data/listen").mkdir(parents=True)
    for name in ("hall_of_records.json", "bot_brain.json", "orbit_roster.json"):
        shutil.copy2(ROOT / "data" / name, root / "data" / name)
    shutil.copy2(ROOT / "PROJECTS.md", root / "PROJECTS.md")
    game = {**create_initial_game_state(), "state_version": 1}
    (root / "data/game_state.json").write_text(json.dumps(game))
    entries, pulses = [], {}
    for date, word, colour in ((FIRST, "Kiln", "red"), (SECOND, "Thaw", "green"), (THIRD, "Reed", "blue")):
        for end in (".json", ".webp", "-dark.webp"):
            (root / f"data/listen/{date}{end}").write_text("{}")
        pulses[date] = publish(root, date, word, colour, entries)
    git(root, "push", "origin", "HEAD:main")
    client = _RecordingFirestoreClient()
    client.docs.update({
        "profile_state/active_game": game, "profile_state/elo_ledger": {"players": {}, "bot_elo": 1200}, "profile_state/bot_memory": {"states": {}, "games_learned": 0},
        "profile_state/orbit_roster": {"handles": {}}, "pulse_feed/v1": {"version": "2.0", "entries": copy.deepcopy(entries)},
        "profile_state/daily_pulse": {**pulses[THIRD], "commission": {"thesis": "Reed, in private"}, "telemetry": {"note": "Reed"}, "recent_words": ["Reed", "Thaw"],
                                      "listening_page": {"date": THIRD, "verified_at": "2026-10-31T09:00:00+00:00"}},
        f"pulse_votes/{SECOND}": {"spot_on": 4, "too_sunny": 0, "too_heavy": 1}, f"editorial_executions/{THIRD}": {"stage": "published"},
        **{f"pulse_history/{entry['date']}": entry for entry in entries}})
    store = state.get_state_store(root, backend="firestore", firestore_client=client)
    withdrawn.first_count(store)
    return root, client, store, {date: pulse["publication_id"] for date, pulse in pulses.items()}


def published(root, tmp_path, name="seen"):
    git(tmp_path, "clone", "-q", "-b", "main", str(tmp_path / "origin.git"), str(tmp_path / name))
    return tmp_path / name


def test_the_newest_edition_goes_and_the_one_before_it_is_shown_with_its_own_pictures_and_votes(world, tmp_path):
    root, client, store, ids = world
    before = copy.deepcopy(client.docs)
    said = tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    assert "listening page" in said.pop("still_up")
    assert said == {"status": "taken_down", "date": THIRD, "shown": SECOND, "removed": [f"assets/pulse/{THIRD}.webp", *(f"data/listen/{THIRD}{end}" for end in (".json", ".webp", "-dark.webp"))]}
    seen = published(root, tmp_path)
    assert verify_publication_bundle(seen, require_current_pulse=True)["publication_id"] == ids[SECOND]
    with Image.open(seen / "assets/daily_pulse_light.webp") as plate:
        assert plate.convert("RGB").getpixel((5, 5))[1] > 100   # the green night
    assert "Thaw" in (seen / "README.md").read_text() and "Spot On 4" in (seen / "README.md").read_text()
    for path in ("README.md", "data/zeitgeist_state.json", "data/pulse_feed.json"):
        assert "Reed" not in (seen / path).read_text()
    assert not any((seen / path).exists() for path in said["removed"])
    assert (seen / f"data/listen/{SECOND}.json").exists() and (seen / f"assets/pulse/{SECOND}.webp").exists()
    pulse = client.docs["profile_state/daily_pulse"]
    assert pulse["state_version"] == before["profile_state/daily_pulse"]["state_version"] + 1
    assert "Reed" not in json.dumps({key: value for key, value in pulse.items() if key != "recent_words"})
    assert pulse["recent_words"] == ["Reed", "Thaw"]             # a word that was used stays used
    touched = {"profile_state/daily_pulse", "pulse_feed/v1", f"run_records/{tool.taken_down_id(THIRD)}", f"run_records/withdrawn:{THIRD}", f"run_records/{withdrawn.COUNT_ID}"}
    assert {path for path in client.docs if client.docs[path] != before.get(path)} == touched
    assert withdrawn.checked(store).pages == {THIRD}


def test_an_older_edition_leaves_the_feed_and_today_stays_as_it_is(world, tmp_path):
    root, client, store, ids = world
    before = copy.deepcopy(client.docs["profile_state/daily_pulse"])
    assert tool.take_down(root, store, FIRST, ids[FIRST], apply=True)["shown"] == THIRD
    seen = published(root, tmp_path)
    assert client.docs["profile_state/daily_pulse"] == before
    assert [entry["word"] for entry in json.loads((seen / "data/pulse_feed.json").read_text())["entries"]] == ["Reed", "Thaw"]
    assert not (seen / f"assets/pulse/{FIRST}.webp").exists()


def test_a_later_writer_does_not_bring_it_back(world, tmp_path):
    root, client, store, ids = world
    tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    client.docs["profile_state/active_game"]["turn"] = 3
    fresh = published(root, tmp_path, "vote")
    assert state.git_commit_and_push_with_retry("a move", repo_root=fresh, store=state.get_state_store(fresh, backend="firestore", firestore_client=client), sleep_fn=lambda _: None)
    seen = published(root, tmp_path)
    assert json.loads((seen / "data/game_state.json").read_text())["turn"] == 3
    assert "Reed" not in (seen / "README.md").read_text() and not (seen / f"assets/pulse/{THIRD}.webp").exists()


@pytest.mark.parametrize("date", [THIRD, FIRST])
def test_the_plan_changes_nothing(world, tmp_path, date):
    root, client, store, ids = world
    before, head = copy.deepcopy(client.docs), git(tmp_path / "origin.git", "rev-parse", "main")
    said = tool.take_down(root, store, date, ids[date])
    assert said["status"] == "plan" and said["shown"] == (SECOND if date == THIRD else THIRD) and f"assets/pulse/{date}.webp" in said["removed"]
    assert client.docs == before and git(tmp_path / "origin.git", "rev-parse", "main") == head and not git(root, "status", "--porcelain")


def refuse(world, tmp_path, date, publication_id, why):
    root, client, store, _ = world
    before, head = copy.deepcopy(client.docs), git(tmp_path / "origin.git", "rev-parse", "main")
    with pytest.raises(tool.Refused, match=why):
        tool.take_down(root, store, date, publication_id, apply=True)
    assert client.docs == before and git(tmp_path / "origin.git", "rev-parse", "main") == head


def test_another_id_or_a_date_without_an_edition_is_refused(world, tmp_path):
    refuse(world, tmp_path, THIRD, world[3][SECOND], "another publication id")
    refuse(world, tmp_path, "2026-10-01", world[3][THIRD], "no edition")


def test_the_only_edition_left_is_refused(world, tmp_path):
    world[1].docs["pulse_feed/v1"]["entries"] = world[1].docs["pulse_feed/v1"]["entries"][:1]
    refuse(world, tmp_path, THIRD, world[3][THIRD], "only edition")


@pytest.mark.parametrize("claim", [None, {"stage": "blocked"}])
def test_an_edition_of_today_that_the_nightly_run_would_make_again_is_refused(world, tmp_path, monkeypatch, claim):
    monkeypatch.setattr(tool, "utc_now", lambda: datetime(2026, 10, 31, 12, tzinfo=timezone.utc))
    world[1].docs.pop(f"editorial_executions/{THIRD}")
    if claim:
        world[1].docs[f"editorial_executions/{THIRD}"] = claim
    refuse(world, tmp_path, THIRD, world[3][THIRD], "make it again")


def test_an_edition_of_today_that_is_marked_as_published_can_go(world, monkeypatch):
    root, _, store, ids = world
    monkeypatch.setattr(tool, "utc_now", lambda: datetime(2026, 10, 31, 12, tzinfo=timezone.utc))
    assert tool.take_down(root, store, THIRD, ids[THIRD], apply=True)["shown"] == SECOND


def test_an_edition_of_today_that_a_later_start_pushed_can_go_and_is_not_made_again(world, tmp_path, monkeypatch):
    """The run that made it died before its push, so its claim never says published. The start that pushed it left a record."""
    root, client, _, ids = world
    client.docs[f"editorial_executions/{THIRD}"] = {"stage": "publication", "owner": "the run that died"}
    monkeypatch.setattr(tool, "utc_now", lambda: datetime(2026, 10, 31, 12, tzinfo=timezone.utc))
    refuse(world, tmp_path, THIRD, ids[THIRD], "make it again")
    client.docs[f"run_records/edition_pushed:{THIRD}"] = {"publication_id": "0" * 20}
    refuse(world, tmp_path, THIRD, ids[THIRD], "make it again")
    client.docs[f"run_records/edition_pushed:{THIRD}"] = {"publication_id": ids[THIRD]}
    commands, run = start(world, tmp_path, monkeypatch, datetime(2026, 10, 31, 16, tzinfo=timezone.utc))
    with pytest.raises(RuntimeError, match="not new inference"):
        run()
    assert not [command for command in commands if isinstance(command, list)]


def test_missing_pictures_of_the_edition_before_stop_it_before_any_write(world, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "bundle_from_history", lambda root, publication_id: None)
    refuse(world, tmp_path, THIRD, world[3][THIRD], "pictures")


def test_the_same_command_finishes_a_take_down_that_did_not_reach_the_repository(world, tmp_path, monkeypatch):
    root, client, store, ids = world
    with monkeypatch.context() as broken:
        broken.setattr(tool, "git_commit_and_push_with_retry", lambda *a, **k: False)
        with pytest.raises(tool.Unfinished):
            tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    kept = copy.deepcopy(client.docs)
    fresh = published(root, tmp_path, "fresh")
    again = state.get_state_store(fresh, backend="firestore", firestore_client=client)
    assert tool.take_down(fresh, again, THIRD, ids[THIRD])["status"] == "unfinished"
    assert tool.take_down(fresh, again, THIRD, ids[THIRD], apply=True)["status"] == "taken_down"
    assert {path for path in client.docs if client.docs[path] != kept.get(path)} == {f"run_records/withdrawn:{THIRD}", f"run_records/{withdrawn.COUNT_ID}"}
    seen = published(root, tmp_path)
    assert "Thaw" in (seen / "README.md").read_text() and not (seen / f"assets/pulse/{THIRD}.webp").exists()


def test_a_take_down_list_without_its_count_is_said_and_the_edition_is_down_all_the_same(world, tmp_path):
    root, client, store, ids = world
    del client.docs[f"run_records/{withdrawn.COUNT_ID}"]
    with pytest.raises(tool.Unfinished, match="first count"):
        tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    assert "Reed" not in (published(root, tmp_path) / "README.md").read_text()
    withdrawn.first_count(store)
    fresh = published(root, tmp_path, "fresh")
    assert tool.take_down(fresh, state.get_state_store(fresh, backend="firestore", firestore_client=client), THIRD, ids[THIRD], apply=True)["status"] == "taken_down"
    assert withdrawn.checked(store).pages == {THIRD}


class Reached(Exception):
    pass


def start(world, tmp_path, monkeypatch, now):
    """A start of the nightly run in a fresh checkout after THIRD was taken down on its own day."""
    root, client, store, ids = world
    monkeypatch.setattr(tool, "utc_now", lambda: datetime(2026, 10, 31, 12, tzinfo=timezone.utc))
    tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    fresh, commands = published(root, tmp_path, "night"), []
    monkeypatch.setattr(refresh_daily_digest, "notify", lambda **why: commands.append(why["code"]) if why.get("code") else commands.append("told"))

    def runner(command, **_):
        commands.append(command[1:])
        raise Reached
    night = state.get_state_store(fresh, backend="firestore", firestore_client=client)
    return commands, lambda: refresh_daily_digest.refresh(fresh, env={"GITHUB_RUN_ID": "9"}, now=now, store=night, runner=runner)


def test_a_later_start_on_the_day_of_the_take_down_ends_quietly_and_makes_nothing(world, tmp_path, monkeypatch, capsys):
    commands, run = start(world, tmp_path, monkeypatch, datetime(2026, 10, 31, 16, tzinfo=timezone.utc))
    assert run() is False
    assert commands == ["heartbeat"] and '"status": "taken_down"' in capsys.readouterr().out


def test_the_next_night_makes_its_edition_as_usual(world, tmp_path, monkeypatch):
    monkeypatch.setattr(edition_execution.EditionExecution, "transition", lambda *a, **k: None)   # it reads the real clock
    commands, run = start(world, tmp_path, monkeypatch, datetime(2026, 11, 1, 9, tzinfo=timezone.utc))
    with pytest.raises(Reached):
        run()
    assert commands[1] == ["scripts/run_zeitgeist.py", "--date", "2026-11-01"]


def test_a_page_that_fails_its_check_stops_it_before_any_write(world, tmp_path, monkeypatch):
    def broken(*_):
        raise ValueError("a public file is wrong")
    monkeypatch.setattr(tool.PublicationWorkspace, "prepare", broken)
    root, client, store, ids = world
    before, head = copy.deepcopy(client.docs), git(tmp_path / "origin.git", "rev-parse", "main")
    with pytest.raises(ValueError):
        tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    assert client.docs == before and git(tmp_path / "origin.git", "rev-parse", "main") == head


def test_the_shown_edition_carries_its_own_votes_in_the_store(world):
    root, client, store, ids = world
    tool.take_down(root, store, THIRD, ids[THIRD], apply=True)
    pulse = client.docs["profile_state/daily_pulse"]
    assert pulse["mood_votes"]["spot_on"] == pulse["published_pulse"]["mood_votes"]["spot_on"] == 4


def test_a_file_that_the_publication_still_names_is_never_removed(world, tmp_path):
    root, _, store, _ = world
    head = git(tmp_path / "origin.git", "rev-parse", "main")
    assert not state.git_commit_and_push_with_retry("wrong", repo_root=root, store=store, remove=[f"assets/pulse/{SECOND}.webp"], sleep_fn=lambda _: None)
    assert git(tmp_path / "origin.git", "rev-parse", "main") == head


def test_the_command_line_takes_only_a_date_an_id_and_apply(monkeypatch, capsys):
    monkeypatch.setattr(tool, "take_down", lambda *a, **k: pytest.fail("not reached"))
    for words in ([], ["2026-13-01", "a" * 20], ["2026-10-31", "xyz"], ["2026-10-31", "a" * 20, "--force"]):
        with pytest.raises(SystemExit):
            tool.main(words)


def test_the_workflow_shows_a_plan_unless_apply_is_ticked_and_only_the_owner_starts_it():
    text = (ROOT / ".github/workflows/take_down_edition.yml").read_text(encoding="utf-8")
    starts = text[text.index("\non:\n"):text.index("\npermissions:\n")]
    assert "workflow_dispatch:" in starts and not any(word in starts for word in ("schedule", "push", "repository_dispatch", "workflow_run"))
    assert "default: false" in starts.split("      apply:")[1]
    assert 'if os.environ["APPLY"] == "true":' in text
    assert "github.actor == 'Siyuan-Zhu' && github.triggering_actor == 'Siyuan-Zhu' && github.ref == 'refs/heads/main'" in text
    assert "concurrency:\n  group: readme-state-writer\n  cancel-in-progress: false\n  queue: max\n" in text
    assert "fetch-depth: 0" in text                              # bundle_from_history reads old commits
    assert "{{" not in text.split("        run: |\n")[1]           # what is typed reaches the program only as a variable
    assert not any(key in text for key in ("GEMINI", "BFL", "UNSPLASH", "APIFY"))
