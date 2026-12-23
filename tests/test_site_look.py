"""The second place to look at the site from: the check that both places share, the job in Google Cloud, and the publisher's side of it. Fakes only."""
import gzip
import io
import json
from pathlib import Path
import re
import subprocess
import urllib.error

import pytest

from src.site_publish import look, runner
from src.site_publish.nightly import Unseen

ROOT = Path(__file__).resolve().parents[1]
TERRAFORM = (ROOT / "deploy/cloud-clock/terraform/site_look.tf").read_text("utf-8")
PAGES = {"index.html": b"front", "2026-12-20/index.html": b"tonight", "a/page.0123456789.css": b"style"}


TEST_PAGE = b"<title>Checking your browser before accessing. Just a moment...</title>"


class Clock:
    t = 0.0

    def __call__(self): return self.t
    def nap(self, seconds): self.t += seconds


class Cloud:
    """The bucket and the start of the job, as the publisher and the job see them over the web. job: what the job does when it is started."""

    def __init__(self, job=None):
        self.objects, self.job, self.asked, self.stumbles = {}, job, [], 0

    def open(self, request, timeout):
        address, sent = request.full_url, request.data
        if self.stumbles and "/o?prefix=word" in address:
            self.stumbles -= 1
            raise urllib.error.HTTPError(address, 503, "later", {}, None)
        self.asked.append((address, dict(request.headers), sent))
        if address.startswith("https://run.googleapis.com/"):
            assert address == "https://run.googleapis.com/v2/projects/p/locations/l/jobs/site-look:run"
            if self.job:
                self.job()
            body = b"{}"
        elif sent is not None:
            name = look.urllib.parse.unquote(address.split("name=")[1])
            assert "ifGenerationMatch=0" in address
            if name in self.objects:
                raise urllib.error.HTTPError(address, 412, "there already", {}, None)
            self.objects[name], body = sent, b"{}"
        elif "prefix=" in address:
            start = look.urllib.parse.unquote(address.split("prefix=")[1].split("&")[0])
            found = [{"name": name} for name in self.objects if name.startswith(start)]
            body = json.dumps({"items": found} if found else {}).encode()
        else:
            body = self.objects[look.urllib.parse.unquote(address.split("/o/")[1].split("?")[0])]
        return Answer(body)


class Answer:
    def __init__(self, body): self.body = body
    def read(self, *_): return self.body
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *_): pass


def folder(root: Path) -> Path:
    for name, data in PAGES.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def blind(path, form):
    return look.NO_ANSWER


def second(cloud, clock):
    return runner.SecondPlace("the-bucket", "projects/p/locations/l/jobs/site-look", token=lambda: "a token", open_=cloud.open, clock=clock, nap=clock.nap)


def job_that_sees(cloud, host):
    clock = Clock()
    return lambda: look.second_look(look.Notes("the-bucket", lambda: "its own token", cloud.open),
                                    look=lambda asked: look.verdict(asked, ask=lambda path, form: host.get(path) if isinstance(host, dict) else host, clock=clock, nap=clock.nap))


def test_a_site_that_answers_never_starts_the_job(tmp_path):
    """Right or wrong: one answer of any kind is enough to decide here."""
    clock, asked = Clock(), []
    for host, result in ((PAGES, True), ({**PAGES, "index.html": b"old"}, False), ({}, False)):
        assert runner.live_equals(folder(tmp_path / "s"), None, elsewhere=asked.append, ask=lambda path, form: host.get(path), clock=clock, nap=clock.nap) is result
    assert asked == []


@pytest.mark.parametrize("host, says", [(PAGES, True), ({**PAGES, "2026-12-20/index.html": b"half of it"}, False)])
def test_when_github_is_blind_the_job_decides(tmp_path, host, says):
    cloud, clock = Cloud(), Clock()
    cloud.job = job_that_sees(cloud, host)
    assert runner.live_equals(folder(tmp_path / "s"), None, elsewhere=second(cloud, clock), ask=blind, clock=clock, nap=clock.nap) is says


