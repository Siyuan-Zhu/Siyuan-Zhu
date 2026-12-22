"""Cloud Run job: ask GitHub to start the daily workflow, then exit.

Prints one line and never prints the token or any response body.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

API = "https://api.github.com"
ET = ZoneInfo("America/New_York")
SECRET_NAME = "github-dispatch-token"


def read_secret(project):
    from google.cloud import secretmanager

    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{project}/secrets/{SECRET_NAME}/versions/latest"
    return client.access_secret_version(request={"name": name}).payload.data.decode().strip()


def http(method, url, headers, body):
    """Return (status, body bytes). Non-2xx statuses are returned, not raised."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, b""


def started_since(cutoff_utc, repo, workflow, headers, call):
    """True when the workflow has a run created at or after cutoff_utc."""
    query = urllib.parse.urlencode(
        {"created": ">=" + cutoff_utc.strftime("%Y-%m-%d"), "per_page": 5}
    )
    url = f"{API}/repos/{repo}/actions/workflows/{workflow}/runs?{query}"
    status, body = call("GET", url, headers, None)
    if status != 200:
        # Fail open: a missed edition costs more than a duplicate run.
        return False
    for item in json.loads(body).get("workflow_runs", []):
        created = datetime.fromisoformat(item["created_at"].replace("Z", "+00:00"))
        if created >= cutoff_utc:
            return True
    return False


def main(env=None, read_secret=read_secret, http=http, now=None):
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    repo = env.get("GITHUB_REPO", "Siyuan-Zhu/Siyuan-Zhu")
    workflow = env.get("WORKFLOW", "daily_zeitgeist.yml")
    project = env.get("GOOGLE_CLOUD_PROJECT", "git-readme-features")
    try:
        token = read_secret(project)
        headers = {
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "zeitgeist-clock",
        }
        if env.get("ONLY_IF_NOT_STARTED") == "1":
            cutoff = now.astimezone(ET).replace(hour=3, minute=45, second=0, microsecond=0)
            if started_since(cutoff.astimezone(timezone.utc), repo, workflow, headers, http):
                print("already started")
                return 0
        stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        body = json.dumps(
            {"ref": "main", "inputs": {"schedule_event_id": "cloud-clock-" + stamp}}
        ).encode()
        url = f"{API}/repos/{repo}/actions/workflows/{workflow}/dispatches"
        status, _ = http("POST", url, {**headers, "Content-Type": "application/json"}, body)
    except Exception as err:  # message may carry secrets; print the class only
        print(f"failed {type(err).__name__}")
        return 1
    if status == 204:
        print("dispatched 204")
        return 0
    print(f"failed {status}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
