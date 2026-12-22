"""The night in Google Cloud: the steps come from the nightly workflow file, the keys stay where they belong. Fakes only: no network, no store, no paid call."""
import base64
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import urllib.error

import pytest

from scripts import cloud_night, copy_engine_keys
from src import cloud_identity, state_store
from src.zeitgeist import owner_alert

ROOT = Path(__file__).resolve().parents[1]
TEXT = (ROOT / cloud_night.WORKFLOW).read_text("utf-8")
NOW = datetime(2030, 1, 2, 8, 47, 1, tzinfo=timezone.utc)
KEYS = {name: f"value-of-{name}" for name in cloud_night.KEYS}
SWITCHES = {"ZEITGEIST_WRITER_ENABLED": "true", "STATE_STORE_BACKEND": "firestore", "ZEITGEIST_LINKS": "1", "GCP_WIF_PROVIDER": "//iam/provider"}
START = {"SWITCHES": json.dumps(SWITCHES), "TARGET_REPOSITORY": "Siyuan-Zhu/Siyuan-Zhu", "PATH": "/bin", "HOME": "/home/engine", "CLOUD_RUN_EXECUTION": "zeitgeist-engine-x1",
         "CLOUD_RUN_JOB": "zeitgeist-engine", "RECOVERY_BUCKET": "a-bucket", "SOMETHING_ELSE": "stays out"}


def night(outcomes=None, words=("night",), env=START, publish="true", **more):
    """Runs the program with steps that only say how they end; gives its exit code and each step's script and env."""
    ran, kept = [], []

    def run(script, given, seconds):
        ran.append((script, given, seconds))
        if "refresh_daily_digest" in script:
            Path(given["GITHUB_OUTPUT"]).write_text(f"publish_required=false\npublish_required={publish}\n")
        return next((how for part, how in (outcomes or {}).items() if part in script), "success")

    code = cloud_night.main(list(words), env, run=run, now=NOW, keep=lambda *given: kept.append(given) or 1, keys=lambda: KEYS, **more)
    return code, ran, kept


def scripts_of(ran):
    return [re.findall(r"scripts/(\w+)\.py(?: --outcome (\w+))?", script)[-1:] for script, _, _ in ran]


def test_a_good_night_runs_the_jobs_steps_in_their_order():
    code, ran, kept = night()
    assert code == 0 and scripts_of(ran) == [[], [("refresh_daily_digest", "")], [("publish_readme", "")], [("complete_daily_outcome", "")], [("owner_alert_step", "success")]]
    ((paths, name, bucket),) = kept
    assert name == "20300102084701.tar.gz" and bucket == "a-bucket" and ".daily-outcomes/attempt.json" in paths and "data/publication_reconcile.json" in paths


def test_every_line_that_github_runs_is_run_word_for_word():
    _, ran, _ = night()
    for script, _, _ in ran:
        assert all(line.strip() in TEXT for line in script.splitlines())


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
    code, ran, kept = night(words=("check",))
    assert code == 0 and scripts_of(ran) == [[("probe_profile_readiness", "")]] and kept == []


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


def begin(start, word, env=None, **more):
    ran = []
    def run(words, **given):
        ran.append((words, given))
        return subprocess.CompletedProcess(words, 0)
    code = start.main([word], {"ENGINE_GITHUB_TOKEN": " the-token\n", "PATH": "/bin"} if env is None else env, run=run, checkout=lambda token, rehearsal: Path("/work/profile"),
                      variables=lambda token: dict(SWITCHES), **more)
    return code, ran


def test_the_container_hands_over_without_the_token(start):
    code, ran = begin(start, "night")
    words, given = ran[-1]
    assert code == 0 and words[1:] == ["scripts/cloud_night.py", "night"] and given["env"]["TARGET_REPOSITORY"] == "Siyuan-Zhu/Siyuan-Zhu"
    assert "the-token" not in str(given["env"]) and json.loads(given["env"]["SWITCHES"]) == SWITCHES


def test_a_rehearsal_has_a_store_and_a_name_of_its_own(start):
    from scripts.check_runtime_configuration import configuration_errors
    _, ran = begin(start, "rehearse")
    env = ran[-1][1]["env"]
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


def test_a_rehearsal_publishes_into_the_container_and_the_night_to_the_profile(start, tmp_path):
    called = []
    def git(*words, cwd=None, env=None):
        called.append((words, cwd))
    start.checkout("the-token", True, tmp_path, git)
    assert ("remote", "set-url", "origin", str(tmp_path / "published.git")) in [words for words, _ in called] and not any(words[0] == "config" for words, _ in called)
    called.clear()
    start.checkout("the-token", False, tmp_path, git)
    assert called[-1][0][0] == "config" and not any("set-url" in words for words, _ in called) and "the-token" not in str(called)


def test_the_job_is_made_paused_and_only_the_copy_may_add_a_key():
    made = (ROOT / "deploy/cloud-clock/terraform/engine.tf").read_text("utf-8")
    assert "  paused    = true\n" in made and "ignore_changes = [paused]" in made and set(re.findall(r'"(engine-(?:gemini|bfl|unsplash|apify))"', made)) == set(cloud_night.KEYS.values())
    assert made.count("roles/secretmanager.secretVersionAdder") == 1 and "@engine-keys" in made
    copy = (ROOT / ".github/workflows/engine_keys.yml").read_text("utf-8")
    assert "    environment: engine-keys\n" in copy and "workflow_dispatch:\n" in copy and "schedule" not in copy and "github.ref == 'refs/heads/main'" in copy

def test_past_nights_are_drawn_from_what_is_public_and_give_a_line_for_each_plan():
    from itertools import islice
    from scripts import draw_past_nights
    first = list(islice(draw_past_nights.lines(1), 3))
    assert first[0].startswith("letter shaping: ") and all(re.fullmatch(r"\d{4}-\d\d-\d\d S1_\w+ \w+ [0-9a-f]{16} [0-9a-f]{16}", line) for line in first[1:])
    assert draw_past_nights.main([]) == 2
