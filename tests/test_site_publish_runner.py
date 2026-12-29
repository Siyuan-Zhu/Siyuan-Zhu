"""The GitHub side of the night's publish: the kept nights in a bucket, the switches, what is printed, and the workflow file.
Fakes only: no bucket, no host, no store, no network."""
import datetime
import io
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from scripts import site_publish
from src.site_publish import composition, look, nightly, runner
from src.site_publish.shared_lock import Held
from src.sound import by_itself, compose, listen_page, withdrawn
from src.sound.scene import SCENES
from src.zeitgeist.soundtrack import LICENCES

ROOT = Path(__file__).resolve().parents[1]
HIDDEN = "0123456789abcdef0123456789abcdef"


class FakeBucket:
    """A dict of path -> bytes standing in for the private bucket."""

    def __init__(self):
        self.objects, self.pushes, self.pulls = {}, 0, 0

    def pull(self, kept: Path):
        self.pulls += 1
        for name, data in self.objects.items():
            (kept / name).parent.mkdir(parents=True, exist_ok=True)
            (kept / name).write_bytes(data)

    def push(self, kept: Path):
        self.pushes += 1
        self.objects = {p.relative_to(kept).as_posix(): p.read_bytes() for p in kept.rglob("*")
                        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(kept).parts)}


def test_kept_nights_round_trip_through_the_bucket_and_work_files_stay_out(tmp_path):
    bucket, kept = FakeBucket(), tmp_path / "kept"
    nightly.keep(kept, "2026-12-19", _site(tmp_path / "s"))
    (kept / ".2026-12-20").mkdir()
    (kept / ".2026-12-20" / "half.json").write_text("{}")
    (kept / ".lock").write_text("")
    bucket.push(kept)
    assert "2026-12-19/SEAL" in bucket.objects and not any(n.startswith(".") for n in bucket.objects)
    again = tmp_path / "again"
    bucket.pull(again)
    assert nightly.sealed(again / "2026-12-19") == again / "2026-12-19" / "site"


def test_a_push_brings_the_sites_then_what_points_at_them_and_deletes_last():
    calls = []
    runner.Bucket("gs://b/kept", run=lambda words: calls.append(words) or 0).push(Path("/k"))
    assert all(words[:3] == ["gcloud", "storage", "rsync"] and "--recursive" in words and words[-2:] == ["/k", "gs://b/kept"] for words in calls)
    left_out = [re.compile(next(word for word in words if word.startswith("--exclude="))[10:]) for words in calls]
    assert not [each for each in left_out if re.match(r"\^.*\^", each.pattern)]   # gcloud would cut off the part up to the second caret
    paths = [".2026-12-20/half.json", "LOG.jsonl", "2026-12-19/SEAL", "quiet/2026-12-19/SEAL", "2026-12-19/site/.htaccess", "2026-12-19/site/index.html"]
    assert [[path for path in paths if not each.match(path)] for each in left_out] == [paths[4:], paths[1:], paths[1:]]
    assert ["--delete-unmatched-destination-objects" in words for words in calls] == [False, False, True]


def test_the_kept_nights_lie_in_a_folder_because_the_account_may_not_ask_for_the_bucket_itself(tmp_path):
    for where, folder in (("gs://b", "gs://b/kept"), ("gs://b/", "gs://b/kept"), ("gs://b/other", "gs://b/other")):
        calls, asked = [], []
        bucket = runner.Bucket(where, run=lambda words: calls.append(words) or 0, ask=lambda address: asked.append(address) or b'{"items": [{"name": "a file"}]}')
        bucket.pull(tmp_path), bucket.push(tmp_path)
        assert [words[-2:] for words in calls] == [[folder, str(tmp_path)], *[[str(tmp_path), folder]] * 3]
        assert len(asked) == 1 and f"/b/b/o?prefix={folder.removeprefix('gs://b/')}/&" in asked[0]


def test_an_empty_bucket_is_pulled_as_no_nights_and_a_refusal_never_is(tmp_path):
    runner.Bucket("gs://b", run=lambda words: pytest.fail("gcloud refuses to copy an empty folder"), ask=lambda address: b'{"kind": "storage#objects"}').pull(tmp_path / "kept")
    assert (tmp_path / "kept").is_dir()
    copied = []
    runner.Bucket("gs://b", run=lambda words: copied.append(words) or 0, ask=lambda address: b'{"nextPageToken": "x"}').pull(tmp_path / "kept")
    assert len(copied) == 1   # an empty page with a next one is not an empty folder

    def answers(fault):
        def ask(address):
            raise fault
        return runner.Bucket("gs://b", run=lambda words: 0, ask=ask)
    with pytest.raises(nightly.Red, match="Google answers 403"):
        answers(runner.urllib.error.HTTPError("https://x", 403, "the account's name", None, None)).pull(tmp_path / "kept")
    with pytest.raises(nightly.Red, match="no answer from Google"):
        answers(TimeoutError()).pull(tmp_path / "kept")


def test_no_access_token_is_red_and_the_tools_words_stay_out(monkeypatch, tmp_path):
    for code, said in ((1, ""), (0, " \n")):
        monkeypatch.setattr(runner, "run", lambda *words, **more: runner.subprocess.CompletedProcess(words, code, said, "the account's name"))
        with pytest.raises(nightly.Red, match=r"^Google gives this run no access token\Z"):
            runner.Bucket("gs://b").pull(tmp_path)


def _site(root: Path) -> Path:
    for path, text in {"index.html": "front", "2026-12-19/index.html": "night", "a/x.0123456789.css": "css"}.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return root


def test_a_helper_in_google_cloud_knows_that_it_runs_there_and_sees_no_key(monkeypatch):
    monkeypatch.setenv("CLOUD_RUN_JOB", "zeitgeist-page")
    monkeypatch.setenv("HOSTINGER_API_TOKEN", "a-key")
    asked = "import os; from src.cloud_identity import in_cloud_job; print(in_cloud_job(os.environ), 'HOSTINGER_API_TOKEN' in os.environ)"
    assert runner.run(sys.executable, "-c", asked, cwd=ROOT).stdout.split() == ["True", "False"]
    monkeypatch.delenv("CLOUD_RUN_JOB")   # as on GitHub, where the key file of the sign-in counts
    assert runner.run(sys.executable, "-c", asked, cwd=ROOT).stdout.split() == ["False", "False"]


def test_switches_read_only_the_word_on(monkeypatch):
    for value, want in (("on", True), ("ON ", True), ("off", False), ("", False), ("1", False)):
        monkeypatch.setenv("SITE_FRONT", value)
        assert runner.switch("SITE_FRONT") is want
    monkeypatch.delenv("SITE_FRONT")
    assert runner.switch("SITE_FRONT") is False


def test_the_whole_job_off_prints_off_and_touches_nothing(monkeypatch, capsys):
    monkeypatch.delenv("SITE_PUBLISH", raising=False)
    monkeypatch.setattr(site_publish, "make_world", lambda: pytest.fail("no world when off"))
    assert site_publish.main([]) == 0
    assert capsys.readouterr().out.strip() == "site publish: off"


class Recorder:
    """Stands in for nightly.night and nightly.rollback: records how it was called and returns a row."""

    def __init__(self, row):
        self.row, self.calls = row, []

    def night(self, world, kept, day, alerts, *, upload=True, last_try=None):
        self.calls.append(("night", day, upload, last_try, nightly.ON_WRITE is not None))
        return dict(self.row, day=day)

    def rollback(self, world, kept, alerts, day=None, *, force=False):
        self.calls.append(("rollback", day) if not force else ("rollback", day, "force"))
        return dict(self.row, day=day or "2026-12-18")


class FakeLock:
    """Stands in for the lock: says what the bucket had seen when it was taken and when it was given back."""

    def __init__(self, bucket, held=False):
        self.bucket, self.held, self.said = bucket, held, []

    def take(self):
        if self.held:
            raise Held("another run holds the lock")
        self.said.append(("take", self.bucket.pulls, self.bucket.pushes))

    def release(self):
        if not self.held:
            self.said.append(("release", self.bucket.pulls, self.bucket.pushes))


@pytest.fixture
def wired(monkeypatch, tmp_path):
    monkeypatch.setenv("SITE_PUBLISH", "on")
    monkeypatch.setenv("SITE_HIDDEN_PATH", HIDDEN)
    bucket = FakeBucket()
    monkeypatch.setattr(site_publish, "make_world", lambda: object())
    monkeypatch.setattr(site_publish, "make_bucket", lambda: bucket)
    bucket.lock = FakeLock(bucket)
    monkeypatch.setattr(site_publish, "make_lock", lambda: bucket.lock)
    monkeypatch.setattr(site_publish, "WORK", tmp_path / "work")
    monkeypatch.setattr(site_publish, "save_alert", lambda day, text: None)
    saved = []
    monkeypatch.setattr(site_publish, "save_night", lambda day, row: saved.append((day, row)))
    bucket.saved = saved
    return bucket


def test_a_rehearsal_never_touches_the_bucket_and_never_uploads(wired, monkeypatch):
    rec = Recorder({"result": "walked", "steps": []})
    monkeypatch.setattr(site_publish, "nightly_night", rec.night)
    monkeypatch.setattr(site_publish, "newest_edition", lambda: "2026-12-19")
    monkeypatch.setenv("SITE_PUBLISH", "off")   # a rehearsal is how the job is proven before it is switched on
    assert site_publish.main(["--rehearse"]) == 0
    assert rec.calls[0][:3] == ("night", "2026-12-19", False) and wired.pulls == wired.pushes == 0
    assert wired.saved == []   # a rehearsal leaves no record of a night


def test_a_night_pulls_the_bucket_writes_through_and_pushes_at_the_end(wired, monkeypatch):
    rec = Recorder({"result": "green", "steps": []})
    monkeypatch.setattr(site_publish, "nightly_night", rec.night)
    assert site_publish.main([]) == 0
    _, _, upload, last_try, hooked = rec.calls[0]
    assert upload and hooked and wired.pulls == 1 and wired.pushes >= 1
    assert last_try is None   # the core's own last try (07:13): a catch-up edition starts this again
    assert nightly.ON_WRITE is None                       # the hook is taken off again
    assert len(wired.saved) == 1 and wired.saved[0][1]["result"] == "green"


