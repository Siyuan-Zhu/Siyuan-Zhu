"""The README link to that night's listening page: the field, its public projection, the renderer, the writer and its workflow.

The README tests go through the seam production uses: the public projection is written to data/, then the README is built from a
JsonFileStateStore, as _rebuild_publication does.
"""
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import urllib.error

import pytest

from scripts.build_readme import build_all_readmes, check_all_readmes
from scripts.export_public_release import public_editorial_state
from src.site_publish.listening_page import MAX_BYTES, SITE, Answer, page_url
from src.state_store import FirestoreStateStore, InMemoryStateStore, JsonFileStateStore, PublicationConflict

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMUNITY_GAME_ENABLED", "true")
    for name in ("assets", "data", "docs", "variants", "config"):
        if (ROOT / name).exists():
            shutil.copytree(ROOT / name, tmp_path / name)
    for name in ("README.md", "PROJECTS.md"):
        shutil.copy2(ROOT / name, tmp_path / name)
    return tmp_path


def edition(root):
    return json.loads((root / "data/zeitgeist_state.json").read_text())


def publish(root, private):
    """What _rebuild_publication does with the canonical pulse: project it, write it, build the README from the files."""
    (root / "data/zeitgeist_state.json").write_text(json.dumps(public_editorial_state(private), indent=2) + "\n")
    store = JsonFileStateStore(root)
    build_all_readmes(root, state_store=store)
    assert check_all_readmes(root, state_store=store)
    return (root / "README.md").read_text()


def link_of(day):
    """The plate opens the night's page: the link around the picture, with the hover text (David, mockup-1220-a1)."""
    return f'<a href="{SITE}/{day}/" title="'


def test_without_the_field_nothing_changes(profile):
    before_readme, before_state = (profile / "README.md").read_text(), (profile / "data/zeitgeist_state.json").read_text()
    assert publish(profile, edition(profile)) == before_readme
    assert (profile / "data/zeitgeist_state.json").read_text() == before_state


def test_the_field_for_the_edition_s_date_gives_one_link(profile):
    state = edition(profile)
    day = state["date"][:10]
    text = publish(profile, {**state, "listening_page": {"date": day, "verified_at": "2026-12-20T10:30:00+00:00"}})
    assert text.count("readmeproject.app") == 1 and link_of(day) in text
    plate = text.split(link_of(day), 1)[1].split("</a>", 1)[0]
    assert "<picture>" in plate and "daily_pulse_dark.webp" in plate and "daily_pulse_light.webp" in plate and "#gh-" not in plate
    assert ">Listen<" not in text
    for variant in (profile / "variants").glob("*.md"):
        assert variant.read_text().count(f"{SITE}/{day}/") == 1


def test_a_field_of_another_day_gives_no_link(profile):
    state = edition(profile)
    text = publish(profile, {**state, "listening_page": {"date": "2026-12-19", "verified_at": "2026-12-19T10:30:00+00:00"}})
    assert "readmeproject.app" not in text


@pytest.mark.parametrize("field", [
    None,
    "2026-12-20",
    {"date": "2026-12-20"},
    {"date": "2026-12-20", "verified_at": "x", "url": "https://evil.example/"},
    {"date": "2026-12-20/../x", "verified_at": "2026-12-20T10:30:00+00:00"},
    {"date": "2026-12-20", "verified_at": 5},
])
def test_a_bad_field_is_dropped_by_the_projection_and_never_blocks_a_writer(profile, field):
    state = edition(profile)
    projected = public_editorial_state({**state, "listening_page": field})
    assert "listening_page" not in projected
    assert "readmeproject.app" not in publish(profile, {**state, "listening_page": field})


def test_a_field_of_an_earlier_edition_is_not_published(profile):
    state = edition(profile)
    stale = {"date": "2026-12-19", "verified_at": "2026-12-19T10:30:00+00:00"}
    assert "listening_page" not in public_editorial_state({**state, "listening_page": stale})


def test_the_projection_keeps_only_the_date_and_the_time(profile):
    state = edition(profile)
    field = {"date": state["date"][:10], "verified_at": "2026-12-20T10:30:00+00:00"}
    assert public_editorial_state({**state, "listening_page": field})["listening_page"] == field


