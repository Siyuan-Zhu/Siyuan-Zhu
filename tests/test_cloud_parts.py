"""Music, page and link in Google Cloud: the steps come from GitHub's own files. Stand-ins only: no network, no store, no paid call."""
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import time

import pytest

from scripts import cloud_parts
from scripts.cloud_parts import Unknown
from src.state_store import InMemoryStateStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2030, 1, 2, 8, 57, 1, tzinfo=timezone.utc)
SWITCHES = {"SITE_PUBLISH": "on", "SITE_FRONT": "on", "LISTENING_LINK": "on", "SITE_KEPT_BUCKET": "gs://b"}
START = {"TARGET_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu", "PATH": "/bin", "HOME": "/home/engine", "CLOUD_RUN_JOB": "zeitgeist-x", "CLOUD_RUN_EXECUTION": "zeitgeist-x-1",
         "ENGINE_GITHUB_TOKEN": "a-github-token", "SOMETHING_ELSE": "stays out", "SWITCHES_BUCKET": "a-bucket"}

HERE = [name for name, part in cloud_parts.PARTS.items() if cloud_parts.in_file((ROOT / part.file).read_text("utf-8"), part.job)]   # the director joins once its job is on main

@pytest.fixture(autouse=True)
def nobody_asks_the_store(monkeypatch):
    """Only a test that hands in its own Turn plays whose night it is."""
    monkeypatch.setattr(cloud_parts.cloud_night, "START_PARTS", False)


def marked(text):
    """GitHub's marks begin with a sign that the repository allows in no test, so here an @ stands for it."""
    return text.replace("@{{", chr(36) + "{{")


def part(name, outcomes=None, outputs=None, switches=SWITCHES, clock=time.monotonic, **env):
    """Runs one part with steps that only say how they end. Gives its exit code, and each step's script, env and seconds."""
    ran = []

    def run(script, given, seconds):
        ran.append((script, given, seconds))
        for words, text in (outputs or {}).items():
            if words in script:
                Path(given["GITHUB_OUTPUT"]).write_text(text)
        return next((how for words, how in (outcomes or {}).items() if words in script), "success")

    code = cloud_parts.main([name], START | env, run=run, now=NOW, clock=clock, switches=lambda bucket, now: switches,
                            keys=lambda wanted: {key: f"value-of-{key}" for key in wanted}, starts=lambda root: True)
    return code, ran


class Turn:
    """One part's side of scripts/night_turn.py. ends: after how many steps the night is lost."""

    def __init__(self, begins=True, ends=99):
        self.begins, self.ends, self.said, self.asked = begins, ends, [], None

    def __call__(self, name, night, now):
        self.asked = (name, night, now)
        self.store, self.day, self.part = InMemoryStateStore(), "2030-01-02", name
        return self

    def begin(self):
        self.said.append("begin")
        return self.begins

    def keep_on(self):
        self.said.append("keep on")

    def end(self):
        self.said.append("end")

    def lost(self):
        return self.ends <= 0


def in_turn(name, turn, outcome="success", **outputs):
    ran = []

    def run(script, given, seconds, lost):
        ran.append(script)
        assert lost == turn.lost
        turn.ends -= 1
        return "lost" if lost() else outcome
    return cloud_parts.main([name], START, run=run, now=NOW, switches=lambda bucket, now: SWITCHES, keys=lambda wanted: dict.fromkeys(wanted, "k"), turn_of=turn), ran


def test_a_part_gives_its_sign_before_its_first_step_and_a_last_one_after():
    turn = Turn()
    code, ran = in_turn("page", turn)
    assert code == 0 and len(ran) == 2 and turn.said == ["begin", "keep on", "end"] and turn.asked == ("page", SWITCHES, NOW)


@pytest.mark.parametrize("name", HERE)
def test_a_part_does_nothing_on_a_night_that_github_has_taken(name):
    turn = Turn(begins=False)
    assert in_turn(name, turn) == (0, []) and turn.said == ["begin"]


def test_a_part_that_lost_the_night_touches_nothing_more_not_even_to_put_the_last_page_back():
    code, ran = in_turn("page", Turn(ends=2))
    assert code == 1 and len(ran) == 2 and "--inputs" in ran[-1]
    assert in_turn("page", Turn(), "failure")[1][-1].strip().endswith("--after-stop")   # as it does after a fault of its own


