"""The question before a merge (scripts/may_go_in.py): code stays out from 2:45 until the edition and its page have ended."""
from datetime import datetime
import json
import subprocess
from zoneinfo import ZoneInfo

import pytest

from scripts import may_go_in

NEW_YORK = ZoneInfo("America/New_York")
OUT = datetime.fromisoformat("2026-12-24T08:55:17+00:00")   # 3:55 in New York
CODE, DATA = ["src/site_publish/runner.py", "tests/test_x.py"], ["data/page_choice/2026-12-24.json", "config/music_by_itself.txt", "docs/a.md", "README.md"]
ENDED = [{"title": "Site publish after the edition", "at": "2026-12-24T08:56:33Z", "status": "completed", "page": "failure"}]


def at(clock: str, day="2026-12-24") -> datetime:
    return datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=NEW_YORK)


def ask(clock="04:30", files=CODE, edition=OUT, linked=False, writing="", runs=ENDED):
    return may_go_in.answer(at(clock), files, edition=edition, linked=linked, writing=writing, runs=runs)


@pytest.mark.parametrize("clock, says", [("00:10", True), ("02:44", True), ("02:45", False), ("03:47", False), ("06:00", False), ("11:59", False), ("12:00", True), ("23:50", True)])
def test_code_stays_out_from_a_quarter_to_three_while_the_edition_isnt_out(clock, says):
    yes, why = ask(clock, edition=None, runs=[])
    assert yes is says and ("edition" in why) is not says


@pytest.mark.parametrize("clock", ["00:10", "05:00", "15:00"])
def test_code_stays_out_at_any_hour_while_github_writes_to_main(clock):
    assert ask(clock, writing="the link", linked=True) == (False, "the link is being made") and ask(clock, writing="the link", files=DATA)[0]


def test_a_page_job_that_ran_without_todays_edition_opens_nothing():
    assert ask(edition=None) == (False, "today's edition isn't out yet")


@pytest.mark.parametrize("end", ["success", "failure", "cancelled", "timed_out"])
def test_it_stays_out_until_the_nights_page_job_has_ended(end):
    assert ask(runs=[]) == (False, "the edition is out, and its page job hasn't ended yet")
    assert ask(runs=[ENDED[0] | {"page": end}])[0]   # however it ended: a held night waits for a choice or a repair


@pytest.mark.parametrize("change", [{"title": "Site publish rehearsal"}, {"title": "Site publish rollback"}, {"at": "2026-12-24T08:55:16Z"}, {"page": "skipped"}, {"page": None}])
def test_a_run_that_made_no_page_of_this_night_doesnt_count(change):
    assert not ask(runs=[ENDED[0] | change])[0]


def test_when_googles_parts_made_the_page_its_link_in_the_readme_says_so():
    skipped = [ENDED[0] | {"page": "skipped"}]   # GitHub found them at work
    assert not ask(runs=skipped)[0] and ask(runs=skipped, linked=True)[0]


@pytest.mark.parametrize("status", ["in_progress", "queued", "waiting", "requested", "pending"])
@pytest.mark.parametrize("clock", ["01:00", "05:00", "13:00"])
def test_nothing_goes_in_at_any_hour_while_a_page_job_is_at_work(clock, status):
    """Once a page job began one minute before a merge and ended red."""
    yes, why = ask(clock, runs=ENDED + [{"title": "Site publish rehearsal", "at": "2026-12-24T05:59:00Z", "status": status, "page": None}])
    assert not yes and "page job" in why


def test_data_goes_in_at_any_hour():
    for clock in ("01:00", "03:50", "05:00"):
        assert ask(clock, files=DATA, edition=None, runs=[]) == (True, "no code in it")
    assert not ask(files=DATA + ["assets/fonts/a.woff2"], edition=None, runs=[])[0]


@pytest.mark.parametrize("path", ["src/a.py", "scripts/a.py", "tools/a.mjs", "deploy/a", "assets/fonts/a.woff2", "requirements.txt", "requirements-ci.lock",
                                  ".github/workflows/a.yml", "a new folder/a.txt", "src/sound/a.md", "dataset/a.py", "docsrc.py", "tests/listen_records.py",
                                  "config/orbit_sources.json"])
def test_whatever_isnt_known_to_be_data_is_code(path):
    assert not ask("03:00", files=[path], edition=None, runs=[])[0]


def test_a_request_without_a_file_is_refused():
    assert ask(files=[]) == (False, "no changed file found")


def test_the_hours_are_new_yorks_in_summer_too():
    def july(clock):
        return may_go_in.answer(at(clock, "2027-07-01"), CODE, edition=None, linked=False, writing="", runs=[])[0]
    assert july("02:44") and not july("02:45") and not july("11:59") and july("12:00")


# what it reads

def git(tree, *words):
    return subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.invalid", *words], cwd=tree, check=True, capture_output=True, text=True).stdout


