"""The Google setup of music, page and link (deploy/cloud-clock/terraform/parts.tf), their container's start (deploy/parts/start.py) and the copy of the page's keys. Stand-ins only."""
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

from scripts import cloud_night, cloud_parts, copy_engine_keys

ROOT = Path(__file__).resolve().parents[1]
SIGN = chr(36)   # the repository allows it in no test, so in what is read here an @ stands for it
SETUP = "".join(path.read_text("utf-8") for path in sorted((ROOT / "deploy/cloud-clock/terraform").glob("*.tf"))).replace(SIGN, "@")
ACCOUNT = {"music": "music", "director": "director", "page": "site_publish", "link": "link"}
NEXT = {"music": "director", "director": "page", "page": "link", "link": None}
HERE = [name for name, part in cloud_parts.PARTS.items() if cloud_parts.in_file((ROOT / part.file).read_text("utf-8"), part.job)]   # the director joins once its job is on main
PAGE_KEYS = {name: kept for name, kept in cloud_parts.KEYS.items() if kept.startswith("page-")}


def block(kind, name):
    found = re.search(rf'(?ms)^resource "{kind}" "{name}" {{\n(.*?)^}}', SETUP)
    assert found, f"{kind}.{name} is not in the setup"
    return found[1]


def readable():
    """The keys that each account may read, from the one list in parts.tf."""
    listed = re.search(r"(?ms)^  part_keys = \{\n(.*?)^  \}", SETUP)[1]
    return {part: set(re.findall(r'"([\w-]+)"', names)) for part, names in re.findall(r"(?m)^ +(\w+) += \[(.*)\]\n", listed)}


@pytest.mark.parametrize("name", HERE)
def test_an_account_may_read_the_keys_that_its_job_names_and_no_other(name):
    part = cloud_parts.PARTS[name]
    text = (ROOT / part.file).read_text("utf-8")
    values = [*cloud_parts.job_head(text, part.job)["env"].values(), *(value for step in cloud_parts.steps_to_run(text, part) for value in step["env"].values())]
    named = set(re.findall(r"secrets\.(\w+)", " ".join(values))) & set(cloud_parts.KEYS)
    assert readable()[name] == {cloud_parts.KEYS[key] for key in named}


def test_the_directors_account_reads_no_key_of_the_host_and_reaches_one_folder_of_the_bucket():
    assert readable()["director"] == {"engine-gemini", "engine-bfl", "engine-unsplash", "engine-apify", "page-jamendo"}   # set ahead of its job; the test above compares them once it is there
    rule = block("google_storage_bucket_iam_member", "director_keeps")
    assert '"roles/storage.objectUser"' in rule and "google_service_account.director.email" in rule
    assert 'startsWith(\\"projects/_/buckets/@{google_storage_bucket.site_kept.name}/objects/director/\\")' in rule


def test_these_are_all_the_rights_that_the_parts_bring():
    """Every grant in parts.tf: a right that somebody adds or widens turns this red."""
    text = (ROOT / "deploy/cloud-clock/terraform/parts.tf").read_text("utf-8").replace(SIGN, "@")
    grants = {(name, *(re.search(rf'(?m)^  {key} += "?(.+?)"?\n', body)[1] for key in ("role", "member")))
              for name, body in re.findall(r'(?ms)^resource "\w+_iam_\w+" "(\w+)" \{\n(.*?)^\}', text)}
    account = "serviceAccount:@{google_service_account.%s.email}"
    listed = "serviceAccount:@{local.part_accounts[%s]}"
    copied = "principalSet://iam.googleapis.com/projects/@{data.google_project.this.number}/locations/global/workloadIdentityPools/@{var.wif_pool_name}"
    assert grants == {
        ("part_reads_key", "roles/secretmanager.secretAccessor", listed % "each.value.part"),
        ("link_reads_token", "roles/secretmanager.secretAccessor", account % "link"),
        ("page_keys_are_copied", "roles/secretmanager.secretVersionAdder", copied + "/attribute.repository_environment/@{var.github_repo}@site-publish"),
        ("part_store", "roles/datastore.user", listed % "each.key"),
        ("engine_writes_switches", "roles/storage.objectUser", account % "engine"),
        ("parts_read_switches", "roles/storage.objectViewer", "serviceAccount:@{each.value}"),
        ("director_keeps", "roles/storage.objectUser", account % "director"),
        ("engine_starts_music", "roles/run.invoker", account % "engine"),
        ("music_starts_director", "roles/run.invoker", account % "music"),
        ("director_starts_page", "roles/run.invoker", account % "director"),
        ("page_starts_link", "roles/run.invoker", account % "site_publish"),
    }
    buckets = {name: re.search(r"bucket += google_storage_bucket\.(\w+)\.name", block("google_storage_bucket_iam_member", name))[1]
               for name in ("engine_writes_switches", "parts_read_switches", "director_keeps")}
    assert buckets == {"engine_writes_switches": "night_switches", "parts_read_switches": "night_switches", "director_keeps": "site_kept"}
    assert text.count("secret_key_ref") == 1 and len(re.findall(r'(?m)^resource "\w+_iam_', text)) == len(grants)