def test_another_writer_s_rebuild_keeps_the_link(profile):
    state = edition(profile)
    day = state["date"][:10]
    publish(profile, {**state, "listening_page": {"date": day, "verified_at": "2026-12-20T10:30:00+00:00"}})
    store = JsonFileStateStore(profile)
    build_all_readmes(profile, state_store=store)   # a game move rebuilds from the same files
    assert link_of(day) in (profile / "README.md").read_text()


# the stores

def test_the_memory_store_writes_nothing_for_another_edition():
    s = InMemoryStateStore()
    s._pulse_state = {"publication_id": "a" * 20, "date": "2026-12-20", "word": "x"}
    assert s.set_listening_page({"date": "2026-12-20", "verified_at": "t"}, publication_id="b" * 20) is False
    assert "listening_page" not in s.load_pulse_state()


def test_switching_off_with_no_edition_date_names_the_night_on_the_readme(output):
    from scripts import listening_link
    s = InMemoryStateStore()
    s._pulse_state = {"publication_id": "a" * 20, "word": "x"}
    readme = f'<a href="{SITE}/2026-12-19/" title="x"><picture></picture></a>'
    assert listening_link.main(["--switch", "off"], store=s, fetch=fetcher("2026-12-19", "x", "music"), readme=readme,
                               now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert output.read() == {"changed": "true", "check": "true", "date": "2026-12-19"}


def without_the_field(root):
    """The edition as it is on a night before the link is checked; the repository's own copy may already carry the field."""
    state = edition(root)
    state.pop("listening_page", None)
    (root / "data/zeitgeist_state.json").write_text(json.dumps(state, indent=2) + "\n")
    return state


def test_the_json_store_sets_and_clears_only_the_field(profile):
    store, state = JsonFileStateStore(profile), without_the_field(profile)
    field = {"date": state["date"][:10], "verified_at": "2026-12-20T10:30:00+00:00"}
    assert store.set_listening_page(field, publication_id=state["publication_id"]) is True
    assert edition(profile) == {**state, "listening_page": field}
    assert store.set_listening_page(field, publication_id=state["publication_id"]) is False
    assert store.set_listening_page(None, publication_id=state["publication_id"]) is True
    assert edition(profile) == state


def test_a_store_refuses_a_field_for_an_edition_that_moved_on(profile):
    store, state = JsonFileStateStore(profile), edition(profile)
    assert store.set_listening_page({"date": "2026-12-20", "verified_at": "t"}, publication_id="0" * 20) is False
    assert edition(profile) == state


class Snap:
    def __init__(self, data, update_time="2026-12-20T10:00:00Z"):
        self._data, self.exists, self.update_time = data, data is not None, update_time

    def to_dict(self):
        return dict(self._data)


class Client:
    def __init__(self, data, conflicts=0):
        self.data, self.conflicts, self.writes, self.read = data, conflicts, [], []

    def collection(self, name):
        client = self
        return SimpleNamespace(document=lambda doc: SimpleNamespace(get=lambda: (client.read.append((name, doc)), Snap(client.data))[1]))

    def commit_documents(self, writes):
        if self.conflicts:
            self.conflicts -= 1
            raise PublicationConflict("moved")
        self.writes.append(writes)


def test_firestore_writes_only_the_field_against_the_read_revision():
    client = Client({"publication_id": "a" * 20, "date": "2026-12-20", "word": "Commensality"})
    store = FirestoreStateStore(client=client, collection_prefix="test_")
    field = {"date": "2026-12-20", "verified_at": "t"}
    assert store.set_listening_page(field, publication_id="a" * 20) is True
    [[(collection, doc, data, snapshot)]] = client.writes
    assert (collection, doc, data) == ("test_profile_state", "daily_pulse", {"listening_page": field})
    assert snapshot.update_time == "2026-12-20T10:00:00Z"


def test_firestore_refuses_when_the_edition_moved_on_and_retries_a_conflict():
    moved = Client({"publication_id": "b" * 20})
    assert FirestoreStateStore(client=moved, collection_prefix="test_").set_listening_page({"date": "2026-12-20", "verified_at": "t"}, publication_id="a" * 20) is False
    assert moved.writes == []
    busy = Client({"publication_id": "a" * 20}, conflicts=2)
    assert FirestoreStateStore(client=busy, collection_prefix="test_").set_listening_page({"date": "2026-12-20", "verified_at": "t"}, publication_id="a" * 20) is True
    assert len(busy.writes) == 1


# the writer

AUDIO = "https://prod-1.storage.jamendo.com/?trackid=2327649&format=mp32"


def page_html(day, word, music=True):
    from html import escape
    sound = (f'<div class="bar" data-state="ready"></div><audio class="plain" src="{escape(AUDIO)}"></audio>' if music else "")
    return (f'<title>{escape(word)} · day</title><link rel="canonical" href="{SITE}/{day}/">{sound}'
            f'<time datetime="{day}">day</time>').encode()


def fetcher(day, word, state="music"):
    def fetch(url, headers, limit=MAX_BYTES):
        if url == page_url(day) and state != "missing":
            return Answer(200, {}, page_html(day, word, music=state == "music"))
        if url == AUDIO:
            return Answer(206, {"content-type": "audio/mpeg"}, b"ID")
        return Answer(404, {}, b"")
    return fetch


def writer(store, *argv, state="music", now="2026-12-20T15:00:00+00:00", readme_linked=False):
    from scripts import listening_link
    pulse = store.load_pulse_state()
    readme = f'<sub>votes · <a href="{SITE}/{pulse["date"][:10]}/">Listen</a></sub>' if readme_linked else "<sub>votes</sub>"
    return listening_link.main(list(argv), store=store, fetch=fetcher(pulse["date"][:10], pulse["word"], state),
                               now=datetime.fromisoformat(now), readme=readme, pause=lambda seconds: None)


@pytest.fixture
def store():
    s = InMemoryStateStore()
    s._pulse_state = {"publication_id": "a" * 20, "date": "2026-12-20", "word": "Commensality", "visitor_mood_tally": {}}
    return s


class Outputs:
    def __init__(self, path):
        self.path = path

    def read(self):
        return dict(line.split("=", 1) for line in self.path.read_text().splitlines())


@pytest.fixture
def output(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "out"))
    return Outputs(tmp_path / "out")


