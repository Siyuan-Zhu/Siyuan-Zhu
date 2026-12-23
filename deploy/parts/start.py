"""The first thing that runs in the container of the night's music, director, page and link: fetches main as it is now and hands over to scripts/cloud_parts.py of that
checkout. So a change of a part needs no new container. Whatever became of the part, the next one is started afterwards, once.

  start.py music | director | page | link

A part tells the next one nothing: the right to start a job here doesn't hold the right to change its settings. The repository is public, so it is fetched
without a token. The link's job writes to the profile, so it alone has one. Prints fixed words, never a key or an answer.
"""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

REPOSITORY = "Siyuan-Zhu/Siyuan-Zhu"
WORK = Path("/work/profile")
# What git, pip and the program see: these, and of the job's own settings the ones named in PASSED. The token isn't handed to git or pip.
MACHINE = {"PATH": "/usr/local/bin:/usr/bin:/bin:/usr/sbin", "HOME": "/home/parts", "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
PASSED = ("SWITCHES_BUCKET", "CLOUD_RUN_JOB", "CLOUD_RUN_EXECUTION")
PIP = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check"]
PACKAGES = [*PIP, "-r", "requirements.txt"]
MUSIC_PACKAGES = [*PIP, "--require-hashes", "--only-binary=:all:", "--no-deps", "-r", "requirements-music.txt"]


def git(*words, env, cwd=None):
    subprocess.run(["git", *words], cwd=cwd, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)


def start_next(job, opener=urllib.request.urlopen, sleep=time.sleep):
    asked = urllib.request.Request("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token", headers={"Metadata-Flavor": "Google"})
    for pause in (2, 10, None):
        try:
            with opener(asked, timeout=10) as given:
                token = json.loads(given.read())["access_token"]
            break
        except Exception:
            if pause is None:
                raise
            sleep(pause)
    # Asked once: after an answer that got lost, a second start would run the part twice.
    opener(urllib.request.Request(f"https://run.googleapis.com/v2/{job}:run", data=b"{}", method="POST",
                                  headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"}), timeout=60).close()


def work(part, env, run, git):
    token = env.get("ENGINE_GITHUB_TOKEN", "").strip()
    if part == "link" and not token:
        print("[parts] refused: the link's token is missing")
        return 2
    given = MACHINE | {name: env[name] for name in PASSED if name in env} | {"TARGET_REPOSITORY": REPOSITORY}
    step = "the checkout"
    try:
        # these two jobs have the whole history on GitHub
        git("clone", "--quiet", *([] if part in ("director", "page") else ["--depth", "1"]), "--branch", "main", f"https://github.com/{REPOSITORY}", str(WORK), env=given)
        step = "the packages"
        for packages in (PACKAGES, MUSIC_PACKAGES) if part == "music" else (PACKAGES,):
            run(packages, cwd=WORK, env=given, check=True, timeout=300, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if part == "link":   # as GitHub's own checkout keeps it
            step = "the token"
            header = "Authorization: Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()
            git("config", "http.https://github.com/.extraheader", header, cwd=WORK, env=given)
        step = "the program"
        return run([sys.executable, "scripts/cloud_parts.py", part], cwd=WORK, env=given | ({"ENGINE_GITHUB_TOKEN": token} if part == "link" else {})).returncode
    except Exception as fault:
        print(f"[parts] stopped at {step}: {type(fault).__name__}")
        return 1


def main(argv, env=os.environ, run=subprocess.run, git=git, start=start_next):
    if len(argv) != 1 or argv[0] not in ("music", "director", "page", "link"):
        print("[parts] refused: music, director, page or link")
        return 2
    code = work(argv[0], env, run, git)
    if following := env.get("NEXT_JOB"):
        try:
            start(following)
        except Exception as fault:
            print(f"[parts] the next part was not started: {type(fault).__name__}")
            return 1
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