def test_when_neither_place_gets_an_answer_nothing_is_said_about_the_page(tmp_path):
    clock = Clock()
    both_blind, never_started = Cloud(), Cloud()
    both_blind.job = job_that_sees(both_blind, look.NO_ANSWER)
    for cloud in (both_blind, never_started):
        with pytest.raises(Unseen):
            runner.live_equals(folder(tmp_path / "s"), None, elsewhere=second(cloud, clock), ask=blind, clock=clock, nap=clock.nap)


def test_a_fault_on_the_way_to_the_job_is_not_a_word_about_the_site():
    def refused(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "no", {}, None)
    clock = Clock()
    assert runner.SecondPlace("b", "j", token=lambda: "t", open_=refused, clock=clock, nap=clock.nap)({("index.html", "identity"): ("x", 1)}) == "no answer"


def test_a_host_that_falls_silent_while_it_is_asked_is_no_answer(tmp_path):
    clock, left = Clock(), [4]

    def ask(path, form):
        left[0] -= 1
        return PAGES.get(path) if left[0] >= 0 else look.NO_ANSWER
    asked = look.checks({path: look.fingerprint(body) for path, body in PAGES.items()}, PAGES)
    assert look.verdict(asked, ask=ask, clock=clock, nap=clock.nap) == "no answer"


def test_a_wrong_file_is_a_word_about_the_page_also_when_the_host_is_silent_on_another(tmp_path):
    clock = Clock()
    asked = look.checks({path: look.fingerprint(body) for path, body in PAGES.items()}, PAGES)
    host = {**PAGES, "2026-12-20/index.html": b"half of it", "a/page.0123456789.css": look.NO_ANSWER}
    assert look.compared(asked, ask=lambda path, form: host[path], clock=clock, nap=clock.nap) == "not equal"


def test_without_a_second_place_a_host_that_stays_silent_says_nothing_about_the_page(tmp_path):
    """The upload may be right: it is not taken back for that. A silence that ends in time is waited for."""
    clock = Clock()
    with pytest.raises(Unseen):
        runner.live_equals(folder(tmp_path / "s"), None, ask=blind, clock=clock, nap=clock.nap)
    assert clock.t > look.OLD_COPY_WAIT
    clock = Clock()
    assert runner.live_equals(folder(tmp_path / "s"), None, ask=lambda path, form: PAGES.get(path) if clock.t > 200 else look.NO_ANSWER, clock=clock, nap=clock.nap)


def test_a_host_that_gives_no_answer_is_asked_less_often():
    clock, asked = Clock(), []
    look.compared({("index.html", "identity"): ("x", 1)}, ask=lambda path, form: asked.append(path) or look.NO_ANSWER, clock=clock, nap=clock.nap)
    assert len(asked) <= look.OLD_COPY_WAIT / look.QUIET_NAP + 2


def test_a_path_that_should_be_gone_needs_an_answer_that_it_is():
    """No answer at all isn't proof that a page is gone."""
    clock = Clock()
    assert look.compared(look.checks({}, [], ["old/index.html"]), ask=lambda path, form: None, clock=clock, nap=clock.nap) == "equal"
    assert look.compared(look.checks({}, [], ["old/index.html"]), ask=blind, clock=clock, nap=clock.nap) == "no answer"


def test_one_missed_look_into_the_bucket_does_not_throw_the_word_away(tmp_path):
    cloud, clock = Cloud(), Clock()
    cloud.job = job_that_sees(cloud, PAGES)
    place = second(cloud, clock)
    start = place.open
    place.open = lambda request, timeout: (start(request, timeout), setattr(cloud, "stumbles", 2))[0]
    assert place(look.checks({path: look.fingerprint(body) for path, body in PAGES.items()}, PAGES)) == "equal" and cloud.stumbles == 0


def test_a_word_that_is_not_one_of_the_three_is_no_answer():
    cloud, clock = Cloud(), Clock()
    cloud.job = lambda: cloud.objects.update({"word/" + name.removeprefix("ask/"): b"equal, more or less" for name in list(cloud.objects)})
    assert second(cloud, clock)({("index.html", "identity"): ("x", 1)}) == "no answer"