def test_red_exits_non_zero_so_the_run_fails_and_github_tells_the_owner(wired, monkeypatch):
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "red", "why": "x", "steps": []}).night)
    assert site_publish.main([]) == 1


def test_a_page_that_nobody_could_check_fails_the_run_and_says_that_it_is_probably_up(wired, monkeypatch, capsys):
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "unseen", "why": "It is probably up", "steps": []}).night)
    assert site_publish.main([]) == 1 and '::error::"It is probably up"' in capsys.readouterr().out


def test_a_night_that_is_up_with_an_older_piece_that_was_taken_down_fails_the_run(wired, monkeypatch, capsys):
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "green", "taken_down": ["2026-12-18"], "steps": []}).night)
    assert site_publish.main([]) == 1 and "::error::" in capsys.readouterr().out


def test_a_held_night_is_no_failure_unless_something_that_was_taken_down_is_still_up(wired, monkeypatch, capsys):
    row = {"result": "held", "why": "nobody chose this night's page", "steps": []}
    monkeypatch.setattr(site_publish, "nightly_night", Recorder(row).night)
    assert site_publish.main([]) == 0 and "nobody chose" in capsys.readouterr().out
    monkeypatch.setattr(site_publish, "nightly_night", Recorder(row | {"taken_down": ["2026-12-18"]}).night)
    assert site_publish.main([]) == 1


def test_the_hidden_path_is_never_printed_even_when_a_row_carries_it(wired, monkeypatch, capsys):
    row = {"result": "red", "why": f"the canary is not on the host: {HIDDEN}/index.html", "steps": [("x", HIDDEN)]}
    monkeypatch.setattr(site_publish, "nightly_night", Recorder(row).night)
    site_publish.main([])
    out = capsys.readouterr()
    assert HIDDEN not in out.out + out.err and "***" in out.out


def test_the_bucket_is_pushed_even_when_the_night_raises(wired, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("anything")
    monkeypatch.setattr(site_publish, "nightly_night", boom)
    assert site_publish.main([]) == 1
    assert wired.pushes == 1


def test_another_date_only_for_a_rollback(wired, monkeypatch, capsys):
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "green", "steps": []}).night)
    monkeypatch.setattr(site_publish, "today", lambda: "2026-12-20")
    assert site_publish.main(["2026-12-18"]) == 2 and site_publish.main(["--rehearse", "2026-12-18"]) == 2
    assert site_publish.main(["not-a-date"]) == 2


def test_rollback_goes_through_the_core_with_the_bucket(wired, monkeypatch):
    rec = Recorder({"result": "rolled_back", "steps": []})
    monkeypatch.setattr(site_publish, "nightly_rollback", rec.rollback)
    assert site_publish.main(["--rollback", "2026-12-18"]) == 0
    assert rec.calls == [("rollback", "2026-12-18")] and wired.pulls == 1 and wired.pushes >= 1


@pytest.mark.parametrize("words", [[], ["--again", "2026-12-20"], ["--rollback"], ["--rollback", "--force"], ["--first-copy"], ["--after-stop"]])
def test_the_lock_is_there_from_before_the_first_read_to_after_the_last_write(wired, monkeypatch, words):
    for name in ("nightly_night", "nightly_rollback", "nightly_recover", "nightly_first"):
        monkeypatch.setattr(site_publish, name, lambda *a, **k: {"result": "green", "steps": []})
    assert site_publish.main(words) == 0
    assert wired.lock.said[0] == ("take", 0, 0) and wired.lock.said[-1] == ("release", 1, wired.pushes) and wired.pushes and len(wired.lock.said) == 2


@pytest.mark.parametrize("words", [[], ["--rollback", "--force"], ["--after-stop"]])
def test_a_run_without_the_lock_reads_and_writes_nothing_and_leaves_the_nights_record_to_the_other(wired, monkeypatch, words):
    wired.lock.held = True
    for name in ("nightly_night", "nightly_rollback", "nightly_recover"):
        monkeypatch.setattr(site_publish, name, lambda *a, **k: pytest.fail("another run is at work"))
    assert site_publish.main(words) == 1
    assert (wired.pulls, wired.pushes, wired.saved, wired.lock.said) == (0, 0, [], [])


def test_the_lock_is_given_back_when_the_night_fails(wired, monkeypatch):
    def fail(*a, **k):
        raise RuntimeError
    monkeypatch.setattr(site_publish, "nightly_night", fail)
    assert site_publish.main([]) == 1 and [said[0] for said in wired.lock.said] == ["take", "release"]


def test_a_rehearsal_asks_for_no_lock(wired, monkeypatch):
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "walked", "steps": []}).night)
    assert site_publish.main(["--rehearse"]) == 0 and wired.lock.said == []


def test_each_step_of_a_run_has_the_same_name_for_the_lock_and_another_try_a_new_one(monkeypatch):
    monkeypatch.setenv("SITE_KEPT_BUCKET", "gs://b/kept")
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    names = []
    for attempt in ("1", "1", "2"):
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", attempt)
        names.append(site_publish.make_lock().holder)
    assert names[0] == names[1] != names[2]
    assert "/b/b/o/" in site_publish.make_lock().note and site_publish.make_lock().seconds > 60 * max(
        int(minutes) for minutes in re.findall(r"(?m)^    timeout-minutes: (\d+)", (ROOT / ".github/workflows/site_publish.yml").read_text("utf-8")))


def test_a_failed_pull_is_never_pushed_back(wired, monkeypatch):
    def fail(kept):
        wired.pulls += 1
        raise nightly.Red("the kept nights could not be read from the bucket")
    wired.pull = fail
    monkeypatch.setattr(site_publish, "nightly_night", lambda *a, **k: pytest.fail("no night without the kept nights"))
    assert site_publish.main([]) == 1 and wired.pushes == 0


def test_a_red_rehearsal_saves_no_alert(wired, monkeypatch):
    alerts = []
    monkeypatch.setattr(site_publish, "save_alert", lambda day, text: alerts.append(day))
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "red", "why": "x", "steps": []}).night)
    assert site_publish.main(["--rehearse"]) == 1 and alerts == [] and wired.saved == []


def test_a_bucket_that_is_not_set_still_leaves_an_alert(monkeypatch, tmp_path):
    monkeypatch.setenv("SITE_PUBLISH", "on")
    monkeypatch.delenv("SITE_KEPT_BUCKET", raising=False)
    monkeypatch.setattr(site_publish, "make_world", lambda: object())
    monkeypatch.setattr(site_publish, "WORK", tmp_path / "work")
    alerts = []
    monkeypatch.setattr(site_publish, "save_alert", lambda day, text: alerts.append(text))
    monkeypatch.setattr(site_publish, "save_night", lambda day, row: None)
    assert site_publish.main([]) == 1 and alerts and "SITE_KEPT_BUCKET" in alerts[0]


def test_a_rollback_never_replaces_the_nights_record_and_already_done_saves_nothing(wired, monkeypatch):
    monkeypatch.setattr(site_publish, "today", lambda: "2026-12-20")
    monkeypatch.setattr(site_publish, "nightly_rollback", Recorder({"result": "rolled_back", "steps": []}).rollback)
    site_publish.main(["--rollback", "2026-12-18"])
    assert wired.saved[-1][0].startswith("2026-12-18:rollback:")
    monkeypatch.setattr(site_publish, "nightly_night", Recorder({"result": "already_done", "steps": []}).night)
    count = len(wired.saved)
    site_publish.main([])
    assert len(wired.saved) == count


@pytest.mark.parametrize("action, said", [("tonight", {"upload": True, "by_hand": True}), ("", {"upload": True}), (None, {"upload": True})])
def test_the_night_knows_whether_a_person_started_it(wired, monkeypatch, action, said):
    given = []
    monkeypatch.delenv("WANT_ACTION", raising=False)
    if action is not None:
        monkeypatch.setenv("WANT_ACTION", action)
    monkeypatch.setattr(site_publish, "nightly_night", lambda *_, **more: given.append(more) or {"result": "held", "steps": []})
    assert site_publish.main(["--inputs"]) == 0 and given == [said]


def test_a_night_is_made_again_with_a_record_of_its_own(wired, monkeypatch):
    monkeypatch.setattr(site_publish, "today", lambda: "2026-12-21")
    asked = []
    monkeypatch.setattr(site_publish, "nightly_night", lambda world, kept, day, alerts, **more: asked.append((day, more)) or {"result": "green", "steps": []})
    assert site_publish.main(["--again", "2026-12-20"]) == 0 and site_publish.main([]) == 0
    assert asked == [("2026-12-20", {"upload": True, "again": True}), ("2026-12-21", {"upload": True})]
    assert [key.rpartition(":")[0] for key, _ in wired.saved] == ["2026-12-20:again", ""]
    assert site_publish.main(["--again"]) == site_publish.main(["--again", "2026-12-20", "2026-12-19"]) == 2


@pytest.mark.parametrize("env, words", [
    ({}, []),
    ({"WANT_ACTION": "tonight"}, []),
    ({"WANT_ACTION": "tonight", "WANT_DATE": "2026-12-20"}, ["--again", "2026-12-20"]),
    ({"WANT_ACTION": "rehearsal"}, ["--rehearse"]),
    ({"WANT_ACTION": "first copy"}, ["--first-copy"]),
    ({"WANT_ACTION": "rollback"}, ["--rollback"]),
    ({"WANT_ACTION": "rollback by force", "WANT_DATE": "2026-12-18"}, ["--rollback", "--force", "2026-12-18"]),
    ({"WANT_ACTION": "rollback", "WANT_DATE": "2026-12-19; rm -rf /"}, None),
    ({"WANT_ACTION": "rollback", "WANT_DATE": "19-12-2026"}, None),
    ({"WANT_ACTION": "force"}, None),
])
def test_the_workflow_inputs_become_the_scripts_own_words_or_nothing(env, words):
    assert site_publish.words_from_inputs(env) == words


def test_the_script_knows_every_action_that_the_workflow_offers():
    offered = re.search(r"options: \[(.*)\]", TEXT)[1].split(", ")
    assert set(offered) == set(site_publish.ACTIONS) - {""}


def test_the_first_copy_runs_while_the_job_is_off_and_saves_no_night(wired, monkeypatch):
    monkeypatch.setenv("SITE_PUBLISH", "off")
    monkeypatch.setattr(site_publish, "nightly_first", lambda world, kept: {"result": "green", "up": "2026-12-21", "steps": []})
    assert site_publish.main(["--first-copy"]) == 0 and wired.pulls == 1 and wired.pushes >= 1 and wired.saved == []