def test_switch_on_and_the_music_page_up_writes_the_field(store, output, capsys):
    assert writer(store, "--switch", "on") == 0
    assert store.load_pulse_state()["listening_page"] == {"date": "2026-12-20", "verified_at": "2026-12-20T15:00:00+00:00"}
    assert output.read() == {"changed": "true", "check": "true", "date": "2026-12-20"} and "linked" in capsys.readouterr().out


def test_switch_off_writes_nothing_even_with_the_page_up(store, output):
    assert writer(store, "--switch", "off") == 0
    assert "listening_page" not in store.load_pulse_state() and output.read()["changed"] == "false"


def test_switch_off_removes_a_link_that_is_there(store, output):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert writer(store, "--switch", "off", readme_linked=True) == 0
    assert "listening_page" not in store.load_pulse_state() and output.read()["changed"] == "true"


def test_switch_off_rebuilds_a_readme_that_kept_the_link(store, output):
    assert writer(store, "--switch", "off", readme_linked=True) == 0   # state already clear; an earlier publication failed
    assert output.read()["changed"] == "true"


def test_a_page_that_went_down_loses_its_link(store, output, capsys):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert writer(store, "--switch", "on", state="missing", now="2026-12-20T16:00:00+00:00", readme_linked=True) == 0
    assert "listening_page" not in store.load_pulse_state() and output.read() == {"changed": "true", "check": "false", "date": "2026-12-20"}