def test_the_job_answers_the_newest_list_once_and_prints_no_path(capsys):
    cloud = Cloud()
    hidden = "0123456789abcdef0123456789abcdef/index.html"
    asked = look.packed(look.checks({hidden: look.fingerprint(b"x")}, [hidden]))
    cloud.objects |= {"ask/" + "0" * 16: b"an old list that nobody waits for", "ask/" + "a" * 16: asked, "ask/not an id": b"[]"}
    see = job_that_sees(cloud, {hidden: b"x"})
    see(), see()
    assert cloud.objects["word/" + "a" * 16] == b"equal" and "word/" + "0" * 16 not in cloud.objects
    assert capsys.readouterr().out == "3 checks: equal\nnothing to look at\n"


def test_two_starts_of_the_job_for_one_list_do_no_harm():
    cloud = Cloud()
    cloud.objects["ask/" + "a" * 16] = look.packed({("index.html", "identity"): ("x", 1)})

    def slow(asked):
        cloud.objects["word/" + "a" * 16] = b"equal"   # the other start was faster
        return "equal"
    assert look.second_look(look.Notes("the-bucket", lambda: "t", cloud.open), look=slow) == 0


def test_a_list_comes_back_from_the_bucket_as_it_went_and_another_versions_list_gets_no_word():
    asked = look.checks({"index.html": "f" * 64}, ["index.html"], ["old/index.html"], 3)
    text = look.packed(asked)
    assert look.unpacked(text) == asked and look.unpacked(text.replace(look.VERSION.encode(), b"0" * 64)) is None


@pytest.mark.parametrize("fault, body", [
    (urllib.error.HTTPError("u", 404, "no", {}, None), None), (urllib.error.HTTPError("u", 503, "later", {}, None), None),
    (urllib.error.URLError(TimeoutError()), look.NO_ANSWER), (TimeoutError(), look.NO_ANSWER), (ConnectionResetError(), look.NO_ANSWER),
    (look.http.client.IncompleteRead(b"half"), look.NO_ANSWER),
    # the host's test of its visitors, whatever its status, and its word that we ask too much: neither is about the file
    (urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(TEST_PAGE)), look.NO_ANSWER), (urllib.error.HTTPError("u", 503, "no", {}, io.BytesIO(TEST_PAGE)), look.NO_ANSWER),
    (urllib.error.HTTPError("u", 403, "no", {"Content-Encoding": "gzip"}, io.BytesIO(gzip.compress(TEST_PAGE))), look.NO_ANSWER),
    (urllib.error.HTTPError("u", 429, "slower", {}, None), look.NO_ANSWER),
    # a plain 403 is what a broken folder of ours gives too
    (urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b"Forbidden")), None)])
def test_a_refusal_is_an_answer_and_a_dead_line_is_none(monkeypatch, fault, body):
    def open_(request, timeout):
        raise fault
    monkeypatch.setattr(look._OPEN, "open", open_)
    monkeypatch.setattr(look.time, "sleep", lambda seconds: None)
    assert look.ask("index.html", "identity") is body


@pytest.mark.parametrize("packing, packed", [("identity", TEST_PAGE), ("gzip", gzip.compress(TEST_PAGE))])
def test_the_host_s_test_of_its_visitors_is_no_answer_when_it_comes_as_a_page(monkeypatch, packing, packed):
    reply = Answer(packed)
    reply.status, reply.headers = 200, {"Content-Encoding": packing}
    monkeypatch.setattr(look._OPEN, "open", lambda request, timeout: reply)
    monkeypatch.setattr(look.time, "sleep", lambda seconds: None)
    assert look.ask("index.html", packing) is look.NO_ANSWER


def test_silence_is_three_paths_asked_three_times():
    asked = []
    pages = {(path, "identity"): ("x", 1) for path in ("index.html", "b", "a", "c")}
    assert look.silent(pages, ask=lambda path, form: asked.append(path) or look.NO_ANSWER)
    assert asked == ["index.html", "a", "b"] * 3


@pytest.mark.parametrize("place, blind_here, exits, says", [
    (True, True, [3], None), (True, False, [3, 3, 3], False), (False, True, [3, 3, 3], None), (True, True, [1], False), (True, True, [0], True), (True, False, [3, 0], True)])