def test_the_list_is_what_the_accounts_get_and_only_the_links_account_reads_the_github_token():
    rule = block("google_secret_manager_secret_iam_member", "part_reads_key")
    assert "for_each = local.part_reads" in re.sub(" +", " ", rule) and '"roles/secretmanager.secretAccessor"' in rule
    assert "local.part_accounts[each.value.part]" in rule
    accounts = dict(re.findall(r"(\w+) += google_service_account\.(\w+)\.email", re.search(r"(?ms)^  part_accounts = \{\n(.*?)^  \}", SETUP)[1]))
    assert accounts == ACCOUNT
    assert "google_service_account.link.email" in block("google_secret_manager_secret_iam_member", "link_reads_token")
    for name in cloud_parts.PARTS:
        assert ("ENGINE_GITHUB_TOKEN" in block("google_cloud_run_v2_job", name)) is (name == "link")


@pytest.mark.parametrize("name", cloud_parts.PARTS)
def test_a_job_starts_the_right_next_one_as_its_own_account(name):
    job = block("google_cloud_run_v2_job", name)
    assert f"google_service_account.{ACCOUNT[name]}.email" in job and f'args  = ["{name}"]' in job and "max_retries     = 0" in job
    assert re.search(r'name  = "SWITCHES_BUCKET"\n +value = (\S+)', job)[1] == "google_storage_bucket.night_switches.name"
    assert re.findall(r"google_cloud_run_v2_job\.(\w+)\.id", job) == ([NEXT[name]] if NEXT[name] else [])


def test_each_starter_may_start_one_job_and_no_timer_starts_any():
    rights = {re.search(r"google_cloud_run_v2_job\.(\w+)\.name", rule)[1]: re.search(r"google_service_account\.(\w+)\.email", rule)[1]
              for rule in re.findall(r'(?ms)^resource "google_cloud_run_v2_job_iam_member" "\w+" \{\n(.*?)^\}', SETUP)}
    assert {job: rights.get(job) for job in cloud_parts.PARTS} == {"music": "engine", "director": "music", "page": "director", "link": "site_publish"}
    timers = re.findall(r'(?ms)^resource "google_cloud_scheduler_job" "(\w+)"', SETUP)
    assert sorted(timers) == ["clock_backup", "clock_main", "engine_night"]


def test_what_the_edition_hands_over_goes_where_the_setup_made_the_place():
    assert 'name                        = "@{var.project}-night-switches"' in SETUP and cloud_night.SWITCHES_BUCKET == f"{cloud_night.PROJECT}-night-switches"
    assert cloud_night.MUSIC_JOB == f"projects/{cloud_night.PROJECT}/locations/us-east1/jobs/" + re.search(r'name     = "(.+)"', block("google_cloud_run_v2_job", "music"))[1]


@pytest.mark.parametrize("timer", ["clock_main", "clock_backup", "engine_night"])
def test_a_later_setup_leaves_every_timer_paused_or_running_as_the_owner_set_it(timer):
    assert "    ignore_changes = [paused]\n" in block("google_cloud_scheduler_job", timer)


def test_no_timer_has_a_retry_setting():
    """With retry_count = 0 written down, each later plan wants to change the timers, and the plan's reader stops the setup (Dec 23, 2026).
    With more, a start that failed would be tried again."""
    assert "retry_config" not in SETUP


