"""The sign-in of a job that runs in Google Cloud: a short-lived token of the job's own account, asked from the machine it runs on, and the keys
that this account may read in Secret Manager. No key file is involved, and outside Google Cloud nothing here is used."""
from __future__ import annotations

import base64
import json
import time
from typing import Mapping
import urllib.error
import urllib.request

_ADDRESS = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"


def in_cloud_job(env: Mapping[str, str]) -> bool:
    """Cloud Run gives every job its own name in this variable."""
    return bool((env.get("CLOUD_RUN_JOB") or "").strip())


def job_token(opener=urllib.request.urlopen, sleep=time.sleep) -> tuple[str, float]:
    """The token and the seconds it still holds. A token is also renewed in the middle of a paid night, so a silent machine is asked again twice."""
    request = urllib.request.Request(_ADDRESS, headers={"Metadata-Flavor": "Google"})
    for pause in (1, 3, None):
        try:
            with opener(request, timeout=10) as answer:
                given = json.loads(answer.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if pause is None:
                raise
            sleep(pause)
    return str(given["access_token"]), float(given["expires_in"])


def secret(project: str, name: str, token: str, opener=urllib.request.urlopen) -> str:
    """The newest value of one secret."""
    request = urllib.request.Request(f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{name}/versions/latest:access",
                                     headers={"Authorization": f"Bearer {token}"})
    with opener(request, timeout=10) as answer:
        return base64.b64decode(json.loads(answer.read().decode("utf-8"))["payload"]["data"]).decode("utf-8")