def test_it_reads_the_newest_main_and_moves_nothing_local(tmp_path):
    there, here = tmp_path / "there", tmp_path / "here"
    (there / "data").mkdir(parents=True)
    git(there, "init", "-q", "-b", "main")
    entry = {"date": "2026-12-23", "published_at": "2026-12-23T08:55:17.047493Z"}
    (there / "data/pulse_feed.json").write_text(json.dumps({"entries": [entry]}))
    (there / "README.md").write_text("https://readmeproject.app/2026-12-23/")
    git(there, "add", "."), git(there, "commit", "-qm", "a")
    git(tmp_path, "clone", "-q", "--depth", "1", there.as_uri(), "here")
    (there / "data/pulse_feed.json").write_text(json.dumps({"entries": [{"date": "2026-12-24", "published_at": "2026-12-24T08:55:17Z"}, entry]}))
    git(there, "commit", "-qam", "b")
    assert may_go_in.read_main("2026-12-24", here) == {"edition": OUT, "linked": False}
    assert may_go_in.read_main("2026-12-23", here)["linked"] is True and may_go_in.read_main("2026-12-25", here)["edition"] is None
    assert git(here, "status", "--porcelain") == "" and git(here, "log", "--format=%s") == "a\n"


def test_it_reads_every_file_of_the_request_by_both_names():
    pages = [[{"filename": "docs/a.md", "previous_filename": "src/a.py"}] + [{"filename": f"data/{n}"} for n in range(99)], [{"filename": "src/ä b.py"}], []]
    files = may_go_in.read_files(7, lambda path: pages[int(path.split("/pulls/7/files?per_page=100&page=")[1]) - 1])
    assert len(files) == 102 and {"docs/a.md", "src/a.py", "src/ä b.py"} <= set(files)


@pytest.mark.parametrize("busy, says", [("daily_zeitgeist", "an edition"), ("mobile_interject", "an edition"), ("listening_link", "the link"),
                                        ("community_game_move", "a visitor's move"), ("take_down_edition", "a take-down"), ("other", "")])
@pytest.mark.parametrize("status", ["in_progress", "queued"])
def test_it_sees_what_is_being_written_to_main(busy, says, status):
    def api(path):
        assert path.endswith("/runs?per_page=50")   # a run at work can stand behind newer ones that have ended
        return {"workflow_runs": [{"status": "completed"}, {"status": status if f"/{busy}.yml/" in path else "completed"}]}
    assert may_go_in.read_writing(api) == says


def test_it_reads_the_page_jobs_of_the_day():
    asked = []

    def api(path):
        asked.append(path)
        if path.endswith("/jobs?per_page=100"):
            return {"jobs": [{"name": "turn", "conclusion": "success"}, {"name": "publish", "conclusion": "failure"}]}
        return {"workflow_runs": [{"id": 5, "display_title": "Site publish tonight", "created_at": "2026-12-24T13:07:03Z", "status": "completed"},
                                  {"id": 4, "display_title": "Site publish tonight", "created_at": "2026-12-23T13:07:03Z", "status": "completed"}]}
    runs = may_go_in.read_runs(at("09:00"), api)
    assert runs[0] == {"title": "Site publish tonight", "at": "2026-12-24T13:07:03Z", "status": "completed", "page": "failure"} and runs[1]["page"] is None
    assert asked[0].endswith("/actions/workflows/site_publish.yml/runs?per_page=50")
    assert len(asked) == 2 and "/runs/5/" in asked[1]   # yesterday's jobs aren't asked for


@pytest.mark.parametrize("busy", ["read_writing", "read_runs", None])
def test_the_whole_look_puts_all_four_together(monkeypatch, busy):
    monkeypatch.setattr(may_go_in, "read_files", lambda number: CODE * (number == 7))
    monkeypatch.setattr(may_go_in, "read_main", lambda day: {"edition": OUT if day == "2026-12-24" else None, "linked": False})
    monkeypatch.setattr(may_go_in, "read_writing", lambda: "the link" * (busy == "read_writing"))
    monkeypatch.setattr(may_go_in, "read_runs", lambda now: ENDED + [ENDED[0] | {"status": "queued"}] * (busy == "read_runs"))
    assert may_go_in.look(7, at("05:00"))[0] is (busy is None)


# the program

def run(capsys, words, answer=(False, "the edition isn't out yet"), broken=False):
    def look(number, now):
        assert number == 7
        if broken:
            raise subprocess.CalledProcessError(1, "gh", stderr="a token")
        return answer
    code = may_go_in.main(words, at("04:00"), look)
    return code, capsys.readouterr().out


def test_yes_ends_with_0_and_no_with_1(capsys):
    assert run(capsys, ["7"], (True, "no code in it")) == (0, "yes: no code in it\n")
    assert run(capsys, ["7"]) == (1, "no: the edition isn't out yet\n")


def test_when_nobody_can_be_asked_the_answer_is_no_and_nothing_of_the_fault_is_shown(capsys):
    assert run(capsys, ["7"], broken=True) == (1, "no: nobody could be asked (CalledProcessError)\n")


def test_a_repair_at_night_goes_in_with_a_reason_and_leaves_a_line_for_the_board(capsys):
    code, said = run(capsys, ["7", "--anyway", "the page can't be built without it"])
    assert code == 0 and said == ("yes, against the check. For your board:\n"
                                  "2026-12-24 04:00, #7 went in all the same. The check said: the edition isn't out yet. The reason: the page can't be built without it\n")
    assert run(capsys, ["7", "--anyway", "why"], (True, "no code in it"))[1] == "yes: no code in it\n"
    assert run(capsys, ["7", "--anyway", "why"], broken=True)[0] == 0


@pytest.mark.parametrize("words", [[], ["x"], ["0"], ["-7"], ["7", "8"], ["7", "--anyway"], ["7", "--anyway", " "], ["--anyway", "a", "7", "b"]])
def test_other_words_are_refused_before_anything_is_read(capsys, words):
    assert may_go_in.main(words, at("04:00"), lambda *_: pytest.fail("it looked")) == 2
