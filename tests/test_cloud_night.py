"""The night in Google Cloud: the steps come from the nightly workflow file, the keys stay where they belong. Fakes only: no network, no store, no paid call."""
import base64
from datetime import datetime, timedelta, timezone
import http.client
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time
from types import SimpleNamespace
import urllib.error

import pytest

from scripts import cloud_night, cloud_parts, copy_engine_keys
from src import cloud_identity, state_store
from src.zeitgeist import intake, owner_alert

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / cloud_night.WORKFLOW).read_text("utf-8")
NOW = datetime(2030, 1, 2, 8, 47, 1, tzinfo=timezone.utc)
KEYS = {name: f"value-of-{name}" for name in cloud_night.KEYS}
SWITCHES = {"ZEITGEIST_WRITER_ENABLED": "true", "STATE_STORE_BACKEND": "firestore", "ZEITGEIST_LINKS": "1", "GCP_WIF_PROVIDER": "//iam/provider"}
START = {"SWITCHES": json.dumps(SWITCHES), "TARGET_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu", "PATH": "/bin", "HOME": "/home/engine", "CLOUD_RUN_EXECUTION": "zeitgeist-engine-x1",
         "CLOUD_RUN_JOB": "zeitgeist-engine", "RECOVERY_BUCKET": "a-bucket", "SOMETHING_ELSE": "stays out"}


def night(outcomes=None, words=("night",), env=START, publish="true", hand_over=lambda *given: "", over=lambda *given: None, **more):
    """Runs the program with steps that only say how they end; gives its exit code and each step's script and env."""
    ran, kept = [], []

    def run(script, given, seconds):
        ran.append((script, given, seconds))
        if "refresh_daily_digest" in script:
            Path(given["GITHUB_OUTPUT"]).write_text(f"publish_required=false\npublish_required={publish}\n")
        return next((how for part, how in (outcomes or {}).items() if part in script), "success")

    code = cloud_night.main(list(words), env, run=run, now=NOW, keep=lambda *given: kept.append(given) or 1, keys=lambda: KEYS, hand_over=hand_over, over=over, **more)
    return code, ran, kept


def scripts_of(ran):
    return [re.findall(r"scripts/(\w+)\.py(?: --outcome (\w+))?", script)[-1:] for script, _, _ in ran]


def test_a_good_night_runs_the_jobs_steps_in_their_order(capsys):
    code, ran, kept = night()
    assert "[cloud_night] run 20300102084701 of zeitgeist-engine-x1" in capsys.readouterr().out
    assert code == 0 and scripts_of(ran) == [[], [("refresh_daily_digest", "")], [("publish_readme", "")], [("complete_daily_outcome", "")], [("owner_alert_step", "success")]]
    ((paths, name, bucket),) = kept
    assert name == "20300102084701.tar.gz" and bucket == "a-bucket" and ".daily-outcomes/attempt.json" in paths and "data/publication_reconcile.json" in paths