def test_a_part_that_lost_the_night_between_two_steps_starts_no_other():
    assert in_turn("page", Turn(ends=0)) == (1, [])


def test_a_part_started_by_hand_while_the_parts_are_off_asks_nobody(monkeypatch):
    assert cloud_parts.turn_of("page", SWITCHES, NOW) is None
    monkeypatch.setattr(cloud_parts.cloud_night, "START_PARTS", True)
    turn = cloud_parts.turn_of("page", SWITCHES, NOW)
    assert (turn.day, turn.part) == ("2030-01-02", "page")


DAY = datetime(2030, 1, 2, 19, 0, tzinfo=timezone.utc)   # 14:00 in New York


@pytest.fixture
def by_day(monkeypatch, tmp_path):
    """Runs the page with a line in BY_DAY. Gives its exit code and what the program that makes the page was told."""
    def go(line, now=DAY, name="page", switches=SWITCHES):
        (tmp_path / "asked.json").write_text(line if isinstance(line, str) else json.dumps(line))
        monkeypatch.setattr(cloud_parts, "BY_DAY", tmp_path / "asked.json")
        ran, turn = [], Turn()

        def run(script, given, seconds, lost=None):
            ran.append((script, given))
            return "success"
        code = cloud_parts.main([name], START, run=run, now=now, switches=lambda bucket, now: switches, keys=lambda wanted: dict.fromkeys(wanted, "k"), turn_of=turn)
        told = [(given["WANT_ACTION"], given["WANT_DATE"], given["GITHUB_EVENT_NAME"], given["GITHUB_RUN_ATTEMPT"]) for script, given in ran if "site_publish.py --inputs" in script]
        return code, told, turn.said
    return go


ASKED = {"date": "2030-01-02", "action": "rollback", "night": "2030-01-02"}


def test_a_page_asked_for_by_day_is_made_as_from_the_form_and_takes_no_night(by_day):
    assert by_day(ASKED) == (0, [("rollback", "2030-01-02", "workflow_dispatch", "2")], [])
    assert by_day({"date": "2030-01-02", "action": "rehearsal"}, switches=SWITCHES | {"SITE_PUBLISH": ""})[1] == [("rehearsal", "", "workflow_dispatch", "2")]
    assert by_day(ASKED, DAY.replace(hour=14))[1:] == by_day(ASKED)[1:]   # from 09:00 on


@pytest.mark.parametrize("line, hour", [({}, 19), (ASKED | {"date": "2030-01-01"}, 19), (ASKED, 9), (ASKED, 13), (ASKED, 3), ("", 9), ("[]", 9)])   # 04:00, 08:00 and 22:00 in New York
def test_a_line_that_was_left_there_never_takes_the_place_of_the_nights_page(by_day, line, hour):
    assert by_day(line, DAY.replace(hour=hour)) == (0, [("", "", "workflow_run", "1")], ["begin", "keep on", "end"])


@pytest.mark.parametrize("line", [*(ASKED | {"action": action} for action in ("rollback by force", "first copy", "", None, "rehearsal")), "", "[]", "null",
                                  {"date": "2030-01-02", "action": "rollback"}, {"date": "2030-01-02", "action": "tonight"}, {"date": "2030-01-02", "action": "first copy"}, ASKED | {"night": ""}, ASKED | {"nihgt": "x"}])
def test_a_line_by_day_that_is_not_whole_starts_nothing(by_day, line, capsys):
    assert by_day(line)[:2] == (2, []) and "refused before the first step" in capsys.readouterr().out


def test_the_line_is_for_the_page_alone_and_no_day_is_asked_for_on_main(by_day):
    assert by_day(ASKED, name="music")[2] == ["begin", "keep on", "end"]
    assert json.loads((ROOT / "config/page_by_day.json").read_text("utf-8")).get("action") in (None, *cloud_parts.CAN_ASK)


def words(ran):
    return [script.strip().removeprefix("python3 ").removeprefix("python ").split(" --message")[0] for script, _, _ in ran]


DUE = {"night_music.py due": "due=true\ndate=2030-01-02\n"}