def test_the_readme_is_read_from_the_checkout(store, output, tmp_path, monkeypatch):
    from scripts import listening_link
    (tmp_path / "README.md").write_text(f'<sub>votes · <a href="{SITE}/2026-12-20/">Listen</a></sub>')
    monkeypatch.setattr(listening_link, "REPO_ROOT", tmp_path)
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert listening_link.main(["--switch", "on"], store=store, fetch=fetcher("2026-12-20", "Commensality", "music"),
                               now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert output.read()["changed"] == "false"


def test_a_link_already_there_is_not_written_again(store, output):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert writer(store, "--switch", "on", readme_linked=True) == 0
    assert store.load_pulse_state()["listening_page"]["verified_at"] == "t" and output.read() == {"changed": "false", "check": "true", "date": "2026-12-20"}


def test_a_link_in_state_but_not_on_the_readme_is_rebuilt(store, output, capsys):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert writer(store, "--switch", "on") == 0
    assert output.read() == {"changed": "true", "check": "true", "date": "2026-12-20"} and "rebuild" in capsys.readouterr().out


def test_a_night_without_music_is_linked_too(store, output, capsys):
    assert writer(store, "--switch", "on", state="quiet") == 0   # David, 20 Dec: the plate links every night its page answers
    assert store.load_pulse_state()["listening_page"]["date"] == "2026-12-20" and "linked" in capsys.readouterr().out
    assert output.read() == {"changed": "true", "check": "true", "date": "2026-12-20"}


def test_no_page_before_the_deadline_waits_green(store, output, capsys):
    assert writer(store, "--switch", "on", state="missing", now="2026-12-20T16:00:00+00:00") == 0   # 11:00 ET
    assert "listening_page" not in store.load_pulse_state() and "waiting" in capsys.readouterr().out
    assert output.read()["check"] == "false"


def test_no_page_at_the_deadline_is_red(store, output, capsys):
    assert writer(store, "--switch", "on", state="missing", now="2026-12-20T16:25:00+00:00") == 0   # 11:25 ET
    assert output.read()["red"] == "true"
    assert "listening_page" not in store.load_pulse_state() and "11:25" in capsys.readouterr().out


def test_no_page_on_a_later_day_is_not_red_again(store, output, capsys):
    assert writer(store, "--switch", "on", state="missing", now="2026-12-21T10:25:00+00:00") == 0   # 05:25 ET the next day
    assert "earlier night" in capsys.readouterr().out


def test_a_red_run_still_takes_a_dead_link_off_the_readme(store, output):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert writer(store, "--switch", "on", state="missing", now="2026-12-20T16:25:00+00:00", readme_linked=True) == 0
    assert output.read() == {"changed": "true", "check": "false", "date": "2026-12-20", "red": "true"}   # the red step is the signal


def test_another_night_s_link_next_to_today_s_is_rebuilt(store, output):
    from scripts import listening_link
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    readme = f'<a href="{SITE}/2026-12-19/">Listen</a> <a href="{SITE}/2026-12-20/">Listen</a>'
    assert listening_link.main(["--switch", "on"], store=store, fetch=fetcher("2026-12-20", "Commensality", "music"), readme=readme,
                               pause=lambda seconds: None, now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert output.read()["changed"] == "true"


def test_one_failed_fetch_does_not_drop_a_good_link(store, output):
    from scripts import listening_link
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    good, tries = fetcher("2026-12-20", "Commensality", "music"), []
    def flaky(url, headers, limit=None):
        tries.append(url)
        if len(tries) == 1:
            raise OSError("connection reset")
        return good(url, headers, limit)
    readme = f'<a href="{SITE}/2026-12-20/">Listen</a>'
    assert listening_link.main(["--switch", "on"], store=store, fetch=flaky, readme=readme, pause=lambda s: None,
                               now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert store.load_pulse_state()["listening_page"]["verified_at"] == "t" and output.read()["changed"] == "false"


def test_switch_off_needs_no_edition_date(output):
    from scripts import listening_link
    s = InMemoryStateStore()
    s._pulse_state = {"publication_id": "a" * 20, "word": "x", "listening_page": {"date": "2026-12-20", "verified_at": "t"}}
    assert listening_link.main(["--switch", "off"], store=s, fetch=fetcher("2026-12-20", "x", "music"), readme="",
                               now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert "listening_page" not in s.load_pulse_state()


def test_a_plain_site_mention_in_the_readme_is_not_a_night_link(store, output):
    from scripts import listening_link
    readme = "<p>Listen at https://readmeproject.app any night.</p>"
    assert listening_link.main(["--switch", "off"], store=store, fetch=fetcher("2026-12-20", "Commensality", "music"),
                               readme=readme, now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert output.read()["changed"] == "false"


def test_the_deadline_is_11_25_eastern_in_summer_too(output):
    from scripts import listening_link
    s = InMemoryStateStore()
    s._pulse_state = {"publication_id": "a" * 20, "date": "2026-07-20", "word": "Summer", "visitor_mood_tally": {}}
    reds = []
    before = listening_link.main(["--switch", "on"], store=s, fetch=fetcher("2026-07-20", "Summer", "missing"),
                                 now=datetime.fromisoformat("2026-07-20T15:24:00+00:00"), readme="", pause=lambda seconds: None)
    reds.append(output.read().get("red"))
    after = listening_link.main(["--switch", "on"], store=s, fetch=fetcher("2026-07-20", "Summer", "missing"),
                                now=datetime.fromisoformat("2026-07-20T15:25:00+00:00"), readme="", pause=lambda seconds: None)
    reds.append(output.read().get("red"))
    assert (before, after) == (0, 0) and reds == [None, "true"]


def test_a_date_that_is_not_the_edition_s_writes_nothing(store, output, capsys):
    assert writer(store, "--switch", "on", "--date", "2026-12-19") == 0
    assert "listening_page" not in store.load_pulse_state() and "not 2026-12-19" in capsys.readouterr().out


def test_the_switch_and_the_date_come_from_the_environment_in_a_workflow(store, output, monkeypatch):
    from scripts import listening_link
    monkeypatch.setenv("SWITCH", "on")
    monkeypatch.setenv("NIGHT", "")
    assert listening_link.main([], store=store, fetch=fetcher("2026-12-20", "Commensality", "music"), readme="<sub>votes</sub>",
                               pause=lambda s: None, now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert store.load_pulse_state()["listening_page"]["date"] == "2026-12-20"
    monkeypatch.setenv("SWITCH", "anything else")
    assert listening_link.main([], store=store, fetch=fetcher("2026-12-20", "Commensality", "music"), readme="<sub>votes</sub>",
                               pause=lambda s: None, now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert "listening_page" not in store.load_pulse_state()   # only "on" turns it on


def test_a_bad_date_is_refused(store, output):
    assert writer(store, "--switch", "on", "--date", "2026-12-20/../x") == 1
    assert "listening_page" not in store.load_pulse_state()


# the workflow

def workflow():
    return (ROOT / ".github/workflows/listening_link.yml").read_text()


def test_the_workflow_is_a_readme_writer_like_the_others():
    text = workflow()
    assert "group: readme-state-writer" in text and "cancel-in-progress: false" in text and "queue: max" in text
    assert "contents: write" in text and "id-token: write" in text
    for cron in ('"25 10-16 * * *"',):
        assert cron in text
    assert "workflow_dispatch:" in text and "vars.LISTENING_LINK" in text
    for step in ("scripts/listening_link.py", "scripts/build_readme.py", "scripts/publish_readme.py", "scripts/check_published.py"):
        assert step in text
    for secret in ("APIFY", "GEMINI", "BFL", "UNSPLASH", "JAMENDO"):
        assert secret not in text
    assert text.index("scripts/listening_link.py") < text.index("scripts/build_readme.py") < text.index("scripts/publish_readme.py") < text.index("scripts/check_published.py")


def test_the_link_follows_the_nights_publish_and_never_one_that_is_off():
    text = workflow()
    on = text[text.index("\non:"): text.index("\npermissions:")]
    assert 'workflows: ["Site publish"]' in on and "types: [completed]" in on and "branches: [main]" in on
    publish = (ROOT / ".github/workflows/site_publish.yml").read_text()
    assert publish.startswith("name: Site publish\n")   # the trigger is by this name
    job_if = text[text.index("    if: >-"): text.index("    concurrency:")]
    # a publish that is switched off ends as skipped. A red one may have put the page up without its music, and the link reads the page itself first
    assert "github.event_name != 'workflow_run' || github.event.workflow_run.conclusion != 'skipped'" in job_if


def test_the_workflow_is_valid_yaml_for_github():
    import re
    plain = re.compile(r"^\s*(?:-\s+)?[A-Za-z_-]+:\s+(?P<value>[^|>'\"\s].*)\Z")
    for number, line in enumerate(workflow().splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        found = plain.match(line)
        assert not (found and (": " in found["value"] or " #" in found["value"])), f"line {number} needs quotes or a block: {line}"


def test_the_workflow_fails_only_after_the_readme_is_rebuilt():
    text = workflow()
    assert text.index("Rebuild the README") < text.index("Publish the README") < text.index("Read both surfaces") < text.index("steps.link.outputs.red == 'true'")


def test_the_workflow_passes_the_date_through_the_environment():
    check = workflow().split("Read both surfaces", 1)[1]
    assert "steps.link.outputs.date }}\"" not in check and "NIGHT_CHECKED: " + chr(36) + "{{ steps.link.outputs.date }}" in check


def test_github_renders_the_rebuilt_readme_before_it_is_published():
    text = workflow()
    assert text.index("scripts/build_readme.py") < text.index("scripts/check_readme_render.py") < text.index("scripts/publish_readme.py")
    step = text.split("scripts/check_readme_render.py", 1)[0].rsplit("- name:", 1)[1] + text.split("scripts/check_readme_render.py", 1)[1].split("- name:", 1)[0]
    assert "steps.link.outputs.changed == 'true'" in step and "GITHUB_TOKEN: " + chr(36) + "{{ github.token }}" in step and "--if-linked" in step


def test_a_failed_render_check_takes_the_field_back_so_no_other_writer_publishes_it():
    """The field is written before GitHub renders the README; another writer (a vote, a game move) would publish it unchecked."""
    text = workflow()
    render = text.split("scripts/check_readme_render.py", 1)[0].rsplit("- name:", 1)[1]
    assert "id: render" in render
    after = text.split("scripts/check_readme_render.py", 1)[1]
    step = after.split("- name:", 2)[1]
    assert "failure() && steps.link.outputs.changed == 'true' && steps.render.outcome != 'success'" in step   # a failed rebuild too
    assert 'SWITCH: "off"' in step and "scripts/listening_link.py" in step
    assert text.index("scripts/check_readme_render.py") < text.index(step) < text.index("scripts/publish_readme.py")


def test_switching_off_takes_back_a_field_written_this_run(store, output):
    from scripts import listening_link
    assert writer(store, "--switch", "on") == 0 and store.load_pulse_state()["listening_page"]["date"] == "2026-12-20"
    linked = f'<a href="{SITE}/2026-12-20/" title="x"><picture></picture></a>'
    assert listening_link.main(["--switch", "off"], store=store, fetch=fetcher("2026-12-20", "Commensality", "music"), readme=linked,
                               now=datetime.fromisoformat("2026-12-20T15:00:00+00:00")) == 0
    assert "listening_page" not in store.load_pulse_state()


def test_the_workflow_rebuilds_only_when_the_field_changed():
    text = workflow()
    build = text.split("scripts/build_readme.py", 1)[0].rsplit("- name:", 1)[1]
    assert "steps.link.outputs.changed == 'true'" in build



# 21 Dec: GitHub's runners got no answer from the host while the page answered the Mac. The Mac job's green check passes its proof
# (the sha256 of the page it proved on the host); the link stands on it only when GitHub gets no answer at all, and only from the owner.

SHA = "ab" * 32


def silent(url, headers, limit=None):
    raise urllib.error.URLError(ConnectionResetError(104, "Connection reset by peer"))


def answers(status):
    def fetch(url, headers, limit=None):
        return Answer(status, {}, b"")
    return fetch


@pytest.fixture
def owner(monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", "Siyuan-Zhu")
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "Siyuan-Zhu")


def run_link(store, *argv, fetch, now="2026-12-20T15:00:00+00:00", readme_linked=False):
    from scripts import listening_link
    readme = f'<sub>votes · <a href="{SITE}/2026-12-20/">Listen</a></sub>' if readme_linked else "<sub>votes</sub>"
    return listening_link.main(list(argv), store=store, fetch=fetch, now=datetime.fromisoformat(now), readme=readme,
                               pause=lambda seconds: None)


def test_no_answer_with_the_owner_s_proof_writes_the_link(store, output, owner, capsys):
    assert run_link(store, "--switch", "on", "--proof", SHA, fetch=silent) == 0
    assert store.load_pulse_state()["listening_page"] == {"date": "2026-12-20", "verified_at": "2026-12-20T15:00:00+00:00"}
    assert output.read() == {"changed": "true", "check": "false", "date": "2026-12-20", "unseen": "true"}
    said = capsys.readouterr().out
    assert "linked on the Mac's check " + SHA[:12] in said and "GitHub got no answer (URLError ConnectionResetError errno 104)" in said


@pytest.mark.parametrize("fetch", [answers(403), answers(404), fetcher("2026-12-19", "Commensality", "music")],
                         ids=["403", "404", "another night's page"])
def test_a_proof_never_overrides_an_answer(store, output, owner, fetch, capsys):
    assert run_link(store, "--switch", "on", "--proof", SHA, fetch=fetch) == 0
    assert "listening_page" not in store.load_pulse_state() and "waiting" in capsys.readouterr().out
    assert "unseen" not in output.read()


@pytest.mark.parametrize("event, actor", [("schedule", "Siyuan-Zhu"), ("workflow_dispatch", "someone-else"), ("", "")])
def test_a_proof_not_dispatched_by_the_owner_is_ignored(store, output, monkeypatch, event, actor, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_TRIGGERING_ACTOR", actor)
    monkeypatch.setenv("GITHUB_REPOSITORY_OWNER", "Siyuan-Zhu")
    assert run_link(store, "--switch", "on", "--proof", SHA, fetch=silent) == 0
    said = capsys.readouterr().out
    assert "listening_page" not in store.load_pulse_state() and "proof ignored: not dispatched by the owner" in said and "waiting" in said


@pytest.mark.parametrize("proof", ["abc", SHA.upper(), SHA[:-1], SHA + "a", "g" * 64])
def test_a_proof_that_is_not_a_sha256_is_ignored(store, output, owner, proof, capsys):
    assert run_link(store, "--switch", "on", "--proof", proof, fetch=silent) == 0
    said = capsys.readouterr().out
    assert "listening_page" not in store.load_pulse_state() and "proof ignored: not a sha256" in said and proof not in said


def test_no_answer_keeps_a_link_that_is_there(store, output, capsys):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert run_link(store, "--switch", "on", fetch=silent, now="2026-12-20T16:30:00+00:00", readme_linked=True) == 0   # after 11:25 ET too
    assert store.load_pulse_state()["listening_page"]["verified_at"] == "t"
    assert output.read() == {"changed": "false", "check": "false", "date": "2026-12-20", "unseen": "true"}
    assert "kept: GitHub got no answer" in capsys.readouterr().out


def test_no_answer_keeps_a_link_in_state_and_rebuilds_a_readme_without_it(store, output):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert run_link(store, "--switch", "on", fetch=silent) == 0
    assert output.read() == {"changed": "true", "check": "false", "date": "2026-12-20", "unseen": "true"}


def test_no_answer_without_a_proof_or_a_link_still_waits_and_goes_red_at_11_25(store, output, capsys):
    assert run_link(store, "--switch", "on", fetch=silent, now="2026-12-20T16:00:00+00:00") == 0
    assert "waiting: the page did not answer" in capsys.readouterr().out and "unseen" not in output.read()
    assert run_link(store, "--switch", "on", fetch=silent, now="2026-12-20T16:25:00+00:00") == 0
    assert output.read().get("red") == "true"


def test_a_404_still_takes_off_a_link_that_is_there(store, output):
    store._pulse_state["listening_page"] = {"date": "2026-12-20", "verified_at": "t"}
    assert run_link(store, "--switch", "on", fetch=answers(404), readme_linked=True) == 0
    assert "listening_page" not in store.load_pulse_state()


def test_the_proof_comes_from_the_environment_in_a_workflow(store, output, owner, monkeypatch):
    monkeypatch.setenv("PROOF", SHA)
    assert run_link(store, "--switch", "on", fetch=silent) == 0
    assert store.load_pulse_state()["listening_page"]["date"] == "2026-12-20"


def test_the_workflow_takes_the_proof_as_a_dispatch_input_through_the_environment():
    text = workflow()
    inputs = text.split("workflow_dispatch:", 1)[1].split("permissions:", 1)[0]
    assert "      proof:" in inputs and "required: false" in inputs.split("proof:", 1)[1]
    assert "PROOF: " + chr(36) + "{{ inputs.proof }}" in text
    for line in text.splitlines():
        if "inputs.proof" in line:
            assert line.strip().startswith("PROOF:"), line


def test_the_workflow_does_not_read_the_page_from_github_when_the_link_stands_unseen():
    step = workflow().split("- name: Read both surfaces", 1)[1].split("- name:", 1)[0]
    assert "steps.link.outputs.unseen != 'true'" in step