def test_after_a_stop_the_work_of_the_killed_run_is_still_there(wired, monkeypatch, tmp_path):
    canary = tmp_path / "work/kept/.2026-12-20/canary"
    canary.mkdir(parents=True)
    (tmp_path / "work/kept/2026-12-18").mkdir()
    def recover(world, kept, alerts, day):
        assert canary.is_dir() and not (kept / "2026-12-18").exists()
        return {"result": "nothing_to_recover", "steps": []}
    monkeypatch.setattr(site_publish, "nightly_recover", recover)
    assert site_publish.main(["--after-stop"]) == 0


def test_a_night_taken_over_from_a_killed_run_first_puts_the_last_page_back_when_its_upload_broke_off(wired, monkeypatch):
    monkeypatch.setenv("NIGHT_TAKEN", site_publish.today())
    night = Recorder({"result": "green", "steps": []})
    monkeypatch.setattr(site_publish, "nightly_night", night.night)
    monkeypatch.setattr(site_publish, "nightly_recover", lambda *a: {"result": "nothing_to_recover", "steps": []})
    assert site_publish.main([]) == 0 and len(night.calls) == 1 and len(wired.saved) == 1   # no upload was open: tonight's page as ever
    monkeypatch.setattr(site_publish, "nightly_recover", lambda *a: {"result": "red", "why": "the run was stopped during an upload", "steps": []})
    assert site_publish.main([]) == 1 and len(night.calls) == 1   # its page isn't sent a second time unseen
    assert ":recover:" in wired.saved[-1][0]   # beside the night's own record
    monkeypatch.setenv("NIGHT_TAKEN", "2026-01-01")
    assert site_publish.main([]) == 0 and len(night.calls) == 2   # a run of an earlier night that somebody repeats, like any other, asks nothing


@pytest.mark.parametrize("taken, holder, over", [
    ("2030-01-02", "github 20300102085701 1", True),
    ("", "github 20300102085701 1", False),             # nobody took the night
    ("2030-01-01", "github 20300102085701 1", False),   # a run of the night before, repeated today
    ("2030-01-02", "github 20300102045000 1", False),   # started at 23:50 the evening before: still at work
    ("2030-01-02", "github 20414141414 1", False)])     # a run on GitHub
def test_only_tonights_jobs_in_google_lose_their_lock_and_only_once_the_night_is_githubs(monkeypatch, taken, holder, over):
    monkeypatch.setenv("SITE_KEPT_BUCKET", "gs://b/kept")
    monkeypatch.setenv("NIGHT_TAKEN", taken)
    monkeypatch.setattr(site_publish, "today", lambda: "2030-01-02")
    assert site_publish.make_lock().over(holder) is over


def test_a_wrong_input_stops_with_two_and_runs_nothing(wired, monkeypatch):
    monkeypatch.setenv("WANT_DATE", "x")
    monkeypatch.setattr(site_publish, "nightly_night", lambda *a, **k: pytest.fail("nothing runs on a wrong input"))
    assert site_publish.main(["--inputs"]) == 2 and wired.pulls == 0
    for words in (["--inputs", "--rehearse"], ["--force"], ["--rehearse", "--rollback"], ["--rollback", "19-12-2026"], ["--nothing"]):
        assert site_publish.main(words) == 2


def test_no_input_reaches_a_shell_and_the_workflow_holds_no_shell_text():
    plain = re.sub(re.escape(chr(36)) + r"\{\{[^}]+\}\}", "", WHOLE)
    assert chr(36) not in plain
    assert block("Publish the night").rstrip().endswith("run: python scripts/site_publish.py --inputs")
    assert block("After a stop").rstrip().endswith("run: python scripts/site_publish.py --after-stop")


def test_a_composed_line_of_an_unknown_shape_is_not_printed():
    # make_first's lines: "composed: NAME PICK (REASON)" and "fallback: NAME drawing fell back to photograph, reason: CODE"
    for said in ("QUIET drawn: in the sky (fits the focus)", "PAGE drawn: left free", "QUIET drawn: inside", "QUIET drawn: under",
                 "QUIET space: edge (fits the focus)", "QUIET space: whole", "PAGE space: window (room above)", "PAGE space: light"):
        assert runner.COMPOSED.match(said), said
    for said in ("space: edge (fits the focus)", "QUIET space: edge (https://images.unsplash.com/photo-1)", "HIDDEN space: edge",
                 "QUIET drawn: ink", "x" * 200):
        assert not runner.COMPOSED.match(said), said
    assert runner.FALLBACK.match("QUIET drawing fell back to photograph, reason: no_room")
    assert not runner.FALLBACK.match("QUIET drawing fell back to photograph, reason: https://x.y/z")


def test_the_build_says_what_it_composed_and_any_fallback(tmp_path, monkeypatch):
    printed = ("composed: QUIET space: edge (fits the focus)\n"
               "fallback: QUIET drawing fell back to photograph, reason: no_room\n[make_first] ok\n")

    def fake_run(*words, cwd=None, env=None, timeout=900):
        words = [str(w) for w in words]
        if words[2:3] == ["build"]:
            out = Path(words[words.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "SEALS.json").write_text(json.dumps({"seals": {"QUIET": "seal"}}))
            return runner.subprocess.CompletedProcess(words, 0, printed, "")
        return runner.subprocess.CompletedProcess(words, 0, "", "")

    monkeypatch.setattr(runner, "run", fake_run)
    monkeypatch.setenv("SITE_HIDDEN_PATH", HIDDEN)
    monkeypatch.setenv("PRIVATE_WORDS", "a private word")
    world = runner.RunnerWorld()
    try:
        world.build("2026-12-19", tmp_path / "half.json", tmp_path / "out", [])
    finally:
        world.close()
    assert world.composed == "QUIET space: edge (fits the focus)"
    assert world.fallback == "QUIET drawing fell back to photograph, reason: no_room"


def chosen_build(monkeypatch, tmp_path, choice, answers, before=None, last=(None, None, None)):
    """One build with this text in the night's choice file and these answers of make_first build in turn (its exit, its words, its page), after a
    page with its words at before. last is the page that a visitor saw before: its night, its kind in the log and its choice file. The world and its calls."""
    (tmp_path / "data/page_choice").mkdir(parents=True)
    night, kind, chosen = last
    for day, text in (("2026-12-19", choice), (night, chosen)):
        if text is not None:
            (tmp_path / f"data/page_choice/{day}.json").write_text(text)
    calls = []

    def fake_run(*words, cwd=None, env=None, timeout=900):
        words = [str(w) for w in words]
        if words[2:3] != ["build"]:
            return runner.subprocess.CompletedProcess(words, 0, "", "")
        calls.append(words)
        code, printed, *page = answers.pop(0)
        if code == "slow":
            raise runner.subprocess.TimeoutExpired(words, timeout)
        out = Path(words[words.index("--out") + 1])
        assert not out.exists()
        out.mkdir(parents=True)
        (out / "SEALS.json").write_text(json.dumps({"seals": {"QUIET": "seal"}}))
        (out / "QUIET/2026-12-19").mkdir(parents=True)
        (out / "QUIET/2026-12-19/index.html").write_text(page[0] if page else "")
        return runner.subprocess.CompletedProcess(words, code, printed, "")

    monkeypatch.setattr(runner, "run", fake_run)
    monkeypatch.setattr(runner, "TREE", tmp_path)
    monkeypatch.setenv("SITE_HIDDEN_PATH", HIDDEN)
    monkeypatch.setenv("PRIVATE_WORDS", "a private word")
    world = runner.RunnerWorld()
    world.photograph, world.before, world.seen_before = tmp_path / "photograph.jpg", before, (night, kind)
    try:
        world.build("2026-12-19", tmp_path / "half.json", tmp_path / "out", [])
    finally:
        world.close()
    return world, [words[words.index("--hidden-path") + 2:] for words in calls]


LIGHT = "composed: QUIET space: light (the whole photograph)\n[make_first] ok\n"
RULE = "composed: QUIET drawn: under (no quiet place)\n[make_first] ok\n"


@pytest.mark.parametrize("seen", [{"focus": [.5, .5], "keep": [], "tones": [.1, .2, .3]}, {"moves": {"kind": "none"}}])
def test_a_chosen_page_is_built_with_what_was_seen_in_its_photograph(monkeypatch, tmp_path, seen):
    choice = {"pick": "space: light", **seen}
    world, calls = chosen_build(monkeypatch, tmp_path, json.dumps(choice), [(0, LIGHT)])
    assert calls == [["--compose", str(tmp_path / "photograph.jpg"), "--pick", "space: light", "--photo-facts", str(tmp_path / "data/page_choice/2026-12-19.json")]]
    assert world.choice == "taken" and world.composed.startswith("QUIET space: light")


def test_a_page_that_the_file_itself_holds_goes_to_the_builder_with_the_file(monkeypatch, tmp_path):
    world, calls = chosen_build(monkeypatch, tmp_path, '{"pick": "composed", "page": {}}', [(0, "composed: QUIET composed\nicon: QUIET color\n[make_first] ok\n")])
    assert calls == [["--compose", str(tmp_path / "photograph.jpg"), "--pick", "composed", "--photo-facts", str(tmp_path / "data/page_choice/2026-12-19.json")]]
    assert (world.choice, world.composed, world.icon) == ("taken", "QUIET composed", "color")


def test_without_a_choice_the_page_is_built_as_before(monkeypatch, tmp_path):
    world, calls = chosen_build(monkeypatch, tmp_path, None, [(0, RULE)])
    assert calls == [["--photograph", str(tmp_path / "photograph.jpg")]] and world.choice is None


@pytest.mark.parametrize("answer, said", [(("slow", ""), "not taken: too slow"), ((2, "refused: private words\n[make_first] refused=2 code=compose\n"), "not taken: compose"),
                                          ((3, "[make_first] failed=1 error=KeyError\n"), "not taken: KeyError"),
                                          ((1, "Traceback, private words"), "not taken: no reason given"), ((0, "NOT READY TO GO PUBLIC: x\n[make_first] ok\n"), "not taken: no reason given")])
def test_a_choice_that_cannot_be_taken_never_holds_the_page_back(monkeypatch, tmp_path, answer, said):
    world, calls = chosen_build(monkeypatch, tmp_path, '{"pick": "space: light"}', [answer, (0, RULE)])
    assert [words[0] for words in calls] == ["--compose", "--photograph"] and "--photo-facts" not in calls[0]
    assert world.choice == said and world.composed.startswith("QUIET drawn: under")


@pytest.mark.parametrize("said, why", [("refused: private words\n[make_first] refused=2 code=credit_left\n", "the build: exit 2, credit_left"),
                                       ("Traceback, private words", "the build: exit 2")])
def test_a_build_that_fails_says_only_the_builders_own_code(monkeypatch, tmp_path, said, why):
    with pytest.raises(runner.Red) as stop:
        chosen_build(monkeypatch, tmp_path, None, [(2, said)])
    assert str(stop.value) == why


def test_a_dropped_choice_stays_dropped_for_the_run(monkeypatch, tmp_path):
    world, _ = chosen_build(monkeypatch, tmp_path, '{"pick": "space: light"}', [(0, LIGHT)])
    assert world.drop_choice() and world.choice == "not taken: the walk" and world.chosen("2026-12-19") == [] and not world.drop_choice()


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"pick": 3}', '{"pick": "space: light --live"}', '{"pick": "space: light\\n"}'])
def test_a_choice_file_that_is_not_right_is_left_aside_and_said(monkeypatch, tmp_path, text):
    world, calls = chosen_build(monkeypatch, tmp_path, text, [(0, RULE)])
    assert [words[0] for words in calls] == ["--photograph"] and world.choice == "not taken: the file is not right"