def test_a_night_with_a_piece_runs_the_music_steps_in_their_order():
    code, ran = part("music", outputs=DUE)
    assert code == 0
    assert [text.split(" --")[0] for text in words(ran)] == ["scripts/night_music.py due", "scripts/night_music.py list", "scripts/maintain_spend_control.py", "scripts/night_music.py choose"]
    choose = ran[-1][1]
    assert choose["NIGHT"] == "2030-01-02" and choose["MUSIC_MONTH_USD"] == "" and choose["GEMINI_API_KEY"] == "value-of-GEMINI_API_KEY"


def test_a_night_that_has_its_piece_asks_nothing_more():
    code, ran = part("music", outputs={"night_music.py due": "due=false\ndate=2030-01-02\n"})
    assert code == 0 and words(ran) == ["scripts/night_music.py due"]


def test_a_list_of_titles_that_fails_does_not_stop_the_choice_and_a_failed_ledger_does():
    code, ran = part("music", {"night_music.py list": "failure"}, DUE)
    assert code == 0 and words(ran)[-1] == "scripts/night_music.py choose"
    code, ran = part("music", {"maintain_spend_control": "failure"}, DUE)
    assert code == 1 and "choose" not in str(words(ran))   # the page goes up without a piece


def test_the_page_part_leaves_out_what_only_prepares_githubs_machine():
    code, ran = part("page")
    assert code == 0
    assert words(ran) == ["tools/launch/make_first.py doctor", "scripts/site_publish.py --inputs"]
    env = ran[-1][1]
    assert env["SITE_PUBLISH"] == env["SITE_FRONT"] == "on" and env["WANT_ACTION"] == env["WANT_DATE"] == ""
    assert env["HOSTINGER_API_TOKEN"] == "value-of-HOSTINGER_API_TOKEN" and env["PRIVATE_WORDS"] == "value-of-PRIVATE_WORDS"


@pytest.mark.parametrize("ending", ["failure", "cancelled"])
def test_a_page_that_stops_puts_the_last_one_back_and_the_link_is_still_looked_at(ending):
    code, ran = part("page", {"--inputs": ending})
    assert code == 1 and words(ran)[-1] == "scripts/site_publish.py --after-stop"


LINKED = "changed=true\ncheck=true\ndate=2030-01-02\n"


@pytest.mark.parametrize("said, wanted", [
    (LINKED, ["check_runtime_configuration.py --visitor", "listening_link.py", "build_readme.py", "check_readme_render.py --if-linked", "publish_readme.py", "check_published.py --wait 120"]),
    (LINKED + "unseen=true\n", ["check_runtime_configuration.py --visitor", "listening_link.py", "build_readme.py", "check_readme_render.py --if-linked", "publish_readme.py"]),
    ("changed=false\ncheck=true\ndate=x\n", ["check_runtime_configuration.py --visitor", "listening_link.py", "check_published.py --wait 120"]),
    ("changed=false\ncheck=false\ndate=x\n", ["check_runtime_configuration.py --visitor", "listening_link.py"]),
])
def test_the_link_part_does_what_its_own_step_found(said, wanted):
    code, ran = part("link", outputs={"listening_link.py": said})
    assert code == 0 and words(ran) == ["scripts/" + each for each in wanted]


def test_a_readme_that_github_would_not_show_takes_the_link_back():
    code, ran = part("link", {"check_readme_render": "failure"}, {"listening_link.py": LINKED})
    assert code == 1 and words(ran)[-1] == "scripts/listening_link.py" and ran[-1][1]["SWITCH"] == "off" and ran[1][1]["SWITCH"] == "on"
    assert "publish_readme" not in str(words(ran))


def test_no_page_by_the_last_hour_is_red():
    code, ran = part("link", {"exit 1": "failure"}, {"listening_link.py": "changed=false\ncheck=false\ndate=x\nred=true\n"})
    assert code == 1 and words(ran)[-1] == "exit 1"