def test_every_block_that_github_runs_is_run_whole():
    job = TEXT[TEXT.index("\n  synthesize-pulse:"):]
    blocks = [re.sub(r"(?m)^ {10}", "", block) for block in re.findall(r"(?m)^        run: \|\n((?: {10}.*\n|\n)+)", job)]
    single = re.findall(r"(?m)^        run: (?!\|)(.+)", job)
    _, good, _ = night()
    _, bad, _ = night({"refresh_daily_digest": "failure"})
    ran = {script for script, _, _ in good + bad}
    wanted = {block for block in blocks + single if not block.startswith("pip install ")}
    bare = lambda texts: {"\n".join(line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")) for text in texts}
    assert bare(ran) == bare(wanted) and any("check_runtime_configuration.py --daily" in script for script in ran)


def test_an_edition_that_is_out_already_publishes_nothing():
    code, ran, _ = night(publish="false")
    assert code == 0 and "publish_readme" not in str(scripts_of(ran))
    assert next(env for script, env, _ in ran if "complete_daily" in script)["DAILY_PUBLISH_OUTCOME"] == "skipped"


@pytest.mark.parametrize("ending", ["failure", "cancelled"])
def test_a_night_that_fails_publishes_nothing_and_still_says_so(ending):
    code, ran, kept = night({"refresh_daily_digest": ending})
    assert code == 1 and scripts_of(ran)[-2:] == [[("complete_daily_outcome", "")], [("owner_alert_step", "failure")]] and len(kept) == 1
    said = next(env for script, env, _ in ran if "complete_daily" in script)
    assert (said["DAILY_DIGEST_OUTCOME"], said["DAILY_PUBLISH_OUTCOME"]) == (ending, "skipped")


def test_a_step_sees_the_machine_and_the_names_that_it_lists_and_nothing_else():
    _, ran, _ = night()
    for script, env, _ in ran:
        listed = {name for step in cloud_night.job_steps(TEXT, "synthesize-pulse") if step.get("run") == script for name in step["env"]}
        assert set(env) - listed == {"PATH", "HOME", "CLOUD_RUN_JOB", "CLOUD_RUN_EXECUTION", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_REF_NAME",
                                     "GITHUB_SHA", "GITHUB_EVENT_NAME", "GITHUB_OUTPUT", "GITHUB_WORKFLOW", "GITHUB_WORKFLOW_REF"}
    digest = next(env for script, env, _ in ran if "refresh_daily_digest" in script)
    assert {name: digest[name] for name in KEYS} == KEYS and digest["ZEITGEIST_LINKS"] == "1" and digest["ZEITGEIST_WHY"] == "0" and digest["ZEITGEIST_LIVE_LLM"] == "1"
    assert re.fullmatch(r"[a-f0-9]{64}", digest["SPEND_POLICY_SHA256"]) and digest["GCP_PROJECT_ID"] == "git-readme-features"
    assert all(value not in str(env) for script, env, _ in ran if "refresh_daily_digest" not in script for value in KEYS.values())


def test_the_books_see_an_edition_and_a_rehearsal_is_a_test():
    from src.spend.shadow import kind_of_run
    _, ran, _ = night()
    env = next(env for script, env, _ in ran if "publish_readme" in script)
    assert kind_of_run(env) == "edition" and f"name: {env['GITHUB_WORKFLOW']}\n" in TEXT
    rehearsal = START | {"TARGET_REPOSITORY": "Siyuan-Zhu/readme-live-sandbox", "SWITCHES": json.dumps(SWITCHES | {"FIRESTORE_COLLECTION_PREFIX": "staging_cloud_"})}
    _, ran, _ = night(env=rehearsal)
    assert {kind_of_run(env) for script, env, _ in ran if "refresh_daily_digest" in script or "publish_readme" in script} == {"test"}


def test_the_readiness_probe_lets_the_cloud_job_past_its_first_guard():
    from scripts.probe_profile_readiness import probe
    stages = []
    with pytest.raises(RuntimeError, match="Incomplete reviewed configuration"):
        probe({"GITHUB_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu", "CLOUD_RUN_JOB": "zeitgeist-engine"}, stage=stages.append)
    assert stages == ["owner_guard", "configuration"]
    with pytest.raises(RuntimeError, match="Owner manual dispatch required"):
        probe({"GITHUB_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu", "GITHUB_EVENT_NAME": "schedule"})


def test_the_check_runs_the_readiness_step_alone():
    from scripts.check_runtime_configuration import configuration_errors
    provider = "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/providers/g"
    code, ran, kept = night(words=("check",), env=START | {"SWITCHES": json.dumps(SWITCHES | {"GCP_WIF_PROVIDER": provider})})
    assert code == 0 and scripts_of(ran) == [[("probe_profile_readiness", "")]] and kept == []
    env = ran[-1][1]
    assert configuration_errors(env, daily=True, visitor=False) == [] and configuration_errors(env, daily=True, visitor=True) == ["PULSE_VOTE_SALT is required"]


def test_the_probe_with_the_checks_own_env_gets_past_the_configuration():
    from scripts.probe_profile_readiness import probe
    provider = "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/providers/g"
    _, ran, _ = night(words=("check",), env=START | {"SWITCHES": json.dumps(SWITCHES | {"GCP_WIF_PROVIDER": provider})})
    stages = []

    def stage(name):
        stages.append(name)
        if name == "policy_pin":
            raise KeyboardInterrupt   # what follows reads the real store
    with pytest.raises(KeyboardInterrupt):
        probe(ran[-1][1], stage=stage)
    assert stages == ["owner_guard", "configuration", "policy_pin"]


def test_a_rehearsal_that_made_no_edition_fails():
    assert night(words=("rehearse",))[0] == 0 and night(words=("rehearse",), publish="false")[0] == 1


def test_the_writer_switch_turns_the_night_off_before_a_key_is_read():
    def never():
        raise AssertionError("a key was read")
    env = START | {"SWITCHES": json.dumps(SWITCHES | {"ZEITGEIST_WRITER_ENABLED": "false"})}
    assert cloud_night.main(["night"], env, run=never, keys=never) == 0


@pytest.mark.parametrize("old, new", [
    ("if: always()", "if: github.actor == 'x'"),
    ("vars.ZEITGEIST_LINKS || '0'", "vars.ZEITGEIST_LINKS && '0'"),
    ("vars.ZEITGEIST_LINKS || '0'", "env.ZEITGEIST_LINKS || '0'"),
    ("secrets.BFL_API_KEY", "secrets.A_NEW_KEY"),
    ("        id: publish\n", "        id: publish\n        continue-on-error: true\n"),
    ("python3 scripts/publish_readme.py", "python3 scripts/publish_readme.py {{ github.actor }}"),
    ("  synthesize-pulse:", "  another-name:"),
])
def test_a_form_that_it_does_not_know_stops_before_the_first_step(tmp_path, monkeypatch, capsys, old, new):
    at = TEXT.index("  synthesize-pulse:")
    (tmp_path / cloud_night.WORKFLOW).parent.mkdir(parents=True)
    (tmp_path / cloud_night.WORKFLOW).write_text(TEXT[:at] + TEXT[at:].replace(old, new, 1))
    subprocess.run("git init -q . && git -c user.name=a -c user.email=a@example.com commit -q --allow-empty -m a", shell=True, cwd=tmp_path, check=True)
    monkeypatch.setattr(cloud_night, "ROOT", tmp_path)
    code, ran, _ = night()
    assert (code, ran) == (2, []) and "refused before the first step" in capsys.readouterr().out


def test_the_time_of_github_job_holds_and_the_last_steps_have_theirs():
    ticks = iter([0, 0, cloud_night.SECONDS + 100, cloud_night.SECONDS + 100, cloud_night.SECONDS + 100, cloud_night.SECONDS + 100, cloud_night.SECONDS + 100])
    _, ran, _ = night(clock=lambda: next(ticks))
    seconds = [each[2] for each in ran]
    assert seconds[0] == cloud_night.SECONDS and seconds[1] == 1 and set(seconds[2:]) == {cloud_night.LAST_STEPS}
    minutes = int(re.search(r"  synthesize-pulse:\n    timeout-minutes: (\d+)", TEXT)[1])
    assert cloud_night.SECONDS < minutes * 60


def test_a_step_that_takes_too_long_is_ended_and_the_first_failing_command_ends_a_step(tmp_path):
    env = {"PATH": "/usr/bin:/bin"}
    assert cloud_night.run_step("sleep 30", env, 1) == "cancelled"
    assert cloud_night.run_step(f"false\ntouch {tmp_path}/later\n", env, 10) == "failure" and not (tmp_path / "later").exists()
    assert cloud_night.run_step("true", env, 10) == "success"
    began = time.monotonic()
    assert cloud_night.run_step("sleep 30", env, 25, lost=lambda: True) == "lost" and time.monotonic() - began < 8


def test_nothing_that_a_step_started_works_on_after_the_step_was_ended(tmp_path):
    """An upload that ignores the first signal must not run beside the next one."""
    alive = tmp_path / "alive"
    script = f"(trap '' TERM; while true; do date +%s%N > {alive}; sleep 0.1; done) &\nsleep 30"
    assert cloud_night.run_step(script, {"PATH": "/usr/bin:/bin"}, 1) == "cancelled"
    last = alive.read_text()
    time.sleep(0.5)
    assert alive.read_text() == last


def test_the_recovery_files_go_into_the_bucket_as_one_file(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud_night, "ROOT", tmp_path)
    for name in (".daily-outcomes/attempt.json", ".publication-recovery/a/assets/plate.webp", "README.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name)
    sent = []
    paths = cloud_night.kept_paths(cloud_night.job_steps(TEXT, "synthesize-pulse"))
    assert cloud_night.keep(paths, "1.tar.gz", "b", opener=lambda request, timeout: sent.append(request) or io.BytesIO(), token=lambda: ("t", 60)) == 2
    with tarfile.open(fileobj=io.BytesIO(sent[0].data)) as tar:
        assert sorted(tar.getnames()) == [".daily-outcomes/attempt.json", ".publication-recovery/a/assets/plate.webp"]
    assert "/b/b/o?" in sent[0].full_url and "ifGenerationMatch=0" in sent[0].full_url


class Google:
    """The bucket and Cloud Run, as far as the hand-over asks them. refuse: the part of an address that is answered with that number."""

    def __init__(self, refuse=None):
        self.files, self.started, self.refuse = {}, [], refuse or {}

    def __call__(self, request, timeout):
        for part, number in self.refuse.items():
            if part in request.full_url:
                raise urllib.error.HTTPError(request.full_url, number, "", {}, None)
        assert request.get_header("Authorization") == "Bearer t" and request.get_method() == "POST"
        if request.full_url.startswith("https://run.googleapis.com/"):
            self.started.append((request.full_url, request.data))
            return io.BytesIO()
        bucket, name = re.fullmatch(r"https://storage\.googleapis\.com/upload/storage/v1/b/([\w-]+)/o\?uploadType=media(?:&ifGenerationMatch=0)?&name=(.+)", request.full_url).groups()
        assert bucket == "git-readme-features-night-switches"
        if "ifGenerationMatch=0" in request.full_url and name in self.files:
            raise urllib.error.HTTPError(request.full_url, 412, "", {}, None)
        self.files[name] = request.data
        return io.BytesIO()


def hand(google, now=NOW, switches=SWITCHES, start=True):
    return cloud_night.hand_over(switches, now, start, opener=google, token=lambda: ("t", 60))


def test_the_nights_switches_are_written_under_new_yorks_day_and_the_parts_read_them():
    google = Google()
    hand(google, datetime(2030, 1, 3, 3, 30, tzinfo=timezone.utc), start=False)   # half past ten on the evening of the second in New York
    assert list(google.files) == ["2030-01-02.json"] and google.started == []
    read = cloud_parts.tonights_switches(cloud_night.SWITCHES_BUCKET, NOW, token=lambda: ("t", 60), opener=lambda request, timeout: io.BytesIO(
        google.files[re.search(r"/o/(.+)\?alt=media", request.full_url)[1]]))
    assert read == SWITCHES
    hand(google, switches=SWITCHES | {"ZEITGEIST_LINKS": "0"}, start=False)
    assert json.loads(google.files["2030-01-02.json"])["ZEITGEIST_LINKS"] == "0"   # the newer one stands


def test_the_music_is_started_once_a_night_after_its_switches_are_there():
    google = Google()
    assert hand(google) == "the music is started"
    assert google.started == [("https://run.googleapis.com/v2/projects/git-readme-features/locations/us-east1/jobs/zeitgeist-music:run", b"{}")]
    assert hand(google) == "the music was started before" and len(google.started) == 1
    hand(google, NOW + timedelta(days=1))
    assert len(google.started) == 2


@pytest.mark.parametrize("refused, number", [("name=2030-01-02.json", 500), ("name=2030-01-02.started", 403), ("run.googleapis.com", 500)])
def test_a_start_that_fails_is_never_tried_twice_and_nothing_starts_without_its_switches(refused, number):
    google = Google({refused: number})
    with pytest.raises(urllib.error.HTTPError):
        hand(google)
    assert google.started == []
    if refused == "run.googleapis.com":   # the answer may have got lost after Google took the start
        google.refuse = {}
        assert hand(google) == "the music was started before" and google.started == []


@pytest.mark.parametrize("fault", [None, OSError])
def test_githubs_page_job_gets_a_sign_before_the_music_starts_and_a_lost_sign_stops_nothing(fault, capsys):
    google, signs = Google(), []

    def sign():
        signs.append(len(google.started))
        if fault:
            raise fault
    assert cloud_night.hand_over(SWITCHES, NOW, True, sign, opener=google, token=lambda: ("t", 60)) == "the music is started"
    assert signs == [0] and len(google.started) == 1 and ("no sign" in capsys.readouterr().out) is bool(fault)
    cloud_night.hand_over(SWITCHES, NOW, True, sign, opener=google, token=lambda: ("t", 60))
    cloud_night.hand_over(SWITCHES, NOW, False, sign, opener=google, token=lambda: ("t", 60))
    assert signs == [0]   # started before, or not at all: no part is at work because of this


def test_the_parts_are_off_until_the_owner_says_yes():
    assert cloud_night.START_PARTS is False


@pytest.mark.parametrize("on, outcomes, words, wanted", [
    (False, {}, ("night",), [False]), (True, {}, ("night",), [True]),
    (True, {"publish_readme": "failure"}, ("night",), [False]),   # the parts get their switches and no start
    (True, {}, ("rehearse",), []), (True, {}, ("check",), []),
])
def test_only_a_night_hands_over_and_only_one_whose_steps_all_ended_well_starts_the_music(monkeypatch, on, outcomes, words, wanted):
    monkeypatch.setattr(cloud_night, "START_PARTS", on)
    handed = []
    night(outcomes, words, hand_over=lambda switches, now, start, sign: handed.append((switches, now, start)) or "")
    assert handed == [(SWITCHES, NOW, start) for start in wanted]


def test_a_night_that_is_turned_off_hands_over_nothing():
    handed = []
    night(env=START | {"SWITCHES": "{}"}, hand_over=lambda *given: handed.append(given))
    assert handed == []


def test_a_hand_over_that_fails_leaves_the_edition_as_it_is(capsys):
    def broken(*_):
        raise urllib.error.HTTPError("https://an.address/with-a-name", 403, "", {}, None)
    code, ran, kept = night(hand_over=broken)
    said = capsys.readouterr().out
    assert code == 0 and len(kept) == 1 and "[cloud_night] the parts were not handed their night: HTTPError 403\n" in said and "an.address" not in said


def answers(given):
    return lambda request, timeout: io.BytesIO(json.dumps(given).encode())


def test_the_jobs_own_account_signs_in_to_the_store_and_the_alerts(monkeypatch):
    for name in ("ACTIONS_ID_TOKEN_REQUEST_URL", "FIRESTORE_ACCESS_TOKEN", "GCP_ACCESS_TOKEN", "GCP_SA_KEY", "FIREBASE_SERVICE_ACCOUNT", "ZEITGEIST_OFFLINE_DEMO"):
        monkeypatch.delenv(name, raising=False)
    asked = []
    monkeypatch.setattr(cloud_identity, "job_token", lambda: asked.append(1) or ("a-token", 3000.0))
    monkeypatch.setenv("CLOUD_RUN_JOB", "zeitgeist-engine")
    client = state_store._FirestoreRestClient("p")
    assert client._resolve_token() == client._resolve_token() == "a-token" and len(asked) == 1
    store = state_store.FirestoreStateStore(canonical_only=True)
    assert isinstance(store._get_client(), state_store._FirestoreRestClient)
    assert owner_alert.default_token({"CLOUD_RUN_JOB": "zeitgeist-engine"}) == "a-token"


def test_the_token_and_the_secrets_are_read_as_google_gives_them():
    assert cloud_identity.job_token(answers({"access_token": "t", "expires_in": 1200})) == ("t", 1200.0)
    assert cloud_identity.secret("p", "s", "t", answers({"payload": {"data": base64.b64encode(b"a key\n").decode()}})) == "a key\n"


def test_the_keys_are_copied_as_they_are_and_never_shown(capsys):
    sent = []
    values = KEYS | {"BFL_API_KEY": "ends-with-a-line\n"}
    assert copy_engine_keys.main(values, opener=lambda request, timeout: sent.append(request) or io.BytesIO(), sign_in=lambda env: "t") == 0
    assert [base64.b64decode(json.loads(each.data)["payload"]["data"]).decode() for each in sent] == list(values.values())
    assert [each.full_url.split("/secrets/")[1] for each in sent] == [f"{name}:addVersion" for name in cloud_night.KEYS.values()]
    said = capsys.readouterr().out
    assert said.count("copied") == 4 and not any(value.strip() in said for value in values.values())


def test_nothing_is_copied_when_a_key_is_missing_and_a_refusal_is_told_by_its_number(capsys):
    def never(*_, **__):
        raise AssertionError("sent")
    assert copy_engine_keys.main(KEYS | {"APIFY_TOKEN": " "}, opener=never, sign_in=never) == 1

    def refused(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "private words", {}, io.BytesIO(b"private words"))
    assert copy_engine_keys.main(KEYS, opener=refused, sign_in=lambda env: "t") == 1
    said = capsys.readouterr().out
    assert said.count("not copied, 403") == 4 and "private words" not in said


@pytest.fixture
def start(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "deploy/engine"))
    import start
    yield start
    sys.modules.pop("start", None)


def begin(start, word, env=None, codes=None, **more):
    ran = []
    def run(words, **given):
        ran.append((words, given))
        return subprocess.CompletedProcess(words, next((code for part, code in (codes or {}).items() if part in str(words)), 0))
    code = start.main([word], {"ENGINE_GITHUB_TOKEN": " the-token\n", "PATH": "/bin"} if env is None else env, run=run, checkout=lambda token, rehearsal: Path("/work/profile"),
                      variables=lambda token: dict(SWITCHES), **more)
    return code, ran


def test_the_container_hands_over_without_the_token(start):
    code, ran = begin(start, "night")
    words, given = ran[-1]
    assert code == 0 and words[1:] == ["scripts/cloud_night.py", "night"] and given["env"]["TARGET_REPOSITORY"] == "Siyuan-Zhu/Siyuan-Zhu"
    assert all("the-token" not in str(each["env"]) and "ENGINE_GITHUB_TOKEN" not in each["env"] for _, each in ran)
    assert json.loads(given["env"]["SWITCHES"]) == SWITCHES and begin(start, "night", codes={"cloud_night": 1})[0] == 1


def test_the_check_tries_the_right_to_write_without_writing(start, monkeypatch):
    asked = []
    monkeypatch.setattr(start, "git", lambda *words, **_: asked.append(words))
    begin(start, "check")
    assert asked == [("push", "--dry-run", "origin", "HEAD:refs/heads/main")]

    def refused(*_, **__):
        raise subprocess.CalledProcessError(128, "git")
    monkeypatch.setattr(start, "git", refused)
    code, ran = begin(start, "check")
    assert code == 1 and "cloud_night" not in str(ran)


def test_a_rehearsal_has_a_store_and_a_name_of_its_own(start):
    from scripts.check_runtime_configuration import configuration_errors
    _, ran = begin(start, "rehearse", now=NOW)
    (made, before), (words, given) = ran[-2:]
    assert made[1:] == ["scripts/prepare_cloud_rehearsal.py"] and words[1:] == ["scripts/cloud_night.py", "rehearse"]
    env = given["env"]
    assert before["env"]["FIRESTORE_COLLECTION_PREFIX"] == json.loads(env["SWITCHES"])["FIRESTORE_COLLECTION_PREFIX"] == "staging_cloud_20300102084701_"
    code, stopped = begin(start, "rehearse", codes={"prepare_cloud_rehearsal": 1})
    assert code == 1 and "cloud_night" not in str(stopped)
    switches = json.loads(env["SWITCHES"])
    assert env["TARGET_REPOSITORY"] != "Siyuan-Zhu/Siyuan-Zhu" and switches["FIRESTORE_COLLECTION_PREFIX"].startswith("staging_")
    named = {"GITHUB_REPOSITORY": env["TARGET_REPOSITORY"], "GCP_PROJECT_ID": "git-readme-features", "FIRESTORE_DATABASE_ID": "(default)", **switches,
             "GCP_WIF_PROVIDER": "//iam.googleapis.com/projects/1/locations/global/workloadIdentityPools/p/providers/g"}
    assert configuration_errors(named) == []


def test_a_fault_before_the_night_names_its_step_and_no_more(start, capsys):
    assert begin(start, "night", env={}) == (1, [])
    def private(token):
        raise ValueError("private words")
    assert start.main(["night"], {"ENGINE_GITHUB_TOKEN": "t"}, run=None, checkout=None, variables=private) == 1
    assert start.main(["publish"], {}) == 2
    said = capsys.readouterr().out
    assert "stopped at the token" in said and "stopped at the repository variables: ValueError" in said and "private words" not in said


def test_all_pages_of_the_variables_are_read(start):
    pages = {1: [{"name": f"V{n}", "value": str(n)} for n in range(30)], 2: [{"name": "LAST", "value": "x"}]}
    def opener(request, timeout):
        return io.BytesIO(json.dumps({"total_count": 31, "variables": pages[int(request.full_url[-1])]}).encode())
    found = start.variables("t", opener)
    assert len(found) == 31 and found["LAST"] == "x"


HEADER = "Authorization: Basic " + base64.b64encode(b"x-access-token:the-token").decode()


def test_only_the_clone_and_the_checkouts_own_settings_get_the_token(start, tmp_path):
    called = []
    def git(*words, cwd=None, env=None):
        called.append((words, env))
    start.checkout("the-token", True, tmp_path, git)
    assert [words[0] for words, env in called if HEADER in str(env)] == ["clone", "fetch"] and not any(HEADER in str(words) for words, _ in called)
    called.clear()
    start.checkout("the-token", False, tmp_path, git)
    assert [words[0] for words, env in called if HEADER in str(env)] == ["clone"] and called[-1][0] == ("config", "http.https://github.com/.extraheader", HEADER)


def sh(root, *words):
    return subprocess.run(["git", "-c", "user.name=a", "-c", "user.email=a@example.com", *words], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def profile(tmp_path):
    """A small repository: an edition of Jan 1, one of Jan 2, and a change of the code after it."""
    root = tmp_path / "github"
    (root / "assets/pulse").mkdir(parents=True)
    (root / "src").mkdir()
    sh(root, "init", "-q", "-b", "main")
    for day in ("2030-01-01", "2030-01-02"):
        (root / "assets/pulse_manifest.json").write_text(json.dumps({"date": day}))
        (root / f"assets/pulse/{day}.webp").write_text(day)
        (root / "README.md").write_text(day)
        sh(root, "add", "-A")
        sh(root, "commit", "-qm", day)
    (root / "src/engine.py").write_text("new")
    sh(root, "add", "-A")
    sh(root, "commit", "-qm", "code")
    return root


def test_a_rehearsals_checkout_publishes_into_the_container(start, tmp_path, profile):
    def git(*words, cwd=None, env=None):
        start_words = [str(profile) if str(word).startswith("https://github.com/") else word for word in words if word != "--unshallow"]
        subprocess.run(["git", *start_words], cwd=cwd, check=True, capture_output=True)
    home = start.checkout("the-token", True, tmp_path / "work", git)
    assert sh(home, "remote", "get-url", "origin") == str(tmp_path / "work/published.git") and sh(tmp_path / "work/published.git", "rev-parse", "main") == sh(profile, "rev-parse", "main")


def test_the_last_edition_goes_back_and_the_newest_code_stays(profile):
    from datetime import date
    from scripts import prepare_cloud_rehearsal as rehearsal
    assert rehearsal.night_before(profile, date(2030, 1, 3)) == 0 and sh(profile, "log", "-1", "--format=%s") == "code"
    assert rehearsal.night_before(profile, date(2030, 1, 2)) == 3
    assert json.loads((profile / "assets/pulse_manifest.json").read_text())["date"] == "2030-01-01" and (profile / "README.md").read_text() == "2030-01-01"
    assert not (profile / "assets/pulse/2030-01-02.webp").exists() and (profile / "src/engine.py").read_text() == "new" and sh(profile, "status", "--porcelain") == ""
    with pytest.raises(rehearsal.Refused):
        rehearsal.night_before(profile, date(2030, 1, 1))


def test_a_rehearsal_is_not_prepared_where_origin_is_a_public_place(profile, capsys):
    from scripts import prepare_cloud_rehearsal as rehearsal
    sh(profile, "remote", "add", "origin", "https://github.com/Siyuan-Zhu/Siyuan-Zhu")
    before = sh(profile, "rev-parse", "HEAD")
    assert rehearsal.main({"FIRESTORE_COLLECTION_PREFIX": "staging_cloud_20300102084701_"}, root=profile, now=NOW) == 1
    assert "origin is not a repository in this container" in capsys.readouterr().out and sh(profile, "rev-parse", "HEAD") == before


def record(spent="7.00", pictures="4.95", charge=None):
    """The month's record after two nights, as the guard keeps it: Gemini paid in cash, the other two from their credits."""
    def paid(provider, run, held, actual):
        known = {"status": "settled", "actual_gross_usd": actual, "billing_reference": "x"} if actual else {"status": "reserved"}
        return {"provider": provider, "execution_owner": run, "max_gross_usd": held, **known}
    held = [paid("gemini", "github-1-1", spent, spent), paid("bfl", "github-1-1", "0.05", "0.05"), paid("bfl", "github-2-1", "0.02", "0.02"),
            paid("apify", "github-2-1", "0.12", "0.10")] + ([paid("apify", "github-3-1", "0.12", None)] if charge else [])
    return {"cash_ceiling_usd": "30.00", "credit_only_providers": ["apify", "bfl"], "reservations": dict(enumerate(held)), "providers": {
        "gemini": {"credit_baseline_usd": "0"}, "bfl": {"credit_baseline_usd": "5.00", "remaining_credit_usd": pictures},
        "apify": {"credit_baseline_usd": "0.10", "remaining_credit_usd": "0.00"}}}   # a rehearsal needs nothing of it


@pytest.mark.parametrize("change, reason", [
    ({}, None),
    ({"spent": "24.60"}, None),             # eight nights and the rehearsal at 0.60: 5.40 of the 30.00
    ({"spent": "24.61"}, "the month has no room for it"),
    ({"pictures": "0.45"}, None),           # the same nine at 0.05, the dearest night so far
    ({"pictures": "0.44"}, "the credit at bfl could run out before the real nights are made"),
    ({"charge": True}, "a charge of an earlier night is still open"),
])
def test_a_rehearsal_is_refused_when_the_real_nights_could_fall_short(change, reason):
    from scripts import prepare_cloud_rehearsal as rehearsal
    assert rehearsal.shortage(record(**change), datetime(2026, 12, 23, 18, tzinfo=timezone.utc)) == reason


@pytest.mark.parametrize("words, said", [(("rehearse",), True), (("night",), False)])
def test_only_a_rehearsal_runs_on_stored_posts_and_it_says_what_that_leaves_out(capsys, words, said):
    code, ran, _ = night(words=words)
    assert code == 0 and all((env.get(intake.STORED_POSTS) == "1") is said for _, env, _ in ran)
    assert ("NOT covered: a live read of Instagram" in capsys.readouterr().out) is said


@pytest.mark.parametrize("store, wanted", [("staging_cloud_20300102084701_", True), ("staging_", False), ("", False)])
def test_a_real_night_reads_instagram_even_with_the_rehearsals_switch(store, wanted):
    assert intake.on_stored_posts({intake.STORED_POSTS: "1", "FIRESTORE_COLLECTION_PREFIX": store}) is wanted
    assert intake.on_stored_posts({"FIRESTORE_COLLECTION_PREFIX": store}) is False


def test_a_refused_rehearsal_changes_nothing(profile, capsys):
    from scripts import prepare_cloud_rehearsal as rehearsal
    place = profile.parent / "published.git"
    sh(profile.parent, "init", "--quiet", "--bare", str(place))
    sh(profile, "remote", "add", "origin", str(place))
    before = sh(profile, "rev-parse", "HEAD")
    assert rehearsal.main({"FIRESTORE_COLLECTION_PREFIX": "staging_cloud_20300102084701_"}, root=profile, now=NOW, ledger=lambda now: record(charge=True)) == 1
    assert "a charge of an earlier night is still open" in capsys.readouterr().out
    assert sh(profile, "rev-parse", "HEAD") == before and sh(place, "for-each-ref") == ""


class Pages(state_store.InMemoryStateStore):
    """The real store, as a rehearsal reads it."""
    collection_prefix = ""


def test_three_rehearsals_run_at_most_and_never_two_at_once(profile, monkeypatch, capsys):
    from scripts import prepare_cloud_rehearsal as rehearsal
    place = profile.parent / "published.git"
    sh(profile.parent, "init", "--quiet", "--bare", str(place))
    sh(profile, "remote", "add", "origin", str(place))
    monkeypatch.setattr(rehearsal, "fill", lambda root, store, real: 900)
    real = Pages()

    def begin(execution, minutes, store=real):
        env = {"FIRESTORE_COLLECTION_PREFIX": "staging_cloud_20300102084701_", "CLOUD_RUN_EXECUTION": execution}
        code = rehearsal.main(env, root=profile, now=NOW + timedelta(minutes=minutes), ledger=lambda now: record(), open_store=lambda prefix: store)
        return code, capsys.readouterr().out.strip().rpartition(", " if code == 0 else ": ")[2]
    assert begin("a", 0) == (0, "number 1 of 3")
    assert begin("b", 34) == (1, "another rehearsal is still at work")
    rehearsal.give_back(real, "a")
    assert begin("b", 34) == (0, "number 2 of 3")
    assert begin("c", 34 + 36) == (0, "number 3 of 3")   # the one before was killed and wrote no end
    rehearsal.give_back(real, "c")
    for later in (200, 60 * 24 * 40):
        assert begin("d", later) == (1, "3 rehearsals have run, and no more may")

    class Late(Pages):   # both looked before either wrote
        def create_run_record(self, name, document):
            super().create_run_record(name, {"execution": "the other one"})
            return super().create_run_record(name, document)
    assert begin("e", 0, Late()) == (1, "another rehearsal began at the same moment")

    class Silent(Pages):
        def load_run_record(self, name):
            raise OSError
    assert begin("f", 0, Silent()) == (1, "OSError")


def test_the_end_of_a_rehearsal_is_written_where_its_number_was_taken(monkeypatch):
    from scripts import night_turn
    real, opened = Pages(), []
    real.save_run_record("cloud_rehearsal:1", {"at": 1, "execution": "a"})
    monkeypatch.setattr(night_turn, "store_of", lambda switches: opened.append(switches) or real)
    cloud_night.rehearsal_over({"FIRESTORE_COLLECTION_PREFIX": "staging_cloud_20300102084701_", "FIRESTORE_DATABASE_ID": "other"}, "a")
    assert opened == [{"FIRESTORE_COLLECTION_PREFIX": "", "FIRESTORE_DATABASE_ID": "other"}] and real.load_run_record("cloud_rehearsal:1")["over"] is True


def test_a_rehearsal_says_when_it_is_over_and_a_night_does_not(capsys):
    said = []
    code, _, _ = night(words=("rehearse",), over=lambda switches, execution: said.append(execution))
    assert code == 0 and len(said) == 1

    def lost(*given):
        raise OSError
    assert night(words=("rehearse",), over=lost)[0] == 0 and "was not written: OSError" in capsys.readouterr().out
    night(words=("night",), over=lost)
    assert "was not written" not in capsys.readouterr().out


def test_the_rehearsals_store_makes_the_night_due_and_the_real_one_is_only_read(monkeypatch):
    from datetime import date, timedelta
    from scripts import migrate_release_state, prepare_cloud_rehearsal as rehearsal
    from scripts.refresh_daily_digest import publication_due
    from tests.test_owner_repair import FakeClient
    client = FakeClient()

    def write(given, collection, name, expected, desired):
        assert given is client and expected is None and (collection, name) not in client.docs
        client.docs[(collection, name)] = (desired, 0)
    monkeypatch.setattr(migrate_release_state, "_conditional_document_write", write)
    store = state_store.get_state_store(repo_root=ROOT, backend="firestore", firestore_client=client, collection_prefix="staging_cloud_20300102084701_")

    class Real:
        collection_prefix = ""
        def load_orbit_roster(self):
            return {"handles": {"kept": {}}}
        def load_calibration(self, name):
            return {"kept": name} if name != "orbit_realms" else None
        def _col(self, name):
            return name
        def _get_client(self):
            pages = [SimpleNamespace(id=name, to_dict=lambda name=name: {"date": name[:10], "items": {name: {}}}) for name in ("2030-01-01", "2030-01-01__002")]
            return SimpleNamespace(collection=lambda name: SimpleNamespace(stream=lambda: {"ingestion_cache": pages}[name]))
    written = rehearsal.fill(ROOT, store, Real())
    assert written == len(client.docs) > 6 and all(collection.startswith("staging_cloud_20300102084701_") for collection, _ in client.docs)
    assert client.docs[("staging_cloud_20300102084701_profile_state", "orbit_accounts")][0] == {"kept": "orbit_accounts"}
    posts = {name: page["items"] for (collection, name), (page, _) in client.docs.items() if collection.endswith("_ingestion_cache")}
    assert posts == {"2030-01-01": {"2030-01-01": {}}, "2030-01-01__002": {"2030-01-01__002": {}}}
    published = date.fromisoformat(json.loads((ROOT / "assets/pulse_manifest.json").read_text())["date"])
    assert publication_due(ROOT, store, published + timedelta(days=1)) is True and publication_due(ROOT, store, published) is False
    for name in ("", "staging_other_"):
        with pytest.raises(rehearsal.Refused):
            rehearsal.fill(ROOT, state_store.get_state_store(repo_root=ROOT, backend="firestore", firestore_client=client, collection_prefix=name), Real())


def test_the_job_is_made_paused_and_only_the_copy_may_add_a_key():
    made = (ROOT / "deploy/cloud-clock/terraform/engine.tf").read_text("utf-8")
    assert "  paused    = true\n" in made and "ignore_changes = [paused]" in made and set(re.findall(r'"(engine-(?:gemini|bfl|unsplash|apify))"', made)) == set(cloud_night.KEYS.values())
    assert re.findall(r'args = \["(\w+)"\]', made) == ["night"]
    assert sorted(re.findall(r'"(roles/[\w.]+)"', made)) == ["roles/datastore.user", "roles/logging.logWriter", "roles/run.jobsExecutorWithOverrides",
                                                            "roles/secretmanager.secretAccessor", "roles/secretmanager.secretAccessor",
                                                            "roles/secretmanager.secretVersionAdder", "roles/storage.objectCreator"]
    assert int(re.search(r'timeout +=? *"(\d+)s"', made)[1]) >= cloud_night.SECONDS + 300 + 300 + 5 * cloud_night.LAST_STEPS   # the checkout, the packages, the last steps
    assert made.count("roles/secretmanager.secretVersionAdder") == 1 and "@engine-keys" in made
    copy = (ROOT / ".github/workflows/engine_keys.yml").read_text("utf-8")
    assert "    environment: engine-keys\n" in copy and "workflow_dispatch:\n" in copy and "schedule" not in copy and "github.ref == 'refs/heads/main'" in copy

def test_past_nights_are_drawn_from_what_is_public_and_give_a_line_for_each_plan():
    from itertools import islice
    from scripts import draw_past_nights
    first = list(islice(draw_past_nights.lines(1), 3))
    assert first[0].startswith("letter shaping: ") and all(re.fullmatch(r"\d{4}-\d\d-\d\d S1_\w+ \w+ [0-9a-f]{16} [0-9a-f]{16}", line) for line in first[1:])
    assert draw_past_nights.main([]) == 2


@pytest.mark.parametrize("program, words", [(cloud_night, "night"), (cloud_night, "rehearse"), (cloud_night, "check"), (cloud_parts, "music"), (cloud_parts, "page"), (cloud_parts, "link")])
@pytest.mark.parametrize("fault", [urllib.error.HTTPError("an address", 404, "", {}, None), TimeoutError("an address"), http.client.IncompleteRead(b"half a key"), KeyError("payload"), TypeError("an address")])
def test_a_missing_key_or_a_silent_key_store_stops_before_the_first_step_and_says_no_more_than_that(capsys, monkeypatch, program, words, fault):
    asked, ran = [], []

    def secret(project, name, token):
        asked.append(name)
        raise fault
    monkeypatch.setattr(cloud_identity, "job_token", lambda: ("a-token", 0))
    monkeypatch.setattr(cloud_identity, "secret", secret)
    env = START | {"SWITCHES_BUCKET": "a-bucket", "ENGINE_GITHUB_TOKEN": "a-github-token"}
    switches = {"SITE_PUBLISH": "on", "LISTENING_LINK": "on"}
    more = {} if program is cloud_night else {"switches": lambda bucket, now: switches, "turn_of": lambda *given: None, "starts": lambda root: True}
    code = program.main([words], env, run=lambda *given: ran.append(given) or "success", now=NOW, **more)
    said = capsys.readouterr().out
    assert asked and (code, ran) == (2, []) and f"refused before the first step: {type(fault).__name__}" in said
    assert "an address" not in said and "half a key" not in said