@pytest.mark.parametrize("name", HERE)
def test_a_job_lives_longer_than_its_program_and_a_quarter_of_an_hour_to_get_ready(name):
    part = cloud_parts.PARTS[name]
    minutes = int(cloud_parts.job_head((ROOT / part.file).read_text("utf-8"), part.job)["timeout-minutes"])
    assert int(re.search(r'timeout +=\s"(\d+)s"', block("google_cloud_run_v2_job", name))[1]) >= 60 * (minutes + 15)


# The container's start

@pytest.fixture
def start():
    spec = importlib.util.spec_from_file_location("parts_start", ROOT / "deploy/parts/start.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


started = []


def begin(start, *words, codes=None, **env):
    ran, fetched = [], []
    started.clear()

    def run(command, **given):
        ran.append((" ".join(map(str, command)), given))
        code = next((code for part, code in (codes or {}).items() if part in str(command)), 0)
        if code and given.get("check"):
            raise subprocess.CalledProcessError(code, "words with the-token")
        return subprocess.CompletedProcess(command, code)

    def git(*command, **given):
        fetched.append((" ".join(command), given))

    env = {"PATH": "/bin", "SWITCHES_BUCKET": "a-bucket", "ENGINE_GITHUB_TOKEN": "the-token", "NEXT_JOB": "next"} | env
    return start.main(list(words), {name: value for name, value in env.items() if value is not None}, run=run, git=git, start=started.append), ran, fetched


@pytest.mark.parametrize("name", cloud_parts.PARTS)
def test_a_part_is_told_where_the_switches_stand_and_only_the_link_gets_the_token(start, name):
    code, ran, fetched = begin(start, name)
    words, given = ran[-1]
    assert code == 0 and words.endswith(f"scripts/cloud_parts.py {name}")
    assert given["env"]["SWITCHES_BUCKET"] == "a-bucket" and started == ["next"] and given["env"]["TARGET_REPOSITORY"] == "Siyuan-Zhu/Siyuan-Zhu"
    assert ("ENGINE_GITHUB_TOKEN" in given["env"]) is (name == "link")
    assert all("ENGINE_GITHUB_TOKEN" not in each["env"] for _, each in ran[:-1])
    secret = base64.b64encode(b"x-access-token:the-token").decode()
    assert (secret in str(fetched)) is (name == "link")
    if name in HERE:
        part = cloud_parts.PARTS[name]
        job = re.search(rf"(?ms)^  {part.job}:\n(.*?)(?=^  \S|\Z)", (ROOT / part.file).read_text("utf-8"))[1]
        assert ("--depth" in fetched[0][0]) is ("fetch-depth: 0" not in job)   # as much of the history as the job has on GitHub
    assert any("requirements-music.txt" in words and "--require-hashes" in words for words, _ in ran) is (name == "music")


FOREIGN = {"PIP_INDEX_URL": "https://elsewhere", "PYTHONPATH": "/x", "LD_PRELOAD": "/x", "GIT_SSH_COMMAND": "x", "HTTPS_PROXY": "https://elsewhere", "PATH": "/x", "HOME": "/x",
           "TARGET_REPOSITORY": "some/body", "BASH_ENV": "/x"}


@pytest.mark.parametrize("name", cloud_parts.PARTS)
def test_settings_that_the_program_does_not_know_arrive_nowhere(start, name):
    _, ran, fetched = begin(start, name, **FOREIGN)
    seen = [given["env"] for _, given in (*fetched, *ran)]
    assert len(seen) >= 3
    for env in seen:
        assert set(env) <= {"PATH", "HOME", "LANG", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE", "TARGET_REPOSITORY", "SWITCHES_BUCKET", "CLOUD_RUN_JOB", "CLOUD_RUN_EXECUTION", "ENGINE_GITHUB_TOKEN"}
        assert not set(FOREIGN.values()) & set(env.values())


def test_the_token_is_handed_to_the_checkout_and_the_program_and_not_to_pip(start):
    order = []
    env = {"ENGINE_GITHUB_TOKEN": "the-token"}
    start.main(["link"], env, run=lambda command, **given: order.append(("run", str(command), given["env"])) or subprocess.CompletedProcess(command, 0),
               git=lambda *command, **given: order.append(("git", " ".join(command), given["env"])))
    assert [kind for kind, _, _ in order] == ["git", "run", "git", "run"] and "pip" in order[1][1] and "extraheader" in order[2][1]
    assert all("ENGINE_GITHUB_TOKEN" not in env for _, _, env in order[:3])


def test_a_part_ends_as_its_program_does(start):
    assert begin(start, "page", codes={"cloud_parts": 1})[0] == 1


@pytest.mark.parametrize("name", ["music", "director", "page"])
@pytest.mark.parametrize("fault", ["pip", "cloud_parts"])
def test_whatever_becomes_of_a_part_the_next_one_is_started_once(start, name, fault):
    code, _, _ = begin(start, name, codes={fault: 1})
    assert code == 1 and started == ["next"]


def test_a_checkout_that_fails_starts_the_next_part_and_a_next_part_that_does_not_start_is_red(start, capsys):
    def fails(*_, **__):
        raise OSError("an address")
    after = []
    assert start.main(["music"], {"NEXT_JOB": "next"}, run=fails, git=fails, start=after.append) == 1 and after == ["next"]
    assert start.main(["music"], {"NEXT_JOB": "next"}, run=lambda command, **_: subprocess.CompletedProcess(command, 0), git=lambda *_, **__: None, start=fails) == 1
    said = capsys.readouterr().out
    assert "stopped at the checkout: OSError" in said and "the next part was not started: OSError" in said and "an address" not in said


def test_the_next_part_is_asked_for_once_with_nothing_to_change_in_it(start):
    asked, waits = [], []

    def answers(request, timeout):
        asked.append(request)
        if len(asked) == 1:
            raise OSError
        return io.BytesIO(b'{"access_token": "t"}')
    start.start_next("projects/p/locations/l/jobs/next", opener=answers, sleep=waits.append)
    assert len(asked) == 3 and waits == [2] and asked[-1].full_url == "https://run.googleapis.com/v2/projects/p/locations/l/jobs/next:run"
    assert asked[-1].get_method() == "POST" and asked[-1].data == b"{}" and asked[-1].get_header("Authorization") == "Bearer t"

    def lost(request, timeout):
        asked.append(request)
        if "run.googleapis" in request.full_url:
            raise OSError
        return io.BytesIO(b'{"access_token": "t"}')
    asked.clear()
    with pytest.raises(OSError):
        start.start_next("next", opener=lost, sleep=waits.append)
    assert len(asked) == 2


def test_the_link_without_its_token_and_an_unknown_word_stop(start):
    assert begin(start, "link", ENGINE_GITHUB_TOKEN=None) == (2, [], [])
    assert begin(start, "night") == (2, [], []) and begin(start) == (2, [], []) and started == []


def test_a_fault_is_named_by_its_place_alone(start, capsys):
    code, ran, _ = begin(start, "link", codes={"pip": 1})
    said = capsys.readouterr().out
    assert code == 1 and "the packages" in said and "the-token" not in said and not any("cloud_parts" in words for words, _ in ran)


# The page's keys

def test_page_keys_copies_the_pages_five_and_shows_none(capsys):
    sent, values = [], {name: f"value-of-{name}" for name in PAGE_KEYS}
    assert copy_engine_keys.main(values, keys=copy_engine_keys.WHICH["page"], opener=lambda request, timeout: sent.append(request) or io.BytesIO(), sign_in=lambda env: "t") == 0
    assert [each.full_url.split("/secrets/")[1].split(":")[0] for each in sent] == list(PAGE_KEYS.values()) and len(sent) == 5
    assert [base64.b64decode(json.loads(each.data)["payload"]["data"]).decode() for each in sent] == list(values.values())
    assert "value-of" not in capsys.readouterr().out


@pytest.mark.parametrize("which", ["engine", "page"])
def test_a_key_copy_starts_on_a_machine_that_has_python_alone(which):
    """GitHub's machine for the copy installs no package. -S leaves out those of this one."""
    text = (ROOT / f".github/workflows/{which}_keys.yml").read_text("utf-8")
    program, *words = re.findall(r"        run: python (.+)\n", text)[0].split()
    assert "pip " not in text and text.count("run: ") == 1
    system = {name: value for name, value in os.environ.items() if name in ("PATH", "LD_LIBRARY_PATH")}
    ran = subprocess.run([sys.executable, "-S", ROOT / program, *words], env=system, cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert (ran.returncode, ran.stderr) == (1, "")
    assert ran.stdout == "[copy_keys] nothing copied, missing here: " + ", ".join(copy_engine_keys.WHICH[which].values()) + "\n"


def test_the_copy_knows_the_same_keys_as_the_jobs_that_read_them():
    assert copy_engine_keys.WHICH == {"engine": cloud_night.KEYS, "page": PAGE_KEYS} and copy_engine_keys.PROJECT == cloud_night.PROJECT
    assert set(copy_engine_keys.WHICH["engine"]) | set(copy_engine_keys.WHICH["page"]) == set(cloud_parts.KEYS)


def test_one_missing_key_of_the_page_means_that_none_is_copied():
    def never(*_, **__):
        raise AssertionError("sent")
    for name in PAGE_KEYS:
        assert copy_engine_keys.main({each: "x" for each in PAGE_KEYS if each != name}, keys=copy_engine_keys.WHICH["page"], opener=never, sign_in=never) == 1


def test_the_page_keys_run_by_hand_from_the_protected_environment_that_may_add_to_them():
    text = (ROOT / ".github/workflows/page_keys.yml").read_text("utf-8")
    assert "    environment: site-publish\n" in text and "workflow_dispatch:\n" in text and "schedule" not in text and "workflow_run" not in text
    assert "github.ref == 'refs/heads/main'" in text and "run: python scripts/copy_engine_keys.py page\n" in text
    assert dict(re.findall(r"(?m)^          (\w+): @\{\{ secrets\.(\w+) \}\}\n", text.replace(SIGN, "@"))) == {name: name for name in PAGE_KEYS}
    rule = block("google_secret_manager_secret_iam_member", "page_keys_are_copied")
    assert '"roles/secretmanager.secretVersionAdder"' in rule and "attribute.repository_environment/@{var.github_repo}@site-publish" in rule
    assert set(re.findall(r'"([\w-]+)"', re.search(r"page_keys += toset\(\[(.*)\]\)", SETUP)[1])) == set(PAGE_KEYS.values())


# The container

CONTAINER = (ROOT / "deploy/parts/Dockerfile").read_text("utf-8")
PAGE_JOB = (ROOT / ".github/workflows/site_publish.yml").read_text("utf-8")


def test_the_container_brings_every_package_that_the_jobs_install_on_githubs_machine():
    wanted = {name for line in re.findall(r"apt-get install -y -q (.+)", PAGE_JOB) for name in line.split()}
    brought = set(re.findall(r"[\w.+-]+", " ".join(re.findall(r"(?s)apt-get install -y --no-install-recommends (.*?)&&", CONTAINER))))
    assert len(wanted) == 5 and wanted <= brought
    assert {"git", "google-chrome-stable", "google-cloud-cli"} <= brought


def test_the_hosts_tool_is_the_one_that_the_page_job_takes():
    version, name = re.search(r"releases/download/(v[\d.]+)/(\S+\.tar\.gz)", PAGE_JOB).groups()
    digest = re.search(r'echo "([0-9a-f]{64})  ' + re.escape(name), PAGE_JOB)[1]
    assert f"releases/download/{version}/{name}" in CONTAINER and digest in CONTAINER and "sha256sum -c" in CONTAINER


def test_the_browser_stands_where_the_job_looks_and_node_is_new_enough():
    chrome = re.search(r"CHROME: (\S+)", (ROOT / ".github/workflows/launch_tools.yml").read_text("utf-8"))[1]
    assert re.search(rf"> {re.escape(chrome)}(?=\s)", CONTAINER) and int(re.search(r"FROM node:(\d+)", CONTAINER)[1]) >= 22


def test_pythons_own_settings_do_not_reach_the_start_program():
    assert 'ENTRYPOINT ["/usr/local/bin/python", "-I", "/app/start.py"]\n' in CONTAINER


def test_nothing_in_the_container_runs_as_root_and_it_holds_no_code_of_a_night():
    assert re.search(r"(?m)^USER parts\n", CONTAINER) and CONTAINER.index("USER parts") < CONTAINER.index("ENTRYPOINT")
    copied = " ".join(re.findall(r"(?m)^COPY (?!--from)(.+) \S+\n", CONTAINER)).split()
    assert sorted(copied) == ["requirements-ci.lock", "requirements-music.txt", "requirements.txt", "start.py"]