@pytest.mark.parametrize("name", HERE)
def test_a_step_sees_the_machine_and_what_the_file_lists_and_no_key_of_another_part(name):
    _, ran = part(name, outputs=DUE | {"listening_link.py": LINKED})
    file = (ROOT / cloud_parts.PARTS[name].file).read_text("utf-8")
    machine = {"PATH", "HOME", "CLOUD_RUN_JOB", "CLOUD_RUN_EXECUTION", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_REF_NAME", "GITHUB_SHA",
               "GITHUB_EVENT_NAME", "GITHUB_OUTPUT", "GITHUB_WORKFLOW", "GITHUB_WORKFLOW_REF"}
    for script, env, _ in ran:
        assert all(re.search(rf"(?m)^ +{key}: ", file) for key in set(env) - machine)
        assert "stays out" not in env.values() and "SWITCHES_BUCKET" not in env and "ENGINE_GITHUB_TOKEN" not in env
        assert env["GITHUB_EVENT_NAME"] == "workflow_run" and f"name: {env['GITHUB_WORKFLOW']}\n" in file and cloud_parts.PARTS[name].file in env["GITHUB_WORKFLOW_REF"]
    doctor = next((env for script, env, _ in ran if "doctor" in script), {})
    assert not any(str(value).startswith("value-of") for value in doctor.values())


def test_each_part_asks_for_its_own_keys_and_no_other():
    asked = {}
    for name in ("music", "page", "link"):
        cloud_parts.main([name], START, run=lambda *given: "success", now=NOW, switches=lambda *_: SWITCHES, keys=lambda wanted, name=name: asked.setdefault(name, set(wanted)) and dict.fromkeys(wanted, "x"), starts=lambda root: True)
    assert asked == {"music": {"GEMINI_API_KEY", "BFL_API_KEY", "UNSPLASH_ACCESS_KEY", "APIFY_TOKEN", "JAMENDO_CLIENT_ID"},
                     "page": {"HOSTINGER_API_TOKEN", "SITE_HIDDEN_PATH", "PRIVATE_WORDS", "JAMENDO_CLIENT_ID", "UNSPLASH_ACCESS_KEY"},
                     "link": {"PULSE_VOTE_SALT"}}


@pytest.mark.parametrize("name, off", [("music", "SITE_PUBLISH"), ("page", "SITE_PUBLISH")])
def test_a_part_that_is_switched_off_does_nothing_and_is_not_red(name, off):
    code, ran = part(name, switches=SWITCHES | {off: "off"})
    assert code == 0 and ran == []


@pytest.mark.parametrize("name", HERE)
@pytest.mark.parametrize("old, new", [
    ("    runs-on: ubuntu", "    strategy: x\n    runs-on: ubuntu"),
    ("      - uses: actions/checkout", "      - uses: someone/new@v1\n      - uses: actions/checkout"),
    ("      - uses: actions/checkout", "      - name: new\n        shell: python\n        run: x\n      - uses: actions/checkout"),
    ("      - uses: actions/checkout", "      - if: hashFiles('x') == 'y'\n        run: x\n      - uses: actions/checkout"),
    ("      - uses: actions/checkout", "      - env:\n          A: @{{ secrets.A_NEW_KEY }}\n        run: x\n      - uses: actions/checkout"),
    ("      - uses: actions/checkout", "      - run: echo @{{ github.sha }}\n      - uses: actions/checkout"),
    ("      - uses: actions/checkout", "      - run: \"python x.py\"\n      - uses: actions/checkout"),
    ("      - uses: actions/checkout", "      - run: pip install x && python @{{ github.sha }}\n      - uses: actions/checkout"),
])
def test_anything_new_in_the_file_stops_it_before_the_first_step(monkeypatch, tmp_path, capsys, name, old, new):
    given = cloud_parts.PARTS[name]
    text = (ROOT / given.file).read_text("utf-8")
    at = text.index(f"\n  {given.job}:\n")
    file = tmp_path / "changed.yml"
    file.write_text(text[:at] + text[at:].replace(old, marked(new), 1), "utf-8")
    monkeypatch.setitem(cloud_parts.PARTS, name, given._replace(file=file))
    code, ran = part(name)
    assert code == 2 and ran == [] and "refused before the first step" in capsys.readouterr().out


def test_only_a_plain_line_that_installs_packages_is_left_out_and_a_setting_of_the_whole_file_stops_it(monkeypatch, tmp_path):
    given, file = cloud_parts.PARTS["link"], tmp_path / "changed.yml"
    text = (ROOT / given.file).read_text("utf-8")
    monkeypatch.setitem(cloud_parts.PARTS, "link", given._replace(file=file))
    file.write_text(text.replace("- run: pip install -r requirements.txt", "- run: pip install -r requirements.txt && python more.py"), "utf-8")
    assert any("more.py" in script for script, _, _ in part("link")[1])
    file.write_text(text.replace("\njobs:\n", "\nenv:\n  A: b\njobs:\n"), "utf-8")
    assert part("link") == (2, [])