def test_a_choice_file_that_never_ends_stops_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "TREE", tmp_path)
    (tmp_path / "data/page_choice").mkdir(parents=True)
    (tmp_path / "data/page_choice/2026-12-19.json").write_text("[" * 200_000)
    assert runner.RunnerWorld.choice_file("2026-12-19") == {}


def test_after_a_fault_of_the_piece_a_choice_may_be_tried_again(monkeypatch, tmp_path):
    world, _ = chosen_build(monkeypatch, tmp_path, '{"pick": "space: light"}', [(0, LIGHT)])
    assert world.drop_choice() and world.chosen("2026-12-19") == []
    world.keep_choice()
    assert "--pick" in world.chosen("2026-12-19") and world.choice is None and not world.drop_choice()


def test_every_choice_file_in_this_repository_can_be_taken():
    files = sorted((runner.TREE / "data/page_choice").glob("*.json"))
    assert files
    for path in files:
        given = runner.RunnerWorld.choice_file(path.stem)
        assert datetime.date.fromisoformat(path.stem) and set(given) <= {"pick", "music", "focus", "home", "keep", "heart", "tones", "dress", "moves", "icon", "page", "repeat"}, path.name
        assert given.get("repeat", True) is True, path.name
        if "pick" in given:
            assert runner.PAGE_NAME.match(given["pick"]), path.name
        assert ("page" in given) == (given.get("pick") == "composed"), path.name
        if "page" in given:
            composition.read(given["page"])
        compose.read_move(given.get("moves"))
        assert "icon" not in given or compose.read_icon(given["icon"]), path.name
        facts = compose.read_facts(path) if "focus" in given else None
        if given.get("pick") in {f"space: {scene}" for scene in SCENES}:
            assert facts and facts.heart is not None and compose.dress_beside(path), path.name


def test_the_log_can_name_every_layout_with_its_reason():
    for space, reason in compose.SPACE_REASONS.items():
        assert runner.COMPOSED.match(f"QUIET space: {space} ({reason})") and runner.PAGE_NAME.match(f"space: {space}"), space


REPEAT, OTHER = '<html data-drawing="under">', '<html data-place="under" data-side="apart">'


@pytest.mark.parametrize("before, answers, built, turn", [
    ("above, left", [(0, RULE, REPEAT)], ["--photograph"], None),                                                          # not alike: built once, as ever
    (None, [(0, RULE, REPEAT)], ["--photograph"], None),
    ("under, centre", [(0, RULE, REPEAT), (0, LIGHT, OTHER)], ["--photograph", "--compose"], "another arrangement than the last page"),
    ("under, centre", [(0, RULE, REPEAT), (0, LIGHT, REPEAT)], ["--photograph", "--compose"], "like the last page: no other fits"),
    ("under, centre", [(0, RULE, REPEAT), (2, "[make_first] refused=2 code=compose\n", REPEAT)], ["--photograph", "--compose"], "like the last page: compose"),
])
def test_only_a_page_like_the_last_one_makes_the_job_look_for_another(monkeypatch, tmp_path, before, answers, built, turn):
    world, calls = chosen_build(monkeypatch, tmp_path, None, answers, before)
    assert [words[0] for words in calls] == built and world.turn == turn and world.choice is None
    assert world.composed.startswith("QUIET space: light" if turn == "another arrangement than the last page" else "QUIET drawn: under")
    if len(calls) == 2:
        assert calls[1] == ["--compose", str(tmp_path / "photograph.jpg"), "--unlike", "under, centre"]


def test_a_choice_by_hand_stands_though_it_is_like_the_last_page(monkeypatch, tmp_path):
    world, calls = chosen_build(monkeypatch, tmp_path, '{"pick": "space: light"}', [(0, LIGHT, REPEAT)], "under, centre")
    assert len(calls) == 1 and world.choice == "taken" and world.turn is None


@pytest.mark.parametrize("last, taken", [
    ((None, None, None), True), (("2026-12-14", "a photograph whose light moves", None), True), (("2026-12-14", None, "["), True),
    (("2026-12-14", "a drawing", None), False), (("2026-12-14", None, '{"pick": "drawn: under"}'), False),   # an older row says no kind: its night's file does
    (("2026-12-14", "a photograph whose light moves", '{"pick": "drawn: under"}'), True),                    # the file was changed after its page went up
])
def test_a_choice_of_the_kind_that_was_seen_last_is_not_taken(monkeypatch, tmp_path, last, taken):
    world, calls = chosen_build(monkeypatch, tmp_path, '{"pick": "drawn: inside"}', [(0, RULE)], last=last)
    assert world.choice == ("taken" if taken else "not taken: like the page before, a drawing") and world.kind == "a drawing"
    assert [words[0] for words in calls] == ["--compose" if taken else "--photograph"]


@pytest.mark.parametrize("word, taken", [("true", True), ("false", False), ('"true"', False), ("1", False), ("null", False)])
def test_a_page_that_was_asked_for_by_name_goes_up_though_it_is_like_the_last_one(monkeypatch, tmp_path, word, taken):
    world, _ = chosen_build(monkeypatch, tmp_path, f'{{"pick": "drawn: inside", "repeat": {word}}}', [(0, RULE)], last=("2026-12-14", "a drawing", None))
    assert (world.choice == "taken") is taken and world.repeat == ("like the page before, asked for by name" if taken else None)


def test_the_word_for_a_repeat_says_nothing_when_nothing_repeats(monkeypatch, tmp_path):
    world, _ = chosen_build(monkeypatch, tmp_path, '{"pick": "drawn: inside", "repeat": true}', [(0, RULE)], last=("2026-12-14", "a photograph whose light moves", None))
    assert world.choice == "taken" and world.repeat is None


def test_another_page_that_fails_its_walk_makes_way_for_the_usual_one(monkeypatch, tmp_path):
    answers = [(0, RULE, REPEAT), (0, LIGHT, OTHER)]
    world, _ = chosen_build(monkeypatch, tmp_path, None, answers, "under, centre")
    assert world.drop_choice() and world.turn == "like the last page: the walk" and not world.drop_choice()
    answers.append((0, RULE, REPEAT))   # one more build, and no look for another
    world.build("2026-12-19", tmp_path / "half.json", tmp_path / "out-usual", [])
    world.close()
    assert world.composed.startswith("QUIET drawn: under") and world.turn == "like the last page: the walk"


def test_rollback_force_only_with_rollback_and_strict_words(wired, monkeypatch):
    rec = Recorder({"result": "rolled_back", "steps": []})
    monkeypatch.setattr(site_publish, "nightly_rollback", rec.rollback)
    assert site_publish.main(["--rollback", "--force", "2026-12-18"]) == 0 and rec.calls == [("rollback", "2026-12-18", "force")]
    for bad in (["--force"], ["2026-12-18", "2026-12-19"], ["--rehearse", "--upload"], ["2026-1-8"]):
        assert site_publish.main(bad) == 2


# what the tools see of the run

def test_tools_never_see_a_token_or_the_private_list(monkeypatch):
    for name, value in (("HOSTINGER_API_TOKEN", "tok"), ("UNSPLASH_ACCESS_KEY", "key"), ("PRIVATE_WORDS", "w"), ("PATH", "/bin"),
                        ("STATE_STORE_BACKEND", "firestore")):
        monkeypatch.setenv(name, value)
    env = runner.tool_env({"PRIVATE_WORDS_FILE": "/tmp/x"})
    assert "HOSTINGER_API_TOKEN" not in env and "UNSPLASH_ACCESS_KEY" not in env and "PRIVATE_WORDS" not in env
    assert env["PATH"] == "/bin" and env["STATE_STORE_BACKEND"] == "firestore" and env["PRIVATE_WORDS_FILE"] == "/tmp/x"


def test_a_reason_that_mentions_refused_is_not_a_refusal():
    assert not runner.said_no("composed: space: whole (window refused: no room)\nseals written", "make_first")
    assert runner.said_no("refused: the page is over the contract", "make_first")
    assert runner.said_no("NOT READY TO GO PUBLIC: invented address\n[make_first] ok", "make_first")   # it prints both and exits 0
    assert not runner.said_no("window refused\n[make_first] ok", "make_first")
    assert runner.said_no("all fine\n[make_first] refused=over_contract", "make_first")


# the live check, with a fake clock

class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def nap(self, s):
        self.t += s


def big_site(root: Path, n: int) -> Path:
    for i in range(n):
        name = f"a/f{i}.{i:010x}.css" if i % 2 else f"p{i}/index.html"
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(f"file {i}")
    return root


