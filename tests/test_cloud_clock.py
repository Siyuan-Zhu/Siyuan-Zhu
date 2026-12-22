import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import URLError

import pytest

ROOT = Path(__file__).resolve().parents[1] / "deploy" / "cloud-clock"
sys.path.insert(0, str(ROOT))

import clock  # noqa: E402

TOKEN = "tok-SECRET-value-123"
NOW = datetime(2026, 12, 20, 9, 20, tzinfo=timezone.utc)  # 04:20 ET


class FakeHttp:
    def __init__(self, post_status=204, runs=None, get_status=200, error=None):
        self.calls = []
        self.post_status = post_status
        self.runs = runs or []
        self.get_status = get_status
        self.error = error

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers, body))
        if self.error:
            raise self.error
        if method == "GET":
            return self.get_status, json.dumps({"workflow_runs": self.runs}).encode()
        return self.post_status, b"response body with " + TOKEN.encode()

    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


def run(http, env=None):
    return clock.main(env=env or {}, read_secret=lambda project: TOKEN, http=http, now=NOW)


def test_dispatch_request_shape(capsys):
    http = FakeHttp()
    assert run(http) == 0
    (method, url, headers, body), = http.posts()
    assert url == (
        "https://api.github.com/repos/Siyuan-Zhu/Siyuan-Zhu/actions/workflows/"
        "daily_zeitgeist.yml/dispatches"
    )
    assert headers["Authorization"] == "Bearer " + TOKEN
    assert headers["Accept"] == "application/vnd.github+json"
    assert headers["X-GitHub-Api-Version"] == "2022-11-28"
    assert headers["User-Agent"] == "zeitgeist-clock"
    payload = json.loads(body)
    assert payload["ref"] == "main"
    assert payload["inputs"]["schedule_event_id"] == "cloud-clock-20261220T092000Z"
    assert capsys.readouterr().out == "dispatched 204\n"


def test_env_overrides_repo_and_workflow():
    http = FakeHttp()
    run(http, {"GITHUB_REPO": "a/b", "WORKFLOW": "w.yml"})
    assert http.posts()[0][1] == "https://api.github.com/repos/a/b/actions/workflows/w.yml/dispatches"


def test_project_passed_to_secret_reader():
    seen = []
    clock.main(env={"GOOGLE_CLOUD_PROJECT": "p1"}, read_secret=lambda p: seen.append(p) or TOKEN,
               http=FakeHttp(), now=NOW)
    assert seen == ["p1"]
    seen.clear()
    clock.main(env={}, read_secret=lambda p: seen.append(p) or TOKEN, http=FakeHttp(), now=NOW)
    assert seen == ["git-readme-features"]


@pytest.mark.parametrize("status", [401, 500])
def test_http_failure(status, capsys):
    assert run(FakeHttp(post_status=status)) == 1
    captured = capsys.readouterr()
    assert captured.out == f"failed {status}\n"
    assert TOKEN not in captured.out + captured.err


def test_url_error(capsys):
    assert run(FakeHttp(error=URLError("boom " + TOKEN))) == 1
    captured = capsys.readouterr()
    assert captured.out == "failed URLError\n"
    assert TOKEN not in captured.out + captured.err


def test_secret_read_failure_hides_token(capsys):
    def bad(project):
        raise PermissionError("denied " + TOKEN)

    assert clock.main(env={}, read_secret=bad, http=FakeHttp(), now=NOW) == 1
    captured = capsys.readouterr()
    assert captured.out == "failed PermissionError\n"
    assert TOKEN not in captured.out + captured.err


def test_success_path_hides_token(capsys):
    run(FakeHttp())
    captured = capsys.readouterr()
    assert TOKEN not in captured.out + captured.err


ONLY = {"ONLY_IF_NOT_STARTED": "1"}


def test_only_if_not_started_skips_when_run_exists(capsys):
    http = FakeHttp(runs=[{"created_at": "2026-12-20T08:47:09Z"}])
    assert run(http, ONLY) == 0
    assert http.posts() == []
    assert capsys.readouterr().out == "already started\n"
    get = http.calls[0]
    assert get[0] == "GET"
    assert "/workflows/daily_zeitgeist.yml/runs?" in get[1]
    assert "per_page=5" in get[1]
    assert "created=%3E%3D2026-12-20" in get[1] or "created=>=2026-12-20" in get[1]


def test_only_if_not_started_dispatches_when_none(capsys):
    http = FakeHttp(runs=[])
    assert run(http, ONLY) == 0
    assert len(http.posts()) == 1
    assert capsys.readouterr().out == "dispatched 204\n"


def test_runs_before_0345_et_do_not_count():
    # A readiness check at 03:30 ET (08:30 UTC) is a run of the same workflow and makes no edition.
    http = FakeHttp(runs=[{"created_at": "2026-12-20T08:30:00Z"}])
    assert run(http, ONLY) == 0
    assert len(http.posts()) == 1


# Terraform text checks
TF = {p.name: p.read_text() for p in (ROOT / "terraform").glob("*.tf")}
ALL_TF = "\n".join(TF.values())


def block(kind, type_, name):
    marker = f'{kind} "{type_}" "{name}" {{'
    start = ALL_TF.index(marker)
    depth, i = 0, start + len(marker) - 1
    for j in range(i, len(ALL_TF)):
        depth += {"{": 1, "}": -1}.get(ALL_TF[j], 0)
        if depth == 0:
            return ALL_TF[start : j + 1]
    raise AssertionError("unbalanced")


def test_bucket_is_locked_down():
    b = block("resource", "google_storage_bucket", "site_kept")
    assert 'name' in b and "git-readme-features-site-kept" in b
    assert "uniform_bucket_level_access = true" in b
    assert 'public_access_prevention    = "enforced"' in b or 'public_access_prevention = "enforced"' in b
    assert "enabled = true" in b
    assert "days_since_noncurrent_time = 30" in b


def test_no_secret_resource_created():
    assert 'resource "google_secret_manager_secret"' not in ALL_TF
    assert 'data "google_secret_manager_secret" ' in ALL_TF


def test_every_scheduler_uses_new_york():
    jobs = ALL_TF.count('resource "google_cloud_scheduler_job"')
    assert jobs == 3   # the clock's two and the engine's own, which is made paused
    assert ALL_TF.count('time_zone = "America/New_York"') == 3
    assert '"47 3 * * *"' in ALL_TF and '"20 4 * * *"' in ALL_TF
    assert "ONLY_IF_NOT_STARTED" in ALL_TF


def test_the_github_provider_keeps_its_four_attributes_and_condition_and_adds_the_environment_one():
    text = (Path(__file__).resolve().parents[1] / "deploy/cloud-clock/terraform/main.tf").read_text("utf-8")
    for line in ('"google.subject"', '"attribute.actor"', '"attribute.repository"', '"attribute.repository_owner"',
                 "assertion.repository_owner == 'Siyuan-Zhu'", "https://token.actions.githubusercontent.com"):
        assert line in text
    assert "prevent_destroy = true" in text and "import {" in text


def test_only_this_repository_in_environment_site_publish_may_act_as_the_publisher():
    text = (Path(__file__).resolve().parents[1] / "deploy/cloud-clock/terraform/main.tf").read_text("utf-8")
    assert "/attribute.repository_environment/" + chr(36) + "{var.github_repo}@site-publish" in text
    assert "attribute.environment/" not in text and "attribute.repository_owner/" not in text