@pytest.mark.parametrize("gone", cloud_parts.PARTS["page"].prepares)
def test_a_step_that_prepared_the_machine_and_is_gone_stops_it(monkeypatch, tmp_path, gone):
    given = cloud_parts.PARTS["page"]
    file = tmp_path / "changed.yml"
    file.write_text((ROOT / given.file).read_text("utf-8").replace(gone, "Another step"), "utf-8")
    monkeypatch.setitem(cloud_parts.PARTS, "page", given._replace(file=file))
    code, ran = part("page")
    assert code == 2 and ran == []


def test_a_steps_own_time_and_the_jobs_time_both_count():
    _, ran = part("page")
    limits = {script.split()[-1]: seconds for script, _, seconds in ran}
    assert limits["--inputs"] == 110 * 60 and 179 * 60 < limits["doctor"] <= 180 * 60


@pytest.mark.parametrize("own_time, last", [("", "check_readme_render.py --if-linked"), ("        timeout-minutes: 5\n", "listening_link.py")])
def test_a_step_that_used_up_its_own_time_failed_and_a_job_that_did_was_stopped(monkeypatch, tmp_path, own_time, last):
    given = cloud_parts.PARTS["link"]
    file = tmp_path / "changed.yml"
    file.write_text((ROOT / given.file).read_text("utf-8").replace("        id: render\n", "        id: render\n" + own_time), "utf-8")
    monkeypatch.setitem(cloud_parts.PARTS, "link", given._replace(file=file))
    code, ran = part("link", {"check_readme_render": "cancelled"}, {"listening_link.py": LINKED})
    assert code == 1 and words(ran)[-1] == "scripts/" + last


NAMES = {"github.ref": "refs/heads/main", "vars.A": "on", "vars.B": "", "steps.x.outputs.y": "True"}


@pytest.mark.parametrize("text, good, bad", [      # what GitHub answers after steps that went well, and after one that failed
    ("vars.A == 'on'", True, False),
    ("vars.B == ''", True, False),
    ("steps.x.outputs.y == 'true'", True, False),   # GitHub compares words without regard to capitals
    ("vars.B || 'z'", "z", False),
    ("always()", True, True),
    ("failure()", False, True),
    ("failure() || cancelled()", False, True),
    ("!cancelled() && vars.A == 'on'", True, True),
    ("vars.A == 'off' || vars.A == 'on' && vars.B == 'x'", False, False),
    ("(vars.A == 'on' || vars.B == 'x') && vars.B != 'x'", True, False),
    ("vars.A == 'on' && 'yes' || 'no'", "yes", False),
    ("'it''s'", "it's", False),
])
def test_conditions_give_githubs_answers(text, good, bad):
    assert cloud_parts.holds(text, NAMES, "success") == bool(good) and cloud_parts.holds(text, NAMES, "failure") == bad


def test_after_a_stop_cancelled_holds_and_failure_does_not():
    assert cloud_parts.holds("cancelled()", {}, "cancelled") and not cloud_parts.holds("failure()", {}, "cancelled") and not cloud_parts.holds("!cancelled()", {}, "cancelled")


@pytest.mark.parametrize("text", ["contains('a', 'b')", "vars.A = 'on'", "github.new", "vars.A ==", "(vars.A", "1 < 2", "vars.A == always()", ""])
def test_a_condition_that_it_does_not_know_is_refused(text):
    with pytest.raises(Unknown):
        cloud_parts.holds(text, NAMES, "success")


def test_a_value_is_a_word_or_one_expression():
    value = lambda text: cloud_parts.value_of(marked(text), NAMES)
    assert [value(text) for text in ("on", '"1"', "''", "@{{ vars.B || 'json' }}", "@{{ vars.A == 'on' && 'on' || 'off' }}", "@{{ vars.A == 'on' }}")] == ["on", "1", "", "json", "on", "true"]
    for text in ("a @{{ vars.A }}", "@{{ vars.A }}@{{ vars.B }}", "@{{ failure() }}"):
        with pytest.raises(Unknown):
            value(text)