def test_a_big_healthy_site_passes_without_running_out_of_time(tmp_path):
    folder, clock, asked = big_site(tmp_path / "s", 60), Clock(), []
    files = nightly.files(folder)

    def ask(path, form):
        asked.append((path, form))
        clock.t += 1.0          # a paced request
        return files.get(path)
    assert runner.live_equals(folder, None, (), 3, ask=ask, clock=clock, nap=clock.nap)
    marked = [p for p in files if look.MARKED.match(p)]
    assert marked and all(asked.count((p, "identity")) == 1 and (p, "gzip") not in asked for p in marked)


def test_an_older_night_costs_seconds_and_the_newest_is_asked_three_times(tmp_path):
    folder, asked = tmp_path / "s", []
    for day in ("2026-12-18", "2026-12-19"):
        (folder / day).mkdir(parents=True)
        (folder / day / "index.html").write_text(day)
        (folder / day / "plate.0123456789.webp").write_text(day)
    files = nightly.files(folder)
    assert runner.live_equals(folder, None, (), 3, ask=lambda path, form: asked.append(path) or files[path], clock=Clock(), nap=Clock().nap)
    assert [asked.count(path) for path in sorted(files)] == [3, 1, 9, 1]


def test_old_copies_for_a_while_then_right_passes_and_never_right_fails(tmp_path):
    folder, clock = big_site(tmp_path / "s", 10), Clock()
    files = nightly.files(folder)
    late = lambda path, form: (clock.__setattr__("t", clock.t + 1.0) or (files.get(path) if clock.t > 200 else b"old"))
    assert runner.live_equals(folder, None, (), 3, ask=late, clock=clock, nap=clock.nap)
    clock2 = Clock()
    never = lambda path, form: (clock2.__setattr__("t", clock2.t + 1.0) or b"old")
    assert not runner.live_equals(folder, None, (), 3, ask=never, clock=clock2, nap=clock2.nap)


def test_a_path_that_should_be_gone_must_not_answer(tmp_path):
    folder, clock = big_site(tmp_path / "s", 2), Clock()
    files = nightly.files(folder)
    host = dict(files, **{"old/index.html": b"old night"})
    ask = lambda path, form: (clock.__setattr__("t", clock.t + 1.0) or host.get(path))
    assert not runner.live_equals(folder, None, ["old/index.html"], 3, ask=ask, clock=clock, nap=clock.nap)
    host.pop("old/index.html")
    assert runner.live_equals(folder, None, ["old/index.html"], 3, ask=ask, clock=Clock(), nap=Clock().nap)


ICON = "2026-12-23/tab-64.0123456789.png"


def picture(colour="orange", side=64, kind="PNG", **how) -> bytes:
    made = Image.new("RGBA", (side, side))
    ImageDraw.Draw(made).ellipse((0, 0, side - 1, side - 1), fill=colour)
    (made if kind != "JPEG" else made.convert("RGB")).save(buffer := io.BytesIO(), kind, **how)
    return buffer.getvalue()


def without_its_lower_quarter() -> bytes:
    made = Image.open(io.BytesIO(picture()))
    made.paste((0, 0, 0, 0), (0, 48, 64, 64))
    made.save(buffer := io.BytesIO(), "WEBP", quality=90)
    return buffer.getvalue()


def on_the_host(folder, served):
    """live_equals with a host that serves the folder's files, but for those in served. An icon that is ours is asked for once."""
    clock, files = Clock(), nightly.files(folder) | served
    asked = []

    def ask(path, form):
        clock.t += 1.0
        asked.append(path)
        return files.get(path)
    equal = runner.live_equals(folder, None, (), 3, ask=ask, clock=clock, nap=clock.nap)
    assert not equal or asked.count(ICON) == 1
    return equal


def with_an_icon(root):
    (root / "2026-12-23").mkdir(parents=True)
    (root / ICON).write_bytes(picture())
    return big_site(root, 4)


@pytest.mark.parametrize("served", [picture(kind="WEBP", quality=40), picture(kind="PNG", compress_level=0)])
def test_an_icon_that_the_host_packed_again_is_ours(tmp_path, served, capsys):
    """And without a wait: the five minutes are for old copies."""
    folder = with_an_icon(tmp_path / "s")
    assert served != (folder / ICON).read_bytes() and on_the_host(folder, {ICON: served})
    kind = "webp" if served.startswith(b"RIFF") else "png"
    assert capsys.readouterr().out == f"packed again by the host: .png: sent {len(picture())} bytes, got {len(served)} of {kind}\n"


def test_an_icon_as_we_sent_it_says_nothing(tmp_path, capsys):
    assert on_the_host(with_an_icon(tmp_path / "s"), {}) and capsys.readouterr().out == ""