def test_the_fronts_own_check_is_left_out_only_when_this_machine_is_blind(tmp_path, monkeypatch, place, blind_here, exits, says):
    left = list(exits)
    monkeypatch.setattr(runner, "run", lambda *words, **more: subprocess.CompletedProcess(words, left.pop(0), "", ""))
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(look, "silent", lambda asked: blind_here)
    world = object.__new__(runner.RunnerWorld)
    monkeypatch.setattr(world, "elsewhere", lambda: object() if place else None, raising=False)
    assert world.check_front(runner.Built(tmp_path / "out/PAGE", "PAGE", "s"), tmp_path / "front") is says and left == []


def test_a_check_that_met_the_host_s_test_says_nothing_though_the_host_answers_again(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "run", lambda *words, **more: subprocess.CompletedProcess(words, 3, "live=unsure | the host tests its visitors", ""))
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(look, "silent", lambda asked: False)
    world = object.__new__(runner.RunnerWorld)
    monkeypatch.setattr(world, "elsewhere", lambda: None, raising=False)
    assert world.check_front(runner.Built(tmp_path / "out/PAGE", "PAGE", "s"), tmp_path / "front") is None


def test_the_night_says_which_place_saw_the_site(tmp_path, monkeypatch):
    clock, cloud = Clock(), Cloud()
    cloud.job = job_that_sees(cloud, PAGES)
    world = object.__new__(runner.RunnerWorld)
    monkeypatch.setattr(world, "elsewhere", lambda: second(cloud, clock), raising=False)
    monkeypatch.setattr(look, "verdict", lambda asked, **more: "equal")
    assert world.live_equals(folder(tmp_path / "s"), None) and world.checked_from == "GitHub"
    monkeypatch.undo()
    monkeypatch.setattr(world, "elsewhere", lambda: lambda asked: "equal", raising=False)
    monkeypatch.setattr(look, "verdict", lambda asked, **more: "no answer")
    assert world.live_equals(folder(tmp_path / "s"), None) and world.checked_from == "Google Cloud"


def test_the_file_of_the_job_needs_nothing_but_python(tmp_path):
    """The image holds this one file."""
    (tmp_path / "look.py").write_bytes((ROOT / "src/site_publish/look.py").read_bytes())
    done = subprocess.run(["python3", "-I", str(tmp_path / "look.py")], capture_output=True, text=True, env={}, cwd=tmp_path)
    assert (done.returncode, done.stdout.strip()) == (1, "failed KeyError")   # only its bucket's name is missing


def test_the_second_place_is_used_only_with_its_switch(monkeypatch):
    world = runner.RunnerWorld()
    monkeypatch.setenv("SITE_LOOK_BUCKET", "gs://the-bucket")
    monkeypatch.setenv("SITE_LOOK_JOB", "projects/p/locations/l/jobs/site-look")
    assert world.elsewhere() is None
    monkeypatch.setenv("SITE_SECOND_LOOK", "on")
    place = world.elsewhere()
    assert (place.notes.bucket, place.job) == ("the-bucket", "projects/p/locations/l/jobs/site-look")


def test_each_account_has_the_roles_that_its_calls_need_and_no_other():
    """The job reads lists and writes words in its own bucket. The publisher does the reverse, and starts the job."""
    grants = [part.split("\n}")[0] for part in TERRAFORM.split("resource ")[1:] if "_iam_member" in part.split("{")[0]]
    held = {(who, re.search(r'"(roles/[^"]+)"', grant)[1]) for grant in grants for who in ("site_look", "site_publish") if f"google_service_account.{who}.email" in grant}
    storage = ["roles/storage.objectViewer", "roles/storage.objectCreator"]
    assert held == {(who, role) for who in ("site_look", "site_publish") for role in storage} | {("site_publish", "roles/run.invoker")}
    assert all("google_storage_bucket.site_look.name" in grant or "google_cloud_run_v2_job.site_look.name" in grant for grant in grants)
    assert "site_kept" not in TERRAFORM and "google_project_iam" not in TERRAFORM and "google_service_account.clock" not in TERRAFORM