def test_the_switches_are_the_file_of_new_yorks_day_in_the_bucket_that_the_job_names(capsys):
    asked = []

    def answers(request, timeout):
        asked.append((request.full_url, request.get_header("Authorization")))
        return io.BytesIO(json.dumps(SWITCHES).encode())
    late = datetime(2030, 1, 3, 4, 59, tzinfo=timezone.utc)   # still January 2 in New York
    for now, day in ((NOW, "2030-01-02"), (late, "2030-01-02"), (late.replace(hour=5), "2030-01-03")):
        assert cloud_parts.tonights_switches("a-bucket", now, token=lambda: ("t", 1.0), opener=answers) == SWITCHES
        assert asked[-1] == (f"https://storage.googleapis.com/storage/v1/b/a-bucket/o/{day}.json?alt=media", "Bearer t")

    def silent(bucket, now):
        raise OSError("an address")
    keys = lambda wanted: pytest.fail("a key was read")
    assert cloud_parts.main(["page"], START, run=lambda *_: pytest.fail("a step ran"), now=NOW, switches=silent, keys=keys) == 2
    said = capsys.readouterr().out
    assert "refused before the first step: OSError" in said and "an address" not in said


def test_switches_of_another_form_stop_it_before_the_first_step(capsys):
    read = lambda bucket, now: cloud_parts.tonights_switches(bucket, now, token=lambda: ("t", 1.0), opener=lambda *_, **__: io.BytesIO(b"[]"))
    assert cloud_parts.main(["page"], START, now=NOW, switches=read, run=lambda *_: pytest.fail("a step ran")) == 2
    assert "refused before the first step: the form of the switches" in capsys.readouterr().out


def test_what_a_part_is_told_about_switches_in_its_own_settings_counts_for_nothing():
    _, ran = part("page", SWITCHES='{"SITE_KEPT_BUCKET": "gs://elsewhere"}', SITE_KEPT_BUCKET="gs://elsewhere")
    assert ran[-1][1]["SITE_KEPT_BUCKET"] == "gs://b"


def test_a_part_that_is_off_reads_no_key():
    assert cloud_parts.main(["page"], START, now=NOW, switches=lambda *_: {}, keys=lambda wanted: pytest.fail("a key was read")) == 0


def test_a_step_gets_no_more_than_what_is_left_of_the_jobs_time_and_the_last_ones_a_minute():
    times = iter([0, 0, 0, 178 * 60, 178 * 60 + 30])
    code, ran = part("page", {"--inputs": "failure"}, clock=lambda: next(times, 181 * 60))
    assert code == 1 and [round(seconds) for _, _, seconds in ran][1:] == [90, 60]


def test_when_the_jobs_time_is_over_nothing_more_starts_though_the_last_step_may_fail():
    """The list of titles may fail. When it uses up the job's time, GitHub stops the job all the same, before the paid choice."""
    times = iter([0, 0, 0, 0, 0])
    code, ran = part("music", {"night_music.py list": "cancelled"}, DUE, clock=lambda: next(times, 45 * 60))
    assert code == 1 and words(ran)[-1].startswith("scripts/night_music.py list")


def test_the_log_names_steps_and_how_they_ended_and_no_value(capsys):
    part("page")
    said = capsys.readouterr().out
    assert "Publish the night: success" in said and "value-of" not in said and "gs://b" not in said


def test_a_planned_job_that_is_not_in_the_file_yet_does_nothing_and_a_missing_one_is_a_fault(tmp_path, monkeypatch, capsys):
    without = tmp_path / "publish.yml"
    without.write_text("name: Site publish\non:\n  workflow_dispatch:\njobs:\n  publish:\n    steps:\n")
    monkeypatch.setitem(cloud_parts.PARTS, "director", cloud_parts.PARTS["director"]._replace(file=without))
    assert part("director") == (0, []) and "director: not in the file yet" in capsys.readouterr().out
    monkeypatch.setitem(cloud_parts.PARTS, "music", cloud_parts.PARTS["music"]._replace(file=without))
    assert part("music") == (2, [])


def test_only_the_link_needs_the_github_token():
    without = {"ENGINE_GITHUB_TOKEN": ""}
    assert part("music", **without)[0] == part("page", **without)[0] == 0
    code, ran = part("link", **without)
    assert code == 2 and ran == []


def test_a_wrong_word_runs_nothing():
    for argv in ([], ["edition"], ["page", "link"]):
        assert cloud_parts.main(argv, START) == 2
