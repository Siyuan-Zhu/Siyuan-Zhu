"""The owner's lines for the move to Google Cloud: deploy/cloud-clock/move.sh, run whole against a stand-in for gcloud, curl, date and sleep."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "cloud-clock" / "move.sh"
READY = "[rehearsal] ready: 5 files of the last edition put back, 900 documents in a store of its own\t"
REHEARSED = "[cloud_night] rehearsed on stored posts. NOT covered: a live read of Instagram from the cloud\t"
SWITCHES = "[cloud_night] the parts have their switches, nothing is started\t"

# Answers as gcloud prints them. The world is one file: what each start will do, and what has run. A start that has not ended yet shows an empty line with a tab.
GCLOUD = '''
import json, os, sys
path, said = os.environ["WORLD"], sys.argv[1:]
line, world = " ".join(said), json.load(open(path))
world["calls"].append(line)
def must(good):   # what the real gcloud would refuse, or answer with something else
    if not good:
        world["wrong"] = line
        leave(9)
def leave(code=0):
    json.dump(world, open(path, "w"))
    sys.exit(code)
def after(word):
    return said[said.index(word) + 1]
if world.get("silent"):
    leave(1)
must("--project git-readme-features" in line and "--quiet" in line and sys.stdin.read() == "")
must("--region us-east1" in line if said[0] == "run" else "--location us-east1" in line if said[0] == "scheduler" else True)
kept = 1 if "--freshness" not in said else {"h": 1 / 24, "d": 1}[after("--freshness")[-1]] * int(after("--freshness")[:-1])
if "jobs execute " in line:
    job = after("execute").removeprefix("zeitgeist-")
    kind = after("--args") if "--args" in said else job
    plan = world["plan"].get(kind, [])
    if not plan or plan[0] == "refused":
        plan[:1] = []
        leave(1)
    run = dict(plan.pop(0), kind=kind, job=job, name="zeitgeist-" + job + "-" + str(len(world["runs"])))
    world["runs"].append(run)
    for following in run.get("starts", []):
        world["runs"].append(dict(world["plan"][following].pop(0), kind=following, job=following, name="zeitgeist-" + following + "-" + str(len(world["runs"]))))
    if run.get("answer lost"):
        leave(1)
    print(run["name"] if after("--format") == "value(name)" else "something else")
elif "executions describe" in line:
    run = next(each for each in world["runs"] if each["name"] == after("describe"))
    run["polls"] = run.get("polls", 0) + 1
    if run["polls"] == run.get("blip") or run.get("no answer"):
        leave(1)
    print("\\t" if run["polls"] <= run.get("slow", 1) else "2030-01-02T15:00:00Z\\t" + ("1" if run.get("ok", True) else ""))
elif "executions list" in line and world.get("silent list") == after("--job"):
    leave(1)
elif "executions list" in line:
    found = [run for run in reversed(world["runs"]) if "zeitgeist-" + run["job"] == after("--job")][:int(after("--limit"))]
    ended = lambda run: "\\t" + ("2030-01-02T15:00:00Z" if run.get("polls", 0) >= run.get("slow", 1) else "")
    print("\\n".join(run["name"] + (ended(run) if "completionTime" in after("--format") else "") for run in found))
elif "logging read" in line and "[rehearsal] ready" in line:
    must("--order" not in said)
    print("\\n".join(run["name"] for run in reversed(world["runs"]) if any("[rehearsal] ready" in each for each in run["log"]) and run.get("days ago", 0) < kept))
elif "logging read" in line:
    run = next((each for each in world["runs"] if 'labels."run.googleapis.com/execution_name"="' + each["name"] + '"' in said[2]), None)
    must(run is not None and "--order" not in said)
    if run.get("days ago", 0) >= kept:
        leave()
    run["read"] = run.get("read", 0) + 1
    print("\\n".join(reversed(run["log"])) if run["read"] > run.get("late", 0) else "")
elif "scheduler jobs list" in line:
    print("\\n".join(name + "\\t" + state for name, state in world["timers"].items()))
elif "scheduler jobs" in line:
    if after(said[2]) == world.get("stuck timer") or world["timers"][said[3]] == {"pause": "PAUSED", "resume": "ENABLED"}[said[2]]:
        leave(1)   # Google's own words: only an enabled job can be paused, and only a paused one resumed
    world["timers"][said[3]] = {"pause": "PAUSED", "resume": "ENABLED"}[said[2]]
else:
    leave(9)
leave()
'''
CURL = '''
import json, os, sys
world = json.load(open(os.environ["WORLD"]))
if sys.argv[-1].endswith("/main/config/music_by_itself.txt"):
    print(world["music"])
elif sys.argv[-1].endswith("/main/data/page_choice/2030-01-02.json"):
    chosen = world["chosen after"] <= sum(run["kind"] == "rehearse" for run in world["runs"])
    sys.exit(0 if chosen else 22)
elif sys.argv[-1].endswith("/main/assets/pulse_manifest.json"):
    print(json.dumps({"date": world["edition"], "files": ["x" * 90] * 9000}, indent=2))   # more than a pipe holds
'''
DATE = '''
import json, os, sys
world = json.load(open(os.environ["WORLD"]))
late = world.get("late after") and sum(run["kind"] == "rehearse" for run in world["runs"]) >= world["late after"]
print((19 if late else world["hour"]) if sys.argv[1] == "+%-H" else "2030-01-02")
'''


def status(word="ready", nights=3):
    return "\tmode=read_only;month_spare_nights=" + str(nights) + ";paid_calls=0;status=" + word


def check(nights=3, **more):
    return {"log": ["[cloud_night] run 1 of x\t", status(nights=nights)], **more}


KEPT = "edition_pictures=kept\t"


def night(*, pictures=KEPT, **more):
    return {"log": [READY, *([pictures] if pictures else []), "[cloud_night] Commit and Push: success\t", REHEARSED], **more}


def ran(job="engine", **more):
    return {"job": job, "kind": "rehearse" if job == "engine" else job, "name": "zeitgeist-" + job + "-old", "slow": 0, **night(), **more}


def part(name, *starts, how="success", **more):
    return {"log": ["[cloud_parts] Do the " + name + ": " + how + "\t"], "starts": list(starts), "ok": how == "success", **more}


THE_PAGE = {"night": [{"log": [SWITCHES]}], "music": [{"log": ["[cloud_parts] Choose the night's music: success\t"], "starts": ["page", "link"]}],
            "page": [part("page", slow=30)], "link": [part("link", slow=33)]}


@pytest.fixture
def move(tmp_path):
    def go(word, plan=None, runs=(), windows=1, **world):
        tools = tmp_path / "tools"
        tools.mkdir(exist_ok=True)
        for name, text in {"gcloud": GCLOUD, "curl": CURL, "date": DATE, "sleep": ""}.items():
            (tools / name).write_text("#!" + sys.executable + "\n" + text)
            (tools / name).chmod(0o755)
        kept = tmp_path / "world.json"
        kept.write_text(json.dumps({"plan": plan or {}, "runs": list(runs), "calls": [], "hour": 10, "edition": "2030-01-02", "chosen after": 99, "music": "on",
                                    "timers": {"zeitgeist-clock-first": "ENABLED", "zeitgeist-clock-second": "ENABLED", "zeitgeist-engine-night": "PAUSED"}} | world))
        def window():
            return subprocess.run(["bash", SCRIPT, *([word] if word else [])], input="what the owner types ahead", capture_output=True, text=True, timeout=100,
                                  env=os.environ | {"PATH": str(tools) + os.pathsep + os.environ["PATH"], "WORLD": str(kept), "HOME": str(tmp_path)})
        if windows > 1:
            with ThreadPoolExecutor() as pool:
                return [(done.returncode, done.stdout) for done in pool.map(lambda _: window(), range(windows))], json.loads(kept.read_text())
        done = window()
        assert "Traceback" not in done.stderr, done.stderr   # the stand-in's own fault
        after = json.loads(kept.read_text())
        assert "wrong" not in after, after["wrong"]
        return done.returncode, [run["kind"] for run in after["runs"][len(runs):]], done.stdout, after
    return go


def test_a_check_goes_before_each_of_two_rehearsals_and_then_it_is_over(move):
    code, started, said, _ = move("prove", {"check": [check()] * 3, "rehearse": [night()] * 3})
    assert (code, started) == (0, ["check", "rehearse"] * 2)
    assert "FINISHED: 2 good rehearsals. You are done for now." in said and "for us: edition_pictures=kept" in said and "Song, page and link are still to come" in said


@pytest.mark.parametrize("bad", [check(nights=0), check(nights="0.0"), check(ok=False), {"log": [status("blocked")], "ok": False}, {"log": ["\tmode=read_only;status=ready"]},
                                 {"log": ["[engine] stopped at the token: ValueError\t"], "ok": False}, {"log": []}, check(late=99)])
@pytest.mark.parametrize("before", [0, 1])
def test_a_check_that_is_not_good_starts_no_rehearsal(move, bad, before):
    code, started, said, _ = move("prove", {"check": [check()] * before + [bad], "rehearse": [night()] * 2})
    assert (code, started) == (1, ["check", "rehearse"] * before + ["check"]) and "STOPPED" in said and "FINISHED" not in said


@pytest.mark.parametrize("bad", [night(ok=False), night(late=99), night(pictures="edition_pictures=not_kept\t"), night(pictures=None), {"log": [READY, "[cloud_night] the rehearsal made no edition\t"], "ok": False},
                                 {"log": ["[cloud_night] off: ZEITGEIST_WRITER_ENABLED is not true\t"]}, {"log": ["[rehearsal] not prepared: the month has no room for it\t"], "ok": False}])
def test_a_rehearsal_that_is_not_good_is_the_last_one(move, bad):
    code, started, said, _ = move("prove", {"check": [check()] * 2, "rehearse": [bad, night()]})
    assert (code, started) == (1, ["check", "rehearse"]) and "This rehearsal did not end well" in said and "Please don't paste it again" in said


def test_started_again_it_goes_on_where_it_stopped_and_never_past_three(move):
    plan = {"check": [check()] * 3, "rehearse": [night()] * 3}
    assert move("prove", plan, [ran()])[:2] == (0, ["check", "rehearse"])
    assert move("prove", plan, [ran(name="a"), ran(name="b")])[:2] == (0, [])
    code, started, said, _ = move("prove", plan, [ran(ok=False)])
    assert (code, started) == (1, []) and "The last rehearsal did not end well" in said
    assert move("again", plan, [ran(ok=False)])[:2] == (0, ["check", "rehearse"] * 2)
    code, started, said, _ = move("again", plan, [ran(name="a", ok=False), ran(name="b", ok=False), ran(name="c", ok=False)])
    assert (code, started) == (1, []) and "3 rehearsals have run and 0 were good" in said


def test_a_refused_start_of_the_check_is_tried_once_more_and_a_lost_answer_of_a_rehearsal_never(move):
    assert move("prove", {"check": ["refused", check(), check()], "rehearse": [night()] * 2})[:2] == (0, ["check", "rehearse"] * 2)
    assert move("prove", {"check": ["refused", "refused", check()], "rehearse": [night()]})[:2] == (1, [])
    code, started, said, _ = move("prove", {"check": [check()] * 2, "rehearse": [night(**{"answer lost": True}), night()]})
    assert (code, started) == (1, ["check", "rehearse"]) and "did not say whether the rehearsal started" in said and "Please don't paste it again" in said


def test_a_slow_job_a_lost_answer_and_a_late_log_change_nothing(move):
    code, started, _, _ = move("prove", {"check": [check(slow=5, late=3), check()], "rehearse": [night(slow=20, blip=4, late=5), night()]})
    assert (code, started) == (0, ["check", "rehearse"] * 2)


@pytest.mark.parametrize("world, said", [({"edition": "2030-01-01"}, "is not out yet"), ({"hour": 3}, "between 5 AM and 6 PM"), ({"hour": 18}, "between 5 AM and 6 PM"), ({"silent": True}, "did not answer")])
def test_nothing_starts_at_the_wrong_hour_before_the_edition_or_without_an_answer(move, world, said):
    code, started, told, _ = move("prove", {"check": [check()], "rehearse": [night()]}, **world)
    assert (code, started) == (1, []) and said in told


@pytest.mark.parametrize("rehearsed", [0, 1, 2])
def test_song_page_and_link_run_once_as_soon_as_the_page_is_chosen(move, rehearsed):
    code, started, said, after = move("prove", {"check": [check()] * 2, "rehearse": [night()] * 2} | json.loads(json.dumps(THE_PAGE)), **{"chosen after": rehearsed})
    assert code == 0 and started == ["check", "rehearse"] * rehearsed + ["night", "music", "page", "link"] + ["check", "rehearse"] * (2 - rehearsed)
    assert "The page's job ended without a fault." in said and "The link's job ended without a fault." in said and "still to come" not in said
    assert not after["plan"]["night"] and not after["plan"]["music"]


def test_a_page_that_ends_badly_is_told_and_does_not_hold_up_the_rehearsals(move):
    plan = {"check": [check()] * 2, "rehearse": [night()] * 2} | json.loads(json.dumps(THE_PAGE)) | {"page": [part("page", how="failure")]}
    code, started, said, _ = move("prove", plan, **{"chosen after": 0})
    assert code == 0 and started.count("rehearse") == 2 and "The page did not end well." in said and "The link's job ended without a fault." in said


@pytest.mark.parametrize("bad", [{"log": ["[engine] stopped at the token: ValueError\t"], "ok": False}, {"log": ["[cloud_night] the parts were not handed their night: HTTPError 403\t"]},
                                 {"log": [SWITCHES], "ok": False}])
def test_without_the_days_switches_no_song_is_started(move, bad):
    code, started, said, after = move("prove", {"check": [check()] * 2, "rehearse": [night()] * 2} | json.loads(json.dumps(THE_PAGE)) | {"night": [bad]}, **{"chosen after": 0})
    assert "music" not in started and started.count("rehearse") == 2 and "did not end well" in said
    assert not any("--freshness" in call and "--order" in call for call in after["calls"])   # gcloud leaves the first out when both are there


def test_the_song_is_not_started_when_nobody_can_say_whether_it_was(move):
    plan = {"check": [check()] * 2, "rehearse": [night()] * 2} | json.loads(json.dumps(THE_PAGE))
    assert move("prove", plan, **{"chosen after": 0, "silent list": "zeitgeist-music"})[:2] == (0, ["check", "rehearse"] * 2)
    assert "night" not in move("prove", plan, [ran("music")], **{"chosen after": 0})[1]


def test_a_window_that_was_closed_leaves_a_rehearsal_that_the_next_one_waits_for(move):
    plan = {"check": [check()] * 3, "rehearse": [night()] * 3}
    code, started, said, _ = move("prove", plan, [ran(slow=6)])   # it runs, and has not even said that it is ready
    assert (code, started) == (0, ["check", "rehearse"]) and "is still at work" in said
    code, started, said, _ = move("again", plan, [ran(slow=6, late=2)])
    assert (code, started) == (0, ["check", "rehearse"])


def test_a_rehearsal_that_another_window_starts_during_the_check_is_counted(move):
    other = dict(night(), slow=3)
    code, started, _, _ = move("prove", {"check": [check(starts=["rehearse"]), check()], "rehearse": [other, night(), night()]})
    assert code == 0 and started.count("rehearse") == 2
    code, started, _, _ = move("prove", {"check": [check(starts=["rehearse", "rehearse"]), check()], "rehearse": [night(), night(), night()]})
    assert (code, started) == (0, ["check", "rehearse", "rehearse"])   # those two were enough


def test_of_two_windows_only_one_works_and_the_way_back_never_waits(move, tmp_path):
    plan = {"check": [check(slow=3)] * 4, "rehearse": [night(slow=3)] * 4} | json.loads(json.dumps(THE_PAGE | {"night": THE_PAGE["night"] * 2, "music": THE_PAGE["music"] * 2}))
    ends, after = move("prove", plan, windows=2, **{"chosen after": 0})
    assert sorted(code for code, _ in ends) == [0, 1] and sum("already running in another window" in said for _, said in ends) == 1
    kinds = [run["kind"] for run in after["runs"]]
    assert kinds.count("rehearse") == 2 and kinds.count("music") == 1
    with open(tmp_path / ".zeitgeist-move", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert move("prove", plan)[:2] == (1, []) and move("switch", runs=[ran(name="a"), ran(name="b")])[0] == 1
        assert move("back", timers={"zeitgeist-clock-first": "PAUSED", "zeitgeist-clock-second": "ENABLED", "zeitgeist-engine-night": "ENABLED"})[0] == 0


def test_a_song_that_somebody_starts_meanwhile_is_not_started_again(move):
    plan = {"check": [check()] * 2, "rehearse": [night()] * 2, "night": [{"log": [SWITCHES], "starts": ["music"]}], "music": THE_PAGE["music"] * 2, "page": THE_PAGE["page"], "link": THE_PAGE["link"]}
    code, started, _, _ = move("prove", json.loads(json.dumps(plan)), **{"chosen after": 0})
    assert code == 0 and started.count("music") == 1


def test_a_rehearsal_that_google_refuses_ends_it_and_is_not_counted(move):
    refused = {"log": ["[rehearsal] not prepared: another rehearsal is still at work\t"], "ok": False}
    code, started, said, after = move("prove", {"check": [check()] * 2, "rehearse": [refused, night()]})
    assert (code, started) == (1, ["check", "rehearse"]) and "still at work" in said
    assert move("prove", {"check": [check()] * 2, "rehearse": [night()] * 2}, after["runs"])[:2] == (0, ["check", "rehearse"] * 2)


def test_no_answer_is_not_a_bad_end(move):
    code, started, said, _ = move("prove", {"check": [check()], "rehearse": [night()]}, [ran(name="a", **{"no answer": True}), ran(name="b")])
    assert (code, started) == (1, []) and "does not say how a ended" in said


def test_old_rehearsals_stay_counted_and_an_unread_one_never_switches(move):
    old = [ran(name="a", **{"days ago": 12}), ran(name="b", **{"days ago": 11})]
    assert move("prove", {"check": [check()], "rehearse": [night()]}, old)[:2] == (0, [])
    assert move("switch", runs=old)[0] == 0
    assert move("switch", runs=[ran(name="a"), ran(name="b"), ran(name="c", ok=False)])[0] == 1


def test_no_rehearsal_starts_after_six(move):
    code, started, said, _ = move("prove", {"check": [check()] * 2, "rehearse": [night()] * 2}, **{"late after": 1})
    assert (code, started) == (1, ["check", "rehearse"]) and "past 6 PM" in said


def test_with_the_music_off_the_song_waits_and_the_line_says_so(move):
    plan = {"check": [check()] * 2, "rehearse": [night()] * 2} | json.loads(json.dumps(THE_PAGE))
    code, started, said, _ = move("prove", plan, **{"chosen after": 0, "music": "off"})
    assert (code, started) == (0, ["check", "rehearse"] * 2) and "still to come" in said
    plan["page"] = [{"log": ["[cloud_parts] page: off\t"]}]
    assert "switched off. Nothing was made." in move("prove", plan, **{"chosen after": 0})[2]


def test_the_switch_needs_two_good_rehearsals_and_a_quiet_hour(move):
    two = [ran(name="a"), ran(name="b")]
    code, _, said, after = move("switch", runs=two)
    assert code == 0 and "DONE" in said and "PAUSED at zeitgeist-clock-first is right" in said and after["timers"] == {"zeitgeist-clock-first": "PAUSED", "zeitgeist-clock-second": "ENABLED", "zeitgeist-engine-night": "ENABLED"}
    for runs, world in (([ran()], {}), ([ran(name="a"), ran(name="b", ok=False)], {}), (two, {"hour": 2}), (two, {"hour": 4}), (two, {"silent": True})):
        code, _, said, after = move("switch", runs=runs, **world)
        assert code == 1 and "Nothing was" in said and after["timers"]["zeitgeist-clock-first"] == "ENABLED" and after["timers"]["zeitgeist-engine-night"] == "PAUSED"


def test_the_way_back_and_a_timer_that_does_not_move(move):
    code, _, _, after = move("back", timers={"zeitgeist-clock-first": "PAUSED", "zeitgeist-clock-second": "ENABLED", "zeitgeist-engine-night": "ENABLED"})
    assert code == 0 and after["timers"] == {"zeitgeist-clock-first": "ENABLED", "zeitgeist-clock-second": "ENABLED", "zeitgeist-engine-night": "PAUSED"}
    code, _, said, after = move("switch", runs=[ran(name="a"), ran(name="b")], **{"stuck timer": "zeitgeist-engine-night"})
    assert code == 1 and "is paused, but" in said and after["timers"]["zeitgeist-clock-second"] == "ENABLED"
    for word in ("switch", "back"):   # after such a stop the same line, or the way back, goes through
        code, _, _, after = move(word, runs=[ran(name="a"), ran(name="b")], timers=after["timers"] | {"zeitgeist-clock-first": "PAUSED", "zeitgeist-engine-night": "PAUSED"})
        assert code == 0 and after["timers"]["zeitgeist-engine-night"] == ("ENABLED" if word == "switch" else "PAUSED")
        assert sum(" jobs pause " in call for call in after["calls"]) == 0   # one that is paused isn't asked again: Google refuses that


def test_every_stop_says_what_to_do_next_and_outside_cloud_shell_nothing_begins(tmp_path):
    text = SCRIPT.read_text("utf-8")
    stops = [line for line in text.splitlines() if 'stop "' in line]
    assert len(stops) > 20 and all(re.search(r'stop "[^"]*[^"]*" "', line) for line in stops)
    tools = tmp_path / "no-gcloud"
    tools.mkdir()
    done = subprocess.run(["/bin/bash", SCRIPT, "prove"], capture_output=True, text=True, timeout=20, env={"PATH": str(tools), "HOME": str(tmp_path)})
    assert done.returncode == 1 and "This is not Google Cloud Shell. Nothing was started." in done.stdout and not done.stderr


def test_half_a_download_and_an_unknown_word_do_nothing(move, tmp_path):
    for word in ("", "everything"):
        code, started, said, after = move(word, {"check": [check()]})
        assert (code, started, after["calls"]) == (1, [], []) and "The line is not whole" in said
    text = SCRIPT.read_text("utf-8")
    assert text.rstrip().splitlines()[-1].startswith('main "') and text.count("\nmain ") == 1