@pytest.mark.parametrize("served", [picture("navy"), picture("black"), picture((0, 0, 0, 0)), picture(side=32), picture(kind="JPEG"), without_its_lower_quarter(),
                                    (cut_off := picture(kind="WEBP", quality=90))[:len(cut_off) * 2 // 3], (cut_off := picture())[:len(cut_off) * 2 // 3], b"RIFF0000WEBP", b"<!doctype html>", b"", None])
def test_another_icon_or_none_is_not_ours(tmp_path, served):
    assert not on_the_host(with_an_icon(tmp_path / "s"), {ICON: served})


@pytest.mark.parametrize("path", ["2026-12-23/plate.0123456789.webp", "2026-12-23/art-512.0123456789.webp", "a/tab-64.0123456789.png"])
def test_every_other_picture_must_come_back_byte_for_byte(tmp_path, path):
    folder = with_an_icon(tmp_path / "s")
    (folder / path).write_bytes(picture(kind="WEBP", quality=90))
    assert on_the_host(folder, {}) and not on_the_host(folder, {path: picture(kind="WEBP", quality=80)})


def test_the_log_says_what_kind_of_file_came_back_changed_and_no_path(tmp_path, capsys):
    folder = with_an_icon(tmp_path / "s")
    page = (folder / "p0/index.html").read_bytes()
    assert not on_the_host(folder, {ICON: picture("navy", kind="WEBP"), "p0/index.html": b"<html>another", "a/f1.0000000001.css": None})
    lines = capsys.readouterr().out.splitlines()
    assert f"not as made: .png (identity): sent {len(picture())} bytes, got {len(picture('navy', kind='WEBP'))} of webp" in lines
    assert f"not as made: .html (gzip): sent {len(page)} bytes, got 13 of html" in lines and "not as made: .css (identity): refused or not there" in lines
    assert len(lines) == 5 and not any(word in line for line in lines for word in ("tab-", "p0", "f1", "/"))


def test_the_second_place_is_not_asked_about_icons(tmp_path, capsys):
    """It compares bytes, and an icon may be packed again. The log says that nobody looked at them."""
    lists = []
    assert runner.live_equals(with_an_icon(tmp_path / "s"), None, (), 3, ask=lambda path, form: look.NO_ANSWER, clock=Clock(), nap=Clock().nap,
                              elsewhere=lambda asked: lists.append(asked) or "equal")
    assert lists[0] and ICON not in {path for path, _ in lists[0]}
    assert "the icons were not looked at" in capsys.readouterr().out


# the workflow file, read as text as the repo's other workflow tests do

WORKFLOW = ROOT / ".github/workflows/site_publish.yml"
WHOLE = WORKFLOW.read_text("utf-8") if WORKFLOW.exists() else ""
HEAD, JOBS = WHOLE.split("\njobs:\n", 1)
(TURN_JOB, MUSIC_JOB), PUBLISH_JOB = JOBS.split("\n  publish:\n", 1)[0].split("\n  music:\n", 1), JOBS.split("\n  publish:\n", 1)[1]
TEXT = HEAD + "\njobs:\n  publish:\n" + PUBLISH_JOB   # the job that uploads; the music's own job has its tests at the end


def block(name: str) -> str:
    """The lines of one step, from its first line to the next step."""
    start = TEXT.index(name)
    begin = TEXT.rfind("\n      - ", 0, start)
    end = TEXT.find("\n      - ", start)
    return TEXT[begin: end if end > 0 else len(TEXT)]


def test_the_workflow_starts_after_the_edition_or_by_hand_only():
    on = TEXT[TEXT.index("\non:"): TEXT.index("\nconcurrency:")]
    assert re.findall(r"^  (\w+):", on, re.M) == ["workflow_run", "schedule", "workflow_dispatch"] and '    - cron: "50 4-7 * * *"\n      timezone: "America/New_York"\n' in on and on.count("cron:") == 1
    assert 'workflows: ["Daily Zeitgeist Commissioning"]' in on and "types: [completed]" in on and "branches: [main]" in on
    assert re.search(r"action:\n(?:\s+\w+:.*\n)*?\s+default: rehearsal", on)


def test_the_workflow_runs_from_main_in_its_environment_one_at_a_time():
    assert "concurrency:\n  group: site-publish\n  cancel-in-progress: false\n  queue: max" in TEXT
    stop = block("After a stop")
    assert "if: cancelled() || failure()" in stop and "--after-stop" in stop
    assert "permissions:\n  contents: read\n  id-token: write\n" in TEXT
    assert "    environment: site-publish\n" in TEXT
    job, publish, stop = (int(n) for n in re.findall(r"timeout-minutes: (\d+)", TEXT))
    assert publish + stop <= job <= 180   # the after-stop step always has time left to run
    job_if = TEXT[TEXT.index("    if: >-"): TEXT.index("    environment:")]
    assert "!cancelled()" in job_if and "    needs: [turn, music]\n" in TEXT   # a music job that is off, or red, never holds the page back
    assert "github.ref == 'refs/heads/main'" in job_if and "needs.turn.result == 'success' && needs.turn.outputs.make == 'yes'" in job_if


def test_the_workflow_checks_out_main_with_history_for_the_seal():
    checkout = block("actions/checkout@")
    assert "ref: main" in checkout and "fetch-depth: 0" in checkout


def test_the_host_tool_is_pinned_by_its_checksum():
    assert "hostinger-10.0.0-linux-amd64.tar.gz" in TEXT
    assert "          hostinger version\n" in TEXT   # this version has no --version
    assert "c6579b51cffc63f7b80e7b49390e912f518416f72e20cb1fd44ae76ebacd7abc" in TEXT and "sha256sum -c" in TEXT


def test_secrets_reach_only_the_publish_and_the_after_stop_steps_and_no_literal_hidden_path():
    for name in ("HOSTINGER_API_TOKEN", "SITE_HIDDEN_PATH"):
        assert TEXT.count(f"secrets.{name}") == 2 and f"secrets.{name}" in block("Publish the night") and f"secrets.{name}" in block("After a stop")
    for name in ("PRIVATE_WORDS", "UNSPLASH_ACCESS_KEY", "JAMENDO_CLIENT_ID"):
        assert TEXT.count(f"secrets.{name}") == 1 and f"secrets.{name}" in block("Publish the night")
    assert not re.search(r"\b[0-9a-f]{32}\b", TEXT.replace("c6579b51cffc63f7b80e7b49390e912f518416f72e20cb1fd44ae76ebacd7abc", ""))


def test_the_job_starts_only_when_switched_on_and_checks_its_tools_before_anything_reads_the_night():
    job_if = TEXT[TEXT.index("    if: >-"): TEXT.index("    environment:")]
    assert "(vars.SITE_PUBLISH == 'on' || inputs.action == 'rehearsal' || inputs.action == 'first copy') &&" in job_if
    assert TEXT.index("make_first.py doctor") < TEXT.index("Publish the night")


def test_the_google_sign_in_names_the_provider_of_the_store_as_its_action_wants_it():
    named = re.search(r"\n          workload_identity_provider: (.+)\n", TEXT)[1]
    assert named.startswith("projects/") and f'"//iam.googleapis.com/{named}"' in (ROOT / "src/state_store.py").read_text("utf-8")


def test_every_action_is_pinned_to_one_commit():
    assert all(re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40} # v\d+", used) for used in re.findall(r"uses: (.*)", TEXT))


def test_the_bucket_tool_sees_no_secret(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setenv("HOSTINGER_API_TOKEN", "invented")
    monkeypatch.setattr(runner.subprocess, "run", lambda words, **more: seen.update(more["env"]) or runner.subprocess.CompletedProcess(words, 0, "", ""))
    runner.Bucket("gs://invented", ask=lambda address: b'{"items": [{}]}').pull(tmp_path / "kept")
    assert "PATH" in seen and "HOSTINGER_API_TOKEN" not in seen


PLAN = {"url": f"https://{runner.DOMAIN}", "target": runner.DOMAIN, "dryRun": True, "reachable": True, "data": {"created": False, "overwritesContent": True}}


def host(monkeypatch, code, said):
    """The host tool, answering with this exit code and these words; gives the words it was called with."""
    asked = []
    monkeypatch.setenv("HOSTINGER_API_TOKEN", " a-token ")
    monkeypatch.setattr(runner, "run", lambda *words, **more: asked.append((words, more)) or runner.subprocess.CompletedProcess(words, code, said, ""))
    return asked


def test_the_token_is_tried_with_a_plan_that_uploads_nothing(monkeypatch):
    asked = host(monkeypatch, 0, json.dumps(PLAN))
    assert runner.RunnerWorld.signed_in(None) is True
    ((words, more),) = asked
    assert words[:2] == ("hostinger", "up") and "--dry-run" in words and "--yes" not in words and "--create" not in words
    assert words[words.index("--domain") + 1] == runner.DOMAIN and more["env"] == {"HOSTINGER_API_TOKEN": "a-token"}


def test_the_upload_gets_the_same_token_as_the_plan(tmp_path, monkeypatch):
    asked = host(monkeypatch, 0, json.dumps(PLAN))   # a secret saved with a line break at its end works in both or in neither
    world = object.__new__(runner.RunnerWorld)
    world.signed_in(), world.upload(tmp_path)
    calls = [(words, more["env"]) for words, more in asked if words[0] == "hostinger"]
    assert [("--dry-run" in words, env) for words, env in calls] == [(True, {"HOSTINGER_API_TOKEN": "a-token"}), (False, {"HOSTINGER_API_TOKEN": "a-token"})]
    assert all(words[words.index("--type") + 1] == "static" for words, _ in calls)


SITE_API = "/api/hosting/v1/accounts/u123_private/websites/readmeproject.app"
SERVER = "https://srv9.example.com/rest/site_1.zip?override=true"


@pytest.mark.parametrize("text, step, cause, before", [
    (f'starting upload: Post "{SERVER}": dial tcp 203.0.113.9:443: i/o timeout', "upload_start", "no_connection", True),
    ('starting upload: Post "https://srv9": dial tcp: lookup srv9: no such host', "upload_start", "no_name", True),
    ("starting upload: HTTP 503: <html>private words</html>", "upload_start", "http_503", True),
    ("upload rejected: HTTP 413: too large", "upload_refused", "http_413", True),
    (f'upload failed after 6 retries: Patch "{SERVER}": net/http: timeout awaiting response headers', "upload_broken_off", "no_answer", True),
    ("upload failed: the server lost the upload 3 times", "upload_broken_off", "other_reason", True),
    ("Server Error (HTTP 500 from POST /api/hosting/v1/files/upload-urls)", "upload_address", "http_500", True),
    ("the file server gave no upload URL; run the command again in a moment", "upload_address", "other_reason", True),
    ('Get "https://developers.hostinger.com/api/hosting/v1/websites": net/http: TLS handshake timeout', "find_the_site", "no_secure_line", True),
    (f"Too Many Requests (HTTP 429 from POST {SITE_API}/deploy)", "unpack", "http_429", False),
    (f'Post "https://developers.hostinger.com{SITE_API}/deploy": read tcp 10.1.0.4: connection reset by peer', "unpack", "cut_off", False),
    ("something new, private words", "other_step", "other_reason", False),
    (None, "no_step", "no_reason", False)])
def test_a_failed_upload_says_its_step_and_its_cause_in_our_words_only(tmp_path, monkeypatch, text, step, cause, before):
    host(monkeypatch, 0, "")
    answer = runner.subprocess.CompletedProcess((), 1, json.dumps({"domain": "readmeproject.app", "username": "u123_private", "error": text}) if text else "no JSON", text or "")
    monkeypatch.setattr(runner, "run", lambda *words, **more: answer if words[0] == "hostinger" else runner.subprocess.CompletedProcess(words, 0, "", ""))
    with pytest.raises(nightly.Red) as stop:
        object.__new__(runner.RunnerWorld).upload(tmp_path)
    assert re.fullmatch(rf"the upload ended with exit 1 after \d+ s: {step}, {cause}", str(stop.value)) and isinstance(stop.value, nightly.Unsent) is before


def test_an_upload_that_hangs_is_stopped_and_repeats_nothing_of_what_the_tool_said(tmp_path, monkeypatch):
    def run(*words, **more):
        if words[0] == "hostinger":
            raise runner.subprocess.TimeoutExpired(words, more["timeout"], output="private words")
        return runner.subprocess.CompletedProcess(words, 0, "", "")

    monkeypatch.setenv("HOSTINGER_API_TOKEN", "a-token")
    monkeypatch.setattr(runner, "run", run)
    with pytest.raises(nightly.Red, match=r"^the upload was stopped after 900 s\Z") as stop:
        object.__new__(runner.RunnerWorld).upload(tmp_path)
    assert not isinstance(stop.value, nightly.Unsent) and stop.value.__suppress_context__


def test_a_token_that_the_host_refuses_or_none_at_all_is_not_signed_in(monkeypatch):
    asked = host(monkeypatch, 3, "")
    assert runner.RunnerWorld.signed_in(None) is False and len(asked) == 1
    monkeypatch.setenv("HOSTINGER_API_TOKEN", " ")
    assert runner.RunnerWorld.signed_in(None) is False and len(asked) == 1


@pytest.mark.parametrize("code, said", [(1, ""), (0, ""), (0, "[]"), (0, json.dumps(PLAN | {"target": "example.com"})), (0, json.dumps(PLAN | {"dryRun": False})),
                                        (0, json.dumps(PLAN | {"data": {"created": True}})), (1, '{"error": "private words"}')])
def test_a_plan_that_fails_or_is_not_of_our_site_is_red_and_its_words_stay_out(monkeypatch, code, said):
    host(monkeypatch, code, said)
    with pytest.raises(nightly.Red, match=rf"^the host tool could not look the site up \(exit {code}\)\Z"):
        runner.RunnerWorld.signed_in(None)


def test_no_public_artifact_is_uploaded():
    assert "upload-artifact" not in TEXT and "cache@" not in TEXT


# The build flags that tools/launch/make_first.py build accepts. It takes ONE photograph (--photograph FILE);
# --photo-facts FILE counts only with --layout, and no nightly job makes either yet, so the job passes neither.
MAKE_FIRST_BUILD_FLAGS = {"--branch", "--out", "--track", "--facts", "--no-music", "--record", "--half", "--photograph", "--drawings",
                          "--photo-facts", "--layout", "--live", "--hidden-track", "--keep-hidden", "--hidden-path", "--main", "--repo"}


@pytest.mark.parametrize("compose", ["", "on"])
def test_the_build_gets_only_flags_make_first_knows_and_one_photograph(tmp_path, monkeypatch, compose):
    calls = []

    def fake_run(*words, cwd=None, env=None, timeout=900):
        words = [str(w) for w in words]
        calls.append(words)
        if words[2:3] == ["build"]:
            out = Path(words[words.index("--out") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "SEALS.json").write_text(json.dumps({"seals": {"QUIET": "seal"}}))
        return runner.subprocess.CompletedProcess(words, 0, "", "")

    monkeypatch.setattr(runner, "run", fake_run)
    monkeypatch.setenv("SITE_HIDDEN_PATH", HIDDEN)
    monkeypatch.setenv("PRIVATE_WORDS", "a private word")
    monkeypatch.setenv("SITE_COMPOSE", compose)
    world = runner.RunnerWorld()
    photograph = tmp_path / "photograph.jpg"
    photograph.write_bytes(b"jpg")
    (tmp_path / "photo-facts.json").write_text("{}")   # even a file beside it is not passed: its shape is not make_first's
    world.photograph = photograph
    try:
        world.build("2026-12-19", tmp_path / "half.json", tmp_path / "out", [])
    finally:
        world.close()
    build = next(words for words in calls if words[2:3] == ["build"])
    flags = {w for w in build if w.startswith("--")}
    assert flags <= MAKE_FIRST_BUILD_FLAGS, flags - MAKE_FIRST_BUILD_FLAGS
    assert build[build.index("--photograph") + 1] == str(photograph)
    assert "--photographs" not in build and "--photo-facts" not in build


class FakeLook:
    """Stands in for edition_look: the published plates were drawn with shaping as `drew_shaped` says."""

    def __init__(self, here: bool):
        self.here = here

    def shaping_available(self):
        return self.here


def counted(look, drew_shaped):
    calls = []

    def attempt():
        calls.append(look.shaping_available())
        return look.shaping_available() == drew_shaped
    return attempt, calls


def test_plates_drawn_without_shaping_still_match_on_a_runner_with_it():
    from src.site_publish import run_half
    look = FakeLook(here=True)
    attempt, calls = counted(look, drew_shaped=False)
    assert run_half.both_ways(look, attempt) == "off"   # the shaping that gave main's plates: the half is made with it
    assert calls == [True, False]
    assert look.shaping_available() is True   # put back for the build that follows


@pytest.mark.parametrize("here, drew, matched, tries", [(True, True, "on", 1), (False, False, "off", 1), (False, True, None, 1)])
def test_shaping_is_tried_off_only_when_it_was_on(here, drew, matched, tries):
    from src.site_publish import run_half
    look = FakeLook(here=here)
    attempt, calls = counted(look, drew_shaped=drew)
    assert run_half.both_ways(look, attempt) == matched
    assert len(calls) == tries


# the night's piece


def tools(monkeypatch, said="music: 1000001", files=True):
    """make_first's listen and build as the runner calls them: listen says one line and writes its two files, build writes the seals."""
    calls = []

    def fake_run(*words, cwd=None, env=None, timeout=900):
        words = [str(w) for w in words]
        calls.append((words, dict(env or {})))
        task = words[2] if len(words) > 2 else ""
        if task == "listen":
            if said == "timeout":
                raise runner.subprocess.TimeoutExpired(words, timeout)
            folder = Path(words[words.index("--out") + 1])
            if files:
                folder.mkdir(parents=True)
                (folder / "TRIAL.json").write_text("[]")
                (folder / "FACTS.json").write_text("{}")
            return runner.subprocess.CompletedProcess(words, 0, "a line of a library\n" + said + "\n", "")
        if task == "build":
            out = Path(words[words.index("--out") + 1])
            assert not out.exists()   # make_first refuses a folder that is there
            out.mkdir(parents=True)
            names = ("PAGE", "QUIET") if "--track" in words else ("QUIET",)
            (out / "SEALS.json").write_text(json.dumps({"seals": {name: "seal of " + name for name in names}}))
            return runner.subprocess.CompletedProcess(words, 0, "".join(f"composed: {n} space: edge ({n.lower()})\n" for n in names) + "[make_first] ok\n", "")
        return runner.subprocess.CompletedProcess(words, 0, "", "")

    monkeypatch.setattr(runner, "run", fake_run)
    for name, value in (("SITE_HIDDEN_PATH", HIDDEN), ("PRIVATE_WORDS", "a private word"), ("JAMENDO_CLIENT_ID", "invented-id")):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(runner, "starts", lambda tree: True)
    return calls


def test_a_piece_gives_the_build_its_two_files_and_the_page_with_the_player(tmp_path, monkeypatch):
    calls = tools(monkeypatch)
    world = runner.RunnerWorld()
    try:
        piece = world.piece("2026-12-19", tmp_path / "music")
        made = world.build("2026-12-19", tmp_path / "half.json", tmp_path / "out", piece)
    finally:
        world.close()
    assert (made.name, made.seal, made.folder.name) == ("PAGE", "seal of PAGE", "PAGE")
    assert made.quiet == tmp_path / "out/QUIET"   # its page without the piece, for the day that a take-down names it
    assert world.music == "yes, licence not read"   # never which: the log is public
    build = next(words for words, _ in calls if words[2:3] == ["build"])
    assert build[build.index("--track") + 1].endswith("TRIAL.json") and build[build.index("--facts") + 1].endswith("FACTS.json")
    assert "--no-music" not in build and "--live" not in build and {w for w in build if w.startswith("--")} <= MAKE_FIRST_BUILD_FLAGS
    assert world.composed == "PAGE space: edge (page)"   # the line of the page that goes up, not of its silent twin
    assert [words[2] for words, env in calls if "JAMENDO_CLIENT_ID" in env] == ["listen"] and "JAMENDO_CLIENT_ID" not in runner.tool_env()


@pytest.mark.parametrize("said, told", [
    ("music: 1000001, the same recording", "yes, licence not read, the same recording"), ("music: 1000001, another recording", "yes, licence not read, another recording"),
    ("music: 1000001, Somebody is still awake", "yes, licence not read")])
def test_the_log_says_whether_the_recording_is_still_the_chosen_one(tmp_path, monkeypatch, said, told):
    tools(monkeypatch, said)
    world = runner.RunnerWorld()
    assert len(world.piece("2026-12-19", tmp_path / "music")) == 4 and world.music == told


@pytest.mark.parametrize("said, told", [
    ("quiet: none_fits", "quiet: none_fits"), ("quiet: panel all_barred", "quiet: panel all_barred"), ("waiting: no music record", "waiting: no music record"),
    ("error: Unsure", "error: Unsure"), ("timeout", "error: timeout"), ("Somebody is still awake", "error: unknown"), ("", "error: unknown"),
])
def test_a_night_without_a_piece_says_why_in_words_of_ours(tmp_path, monkeypatch, said, told):
    tools(monkeypatch, said, files=False)
    world = runner.RunnerWorld()
    assert world.piece("2026-12-19", tmp_path / "music") == [] and world.music == told


def test_the_page_reads_the_word_from_mains_own_files(tmp_path, monkeypatch):
    tools(monkeypatch)
    monkeypatch.setattr(runner, "starts", by_itself.starts)
    monkeypatch.setattr(runner, "TREE", tmp_path)
    (tmp_path / "config").mkdir()
    for word, said in (("on", "yes, licence not read"), ("off", "off")):
        (tmp_path / by_itself.FILE).write_text(word + "\n")
        world = runner.RunnerWorld()
        assert bool(world.piece("2026-12-19", tmp_path / word)) is (word == "on") and world.music == said


def test_the_music_switched_off_asks_nobody(tmp_path, monkeypatch):
    calls = tools(monkeypatch)
    monkeypatch.setattr(runner, "starts", lambda tree: False)
    world = runner.RunnerWorld()
    assert world.piece("2026-12-19", tmp_path / "music") == [] and world.music == "off"
    assert not any(words[2:3] == ["listen"] for words, _ in calls)


@pytest.mark.parametrize("licence, said", [
    ("CC BY 3.0", "CC BY 3.0"), ("CC BY 4.0 DE", "CC BY 4.0 DE"), ("CC0 1.0", "CC0 1.0"), ("A title or a name", "licence not a known name"),
    ("CC BY 3.0\nand more", "licence not a known name"), (3, "licence not a known name")])
def test_the_public_log_names_the_licence_of_the_piece_and_nothing_else_of_it(tmp_path, licence, said):
    facts = tmp_path / "FACTS.json"
    facts.write_text(json.dumps({"piece": {"title": "A private title", "licence": licence}}))
    assert runner.RunnerWorld.licence(facts) == said


@pytest.mark.parametrize("text, plays", [('{"music": true}', True), ('{"music": false}', False), ('{"music": "on"}', False), ('{"music": 1}', False),
                                         ('[true]', False), ("not json", False)])
def test_one_named_night_may_play_its_piece_while_the_switch_is_off(tmp_path, monkeypatch, text, plays):
    calls = tools(monkeypatch)
    monkeypatch.setattr(runner, "starts", lambda tree: False)
    monkeypatch.setattr(runner, "TREE", tmp_path)
    (tmp_path / "data/page_choice").mkdir(parents=True)
    (tmp_path / "data/page_choice/2026-12-19.json").write_text(text)
    world = runner.RunnerWorld()
    assert bool(world.piece("2026-12-19", tmp_path / "music")) is plays and world.music == ("yes, licence not read" if plays else "off")
    assert world.piece("2026-12-20", tmp_path / "music") == []   # the next night is not named
    assert sum(words[2:3] == ["listen"] for words, _ in calls) == plays


def test_a_file_that_only_asks_for_music_is_no_choice_of_a_page(monkeypatch, tmp_path):
    world, calls = chosen_build(monkeypatch, tmp_path, '{"music": true}', [(0, "")])[:2]
    assert world.choice is None and len(calls) == 1 and "--pick" not in calls[0]


def test_the_local_stand_in_names_the_licence_of_the_piece():
    music = {"url": "https://www.jamendo.com/track/7", "licence_url": "https://creativecommons.org/licenses/by/4.0/", "title": "x"}
    assert music["licence_url"] in runner.stand_in_answers(music)["https://www.jamendo.com/track/7"]["body"] and runner.stand_in_answers(None) == {}


def test_the_front_is_checked_inside_the_whole_site(tmp_path, monkeypatch):
    calls = tools(monkeypatch)
    world = runner.RunnerWorld()
    assert world.check_front(nightly.Built(tmp_path / "out/PAGE", "PAGE", "s"), tmp_path / "front")
    words, env = calls[-1]
    assert words[2:] == [str(tmp_path / "out"), "PAGE", "--in", str(tmp_path / "front")] and not env


class Taken:
    def __init__(self, tracks=(), makers=(), pages=(), unread=()):
        self.tracks, self.makers, self.pages, self.unread, self.nameless = tracks, makers, pages, unread, ()

    def name(self, night, piece):
        return piece["url"].rpartition("/")[2] in self.tracks or piece["maker"] in self.makers


def kept_site(root, credit="by"):
    """A kept site as an older job left it: the credits are only on the pages."""
    piece = {"credit": credit, "maker": "Maker & Sons, Junior", "url": "https://www.jamendo.com/track/77", "source": "Jamendo",
             "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/"}
    for day, page in (("2026-12-18", f'<audio src="x"><div class="music-credit"><dt class="caps">Music:</dt><dd>{listen_page._music_credit(piece)}</dd></div>'), ("2026-12-19", "quiet")):
        (root / day).mkdir(parents=True)
        (root / day / "index.html").write_text(page, "utf-8")
    return root


@pytest.mark.parametrize("credit", ["by", "played by"])
@pytest.mark.parametrize("taken, nights", [(Taken(), []), (Taken(["77"]), ["2026-12-18"]), (Taken(["78"]), []), (Taken(makers=["Maker & Sons, Junior"]), ["2026-12-18"])])
def test_a_kept_site_is_read_for_pieces_that_were_taken_down(tmp_path, monkeypatch, taken, nights, credit):
    monkeypatch.setattr(withdrawn, "checked", lambda store: taken)
    monkeypatch.setattr("src.state_store.get_state_store", lambda **_: object())
    assert runner.RunnerWorld().taken_down(kept_site(tmp_path / "s", credit)) == nights


def test_a_night_whose_whole_page_was_taken_down_is_away(monkeypatch):
    monkeypatch.setattr(withdrawn, "checked", lambda store: Taken(pages=["2026-12-18"]))
    monkeypatch.setattr("src.state_store.get_state_store", lambda **_: object())
    assert runner.RunnerWorld().away() == {"2026-12-18"}


def test_the_list_of_take_downs_is_counted_once(monkeypatch):
    monkeypatch.setattr("src.state_store.get_state_store", lambda **_: object())
    for number, said in ((0, "counted"), (3, "counted"), (None, "counted before")):
        monkeypatch.setattr(withdrawn, "first_count", lambda store: number)
        assert runner.RunnerWorld().first_count() == said
    def unsure(store):
        raise withdrawn.Unsure("a private text")
    monkeypatch.setattr(withdrawn, "first_count", unsure)
    with pytest.raises(nightly.Red, match="cannot be counted") as stop:
        runner.RunnerWorld().first_count()
    assert "private" not in str(stop.value)


def test_a_kept_page_whose_credit_cannot_be_read_stops_a_rollback(tmp_path):
    site = kept_site(tmp_path / "s")
    (site / "2026-12-18/index.html").write_text("<audio>")
    with pytest.raises(nightly.Red, match="credit"):
        runner.RunnerWorld().taken_down(site)


def test_a_list_of_take_downs_that_cannot_be_trusted_stops_the_upload(tmp_path, monkeypatch):
    monkeypatch.setattr("src.state_store.get_state_store", lambda **_: object())
    tools(monkeypatch)
    def unsure(store):
        raise withdrawn.Unsure("take_downs_missing")
    monkeypatch.setattr(withdrawn, "checked", unsure)
    with pytest.raises(nightly.Red, match="cannot be read"):
        runner.RunnerWorld().taken_down(kept_site(tmp_path / "s"))
    monkeypatch.setattr(withdrawn, "checked", lambda store: Taken(unread=["x"]))
    with pytest.raises(nightly.Unread, match="nobody can read"):
        runner.RunnerWorld().taken_down(kept_site(tmp_path / "t"))


def test_the_list_of_credits_is_the_one_the_builder_writes():
    for name, page in LICENCES.items():
        piece = {"title": "A, B: C", "credit": "by", "maker": "D, CC E", "licence": name, "licence_url": page, "source": "Jamendo", "url": "https://www.jamendo.com/track/5"}
        text = listen_page._licences([SimpleNamespace(date="2026-12-20", piece=piece), SimpleNamespace(date="2026-12-19", piece=None), SimpleNamespace(date="2026-12-18", piece=piece)])
        assert text.startswith(nightly.CREDITS) and [m[1] for m in nightly.CREDIT.finditer(text)] == ["2026-12-20", "2026-12-18"]


def test_the_builders_closed_rule_is_the_one_that_the_core_opens():
    assert "media-src 'none';" in listen_page._policy([SimpleNamespace(audio=None)])


# the job that asks whose night it is


def condition(job):
    return re.search(r"    if: >-\n(.*?)\n    [a-z]", job, re.S)[1]


TOLD = {"github.ref": "refs/heads/main", "github.event_name": "workflow_run", "github.event.workflow_run.conclusion": "success", "github.repository": "o/r", "inputs.action": "",
        "github.event.workflow_run.head_repository.full_name": "o/r", "vars.SITE_PUBLISH": "on", "needs.turn.outputs.music": "on", "needs.turn.result": "success"}


@pytest.mark.parametrize("event", ["workflow_run", "schedule"])
def test_music_and_page_are_made_only_after_a_question_that_ended_well_and_said_so(event):
    from scripts.cloud_parts import answer
    names = TOLD | {"github.event_name": event}
    for job in (MUSIC_JOB, PUBLISH_JOB):
        for status in ("success", "failure"):   # the job before may fail or be left out
            assert answer(condition(job), names | {"needs.turn.outputs.make": "yes"}, status)
            for ended, make in (("success", ""), ("failure", ""), ("failure", "yes"), ("skipped", ""), ("cancelled", "yes")):
                assert not answer(condition(job), names | {"needs.turn.result": ended, "needs.turn.outputs.make": make}, status)
    off = names | {"needs.turn.outputs.make": "yes", "needs.turn.outputs.music": ""}
    assert not answer(condition(MUSIC_JOB), off, "success") and answer(condition(PUBLISH_JOB), off, "success")   # the page doesn't wait for music that isn't on


def test_the_question_is_asked_after_a_green_edition_of_this_repository_and_by_the_clock_and_never_for_a_person():
    from scripts.cloud_parts import answer
    turn = condition(TURN_JOB)
    assert answer(turn, TOLD, "success") and answer(turn, TOLD | {"github.event_name": "schedule", "github.event.workflow_run.conclusion": ""}, "success")
    for wrong in ({"github.event.workflow_run.conclusion": "failure"}, {"github.event.workflow_run.head_repository.full_name": "another/r"}, {"github.ref": "refs/heads/other"}, {"vars.SITE_PUBLISH": ""}):
        assert not answer(turn, TOLD | wrong, "success")
    by_hand = TOLD | {"github.event_name": "workflow_dispatch", "needs.turn.result": "skipped", "needs.turn.outputs.make": "", "needs.turn.outputs.music": "", "inputs.action": "rollback"}
    assert answer(condition(PUBLISH_JOB), by_hand, "success") and not answer(turn, by_hand, "success") and not answer(condition(MUSIC_JOB), by_hand, "success")


def test_while_the_parts_are_off_the_question_costs_one_line_and_no_package():
    steps = TURN_JOB.split("\n      - ")[1:]
    assert "ref: main" in steps[0] and "id: music" in steps[1] and "python3 -I src/sound/by_itself.py" in steps[1]
    assert "if:" not in steps[1]   # the word counts while the parts are off too
    assert "id: parts" in steps[2] and "night_turn.py asked" in steps[2]
    assert len(steps) == 6 and all("if: steps.parts.outputs.on == 'true'" in step for step in steps[3:]) and "secrets." not in TURN_JOB
    assert "contents: write" not in TURN_JOB and "environment:" not in TURN_JOB


def test_no_step_of_the_question_can_use_up_the_jobs_time():
    """A step that takes too long fails the job, and that is told. Whether a job that is ended by its own time counts as cancelled below, GitHub doesn't say."""
    job, *steps = (int(n) for n in re.findall(r"timeout-minutes: (\d+)", TURN_JOB))
    assert len(steps) == 6 and sum(steps) < job and sum(steps[:3]) <= 5


def test_what_the_question_finds_reaches_the_jobs_below():
    value = lambda name: chr(36) + "{{ " + name + " }}"
    assert f"make: {value('steps.look.outputs.make || steps.parts.outputs.make')}\n      taken: {value('steps.look.outputs.taken')}\n      music: {value('steps.music.outputs.starts')}\n" in TURN_JOB
    last = TURN_JOB.split("\n      - ")[-1]
    assert "id: look" in last and "night_turn.py look" in last and "NIGHT_TAKEN: " + value("needs.turn.outputs.taken") in block("Publish the night")
    for name in ("GCP_WIF_PROVIDER", "FIRESTORE_COLLECTION_PREFIX"):
        assert name in last
    for name, asked in {"RUN_EVENT": "event", "RUN_STARTED_AT": "run_started_at"}.items():
        assert f"{name}: {value('github.event.workflow_run.' + asked)}\n" in TURN_JOB


# the job that chooses the music


def test_the_music_job_runs_only_after_a_green_edition_and_asks_its_own_switch_first():
    job_if = MUSIC_JOB[MUSIC_JOB.index("    if: >-"): MUSIC_JOB.index("    runs-on:")]
    for part in ("vars.SITE_PUBLISH == 'on'", "needs.turn.outputs.music == 'on'", "github.ref == 'refs/heads/main'", "needs.turn.result == 'success'", "needs.turn.outputs.make == 'yes'"):
        assert part in job_if
    assert "||" not in job_if   # whether the edition is green and from here is asked before (condition of turn)


def test_the_music_job_waits_its_turn_behind_the_edition_and_holds_no_way_to_publish():
    assert "      group: readme-state-writer\n      cancel-in-progress: false\n      queue: max\n" in MUSIC_JOB
    for banned in ("environment:", "HOSTINGER", "SITE_HIDDEN_PATH", "PRIVATE_WORDS", "contents: write", "git push", "upload-artifact"):
        assert banned not in MUSIC_JOB


def test_every_paid_step_of_the_music_job_runs_only_when_a_choice_is_due_and_within_the_owners_amount():
    steps = MUSIC_JOB.split("\n      - ")[1:]
    for step in steps:
        if "secrets." in step:
            assert "if: steps.due.outputs.due == 'true'" in step, step.splitlines()[0]
    chosen = [step for step in steps if "night_music.py choose" in step]
    assert len(chosen) == 1 and "MUSIC_MONTH_USD: " + chr(36) + "{{ vars.MUSIC_MONTH_USD }}\n" in chosen[0]   # when none is set, the code's own limit: no second number stands here
    assert "MUSIC_VOTE: " + chr(36) + "{{ vars.MUSIC_VOTE }}" in chosen[0]
    assert [step.splitlines()[0] for step in steps if "GEMINI_API_KEY" in step] == ["name: Refresh the spend ledger", "name: Choose the night's music"]


def test_the_music_job_takes_the_ledger_step_and_the_policy_of_the_music_run_as_they_are():
    run_by_hand = (ROOT / ".github/workflows/music_run.yml").read_text("utf-8")
    ledger = lambda text: re.search(r"- name: Refresh the spend ledger\n.*?\n(        env:.*?evidence\.json)\n", text, re.S)[1]
    assert ledger(MUSIC_JOB) == ledger(run_by_hand)
    pin = re.compile(r'SPEND_POLICY_SHA256: "([0-9a-f]{64})"')
    assert pin.findall(MUSIC_JOB) == pin.findall(run_by_hand)
